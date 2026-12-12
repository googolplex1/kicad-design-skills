# Tool integration

This skill owns schematic architecture and drawing decisions. For new projects
it bundles the [schematic writer](schematic-writer.md), which draws a project
from a Python script and has KiCad save, check and plot it. It does not replace
the installed tools for editing existing designs.

## Existing skill boundaries

`kicad-tool`, `kicad-workflow` and `kicad-sch-cleanup-loop` are external skills
from [mash/kicad-skills](https://github.com/mash/kicad-skills). `kicad` is a
separate KiCad analysis skill. This repository includes none of them.

- `kicad-tool` owns structured `.kicad_sch` / `.kicad_pcb` query, edit, render,
  netlist, and validation operations. Read its current instructions before use.
- `kicad-workflow` owns functional editing, dry runs, and structural baselines.
  Use it when modifying design files. Resolve workflow/approval instructions
  against the user's actual request and higher-priority session instructions;
  do not add an approval checkpoint just for presenting a sheet map.
- `kicad-sch-cleanup-loop` is for a requested later visual refinement pass.
  Readability during creation remains this skill's responsibility. Its layout
  score is diagnostic, not a reason to remove meaningful analog wires or labels.
- `kicad` supplies design-analysis methods when electrical review is needed.
  Loading this creation skill does not require an unrelated full PCB audit.

Do not modify these installed skills as a side effect of using this one. If a
dependency is unavailable, report the specific missing capability and use an
available supported route within the user's scope. Without `kicad-tool`, draw
a new project with the schematic writer and validate it with KiCad's own
commands below. Do not promise a complete schematic solely because a style
guide exists.

## KiCad's own commands

These need no external skill. They were checked in KiCad 8.0.4, 9.0.0 and
10.0.7; run them from the project's root sheet unless noted.

| Task | Command | KiCad |
| --- | --- | --- |
| ERC report | `kicad-cli sch erc --severity-all --format json -o erc.json root.kicad_sch` | 8, 9, 10 |
| Netlist with library pins, placed units and net nodes | `kicad-cli sch export netlist --format kicadxml -o net.xml root.kicad_sch` | 8, 9, 10 |
| Every sheet as one PDF | `kicad-cli sch export pdf -o out.pdf root.kicad_sch` | 8, 9, 10 |
| Re-save one sheet file in the installed format | `kicad-cli sch upgrade --force sheet.kicad_sch` | 10 only |
| Summary of ERC and unconnected pins | `python scripts/sch_writer.py check root.kicad_sch` | 10 |
| Connections and fields of two versions compared | `python scripts/sch_writer.py compare old.kicad_sch new.kicad_sch` | 10 |

Creating and validating stay separate steps. The writer or `kicad-tool`
creates; ERC, the exported netlist compared with independent expectations,
and the rendered sheets validate. A file that KiCad loads and saves is not
thereby a correct circuit.

### Upgrading a project to a newer KiCad

`kicad-cli sch upgrade` rewrites only the file it is given: in KiCad 10.0.7,
upgrading the root left every child sheet in its old format, while ERC,
netlist and plot from the root still succeeded. So a clean root export does
not show that the children were upgraded. To upgrade:

1. Export the netlist of the unchanged project, or keep a copy of it.
2. Run `kicad-cli sch upgrade` on every sheet file the root reaches, not
   only the root. KiCad keeps the identifiers already in a file, so unrelated
   items keep their IDs.
3. Repeat ERC, netlist export and the plot from the root.
4. Compare with the copy using `sch_writer.py compare`: connections as sets of
   pins, and each part's symbol, value, footprint, fields and DNP mark. An
   upgrade should change none of them.

KiCad 8 and 9 have no `sch upgrade`; there, save each sheet from the
schematic editor.

## Check capabilities before committing to execution

Locate `kicad-tool` and `kicad-cli`, then confirm versions and actual command help.
More than one KiCad can be installed; name the one the project targets with
`KICAD_CLI` rather than relying on the first found.
Use the dependency's supported bootstrap if needed. On Windows, use
`Get-Command` and check installed KiCad directories rather than assuming a macOS
CLI path. Use `KICAD_CLI` for an explicit CLI path if the wrapper requires it.
Do not silently upgrade the user's project format to the newest installed version.

For creation, establish support for the operations actually required:

- Creating a project and empty root schematic.
- Creating/linking child sheets, sheet pins, and hierarchical labels.
- Importing/placing symbols and setting values/properties/footprints.
- Creating or reshaping custom symbols, units, and any pin-stack representation.
- Adding wires, junctions, notes, frames, labels, and power symbols.
- Exporting whole-project nets/ERC and rendering the edited sheets.

The presence of `sch edit symbol add` does not establish support for new projects,
sheet creation, drawing custom bodies, or moving library pins. Never invent a
`create`, `sheet add`, or similar subcommand from its apparent naming pattern.
Check current help. If the required command is missing, follow the installed
tool workflow for extending it or another explicitly supported route. Keep a
capability gap separate from a design uncertainty; complete unaffected planning
without claiming requested KiCad artifacts exist.

## Validation that supports the drawing

Where supported, these existing wrapper patterns are useful; confirm current help
and replace placeholders with actual project paths:

```text
kicad-tool sch validate <top> --sheet <child>
kicad-tool sch validate <top> --save-baseline <baseline-dir>
kicad-tool sch validate <top> --sheet <child> --baseline <baseline-dir>
kicad-tool sch render-region <child> <X1,Y1,X2,Y2> --output <image-path>
```

Run hierarchy-wide ERC/netlists from the root and inspect each edited sheet.
Before deleting/replacing a wire, enumerate all taps, including mid-span pins,
junctions, labels, and branch endpoints. A clean ERC count alone can miss a lost
connection. Compare net membership, not just net counts or automatically assigned
names. Check both unintended disconnections and unintended net merges.

For a new design, define critical intended connections from the design brief
and verified pin maps before checking the exported netlist. Include interface
polarity, feedback, supply/reference domains, and sheet boundaries. Use justified
no-connect markers and power-source declarations; do not mask unexplained errors.

Render the root and every created/changed sheet. Inspect complete-sheet reading
order plus detail around dense circuitry, feedback loops, and custom symbols.
If rendering or validation cannot run, deliver the actual available artifacts
with the limitation, rather than reporting checks as passed.

If an automated inspector stalls, bound its run and use an available native
render for the visual check; do not repeatedly wait on the same failing route.
Record the unavailable score separately from whether the pages were inspected.
The [pin-map helper](../scripts/check_pinmap.py) reads `kicad-tool`'s query
JSON or KiCad's XML netlist, and a separately sourced expected map, never
schematic text. Generator manifests
and pin inventories describe what was generated; by themselves they cannot
establish which pins or circuits should have existed.
