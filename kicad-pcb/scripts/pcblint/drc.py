"""Run KiCad's DRC through ``kicad-cli``, read-only, and digest the report for a stage.

The full check runs DRC beside the linter. The digest decides which DRC
results fail at a stage: schematic parity always fails; at the routing and
release stages every error and every unconnected item fails; at the
placement stage only courtyard overlaps, a missing or malformed outline
and errors that involve the board edge fail, as nothing is routed yet.
Everything else is counted.
"""

from __future__ import annotations

from collections import Counter
from collections.abc import Sequence
from dataclasses import dataclass
from datetime import UTC, datetime
import hashlib
import json
import os
from pathlib import Path
import shutil
import subprocess
import sys
import tempfile
from typing import Any

from .state import cache_dir

PLACEMENT_TYPES = frozenset({"courtyards_overlap", "invalid_outline"})
PARITY_SKIPPED = "Failed to fetch schematic netlist"
CANARY_NAME = "pcblint canary"
CANARY_RULE = f"""
(rule "{CANARY_NAME}"
  (condition "A.Type == 'Footprint'")
  (constraint assertion "A.Type == 'Via'"))
"""
FAILING_LIMIT = 10


def find_kicad_cli() -> Path:
    """Return the ``kicad-cli`` executable: ``KICAD_CLI``, next to this Python, or on the PATH.

    Raises
    ------
    FileNotFoundError
        If none of these places has it.
    """
    configured = os.environ.get("KICAD_CLI")
    if configured:
        return Path(configured)
    name = "kicad-cli.exe" if os.name == "nt" else "kicad-cli"
    beside = Path(sys.executable).with_name(name)
    if beside.is_file():
        return beside
    found = shutil.which("kicad-cli")
    if found:
        return Path(found)
    raise FileNotFoundError("kicad-cli not found; set KICAD_CLI to its path")


@dataclass
class Job:
    """A running ``kicad-cli pcb drc`` process and the report file it writes."""

    process: subprocess.Popen[str]
    output: Path

    def result(self) -> tuple[dict[str, Any], str]:
        """Wait for the process; return the parsed report and the console output.

        Raises
        ------
        RuntimeError
            If ``kicad-cli`` failed or wrote no report.
        """
        out, err = self.process.communicate()
        if self.process.returncode != 0 or not self.output.is_file():
            raise RuntimeError(f"kicad-cli pcb drc failed with exit code {self.process.returncode}: "
                               f"{(err or out).strip()[-500:]}")
        return json.loads(self.output.read_text(encoding="utf-8")), out + err

    def cancel(self) -> None:
        """Stop the process and wait for it, so that its files can be removed."""
        self.process.kill()
        self.process.communicate()


def start(cli: Path, board: Path, output: Path, *, refill: bool, parity: bool) -> Job:
    """Start DRC of a saved board in the background; the board file is never written."""
    args = [str(cli), "pcb", "drc", "--severity-all", "--format", "json", "-o", str(output)]
    args += ["--refill-zones"] if refill else []
    args += ["--schematic-parity"] if parity else []
    process = subprocess.Popen([*args, str(board)], stdout=subprocess.PIPE, stderr=subprocess.PIPE,
                               text=True, encoding="utf-8", errors="replace")
    return Job(process, output)


@dataclass(frozen=True)
class Violation:
    """One DRC result: its type, severity, message, the items it names and the first item's position."""

    type: str
    severity: str
    description: str
    items: tuple[str, ...]
    x: float
    y: float
    excluded: bool = False
    comment: str = ""

    @classmethod
    def read(cls, entry: dict[str, Any]) -> Violation:
        """Return a violation from one entry of a ``kicad-cli`` JSON report."""
        items = entry.get("items", [])
        pos = items[0].get("pos", {}) if items else {}
        return cls(
            str(entry.get("type", "")), str(entry.get("severity", "")), str(entry.get("description", "")),
            tuple(str(i.get("description", "")) for i in items), float(pos.get("x", 0.0)), float(pos.get("y", 0.0)),
            bool(entry.get("excluded", False)), str(entry.get("comment", "")),
        )

    def text(self) -> str:
        """Return a one-line description with the items and the position."""
        return f"{self.type} {self.severity}: {self.description} [{'; '.join(self.items)}] at ({self.x:.2f}, {self.y:.2f})"


