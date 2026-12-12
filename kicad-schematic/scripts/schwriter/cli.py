"""The command line of the schematic writer: look up symbols and pins, check and plot a saved project."""

from __future__ import annotations

import argparse
from collections.abc import Sequence
import math
from pathlib import Path
import re
import sys

from . import checks
from .geometry import transform
from .library import Libraries, find_kicad_cli, kicad_version, stock_symbols

FOUND_LIMIT = 40


def _libraries(project: Path | None) -> tuple[Path, Libraries]:
    cli = find_kicad_cli()
    major, _ = kicad_version(cli)
    return cli, Libraries(stock_symbols(cli, major), project)


def _faces(angle: float) -> str:
    dx, dy = transform(math.cos(math.radians(angle)), math.sin(math.radians(angle)), 0, None)
    if abs(dx) > abs(dy):
        return "left" if dx > 0 else "right"
    return "up" if dy > 0 else "down"


def pins(libraries: Libraries, lib_id: str) -> str:
    """Return a symbol's pins per unit: number, name, type and end position at rotation 0."""
    symbol = libraries.symbol(lib_id)
    lines = [f"{lib_id}: {symbol.units} unit{'s' if symbol.units > 1 else ''}"
             + (", power symbol" if symbol.power else "")
             + "; pin ends from the symbol's origin at rotation 0, in mm with y downwards; "
             "'faces' is the side the pin leaves the body"]
    for unit in range(1, symbol.units + 1):
        rows = [("Pin", "Name", "Type", "End", "Faces")]
        for pin in sorted(symbol.unit_pins(unit), key=lambda p: (len(p.number), p.number)):
            x, y = transform(pin.x, pin.y, 0, None)
            name = pin.name + (" (hidden)" if pin.hidden else "")
            rows.append((pin.number, name, pin.type, f"({x:g}, {y:g})", _faces(pin.angle)))
        widths = [max(len(row[i]) for row in rows) for i in range(len(rows[0]))]
        lines.append(f"Unit {unit}" if symbol.units > 1 else "Pins")
        lines += ["  " + "  ".join(cell.ljust(width) for cell, width in zip(row, widths, strict=True)).rstrip()
                  for row in rows]
    return "\n".join(lines)


def find(libraries: Libraries, text: str) -> str:
    """Return the ``Library:Name`` of every symbol whose name contains the text, ignoring case."""
    files = {name: path for name, path in libraries.paths.items()}
    files.update({p.stem: p for p in sorted(libraries.stock.glob("*.kicad_sym")) if p.stem not in files})
    wanted = text.lower()
    found = []
    for library, path in sorted(files.items()):
        if not path.is_file():
            continue
        names = re.findall(r'^\t\(symbol "([^"]+)"', path.read_text(encoding="utf-8"), re.MULTILINE)
        found += [f"{library}:{name}" for name in names if wanted in name.lower()]
    shown = found[:FOUND_LIMIT]
    more = f"\n... and {len(found) - FOUND_LIMIT} more; narrow the text" if len(found) > FOUND_LIMIT else ""
    return ("\n".join(shown) or f"no symbol name contains {text!r}") + more


def main(argv: Sequence[str] | None = None) -> int:
    """Run the command line. Exit 0: printed; 2: invalid input or no usable KiCad."""
    parser = argparse.ArgumentParser(
        prog="sch_writer.py",
        description="Look up symbols for a drawing script, and check or plot a saved schematic. "
                    "Drawing itself is done by a script that imports Project from the schwriter package.")
    commands = parser.add_subparsers(dest="command", required=True)
    pins_command = commands.add_parser("pins", help="list the pins of symbols, such as Device:R, per unit")
    pins_command.add_argument("symbols", nargs="+", help="Library:Name of each symbol")
    find_command = commands.add_parser("find", help="list the symbols whose name contains a text")
    find_command.add_argument("text")
    for command in (pins_command, find_command):
        command.add_argument("--project", type=Path, help="the project folder, to include its sym-lib-table")
    check_command = commands.add_parser("check", help="run KiCad's ERC and netlist export from the root sheet")
    check_command.add_argument("root", type=Path, help="the project's root .kicad_sch")
    render_command = commands.add_parser("render", help="plot every sheet of a project into one PDF")
    render_command.add_argument("root", type=Path, help="the project's root .kicad_sch")
    render_command.add_argument("-o", "--output", type=Path, help="the PDF (default: beside the root)")
    compare_command = commands.add_parser(
        "compare", help="compare two versions of a project: connections as sets of pins, and each part's fields")
    compare_command.add_argument("root", type=Path, help="the root .kicad_sch before the change")
    compare_command.add_argument("other", type=Path, help="the root .kicad_sch after the change")
    args = parser.parse_args(argv)
    try:
        if args.command in ("pins", "find"):
            _, libraries = _libraries(args.project)
            if args.command == "pins":
                print("\n\n".join(pins(libraries, lib_id) for lib_id in args.symbols))
            else:
                print(find(libraries, args.text))
            return 0
        cli = find_kicad_cli()
        if not args.root.is_file():
            raise ValueError(f"no schematic at {args.root}")
        if args.command == "check":
            print(checks.summary(cli, args.root))
        elif args.command == "compare":
            if not args.other.is_file():
                raise ValueError(f"no schematic at {args.other}")
            print(checks.compare(cli, args.root, args.other))
        else:
            out = checks.pdf(cli, args.root, args.output or args.root.with_suffix(".pdf"))
            print(f"Wrote {out}")
    except (OSError, RuntimeError, ValueError) as error:
        print(f"sch_writer.py: {error}", file=sys.stderr)
        return 2
    return 0
