"""Layout helper: place parts and draw tracks on a KiCad board from a short Python script."""

from .candidates import compare
from .frame import Block, Frame
from .geometry import circle
from .layout import Connection, Layout, PadInfo, PartInfo, new_board

__all__ = ["Block", "Connection", "Frame", "Layout", "PadInfo", "PartInfo", "circle", "compare", "new_board"]
