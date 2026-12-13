"""Place reference designators beside their parts where they fit, and hide those that do not.

A designator goes on its part's side, upright or turned by 90 degrees, at
the first candidate position, nearest first, that keeps clear of pads,
holes, the board edge, other silkscreen and other parts' bodies, and that
the PCB linter's MK002 counts as beside its own part. A large part with no
room beside it may take its designator inside its own outline, where it
can still be read once the part is fitted. Connectors and ICs go first,
then the other parts from largest to smallest, so that the small passives
take the gaps that remain.

The free space is a raster of the board side, drawn with Pillow from
KiCad's own polygons and kept as a numpy array; both come with KiCad's
bundled Python.
"""

from __future__ import annotations

from collections.abc import Iterable
from dataclasses import dataclass, field
import math
import re
from typing import TYPE_CHECKING, Any

if TYPE_CHECKING:
    from .layout import Layout

CELL_MM = 0.05  # raster cell
BODY_MM = 0.2  # the courtyard margin around a part's body, which a designator may enter
MOUNTING_HOLES = r"MountingHole|^H\d|^MH\d"  # the linter's defaults: these parts need no designator
NET_TIES = r"NetTie|^NT\d"
FIRST = ("J", "P", "CN", "USB", "U")  # connectors and ICs take their places first
Box = tuple[float, float, float, float]


@dataclass
class Designators:
    """What ``place_designators`` did: the references shown beside their parts and those it hid."""

    shown: list[str] = field(default_factory=list)
    hidden: list[str] = field(default_factory=list)

    def text(self) -> str:
        """Return a summary with the hidden references, for the script's output."""
        hidden = ", ".join(self.hidden) or "none"
        return f"Designators shown beside their parts: {len(self.shown)}; hidden: {len(self.hidden)} ({hidden})"


def _gap(a: Box, b: Box) -> float:
    """Return the distance between two boxes; 0 when they touch or overlap."""
    dx = max(b[0] - a[2], 0.0, a[0] - b[2])
    dy = max(b[1] - a[3], 0.0, a[1] - b[3])
    return math.hypot(dx, dy)


class _Raster:
    """Occupied cells of one board side, from KiCad polygons."""

    def __init__(self, box: Box) -> None:
        """Start an empty raster over a board box in mm."""
        import numpy as np  # type: ignore[import-not-found, unused-ignore]

        self.np = np
        self.x0, self.y0 = box[0], box[1]
        self.width = math.ceil((box[2] - box[0]) / CELL_MM)
        self.height = math.ceil((box[3] - box[1]) / CELL_MM)
        self.cells = np.zeros((self.height, self.width), dtype=bool)

    def _pixels(self, x_nm: float, y_nm: float) -> tuple[float, float]:
        """Return the raster position of a board point in nanometres."""
        return (x_nm / 1e6 - self.x0) / CELL_MM, (y_nm / 1e6 - self.y0) / CELL_MM

    def polygons(self, polygons: Any, inside: bool = False) -> Any:
        """Return a boolean array of the cells a fractured KiCad polygon set covers; ``inside`` marks the rest."""
        from PIL import Image, ImageDraw  # type: ignore[import-not-found, unused-ignore]

        mask = Image.new("1", (self.width, self.height), 0)
        draw = ImageDraw.Draw(mask)
        for i in range(polygons.OutlineCount()):
            chain = polygons.Outline(i)
            points = [self._pixels(chain.CPoint(j).x, chain.CPoint(j).y) for j in range(chain.PointCount())]
            if len(points) >= 3:
                draw.polygon(points, fill=1, outline=1)
        covered = self.np.array(mask, dtype=bool)
        return ~covered if inside else covered

    def add(self, polygons: Any) -> None:
        """Mark the cells a polygon set covers as taken."""
        self.cells |= self.polygons(polygons)

    def _slice(self, box: Box) -> tuple[slice, slice] | None:
        """Return the cells of a box in mm, or None when it reaches past the raster."""
        c0, c1 = math.floor((box[0] - self.x0) / CELL_MM), math.ceil((box[2] - self.x0) / CELL_MM)
        r0, r1 = math.floor((box[1] - self.y0) / CELL_MM), math.ceil((box[3] - self.y0) / CELL_MM)
        if c0 < 0 or r0 < 0 or c1 > self.width or r1 > self.height:
            return None
        return slice(r0, r1), slice(c0, c1)

    def free(self, box: Box) -> bool:
        """Return whether no cell of a box in mm is taken."""
        cells = self._slice(box)
        return cells is not None and not self.cells[cells].any()

    def take(self, box: Box) -> None:
        """Mark a box in mm as taken."""
        cells = self._slice(box)
        if cells is not None:
            self.cells[cells] = True


