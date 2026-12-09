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


SAME_MM = 0.01  # points this close are one point when runs are joined and corners cut
STUB_MM = 0.25  # a straight remainder shorter than this goes at the run's pad or via end
LEG_MM = 0.3  # the shortest straight piece left between two cut corners; a shorter one reads as a jog


def same(a: Point, b: Point) -> bool:
    """Return whether two points are one point, within ``SAME_MM``."""
    return abs(a[0] - b[0]) < SAME_MM and abs(a[1] - b[1]) < SAME_MM


def on_path(point: Point, path: Sequence[Point]) -> bool:
    """Return whether a point lies on a path of straight pieces, within ``SAME_MM``."""
    for (ax, ay), (bx, by) in zip(path, path[1:]):
        dx, dy = bx - ax, by - ay
        length = dx * dx + dy * dy
        t = 0.0 if length == 0 else max(0.0, min(1.0, ((point[0] - ax) * dx + (point[1] - ay) * dy) / length))
        if math.hypot(ax + t * dx - point[0], ay + t * dy - point[1]) < SAME_MM:
            return True
    return False


def octilinear(places: Sequence[Point], ends: Sequence[Point]) -> list[Point]:
    """Return a run's points with each off-angle step split into pieces at 0, 45 and 90 degrees.

    A step puts its 45-degree piece between two straight halves. Where the
    straight remainder would be a stub shorter than ``STUB_MM``, it goes at
    the step's end that is a pad or via (``ends``) or the run's end, and a
    small sideways step takes its 45-degree piece at that end.
    """
    run = [places[0]]
    last = len(places) - 1
    for index in range(1, len(places)):
        a, b = run[-1], places[index]
        a_end = index == 1 or any(same(a, e) for e in ends)
        b_end = index == last or any(same(b, e) for e in ends)
        dx, dy = b[0] - a[0], b[1] - a[1]
        ax, ay = abs(dx), abs(dy)
        if ax < SAME_MM or ay < SAME_MM or abs(ax - ay) < SAME_MM:
            run.append(b)
            continue
        slant = min(ax, ay)
        diagonal = (math.copysign(slant, dx), math.copysign(slant, dy))
        straight = (math.copysign(ax - slant, dx), 0.0) if ax > ay else (0.0, math.copysign(ay - slant, dy))
        if max(ax, ay) - slant < STUB_MM:
            first = straight if a_end or not b_end else diagonal
        elif slant * math.sqrt(2) < 2 * STUB_MM and (a_end or b_end):
            first = straight if b_end else diagonal
        else:
            half = (round(a[0] + straight[0] / 2, PRECISION), round(a[1] + straight[1] / 2, PRECISION))
            run += [half, (round(half[0] + diagonal[0], PRECISION), round(half[1] + diagonal[1], PRECISION)), b]
            continue
        run += [(round(a[0] + first[0], PRECISION), round(a[1] + first[1], PRECISION)), b]
    return run


def deduplicated(points: Sequence[Point]) -> list[Point]:
    """Return the points without a point that repeats the one before it."""
    out = [points[0]]
    out += [p for previous, p in zip(points, points[1:]) if not same(p, previous)]
    return out


def chamfered(points: Sequence[Point], width: float, keep: Sequence[Point]) -> list[Point]:
    """Return a run with its right-angle corners cut to 45 degrees, except at the points in ``keep``.

    ``keep`` holds where other copper joins the run, which a cut would move
    the corner away from. A cut is about twice the track width, at most 45 %
    of either piece. Where two cuts would leave less than ``LEG_MM`` between
    them, a Z-shape becomes one 45-degree piece and a U-shape keeps
    ``LEG_MM``. A run without a corner to cut comes back as it was; a cut run
    loses the points in the middle of its straight pieces, except those in
    ``keep``.
    """
    original = list(points)
    points = [original[0]]
    for p, b in zip(original[1:], original[2:]):
        a = points[-1]
        straight_on = abs((p[0] - a[0]) * (b[1] - p[1]) - (p[1] - a[1]) * (b[0] - p[0])) < 1e-6 \
            and (p[0] - a[0]) * (b[0] - p[0]) + (p[1] - a[1]) * (b[1] - p[1]) > 0
        if not straight_on or any(same(p, k) for k in keep):
            points.append(p)
    points.append(original[-1])
    n = len(points)
    cut = [0.0] * n
    turn = [0.0] * n
    for i in range(1, n - 1):
        a, p, b = points[i - 1], points[i], points[i + 1]
        u, v = (p[0] - a[0], p[1] - a[1]), (b[0] - p[0], b[1] - p[1])
        lu, lv = math.hypot(*u), math.hypot(*v)
        if lu < SAME_MM or lv < SAME_MM or abs(u[0] * v[0] + u[1] * v[1]) / (lu * lv) > 0.05 \
                or any(same(p, k) for k in keep):
            continue
        cut[i] = min(max(0.35, 2.0 * width), 0.45 * lu, 0.45 * lv)
        turn[i] = u[0] * v[1] - u[1] * v[0]
    meet: set[int] = set()  # corners i whose cut meets the cut of corner i + 1 in one 45-degree piece
    for i in range(1, n - 2):
        if cut[i] and cut[i + 1]:
            leg = math.dist(points[i], points[i + 1])
            if leg - cut[i] - cut[i + 1] < LEG_MM:
                if turn[i] * turn[i + 1] < 0:
                    cut[i] = cut[i + 1] = leg / 2
                    meet.add(i)
                else:
                    cut[i] = cut[i + 1] = max(0.0, min(cut[i], cut[i + 1], (leg - LEG_MM) / 2))
    if all(c < 0.08 for c in cut):
        return original
    out = [points[0]]
    for i in range(1, n - 1):
        p = points[i]
        if cut[i] < 0.08:
            out.append(p)
            continue
        a, b = points[i - 1], points[i + 1]
        lu, lv = math.dist(a, p), math.dist(p, b)
        if i - 1 not in meet:
            out.append((round(p[0] - (p[0] - a[0]) / lu * cut[i], PRECISION),
                        round(p[1] - (p[1] - a[1]) / lu * cut[i], PRECISION)))
        if i not in meet:
            out.append((round(p[0] + (b[0] - p[0]) / lv * cut[i], PRECISION),
                        round(p[1] + (b[1] - p[1]) / lv * cut[i], PRECISION)))
    out.append(points[-1])
    return deduplicated(out)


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
