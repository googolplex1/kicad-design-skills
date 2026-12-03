"""Configuration and the command line of the linter."""

from __future__ import annotations

import argparse
from collections.abc import Callable, Sequence
from dataclasses import replace
import json
from pathlib import Path
import sys
import time
import traceback
from typing import Any

from . import placement, report
from .model import Board, Config, Ignore
from .rules import RULES, LintResult, lint, select

Loader = Callable[[Path, bool], Board]


def load_config(path: Path | None) -> Config:
    """Read a TOML configuration; unknown keys, wrong types and missing reasons are errors."""
    if path is None:
        return Config()
    import tomllib

    data = tomllib.loads(path.read_text(encoding="utf-8"))
    ignores = []
    for entry in data.pop("ignore", []):
        rule, subjects, reason = entry.get("rule"), entry.get("subjects"), entry.get("reason", "")
        if rule not in RULES or not isinstance(subjects, list) or not str(reason).strip():
            raise ValueError(f"{path}: each [[ignore]] needs a known rule, a subjects list and a reason")
        ignores.append(Ignore(rule, tuple(str(s) for s in subjects), str(reason)))
    disabled = frozenset(data.pop("disable", []))
    unknown_rules = disabled - RULES.keys()
    if unknown_rules:
        raise ValueError(f"{path}: unknown rules in disable: {sorted(unknown_rules)}")
    known = set(Config.__dataclass_fields__) - {"ignores", "disabled"}
    unknown = set(data) - known
    if unknown:
        raise ValueError(f"{path}: unknown settings: {sorted(unknown)}")
    defaults = Config()
    settings: dict[str, Any] = {}
    for key, value in data.items():
        default = getattr(defaults, key)
        if isinstance(value, list):
            value = tuple(str(item) for item in value)
        elif isinstance(default, float) and isinstance(value, int) and not isinstance(value, bool):
            value = float(value)
        if type(value) is not type(default):
            raise ValueError(f"{path}: {key} must be a {type(default).__name__}")
        settings[key] = value
    return replace(defaults, disabled=disabled, ignores=tuple(ignores), **settings)


def _load_kicad(path: Path, refill: bool) -> Board:
    """Load a board with the KiCad backend, imported only when needed."""
    from .kicad_backend import load_board

    return load_board(path, refill)


def build_parser() -> argparse.ArgumentParser:
    """Return the argument parser of the linter."""
    parser = argparse.ArgumentParser(description="Lint a KiCad PCB for layout-quality findings.")
    parser.add_argument("board", type=Path, help="the .kicad_pcb file")
    parser.add_argument("--config", type=Path, help="TOML file with thresholds, disabled rules and ignores")
    parser.add_argument("--format", choices=("text", "json"), default="text")
    parser.add_argument("--select", metavar="RULES", help="show every finding of these rule codes or categories, "
                        "comma-separated, such as PL001,readability")
    parser.add_argument("--all", action="store_true", help="show every finding and the ratsnest numbers per sheet")
    parser.add_argument("--baseline", type=Path, help="suppress findings recorded in this baseline")
    parser.add_argument("--write-baseline", type=Path, help="record current findings as accepted")
    parser.add_argument("--no-refill", action="store_true", help="use the zone fills saved in the file")
    return parser


def main(argv: Sequence[str] | None = None, loader: Loader = _load_kicad) -> int:
    """Run the linter from the command line and return the exit code.

    Exit 0: no warnings; 1: warnings remain; 2: invalid input or an error in
    the linter itself.
    """
    args = build_parser().parse_args(argv)
    try:
        return _run(args, loader)
    except ModuleNotFoundError as error:
        if error.name != "pcbnew":
            raise
        print("pcbnew not found: run with KiCad's bundled Python, such as "
              '"C:/Program Files/KiCad/10.0/bin/python.exe"', file=sys.stderr)
    except (OSError, ValueError, TypeError, RuntimeError) as error:
        print(f"error: {error}", file=sys.stderr)
    except Exception:  # noqa: BLE001 - a linter bug exits with 2 so that it cannot pass for findings
        traceback.print_exc()
        print("error: internal error in the linter; see the traceback above", file=sys.stderr)
    return 2


def _run(args: argparse.Namespace, loader: Loader) -> int:
    """Lint the board named in ``args``, print the report and return the exit code."""
    start = time.perf_counter()
    config = load_config(args.config)
    chosen = select(args.select) if args.select else None
    board = loader(args.board, not args.no_refill)
    if not board.footprints:
        raise ValueError(f"no footprints loaded from {args.board}")
    result = lint(board, config)
    findings = list(result.findings)
    if args.baseline:
        accepted = set(json.loads(args.baseline.read_text(encoding="utf-8")))
        findings = [f for f in findings if f.fingerprint() not in accepted]
    if args.write_baseline:
        args.write_baseline.write_text(
            json.dumps(sorted(f.fingerprint() for f in findings), indent=1), encoding="utf-8")
    result = replace(result, findings=tuple(findings))
    metrics = placement.placement_metrics(board, config)
    seconds = time.perf_counter() - start
    if args.format == "json":
        print(json.dumps(_json(result, metrics, seconds), indent=1))
    else:
        print(_text(result, metrics, seconds, chosen, args.all))
    return 1 if any(f.severity == "warning" for f in findings) and not args.write_baseline else 0


def _text(result: LintResult, metrics: dict[str, Any], seconds: float,
          chosen: frozenset[str] | None, show_all: bool) -> str:
    """Return the text report: a headline, counts per category, details and ratsnest numbers."""
    warnings = [f for f in result.findings if f.severity == "warning"]
    lines = [(f"pcblint: {len(warnings)} warnings, {len(result.findings) - len(warnings)} info"
              f"{report.suppressed_text(result)} ({seconds:.1f} s)")]
    lines += report.category_lines(result.findings)
    if show_all:
        lines += report.detail_lines(result.findings, "Findings", None)
    elif chosen is not None:
        lines += report.detail_lines([f for f in result.findings if f.rule in chosen], "Selected findings", None)
    else:
        lines += report.detail_lines(warnings, "Warnings", report.DETAIL_LIMIT)
    lines += report.metric_lines(metrics, per_sheet=show_all)
    return "\n".join(lines)


def _json(result: LintResult, metrics: dict[str, Any], seconds: float) -> dict[str, Any]:
    """Return the JSON report: a summary, every finding with its category, and the metrics."""
    warnings = sum(f.severity == "warning" for f in result.findings)
    return {
        "summary": {
            "warnings": warnings, "info": len(result.findings) - warnings,
            "suppressed": {"lint_exceptions": result.excepted, "config_ignores": result.ignored,
                           "disabled_rules": result.disabled},
            "seconds": round(seconds, 2),
        },
        "findings": [report.finding_dict(f) for f in report.ordered(result.findings)],
        "metrics": metrics,
    }
