# PCB linter rules

What each rule of the [PCB linter](pcb-lint.md) reports, how the rules decide
and what they leave to DRC and inspection. Look a rule up here when its
finding needs explaining. Running the linter, the stages, the stored set and
recording a reason are in [PCB linter and check command](pcb-lint.md).

## Rules

| Code | Category | Reports | Typical fix |
| --- | --- | --- | --- |
| PL001 | electrical | A decoupling capacitor or crystal whose pad gap to its IC pin exceeds the limit, or with another part in between; an IC supply pin with no decoupling capacitor within the limit | Move the part to its pin; if it serves something else, record that |
| PL002 | readability | Two parts of one footprint type that are out of line by a small offset (info by default) | Align them exactly |
| PL003 | readability | Neighbouring parts of one type with different rotations (info by default) | Use one rotation, or record why connectivity needs another |
| PL004 | electrical | A passive or diode far from every part it connects to | Move it to the end of the connection it serves, such as a series resistor to its driver |
| PL005 | electrical | A part on a connector net that sits nearer the connector pin than the protection part | Make the protection part the first part on the net |
| PL006 | electrical | A decoupling capacitor on the other side of the board from its IC | Move it to the IC's side, or record why it cannot go there |
| RT001 | readability | A width change inside a run, other than a short neck-down into a pad, via or branch, a wider entry of at most 1 mm into a pad or via, or an escape that widens within 0.5 mm of the courtyard edge of the IC it leaves | Use one width for the run, or record the reason for the transition |
| RT002 | readability | A two-pad connection routed much longer than the direct distance | Reroute, or move the parts |
| RT003 | readability | S-shaped jogs and hairpins at least half a track width long, and acute corners | Straighten the piece |
| RT004 | electrical | A fast track that runs along a gap in its reference copper, crosses a gap the return current must detour around, or changes reference net | Reroute over unbroken reference copper |
| RT005 | electrical | A fast via that changes the reference layer with no ground via within reach; over a power plane, a capacitor to ground also passes | Add a ground via next to the signal via |
| RT006 | readability | A right-angle corner on a signal net (info) | Use two 45° bends when you next touch the route; do not reroute for it alone |
| RT007 | electrical | A fast track near the board edge | Move it inward, over reference copper |
| RT008 | electrical | A decoupling capacitor whose ground pad has no ground via nearby, no ground pour and no direct track to its IC's ground pin | Add a ground via at the capacitor pad |
| RT009 | readability | A straight track piece of at least `off_angle_mm` that runs off the 0, 45 and 90 degree directions, unless it stays inside a pad or follows a part turned off those directions (info by default) | Redraw the piece as straight and 45-degree pieces; the layout helper's `track()` does this by default |
| PW001 | electrical | A wide supply track that changes layer through a single via (info by default) | Use at least two vias, more where the current needs them |
| MF001 | manufacturing | A small passive whose pads are connected unequally: one in a solid pour, or tracks of very different widths | Use a thermal relief, or matching track widths at the pads |
| MF002 | manufacturing | An Edge.Cuts outline that is not closed, with a gap or a loose line | Close the outline; draw a slot as a closed shape of the slot's width |
| MF003 | manufacturing | A part in the bill of materials without a shown 3D model, or whose model file KiCad cannot find; mounting holes, net ties, test points, fiducials and solder jumpers need none. Runs from the routing stage on | Assign the library's model, or make one; see [custom footprints](layout-scripts.md#custom-footprints) |
| MK001 | readability | A hidden reference designator, except on mounting holes, net ties and shield cans | Show it, or record the project's marking decision as an ignore |
| MK002 | readability | A shown designator on the other side from its part, or far from it or clearly nearer another part although there is room beside it (info by default) | Move it beside its part |
| TP001 | manufacturing | A signal test point with no ground test point or ground connector pin within reach | Add a ground probe point nearby |
| TP002 | manufacturing | A test pad smaller than a probe tip needs | Use a pad of about 1 mm |
| MH001 | manufacturing | A board without mounting holes (info) | Record how the board is held |
| LN001 | linter | A footprint `pcblint` field without known rule codes or a reason | Correct the field |
| LN002 | linter | A footprint `pcblint` field that suppresses nothing (info) | Remove it |
| LN003 | linter | Most IC pads without pin types, so PL001 falls back to net names (info) | Update the PCB from the schematic |

Rules marked "info by default" report their findings as info, because in
a labelled sample of corpus findings fewer than 80 % of theirs were worth a
look; the repository's [precision notes](../../docs/pcb-lint-precision.md)
have the numbers. A project can raise one back to a warning, or lower
another rule to info, in its config:

```toml
[severity]
PL002 = "warning"   # this project aligns every passive row exactly
```

Electrical findings affect how the circuit works, manufacturing findings
affect fabrication, assembly and test, and readability findings affect how
easily a person can review, assemble and debug the board. Linter findings
concern the lint exceptions themselves.

