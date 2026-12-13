"""Print the tables a layout script is written from: parts, nets, pads, unrouted connections and candidates.

Read-only: neither the board nor its stored set is written. ``--view``
writes a PNG and nothing else.
"""

from __future__ import annotations

import argparse
from collections.abc import Sequence
from pathlib import Path
import re
import sys

from . import drawing, plot
from .candidates import table, untracked_folder
from .geometry import Point, segments_cross, turned_direction
from .layout import Connection, Layout, PartInfo, natural
from .tables import columns as _table
from .view import view

OWN_DIRECTIONS = ("right", "down", "left", "up")


def turned(part: PartInfo) -> str:
    """Return a line saying where a turned front part's own sides face on the board, or an empty string.

    A block around the part as its anchor takes the part's own directions,
    so this is where the block's directions point.
    """
    if part.side != "front" or part.rotation % 90 or not part.rotation % 360:
        return ""
    faces = [turned_direction(name, part.rotation) for name in OWN_DIRECTIONS]
    return (f"\nTurned by {part.rotation:g}, its own right, down, left and up face {faces[0]}, {faces[1]}, "
            f"{faces[2]} and {faces[3]} on the board; so do the directions of a block around it")


def areas(layout: Layout, found: Sequence[PartInfo]) -> str:
    """Return the courtyard area of each side, and of each block, next to the area inside the outline.

    The totals add up each part's courtyard, so they leave out the room that
    routing, markings and test access need between parts.
    """
    sides = {"front": 0.0, "back": 0.0}
    blocks: dict[str, float] = {}
    for part in found:
        area = layout.courtyard_area(part.key)
        sides[part.side] += area
        if part.block:
            blocks[part.block] = blocks.get(part.block, 0.0) + area
    front, back = sides["front"], sides["back"]
    outline = layout.board_area()
    if outline:
        text = (f"Area in square mm: outline {outline:.2f}; courtyards on the front {front:.2f} "
                f"({100 * front / outline:.0f} % of the outline), on the back {back:.2f} ({100 * back / outline:.0f} %)")
    else:
        text = f"Area in square mm: no outline yet; courtyards on the front {front:.2f}, on the back {back:.2f}"
    if blocks:
        text += "\nCourtyards of each block in square mm: " + ", ".join(
            f"{name} {area:.2f}" for name, area in sorted(blocks.items()))
    return text


def overview(layout: Layout) -> str:
    """Return the board's size and layers, its courtyard areas, the parts table and the nets table.

    The parts table has a block column when the board has blocks.
    """
    box = layout.board_box()
    size = "no outline yet" if box is None else (
        f"outline {box[2] - box[0]:.2f} x {box[3] - box[1]:.2f} mm from ({box[0]:.2f}, {box[1]:.2f})")
    found = sorted(layout.parts(), key=lambda part: natural(part.key))
    text = f"Board: {size}; copper layers {', '.join(layout.copper_layers)}\n{areas(layout, found)}\n\n"
    blocks = any(part.block for part in found)
    parts = [("part", "value", "footprint", "side", "x", "y", "rotation", "width", "height", "pads")
             + (("block",) if blocks else ())]
    for part in found:
        parts.append((part.key, part.value, part.footprint, part.side, f"{part.x:.2f}", f"{part.y:.2f}",
                      f"{part.rotation:g}", f"{part.width:.2f}", f"{part.height:.2f}", str(part.pads))
                     + ((part.block or "-",) if blocks else ()))
    nets = [(net, " ".join(pads)) for net, pads in sorted(layout.nets().items())]
    text += "Parts: origin, rotation and courtyard size in mm\n" + _table(parts)
    if nets:
        text += "\n\nNets: the pads each net joins\n" + _table(nets)
    return text


def pads(layout: Layout, keys: Sequence[str]) -> str:
    """Return, for each named part, its shape at rotation 0 and its pads table."""
    note = ("Pads: centre and size in mm. own x and own y are measured from the part's origin with the part "
            "at rotation 0;\nthey show on which side of the part its pads, its body or its opening are.")
    blocks = [note]
    for key in keys:
        part = layout.part(key)
        box, offsets = layout.own_frame(key)
        rows = [("pad", "net", "x", "y", "own x", "own y", "width", "height", "layers")]
        for pad, (own_x, own_y) in zip(layout.pads(key), offsets):
            rows.append((pad.name, pad.net or "-", f"{pad.x:.3f}", f"{pad.y:.3f}", f"{own_x:.3f}", f"{own_y:.3f}",
                         f"{pad.box[2] - pad.box[0]:.2f}", f"{pad.box[3] - pad.box[1]:.2f}", ",".join(pad.layers)))
        blocks.append(
            f"{part.key} {part.footprint}: origin at ({part.x:.2f}, {part.y:.2f}), rotation {part.rotation:g}, "
            f"{part.side}\nAt rotation 0 its courtyard spans own x {box[0]:.2f} to {box[2]:.2f} and own y "
            f"{box[1]:.2f} to {box[3]:.2f}{turned(part)}\n" + _table(rows))
    total = sum(layout.courtyard_area(key) for key in keys)
    blocks.append(f"Courtyards of {', '.join(keys)} together: {total:.2f} square mm")
    return "\n\n".join(blocks)


