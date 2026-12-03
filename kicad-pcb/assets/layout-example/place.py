"""Example placement script; references/layout-scripts.md explains the method.

Run it with KiCad's bundled Python::

    "<KiCad>/bin/python.exe" place.py board.kicad_pcb

The parts belong to a small made-up board: an IC with two supply pins and
their capacitors, and a signal chain R1, R2, TP1 with a pull-down R3.
"""

from pathlib import Path
import sys

# The scripts folder of the kicad-pcb skill. Adjust this line after copying the file.
sys.path.insert(0, str(Path(__file__).resolve().parents[2] / "scripts"))

from pcblayout import Layout

layout = Layout(sys.argv[1])

# Anchor part first.
layout.place("U1", 10, 10)

# Pin-owned parts: each capacitor goes to its own supply pin, turned to face it.
layout.beside("C1", "U1.1")
layout.beside("C2", "U1.4")

# The signal chain in one row, in the order the signal passes the parts.
layout.row(["R1", "R2", "TP1"], 17, 13, pitch=3.5)

# The pull-down sits below the test point it loads.
layout.beside("R3", "TP1.1", "down")

layout.save()
