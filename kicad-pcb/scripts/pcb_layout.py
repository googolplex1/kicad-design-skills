#!/usr/bin/env python3
"""Print the parts, nets and pads of a KiCad PCB, as the starting point for a layout script.

Run it with KiCad's bundled Python, which provides the ``pcbnew`` module::

    "<KiCad>/bin/python.exe" -I pcb_layout.py board.kicad_pcb          # all parts and nets
    "<KiCad>/bin/python.exe" -I pcb_layout.py board.kicad_pcb U1 C3    # the pads of U1 and C3

It never writes the board. Changes are made by a layout script that imports
``Layout`` from the ``pcblayout`` package next to this file; see
references/layout-scripts.md. Exit 0: printed; 2: invalid input or no
``pcbnew`` of KiCad 10 or later.
"""

from pathlib import Path
import sys

sys.path.insert(0, str(Path(__file__).resolve().parent))

from pcblayout.cli import main

if __name__ == "__main__":
    sys.exit(main())
