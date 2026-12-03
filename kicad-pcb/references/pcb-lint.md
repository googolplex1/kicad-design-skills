# PCB linter and check command

DRC answers whether a board can be built. The [PCB linter](../scripts/pcb_lint.py)
reports layout patterns that make a board hard to route, read, assemble or
debug, the way a code linter reports style problems that a compiler accepts.
Its placement findings and the ratsnest numbers are the measured part of the
[placement review](placement.md#placement-review). The
[check command](../scripts/pcb_check.py) runs the linter, and DRC beside it,
as the feedback loop during layout.

## The check command

| Check | When | Runs | Typical time |
| --- | --- | --- | --- |
| Quick check | After each placement or routing change | The linter with its [stored set](#the-stored-set) | About 1 s at placement, 1 to 3 s when routed |
| Full check | At the end of a stage and at milestones | The linter, and `kicad-cli pcb drc` with schematic parity beside it | DRC's time: 3 to 12 s on boards of 90 to 550 parts |

```
"C:/Program Files/KiCad/10.0/bin/python.exe" -I kicad-pcb/scripts/pcb_check.py board.kicad_pcb --stage placement
"C:/Program Files/KiCad/10.0/bin/python.exe" -I kicad-pcb/scripts/pcb_check.py board.kicad_pcb --stage placement --strict --full
```

The quick check is the linter: same options, same report, same exit codes.
During a stage, fix what it reports as new. `--full` adds:

- **DRC**, read-only, with zones refilled in memory except at the placement
  stage. What fails depends on the [stage](#stages): schematic parity always;
  at placement, courtyard overlaps, a missing or malformed outline and errors
  that involve the board edge; at
  routing and release, every error and every unconnected item. Other results
  are counted. The digest always lists the checks the project set to ignore
  and its exclusions, and counts exclusions without a reason.
- **The canary check.** If the project has a custom rule file, the check
  copies the board, project and rule file to a temporary folder, appends a
  rule that always fires and runs DRC on the copy. If the rule does not fire,
  KiCad ignored the whole file and the check fails. The result is cached for
  the rule file's content, so the canary runs again only after the file or
  KiCad changes.

The full check exits with 0 when the linter, DRC and the custom rules all
pass, 1 when any of them fails, and 2 on an error such as a missing
`kicad-cli`. It finds `kicad-cli` through `KICAD_CLI`, next to the Python
running it, or on the `PATH`. It never writes the board, project or rule
file; `kicad-cli` does update the project's `.kicad_prl` file of local view
settings. Without an annotated schematic, `kicad-cli` skips the parity test;
the digest then says that parity was not checked.

## Running the linter

The linter needs KiCad's `pcbnew` module, so run it with the Python bundled
with KiCad. On Windows:

```
"C:/Program Files/KiCad/10.0/bin/python.exe" -I kicad-pcb/scripts/pcb_lint.py board.kicad_pcb
```

| Option | Effect |
| --- | --- |
| `--config pcblint.toml` | Thresholds, net and part patterns, rule severities, disabled rules and accepted findings; see the [example](../assets/pcblint.toml) |
| `--stage placement` | Run the rules of one [stage](#stages): `placement`, `routing` (the default) or `release` |
| `--strict` | Fail on every warning, not only on new ones |
| `--select PL001,readability` | Show every finding of these rule codes or categories |
| `--all` | Show every finding, and the ratsnest numbers for each sheet |
| `--format json` | Machine-readable summary, findings with their categories and status, and metrics |
| `--state FILE` | Keep the stored set in this file instead of the user's cache folder |
| `--no-state` | Report every finding, without a stored set |
| `--accept` | Store every current finding as known; see [the stored set](#the-stored-set) |
| `--no-refill` | Use the zone fills saved in the file instead of refilling |

The text report is short by default. Its first line says how many warnings and
info findings are new and how many were fixed since the last run, gives the
totals, and says how many findings lint exceptions, config ignores and
disabled rules suppressed. One line per category follows, with the count of
each rule. Then come the new warnings, the first 20 of them, the fixed
findings, and the ratsnest totals with the number of unrouted connections.
Use `--select` or `--all` to see the rest.

Exit code 0 means nothing new, 1 means new warnings, and 2 means an error:
invalid input, a `pcbnew` module older than KiCad 10, or a bug in the linter.
Without a stored set or with `--strict`, every warning counts. Info findings do not affect
the exit code. The linter reads the saved board, so save it before running. It
refills zones in memory, so zone checks see current copper; it never writes
the board file.

## Stages

The stage says how far the board is, and so which rules can judge it.

| Stage | Runs | Zones |
| --- | --- | --- |
| `placement` | Placement, marking, test-point and mounting rules (PL, MK, TP, MH, LN), and the ratsnest numbers for each sheet | Not refilled, which keeps the run short |
| `routing` | Every rule | Refilled in memory |
| `release` | Every rule, with `--strict` | Refilled in memory |

During a stage, the [stored set](#the-stored-set) is the feedback: fix what is
new after each change. Before calling a stage complete, run it with
`--strict`, for example `--stage placement --strict` before routing starts.
The strict run passes only when every warning of the stage is fixed or has a
[recorded reason](#accepting-a-finding). Fixing placement findings before
routing is cheaper than moving routed parts.

Rules about how a pad is connected, RT008 and MF001, skip pads that have no
copper yet. Those connections show up in the count of unrouted connections
and in DRC.

## The stored set

The linter keeps a stored set of the findings it knows for each board, by
default in the user's cache folder (`%LOCALAPPDATA%\pcblint` on Windows,
`~/.cache/pcblint` elsewhere). It compares every run with that set:

- On the first run for a board, every finding is stored as known, and the run
  passes.
- A finding not in the set is new. It stays new on every run until it is
  fixed, gets a [recorded reason](#accepting-a-finding), or is accepted with
  `--accept`. Running the linter again does not clear it.
- A fixed finding leaves the set. If it comes back, it is new again.
- Findings of rules that did not run, such as routing rules at the placement
  stage or disabled rules, keep their entries. The first routing-stage run of
  a board checked only at placement so far reports its routing findings as
  new.

A finding is identified by its rule and its subjects, the references or the
net and layer it names. Findings with the same rule and subjects are told
apart by position. Renumbering references or renaming a net therefore makes
the affected findings new once.

Use `--accept` only when starting work on an existing board, or with the
user's agreement, never to get past a new finding. The headline always says
how many warnings are known, which are accepted for now and not resolved.
A lasting acceptance needs a recorded reason.

## Rules

| Code | Category | Reports | Typical fix |
| --- | --- | --- | --- |
| PL001 | electrical | A decoupling capacitor or crystal whose pad gap to its IC pin exceeds the limit, or with another part in between; an IC supply pin with no decoupling capacitor within the limit | Move the part to its pin; if it serves something else, record that |
| PL002 | readability | Two parts of one footprint type that are out of line by a small offset (info by default) | Align them exactly |
| PL003 | readability | Neighbouring parts of one type with different rotations (info by default) | Use one rotation, or record why connectivity needs another |
| PL004 | electrical | A passive or diode far from every part it connects to | Move it to the end of the connection it serves, such as a series resistor to its driver |
| PL005 | electrical | A part on a connector net that sits nearer the connector pin than the protection part | Make the protection part the first part on the net |
| PL006 | electrical | A decoupling capacitor on the other side of the board from its IC | Move it to the IC's side, or record why it cannot go there |
| RT001 | readability | A width change inside a run, other than a short neck-down into a pad, via or branch | Use one width for the run, or record the reason for the transition |
| RT002 | readability | A two-pad connection routed much longer than the direct distance | Reroute, or move the parts |
| RT003 | readability | S-shaped jogs and hairpins at least half a track width long, and acute corners | Straighten the piece |
| RT004 | electrical | A fast track that runs along a gap in its reference copper, crosses a gap the return current must detour around, or changes reference net | Reroute over unbroken reference copper |
| RT005 | electrical | A fast via that changes the reference layer with no ground via within reach; over a power plane, a capacitor to ground also passes | Add a ground via next to the signal via |
| RT006 | readability | A right-angle corner on a signal net (info) | Use two 45° bends when you next touch the route; do not reroute for it alone |
| RT007 | electrical | A fast track near the board edge | Move it inward, over reference copper |
| RT008 | electrical | A decoupling capacitor whose ground pad has no ground via nearby, no ground pour and no direct track to its IC's ground pin | Add a ground via at the capacitor pad |
| PW001 | electrical | A wide supply track that changes layer through a single via (info by default) | Use at least two vias, more where the current needs them |
| MF001 | manufacturing | A small passive whose pads are connected unequally: one in a solid pour, or tracks of very different widths | Use a thermal relief, or matching track widths at the pads |
| MF002 | manufacturing | An Edge.Cuts outline that is not closed, with a gap or a loose line | Close the outline; draw a slot as a closed shape of the slot's width |
| MK001 | readability | A hidden reference designator, except on mounting holes, net ties and shield cans | Show it, or record the project's marking decision as an ignore |
| MK002 | readability | A shown designator on the other side from its part, or far from it or clearly nearer another part although there is room beside it (info by default) | Move it beside its part |
| TP001 | manufacturing | A signal test point with no ground test point or ground connector pin within reach | Add a ground probe point nearby |
| TP002 | manufacturing | A test pad smaller than a probe tip needs | Use a pad of about 1 mm |
| MH001 | manufacturing | A board without mounting holes (info) | Record how the board is held |
| LN001 | linter | A footprint `pcblint` field without known rule codes or a reason | Correct the field |
| LN002 | linter | A footprint `pcblint` field that suppresses nothing (info) | Remove it |
| LN003 | linter | Most IC pads without pin types, so PL001 falls back to net names (info) | Update the PCB from the schematic |

Rules marked "info by default" report their findings as info, because in
the labelled sample below fewer than 80 % of their findings were worth a
look. A project can raise one back to a warning, or lower another rule to
info, in its config:

```toml
[severity]
PL002 = "warning"   # this project aligns every passive row exactly
```

Electrical findings affect how the circuit works, manufacturing findings
affect fabrication, assembly and test, and readability findings affect how
easily a person can review, assemble and debug the board. Linter findings
concern the lint exceptions themselves.

The ratsnest numbers count lines, total length and crossings, in total and,
at the placement stage or with `--all`, for each sheet. Compare them before
and after a placement change. Ground nets,
nets with copper zones and nets with many pads are left out, as KiCad mostly
hides their ratsnest once zones are filled.

## How the rules decide

- A capacitor is a decoupling capacitor when one pad is on ground and the
  other is on a supply net. A net counts as a supply by name, by having a
  copper zone, or, for named nets, by carrying two or more capacitors to
  ground. Filter capacitors on signal nets and on nets with KiCad's automatic
  names, such as `Net-(U1A-+)`, are not checked.
- Capacitors in a row on one pin, pad within reach of pad, are judged by the
  first of the row, because only one can sit at the pin.
- PL001 also checks from the pin's side: every supply pin of an IC needs a
  capacitor to ground on its net within `decoupling_max_mm`. A supply pin is
  a pin of type power input; an input pin tied to a supply, such as an
  enable, is not. Where pads have no pin type, every IC pad on a supply net
  counts, and LN003 says so once when most IC pads lack them. A pin already
  named by a finding about its nearest capacitor is not reported again, and
  a net without any capacitor to ground is skipped. Findings are combined
  for each IC and net. When the nearest capacitor on the net is farther
  than `unowned_mm`, the message says the pin has none of its own: add one
  rather than move a capacitor that serves another part.
- A capacitor farther than `unowned_mm` from every IC pin is not judged from
  the capacitor's side.
- A crystal is checked against the nearest IC pin on any of its nets. A part
  with a reference starting with Y that has a supply pin is an oscillator and
  is skipped.
- Owners are the parts matching `owner_refs`, by default references starting
  with U.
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
  connector is found by its reference (`connector_refs`).
- A designator counts as ambiguous only when another part is nearer than its
  own part by more than `designator_margin_mm`. A designator far from its
  part, or ambiguous, is reported only when it would fit beside the part
  without covering another part, designator, through-hole pad or board
  silkscreen. In a dense group of small passives, placing it away is accepted.
- RT004 judges a gap by the detour around it: the distance across the track
  from the middle of the gap to the nearer end of the gap. Crossing one via
  clearance passes; crossing a long slot does not. Findings are combined for
  each net and layer.
- Right angles on supply and ground nets pass; they carry no fast edges.
- Teardrops are zones in KiCad. The linter ignores them, so a teardrop does
  not make a pad look poured or a signal net look like a supply.
- When the Edge.Cuts items do not form closed shapes, KiCad uses a box around
  them as the board, in its 3D view too, and so do the linter's edge rules.
  MF002 reports this; the full check's DRC names each gap as
  `invalid_outline`.

## Precision of the rules

On 2026-12-03, the ten rules with the most findings on a local corpus of 20
boards (own hand-routed designs and published open designs) were sampled, 15
findings each, and labelled with three views of each finding: real (worth
fixing or a recorded reason), style (right, but only appearance or house
style), not real (the rule misread the board, or the layout is fine), or
unsure. A rule stays a warning when at least 12 in 15 (80 %) of its labelled
warning findings are real or style; unsure findings count as unlabelled.
Rules changed after labelling are judged on the labelled findings they
still produce; the last column counts those they dropped.

| Rule | Real | Style | Not real | Unsure | Real or style | Default | Dropped since labelling: real or style |
| --- | ---: | ---: | ---: | ---: | ---: | --- | ---: |
| MF001 | 8 | 6 | 0 | 1 | 14 of 14 | warning | none |
| MK001 | 1 | 5 | 0 | 0 | 6 of 6 | warning | 0 of 9 |
| MK002 | 1 | 6 | 4 | 0 | 7 of 11 | info | 3 of 4 |
| PL001 | 6 | 4 | 0 | 0 | 10 of 10 | warning | 0 of 5 |
| PL002 | 0 | 11 | 4 | 0 | 11 of 15 | info | none |
| PL003 | 0 | 6 | 9 | 0 | 6 of 15 | info | none |
| PL006 | 3 | 4 | 0 | 8 | 7 of 7 | warning | none |
| PW001 | 3 | 6 | 6 | 0 | 9 of 15 | info | none |
| RT003 | 0 | 5 | 0 | 0 | 5 of 5 | warning | 0 of 10 |
| RT005 | 5 | 7 | 3 | 0 | 12 of 15 | warning | none |

How far to trust it:

- Of the 150 labels, the designer chose 12, and 5 more follow from the
  designer's notes and corrections. Sonnet agents pre-labelled the other
  133 from contact sheets. All 12 of the designer's labels differ from the
  agents' pre-labels: the agents were too strict on MK002, too lenient on
  PL001 and too unsure on MF001. How many pre-labels the designer saw and
  left in place is not known, so treat rows without designer labels
  (PL002, PL003, PL006, PW001, RT003, RT005) as estimates.
- The corpus boards are mostly finished, deliberate layouts. On them, a
  finding is more often a conscious choice than on a board in progress, so
  the table likely understates precision on new layouts.
- PL006 rests on 7 decided findings: the views then did not show the IC on
  the other side. The labelling tool now draws that side too.
- MK001 was info until its nine "not real" findings, all on mounting
  holes, a net tie and shield cans, were exempted. It rests on the six
  findings left. On agent layouts, whole boards of hidden designators
  occur, which an info count hides too easily.
- MK002 dropped four findings beside shield cans, whose walls take up the
  room beside a part; three of them were style.
- The info variants of PL001 (a capacitor far from every pin) and RT003
  (offsets of micrometres, mergeable pieces) were never worth a look in the
  sample. Both have since been removed.

Rerun the sample and the labels after changing a rule; see
[tools/label_findings.py](../../tools/label_findings.py).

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
| Groups are compact and do not cross each other | [Placement review](placement.md#placement-review) | Ratsnest metrics per sheet; inspection |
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
| Power pours are as wide as their current needs at the narrowest point | [Electrical layout](electrical-layout.md) | DRC "Power pad-to-zone neck"; inspection |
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

## Accepting a finding

A finding needs a fix or a recorded reason. Layout has room for personal
style, so an exception with a stated reason is a valid outcome, as `# noqa`
is in code. There are three ways to record one:

- **On the part.** Add a field named `pcblint` to the symbol or footprint,
  such as `MK002, PL003: dense decoupling group, designators in a legend`.
  The exception sits next to the part, like `# noqa` next to the code. It
  suppresses those rules for findings that name the part. A field without a
  reason is reported as LN001, and one that suppresses nothing as LN002.
- **In the config, for named items.** Add an `[[ignore]]` entry with a rule,
  subject patterns and a reason. The linter rejects an entry without a reason.
- **In the config, for a whole rule.** List the rule under `disable`, with the
  reason in a comment, when the project's style differs from the rule.

For example, a project that hides passive designators and places parts from an
interactive BOM accepts MK001 for those references:

```toml
[[ignore]]
rule = "MK001"
subjects = ["R*", "C*", "L*", "TP*"]
reason = "Passives are placed from the interactive HTML BOM; see the assembly notes."
```

`--accept` only defers findings; it records no reason. See
[the stored set](#the-stored-set).

The thresholds are project defaults, tuned on one 4-layer board with 318
parts and checked against eight hand-routed boards and ten published designs
of 2 to 6 layers. Several are conventions rather than physical limits: `stitch_mm`,
`edge_fast_mm`, `testpoint_ground_mm` and `tombstone_ratio`. Change them in
the project's config when the board's parts, signals or process justify it,
and say why in a comment.
