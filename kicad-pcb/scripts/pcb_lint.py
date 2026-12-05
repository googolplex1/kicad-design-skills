#!/usr/bin/env python3
"""Lint a KiCad PCB for layout-quality findings that DRC does not check.

Run it with KiCad's bundled Python, which provides the ``pcbnew`` module::

    "<KiCad>/bin/python.exe" -I pcb_lint.py board.kicad_pcb

Exit 0: no warnings; 1: warnings remain; 2: invalid input, no ``pcbnew``
of KiCad 10 or later, or an error in the linter itself.
The rules live in the ``pcblint`` package next to this file; see
references/pcb-lint.md for how to run it and references/pcb-lint-rules.md
for what the rules check.
"""

from pathlib import Path
import sys

sys.path.insert(0, str(Path(__file__).resolve().parent))

from pcblint.cli import main

if __name__ == "__main__":
    sys.exit(main())
