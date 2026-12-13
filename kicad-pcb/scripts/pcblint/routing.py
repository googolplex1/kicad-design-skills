"""Routing rules RT001-RT009 and PW001."""

from __future__ import annotations

from collections.abc import Iterator
from dataclasses import dataclass, field
import math

from .geometry import distance, outline_distance, point_in_rect, point_rect_gap, samples
from .model import Board, Config, CopperQuery, Finding, Pad, Point, Rect, Track
from .placement import ground_cap_pad, ownerships, supply_nets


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
    pads_by_net: dict[str, list[tuple[frozenset[str], Rect]]] = {}
    for fp in board.footprints:
        for p in fp.pads:
            pads_by_net.setdefault(p.net, []).append((p.layers, p.bbox))
    vias_by_net: dict[str, list[tuple[float, float, float]]] = {}
    for v in board.vias:
        vias_by_net.setdefault(v.net, []).append((v.x, v.y, v.diameter / 2))
    for (net, layer, (x, y)), joint in joints.items():
        if any(layer in layers and point_in_rect(x, y, box) for layers, box in pads_by_net.get(net, [])):
            joint.reason = "pad"
        elif any(distance(vx, vy, x, y) <= r for vx, vy, r in vias_by_net.get(net, [])):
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


def _walk(board: Board, joints: dict[JointKey, _Joint], key: JointKey, index: int) -> tuple[float, str, Point]:
    """Follow a run from a joint along one width; return its length, why it ends and where."""
    net, layer, at = key
    width = board.tracks[index].width
    length = 0.0
    for _ in range(len(board.tracks)):
        track = board.tracks[index]
        length += track.length
        at = _other_end(track, at)
        joint = joints[(net, layer, at)]
        if joint.reason:
            return length, joint.reason, at
        index = next(i for i in joint.tracks if i != index)
        if abs(board.tracks[index].width - width) > 1e-4:
            return length, "width change", at
    return length, "loop", at


COURTYARD_STEP_MM = 0.5  # how near a courtyard's edge a width change counts as on it
WIDE_ENTRY_MM = 1.0  # longest wider section into a pad or via that counts as an entry, not part of the run


def _at_courtyard_edge(board: Board, net: str, layer: str, step: Point, end: Point) -> bool:
    """Return whether a width change sits on the courtyard edge of the part whose pad the narrow side reaches.

    That is an escape from a fine-pitch package: narrow between its pins,
    full width from its courtyard on, as the starter rule for power widths
    asks. The courtyard box is KiCad's, a little outside the drawn line.
    """
    for fp in board.footprints:
        if not any(p.net == net and layer in p.layers and point_in_rect(end[0], end[1], p.bbox) for p in fp.pads):
            continue
        x0, y0, x1, y1 = fp.bbox
        x, y = step
        outside = math.hypot(max(x0 - x, 0.0, x - x1), max(y0 - y, 0.0, y - y1))
        inside = min(x - x0, x1 - x, y - y0, y1 - y)
        if outside <= COURTYARD_STEP_MM if outside > 0 else inside <= COURTYARD_STEP_MM:
            return True
    return False


