"""Sheet coordinates: millimetres, x to the right and y downwards, connection points on a 1.27 mm grid."""

from __future__ import annotations

GRID = 1.27  # KiCad's 50 mil connection grid
Point = tuple[float, float]
ROTATIONS = (0, 90, 180, 270)


def point(x: float, y: float) -> Point:
    """Return a point rounded to 0.1 µm, so that equal positions compare equal."""
    return (round(x + 0.0, 4) + 0.0, round(y + 0.0, 4) + 0.0)


def on_grid(p: Point) -> bool:
    """Return whether a point lies on the 1.27 mm connection grid."""
    return all(abs(v / GRID - round(v / GRID)) < 1e-6 for v in p)


def transform(x: float, y: float, rotation: int, mirror: str | None) -> Point:
    """Return a symbol-coordinate offset (y upwards) as a sheet offset for a placed symbol.

    ``rotation`` turns the symbol counter-clockwise as seen on the sheet;
    ``mirror`` ``"x"`` flips it top to bottom and ``"y"`` left to right,
    after the rotation.
    """
    sx, sy = x, -y
    for _ in range((rotation // 90) % 4):
        sx, sy = sy, -sx
    if mirror == "x":
        sy = -sy
    elif mirror == "y":
        sx = -sx
    return sx + 0.0, sy + 0.0  # no negative zero


def inside(p: Point, a: Point, b: Point) -> bool:
    """Return whether a point lies on segment a-b, not at either end."""
    if p in (a, b):
        return False
    cross = (b[0] - a[0]) * (p[1] - a[1]) - (b[1] - a[1]) * (p[0] - a[0])
    if abs(cross) > 1e-6:
        return False
    return (min(a[0], b[0]) - 1e-9 <= p[0] <= max(a[0], b[0]) + 1e-9
            and min(a[1], b[1]) - 1e-9 <= p[1] <= max(a[1], b[1]) + 1e-9)
