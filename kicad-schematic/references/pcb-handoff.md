# Carry design intent into PCB work

Use [kicad-pcb](../../kicad-pcb/SKILL.md) for PCB placement, routing, layout
cleanup and requested manufacturing outputs. This handoff preserves schematic
intent; PCB-specific design preferences and completion checks live in that
skill. A schematic-only request does not require implementing a PCB.

## What to carry forward

- The same design brief, shared by all of a design's boards, including assembly/package preferences,
  manufacturing choices, hard constraints and unresolved decisions. Do not
  repeat the interview at the PCB stage.
- Exact package/footprint choices and their verification status, including
  outstanding sourcing or pin-mapping questions.
- Selection-sensitive passive specifications, bypass ownership and critical
  placement/return-path requirements. A separated schematic capacitor bank
  does not imply interchangeable or remote placement on the board.
- Fixed mechanics and connector positions, required programming/debug access,
  and the intended completion stage: development board, layout or release.
- Where the project keeps them, the short names of things a user reads or
  operates on the board: connectors, jumper positions and their default, test
  points. One recorded form lets board markings and documents use the same
  words. This is a convenience for projects that want it, not a requirement.

Keep these in existing project notes rather than creating a second conflicting
brief. If layout exposes a circuit/package change, reconcile it with the
schematic and BOM and record the decision in that same project context.
