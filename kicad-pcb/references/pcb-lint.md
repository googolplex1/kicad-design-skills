# PCB linter

DRC answers whether a board can be built. The [PCB linter](../scripts/pcb_lint.py)
reports layout patterns that make a board hard to route, read or debug, the
way a code linter reports style problems that a compiler accepts. Run it after
placement, before routing, and again before a release. Its findings and the
ratsnest numbers are the measured part of the
[placement review](placement.md#placement-review).

## Running it

The linter needs KiCad's `pcbnew` module, so run it with the Python bundled
with KiCad. On Windows:

```
"C:/Program Files/KiCad/10.0/bin/python.exe" -I kicad-pcb/scripts/pcb_lint.py board.kicad_pcb
```

| Option | Effect |
| --- | --- |
| `--config pcblint.toml` | Thresholds, disabled rules and accepted findings; see the [example](../assets/pcblint.toml) |
| `--format json` | Machine-readable findings and metrics |
| `--write-baseline accepted.json` | Record the current findings as accepted |
| `--baseline accepted.json` | Report only findings that are not in the baseline |

Exit code 0 means no warnings remain, 1 means warnings remain, and 2 means
invalid input or a missing `pcbnew` module. Info findings do not affect the
exit code. The linter reads the saved board; save it before running.

## Rules

| Code | Reports | Typical fix |
| --- | --- | --- |
| PL001 | A decoupling capacitor or crystal whose pad gap to its IC pin exceeds the limit, or with another part in between | Move the part to its pin; if it serves something else, record that |
| PL002 | Two parts of one footprint type that are out of line by a small offset | Align them exactly |
| PL003 | Neighbouring parts of one type with different rotations | Use one rotation, or record why connectivity needs another |
| PL004 | A passive or diode far from every part it connects to | Move it to the end of its connection it serves, such as a series resistor to its driver |
| RT001 | A width change inside a run, other than a short neck-down into a pad | Use one width for the run, or record the reason for the transition |
| RT002 | A two-pad connection routed much longer than the direct distance | Reroute, or move the parts |
| RT003 | S-shaped jogs, hairpins, acute corners; collinear pieces as info | Straighten or merge the pieces |

The report ends with ratsnest numbers for each sheet: lines, total length and
crossings. Compare them before and after a placement change. Ground nets,
nets with copper zones and nets with many pads are left out, as KiCad mostly
hides their ratsnest once zones are filled.

## How the rules decide

- A capacitor is a decoupling capacitor when one pad is on ground and the
  other is on a supply net. A net counts as a supply by name, by having a
  copper zone, or by carrying two or more capacitors to ground. Filter
  capacitors on signal nets are not checked.
- A crystal is checked against the nearest IC pin on any of its nets. A part
  with a reference starting with Y that has a supply pin is an oscillator and
  is skipped.
- Owners are the parts matching `owner_refs`, by default references starting
  with U.
- Gaps are measured between pad outlines, not centres.
- A run ends at a pad, a via, a branch or a free end. Track pieces meeting
  elsewhere belong to one run.

## Accepting a finding

A finding needs a fix or a recorded reason. Record the reason in the project's
config as an `[[ignore]]` entry; the linter rejects an entry without a reason.
Use a baseline only for an existing board whose earlier findings are accepted
as a whole, so that later runs show new findings only.

The thresholds are project defaults, tuned on one 4-layer board with 318
parts. Change them in the project's config when the board's parts or process
justify it, and say why in a comment.
