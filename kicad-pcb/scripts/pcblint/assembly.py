"""Marking, test access, mounting, solderability, outline and model rules: MK001-MK002, TP001-TP002, MH001,
MF001-MF003."""

from __future__ import annotations

import math
import re

from .geometry import distance, point_in_rect, rect_gap
from .model import Board, Config, Finding, Footprint, Pad, Rect, Text
from .placement import enclosures
from .routing import has_copper


def _has_pads(fp: Footprint) -> bool:
    """Return whether a footprint is a part rather than a logo or drawing."""
    return bool(fp.pads)


def _marked(fp: Footprint, config: Config, shells: set[str]) -> bool:
    """Return whether a footprint is an assembled part that needs a designator.

    Mounting holes, net ties and enclosures such as shield cans need none,
    even when they are in the bill of materials.
    """
    name = f"{fp.ref} {fp.footprint}"
    return (fp.in_bom and _has_pads(fp) and fp.ref_text is not None and fp.ref not in shells
            and not re.search(config.mounting_holes, name) and not re.search(config.net_ties, name))


def check_hidden_designators(board: Board, config: Config) -> list[Finding]:
    """MK001: reference designators are shown, unless the project agreed otherwise."""
    shells = enclosures(board)
    return [
        Finding("MK001", "warning", (fp.ref,), f"{fp.ref} designator is hidden", fp.x, fp.y)
        for fp in board.footprints
        if _marked(fp, config, shells) and fp.ref_text is not None and not fp.ref_text.visible
    ]


def _overlaps(a: Rect, b: Rect) -> bool:
    """Return whether two rectangles share area."""
    return a[0] < b[2] and b[0] < a[2] and a[1] < b[3] and b[1] < a[3]


def _room_beside(fp: Footprint, text: Text, obstacles: list[Rect], limits: Rect | None) -> bool:
    """Return whether the designator would fit beside its part without covering another part or text.

    Tries the text upright and turned by 90 degrees, centred on each side of
    the courtyard and aligned with either end of it.
    """
    width, height = text.bbox[2] - text.bbox[0], text.bbox[3] - text.bbox[1]
    x0, y0, x1, y1 = fp.bbox
    cx, cy = (x0 + x1) / 2, (y0 + y1) / 2
    gap = 0.1
    for w, h in ((width, height), (height, width)):
        corners = [(x, y) for x in (cx - w / 2, x0, x1 - w) for y in (y0 - gap - h, y1 + gap)]
        corners += [(x, y) for x in (x0 - gap - w, x1 + gap) for y in (cy - h / 2, y0, y1 - h)]
        for x, y in corners:
            spot = (x, y, x + w, y + h)
            inside = limits is None or (
                limits[0] <= x and limits[1] <= y and x + w <= limits[2] and y + h <= limits[3])
            if inside and not any(_overlaps(spot, o) for o in obstacles):
                return True
    return False


