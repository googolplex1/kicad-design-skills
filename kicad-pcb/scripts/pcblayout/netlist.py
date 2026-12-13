"""Bring a schematic's parts and nets onto the board through KiCad's own netlist, and carry later changes over.

``Layout.update_from_schematic`` exports the schematic's netlist with
``kicad-cli`` in KiCad's S-expression format, which keeps net names escaped
as the board stores them: a slash inside a name stays ``{slash}``, so that
``/A{slash}B`` stays apart from the sheet path ``/A/B``. KiCad's XML netlist
writes both as ``/A/B``.

Footprints come from the project's ``fp-lib-table``, the user's global one,
or KiCad's stock folder, with KiCad's path variables. Fields copied from the
schematic go on the fabrication layer, hidden, so that part numbers do not
land on the silkscreen.
"""

from __future__ import annotations

from dataclasses import dataclass, field
import json
import os
from pathlib import Path
import re
import subprocess
import sys
import tempfile
from typing import TYPE_CHECKING, Any

if TYPE_CHECKING:
    from .layout import Layout

TOKEN = re.compile(r'\s*(?:(\()|(\))|"((?:[^"\\]|\\.)*)"|([^\s()"]+))', re.DOTALL)
SKIPPED_FIELDS = ("Footprint", "Value", "Reference")  # set by their own calls
PARKING_GAP = 1.0  # mm between parts parked beside the board
PARKING_WIDTH = 150.0  # mm of parked parts per row
Tree = list[Any]


def parse(text: str) -> Tree:
    """Return the first S-expression of a text as nested lists of strings.

    Raises
    ------
    ValueError
        If the text is not one complete S-expression.
    """
    stack: list[Tree] = []
    position = 0
    while True:
        match = TOKEN.match(text, position)
        if match is None:
            raise ValueError(f"the netlist is not a complete S-expression (at character {position})")
        position = match.end()
        opened, closed, quoted, atom = match.groups()
        if opened:
            stack.append([])
        elif closed:
            if not stack:
                raise ValueError("the netlist has an unbalanced ')'")
            done = stack.pop()
            if not stack:
                return done
            stack[-1].append(done)
        elif stack:
            stack[-1].append(re.sub(r"\\(.)", r"\1", quoted) if quoted is not None else atom)


def _all(node: Tree, name: str) -> list[Tree]:
    return [item for item in node if isinstance(item, list) and item and item[0] == name]


def _one(node: Tree, name: str) -> Tree | None:
    found = _all(node, name)
    return found[0] if found else None


def _text(node: Tree | None, name: str, default: str = "") -> str:
    """Return the first string after the keyword of a child, as ``(value "10k")`` gives ``10k``."""
    child = _one(node, name) if node is not None else None
    return str(child[1]) if child is not None and len(child) > 1 and isinstance(child[1], str) else default


@dataclass
class Symbol:
    """One part of the schematic as the netlist gives it."""

    reference: str
    value: str
    footprint: str
    path: str  # the symbol's sheet path and its own id, as the board stores it
    sheetname: str
    sheetfile: str
    dnp: bool
    in_bom: bool
    fields: dict[str, str] = field(default_factory=dict)


@dataclass
class Netlist:
    """A schematic's parts, the net of each pin, and the pin names and types."""

    symbols: dict[str, Symbol]
    pins: dict[tuple[str, str], tuple[str, str, str]]  # (reference, pin) -> (net, pin name, pin type)


