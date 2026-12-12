#!/usr/bin/env python3
"""Look up symbols and pins for a drawing script, and check or plot a saved KiCad schematic.

    python sch_writer.py find OPA376                       # symbol names containing a text
    python sch_writer.py pins Device:R Amplifier_Operational:OPA376xxDBV
    python sch_writer.py check project/root.kicad_sch      # KiCad's ERC and netlist, summarised
    python sch_writer.py render project/root.kicad_sch     # every sheet in one PDF
    python sch_writer.py compare old/root.kicad_sch new/root.kicad_sch   # connections and fields

Any Python 3.11 or later runs it; it calls the installed ``kicad-cli``. The
drawing itself is a script that imports ``Project`` from the ``schwriter``
package next to this file; see references/schematic-writer.md.
Exit 0: printed; 2: invalid input or no usable KiCad.
"""

from pathlib import Path
import sys

sys.path.insert(0, str(Path(__file__).resolve().parent))

from schwriter.cli import main

if __name__ == "__main__":
    sys.exit(main())
