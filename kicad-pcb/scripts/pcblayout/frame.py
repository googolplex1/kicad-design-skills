"""Frames and blocks: coordinates of a layout script measured from a point or from an anchor part.

A frame takes the calls of ``Layout`` with positions, directions and
rotations in its own coordinates. A block is a frame measured from its
anchor part, as the part lies at rotation 0, and it records its parts as a
KiCad group. Moving or turning the anchor moves and turns everything the
block places and draws, because the block reads the anchor's position each
time it is used.
"""

from __future__ import annotations

from collections.abc import Iterable, Sequence
from typing import TYPE_CHECKING, Any

from .geometry import Point, step, to_board, to_frame, turned_direction

if TYPE_CHECKING:
    from .layout import Layout


def _keys(parts: tuple[str | Iterable[str], ...]) -> list[str]:
    """Return the part keys given one by one, in lists, or both, as ``add("C1", ["C2", "C3"])``."""
    keys: list[str] = []
    for part in parts:
        keys.extend([part] if isinstance(part, str) else part)
    return keys


class Frame:
    """Positions measured from an origin, along axes turned by a rotation.

    ``Layout.frame(x, y, rotation)`` creates one. Its calls take positions
    as (x, y) in the frame, directions as the frame's own ``left``,
    ``right``, ``up`` and ``down``, and rotations relative to the frame. A
    part placed in a frame always has a stated rotation, 0 by default, so
    that turning the frame turns the part. Pad names, such as ``U1.7``,
    mean the same in every frame.
    """

    def __init__(self, layout: Layout, x: float, y: float, rotation: float) -> None:
        """Create a frame at (x, y) on the board, turned by ``rotation`` degrees."""
        self._layout = layout
        self._fixed = (float(x), float(y), float(rotation) % 360)

    def pose(self) -> tuple[float, float, float]:
        """Return the frame's origin on the board and its rotation, as (x, y, rotation)."""
        return self._fixed

    def to_board(self, point: Point) -> Point:
        """Return the board position of a position in this frame."""
        x, y, rotation = self.pose()
        return to_board((x, y), rotation, (float(point[0]), float(point[1])))

    def to_frame(self, point: Point) -> Point:
        """Return the position in this frame of a board position."""
        x, y, rotation = self.pose()
        return to_frame((x, y), rotation, (float(point[0]), float(point[1])))

    def at(self, pad: str) -> Point:
        """Return where a pad such as ``U1.7`` is, in this frame."""
        return self.to_frame(self._layout.pad(pad).at)

    def direction(self, direction: str) -> str:
        """Return the board direction that one of the frame's directions points to now.

        In a block whose anchor is turned by 90 degrees, ``direction("right")``
        is ``up``: the anchor's own right side faces up on the board.
        """
        return self._direction(direction)

    def _direction(self, direction: str) -> str:
        """Return the board direction of one of the frame's directions."""
        return turned_direction(direction, self.pose()[2])

    def _rotation(self, rotation: float | None) -> float | None:
        """Return the board rotation of a rotation in this frame; None stays None."""
        return None if rotation is None else (float(rotation) + self.pose()[2]) % 360

    def _point(self, point: str | Point) -> str | Point:
        """Return a pad name unchanged and a position in this frame as a board position."""
        return point if isinstance(point, str) else self.to_board(point)

    def place(self, key: str, x: float, y: float, rotation: float = 0.0, side: str | None = None) -> None:
        """Move a part's origin to (x, y) in this frame, turned by ``rotation`` relative to the frame."""
        bx, by = self.to_board((x, y))
        self._layout.place(key, bx, by, rotation=self._rotation(rotation), side=side)

    def beside(self, key: str, target: str, direction: str | None = None, gap: float = 0.2,
               rotation: float | None = None, away_from: str | None = None) -> None:
        """Place a part next to a pad or part as ``Layout.beside`` does, with the frame's directions."""
        self._layout.beside(key, target, None if direction is None else self._direction(direction), gap,
                            self._rotation(rotation), away_from)

    def row(self, keys: Sequence[str], x: float, y: float, direction: str = "right", pitch: float | None = None,
            gap: float = 0.2, rotation: float = 0.0, side: str | None = None) -> None:
        """Place parts in a row as ``Layout.row`` does, starting at (x, y) in this frame."""
        bx, by = self.to_board((x, y))
        self._layout.row(keys, bx, by, self._direction(direction), pitch, gap, self._rotation(rotation), side)

    def near(self, target: str | Point, direction: str, distance: float) -> Point:
        """Return the position ``distance`` away from a pad or a position of this frame, in this frame."""
        dx, dy = step(direction)
        x, y = self.at(target) if isinstance(target, str) else (float(target[0]), float(target[1]))
        return (round(x + dx * distance, 6), round(y + dy * distance, 6))

    def track(self, *points: str | Point, width: float | None = None, layer: str = "F.Cu",
              net: str | None = None, bend: str | None = "auto", corners: str = "cut", bare: bool = False) -> None:
        """Draw a run as ``Layout.track`` does; positions and 45-degree pieces are in this frame."""
        self._layout._draw_track([self._point(p) for p in points], width, layer, net, bend, self, corners, bare)

    def via(self, at: str | Point, net: str | None = None, size: float | None = None, drill: float | None = None,
            **options: Any) -> None:
        """Add a via as ``Layout.via`` does, at a pad or at a position in this frame."""
        self._layout.via(self._point(at), net, size, drill, **options)

    def zone(self, net: str, layer: str, points: Sequence[Point], priority: int = 0,
             clearance: float | None = None, **options: Any) -> None:
        """Add a copper zone as ``Layout.zone`` does, with its corners in this frame."""
        self._layout.zone(net, layer, [self.to_board(p) for p in points], priority, clearance, **options)

    def keepout(self, name: str, points: Sequence[Point], layers: Sequence[str] | None = None,
                **kinds: bool) -> None:
        """Add a keepout as ``Layout.keepout`` does, with its corners in this frame."""
        self._layout.keepout(name, [self.to_board(p) for p in points], layers, **kinds)

    def text(self, text: str, x: float, y: float, layer: str = "F.SilkS", size: float = 1.0,
             rotation: float = 0.0, bold: bool = False) -> None:
        """Add a board text as ``Layout.text`` does, centred at (x, y) in this frame."""
        bx, by = self.to_board((x, y))
        self._layout.text(text, bx, by, layer, size, self._rotation(rotation) or 0.0, bold)

    def line(self, *points: Point, layer: str = "F.SilkS", width: float = 0.15) -> None:
        """Draw lines as ``Layout.line`` does, through positions in this frame."""
        self._layout.line(*(self.to_board(p) for p in points), layer=layer, width=width)

    def designator(self, key: str, x: float, y: float, size: float | None = None, rotation: float = 0.0) -> None:
        """Move a part's reference designator as ``Layout.designator`` does, to (x, y) in this frame."""
        bx, by = self.to_board((x, y))
        self._layout.designator(key, bx, by, size=size, rotation=self._rotation(rotation))


