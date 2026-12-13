# Manufacturability, assembly and test

These rules apply to any fabricator. The selected fabricator's published
capabilities set the hard floors; look them up when the project starts and
record them with the date. For JLCPCB conventions read [JLCPCB](jlcpcb.md).

## Geometry with margin

A fabricator's minimum is a limit, not a target. Use the minimum only where a
fine-pitch escape or a constrained area needs it, and keep the defaults one
step larger. Starting values that most fabricators accept without extra cost:

| Item | Common default | Notes |
| --- | --- | --- |
| Track and clearance | 0.2 mm / 0.2 mm | Narrower only in escapes, as a deliberate local transition |
| Via | 0.3 mm drill, 0.6 mm pad | Smaller vias may cost extra |
| Annular ring of plated holes | 0.15 mm or more | Drill wander breaks out a thinner ring |
| Copper to routed edge | 0.3 mm or more | More for V-score lines and break-off tabs |
| Silkscreen text | 1.0 mm high, 0.15 mm stroke | Check the fabricator's legend minimum |

Encode the floors in Board Setup and the defaults in net classes. See
[KiCad rules](kicad-rules.md).

Draw the board outline on Edge.Cuts as closed shapes. Draw a slot or an
internal cutout as a closed shape at least as wide as the fabricator's
smallest router bit; a single line leaves the fabricator to guess. Keep
other drawings, such as a shield's keep-out, off Edge.Cuts.

## Solder mask and silkscreen

- Keep silkscreen off pads and exposed copper. Generate Gerbers with the
  silkscreen clipped by the mask openings as a safety net, not as the fix.
- Fine-pitch pads need a mask web between them; if the web falls below the
  fabricator's minimum, the openings merge. Decide that deliberately for the
  part, not by accident.
- Pin-1 and polarity marks stay visible after assembly, outside the part body.
  The fabrication layer's marks do not reach the board.

## Soldering defects to design out

- **Tombstoning** of small passives (0402, 0603) comes from unequal heating of
  the two pads. Give both pads the same copper connection: equal track widths,
  and a thermal relief where one pad joins a pour. Keep vias out of and clear
  of the pads
  ([Eurocircuits](https://www.eurocircuits.com/pcb-assembly-guidelines-tombstoning/)).
  With a power width floor, a part between a supply and a signal has a narrow
  window: against the linter's 2:1 ratio (MF001) and a 0.3 mm floor, its
  signal pad needs a track of more than 0.15 mm, and with 0.2 mm there the
  supply track must stay below 0.4 mm. Widen the signal side, or exempt a
  series part that carries little current from the floor by reference, as
  the starter rule file explains.
- **Via in pad** wicks solder unless the via is filled and capped. Avoid it, or
  order filled and capped vias and state that in the fabrication notes.
- **Exposed pads:** split the paste opening into windows and keep thermal vias
  tented, plugged or filled. See [electrical layout](electrical-layout.md).

## Assembly

- Prefer all surface-mount parts on one side. With two reflowed sides, the side
  reflowed first hangs upside down during the second reflow. Keep heavy and
  tall parts on the side reflowed last.
- Orient polarized parts of one type in a consistent direction. It speeds both
  machine setup and visual inspection.
- Keep parts clear of board edges, V-score lines and break-off tabs. Depaneling
  stresses ceramic capacitors and joints near the break line.
- Add fiducials when the assembler requires them for the chosen service, often
  for fine-pitch parts. Hand-assembled boards do not need them.
- Through-hole parts in a surface-mount build go on one side, with access for
  the soldering method the assembler uses.
- For hand assembly, prefer 0603 or larger passives and leaded packages, and
  avoid packages whose joints cannot be reached with an iron.
- Leave space around QFN, BGA and connectors for rework tools.

## Test and debug access

- Test pads of about 1 mm diameter suit most probes and flying-probe testers.
  For a test fixture, place all test points on one side with at least 2.54 mm
  spacing where possible.
- Every probe point used with an oscilloscope needs a ground point within reach
  of the probe's ground lead.
- Prefer a named test-point footprint to a bare via; a via may be tented and
  cannot be probed.

## Sources

[Eurocircuits tombstoning guide](https://www.eurocircuits.com/pcb-assembly-guidelines-tombstoning/),
[PCBWay panelization guide](https://www.pcbway.com/helpcenter/design_instruction/PCB_Panelization__Breakaway_Rails__Fiducial_Marks__Tooling_Holes.html)
and published fabricator capability pages. The defaults table is common
practice, not a standard.
