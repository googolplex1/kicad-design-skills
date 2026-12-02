"""Marking, test access, mounting and solderability rules: MK001-MK002, TP001-TP002, MH001, MF001."""

from __future__ import annotations

import math
import re

from .geometry import distance, point_in_rect, rect_gap
from .model import Board, Config, Finding, Footprint, Pad
from .placement import enclosures


def _has_pads(fp: Footprint) -> bool:
    """Return whether a footprint is a part rather than a logo or drawing."""
    return bool(fp.pads)


def _marked(fp: Footprint) -> bool:
    """Return whether a footprint is an assembled part that needs a designator."""
    return fp.in_bom and _has_pads(fp) and fp.ref_text is not None


def check_hidden_designators(board: Board, config: Config) -> list[Finding]:
    """MK001: reference designators are shown, unless the project agreed otherwise."""
    return [
        Finding("MK001", "warning", (fp.ref,), f"{fp.ref} designator is hidden", fp.x, fp.y)
        for fp in board.footprints
        if _marked(fp) and fp.ref_text is not None and not fp.ref_text.visible
    ]


def check_designator_placement(board: Board, config: Config) -> list[Finding]:
    """MK002: a shown designator sits beside its part, on its side, nearer to it than to others."""
    findings = []
    shells = enclosures(board)
    for fp in board.footprints:
        text = fp.ref_text
        if not _marked(fp) or text is None or not text.visible:
            continue
        problems = []
        text_side = "B" if text.layer.startswith("B.") else "F"
        if text_side != fp.side:
            problems.append(f"is on the {'back' if text_side == 'B' else 'front'} while the part is not")
        own = rect_gap(text.bbox, fp.bbox)
        if own > config.designator_gap_mm:
            problems.append(f"is {own:.1f} mm from its part, limit {config.designator_gap_mm:.1f} mm")
        nearer = sorted(
            other.ref for other in board.footprints
            if other.ref != fp.ref and other.ref not in shells and other.side == text_side and _has_pads(other)
            and rect_gap(text.bbox, other.bbox) + config.designator_margin_mm < own
        )
        if nearer:
            problems.append(f"is clearly nearer to {', '.join(nearer[:3])} than to its own part")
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
    """MH001: a board without mounting holes records that as a decision."""
    if any(re.search(config.mounting_holes, f"{fp.ref} {fp.footprint}") for fp in board.footprints):
        return []
    xs = [x for polygon in board.outline for x, _ in polygon] or [fp.x for fp in board.footprints]
    ys = [y for polygon in board.outline for _, y in polygon] or [fp.y for fp in board.footprints]
    return [Finding(
        "MH001", "info", ("board",),
        "The board has no mounting holes; record how it is held in the project notes",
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
    """MF001: both pads of a small passive get the same copper connection."""
    findings = []
    for fp in board.footprints:
        if len(fp.pads) != 2 or not re.search(config.small_passives, fp.footprint):
            continue
        a, b = fp.pads
        if not a.net or not b.net:
            continue
        if (a.pour == "solid") != (b.pour == "solid"):
            solid = a if a.pour == "solid" else b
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
