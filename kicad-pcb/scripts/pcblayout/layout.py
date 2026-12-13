"""Place parts and draw tracks on a KiCad board from a short Python script.

A layout script creates one ``Layout``, calls its methods and saves::

    layout = Layout("board.kicad_pcb")
    buck = layout.block("buck", "U2", 37.4, 18.25, rotation=180)
    buck.place("C11", -3.3, 0, rotation=90)
    buck.beside("C14", "U2.4")
    buck.track("U2.8", (-1.5, 0.25), "C11.1", width=0.6)
    layout.save()

Positions come from KiCad itself, so a script never works out where a pad is
after a move or a rotation. All values are millimetres and degrees in KiCad's
board coordinates: x grows to the right and y grows downwards, so ``up`` is
towards smaller y. A positive rotation turns a part counter-clockwise as seen
from the front. A block measures positions from its anchor part instead, as
the part lies at rotation 0. A mistake raises ``ValueError`` before anything
is saved.
"""

from __future__ import annotations

from collections import Counter
from collections.abc import Iterable, Sequence
from dataclasses import dataclass
import fnmatch
import importlib
from itertools import pairwise
import math
from pathlib import Path
import re
from typing import Any

from .frame import Block, Frame
from .geometry import (Point, Rect, TURNS, chamfered, deduplicated, octilinear, on_path, same, segment_meets_box,
                       segments_cross, step, with_corners)

SIDES = ("front", "back")
EDGE_NAMES = {"top": "up", "bottom": "down"}  # at_edge() names edges either way
MIN_KICAD = 10
SHOWN_PROBLEMS = 20  # save() prints this many problems and counts the rest
SHOWN_UNROUTED = 10  # save() lists the unrouted connections when there are no more than this many
TENTING = {"both": (True, True), "front": (True, False), "back": (False, True), "none": (False, False)}
SAMPLE_MM = 0.25  # spacing of the points at which an unrouted line is tested against zone copper
KICAD_ZONE_CLEARANCE = 0.5  # mm; a new KiCad project's zone clearance, thermal gap and spoke width
ZONE_SETTINGS = ("clearance", "pads", "min_width", "thermal_gap", "spoke_width", "remove_islands")


@dataclass(frozen=True)
class PadInfo:
    """One pad as it is placed now: name such as ``U1.7``, net, centre and outline box in millimetres.

    ``drill`` is the diameter of its hole, the larger size of a slot, or 0
    for a pad without a hole.
    """

    name: str
    net: str
    x: float
    y: float
    box: Rect
    layers: tuple[str, ...]
    drill: float = 0.0

    @property
    def at(self) -> Point:
        """Return the pad centre as (x, y)."""
        return (self.x, self.y)


@dataclass(frozen=True)
class PartInfo:
    """One part as it is placed now.

    ``x`` and ``y`` are the footprint origin, ``side`` is ``front`` or
    ``back`` and ``box`` is the box around the courtyard. ``key`` names the
    part in the other methods: its reference, or its KiCad id when several
    parts share the reference, as unannotated mounting holes do. ``block``
    is the name of the block, a KiCad group, that holds the part, or empty.
    """

    ref: str
    key: str
    value: str
    footprint: str
    x: float
    y: float
    rotation: float
    side: str
    box: Rect
    pads: int
    locked: bool
    block: str = ""

    @property
    def width(self) -> float:
        """Return the courtyard size along x."""
        return self.box[2] - self.box[0]

    @property
    def height(self) -> float:
        """Return the courtyard size along y."""
        return self.box[3] - self.box[1]


@dataclass(frozen=True)
class Connection:
    """One unrouted connection: two pads of a net that no copper joins yet, as a ratsnest line shows it."""

    net: str
    first: str
    second: str
    start: Point
    end: Point

    @property
    def length(self) -> float:
        """Return the straight distance between the two pads."""
        return math.dist(self.start, self.end)


@dataclass
class _Run:
    """A run that ``track()`` drew and ``save()`` may cut corners of: its tracks, points, width, layer and net."""

    tracks: list[Any]
    points: list[Point]
    width: float
    layer: Any
    net: Any


def natural(key: str) -> tuple[str, int, str]:
    """Return a sort key that puts C2 before C10."""
    match = re.match(r"(\D*)(\d*)", key)
    assert match is not None
    return (match[1], int(match[2] or 0), key)


def _mm(value: Any) -> float:
    """Convert KiCad internal units (nanometres) to millimetres."""
    return float(value) / 1e6


def _rect(box: Any) -> Rect:
    """Convert a KiCad box to an (xmin, ymin, xmax, ymax) rectangle in mm."""
    return (_mm(box.GetLeft()), _mm(box.GetTop()), _mm(box.GetRight()), _mm(box.GetBottom()))


def _distance_to_segment(point: Point, start: Point, end: Point) -> float:
    """Return the distance from a point to the segment between ``start`` and ``end``."""
    dx, dy = end[0] - start[0], end[1] - start[1]
    length = dx * dx + dy * dy
    t = 0.0 if length == 0 else max(0.0, min(1.0, ((point[0] - start[0]) * dx + (point[1] - start[1]) * dy) / length))
    return math.dist(point, (start[0] + t * dx, start[1] + t * dy))


def _pcbnew() -> Any:
    """Return KiCad's ``pcbnew`` module, or raise RuntimeError when it is older than KiCad 10."""
    import pcbnew  # type: ignore[import-not-found]

    major = str(pcbnew.Version()).split(".", 1)[0]
    if not major.isdigit() or int(major) < MIN_KICAD:
        raise RuntimeError(f"pcbnew {pcbnew.Version()} found; layout scripts need KiCad {MIN_KICAD} or later")
    return pcbnew


# Modules that KiCad's bundled Python provides on Windows but a system Python with pcbnew may lack, by package name.
PACKAGES = {"PIL": "Pillow", "numpy": "numpy"}


def require(purpose: str, *modules: str) -> None:
    """Raise RuntimeError, naming the purpose and the package, when one of the modules cannot be imported.

    Called before any work, so that a missing package is reported at once
    and not as a missing ``pcbnew``.
    """
    for module in modules:
        try:
            importlib.import_module(module)
        except ImportError:
            package = PACKAGES.get(module, module)
            raise RuntimeError(f"{purpose} needs {package}, which KiCad's bundled Python provides; run with that "
                               f"Python, or install {package} into this one") from None


def new_board(board: str | Path, copper_layers: int = 2, thickness: float = 1.6) -> Path:
    """Create an empty board with a copper layer count and a board thickness, and return its path.

    The board gets no stackup: KiCad 10's Python cannot set one, so set it
    in Board Setup when the fabrication needs it. KiCad writes a
    ``.kicad_pro`` beside the board when the folder has none, and keeps an
    existing one with the same name.

    Parameters
    ----------
    board
        Path of the new ``.kicad_pcb`` file. Name it after the project, as
        ``motor.kicad_pcb`` beside ``motor.kicad_pro``.
    copper_layers
        An even number of copper layers from 2 to 32.
    thickness
        The board thickness in mm.

    Raises
    ------
    FileExistsError
        When the board file exists already; this never overwrites a board.
    ValueError
        When the layer count or thickness is invalid, or the folder holds a
        project with another name.
    """
    path = Path(board)
    if path.suffix != ".kicad_pcb":
        raise ValueError(f"{path.name}: a board file ends in .kicad_pcb")
    if path.exists():
        raise FileExistsError(f"{path} exists already; new_board never overwrites a board")
    if copper_layers % 2 or not 2 <= copper_layers <= 32:
        raise ValueError(f"copper_layers is {copper_layers}; give an even number from 2 to 32")
    if thickness <= 0:
        raise ValueError(f"thickness is {thickness} mm; give the board thickness in mm")
    others = [pro.name for pro in path.parent.glob("*.kicad_pro") if pro.stem != path.stem]
    if others:
        raise ValueError(f"the folder holds the project {others[0]}; name the board "
                         f"{Path(others[0]).stem}.kicad_pcb so that KiCad opens them together")
    pcbnew = _pcbnew()
    created = pcbnew.NewBoard(str(path))
    created.SetCopperLayerCount(copper_layers)
    created.GetDesignSettings().SetBoardThickness(pcbnew.FromMM(thickness))
    if not pcbnew.SaveBoard(str(path), created, True):
        raise RuntimeError(f"KiCad could not write {path}")
    return path


