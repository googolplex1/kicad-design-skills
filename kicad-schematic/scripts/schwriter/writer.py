"""Write new KiCad schematics from a short Python script: sheets, symbols, wires, labels and power symbols.

A drawing script creates one ``Project``, draws on its sheets and saves::

    project = Project("hw/sensor", "sensor")
    sheet = project.root
    u1 = sheet.place("Amplifier_Operational:OPA320", "U1", (101.6, 76.2), value="OPA320")
    r1 = sheet.place("Device:R", "R1", (88.9, 63.5), value="10k", rotation=90)
    sheet.wire(r1["2"], u1["-"])
    sheet.power("GND", u1["V-"])
    project.save()
    print(project.check())

Positions are millimetres on the sheet, x to the right and y downwards; every
pin end must land on KiCad's 1.27 mm grid. Symbols are copied from the
installed KiCad's libraries. ``save`` writes every sheet, adds junctions
and has KiCad re-save each file, so that the files are KiCad's own. It
refuses to overwrite a sheet that was edited after the writer saved it.
"""

from __future__ import annotations

from collections import Counter
from collections.abc import Iterator
import copy
from dataclasses import dataclass, field
import hashlib
from itertools import pairwise
import json
import math
from pathlib import Path
import re
import uuid

from . import checks
from .geometry import ROTATIONS, Point, inside, on_grid, point, transform
from .library import FILE_VERSIONS, Libraries, Pin, Symbol, find_kicad_cli, kicad_version, stock_symbols
from .sexpr import Atom, Node, children, dump, number, real

NAMESPACE = uuid.UUID("0b4c49a2-55b6-4f47-8a4e-6f1b2f3c9d10")  # fixed, so identifiers stay the same between runs
RECORD = ".schematic-writer.json"  # what the writer last saved, to notice edits made in KiCad
FONT = 1.27
SHAPES = ("input", "output", "bidirectional", "tri_state", "passive")
DIRECTIONS = {"right": 0, "up": 90, "left": 180, "down": 270}
UNUSED_TYPES = ("no_connect",)


def _yes(flag: bool) -> Atom:
    return Atom("yes" if flag else "no")


def _xy(p: Point) -> list[Node]:
    return [number(p[0]), number(p[1])]


def _effects(size: float = FONT, justify: str | None = None, bold: bool = False) -> list[Node]:
    font: list[Node] = ["font", ["size", number(size), number(size)]]
    if bold:
        font.append(["bold", Atom("yes")])
    node: list[Node] = ["effects", font]
    if justify:
        node.append(["justify", *[Atom(word) for word in justify.split()]])
    return node


@dataclass
class Part:
    """One placed unit of a symbol. ``part["3"]`` or ``part["VOUT"]`` is the sheet position of a pin's end."""

    sheet: Sheet
    symbol: Symbol
    reference: str
    unit: int
    at: Point
    rotation: int
    mirror: str | None
    value: str
    footprint: str
    fields: dict[str, str]
    dnp: bool
    key: str = ""

    def ends(self) -> list[tuple[Pin, Point]]:
        """Return this unit's pins with the sheet positions of their ends."""
        found = []
        for pin in self.symbol.unit_pins(self.unit):
            dx, dy = transform(pin.x, pin.y, self.rotation, self.mirror)
            found.append((pin, point(self.at[0] + dx, self.at[1] + dy)))
        return found

    def body(self) -> tuple[float, float, float, float]:
        """Return the box of the drawn body on the sheet, as (left, top, right, bottom); the pin ends without one."""
        outline = self.symbol.outline(self.unit) or [(p.x, p.y) for p in self.symbol.unit_pins(self.unit)]
        if not outline:
            return (*self.at, *self.at)
        moved = [transform(x, y, self.rotation, self.mirror) for x, y in outline]
        xs = [self.at[0] + dx for dx, _ in moved]
        ys = [self.at[1] + dy for _, dy in moved]
        return min(xs), min(ys), max(xs), max(ys)

    def outward(self, end: Point) -> str | None:
        """Return the direction, on the sheet, that points away from the body at a pin end, or None."""
        for pin, at in self.ends():
            if at == end:
                angle = math.radians(pin.angle)
                dx, dy = transform(math.cos(angle), math.sin(angle), self.rotation, self.mirror)
                if abs(dx) > abs(dy):
                    return "left" if dx > 0 else "right"
                return "up" if dy > 0 else "down"
        return None

    def pin(self, key: str | int) -> Point:
        """Return the end of a pin by number or, when unique, by name.

        Raises
        ------
        ValueError
            If no pin of this unit has that number or name, or several share the name.
        """
        wanted = str(key)
        ends = self.ends()
        by_number = [end for pin, end in ends if pin.number == wanted]
        if by_number:
            return by_number[0]
        by_name = [(pin, end) for pin, end in ends if pin.name == wanted]
        if len(by_name) == 1:
            return by_name[0][1]
        if by_name:
            numbers = ", ".join(pin.number for pin, _ in by_name)
            raise ValueError(f"{self.reference} has several pins named {wanted!r} ({numbers}); use a number")
        elsewhere = [p.unit for p in self.symbol.pins if wanted in (p.number, p.name) and p.unit != self.unit]
        if elsewhere:
            raise ValueError(f"pin {wanted!r} of {self.reference} is in unit {elsewhere[0]}, not unit {self.unit}")
        raise ValueError(f"{self.reference} ({self.symbol.lib_id}) has no pin {wanted!r}")

    __getitem__ = pin


