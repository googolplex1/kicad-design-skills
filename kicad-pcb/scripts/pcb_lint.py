"""Lint a KiCad PCB for layout-quality findings that DRC does not check.

DRC answers whether a board can be built. This linter reports placement and
routing patterns that make a board hard to route, read or debug: decoupling
parts far from their pins, near-miss alignments, mixed rotations, stranded
parts, width changes inside a run, detours and jogs.

Run it with KiCad's bundled Python, which provides the ``pcbnew`` module::

    "<KiCad>/bin/python.exe" pcb_lint.py board.kicad_pcb

Exit 0: no warnings; 1: warnings remain; 2: invalid input or no ``pcbnew``.
Findings are heuristics. Each one needs a fix or a recorded reason.
"""

from __future__ import annotations

import argparse
from dataclasses import asdict, dataclass, field, replace
import fnmatch
import heapq
import json
import math
from pathlib import Path
import re
import sys
from collections.abc import Callable, Iterable, Sequence
from typing import Any

Rect = tuple[float, float, float, float]  # xmin, ymin, xmax, ymax in mm

RULES = {
    "PL001": "Pin-owned part is far from its pin",
    "PL002": "Parts of one type are almost, but not exactly, aligned",
    "PL003": "Neighbouring parts of one type are rotated differently",
    "PL004": "Part is far from everything it connects to",
    "RT001": "Track width changes inside a run",
    "RT002": "Two-pad connection takes a long detour",
    "RT003": "Tiny jog, acute corner or mergeable segments",
}

NON_POLARIZED_PREFIXES = ("R", "C", "L", "FB")
POLARIZED_FOOTPRINT_HINTS = ("CP_", "Polarized", "LED", "D_")


# --------------------------------------------------------------------------
# Board model: plain data, independent of the KiCad API


@dataclass(frozen=True)
class Pad:
    """One footprint pad, in millimetres."""

    number: str
    net: str
    x: float
    y: float
    bbox: Rect
    layers: frozenset[str]


@dataclass(frozen=True)
class Footprint:
    """One placed footprint. ``rotation`` is in degrees, ``side`` is F or B."""

    ref: str
    footprint: str
    x: float
    y: float
    rotation: float
    side: str
    sheet: str
    bbox: Rect
    pads: tuple[Pad, ...]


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
    """The parts of a board the rules need. ``zone_nets`` have copper zones."""

    footprints: tuple[Footprint, ...]
    tracks: tuple[Track, ...] = ()
    vias: tuple[Via, ...] = ()
    zone_nets: frozenset[str] = frozenset()


@dataclass(frozen=True)
class Finding:
    """One reported issue. ``severity`` is ``warning`` or ``info``."""

    rule: str
    severity: str
    subjects: tuple[str, ...]
    message: str
    x: float
    y: float

    def fingerprint(self) -> str:
        """Return a stable identity used by baselines."""
        return f"{self.rule}|{'|'.join(self.subjects)}|{self.x:.1f}|{self.y:.1f}"


@dataclass(frozen=True)
class Ignore:
    """A suppression: subjects are fnmatch patterns; a reason is required."""

    rule: str
    subjects: tuple[str, ...]
    reason: str


@dataclass(frozen=True)
class Config:
    """Thresholds in millimetres and per-project settings."""

    disabled: frozenset[str] = frozenset()
    ground_nets: str = r"^(GND|AGND|DGND|PGND|GNDA|GNDD|GNDPWR|VSS|0V)$"
    supply_nets: str = r"^\+|^-\d|^V(CC|DD|BUS|BAT|IN|SYS)|\d+V\d*|PWR|SUPPLY"
    owner_refs: str = r"^U\d"
    stranded_prefixes: tuple[str, ...] = ("R", "C", "L", "FB", "D")
    decoupling_max_mm: float = 2.0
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
    ignores: tuple[Ignore, ...] = field(default_factory=tuple)

    def is_ground(self, net: str) -> bool:
        """Return whether a net name is a ground net."""
        return re.search(self.ground_nets, net.rsplit("/", 1)[-1], re.IGNORECASE) is not None


