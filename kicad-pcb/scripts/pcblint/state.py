"""The stored set: the findings known for one board, which only shrinks by itself.

A finding is known when the stored set holds an entry with its rule and
subjects. Several findings can share a rule and subjects, such as two jogs
on one net and layer; positions then tell them apart. A fixed finding leaves
the set on the next run. A new finding joins it only with ``--accept``, or on
the first run for a board, when every finding is stored as known.
"""

from __future__ import annotations

from collections.abc import Iterable, Sequence
from dataclasses import dataclass
from datetime import UTC, datetime
import hashlib
import json
import os
from pathlib import Path

from .geometry import distance
from .model import Finding, Point

VERSION = 1

Key = tuple[str, ...]  # rule code, then subjects
Stored = dict[Key, list[Point]]


def key(finding: Finding) -> Key:
    """Return the identity of a finding: its rule and subjects, without its position."""
    return (finding.rule, *finding.subjects)


def cache_dir() -> Path:
    """Return the folder that holds stored sets: the user's local cache, under ``pcblint``."""
    if os.name == "nt":
        base = os.environ.get("LOCALAPPDATA") or str(Path.home() / "AppData" / "Local")
    else:
        base = os.environ.get("XDG_CACHE_HOME") or str(Path.home() / ".cache")
    return Path(base) / "pcblint"


def default_path(board: Path) -> Path:
    """Return the stored-set file of a board, named after the board and a hash of its full path."""
    resolved = board.resolve()
    digest = hashlib.sha256(os.path.normcase(str(resolved)).encode("utf-8")).hexdigest()[:12]
    return cache_dir() / f"{resolved.stem}-{digest}.json"


def load(path: Path) -> Stored | None:
    """Return the stored set in ``path``, or None when the file does not exist.

    Raises
    ------
    ValueError
        If the file is not a stored set of this version.
    """
    if not path.is_file():
        return None
    data = json.loads(path.read_text(encoding="utf-8"))
    if not isinstance(data, dict) or data.get("version") != VERSION:
        raise ValueError(f"{path} is not a pcblint stored set of version {VERSION}; delete it to start again")
    return {
        (entry["rule"], *entry["subjects"]): [(float(x), float(y)) for x, y in entry["at"]]
        for entry in data["findings"]
    }


def save(path: Path, board: Path, stored: Stored) -> None:
    """Write the stored set to ``path``, replacing the file in one step."""
    entries = [
        {"rule": k[0], "subjects": list(k[1:]), "at": [[round(x, 3), round(y, 3)] for x, y in points]}
        for k, points in sorted(stored.items())
    ]
    data = {"version": VERSION, "board": str(board.resolve()),
            "updated": datetime.now(UTC).isoformat(timespec="seconds"), "findings": entries}
    path.parent.mkdir(parents=True, exist_ok=True)
    temporary = path.with_suffix(".tmp")
    temporary.write_text(json.dumps(data, indent=1), encoding="utf-8")
    temporary.replace(path)


def stored_from(findings: Iterable[Finding]) -> Stored:
    """Return a stored set that holds exactly these findings."""
    stored: Stored = {}
    for f in findings:
        stored.setdefault(key(f), []).append((f.x, f.y))
    return stored


@dataclass(frozen=True)
class Change:
    """A comparison of the current findings with the stored set.

    ``new`` and ``known`` partition the current findings of the evaluated
    rules. ``fixed`` lists stored entries that no current finding matches.
    ``kept`` is the stored set after the run: it keeps the entries of rules
    that did not run, and the known findings at their current positions.
    """

    new: tuple[Finding, ...]
    known: tuple[Finding, ...]
    fixed: tuple[tuple[Key, Point], ...]
    kept: Stored


def compare(stored: Stored, findings: Sequence[Finding], evaluated: frozenset[str]) -> Change:
    """Match the current findings to the stored set, key by key, nearest positions first."""
    groups: dict[Key, list[Finding]] = {}
    for f in findings:
        groups.setdefault(key(f), []).append(f)
    new: list[Finding] = []
    known: list[Finding] = []
    fixed: list[tuple[Key, Point]] = []
    kept: Stored = {k: list(points) for k, points in stored.items() if k[0] not in evaluated}
    for k in sorted(set(groups) | {k for k in stored if k[0] in evaluated}):
        current = groups.get(k, [])
        positions = stored.get(k, [])
        pairs = sorted((distance(f.x, f.y, *p), i, j) for i, f in enumerate(current) for j, p in enumerate(positions))
        matched: dict[int, int] = {}
        for _, i, j in pairs:
            if i not in matched and j not in matched.values():
                matched[i] = j
        known += [current[i] for i in sorted(matched)]
        new += [f for i, f in enumerate(current) if i not in matched]
        fixed += [(k, p) for j, p in enumerate(positions) if j not in matched.values()]
        if matched:
            kept[k] = [(current[i].x, current[i].y) for i in sorted(matched)]
    return Change(tuple(new), tuple(known), tuple(fixed), kept)
