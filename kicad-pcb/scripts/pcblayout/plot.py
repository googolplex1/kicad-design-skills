"""Flat pictures of board layers around a target: the copper of chosen layers, or the silkscreen over the parts.

The 3D view (``view.py``) shows the board as built, with solder mask and
silkscreen over the copper. These pictures draw the layers themselves, for
reviewing routing and markings. KiCad turns each item into polygons and
Pillow, which KiCad's bundled Python provides, fills them. Zones are drawn
as filled in the saved file; the layout helper's ``save()`` refills them.
The board is never written.
"""

from __future__ import annotations

from collections.abc import Sequence
from pathlib import Path
from typing import Any

from .geometry import Rect, segment_meets_box
from .layout import Layout, require
from .view import MARGIN_MM, MIN_SIZE_MM, PIXELS, UNROUTED, region

# KiCad's default layer colours, so that a picture reads like the editor.
COPPER_COLOURS = {"F.Cu": (200, 52, 52), "B.Cu": (77, 127, 196), "In1.Cu": (127, 200, 127),
                  "In2.Cu": (206, 125, 44), "In3.Cu": (79, 203, 203), "In4.Cu": (219, 98, 139),
                  "In5.Cu": (167, 165, 198), "In6.Cu": (40, 204, 217)}
OTHER_COPPER = ((120, 180, 60), (180, 120, 200), (200, 200, 90), (90, 160, 160))
COPPER_OPACITY = 0.85  # tracks, pads and vias
FILL_OPACITY = 0.4  # zone fills: a tint under the tracks of every layer in the picture
HOLE = (0, 0, 0)
EDGE = (230, 230, 230)
COURTYARD = (110, 110, 110)
PAPER = (255, 255, 255)
SILK = (0, 0, 0)
FAB = (150, 150, 150)
PAD = (225, 225, 225)
SILK_COURTYARD = (150, 190, 230)
MAX_ERROR_MM = 0.005
TEXTS = frozenset({"PCB_TEXT", "PCB_FIELD", "PCB_TEXTBOX"})


class _Canvas:
    """A square picture of a board region; it turns board nanometres into pixels and fills KiCad polygons."""

    def __init__(self, seen: Rect, pixels: int, mirrored: bool, background: tuple[int, int, int]) -> None:
        """Start an empty picture of the region ``seen`` in mm, mirrored when seen from below."""
        from PIL import Image  # type: ignore[import-not-found, unused-ignore]

        self.seen, self.pixels, self.mirrored = seen, pixels, mirrored
        self.scale = pixels / (seen[2] - seen[0])
        self.image = Image.new("RGB", (pixels, pixels), background)

    def to_pixels(self, x: float, y: float) -> tuple[float, float]:
        """Return the pixel of a board point in mm."""
        left = (self.seen[2] - x) if self.mirrored else (x - self.seen[0])
        return left * self.scale, (y - self.seen[1]) * self.scale

    def mask(self, polygons: Any) -> Any:
        """Return a mask with the outlines of a fractured KiCad polygon set filled."""
        from PIL import Image, ImageDraw  # type: ignore[import-not-found, unused-ignore]

        mask = Image.new("L", self.image.size, 0)
        draw = ImageDraw.Draw(mask)
        for i in range(polygons.OutlineCount()):
            chain = polygons.Outline(i)
            points = [self.to_pixels(chain.CPoint(j).x / 1e6, chain.CPoint(j).y / 1e6) for j in range(chain.PointCount())]
            if len(points) >= 3:
                draw.polygon(points, fill=255)
        return mask

    def paint(self, polygons: Any, colour: tuple[int, int, int], opacity: float = 1.0) -> None:
        """Fill a KiCad polygon set in a colour, over what is drawn already."""
        from PIL import Image  # type: ignore[import-not-found, unused-ignore]

        if not polygons.OutlineCount():
            return
        mask = self.mask(polygons)
        if opacity < 1.0:
            mask = mask.point(lambda value: int(value * opacity))
        self.image.paste(Image.new("RGB", self.image.size, colour), (0, 0), mask)


def _in_view(item: Any, seen: Rect) -> bool:
    """Return whether an item's box meets the region in mm."""
    box = item.GetBoundingBox()
    return not (box.GetRight() / 1e6 < seen[0] or box.GetLeft() / 1e6 > seen[2]
                or box.GetBottom() / 1e6 < seen[1] or box.GetTop() / 1e6 > seen[3])