def fails_at(violation: Violation, stage: str) -> bool:
    """Return whether a violation fails the check at a stage."""
    if violation.severity != "error":
        return False
    if stage == "placement":
        return violation.type in PLACEMENT_TYPES or any("Edge.Cuts" in item for item in violation.items)
    return True


@dataclass(frozen=True)
class Digest:
    """The DRC results that matter at a stage.

    ``violations`` excludes violations the project excluded, which are in
    ``excluded``. ``parity_checked`` is False when ``kicad-cli`` found no
    annotated schematic and skipped the parity test.
    """

    stage: str
    violations: tuple[Violation, ...]
    excluded: tuple[Violation, ...]
    unconnected: tuple[Violation, ...]
    parity: tuple[Violation, ...]
    parity_checked: bool
    ignored_checks: tuple[str, ...]
    seconds: float

    @property
    def failing(self) -> list[Violation]:
        """Return the violations, unconnected items and parity issues that fail at this stage."""
        failing = [v for v in self.violations if fails_at(v, self.stage)]
        if self.stage != "placement":
            failing += self.unconnected
        return failing + list(self.parity)

    @property
    def passed(self) -> bool:
        """Return whether nothing fails at this stage."""
        return not self.failing


def digest(report: dict[str, Any], console: str, stage: str, seconds: float) -> Digest:
    """Return the digest of a ``kicad-cli`` JSON report for a stage."""
    violations = [Violation.read(v) for v in report.get("violations", [])]
    return Digest(
        stage,
        tuple(v for v in violations if not v.excluded),
        tuple(v for v in violations if v.excluded),
        tuple(Violation.read(v) for v in report.get("unconnected_items", [])),
        tuple(Violation.read(v) for v in report.get("schematic_parity", [])),
        PARITY_SKIPPED not in console,
        tuple(str(c.get("key", c)) if isinstance(c, dict) else str(c) for c in report.get("ignored_checks", [])),
        seconds,
    )


def _counts(violations: Sequence[Violation]) -> str:
    """Return counts per type and severity, such as ``clearance 3 error, lib_footprint_issues 90 warning``."""
    counts = Counter((v.type, v.severity) for v in violations)
    return ", ".join(f"{kind} {n} {severity}" for (kind, severity), n in sorted(counts.items()))


def format_text(result: Digest) -> list[str]:
    """Return the DRC digest as report lines."""
    failing = result.failing
    others = [v for v in result.violations if not fails_at(v, result.stage)]
    unconnected = f"{len(result.unconnected)} unconnected"
    if result.stage == "placement" and result.unconnected:
        unconnected += " (expected before routing)"
    parity = f"{len(result.parity)} parity issues" if result.parity_checked else "parity not checked: no annotated schematic"
    verdict = "passed" if result.passed else f"failed, {len(failing)} failing"
    lines = [f"DRC {result.stage}: {verdict}; {unconnected}, {parity} ({result.seconds:.1f} s)"]
    if failing:
        shown = f"first {FAILING_LIMIT} of {len(failing)}" if len(failing) > FAILING_LIMIT else str(len(failing))
        lines.append(f"  Failing ({shown}):")
        lines += [f"    {v.text()}" for v in failing[:FAILING_LIMIT]]
    if others:
        lines.append(f"  Counted, not failing: {_counts(others)}")
    lines.append(f"  Ignored checks: {', '.join(result.ignored_checks) or 'none'}")
    if result.excluded:
        reasonless = sum(not v.comment.strip() for v in result.excluded)
        note = f"; {reasonless} without a reason" if reasonless else ""
        lines.append(f"  Exclusions: {_counts(result.excluded)}{note}")
    else:
        lines.append("  Exclusions: none")
    return lines


def to_json(result: Digest) -> dict[str, Any]:
    """Return the DRC digest as a JSON-ready dict."""
    def entries(violations: Sequence[Violation]) -> list[dict[str, Any]]:
        return [{"type": v.type, "severity": v.severity, "description": v.description, "items": list(v.items),
                 "x": v.x, "y": v.y, **({"comment": v.comment} if v.excluded else {})} for v in violations]
    return {
        "stage": result.stage, "passed": result.passed, "seconds": round(result.seconds, 2),
        "failing": entries(result.failing),
        "counted": dict(Counter(f"{v.type} {v.severity}" for v in result.violations if not fails_at(v, result.stage))),
        "unconnected": len(result.unconnected),
        "parity": entries(result.parity) if result.parity_checked else None,
        "ignored_checks": list(result.ignored_checks), "exclusions": entries(result.excluded),
    }


