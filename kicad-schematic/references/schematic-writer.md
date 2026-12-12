# Schematic writer

The bundled schematic writer draws a **new** KiCad project from a short
Python script, the drawing script. Use it when a new schematic is requested
and no structured authoring tool such as `kicad-tool` is installed, and for
each board of a design with several boards. It copies symbols from the
installed KiCad's own libraries, writes every sheet, and then has KiCad load
and save each file, so the result is KiCad's own format.

It does not edit schematics drawn elsewhere. `save` refuses to overwrite a
sheet that changed after the writer last saved it, for example in KiCad's
editor. From then on, either the KiCad file or the script is the record, not
both: edit the script and pass `replace=True` only when the user agrees to
lose the editor changes.

It needs Python 3.11 or later and `kicad-cli` of KiCad 10; it was tested with
KiCad 10.0.7. It looks for `KICAD_CLI`, then a `kicad-cli` beside the running
Python, on the `PATH`, and in the usual installation folders, newest first.
It refuses a KiCad whose schematic format it does not know.

## The loop

1. Look up symbols and pins:

   ```text
   python scripts/sch_writer.py find OPA376                  # Library:Name of matching symbols
   python scripts/sch_writer.py pins Amplifier_Operational:OPA376xxDBV
   ```

   `pins` lists each unit's pins with number, name, type, the pin end's
   position from the symbol's origin at rotation 0, and the side it faces.
   A misspelt name gets the closest names in the error.
2. Write the drawing script, such as `hw/sensor/draw.py`, and run it. `save`
   prints what it wrote and the problems it sees in the drawing.
3. Run KiCad's checks on the saved project, from the root:

   ```text
   python scripts/sch_writer.py check hw/sensor/sensor.kicad_sch
   ```

   It summarises ERC and lists unconnected pins that carry no no-connect mark.