def _around(box: Box, width: float, height: float) -> list[tuple[float, float, int, float]]:
    """Return text centres around a courtyard box, as (x, y, rotation, cost), cheapest first.

    ``width`` and ``height`` are the upright text's. Above and below come
    first, then turned to the left and right, then upright beside it, then
    turned above and below, which is the spot that fits in a narrow column
    beside an upright part, between a slot and an IC's pads, for example.
    """
    cx, cy = (box[0] + box[2]) / 2, (box[1] + box[3]) / 2
    bw, bh = box[2] - box[0], box[3] - box[1]
    spots = []
    for gap in (0.05, 0.25, 0.5, 0.8):
        for dx in sorted({0.0, 0.5, -0.5, 1.0, -1.0, (bw - width) / 2, -(bw - width) / 2}, key=abs):
            spots.append((cx + dx, box[1] - gap - height / 2, 0, gap + 0.3 * abs(dx)))
            spots.append((cx + dx, box[3] + gap + height / 2, 0, gap + 0.3 * abs(dx) + 0.01))
        for dy in sorted({0.0, 0.5, -0.5, 1.0, -1.0, (bh - width) / 2, -(bh - width) / 2}, key=abs):
            spots.append((box[0] - gap - height / 2, cy + dy, 90, gap + 0.3 * abs(dy) + 0.2))
            spots.append((box[2] + gap + height / 2, cy + dy, 90, gap + 0.3 * abs(dy) + 0.21))
        for dy in (0.0, 0.4, -0.4):
            spots.append((box[0] - gap - width / 2, cy + dy, 0, gap + 0.3 * abs(dy) + 0.3))
            spots.append((box[2] + gap + width / 2, cy + dy, 0, gap + 0.3 * abs(dy) + 0.31))
        for dx in sorted({0.0, 0.4, -0.4, (bw - height) / 2, -(bw - height) / 2}, key=abs):
            spots.append((cx + dx, box[1] - gap - width / 2, 90, gap + 0.3 * abs(dx) + 0.4))
            spots.append((cx + dx, box[3] + gap + width / 2, 90, gap + 0.3 * abs(dx) + 0.41))
    return sorted(spots, key=lambda spot: spot[3])


def _within(box: Box) -> list[tuple[float, float, int, float]]:
    """Return text centres inside a large part's courtyard box, along its longer side first."""
    cx, cy = (box[0] + box[2]) / 2, (box[1] + box[3]) / 2
    along = 0 if box[2] - box[0] >= box[3] - box[1] else 90
    spots = []
    for rotation in (along, 90 - along):
        for t in (0.0, 0.5, -0.5, 1.0, -1.0, 1.5, -1.5, 2.0, -2.0):
            for u in (0.0, 0.6, -0.6, 1.2, -1.2):
                x, y = (cx + u, cy + t) if rotation == 0 else (cx + t, cy + u)
                spots.append((x, y, rotation, abs(t) + abs(u) + (0.0 if rotation == along else 0.5)))
    return sorted(spots, key=lambda spot: spot[3])