# --------------------------------------------------------------------------
# Geometry helpers


def distance(ax: float, ay: float, bx: float, by: float) -> float:
    """Return the distance between two points."""
    return math.hypot(ax - bx, ay - by)


def rect_gap(a: Rect, b: Rect) -> float:
    """Return the gap between two rectangles, or 0 when they touch or overlap."""
    dx = max(a[0] - b[2], b[0] - a[2], 0.0)
    dy = max(a[1] - b[3], b[1] - a[3], 0.0)
    return math.hypot(dx, dy)


def point_in_rect(x: float, y: float, rect: Rect, margin: float = 0.0) -> bool:
    """Return whether a point lies inside a rectangle grown by ``margin``."""
    return rect[0] - margin <= x <= rect[2] + margin and rect[1] - margin <= y <= rect[3] + margin


def _orientation(ax: float, ay: float, bx: float, by: float, cx: float, cy: float) -> float:
    """Return the signed area of triangle a-b-c."""
    return (bx - ax) * (cy - ay) - (by - ay) * (cx - ax)


def segments_cross(a: Sequence[float], b: Sequence[float]) -> bool:
    """Return whether two segments (x1, y1, x2, y2) cross at interior points."""
    d1 = _orientation(b[0], b[1], b[2], b[3], a[0], a[1])
    d2 = _orientation(b[0], b[1], b[2], b[3], a[2], a[3])
    d3 = _orientation(a[0], a[1], a[2], a[3], b[0], b[1])
    d4 = _orientation(a[0], a[1], a[2], a[3], b[2], b[3])
    return d1 * d2 < 0 and d3 * d4 < 0


def segment_hits_rect(seg: Sequence[float], rect: Rect) -> bool:
    """Return whether a segment touches the inside of a rectangle."""
    if point_in_rect(seg[0], seg[1], rect) or point_in_rect(seg[2], seg[3], rect):
        return True
    x0, y0, x1, y1 = rect
    edges = ((x0, y0, x1, y0), (x1, y0, x1, y1), (x1, y1, x0, y1), (x0, y1, x0, y0))
    return any(segments_cross(seg, edge) for edge in edges)


# --------------------------------------------------------------------------
# Placement rules


def _prefix(ref: str) -> str:
    """Return the letters of a reference designator, such as ``C`` for C12."""
    match = re.match(r"[A-Za-z]+", ref)
    return match.group(0).upper() if match else ""


def _orientation_key(fp: Footprint) -> int:
    """Return rotation as an axis for non-polarized two-pad parts, else in full."""
    rotation = round(fp.rotation) % 360
    polarized = any(hint in fp.footprint for hint in POLARIZED_FOOTPRINT_HINTS)
    if len(fp.pads) == 2 and _prefix(fp.ref) in NON_POLARIZED_PREFIXES and not polarized:
        return rotation % 180
    return rotation


def _owner_pads(board: Board, config: Config, net: str, exclude: str) -> list[tuple[Footprint, Pad]]:
    """Return pads of owner parts (ICs) on ``net``, excluding footprint ``exclude``."""
    return [
        (fp, pad)
        for fp in board.footprints
        if fp.ref != exclude and re.search(config.owner_refs, fp.ref)
        for pad in fp.pads
        if pad.net == net
    ]


def _ground_cap_pad(fp: Footprint, config: Config) -> Pad | None:
    """Return the non-ground pad of a two-pad capacitor to ground, else None."""
    if _prefix(fp.ref) != "C" or len(fp.pads) != 2 or not all(p.net for p in fp.pads):
        return None
    grounded = [config.is_ground(p.net) for p in fp.pads]
    return fp.pads[grounded.index(False)] if grounded.count(True) == 1 else None