SIDED_PADS = 6  # a part with this many pads or more leaves its pins on the side they sit on, as an IC does
SIDE_MM = 1.5  # how near its courtyard edge a pad sits to leave on that side


def _side(part: PartInfo | None, pad: Point) -> Point | None:
    """Return the outward direction of the courtyard edge a pad leaves by, or None for a part without sides."""
    if part is None or part.pads < SIDED_PADS:
        return None
    box = part.box
    edges = {(-1.0, 0.0): pad[0] - box[0], (1.0, 0.0): box[2] - pad[0],
             (0.0, -1.0): pad[1] - box[1], (0.0, 1.0): box[3] - pad[1]}
    normal, gap = min(edges.items(), key=lambda edge: edge[1])
    return normal if gap <= SIDE_MM else None


def reversed_bundles(connections: Sequence[Connection], parts: dict[str, PartInfo] | None = None) -> list[str]:
    """Return a line for each pair of parts whose connections must mostly cross one another: the order is reversed.

    Lines that leave a package westwards and arrive at a connector to the
    east wrap round the package and arrive in reverse order, so every pair
    of them must cross once, which costs a layer change for most lines.
    With ``parts``, a part with many pads leaves each pin on the side of its
    courtyard the pad sits at; a bundle that leaves away from the other part
    wraps, which reverses its order once. Lines leaving different sides of
    a part are separate bundles. Three lines or more in a bundle, more than
    half of whose pairs must cross, count.
    """
    known = parts or {}
    groups: dict[tuple[str, str, Point | None, Point | None], list[Connection]] = {}
    for c in connections:
        refs = (c.first.partition(".")[0], c.second.partition(".")[0])
        if refs[0] == refs[1]:
            continue
        line = c if refs[0] < refs[1] else Connection(c.net, c.second, c.first, c.end, c.start)
        a, b = sorted(refs)
        key = (a, b, _side(known.get(a), line.start), _side(known.get(b), line.end))
        groups.setdefault(key, []).append(line)
    found = []
    for (a, b, side_a, side_b), lines in sorted(groups.items(), key=lambda item: (item[0][0], item[0][1])):
        if len(lines) < 3:
            continue
        flips = 0
        for side, own_end in ((side_a, True), (side_b, False)):
            if side is None:
                continue
            away = sum(1 for c in lines
                       if side[0] * ((c.end if own_end else c.start)[0] - (c.start if own_end else c.end)[0])
                       + side[1] * ((c.end if own_end else c.start)[1] - (c.start if own_end else c.end)[1]) < 0)
            flips += away * 2 > len(lines)
        pairs = [(p, q) for i, p in enumerate(lines) for q in lines[i + 1:]]
        crossing = sum(1 for p, q in pairs if not {p.start, p.end} & {q.start, q.end}
                       and segments_cross((p.start, p.end), (q.start, q.end)) != bool(flips % 2))
        if crossing * 2 > len(pairs):
            found.append(f"{a} to {b}: {crossing} of {len(pairs)} pairs of their {len(lines)} lines cross, so the "
                         f"order is reversed; turn or mirror one part, move it to the other side, or swap "
                         f"interchangeable pins while the schematic is open")
    return found


def unrouted(layout: Layout, block: str | None) -> str:
    """Return the unrouted connections, each with what lies between its pads.

    With ``block``, only connections with a pad on one of the block's parts.
    The zone fills are those saved in the file.
    """
    connections = layout.unrouted()
    if block is not None:
        members = layout.blocks().get(block)
        if members is None:
            raise ValueError(f"no block {block!r} on the board; its blocks are {', '.join(layout.blocks()) or 'none'}")
        keys = set(members)
        connections = [c for c in connections if {c.first.partition(".")[0], c.second.partition(".")[0]} & keys]
    lines = [f"Unrouted connections: {len(connections)}" + (f" with a pad in block {block}" if block else "")]
    lines += [f"{c.first} to {c.second} ({c.net}), {c.length:.1f} mm: {layout.explain(c)}" for c in connections]
    bundles = reversed_bundles(connections, {part.key: part for part in layout.parts()})
    if bundles:
        lines.append(f"Bundles in reverse order: {len(bundles)}")
        lines += [f"  {line}" for line in bundles]
    return "\n".join(lines)


