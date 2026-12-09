"""Generate the smoke-test board ``smoke/smoke.kicad_pcb`` with KiCad's ``pcbnew`` module.

Run it once with KiCad 10's bundled Python and commit the result::

    "<KiCad>/bin/python.exe" -I tests/fixtures/make_smoke_board.py

The board is small and made up. Each part exists to give the PCB linter one
known finding, so that the backend smoke test can tell whether pads, nets,
tracks, vias, zones, designators and the outline were read correctly:

- C2 decouples U1 from 5 mm away (PL001); C1 sits at its pin and passes.
  U1's pads carry pin types, so its supply pins are found by type.
- R1 and R2 are 0.1 mm out of line (PL002).
- The track from R1 to R2 changes width in the middle of the run (RT001).
- TP1 has no ground probe point nearby (TP001).
- R3's designator is hidden (MK001).
- The board has no mounting holes (MH001, info).
- Tracks turn at right angles in a few places (RT006, info).
- No part has a 3D model, so the six parts in the bill of materials other
  than the test point give MF003 from the routing stage on.
- The ground pads reach the B.Cu ground pour through vias; R3 pad 2 has no
  via, so KiCad counts one unrouted connection.
"""

from __future__ import annotations

from itertools import pairwise
from pathlib import Path
from typing import Any

import pcbnew  # type: ignore[import-not-found]

HERE = Path(__file__).resolve().parent / "smoke"
WIDTH, HEIGHT = 40.0, 30.0


def mm(x: float, y: float) -> Any:
    """Return a KiCad point from millimetres."""
    return pcbnew.VECTOR2I(pcbnew.FromMM(x), pcbnew.FromMM(y))


def add_net(board: Any, name: str) -> Any:
    """Add a net to the board and return it."""
    net = pcbnew.NETINFO_ITEM(board, name)
    board.Add(net)
    return net


def add_part(board: Any, ref: str, name: str, x: float, y: float,
             pads: list[tuple[str, Any, float, float, float, float]], hidden: bool = False,
             pin_types: tuple[str, ...] = ()) -> Any:
    """Add a surface-mount footprint with rectangular pads and a courtyard around them.

    Each pad is (number, net, dx, dy, width, height) relative to the footprint
    origin, in millimetres. ``pin_types`` gives the schematic pin type of each
    pad in order; parts without them get none.
    """
    fp = pcbnew.FOOTPRINT(board)
    fp.SetReference(ref)
    fp.SetValue(name)
    fp.SetFPID(pcbnew.LIB_ID("Smoke", name))
    board.Add(fp)
    fp.SetPosition(mm(x, y))
    for i, (number, net, dx, dy, w, h) in enumerate(pads):
        pad = pcbnew.PAD(fp)
        pad.SetNumber(number)
        pad.SetAttribute(pcbnew.PAD_ATTRIB_SMD)
        pad.SetShape(pcbnew.F_Cu, pcbnew.PAD_SHAPE_RECT)
        pad.SetSize(pcbnew.F_Cu, mm(w, h))
        pad.SetLayerSet(pcbnew.PAD.SMDMask())
        fp.Add(pad)
        pad.SetFPRelativePosition(mm(dx, dy))
        pad.SetNet(net)
        if i < len(pin_types):
            pad.SetPinType(pin_types[i])
    xs = [dx - w / 2 for _, _, dx, _, w, _ in pads] + [dx + w / 2 for _, _, dx, _, w, _ in pads]
    ys = [dy - h / 2 for _, _, _, dy, _, h in pads] + [dy + h / 2 for _, _, _, dy, _, h in pads]
    courtyard = pcbnew.PCB_SHAPE(fp, pcbnew.SHAPE_T_RECT)
    courtyard.SetLayer(pcbnew.F_CrtYd)
    courtyard.SetWidth(pcbnew.FromMM(0.05))
    courtyard.SetStart(mm(x + min(xs) - 0.25, y + min(ys) - 0.25))
    courtyard.SetEnd(mm(x + max(xs) + 0.25, y + max(ys) + 0.25))
    fp.Add(courtyard)
    fp.Reference().SetPosition(mm(x, y + max(ys) + 1.0))
    fp.Reference().SetVisible(not hidden)
    fp.Value().SetVisible(False)
    return fp


def add_track(board: Any, net: Any, points: list[tuple[float, float]], width: float, layer: int | None = None) -> None:
    """Add a run of straight tracks through ``points``, on F.Cu unless ``layer`` is given."""
    for (x1, y1), (x2, y2) in pairwise(points):
        track = pcbnew.PCB_TRACK(board)
        track.SetStart(mm(x1, y1))
        track.SetEnd(mm(x2, y2))
        track.SetWidth(pcbnew.FromMM(width))
        track.SetLayer(pcbnew.F_Cu if layer is None else layer)
        track.SetNet(net)
        board.Add(track)


def add_via(board: Any, net: Any, x: float, y: float) -> None:
    """Add a through via of 0.6 mm diameter and 0.3 mm drill."""
    via = pcbnew.PCB_VIA(board)
    via.SetPosition(mm(x, y))
    via.SetWidth(pcbnew.FromMM(0.6))
    via.SetDrill(pcbnew.FromMM(0.3))
    via.SetNet(net)
    board.Add(via)


