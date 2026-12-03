"""Print the tables a layout script is written from: parts, nets and pads. Read-only."""

from __future__ import annotations

import argparse
from collections.abc import Sequence
from pathlib import Path
import re
import sys

from .layout import Layout


def _table(rows: Sequence[Sequence[str]]) -> str:
    """Return rows as left-aligned columns, two spaces apart."""
    widths = [max(len(row[i]) for row in rows) for i in range(len(rows[0]))]
    return "\n".join("  ".join(cell.ljust(width) for cell, width in zip(row, widths)).rstrip() for row in rows)


def _natural(key: str) -> tuple[str, int, str]:
    """Return a sort key that puts C2 before C10."""
    match = re.match(r"(\D*)(\d*)", key)
    assert match is not None
    return (match[1], int(match[2] or 0), key)


def overview(layout: Layout) -> str:
    """Return the board's size and layers, the parts table and the nets table."""
    box = layout.board_box()
    size = "no outline yet" if box is None else (
        f"outline {box[2] - box[0]:.2f} x {box[3] - box[1]:.2f} mm from ({box[0]:.2f}, {box[1]:.2f})")
    text = f"Board: {size}; copper layers {', '.join(layout.copper_layers)}\n\n"
    parts = [("part", "value", "footprint", "side", "x", "y", "rotation", "width", "height", "pads")]
    for part in sorted(layout.parts(), key=lambda part: _natural(part.key)):
        parts.append((part.key, part.value, part.footprint, part.side, f"{part.x:.2f}", f"{part.y:.2f}",
                      f"{part.rotation:g}", f"{part.width:.2f}", f"{part.height:.2f}", str(part.pads)))
    nets = [(net, " ".join(pads)) for net, pads in sorted(layout.nets().items())]
    text += "Parts: origin, rotation and courtyard size in mm\n" + _table(parts)
    if nets:
        text += "\n\nNets: the pads each net joins\n" + _table(nets)
    return text


def pads(layout: Layout, keys: Sequence[str]) -> str:
    """Return the pads table of the named parts."""
    rows = [("pad", "net", "x", "y", "width", "height", "layers")]
    for key in keys:
        for pad in layout.pads(key):
            rows.append((pad.name, pad.net or "-", f"{pad.x:.3f}", f"{pad.y:.3f}", f"{pad.box[2] - pad.box[0]:.2f}",
                         f"{pad.box[3] - pad.box[1]:.2f}", ",".join(pad.layers)))
    return "Pads: centre and size in mm\n" + _table(rows)


def main(argv: Sequence[str] | None = None) -> int:
    """Run the command line. Exit 0: printed; 2: invalid input or no usable ``pcbnew``."""
    parser = argparse.ArgumentParser(
        prog="pcb_layout.py",
        description="Print what a layout script needs to know about a board. Without parts: all parts and nets. "
                    "With parts: their pads. The board is never written.")
    parser.add_argument("board", type=Path, help="the .kicad_pcb file")
    parser.add_argument("parts", nargs="*", help="references of the parts whose pads to print, such as U1 C3")
    args = parser.parse_args(argv)
    try:
        layout = Layout(args.board)
        print(pads(layout, args.parts) if args.parts else overview(layout))
    except ImportError:
        print("pcb_layout.py needs the pcbnew module; run it with KiCad's bundled Python", file=sys.stderr)
        return 2
    except (OSError, RuntimeError, ValueError) as error:
        print(f"pcb_layout.py: {error}", file=sys.stderr)
        return 2
    return 0
