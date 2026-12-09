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

from . import placement, report, state
from .model import CONFIG_NAME, Board, Config, Ignore
from .rules import RULES, SEVERITIES, STAGES, lint, select

Loader = Callable[[Path, bool], Board]


def find_config(board: Path) -> Path | None:
    """Return the ``pcblint.toml`` beside a board, or None when there is none."""
    path = board.parent / CONFIG_NAME
    return path if path.is_file() else None


def load_config(path: Path | None) -> Config:
    """Read a TOML configuration; unknown keys, wrong types and missing reasons are errors."""
    if path is None:
        return Config()
    import tomllib

    data = tomllib.loads(path.read_text(encoding="utf-8"))
    ignores = []
    for entry in data.pop("ignore", []):
        rule, subjects, reason = entry.get("rule"), entry.get("subjects"), entry.get("reason", "")
        match = entry.get("match", "any")
        if rule not in RULES or not isinstance(subjects, list) or not str(reason).strip():
            raise ValueError(f"{path}: each [[ignore]] needs a known rule, a subjects list and a reason")
        if match not in ("any", "all"):
            raise ValueError(f'{path}: match in [[ignore]] is "any" or "all", not {match!r}')
        extra = set(entry) - {"rule", "subjects", "reason", "match"}
        if extra:
            raise ValueError(f"{path}: unknown keys in [[ignore]]: {sorted(extra)}")
        ignores.append(Ignore(rule, tuple(str(s) for s in subjects), str(reason), match))
    disabled = frozenset(data.pop("disable", []))
    unknown_rules = disabled - RULES.keys()
    if unknown_rules:
        raise ValueError(f"{path}: unknown rules in disable: {sorted(unknown_rules)}")
    severity = data.pop("severity", {})
    if not isinstance(severity, dict) or not all(
            code in RULES and level in SEVERITIES for code, level in severity.items()):
        raise ValueError(f"{path}: [severity] maps known rule codes to {' or '.join(map(repr, SEVERITIES))}")
    known = set(Config.__dataclass_fields__) - {"ignores", "disabled", "severity"}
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
    return replace(defaults, disabled=disabled, severity=dict(severity), ignores=tuple(ignores), **settings)


def _load_kicad(path: Path, refill: bool) -> Board:
    """Load a board with the KiCad backend, imported only when needed."""
    from .kicad_backend import load_board

    return load_board(path, refill)


def build_parser() -> argparse.ArgumentParser:
    """Return the argument parser of the linter."""
    parser = argparse.ArgumentParser(description="Lint a KiCad PCB for layout-quality findings.")
    add_lint_arguments(parser)
    return parser


def add_lint_arguments(parser: argparse.ArgumentParser) -> None:
    """Add the linter's arguments to ``parser``; the check command shares them."""
    parser.add_argument("board", type=Path, help="the .kicad_pcb file")
    settings = parser.add_mutually_exclusive_group()
    settings.add_argument("--config", type=Path, help="TOML file with thresholds, disabled rules and ignores "
                          f"(default: {CONFIG_NAME} beside the board, when there is one)")
    settings.add_argument("--no-config", action="store_true",
                          help=f"use the default settings, even with a {CONFIG_NAME} beside the board")
    parser.add_argument("--stage", choices=STAGES, default="routing",
                        help="placement runs the placement, marking, test-point and mounting rules without a zone "
                        "fill; routing runs every rule; release is routing with --strict (default: routing)")
    parser.add_argument("--strict", action="store_true",
                        help="fail on every warning, not only on new ones; run it before calling a stage complete")
    parser.add_argument("--format", choices=("text", "json"), default="text")
    parser.add_argument("--select", metavar="RULES", help="show every finding of these rule codes or categories, "
                        "comma-separated, such as PL001,readability")
    parser.add_argument("--all", action="store_true", help="show every finding and the ratsnest numbers per sheet")
    stored = parser.add_mutually_exclusive_group()
    stored.add_argument("--state", type=Path, metavar="FILE",
                        help="keep the stored set of known findings in FILE instead of the user's cache folder")
    stored.add_argument("--no-state", action="store_true", help="report every finding without a stored set")
    parser.add_argument("--accept", action="store_true",
                        help="store every current finding as known; only when starting on an existing board "
                        "or with the user's agreement")
    parser.add_argument("--no-refill", action="store_true", help="use the zone fills saved in the file")


def main(argv: Sequence[str] | None = None, loader: Loader = _load_kicad) -> int:
    """Run the linter from the command line and return the exit code.

    Exit 0: nothing new against the stored set; 1: new warnings, or any
    warning without a stored set or with ``--strict``; 2: invalid input or an
    error in the linter itself.
    """
    args = build_parser().parse_args(argv)
    try:
        outcome = run_lint(args, loader)
    except Exception as error:  # noqa: BLE001 - every failure, a linter bug included, exits with 2
        return handle_error(error)
    if args.format == "json":
        print(json.dumps(report.format_json(outcome), indent=1))
    else:
        print(report.format_text(outcome, select(args.select) if args.select else None, args.all))
    return outcome.exit_code()


def handle_error(error: Exception) -> int:
    """Print what went wrong and return exit code 2.

    Expected failures, such as a missing file or an old ``pcbnew``, print one
    line. Anything else is a bug in the linter and prints its traceback, so
    that a failure cannot pass for findings.
    """
    if isinstance(error, ModuleNotFoundError) and error.name == "pcbnew":
        print("pcbnew not found: run with KiCad's bundled Python, such as "
              '"C:/Program Files/KiCad/10.0/bin/python.exe"', file=sys.stderr)
    elif isinstance(error, (OSError, ValueError, TypeError, RuntimeError)):
        print(f"error: {error}", file=sys.stderr)
    else:
        traceback.print_exception(error)
        print("error: internal error in the linter; see the traceback above", file=sys.stderr)
    return 2


def run_lint(args: argparse.Namespace, loader: Loader) -> report.Outcome:
    """Lint the board named in ``args``, update its stored set and return the outcome."""
    start = time.perf_counter()
    config_path = None if args.no_config else args.config or find_config(args.board)
    config = load_config(config_path)
    if args.select:
        select(args.select)
    if args.accept and args.no_state:
        raise ValueError("--accept needs a stored set; remove --no-state")
    strict = args.strict or args.stage == "release"
    board = loader(args.board, not args.no_refill and args.stage != "placement")
    loaded = time.perf_counter() - start
    if not board.footprints:
        raise ValueError(f"no footprints loaded from {args.board}")
    result = lint(board, config, args.stage)
    metrics = placement.placement_metrics(board, config)
    if args.no_state:
        return report.Outcome(result, metrics, time.perf_counter() - start, stage=args.stage, strict=strict,
                              load_seconds=loaded, config_path=config_path)
    path = args.state or state.default_path(args.board)
    stored = state.load(path)
    change = state.compare(stored or {}, result.findings, result.evaluated)
    if stored is None or args.accept:
        mode = "first" if stored is None else "accepted"
        kept = {k: v for k, v in (stored or {}).items() if k[0] not in result.evaluated}
        state.save(path, args.board, kept | state.stored_from(result.findings))
    else:
        mode = "compared"
        state.save(path, args.board, change.kept)
    return report.Outcome(result, metrics, time.perf_counter() - start, mode, change, path, args.stage, strict,
                          loaded, config_path)
