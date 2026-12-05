"""Example placement script; references/layout-scripts.md explains the method.

Run it with KiCad's bundled Python::

    "<KiCad>/bin/python.exe" place.py board.kicad_pcb

The parts belong to a small made-up board: an IC with two supply pins and
their capacitors, and a signal chain R1, R2, TP1 with a pull-down R3. Each
forms a block, so each can be moved or turned by editing one line.
"""

from pathlib import Path
import sys

# The scripts folder of the kicad-pcb skill. Adjust this line after copying the file.
sys.path.insert(0, str(Path(__file__).resolve().parents[2] / "scripts"))

from pcblayout import Layout

layout = Layout(sys.argv[1])

# The IC block: the anchor part first, then the parts that serve its pins.
ic = layout.block("ic", "U1", 10, 10)
ic.beside("C1", "U1.1")  # each capacitor goes to its own supply pin, turned to face it
ic.beside("C2", "U1.4")

# The signal chain, measured from R1: one row in the order the signal passes the parts.
chain = layout.block("chain", "R1", 17, 13)
chain.row(["R2", "TP1"], 3.5, 0, pitch=3.5)
chain.beside("R3", "TP1.1", "down")  # the pull-down sits below the test point it loads

layout.save()
