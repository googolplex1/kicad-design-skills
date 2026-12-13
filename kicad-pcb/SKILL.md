---
name: kicad-pcb
license: MIT
description: >-
  Create and refine KiCad PCB layouts using practical design preferences:
  functional placement, consistent widths within routed runs, direct routing,
  usable debug access, and concrete manufacturing checks. Use for schematic-to-PCB
  implementation, footprint placement, routing, board-wide layout cleanup, and
  requested fabrication or assembly outputs. For review-only requests use the
  KiCad analysis skill; for schematic creation use kicad-schematic.
---

# KiCad PCB design

Turn the project's circuit into a practical, buildable and debuggable board.
Apply these layout preferences within the actual electrical, mechanical and
assembly requirements. Scale the work to the requested stage: a development
board, a routing cleanup and a manufacturing release have different completion
criteria. Preserve existing design decisions outside the requested change.

## Use the existing tools

- `kicad-tool` owns structured schematic/PCB queries, single edits, renders
  and netlists. It is an external skill from
  [mash/kicad-skills](https://github.com/mash/kicad-skills), not part of this
  one. Read its current instructions before file operations; do not inspect
  or rewrite `.kicad_sch` / `.kicad_pcb` as raw text.
- The bundled [layout helper](references/layout-scripts.md) owns placement and
  copper drawn from a script: `scripts/pcb_layout.py` prints the board's
  parts, nets and pads, and a script that imports `Layout` places parts and
  draws tracks, vias, zones and the outline through KiCad's own `pcbnew`
  module. Its `new_board` creates an empty board with a copper layer count,
  `update_from_schematic` brings the schematic's parts and nets onto it and
  carries later schematic changes over, and its reference covers
  [custom footprints](references/layout-scripts.md#custom-footprints).
  It is the only bundled tool that writes the board.
- The bundled [check command](references/pcb-lint.md#the-check-command),
  `scripts/pcb_check.py`, owns the checks during layout: the PCB linter, and
  with `--full` KiCad's DRC through `kicad-cli`, read-only. It never edits the
  board.
- `kicad-workflow`, also from mash/kicad-skills, owns editing sequence, dry
  runs and validation baselines. Read it when modifying design files. Resolve
  approval requirements against the user's existing authorization and
  higher-priority instructions rather than adding a new checkpoint for each
  placement or routing operation.
- `kicad-schematic` owns circuit creation and schematic presentation. Use it
  when the task requires schematic changes, including a package/MPN change
  that must propagate through the project.
- `kicad`, a separate KiCad analysis skill that this repository does not
  include, provides electrical/physical analysis for design review. Use its
  applicable review workflow when review is requested or needed; a bounded
  layout correction does not automatically become a full production audit.

If an external skill is not installed, say which capability is missing and
continue with the bundled tools and `kicad-cli`. Do not treat its name in this
file as proof that it exists.

Confirm the installed tool/version supports the operations needed for this
task, including board creation/synchronization or routing where applicable.
Follow the supported tool-extension/fallback workflow for missing operations;
do not invent commands or promise a routed board from an editing command's
name alone. On Windows, locate the installed tools rather than assuming macOS
paths. Check concrete compatibility consistently across KiCad versions.

## Work through layout scripts

Hold the placement and the routing in Python scripts that use the
[layout helper](references/layout-scripts.md), not in your reasoning. When you
notice yourself working out coordinates, rotations or overlaps, stop and
write the script lines instead:

```python
layout = Layout("board.kicad_pcb")
layout.at_edge("J1", "left", along=20, facing="down")  # connector, opening outwards
ic = layout.block("ic", "U1", 30, 25, rotation=90)     # block around its anchor part
ic.beside("C1", "U1.3")                                # capacitor at its pin, facing it
ic.place("R4", 3.0, -2.0)                              # in U1's own coordinates
layout.save()                                          # prints overlaps and their size
```

- Write the placement script in the first minutes and run it. A rough
  placement on the board can be measured; a careful one in your head cannot.
- Make each functional block a block around its anchor part, and give its
  parts and copper positions in the anchor's own coordinates. Moving or
  turning the block is then one edit. Its directions are the anchor's own
  too: with the anchor at rotation 90, the block's `right` faces up on the
  board.
- Never work out where a pad is or what a rotation does. Name the pad, as in
  `U1.7`, and let the helper put parts beside pads, at edges and in rows.
- Never check a collision, a clearance or a missing connection by reasoning.
  Run the script, read the problems and unrouted connections it prints, and
  run the check command.
- Add one functional block at a time: write its lines, run, check, look at
  it with `pcb_layout.py board --view BLOCK`, go on.
- When a block could sit or turn more than one way, build each way on a copy
  of the board with `compare` and choose from its table.
- Keep each decision in the script with its reason. The script survives a
  lost context; a plan in your head does not.
- Commit `place.py` and `route.py` as soon as they first run, before refining
  them. They are the layout's record, and an untracked script is lost to one
  bad write.

## Read what the task needs

- [Layout scripts](references/layout-scripts.md) before the first placement
  or routing change: the method, the helper's calls and two example scripts.
- [Placement](references/placement.md) before placing parts or changing a
  placement: the order of work, pin-owned parts and the placement review.
- [Electrical layout](references/electrical-layout.md) before placing or
  routing power, converters, fast signals, crystals, connectors, ESD or mains
  circuits.
- [Manufacturability](references/manufacturability.md) when choosing default
  geometry and before fabrication or assembly outputs.
- [KiCad rules](references/kicad-rules.md) when setting up a board or changing
  its rules. Start custom rules from the [starter file](assets/starter.kicad_dru).
- [PCB linter and check command](references/pcb-lint.md) before the first
  placement or routing change. The linter measures what DRC does not check.
- [PCB linter rules](references/pcb-lint-rules.md) when a finding needs
  explaining: what each rule reports, its typical fix and how it decides.
- [JLCPCB](references/jlcpcb.md) only when the project orders from JLCPCB.

## 1. Reuse the project brief

Read the existing project notes and schematic handoff before choosing packages,
stackup or fabrication settings. Reuse the one project-level brief through
schematic, BOM, PCB and ordering work. Do not repeat the preference interview
at the PCB stage or ask the same questions per component.

For unresolved preferences, use the shared [project brief](../kicad-schematic/references/project-brief.md)
reference directly; loading the whole schematic-creation workflow is unnecessary
for that purpose. Ask only missing, relevant questions. Record hard constraints,
soft priorities, sourced facts and provisional/delegated choices separately.
Later questions address new constraints or material conflicts, not routine
choices already covered by the brief.

Establish which constraints are fixed: board outline and height, mounting and
connector positions, layer stackup, intended fabrication/assembly service,
package/rework limits and required debug or calibration access. Research the
chosen service's current capabilities rather than asking the user to supply
every manufacturing limit. Do not infer a fixed layer count, supplier, passive
size or stencil specification from another project's example.

Establish how the board is supported and fixed before placement uses its edges
and corners. A board with no mounting provision can be the right answer, but
as a recorded decision and not as an omission found after routing.

Read [completion checks](references/completion-checks.md) before implementation
and apply the relevant checks to the final saved board. A partial layout task
may leave unrelated work open, but must identify its scope and actual result.

## 2. Establish physical and electrical intent

For an existing board, capture the relevant baseline and inspect its outline,
stackup, rules, net assignments and locked/fixed placements. Retain them unless
the task requires changing them. For a new board, reconcile the schematic,
footprints and intended connectivity before treating imported parts as ready
to route. Do not erase unexplained schematic/PCB differences to make parity pass.

Reuse suitable library footprints before creating custom ones. Verify the exact
package, pad identities, orientation, dimensions and assembly needs; a matching
part-family name is insufficient. Resolve an incompatible package choice in the
shared project rather than silently substituting a footprint only on the PCB.
Carry forward selection-sensitive passive requirements and unverified choices.

Derive net classes, widths, clearances, via dimensions and any impedance or
length constraints from the actual electrical requirements and selected process.
Keep the source and assumptions with consequential limits. Manufacturer minimum
capabilities are limits, not a reason to use the smallest geometry everywhere.
Encode these limits in the board so that DRC enforces them, as described in
[KiCad rules](references/kicad-rules.md), and confirm that the custom rule file
loads.

## 3. Place for circuit operation and access

Start from fixed mechanics and the circuits whose placement most constrains
routing. Place by functional relationships and current/return paths rather than
copying schematic page coordinates. Keep the relevant device layout guidance
visible in decisions about converters, analog/reference paths, clocks and
interfaces. Reconsider placement when it creates avoidable routing detours.

Correct functional groups are not enough. Inside each group, place the anchor
part first, then its pin-owned parts, then signal chains along one flow axis,
and give parts of one type a common rotation and alignment. Run the quick
check with `--stage placement` after each placement change and fix what it
reports as new. Run the measured
[placement review](references/placement.md#placement-review) before routing,
using the [PCB linter](references/pcb-lint.md) for its measurements, and record
its values. Routing starts only after the strict full check passes:
`pcb_check.py --stage placement --strict --full`, with each warning fixed or
given a recorded reason. A group whose parts look scattered is a placement
defect, not a style preference.

Preserve bypass ownership and critical placement intent from the schematic:
capacitors drawn in a separate bank still serve specific ICs and supply pins.
Check their physical connection and return path. Preserve deliberate domain
boundaries; schematic grouping is not a directive to split a ground plane.

Provide usable programming, probing and ground access according to the brief,
including access after nearby connectors or components are fitted. Match each
access feature to the tool that will use it: a clip, a hook, a spring pin and
a soldered wire need different features, and that includes ground returns. Rail
disconnects, optional filters and extra test points need an identified purpose.
Prior requests to remove fuses or change unused-pin connections apply only to
their original project unless the current brief says otherwise.

Treat board markings as part of placement, not as work left for the end.
Reference designators beside their parts, on the same side, are the default.
Leave room for them and for the function, polarity and position markings of
whatever the user connects or operates. If markings cannot be placed legibly
next to what they describe, that is a placement-density finding: adjust
placement or spacing first. Where the density is intended, agree with the user
which markings may move to an assembly or user document. Do not settle it
silently by hiding markings or by moving them where they cannot be read
together with their part. A reader must be able to tell which part or pin a
marking belongs to; where that is not possible, leave it out there instead of
placing it ambiguously. How much function text a board carries follows the
brief: a bench board and a product have different needs. The layout helper's
[`place_designators()`](references/layout-scripts.md#markings) puts
designators beside their parts and hides those that do not fit, and
`pcb_layout.py --assembly` draws every reference for an assembly document.

When mechanical assets are required, find or create missing 3D models and track
their accuracy. Distinguish an approximate body model from verified clearance.
Review an early dense or critical placement at useful detail before repeating
the pattern across the board.

## 4. Route with consistent, purposeful geometry

- Plan the layers of the long runs before drawing any of them. List the runs
  between blocks, find the pairs that must cross (`pcb_layout.py --unrouted`
  names what each ratsnest line crosses on every layer), and give each
  crossing a layer. Pour power on an inner layer only where no signal has to
  cross it, and route nothing across a fast line's reference layer under that
  line. On a board with several rails, decide which net owns each layer
  first, for example ground on one inner layer, the positive rail on the
  other and the negative rail as a pour on the back, with islands for local
  supplies. A long track that reaches two edges of a pour splits it. Record
  the plan in `route.py`'s docstring, then draw. Crossings found after
  drawing cost a rework of the layer.
- When a bundle at the minimum pitch turns by 45 degrees with all its
  corners at the same position, the diagonal pieces come closer by a factor
  of 0.71: 0.2 mm tracks with 0.2 mm gaps leave about 0.08 mm. Let the track
  on the inside of each bend turn earlier by 0.41 times the pitch than its
  neighbour, so that the corners lie on a 22.5-degree line and the pitch
  holds, or step the bundle with staggered vias or narrower tracks.
- Keep width consistent where practical within a continuous routed run between
  meaningful endpoints, such as pads and vias. A run is not each individual
  KiCad line primitive, nor every branch of an entire net. Avoid arbitrary
  narrow inserts and unexplained width changes within the run.
- Genuine pad escape, current, impedance or clearance requirements can justify
  a transition. Make it deliberate, keep constrained sections no longer than
  necessary, and assess the effect on the connection's requirements.
- Remove unnecessary kinks, tiny detours and changes of direction. Use an
  obvious direct corridor when electrical and clearance constraints permit it;
  avoid 90-degree corners where practical. Preserve return paths and required
  pair geometry when simplifying a route.
- Keep fast signals over continuous reference copper, add a ground via next to
  each layer change that changes the reference, and do not cross plane gaps.
  Size power traces and vias from a calculation. See
  [electrical layout](references/electrical-layout.md).
- Treat a screenshot as an example of a defect class when the user requests
  board-wide cleanup. Review the entire requested board for similar patterns,
  rather than repairing only the highlighted trace. Keep a local request local.
- Look at routed copper with `pcb_layout.py board --copper BLOCK`, a flat
  picture of the copper layers; the 3D `--view` hides copper under the mask.
  Check markings with `--silk BLOCK`.
- Run the quick check after each routing change and fix what it reports as
  new before moving on. A finding that the user agrees to keep gets a
  recorded reason, not `--accept`; see [the stored set](references/pcb-lint.md#the-stored-set).
- Measure route lengths along the routed path. Name the net and endpoints,
  identify the branch for branched nets, and state layer/via coverage. A total
  net copper length or pad-to-pad distance is not a path measurement. Mark an
  unavailable measurement as unverified rather than estimating from the view.

During geometry-only cleanup, preserve intended pad-to-net connectivity, domain
separation and constraints. Recheck taps, branches and the effect of moving or
replacing vias/tracks; nominally identical net names do not prove copper remains
connected. Electrical changes must be deliberate and reconciled with the
schematic, not hidden inside a cosmetic edit.

## 5. Validate and deliver the requested stage

Validate the saved board with the strict full check of the claimed stage, for
a release `pcb_check.py --stage release --full`. It refills zones in memory,
runs DRC with schematic parity beside the linter, proves with a canary rule
that the custom rule file loaded, and fails on every warning without a
recorded reason. Read its report, including unconnected items, ignored checks,
exclusions and a skipped parity test; a passing exit code is not sufficient.
Review both the whole board and relevant detail on the affected layers, not
just a 3D beauty view. Correct defects within scope and give concrete
dispositions for remaining findings.

When fabrication/assembly outputs are requested, regenerate affected outputs
after relevant CAD edits and review the generated package using the
[completion checks](references/completion-checks.md). Determine stencil details
from the selected assembly process; an earlier prototype's frameless stencil
or particular thickness is not a universal rule. Before relying on an
instruction that applies only to selected features, such as a special via
treatment or finish, confirm how the chosen fabricator applies and charges it.

Separate tool failures from board findings. Record the operation/version and
diagnostic, use a supported alternative where possible, and state what could
not be checked. An assertion is neither an electrical defect nor a passed check.
Independent review tools or model choices follow the current request and
available workflow, not a previous project's review setup.

Deliver the editable board/project and necessary local libraries, plus requested
outputs, useful views, actual check results and unresolved limits. Distinguish
placement complete, routing complete and release checked; do not imply that
unperformed stages are complete. Preparing manufacturing files does not itself
place a fabrication order.
