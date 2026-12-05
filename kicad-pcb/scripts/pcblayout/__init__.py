"""Layout helper: place parts and draw tracks on a KiCad board from a short Python script."""

from .candidates import compare
from .frame import Block, Frame
from .layout import Connection, Layout, PadInfo, PartInfo

__all__ = ["Block", "Connection", "Frame", "Layout", "PadInfo", "PartInfo", "compare"]
