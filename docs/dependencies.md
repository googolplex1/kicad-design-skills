# Dependencies and compatibility

## Scope

The two design skills own design decisions and acceptance criteria. CAD access
uses external tooling. Install the complete supported dependency environment;
copying these instruction folders alone does not add drawing, routing or ERC/DRC
commands.

| Dependency | When needed | Source or requirement |
| --- | --- | --- |
| KiCad and `kicad-cli` | Native CAD validation, exports and rendering | Install the intended KiCad version and locate its actual CLI path |
| `kicad-tool` CLI and skill | Structured queries and changes to KiCad design files | [mash/kicad-skills](https://github.com/mash/kicad-skills); follow that project's installation instructions and dependency pins |
| `kicad-workflow` skill | CAD editing sequence and validation baselines | Same external project; use instructions compatible with the installed CLI |
| `kicad-sch-cleanup-loop` skill | A requested later schematic refinement pass | Same external project; normal creation still includes visual review |
| `kicad` analysis skill | Applicable design review | Separate integration; record the installed implementation/version before claiming review coverage |
| Python | The bundled `check_pinmap.py` helper | Standard library only; the helper was exercised with Python 3.13 |
| Python and `kicad-cli` of KiCad 10 | The schematic writer, `sch_writer.py` and drawing scripts | Python 3.11 or later, standard library only; KiCad 10's schematic format, its stock symbol libraries and its `kicad-cli` for re-saving, ERC, netlists and plots. Exercised with KiCad 10.0.7. Its unit tests that do not draw run on any Python 3.11 or later |
| KiCad's bundled Python | The PCB linter `pcb_lint.py`, the check command `pcb_check.py`, the layout helper `pcb_layout.py` and layout scripts | Needs the `pcbnew` module of KiCad 10 or later; exercised with KiCad 10.0.7 (Python 3.11.5). The full check, `pcb_layout.py --view` and `--assembly` also run that installation's `kicad-cli`. `--view`, `--copper` and `--silk` use the Pillow that KiCad's Python bundles on Windows (12.3.0 there); `place_designators()` uses Pillow and numpy (2.4.6 there). A system Python that has `pcbnew` may lack them; these features then stop and name the missing package. Their unit tests run on any Python 3.11 or later |
| Image/PDF viewing capability | Inspection of native renders, and optional supplied examples | The agent environment must be able to inspect the exported views |

The external tool project's dependencies include its selected `kiutils` fork.
Do not independently replace a pinned dependency with a similarly named upstream
package. Check the external project's current installation instructions. No
third-party tool or dependency implementation is vendored in this extraction.
Selected third-party **documentation and illustrations** are bundled separately:
the [offline KLC pack](../kicad-schematic/references/klc/NOTICE.md) requires no
internet or website build tool. It supplies conventions, not CAD execution.

## Known development environment

The source development work used Windows, KiCad 10.0.7, Python 3.13 and
`mash/kicad-skills` revision `a74dbcb96d0fcd98aa597061ef89e4f1b1aec7b4`.
The schematic writer was built and tested on the same host without
`mash/kicad-skills`.
That environment also had a workspace creation extension exposing `sch build`
and `sch render-project`, with PyMuPDF for rendered page images.

That experimental extension is not bundled here and those command names must
not be assumed to exist in a stock installation. Before a creation task, inspect
actual capabilities for project/sheet creation, symbols, connections, rendering
and validation. Follow the supported tool-extension or fallback workflow for
missing capabilities and report concrete blockers. The package is not yet a
self-contained installer for reproducing the development environment.

## Observed tool behavior

These were seen in one environment from 2026-12-02 to 2026-12-09: Windows,
KiCad 10.0.7 and the `mash/kicad-skills` revision named above. They are recorded so that they can be
rechecked. They are not rules for the skills, and another version or host may
behave differently.

| Observation | Why it matters |
| --- | --- |
| The bounding box KiCad reports for a text item is padded. For three characters at 1.0 mm height it was 3.2 x 1.7 mm, while the drawn outline from `GetEffectiveTextShape().BBox()` was 2.7 x 1.15 mm. | A fit check against the padded box rejects places where the text fits. |
| `kicad-tool pcb sync` could not resolve the standard footprint libraries. Its dry run also proposed changes to 571 pads besides the intended additions. | Read the dry run before applying a synchronization. |
| The cause of the unresolved libraries: `scripts/pcb_netlist.py` reads the stock and global footprint library tables only from macOS paths (`/Applications/KiCad/...` and `~/Library/Preferences/kicad/10.0/fp-lib-table`). On Windows both tables are missing, so every stock library is reported as unresolved with no reason given; setting `KICAD10_FOOTPRINT_DIR` does not help. `pcb sync` also writes `tmp/pcb-sync-netlist.net` into the working directory. | On Windows, synchronize with another route until the tool is fixed, and run it from a scratch folder. The fix belongs in mash/kicad-skills. |
| `kicad-tool pcb sync` stopped with `block does not start with (footprint "..."` whenever a footprint lay on the back. To refresh a back-side footprint, it builds a new block with `_build_footprint_block`, which starts the block with a tab, and passes it to `_mirror_geometry_subforms`. That calls `_footprint_head_end`, whose pattern needs `(footprint` at the very start. The project's `main` branch had the same code on 2026-12-09. | Move back-side parts to the front before a sync, and let the placement script put them back; see the layout scripts reference. The fix belongs in mash/kicad-skills: `_mirror_geometry_subforms` can skip to the first `(footprint`, as `_inject_link_subforms` already does. |
| `pcbnew.NewBoard` writes the `.kicad_pro` at once when there is none, and keeps an existing one. `SaveBoard` keeps project keys it does not know. `SetCopperLayerCount` and `SetBoardThickness` are saved, but the board stackup object is not usable from Python, so no stackup is saved. | A schematic tool and the PCB side share the `.kicad_pro`. Set the stackup in KiCad's Board Setup. |
| `pcbnew.FootprintSave` on an empty `.pretty` folder failed with `'NoneType' object has no attribute 'FootprintSave'`, because KiCad cannot tell the library type from an empty folder. Saving through `PCB_IO_MGR.FindPlugin(PCB_IO_MGR.KICAD_SEXP)` worked, and after that the plain call worked too. | Name the plugin for the first footprint of a new library. |
| `sch edit symbol add` clones a sibling symbol with its rotation and field positions. `set-property` cannot create a field that the symbol does not have. | Check the new instance and its fields after adding it. |
| Pin 1 of a through-hole header has a square pad. Its corners, not a radius, set the clearance to a nearby diagonal track. | A circular estimate of the pad can pass where DRC fails. |
| DRC run on a board copied outside its project reports footprint-library issues, because the project library table is not found. | Those reports are not board defects. |
| A `.kicad_dru` file with an unknown constraint was ignored as a whole. `kicad-cli pcb drc` printed no error and exited with 0. | The canary check in the PCB skill's KiCad rules reference detects this. |
| KiCad's bundled Python imported `pcbnew` without the GUI and loaded that board in 0.2 s. The linter, including an in-memory zone refill with `ZONE_FILLER`, took about 2 s. Pad pin types were empty on that board. | The linter cannot rely on pin types and recognizes supply nets by name, zones and capacitors. |
| Mounting holes and logos placed in the PCB editor keep the reference `REF**`. `GetBoardPolygonOutlines` returned False for a board whose outline did not close, while still returning a polygon. | The linter keeps `REF**` footprints and skips the edge rule when the outline does not close. |
| Teardrops are stored as zones of the track's net; one board had 417 teardrop zones and 14 copper pours. Boards saved by KiCad 7, 8 and 9 loaded in KiCad 10's `pcbnew`. | The linter excludes teardrop zones with `IsTeardropArea()`. |
| With one `creepage` constraint in the rule file, DRC of a 4-layer board with 318 footprints took about 190 s instead of 3 s, although no net matched the rule's condition. | Keep creepage rules out of boards without hazardous nets. |
| The `pcbnew` modules of KiCad 8.0 and 9.0 lack functions the linter calls, such as `PAD.GetLocalZoneConnection`. | The linter stops with exit code 2 unless `pcbnew` is KiCad 10 or later. |
| Importing `pcbnew` in KiCad 10.0.7 warns that the SWIG-based Python interface "is deprecated and will be removed in a future version of KiCad", and points to the IPC API and `kicad-cli`. | The linter keeps everything that touches `pcbnew` in `kicad_backend.py`, so a later KiCad needs a new backend, not new rules. The layout helper keeps it in `pcblayout/layout.py`. |
| After `board.Remove(item)` on tracks, later `pcbnew` calls in the same process returned untyped objects: a pad list could not be iterated and a second `LoadBoard` gave a board without methods. `board.Delete(item)` removed the tracks without that effect. | The layout helper deletes tracks, zones, texts and outline items with `Delete`. |
| For a board without any Edge.Cuts item, `GetBoardPolygonOutlines` returned a box around all items. | The layout helper reports "no outline yet" for such a board and does not call its unplaced parts off the board. |
| `SaveBoard(path, board, True)` wrote only the board file; no `.kicad_pro` or `.kicad_prl` appeared beside it. Moving, rotating or flipping a footprint updated its pad positions and its courtyard at once. | A layout script changes the board file only, and reads positions under a planned placement from KiCad instead of computing them. |
| `GetNetClass()` of a net returned an object without methods in Python. `board.GetAllNetClasses()` returned the net classes with their track width and via size, but keyed the project's own classes by `wxString` and only `Default` by `str`, so `'Power' in classes` was False (seen 2026-12-13, reported by a layout agent whose power tracks came out at the Default width). `GetDesignSettings().m_NetSettings.GetEffectiveNetClass(net_name)` returned the class a pattern assigned. | The layout helper takes default widths and via sizes from `GetEffectiveNetClass`. |
| `kicad-cli pcb drc` created or updated the project's `.kicad_prl` file next to the board. The board, project and rule files kept their timestamps. | The check command is read-only for design files, not for the project folder. |
| Without an annotated schematic, `kicad-cli pcb drc --schematic-parity` printed "Failed to fetch schematic netlist for parity tests", reported no parity issues and exited with 0. | The full check reads the console output and reports parity as not checked. |
| With `--severity-all`, the JSON report included excluded violations, marked `"excluded": true` with their `"comment"`. | The full check lists exclusions apart from failing violations. |
| A canary rule with an `assertion` constraint on footprints fired on a board without tracks or vias. A canary on via diameter needs a via. | The automated canary uses the assertion. |
| A named `PCB_GROUP` was saved and loaded with its footprints. After loading, a footprint's `GetParentGroup()` returned an `EDA_GROUP` whose `GetName()` and `RemoveItem()` worked. | The layout helper stores blocks as named groups. |
| `GetConnectivity().GetConnectedItems(pad)` returned the pad's whole copper island, through tracks, vias and filled zones. `GetConnectedPads(pad)` returned an empty list for a pad joined to another by a track, and `GetRatsnestForNet()` returned an object without methods. | The layout helper finds unrouted connections from the islands that `GetConnectedItems` returns. |
| `PAD.SetLocalThermalGapOverride()` refused an integer, because the binding cannot build its `std::optional<int>` argument. `SetThermalGap()` with an integer set the same override. A benchmark agent dropped its gap setting after the same error. | `pad_connection()` sets the gap through `SetThermalGap()`. |
| A footprint's reference text angle is an angle on the board, and it turns with later rotations of the footprint. | `designator()` is called after placing the part. |
| Not KiCad: when `route.py` imported `place.py`, an edit to `place.py` that kept its size and came within the same second as the cached `.pyc` was not recompiled. The cache records the source time in whole seconds and the source size. | The layout scripts reference says to run such scripts with `python -B`. |
| In KiCad 10's Python, `TransformShapeToPolygon` turned tracks, pads, shapes and zones into their copper or graphic outline, but a text or field into its filled bounding box; `TransformTextToPolySet` gave the letters. KiCad's bundled Python had Pillow but no PDF or SVG rasteriser, and `kicad-cli` exported no 2D raster. | The copper and silkscreen pictures draw KiCad's polygons with Pillow, and texts through `TransformTextToPolySet`. |
| KiCad 10's stock library held STEP models only, while boards from KiCad 8 named `.wrl` files through `${KICAD8_3DMODEL_DIR}` or `${KISYS3DMOD}`. KiCad's source (10.0 branch) maps an unset older model variable to the current one, and `kicad-cli` uses a STEP file for a missing VRML file of the same name; the editor offers to migrate such references. `pcbnew.ExpandEnvVarSubstitutions` did not expand `${KICAD10_3DMODEL_DIR}` in KiCad's bundled Python, which has no such variable set. | The linter resolves model paths itself, the same way, before MF003 calls a model missing. |
| In KiCad 10's Python, `BOARD.GetBoardPolygonOutlines()` needed its second argument, `aInferOutlineIfNecessary`, and rule areas took their fill setting from `SetDoNotAllowZoneFills()`. | A layout agent met both while writing its own scripts; the layout helper uses these forms. |
| A new project's default zone settings were 0.5 mm clearance, 0.5 mm thermal gap, 0.5 mm spokes and 0.25 mm minimum width, while its Default net class had 0.2 mm clearance. KiCad read the defaults from `board.design_settings.defaults.zones` in the `.kicad_pro` (`min_clearance`, `thermal_relief_gap`, `thermal_relief_spoke_width`, `min_thickness`). On a board with 0603 parts and QFNs, zones with the 0.5 mm defaults missed small ground pads, and 12 ground connections stayed open. | The layout helper's `zone_defaults()` sets these for a script, and `save()` names zones that kept the 0.5 mm clearance. |
| With the board's hole clearance floor at 0.19 mm and a custom `hole_clearance` rule of 0.2 mm, zone fills came 0.1905 mm from unplated holes and DRC reported them. It is likely, but not confirmed, that the filler reads the board floor and not the custom rule. | The layout scripts reference keeps fills off unplated holes with named keepouts. |
| A `physical_clearance` rule on `F.Courtyard` against `Edge.Cuts` reported a connector at the edge twice: as `Footprint J101` and as `Rectangle of J101 on F.Courtyard`. The condition `A.Reference != 'J101'` (or `'J*'`) exempted both and still reported another part at the edge both ways; `!A.memberOfFootprint('J101')` exempted only the rectangle. | The starter rule says which clause exempts the connector. |
| DRC reported `courtyards_overlap` for two courtyards that touched along an edge or at one corner, with no overlapping area, and none at a gap of 1 nm. `SHAPE_POLY_SET.Collide(other, 0)` from Python gave the same answers. KiCad built each courtyard polygon 5 µm inside its drawn line, and `BBox()` of that polygon reached 0.05 mm past it on every side. Seen with stock 0603 and WQFN-16 footprints. | The layout helper reports touching courtyards as a problem, using the same test as DRC. Its courtyard boxes are those `BBox()` boxes. |
| `kicad-cli pcb render` with a transparent background put the board outline's box in the centre of the image, at the same pixels with parts moved past the edge and with every footprint removed. Copper and pads outside the outline were not drawn; only 3D models can reach past it. The image came out a little smaller than asked, 1680 for 1700 pixels. A render of a 50 mm board at about 33 pixels per mm took 1.1 to 1.3 s. A view with two renders at about 82 pixels per mm took 10 s, and at about 49 pixels per mm 4.5 s. | `--view` finds the outline's pixels in a second render of a copy without 3D models, and asks for at most 50 pixels per mm and 4000 pixels. |

These were seen while building the schematic writer on 2026-12-12, with KiCad
10.0.7 and, where named, the 8.0.4 and 9.0.0 command lines on the same host:

| Observation | Why it matters |
| --- | --- |
| `kicad-cli sch upgrade` re-saved only the file it was given. After upgrading a root, its child sheet kept an older version number and the writer's formatting, and ERC, netlist export and PDF from the root still succeeded. KiCad 8.0.4 and 9.0.0 had no `sch upgrade`. | The writer re-saves every sheet; the upgrade procedure in the schematic skill's tool integration names each sheet. A clean root export does not show that children were upgraded. |
| A re-save kept the identifiers already in a file. For a placed symbol it wrote a pin entry for every pin of the symbol, other units included, and gave missing ones new random identifiers in a varying order. | The writer writes every pin with a derived identifier, so re-saved files are identical between runs. |
| KiCad stored a symbol field's angle relative to the symbol: on a symbol turned by 90 degrees, a field at 0 degrees read vertically and one at 90 degrees horizontally. Rotations in the file turned symbols counter-clockwise, and `(mirror x)` and `(mirror y)` applied after the rotation. | The writer computes pin ends that way, checked against KiCad's netlist for all twelve combinations, and writes turned fields at 90 degrees. |
| A power symbol's value named its net: `power:VCC` with the value `+VA` gave the net `+VA`. | Rails without a stock symbol use a generic one with their own value. |
| The XML netlist listed each library symbol's pins under `libparts`, each part's pins per unit under `comp/units`, and each placed pin's net under `nets`. `comp/units` listed every unit of the symbol, placed or not; the pins of a unit never placed appeared in no net. A pin with nothing attached sat alone in a net named `unconnected-(...)`, and a no-connect mark added `+no_connect` to its pin type. A net without pins, such as labels joined only by wires, was left out. | The pin-map check reads all three, and finds an unplaced unit from the nets, not from `comp/units`. |
| A schematic file whose list keywords were quoted, such as `("version" 20260306)`, failed to load with only "Failed to load schematic". | The writer's S-expression output writes every keyword bare. |
| On 2026-12-13: the XML netlist wrote a label `A/B` as the net `/A/B` and an unconnected pin `XTAL2/PB4` as `unconnected-(U1-XTAL2/PB4-Pad3)`; the S-expression netlist (`--format kicadsexpr`) kept `/A{slash}B` and `{slash}` in the pin name, as the board stores them. Both gave `pinfunction` as the pin name with `_<number>` appended, such as `VCC_8`, while boards updated in KiCad's editor carry the bare name. | The layout helper's `update_from_schematic` reads the S-expression netlist and takes pin names from its library part list; a board it built had clean schematic parity with slashes in a label and in an unconnected pin. |
| `FOOTPRINT.SetField(name, text)` in KiCad 10.0.7's Python created a new field visible on `F.SilkS`. A symbol marked not on board was absent from the netlist. Tracks had `SetHasSolderMask` and `SetLocalSolderMaskMargin`. | `update_from_schematic` hides added fields on the fabrication layer. |

## Platform boundaries

Use the host's supported shell and discover tools rather than hardcoding an
account path or assuming a macOS/Linux installation. An explicit `KICAD_CLI`
setting may be needed by the selected wrapper. Keep agent-specific UI metadata
separate from the shared design instructions.

| Claim | Current evidence |
| --- | --- |
| Standard skill folder/frontmatter structure | Both skills pass the local skill validator |
| Internal and cross-skill references | Checked with both skills installed as siblings |
| Bundled helper | Its existing unit tests are included; report their actual result when run |
| Codex / Claude Code skill discovery format | Supported by the respective official documentation linked in the root README |
| Clean-machine CAD execution of this extraction | Not yet tested |
| Equivalent behavior across models, hosts or OSes | Not established |

A public release should document a reproducible tooling route and a small
end-to-end smoke trial before advertising out-of-the-box CAD creation. The
image pilot and historical development results are not substitutes for that
installation check.