def place_designators(layout: Layout, parts: Iterable[str] | None = None, size: float = 1.0,
                      thickness: float = 0.15, pad_clearance: float = 0.2, silk_clearance: float = 0.15,
                      edge_clearance: float = 0.3, reach: float = 1.0, margin: float = 0.25,
                      inside_area: float = 12.0) -> Designators:
    """Place the designators of the parts beside them where they fit; hide the others.

    Parameters
    ----------
    layout
        The loaded board; nothing is saved.
    parts
        The parts to mark, by default every part with pads in the bill of
        materials except mounting holes and net ties. The designators of
        other parts stay as they are and count as silkscreen to keep clear of.
    size, thickness
        Text height and stroke in mm, by default the common legend minimum
        of 1.0 and 0.15 mm.
    pad_clearance, silk_clearance, edge_clearance
        Distances the text keeps from pads, mask openings and holes, from
        other silkscreen, and from the board edge.
    reach
        The farthest the text's outline may lie from its part's courtyard.
    margin
        How much nearer another part may be before the text is ambiguous,
        as the linter's ``designator_margin_mm`` measures it.
    inside_area
        Courtyard area in mm² from which a part without room beside it may
        take its designator inside its own outline.

    Raises
    ------
    RuntimeError
        If Pillow or numpy is missing; KiCad's bundled Python provides both.
    ValueError
        If the board has no outline.
    """
    from .layout import require

    require("placing designators", "numpy", "PIL")
    kicad, board = layout._kicad, layout._board  # the helper's own board
    box = layout.board_box()
    if box is None:
        raise ValueError("the board has no outline yet; draw it before placing designators")
    if parts is None:
        chosen = [fp for fp in board.GetFootprints() if len(fp.Pads()) and not fp.IsExcludedFromBOM()
                  and not re.search(MOUNTING_HOLES, f"{fp.GetReference()} {fp.GetFPID().GetLibItemName()}")
                  and not re.search(NET_TIES, f"{fp.GetReference()} {fp.GetFPID().GetLibItemName()}")]
    else:
        chosen = [layout._find(key) for key in parts]
    keys = {layout._key_of(fp) for fp in chosen}
    for fp in chosen:
        fp.Reference().SetVisible(False)
    rasters = {side: _obstacles(layout, side, box, keys, pad_clearance, silk_clearance, edge_clearance)
               for side in ("front", "back")}
    bodies = {key: layout._box(fp) for key, fp in ((layout._key_of(fp), fp) for fp in board.GetFootprints())}
    sides = {layout._key_of(fp): "back" if fp.IsFlipped() else "front" for fp in board.GetFootprints()}

    def order(fp: Any) -> tuple[bool, float]:
        b = layout._box(fp)
        return (not str(fp.GetReference()).startswith(FIRST), -(b[2] - b[0]) * (b[3] - b[1]))

    result = Designators()
    for fp in sorted(chosen, key=order):
        key = layout._key_of(fp)
        side = sides[key]
        label = fp.Reference()
        label.SetLayer(kicad.B_SilkS if side == "back" else kicad.F_SilkS)
        label.SetMirrored(side == "back")
        label.SetTextSize(kicad.VECTOR2I(kicad.FromMM(size), kicad.FromMM(size)))
        label.SetTextThickness(kicad.FromMM(thickness))
        offsets = {}
        for rotation in (0, 90):  # the strokes' box around the text position, as the linter measures it
            label.SetTextAngleDegrees(float(rotation))
            label.SetTextPos(kicad.VECTOR2I(0, 0))
            shape = label.GetEffectiveTextShape().BBox()
            offsets[rotation] = (shape.GetLeft() / 1e6, shape.GetTop() / 1e6, shape.GetRight() / 1e6,
                                 shape.GetBottom() / 1e6)
        own = bodies[key]
        others = [b for k, b in bodies.items() if k != key and sides[k] == side]
        width, height = offsets[0][2] - offsets[0][0], offsets[0][3] - offsets[0][1]
        large = (own[2] - own[0]) * (own[3] - own[1]) >= inside_area
        tries = [(spot, False) for spot in _around(own, width, height)]
        tries += [(spot, True) for spot in _within(own)] if large else []
        placed = False
        for (x, y, rotation, _), inside in tries:
            o = offsets[rotation]
            half_w, half_h = (o[2] - o[0]) / 2, (o[3] - o[1]) / 2
            text = (x - half_w, y - half_h, x + half_w, y + half_h)
            if not rasters[side].free(text):
                continue
            if any(_overlaps(text, _shrunk(b, BODY_MM)) for b in others):
                continue  # over another part's body
            if not inside and _overlaps(text, _shrunk(own, BODY_MM)):
                continue  # over its own body, unreadable once the part is fitted
            distance = _gap(text, own)
            if not inside and (distance > reach or any(_gap(text, b) + margin < distance for b in others)):
                continue
            anchor = (x - (o[0] + o[2]) / 2, y - (o[1] + o[3]) / 2)
            label.SetTextAngleDegrees(float(rotation))
            label.SetTextPos(layout._point(*anchor))
            label.SetKeepUpright(True)
            label.SetVisible(True)
            rasters[side].take(_shrunk(text, -silk_clearance))
            result.shown.append(key)
            placed = True
            break
        if not placed:
            label.SetVisible(False)
            result.hidden.append(key)
    from .layout import natural

    result.shown.sort(key=natural)
    result.hidden.sort(key=natural)
    return result


