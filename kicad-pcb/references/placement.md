# Placement

Placement decides most of the routing quality. Fix a bad placement by moving
parts, not by routing around it. A common failure is a board whose functional
groups are correct but whose parts inside each group are scattered, rotated
arbitrarily and not aligned. To a reviewer such a board looks random, and it
routes with detours and extra vias. This file gives an order of work and a
review that measures the arrangement instead of judging a screenshot.

## Order of work

Before the first step, compare the parts with the board. `pcb_layout.py`
prints the courtyard area of each side next to the area inside the outline.
Courtyards leave out the room that routing, vias, markings and test access
need between parts, so the share they fill is a lower bound on how full a
side will be. Settle the board size, the sides that carry parts and any
shield can from this number before the floorplan, because each of them can
change footprints, such as inductors, and the outline. For a shield can,
name the parts meant to go under it: `pcb_layout.py board.kicad_pcb L1 C5
U3` adds up their courtyards for comparison with the can's inner area. A
can's own courtyard usually encloses those parts, so the side's total counts
their area twice.

1. **Fixed mechanics.** Place and lock connectors, mounting holes, switches,
   indicators the user must see, antennas and enclosure features.
2. **Floorplan.** Give each functional block one region, next to the connector
   or block it exchanges the most signals with. Keep noisy blocks (switching
   converters, motor drivers, clock sources) away from sensitive ones (analog
   inputs, references, RF). A mixed-signal partition is a placement boundary;
   no digital trace crosses the analog region. Reserve required clearance or
   creepage zones for mains or isolated areas now, not after routing.
