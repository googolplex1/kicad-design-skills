# Encode rules in KiCad

A rule that only lives in prose is checked only when someone remembers it.
Put every rule that KiCad can check into the project, so that DRC enforces it
on every run. DRC answers whether the board can be built. Layout quality, such
as placement and routing style, needs the [PCB linter](pcb-lint.md) and visual
review as well.

## Where each rule belongs

| Kind of rule | Place in KiCad | Example |
| --- | --- | --- |
| The fabricator's absolute limits | Board Setup > Constraints | Minimum track, clearance, drill, annular ring |
| Defaults for a group of nets | Net classes | Width, clearance and via size for `Power` |
| Settings of new zones | Board Setup > Text & Graphics > Defaults, saved in the `.kicad_pro` | Zone clearance 0.2 mm, thermal gap and spokes 0.3 mm, instead of a new project's 0.5 mm |
| Conditions that net classes cannot express | Custom rules in `<project>.kicad_dru` | Vias near small pads, copper under a crystal |

Constraints are floors: neither net classes nor custom rules can go below
them. Net-class widths and via sizes are routing defaults, not limits; add a
custom rule where a minimum must hold.

## Net classes

Use these names where they apply, so that the starter rules work unchanged:
`Power`, `USB`, `Crystal` (crystal and oscillator nets), `HV` (hazardous
voltages) and `RF`. Assign nets by pattern in the schematic setup or with net
class directive labels, so the assignment survives schematic updates. Since
KiCad 9 a net can belong to several classes; use `A.hasNetclass('Power')` in
conditions rather than comparing `A.NetClass`.

## Custom rules

Start from [the starter file](../assets/starter.kicad_dru) and replace every
value marked `project` with the project's own calculation or limit. The file
was checked with KiCad 10.0.7 on a 4-layer board.

- The file starts with `(version 1)`. KiCad evaluates the last matching rule
  first, so keep general rules above specific ones.
- A layer clause such as `(layer "F.Courtyard")` is cheaper than an equivalent
  condition. `(layer outer)` matches both outer copper layers.
- Several constraints may share one rule.
- Some constraints and functions exist only in KiCad 10, such as
  `bridged_mask`, `via_dangling`, `solder_mask_expansion`, `isBlindVia` and
  `isBuriedVia`. Check the manual of the installed version before using them.

