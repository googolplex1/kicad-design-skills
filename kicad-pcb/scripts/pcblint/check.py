"""The check command: the quick check runs the linter; the full check adds DRC beside it."""

from __future__ import annotations

import argparse
from collections.abc import Sequence
from dataclasses import dataclass
import json
from pathlib import Path
import tempfile
import time
from typing import Any

from . import cli, drc, report
from .rules import select


def build_parser() -> argparse.ArgumentParser:
    """Return the argument parser of the check command."""
    parser = argparse.ArgumentParser(
        description="Check a KiCad PCB: the quick check runs the linter; --full adds DRC and the canary rule check.")
    cli.add_lint_arguments(parser)
    mode = parser.add_mutually_exclusive_group()
    mode.add_argument("--full", action="store_true",
                      help="also run KiCad's DRC and prove that the custom rule file loads, beside the linter")
    mode.add_argument("--rules", action="store_true",
                      help="only prove that the custom rule file loads, with a canary rule on a copy; "
                           "run it after every change to the rule file")
    return parser


def run_rules(board: Path, kicad: Path | None = None) -> drc.RulesStatus:
    """Return whether the board's custom rule file loads, from the canary check or its cache.

    Raises
    ------
    FileNotFoundError
        If the board or ``kicad-cli`` is missing.
    """
    if not board.is_file():
        raise FileNotFoundError(f"board file not found: {board}")
    return drc.CanaryCheck(kicad or drc.find_kicad_cli(), board).result()


@dataclass(frozen=True)
class FullResult:
    """The results of a full check: the linter, DRC and the custom-rule canary."""

    outcome: report.Outcome
    digest: drc.Digest
    rules: drc.RulesStatus
    seconds: float

    def problems(self) -> list[str]:
        """Return a short phrase for each part of the check that failed."""
        problems = []
        if self.outcome.exit_code():
            every = self.outcome.strict or self.outcome.mode == "plain"
            warnings = self.outcome.warnings if every else self.outcome.new_warnings
            problems.append(f"linter {report.count(len(warnings), 'warning' if every else 'new warning')}")
        if not self.digest.passed:
            problems.append(f"DRC {len(self.digest.failing)} failing")
        if self.rules.status == "not loaded":
            problems.append("custom rules not loaded")
        return problems

    def exit_code(self) -> int:
        """Return 1 when any part failed, else 0."""
        return 1 if self.problems() else 0


def run_full(args: argparse.Namespace, loader: cli.Loader, kicad: Path | None = None) -> FullResult:
    """Run DRC and the canary check in the background while the linter runs, then collect all three."""
    start = time.perf_counter()
    if not args.board.is_file():
        raise FileNotFoundError(f"board file not found: {args.board}")
    kicad = kicad or drc.find_kicad_cli()
    with tempfile.TemporaryDirectory(prefix="pcblint-drc-") as folder:
        refill = args.stage != "placement" and not args.no_refill
        job = drc.start(kicad, args.board, Path(folder) / "drc.json", refill=refill, parity=True)
        canary = drc.CanaryCheck(kicad, args.board)
        try:
            outcome = cli.run_lint(args, loader)
        except BaseException:
            job.cancel()
            canary.cancel()
            raise
        data, console = job.result()
        digest = drc.digest(data, console, args.stage, time.perf_counter() - start)
        rules = canary.result()
    return FullResult(outcome, digest, rules, time.perf_counter() - start)


def format_text(result: FullResult, chosen: frozenset[str] | None, show_all: bool) -> str:
    """Return the full check's report: the linter's report, the DRC digest, the rule check and a verdict."""
    lines = [report.format_text(result.outcome, chosen, show_all), *drc.format_text(result.digest), result.rules.text()]
    problems = result.problems()
    stage = f"{result.outcome.stage}, strict" if result.outcome.strict else result.outcome.stage
    verdict = f"failed: {'; '.join(problems)}" if problems else "passed"
    lines.append(f"Full check ({stage}): {verdict} ({result.seconds:.1f} s, linter and DRC side by side)")
    return "\n".join(lines)


def to_json(result: FullResult) -> dict[str, Any]:
    """Return the full check's report as a JSON-ready dict."""
    return {
        "passed": not result.problems(), "problems": result.problems(), "seconds": round(result.seconds, 2),
        "lint": report.format_json(result.outcome), "drc": drc.to_json(result.digest),
        "custom_rules": {"path": str(result.rules.path) if result.rules.path else None,
                         "status": result.rules.status, "checked": result.rules.checked},
    }


def main(argv: Sequence[str] | None = None, loader: cli.Loader = cli._load_kicad) -> int:
    """Run the quick or full check from the command line and return the exit code.

    Exit 0: the check passed; 1: it failed; 2: invalid input, a missing tool
    or an error in the checker itself.
    """
    args = build_parser().parse_args(argv)
    if args.rules:
        try:
            status = run_rules(args.board)
        except Exception as error:  # noqa: BLE001 - every failure, a checker bug included, exits with 2
            return cli.handle_error(error)
        if args.format == "json":
            print(json.dumps({"path": str(status.path) if status.path else None, "status": status.status,
                              "checked": status.checked}, indent=1))
        else:
            print(status.text())
        return 1 if status.status == "not loaded" else 0
    if not args.full:
        return cli.main(argv, loader)
    try:
        result = run_full(args, loader)
    except Exception as error:  # noqa: BLE001 - every failure, a checker bug included, exits with 2
        return cli.handle_error(error)
    if args.format == "json":
        print(json.dumps(to_json(result), indent=1))
    else:
        print(format_text(result, select(args.select) if args.select else None, args.all))
    return result.exit_code()