@dataclass
class Label:
    """A local, global or hierarchical label; a direction of None is chosen when the sheet is saved."""

    kind: str
    name: str
    at: Point
    direction: str | None
    shape: str = "passive"


@dataclass
class Port:
    """A hierarchical label in a child sheet and the matching pin on its sheet symbol in the parent."""

    name: str
    shape: str
    side: str
    offset: float


@dataclass
class Sheet:
    """One schematic sheet: the root, or a child drawn as a sheet symbol on its parent."""

    project: Project
    name: str
    file: str
    parent: Sheet | None = None
    at: Point = (0.0, 0.0)
    size: Point = (0.0, 0.0)
    paper: str = "A3"
    parts: list[Part] = field(default_factory=list)
    wires: list[tuple[Point, Point]] = field(default_factory=list)
    junctions: set[Point] = field(default_factory=set)
    labels: list[Label] = field(default_factory=list)
    no_connects: list[Point] = field(default_factory=list)
    texts: list[tuple[str, Point, float, bool, str, int]] = field(default_factory=list)
    rectangles: list[tuple[Point, Point]] = field(default_factory=list)
    children: list[Sheet] = field(default_factory=list)
    ports: list[Port] = field(default_factory=list)
    title_block: dict[str, str] = field(default_factory=dict)

    # Drawing

    def place(self, lib_id: str, reference: str, at: Point, value: str | None = None, footprint: str = "",
              unit: int = 1, rotation: int = 0, mirror: str | None = None, dnp: bool = False,
              fields: dict[str, str] | None = None) -> Part:
        """Place one unit of a library symbol and return it.

        ``at`` is the symbol's origin; ``rotation`` is 0, 90, 180 or 270
        degrees counter-clockwise; ``mirror`` is ``"x"`` (top to bottom) or
        ``"y"`` (left to right). ``value`` defaults to the library's value.
        ``fields`` adds fields such as ``{"MPN": ...}``, hidden. Place each
        further unit of the same part with the same reference.

        Raises
        ------
        ValueError
            For an unknown symbol or unit, a reference used by another
            symbol or already placed for this unit, or a pin end off the
            1.27 mm grid.
        """
        if rotation not in ROTATIONS or mirror not in (None, "x", "y"):
            raise ValueError("rotation must be 0, 90, 180 or 270 and mirror None, 'x' or 'y'")
        symbol = self.project.symbol(lib_id)
        if not 1 <= unit <= symbol.units:
            raise ValueError(f"{lib_id} has units 1 to {symbol.units}, not {unit}")
        library_value = symbol.property("Value")
        part = Part(self, symbol, reference, unit, point(*at), rotation, mirror,
                    value if value is not None else str(library_value[2]) if library_value else "",
                    footprint or self._library_field(symbol, "Footprint"), dict(fields or {}), dnp)
        off = [f"{pin.number} at {end}" for pin, end in part.ends() if not on_grid(end)]
        if off:
            raise ValueError(f"{reference}: pin ends off the 1.27 mm grid ({', '.join(off[:3])}); move it onto the grid")
        self.project.claim(reference, lib_id, unit)  # only once the placement is valid
        part.key = f"{reference}/{unit}"
        self.parts.append(part)
        return part

    @staticmethod
    def _library_field(symbol: Symbol, name: str) -> str:
        found = symbol.property(name)
        return str(found[2]) if found and len(found) > 2 else ""

    def power(self, net: str, at: Point, rotation: int = 0, symbol: str | None = None) -> Part:
        """Place a power symbol whose pin sits at ``at`` and names net ``net``.

        ``symbol`` defaults to ``power:<net>`` from the stock library, such as
        ``power:GND`` or ``power:+3V3``. For a rail without a stock symbol,
        name one, such as ``symbol="power:VCC"``; its value becomes ``net``.
        """
        lib_id = symbol or f"power:{net}"
        reference = self.project.next_reference("#PWR")
        found = self.project.symbol(lib_id)
        pin = found.unit_pins(1)[0]
        dx, dy = transform(pin.x, pin.y, rotation, None)
        return self.place(lib_id, reference, (at[0] - dx, at[1] - dy), value=net, rotation=rotation)

    def flag(self, at: Point, rotation: int = 0) -> Part:
        """Place a PWR_FLAG at ``at``: the net there has a power source, for ERC."""
        reference = self.project.next_reference("#FLG")
        return self.place("power:PWR_FLAG", reference, at, rotation=rotation)

    def wire(self, *points: Point) -> None:
        """Draw a wire through the points, one horizontal or vertical segment between each pair.

        Raises
        ------
        ValueError
            For a point off the 1.27 mm grid or a diagonal segment; ``connect``
            draws an L between points that are not aligned.
        """
        if len(points) < 2:
            raise ValueError("a wire needs two points or more")
        for start, end in pairwise(points):
            a, b = point(*start), point(*end)
            if a == b:
                continue
            if not (on_grid(a) and on_grid(b)):
                raise ValueError(f"wire from {a} to {b} leaves the 1.27 mm grid")
            if a[0] != b[0] and a[1] != b[1]:
                raise ValueError(f"wire from {a} to {b} is diagonal; add a corner point, or use connect()")
            self.wires.append((a, b))

    def connect(self, start: Point, end: Point, first: str = "horizontal") -> None:
        """Draw an L-shaped wire from start to end, going ``horizontal`` or ``vertical`` first."""
        if first not in ("horizontal", "vertical"):
            raise ValueError("first must be 'horizontal' or 'vertical'")
        corner = (end[0], start[1]) if first == "horizontal" else (start[0], end[1])
        self.wire(start, corner, end)

    def label(self, name: str, at: Point, direction: str | None = None) -> None:
        """Place a local label with its anchor at ``at``; the text runs ``right``, ``left``, ``up`` or ``down``.

        Without a direction, the text runs away from the pin or wire end at
        ``at``, so that it does not cover the symbol or the wire.
        """
        self._label("label", name, at, direction, "passive")

    def global_label(self, name: str, at: Point, direction: str | None = None, shape: str = "bidirectional") -> None:
        """Place a global label, which joins every global label of the same name in the project."""
        self._label("global_label", name, at, direction, shape)

    def _label(self, kind: str, name: str, at: Point, direction: str | None, shape: str) -> None:
        if direction is not None and direction not in DIRECTIONS:
            raise ValueError(f"direction must be one of {', '.join(DIRECTIONS)}")
        if shape not in SHAPES:
            raise ValueError(f"shape must be one of {', '.join(SHAPES)}")
        anchor = point(*at)
        if not on_grid(anchor):
            raise ValueError(f"label {name!r} at {anchor} is off the 1.27 mm grid")
        self.labels.append(Label(kind, name, anchor, direction, shape))

    def no_connect(self, at: Point) -> None:
        """Mark a pin end as intentionally unconnected."""
        self.no_connects.append(point(*at))

    def junction(self, at: Point) -> None:
        """Add a junction dot; ``save`` adds them where three or more wires or pins meet."""
        self.junctions.add(point(*at))

    def text(self, content: str, at: Point, size: float = FONT, bold: bool = False, justify: str = "left",
             rotation: int = 0) -> None:
        """Place a note; ``justify`` is ``left``, ``right`` or ``center``, optionally with ``top`` or ``bottom``."""
        self.texts.append((content, point(*at), size, bold, justify, rotation))

    def frame(self, title: str, corner: Point, opposite: Point) -> None:
        """Draw a rectangle around a functional block, with its title inside the top-left corner."""
        a = point(min(corner[0], opposite[0]), min(corner[1], opposite[1]))
        b = point(max(corner[0], opposite[0]), max(corner[1], opposite[1]))
        self.rectangles.append((a, b))
        self.text(title, (a[0] + 1.27, a[1] + 2.54), bold=True)

    def title(self, title: str, **fields: str) -> None:
        """Fill the title block: ``title`` and optional ``date``, ``rev``, ``company``, ``comment1`` to ``comment9``."""
        self.title_block = {"title": title, **fields}

    # Hierarchy

    def sheet(self, name: str, file: str, at: Point, size: Point, paper: str = "A3") -> Sheet:
        """Add a child sheet, drawn here as a sheet symbol at ``at`` with ``size``, and return it."""
        if not file.endswith(".kicad_sch") or "/" in file or "\\" in file:
            raise ValueError("a sheet file is a plain name ending in .kicad_sch, in the project folder")
        if any(s.file == file for s in self.project.sheets()):
            raise ValueError(f"{file} is already a sheet of this project; the writer draws each sheet once")
        if not (on_grid(point(*at)) and on_grid(point(*size))):
            raise ValueError("a sheet symbol's position and size must be on the 1.27 mm grid")
        child = Sheet(self.project, name, file, self, point(*at), point(*size), paper)
        self.children.append(child)
        return child

    def port(self, name: str, at: Point, shape: str = "input", direction: str | None = None,
             side: str = "left") -> Point:
        """Connect this child sheet to its parent: a hierarchical label here and a pin on the sheet symbol.

        The label's anchor is at ``at`` in this sheet; its text runs
        ``direction``, by default away from the pin or wire end there. The
        sheet symbol's pin goes on its ``left`` or
        ``right`` side, below the ones before it, 2.54 mm apart. Returns
        the pin's position on the parent sheet.
        """
        if self.parent is None:
            raise ValueError("the root sheet has no parent to connect to")
        if side not in ("left", "right"):
            raise ValueError("side must be 'left' or 'right'")
        if any(p.name == name for p in self.ports):
            raise ValueError(f"sheet {self.name!r} already has a port {name!r}")
        offset = 2.54 * (1 + sum(1 for p in self.ports if p.side == side))
        if offset > self.size[1] - 1.27:
            raise ValueError(f"sheet symbol {self.name!r} is too short for another pin on its {side} side")
        self._label("hierarchical_label", name, at, direction, shape)
        self.ports.append(Port(name, shape, side, offset))
        return self.pin(name)

    def pin(self, name: str) -> Point:
        """Return the position, on the parent sheet, of this sheet symbol's pin for a port."""
        port = next((p for p in self.ports if p.name == name), None)
        if port is None:
            raise ValueError(f"sheet {self.name!r} has no port {name!r}")
        x = self.at[0] if port.side == "left" else self.at[0] + self.size[0]
        return point(x, self.at[1] + port.offset)

    # Connectivity of the drawing itself

    def _sheet_pins(self) -> list[Point]:
        return [child.pin(p.name) for child in self.children for p in child.ports]

    def _pin_ends(self) -> list[tuple[Part, Pin, Point]]:
        return [(part, pin, end) for part in self.parts for pin, end in part.ends()]

    def _finish(self) -> tuple[list[tuple[Point, Point]], set[Point]]:
        """Return the wires split at every connection point along them, and the junctions to draw."""
        ends = [end for _, end in {(part.key, end) for part, _, end in self._pin_ends()}]  # a pin stack counts once
        marks = set(ends) | {label.at for label in self.labels} | set(self._sheet_pins()) | set(self.no_connects)
        wires: list[tuple[Point, Point]] = list(dict.fromkeys((min(a, b), max(a, b)) for a, b in self.wires))
        changed = True
        while changed:
            changed = False
            points = marks | {p for w in wires for p in w}
            for i, (a, b) in enumerate(wires):
                cut = next((p for p in points if inside(p, a, b)), None)
                if cut is not None:
                    wires[i:i + 1] = [(a, cut), (cut, b)]
                    changed = True
                    break
        count = Counter(p for w in wires for p in w) + Counter(ends) + Counter(self._sheet_pins())
        junctions = {p for p, n in count.items() if n >= 3} | self.junctions
        return wires, junctions

    def problems(self) -> list[str]:
        """Return pin ends, wire ends and labels with nothing attached, as the writer sees the drawing."""
        wires, _ = self._finish()
        wire_points = Counter(p for w in wires for p in w)
        ends = self._pin_ends()
        end_points = Counter(end for _, _, end in ends)
        owners: dict[Point, set[str]] = {}
        for part, _, end in ends:
            owners.setdefault(end, set()).add(part.key)
        labels = {label.at for label in self.labels}
        found = []
        for part, pin, end in ends:
            if pin.hidden or pin.type in UNUSED_TYPES:
                continue
            other_part = len(owners[end] - {part.key}) > 0  # a hidden pin stacked on this one does not count
            if not (wire_points[end] or other_part or end in labels or end in self.no_connects):
                name = f" ({pin.name})" if pin.name and pin.name != "~" else ""
                found.append(f"{self.file}: {part.reference}.{pin.number}{name} at {end}: nothing attached")
        attached = set(end_points) | labels | set(self._sheet_pins()) | self.junctions
        for p, n in wire_points.items():
            if n == 1 and p not in attached:
                found.append(f"{self.file}: wire end at {p}: nothing attached")
        for label in self.labels:
            if not (wire_points[label.at] or end_points[label.at]):
                found.append(f"{self.file}: label {label.name!r} at {label.at}: on no wire or pin")
        for p in self.no_connects:
            if not end_points[p]:
                found.append(f"{self.file}: no-connect mark at {p}: on no pin end")
        for a, b in wires:
            for part in self.parts:
                left, top, right, bottom = part.body()
                lo_x, hi_x, lo_y, hi_y = min(a[0], b[0]), max(a[0], b[0]), min(a[1], b[1]), max(a[1], b[1])
                if max(lo_x, left) < min(hi_x, right) - 1e-6 and max(lo_y, top) < min(hi_y, bottom) - 1e-6 or (
                        lo_x == hi_x and left + 1e-6 < lo_x < right - 1e-6 and max(lo_y, top) < min(hi_y, bottom)) or (
                        lo_y == hi_y and top + 1e-6 < lo_y < bottom - 1e-6 and max(lo_x, left) < min(hi_x, right)):
                    found.append(f"{self.file}: wire from {a} to {b} crosses the body of {part.reference}")
        return found

    # Writing

    def _id(self, *key: object) -> str:
        return str(uuid.uuid5(NAMESPACE, "/".join([self.project.name, self.file, *map(str, key)])))

    def path(self) -> str:
        """Return this sheet's instance path: the root's identifier, then each sheet symbol's below it."""
        if self.parent is None:
            return f"/{self._id('root')}"
        return f"{self.parent.path()}/{self.parent._id('sheet', self.file)}"

    def node(self, version: str) -> list[Node]:
        """Return the sheet as a ``kicad_sch`` node."""
        wires, junctions = self._finish()
        tree: list[Node] = ["kicad_sch", ["version", Atom(version)], ["generator", "kicad_schematic_writer"],
                            ["uuid", self._id("root") if self.parent is None else self._id("file")],
                            ["paper", self.paper]]
        if self.title_block:
            block: list[Node] = ["title_block"]
            for name, text in self.title_block.items():
                comment = re.fullmatch(r"comment(\d)", name)
                block.append(["comment", Atom(comment.group(1)), text] if comment else [name, text])
            tree.append(block)
        used = {part.symbol.lib_id: part.symbol for part in self.parts}
        tree.append(["lib_symbols", *[copy.deepcopy(used[k].node) for k in sorted(used)]])
        for p in sorted(junctions):
            tree.append(["junction", ["at", *_xy(p)], ["diameter", Atom("0")], ["color", *map(Atom, "0000")],
                         ["uuid", self._id("junction", p)]])
        for p in self.no_connects:
            tree.append(["no_connect", ["at", *_xy(p)], ["uuid", self._id("no_connect", p)]])
        for a, b in wires:
            tree.append(["wire", ["pts", ["xy", *_xy(a)], ["xy", *_xy(b)]],
                         ["stroke", ["width", Atom("0")], ["type", Atom("default")]], ["uuid", self._id("wire", a, b)]])
        for a, b in self.rectangles:
            tree.append(["rectangle", ["start", *_xy(a)], ["end", *_xy(b)],
                         ["stroke", ["width", Atom("0")], ["type", Atom("dash")]], ["fill", ["type", Atom("none")]],
                         ["uuid", self._id("rectangle", a, b)]])
        for content, at, size, bold, justify, rotation in self.texts:
            tree.append(["text", content, ["exclude_from_sim", Atom("no")], ["at", *_xy(at), Atom(str(rotation))],
                         _effects(size, justify, bold), ["uuid", self._id("text", content, at)]])
        tree += [self._label_node(label, self._direction(label, wires)) for label in self.labels]
        tree += [self._part_node(part) for part in self.parts]
        tree += [self._sheet_node(child, page) for child, page in self.project.pages() if child.parent is self]
        if self.parent is None:
            tree.append(["sheet_instances", ["path", "/", ["page", "1"]]])
        return tree

    def _direction(self, label: Label, wires: list[tuple[Point, Point]]) -> str:
        """Return a label's direction: as given, else away from the pin end or wire end at its anchor."""
        if label.direction:
            return label.direction
        for part in self.parts:
            found = part.outward(label.at)
            if found:
                return found
        for a, b in wires:
            if label.at in (a, b):
                other = b if label.at == a else a
                dx, dy = other[0] - label.at[0], other[1] - label.at[1]
                if abs(dx) >= abs(dy):
                    return "left" if dx > 0 else "right"
                return "up" if dy > 0 else "down"
        return "right"

    def _label_node(self, label: Label, direction: str) -> list[Node]:
        angle = DIRECTIONS[direction]
        justify = "left" if direction in ("right", "up") else "right"
        node: list[Node] = [label.kind, label.name]
        if label.kind != "label":
            node.append(["shape", Atom(label.shape)])
        node += [["at", *_xy(label.at), Atom(str(angle))],
                 _effects(justify=f"{justify} bottom" if label.kind == "label" else justify),
                 ["uuid", self._id(label.kind, label.name, label.at)]]
        if label.kind == "global_label":
            node.append(["property", "Intersheetrefs", "${INTERSHEET_REFS}", ["at", *_xy(label.at), Atom("0")],
                         ["hide", Atom("yes")], _effects(justify=justify)])
        return node

    def _part_node(self, part: Part) -> list[Node]:
        symbol = part.symbol
        at: list[Node] = ["at", *_xy(part.at), Atom(str(part.rotation))]
        node: list[Node] = ["symbol", ["lib_id", symbol.lib_id], at]
        if part.mirror:
            node.append(["mirror", Atom(part.mirror)])
        flags = {name: str(item[1]) for item in symbol.node if isinstance(item, list) and len(item) > 1
                 for name in ("exclude_from_sim", "in_bom", "on_board") if item[0] == name}
        in_bom = flags.get("in_bom", "yes") == "yes" and not symbol.power
        on_board = flags.get("on_board", "yes") == "yes" and not symbol.power
        node += [["unit", Atom(str(part.unit))], ["body_style", Atom("1")],
                 ["exclude_from_sim", Atom(flags.get("exclude_from_sim", "no"))],
                 ["in_bom", _yes(in_bom)], ["on_board", _yes(on_board)], ["dnp", _yes(part.dnp)],
                 ["uuid", self._id("symbol", part.key)]]
        values = {"Reference": part.reference, "Value": part.value, "Footprint": part.footprint}
        properties = []
        for prop in children(symbol.node, "property"):
            name = str(prop[1])
            if name.startswith("ki_"):
                continue
            copied = copy.deepcopy(prop)
            copied[2] = values.get(name, str(prop[2]))
            for item in copied:
                if isinstance(item, list) and item and item[0] == "at":
                    dx, dy = transform(real(item[1]), real(item[2]), part.rotation, part.mirror)
                    item[1:3] = _xy(point(part.at[0] + dx, part.at[1] + dy))
            properties.append(copied)
        if part.rotation in (90, 270):
            _beside(part, [p for p in properties if not _hidden(p)])
        node += properties
        for name, text in part.fields.items():
            node.append(["property", name, text, ["at", *_xy(part.at), Atom("0")], ["hide", Atom("yes")],
                         _effects()])
        # KiCad keeps an entry for every pin of the symbol, other units' included; it would invent the missing ones.
        for number_ in dict.fromkeys(pin.number for pin in symbol.pins):
            node.append(["pin", number_, ["uuid", self._id("pin", part.key, number_)]])
        node.append(["instances", ["project", self.project.name,
                                   ["path", self.path(), ["reference", part.reference], ["unit", Atom(str(part.unit))]]]])
        return node

    def _sheet_node(self, child: Sheet, page: int) -> list[Node]:
        x, y = child.at
        h = child.size[1]
        node: list[Node] = ["sheet", ["at", *_xy(child.at)], ["size", *_xy(child.size)],
                            ["exclude_from_sim", Atom("no")], ["in_bom", Atom("yes")], ["on_board", Atom("yes")],
                            ["dnp", Atom("no")], ["stroke", ["width", number(0.1524)], ["type", Atom("solid")]],
                            ["fill", ["color", *map(Atom, "0000")]], ["uuid", self._id("sheet", child.file)],
                            ["property", "Sheetname", child.name, ["at", *_xy(point(x, y - 0.7112)), Atom("0")],
                             _effects(justify="left bottom")],
                            ["property", "Sheetfile", child.file, ["at", *_xy(point(x, y + h + 0.5938)), Atom("0")],
                             _effects(justify="left top")]]
        for port in child.ports:
            angle, justify = ("180", "left") if port.side == "left" else ("0", "right")
            node.append(["pin", port.name, Atom(port.shape), ["at", *_xy(child.pin(port.name)), Atom(angle)],
                         ["uuid", self._id("sheet_pin", child.file, port.name)], _effects(justify=justify)])
        node.append(["instances", ["project", self.project.name, ["path", self.path(), ["page", str(page)]]]])
        return node