4. Check against expectations made independently of the script, as
   [completion checks](completion-checks.md) require: the
   [pin-map check](completion-checks.md#package-identity-check) on the native
   netlist, and the intended connections and separations on `project.netlist()`.
5. Plot every sheet and inspect the PDF at overview and detail scale:

   ```text
   python scripts/sch_writer.py render hw/sensor/sensor.kicad_sch
   ```

Render one dense IC and one local circuit early, before repeating a
placement or label pattern across the design.

## A drawing script

```python
import sys
sys.path.insert(0, "<skill>/scripts")
from schwriter import Project

project = Project("hw/sensor", "sensor")      # nothing is written before save()
root = project.root
root.title("Sensor front end", rev="A")

u1 = root.place("Amplifier_Operational:OPA376xxDBV", "U1", (127.0, 76.2), value="OPA376",
                footprint="Package_TO_SOT_SMD:SOT-23-5", fields={"MPN": "OPA376AIDBVR"})
rf = root.place("Device:R", "R1", (139.7, 96.52), value="10k", rotation=90)
root.connect(u1["-"], rf["1"], first="vertical")     # an L from the pin to the resistor
root.wire(rf["2"], (154.94, 96.52), (154.94, 76.2), u1["1"])
root.label("VOUT", (154.94, 76.2))
root.label("VIN", u1["+"])                           # runs left, away from the pin
root.power("+5V", u1["V+"])
root.power("GND", u1["V-"])

adc = root.sheet("ADC", "adc.kicad_sch", (190.5, 63.5), (30.48, 20.32))
r20 = adc.place("Device:R", "R20", (101.6, 101.6), value="100")
adc.power("GND", r20["2"])
root.connect((154.94, 76.2), adc.port("AIN", r20["1"]), first="vertical")  # label in adc, pin on its symbol

project.save()
print(project.check())
project.render()
```

The script is the record of the drawing: to change it, edit the script and
run it again. Running it again without changes gives byte-identical files,
so a version-control diff shows only real changes.

## Coordinates and parts

- Positions are millimetres on the sheet, x to the right and y downwards. Every
  pin end, wire point and label anchor must lie on KiCad's 1.27 mm grid; a
  placement that puts a pin end off the grid is refused.
- `place(lib_id, reference, at, ...)` puts the symbol's origin at `at`.
  `rotation` is 0, 90, 180 or 270 degrees counter-clockwise; `mirror` is `"x"`
  (top to bottom) or `"y"` (left to right), applied after the rotation.
  `value` defaults to the library's; `fields` adds hidden fields such as an
  MPN; `dnp=True` marks the part not fitted.
- A placed part gives its pin ends by number or, when unique, by name:
  `u1["3"]`, `u1["V+"]`. A name used by several pins, such as `D+` on a USB-C
  receptacle, must be given by number; the error lists them.
- Place each unit of a multi-unit part separately with the same reference and
  `unit=`. `save` reports units that were never placed.
- References are yours. Power symbols and flags number themselves (`#PWR1`,
  `#FLG1`).

## Drawing

| Call | Draws |
| --- | --- |
| `wire(a, b, ...)` | Horizontal and vertical segments through the points; a diagonal is refused |
| `connect(a, b, first="horizontal")` | An L from `a` to `b`, horizontal or vertical first |
| `label(name, at, direction=None)` | A local label; the text runs `right`, `left`, `up` or `down` |
| `global_label(name, at, direction=None, shape=...)` | A global label |
| `power(net, at, rotation=0, symbol=None)` | A power symbol whose pin sits at `at`. `symbol` defaults to `power:<net>`; for a rail without a stock symbol, name one such as `power:VCC`: its value names the net |
| `flag(at)` | A `PWR_FLAG`, telling ERC that the net has a source |
| `no_connect(at)` | A no-connect mark on an intentionally unused pin |
| `junction(at)` | A junction dot; `save` adds them where three or more wires or pins meet |
| `text(content, at, size=1.27, bold=False)` | A note |
| `frame(title, corner, opposite)` | A dashed rectangle around a block, titled inside its top-left corner |
| `title(title, rev=..., date=..., company=..., comment1=...)` | The sheet's title block |
| `sheet(name, file, at, size)` | A child sheet, drawn here as a sheet symbol; returns the child |
| `port(name, at, shape="input", side="left")` | On a child: a hierarchical label at `at`, and a pin on its sheet symbol; returns that pin's position on the parent |
| `pin(name)` | On a child: the position of its sheet symbol's pin on the parent |

A label without a direction runs away from the pin end or wire end at its
anchor, so its text covers neither the symbol nor the wire. On a symbol turned
by 90 or 270 degrees, the visible fields are written horizontally, centred
above a body that lies horizontally or on the right of one that stands
upright. KiCad stores a field's angle relative to its symbol, so the file
shows 90 degrees for this horizontal text.

## What save does

- Splits each wire where another wire, a pin end or a label lies along it, and
  adds a junction where three or more wires or pins meet. Pins stacked at one
  point count once.
- Writes each sheet with identifiers derived from the project, the sheet and
  the item, so they stay the same between runs.
- Has KiCad re-save **every** sheet with `kicad-cli sch upgrade --force`.
  Re-saving the root alone leaves child sheets in the writer's format: in
  KiCad 10.0.7, `sch upgrade` of a root rewrote only that file.
- Writes the project file from KiCad's template when it is missing, and the
  project's `sym-lib-table` and `fp-lib-table` for libraries given to
  `symbol_library(nickname, file)` and `footprint_library(nickname, folder)`.
- Records each sheet's checksum in `.schematic-writer.json`, to notice later
  edits.
- Prints what it sees in the drawing: pin ends with nothing attached, wire
  ends attached to nothing, labels on no wire or pin, no-connect marks on no
  pin, wires that cross a symbol's body, and units never placed.

The printed problems are a quick aid, not a check. ERC, the netlist and the
rendered sheets decide.

## Comparing versions

`sch_writer.py compare old/root.kicad_sch new/root.kicad_sch` exports both
netlists through KiCad and reports connections that differ, comparing nets as
sets of pins so that a renamed net is no change, and each part's symbol,
value, footprint, fields and DNP mark. A re-save, a format upgrade or a purely
visual change should report no difference. Use it after upgrading a project
to a newer KiCad, after moving parts or wires, and between two versions of a
drawing script.

## Several boards

Each board is its own `Project`, in its own folder, drawn by its own script or
by one script that builds them in turn. Check each harness table against
`project.netlist()` of both boards: pin by pin, `"J2.6"` maps to its net.

## What it does not do

- It edits no schematic it did not write, and draws each sheet file once; a
  sheet used twice is not supported.
- It draws no symbols. Create a custom symbol in a project library first, as
  [symbol design](symbol-design.md) describes, check it with `pins` and the
  pin-map check, then place it.
- It draws no buses, bus entries, images or alternate (De Morgan) body styles.
- It places fields from the library, or beside a turned symbol; it does not
  move them out of the way of wires. Inspect the render.
