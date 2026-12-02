"""Small 2D geometry helpers, in millimetres."""

from __future__ import annotations

from collections.abc import Iterator, Sequence
import math

from .model import Point, Rect, Track


def distance(ax: float, ay: float, bx: float, by: float) -> float:
    """Return the distance between two points."""
    return math.hypot(ax - bx, ay - by)


def rect_gap(a: Rect, b: Rect) -> float:
    """Return the gap between two rectangles, or 0 when they touch or overlap."""
    dx = max(a[0] - b[2], b[0] - a[2], 0.0)
    dy = max(a[1] - b[3], b[1] - a[3], 0.0)
    return math.hypot(dx, dy)


def point_rect_gap(x: float, y: float, rect: Rect) -> float:
    """Return the distance from a point to a rectangle, 0 inside it."""
    return rect_gap((x, y, x, y), rect)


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


def point_segment_distance(px: float, py: float, seg: Sequence[float]) -> float:
    """Return the distance from a point to a segment (x1, y1, x2, y2)."""
    x1, y1, x2, y2 = seg
    dx, dy = x2 - x1, y2 - y1
    length2 = dx * dx + dy * dy
    t = 0.0 if length2 == 0 else max(0.0, min(1.0, ((px - x1) * dx + (py - y1) * dy) / length2))
    return distance(px, py, x1 + t * dx, y1 + t * dy)


def outline_distance(x: float, y: float, outline: Sequence[Sequence[Point]]) -> float:
    """Return the distance from a point to the nearest board outline edge."""
    best = math.inf
    for polygon in outline:
        for i, (ax, ay) in enumerate(polygon):
            bx, by = polygon[(i + 1) % len(polygon)]
            best = min(best, point_segment_distance(x, y, (ax, ay, bx, by)))
    return best


def samples(track: Track, step: float) -> Iterator[Point]:
    """Yield points along a track, at most ``step`` apart, including both ends."""
    count = max(1, math.ceil(track.length / step)) if step > 0 else 1
    for i in range(count + 1):
        t = i / count
        yield track.x1 + t * (track.x2 - track.x1), track.y1 + t * (track.y2 - track.y1)