class Project:
    """A new KiCad project whose schematic a script draws: the root sheet and its child sheets."""

    def __init__(self, folder: str | Path, name: str, paper: str = "A3", replace: bool = False,
                 cli: Path | None = None) -> None:
        """Start a project in ``folder`` named ``name``; nothing is written before ``save``.

        ``replace`` lets ``save`` overwrite sheets that the writer did not
        save last, such as files edited in KiCad since. Use it only when
        those edits may be lost.

        Raises
        ------
        RuntimeError
            If the installed KiCad's schematic format is not one the writer knows.
        """
        self.folder = Path(folder)
        self.name = name
        self.replace = replace
        self.cli = cli or find_kicad_cli()
        self.major, self.kicad = kicad_version(self.cli)
        if self.major not in FILE_VERSIONS:
            known = ", ".join(str(v) for v in FILE_VERSIONS)
            raise RuntimeError(f"KiCad {self.kicad} found; the schematic writer knows the file format of KiCad {known}")
        self.libraries = Libraries(stock_symbols(self.cli, self.major), self.folder)
        self.root = Sheet(self, name, f"{name}.kicad_sch", paper=paper)
        self._symbols: dict[str, Symbol] = {}
        self._references: dict[str, tuple[str, set[int]]] = {}
        self._counters: Counter[str] = Counter()
        self._symbol_libraries: dict[str, str] = {}
        self._footprint_libraries: dict[str, str] = {}

    def symbol_library(self, nickname: str, file: str) -> None:
        """Use a project symbol library, a ``.kicad_sym`` file in the project folder, under a nickname."""
        self._symbol_libraries[nickname] = file
        self.libraries.add(nickname, self.folder / file)

    def footprint_library(self, nickname: str, folder: str) -> None:
        """Record a project footprint library, a ``.pretty`` folder in the project folder, under a nickname."""
        self._footprint_libraries[nickname] = folder

    def symbol(self, lib_id: str) -> Symbol:
        """Return a library symbol by ``Library:Name``, read once."""
        if lib_id not in self._symbols:
            self._symbols[lib_id] = self.libraries.symbol(lib_id)
        return self._symbols[lib_id]

    def claim(self, reference: str, lib_id: str, unit: int) -> None:
        """Record a placed unit; refuse a reference used by another symbol or a unit placed twice."""
        known = self._references.get(reference)
        if known is None:
            self._references[reference] = (lib_id, {unit})
            return
        if known[0] != lib_id:
            raise ValueError(f"{reference} is already a {known[0]}, not a {lib_id}")
        if unit in known[1]:
            raise ValueError(f"{reference} unit {unit} is already placed")
        known[1].add(unit)

    def next_reference(self, prefix: str) -> str:
        """Return the next free reference for power symbols and flags, such as ``#PWR3``."""
        while True:
            self._counters[prefix] += 1
            reference = f"{prefix}{self._counters[prefix]}"
            if reference not in self._references:
                return reference

    def sheets(self) -> Iterator[Sheet]:
        """Yield every sheet, the root first, then each child before its own children."""
        stack = [self.root]
        while stack:
            sheet = stack.pop()
            yield sheet
            stack.extend(reversed(sheet.children))

    def pages(self) -> list[tuple[Sheet, int]]:
        """Return each child sheet with its page number; the root is page 1."""
        return [(sheet, page) for page, sheet in enumerate(list(self.sheets())[1:], start=2)]

    def problems(self) -> list[str]:
        """Return what has nothing attached on every sheet, and units of a part left unplaced."""
        found = [problem for sheet in self.sheets() for problem in sheet.problems()]
        for reference, (lib_id, units) in sorted(self._references.items()):
            missing = sorted(set(range(1, self.symbol(lib_id).units + 1)) - units)
            if missing and not reference.startswith("#"):
                found.append(f"{reference}: units {', '.join(map(str, missing))} of {lib_id} not placed")
        return found

    def _record(self) -> dict[str, str]:
        path = self.folder / RECORD
        if not path.is_file():
            return {}
        return dict(json.loads(path.read_text(encoding="utf-8")).get("files", {}))

    def save(self, resave: bool = True) -> str:
        """Write every sheet, the project file and library tables; return and print a summary.

        With ``resave``, KiCad's ``kicad-cli sch upgrade --force`` then
        re-saves each sheet, so the files on disk are KiCad's own.

        Raises
        ------
        RuntimeError
            If a sheet on disk was not written by the writer or changed since
            (unless ``replace``), or KiCad cannot re-save a sheet.
        """
        self.folder.mkdir(parents=True, exist_ok=True)
        record = self._record()
        sheets = list(self.sheets())
        for sheet in sheets:
            path = self.folder / sheet.file
            if path.exists() and not self.replace:
                if sheet.file not in record:
                    raise RuntimeError(f"{path} exists and was not written by the schematic writer; "
                                       "pass replace=True to overwrite it")
                if _digest(path) != record[sheet.file]:
                    raise RuntimeError(f"{path} changed since the writer saved it, probably in KiCad; edit the "
                                       "script to match, or pass replace=True to discard those changes")
        version = FILE_VERSIONS[self.major]
        for sheet in sheets:
            (self.folder / sheet.file).write_text(dump(sheet.node(version)) + "\n", encoding="utf-8", newline="\n")
        self._write_project()
        if resave:
            for sheet in sheets:
                checks.resave(self.cli, self.folder / sheet.file)
        files = {sheet.file: _digest(self.folder / sheet.file) for sheet in sheets}
        (self.folder / RECORD).write_text(json.dumps({"files": files}, indent=2) + "\n", encoding="utf-8")
        problems = self.problems()
        parts = [part for sheet in sheets for part in sheet.parts]
        power = sum(1 for part in parts if part.symbol.power)
        lines = [(f"Wrote {', '.join(sheet.file for sheet in sheets)}"
                  + (f"; re-saved by KiCad {self.kicad}" if resave else "; not re-saved by KiCad")),
                 (f"Sheets: {len(sheets)}; symbols placed: {len(parts) - power}, power symbols: {power}; "
                  f"wires: {sum(len(sheet._finish()[0]) for sheet in sheets)}"),
                 f"Problems: {len(problems)}", *[f"  {problem}" for problem in problems[:30]]]
        stale = sorted(set(record) - set(files))
        if stale:
            lines.append(f"Written before but no longer drawn: {', '.join(stale)}")
        text = "\n".join(lines)
        print(text)
        return text

    def _write_project(self) -> None:
        """Write the project file from KiCad's template when missing, and the project's library tables."""
        project = self.folder / f"{self.name}.kicad_pro"
        if not project.exists():
            template = self.libraries.stock.parent / "template" / "kicad.kicad_pro"
            data = json.loads(template.read_text(encoding="utf-8")) if template.is_file() else {}
            data.setdefault("meta", {})["filename"] = project.name
            project.write_text(json.dumps(data, indent=2) + "\n", encoding="utf-8")
        for table, kind, entries in (("sym-lib-table", "sym_lib_table", self._symbol_libraries),
                                     ("fp-lib-table", "fp_lib_table", self._footprint_libraries)):
            if entries:
                rows: list[Node] = [["lib", ["name", nick], ["type", "KiCad"], ["uri", f"${{KIPRJMOD}}/{file}"], ["options", ""],
                         ["descr", ""]] for nick, file in sorted(entries.items())]
                (self.folder / table).write_text(dump([kind, ["version", Atom("7")], *rows]) + "\n", encoding="utf-8")

    def check(self) -> str:
        """Run KiCad's ERC and netlist export on the saved project and return a summary."""
        return checks.summary(self.cli, self.folder / self.root.file)

    def netlist(self) -> dict[str, str]:
        """Return the saved project's connections from KiCad's netlist: ``"U1.3"`` to its net name."""
        return checks.nets(self.cli, self.folder / self.root.file)

    def render(self, output: str | Path | None = None) -> Path:
        """Write every sheet of the saved project as one PDF; return its path (default: beside the root)."""
        target = Path(output) if output else self.folder / f"{self.name}.pdf"
        return checks.pdf(self.cli, self.folder / self.root.file, target)