def _overlaps(a: Box, b: Box) -> bool:
    """Return whether two boxes share area."""
    return a[0] < b[2] and b[0] < a[2] and a[1] < b[3] and b[1] < a[3]


def _shrunk(box: Box, by: float) -> Box:
    """Return a box made smaller on every side by ``by``, or larger for a negative ``by``."""
    return (box[0] + by, box[1] + by, box[2] - by, box[3] - by)


def _obstacles(layout: Layout, side: str, box: Box, marking: set[str], pad_clearance: float, silk_clearance: float,
               edge_clearance: float) -> _Raster:
    """Return the raster of one side: off the board, the edge, pads, holes and silkscreen, with their clearances.

    Designators of the parts in ``marking`` are left out; they are being placed.
    """
    kicad, board = layout._kicad, layout._board
    raster = _Raster((box[0] - 1.0, box[1] - 1.0, box[2] + 1.0, box[3] + 1.0))
    error = kicad.FromMM(0.005)
    front = side == "front"
    copper, silk, mask = ((kicad.F_Cu, kicad.F_SilkS, kicad.F_Mask) if front else
                          (kicad.B_Cu, kicad.B_SilkS, kicad.B_Mask))
    outline = kicad.SHAPE_POLY_SET()
    board.GetBoardPolygonOutlines(outline, True)
    outline.Fracture()
    raster.cells |= raster.polygons(outline, inside=True)

    def shape(item: Any, layer: int, clearance: float) -> None:
        polygons = kicad.SHAPE_POLY_SET()
        if item.GetClass() in ("PCB_TEXT", "PCB_FIELD", "PCB_TEXTBOX"):
            item.TransformTextToPolySet(polygons, kicad.FromMM(clearance), error, kicad.ERROR_OUTSIDE)
        else:
            item.TransformShapeToPolygon(polygons, layer, kicad.FromMM(clearance), error, kicad.ERROR_OUTSIDE)
        polygons.Fracture()
        raster.add(polygons)

    for drawing in board.GetDrawings():
        if drawing.GetLayer() == kicad.Edge_Cuts:
            shape(drawing, kicad.Edge_Cuts, edge_clearance)
        elif drawing.GetLayer() in (silk, mask):
            shape(drawing, drawing.GetLayer(), silk_clearance)
    for fp in board.GetFootprints():
        for pad in fp.Pads():
            if pad.HasHole():
                polygons = kicad.SHAPE_POLY_SET()
                pad.GetEffectiveHoleShape().TransformToPolygon(polygons, error, kicad.ERROR_OUTSIDE)
                polygons.Inflate(kicad.FromMM(pad_clearance), kicad.CORNER_STRATEGY_ROUND_ALL_CORNERS, error)
                polygons.Fracture()
                raster.add(polygons)
            for layer in (copper, mask):
                if pad.IsOnLayer(layer):
                    shape(pad, layer, pad_clearance)
                    break
        for item in fp.GraphicalItems():
            if item.GetLayer() in (silk, mask) and (not hasattr(item, "IsVisible") or item.IsVisible()):
                shape(item, item.GetLayer(), silk_clearance)
        for text in fp.GetFields():
            ours = text.IsReference() and layout._key_of(fp) in marking
            if text.GetLayer() == silk and text.IsVisible() and not ours:
                shape(text, silk, silk_clearance)
    for via in board.GetTracks():
        if via.GetClass() == "PCB_VIA":
            polygons = kicad.SHAPE_POLY_SET()
            via.GetEffectiveHoleShape().TransformToPolygon(polygons, error, kicad.ERROR_OUTSIDE)
            polygons.Fracture()
            raster.add(polygons)
    return raster