def read(text: str) -> Netlist:
    """Return the parts and pin nets of a KiCad S-expression netlist (``--format kicadsexpr``)."""
    tree = parse(text)
    names: dict[tuple[str, str], dict[str, str]] = {}
    for part in _all(_one(tree, "libparts") or [], "libpart"):
        names[(_text(part, "lib"), _text(part, "part"))] = {
            _text(pin, "num"): _text(pin, "name") for pin in _all(_one(part, "pins") or [], "pin")}
    symbols: dict[str, Symbol] = {}
    sources: dict[str, tuple[str, str]] = {}
    for comp in _all(_one(tree, "components") or [], "comp"):
        reference = _text(comp, "ref")
        properties = {_text(p, "name"): _text(p, "value") for p in _all(comp, "property")}
        fields = {_text(f, "name"): (str(f[2]) if len(f) > 2 and isinstance(f[2], str) else "")
                  for f in _all(_one(comp, "fields") or [], "field")}
        stamp = _text(comp, "tstamps").split()[0] if _text(comp, "tstamps") else ""
        symbols[reference] = Symbol(
            reference, _text(comp, "value"), _text(comp, "footprint"),
            _text(_one(comp, "sheetpath"), "tstamps", "/") + stamp,
            properties.get("Sheetname", ""), properties.get("Sheetfile", ""),
            "dnp" in properties, "exclude_from_bom" not in properties,
            {k: v for k, v in fields.items() if k not in SKIPPED_FIELDS})
        source = _one(comp, "libsource")
        sources[reference] = (_text(source, "lib"), _text(source, "part"))
    pins: dict[tuple[str, str], tuple[str, str, str]] = {}
    for net in _all(_one(tree, "nets") or [], "net"):
        for node in _all(net, "node"):
            reference, number = _text(node, "ref"), _text(node, "pin")
            name = names.get(sources.get(reference, ("", "")), {}).get(number, "")
            pins[(reference, number)] = (_text(net, "name"), "" if name == "~" else name, _text(node, "pintype"))
    return Netlist(symbols, pins)


def export(schematic: Path, cli: Path | None = None) -> Netlist:
    """Export a schematic's netlist with ``kicad-cli`` and return it.

    Raises
    ------
    RuntimeError
        If ``kicad-cli`` writes no netlist.
    """
    from pcblint.drc import find_kicad_cli

    executable = cli or find_kicad_cli()
    with tempfile.TemporaryDirectory() as folder:
        out = Path(folder) / "netlist.net"
        done = subprocess.run([str(executable), "sch", "export", "netlist", "--format", "kicadsexpr", "-o", str(out),
                               str(schematic)], capture_output=True, text=True, check=False)
        if not out.is_file():
            raise RuntimeError(f"kicad-cli could not export the netlist of {schematic.name}: "
                               f"{(done.stderr or done.stdout).strip()[-300:]}")
        return read(out.read_text(encoding="utf-8"))


def _variables(board: Path, major: str) -> dict[str, str]:
    """Return the path variables of footprint library tables: the stock folder, KIPRJMOD and the environment."""
    from pcblint.kicad_backend import _config_dir

    variables: dict[str, str] = {}
    stock = [Path(sys.executable).resolve().parents[1] / "share" / "kicad" / "footprints",
             Path("/usr/share/kicad/footprints"), Path("/Applications/KiCad/KiCad.app/Contents/SharedSupport/footprints")]
    found = next((path for path in stock if path.is_dir()), None)
    if found is not None:
        for number in range(6, int(major) + 1):
            variables[f"KICAD{number}_FOOTPRINT_DIR"] = str(found)
        variables["KISYSMOD"] = str(found)
    try:
        common = json.loads((_config_dir(major) / "kicad_common.json").read_text(encoding="utf-8"))
        variables.update({str(k): str(v) for k, v in ((common.get("environment") or {}).get("vars") or {}).items()})
    except (OSError, ValueError, AttributeError):
        pass
    variables.update(os.environ)
    variables["KIPRJMOD"] = str(board.resolve().parent)
    return variables


