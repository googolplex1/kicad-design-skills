"""Compare candidate layouts on copies of a board, measured like the quick check, in one table.

Neither the board nor its stored set is written: each candidate is a copy in
a ``candidates`` folder beside the board, and its findings are compared with
the board's stored set without saving it.
"""

from __future__ import annotations

from collections.abc import Callable, Iterable, Sequence
import contextlib
from dataclasses import dataclass, field
import io
from pathlib import Path
import re
import shutil
from typing import Any

from .layout import Layout, natural
from .tables import columns

FOLDER = "candidates"
COPIED = (".kicad_pro", ".kicad_dru")  # net classes and custom rules travel with each copy


@dataclass
class Measures:
    """What the table shows for one board: the current one or a candidate.

    ``groups`` maps each block, and ``(between blocks)`` or ``(no block)``,
    to its ratsnest length in mm and its crossings. ``failed`` holds the
    error of a candidate that could not be built; the other fields are then
    empty.
    """

    label: str
    path: Path
    overlaps: int = 0
    outside: int = 0
    new_warnings: int = 0
    fixed: int = 0
    unrouted: int = 0
    unrouted_inside: int = 0
    ratsnest_mm: float = 0.0
    crossings: int = 0
    groups: dict[str, tuple[float, int]] = field(default_factory=dict)
    failed: str = ""


def measure(path: Path, label: str, board: Path, stage: str, config: Path | None) -> Measures:
    """Measure one board file as the quick check would, against the stored set of ``board``.

    The stored set is read, never written. Overlaps, parts off the board and
    unrouted connections inside blocks come from the layout helper; warnings,
    ratsnest numbers and unrouted connections from the linter.
    """
    from pcblint import kicad_backend, placement, state
    from pcblint.cli import load_config
    from pcblint.rules import lint

    layout = Layout(path)
    settings = load_config(config)
    linted = kicad_backend.load_board(path, refill=stage != "placement")
    result = lint(linted, settings, stage)
    metrics = placement.placement_metrics(linted, settings)
    stored = state.load(state.default_path(board)) or {}
    change = state.compare(stored, result.findings, result.evaluated)
    return Measures(
        label, path, len(layout.overlaps()), len(layout.outside()),
        sum(1 for f in change.new if f.severity == "warning"), len(change.fixed),
        int(metrics["unrouted_connections"]), sum(layout.unrouted_inside().values()),
        float(metrics["ratsnest_length_mm"]), int(metrics["ratsnest_crossings"]),
        {name: (float(entry["length_mm"]), int(entry["crossings"])) for name, entry in metrics["per_block"].items()},
    )