def check_designator_placement(board: Board, config: Config) -> list[Finding]:
    """MK002: a shown designator sits beside its part, on its side, nearer to it than to others.

    A designator placed away from its part, or nearer another part, is
    accepted where the parts around it leave no room beside it, as in a dense
    group of small passives. The pads of an enclosure, such as a shield can's
    wall, take up room too.
    """
    findings = []
    shells = enclosures(board)
    xs = [x for polygon in board.outline for x, _ in polygon]
    ys = [y for polygon in board.outline for _, y in polygon]
    limits = (min(xs), min(ys), max(xs), max(ys)) if xs else None
    for fp in board.footprints:
        text = fp.ref_text
        if not _marked(fp, config, shells) or text is None or not text.visible:
            continue
        problems = []
        text_side = "B" if text.layer.startswith("B.") else "F"
        if text_side != fp.side:
            problems.append(f"is on the {'back' if text_side == 'B' else 'front'} while the part is not")
        own = rect_gap(text.bbox, fp.bbox)
        nearer = sorted(
            other.ref for other in board.footprints
            if other.ref != fp.ref and other.ref not in shells and other.side == text_side and _has_pads(other)
            and rect_gap(text.bbox, other.bbox) + config.designator_margin_mm < own
        )
        if own > config.designator_gap_mm or nearer:
            obstacles = [o.bbox for o in board.footprints
                         if o.ref != fp.ref and o.ref not in shells and o.side == text_side]
            obstacles += [o.ref_text.bbox for o in board.footprints
                          if o.ref != fp.ref and o.ref_text is not None
                          and o.ref_text.visible and o.ref_text.layer == text.layer]
            obstacles += [p.bbox for o in board.footprints if o.ref != fp.ref for p in o.pads if p.through_hole]
            obstacles += [p.bbox for o in board.footprints if o.ref in shells and o.side == text_side for p in o.pads]
            obstacles += list(board.silk.get(text.layer, ()))
            room = _room_beside(fp, text, obstacles, limits)
            if room and own > config.designator_gap_mm:
                problems.append(f"is {own:.1f} mm from its part although there is room beside it")
                if nearer:
                    problems.append(f"is nearer to {', '.join(nearer[:3])}")
            elif room:
                problems.append(f"is clearly nearer to {', '.join(nearer[:3])} than to its own part, "
                                "although there is room beside it")
        if problems:
            cx, cy = (text.bbox[0] + text.bbox[2]) / 2, (text.bbox[1] + text.bbox[3]) / 2
            findings.append(Finding("MK002", "warning", (fp.ref,), f"{fp.ref} designator {'; '.join(problems)}", cx, cy))
    return findings


def check_testpoints(board: Board, config: Config) -> list[Finding]:
    """TP001 and TP002: test points have usable pads and a ground point within reach."""
    def is_testpoint(fp: Footprint) -> bool:
        return re.search(config.testpoint_refs, fp.ref) is not None

    def is_connector(fp: Footprint) -> bool:
        return re.search(config.connector_refs, fp.ref) is not None

    grounds = [
        p for fp in board.footprints if is_testpoint(fp) or is_connector(fp)
        for p in fp.pads if config.is_ground(p.net)
    ]
    findings = []
    for fp in board.footprints:
        if not is_testpoint(fp) or not fp.pads:
            continue
        pad = fp.pads[0]
        size = min(pad.bbox[2] - pad.bbox[0], pad.bbox[3] - pad.bbox[1])
        if size < config.testpoint_min_mm:
            findings.append(Finding(
                "TP002", "warning", (fp.ref,),
                f"{fp.ref} pad is {size:.2f} mm, smaller than {config.testpoint_min_mm:.2f} mm for a probe",
                fp.x, fp.y,
            ))
        if config.is_ground(pad.net):
            continue
        reach = min((distance(pad.x, pad.y, g.x, g.y) for g in grounds), default=math.inf)
        if reach > config.testpoint_ground_mm:
            where = f"{reach:.1f} mm away" if math.isfinite(reach) else "missing"
            findings.append(Finding(
                "TP001", "warning", (fp.ref,),
                f"{fp.ref} ({pad.net}) has its nearest ground probe point {where}, "
                f"limit {config.testpoint_ground_mm:.1f} mm",
                fp.x, fp.y,
            ))
    return findings


def check_mounting(board: Board, config: Config) -> list[Finding]:
    """MH001: a board without mounting holes records that as a decision. An empty board gets no finding."""
    if any(re.search(config.mounting_holes, f"{fp.ref} {fp.footprint}") for fp in board.footprints):
        return []
    xs = [x for polygon in board.outline for x, _ in polygon] or [fp.x for fp in board.footprints]
    ys = [y for polygon in board.outline for _, y in polygon] or [fp.y for fp in board.footprints]
    if not xs:
        return []
    return [Finding(
        "MH001", "info", ("board",),
        "The board has no mounting holes; record how it is held in the project notes",
        (min(xs) + max(xs)) / 2, (min(ys) + max(ys)) / 2,
    )]