def libraries(board: Path, major: str) -> dict[str, Path]:
    """Return the footprint library folders by nickname: the project's table first, then the global one.

    Without a global table, every folder in KiCad's stock footprint folder
    counts under its own name, as a new KiCad installation sets it up.
    """
    from pcblint.kicad_backend import _config_dir

    variables = _variables(board, major)
    found: dict[str, Path] = {}
    for table in (_config_dir(major) / "fp-lib-table", board.parent / "fp-lib-table"):  # the project's wins
        if not table.is_file():
            continue
        for lib in _all(parse(table.read_text(encoding="utf-8")), "lib"):
            uri = re.sub(r"\$[{(](\w+)[})]", lambda m: variables.get(m[1], m[0]), _text(lib, "uri"))
            found[_text(lib, "name")] = Path(uri)
    stock = variables.get(f"KICAD{major}_FOOTPRINT_DIR")
    if stock and Path(stock).is_dir():
        for folder in Path(stock).glob("*.pretty"):
            found.setdefault(folder.stem, folder)
    return found


def load_footprint(kicad: Any, lib_id: str, folders: dict[str, Path]) -> Any:
    """Return a new footprint loaded from its library, by ``Library:Name``.

    Raises
    ------
    ValueError
        If the library or the footprint cannot be found.
    """
    library, _, name = lib_id.partition(":")
    if not name:
        raise ValueError(f"footprint {lib_id!r} is not Library:Name")
    folder = folders.get(library)
    if folder is None:
        raise ValueError(f"no footprint library {library!r} in the project's or the global fp-lib-table")
    fp = kicad.FootprintLoad(str(folder), name)
    if fp is None:
        raise ValueError(f"no footprint {name!r} in {folder}")
    fp.SetFPIDAsString(lib_id)
    return fp


def _fields(kicad: Any, fp: Any, symbol: Symbol) -> None:
    """Copy the schematic's fields onto a footprint; new ones go hidden on the fabrication layer."""
    for name, text in symbol.fields.items():
        known = fp.HasField(name)
        fp.SetField(name, text)
        if not known:
            added = next(f for f in fp.GetFields() if str(f.GetName()) == name)
            added.SetVisible(False)
            added.SetLayer(kicad.B_Fab if fp.IsFlipped() else kicad.F_Fab)


def update(layout: Layout, netlist: Netlist, folders: dict[str, Path]) -> list[str]:
    """Bring the board in line with a netlist; return one line per change and per thing left to the user.

    Parts missing from the board are added beside it; footprints that the
    schematic changed are replaced in place; every pad gets its pin's net,
    name and type; values, fields and DNP marks follow the schematic. Parts
    on the board that the schematic lacks are named, not deleted, unless they
    are board-only parts such as mounting holes. Tracks stay as they are.
    """
    kicad, board = layout._kicad, layout._board  # the helper's own board
    lines: list[str] = []
    on_board = {str(fp.GetReference()): fp for fp in board.GetFootprints()}
    parking = _parking(layout)
    added = replaced = 0
    for reference in sorted(netlist.symbols, key=_natural):
        symbol = netlist.symbols[reference]
        if not symbol.footprint:
            lines.append(f"{reference} has no footprint in the schematic; not on the board")
            continue
        fp = on_board.get(reference)
        try:
            if fp is None:
                fp = load_footprint(kicad, symbol.footprint, folders)
                board.Add(fp)
                fp.SetReference(reference)
                parking(fp)
                added += 1
            elif str(fp.GetFPID().GetUniStringLibId()) != symbol.footprint:
                fp = _replace(layout, fp, load_footprint(kicad, symbol.footprint, folders))
                on_board[reference] = fp  # the old one is deleted
                lines.append(f"{reference}: footprint replaced by {symbol.footprint} in place; check its pads' copper")
                replaced += 1
        except ValueError as error:
            lines.append(f"{reference}: {error}")
            continue
        if str(fp.GetValue()) != symbol.value:
            fp.SetValue(symbol.value)
        fp.SetPath(kicad.KIID_PATH(symbol.path))
        fp.SetSheetname(symbol.sheetname)
        fp.SetSheetfile(symbol.sheetfile)
        fp.SetDNP(symbol.dnp)
        fp.SetExcludedFromBOM(not symbol.in_bom)
        _fields(kicad, fp, symbol)
        lines += _pads(kicad, board, fp, reference, netlist)
    for reference, fp in sorted(on_board.items(), key=lambda item: _natural(item[0])):
        board_only = bool(fp.GetAttributes() & kicad.FP_BOARD_ONLY)
        if reference not in netlist.symbols and not board_only:
            lines.append(f"{reference} is on the board but not in the schematic; delete it in KiCad, or mark it "
                         "board-only if it belongs to the board alone")
    layout._index()
    changed = sum(1 for line in lines if " -> " in line and "net" in line)
    lines.insert(0, f"From the schematic: {len(netlist.symbols)} parts; added {added} beside the board, replaced "
                    f"{replaced} footprints, changed the net of {changed} pads")
    return lines