def check_routing_geometry(board: Board, config: Config) -> list[Finding]:
    """RT001, RT003 and RT006: width changes, jogs, sharp and right-angle corners.

    A narrower section that runs at most ``escape_mm`` into a pad, via or
    branch is an escape or a tap and passes, and so does one of any length
    that widens within 0.5 mm of the courtyard edge of the part whose pad it
    reaches: the escape from a fine-pitch package. A wider section of at
    most 1 mm into a pad or via, shorter than the narrow side, passes too,
    such as an entry widened to match a small part's other pad. Right angles on supply and ground
    nets pass, as they carry no fast edges. Short pieces that turn a corner in two 45° steps are
    chamfers and pass; short pieces between parallel tracks are jogs. A jog narrower than half
    the track cannot be seen and passes, and so do its right angles and collinear pieces: in
    the labelled corpus sample none of these was worth a look.
    """
    findings = []
    joints = _joints(board)
    power = supply_nets(board, config)
    for key, joint in sorted(joints.items()):
        if joint.reason:
            continue
        net, layer, (x, y) = key
        ia, ib = joint.tracks
        a, b = board.tracks[ia], board.tracks[ib]
        subjects = (net, layer)
        if abs(a.width - b.width) > 1e-4:
            narrow, wide = (ia, ib) if a.width < b.width else (ib, ia)
            run, end, where = _walk(board, joints, key, narrow)
            stub, stub_end, _ = _walk(board, joints, key, wide)
            escape = end in ("pad", "via", "branch") and run <= config.escape_mm
            widened = stub_end in ("pad", "via") and stub <= min(WIDE_ENTRY_MM, run)  # an entry widened to match pads
            if not (escape or widened or (end == "pad" and _at_courtyard_edge(board, net, layer, (x, y), where))):
                findings.append(Finding(
                    "RT001", "warning", subjects,
                    f"{net} on {layer} changes width {a.width:.3f} → {b.width:.3f} mm; "
                    f"the narrow side runs {run:.2f} mm to a {end}",
                    x, y,
                ))
        ua, ub = _direction(a, x, y), _direction(b, x, y)
        cosine = ua[0] * ub[0] + ua[1] * ub[1]
        if cosine > 1e-6:
            angle = math.degrees(math.acos(max(-1.0, min(1.0, cosine))))
            findings.append(Finding("RT003", "warning", subjects, f"{net} on {layer} turns at an acute {angle:.0f}° corner", x, y))
        elif (abs(cosine) < 0.0175 and net not in power and not config.is_ground(net)
              and min(a.length, b.length) >= a.width / 2):
            findings.append(Finding("RT006", "info", subjects, f"{net} on {layer} turns at a right angle", x, y))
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
        if shape and not (shape == "jog" and t.length < t.width / 2):
            findings.append(Finding(
                "RT003", "warning", (t.net, t.layer),
                f"{t.net} on {t.layer} has a {t.length:.3f} mm {shape} between two bends",
                (t.x1 + t.x2) / 2, (t.y1 + t.y2) / 2,
            ))
    return findings


ANGLE_TOLERANCE = 1.0  # degrees off the 45-degree grid that still count as on it


def _off_grid(angle: float) -> float:
    """Return how many degrees an angle lies from the nearest multiple of 45 degrees."""
    rest = angle % 45.0
    return min(rest, 45.0 - rest)


def check_off_angle(board: Board, config: Config) -> list[Finding]:
    """RT009: straight track pieces run at 0, 45 or 90 degrees.

    Arcs, pieces shorter than ``off_angle_mm`` and pieces that stay inside
    one pad pass. So does a piece in line with a part that is itself turned
    off the grid, at one of whose pads it ends.
    """
    findings = []
    for t in board.tracks:
        chord = distance(t.x1, t.y1, t.x2, t.y2)
        if chord < config.off_angle_mm or t.length - chord > 1e-3:  # short, or an arc
            continue
        angle = math.degrees(math.atan2(t.y1 - t.y2, t.x2 - t.x1)) % 180.0  # counter-clockwise on screen
        if _off_grid(angle) <= ANGLE_TOLERANCE:
            continue
        reached = [(fp, p) for fp in board.footprints for p in fp.pads if p.net == t.net and t.layer in p.layers
                   and (point_in_rect(t.x1, t.y1, p.bbox) or point_in_rect(t.x2, t.y2, p.bbox))]
        if any(point_in_rect(t.x1, t.y1, p.bbox) and point_in_rect(t.x2, t.y2, p.bbox) for _, p in reached):
            continue
        if any(_off_grid(angle - fp.rotation) <= ANGLE_TOLERANCE for fp, _ in reached):
            continue
        findings.append(Finding(
            "RT009", "warning", (t.net, t.layer),
            f"{t.net} on {t.layer} runs {chord:.2f} mm at {angle:.0f}°, off the 0, 45 and 90 degree directions",
            (t.x1 + t.x2) / 2, (t.y1 + t.y2) / 2,
        ))
    return findings


def check_detours(board: Board, config: Config) -> list[Finding]:
    """RT002: a routed two-pad connection is not much longer than the direct line."""
    pads_by_net: dict[str, list[tuple[float, float]]] = {}
    for fp in board.footprints:
        for pad in fp.pads:
            if pad.net:
                pads_by_net.setdefault(pad.net, []).append((pad.x, pad.y))
    length_by_net: dict[str, float] = {}
    for t in board.tracks:
        length_by_net[t.net] = length_by_net.get(t.net, 0.0) + t.length
    findings = []
    for net, routed in sorted(length_by_net.items()):
        pads = pads_by_net.get(net, [])
        if len(pads) != 2 or net in board.zone_nets:
            continue
        (ax, ay), (bx, by) = pads
        direct = distance(ax, ay, bx, by)
        if direct > 0 and routed / direct > config.detour_ratio and routed - direct > config.detour_min_excess_mm:
            findings.append(Finding(
                "RT002", "warning", (net,),
                f"{net} is routed {routed:.1f} mm for a {direct:.1f} mm direct distance ({routed / direct:.1f}×)",
                (ax + bx) / 2, (ay + by) / 2,
            ))
    return findings