def supply_nets(board: Board, config: Config) -> set[str]:
    """Return nets treated as supplies: by name, by zone, or by two or more ground capacitors."""
    cap_count: dict[str, int] = {}
    nets: set[str] = set()
    for fp in board.footprints:
        cap_pad = _ground_cap_pad(fp, config)
        if cap_pad:
            cap_count[cap_pad.net] = cap_count.get(cap_pad.net, 0) + 1
        nets.update(p.net for p in fp.pads if p.net)
    return {
        net for net in nets
        if not config.is_ground(net) and (
            re.search(config.supply_nets, net.rsplit("/", 1)[-1], re.IGNORECASE)
            or net in board.zone_nets or cap_count.get(net, 0) >= 2
        )
    }


def _blockers(board: Board, config: Config, seg: tuple[float, float, float, float],
              skip: set[str], net: str) -> list[str]:
    """Return parts between two points, other than same-net parts and ground capacitors."""
    found = []
    for fp in board.footprints:
        if fp.ref in skip or any(pad.net == net for pad in fp.pads) or _ground_cap_pad(fp, config):
            continue
        if segment_hits_rect(seg, fp.bbox):
            found.append(fp.ref)
    return found


def check_pin_ownership(board: Board, config: Config) -> list[Finding]:
    """PL001: decoupling capacitors and crystals sit next to the pins they serve.

    A capacitor counts as decoupling when its non-ground net is a supply net.
    A crystal counts when no pad is on a supply; oscillators with a supply pin
    drive their output and are skipped.
    """
    supplies = supply_nets(board, config)
    findings = []
    for fp in board.footprints:
        cap_pad = _ground_cap_pad(fp, config)
        if cap_pad and cap_pad.net in supplies:
            candidates, limit, role = [cap_pad], config.decoupling_max_mm, "decouples"
        elif _prefix(fp.ref) == "Y" and not any(p.net in supplies for p in fp.pads):
            candidates = [p for p in fp.pads if p.net and not config.is_ground(p.net)]
            limit, role = config.crystal_max_mm, "clocks"
        else:
            continue
        options = [
            (rect_gap(own.bbox, pin.bbox), own, owner, pin)
            for own in candidates
            for owner, pin in _owner_pads(board, config, own.net, fp.ref)
        ]
        if not options:
            continue
        gap, own, owner, pin = min(options, key=lambda o: o[0])
        seg = (own.x, own.y, pin.x, pin.y)
        between = _blockers(board, config, seg, {fp.ref, owner.ref}, own.net)
        if gap > config.unowned_mm:
            findings.append(Finding(
                "PL001", "info", (fp.ref, owner.ref),
                f"{fp.ref} on {own.net} is {gap:.1f} mm from the nearest IC pin ({owner.ref} pin "
                f"{pin.number}); record which part it serves",
                fp.x, fp.y,
            ))
        elif gap > limit or between:
            detail = f"; {', '.join(between)} in between" if between else ""
            findings.append(Finding(
                "PL001", "warning", (fp.ref, owner.ref),
                f"{fp.ref} {role} {owner.ref} pin {pin.number} ({own.net}) with a "
                f"{gap:.2f} mm pad gap, limit {limit:.1f} mm{detail}",
                fp.x, fp.y,
            ))
    return findings


def _same_type_pairs(board: Board, reach: float) -> Iterable[tuple[Footprint, Footprint]]:
    """Yield pairs of footprints of one type on one side within ``reach``."""
    groups: dict[tuple[str, str], list[Footprint]] = {}
    for fp in board.footprints:
        if fp.pads:
            groups.setdefault((fp.footprint, fp.side), []).append(fp)
    for members in groups.values():
        members.sort(key=lambda f: f.x)
        for i, a in enumerate(members):
            for b in members[i + 1:]:
                if b.x - a.x > reach:
                    break
                if distance(a.x, a.y, b.x, b.y) <= reach:
                    yield a, b