class Layout:
    """A board that a script changes in memory and then saves.

    Parameters
    ----------
    board
        Path of the ``.kicad_pcb`` file.
    move_locked
        Which locked parts may be moved: ``True`` for all, or the keys of
        the parts, such as ``["H1"]``. By default moving one is an error,
        because a lock marks a fixed position.
    """

    def __init__(self, board: str | Path, move_locked: bool | Iterable[str] = False) -> None:
        """Load the board with KiCad's ``pcbnew`` module."""
        pcbnew = _pcbnew()
        self.path = Path(board)
        if not self.path.is_file():
            raise FileNotFoundError(f"board file not found: {self.path}")
        self._kicad: Any = pcbnew
        self._board: Any = pcbnew.LoadBoard(str(self.path))
        self._by_key: dict[str, list[Any]] = {}
        self._index()
        self._copper = {str(self._board.GetLayerName(lid)): lid for lid in self._board.GetEnabledLayers().CuStack()}
        self._blocks: dict[str, Block] = {}
        self._joined: dict[str, str] = {}  # part key -> the block this script added it to
        self._zone_defaults: dict[str, Any] = {}
        self._wide_zones: list[str] = []  # zones this script drew with KiCad's 0.5 mm default clearance
        self._runs: list[_Run] = []  # runs whose right-angle corners save() cuts
        self._positioned: set[str] = set()  # parts this script placed, moved or turned
        self._stale: list[str] = []  # beside() calls whose target part this script had not positioned
        if isinstance(move_locked, bool):
            self._move_locked, self._unlocked = move_locked, frozenset[str]()
        else:
            keys = [move_locked] if isinstance(move_locked, str) else list(move_locked)
            self._move_locked = False
            self._unlocked = frozenset(str(self._find(key).m_Uuid.AsString()) for key in keys)

    # Looking things up

    def _index(self) -> None:
        """Index the board's footprints by reference and by KiCad id, after loading or adding parts."""
        self._by_key = {}
        for fp in self._board.GetFootprints():
            self._by_key.setdefault(str(fp.GetReference()), []).append(fp)
            self._by_key[str(fp.m_Uuid.AsString())] = [fp]

    def _find(self, key: str) -> Any:
        """Return the footprint with a reference or KiCad id, or raise ValueError."""
        found = self._by_key.get(key, [])
        if len(found) == 1:
            return found[0]
        if not found:
            raise ValueError(f"no part {key!r} on the board")
        ids = ", ".join(str(fp.m_Uuid.AsString()) for fp in found)
        raise ValueError(f"{len(found)} parts share the reference {key!r}; name one by its id instead: {ids}")

    def _key_of(self, fp: Any) -> str:
        """Return the key that names a footprint: its reference, or its id when the reference is shared."""
        ref = str(fp.GetReference())
        return ref if len(self._by_key[ref]) == 1 else str(fp.m_Uuid.AsString())

    def _point(self, x: float, y: float) -> Any:
        """Return a KiCad point from millimetres."""
        return self._kicad.VECTOR2I(self._kicad.FromMM(float(x)), self._kicad.FromMM(float(y)))

    def _courtyard(self, fp: Any) -> Any | None:
        """Return the courtyard polygons on the part's side, or None when it has none."""
        polygons = fp.GetCourtyard(self._kicad.B_CrtYd if fp.IsFlipped() else self._kicad.F_CrtYd)
        return polygons if polygons.OutlineCount() else None

    def _box(self, fp: Any) -> Rect:
        """Return the box around the courtyard, or around the footprint without texts when it has none."""
        polygons = self._courtyard(fp)
        return _rect(polygons.BBox() if polygons is not None else fp.GetBoundingBox(False, False))

    def _pad_labels(self, fp: Any) -> list[tuple[str, Any]]:
        """Return each pad of a footprint with its label, the part of its name after the dot.

        The label is the pad number. When several pads share a number, as a
        connector's shield pads do, each label adds ``#1``, ``#2`` ... in the
        footprint's order, so that every name the helper prints names one pad.
        """
        pads = list(fp.Pads())
        shared = Counter(str(pad.GetNumber()) for pad in pads)
        seen: Counter[str] = Counter()
        labels = []
        for pad in pads:
            number = str(pad.GetNumber())
            seen[number] += 1
            labels.append((f"{number}#{seen[number]}" if shared[number] > 1 else number, pad))
        return labels

    def _pad_info(self, fp: Any, pad: Any, label: str) -> PadInfo:
        """Describe one pad of a footprint."""
        layers = tuple(name for name, lid in self._copper.items() if pad.IsOnLayer(lid))
        at = pad.GetPosition()
        drill = pad.GetDrillSize() if pad.HasHole() else None
        return PadInfo(f"{self._key_of(fp)}.{label}", str(pad.GetNetname()), _mm(at.x), _mm(at.y),
                       _rect(pad.GetBoundingBox()), layers, max(_mm(drill.x), _mm(drill.y)) if drill else 0.0)

    def _pad(self, name: str) -> tuple[Any, Any, str]:
        """Return the footprint, pad and label of a name such as ``U1.7`` or ``J2.1#2``, or raise ValueError."""
        key, dot, label = name.partition(".")
        if not dot or not label:
            raise ValueError(f"{name!r} is not a pad name; write PART.PAD, such as U1.7")
        fp = self._find(key)
        labels = self._pad_labels(fp)
        found = [pad for own, pad in labels if own == label]
        if found:
            return fp, found[0], label
        shared = [(own, pad) for own, pad in labels if str(pad.GetNumber()) == label]
        if shared:
            places = ", ".join(f"{key}.{own} at ({_mm(pad.GetPosition().x):.3f}, {_mm(pad.GetPosition().y):.3f})"
                               for own, pad in shared)
            raise ValueError(f"{key} has {len(shared)} pads numbered {label!r}; name one of them: {places}")
        numbers = sorted({str(pad.GetNumber()) for pad in fp.Pads()})
        raise ValueError(f"{key} has no pad {label!r}; its pads are {', '.join(numbers)}")

    def _net(self, name: str) -> Any:
        """Return the net with a name, or raise ValueError; a script cannot create nets."""
        net = self._board.FindNet(name)
        if net is None:
            raise ValueError(f"no net {name!r} on the board")
        return net

    def _netclass(self, net: Any) -> Any:
        """Return the net class KiCad applies to a net: assigned or matched by a pattern, else Default.

        ``GetAllNetClasses()`` keys the project's own classes by ``wxString``
        in KiCad 10.0.7, so a lookup by a Python string finds only Default.
        """
        return self._board.GetDesignSettings().m_NetSettings.GetEffectiveNetClass(str(net.GetNetname()))

    @property
    def copper_layers(self) -> list[str]:
        """Return the names of the board's copper layers, from front to back."""
        return list(self._copper)

    def _outline(self) -> Any | None:
        """Return the board outline polygons, or None when the board has no edge cuts yet.

        Without edge cuts KiCad hands back a box around all items instead,
        which is not an outline.
        """
        edge = self._kicad.Edge_Cuts
        if not any(item.GetLayer() == edge for item in self._board.GetDrawings()) and not any(
                item.GetLayer() == edge for fp in self._board.GetFootprints() for item in fp.GraphicalItems()):
            return None
        outline = self._kicad.SHAPE_POLY_SET()
        self._board.GetBoardPolygonOutlines(outline, True)
        return outline if outline.OutlineCount() else None

    def board_box(self) -> Rect | None:
        """Return the box around the board outline, or None when the board has no outline yet."""
        outline = self._outline()
        return _rect(outline.BBox()) if outline is not None else None

    def board_area(self) -> float | None:
        """Return the area inside the board outline in mm², without its cut-outs, or None without an outline."""
        outline = self._outline()
        return float(outline.Area()) / 1e12 if outline is not None else None

    def courtyard_area(self, key: str) -> float:
        """Return the area of a part's courtyard in mm².

        A footprint without a courtyard counts with the box around it, unless
        it has no pads either: a logo or other graphic takes no part area.
        """
        fp = self._find(key)
        polygons = self._courtyard(fp)
        if polygons is not None:
            return float(polygons.Area()) / 1e12
        if not len(fp.Pads()):
            return 0.0
        box = self._box(fp)
        return (box[2] - box[0]) * (box[3] - box[1])

    def part(self, key: str) -> PartInfo:
        """Return where a part is now, with its courtyard box and its block."""
        fp = self._find(key)
        group = fp.GetParentGroup()
        return PartInfo(str(fp.GetReference()), self._key_of(fp), str(fp.GetValue()),
                        str(fp.GetFPID().GetLibItemName()), _mm(fp.GetPosition().x), _mm(fp.GetPosition().y),
                        float(fp.GetOrientationDegrees()) % 360, "back" if fp.IsFlipped() else "front",
                        self._box(fp), len(fp.Pads()), bool(fp.IsLocked()),
                        str(group.GetName()) if group is not None else "")

    def parts(self) -> list[PartInfo]:
        """Return all parts in the board's order."""
        return [self.part(str(fp.m_Uuid.AsString())) for fp in self._board.GetFootprints()]

    def pad(self, name: str) -> PadInfo:
        """Return where a pad such as ``U1.7`` is now, and its net."""
        fp, pad, label = self._pad(name)
        return self._pad_info(fp, pad, label)

    def pads(self, key: str) -> list[PadInfo]:
        """Return all pads of a part, named so that the other calls accept the names."""
        fp = self._find(key)
        return [self._pad_info(fp, pad, label) for label, pad in self._pad_labels(fp)]

    def own_frame(self, key: str) -> tuple[Rect, list[Point]]:
        """Return a part's shape as it lies at rotation 0, measured from its origin.

        The first value is the courtyard box and the second the pad centres,
        in the order of ``pads(key)``. They show which side of a part its
        body or its opening is on, for the ``facing`` of ``at_edge``. The
        part itself stays as it is.
        """
        fp = self._find(key)
        rotation = fp.GetOrientationDegrees()
        fp.SetOrientationDegrees(0.0)
        x, y = _mm(fp.GetPosition().x), _mm(fp.GetPosition().y)
        box = self._box(fp)
        offsets = [(_mm(pad.GetPosition().x) - x, _mm(pad.GetPosition().y) - y) for pad in fp.Pads()]
        fp.SetOrientationDegrees(rotation)
        return (box[0] - x, box[1] - y, box[2] - x, box[3] - y), offsets

    def nets(self) -> dict[str, list[str]]:
        """Return the pad names on each net, for nets that join at least two pads."""
        members: dict[str, list[str]] = {}
        for fp in self._board.GetFootprints():
            key = self._key_of(fp)
            for label, pad in self._pad_labels(fp):
                if pad.GetNetname():
                    members.setdefault(str(pad.GetNetname()), []).append(f"{key}.{label}")
        return {net: names for net, names in members.items() if len(names) > 1}

    def near(self, target: str | Point, direction: str, distance: float) -> Point:
        """Return the position ``distance`` away from a pad or position, in ``direction``.

        A script uses it for the end of a short track or for a via next to a
        pad, instead of adding to coordinates by hand.
        """
        dx, dy = step(direction)
        x, y = self.pad(target).at if isinstance(target, str) else (float(target[0]), float(target[1]))
        return (x + dx * distance, y + dy * distance)

    # Blocks and frames

    def frame(self, x: float, y: float, rotation: float = 0.0) -> Frame:
        """Return a frame whose origin is (x, y) on the board, turned by ``rotation``.

        Its calls take positions, directions and rotations in its own
        coordinates, for example measured from a board corner.
        """
        return Frame(self, x, y, rotation)

    def block(self, name: str, anchor: str, x: float | None = None, y: float | None = None,
              rotation: float | None = None) -> Block:
        """Return a functional block: a KiCad group of parts measured from its anchor part.

        With ``x`` and ``y``, the anchor's origin moves there first, turned
        by ``rotation`` when given; without them, the anchor stays where it
        is, for example in a routing script. The block's coordinates are
        the anchor's own, as it lies at rotation 0, so moving or turning
        the anchor in this one line moves or turns everything placed and
        drawn through the block. The anchor must be on the front.
        """
        if not name.strip():
            raise ValueError("a block needs a name")
        if (x is None) != (y is None):
            raise ValueError("give both x and y to place the anchor, or neither")
        fp = self._find(anchor)
        key = self._key_of(fp)
        known = self._blocks.get(name)
        if known is not None and known.anchor != key:
            raise ValueError(f"block {name!r} already has the anchor {known.anchor}")
        if fp.IsFlipped():
            raise ValueError(f"{key} is on the back; a block's anchor must be on the front")
        if x is not None and y is not None:
            self.place(key, x, y, rotation=rotation)
        elif rotation is not None:
            self._turn(fp, rotation, None)
        block = known or Block(self, name, key)
        self._blocks[name] = block
        self._join(key, block)
        return block

    def blocks(self) -> dict[str, list[str]]:
        """Return the keys of the parts of each block on the board, from this script or from earlier runs.

        A block is a KiCad group with a name; groups drawn in KiCad's editor
        count too.
        """
        found: dict[str, list[str]] = {}
        for fp in self._board.GetFootprints():
            group = fp.GetParentGroup()
            if group is not None and str(group.GetName()):
                found.setdefault(str(group.GetName()), []).append(self._key_of(fp))
        return {name: sorted(keys, key=natural) for name, keys in found.items()}

    def _group(self, name: str) -> Any:
        """Return the KiCad group with a name, created when the board has none."""
        for group in self._board.Groups():
            if str(group.GetName()) == name:
                return group
        group = self._kicad.PCB_GROUP(self._board)
        group.SetName(name)
        self._board.Add(group)
        return group

    def _join(self, key: str, block: Block) -> None:
        """Add a part to a block's group; Block.add documents the rules."""
        fp = self._find(key)
        key = self._key_of(fp)
        earlier = self._joined.get(key)
        if earlier is not None and earlier != block.name:
            raise ValueError(f"{key} is already in block {earlier!r}; a part belongs to one block")
        current = fp.GetParentGroup()
        if current is not None and str(current.GetName()) != block.name:
            current.RemoveItem(fp)
            current = None
        if current is None:
            self._group(block.name).AddItem(fp)
        self._joined[key] = block.name

    def _leave(self, key: str, block: Block) -> None:
        """Take a part out of a block's group."""
        fp = self._find(key)
        key = self._key_of(fp)
        group = fp.GetParentGroup()
        if group is None or str(group.GetName()) != block.name:
            raise ValueError(f"{key} is not in block {block.name!r}")
        if key == block.anchor:
            raise ValueError(f"{key} is the anchor of block {block.name!r} and stays in it")
        group.RemoveItem(fp)
        self._joined.pop(key, None)

    def _members(self, name: str, anchor: str) -> list[str]:
        """Return the keys of a block's parts, the anchor first."""
        keys = self.blocks().get(name, [])
        return sorted(keys, key=lambda key: (key != anchor, natural(key)))

    # Placing parts

    def _turn(self, fp: Any, rotation: float | None, side: str | None) -> None:
        """Put a part on a board side and rotate it, after checking that it may move."""
        if fp.IsLocked() and not self._move_locked and str(fp.m_Uuid.AsString()) not in self._unlocked:
            raise ValueError(f"{fp.GetReference()} is locked, which marks a fixed position; leave it, or name it in "
                             f"Layout(board, move_locked=[{self._key_of(fp)!r}])")
        self._positioned.add(self._key_of(fp))
        if side is not None:
            if side not in SIDES:
                raise ValueError(f"unknown side {side!r}; use front or back")
            layer = self._kicad.F_Cu if side == "front" else self._kicad.B_Cu
            if fp.GetLayer() != layer:
                fp.SetLayerAndFlip(layer)
        if rotation is not None:
            fp.SetOrientationDegrees(float(rotation))

    def place(self, key: str, x: float, y: float, rotation: float | None = None, side: str | None = None) -> None:
        """Move a part's origin to (x, y).

        ``rotation`` and ``side`` (``front`` or ``back``) stay as they are
        unless given.
        """
        fp = self._find(key)
        self._turn(fp, rotation, side)
        fp.SetPosition(self._point(x, y))

    def at_edge(self, key: str, edge: str, along: float, facing: str | None = None, overhang: float = 0.0) -> None:
        """Place a part at a board edge, such as a connector.

        ``edge`` is the board edge in that direction: ``left``, ``right``,
        ``up`` or ``down``, or ``top`` and ``bottom`` for the edges up and
        down. The part's courtyard ends at the edge, sticks out
        by ``overhang``, or stays inside by a negative ``overhang``. Its
        centre along the edge goes to ``along``: an x for the ``up`` and
        ``down`` edges, a y for ``left`` and ``right``.

        ``facing`` names the side of the part that must point out of the
        board, as the part lies at rotation 0: ``left`` when a connector's
        opening is at smaller x in its own drawing. The part is rotated to
        suit, so a script states no angle. Without ``facing`` the rotation
        stays. The board edge is the box around the outline.
        """
        edge = EDGE_NAMES.get(edge, edge)
        edge_step = step(edge)
        board = self.board_box()
        if board is None:
            raise ValueError("the board has no outline yet; draw it with outline() before placing parts at its edge")
        fp = self._find(key)
        self._turn(fp, None, None)
        if facing is not None:
            step(facing)
            fp.SetOrientationDegrees(float((TURNS[edge] - TURNS[facing]) % 360))
        box = self._box(fp)
        if edge_step[0]:
            dx = (board[0] - overhang - box[0]) if edge_step[0] < 0 else (board[2] + overhang - box[2])
            dy = along - (box[1] + box[3]) / 2
        else:
            dx = along - (box[0] + box[2]) / 2
            dy = (board[1] - overhang - box[1]) if edge_step[1] < 0 else (board[3] + overhang - box[3])
        at = fp.GetPosition()
        fp.SetPosition(self._point(_mm(at.x) + dx, _mm(at.y) + dy))

    def shift(self, keys: Iterable[str], dx: float, dy: float) -> None:
        """Move several parts by the same offset, keeping their arrangement."""
        for fp in [self._find(key) for key in keys]:
            self._turn(fp, None, None)
            at = fp.GetPosition()
            fp.SetPosition(self._point(_mm(at.x) + dx, _mm(at.y) + dy))

    def row(self, keys: Sequence[str], x: float, y: float, direction: str = "right", pitch: float | None = None,
            gap: float = 0.2, rotation: float | None = None, side: str | None = None) -> None:
        """Place parts in a straight row with an even pitch.

        The first part's origin goes to (x, y) and each following one
        ``pitch`` further in ``direction``. Without ``pitch``, the pitch is
        the largest courtyard size along the row plus ``gap``, so equal parts
        end up ``gap`` apart.
        """
        dx, dy = step(direction)
        found = [self._find(key) for key in keys]
        for fp in found:
            self._turn(fp, rotation, side)
        if pitch is None:
            axis = 0 if dx else 1
            pitch = max(self._box(fp)[axis + 2] - self._box(fp)[axis] for fp in found) + gap
        for index, fp in enumerate(found):
            fp.SetPosition(self._point(x + index * pitch * dx, y + index * pitch * dy))

    def _facing(self, fp: Any, net: str, direction: Point) -> tuple[float, Point, Rect]:
        """Return how far a part's facing spot lies along a direction, that spot, and the part's box.

        The spot is the part's pad on ``net`` that lies furthest against the
        direction, measured from the centre of its box. Without a net it is
        that centre. A smaller distance means the pad faces the target better.
        """
        box = self._box(fp)
        centre = ((box[0] + box[2]) / 2, (box[1] + box[3]) / 2)
        spots = [(_mm(pad.GetPosition().x), _mm(pad.GetPosition().y)) for pad in fp.Pads()
                 if net and str(pad.GetNetname()) == net] or [centre]
        reach, spot = min(((s[0] - centre[0]) * direction[0] + (s[1] - centre[1]) * direction[1], s) for s in spots)
        return reach, spot, box

    def beside(self, key: str, target: str, direction: str | None = None, gap: float = 0.2,
               rotation: float | None = None, away_from: str | None = None) -> None:
        """Place a part next to a pad or next to another part, on the same board side.

        With a pad as ``target``, such as ``U1.7``, the part goes outside the
        courtyard of the pad's part, ``gap`` away from it, with its own pad
        on the same net lined up with the target pad. Without ``direction``,
        it goes to the courtyard edge nearest to the pad. Without
        ``rotation``, it is turned so that its pad on that net faces the
        target. A part that has no pad on the target pad's net is an error.

        With a part as ``target``, such as ``C4``, the part goes ``gap`` away
        from that part's courtyard in ``direction``, centred on it, and keeps
        its rotation unless one is given. ``away_from`` names a part, such
        as the IC that ``C4`` serves, and sets the direction from that
        part's centre past the target: ``beside("C5", "C4", away_from="U1")``
        stacks a bulk capacitor behind the one at the pin.

        A target part that this script has not placed yet keeps its saved
        position, which may be an old one; ``save`` names such calls.
        """
        fp = self._find(key)
        anchor_key, dot, _ = target.partition(".")
        anchor = self._find(anchor_key)
        if self._key_of(anchor) not in self._positioned:
            self._stale.append(f"{key} was placed beside {target}, but this script had not placed "
                               f"{self._key_of(anchor)}; its saved position was used")
        pad = self._pad(target)[1] if dot else None
        box = self._box(anchor)
        if pad is not None:
            aim = (_mm(pad.GetPosition().x), _mm(pad.GetPosition().y))
            net = str(pad.GetNetname())
            if not net or not any(str(own.GetNetname()) == net for own in fp.Pads()):
                raise ValueError(f"{key} has no pad on the net of {target} ({net or 'no net'})")
        else:
            aim = ((box[0] + box[2]) / 2, (box[1] + box[3]) / 2)
            net = ""
        if away_from is not None:
            if direction is not None:
                raise ValueError("give either a direction or away_from, not both")
            origin = self._box(self._find(away_from))
            dx, dy = aim[0] - (origin[0] + origin[2]) / 2, aim[1] - (origin[1] + origin[3]) / 2
            if abs(dx) < 1e-6 and abs(dy) < 1e-6:
                raise ValueError(f"{target} sits at the centre of {away_from}; give a direction instead")
            direction = ("right" if dx > 0 else "left") if abs(dx) >= abs(dy) else ("down" if dy > 0 else "up")
        if direction is None:
            if pad is None:
                raise ValueError(f"give a direction or away_from to place {key} beside the part {target}")
            edges = {"left": aim[0] - box[0], "right": box[2] - aim[0], "up": aim[1] - box[1], "down": box[3] - aim[1]}
            direction = min(edges, key=lambda name: edges[name])
        way = step(direction)
        self._turn(fp, None, "back" if anchor.IsFlipped() else "front")

        current = float(fp.GetOrientationDegrees()) % 360
        if rotation is not None:
            angles = [float(rotation)]
        elif pad is None:
            angles = [current]
        else:
            angles = [current, *(angle for angle in (0.0, 90.0, 180.0, 270.0) if angle != current)]
        best_angle, best_reach = angles[0], None
        for angle in angles:
            fp.SetOrientationDegrees(angle)
            reach = self._facing(fp, net, way)[0]
            if best_reach is None or reach < best_reach - 1e-6:
                best_angle, best_reach = angle, reach
        fp.SetOrientationDegrees(best_angle)
        _, spot, own_box = self._facing(fp, net, way)
        if way[0]:
            dx = (box[0] - gap - own_box[2]) if way[0] < 0 else (box[2] + gap - own_box[0])
            dy = aim[1] - spot[1]
        else:
            dx = aim[0] - spot[0]
            dy = (box[1] - gap - own_box[3]) if way[1] < 0 else (box[3] + gap - own_box[1])
        at = fp.GetPosition()
        fp.SetPosition(self._point(_mm(at.x) + dx, _mm(at.y) + dy))

    # Drawing copper

    def _layer(self, name: str) -> Any:
        """Return the id of an enabled copper layer, or raise ValueError."""
        if name not in self._copper:
            raise ValueError(f"no copper layer {name!r} on the board; its copper layers are {', '.join(self._copper)}")
        return self._copper[name]

    def track(self, *points: str | Point, width: float | None = None, layer: str = "F.Cu",
              net: str | None = None, bend: str | None = "auto", corners: str = "cut", bare: bool = False) -> None:
        """Draw a run of straight tracks through the points, on one layer.

        A point is a pad name such as ``U1.7`` or an (x, y) position. The net
        comes from the pads; pads of different nets in one run are an error,
        and so is a pad without copper on ``layer``. A run without any pad
        needs ``net``. Without ``width``, the net class's track width applies.

        ``bend`` says how two points that do not share a horizontal, vertical
        or 45-degree line are joined. ``"auto"`` puts a 45-degree piece
        between two straight halves, or a short remainder at the pad or via
        end; ``"straight"`` draws the horizontal or vertical piece first,
        ``"diagonal"`` the 45-degree piece; ``"direct"`` (or None) draws one
        straight line at whatever angle.

        With ``corners="cut"``, ``save()`` cuts the run's right-angle corners
        to 45 degrees, except where other copper joins the run at a corner;
        ``"keep"`` keeps them.

        ``bare=True`` opens the solder mask over the run, as for a guard ring
        that must touch surface leakage paths. The opening belongs to the
        track, so DRC sees no unconnected mask shape.
        """
        self._draw_track(list(points), width, layer, net, bend, None, corners, bare)

    def _draw_track(self, points: Sequence[str | Point], width: float | None, layer: str, net: str | None,
                    bend: str | None, frame: Frame | None, corners: str = "cut", bare: bool = False) -> None:
        """Draw a run of tracks; with a frame, 45-degree pieces follow the frame's axes."""
        bend = "direct" if bend is None else bend
        if bend not in ("auto", "straight", "diagonal", "direct"):
            raise ValueError(f"unknown bend {bend!r}; use auto, straight, diagonal or direct")
        if corners not in ("cut", "keep"):
            raise ValueError(f"unknown corners {corners!r}; use cut or keep")
        if len(points) < 2:
            raise ValueError("a track needs at least two points")
        layer_id = self._layer(layer)
        places: list[Point] = []
        nets = {net} if net is not None else set()
        for point in points:
            if isinstance(point, str):
                _, pad, _ = self._pad(point)
                if not pad.IsOnLayer(layer_id):
                    raise ValueError(f"{point} has no copper on {layer}; end the track at a via instead")
                nets.add(str(pad.GetNetname()))
                if len(nets) > 1:
                    raise ValueError(f"{point} is on net {pad.GetNetname()!r}, but the run is on "
                                     f"{next(n for n in nets if n != str(pad.GetNetname()))!r}")
                places.append((_mm(pad.GetPosition().x), _mm(pad.GetPosition().y)))
            else:
                places.append((float(point[0]), float(point[1])))
        if not nets:
            raise ValueError("a track between positions needs net=...; name a pad or give the net")
        item = self._net(next(iter(nets)))
        size = self._kicad.FromMM(width) if width is not None else self._netclass(item).GetTrackWidth()
        if bend != "direct":
            ends = [p for point, p in zip(points, places) if isinstance(point, str)]
            ends += self._via_spots(str(item.GetNetname()))
            local = [frame.to_frame(p) for p in places] if frame is not None else list(places)
            spots = [frame.to_frame(p) for p in ends] if frame is not None else ends
            shaped = octilinear(local, spots) if bend == "auto" else with_corners(local, bend == "diagonal")
            board = dict(zip(local, places))
            places = [board.get(p) or (frame.to_board(p) if frame is not None else p) for p in shaped]
        places = deduplicated(places)
        drawn = []
        for start, end in pairwise(places):
            track = self._kicad.PCB_TRACK(self._board)
            track.SetStart(self._point(*start))
            track.SetEnd(self._point(*end))
            track.SetWidth(size)
            track.SetLayer(layer_id)
            track.SetNet(item)
            track.SetHasSolderMask(bare)  # True opens the mask over the track
            self._board.Add(track)
            drawn.append(track)
        if corners == "cut" and len(places) > 2:
            self._runs.append(_Run(drawn, places, _mm(size), layer_id, item))

    def via(self, at: str | Point, net: str | None = None, size: float | None = None, drill: float | None = None,
            tenting: str | None = None, filled: bool | None = None, capped: bool | None = None) -> None:
        """Add a through via at a position, or in a pad named like ``U1.7``.

        A position needs ``net``. Without ``size`` and ``drill``, the net
        class's via diameter and drill apply. ``tenting`` names the sides
        where solder mask covers the via: ``both``, ``front``, ``back`` or
        ``none``. ``filled`` and ``capped`` ask the fabricator to fill the
        hole and plate over it, as a via in a pad needs. Without these three,
        the board's settings apply.
        """
        if tenting is not None and tenting not in TENTING:
            raise ValueError(f"unknown tenting {tenting!r}; use one of {', '.join(TENTING)}")
        if isinstance(at, str):
            _, pad, _ = self._pad(at)
            place = (_mm(pad.GetPosition().x), _mm(pad.GetPosition().y))
            if net is not None and net != str(pad.GetNetname()):
                raise ValueError(f"{at} is on net {pad.GetNetname()!r}, not {net!r}")
            net = str(pad.GetNetname())
        else:
            place = (float(at[0]), float(at[1]))
        if not net:
            raise ValueError("a via at a position needs net=...")
        item = self._net(net)
        netclass = self._netclass(item)
        kicad = self._kicad
        via = kicad.PCB_VIA(self._board)
        via.SetPosition(self._point(*place))
        via.SetViaType(kicad.VIATYPE_THROUGH)
        via.SetLayerPair(kicad.F_Cu, kicad.B_Cu)
        via.SetWidth(kicad.F_Cu, kicad.FromMM(size) if size is not None else netclass.GetViaDiameter())
        via.SetDrill(kicad.FromMM(drill) if drill is not None else netclass.GetViaDrill())
        via.SetNet(item)
        if tenting is not None:
            front, back = TENTING[tenting]
            via.SetFrontTentingMode(kicad.TENTING_MODE_TENTED if front else kicad.TENTING_MODE_NOT_TENTED)
            via.SetBackTentingMode(kicad.TENTING_MODE_TENTED if back else kicad.TENTING_MODE_NOT_TENTED)
        if filled is not None:
            via.SetFillingMode(kicad.FILLING_MODE_FILLED if filled else kicad.FILLING_MODE_NOT_FILLED)
        if capped is not None:
            via.SetCappingMode(kicad.CAPPING_MODE_CAPPED if capped else kicad.CAPPING_MODE_NOT_CAPPED)
        self._board.Add(via)

    def _connection(self, name: str) -> Any:
        """Return KiCad's zone connection for ``solid``, ``thermal`` or ``none``, or raise ValueError."""
        modes = {"solid": self._kicad.ZONE_CONNECTION_FULL, "thermal": self._kicad.ZONE_CONNECTION_THERMAL,
                 "none": self._kicad.ZONE_CONNECTION_NONE}
        if name not in modes:
            raise ValueError(f"unknown pad connection {name!r}; use solid, thermal or none")
        return modes[name]

    def pad_connection(self, pad: str, connection: str, spoke_width: float | None = None,
                       gap: float | None = None) -> None:
        """Set how zones join one pad, such as ``U1.7``, over the zone's own setting.

        ``connection`` is ``solid``, ``thermal`` or ``none``. ``spoke_width``
        and ``gap`` size a thermal relief.
        """
        mode = self._connection(connection)
        _, item, _ = self._pad(pad)
        item.SetLocalZoneConnection(mode)
        if spoke_width is not None:
            item.SetLocalThermalSpokeWidthOverride(self._kicad.FromMM(spoke_width))
        if gap is not None:
            item.SetThermalGap(self._kicad.FromMM(gap))  # SetLocalThermalGapOverride refuses a plain int

    def clear_tracks(self, nets: Iterable[str] | None = None) -> int:
        """Delete all tracks and vias, or only those of the given nets, and return how many.

        A routing script calls this first, so that running it again rebuilds
        the routing instead of drawing it twice.
        """
        wanted = None if nets is None else set(nets)
        doomed = [item for item in self._board.GetTracks() if wanted is None or str(item.GetNetname()) in wanted]
        for item in doomed:
            self._board.Delete(item)  # Remove() leaves pcbnew's Python objects unusable
        self._runs = [run for run in self._runs if wanted is not None and str(run.net.GetNetname()) not in wanted]
        return len(doomed)

    def _via_spots(self, net: str) -> list[Point]:
        """Return the positions of a net's vias."""
        return [(_mm(v.GetPosition().x), _mm(v.GetPosition().y)) for v in self._board.GetTracks()
                if v.GetClass() == "PCB_VIA" and str(v.GetNetname()) == net]

    def _cut_corners(self) -> int:
        """Cut the right-angle corners of the runs drawn with ``corners="cut"``; return how many runs kept theirs.

        A corner stays where other copper of the net joins the run on its
        layer: another track's end, a via or a pad. A run keeps all its
        points when a cut would take its path away from another track that
        ends on it, as at a T-junction.
        """
        kept = 0
        runs, self._runs = self._runs, []
        for run in runs:
            own = {str(track.m_Uuid.AsString()) for track in run.tracks}
            net = str(run.net.GetNetname())
            others: list[Point] = []
            for item in self._board.GetTracks():
                if str(item.GetNetname()) != net or str(item.m_Uuid.AsString()) in own:
                    continue
                if item.GetClass() == "PCB_VIA":
                    others.append((_mm(item.GetPosition().x), _mm(item.GetPosition().y)))
                elif item.GetLayer() == run.layer:
                    others += [(_mm(item.GetStart().x), _mm(item.GetStart().y)),
                               (_mm(item.GetEnd().x), _mm(item.GetEnd().y))]
            pads = [(_mm(p.GetPosition().x), _mm(p.GetPosition().y)) for fp in self._board.GetFootprints()
                    for p in fp.Pads() if str(p.GetNetname()) == net and p.IsOnLayer(run.layer)]
            cut = chamfered(run.points, run.width, others + pads)
            if len(cut) == len(run.points) and all(same(a, b) for a, b in zip(cut, run.points)):
                continue
            ends = (run.points[0], run.points[-1])
            if any(on_path(p, run.points) and not on_path(p, cut) for p in others if not any(same(p, e) for e in ends)):
                kept += 1
                continue
            bare = bool(run.tracks[0].HasSolderMask())
            for track in run.tracks:
                self._board.Delete(track)
            for start, end in pairwise(cut):
                track = self._kicad.PCB_TRACK(self._board)
                track.SetStart(self._point(*start))
                track.SetEnd(self._point(*end))
                track.SetWidth(self._kicad.FromMM(run.width))
                track.SetLayer(run.layer)
                track.SetNet(run.net)
                track.SetHasSolderMask(bare)
                self._board.Add(track)
        return kept

    # Outline, zones and markings

    def _polygon(self, points: Sequence[Point], what: str) -> list[Any]:
        """Return KiCad points of a closed polygon, or raise ValueError when it has fewer than three corners."""
        if len(points) < 3:
            raise ValueError(f"{what} needs at least three corners")
        return [self._point(x, y) for x, y in points]

    def outline(self, points: Sequence[Point], *cutouts: Sequence[Point]) -> None:
        """Replace the board outline with a closed polygon through the points.

        Each further polygon is a cutout inside the board. Edge cuts that
        belong to a footprint stay as they are.
        """
        polygons = [self._polygon(points, "an outline"), *(self._polygon(cutout, "a cutout") for cutout in cutouts)]
        for item in [d for d in self._board.GetDrawings() if d.GetLayer() == self._kicad.Edge_Cuts]:
            self._board.Delete(item)
        for corners in polygons:
            shape = self._kicad.PCB_SHAPE(self._board, self._kicad.SHAPE_T_POLY)
            shape.SetLayer(self._kicad.Edge_Cuts)
            shape.SetWidth(self._kicad.FromMM(0.1))
            shape.SetPolyPoints(corners)
            self._board.Add(shape)

    def zone_defaults(self, clearance: float | None = None, pads: str | None = None, min_width: float | None = None,
                      thermal_gap: float | None = None, spoke_width: float | None = None,
                      remove_islands: bool | None = None) -> None:
        """Set the settings that the script's later ``zone()`` calls take where they give none.

        Without them a zone copies the board's default zone settings: those
        the project file sets, or in a new project KiCad's 0.5 mm clearance,
        thermal gap and spoke width, which leave small pads beside other nets
        without fill. The board's defaults stay as they are.
        """
        if pads is not None:
            self._connection(pads)
        given = {"clearance": clearance, "pads": pads, "min_width": min_width, "thermal_gap": thermal_gap,
                 "spoke_width": spoke_width, "remove_islands": remove_islands}
        self._zone_defaults.update({key: value for key, value in given.items() if value is not None})

    def zone(self, net: str, layer: str, points: Sequence[Point], priority: int = 0,
             clearance: float | None = None, name: str | None = None, pads: str | None = None,
             min_width: float | None = None, thermal_gap: float | None = None, spoke_width: float | None = None,
             remove_islands: bool | None = None) -> None:
        """Add a copper zone of a net on one copper layer, as a polygon through the points.

        The zone takes the settings given here, then those of
        ``zone_defaults()``, then the board's default zone settings:
        ``name`` for the editor, ``pads`` to join pads ``solid``, by
        ``thermal`` relief or not at all (``none``), ``min_width`` of the
        fill, ``thermal_gap`` and ``spoke_width`` of thermal reliefs, and
        ``remove_islands`` for unconnected fill pieces. A zone with a higher
        ``priority`` fills first where two zones overlap. Zones are filled
        when the board is saved.
        """
        given = {"clearance": clearance, "pads": pads, "min_width": min_width, "thermal_gap": thermal_gap,
                 "spoke_width": spoke_width, "remove_islands": remove_islands}
        settings = {**self._zone_defaults, **{key: value for key, value in given.items() if value is not None}}
        clearance, pads, min_width = settings.get("clearance"), settings.get("pads"), settings.get("min_width")
        thermal_gap, spoke_width = settings.get("thermal_gap"), settings.get("spoke_width")
        remove_islands = settings.get("remove_islands")
        corners = self._polygon(points, "a zone")
        mode = self._connection(pads) if pads is not None else None
        kicad = self._kicad
        zone = kicad.ZONE(self._board)
        defaults = self._board.GetDesignSettings().GetDefaultZoneSettings()
        defaults.ExportSetting(zone)
        zone.SetLayer(self._layer(layer))
        zone.SetNet(self._net(net))
        zone.SetAssignedPriority(int(priority))
        if clearance is None and abs(_mm(defaults.m_ZoneClearance) - KICAD_ZONE_CLEARANCE) < 1e-6:
            self._wide_zones.append(name or f"{net} on {layer}")
        if clearance is not None:
            zone.SetLocalClearance(kicad.FromMM(clearance))
        if name is not None:
            zone.SetZoneName(name)
        if mode is not None:
            zone.SetPadConnection(mode)
        if min_width is not None:
            zone.SetMinThickness(kicad.FromMM(min_width))
        if thermal_gap is not None:
            zone.SetThermalReliefGap(kicad.FromMM(thermal_gap))
        if spoke_width is not None:
            zone.SetThermalReliefSpokeWidth(kicad.FromMM(spoke_width))
        if remove_islands is not None:
            zone.SetIslandRemovalMode(kicad.ISLAND_REMOVAL_MODE_ALWAYS if remove_islands
                                      else kicad.ISLAND_REMOVAL_MODE_NEVER)
        shape = zone.Outline()
        shape.NewOutline()
        for corner in corners:
            shape.Append(corner.x, corner.y)
        self._board.Add(zone)

    def clear_zones(self) -> int:
        """Delete all copper zones and return how many; keepouts and other rule areas stay, see ``clear_keepouts``."""
        doomed = [zone for zone in self._board.Zones() if not zone.GetIsRuleArea()]
        for zone in doomed:
            self._board.Delete(zone)
        return len(doomed)

    def keepout(self, name: str, points: Sequence[Point], layers: Sequence[str] | None = None, *,
                zones: bool = False, tracks: bool = False, vias: bool = False, pads: bool = False,
                footprints: bool = False) -> None:
        """Add a keepout: a named rule area that keeps the chosen kinds of item out of a polygon.

        ``zones`` keeps zone fills out, as around an unplated hole that a
        fill would otherwise approach to the board's hole clearance floor;
        ``tracks``, ``vias``, ``pads`` and ``footprints`` keep those out.
        Name at least one. ``layers`` are copper layers, by default all of
        them. The package's ``circle()`` gives the corners around a hole.
        """
        kinds = {"zones": zones, "tracks": tracks, "vias": vias, "pads": pads, "footprints": footprints}
        if not any(kinds.values()):
            raise ValueError(f"keepout {name!r} keeps nothing out; set one of {', '.join(kinds)} to True")
        if not name.strip():
            raise ValueError("a keepout needs a name, so that clear_keepouts() can find it again")
        corners = self._polygon(points, "a keepout")
        chosen = self._kicad.LSET()
        for layer in layers if layers is not None else self._copper:
            chosen.AddLayer(self._layer(layer))
        area = self._kicad.ZONE(self._board)
        area.SetIsRuleArea(True)
        area.SetZoneName(name)
        area.SetLayerSet(chosen)
        area.SetDoNotAllowZoneFills(zones)
        area.SetDoNotAllowTracks(tracks)
        area.SetDoNotAllowVias(vias)
        area.SetDoNotAllowPads(pads)
        area.SetDoNotAllowFootprints(footprints)
        shape = area.Outline()
        shape.NewOutline()
        for corner in corners:
            shape.Append(corner.x, corner.y)
        self._board.Add(area)

    def clear_keepouts(self, names: Iterable[str] | None = None) -> int:
        """Delete all keepouts and other rule areas, or those whose name matches a pattern such as ``H1 *``.

        Returns how many. Like the other ``clear_`` calls, this also deletes
        rule areas drawn by hand unless ``names`` leaves them out.
        """
        patterns = None if names is None else [names] if isinstance(names, str) else list(names)
        doomed = [zone for zone in self._board.Zones() if zone.GetIsRuleArea() and (
            patterns is None or any(fnmatch.fnmatchcase(str(zone.GetZoneName()), p) for p in patterns))]
        for zone in doomed:
            self._board.Delete(zone)
        return len(doomed)

    def _drawing_layer(self, name: str) -> Any:
        """Return the id of an enabled board layer, or raise ValueError."""
        layer = self._board.GetLayerID(name)
        if layer < 0 or not self._board.IsLayerEnabled(layer):
            raise ValueError(f"no layer {name!r} on the board")
        return layer

    def text(self, text: str, x: float, y: float, layer: str = "F.SilkS", size: float = 1.0,
             rotation: float = 0.0, bold: bool = False) -> None:
        """Add a text centred at (x, y), ``size`` mm high; texts on back layers are mirrored."""
        item = self._kicad.PCB_TEXT(self._board)
        item.SetText(text)
        item.SetLayer(self._drawing_layer(layer))
        item.SetPosition(self._point(x, y))
        item.SetTextSize(self._kicad.VECTOR2I(self._kicad.FromMM(size), self._kicad.FromMM(size)))
        item.SetTextThickness(self._kicad.FromMM(size * (0.2 if bold else 0.15)))
        item.SetBold(bool(bold))
        item.SetTextAngleDegrees(float(rotation))
        item.SetMirrored(bool(self._kicad.IsBackLayer(item.GetLayer())))
        self._board.Add(item)

    def line(self, *points: Point, layer: str = "F.SilkS", width: float = 0.15) -> None:
        """Draw straight lines through the points on a board layer, such as a marking on the silkscreen."""
        if len(points) < 2:
            raise ValueError("a line needs at least two points")
        layer_id = self._drawing_layer(layer)
        for start, end in pairwise(points):
            shape = self._kicad.PCB_SHAPE(self._board, self._kicad.SHAPE_T_SEGMENT)
            shape.SetLayer(layer_id)
            shape.SetWidth(self._kicad.FromMM(width))
            shape.SetStart(self._point(*start))
            shape.SetEnd(self._point(*end))
            self._board.Add(shape)

    def designator(self, key: str, x: float | None = None, y: float | None = None, size: float | None = None,
                   rotation: float | None = None, visible: bool = True) -> None:
        """Move, resize, turn, show or hide a part's reference designator.

        (x, y) is the text's centre on the board and ``size`` its height in
        mm. ``rotation`` is its angle on the board; KiCad keeps it readable.
        What is not given stays. The designator follows later moves and
        turns of its part, so set it after placing the part.
        """
        if (x is None) != (y is None):
            raise ValueError("give both x and y to move a designator, or neither")
        label = self._find(key).Reference()
        if x is not None and y is not None:
            label.SetTextPos(self._point(x, y))
        if size is not None:
            label.SetTextSize(self._kicad.VECTOR2I(self._kicad.FromMM(size), self._kicad.FromMM(size)))
            label.SetTextThickness(self._kicad.FromMM(size * 0.15))
        if rotation is not None:
            label.SetTextAngleDegrees(float(rotation))
            label.SetKeepUpright(True)
        label.SetVisible(bool(visible))

    def update_from_schematic(self, schematic: str | Path | None = None) -> list[str]:
        """Bring the board in line with the schematic, through KiCad's netlist; return what changed.

        Parts missing from the board are added beside it, footprints the
        schematic changed are replaced in place, and every pad gets its
        pin's net, name and type. Values, fields and DNP marks follow the
        schematic; fields it adds stay hidden on the fabrication layer. Parts
        that the schematic lacks are named, not deleted, unless they are
        board-only. Tracks stay as they are: re-run the routing script. The
        schematic defaults to the one beside the board. Check the result
        with the full check, whose schematic parity must be clean.

        Raises
        ------
        FileNotFoundError
            If the schematic does not exist.
        RuntimeError
            If ``kicad-cli`` cannot export its netlist.
        """
        from .netlist import export, libraries, update

        sheet = Path(schematic) if schematic is not None else self.path.with_suffix(".kicad_sch")
        if not sheet.is_file():
            raise FileNotFoundError(f"no schematic at {sheet}")
        major = str(self._kicad.Version()).split(".", 1)[0]
        return update(self, export(sheet), libraries(self.path, major))

    def box_model(self, footprint: str, size: tuple[float, float], height: float, standoff: float = 0.0,
                  offset: Point = (0.0, 0.0)) -> list[str]:
        """Give the parts with a footprint a box-shaped 3D body where KiCad finds no model; return their references.

        ``size`` is the body's (x, y) in mm in footprint coordinates,
        ``height`` its height above ``standoff``, centred at ``offset``. Take
        them from the package drawing. See ``models.box_model``.
        """
        from .models import box_model

        return box_model(self, footprint, size, height, standoff, offset)

    def add_board_part(self, lib_id: str, reference: str) -> None:
        """Add a part that belongs to the board alone, such as a mounting hole, fiducial or logo.

        It is marked board-only and left out of the bill of materials and
        position files, so schematic parity ignores it. A part with that
        reference and footprint already on the board stays as it is, so a
        script can run again; place it with ``place`` like any other.

        Raises
        ------
        ValueError
            If another part has the reference, or the footprint is not found.
        """
        from .netlist import libraries, load_footprint

        existing = self._by_key.get(reference, [])
        if existing:
            if str(existing[0].GetFPID().GetUniStringLibId()) == lib_id:
                return
            raise ValueError(f"{reference} is already on the board as {existing[0].GetFPID().GetUniStringLibId()}")
        major = str(self._kicad.Version()).split(".", 1)[0]
        fp = load_footprint(self._kicad, lib_id, libraries(self.path, major))
        fp.SetReference(reference)
        k = self._kicad
        fp.SetAttributes(fp.GetAttributes() | k.FP_BOARD_ONLY | k.FP_EXCLUDE_FROM_BOM | k.FP_EXCLUDE_FROM_POS_FILES)
        self._board.Add(fp)
        self._index()

    def place_designators(self, parts: Iterable[str] | None = None, size: float = 1.0, thickness: float = 0.15,
                          **options: float) -> Any:
        """Place designators beside their parts where they fit, hide the others, and return both lists.

        See ``markings.place_designators`` for the rules and the clearances
        that ``options`` can change. Call it after placing and routing: it
        keeps clear of pads, holes, the edge and other silkscreen, but not of
        copper that is drawn later.
        """
        from .markings import place_designators

        return place_designators(self, parts, size, thickness, **options)

    def clear_texts(self, layers: Iterable[str] = ("F.SilkS", "B.SilkS")) -> int:
        """Delete the board's own texts on the given layers and return how many; footprint texts stay."""
        wanted = {self._drawing_layer(name) for name in layers}
        doomed = [d for d in self._board.GetDrawings() if d.GetClass() == "PCB_TEXT" and d.GetLayer() in wanted]
        for item in doomed:
            self._board.Delete(item)
        return len(doomed)

    def clear_lines(self, layers: Iterable[str] = ("F.SilkS", "B.SilkS")) -> int:
        """Delete the board's own straight lines on the given layers and return how many; footprints keep theirs."""
        wanted = {self._drawing_layer(name) for name in layers}
        doomed = [d for d in self._board.GetDrawings() if d.GetClass() == "PCB_SHAPE"
                  and d.GetShape() == self._kicad.SHAPE_T_SEGMENT and d.GetLayer() in wanted]
        for item in doomed:
            self._board.Delete(item)
        return len(doomed)

    # Connections

    def _islands(self) -> dict[str, list[tuple[str, Any, Any, int]]]:
        """Return the pads of each net with two or more pads, as (name, footprint, pad, island).

        Pads that copper joins, through tracks, vias or filled zones, share
        an island number.
        """
        self._board.BuildConnectivity()
        connectivity = self._board.GetConnectivity()
        by_net: dict[str, list[tuple[str, Any, Any]]] = {}
        for fp in self._board.GetFootprints():
            key = self._key_of(fp)
            for label, pad in self._pad_labels(fp):
                if pad.GetNetname():
                    by_net.setdefault(str(pad.GetNetname()), []).append((f"{key}.{label}", fp, pad))
        found: dict[str, list[tuple[str, Any, Any, int]]] = {}
        for net, pads in by_net.items():
            if len(pads) < 2:
                continue
            index = {str(pad.m_Uuid.AsString()): i for i, (_, _, pad) in enumerate(pads)}
            island = [-1] * len(pads)
            for i, (_, _, pad) in enumerate(pads):
                if island[i] >= 0:
                    continue
                island[i] = i
                for item in connectivity.GetConnectedItems(pad):
                    j = index.get(str(item.m_Uuid.AsString())) if item.GetClass() == "PAD" else None
                    if j is not None:
                        island[j] = i
            found[net] = [(name, fp, pad, island[i]) for i, (name, fp, pad) in enumerate(pads)]
        return found

    def unrouted(self) -> list[Connection]:
        """Return the connections that copper does not make yet.

        Like KiCad's ratsnest, the separate copper islands of each net are
        joined by the shortest lines between their pads. Zone fills count as
        they are now; ``save()`` refills them first. ``explain`` says what
        lies along each line.
        """
        found: list[Connection] = []
        for net, pads in sorted(self._islands().items()):
            islands: dict[int, list[tuple[str, Point]]] = {}
            for name, _, pad, island in pads:
                islands.setdefault(island, []).append((name, (_mm(pad.GetPosition().x), _mm(pad.GetPosition().y))))
            groups = list(islands.values())

            def closest(a: list[tuple[str, Point]], b: list[tuple[str, Point]]) -> tuple[float, str, Point, str, Point]:
                return min((math.dist(p[1], q[1]), p[0], p[1], q[0], q[1]) for p in a for q in b)

            best = {k: closest(groups[0], groups[k]) for k in range(1, len(groups))}
            while best:
                k = min(best, key=lambda n: best[n])
                _, first, start, second, end = best.pop(k)
                found.append(Connection(net, first, second, start, end))
                for other, known in best.items():
                    best[other] = min(known, closest(groups[k], groups[other]))
        return found

    def explain(self, connection: Connection) -> str:
        """Return what lies along an unrouted connection's straight line.

        That is the courtyards of other parts, and for each copper layer the
        tracks, vias and zones of other nets and track keepouts. It tells
        whether a direct route on a layer is free or what must move.
        """
        start, end = connection.start, connection.end
        own = {connection.first.partition(".")[0], connection.second.partition(".")[0]}
        keys = {self._key_of(fp): fp for fp in self._board.GetFootprints()}
        parts = sorted((key for key, fp in keys.items()
                        if key not in own and segment_meets_box(start, end, self._box(fp))), key=natural)
        count = max(2, int(connection.length / SAMPLE_MM) + 1)
        samples = [self._point(start[0] + (end[0] - start[0]) * i / (count - 1),
                               start[1] + (end[1] - start[1]) * i / (count - 1)) for i in range(count)]
        layers = []
        for name, lid in self._copper.items():
            nets: set[str] = set()
            for item in self._board.GetTracks():
                other = str(item.GetNetname())
                if other == connection.net:
                    continue
                if item.GetClass() == "PCB_VIA":
                    at = (_mm(item.GetPosition().x), _mm(item.GetPosition().y))
                    if _distance_to_segment(at, start, end) <= _mm(item.GetWidth(self._kicad.F_Cu)) / 2:
                        nets.add(f"{other} via")
                elif item.IsOnLayer(lid) and segments_cross(
                        (start, end), ((_mm(item.GetStart().x), _mm(item.GetStart().y)),
                                       (_mm(item.GetEnd().x), _mm(item.GetEnd().y)))):
                    nets.add(other)
            for zone in self._board.Zones():
                if not zone.IsOnLayer(lid):
                    continue
                if zone.GetIsRuleArea():
                    if zone.GetDoNotAllowTracks() and any(zone.Outline().Contains(s) for s in samples):
                        nets.add("keepout")
                elif str(zone.GetNetname()) != connection.net:
                    polygons = zone.GetFilledPolysList(lid)
                    if polygons.OutlineCount() and any(polygons.Contains(s) for s in samples):
                        nets.add(f"{zone.GetNetname()} zone")
            layers.append(f"{name} {'crosses ' + ', '.join(sorted(nets)) if nets else 'clear'}")
        head = f"crosses {', '.join(parts)}" if parts else "no part in between"
        return f"{head}; {'; '.join(layers)}"

    def unrouted_inside(self) -> dict[str, int]:
        """Return, per block, how many connections between its own pads copper does not make yet."""
        blocks = self.blocks()
        member = {key: name for name, keys in blocks.items() for key in keys}
        counts = dict.fromkeys(blocks, 0)
        for pads in self._islands().values():
            islands: dict[str, set[int]] = {}
            for _, fp, _, island in pads:
                name = member.get(self._key_of(fp))
                if name is not None:
                    islands.setdefault(name, set()).add(island)
            for name, found in islands.items():
                counts[name] += len(found) - 1
        return counts

    # Checking and saving

    def overlaps(self) -> list[tuple[str, str, float, float]]:
        """Return the pairs of parts on one side whose courtyards overlap or touch, with the overlap of their boxes.

        Each entry is (part, other part, overlap along x, overlap along y)
        in mm. Moving one part of a pair by either size clears the overlap.
        Courtyards that only touch, along an edge or at one corner, count
        too, because KiCad's DRC reports them as overlapping: their entry
        has 0.0 for both sizes, and moving either part away by any distance
        clears it. Parts without a courtyard are compared by their boxes.
        """
        found = []
        parts = [(fp, self._box(fp), self._courtyard(fp)) for fp in self._board.GetFootprints()]
        for index, (fp, box, polygons) in enumerate(parts):
            for other, other_box, other_polygons in parts[index + 1:]:
                if fp.IsFlipped() != other.IsFlipped():
                    continue
                wide = min(box[2], other_box[2]) - max(box[0], other_box[0])
                high = min(box[3], other_box[3]) - max(box[1], other_box[1])
                if polygons is None or other_polygons is None:
                    if wide > 0 and high > 0:
                        found.append((str(fp.GetReference()), str(other.GetReference()), wide, high))
                    continue
                # DRC's own test: courtyards collide when no gap is left between them.
                if wide < 0 or high < 0 or not polygons.Collide(other_polygons, 0):
                    continue
                shared = self._kicad.SHAPE_POLY_SET(polygons)
                shared.BooleanIntersection(other_polygons)
                if shared.Area() / 1e12 < 1e-6:
                    wide = high = 0.0
                found.append((str(fp.GetReference()), str(other.GetReference()), wide, high))
        return found

    def outside(self) -> list[str]:
        """Return the parts with a pad outside the board outline, which includes parts not placed yet."""
        outline = self._outline()
        if outline is None:
            return []
        return [str(fp.GetReference()) for fp in self._board.GetFootprints()
                if any(not outline.Contains(pad.GetPosition()) for pad in fp.Pads())]

    def problems(self) -> list[str]:
        """Return placement mistakes that KiCad's geometry shows at once, as lines of text.

        These are the ``overlaps()``, with their size, the parts
        ``outside()`` the board outline, and ``beside`` calls whose target
        this script had not placed. The check command remains the
        authority; this list only spares a script's author from working out
        collisions by hand.
        """
        found = [f"{first} and {second} courtyards touch, which DRC reports as an overlap" if wide == high == 0.0
                 else f"{first} and {second} overlap by {wide:.2f} mm along x and {high:.2f} mm along y"
                 for first, second, wide, high in self.overlaps()]
        outside = self.outside()
        if outside:
            found.append(f"parts with pads outside the board outline ({len(outside)}): {', '.join(outside)}")
        return found + list(dict.fromkeys(self._stale))

    def save(self, path: str | Path | None = None, refill: bool = True) -> list[str]:
        """Save the board, print a summary, the problems and the blocks, and return the problems.

        ``path`` saves a copy and leaves the loaded file as it was. With
        ``refill``, copper zones are refilled first, so that the saved fills
        and the count of unrouted connections match the new layout. Project
        settings files are not written.

        When the board has blocks, one line per block gives its parts and
        the connections between its own pads that copper does not make yet,
        and one line names the parts in no block. When few connections are
        unrouted, each is listed with what lies between its pads.
        """
        target = Path(path) if path is not None else self.path
        joined = self._cut_corners()
        if refill:
            self._kicad.ZONE_FILLER(self._board).Fill(self._board.Zones())
        self._board.BuildConnectivity()
        unrouted = int(self._board.GetConnectivity().GetUnconnectedCount(False))
        if not self._kicad.SaveBoard(str(target), self._board, True):
            raise OSError(f"KiCad could not save {target}")
        items = list(self._board.GetTracks())
        vias = sum(1 for item in items if item.GetClass() == "PCB_VIA")
        found = self.problems()
        print(f"Saved {target.name}: parts {len(self._board.GetFootprints())}, tracks {len(items) - vias}, "
              f"vias {vias}, unrouted connections {unrouted}, problems {len(found)}")
        for problem in found[:SHOWN_PROBLEMS]:
            print(f"  problem: {problem}")
        if len(found) > SHOWN_PROBLEMS:
            print(f"  and {len(found) - SHOWN_PROBLEMS} more")
        if joined:
            print(f"  note: {joined} run{'s' if joined > 1 else ''} kept right-angle corners: another track ends on "
                  "the run where a 45-degree cut would move it")
        if self._wide_zones:
            named = ", ".join(self._wide_zones[:5]) + (f" and {len(self._wide_zones) - 5} more"
                                                       if len(self._wide_zones) > 5 else "")
            print(f"  note: zones {named} have KiCad's default zone clearance of {KICAD_ZONE_CLEARANCE} mm, which "
                  "keeps fills off small pads beside other nets; set it with zone_defaults() or clearance=")
        blocks = self.blocks()
        if blocks:
            inside = self.unrouted_inside()
            for name, keys in sorted(blocks.items(), key=lambda entry: natural(entry[0])):
                print(f"  block {name}: parts {len(keys)}, unrouted inside {inside[name]}")
            loose = sorted((part.key for part in self.parts() if not part.block), key=natural)
            if loose:
                print(f"  parts in no block ({len(loose)}): {', '.join(loose)}")
        if 0 < unrouted <= SHOWN_UNROUTED:
            for connection in self.unrouted():
                print(f"  unrouted: {connection.first} to {connection.second} ({connection.net}), "
                      f"{connection.length:.1f} mm: {self.explain(connection)}")
        return found
