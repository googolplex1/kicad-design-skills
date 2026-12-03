"""Rule registry, configuration, report formatting and the command line."""

from __future__ import annotations

import argparse
from collections.abc import Callable, Sequence
from dataclasses import asdict, replace
import fnmatch
import json
from pathlib import Path
import re
import sys
from typing import Any

from . import assembly, placement, routing
from .model import Board, Config, Finding, Ignore

RULES = {
    "PL001": "Pin-owned part is far from its pin",
    "PL002": "Parts of one type are almost, but not exactly, aligned",
    "PL003": "Neighbouring parts of one type are rotated differently",
    "PL004": "Part is far from everything it connects to",
    "PL005": "Protection part is not the first part on a connector net",
    "PL006": "Decoupling capacitor is on the other side from its IC",
    "RT001": "Track width changes inside a run",
    "RT002": "Two-pad connection takes a long detour",
    "RT003": "Tiny jog, acute corner or mergeable segments",
    "RT004": "Fast signal crosses a gap or split in its reference",
    "RT005": "Fast signal changes layers without a nearby ground via",
    "RT006": "Right-angle corner",
    "RT007": "Fast signal runs near the board edge",
    "RT008": "Decoupling capacitor ground does not reach ground at the pad",
    "PW001": "Wide supply track changes layer through a single via",
    "MF001": "Small passive pads are connected unequally",
    "MK001": "Reference designator is hidden",
    "MK002": "Reference designator is not beside its part",
    "TP001": "Test point has no ground probe point within reach",
    "TP002": "Test point pad is too small for a probe",
    "MH001": "Board has no mounting holes",
    "LN001": "Footprint lint exception is malformed or gives no reason",
    "LN002": "Footprint lint exception suppresses nothing",
}

CHECKS: tuple[Callable[[Board, Config], list[Finding]], ...] = (
    placement.check_pin_ownership, placement.check_alignment, placement.check_rotation,
    placement.check_stranded, placement.check_esd_order, placement.check_decoupling_side,
    routing.check_routing_geometry, routing.check_detours, routing.check_reference,
    routing.check_stitching, routing.check_edge_distance, routing.check_decoupling_vias,
    routing.check_power_vias,
    assembly.check_tombstoning, assembly.check_hidden_designators, assembly.check_designator_placement,
    assembly.check_testpoints, assembly.check_mounting,
)

Loader = Callable[[Path, bool], Board]


def lint(board: Board, config: Config) -> list[Finding]:
    """Run every enabled rule and drop findings suppressed by the config or a footprint exception."""
    findings = [f for check in CHECKS for f in check(board, config) if f.rule not in config.disabled]
    findings = [f for f in findings if not any(_suppresses(i, f) for i in config.ignores)]
    exceptions, problems = footprint_exceptions(board)
    used: set[tuple[str, str]] = set()
    kept = []
    for f in findings:
        hits = {(ref, f.rule) for ref in f.subjects if f.rule in exceptions.get(ref, ())}
        used |= hits
        if not hits:
            kept.append(f)
    positions = {fp.ref: (fp.x, fp.y) for fp in board.footprints}
    for ref, codes in sorted(exceptions.items()):
        for code in sorted(codes - config.disabled):
            if (ref, code) not in used:
                problems.append(Finding(
                    "LN002", "info", (ref,), f"{ref} has a pcblint exception for {code} that suppresses nothing",
                    *positions[ref],
                ))
    return kept + [f for f in problems if f.rule not in config.disabled]


def footprint_exceptions(board: Board) -> tuple[dict[str, frozenset[str]], list[Finding]]:
    """Read the ``pcblint`` fields of the footprints.

    A field reads ``"MK002, PL003: reason"``. Returns the rule codes excused
    for each reference, and LN001 findings for fields without known codes or
    a reason.
    """
    exceptions: dict[str, frozenset[str]] = {}
    problems = []
    for fp in board.footprints:
        if not fp.lint_exception.strip():
            continue
        head, _, reason = fp.lint_exception.partition(":")
        codes = frozenset(re.findall(r"[A-Z]{2}\d{3}", head.upper()))
        leftover = re.sub(r"[A-Z]{2}\d{3}|[\s,]", "", head.upper())
        if not codes or leftover or not codes <= RULES.keys() or not reason.strip():
            problems.append(Finding(
                "LN001", "warning", (fp.ref,),
                f'{fp.ref} pcblint field "{fp.lint_exception}" needs known rule codes, a colon and a reason',
                fp.x, fp.y,
            ))
            continue
        exceptions[fp.ref] = codes
    return exceptions, problems