def main() -> None:
    """Build the board and save it next to this script."""
    board = pcbnew.BOARD()
    board.SetCopperLayerCount(2)
    corners = [(0.0, 0.0), (WIDTH, 0.0), (WIDTH, HEIGHT), (0.0, HEIGHT)]
    for (x1, y1), (x2, y2) in zip(corners, corners[1:] + corners[:1]):
        edge = pcbnew.PCB_SHAPE(board, pcbnew.SHAPE_T_SEGMENT)
        edge.SetLayer(pcbnew.Edge_Cuts)
        edge.SetWidth(pcbnew.FromMM(0.1))
        edge.SetStart(mm(x1, y1))
        edge.SetEnd(mm(x2, y2))
        board.Add(edge)

    gnd, v33, sig, mid, test = (add_net(board, n) for n in ("GND", "+3V3", "SIG", "MID", "TEST"))
    ic_pads = [("1", v33, -1.5, 0.0, 0.6, 1.2), ("2", gnd, -0.5, 0.0, 0.6, 1.2),
               ("3", sig, 0.5, 0.0, 0.6, 1.2), ("4", v33, 1.5, 0.0, 0.6, 1.2)]
    add_part(board, "U1", "IC_4", 10.0, 10.0, ic_pads, pin_types=("power_in", "power_in", "output", "power_in"))
    cap = [("1", v33, -0.5, 0.0, 0.6, 0.6), ("2", gnd, 0.5, 0.0, 0.6, 0.6)]
    add_part(board, "C1", "C_0402", 8.5, 12.0, cap)
    add_part(board, "C2", "C_0402", 11.5, 16.5, cap)
    resistor = [("1", sig, -0.75, 0.0, 0.8, 0.9), ("2", mid, 0.75, 0.0, 0.8, 0.9)]
    add_part(board, "R1", "R_0603", 20.0, 10.0, resistor)
    add_part(board, "R2", "R_0603", 20.1, 14.0, [("1", mid, -0.75, 0.0, 0.8, 0.9), ("2", test, 0.75, 0.0, 0.8, 0.9)])
    add_part(board, "R3", "R_0805", 30.0, 18.0, [("1", test, -1.0, 0.0, 1.0, 1.3), ("2", gnd, 1.0, 0.0, 1.0, 1.3)],
             hidden=True)
    add_part(board, "TP1", "TestPoint_Pad_D1.0mm", 30.0, 10.0, [("1", test, 0.0, 0.0, 1.0, 1.0)])

    add_track(board, sig, [(10.5, 10.0), (10.5, 8.0), (19.25, 8.0), (19.25, 10.0)], 0.2)
    add_track(board, mid, [(20.75, 10.0), (20.75, 11.5)], 0.3)
    add_track(board, mid, [(20.75, 11.5), (19.35, 12.9), (19.35, 14.0)], 0.2)
    add_track(board, test, [(20.85, 14.0), (30.0, 14.0), (30.0, 10.0)], 0.2)
    add_track(board, test, [(30.0, 14.0), (29.0, 14.0), (29.0, 18.0)], 0.2)
    add_track(board, v33, [(8.5, 10.0), (8.5, 11.0), (8.0, 11.5), (8.0, 12.0)], 0.3)
    add_track(board, v33, [(11.5, 10.0), (11.5, 15.5), (11.0, 16.0), (11.0, 16.5)], 0.3)
    add_track(board, v33, [(8.5, 10.0), (8.5, 8.8)], 0.3)
    add_track(board, v33, [(11.5, 10.0), (11.5, 8.8)], 0.3)
    add_track(board, v33, [(8.5, 8.8), (11.5, 8.8)], 0.3, pcbnew.B_Cu)
    add_via(board, v33, 8.5, 8.8)
    add_via(board, v33, 11.5, 8.8)
    add_track(board, gnd, [(9.5, 10.0), (9.5, 11.0), (9.0, 11.5), (9.0, 12.0)], 0.3)
    add_track(board, gnd, [(9.0, 12.0), (9.0, 13.0)], 0.3)
    add_via(board, gnd, 9.0, 13.0)
    add_track(board, gnd, [(12.0, 16.5), (12.0, 17.5)], 0.3)
    add_via(board, gnd, 12.0, 17.5)

    zone = pcbnew.ZONE(board)
    zone.SetLayer(pcbnew.B_Cu)
    zone.SetNet(gnd)
    outline = zone.Outline()
    outline.NewOutline()
    for x, y in [(0.5, 0.5), (WIDTH - 0.5, 0.5), (WIDTH - 0.5, HEIGHT - 0.5), (0.5, HEIGHT - 0.5)]:
        outline.Append(pcbnew.FromMM(x), pcbnew.FromMM(y))
    board.Add(zone)
    pcbnew.ZONE_FILLER(board).Fill(board.Zones())

    HERE.mkdir(exist_ok=True)
    pcbnew.SaveBoard(str(HERE / "smoke.kicad_pcb"), board)


if __name__ == "__main__":
    main()