def check_alignment(board: Board, config: Config) -> list[Finding]:
    """PL002: parts of one type in a row share one coordinate exactly."""
    findings = []
    for a, b in _same_type_pairs(board, config.row_search_mm):
        dx, dy = abs(a.x - b.x), abs(a.y - b.y)
        for offset, other, axis in ((dx, dy, "x"), (dy, dx, "y")):
            if 0.001 < offset <= config.near_miss_mm and other > offset:
                findings.append(Finding(
                    "PL002", "warning", tuple(sorted((a.ref, b.ref))),
                    f"{a.ref} and {b.ref} ({a.footprint}) are {offset:.3f} mm out of line in {axis}",
                    (a.x + b.x) / 2, (a.y + b.y) / 2,
                ))
    return findings


def check_rotation(board: Board, config: Config) -> list[Finding]:
    """PL003: neighbouring parts of one type share one rotation."""
    findings = []
    for a, b in _same_type_pairs(board, config.neighbour_mm):
        if _orientation_key(a) != _orientation_key(b):
            findings.append(Finding(
                "PL003", "warning", tuple(sorted((a.ref, b.ref))),
                f"{a.ref} at {a.rotation:.0f}° and {b.ref} at {b.rotation:.0f}° ({a.footprint}) "
                f"are neighbours with different rotations",
                (a.x + b.x) / 2, (a.y + b.y) / 2,
            ))
    return findings


def _signal_nets(board: Board, config: Config) -> dict[str, list[tuple[Footprint, Pad]]]:
    """Return nets that show as ratsnest lines: not ground, zone or huge nets."""
    nets: dict[str, list[tuple[Footprint, Pad]]] = {}
    for fp in board.footprints:
        for pad in fp.pads:
            if pad.net and not pad.net.startswith("unconnected-"):
                nets.setdefault(pad.net, []).append((fp, pad))
    return {
        net: members for net, members in nets.items()
        if not config.is_ground(net) and net not in board.zone_nets
        and 2 <= len(members) <= config.max_ratsnest_pads
    }


def check_stranded(board: Board, config: Config) -> list[Finding]:
    """PL004: a small part is near at least one of the parts it connects to."""
    nets = _signal_nets(board, config)
    findings = []
    for fp in board.footprints:
        if not 2 <= len(fp.pads) <= 4 or _prefix(fp.ref) not in config.stranded_prefixes:
            continue
        nearest: list[float] = []
        for pad in fp.pads:
            others = [o for o in nets.get(pad.net, []) if o[0].ref != fp.ref]
            if others:
                nearest.append(min(distance(pad.x, pad.y, o[1].x, o[1].y) for o in others))
        if nearest and min(nearest) > config.stranded_mm:
            findings.append(Finding(
                "PL004", "warning", (fp.ref,),
                f"{fp.ref} is {min(nearest):.1f} mm from its nearest connection, "
                f"limit {config.stranded_mm:.1f} mm",
                fp.x, fp.y,
            ))
    return findings


def ratsnest(board: Board, config: Config) -> list[tuple[str, Footprint, Pad, Footprint, Pad]]:
    """Return minimum-spanning-tree ratsnest edges of the signal nets."""
    edges = []
    for net, members in sorted(_signal_nets(board, config).items()):
        seen = {0}
        heap = [(distance(members[0][1].x, members[0][1].y, m[1].x, m[1].y), 0, j)
                for j, m in enumerate(members) if j]
        heapq.heapify(heap)
        while heap and len(seen) < len(members):
            _, i, j = heapq.heappop(heap)
            if j in seen:
                continue
            seen.add(j)
            edges.append((net, members[i][0], members[i][1], members[j][0], members[j][1]))
            for k, m in enumerate(members):
                if k not in seen:
                    d = distance(members[j][1].x, members[j][1].y, m[1].x, m[1].y)
                    heapq.heappush(heap, (d, j, k))
    return edges


