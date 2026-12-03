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
  condition.
- Several constraints may share one rule.
- Some constraints and functions exist only in KiCad 10, such as
  `bridged_mask`, `via_dangling`, `solder_mask_expansion`, `isBlindVia` and
  `isBuriedVia`. Check the manual of the installed version before using them.

**A syntax error disables the whole file without a message.** `kicad-cli`
then runs DRC without any custom rule and still exits with 0. The
[full check](pcb-lint.md#the-check-command) proves on every run that the file
loads, with a canary rule on a temporary copy of the project, and repeats the
proof only when the file changes. Without the check command, run the canary
check by hand after every change to the rule file:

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
