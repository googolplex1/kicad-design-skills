# Completion checks for schematic creation

Use these while building, not just as a disclaimer at delivery. Keep a compact
record in existing project notes: check, result, evidence, unresolved issue.
Separate pass, fail, and not checked. A successful export or clean ERC is only
one result. No numeric score or prescribed number of assertions replaces these
checks. Resolve correctable failures before calling the requested work complete.

## What must be demonstrated

| Check | Evidence needed | Failure that requires more work |
| --- | --- | --- |
| Project fit | One recorded project brief; selected architecture/packages respect hard constraints and apply the stated priorities; consequential exceptions are resolved | Silent package/process conflict, assumed preference presented as a requirement, unnecessary repeated preference questions |
| Requested circuit | Each requested function has connected circuitry and its required support, or an explicitly chosen module owns that support | Empty sheet, placeholder IC, missing power/reference/interface implementation |
| Package identity | Exact physical identifiers and functions match the sourced map; needed units are placed; native exports preserve pin mapping | Physical pins missing from the symbol/instance map (hiding is not omission), invented grouped identifiers, correct count with wrong numbers |
| Intended connectivity | Native exported nets match independently stated required connections **and separations**, including sheet boundaries | Wrong feedback, swapped interface, shorted domains, unconnected required pin hidden by a flag |
| Electrical prerequisites | Exact-part supply, support-component, logic-level and startup requirements are reconciled with the actual circuit | Known required circuit absent, operation depends on an enable/reset path that cannot work |
| ERC | Native hierarchy-wide report; disposition for each remaining finding and deliberate suppression | Unexplained errors, indiscriminate passive pin types or power flags used to conceal missing circuitry |
| Reading and layout | Final root and every sheet inspected at overview and readable detail scale | Unconnected overview boxes, hidden local topology, illegible pins/fields, missing bypass ownership |
| Board-to-board connections | For several boards: each harness table agrees with both boards' exported nets, in every variant that can be connected | Pin order reversed at one end, two drivers on one line in some variant, a plug that fits a port it can damage |
| Delivery | Project and local libraries open with portable references; actual checks and remaining engineering limits are recorded | Claiming a concept is an implemented schematic, or claiming measured/validated performance without evidence |

The circuit-requirement check is proportional to the parts and requested scope,
not an unsolicited full production audit. For a powered mixed-signal prototype,
consider the actual supply sources and loads, input/common-mode limits, reference
network, level translation, boot/reset, clock, and data-path bandwidth. Check
power-off, startup and shutdown where they affect device limits or operation.
Distinguish a calculated or datasheet-based choice from a bench measurement still
needed. A warning note does not substitute for an implementable required circuit.

Some prerequisites are easy to miss because the nominal circuit works without
them. Each applies only where the design has the feature in question:

- **Unconfigured logic:** for a control input driven by programmable logic,
  establish its level while that logic is in reset, unprogrammed or asleep.
  Compare the driver's documented pin state with any pull inside the receiver.
  Add a hardware default where an undefined level matters; otherwise record
  why it does not.
- **Retained state:** where one supply can be removed while another remains,
  identify what must stay powered to keep state and what the manufacturer says
  about restarting the part. See [component selection](component-selection.md)
  for the connected paths of a switched supply.
- **Combined limits:** some limits belong to a combination of parts, not to one
  pin, such as total gain, signal level, load or timing across a module
  boundary. Check the combination against the receiving part's stated limit.
- **Reference-circuit departures:** a departure from the manufacturer's
  reference circuit is a design decision. Check it against the limits that
  circuit relies on and record the reason. Resemblance to the reference is not
  evidence that the changed circuit behaves the same.
- **Hardware or firmware:** where a default or idle state can come from a
  component or from firmware, decide which during schematic work and record
  it. A part that is decided after layout may no longer fit.
- **Stopped clock or ramp:** where a clock, oscillation or ramp can stop,
  find the DC state it stops in, in either direction, and compute the
  sustained power in each part and the logic levels that result. A resistor
  sized for brief pulses can overheat when the ramp stops at full supply:
  17 V across 1 kΩ is 289 mW.
- **Driver off, receiver on:** where a driving part can be unpowered while
  its receiver is powered, compare the driver's leakage allowance with the
  pull that is meant to set the level, and compute the logic margin. Weak
  internal pulls of a few megohms may not win. Repeat for every source that
  stays connected while a rail collapses.

Footprints, firmware, PCB layout, simulations and hardware qualification may
remain outside a schematic-only brief. State their status without treating them
as either completed work or permission to omit schematic essentials.

When a circuit is simulated, a passing run can still miss the failure that
matters. ERC catches none of these:

- **Coupled loops:** for analog loops that act on each other, such as two
  tracking supply rails, check how they move together as well as apart. Good
  bypassing between the rails does not stop both from oscillating together.