**A syntax error disables the whole file without a message.** `kicad-cli`
then runs DRC without any custom rule and still exits with 0. After every
change to the rule file, run `pcb_check.py board.kicad_pcb --rules`. It
appends a canary rule to a temporary copy of the project, runs DRC on the
copy and exits with 1 when the canary does not fire. It takes a few seconds,
and no time when the file has not changed since the last proof. The
[full check](pcb-lint.md#the-check-command) runs the same proof every time.

### Argument forms

Write each constraint in the form below. With KiCad 10.0.7, every form here
loaded, and each mistake in the second table disabled the whole file. Some
forms from KiCad's manual did not load; they are marked.

| Constraint | Form that loads |
| --- | --- |
| `clearance`, `hole_clearance`, `edge_clearance`, `physical_clearance`, `physical_hole_clearance`, `silk_clearance`, `courtyard_clearance`, `hole_to_hole`, `connection_width`, `annular_width`, `creepage`, `thermal_relief_gap` | `(constraint clearance (min 0.2mm))`: a distance with its unit, `mm` or `mil` |
| `track_width`, `via_diameter`, `hole_size`, `diff_pair_gap`, `length`, `track_segment_length`, `text_height`, `text_thickness` | `(constraint track_width (min 0.2mm) (opt 0.25mm) (max 1mm))`: any of `min`, `opt` and `max`, each with a unit; simple sums such as `0.2mm + 0.1mm` work |
| `diff_pair_uncoupled` | `(constraint diff_pair_uncoupled (max 5mm))` |
| `skew` | `(constraint skew (max 0.15mm) (within_diff_pairs))` |
| `thermal_spoke_width`, `solder_mask_expansion`, `solder_paste_abs_margin` | `(constraint thermal_spoke_width (opt 0.3mm))` |
| `solder_paste_rel_margin` | `(constraint solder_paste_rel_margin (opt -0.05))`: a bare number; the manual's `-5%` did not load. Check the resulting aperture in the editor |
| `min_resolved_spokes` | `(constraint min_resolved_spokes 2)`: a bare count |
| `via_count` | `(constraint via_count (max 4))`: a count without a unit |
| `track_angle` | `(constraint track_angle (min 90))`: bare degrees; `90deg` and `rad` did not load |
| `zone_connection` | `(constraint zone_connection solid)`, or `thermal_reliefs` or `none` |
| `disallow` | `(constraint disallow track via)`: bare item types |
| `assertion` | `(constraint assertion "A.Type == 'Via'")` |
| `bridged_mask`, `via_dangling` | `(constraint via_dangling)`: no argument; use with `(severity ...)` |

| Mistake | Example |
| --- | --- |
| A distance without a unit | `(min 0.2)` or `(min 200000)` |
| A distance without `min`, `opt` or `max` around it | `clearance 0.2mm` |
| A unit on a count or angle | `via_count (max 4mm)`, `track_angle (min 90deg)` |
| A count or keyword wrapped in `min` or `opt` | `min_resolved_spokes (min 1)`, `zone_connection (opt solid)` |
| A shortened keyword | `zone_connection thermal` |
| Items of `disallow` in parentheses | `disallow (track via)` |
| An unknown constraint or bound | `track_clearance`, `(minimum 0.2mm)` |
| A single `=`, or an unknown function, in a condition | `A.NetName = 'GND'`, `A.inCourtyard('U1')` |
| A missing parenthesis, or no `(version 1)` line | |

**A misspelled property loads without complaint and matches nothing.** With
`A.Refrence` for `A.Reference`, both `A.Refrence == 'U1'` and
`A.Refrence != 'U1'` matched no item, so the rule never applied and the
canary still fired. After adding a rule that exempts or restricts something,
make it fire once on purpose: break the board where the rule applies, or
point an `assertion` with the same condition at a part, and see the rule's
name in the DRC report.

### Checking the file by hand

Without the check command, run the canary check by hand after every change
to the rule file:

1. Append a rule that always fires, for example:

   ```
   (rule "canary"
     (condition "A.Type == 'Footprint'")
     (constraint assertion "A.Type == 'Via'"))
   ```

   It fires once for each footprint, so it also works on a board without
   vias or tracks.

2. Run DRC and confirm that the report contains `rule 'canary'`. If it does
   not, the file did not load. Find the error with Board Setup > Custom Rules >
   Check Rule Syntax, or by removing rules until the canary fires.
3. Remove the canary.

Custom rule names appear in DRC messages, as in `(rule 'Power track width' ...)`.
Give each rule a name that says what it protects.

**Keep creepage rules out of boards without hazardous nets.** With KiCad
10.0.7, a single creepage constraint in the file made DRC of a 318-part board
take about 190 s instead of 3 s, even though no net matched its condition.

## Running DRC

The [full check](pcb-lint.md#the-check-command) runs DRC as below, beside the
PCB linter, and decides which results fail at the current stage. To run DRC
alone:

```
kicad-cli pcb drc --refill-zones --schematic-parity --severity-all \
  --format json --exit-code-violations -o drc.json board.kicad_pcb
```

- `--refill-zones` refills zones before checking. Without it, DRC checks the
  fills saved in the file, which may be stale. The refilled board is saved only
  with `--save-board`.
- `--exit-code-violations` returns 5 when violations remain and 0 when the
  board is clean.
- Read the report, not only the exit code: unconnected items, parity issues
  and exclusions are listed separately.

Some checks are ignored by default, for example a footprint without a
courtyard. Set it to error in Board Setup > Violation Severity, so that
courtyard checks cover every part. Do not set a check to ignore to get a clean
report; exclude a specific violation with a written reason instead.