BODILESS = r"Fiducial|^FID\d|SolderJumper"  # copper-only parts that need no 3D model


def check_models(board: Board, config: Config) -> list[Finding]:
    """MF003: every part in the bill of materials shows a 3D model whose file KiCad can find.

    Mounting holes, net ties, test points, fiducials and solder jumpers need
    none. A board read without model data, as in unit tests, is not checked.
    """
    findings = []
    for fp in board.footprints:
        name = f"{fp.ref} {fp.footprint}"
        if (fp.models is None or not fp.in_bom or not _has_pads(fp) or re.search(config.mounting_holes, name)
                or re.search(config.net_ties, name) or re.search(config.testpoint_refs, fp.ref)
                or re.search(BODILESS, name)):
            continue
        if not fp.models:
            message = f"{fp.ref} ({fp.footprint}) has no 3D model"
        else:
            bad = [(file, state) for file, state in fp.models if state != "found"]
            if not bad:
                continue
            file, state = bad[0]
            reason = "its path variable is not set" if state == "unresolved" else "the file is not there"
            message = f"{fp.ref}'s 3D model {file} cannot be shown: {reason}"
        findings.append(Finding("MF003", "warning", (fp.ref,), message, fp.x, fp.y))
    return findings


def check_outline(board: Board, config: Config) -> list[Finding]:
    """MF002: the Edge.Cuts items form closed shapes.

    Without a closed outline, KiCad and the edge rules use a box around the
    Edge.Cuts items, and a fabricator has to guess where to cut.
    """
    if board.outline_closed:
        return []
    xs = [x for polygon in board.outline for x, _ in polygon] or [0.0]
    ys = [y for polygon in board.outline for _, y in polygon] or [0.0]
    return [Finding(
        "MF002", "warning", ("board",),
        "The Edge.Cuts outline is not closed (a gap or a loose line); KiCad and the edge rules use a box "
        "around it. The full check's DRC names the gaps",
        (min(xs) + max(xs)) / 2, (min(ys) + max(ys)) / 2,
    )]


def _pad_feed(board: Board, pad: Pad) -> float:
    """Return the widest track ending inside a pad, or 0 without tracks."""
    return max((
        t.width for t in board.tracks
        if t.net == pad.net and t.layer in pad.layers
        and (point_in_rect(t.x1, t.y1, pad.bbox) or point_in_rect(t.x2, t.y2, pad.bbox))
    ), default=0.0)


def check_tombstoning(board: Board, config: Config) -> list[Finding]:
    """MF001: both pads of a small passive get the same copper connection.

    A pad in a solid pour is compared only with a pad that already has copper;
    a pad without copper is still unrouted.
    """
    findings = []
    for fp in board.footprints:
        if len(fp.pads) != 2 or not re.search(config.small_passives, fp.footprint):
            continue
        a, b = fp.pads
        if not a.net or not b.net:
            continue
        if (a.pour == "solid") != (b.pour == "solid"):
            solid, other = (a, b) if a.pour == "solid" else (b, a)
            if not has_copper(board, other):
                continue
            findings.append(Finding(
                "MF001", "warning", (fp.ref,),
                f"{fp.ref} pad {solid.number} joins a solid pour while the other does not; use a thermal relief",
                fp.x, fp.y,
            ))
            continue
        wa, wb = _pad_feed(board, a), _pad_feed(board, b)
        if min(wa, wb) > 0 and max(wa, wb) / min(wa, wb) >= config.tombstone_ratio:
            findings.append(Finding(
                "MF001", "warning", (fp.ref,),
                f"{fp.ref} pads are fed by {wa:.2f} and {wb:.2f} mm tracks; unequal heating can tombstone it",
                fp.x, fp.y,
            ))
    return findings
