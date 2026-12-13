"""Plain board data and settings the rules work on, independent of the KiCad API."""

from __future__ import annotations

from collections.abc import Callable, Mapping
from dataclasses import dataclass, field
import re

Rect = tuple[float, float, float, float]  # xmin, ymin, xmax, ymax in mm
Point = tuple[float, float]
CopperQuery = Callable[[str, float, float], "str | None"]
CONFIG_NAME = "pcblint.toml"  # the configuration file the linter reads from beside the board


@dataclass(frozen=True)
class Pad:
    """One footprint pad, in millimetres.

    ``pour`` is ``solid`` or ``thermal`` when the pad joins a filled zone of its
    own net on one of its layers, and empty otherwise. ``pin_type`` is the
    electrical type of the schematic pin, such as ``power_in`` or
    ``power_in+no_connect`` for stacked pins, or empty when the board has none.
    """

    number: str
    net: str
    x: float
    y: float
    bbox: Rect
    layers: frozenset[str]
    pour: str = ""
    pin_type: str = ""

    @property
    def through_hole(self) -> bool:
        """Return whether the pad spans more than one copper layer."""
        return len(self.layers) > 1


@dataclass(frozen=True)
class Text:
    """A reference designator as drawn: its layer, visibility and outline."""

    layer: str
    visible: bool
    bbox: Rect


@dataclass(frozen=True)
class Footprint:
    """One placed footprint. ``rotation`` is in degrees, ``side`` is F or B.

    ``in_bom`` is False for logos, net ties, mounting holes and other items
    excluded from the bill of materials. ``lint_exception`` holds the text of
    the footprint's ``pcblint`` field, such as ``"MK002: crowded group"``.
    ``block`` is the name of the KiCad group that holds the footprint, as
    the layout helper's blocks are stored, or empty. ``models`` holds each
    shown 3D model as (file name as written, ``found``, ``missing`` or
    ``unresolved``), or None when the backend did not read models.
    """

    ref: str
    footprint: str
    x: float
    y: float
    rotation: float
    side: str
    sheet: str
    bbox: Rect
    pads: tuple[Pad, ...]
    value: str = ""
    ref_text: Text | None = None
    in_bom: bool = True
    lint_exception: str = ""
    block: str = ""
    models: tuple[tuple[str, str], ...] | None = None


@dataclass(frozen=True)
class Track:
    """One straight or arc track piece; ``length`` follows the arc."""

    net: str
    layer: str
    x1: float
    y1: float
    x2: float
    y2: float
    width: float
    length: float


@dataclass(frozen=True)
class Via:
    """One via, in millimetres."""

    net: str
    x: float
    y: float
    diameter: float


@dataclass(frozen=True)
class Board:
    """The board data the rules need.

    ``zone_nets`` have copper zones. ``copper_layers`` are in stack order.
    ``outline`` holds the board outline polygons. ``netclasses`` maps a net
    to its net class names, comma-separated. ``copper_at(layer, x, y)``
    returns the net of filled zone copper at a point, or None; without it,
    rules that need zone fills are skipped. ``silk`` holds the outlines of
    board-level silkscreen texts and drawings per layer; rectangles count
    by their edges. ``unrouted`` counts the connections KiCad shows as
    ratsnest lines, or is None when unknown. ``outline_closed`` is False
    when the Edge.Cuts items do not form closed shapes, for example with a
    gap or a loose line; ``outline`` then holds KiCad's substitute, a box
    around the Edge.Cuts items.
    """

    footprints: tuple[Footprint, ...]
    tracks: tuple[Track, ...] = ()
    vias: tuple[Via, ...] = ()
    zone_nets: frozenset[str] = frozenset()
    copper_layers: tuple[str, ...] = ("F.Cu", "B.Cu")
    outline: tuple[tuple[Point, ...], ...] = ()
    netclasses: Mapping[str, str] = field(default_factory=dict)
    copper_at: CopperQuery | None = None
    silk: Mapping[str, tuple[Rect, ...]] = field(default_factory=dict)
    unrouted: int | None = None
    outline_closed: bool = True