def _pads(kicad: Any, board: Any, fp: Any, reference: str, netlist: Netlist) -> list[str]:
    """Give each pad of a footprint its pin's net, name and type; return the changes and the mismatches."""
    lines = []
    numbers = set()
    for pad in fp.Pads():
        number = str(pad.GetNumber())
        if not number:
            continue
        numbers.add(number)
        pin = netlist.pins.get((reference, number))
        if pin is None:
            if str(pad.GetNetname()):
                lines.append(f"{reference}.{number}: net {pad.GetNetname()} -> none; the symbol has no pin {number}")
            pad.SetNetCode(0)
            continue
        net, name, pintype = pin
        if str(pad.GetNetname()) != net:
            item = board.FindNet(net)
            if item is None:
                item = kicad.NETINFO_ITEM(board, net)
                board.Add(item)
            if str(pad.GetNetname()):
                lines.append(f"{reference}.{number}: net {pad.GetNetname()} -> {net}")
            pad.SetNet(item)
        pad.SetPinFunction(name)
        pad.SetPinType(pintype)
    missing = sorted((pin for ref, pin in netlist.pins if ref == reference and pin not in numbers), key=_natural)
    if missing:
        lines.append(f"{reference}: pins {', '.join(missing)} have no pad in footprint {fp.GetFPID().GetUniStringLibId()}")
    return lines


def _replace(layout: Layout, old: Any, new: Any) -> Any:
    """Put a new footprint where an old one was, on the same side and turned alike, and remove the old one."""
    board = layout._board
    board.Add(new)
    new.SetReference(old.GetReference())
    if old.IsFlipped():
        new.SetLayerAndFlip(layout._kicad.B_Cu)
    new.SetOrientation(old.GetOrientation())
    new.SetPosition(old.GetPosition())
    new.SetLocked(old.IsLocked())
    group = old.GetParentGroup()
    if group is not None:
        group.RemoveItem(old)
        group.AddItem(new)
    board.Delete(old)
    return new


def _parking(layout: Layout) -> Any:
    """Return a function that puts new parts in rows beside the board, right of its outline or of x = 0."""
    box = layout.board_box()
    start_x = (box[2] + 10.0) if box else 0.0
    state = {"x": start_x, "y": box[1] if box else 0.0, "row": 0.0}

    def park(fp: Any) -> None:
        fp.SetPosition(layout._point(0, 0))
        own = layout._box(fp)
        width, height = own[2] - own[0], own[3] - own[1]
        if state["x"] > start_x and state["x"] + width > start_x + PARKING_WIDTH:
            state["x"], state["y"], state["row"] = start_x, state["y"] + state["row"] + PARKING_GAP, 0.0
        fp.SetPosition(layout._point(state["x"] - own[0], state["y"] - own[1]))
        state["x"] += width + PARKING_GAP
        state["row"] = max(state["row"], height)

    return park


def _natural(text: str) -> list[Any]:
    return [int(part) if part.isdigit() else part for part in re.split(r"(\d+)", text)]
