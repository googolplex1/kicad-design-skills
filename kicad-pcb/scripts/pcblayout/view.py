"""Crop a view of one block, part, pad or point from KiCad's 3D render, with unrouted connections drawn over it.

The board file is rendered as saved, with ``kicad-cli pcb render``. A second
render of a copy without 3D models finds where the board outline lies in
the image, because models that reach past the board edge would make the
image's opaque area larger than the board. Pillow, which KiCad's bundled
Python provides, cuts and scales the view. The board is never written.
"""

from __future__ import annotations

from dataclasses import dataclass
from pathlib import Path
import re
import subprocess
import tempfile
from typing import Any

from .geometry import Rect, segment_meets_box
from .layout import Layout

PIXELS = 800
MARGIN_MM = 2.0
MIN_SIZE_MM = 8.0
MAX_RENDER = 4000  # pixels along the longer side; larger renders take ten seconds and more
MAX_PPM = 50.0  # requested pixels per mm; the render reaches up to RENDER_ROOM times less
RENDER_ROOM = 1.4  # the render fits the board into part of the image; ask for this much more
BACKGROUND = (0, 16, 35)
UNROUTED = (255, 212, 0)
SIDES = {"front": "top", "back": "bottom", "top": "top", "bottom": "bottom"}


@dataclass(frozen=True)
class Projection:
    """Where the board outline lies in a render: pixels per mm and the pixel of the outline's corner.

    The bottom render is seen from below, so its x runs from the outline's
    right edge to its left.
    """

    scale: float
    left: float
    top: float
    outline: Rect
    mirrored: bool

    def to_pixels(self, x: float, y: float) -> tuple[float, float]:
        """Return the render pixel of a board point in mm."""
        x0, y0, x1, _ = self.outline
        return self.left + ((x1 - x) if self.mirrored else (x - x0)) * self.scale, self.top + (y - y0) * self.scale


def region(layout: Layout, target: str) -> tuple[Rect, str, str]:
    """Return the box a target covers in mm, a description of it, and the side it is seen from.

    A target is a block name, a part, a pad such as ``U1.7``, or a point
    ``x,y`` in mm. A part on the back is seen from below.
    """
    blocks = layout.blocks()
    if target in blocks:
        boxes = [layout.part(key).box for key in blocks[target]]
        box = (min(b[0] for b in boxes), min(b[1] for b in boxes), max(b[2] for b in boxes), max(b[3] for b in boxes))
        return box, f"block {target}", "top"
    point = re.fullmatch(r"\s*(-?[\d.]+)\s*,\s*(-?[\d.]+)\s*", target)
    if point:
        x, y = float(point.group(1)), float(point.group(2))
        return (x, y, x, y), f"point ({x:g}, {y:g})", "top"
    if "." in target:
        pad = layout.pad(target)
        side = "bottom" if layout.part(target.rpartition(".")[0]).side == "back" else "top"
        return (pad.x, pad.y, pad.x, pad.y), f"pad {target}", side
    try:
        part = layout.part(target)
    except ValueError:
        raise ValueError(f"no block, part or pad {target!r}; give a block name, a part such as U1, "
                         f"a pad such as U1.7, or a point such as 20,15. Its blocks are "
                         f"{', '.join(blocks) or 'none'}") from None
    return part.box, f"part {target}", "bottom" if part.side == "back" else "top"


def _render(cli: Path, board: Path, side: str, size: tuple[int, int], out: Path) -> None:
    """Render one side of a board file to a PNG with a transparent background."""
    done = subprocess.run([str(cli), "pcb", "render", "--side", side, "--background", "transparent",
                           "-w", str(size[0]), "-h", str(size[1]), "-o", str(out), str(board)],
                          capture_output=True, text=True, check=False)
    if done.returncode != 0 or not out.is_file():
        raise RuntimeError(f"kicad-cli could not render {board.name}: {(done.stderr or done.stdout).strip()}")


def _calibrate(image: Any, outline: Rect, mirrored: bool) -> Projection:
    """Match the opaque area of a render of the bare board to the outline box."""
    found = image.getchannel("A").point(lambda alpha: 255 if alpha > 128 else 0).getbbox()
    if found is None:
        raise RuntimeError("the render shows no board")
    left, top, right, bottom = found
    x0, y0, x1, y1 = outline
    sx, sy = (right - left) / (x1 - x0), (bottom - top) / (y1 - y0)
    if abs(sx - sy) > 0.01 * max(sx, sy):
        raise RuntimeError(f"the render does not match the board outline ({sx:.2f} and {sy:.2f} pixels per mm)")
    return Projection((sx + sy) / 2, left, top, outline, mirrored)


