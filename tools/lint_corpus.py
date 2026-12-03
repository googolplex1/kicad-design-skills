"""Lint every board of a local corpus and compare the findings per rule with the previous run.

Run it with KiCad 10's bundled Python, from the repository root::

    "<KiCad>/bin/python.exe" -I tools/lint_corpus.py [CORPUS] [--stage placement|routing|release]
        [--pattern GLOB] [--out FOLDER]

The corpus is a folder of KiCad projects, by default ``.scratch``, which Git
ignores. Each run writes a snapshot with the findings of every board to
``--out``, by default ``CORPUS/corpus-runs``, and prints the change in
findings per rule and per board since the last snapshot of the same corpus,
pattern and stage there. Snapshots name the boards, so they stay out of the
repository. Boards whose file content equals an earlier board's are skipped
as copies, and so are the labelling tool's working copies in
``CORPUS/labels``.

``--pattern`` selects the boards, relative to the corpus. For the agents'
submitted boards in a pcb_bench checkout, for example::

    tools/lint_corpus.py C:/path/pcb_bench/runs --pattern "*/cases/*/work/case/project/*.kicad_pcb"
        --out .scratch/bench-runs

The runner only reads the corpus.

Exit 0 when every board was linted, 2 when a board could not be loaded.
The linter's own exit codes do not apply: findings are the point here.
"""

from __future__ import annotations

import argparse
from collections import Counter
from collections.abc import Sequence
from dataclasses import asdict, dataclass, field
from datetime import datetime
import hashlib
import json
from pathlib import Path
import subprocess
import sys
import time
from typing import Any

REPO = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(REPO / "kicad-pcb/scripts"))

from pcblint import kicad_backend
from pcblint.model import Config
from pcblint.rules import STAGES, lint

VERSION = 1
CHANGED_BOARD_LIMIT = 15
LABEL_FOLDER = "labels"  # tools/label_findings.py keeps working copies of boards there
DEFAULT_PATTERN = "**/*.kicad_pcb"
DEFAULT_CORPUS = (REPO / ".scratch").resolve().as_posix()


@dataclass
class BoardRun:
    """One board's result: its findings, or the error that stopped it.

    ``empty`` boards have no footprints. For tools that draw the findings,
    ``bottom`` lists the references of parts on the bottom side, ``places``
    maps the references that findings name to their positions (x, y) in mm,
    and ``outline`` holds the board outline's box (x0, y0, x1, y1) in mm, or
    None without an outline.
    """

    seconds: float = 0.0
    load_seconds: float = 0.0
    unrouted: int | None = None
    counts: dict[str, int] = field(default_factory=dict)
    findings: list[dict[str, Any]] = field(default_factory=list)
    error: str | None = None
    empty: bool = False
    bottom: list[str] = field(default_factory=list)
    places: dict[str, list[float]] = field(default_factory=dict)
    outline: list[float] | None = None


def find_boards(corpus: Path, skip: Sequence[Path], pattern: str = DEFAULT_PATTERN) -> tuple[list[Path], list[Path]]:
    """Return the corpus boards in path order and the copies left out because an earlier board has their content.

    Boards are the files matching ``pattern`` under the corpus. Those under
    the ``skip`` folders and in KiCad's backup folders are left out.
    """
    boards: list[Path] = []
    copies: list[Path] = []
    seen: set[str] = set()
    for path in sorted(corpus.glob(pattern)):
        if any(folder in path.parents for folder in skip) or any(part.endswith("-backups") for part in path.parts):
            continue
        digest = hashlib.sha256(path.read_bytes()).hexdigest()
        (copies if digest in seen else boards).append(path)
        seen.add(digest)
    return boards, copies


def run_board(path: Path, stage: str) -> BoardRun:
    """Load one board with KiCad and lint it with the default configuration."""
    start = time.perf_counter()
    try:
        board = kicad_backend.load_board(path, refill=stage != "placement")
        loaded = time.perf_counter() - start
        if not board.footprints:
            return BoardRun(loaded, loaded, empty=True)
        result = lint(board, Config(), stage)
    except Exception as error:  # noqa: BLE001 - one bad board must not stop the corpus run
        return BoardRun(seconds=time.perf_counter() - start, error=f"{type(error).__name__}: {error}")
    findings = [asdict(f) for f in result.findings]
    xs = [x for polygon in board.outline for x, _ in polygon]
    ys = [y for polygon in board.outline for _, y in polygon]
    named = {subject for f in result.findings for subject in f.subjects}
    return BoardRun(time.perf_counter() - start, loaded, board.unrouted,
                    dict(sorted(Counter(f["rule"] for f in findings).items())), findings,
                    bottom=sorted(fp.ref for fp in board.footprints if fp.side == "B"),
                    places={fp.ref: [round(fp.x, 4), round(fp.y, 4)] for fp in board.footprints if fp.ref in named},
                    outline=[min(xs), min(ys), max(xs), max(ys)] if xs else None)


def commit() -> str:
    """Return the short commit hash of the linter, marked ``-dirty`` when its scripts have uncommitted changes."""
    try:
        head = subprocess.run(["git", "-C", str(REPO), "rev-parse", "--short", "HEAD"],
                              capture_output=True, text=True, check=True).stdout.strip()
        dirty = subprocess.run(["git", "-C", str(REPO), "status", "--porcelain", "--", "kicad-pcb/scripts"],
                               capture_output=True, text=True, check=True).stdout.strip()
    except (OSError, subprocess.CalledProcessError):
        return "unknown"
    return head + ("-dirty" if dirty else "")