The ratsnest numbers count lines, total length and crossings, in total and,
at the placement stage or with `--all`, for each block, or for each sheet
on a board without blocks. A block is a named KiCad group, as the
[layout helper](layout-scripts.md#blocks) stores it. A line counts for a
block when both its parts are in it, and for `(between blocks)` otherwise.
The JSON report has both, as `per_block` and `per_sheet`. Compare them
before and after a placement change. Ground nets,
nets with copper zones and nets with many pads are left out, as KiCad mostly
hides their ratsnest once zones are filled.

## How the rules decide

- A capacitor is a decoupling capacitor when one pad is on ground and the
  other is on a supply net. A net counts as a supply by name, by having a
  copper zone, or, for named nets, by carrying two or more capacitors to
  ground. Filter capacitors on signal nets and on nets with KiCad's automatic
  names, such as `Net-(U1A-+)`, are not checked.
- Capacitors on one rail in a row from the pin are judged by the first of the
  row, because only one can sit at the pin. A capacitor joins the row when it
  serves the same pin with its pad within reach of a member's pad, or when
  its courtyard box lies within `partner_gap_mm` of a member's, as a 1 µF
  standing behind the 100 nF at the pin does. A supply pin that is left
  without a capacitor of its own is still reported from the pin's side.
- PL001 also checks from the pin's side: every supply pin of an IC needs a
  capacitor to ground on its net within `decoupling_max_mm`. A supply pin is
  a pin of type power input; an input pin tied to a supply, such as an
  enable, is not. Where pads have no pin type, every IC pad on a supply net
  counts, and LN003 says so once when most IC pads lack them. A pin already
  named by a finding about its nearest capacitor is not reported again, and
  a net without any capacitor to ground is skipped. Findings are combined
  for each IC and net. When the nearest capacitor on the net is farther
  than `unowned_mm`, the message says the pin has none of its own: add one
  rather than move a capacitor that serves another part. Each PL001 finding
  names its IC pins, such as `U1.7`, so that an `[[ignore]]` with
  `match = "all"` can accept some pins of a net and keep the others checked;
  see [Accepting a finding](pcb-lint.md#accepting-a-finding).
- A capacitor farther than `unowned_mm` from every IC pin is not judged from
  the capacitor's side.
- A decoupling capacitor is checked against the nearest owner pin on its
  net, of any type: a regulator's output capacitor sits at its feedback
  input.
- A crystal is checked against the nearest owner pin on any of its nets. A
  part with a reference starting with Y that has a supply pin is an
  oscillator; it is not checked as a crystal, and it owns its own
  decoupling capacitor.
- Owners are the parts matching `owner_refs`, by default references starting
  with U, and clock oscillators: parts whose reference starts with Y and that
  have a power input pin. Connectors, card sockets and addressable LEDs with
  power pins are not owners.
- Gaps are measured between pad outlines, not centres.
- Parts in between block only on the same side, or with through-hole pads.
  An enclosure, such as a shield frame whose outline contains other parts,
  never blocks and never counts as the part nearest a designator.
- Designator rules apply to parts in the bill of materials, except mounting
  holes (`mounting_holes`), net ties (`net_ties`) and enclosures such as
  shield cans: they need no designator even when they are listed. When the
  linter looks for room beside a part, an enclosure's pads, such as a shield
  can's wall, take up room.
- A run ends at a pad, a via, a branch or a free end. Track pieces meeting
  elsewhere belong to one run.
- A net is fast when its name matches `fast_nets` or its net class is in
  `fast_netclasses`. The default name pattern catches clocks, USB, QSPI, SDIO,
  SPI data and RF nets; set it for each project.
- The reference of a track is the zone copper on the neighbouring layers in
  the stack: the other side on a 2-layer board, the plane next to it on a
  4-layer board. Points within `launch_mm` of the net's own pads and vias are
  skipped, because the plane has a clearance hole there.
- A layer change keeps its reference when both layers share a neighbouring
  layer, such as F.Cu and In2.Cu around In1.Cu. RT005 checks only changes that
  move the return current to another layer.
- A protection part is found by its value or footprint name (`esd_parts`). A
  connector is found by its reference (`connector_refs`). PL005 measures from
  the connector pad nearest the protection part. A connector whose pins of one
  net meet only in the mating plug, such as USB-C's two VBUS pairs, has an
  entry at each pin group, and a part near the other group is ahead of the
  protection for a strike entering there. Place the protection where the
  groups join, or record why the part may come first, for example a bulk
  capacitor that a strike only charges.
- A designator counts as ambiguous only when another part is nearer than its
  own part by more than `designator_margin_mm`. A designator far from its
  part, or ambiguous, is reported only when it would fit beside the part
  without covering another part, designator, through-hole pad or board
  silkscreen. In a dense group of small passives, placing it away is accepted.
- RT004 judges a gap by the detour around it: the distance across the track
  from the middle of the gap to the nearer end of the gap. Crossing one via
  clearance passes; crossing a long slot does not. Findings are combined for
  each net and layer. Ground vias beside the gap do not clear it, because they
  add no reference copper under the track; move the crossing to another layer
  or move what cuts the reference. See
  [electrical layout](electrical-layout.md#reference-planes-and-return-paths).
- Right angles on supply and ground nets pass; they carry no fast edges.
- Teardrops are zones in KiCad. The linter ignores them, so a teardrop does
  not make a pad look poured or a signal net look like a supply.
- When the Edge.Cuts items do not form closed shapes, KiCad uses a box around
  them as the board, in its 3D view too, and so do the linter's edge rules.
  MF002 reports this; the full check's DRC names each gap as
  `invalid_outline`.

## Thresholds

The thresholds are project defaults, tuned on one 4-layer board with 318
parts and checked against eight hand-routed boards and ten published designs
of 2 to 6 layers. Several are conventions rather than physical limits: `stitch_mm`,
`edge_fast_mm`, `testpoint_ground_mm` and `tombstone_ratio`. Change them in
the project's config when the board's parts, signals or process justify it,
and say why in a comment.

## What it checks and what it leaves to DRC and inspection

Each checkable statement in the skill has one place where it is checked: a
linter rule, a [starter DRC rule](../assets/starter.kicad_dru), or an
inspection step. Statements without a measurable form stay with inspection.

| Statement | Source | Checked by |
| --- | --- | --- |
| A decoupling capacitor sits at its own supply pin | [Placement](placement.md#pin-owned-parts) | PL001 |
| Its ground via is at the capacitor pad | [Placement](placement.md#pin-owned-parts) | RT008 |
| It is on the IC's side of the board | [Electrical layout](electrical-layout.md) | PL006 |
| A crystal sits at its oscillator pins | [Placement](placement.md#pin-owned-parts) | PL001 |
| Nothing foreign is routed under a crystal | [Placement](placement.md#pin-owned-parts) | DRC "Foreign copper out of crystal area" |
| ESD protection is the first part on a connector net | [Placement](placement.md#pin-owned-parts) | PL005 |
| Series parts, pull-ups and straps sit at the pin they serve | [Placement](placement.md#pin-owned-parts) | PL004 for parts far from all connections; inspection for which end |
| Parts of one type share one rotation and align exactly | [Placement review](placement.md#placement-review) | PL002, PL003 |
| Groups are compact and do not cross each other | [Placement review](placement.md#placement-review) | Ratsnest metrics per block or sheet; inspection |
| Signal chains progress along one flow axis | [Placement review](placement.md#placement-review) | Inspection |
| Switching converter hot loop is small, on one layer, with no via | [Placement](placement.md#pin-owned-parts) | Inspection |
| Current-sense resistors use Kelvin traces | [Placement](placement.md#pin-owned-parts) | Inspection |
| Parts stay clear of the board edge | [Manufacturability](manufacturability.md) | DRC "Parts clear of board edge" |
| The board outline is closed | [Manufacturability](manufacturability.md) | MF002; DRC `invalid_outline` |
| The board's support and fixing are decided | [SKILL.md](../SKILL.md) | MH001 |
| One width per run | [SKILL.md](../SKILL.md) | RT001 |
| No kinks, tiny detours or needless direction changes | [SKILL.md](../SKILL.md) | RT002, RT003 |
| Avoid 90° corners where practical | [SKILL.md](../SKILL.md) | RT006, as info |
| Fast signals run over continuous reference copper, without crossing gaps | [Electrical layout](electrical-layout.md) | RT004 |
| A ground via sits next to each layer change that changes the reference | [Electrical layout](electrical-layout.md) | RT005 |
| Clocks and fast edges stay away from board edges | [Electrical layout](electrical-layout.md) | RT007 |
| Power tracks are sized from a calculation | [Electrical layout](electrical-layout.md) | DRC "Power track width" sets the floor; the calculation is manual |
| At least two vias at every power layer change | [Electrical layout](electrical-layout.md) | PW001 |
| Power pours are as wide as their current needs at the narrowest point | [Electrical layout](electrical-layout.md) | DRC "Power pour neck" on outer layers; inner planes by inspection |
| Quiet, high-impedance nodes keep foreign copper away and are guarded | [Electrical layout](electrical-layout.md#high-impedance-and-low-leakage-nodes) | DRC "Quiet node spacing", when enabled; the guard ring by inspection |
| USB pairs keep their calculated geometry | [Electrical layout](electrical-layout.md) | DRC "USB pair geometry" |
| Vias are plain through vias of the default size | [Manufacturability](manufacturability.md) | DRC "Through vias only" |
| Vias stay out of and clear of small SMD pads | [Manufacturability](manufacturability.md) | DRC "Via clear of small SMD pads" |
| Small passives see equal heating at both pads | [Manufacturability](manufacturability.md) | MF001 |
| Mains and HV clearance | [Electrical layout](electrical-layout.md) | DRC "HV clearance"; creepage by inspection, as the DRC creepage check is slow |
| Reference designators sit beside their parts, on the same side | [SKILL.md](../SKILL.md) | MK001, MK002 |
| Silkscreen text is large enough to read | [Manufacturability](manufacturability.md) | DRC "Silkscreen text size" |
| Test pads are large enough for a probe | [Manufacturability](manufacturability.md) | TP002 |
| Every probe point has a ground point within reach | [Manufacturability](manufacturability.md) | TP001 |
| Stackup, impedance, termination and thermal design | [Electrical layout](electrical-layout.md) | Calculation and inspection |
