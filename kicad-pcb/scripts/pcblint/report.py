"""Text and JSON reports of a lint run."""

from __future__ import annotations

from collections.abc import Sequence
from dataclasses import asdict, dataclass
from pathlib import Path
from typing import Any

from .model import Finding
from .rules import CATEGORIES, RULES, LintResult
from .state import Change

DETAIL_LIMIT = 20
FIXED_LIMIT = 10


@dataclass(frozen=True)
class Outcome:
    """Everything a report needs about one lint run.

    ``mode`` says how the stored set was used: ``plain`` without one,
    ``first`` when this run created it, ``accepted`` when ``--accept`` stored
    every current finding, and ``compared`` when the run was compared with
    it. ``change`` is None in plain mode.
    """

    result: LintResult
    metrics: dict[str, Any]
    seconds: float
    mode: str = "plain"
    change: Change | None = None
    state_path: Path | None = None

    @property
    def warnings(self) -> list[Finding]:
        """Return the warnings of the run."""
        return [f for f in self.result.findings if f.severity == "warning"]

    @property
    def new_warnings(self) -> list[Finding]:
        """Return the warnings not in the stored set; in plain mode every warning."""
        if self.change is None:
            return self.warnings
        return [f for f in self.change.new if f.severity == "warning"]

    def exit_code(self) -> int:
        """Return 1 when the run should fail the loop, else 0.

        Without a stored set every warning fails; with one, only new warnings
        do. Creating or accepting the stored set never fails.
        """
        if self.mode in ("first", "accepted"):
            return 0
        return 1 if self.new_warnings else 0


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


def detail_lines(findings: Sequence[Finding], title: str, limit: int | None,
                 new: frozenset[Finding] = frozenset()) -> list[str]:
    """Return a titled list of findings, cut after ``limit`` entries with a note on how to see the rest.

    Findings in ``new`` are tagged as new.
    """
    if not findings:
        return []
    shown = ordered(findings)[:limit] if limit is not None else ordered(findings)
    rest = len(findings) - len(shown)
    lines = [f"{title} ({len(findings)}):" if not rest else
             f"{title} (first {len(shown)} of {len(findings)}; --select RULE or --all shows the rest):"]
    for f in shown:
        tag = ("" if f.severity == "warning" else f" {f.severity}") + (" new" if f in new else "")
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


def headline(outcome: Outcome) -> str:
    """Return the first report line: what changed against the stored set, and the totals."""
    result = outcome.result
    warnings = len(outcome.warnings)
    info = len(result.findings) - warnings
    totals = f"{warnings} warnings, {info} info{suppressed_text(result)}"
    change = outcome.change
    if outcome.mode == "first":
        text = f"first run, {warnings} warnings and {info} info stored as known; {totals}"
    elif outcome.mode == "accepted" and change is not None:
        text = f"accepted {len(change.new)} new findings as known; {totals}"
    elif change is not None:
        new_warnings = len(outcome.new_warnings)
        text = (f"{new_warnings} new warnings, {len(change.new) - new_warnings} new info, {len(change.fixed)} fixed; "
                f"{warnings} warnings ({warnings - new_warnings} known), {info} info{suppressed_text(result)}")
    else:
        text = totals
    return f"pcblint: {text} ({outcome.seconds:.1f} s)"


def format_text(outcome: Outcome, chosen: frozenset[str] | None, show_all: bool) -> str:
    """Return the text report: headline, counts per category, details, fixed findings and ratsnest numbers.

    The details are the new warnings, cut after ``DETAIL_LIMIT``; ``chosen``
    rules or ``show_all`` list every matching finding instead.
    """
    findings = outcome.result.findings
    new = frozenset(outcome.change.new) if outcome.change and outcome.mode == "compared" else frozenset()
    lines = [headline(outcome), *category_lines(findings)]
    if show_all:
        lines += detail_lines(findings, "Findings", None, new)
    elif chosen is not None:
        lines += detail_lines([f for f in findings if f.rule in chosen], "Selected findings", None, new)
    elif outcome.mode in ("compared", "plain"):
        title = "New warnings" if outcome.mode == "compared" else "Warnings"
        lines += detail_lines(outcome.new_warnings, title, DETAIL_LIMIT)
    if outcome.change is not None and outcome.mode == "compared" and outcome.change.fixed:
        fixed = outcome.change.fixed
        shown = f"first {FIXED_LIMIT} of {len(fixed)}" if len(fixed) > FIXED_LIMIT else str(len(fixed))
        lines.append(f"Fixed ({shown}):")
        lines += [f"  {k[0]} {', '.join(k[1:])} at ({x:.2f}, {y:.2f})" for k, (x, y) in fixed[:FIXED_LIMIT]]
    lines += metric_lines(outcome.metrics, per_sheet=show_all)
    return "\n".join(lines)


def format_json(outcome: Outcome) -> dict[str, Any]:
    """Return the JSON report: a summary, every finding with its category and status, and the metrics."""
    result = outcome.result
    warnings = len(outcome.warnings)
    change = outcome.change
    new = frozenset(change.new) if change is not None else frozenset()
    summary: dict[str, Any] = {
        "warnings": warnings, "info": len(result.findings) - warnings,
        "suppressed": {"lint_exceptions": result.excepted, "config_ignores": result.ignored,
                       "disabled_rules": result.disabled},
        "stored_set": outcome.mode, "seconds": round(outcome.seconds, 2),
    }
    if change is not None:
        summary["new_warnings"] = len(outcome.new_warnings)
        summary["new_info"] = len(change.new) - len(outcome.new_warnings)
        summary["fixed"] = [{"rule": k[0], "subjects": list(k[1:]), "x": x, "y": y} for k, (x, y) in change.fixed]
        summary["state"] = str(outcome.state_path)

    def status(f: Finding) -> dict[str, Any]:
        return {} if change is None else {"status": "new" if f in new else "known"}

    return {
        "summary": summary,
        "findings": [finding_dict(f, **status(f)) for f in ordered(result.findings)],
        "metrics": outcome.metrics,
    }