3. **Anchor part.** In each block, place the part with the most connections
   first, such as the MCU, converter IC or ADC. Rotate it so that each
   interface's pins face the block or connector they serve. Work from the
   footprint's pad order, not from the symbol's pin arrangement. In a layout
   script, the anchor opens the block, as in `layout.block("mcu", "U1", x, y,
   rotation=90)`, and the block's other parts are placed in its coordinates;
   see [Blocks](layout-scripts.md#blocks).
4. **Pin-owned parts.** Place the parts that serve one specific pin before any
   other passive. See the table below.
5. **Signal chains.** Place the parts of a chain along one flow axis, in the
   order the signal passes them: connector, protection, filter, amplifier,
   converter.
6. **Remaining parts.** Bulk capacitors, LEDs, test points and jumpers come
   last. Leave routing channels where traces must pass between parts: room for
   each expected trace plus its clearances, and for a via where a layer change
   is expected.
7. **Tidy the arrangement.** Apply the arrangement defaults below.
8. **Review before routing.** Run the placement review below, then trial-route
   the critical nets: converter loops, feedback, crystal, differential pairs
   and the highest-current path. If one of them cannot be routed cleanly,
   change the placement.
9. **Mechanical check.** Check connector direction, heights, courtyards and
   enclosure keepouts in the 3D view.

Update PCB from Schematic drops new footprints in clusters by sheet. That
grouping is a starting pile, not a placement. Automatic placement tools are
known to move decoupling capacitors away from their ICs; do not accept their
result without the review below.

## Pin-owned parts

| Part | Goes next to | Reason |
| --- | --- | --- |
| Switching converter input capacitor | VIN and power-ground pins, same layer, no via in the loop | It closes the loop with the fastest current change; its area sets ringing and emissions |
| Decoupling capacitor | Its own supply pin, with its ground via at the capacitor pad | Loop inductance, most of it in vias and connections, limits the capacitor's effect |
| Crystal and load capacitors | The oscillator pins; nothing else routed under or beside them | The circuit is high-impedance; stray capacitance shifts frequency and noise couples in |
| Feedback divider | The FB pin; the long trace runs from the output to the divider | FB is high-impedance and noise-sensitive; the output side is not |
| Series termination resistor | The driving pin | It matches the source to the line; placed elsewhere it does not |
| ESD protection, connector filter | The connector, as the first part on the net | A surge must reach the clamp before it reaches anything else |
| Current-sense resistor | Its amplifier, with Kelvin traces from the inner pad edges | The sense traces must not carry load current |
| Pull-up, pull-down, strap | The pin it biases, unless the datasheet says otherwise | Short stubs and an obvious owner |

The device datasheet's layout example overrides this table where they differ.
Read [electrical layout](electrical-layout.md) for the reasons and numbers.
A layout example's footprints are part of the layout: before copying its
placement, compare its land patterns with the library's. A layout agent
found that with KiCad's stock 0402 land, the RP2350's switch node would pass
0.1 mm from the pads of its input and output capacitors in the recommended
placement; Raspberry Pi's minimal board uses a narrower, wider-spaced 0402
land for those two parts.

At a fine-pitch side, 0.4 to 0.5 mm, placing capacitors pin by pin collides
wherever two supply pins sit side by side: one layout agent's first pass had
27 overlaps. Place a column of capacitors along the side instead, at their
own pitch of about 1.6 mm for 0603, facing the pin row, and fan the supply
pins out to them. A bulk capacitor goes behind the one at its pin, away from
the package: `beside("C5", "C4", away_from="U1")`.

Vias under a package body for its supply pins can box in the ground pins
between them, so that the pour under the body cannot reach those pins. It
shows only after the fill, as unconnected items. Put the supply pins' vias
at their capacitors, or give each boxed-in ground pin its own via.

## Arrangement defaults

These defaults make a group readable, regular to route and easy to inspect.
Electrical function wins over tidiness: a decoupling capacitor rotated to
shorten its loop is correct. The rule is the same as for track widths: no
unexplained difference.

- Parts of the same type in one group share one rotation. Polarized parts in
  one group point the same way.
- Parts that form a row share one coordinate exactly and use an even pitch.
  An offset of a few tenths of a millimetre is never intended.
- Footprint origins sit on a common placement grid, chosen per board, for
  example 0.25 or 0.5 mm for small parts and 1.27 or 2.54 mm for through-hole
  headers. Record the choice in the project notes.
- Repeated channels use identical relative placement.
- Density is even unless a keepout or mechanical constraint explains a gap. A
  cramped cluster beside empty board is a placement finding.
- Two parts with a multi-pin interface face each other, so that their ratsnest
  lines run parallel without crossing.

## Placement review

Run this review before routing and after any placement change. The
[PCB linter](pcb-lint.md) measures pin ownership, protection order,
alignment, rotation, stranded parts and ratsnest crossings; the other rows
need inspection. Record the measured values in the project notes. A
screenshot alone does not pass it.

| Check | Measure | Accept |
| --- | --- | --- |
| Pin ownership | Distance from each pin-owned part to its pin, and whether another part sits closer | The owner is the nearest part to its pin, with nothing placed between them |
| Ratsnest crossings | Crossings within each block and between blocks | Near zero within a block; each remaining crossing has a stated reason |
| Bundle order | Bundles that `pcb_layout.py --unrouted` names as reversed: pins that leave a package away from their connector wrap round it and arrive in reverse order | None, or a stated layer plan for their crossings; fix it by turning or mirroring a part, or by swapping interchangeable pins while the schematic is open |
| Ratsnest length | Total length, and per block; compare before and after each change, or between [candidates](layout-scripts.md#comparing-candidates) | No part whose only connections are long lines |
| Signal flow | Positions of the parts of each chain along its flow axis | They progress in one direction, without doubling back |
| Rotation and alignment | Rotations per part type within a group; near-miss alignments | One rotation per type, or a reason; no row offset of a few tenths of a millimetre |
| Routing channels | Trial routes of the critical nets | They route without detours or extra vias |
| Isolation | Sensitive parts near noisy loops; foreign nets inside a partition | None |
| Mechanical | 3D view, courtyard DRC, connector mating direction | Clear, with evidence |

## Basis

The order of work and the pin-owned parts table follow device datasheets,
[TI SLVA680A](https://www.ti.com/lit/an/slva680a/slva680a.pdf) for ESD placement, TI and
ADI converter layout notes, and placement guides from
[Altium](https://resources.altium.com/p/where-do-they-all-go-pcb-layout-component-placement-guidelines)
and [JLCPCB](https://jlcpcb.com/blog/pcb-component-placement-guide-2026).
The arrangement defaults are common practice without a single primary source.
The review thresholds are project defaults, not industry limits.