- **Sampled paths:** check the value at the actual sampling instant, after
  different preceding states, such as alternating and repeated switch
  histories, not after one steady pattern.
- **Numerical results:** reject a DC solution the real circuit cannot reach,
  and repeat a run with a smaller timestep before reporting a peak value.

When component selection is in scope, apply [component selection](component-selection.md):
justify added circuitry and cost-sensitive choices, distinguish exact-MPN from
specification requirements, and keep operating estimates, maxima and margins
separate. A sourced or order-ready BOM needs current evidence for exact variants
and availability; a provisional schematic BOM must identify what is unverified.
Carry the project brief and unresolved choices into any requested PCB handoff.

## Package identity check

Collect the expected map from the exact manufacturer's package/pin table before
or independently of generating the symbol. Include a source URL or local source
identifier with revision and table/page. Do not derive the expected map from the
schematic, generated inventory, or the same list used only as a drawing shortcut.
An extracted manufacturer table may be reused as a design input, but comparing
against it is not an independent audit of the extraction itself.

Example expected-map JSON (illustrative three-pin device):

```json
{
  "part": "ExamplePart-3",
  "package": "Example three-pin package",
  "source": "Manufacturer datasheet, Rev A, Table 2, page 4",
  "pins": [
    {"number": "1", "name": "VIN"},
    {"number": "2", "name": "GND"},
    {"number": "3", "name": "VOUT", "aliases": ["OUT"]}
  ]
}
```

With KiCad alone, compare against the native netlist of the whole project,
exported from its root, using actual absolute paths:

```text
kicad-cli sch export netlist --format kicadxml -o <net.xml> <root.kicad_sch>
python <skill>/scripts/check_pinmap.py <expected.json> <net.xml> --ref U8 --footprint <footprint.kicad_mod>
```

It compares the map with three views of the part that can disagree: the
library symbol's pins, the part's pins per unit, and the net each pin is on.
A pin can be present in the first two and still have nothing attached. The
report fails on pins that are missing or misnamed in any view, pins with
nothing attached and no no-connect mark, pins on no net at all (usually a
unit never placed), and no-connect pins that sit on a net. Pins with a
no-connect mark are listed under `marked_unused` for review against the
design. An unnamed pin reads as `~`; accept it with `"aliases": ["~"]`.
`--footprint` compares the numbered pads with the pins and lists pads that
share a number, such as a tab, and unnumbered pads such as paste openings.

With `kicad-tool`, query the library symbol instead:

```text
kicad-tool sch query lib-symbol <sheet.kicad_sch> <Library:Part> --format json
python <skill>/scripts/check_pinmap.py <expected.json> <query-result.json> --output <report.json>
```

Save the query's JSON output to `query-result.json`; it must contain `found: true`
and a `pins` array. Names are compared exactly except for explicit reviewed
aliases. Keep aliases about equivalent pin functions, not the intended net or
an operating voltage. Pin types and NC/DNC connection rules need their own
review: the helper deliberately does not infer these from a name.

The helper requires one record per physical identifier. If a supported native
stack is returned unexpanded, obtain its expanded identities using supported
tool/netlist operations. Do not reinterpret arbitrary slash-separated text as
a valid stack. Repeated records must be reconciled with the tool's handling of
common units or alternate graphics before running the check; never delete a
real pin just to make a duplicate report disappear.

This check proves agreement with the supplied map, not the map's authenticity,
completeness, correct pin types, footprint mapping, or electrical operation.
Cross-check the source table and exact variant. Then inspect native exported
pin-to-net membership, including hidden stacked pins and intentionally unused
pins. An intentionally unconnected pin may have no assigned net or net-member
entry, depending on export format: verify its identity in the full symbol/instance
map and its unconnected disposition in native export/ERC. Do not require it to
join a net just to satisfy a pin count. For schematic-only work, track
unassigned/unverified footprints separately.

Matching pad numbers do not check a footprint's geometry. Two versions of a
connector can have the same pads, shield legs included, with the legs 15.8 mm
apart in one and 16.0 mm in the other. For connectors, marked inductors and
parts with nonstandard lands, compare one or two dimensions specific to the
package, and its orientation mark, against the manufacturer's drawing. Record
each footprint's status: not assigned, pad numbers match, or geometry checked
against a named drawing. "Pad numbers match, geometry provisional" is a valid
status to hand on to PCB work.

## Connectivity independent of the generator

Derive a small set of meaningful expectations from device requirements and
circuit intent. Include required membership and forbidden merges: e.g. both
sides of a differential path, an op-amp feedback node, an internal regulator
output versus an external rail, and both ends of a cross-sheet interface.
Check the native exported netlist. Expectations copied automatically from the
same drawing recipe only test serialization and cannot expose a design omission.