def _digest(path: Path) -> str:
    return hashlib.sha256(path.read_bytes()).hexdigest()


def _hidden(prop: list[Node]) -> bool:
    hide = next(children(prop, "hide"), None)
    return hide is not None and hide[1] == "yes"


def _beside(part: Part, fields: list[list[Node]]) -> None:
    """Set the visible fields of a symbol turned by 90 or 270 degrees horizontal, stacked beside its body.

    KiCad stores a field's angle relative to its symbol, so 90 degrees
    reads horizontally on a turned symbol. A body lying horizontally gets
    its fields centred above it; a body standing upright gets them on its
    right.
    """
    left, top, right, bottom = part.body()
    count = len(fields)
    for i, prop in enumerate(fields):
        if right - left >= bottom - top:
            x, y, justify = (left + right) / 2, top - 1.905 - 2.54 * (count - 1 - i), None
        else:
            x, y, justify = right + 1.27, (top + bottom) / 2 + 2.54 * (i - (count - 1) / 2), "left"
        for item in prop:
            if isinstance(item, list) and item and item[0] == "at":
                item[1:] = [*_xy(point(x, y)), Atom("90")]
            if isinstance(item, list) and item and item[0] == "effects":
                item[:] = [entry for entry in item if not (isinstance(entry, list) and entry[0] == "justify")]
                if justify:
                    item.append(["justify", Atom(justify)])
