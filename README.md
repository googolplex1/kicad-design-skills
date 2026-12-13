# KiCad design skills

Agent instructions for readable schematics and practical PCB layouts, by
[googolplex1](https://github.com/googolplex1).

| Skill | Use |
| --- | --- |
| [kicad-schematic](kicad-schematic/SKILL.md) | Circuit architecture, component selection, schematic creation and symbol planning |
| [kicad-pcb](kicad-pcb/SKILL.md) | PCB placement, routing, layout cleanup and requested manufacturing outputs |

The schematic skill emphasizes functional hierarchy, visible local circuits,
recognizable symbols, clear label geometry and explicit decoupling ownership.
The PCB skill carries that intent through placement, routing and assembly.
Both use one preference brief per design; preferences are established once,
for all of a design's boards, and retained through schematic and PCB work.

<p>
  <img src="docs/images/bi-power-3d.webp" width="49%" alt="3D render of a four-layer power supply board, viewed at an angle">
  <img src="docs/images/bi-power-top.webp" width="49%" alt="3D render of the same power supply board, viewed from above">
</p>

An agent using both skills drew the schematic and laid out this four-layer,
60 × 60 mm power supply, following the author's instructions. It makes
positive and negative rails, 7 V and 3.3 V from USB-C or a 9–20 V input.
Edits by hand: one electrolytic capacitor moved to make room for a polarity
mark, the logo, and the connector labels on the back.

## Using the skills

Keep both complete skill folders together in your agent's skills directory;
they share references. They use the [Agent Skills format](https://agentskills.io/specification).
Install them from the committed files:

```text
python tools/install_skills.py <skills directory> [<skills directory> ...]
```

It replaces each skill folder in those directories with the folder as
committed at `HEAD`. Files removed from the repository disappear from the
installed copy too, and uncommitted edits and local caches such as
`.mypy_cache` stay behind. An installed copy goes stale with the next
commit. To keep it in step, name the skills directories once and turn on
the repository's hooks, which run the install after every commit and pull:

```text
git config --add kicad-skills.install ~/.claude/skills
git config --add kicad-skills.install ~/.agents/skills
git config core.hooksPath .githooks
```

A symbolic link to the working folder stays in step as well, but agents
then also see half-finished edits.
The `agents/openai.yaml` files provide optional OpenAI display metadata.

CAD creation requires separately installed KiCad and the supported editing and
validation tools. These folders provide guidance and a pin-map checker, not a
complete CAD engine. See [dependencies and current limitations](docs/dependencies.md),
including the unbundled creation extension. Clean-environment CAD execution
across agent hosts has not yet been tested.

## References

[Written schematic patterns](kicad-schematic/references/examples.md) explain
whole-circuit presentation. The [KLC applicability profile](kicad-schematic/references/klc-profile.md)
routes to 19 selected KiCad Library Conventions rules and their 20 illustrations
for offline use. Upstream rules and project exceptions are kept separate.

The PCB skill's references cover [placement](kicad-pcb/references/placement.md),
[electrical layout](kicad-pcb/references/electrical-layout.md),
[manufacturability](kicad-pcb/references/manufacturability.md) and
[encoding rules in KiCad](kicad-pcb/references/kicad-rules.md), with a tested
[starter rule file](kicad-pcb/assets/starter.kicad_dru). A [PCB linter](kicad-pcb/references/pcb-lint.md)
measures placement and routing quality that DRC does not check, and a check
command runs it with DRC as a feedback loop during layout. A
[layout helper](kicad-pcb/references/layout-scripts.md) lets an agent place parts
and draw tracks from short Python scripts instead of working out coordinates. Fabricator-specific
conventions are kept apart, for example for [JLCPCB](kicad-pcb/references/jlcpcb.md).

## License

Original instructions and helper code are licensed under [MIT](LICENSE).
Each skill folder includes its own copy of the license.

The imported KLC rules and illustrations are attributed to **KiCad Library
Conventions contributors** and included under **CC BY 3.0**. They retain their
separate [license, attribution and provenance](kicad-schematic/references/klc/NOTICE.md).
External tools and KiCad libraries retain their respective licenses.

## Helper checks

Run the tests of the bundled pin-map checker, PCB linter, layout helper and
installer from this directory with Python 3.11 or later:

```text
python -m unittest discover -s tests -v
```

These tests check the helpers on small constructed inputs; they do not
validate a complete schematic, PCB, or tool installation. The linter itself
needs KiCad's bundled Python to read a board. Run with that Python, the same
command also reads a small generated board through KiCad, runs the full check
on it with `kicad-cli`, and changes copies of it with the layout helper and
its example scripts; other Pythons skip those tests:

```text
"C:/Program Files/KiCad/10.0/bin/python.exe" -I -m unittest discover -s tests
```

[`tests/fixtures/make_smoke_board.py`](tests/fixtures/make_smoke_board.py)
generates that board and lists the findings each part is there to cause. Run
it again after changing it and commit the regenerated board.

To see how a linter change affects real boards, keep KiCad projects in
`.scratch`, which Git ignores, and run the corpus runner:

```text
"C:/Program Files/KiCad/10.0/bin/python.exe" -I tools/lint_corpus.py
```

It lints every board with the default settings and prints the change in
findings per rule and per board since its last run. Its snapshots name the
boards, so they stay in `.scratch/corpus-runs`.

To lint another set of boards, such as the agents' layouts in a benchmark
checkout, give the folder, a pattern and an output folder in `.scratch`:

```text
"C:/Program Files/KiCad/10.0/bin/python.exe" -I tools/lint_corpus.py C:/path/pcb_bench/runs ^
    --pattern "*/cases/*/work/case/project/*.kicad_pcb" --out .scratch/bench-runs
```

To measure how often a rule is right, label a sample of its findings. With a
Python that has PyMuPDF, run:

```text
python tools/label_findings.py build
```

It samples 15 findings for each of the ten rules with the most findings,
draws a 3D render, assembly, copper and context view of each, and writes a
labelling page to `.scratch/labels/index.html`. Save the labels the page
exports as `.scratch/labels/labels.json`; then
`python tools/label_findings.py table` prints each rule's precision and the
default severity it earns.