@dataclass(frozen=True)
class RulesStatus:
    """Whether the project's custom rule file loads: ``none``, ``loaded`` or ``not loaded``.

    ``checked`` says when the canary rule last proved it for this file's
    content.
    """

    path: Path | None
    status: str
    checked: str = ""

    def text(self) -> str:
        """Return the report line about the custom rules."""
        if self.status == "none":
            return "Custom rules: none; DRC checks the board setup and net classes only"
        if self.status == "loaded":
            return f"Custom rules: loaded; the canary rule fired for this rule file on {self.checked}"
        return (f"Custom rules: NOT LOADED; KiCad ignores {self.path} as a whole, so DRC ran without it. "
                "Compare each constraint with the argument forms in the kicad-pcb skill's references/kicad-rules.md, "
                "or use Board Setup > Custom Rules > Check Rule Syntax")


class CanaryCheck:
    """Prove that the project's custom rule file loads, on a throwaway copy of the project.

    The copy holds the board, its project file and the rule file with a
    canary rule appended that always fires. If DRC of the copy reports the
    canary, KiCad loaded the file. The result is cached per rule-file
    content and ``kicad-cli`` installation, so the check repeats only after
    the rule file or KiCad changes.
    """

    def __init__(self, cli: Path, board: Path) -> None:
        """Start the canary DRC when the rule file is new or changed; otherwise use the cached result."""
        self.rules = board.with_suffix(".kicad_dru")
        self.job: Job | None = None
        self.folder: tempfile.TemporaryDirectory[str] | None = None
        self.cached: RulesStatus | None = None
        if not self.rules.is_file():
            self.cached = RulesStatus(None, "none")
            return
        installed = f"{cli.resolve()}|{cli.stat().st_mtime_ns}|".encode()
        self.digest = hashlib.sha256(installed + self.rules.read_bytes()).hexdigest()
        known = _canary_cache().get(self.digest)
        if known:
            self.cached = RulesStatus(self.rules, known["status"], known["checked"])
            return
        self.folder = tempfile.TemporaryDirectory(prefix="pcblint-canary-")
        copy = Path(self.folder.name)
        shutil.copy2(board, copy / board.name)
        project = board.with_suffix(".kicad_pro")
        if project.is_file():
            shutil.copy2(project, copy / project.name)
        text = self.rules.read_text(encoding="utf-8")
        (copy / self.rules.name).write_text(text.rstrip() + "\n" + CANARY_RULE, encoding="utf-8")
        self.job = start(cli, copy / board.name, copy / "canary.json", refill=False, parity=False)

    def cancel(self) -> None:
        """Stop a running canary DRC and remove the copy."""
        if self.job is not None:
            self.job.cancel()
        if self.folder is not None:
            self.folder.cleanup()

    def result(self) -> RulesStatus:
        """Return whether the rule file loads, waiting for the canary DRC if one runs."""
        if self.cached is not None:
            return self.cached
        if self.job is None or self.folder is None:
            raise RuntimeError("the canary check was not started")
        try:
            report, _ = self.job.result()
        finally:
            self.folder.cleanup()
        fired = any(CANARY_NAME in str(v.get("description", "")) for v in report.get("violations", []))
        status = RulesStatus(self.rules, "loaded" if fired else "not loaded",
                             datetime.now(UTC).date().isoformat())
        cache = _canary_cache()
        cache[self.digest] = {"status": status.status, "checked": status.checked}
        _canary_cache_path().parent.mkdir(parents=True, exist_ok=True)
        _canary_cache_path().write_text(json.dumps(cache, indent=1), encoding="utf-8")
        return status


def _canary_cache_path() -> Path:
    """Return the file that caches canary results by rule-file hash."""
    return cache_dir() / "canary.json"


def _canary_cache() -> dict[str, dict[str, str]]:
    """Return the cached canary results, or an empty dict when there are none or the file is unreadable."""
    try:
        data = json.loads(_canary_cache_path().read_text(encoding="utf-8"))
    except (OSError, ValueError):
        return {}
    return data if isinstance(data, dict) else {}
