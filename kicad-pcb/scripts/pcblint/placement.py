"""Placement rules PL001-PL006 and ratsnest metrics."""

from __future__ import annotations

from collections.abc import Iterable, Iterator
from dataclasses import dataclass
import heapq
import re
from typing import Any

from .geometry import distance, rect_gap, segment_hits_rect, segments_cross
from .model import Board, Config, Finding, Footprint, Pad

NON_POLARIZED_PREFIXES = ("R", "C", "L", "FB")
POLARIZED_FOOTPRINT_HINTS = ("CP_", "Polarized", "LED", "D_")


def prefix(ref: str) -> str:
    """Return the letters of a reference designator, such as ``C`` for C12."""
    match = re.match(r"[A-Za-z]+", ref)
    return match.group(0).upper() if match else ""


def ground_cap_pad(fp: Footprint, config: Config) -> Pad | None:
    """Return the non-ground pad of a two-pad capacitor to ground, else None."""
    if prefix(fp.ref) != "C" or len(fp.pads) != 2 or not all(p.net for p in fp.pads):
        return None
    grounded = [config.is_ground(p.net) for p in fp.pads]
    return fp.pads[grounded.index(False)] if grounded.count(True) == 1 else None


def supply_nets(board: Board, config: Config) -> set[str]:
    """Return nets treated as supplies: by name, by zone, or by two or more ground capacitors.

    The capacitor count applies only to named nets. KiCad's automatic names,
    such as ``Net-(U1-+)``, mark filter nodes far more often than supplies.
    """
    cap_count: dict[str, int] = {}
    nets: set[str] = set()
    for fp in board.footprints:
        cap_pad = ground_cap_pad(fp, config)
        if cap_pad and not cap_pad.net.startswith("Net-("):
            cap_count[cap_pad.net] = cap_count.get(cap_pad.net, 0) + 1
        nets.update(p.net for p in fp.pads if p.net)
    return {
        net for net in nets
        if not config.is_ground(net) and (
            re.search(config.supply_nets, net.rsplit("/", 1)[-1], re.IGNORECASE)
            or net in board.zone_nets or cap_count.get(net, 0) >= 2
        )
    }


def enclosures(board: Board) -> set[str]:
    """Return parts whose outline contains another part on the same side, such as shield frames."""
    found = set()
    for outer in board.footprints:
        box = outer.bbox
        for inner in board.footprints:
            if inner.ref != outer.ref and inner.side == outer.side and box[0] <= inner.bbox[0] \
                    and box[1] <= inner.bbox[1] and inner.bbox[2] <= box[2] and inner.bbox[3] <= box[3]:
                found.add(outer.ref)
                break
    return found


def is_owner(fp: Footprint, config: Config) -> bool:
    """Return whether a part owns decoupling capacitors and crystals.

    That is an IC by its reference, or a clock oscillator: a part whose
    reference starts with Y and that has a power input pin, or without pin
    types a pad on a net named like a supply. Connectors and other parts
    with power pins stay out: on published boards they were USB sockets,
    card sockets and addressable LEDs, decoupled elsewhere or not at all.
    """
    if re.search(config.owner_refs, fp.ref):
        return True
    if prefix(fp.ref) != "Y":
        return False
    return any("power_in" in pad.pin_type.split("+") if pad.pin_type
               else bool(pad.net) and bool(re.search(config.supply_nets, pad.net.rsplit("/", 1)[-1], re.IGNORECASE))
               for pad in fp.pads)


def owner_pads(board: Board, config: Config, net: str, exclude: str) -> list[tuple[Footprint, Pad]]:
    """Return pads of owner parts on ``net``, excluding footprint ``exclude``.

    Every pin on the net counts, not only power inputs: a regulator's output
    capacitor sits at its feedback input, which is no supply pin.
    """
    return [
        (fp, pad)
        for fp in board.footprints
        if fp.ref != exclude and is_owner(fp, config)
        for pad in fp.pads
        if pad.net == net
    ]


@dataclass(frozen=True)
class Ownership:
    """A pin-owned part, its pad, the owning part and pin, and their pad gap."""

    part: Footprint
    pad: Pad
    owner: Footprint
    pin: Pad
    gap: float
    role: str
    limit: float


