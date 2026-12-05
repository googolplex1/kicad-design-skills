#!/usr/bin/env python3
"""Check a KiCad PCB during layout: the quick check lints, the full check adds DRC.

Run it with KiCad's bundled Python, which provides the ``pcbnew`` module::

    "<KiCad>/bin/python.exe" -I pcb_check.py board.kicad_pcb [--stage placement] [--full] [--strict]

The quick check is the PCB linter with its stored set. ``--full`` also runs
``kicad-cli pcb drc`` read-only beside it and proves with a canary rule that
the project's custom rule file loads. Exit 0: passed; 1: failed; 2: invalid
input, a missing tool or an error in the checker itself. See
references/pcb-lint.md.
"""

from pathlib import Path
import sys

sys.path.insert(0, str(Path(__file__).resolve().parent))

from pcblint.check import main

if __name__ == "__main__":
    sys.exit(main())