class Block(Frame):
    """A functional block: a frame measured from its anchor part and a KiCad group of its parts.

    ``Layout.block(name, anchor, ...)`` creates one. Its origin and axes are
    those of the anchor as the part lies at rotation 0: the ``own x`` and
    ``own y`` that ``pcb_layout.py`` prints for the anchor's pads. Parts
    placed through the block join its group; ``add`` takes in parts placed
    otherwise, such as a connector placed with ``at_edge``.
    """

    def __init__(self, layout: Layout, name: str, anchor: str) -> None:
        """Create the block ``name`` around the part ``anchor``; ``Layout.block`` calls this."""
        super().__init__(layout, 0.0, 0.0, 0.0)
        self.name = name
        self.anchor = anchor

    def pose(self) -> tuple[float, float, float]:
        """Return the anchor's origin and rotation, as they are now."""
        part = self._layout.part(self.anchor)
        return (part.x, part.y, part.rotation)

    def _member(self, key: str) -> None:
        """Refuse the anchor as a part placed in its own frame."""
        if self._layout.part(key).key == self.anchor:
            raise ValueError(f"{key} is the anchor of block {self.name!r}; move it with "
                             f"layout.block({self.name!r}, {self.anchor!r}, x, y, rotation=...)")

    def place(self, key: str, x: float, y: float, rotation: float = 0.0, side: str | None = None) -> None:
        """Place a part at (x, y) in the anchor's own coordinates and add it to the block."""
        self._member(key)
        super().place(key, x, y, rotation, side)
        self.add(key)

    def beside(self, key: str, target: str, direction: str | None = None, gap: float = 0.2,
               rotation: float | None = None, away_from: str | None = None) -> None:
        """Place a part next to a pad or part, with the anchor's directions, and add it to the block."""
        self._member(key)
        super().beside(key, target, direction, gap, rotation, away_from)
        self.add(key)

    def row(self, keys: Sequence[str], x: float, y: float, direction: str = "right", pitch: float | None = None,
            gap: float = 0.2, rotation: float = 0.0, side: str | None = None) -> None:
        """Place parts in a row in the anchor's own coordinates and add them to the block."""
        for key in keys:
            self._member(key)
        super().row(keys, x, y, direction, pitch, gap, rotation, side)
        self.add(keys)

    def add(self, *parts: str | Iterable[str]) -> None:
        """Add parts to the block without moving them, named one by one or in a list.

        ``add("J1", "C3")`` and ``add(["J1", "C3"])`` do the same. A part
        belongs to one block. A part that this script already added to
        another block is refused; a part in another group from an earlier
        run moves to this one.
        """
        for key in _keys(parts):
            self._layout._join(key, self)

    def remove(self, *parts: str | Iterable[str]) -> None:
        """Take parts out of the block without moving them, named one by one or in a list."""
        for key in _keys(parts):
            self._layout._leave(key, self)

    def parts(self) -> list[str]:
        """Return the keys of the block's parts, the anchor first."""
        return self._layout._members(self.name, self.anchor)
