# Electrical layout rules

These rules cover boards of two, four and occasionally six layers with
microcontrollers, USB, sensors, small converters and drivers of a few amperes.
Each rule says why it exists and how to check it. Numbers are starting values:
calculate the value for the actual stackup, current and part, and record the
calculation. The device datasheet's layout guidance overrides a general rule.

## Reference planes and return paths

Current returns to its source. At high frequencies the return current flows in
the reference copper directly under the trace. Anything that forces it to
detour enlarges the loop, which raises emissions, crosstalk and inductance.
This is the rule with the strongest evidence and the largest effect on small
boards.

| Rule | Check |
| --- | --- |
| Every signal with fast edges has continuous reference copper under its whole length | View the signal layer together with its reference layer after a fresh zone fill |
| No trace crosses a gap, slot or split in its reference | Same view; also look for long slots cut by traces on a 2-layer ground layer |
| When a signal changes layers and its reference changes from one ground layer to another, a ground via sits next to the signal via | Inspect each layer change of fast nets |
| When the reference changes between ground and a power plane, a decoupling capacitor near the via or a change of route provides the return | Same |
| A row of vias or through-hole pins does not merge its antipads into a slot in the plane | Inner-layer view with the plane filled |

**Stitching does not mend a crossing.** Ground vias on both sides of a gap
join the layers, but the return current under the trace still has to go
around the gap. Change the route instead: take the crossing net to another
layer for the few millimetres of the crossing, with a ground via at each
layer change, or move the track that cuts the reference. On one 4-layer
board, a clock that had to pass another clock's inner-layer run hopped to the
top layer under an inductor body and back.

**Stackups.**

- **2 layers:** parts and most signals on top. Keep the bottom as unbroken
  ground as far as possible; route bottom traces as short hops. Stitch top
  ground pour to the bottom with vias, especially at pour edges and near
  ground pins. A ground pour on both sides helps, but it is not a plane;
  long bottom traces cut it into pieces.
- **4 layers:** signal, ground, power, signal is the default. Ground on layer 2
  sits directly under the component side, with a thin dielectric in common
  stackups. Signal, ground, ground, signal with power poured on the outer
  layers is an alternative when no power plane is needed.
- **6 layers:** every signal layer is adjacent to a plane, for example signal,
  ground, signal, power, ground, signal. Route adjacent signal layers in
  orthogonal directions.