@dataclass
class _Launches:
    """Own vias (x, y, reach) and pad outlines of one net, near which samples are skipped."""

    vias: list[tuple[float, float, float]] = field(default_factory=list)
    pads: list[Rect] = field(default_factory=list)

    def near(self, x: float, y: float, margin: float) -> bool:
        """Return whether a point lies within a launch area."""
        return any(distance(vx, vy, x, y) <= r for vx, vy, r in self.vias) or any(
            point_rect_gap(x, y, box) <= margin for box in self.pads)


def _launches(board: Board, config: Config) -> dict[str, _Launches]:
    """Return the launch areas of every net."""
    launches: dict[str, _Launches] = {}
    for v in board.vias:
        launches.setdefault(v.net, _Launches()).vias.append((v.x, v.y, v.diameter / 2 + config.launch_mm))
    for fp in board.footprints:
        for p in fp.pads:
            launches.setdefault(p.net, _Launches()).pads.append(p.bbox)
    return launches


def _fast_samples(board: Board, config: Config) -> Iterator[tuple[Track, list[Point | None]]]:
    """Yield fast-net tracks with their sample points; points near own launches are None."""
    launches = _launches(board, config)
    for t in board.tracks:
        if not config.is_fast(t.net, board):
            continue
        own = launches.get(t.net, _Launches())
        yield t, [None if own.near(x, y, config.launch_mm) else (x, y) for x, y in samples(t, config.sample_mm)]


def _reference_layers(board: Board, layer: str) -> list[str]:
    """Return the copper layers next to ``layer`` in the stack."""
    if layer not in board.copper_layers:
        return []
    i = board.copper_layers.index(layer)
    return [board.copper_layers[j] for j in (i - 1, i + 1) if 0 <= j < len(board.copper_layers)]


DETOUR_SEARCH_MM = 10.0


def _detour(query: CopperQuery, layers: list[str], x: float, y: float, ux: float, uy: float, step: float) -> float:
    """Return the distance from a point in a gap to the nearer end of the gap, across the track.

    Walks both ways along the unit vector (ux, uy) until reference copper
    appears; stops at ``DETOUR_SEARCH_MM``.
    """
    ends = []
    for sign in (1.0, -1.0):
        d = step
        while d < DETOUR_SEARCH_MM and not any(query(layer, x + sign * ux * d, y + sign * uy * d) for layer in layers):
            d += step
        ends.append(min(d, DETOUR_SEARCH_MM))
    return min(ends)


@dataclass
class _ReferenceIssues:
    """Gaps and reference nets seen along the tracks of one net on one layer."""

    gaps: list[tuple[float, float, Point]] = field(default_factory=list)  # detour, length, where
    nets: list[str] = field(default_factory=list)
    where: Point = (0.0, 0.0)