def placement_metrics(board: Board, config: Config) -> dict[str, Any]:
    """Return ratsnest length and crossing counts, overall and per sheet."""
    edges = ratsnest(board, config)
    segs = [(e[2].x, e[2].y, e[4].x, e[4].y) for e in edges]
    sheet_of = [e[1].sheet if e[1].sheet == e[3].sheet else "(between sheets)" for e in edges]
    per_sheet: dict[str, dict[str, float]] = {}
    for sheet, seg in zip(sheet_of, segs):
        entry = per_sheet.setdefault(sheet, {"edges": 0, "length_mm": 0.0, "crossings": 0})
        entry["edges"] += 1
        entry["length_mm"] += distance(*seg)
    crossings = 0
    for i, a in enumerate(segs):
        for j in range(i + 1, len(segs)):
            if edges[i][0] != edges[j][0] and segments_cross(a, segs[j]):
                crossings += 1
                per_sheet[sheet_of[i]]["crossings"] += 1
    for entry in per_sheet.values():
        entry["length_mm"] = round(entry["length_mm"], 1)
    return {
        "ratsnest_edges": len(edges),
        "ratsnest_length_mm": round(sum(distance(*s) for s in segs), 1),
        "ratsnest_crossings": crossings,
        "per_sheet": dict(sorted(per_sheet.items())),
    }


# --------------------------------------------------------------------------
# Routing rules


Point = tuple[float, float]


def _key(x: float, y: float) -> Point:
    """Return a point rounded to 0.1 µm, used to join track ends."""
    return (round(x, 4), round(y, 4))


@dataclass
class _Joint:
    """Track ends meeting at one point on one net and layer.

    ``reason`` says why a run ends here: pad, via, branch or end. It is empty
    where exactly two tracks meet in free space.
    """

    tracks: list[int] = field(default_factory=list)
    reason: str = ""


JointKey = tuple[str, str, Point]


def _joints(board: Board) -> dict[JointKey, _Joint]:
    """Group track ends by net, layer and point, and record where runs end."""
    joints: dict[JointKey, _Joint] = {}
    for i, t in enumerate(board.tracks):
        for x, y in ((t.x1, t.y1), (t.x2, t.y2)):
            joints.setdefault((t.net, t.layer, _key(x, y)), _Joint()).tracks.append(i)
    pads = [pad for fp in board.footprints for pad in fp.pads]
    for (net, layer, (x, y)), joint in joints.items():
        if any(p.net == net and layer in p.layers and point_in_rect(x, y, p.bbox) for p in pads):
            joint.reason = "pad"
        elif any(v.net == net and distance(v.x, v.y, x, y) <= v.diameter / 2 for v in board.vias):
            joint.reason = "via"
        elif len(joint.tracks) != 2:
            joint.reason = "branch" if len(joint.tracks) > 2 else "end"
    return joints


def _direction(t: Track, x: float, y: float) -> tuple[float, float]:
    """Return the unit vector pointing from point (x, y) along track ``t``."""
    if distance(t.x1, t.y1, x, y) < distance(t.x2, t.y2, x, y):
        dx, dy = t.x2 - t.x1, t.y2 - t.y1
    else:
        dx, dy = t.x1 - t.x2, t.y1 - t.y2
    norm = math.hypot(dx, dy) or 1.0
    return dx / norm, dy / norm


def _other_end(t: Track, at: Point) -> Point:
    """Return the end of track ``t`` that is not at point ``at``."""
    return _key(t.x2, t.y2) if _key(t.x1, t.y1) == at else _key(t.x1, t.y1)


def _walk(board: Board, joints: dict[JointKey, _Joint], key: JointKey, index: int) -> tuple[float, str]:
    """Follow a run from a joint along one width; return its length and why it ends."""
    net, layer, at = key
    width = board.tracks[index].width
    length = 0.0
    for _ in range(len(board.tracks)):
        track = board.tracks[index]
        length += track.length
        at = _other_end(track, at)
        joint = joints[(net, layer, at)]
        if joint.reason:
            return length, joint.reason
        index = next(i for i in joint.tracks if i != index)
        if abs(board.tracks[index].width - width) > 1e-4:
            return length, "width change"
    return length, "loop"