def ownerships(board: Board, config: Config) -> Iterator[Ownership]:
    """Yield decoupling capacitors and crystals with their nearest owner pin.

    A capacitor counts as decoupling when its non-ground net is a supply net.
    A crystal counts when no pad is on a supply; oscillators with a supply pin
    drive their output and are skipped.
    """
    supplies = supply_nets(board, config)
    for fp in board.footprints:
        cap_pad = ground_cap_pad(fp, config)
        if cap_pad and cap_pad.net in supplies:
            candidates, limit, role = [cap_pad], config.decoupling_max_mm, "decouples"
        elif prefix(fp.ref) == "Y" and not any(p.net in supplies for p in fp.pads):
            candidates = [p for p in fp.pads if p.net and not config.is_ground(p.net)]
            limit, role = config.crystal_max_mm, "clocks"
        else:
            continue
        options = [
            (rect_gap(own.bbox, pin.bbox), own, owner, pin)
            for own in candidates
            for owner, pin in owner_pads(board, config, own.net, fp.ref)
        ]
        if options:
            gap, own, owner, pin = min(options, key=lambda o: o[0])
            yield Ownership(fp, own, owner, pin, gap, role, limit)


def _blockers(board: Board, config: Config, seg: tuple[float, float, float, float],
              skip: set[str], net: str, side: str) -> list[str]:
    """Return parts between two points on one side.

    Same-net parts, ground capacitors and enclosures such as shield frames do
    not block. Parts on the other side block only with through-hole pads.
    """
    return [
        fp.ref for fp in board.footprints
        if fp.ref not in skip and not any(pad.net == net for pad in fp.pads)
        and (fp.side == side or any(pad.through_hole for pad in fp.pads))
        and not ground_cap_pad(fp, config) and segment_hits_rect(seg, fp.bbox)
    ]


def _rows(owned: list[Ownership], config: Config) -> list[list[Ownership]]:
    """Group decoupling capacitors on one rail that stand in a row from the capacitor nearest its pin.

    A capacitor joins a row when it serves the same pin with its pad
    within reach of a row member's pad, or when its body stands within
    ``partner_gap_mm`` of a row member's, as a bulk capacitor behind the one
    at the pin does. Only the first capacitor of a row can sit at the pin;
    the row is judged by it. Crystals stay separate. A supply pin left
    without a capacitor of its own is still found from the pin's side.
    """
    rows: list[list[Ownership]] = []
    for o in sorted(owned, key=lambda o: o.gap):
        row = next((
            r for r in rows
            if o.role == "decouples" and r[0].role == "decouples" and r[0].pad.net == o.pad.net
            and any(
                ((m.owner.ref, m.pin.number) == (o.owner.ref, o.pin.number)
                 and rect_gap(o.pad.bbox, m.pad.bbox) <= config.decoupling_max_mm)
                or rect_gap(o.part.bbox, m.part.bbox) <= config.partner_gap_mm
                for m in r)
        ), None)
        if row is None:
            rows.append([o])
        else:
            row.append(o)
    return rows


def is_supply_pin(pad: Pad, supplies: set[str], config: Config) -> bool:
    """Return whether an IC pad takes supply current that a decoupling capacitor should serve.

    With a pin type, only power inputs count, so an enable input tied to a
    supply does not. Without one, a pad on a supply net counts.
    """
    if not pad.net or config.is_ground(pad.net):
        return False
    if pad.pin_type:
        return "power_in" in pad.pin_type.split("+")
    return pad.net in supplies


def _uncovered_pins(board: Board, config: Config, named: set[tuple[str, str]]) -> list[Finding]:
    """Return one finding per IC and supply net whose supply pins have no decoupling capacitor within reach.

    Pins already named by a finding about their nearest capacitor are left
    out, and so are nets without any capacitor to ground.
    """
    supplies = supply_nets(board, config)
    caps: dict[str, list[tuple[Footprint, Pad]]] = {}
    for fp in board.footprints:
        cap_pad = ground_cap_pad(fp, config)
        if cap_pad:
            caps.setdefault(cap_pad.net, []).append((fp, cap_pad))
    findings = []
    for owner in board.footprints:
        if not is_owner(owner, config):
            continue
        uncovered: dict[str, list[tuple[Pad, float, Footprint]]] = {}
        for pin in owner.pads:
            if (owner.ref, pin.number) in named or not is_supply_pin(pin, supplies, config) or pin.net not in caps:
                continue
            gap, cap = min(((rect_gap(pin.bbox, cap_pad.bbox), fp) for fp, cap_pad in caps[pin.net]),
                           key=lambda c: c[0])
            if gap > config.decoupling_max_mm:
                uncovered.setdefault(pin.net, []).append((pin, gap, cap))
        for net, pins in uncovered.items():
            first, gap, cap = min(pins, key=lambda p: p[1])
            numbers = ", ".join(p.number for p, _, _ in pins)
            nearest = (f"the nearest, {cap.ref}, is {gap:.2f} mm from pin {first.number}" if gap <= config.unowned_mm
                       else f"the nearest capacitor on {net}, {cap.ref}, is {gap:.1f} mm away, so "
                            f"{'they have' if len(pins) > 1 else 'the pin has'} none of {'their' if len(pins) > 1 else 'its'} own")
            findings.append(Finding(
                "PL001", "warning", (owner.ref, net),
                f"{owner.ref} pin{'s' if len(pins) > 1 else ''} {numbers} ({net}) "
                f"{'have' if len(pins) > 1 else 'has'} no decoupling capacitor within "
                f"{config.decoupling_max_mm:.1f} mm; {nearest}",
                first.x, first.y, tuple(f"{owner.ref}.{p.number}" for p, _, _ in pins),
            ))
    return findings


