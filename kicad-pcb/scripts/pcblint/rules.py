"""The rule registry and the lint run: which checks exist and which findings remain."""

from __future__ import annotations

from collections.abc import Callable
from dataclasses import dataclass, replace
import fnmatch
import re

from . import assembly, placement, routing
from .model import Board, Config, Finding, Ignore

CATEGORIES = ("electrical", "manufacturing", "readability", "linter")
STAGES = ("placement", "routing", "release")
SEVERITIES = ("warning", "info")


@dataclass(frozen=True)
class Rule:
    """A rule's code, its one-line title, its report category, the first stage it runs at and its default severity.

    Placement rules run at every stage. Routing rules judge copper, so they
    run at the routing and release stages only. ``severity`` is the highest
    severity the rule reports unless the config sets another: with "info",
    its warnings are reported as info. Rules whose labelled corpus findings
    were real or style less than 80 % of the time default to "info"; see
    the precision table in the repository's docs/pcb-lint-precision.md.
    """

    code: str
    title: str
    category: str
    stage: str
    severity: str = "warning"


RULES: dict[str, Rule] = {rule.code: rule for rule in (
    Rule("PL001", "Pin-owned part is far from its pin", "electrical", "placement"),
    Rule("PL002", "Parts of one type are almost, but not exactly, aligned", "readability", "placement", "info"),
    Rule("PL003", "Neighbouring parts of one type are rotated differently", "readability", "placement", "info"),
    Rule("PL004", "Part is far from everything it connects to", "electrical", "placement"),
    Rule("PL005", "Protection part is not the first part on a connector net", "electrical", "placement"),
    Rule("PL006", "Decoupling capacitor is on the other side from its IC", "electrical", "placement"),
    Rule("RT001", "Track width changes inside a run", "readability", "routing"),
    Rule("RT002", "Two-pad connection takes a long detour", "readability", "routing"),
    Rule("RT003", "Track has a jog, hairpin or acute corner", "readability", "routing"),
    Rule("RT004", "Fast signal crosses a gap or split in its reference", "electrical", "routing"),
    Rule("RT005", "Fast signal changes layers without a nearby ground via", "electrical", "routing"),
    Rule("RT006", "Right-angle corner", "readability", "routing"),
    Rule("RT007", "Fast signal runs near the board edge", "electrical", "routing"),
    Rule("RT008", "Decoupling capacitor ground does not reach ground at the pad", "electrical", "routing"),
    Rule("RT009", "Track piece runs off the 0, 45 and 90 degree directions", "readability", "routing", "info"),
    Rule("PW001", "Wide supply track changes layer through a single via", "electrical", "routing", "info"),
    Rule("MF001", "Small passive pads are connected unequally", "manufacturing", "routing"),
    Rule("MF002", "Board outline is not closed", "manufacturing", "placement"),
    Rule("MF003", "Part has no 3D model, or KiCad cannot find its model file", "manufacturing", "routing"),
    Rule("MK001", "Reference designator is hidden", "readability", "placement"),
    Rule("MK002", "Reference designator is not beside its part", "readability", "placement", "info"),
    Rule("TP001", "Test point has no ground probe point within reach", "manufacturing", "placement"),
    Rule("TP002", "Test point pad is too small for a probe", "manufacturing", "placement"),
    Rule("MH001", "Board has no mounting holes", "manufacturing", "placement"),
    Rule("LN001", "Footprint lint exception is malformed or gives no reason", "linter", "placement"),
    Rule("LN002", "Footprint lint exception suppresses nothing", "linter", "placement"),
    Rule("LN003", "Most IC pads have no pin type", "linter", "placement"),
)}

Check = Callable[[Board, Config], list[Finding]]

# Each check with the rule codes it reports.
CHECKS: tuple[tuple[Check, tuple[str, ...]], ...] = (
    (placement.check_pin_ownership, ("PL001",)),
    (placement.check_alignment, ("PL002",)),
    (placement.check_rotation, ("PL003",)),
    (placement.check_stranded, ("PL004",)),
    (placement.check_esd_order, ("PL005",)),
    (placement.check_decoupling_side, ("PL006",)),
    (routing.check_routing_geometry, ("RT001", "RT003", "RT006")),
    (routing.check_detours, ("RT002",)),
    (routing.check_reference, ("RT004",)),
    (routing.check_stitching, ("RT005",)),
    (routing.check_edge_distance, ("RT007",)),
    (routing.check_decoupling_vias, ("RT008",)),
    (routing.check_off_angle, ("RT009",)),
    (routing.check_power_vias, ("PW001",)),
    (assembly.check_tombstoning, ("MF001",)),
    (assembly.check_outline, ("MF002",)),
    (assembly.check_models, ("MF003",)),
    (assembly.check_hidden_designators, ("MK001",)),
    (assembly.check_designator_placement, ("MK002",)),
    (assembly.check_testpoints, ("TP001", "TP002")),
    (assembly.check_mounting, ("MH001",)),
    (placement.check_pin_data, ("LN003",)),
)