def check_routing_geometry(board: Board, config: Config) -> list[Finding]:
    """RT001 and RT003: width changes, jogs, acute corners and mergeable pieces.

    A narrower section that runs at most ``escape_mm`` into a pad is a pad
    escape and passes. Short pieces that turn a corner in two 45° steps are
    chamfers and pass; short pieces between parallel tracks are jogs.
    """
    findings = []
    joints = _joints(board)
    for key, joint in sorted(joints.items()):
        if joint.reason:
            continue
        net, layer, (x, y) = key
        ia, ib = joint.tracks
        a, b = board.tracks[ia], board.tracks[ib]
        subjects = (net, layer)
        if abs(a.width - b.width) > 1e-4:
            narrow = ia if a.width < b.width else ib
            run, end = _walk(board, joints, key, narrow)
            if not (end == "pad" and run <= config.escape_mm):
                findings.append(Finding(
                    "RT001", "warning", subjects,
                    f"{net} on {layer} changes width {a.width:.3f} → {b.width:.3f} mm; "
                    f"the narrow side runs {run:.2f} mm to a {end}",
                    x, y,
                ))
        ua, ub = _direction(a, x, y), _direction(b, x, y)
        cosine = ua[0] * ub[0] + ua[1] * ub[1]
        if cosine < -0.99995 and abs(a.width - b.width) <= 1e-4:
            findings.append(Finding(
                "RT003", "info", subjects,
                f"{net} on {layer}: two collinear pieces could be one", x, y,
            ))
        elif cosine > 1e-6:
            angle = math.degrees(math.acos(max(-1.0, min(1.0, cosine))))
            findings.append(Finding(
                "RT003", "warning", subjects,
                f"{net} on {layer} turns at an acute {angle:.0f}° corner", x, y,
            ))
    for index, t in enumerate(board.tracks):
        if t.length >= config.jog_mm:
            continue
        ends = [(t.net, t.layer, _key(px, py)) for px, py in ((t.x1, t.y1), (t.x2, t.y2))]
        if any(joints[k].reason for k in ends):
            continue
        neighbours = [
            _direction(board.tracks[next(i for i in joints[k].tracks if i != index)], k[2][0], k[2][1])
            for k in ends
        ]
        dot = neighbours[0][0] * neighbours[1][0] + neighbours[0][1] * neighbours[1][1]
        shape = "jog" if dot < -0.98 else "hairpin" if dot > 0.98 else ""
        if shape:
            findings.append(Finding(
                "RT003", "warning", (t.net, t.layer),
                f"{t.net} on {t.layer} has a {t.length:.3f} mm {shape} between two bends",
                (t.x1 + t.x2) / 2, (t.y1 + t.y2) / 2,
            ))
    return findings


def check_detours(board: Board, config: Config) -> list[Finding]:
    """RT002: a routed two-pad connection is not much longer than the direct line."""
    pads_by_net: dict[str, list[Pad]] = {}
    for fp in board.footprints:
        for pad in fp.pads:
            if pad.net:
                pads_by_net.setdefault(pad.net, []).append(pad)
    length_by_net: dict[str, float] = {}
    for t in board.tracks:
        length_by_net[t.net] = length_by_net.get(t.net, 0.0) + t.length
    findings = []
    for net, routed in sorted(length_by_net.items()):
        pads = pads_by_net.get(net, [])
        if len(pads) != 2 or net in board.zone_nets:
            continue
        direct = distance(pads[0].x, pads[0].y, pads[1].x, pads[1].y)
        if direct > 0 and routed / direct > config.detour_ratio and routed - direct > config.detour_min_excess_mm:
            findings.append(Finding(
                "RT002", "warning", (net,),
                f"{net} is routed {routed:.1f} mm for a {direct:.1f} mm direct distance "
                f"({routed / direct:.1f}×)",
                (pads[0].x + pads[1].x) / 2, (pads[0].y + pads[1].y) / 2,
            ))
    return findings