def check_pin_ownership(board: Board, config: Config) -> list[Finding]:
    """PL001: decoupling capacitors and crystals sit next to the pins they serve, and every IC supply pin has one.

    Capacitors farther than ``unowned_mm`` from every IC pin are not judged
    from the capacitor's side; the pin's side catches a pin they should serve.
    """
    findings = []
    shells = enclosures(board)
    near = [o for o in ownerships(board, config) if o.gap <= config.unowned_mm]
    named: set[tuple[str, str]] = set()
    for row in _rows(near, config):
        o = row[0]
        between = _blockers(board, config, (o.pad.x, o.pad.y, o.pin.x, o.pin.y),
                            {o.part.ref, o.owner.ref} | shells, o.pad.net, o.part.side)
        if o.gap > o.limit or between:
            named.add((o.owner.ref, o.pin.number))
            detail = f"; {', '.join(between)} in between" if between else ""
            behind = f", with {', '.join(m.part.ref for m in row[1:])} in a row behind it" if len(row) > 1 else ""
            findings.append(Finding(
                "PL001", "warning", (*(m.part.ref for m in row), o.owner.ref),
                f"{o.part.ref} {o.role} {o.owner.ref} pin {o.pin.number} ({o.pad.net}) with a "
                f"{o.gap:.2f} mm pad gap, limit {o.limit:.1f} mm{detail}{behind}",
                o.part.x, o.part.y, (f"{o.owner.ref}.{o.pin.number}",),
            ))
    return findings + _uncovered_pins(board, config, named)


def check_pin_data(board: Board, config: Config) -> list[Finding]:
    """LN003: most IC pads carry pin types, so PL001 can tell supply inputs from other pins on a supply net."""
    pads = [(fp, pad) for fp in board.footprints if re.search(config.owner_refs, fp.ref) for pad in fp.pads if pad.net]
    missing = [(fp, pad) for fp, pad in pads if not pad.pin_type]
    if not pads or len(missing) * 2 <= len(pads):
        return []
    fp, _ = missing[0]
    return [Finding(
        "LN003", "info", ("board",),
        f"{len(missing)} of {len(pads)} connected IC pads have no pin type, so PL001 counts every IC pad on a supply "
        "net as a supply pin; update the PCB from the schematic to bring the pin types in",
        fp.x, fp.y,
    )]


def check_decoupling_side(board: Board, config: Config) -> list[Finding]:
    """PL006: a decoupling capacitor sits on the same side as its IC."""
    return [
        Finding(
            "PL006", "warning", (o.part.ref, o.owner.ref),
            f"{o.part.ref} decouples {o.owner.ref} from the other side of the board",
            o.part.x, o.part.y,
        )
        for o in ownerships(board, config)
        if o.role == "decouples" and o.gap <= config.unowned_mm and o.part.side != o.owner.side
    ]


def _orientation_key(fp: Footprint) -> int:
    """Return rotation as an axis for non-polarized two-pad parts, else in full."""
    rotation = round(fp.rotation) % 360
    polarized = any(hint in fp.footprint for hint in POLARIZED_FOOTPRINT_HINTS)
    if len(fp.pads) == 2 and prefix(fp.ref) in NON_POLARIZED_PREFIXES and not polarized:
        return rotation % 180
    return rotation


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
    return [
        Finding(
            "PL003", "warning", tuple(sorted((a.ref, b.ref))),
            f"{a.ref} at {a.rotation:.0f}° and {b.ref} at {b.rotation:.0f}° ({a.footprint}) "
            f"are neighbours with different rotations",
            (a.x + b.x) / 2, (a.y + b.y) / 2,
        )
        for a, b in _same_type_pairs(board, config.neighbour_mm)
        if _orientation_key(a) != _orientation_key(b)
    ]