For shared or stacked supply pins, reconcile physical pin groups with bypass
ownership. One visible supply pin must not erase required per-pin bypassing.

Where the manufacturer asks for a particular capacitor at one pin, such as a
separate capacitor at a core supply pin far from the regulator, record for
that pin the part that serves it, its effective value at its bias voltage and
where it must sit. Say whether the datasheet requires it or only recommends
it. Capacitors on one net can have different jobs: a regulator's input, its
output and that distant pin. After export, check that each recorded
designator is still on the rail the record names, so that renumbering cannot
quietly move a job to another part.

Read any firmware startup note against the actual enable, reset and translator
connections; ensure the stated controls can act in the states described.

Remove superseded drawing leftovers once their replacement is connected. A
no-connect marker explains an intentionally unused pin; it is not a substitute
for finishing or removing an abandoned resistor, capacitor or inductor. Retain
optional/DNP circuits only when their connections and purpose are explicit.

## Board-to-board connections

A netlist only covers one board, so an error between boards passes every
single-board check. Define each cable or board-to-board connector in a harness
table before drawing either end, pin by pin:

| Pin | Signal | Driven by | Rail and return | While one side is off or unconfigured | Note |
| --- | --- | --- | --- | --- | --- |
| 1 | +12V | Supply | Return on pin 2 | Absent | 300 mA maximum |
| 2 | GND | | | | Analog return |
| 3 | DRIVE | Main | ±12 V, return on pin 2 | Main's pull-down holds it at 0 V | |
| 4 | REF_N | Main, or the sensor in version B | ±12 V, return on pin 2 | Undriven | Never both drivers: version B leaves out main's R9 |
| 5 | | | | | Unused, unconnected on both boards |

Then check, from each board's exported netlist rather than from matching
label names:

- **Both ends:** each pin of each end is on the net the table names, counted
  in the same direction on both connectors unless the table says otherwise.
- **Returns:** each signal's return contact is the one the table names; an
  analog and a digital return swapped at one end still look connected.
- **Variants:** for every combination of boards and population variants that
  can be connected, no line has two drivers, and every line has the source it
  needs. Two boards that each fit a driver for the same line pass both
  single-board checks.
- **States:** what each line does while one side is unpowered or its logic is
  unconfigured: back-powering through protection diodes, and an unpowered
  driver's leakage against the receiver's pull.
- **Physical fit:** group the ports by pitch, contact count and key. For each
  port that accepts another port's plug, check the result of plugging in the
  wrong cable, the right cable reversed, and either cable shifted by one pin.
  Where that can damage a board, such as a power cable that also fits a debug
  header and puts its supply on a 3.3 V rail, specify distinct keys, different
  contact counts or soldered leads, and record the choice.

## Visual acceptance questions

Inspect the final saved output, not an earlier preview. For each sheet, identify
the region checked and any correction made; no screenshot collage is required.

- Can the root explain the main signal/control interfaces and which sheets
  consume the generated rails, without opening every child? Named boxes alone
  are insufficient.
- Can a reader recognize the analog path, feedback/filter networks, regulator
  energy and feedback paths, and crystal circuit without reconstructing a list
  of net names? Labels on a continuous wire are fine.
- Does each separated bypass group identify its IC and supply-pin group, with
  exceptional values visibly assigned?
- At readable detail scale, do labels, pin numbers, reference/value fields and
  notes remain distinct from unrelated wires, symbols and each other? Check the
  dense IC, power stage, connectors, and title-block area explicitly.
- Do label anchors remain connected while their lettering stays clear of wires,
  including left/right and vertical stubs? For outlined terminal labels, does
  the arriving wire meet the near-side electrical anchor without traversing the
  body? Check local-label text justification separately from anchor orientation.
- Are basic parts recognizable stock symbols or justified adaptations, with
  passives oriented by role and fields clear of their bodies and terminals?
  Are ordinary grounds dedicated symbols below the circuit, pointing downward?
- Does each local pull resistor join its IC node by a wire, without overlapping
  labels standing in for the connection? Inspect at least one vertical return
  as well as left/right signal labels.
- Are permanently unconnected pins individually hidden and unstacked, with
  their physical identities retained, without inflating the IC body?
- For new/adapted symbols, are the applicable [KLC rules and project exceptions](klc-profile.md)
  satisfied? Check simple functional interiors, endpoint positions, pin grid,
  fields, electrical types, units and target-version stack support. This is a
  selected-rule review, not certification of complete KLC compliance.
- Is A3 sufficient after sensible symbol sizing and block placement? Does the
  chosen page give every local circuit room and a clear reading order? A larger
  sheet or large blank area cannot excuse a cramped corner elsewhere.

Fix failures by repositioning, resizing or repartitioning the relevant circuit
and symbol. Recheck connectivity after moving pins or wires. An unavailable
collision scorer does not waive these visual checks.
