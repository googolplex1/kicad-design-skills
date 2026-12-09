# PCB linter and check command

DRC answers whether a board can be built. The [PCB linter](../scripts/pcb_lint.py)
reports layout patterns that make a board hard to route, read, assemble or
debug, the way a code linter reports style problems that a compiler accepts.
Its placement findings and the ratsnest numbers are the measured part of the
[placement review](placement.md#placement-review). The
[check command](../scripts/pcb_check.py) runs the linter, and DRC beside it,
as the feedback loop during layout.

## The loop in short

1. After each placement or routing change, save the board and run the quick
   check: `pcb_check.py board.kicad_pcb --stage placement`, later
   `--stage routing`.
2. Fix every finding it reports as new. When a message is not enough, look
   the rule up in the [rules reference](pcb-lint-rules.md).
3. A finding that stays gets a [recorded reason](#accepting-a-finding), never
   `--accept`.
4. Before the next stage starts, run the strict full check, for example
   `--stage placement --strict --full`. It passes only when every warning is
   fixed or has a reason, DRC passes and the custom rule file loaded.
5. Read the report. A passing exit code is not enough.

## The check command

| Check | When | Runs | Typical time |
| --- | --- | --- | --- |
| Quick check | After each placement or routing change | The linter with its [stored set](#the-stored-set) | About 1 s at placement, 1 to 3 s when routed |
| Full check | At the end of a stage and at milestones | The linter, and `kicad-cli pcb drc` with schematic parity beside it | DRC's time: 3 to 12 s on boards of 90 to 550 parts |
| Rule check, `--rules` | After each change to the custom rule file | Only the canary check below, without the linter | A few seconds, none when the file is unchanged |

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
  KiCad changes. `--rules` runs this check alone and exits with 1 when the
  file did not load; [KiCad rules](kicad-rules.md#argument-forms) lists the
  argument forms that load.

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
| `--config FILE` | Thresholds, net and part patterns, rule severities, disabled rules and accepted findings; see the [example](../assets/pcblint.toml). Without it, the linter reads `pcblint.toml` beside the board when there is one |
| `--no-config` | Use the default settings, even with a `pcblint.toml` beside the board |
| `--stage placement` | Run the rules of one [stage](#stages): `placement`, `routing` (the default) or `release` |
| `--strict` | Fail on every warning, not only on new ones |
| `--select PL001,readability` | Show every finding of these rule codes or categories |
| `--all` | Show every finding, and the ratsnest numbers for each block, or each sheet without blocks |
| `--format json` | Machine-readable summary, findings with their categories and status, and metrics |
| `--state FILE` | Keep the stored set in this file instead of the user's cache folder |
| `--no-state` | Report every finding, without a stored set |
| `--accept` | Store every current finding as known; see [the stored set](#the-stored-set) |
| `--no-refill` | Use the zone fills saved in the file instead of refilling |

Keep the project's settings in `pcblint.toml` beside the board, so that every
run reads them without `--config`.

The text report is short by default. Its first line says how many warnings and
info findings are new and how many were fixed since the last run, gives the
totals, and says how many findings lint exceptions, config ignores and
disabled rules suppressed. The second line names the configuration file it
read, or says that it used the default settings. One line per category
follows, with the count of each rule. Then come the new warnings, the first 20 of them, the fixed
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
| `placement` | Placement, marking, test-point and mounting rules (PL, MK, TP, MH, LN), and the ratsnest numbers for each block or sheet | Not refilled, which keeps the run short |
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

The layout helper's [candidates](layout-scripts.md#comparing-candidates)
are measured against the stored set of their board, which they only read.

Use `--accept` only when starting work on an existing board, or with the
user's agreement, never to get past a new finding. The headline always says
how many warnings are known, which are accepted for now and not resolved.
A lasting acceptance needs a recorded reason.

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

An entry suppresses a finding when any one of the finding's subjects matches
one of its patterns. That is too broad for an exception about one part on
one net: `subjects = ["VBUS"]` hides every PL001 finding on VBUS, whichever
IC it is about. With `match = "all"`, the entry suppresses a finding only
when every subject of the finding, and every pin it names, matches a
pattern. PL001 findings name their IC pins, such as `U101.23`; the
`--format json` report lists each finding's `subjects` and `pins`. This
entry accepts U101's pins 23 to 25 on VBUS and nothing else, so the
finding comes back if pin 32 loses its capacitor:

```toml
[[ignore]]
rule = "PL001"
match = "all"
subjects = ["U101", "*/VBUS", "U101.2[345]"]
reason = "VBUS_IN, pins 23-25, is the power path and needs no bypass (TPS25730D pin table); C101 serves pins 32/33."
```

When the user decides that designators which do not fit beside their parts
go to an assembly drawing, record that decision once. An `[[ignore]]` for
MK001 that lists the hidden designators keeps a designator hidden by mistake
visible as a new finding, but needs updating when the list changes; one
with `subjects = ["*"]` and the decision as its reason accepts every hidden
designator. Either way MK002 still checks the visible ones.

`--accept` only defers findings; it records no reason. See
[the stored set](#the-stored-set).

## Rules

The [rules reference](pcb-lint-rules.md) lists what each rule reports and its
typical fix, how the rules decide, the thresholds, and which statements of
the skill are left to DRC and inspection. Read it when a finding needs
explaining; the loop above does not need it.