LINTER_RULES = ("LN001", "LN002")


@dataclass(frozen=True)
class LintResult:
    """The findings that remain after suppression, and how many each mechanism suppressed.

    ``evaluated`` holds the rule codes that ran. ``disabled`` counts findings
    of rules listed under ``disable``, ``ignored`` those matched by an
    ``[[ignore]]`` entry and ``excepted`` those excused by a footprint's
    ``pcblint`` field.
    """

    findings: tuple[Finding, ...]
    evaluated: frozenset[str]
    disabled: int = 0
    ignored: int = 0
    excepted: int = 0


def runs_at(code: str, stage: str) -> bool:
    """Return whether a rule runs at a stage."""
    return stage != "placement" or RULES[code].stage == "placement"


def lint(board: Board, config: Config, stage: str = "routing") -> LintResult:
    """Run the checks of a stage and drop findings suppressed by the config or a footprint exception.

    Raises
    ------
    ValueError
        If ``stage`` is not one of ``STAGES``.
    """
    if stage not in STAGES:
        raise ValueError(f"unknown stage {stage!r}; use one of {', '.join(STAGES)}")
    checks = [(check, codes) for check, codes in CHECKS if all(runs_at(code, stage) for code in codes)]
    raw = [f for check, _ in checks for f in check(board, config)]
    enabled = [f for f in raw if f.rule not in config.disabled]
    allowed = [f for f in enabled if not any(_suppresses(i, f) for i in config.ignores)]
    exceptions, problems = footprint_exceptions(board)
    used: set[tuple[str, str]] = set()
    kept = []
    for f in allowed:
        hits = {(ref, f.rule) for ref in f.subjects if f.rule in exceptions.get(ref, ())}
        used |= hits
        if not hits:
            kept.append(f)
    evaluated = frozenset(code for _, codes in checks for code in codes) | frozenset(LINTER_RULES)
    evaluated -= config.disabled
    positions = {fp.ref: (fp.x, fp.y) for fp in board.footprints}
    for ref, codes in sorted(exceptions.items()):
        for code in sorted(codes & evaluated):
            if (ref, code) not in used:
                problems.append(Finding(
                    "LN002", "info", (ref,), f"{ref} has a pcblint exception for {code} that suppresses nothing",
                    *positions[ref],
                ))
    linter = [f for f in problems if f.rule in evaluated]
    return LintResult(
        tuple(_capped(f, config) for f in kept + linter), evaluated,
        disabled=len(raw) - len(enabled) + len(problems) - len(linter),
        ignored=len(enabled) - len(allowed), excepted=len(allowed) - len(kept),
    )


def _capped(finding: Finding, config: Config) -> Finding:
    """Return the finding as info when its rule's severity, from the config or the rule's default, is info."""
    if finding.severity == "warning" and config.severity.get(finding.rule, RULES[finding.rule].severity) == "info":
        return replace(finding, severity="info")
    return finding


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
    """Return whether an ignore entry matches a finding: any of its subjects and pins, or with ``all`` every one."""
    if ignore.rule != finding.rule:
        return False
    names = (*finding.subjects, *finding.pins)
    matched = [any(fnmatch.fnmatchcase(name, p) for p in ignore.subjects) for name in names]
    return bool(matched) and (all(matched) if ignore.match == "all" else any(matched))


def select(spec: str) -> frozenset[str]:
    """Return the rule codes named by a comma-separated list of codes and categories.

    Raises
    ------
    ValueError
        If an item is neither a known rule code nor a category.
    """
    codes: set[str] = set()
    for item in (s.strip() for s in spec.split(",") if s.strip()):
        if item.upper() in RULES:
            codes.add(item.upper())
        elif item.lower() in CATEGORIES:
            codes |= {r.code for r in RULES.values() if r.category == item.lower()}
        else:
            raise ValueError(f"--select: {item!r} is neither a rule code nor one of {', '.join(CATEGORIES)}")
    return frozenset(codes)
