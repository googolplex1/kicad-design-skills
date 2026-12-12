"""Find KiCad, read its symbol libraries and copy symbols into a schematic as KiCad does.

Symbols come from the installed KiCad's own stock libraries, or from the
libraries in the project's ``sym-lib-table``, so a written schematic uses
the same symbol versions as the KiCad that checks it.
"""

from __future__ import annotations

import copy
from dataclasses import dataclass, field
import difflib
import os
from pathlib import Path
import re
import shutil
import subprocess
import sys

from .sexpr import Atom, Node, child, children, parse, real, value

# Schematic file versions written by each KiCad major version.
FILE_VERSIONS = {10: "20260306"}
UNIT = re.compile(r"_(\d+)_(\d+)$")


def find_kicad_cli() -> Path:
    """Return the ``kicad-cli`` executable: ``KICAD_CLI``, beside this Python, on the PATH or in its usual folder.

    Raises
    ------
    FileNotFoundError
        If none of these places has it.
    """
    configured = os.environ.get("KICAD_CLI")
    if configured:
        return Path(configured)
    name = "kicad-cli.exe" if os.name == "nt" else "kicad-cli"
    beside = Path(sys.executable).with_name(name)
    if beside.is_file():
        return beside
    found = shutil.which("kicad-cli")
    if found:
        return Path(found)
    def newest(path: Path) -> tuple[int, ...]:
        return tuple(int(part) for part in re.findall(r"\d+", path.parent.parent.name))

    usual = sorted(Path(os.environ.get("ProgramFiles", r"C:\Program Files")).glob("KiCad/*/bin/kicad-cli.exe"),
                   key=newest, reverse=True)  # the newest installation first
    usual.append(Path("/Applications/KiCad/KiCad.app/Contents/MacOS/kicad-cli"))
    for path in usual:
        if path.is_file():
            return path
    raise FileNotFoundError("kicad-cli not found; set KICAD_CLI to its path")


def kicad_version(cli: Path) -> tuple[int, str]:
    """Return the major version of a ``kicad-cli`` and its full version text.

    Raises
    ------
    RuntimeError
        If it cannot report a version.
    """
    done = subprocess.run([str(cli), "version"], capture_output=True, text=True, check=False)
    text = done.stdout.strip()
    match = re.match(r"(\d+)\.", text)
    if done.returncode != 0 or match is None:
        raise RuntimeError(f"{cli} did not report its version: {(done.stderr or text).strip()[-200:]}")
    return int(match.group(1)), text


def stock_symbols(cli: Path, major: int) -> Path:
    """Return the folder of the stock symbol libraries that belong to a ``kicad-cli``.

    Raises
    ------
    FileNotFoundError
        If ``KICADn_SYMBOL_DIR`` is unset and no usual folder exists.
    """
    configured = os.environ.get(f"KICAD{major}_SYMBOL_DIR")
    candidates = [Path(configured)] if configured else []
    candidates += [cli.parent.parent / "share" / "kicad" / "symbols",  # Windows, and Linux from /usr/bin
                   cli.parent.parent / "SharedSupport" / "symbols",  # macOS application bundle
                   Path("/usr/share/kicad/symbols"), Path("/usr/local/share/kicad/symbols")]
    for folder in candidates:
        if (folder / "Device.kicad_sym").is_file():
            return folder
    raise FileNotFoundError(f"no stock symbol libraries found for {cli}; set KICAD{major}_SYMBOL_DIR")


@dataclass(frozen=True)
class Pin:
    """One pin of a library symbol, in the symbol's own coordinates (millimetres, y upwards)."""

    number: str
    name: str
    type: str
    unit: int  # 0: in every unit
    body_style: int  # 0: in every body style
    x: float
    y: float
    angle: float
    hidden: bool


@dataclass
class Symbol:
    """A library symbol, flattened, as a schematic embeds it."""

    lib_id: str
    node: list[Node]
    pins: list[Pin] = field(default_factory=list)
    units: int = 1
    power: bool = False

    def unit_pins(self, unit: int, body_style: int = 1) -> list[Pin]:
        """Return the pins of one unit, with those shared by every unit."""
        return [p for p in self.pins if p.unit in (0, unit) and p.body_style in (0, body_style)]

    def outline(self, unit: int, body_style: int = 1) -> list[tuple[float, float]]:
        """Return points of one unit's drawn body in symbol coordinates: corners, line points and circle extremes."""
        points: list[tuple[float, float]] = []
        for part in children(self.node, "symbol"):
            suffix = UNIT.search(str(part[1]))
            if not suffix or int(suffix.group(1)) not in (0, unit) or int(suffix.group(2)) not in (0, body_style):
                continue
            for shape in part:
                if not isinstance(shape, list) or shape[0] not in ("rectangle", "polyline", "circle", "arc"):
                    continue
                for corner in ("start", "end", "mid"):
                    found = child(shape, corner)
                    if found is not None:
                        points.append((real(found[1]), real(found[2])))
                pts = child(shape, "pts")
                if pts is not None:
                    points += [(real(xy[1]), real(xy[2])) for xy in children(pts, "xy")]
                center, radius = child(shape, "center"), value(shape, "radius")
                if center is not None and radius is not None:
                    cx, cy, r = real(center[1]), real(center[2]), float(radius)
                    points += [(cx - r, cy - r), (cx + r, cy + r)]
        return points

    def property(self, name: str) -> list[Node] | None:
        """Return a property node of the symbol, or None."""
        return next((p for p in children(self.node, "property") if p[1] == name), None)