def _shapes(pcbnew: Any, board: Any, layer: int, seen: Rect, with_zones: bool = True, values: bool = True) -> Any:
    """Return the polygons of every item on one layer that reaches into the region, fractured for filling.

    Without ``values``, parts' value fields are left out, as on a
    fabrication layer where they would cover the parts.
    """
    polygons = pcbnew.SHAPE_POLY_SET()
    error = pcbnew.FromMM(MAX_ERROR_MM)
    items: list[Any] = [t for t in board.GetTracks() if t.IsOnLayer(layer)]
    items += [d for d in board.GetDrawings() if d.GetLayer() == layer]
    for fp in board.GetFootprints():
        items += [p for p in fp.Pads() if p.IsOnLayer(layer)]
        items += [g for g in fp.GraphicalItems() if g.GetLayer() == layer]
        items += [f for f in fp.GetFields() if f.GetLayer() == layer and (values or not f.IsValue())]
    for item in items:
        if not _in_view(item, seen):
            continue
        try:
            if item.GetClass() in TEXTS:  # their shape is the filled text box; draw the letters instead
                if item.IsVisible():
                    item.TransformTextToPolySet(polygons, 0, error, pcbnew.ERROR_INSIDE)
            else:
                item.TransformShapeToPolygon(polygons, layer, 0, error, pcbnew.ERROR_INSIDE)
        except (TypeError, AttributeError, RuntimeError):
            continue  # an item kind without a copper or graphic shape, such as a reference image
    if with_zones:
        polygons.Append(_fills(pcbnew, board, layer))
    polygons.Fracture()
    return polygons


def _fills(pcbnew: Any, board: Any, layer: int) -> Any:
    """Return the zone fills on one layer, fractured for filling."""
    polygons = pcbnew.SHAPE_POLY_SET()
    for zone in board.Zones():
        if not zone.GetIsRuleArea() and zone.IsOnLayer(layer):
            polygons.Append(zone.GetFilledPolysList(layer))
    polygons.Fracture()
    return polygons


def _holes(pcbnew: Any, board: Any, seen: Rect) -> Any:
    """Return the drill holes of vias and pads in the region as polygons."""
    polygons = pcbnew.SHAPE_POLY_SET()
    error = pcbnew.FromMM(MAX_ERROR_MM)
    for via in board.GetTracks():
        if via.GetClass() == "PCB_VIA" and _in_view(via, seen):
            via.GetEffectiveHoleShape().TransformToPolygon(polygons, error, pcbnew.ERROR_INSIDE)
    for fp in board.GetFootprints():
        for pad in fp.Pads():
            if pad.HasHole() and _in_view(pad, seen):
                pad.GetEffectiveHoleShape().TransformToPolygon(polygons, error, pcbnew.ERROR_INSIDE)
    polygons.Fracture()
    return polygons


def _square(layout: Layout, target: str, size: float | None) -> tuple[Rect, str, str]:
    """Return the region around a target in mm, its description and its side, as the 3D view chooses them."""
    box, described, side = region(layout, target)
    span = size if size is not None else max(MIN_SIZE_MM, box[2] - box[0] + 2 * MARGIN_MM,
                                             box[3] - box[1] + 2 * MARGIN_MM)
    if span <= 0:
        raise ValueError("the picture size must be above 0 mm")
    cx, cy = (box[0] + box[2]) / 2, (box[1] + box[3]) / 2
    return (cx - span / 2, cy - span / 2, cx + span / 2, cy + span / 2), described, side


def copper(board: str | Path, target: str, out: str | Path, layers: Sequence[str] | None = None,
           size: float | None = None, side: str | None = None, pixels: int = PIXELS) -> str:
    """Write a picture of the copper layers around a target and return a description of it.

    Each layer is drawn in KiCad's colour, the far layers first: all zone
    fills as a tint, then the tracks, pads and vias strongly, so that the
    tracks of every chosen layer show. Drill holes are black, the outline
    and courtyards thin lines and the unrouted connections yellow. ``layers`` are copper layer names, by
    default all of them; ``side`` is ``top`` (the default) or ``bottom``,
    which mirrors the picture as seen from below.
    """
    require("a copper picture", "PIL")
    import pcbnew  # type: ignore[import-not-found]

    layout = Layout(board)
    seen, described, _ = _square(layout, target, size)
    chosen = list(layers) if layers else layout.copper_layers
    unknown = [name for name in chosen if name not in layout.copper_layers]
    if unknown:
        raise ValueError(f"no copper layer {unknown[0]!r}; the board has {', '.join(layout.copper_layers)}")
    below = side in ("bottom", "back")
    order = sorted(chosen, key=layout.copper_layers.index, reverse=not below)  # the far layers first
    canvas = _Canvas(seen, pixels, below, (0, 0, 0))
    raw = layout._board  # the picture reads the loaded board and never writes it
    spare = iter(OTHER_COPPER)
    colours = {name: COPPER_COLOURS.get(name) or next(spare, (200, 200, 200)) for name in order}
    for name in order:  # every layer's fill first, as a tint, so that no fill covers another layer's tracks
        canvas.paint(_fills(pcbnew, raw, raw.GetLayerID(name)), colours[name], FILL_OPACITY)
    for name in order:
        canvas.paint(_shapes(pcbnew, raw, raw.GetLayerID(name), seen, with_zones=False), colours[name], COPPER_OPACITY)
    legend = list(order)
    canvas.paint(_holes(pcbnew, raw, seen), HOLE)
    _outlines(pcbnew, raw, canvas, seen, below)
    lines = [c for c in layout.unrouted() if segment_meets_box(c.start, c.end, seen)]
    _unrouted(canvas, lines)
    out = Path(out)
    out.parent.mkdir(parents=True, exist_ok=True)
    canvas.image.save(out)
    names = ", ".join(f"{name} {_colour_name(COPPER_COLOURS.get(name))}" for name in reversed(legend))
    seen_from = "seen from below, left and right swapped" if below else "seen from above"
    text = [(f"Wrote {out.name}: copper of {described}, {seen[2] - seen[0]:.1f} mm square, {seen_from}; "
             f"layers {names}, drill holes black"),
            f"Unrouted connections in view, drawn in yellow: {len(lines)}"]
    text += [f"  {c.first} to {c.second} ({c.net}), {c.length:.1f} mm" for c in lines]
    return "\n".join(text)


