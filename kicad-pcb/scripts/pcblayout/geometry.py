"""Plain geometry of the layout helper: directions, frames, 45-degree corners and segment tests.

Values are millimetres and degrees in KiCad's board coordinates: x grows to
the right and y grows downwards, so ``up`` is towards smaller y. A positive
rotation turns counter-clockwise as seen from the front.
"""

from __future__ import annotations

from collections.abc import Sequence
import math

Point = tuple[float, float]
Rect = tuple[float, float, float, float]  # xmin, ymin, xmax, ymax in mm

DIRECTIONS: dict[str, Point] = {"left": (-1.0, 0.0), "right": (1.0, 0.0), "up": (0.0, -1.0), "down": (0.0, 1.0)}
# The rotation that turns a part's right side towards each direction; KiCad turns counter-clockwise on screen.
TURNS: dict[str, int] = {"right": 0, "up": 90, "left": 180, "down": 270}
PRECISION = 6  # decimals of a millimetre kept after turning a point; KiCad stores nanometres


def step(direction: str) -> Point:
    """Return the unit step of a direction name, or raise ValueError for an unknown one."""
    if direction not in DIRECTIONS:
        raise ValueError(f"unknown direction {direction!r}; use one of {', '.join(DIRECTIONS)}")
    return DIRECTIONS[direction]


def turned_direction(direction: str, rotation: float) -> str:
    """Return the board direction that a direction of a frame turned by ``rotation`` points to.

    Raises
    ------
    ValueError
        If the direction is unknown, or the rotation is not a multiple of
        90 degrees, so that the direction does not point along an axis.
    """
    step(direction)
    angle = (TURNS[direction] + rotation) % 360
    for name, turn in TURNS.items():
        if min(abs(angle - turn), abs(angle - turn - 360)) < 1e-6:
            return name
    raise ValueError(f"directions need a frame turned by a multiple of 90 degrees; this one is turned by "
                     f"{rotation:g}")


def to_board(origin: Point, rotation: float, point: Point) -> Point:
    """Return the board position of a point given in a frame at ``origin`` turned by ``rotation``.

    The frame's x axis points along the frame's right side and its y axis
    along its lower side, as a part's own coordinates do at rotation 0.
    """
    angle = math.radians(rotation)
    c, s = math.cos(angle), math.sin(angle)
    u, v = point
    return (round(origin[0] + u * c + v * s, PRECISION), round(origin[1] - u * s + v * c, PRECISION))


def to_frame(origin: Point, rotation: float, point: Point) -> Point:
    """Return the position in a frame at ``origin`` turned by ``rotation`` of a board position."""
    angle = math.radians(rotation)
    c, s = math.cos(angle), math.sin(angle)
    dx, dy = point[0] - origin[0], point[1] - origin[1]
    return (round(dx * c - dy * s, PRECISION), round(dx * s + dy * c, PRECISION))


def circle(centre: Point, radius: float, corners: int = 32) -> list[Point]:
    """Return the corners of a regular polygon around a circle, for a zone or keepout around a hole.

    The polygon's sides touch the circle from outside, so the polygon
    covers all of it.
    """
    if radius <= 0 or corners < 3:
        raise ValueError(f"a circle needs a radius above 0 and at least 3 corners, not {radius} and {corners}")
    reach = radius / math.cos(math.pi / corners)
    return [(round(centre[0] + reach * math.cos(2 * math.pi * i / corners), PRECISION),
             round(centre[1] + reach * math.sin(2 * math.pi * i / corners), PRECISION)) for i in range(corners)]


def with_corners(places: Sequence[Point], diagonal_first: bool) -> list[Point]:
    """Return the points of a run with a 45-degree corner added between points that are not in line."""
    run = [places[0]]
    for end in places[1:]:
        start = run[-1]
        dx, dy = end[0] - start[0], end[1] - start[1]
        slant = min(abs(dx), abs(dy))
        if slant > 1e-6 and abs(abs(dx) - abs(dy)) > 1e-6:
            diagonal = (slant if dx > 0 else -slant, slant if dy > 0 else -slant)
            if diagonal_first:
                run.append((start[0] + diagonal[0], start[1] + diagonal[1]))
            else:
                run.append((end[0] - diagonal[0], end[1] - diagonal[1]))
        run.append(end)
    return run


def segment_meets_box(start: Point, end: Point, box: Rect) -> bool:
    """Return whether the straight segment from ``start`` to ``end`` touches or crosses a box."""
    t0, t1 = 0.0, 1.0
    dx, dy = end[0] - start[0], end[1] - start[1]
    for delta, low, high, origin in ((dx, box[0], box[2], start[0]), (dy, box[1], box[3], start[1])):
        if abs(delta) < 1e-12:
            if origin < low or origin > high:
                return False
            continue
        near, far = (low - origin) / delta, (high - origin) / delta
        if near > far:
            near, far = far, near
        t0, t1 = max(t0, near), min(t1, far)
        if t0 > t1:
            return False
    return True


def segments_cross(a: tuple[Point, Point], b: tuple[Point, Point]) -> bool:
    """Return whether two segments cross or touch."""
    def side(p: Point, q: Point, r: Point) -> float:
        return (q[0] - p[0]) * (r[1] - p[1]) - (q[1] - p[1]) * (r[0] - p[0])

    def within(p: Point, q: Point, r: Point) -> bool:
        return min(p[0], q[0]) - 1e-9 <= r[0] <= max(p[0], q[0]) + 1e-9 and \
            min(p[1], q[1]) - 1e-9 <= r[1] <= max(p[1], q[1]) + 1e-9

    (p1, p2), (p3, p4) = a, b
    d1, d2, d3, d4 = side(p3, p4, p1), side(p3, p4, p2), side(p1, p2, p3), side(p1, p2, p4)
    if ((d1 > 0 > d2) or (d1 < 0 < d2)) and ((d3 > 0 > d4) or (d3 < 0 < d4)):
        return True
    return any(abs(d) < 1e-12 and within(*seg, point) for d, seg, point in
               ((d1, (p3, p4), p1), (d2, (p3, p4), p2), (d3, (p1, p2), p3), (d4, (p1, p2), p4)))