def previous_snapshot(folder: Path, stage: str, corpus: str, pattern: str) -> dict[str, Any] | None:
    """Return the newest snapshot in the folder of the same stage, corpus and pattern, or None.

    Snapshots written before corpus and pattern were recorded count as the default corpus and pattern.
    """
    for path in sorted(folder.glob(f"*-{stage}.json"), reverse=True):
        try:
            data = json.loads(path.read_text(encoding="utf-8"))
        except (OSError, ValueError):
            continue
        if (isinstance(data, dict) and data.get("version") == VERSION
                and data.get("corpus", DEFAULT_CORPUS) == corpus and data.get("pattern", DEFAULT_PATTERN) == pattern):
            return data
    return None


def totals(boards: dict[str, Any]) -> Counter[str]:
    """Return the finding count per rule over all boards of a snapshot."""
    counts: Counter[str] = Counter()
    for entry in boards.values():
        counts.update(entry.get("counts", {}))
    return counts


def compare_lines(before: dict[str, Any] | None, after: dict[str, Any]) -> list[str]:
    """Return a table of findings per rule, before and now, and the boards whose counts changed."""
    now = totals(after["boards"])
    if before is None:
        return ["Rule    Now"] + [f"{rule:<7} {now[rule]:>4}" for rule in sorted(now)]
    old = totals(before["boards"])
    lines = [f"Compared with the run of {before['created']} ({before['commit']})", "Rule    Before   Now  Change"]
    for rule in sorted(old.keys() | now.keys()):
        change = now[rule] - old[rule]
        mark = f"{change:+d}" if change else ""
        lines.append(f"{rule:<7} {old[rule]:>6} {now[rule]:>5}  {mark}")
    changed = []
    for name, entry in after["boards"].items():
        prior = before["boards"].get(name)
        if prior is None:
            changed.append(f"  {name}: new in the corpus")
            continue
        a, b = Counter(prior.get("counts", {})), Counter(entry.get("counts", {}))
        moves = [f"{rule} {a[rule]} → {b[rule]}" for rule in sorted(a.keys() | b.keys()) if a[rule] != b[rule]]
        if moves:
            changed.append(f"  {name}: {', '.join(moves)}")
    if changed:
        lines.append(f"Boards with changed counts ({len(changed)}):")
        lines += changed[:CHANGED_BOARD_LIMIT]
        if len(changed) > CHANGED_BOARD_LIMIT:
            lines.append(f"  ... {len(changed) - CHANGED_BOARD_LIMIT} more; see the snapshot")
    else:
        lines.append("No board changed its counts.")
    return lines


def build_parser() -> argparse.ArgumentParser:
    """Return the argument parser."""
    parser = argparse.ArgumentParser(description="Lint a local board corpus and compare with the previous run.")
    parser.add_argument("corpus", type=Path, nargs="?", default=Path(DEFAULT_CORPUS),
                        help="folder searched for .kicad_pcb files (default: .scratch)")
    parser.add_argument("--stage", choices=STAGES, default="routing", help="linter stage (default: routing)")
    parser.add_argument("--pattern", default=DEFAULT_PATTERN,
                        help=f"boards to lint, as a glob relative to the corpus (default: {DEFAULT_PATTERN})")
    parser.add_argument("--out", type=Path, help="folder for snapshots (default: CORPUS/corpus-runs)")
    return parser


def main(argv: Sequence[str] | None = None) -> int:
    """Run the corpus and print the comparison; return 2 when a board failed, else 0."""
    args = build_parser().parse_args(argv)
    out = args.out or args.corpus / "corpus-runs"
    corpus = args.corpus.resolve().as_posix()
    boards, copies = find_boards(args.corpus, (out, args.corpus / LABEL_FOLDER), args.pattern)
    if not boards:
        print(f"error: no boards match {args.pattern} under {args.corpus}", file=sys.stderr)
        return 2
    before = previous_snapshot(out, args.stage, corpus, args.pattern)
    start = time.perf_counter()
    runs: dict[str, Any] = {}
    for path in boards:
        name = path.relative_to(args.corpus).as_posix()
        run = run_board(path, args.stage)
        status = run.error or ("empty board" if run.empty else f"{sum(run.counts.values())} findings")
        print(f"{name}: {status}, {run.seconds:.1f} s", flush=True)
        runs[name] = asdict(run)
    created = datetime.now().astimezone()
    snapshot = {
        "version": VERSION, "created": created.isoformat(timespec="seconds"), "commit": commit(),
        "corpus": corpus, "pattern": args.pattern,
        "stage": args.stage, "seconds": round(time.perf_counter() - start, 1),
        "copies": [p.relative_to(args.corpus).as_posix() for p in copies], "boards": runs,
    }
    out.mkdir(parents=True, exist_ok=True)
    path = out / f"{created:%Y%m%d-%H%M%S}-{args.stage}.json"
    path.write_text(json.dumps(snapshot, indent=1), encoding="utf-8")
    errors = [name for name, entry in runs.items() if entry["error"]]
    print(f"\nCorpus: {len(boards)} boards ({len(copies)} copies skipped), {args.stage} stage, "
          f"{snapshot['seconds']} s; snapshot {path}")
    print("\n".join(compare_lines(before, snapshot)))
    if errors:
        print(f"Boards that failed ({len(errors)}): {', '.join(errors)}")
    return 2 if errors else 0


if __name__ == "__main__":
    sys.exit(main())