def silkscreen(board: str | Path, target: str, out: str | Path, size: float | None = None, side: str | None = None,
               pixels: int = PIXELS) -> str:
    """Write a picture of one side's silkscreen over its pads, fabrication outlines and courtyards.

    The silkscreen is black on white; pads are light grey, the fabrication
    layer mid grey and courtyards light blue, so that a reader sees which
    marking belongs to which part. A part on the back, or ``side="bottom"``,
    shows the back side as seen from below.
    """
    require("a silkscreen picture", "PIL")
    import pcbnew  # type: ignore[import-not-found]

    layout = Layout(board)
    seen, described, own_side = _square(layout, target, size)
    below = (side in ("bottom", "back")) if side is not None else own_side == "bottom"
    prefix = "B." if below else "F."
    raw = layout._board  # the picture reads the loaded board and never writes it
    canvas = _Canvas(seen, pixels, below, PAPER)
    copper_layer = raw.GetLayerID(f"{prefix}Cu")
    canvas.paint(_shapes(pcbnew, raw, copper_layer, seen, with_zones=False), PAD)
    canvas.paint(_shapes(pcbnew, raw, raw.GetLayerID(f"{prefix}Fab"), seen, values=False), FAB)
    canvas.paint(_shapes(pcbnew, raw, raw.GetLayerID(f"{prefix}CrtYd"), seen), SILK_COURTYARD)
    canvas.paint(_shapes(pcbnew, raw, raw.GetLayerID("Edge.Cuts"), seen), SILK)
    canvas.paint(_shapes(pcbnew, raw, raw.GetLayerID(f"{prefix}SilkS"), seen), SILK)
    out = Path(out)
    out.parent.mkdir(parents=True, exist_ok=True)
    canvas.image.save(out)
    return (f"Wrote {out.name}: {'back' if below else 'front'} silkscreen of {described}, "
            f"{seen[2] - seen[0]:.1f} mm square{', seen from below, left and right swapped' if below else ''}; "
            "silkscreen black, pads light grey, fabrication layer grey, courtyards light blue")


def _outlines(pcbnew: Any, board: Any, canvas: _Canvas, seen: Rect, below: bool) -> None:
    """Draw the board outline and the courtyards of the side in view as thin lines."""
    canvas.paint(_shapes(pcbnew, board, board.GetLayerID("B.CrtYd" if below else "F.CrtYd"), seen), COURTYARD)
    canvas.paint(_shapes(pcbnew, board, board.GetLayerID("Edge.Cuts"), seen), EDGE)


def _unrouted(canvas: _Canvas, lines: Sequence[Any]) -> None:
    """Draw unrouted connections as yellow lines with circles at their pads."""
    from PIL import ImageDraw  # type: ignore[import-not-found, unused-ignore]

    draw = ImageDraw.Draw(canvas.image)
    for connection in lines:
        start, end = canvas.to_pixels(*connection.start), canvas.to_pixels(*connection.end)
        draw.line([start, end], fill=UNROUTED, width=2)
        for x, y in (start, end):
            draw.ellipse((x - 4, y - 4, x + 4, y + 4), outline=UNROUTED, width=2)


def _colour_name(colour: tuple[int, int, int] | None) -> str:
    """Return a word for a layer colour in the description."""
    names = {(200, 52, 52): "red", (77, 127, 196): "blue", (127, 200, 127): "green", (206, 125, 44): "orange",
             (79, 203, 203): "cyan", (219, 98, 139): "pink", (167, 165, 198): "lilac", (40, 204, 217): "turquoise"}
    return names.get(colour, "other colour") if colour else "other colour"
