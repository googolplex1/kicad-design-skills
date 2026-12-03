"""Text and JSON reports of a lint run."""

from __future__ import annotations

from collections.abc import Sequence
from dataclasses import asdict
from typing import Any

from .model import Finding
from .rules import CATEGORIES, RULES, LintResult

DETAIL_LIMIT = 20


def ordered(findings: Sequence[Finding]) -> list[Finding]:
    """Return findings sorted by category, rule, subjects and position."""
    return sorted(findings, key=lambda f: (
        CATEGORIES.index(RULES[f.rule].category), f.rule, f.severity != "warning", f.subjects, f.x, f.y))


def _counts(findings: Sequence[Finding]) -> dict[str, tuple[int, int]]:
    """Return warning and info counts per rule."""
    counts: dict[str, tuple[int, int]] = {}
    for f in findings:
        warnings, info = counts.get(f.rule, (0, 0))
        counts[f.rule] = (warnings + 1, info) if f.severity == "warning" else (warnings, info + 1)
    return counts


def category_lines(findings: Sequence[Finding]) -> list[str]:
    """Return one line per category with its rules and their counts, such as ``PL001 5 (+2 info)``."""
    counts = _counts(findings)
    lines = []
    for category in CATEGORIES:
        parts = []
        for code in sorted(c for c in counts if RULES[c].category == category):
            warnings, info = counts[code]
            if warnings:
                parts.append(f"{code} {warnings}" + (f" (+{info} info)" if info else ""))
            else:
                parts.append(f"{code} {info} info")
        if parts:
            lines.append(f"  {category + ':':15}{', '.join(parts)}")
    return lines


def detail_lines(findings: Sequence[Finding], title: str, limit: int | None) -> list[str]:
    """Return a titled list of findings, cut after ``limit`` entries with a note on how to see the rest."""
    if not findings:
        return []
    shown = ordered(findings)[:limit] if limit is not None else ordered(findings)
    rest = len(findings) - len(shown)
    lines = [f"{title} ({len(findings)}):" if not rest else
             f"{title} (first {len(shown)} of {len(findings)}; --select RULE or --all shows the rest):"]
    for f in shown:
        tag = "" if f.severity == "warning" else f" {f.severity}"
        lines.append(f"  {f.rule}{tag} {f.message} at ({f.x:.2f}, {f.y:.2f})")
    return lines


def suppressed_text(result: LintResult) -> str:
    """Return a clause naming how many findings each suppression mechanism removed, or an empty string."""
    parts = [f"{count} by {name}" for name, count in (
        ("lint exceptions", result.excepted), ("config ignores", result.ignored), ("disabled rules", result.disabled),
    ) if count]
    return f"; suppressed {', '.join(parts)}" if parts else ""


def metric_lines(metrics: dict[str, Any], per_sheet: bool) -> list[str]:
    """Return the ratsnest totals, and the numbers for each sheet when ``per_sheet`` is set."""
    lines = [(f"Ratsnest: {metrics['ratsnest_edges']} lines, {metrics['ratsnest_length_mm']} mm, "
              f"{metrics['ratsnest_crossings']} crossings")]
    if per_sheet:
        for sheet, entry in metrics["per_sheet"].items():
            lines.append(f"  {sheet}: {entry['edges']} lines, {entry['length_mm']} mm, {entry['crossings']} crossings")
    return lines


def finding_dict(f: Finding, **extra: Any) -> dict[str, Any]:
    """Return a finding as a JSON-ready dict with its category and any extra fields."""
    return {**asdict(f), "category": RULES[f.rule].category, **extra}