def main(argv: Sequence[str] | None = None) -> int:
    """Run the command line. Exit 0: printed; 2: invalid input or no usable ``pcbnew``."""
    parser = argparse.ArgumentParser(
        prog="pcb_layout.py",
        description="Print what a layout script needs to know about a board. Without parts: all parts and nets. "
                    "With parts: their pads. The board is never written.")
    parser.add_argument("board", type=Path, help="the .kicad_pcb file")
    parser.add_argument("parts", nargs="*", help="references of the parts whose pads to print, such as U1 C3")
    parser.add_argument("--unrouted", action="store_true",
                        help="list the unrouted connections and what lies between their pads on each copper layer")
    parser.add_argument("--block", help="with --unrouted, only connections that reach this block")
    parser.add_argument("--compare", nargs="+", type=Path, metavar="CANDIDATE",
                        help="measure these copies of the board side by side with it, against its stored set")
    parser.add_argument("--stage", default="placement", help="with --compare, the check stage (default placement)")
    parser.add_argument("--config", type=Path, help="with --compare, the linter's TOML configuration "
                                                    "(default: pcblint.toml beside the board, when there is one)")
    parser.add_argument("--view", metavar="TARGET",
                        help="write a PNG of a block, part, pad such as U1.7, or point such as 20,15, "
                             "cut from KiCad's 3D render, with the unrouted connections drawn over it")
    parser.add_argument("--copper", metavar="TARGET",
                        help="write a flat PNG of the copper layers around a target, each layer in its colour, "
                             "with drill holes and unrouted connections")
    parser.add_argument("--layers", help="with --copper, the copper layers, comma-separated (default: all)")
    parser.add_argument("--silk", metavar="TARGET",
                        help="write a flat PNG of one side's silkscreen over its pads, fabrication outlines and "
                             "courtyards around a target")
    parser.add_argument("--assembly", action="store_true",
                        help="write the assembly drawing: every part's outline and reference, top and bottom, as "
                             "PDF files (default: in an assembly folder beside the board; -o names another folder)")
    parser.add_argument("--size", type=float, help="with --view, --copper or --silk, the side of the square in mm")
    parser.add_argument("--side", choices=("top", "bottom"), help="with --view, --copper or --silk, the side to look at")
    parser.add_argument("-o", "--output", type=Path,
                        help="with --view, --copper or --silk, the PNG file (default: views/TARGET.png, "
                             "TARGET-copper.png or TARGET-silk.png beside the board, in a folder that Git leaves out)")
    args = parser.parse_args(argv)
    try:
        if args.compare:
            print(table(args.board, [(path.stem, path) for path in args.compare], args.stage, args.config))
            return 0
        if args.assembly:
            print(drawing.assembly(args.board, args.output or args.board.parent / "assembly"))
            return 0
        picture = args.view or args.copper or args.silk
        if picture:
            name = re.sub(r"[^A-Za-z0-9._-]+", "_", picture).strip("_") or "view"
            suffix = "-copper" if args.copper else "-silk" if args.silk else ""
            out = args.output or untracked_folder(args.board.parent / "views") / f"{name}{suffix}.png"
            if args.copper:
                layers = [layer.strip() for layer in args.layers.split(",")] if args.layers else None
                print(plot.copper(args.board, args.copper, out, layers, args.size, args.side))
            elif args.silk:
                print(plot.silkscreen(args.board, args.silk, out, args.size, args.side))
            else:
                print(view(args.board, args.view, out, args.size, args.side))
            return 0
        layout = Layout(args.board)
        if args.unrouted:
            print(unrouted(layout, args.block))
        else:
            print(pads(layout, args.parts) if args.parts else overview(layout))
    except ImportError as error:
        print(f"pcb_layout.py needs the {error.name or 'pcbnew'} module; run it with KiCad's bundled Python",
              file=sys.stderr)
        return 2
    except (OSError, RuntimeError, ValueError) as error:
        print(f"pcb_layout.py: {error}", file=sys.stderr)
        return 2
    return 0
