"""Example routing script; references/layout-scripts.md explains the method.

Run it after place.py, with KiCad's bundled Python::

    "<KiCad>/bin/python.exe" route.py board.kicad_pcb

Track ends are pad names and other positions are in a block's coordinates,
so the tracks follow their parts when place.py changes and both scripts run
again.
"""

from pathlib import Path
import sys

# The scripts folder of the kicad-pcb skill. Adjust this line after copying the file.
sys.path.insert(0, str(Path(__file__).resolve().parents[2] / "scripts"))

from pcblayout import Block, Layout

layout = Layout(sys.argv[1])
layout.clear_tracks()  # this script owns all routing and pours, so running it again rebuilds them
layout.clear_zones()
ic = layout.block("ic", "U1")  # the blocks stay where place.py put them
chain = layout.block("chain", "R1")

# Pours: KiCad's default 0.5 mm zone clearance would keep the fill off small pads beside other nets.
layout.zone_defaults(clearance=0.2, thermal_gap=0.3, spoke_width=0.3)
box = layout.board_box()
assert box is not None, "draw the outline in place.py first"
layout.zone("GND", "B.Cu", [(box[0] + 0.5, box[1] + 0.5), (box[2] - 0.5, box[1] + 0.5),
                            (box[2] - 0.5, box[3] - 0.5), (box[0] + 0.5, box[3] - 0.5)], name="GND plane")


def ground(block: Block, pad: str, direction: str) -> None:
    """Join a ground pad to the ground plane on the back with a short track and a via."""
    spot = block.near(pad, direction, 0.9)
    block.track(pad, spot, width=0.3)
    block.via(spot, net="GND")


# Supply: each capacitor straight to its pin, and the two supply pins joined above the IC.
ic.track("U1.1", "C1.1", width=0.3)
ic.track("U1.4", "C2.1", width=0.3)
left, right = ic.near("U1.2", "up", 1.5), ic.near("U1.3", "up", 1.5)
ic.track("U1.1", left, right, width=0.3, bend="straight")
ic.track("U1.4", right, width=0.3, bend="straight")

# Ground: every ground pad gets its own via next to the pad.
ground(ic, "U1.2", "down")
ground(ic, "C1.2", "left")
ground(ic, "C2.2", "right")
ground(chain, "R3.2", "down")

# Signal chain: out of the IC downwards, then along the row.
layout.track("U1.3", ic.to_board(ic.near("U1.3", "down", 1.5)), "R1.1", bend="diagonal")
chain.track("R1.2", "R2.1")
chain.track("R2.2", "TP1.1", "R3.1")

layout.save()
