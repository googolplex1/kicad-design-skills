"""Place parts and draw tracks on a KiCad board from a short Python script.

A layout script creates one ``Layout``, calls its methods and saves::

    layout = Layout("board.kicad_pcb")
    layout.place("U1", 30, 25, rotation=90)
    layout.beside("C1", "U1.3")
    layout.track("U1.3", "C1.1", width=0.3)
    layout.save()

Positions come from KiCad itself, so a script never works out where a pad is
after a move or a rotation. All values are millimetres and degrees in KiCad's
board coordinates: x grows to the right and y grows downwards, so ``up`` is
towards smaller y. A positive rotation turns a part counter-clockwise as seen
from the front. A mistake raises ``ValueError`` before anything is saved.
"""

from __future__ import annotations

from collections.abc import Iterable, Sequence
from dataclasses import dataclass
from itertools import pairwise
from pathlib import Path
from typing import Any

Point = tuple[float, float]
Rect = tuple[float, float, float, float]  # xmin, ymin, xmax, ymax in mm

DIRECTIONS: dict[str, Point] = {"left": (-1.0, 0.0), "right": (1.0, 0.0), "up": (0.0, -1.0), "down": (0.0, 1.0)}
# The rotation that turns a part's right side towards each direction; KiCad turns counter-clockwise on screen.
TURNS: dict[str, int] = {"right": 0, "up": 90, "left": 180, "down": 270}
SIDES = ("front", "back")
MIN_KICAD = 10
SHOWN_PROBLEMS = 20  # save() prints this many problems and counts the rest


@dataclass(frozen=True)
class PadInfo:
    """One pad as it is placed now: name such as ``U1.7``, net, centre and outline box in millimetres."""

    name: str
    net: str
    x: float
    y: float
    box: Rect
    layers: tuple[str, ...]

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
    parts share the reference, as unannotated mounting holes do.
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

    @property
    def width(self) -> float:
        """Return the courtyard size along x."""
        return self.box[2] - self.box[0]

    @property
    def height(self) -> float:
        """Return the courtyard size along y."""
        return self.box[3] - self.box[1]


def _mm(value: Any) -> float:
    """Convert KiCad internal units (nanometres) to millimetres."""
    return float(value) / 1e6


def _rect(box: Any) -> Rect:
    """Convert a KiCad box to an (xmin, ymin, xmax, ymax) rectangle in mm."""
    return (_mm(box.GetLeft()), _mm(box.GetTop()), _mm(box.GetRight()), _mm(box.GetBottom()))


def _step(direction: str) -> Point:
    """Return the unit step of a direction name, or raise ValueError for an unknown one."""
    if direction not in DIRECTIONS:
        raise ValueError(f"unknown direction {direction!r}; use one of {', '.join(DIRECTIONS)}")
    return DIRECTIONS[direction]


def _with_corners(places: Sequence[Point], diagonal_first: bool) -> list[Point]:
    """Return the points of a run with a 45-degree corner added between points that are not in line."""
    run = [places[0]]
    for end in places[1:]:
        start = run[-1]
        dx, dy = end[0] - start[0], end[1] - start[1]
        slant = min(abs(dx), abs(dy))
        if slant > 1e-6 and abs(abs(dx) - abs(dy)) > 1e-6:
            diagonal = (slant if dx > 0 else -slant, slant if dy > 0 else -slant)
            if diagonal_first:
                run.append((start[0] + diagonal[0], start[1] + diagonal[1]))
            else:
                run.append((end[0] - diagonal[0], end[1] - diagonal[1]))
        run.append(end)
    return run