def table(board: str | Path, candidates: Iterable[tuple[str, Path] | Measures], stage: str = "placement",
          config: str | Path | None = None) -> str:
    """Return the comparison table: one column for the board as it is, one per candidate.

    Parameters
    ----------
    board
        The board whose stored set the candidates are measured against.
    candidates
        Labels with the paths of board files, or measures already taken,
        such as a failed build.
    stage
        The check stage, as in the check command; ``placement`` does not
        refill zones.
    config
        The linter's TOML configuration, as given to the check command.
        Without it, the ``pcblint.toml`` beside the board, as the check
        command finds it.
    """
    from pcblint import state
    from pcblint.cli import find_config
    from pcblint.rules import STAGES

    board = Path(board)
    if stage not in STAGES:
        raise ValueError(f"unknown stage {stage!r}; use one of {', '.join(STAGES)}")
    settings = Path(config) if config is not None else find_config(board)
    found = [measure(board, "current", board, stage, settings)]
    for entry in candidates:
        found.append(entry if isinstance(entry, Measures) else measure(entry[1], entry[0], board, stage, settings))
    known = state.load(state.default_path(board)) is not None
    head = (f"Candidates for {board.name}, {stage} stage, compared with its stored set" if known else
            f"Candidates for {board.name}, {stage} stage. It has no stored set yet, so every warning counts as "
            "new; run the check command on the board first")
    rows: list[tuple[str, ...]] = [("", *(m.label for m in found))]

    def row(name: str, cell: Callable[[Measures], str]) -> None:
        rows.append((name, *("failed" if m.failed else cell(m) for m in found)))

    row("overlapping pairs", lambda m: str(m.overlaps))
    row("parts off the board", lambda m: str(m.outside))
    row("new warnings", lambda m: str(m.new_warnings))
    row("fixed findings", lambda m: str(m.fixed))
    row("unrouted connections", lambda m: str(m.unrouted))
    row("unrouted inside blocks", lambda m: str(m.unrouted_inside))
    row("ratsnest mm", lambda m: f"{m.ratsnest_mm:.1f}")
    row("ratsnest crossings", lambda m: str(m.crossings))
    def group(name: str) -> Callable[[Measures], str]:
        return lambda m: "-" if name not in m.groups else f"{m.groups[name][0]:.1f}, {m.groups[name][1]}"

    names = {name for m in found for name in m.groups}
    for name in sorted(names, key=lambda n: (n.startswith("("), natural(n))):
        row(f"{name}: mm, crossings", group(name))
    lines = [head, columns(rows)]
    lines += [f"{m.label} failed: {m.failed}" for m in found if m.failed]
    lines.append("Files: " + ", ".join(_shown(m.path, board.parent) for m in found[1:]))
    return "\n".join(lines)


def _shown(path: Path, folder: Path) -> str:
    """Return a path relative to ``folder`` when it lies inside it, and in full otherwise."""
    try:
        return path.resolve().relative_to(folder.resolve()).as_posix()
    except ValueError:
        return str(path)


def _slug(value: Any) -> str:
    """Return a value as text that is safe in a file name."""
    return re.sub(r"[^A-Za-z0-9._-]+", "_", str(value)).strip("_") or "_"


def compare(board: str | Path, build: Callable[..., object], *, stage: str = "placement",
            config: str | Path | None = None, move_locked: bool | Iterable[str] = False,
            **option: Sequence[Any]) -> str:
    """Build one candidate per value of one option on copies of the board, print the table and return it.

    ``build(layout, name=value)`` makes a candidate: ``layout`` holds a copy
    of the board in the ``candidates`` folder beside it, and ``name`` is the
    one keyword option given, such as ``buck_rotation=[0, 90, 180, 270]``.
    Each copy is saved after ``build`` returns. A value whose ``build``
    raises ValueError is listed as failed with the reason, and the others
    are still built. The board and its stored set are not written.
    """
    board = Path(board)
    if len(option) != 1:
        raise ValueError("compare takes one option with its values, such as rotation=[0, 90, 180, 270]")
    ((name, values),) = option.items()
    if isinstance(values, str) or not isinstance(values, Sequence) or not values:
        raise ValueError(f"{name} needs a list of values, such as {name}=[0, 90]")
    if not board.is_file():
        raise FileNotFoundError(f"board file not found: {board}")
    folder = board.parent / FOLDER
    targets = [folder / f"{board.stem}-{_slug(name)}-{_slug(value)}.kicad_pcb" for value in values]
    if len(set(targets)) != len(targets):
        raise ValueError(f"two values of {name} give the same file name; use distinct values")
    folder.mkdir(exist_ok=True)
    made: list[tuple[str, Path] | Measures] = []
    for value, target in zip(values, targets):
        label = f"{name}={value}"
        shutil.copyfile(board, target)
        for suffix in COPIED:
            if board.with_suffix(suffix).is_file():
                shutil.copyfile(board.with_suffix(suffix), target.with_suffix(suffix))
        try:
            layout = Layout(target, move_locked=move_locked)
            build(layout, **{name: value})
            with contextlib.redirect_stdout(io.StringIO()):
                layout.save()
        except ValueError as error:
            made.append(Measures(label, target, failed=str(error)))
            continue
        made.append((label, target))
    text = table(board, made, stage, config)
    print(text)
    return text
