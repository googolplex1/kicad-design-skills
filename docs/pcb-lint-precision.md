# Precision of the PCB linter's rules

These notes are for maintaining the linter. They say why each rule of the
[rules reference](../kicad-pcb/references/pcb-lint-rules.md) defaults to a
warning or to info. A layout task does not need them.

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

RT009, added on 2026-12-09 after a user's review found off-angle traces that
no check reported, is not labelled yet and defaults to info. On the corpus
it reported 59 pieces on 6 of 26 boards, 35 of them on one board. A project
that wants it enforced sets `RT009 = "warning"` under `[severity]`.

Rerun the sample and the labels after changing a rule; see
[tools/label_findings.py](../tools/label_findings.py).