CHECKS: tuple[Callable[[Board, Config], list[Finding]], ...] = (
    check_pin_ownership, check_alignment, check_rotation, check_stranded,
    check_routing_geometry, check_detours,
)


def lint(board: Board, config: Config) -> list[Finding]:
    """Run every enabled rule and drop suppressed findings."""
    findings = [f for check in CHECKS for f in check(board, config) if f.rule not in config.disabled]
    return [f for f in findings if not any(_suppresses(i, f) for i in config.ignores)]


def _suppresses(ignore: Ignore, finding: Finding) -> bool:
    """Return whether an ignore entry matches a finding."""
    if ignore.rule != finding.rule:
        return False
    return any(fnmatch.fnmatchcase(s, p) for s in finding.subjects for p in ignore.subjects)


# --------------------------------------------------------------------------
# Configuration, KiCad loading and command line


def load_config(path: Path | None) -> Config:
    """Read a TOML configuration; unknown keys and missing reasons are errors."""
    if path is None:
        return Config()
    import tomllib

    data = tomllib.loads(path.read_text(encoding="utf-8"))
    ignores = []
    for entry in data.pop("ignore", []):
        rule, subjects, reason = entry.get("rule"), entry.get("subjects"), entry.get("reason", "")
        if rule not in RULES or not isinstance(subjects, list) or not str(reason).strip():
            raise ValueError(f"{path}: each [[ignore]] needs a known rule, a subjects list and a reason")
        ignores.append(Ignore(rule, tuple(str(s) for s in subjects), str(reason)))
    disabled = frozenset(data.pop("disable", []))
    unknown_rules = disabled - RULES.keys()
    if unknown_rules:
        raise ValueError(f"{path}: unknown rules in disable: {sorted(unknown_rules)}")
    known = {name for name in Config.__dataclass_fields__} - {"ignores", "disabled"}
    unknown = set(data) - known
    if unknown:
        raise ValueError(f"{path}: unknown settings: {sorted(unknown)}")
    defaults = Config()
    settings: dict[str, Any] = {}
    for key, value in data.items():
        default = getattr(defaults, key)
        if isinstance(value, list):
            value = tuple(str(item) for item in value)
        elif isinstance(default, float) and isinstance(value, int) and not isinstance(value, bool):
            value = float(value)
        if type(value) is not type(default):
            raise ValueError(f"{path}: {key} must be a {type(default).__name__}")
        settings[key] = value
    return replace(defaults, disabled=disabled, ignores=tuple(ignores), **settings)


def load_board(path: Path) -> Board:
    """Load a board through KiCad's ``pcbnew`` module, converting to millimetres."""
    import pcbnew  # type: ignore[import-not-found]

    def mm(value: Any) -> float:
        return float(value) / 1e6

    def rect(box: Any) -> Rect:
        return (mm(box.GetLeft()), mm(box.GetTop()), mm(box.GetRight()), mm(box.GetBottom()))

    board = pcbnew.LoadBoard(str(path))
    footprints = []
    for fp in board.GetFootprints():
        ref = str(fp.GetReference())
        if ref.startswith(("#", "REF")):
            continue
        side = "B" if fp.IsFlipped() else "F"
        courtyard = fp.GetCourtyard(pcbnew.B_CrtYd if side == "B" else pcbnew.F_CrtYd)
        box = courtyard.BBox() if courtyard.OutlineCount() else fp.GetBoundingBox(False, False)
        pads = tuple(
            Pad(
                str(pad.GetNumber()), str(pad.GetNetname()),
                mm(pad.GetPosition().x), mm(pad.GetPosition().y), rect(pad.GetBoundingBox()),
                frozenset(str(board.GetLayerName(layer)) for layer in pad.GetLayerSet().CuStack()),
            )
            for pad in fp.Pads()
        )
        footprints.append(Footprint(
            ref, str(fp.GetFPID().GetLibItemName()), mm(fp.GetPosition().x), mm(fp.GetPosition().y),
            float(fp.GetOrientationDegrees()) % 360, side, str(fp.GetSheetname()), rect(box), pads,
        ))
    tracks, vias = [], []
    for item in board.GetTracks():
        if item.GetClass() == "PCB_VIA":
            vias.append(Via(str(item.GetNetname()), mm(item.GetPosition().x), mm(item.GetPosition().y),
                            mm(item.GetWidth(pcbnew.F_Cu))))
        else:
            start, end = item.GetStart(), item.GetEnd()
            tracks.append(Track(str(item.GetNetname()), str(item.GetLayerName()), mm(start.x), mm(start.y),
                                mm(end.x), mm(end.y), mm(item.GetWidth()), mm(item.GetLength())))
    zone_nets = frozenset(
        str(z.GetNetname()) for z in board.Zones() if not z.GetIsRuleArea() and z.GetNetname()
    )
    return Board(tuple(footprints), tuple(tracks), tuple(vias), zone_nets)