def _suppresses(ignore: Ignore, finding: Finding) -> bool:
    """Return whether an ignore entry matches a finding."""
    if ignore.rule != finding.rule:
        return False
    return any(fnmatch.fnmatchcase(s, p) for s in finding.subjects for p in ignore.subjects)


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


def format_text(findings: list[Finding], metrics: dict[str, Any]) -> str:
    """Return a readable report, grouped by rule."""
    lines = []
    for rule in sorted({f.rule for f in findings}):
        group = [f for f in findings if f.rule == rule]
        lines.append(f"{rule} {RULES[rule]} ({len(group)})")
        for f in sorted(group, key=lambda f: (f.subjects, f.x, f.y)):
            lines.append(f"  {f.severity:7} {f.message} at ({f.x:.2f}, {f.y:.2f})")
    lines.append(
        f"Ratsnest: {metrics['ratsnest_edges']} lines, {metrics['ratsnest_length_mm']} mm, "
        f"{metrics['ratsnest_crossings']} crossings"
    )
    for sheet, entry in metrics["per_sheet"].items():
        lines.append(f"  {sheet}: {entry['edges']} lines, {entry['length_mm']} mm, {entry['crossings']} crossings")
    warnings = sum(f.severity == "warning" for f in findings)
    lines.append(f"{warnings} warnings, {len(findings) - warnings} info")
    return "\n".join(lines)


def _load_kicad(path: Path, refill: bool) -> Board:
    """Load a board with the KiCad backend, imported only when needed."""
    from .kicad_backend import load_board

    return load_board(path, refill)


def main(argv: Sequence[str] | None = None, loader: Loader = _load_kicad) -> int:
    """Run the linter from the command line and return the exit code."""
    parser = argparse.ArgumentParser(description="Lint a KiCad PCB for layout-quality findings.")
    parser.add_argument("board", type=Path, help="the .kicad_pcb file")
    parser.add_argument("--config", type=Path, help="TOML file with thresholds, disabled rules and ignores")
    parser.add_argument("--format", choices=("text", "json"), default="text")
    parser.add_argument("--baseline", type=Path, help="suppress findings recorded in this baseline")
    parser.add_argument("--write-baseline", type=Path, help="record current findings as accepted")
    parser.add_argument("--no-refill", action="store_true", help="use the zone fills saved in the file")
    args = parser.parse_args(argv)
    try:
        config = load_config(args.config)
        board = loader(args.board, not args.no_refill)
    except ModuleNotFoundError:
        print("pcbnew not found: run with KiCad's bundled Python, such as "
              '"C:/Program Files/KiCad/10.0/bin/python.exe"', file=sys.stderr)
        return 2
    except (OSError, ValueError, TypeError) as error:
        print(f"error: {error}", file=sys.stderr)
        return 2
    if not board.footprints:
        print(f"error: no footprints loaded from {args.board}", file=sys.stderr)
        return 2
    findings = lint(board, config)
    if args.baseline:
        accepted = set(json.loads(args.baseline.read_text(encoding="utf-8")))
        findings = [f for f in findings if f.fingerprint() not in accepted]
    if args.write_baseline:
        args.write_baseline.write_text(
            json.dumps(sorted(f.fingerprint() for f in findings), indent=1), encoding="utf-8")
    metrics = placement.placement_metrics(board, config)
    if args.format == "json":
        print(json.dumps({"findings": [asdict(f) for f in findings], "metrics": metrics}, indent=1))
    else:
        print(format_text(findings, metrics))
    return 1 if any(f.severity == "warning" for f in findings) and not args.write_baseline else 0