def check_reference(board: Board, config: Config) -> list[Finding]:
    """RT004: fast signals run over continuous reference copper without crossing a split.

    A gap counts when the track runs over it for ``reference_gap_mm`` or more,
    or when the return current must detour ``reference_detour_mm`` or more to
    get around it. A short crossing of a short void, such as one via
    clearance, passes. Findings are combined per net and layer.
    """
    if board.copper_at is None:
        return []
    query = board.copper_at
    issues: dict[tuple[str, str], _ReferenceIssues] = {}
    for t, points in _fast_samples(board, config):
        refs = _reference_layers(board, t.layer)
        if not refs:
            continue
        step = t.length / max(1, len(points) - 1)
        norm = t.length or 1.0
        ux, uy = -(t.y2 - t.y1) / norm, (t.x2 - t.x1) / norm
        entry = issues.setdefault((t.net, t.layer), _ReferenceIssues())
        run: list[Point] = []
        for point in [*points, None]:
            net = next((n for layer in refs if (n := query(layer, *point))), None) if point else None
            if point is not None and net is None:
                run.append(point)
                continue
            if run:
                mid = run[len(run) // 2]
                length = len(run) * step
                detour = _detour(query, refs, mid[0], mid[1], ux, uy, config.sample_mm)
                if length >= config.reference_gap_mm or detour >= config.reference_detour_mm:
                    entry.gaps.append((detour, length, mid))
                run = []
            if net is not None and net not in entry.nets:
                entry.nets.append(net)
                entry.where = point or entry.where
    findings = []
    for (net, layer), entry in sorted(issues.items()):
        planes = " / ".join(_reference_layers(board, layer))
        if entry.gaps:
            detour, length, where = max(entry.gaps)
            more = f"; {len(entry.gaps) - 1} more gaps" if len(entry.gaps) > 1 else ""
            around = f"≥{DETOUR_SEARCH_MM:.0f}" if detour >= DETOUR_SEARCH_MM else f"{detour:.1f}"
            findings.append(Finding(
                "RT004", "warning", (net, layer),
                f"{net} on {layer} crosses a {length:.1f} mm gap in its reference on {planes}; "
                f"the return detours {around} mm around it{more}",
                *where,
            ))
        elif len(entry.nets) > 1:
            findings.append(Finding(
                "RT004", "warning", (net, layer),
                f"{net} on {layer} changes reference between {', '.join(entry.nets)} on {planes}",
                *entry.where,
            ))
    return findings


def _ring_nets(board: Board, layer: str, x: float, y: float, radius: float) -> set[str]:
    """Return the zone nets found on a ring around a point, outside a via's antipad."""
    if board.copper_at is None:
        return set()
    angles = (i * math.pi / 4 for i in range(8))
    return {n for a in angles if (n := board.copper_at(layer, x + radius * math.cos(a), y + radius * math.sin(a)))}


def check_stitching(board: Board, config: Config) -> list[Finding]:
    """RT005: a fast signal that changes its reference layer has a return path nearby.

    A layer change passes when the signal layers share a reference layer, when
    a ground via or ground through-hole pin sits within ``stitch_mm``, or, where
    a reference is a power plane, when a capacitor to ground sits within reach.
    """
    grounds = [(v.x, v.y) for v in board.vias if config.is_ground(v.net)]
    grounds += [(p.x, p.y) for fp in board.footprints for p in fp.pads if p.through_hole and config.is_ground(p.net)]
    caps = [(fp.x, fp.y) for fp in board.footprints if ground_cap_pad(fp, config)]
    tracks_by_net: dict[str, list[Track]] = {}
    for t in board.tracks:
        tracks_by_net.setdefault(t.net, []).append(t)
    findings = []
    for v in board.vias:
        if not config.is_fast(v.net, board):
            continue
        r = v.diameter / 2
        layers = sorted({
            t.layer for t in tracks_by_net.get(v.net, [])
            if distance(t.x1, t.y1, v.x, v.y) <= r or distance(t.x2, t.y2, v.x, v.y) <= r
        }, key=lambda layer: board.copper_layers.index(layer) if layer in board.copper_layers else 0)
        if len(layers) < 2:
            continue
        refs = [set(_reference_layers(board, layer)) for layer in layers]
        if set.intersection(*refs):
            continue
        nearest = min((distance(v.x, v.y, gx, gy) for gx, gy in grounds), default=math.inf)
        if nearest <= config.stitch_mm:
            continue
        ref_nets = {n for layer in set.union(*refs) for n in _ring_nets(board, layer, v.x, v.y, r + config.launch_mm)}
        powered = any(not config.is_ground(n) for n in ref_nets)
        if powered and any(distance(v.x, v.y, cx, cy) <= config.stitch_mm for cx, cy in caps):
            continue
        remedy = "a ground via or a capacitor to ground" if powered else "a ground via"
        findings.append(Finding(
            "RT005", "warning", (v.net,),
            f"{v.net} changes layers ({', '.join(layers)}) with {remedy} needed within "
            f"{config.stitch_mm:.1f} mm; the nearest ground via is {nearest:.1f} mm away",
            v.x, v.y,
        ))
    return findings


def check_edge_distance(board: Board, config: Config) -> list[Finding]:
    """RT007: fast signals stay away from the board edge."""
    if not board.outline:
        return []
    closest: dict[tuple[str, str], tuple[float, Point]] = {}
    for t, points in _fast_samples(board, config):
        measured = [(outline_distance(p[0], p[1], board.outline), p) for p in points if p is not None]
        key = (t.net, t.layer)
        if measured and (key not in closest or min(measured) < closest[key]):
            closest[key] = min(measured)
    return [
        Finding(
            "RT007", "warning", (net, layer),
            f"{net} on {layer} runs {gap:.1f} mm from the board edge, limit {config.edge_fast_mm:.1f} mm", x, y,
        )
        for (net, layer), (gap, (x, y)) in sorted(closest.items())
        if gap < config.edge_fast_mm
    ]


def has_copper(board: Board, pad: Pad) -> bool:
    """Return whether any copper of the pad's own net attaches to the pad: a pour, a track end or a via.

    Rules about how a pad is connected skip pads without copper, which are
    still unrouted.
    """
    if pad.pour:
        return True
    if any(t.net == pad.net and t.layer in pad.layers
           and (point_in_rect(t.x1, t.y1, pad.bbox) or point_in_rect(t.x2, t.y2, pad.bbox)) for t in board.tracks):
        return True
    return any(v.net == pad.net and point_in_rect(v.x, v.y, pad.bbox) for v in board.vias)


def _reached_points(board: Board, net: str, start: Rect, layers: frozenset[str]) -> set[Point]:
    """Return the track ends connected through tracks of ``net`` to a pad outline."""
    tracks = [t for t in board.tracks if t.net == net]
    by_point: dict[tuple[str, Point], list[int]] = {}
    for i, t in enumerate(tracks):
        for x, y in ((t.x1, t.y1), (t.x2, t.y2)):
            by_point.setdefault((t.layer, _key(x, y)), []).append(i)
    todo = [i for i, t in enumerate(tracks) if t.layer in layers and (
        point_in_rect(t.x1, t.y1, start) or point_in_rect(t.x2, t.y2, start))]
    seen = set(todo)
    reached: set[Point] = set()
    while todo:
        t = tracks[todo.pop()]
        for x, y in ((t.x1, t.y1), (t.x2, t.y2)):
            reached.add((x, y))
            for j in by_point[(t.layer, _key(x, y))]:
                if j not in seen:
                    seen.add(j)
                    todo.append(j)
    return reached


def check_decoupling_vias(board: Board, config: Config) -> list[Finding]:
    """RT008: a decoupling capacitor's ground pad reaches ground at the pad.

    The pad passes when a ground via sits within ``decoupling_via_mm``, when it
    joins a ground pour, or when a ground track leads straight to the IC's
    ground pin. A pad without copper is still unrouted and is skipped.
    """
    ground_vias = [v for v in board.vias if config.is_ground(v.net)]
    findings = []
    for o in ownerships(board, config):
        if o.role != "decouples" or o.gap > config.unowned_mm:
            continue
        ground = next(p for p in o.part.pads if p is not o.pad)
        if not has_copper(board, ground) or ground.pour or any(
            point_rect_gap(v.x, v.y, ground.bbox) - v.diameter / 2 <= config.decoupling_via_mm for v in ground_vias
        ):
            continue
        owner_grounds = [p.bbox for p in o.owner.pads if p.net == ground.net]
        reached = _reached_points(board, ground.net, ground.bbox, ground.layers)
        if any(point_in_rect(x, y, box) for x, y in reached for box in owner_grounds):
            continue
        findings.append(Finding(
            "RT008", "warning", (o.part.ref,),
            f"{o.part.ref} ground pad has no ground via within {config.decoupling_via_mm:.1f} mm, "
            f"no ground pour and no direct track to {o.owner.ref} ground",
            ground.x, ground.y,
        ))
    return findings


def check_power_vias(board: Board, config: Config) -> list[Finding]:
    """PW001: a wide supply track changes layer through more than one via."""
    supplies = supply_nets(board, config)
    vias_by_net: dict[str, list[tuple[float, float, float]]] = {}
    for v in board.vias:
        vias_by_net.setdefault(v.net, []).append((v.x, v.y, v.diameter / 2))
    reported: set[tuple[str, Point]] = set()
    findings = []
    for t in board.tracks:
        if t.net not in supplies or t.width < config.power_track_mm:
            continue
        for x, y in ((t.x1, t.y1), (t.x2, t.y2)):
            for vx, vy, r in vias_by_net.get(t.net, []):
                if distance(vx, vy, x, y) > r or (t.net, _key(vx, vy)) in reported:
                    continue
                group = sum(distance(vx, vy, ox, oy) <= config.via_group_mm for ox, oy, _ in vias_by_net[t.net])
                if group == 1:
                    reported.add((t.net, _key(vx, vy)))
                    findings.append(Finding(
                        "PW001", "warning", (t.net,),
                        f"{t.net} {t.width:.2f} mm track changes layer through a single via",
                        vx, vy,
                    ))
    return findings