def format_text(findings: list[Finding], metrics: dict[str, Any]) -> str:
    """Return a readable report, grouped by rule."""
    lines = []
    for rule in sorted({f.rule for f in findings}):
        group = [f for f in findings if f.rule == rule]
        lines.append(f"{rule} {RULES[rule]} ({len(group)})")
        for f in sorted(group, key=lambda f: (f.subjects, f.x, f.y)):
            lines.append(f"  {f.severity:7} {f.message} at ({f.x:.2f}, {f.y:.2f})")
    lines.append(
        f"Ratsnest: {metrics['ratsnest_edges']} lines, {metrics['ratsnest_length_mm']} mm, "
        f"{metrics['ratsnest_crossings']} crossings"
    )
    for sheet, entry in metrics["per_sheet"].items():
        lines.append(f"  {sheet}: {entry['edges']} lines, {entry['length_mm']} mm, {entry['crossings']} crossings")
    warnings = sum(f.severity == "warning" for f in findings)
    lines.append(f"{warnings} warnings, {len(findings) - warnings} info")
    return "\n".join(lines)


def main(argv: Sequence[str] | None = None, loader: Callable[[Path], Board] = load_board) -> int:
    """Run the linter from the command line and return the exit code."""
    parser = argparse.ArgumentParser(description="Lint a KiCad PCB for layout-quality findings.")
    parser.add_argument("board", type=Path, help="the .kicad_pcb file")
    parser.add_argument("--config", type=Path, help="TOML file with thresholds, disabled rules and ignores")
    parser.add_argument("--format", choices=("text", "json"), default="text")
    parser.add_argument("--baseline", type=Path, help="suppress findings recorded in this baseline")
    parser.add_argument("--write-baseline", type=Path, help="record current findings as accepted")
    args = parser.parse_args(argv)
    try:
        config = load_config(args.config)
        board = loader(args.board)
    except ModuleNotFoundError:
        print("pcbnew not found: run with KiCad's bundled Python, such as "
              '"C:/Program Files/KiCad/10.0/bin/python.exe"', file=sys.stderr)
        return 2
    except (OSError, ValueError, TypeError) as error:
        print(f"error: {error}", file=sys.stderr)
        return 2
    if not board.footprints:
        print(f"error: no footprints loaded from {args.board}", file=sys.stderr)
        return 2
    findings = lint(board, config)
    if args.baseline:
        accepted = set(json.loads(args.baseline.read_text(encoding="utf-8")))
        findings = [f for f in findings if f.fingerprint() not in accepted]
    if args.write_baseline:
        args.write_baseline.write_text(
            json.dumps(sorted(f.fingerprint() for f in findings), indent=1), encoding="utf-8")
    metrics = placement_metrics(board, config)
    if args.format == "json":
        print(json.dumps({"findings": [asdict(f) for f in findings], "metrics": metrics}, indent=1))
    else:
        print(format_text(findings, metrics))
    return 1 if any(f.severity == "warning" for f in findings) and not args.write_baseline else 0


if __name__ == "__main__":
    sys.exit(main())
