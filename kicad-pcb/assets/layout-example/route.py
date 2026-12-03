"""Example routing script; references/layout-scripts.md explains the method.

Run it after place.py, with KiCad's bundled Python::

    "<KiCad>/bin/python.exe" route.py board.kicad_pcb

Track ends are pad names, so the tracks follow their parts when place.py
changes and both scripts run again.
"""

from pathlib import Path
import sys

# The scripts folder of the kicad-pcb skill. Adjust this line after copying the file.
sys.path.insert(0, str(Path(__file__).resolve().parents[2] / "scripts"))

from pcblayout import Layout

layout = Layout(sys.argv[1])
layout.clear_tracks()  # this script owns all routing, so running it again rebuilds it


def ground(pad: str, direction: str) -> None:
    """Join a ground pad to the ground plane on the back with a short track and a via."""
    spot = layout.near(pad, direction, 0.9)
    layout.track(pad, spot, width=0.3)
    layout.via(spot, net="GND")


# Supply: each capacitor straight to its pin, and the two supply pins joined above the IC.
layout.track("U1.1", "C1.1", width=0.3)
layout.track("U1.4", "C2.1", width=0.3)
left, right = layout.near("U1.2", "up", 1.5), layout.near("U1.3", "up", 1.5)
layout.track("U1.1", left, right, width=0.3, bend="straight")
layout.track("U1.4", right, width=0.3, bend="straight")

# Ground: every ground pad gets its own via next to the pad.
ground("U1.2", "down")
ground("C1.2", "left")
ground("C2.2", "right")
ground("R3.2", "down")

# Signal chain: out of the IC downwards, then along the row.
layout.track("U1.3", layout.near("U1.3", "down", 1.5), "R1.1", bend="diagonal")
layout.track("R1.2", "R2.1")
layout.track("R2.2", "TP1.1", "R3.1")

layout.save()