**Ground partitions, not splits.** Use one ground. Separate analog and digital
circuits by placement, and keep digital traces out of the analog region. Connect
the AGND and DGND pins of a converter to the same ground at the converter; the
pin names describe the inside of the chip
([ADI MT-031](https://www.analog.com/media/en/training-seminars/tutorials/MT-031.pdf)).
Split a plane only for galvanic isolation. Then only the isolating parts cross
the gap.

## Fast signals

Treat a trace as a transmission line when it is longer than about
`rise time / (6 × delay per length)`. On FR-4 the delay is about 6 to 7 ps/mm.
A 1 ns edge gives a critical length of about 25 mm; a 5 ns edge about 125 mm.
Below that length, topology and termination matter little. Look up the rise
time of the driver, not the clock frequency.

- **Series termination:** put the resistor at the driving pin. A start value
  of 22 to 47 Ω is common for clocks and fast SPI; size it so that driver
  resistance plus resistor is near the trace impedance.
- **Controlled impedance:** calculate width and gap for the actual stackup with
  KiCad's calculator or the fabricator's calculator. The result depends strongly
  on the dielectric height: a 90 Ω pair on a 1.6 mm 2-layer board is several
  times wider than on a 4-layer board with a 0.2 mm prepreg. Do not reuse
  dimensions from another stackup.
- **USB:** full speed (12 Mbit/s) is forgiving. High speed (480 Mbit/s) needs
  a 90 Ω differential pair, matched lengths, no stubs, no test points on the
  lines and an unbroken reference. Keep the pair short on 2-layer boards.
- **Crystals:** the crystal and its load capacitors sit at the oscillator pins
  with short traces, over unbroken ground, with no other signal under or beside
  them. Include the board's stray capacitance in the load-capacitor calculation.

## Decoupling

A decoupling capacitor works through the loop from its pad to the supply pin
and back through ground. Most of that loop's inductance is in the vias and
connections, not in the capacitor.

- Put the ground and supply vias at the capacitor pads, close together. Do not
  share a via between capacitors.
- Keep the trace from capacitor to pin short and wide.
- On 2 layers, connect the capacitor ground straight to the IC ground pin or
  its local pour, not through a distant via.
- On 4 layers with ground on layer 2, via straight into the plane. Here via
  geometry matters more than a millimetre of distance
  ([Altium](https://resources.altium.com/p/when-does-decoupling-capacitor-location-matter-pcb)).
- Prefer the same side as the IC. Bottom-side placement lengthens the loop by
  the board thickness; use it when density requires and say so.
- "Smallest value closest" matters when packages differ. With equal packages,
  the loop geometry decides.

## Power and current

Size a power trace from its current, the allowed temperature rise, the copper
thickness and the layer. Use an IPC-2152-based calculator where available;
KiCad's built-in calculator uses IPC-2221. Inner layers carry much less current
for the same width, and inner copper is often thinner.

Approximate IPC-2221 minimum widths for **1 oz outer copper**:

| Temperature rise | 1 A | 2 A | 3 A | 5 A |
| --- | --- | --- | --- | --- |
| 10 °C | 0.30 mm | 0.78 mm | 1.37 mm | 2.77 mm |
| 20 °C | 0.20 mm | 0.51 mm | 0.90 mm | 1.82 mm |

These come from `I = 0.048 × ΔT^0.44 × A^0.725` (A in mil²). An inner layer of
the same copper needs about 2.6 times the width. IPC-2152 gives different,
usually smaller, results when a plane is nearby.

- **Voltage drop:** 1 oz copper has about 0.5 mΩ per square. Check long runs
  against the load's tolerance.
- **Vias:** current capacity per via depends on drill, plating and allowed rise.
  TI documents give values from 0.2 A ([AN-1149](https://www.ti.com/lit/pdf/snva021))
  to 1 A ([SLVA773](https://www.ti.com/lit/an/slva773/slva773.pdf)) per via.
  Use at least two vias at every power layer change and calculate above 1 A.
- **Pours:** check the narrowest neck of a power pour against the width table.
  A pour is only as wide as its narrowest point.
- **Thermal reliefs** help soldering; use them on through-hole pins and
  hand-soldered pads. Connect thermal pads and high-current reflow pads solidly.
  Check that relief spokes carry the pad's current. As a default policy, join
  capacitors and resistors through reliefs, so that both pads of a small part
  heat alike, and join IC pins, exposed pads, power inductors and power diodes
  solid. Encode it as the starter file's `zone_connection` rule, not pad by
  pad, and decide it before the pours are drawn.

## Switching converters

Follow the datasheet's layout example first; it was drawn for that part.

- **Hot loop:** find the loop with switched current. In a buck it runs through
  the input capacitor and both switches; in a boost through the output capacitor
  and both switches. Make it small, on one layer, without vias
  ([SLVA773](https://www.ti.com/lit/an/slva773/slva773.pdf)).
- **Switch node:** only the copper area its current needs. Nothing sensitive
  next to it or under it. On multilayer boards, follow the datasheet on whether
  to cut planes under it.
- **Feedback:** divider at the FB pin. Keep the sense trace away from the
  inductor and switch node; distance from noise matters more than trace width
  ([AN-1149](https://www.ti.com/lit/pdf/snva021)).
- **Ground:** signal ground (feedback divider, soft-start, compensation) joins
  power ground at one point near the IC's ground pin. Power current does not
  flow through signal ground.
- **Inductor:** shielded types radiate less than open-core ones.

## Thermal design

- Estimate junction temperature as `Tj = Ta + P × θJA`. The datasheet θJA comes
  from a standard test board, often with four layers. A small 2-layer board is
  usually worse. An LDO dissipates `(Vin − Vout) × I`; a converter
  `Pout × (1/η − 1)`.
- Spread heat into copper on both sides, joined by vias. For an exposed pad, use
  the datasheet's via pattern. Without one, a 1.0 to 1.2 mm grid of 0.3 mm vias
  is a common start.
- Vias inside a soldered pad must be tented, plugged or filled, or they wick
  solder away from the joint. Split the paste opening of a large exposed pad
  into windows; follow the datasheet's coverage.

## Connectors, ESD and emissions

- **ESD order:** the signal runs from the connector pad to the TVS pad first,
  then to the protected circuit. Place the TVS as close to the connector as the
  rules allow, without a stub or a via between them. Give its ground a short,
  wide path with several vias. Keep the protected IC well away from the TVS
  ([TI SLVA680A](https://www.ti.com/lit/an/slva680a/slva680a.pdf)).
- **Filters** for lines that leave the board go at the connector.
- **Board edges:** keep clocks and fast edges away from board edges and from
  I/O connectors, and route them over unbroken ground.
- **Shields:** connect a connector shell to chassis ground in a metal enclosure,
  otherwise to board ground near the connector. An RC or a single connection
  point is a project decision; record it.
- **Via fences and guard traces** are for RF lines and antennas. A guard trace
  helps only when grounded with vias along its length; an unstitched one can
  make coupling worse.

## High-impedance and low-leakage nodes

Electrometer inputs, integrators and reference nodes whose leakage budget is
in pA need guarding. The [ADA4530-1 data sheet](https://www.analog.com/media/en/technical-documentation/data-sheets/ada4530-1.pdf)
(Layout guidelines) describes the structures:

- **Guard ring:** copper at the node's potential, driven from a low-impedance
  source such as the amplifier's guard buffer, that completely surrounds the
  high-impedance node from the sensor connection to the pin, passives on the
  node included. The solder mask is removed from the node and the ring, so
  that the ring meets every surface leakage path; no silkscreen there. A
  0.38 mm gap between node and ring is enough; a wider one exposes more
  insulation, which collects charge.
- **Guard plane:** a copper area at guard potential directly below the node,
  joined to the ring by vias.
- **Via fence:** vias round the whole ring to the guard plane, which guard the
  leakage paths through the laminate.

Assign the nodes to a `Quiet` net class and enable the starter file's
"Quiet node spacing" rule, which keeps foreign copper 0.5 mm away while the
guard nets may come closer. Package pitch decides the spacing between pins,
so the rule exempts pad pairs and escapes inside an IC courtyard: guarding
starts where the escape leaves the courtyard. Draw a ring as tracks with
`track(..., bare=True)`, which opens the mask over the track itself. A mask
opening drawn as a separate shape on `F.Mask` has no net, and DRC reports
solder mask bridges across it.

## Mains and high voltage

When a board carries mains or other hazardous voltages, take clearance and
creepage from the applicable safety standard, such as IEC 62368-1 or
IEC 61010-1, with its pollution degree and overvoltage category. Record the
source and values. Assign those nets to a dedicated net class with clearance
and creepage rules (see [KiCad rules](kicad-rules.md)). Slots in the board can
lengthen creepage paths. Mark the hazardous area on the silkscreen.

## Overstated rules

| Rule | Verdict |
| --- | --- |
| 20H: pull the power plane back from the ground plane edge | It shifts resonances rather than removing them; do not apply it by default |
| 3W: space traces three widths apart | A starting point for parallel fast runs; a close reference plane reduces crosstalk more |
| Avoid 90° corners | Electrically negligible below multi-GHz. Use 45° as a cheap habit; do not reroute for it |
| Acid traps | A problem of old etching processes; still avoid very acute copper slivers |
| Split analog and digital ground | Usually harmful; partition instead |
| Ground islands shield | An unconnected island is an antenna; remove it or stitch it |
| Guard traces always help | Only when stitched to ground along their length |

The verdicts follow [Altium's review of layout rules of thumb](https://resources.altium.com/p/great-pcb-layout-rules-thumb-debate-rages)
and the ADI note above. The others are common engineering judgement.