def signal_nets(board: Board, config: Config) -> dict[str, list[tuple[Footprint, Pad]]]:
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
    nets = signal_nets(board, config)
    findings = []
    for fp in board.footprints:
        if not 2 <= len(fp.pads) <= 4 or prefix(fp.ref) not in config.stranded_prefixes:
            continue
        nearest = [
            min(distance(pad.x, pad.y, o[1].x, o[1].y) for o in others)
            for pad in fp.pads
            if (others := [o for o in nets.get(pad.net, []) if o[0].ref != fp.ref])
        ]
        if nearest and min(nearest) > config.stranded_mm:
            findings.append(Finding(
                "PL004", "warning", (fp.ref,),
                f"{fp.ref} is {min(nearest):.1f} mm from its nearest connection, "
                f"limit {config.stranded_mm:.1f} mm",
                fp.x, fp.y,
            ))
    return findings


def check_esd_order(board: Board, config: Config) -> list[Finding]:
    """PL005: on a connector net, the protection part is the part nearest the connector."""
    def is_esd(fp: Footprint) -> bool:
        return re.search(config.esd_parts, f"{fp.value} {fp.footprint}", re.IGNORECASE) is not None

    def is_connector(fp: Footprint) -> bool:
        return re.search(config.connector_refs, fp.ref) is not None

    findings = []
    for esd in (fp for fp in board.footprints if is_esd(fp)):
        for pad in esd.pads:
            if not pad.net or config.is_ground(pad.net):
                continue
            members = [(fp, p) for fp in board.footprints for p in fp.pads if p.net == pad.net]
            connectors = [(fp, p) for fp, p in members if is_connector(fp)]
            if not connectors:
                continue
            conn, cpad = min(connectors, key=lambda c: distance(c[1].x, c[1].y, pad.x, pad.y))
            reach = distance(cpad.x, cpad.y, pad.x, pad.y)
            closer = sorted({
                fp.ref for fp, p in members
                if fp.ref != esd.ref and not is_connector(fp) and not is_esd(fp)
                and distance(cpad.x, cpad.y, p.x, p.y) < reach
            })
            if closer:
                findings.append(Finding(
                    "PL005", "warning", (esd.ref, pad.net),
                    f"{esd.ref} protects {pad.net}, but {', '.join(closer)} {'sits' if len(closer) == 1 else 'sit'} nearer to "
                    f"{conn.ref} pin {cpad.number} than its {reach:.1f} mm",
                    pad.x, pad.y,
                ))
    return findings


def ratsnest(board: Board, config: Config) -> list[tuple[str, Footprint, Pad, Footprint, Pad]]:
    """Return minimum-spanning-tree ratsnest edges of the signal nets."""
    edges = []
    for net, members in sorted(signal_nets(board, config).items()):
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
                    heapq.heappush(heap, (distance(members[j][1].x, members[j][1].y, m[1].x, m[1].y), j, k))
    return edges


def placement_metrics(board: Board, config: Config) -> dict[str, Any]:
    """Return ratsnest length and crossing counts, overall, per sheet and per block, and the unrouted count.

    A line counts for a sheet or block when both of its parts are in it,
    and for ``(between sheets)`` or ``(between blocks)`` otherwise. A
    crossing counts for the group of the first of its two lines. Blocks
    are KiCad groups; ``per_block`` is empty on a board without them.
    """
    edges = ratsnest(board, config)
    segs = [(e[2].x, e[2].y, e[4].x, e[4].y) for e in edges]
    crossed = [(i, j) for i, a in enumerate(segs) for j in range(i + 1, len(segs))
               if edges[i][0] != edges[j][0] and segments_cross(a, segs[j])]

    def grouped(label: list[str]) -> dict[str, dict[str, float]]:
        groups: dict[str, dict[str, float]] = {}
        for name, seg in zip(label, segs):
            entry = groups.setdefault(name, {"edges": 0, "length_mm": 0.0, "crossings": 0})
            entry["edges"] += 1
            entry["length_mm"] += distance(*seg)
        for i, _ in crossed:
            groups[label[i]]["crossings"] += 1
        for entry in groups.values():
            entry["length_mm"] = round(entry["length_mm"], 1)
        return dict(sorted(groups.items()))

    sheets = [(e[1].sheet or "(no sheet)") if e[1].sheet == e[3].sheet else "(between sheets)" for e in edges]
    blocks = [(e[1].block or "(no block)") if e[1].block == e[3].block else "(between blocks)" for e in edges]
    return {
        "ratsnest_edges": len(edges),
        "ratsnest_length_mm": round(sum(distance(*s) for s in segs), 1),
        "ratsnest_crossings": len(crossed),
        "unrouted_connections": board.unrouted,
        "per_sheet": grouped(sheets),
        "per_block": grouped(blocks) if any(fp.block for fp in board.footprints) else {},
    }