@dataclass(frozen=True)
class Finding:
    """One reported issue. ``severity`` is ``warning`` or ``info``.

    ``subjects`` name what the finding is about, such as references, a net
    and a layer; with the rule they identify it in the stored set. ``pins``
    name the IC pins it is about, such as ``U1.7``. They are not part of its
    identity, so a finding stays known when its list of pins changes, but
    an ``[[ignore]]`` entry matches them like subjects.
    """

    rule: str
    severity: str
    subjects: tuple[str, ...]
    message: str
    x: float
    y: float
    pins: tuple[str, ...] = ()


@dataclass(frozen=True)
class Ignore:
    """A suppression: subjects are fnmatch patterns; a reason is required.

    With ``match`` ``any``, the entry suppresses a finding when one of its
    subjects or pins matches a pattern. With ``all``, every subject and every
    pin of the finding must match one.
    """

    rule: str
    subjects: tuple[str, ...]
    reason: str
    match: str = "any"


@dataclass(frozen=True)
class Config:
    """Thresholds in millimetres, name patterns and per-project settings.

    ``severity`` maps rule codes to "warning" or "info" and overrides the
    rules' default severities.
    """

    disabled: frozenset[str] = frozenset()
    severity: Mapping[str, str] = field(default_factory=dict)
    ground_nets: str = r"^(GND\w*|[ADPS]GND\w*|VSS\w*|0V)$"
    supply_nets: str = r"^\+|^-\d|^V(CC|DD|BUS|BAT|IN|SYS)|\d+V\d*|PWR|SUPPLY"
    fast_nets: str = r"CLK|SCK|XIN|XOUT|XTAL|USB_?D|D[+-]$|_D[PMN]$|QSPI|SDIO|MOSI|MISO|_RF|RF_"
    fast_netclasses: tuple[str, ...] = ("USB", "RF", "HighSpeed", "Fast", "Clock")
    owner_refs: str = r"^U\d"
    connector_refs: str = r"^(J|P|CN|USB)\d"
    testpoint_refs: str = r"^TP\d"
    esd_parts: str = r"TVS|ESD|USBLC|TPD\d|PESD|SRV05|SMBJ|SMAJ|PRTR|RCLAMP|IP4\d"
    mounting_holes: str = r"MountingHole|^H\d|^MH\d"
    net_ties: str = r"NetTie|^NT\d"
    small_passives: str = r"0201|0402|0603"
    stranded_prefixes: tuple[str, ...] = ("R", "C", "L", "FB", "D")
    decoupling_max_mm: float = 2.0
    partner_gap_mm: float = 1.0
    crystal_max_mm: float = 4.0
    unowned_mm: float = 10.0
    near_miss_mm: float = 0.3
    row_search_mm: float = 8.0
    neighbour_mm: float = 4.0
    stranded_mm: float = 10.0
    max_ratsnest_pads: int = 16
    detour_ratio: float = 1.6
    detour_min_excess_mm: float = 3.0
    escape_mm: float = 1.5
    jog_mm: float = 0.25
    off_angle_mm: float = 0.2
    sample_mm: float = 0.25
    launch_mm: float = 0.6
    reference_gap_mm: float = 2.0
    reference_detour_mm: float = 1.0
    stitch_mm: float = 2.0
    edge_fast_mm: float = 3.0
    power_track_mm: float = 0.5
    via_group_mm: float = 1.5
    decoupling_via_mm: float = 1.0
    tombstone_ratio: float = 2.0
    designator_gap_mm: float = 2.0
    designator_margin_mm: float = 0.25
    testpoint_ground_mm: float = 10.0
    testpoint_min_mm: float = 0.8
    ignores: tuple[Ignore, ...] = field(default_factory=tuple)

    def is_ground(self, net: str) -> bool:
        """Return whether a net name is a ground net."""
        return re.search(self.ground_nets, net.rsplit("/", 1)[-1], re.IGNORECASE) is not None

    def is_fast(self, net: str, board: Board) -> bool:
        """Return whether a net carries fast edges, by name or net class."""
        if not net or self.is_ground(net):
            return False
        classes = {c.strip() for c in board.netclasses.get(net, "").split(",")}
        if classes & set(self.fast_netclasses):
            return True
        return re.search(self.fast_nets, net.rsplit("/", 1)[-1], re.IGNORECASE) is not None