def view(board: str | Path, target: str, out: str | Path, size: float | None = None, side: str | None = None,
         pixels: int = PIXELS, cli: Path | None = None) -> str:
    """Write a square PNG view of a target and return a description of it.

    Parameters
    ----------
    board
        The board file, rendered as saved.
    target
        A block name, a part, a pad such as ``U1.7``, or a point ``x,y``.
    out
        The PNG file to write.
    size
        The side of the square in mm. By default the target's box with a
        margin of ``MARGIN_MM``, and at least ``MIN_SIZE_MM``.
    side
        ``top`` or ``bottom`` (``front`` and ``back`` also work); by default
        the side of the target's part.
    pixels
        The width and height of the PNG.
    cli
        The ``kicad-cli`` executable; found as the check command finds it
        when not given.
    """
    try:
        from PIL import Image, ImageDraw  # type: ignore[import-not-found, unused-ignore]
    except ImportError:
        raise RuntimeError("views need Pillow, which KiCad's bundled Python provides; run with that Python") from None

    from pcblint.drc import find_kicad_cli

    board = Path(board)
    layout = Layout(board)
    outline = layout.board_box()
    if outline is None:
        raise ValueError(f"{board.name} has no board outline yet, so there is nothing to render")
    box, described, own_side = region(layout, target)
    if side is not None and side not in SIDES:
        raise ValueError(f"unknown side {side!r}; use top or bottom")
    chosen = SIDES[side] if side is not None else own_side
    span = size if size is not None else max(MIN_SIZE_MM, box[2] - box[0] + 2 * MARGIN_MM,
                                             box[3] - box[1] + 2 * MARGIN_MM)
    if span <= 0:
        raise ValueError("the view size must be above 0 mm")
    centre = ((box[0] + box[2]) / 2, (box[1] + box[3]) / 2)
    seen = (centre[0] - span / 2, centre[1] - span / 2, centre[0] + span / 2, centre[1] + span / 2)
    lines = [c for c in layout.unrouted() if segment_meets_box(c.start, c.end, seen)]

    wanted = min(pixels / span * RENDER_ROOM, MAX_PPM)
    width, height = outline[2] - outline[0], outline[3] - outline[1]
    shrink = min(1.0, MAX_RENDER / (max(width, height) * wanted + 64))
    request = (int(width * wanted * shrink) + 64, int(height * wanted * shrink) + 64)
    executable = cli or find_kicad_cli()
    with tempfile.TemporaryDirectory() as folder:
        work = Path(folder)
        bare = work / "bare.kicad_pcb"
        _without_models(layout, bare)
        _render(executable, bare, chosen, request, work / "bare.png")
        _render(executable, board, chosen, request, work / "board.png")
        with Image.open(work / "bare.png") as image:
            projection = _calibrate(image, outline, chosen == "bottom")
        with Image.open(work / "board.png") as image:
            rendered = image.convert("RGBA")
    corners = [projection.to_pixels(x, y) for x, y in ((seen[0], seen[1]), (seen[2], seen[3]))]
    crop = (round(min(p[0] for p in corners)), round(min(p[1] for p in corners)),
            round(max(p[0] for p in corners)), round(max(p[1] for p in corners)))
    background = Image.new("RGBA", rendered.size, BACKGROUND + (255,))
    picture = Image.alpha_composite(background, rendered).crop(crop).convert("RGB")
    picture = picture.resize((pixels, pixels), Image.Resampling.LANCZOS)
    zoom = pixels / (crop[2] - crop[0])

    def spot(point: tuple[float, float]) -> tuple[float, float]:
        x, y = projection.to_pixels(*point)
        return (x - crop[0]) * zoom, (y - crop[1]) * zoom

    draw = ImageDraw.Draw(picture)
    for connection in lines:
        start, end = spot(connection.start), spot(connection.end)
        draw.line([start, end], fill=UNROUTED, width=2)
        for x, y in (start, end):
            draw.ellipse((x - 4, y - 4, x + 4, y + 4), outline=UNROUTED, width=2)
    out = Path(out)
    out.parent.mkdir(parents=True, exist_ok=True)
    picture.save(out)
    below = ", seen from below with left and right swapped" if chosen == "bottom" else ""
    text = [(f"Wrote {out.name}: {described}, {span:.1f} mm square around ({centre[0]:.2f}, {centre[1]:.2f}), "
             f"{chosen} side{below}, rendered at {projection.scale:.1f} pixels per mm")]
    text.append(f"Unrouted connections in view, drawn in yellow: {len(lines)}")
    text += [f"  {c.first} to {c.second} ({c.net}), {c.length:.1f} mm" for c in lines]
    return "\n".join(text)


def _without_models(layout: Layout, path: Path) -> None:
    """Save a copy of the loaded board without 3D models, so that only the board itself is opaque in a render."""
    import pcbnew  # type: ignore[import-not-found]

    board = pcbnew.LoadBoard(str(layout.path))
    for fp in board.GetFootprints():
        fp.Models().clear()
    if not pcbnew.SaveBoard(str(path), board, True):
        raise OSError(f"KiCad could not save {path}")