class Layout:
    """A board that a script changes in memory and then saves.

    Parameters
    ----------
    board
        Path of the ``.kicad_pcb`` file.
    move_locked
        Whether locked parts may be moved. By default moving one is an error,
        because a lock marks a fixed position.
    """

    def __init__(self, board: str | Path, move_locked: bool = False) -> None:
        """Load the board with KiCad's ``pcbnew`` module."""
        import pcbnew  # type: ignore[import-not-found]

        major = str(pcbnew.Version()).split(".", 1)[0]
        if not major.isdigit() or int(major) < MIN_KICAD:
            raise RuntimeError(f"pcbnew {pcbnew.Version()} found; layout scripts need KiCad {MIN_KICAD} or later")
        self.path = Path(board)
        if not self.path.is_file():
            raise FileNotFoundError(f"board file not found: {self.path}")
        self._kicad: Any = pcbnew
        self._board: Any = pcbnew.LoadBoard(str(self.path))
        self._move_locked = move_locked
        self._by_key: dict[str, list[Any]] = {}
        for fp in self._board.GetFootprints():
            self._by_key.setdefault(str(fp.GetReference()), []).append(fp)
            self._by_key[str(fp.m_Uuid.AsString())] = [fp]
        self._copper = {str(self._board.GetLayerName(lid)): lid for lid in self._board.GetEnabledLayers().CuStack()}

    # Looking things up

    def _find(self, key: str) -> Any:
        """Return the footprint with a reference or KiCad id, or raise ValueError."""
        found = self._by_key.get(key, [])
        if len(found) == 1:
            return found[0]
        if not found:
            raise ValueError(f"no part {key!r} on the board")
        ids = ", ".join(str(fp.m_Uuid.AsString()) for fp in found)
        raise ValueError(f"{len(found)} parts share the reference {key!r}; name one by its id instead: {ids}")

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

    def _pad_info(self, fp: Any, pad: Any) -> PadInfo:
        """Describe one pad of a footprint."""
        layers = tuple(name for name, lid in self._copper.items() if pad.IsOnLayer(lid))
        at = pad.GetPosition()
        return PadInfo(f"{fp.GetReference()}.{pad.GetNumber()}", str(pad.GetNetname()), _mm(at.x), _mm(at.y),
                       _rect(pad.GetBoundingBox()), layers)

    def _pad(self, name: str) -> tuple[Any, Any]:
        """Return the footprint and pad of a name such as ``U1.7``, or raise ValueError."""
        key, dot, number = name.partition(".")
        if not dot or not number:
            raise ValueError(f"{name!r} is not a pad name; write PART.PAD, such as U1.7")
        fp = self._find(key)
        found = [pad for pad in fp.Pads() if str(pad.GetNumber()) == number]
        if len(found) == 1:
            return fp, found[0]
        if not found:
            numbers = sorted({str(pad.GetNumber()) for pad in fp.Pads()})
            raise ValueError(f"{key} has no pad {number!r}; its pads are {', '.join(numbers)}")
        places = ", ".join(f"({_mm(pad.GetPosition().x):.3f}, {_mm(pad.GetPosition().y):.3f})" for pad in found)
        raise ValueError(f"{key} has {len(found)} pads numbered {number!r}; use one of their positions instead: {places}")

    def _net(self, name: str) -> Any:
        """Return the net with a name, or raise ValueError; a script cannot create nets."""
        net = self._board.FindNet(name)
        if net is None:
            raise ValueError(f"no net {name!r} on the board")
        return net

    def _netclass(self, net: Any) -> Any:
        """Return the first net class of a net that the board defines, or the default class."""
        classes = self._board.GetAllNetClasses()
        for name in str(net.GetNetClassName()).split(","):
            if name.strip() in classes:
                return classes[name.strip()]
        return classes["Default"]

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

    def part(self, key: str) -> PartInfo:
        """Return where a part is now, with its courtyard box."""
        fp = self._find(key)
        ref = str(fp.GetReference())
        name = ref if len(self._by_key[ref]) == 1 else str(fp.m_Uuid.AsString())
        return PartInfo(ref, name, str(fp.GetValue()), str(fp.GetFPID().GetLibItemName()), _mm(fp.GetPosition().x),
                        _mm(fp.GetPosition().y), float(fp.GetOrientationDegrees()) % 360,
                        "back" if fp.IsFlipped() else "front", self._box(fp), len(fp.Pads()), bool(fp.IsLocked()))

    def parts(self) -> list[PartInfo]:
        """Return all parts in the board's order."""
        return [self.part(str(fp.m_Uuid.AsString())) for fp in self._board.GetFootprints()]

    def pad(self, name: str) -> PadInfo:
        """Return where a pad such as ``U1.7`` is now, and its net."""
        fp, pad = self._pad(name)
        return self._pad_info(fp, pad)

    def pads(self, key: str) -> list[PadInfo]:
        """Return all pads of a part."""
        fp = self._find(key)
        return [self._pad_info(fp, pad) for pad in fp.Pads()]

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
            for pad in fp.Pads():
                name = f"{fp.GetReference()}.{pad.GetNumber()}"
                if pad.GetNetname() and name not in members.setdefault(str(pad.GetNetname()), []):
                    members[str(pad.GetNetname())].append(name)
        return {net: names for net, names in members.items() if len(names) > 1}

    def near(self, target: str | Point, direction: str, distance: float) -> Point:
        """Return the position ``distance`` away from a pad or position, in ``direction``.

        A script uses it for the end of a short track or for a via next to a
        pad, instead of adding to coordinates by hand.
        """
        step = _step(direction)
        x, y = self.pad(target).at if isinstance(target, str) else (float(target[0]), float(target[1]))
        return (x + step[0] * distance, y + step[1] * distance)

    # Placing parts

    def _turn(self, fp: Any, rotation: float | None, side: str | None) -> None:
        """Put a part on a board side and rotate it, after checking that it may move."""
        if fp.IsLocked() and not self._move_locked:
            raise ValueError(f"{fp.GetReference()} is locked, which marks a fixed position; "
                             "leave it, or create the Layout with move_locked=True")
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
        ``up`` or ``down``. The part's courtyard ends at the edge, sticks out
        by ``overhang``, or stays inside by a negative ``overhang``. Its
        centre along the edge goes to ``along``: an x for the ``up`` and
        ``down`` edges, a y for ``left`` and ``right``.

        ``facing`` names the side of the part that must point out of the
        board, as the part lies at rotation 0: ``left`` when a connector's
        opening is at smaller x in its own drawing. The part is rotated to
        suit, so a script states no angle. Without ``facing`` the rotation
        stays. The board edge is the box around the outline.
        """
        step = _step(edge)
        board = self.board_box()
        if board is None:
            raise ValueError("the board has no outline yet; draw it with outline() before placing parts at its edge")
        fp = self._find(key)
        self._turn(fp, None, None)
        if facing is not None:
            _step(facing)
            fp.SetOrientationDegrees(float((TURNS[edge] - TURNS[facing]) % 360))
        box = self._box(fp)
        if step[0]:
            dx = (board[0] - overhang - box[0]) if step[0] < 0 else (board[2] + overhang - box[2])
            dy = along - (box[1] + box[3]) / 2
        else:
            dx = along - (box[0] + box[2]) / 2
            dy = (board[1] - overhang - box[1]) if step[1] < 0 else (board[3] + overhang - box[3])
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
        step = _step(direction)
        found = [self._find(key) for key in keys]
        for fp in found:
            self._turn(fp, rotation, side)
        if pitch is None:
            axis = 0 if step[0] else 1
            pitch = max(self._box(fp)[axis + 2] - self._box(fp)[axis] for fp in found) + gap
        for index, fp in enumerate(found):
            fp.SetPosition(self._point(x + index * pitch * step[0], y + index * pitch * step[1]))

    def _facing(self, fp: Any, net: str, step: Point) -> tuple[float, Point, Rect]:
        """Return how far a part's facing spot lies along a step, that spot, and the part's box.

        The spot is the part's pad on ``net`` that lies furthest against the
        step, measured from the centre of its box. Without a net it is that
        centre. A smaller distance means the pad faces the target better.
        """
        box = self._box(fp)
        centre = ((box[0] + box[2]) / 2, (box[1] + box[3]) / 2)
        spots = [(_mm(pad.GetPosition().x), _mm(pad.GetPosition().y)) for pad in fp.Pads()
                 if net and str(pad.GetNetname()) == net] or [centre]
        reach, spot = min(((s[0] - centre[0]) * step[0] + (s[1] - centre[1]) * step[1], s) for s in spots)
        return reach, spot, box

    def beside(self, key: str, target: str, direction: str | None = None, gap: float = 0.2,
               rotation: float | None = None) -> None:
        """Place a part next to a pad or next to another part, on the same board side.

        With a pad as ``target``, such as ``U1.7``, the part goes outside the
        courtyard of the pad's part, ``gap`` away from it, with its own pad
        on the same net lined up with the target pad. Without ``direction``,
        it goes to the courtyard edge nearest to the pad. Without
        ``rotation``, it is turned so that its pad on that net faces the
        target. A part that has no pad on the target pad's net is an error.

        With a part as ``target``, such as ``C4``, the part goes ``gap`` away
        from that part's courtyard in ``direction``, centred on it, and keeps
        its rotation unless one is given.
        """
        fp = self._find(key)
        anchor_key, dot, _ = target.partition(".")
        anchor = self._find(anchor_key)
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
        if direction is None:
            if pad is None:
                raise ValueError(f"give a direction to place {key} beside the part {target}")
            edges = {"left": aim[0] - box[0], "right": box[2] - aim[0], "up": aim[1] - box[1], "down": box[3] - aim[1]}
            direction = min(edges, key=lambda name: edges[name])
        step = _step(direction)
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
            reach = self._facing(fp, net, step)[0]
            if best_reach is None or reach < best_reach - 1e-6:
                best_angle, best_reach = angle, reach
        fp.SetOrientationDegrees(best_angle)
        _, spot, own_box = self._facing(fp, net, step)
        if step[0]:
            dx = (box[0] - gap - own_box[2]) if step[0] < 0 else (box[2] + gap - own_box[0])
            dy = aim[1] - spot[1]
        else:
            dx = aim[0] - spot[0]
            dy = (box[1] - gap - own_box[3]) if step[1] < 0 else (box[3] + gap - own_box[1])
        at = fp.GetPosition()
        fp.SetPosition(self._point(_mm(at.x) + dx, _mm(at.y) + dy))

    # Drawing copper

    def _layer(self, name: str) -> Any:
        """Return the id of an enabled copper layer, or raise ValueError."""
        if name not in self._copper:
            raise ValueError(f"no copper layer {name!r} on the board; its copper layers are {', '.join(self._copper)}")
        return self._copper[name]

    def track(self, *points: str | Point, width: float | None = None, layer: str = "F.Cu",
              net: str | None = None, bend: str | None = None) -> None:
        """Draw a run of straight tracks through the points, on one layer.

        A point is a pad name such as ``U1.7`` or an (x, y) position. The net
        comes from the pads; pads of different nets in one run are an error,
        and so is a pad without copper on ``layer``. A run without any pad
        needs ``net``. Without ``width``, the net class's track width applies.

        Without ``bend``, each point joins the next in one straight line.
        With ``bend``, two points that do not share a horizontal, vertical or
        45-degree line are joined by two pieces with a 45-degree corner:
        ``"straight"`` draws the horizontal or vertical piece first,
        ``"diagonal"`` the 45-degree piece.
        """
        if bend not in (None, "straight", "diagonal"):
            raise ValueError(f"unknown bend {bend!r}; use straight or diagonal")
        if len(points) < 2:
            raise ValueError("a track needs at least two points")
        layer_id = self._layer(layer)
        places: list[Point] = []
        nets = {net} if net is not None else set()
        for point in points:
            if isinstance(point, str):
                _, pad = self._pad(point)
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
        if bend is not None:
            places = _with_corners(places, bend == "diagonal")
        for start, end in pairwise(places):
            if start == end:
                continue
            track = self._kicad.PCB_TRACK(self._board)
            track.SetStart(self._point(*start))
            track.SetEnd(self._point(*end))
            track.SetWidth(size)
            track.SetLayer(layer_id)
            track.SetNet(item)
            self._board.Add(track)

    def via(self, at: str | Point, net: str | None = None, size: float | None = None,
            drill: float | None = None) -> None:
        """Add a through via at a position, or in a pad named like ``U1.7``.

        A position needs ``net``. Without ``size`` and ``drill``, the net
        class's via diameter and drill apply.
        """
        if isinstance(at, str):
            _, pad = self._pad(at)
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
        via = self._kicad.PCB_VIA(self._board)
        via.SetPosition(self._point(*place))
        via.SetViaType(self._kicad.VIATYPE_THROUGH)
        via.SetLayerPair(self._kicad.F_Cu, self._kicad.B_Cu)
        via.SetWidth(self._kicad.F_Cu, self._kicad.FromMM(size) if size is not None else netclass.GetViaDiameter())
        via.SetDrill(self._kicad.FromMM(drill) if drill is not None else netclass.GetViaDrill())
        via.SetNet(item)
        self._board.Add(via)

    def clear_tracks(self, nets: Iterable[str] | None = None) -> int:
        """Delete all tracks and vias, or only those of the given nets, and return how many.

        A routing script calls this first, so that running it again rebuilds
        the routing instead of drawing it twice.
        """
        wanted = None if nets is None else set(nets)
        doomed = [item for item in self._board.GetTracks() if wanted is None or str(item.GetNetname()) in wanted]
        for item in doomed:
            self._board.Delete(item)  # Remove() leaves pcbnew's Python objects unusable
        return len(doomed)

    # Outline, zones and texts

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

    def zone(self, net: str, layer: str, points: Sequence[Point], priority: int = 0,
             clearance: float | None = None) -> None:
        """Add a copper zone of a net on one copper layer, as a polygon through the points.

        The zone takes the board's default zone settings. A zone with a
        higher ``priority`` fills first where two zones overlap. Zones are
        filled when the board is saved.
        """
        corners = self._polygon(points, "a zone")
        zone = self._kicad.ZONE(self._board)
        self._board.GetDesignSettings().GetDefaultZoneSettings().ExportSetting(zone)
        zone.SetLayer(self._layer(layer))
        zone.SetNet(self._net(net))
        zone.SetAssignedPriority(int(priority))
        if clearance is not None:
            zone.SetLocalClearance(self._kicad.FromMM(clearance))
        shape = zone.Outline()
        shape.NewOutline()
        for corner in corners:
            shape.Append(corner.x, corner.y)
        self._board.Add(zone)

    def clear_zones(self) -> int:
        """Delete all copper zones and return how many; keepouts and other rule areas stay."""
        doomed = [zone for zone in self._board.Zones() if not zone.GetIsRuleArea()]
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
             rotation: float = 0.0) -> None:
        """Add a text centred at (x, y), ``size`` mm high; texts on back layers are mirrored."""
        item = self._kicad.PCB_TEXT(self._board)
        item.SetText(text)
        item.SetLayer(self._drawing_layer(layer))
        item.SetPosition(self._point(x, y))
        item.SetTextSize(self._kicad.VECTOR2I(self._kicad.FromMM(size), self._kicad.FromMM(size)))
        item.SetTextThickness(self._kicad.FromMM(size * 0.15))
        item.SetTextAngleDegrees(float(rotation))
        item.SetMirrored(bool(self._kicad.IsBackLayer(item.GetLayer())))
        self._board.Add(item)

    def clear_texts(self, layers: Iterable[str] = ("F.SilkS", "B.SilkS")) -> int:
        """Delete the board's own texts on the given layers and return how many; footprint texts stay."""
        wanted = {self._drawing_layer(name) for name in layers}
        doomed = [d for d in self._board.GetDrawings() if d.GetClass() == "PCB_TEXT" and d.GetLayer() in wanted]
        for item in doomed:
            self._board.Delete(item)
        return len(doomed)

    # Checking and saving

    def problems(self) -> list[str]:
        """Return placement mistakes that KiCad's geometry shows at once.

        These are pairs of parts on one side whose courtyards overlap, with
        the size of the overlap of their boxes, and the parts with a pad
        outside the board outline, which includes parts not placed yet.
        Moving one part of a pair by either size clears that overlap. The
        check command remains the authority; this list only spares a
        script's author from working out collisions by hand.
        """
        found: list[str] = []
        parts = [(fp, self._box(fp), self._courtyard(fp)) for fp in self._board.GetFootprints()]
        for index, (fp, box, polygons) in enumerate(parts):
            for other, other_box, other_polygons in parts[index + 1:]:
                wide = min(box[2], other_box[2]) - max(box[0], other_box[0])
                high = min(box[3], other_box[3]) - max(box[1], other_box[1])
                if fp.IsFlipped() != other.IsFlipped() or wide <= 0 or high <= 0:
                    continue
                if polygons is not None and other_polygons is not None:
                    shared = self._kicad.SHAPE_POLY_SET(polygons)
                    shared.BooleanIntersection(other_polygons)
                    if shared.Area() / 1e12 < 1e-6:
                        continue
                found.append(f"{fp.GetReference()} and {other.GetReference()} overlap by "
                             f"{wide:.2f} mm along x and {high:.2f} mm along y")
        outline = self._outline()
        if outline is not None:
            outside = [str(fp.GetReference()) for fp, _, _ in parts
                       if any(not outline.Contains(pad.GetPosition()) for pad in fp.Pads())]
            if outside:
                found.append(f"parts with pads outside the board outline ({len(outside)}): {', '.join(outside)}")
        return found

    def save(self, path: str | Path | None = None, refill: bool = True) -> list[str]:
        """Save the board, print a one-line summary and the problems, and return the problems.

        ``path`` saves a copy and leaves the loaded file as it was. With
        ``refill``, copper zones are refilled first, so that the saved fills
        and the count of unrouted connections match the new layout. Project
        settings files are not written.
        """
        target = Path(path) if path is not None else self.path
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
        return found