class Libraries:
    """The symbol libraries one project can use: its ``sym-lib-table`` first, then KiCad's stock libraries."""

    def __init__(self, stock: Path, project: Path | None = None) -> None:
        """Read the project's library table, when there is one, and remember the stock folder."""
        self.stock = stock
        self.project = project
        self.paths: dict[str, Path] = {}
        self._files: dict[Path, dict[str, list[Node]]] = {}
        table = project / "sym-lib-table" if project else None
        if table is not None and table.is_file():
            for lib in children(parse(table.read_text(encoding="utf-8")), "lib"):
                name, uri = value(lib, "name"), value(lib, "uri")
                if name and uri:
                    self.paths[name] = self._expand(uri)

    def _expand(self, uri: str) -> Path:
        """Return a library path with ``${KIPRJMOD}`` and ``${KICADn_SYMBOL_DIR}`` replaced."""
        text = uri.replace("${KIPRJMOD}", str(self.project or "."))
        text = re.sub(r"\$\{KICAD\d+_SYMBOL_DIR\}", self.stock.as_posix(), text)
        return Path(text)

    def add(self, name: str, path: Path) -> None:
        """Use a library file under a nickname, in place of any library of that name."""
        self.paths[name] = path

    def path(self, name: str) -> Path:
        """Return the file of a library nickname.

        Raises
        ------
        ValueError
            If neither the project nor the stock folder has the library.
        """
        path = self.paths.get(name) or self.stock / f"{name}.kicad_sym"
        if not path.is_file():
            raise ValueError(f"no symbol library {name!r}: not in the project's sym-lib-table or {self.stock}")
        return path

    def _symbols(self, path: Path) -> dict[str, list[Node]]:
        if path not in self._files:
            tree = parse(path.read_text(encoding="utf-8"))
            self._files[path] = {str(s[1]): s for s in children(tree, "symbol")}
        return self._files[path]

    def names(self, library: str) -> list[str]:
        """Return the symbol names of a library."""
        return sorted(self._symbols(self.path(library)))

    def symbol(self, lib_id: str) -> Symbol:
        """Return a symbol by ``Library:Name``, flattened when it extends another, renamed as a schematic embeds it.

        Raises
        ------
        ValueError
            If the library or the symbol does not exist.
        """
        library, _, name = lib_id.partition(":")
        if not name:
            raise ValueError(f"symbol {lib_id!r} must be Library:Name")
        symbols = self._symbols(self.path(library))
        node = _flatten(symbols, name, lib_id)
        return _describe(lib_id, node)


def _flatten(symbols: dict[str, list[Node]], name: str, lib_id: str) -> list[Node]:
    """Return a copy of a symbol with its ``extends`` chain resolved, named ``lib_id``."""
    if name not in symbols:
        close = difflib.get_close_matches(name, list(symbols), n=4, cutoff=0.5)
        hint = f"; close names: {', '.join(close)}" if close else ""
        raise ValueError(f"no symbol {name!r} in library {lib_id.partition(':')[0]!r}{hint}")
    own = symbols[name]
    parent = value(own, "extends")
    if parent is None:
        node = copy.deepcopy(own)
    else:
        base = _flatten(symbols, parent, lib_id)
        overrides = {p[1]: p for p in children(own, "property")}
        node = [item for item in base if not (isinstance(item, list) and item and item[0] == "property")]
        inherited = [p for p in children(base, "property") if p[1] not in overrides]
        # The derived symbol's own flags and fields replace the parent's; its units are the parent's, renamed.
        flags = {item[0]: item for item in own[2:] if isinstance(item, list) and item[0] not in ("property", "extends")}
        node = [flags.get(item[0], item) if isinstance(item, list) and item[0] in flags else item for item in node]
        at = next((i for i, item in enumerate(node) if isinstance(item, list) and item[0] == "symbol"), len(node))
        node[at:at] = [copy.deepcopy(p) for p in children(own, "property")] + inherited
    node[1] = lib_id
    for unit in children(node, "symbol"):  # units are named after the symbol itself, without the library
        suffix = UNIT.search(str(unit[1]))
        if suffix:
            unit[1] = f"{name}{suffix.group(0)}"
    return node


def _describe(lib_id: str, node: list[Node]) -> Symbol:
    """Return a symbol with its pins, unit count and power flag read from its node."""
    symbol = Symbol(lib_id, node, power=child(node, "power") is not None)
    for unit in children(node, "symbol"):
        suffix = UNIT.search(str(unit[1]))
        if not suffix:
            continue
        number, style = int(suffix.group(1)), int(suffix.group(2))
        symbol.units = max(symbol.units, number)
        for pin in children(unit, "pin"):
            at = child(pin, "at")
            hide = child(pin, "hide")
            hidden = Atom("hide") in pin or (hide is not None and hide[1] == "yes")
            name_node, number_node = child(pin, "name"), child(pin, "number")
            if at is None or number_node is None:
                continue
            symbol.pins.append(Pin(str(number_node[1]), str(name_node[1]) if name_node else "", str(pin[1]),
                                   number, style, real(at[1]), real(at[2]),
                                   real(at[3]) if len(at) > 3 else 0.0, hidden))
    return symbol
