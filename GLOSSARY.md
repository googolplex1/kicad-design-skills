# Glossary

Terms with a settled meaning in these skills.

| Term | Meaning |
| --- | --- |
| Anchor part | The part placed first in a functional block, usually the one with the most connections, such as an MCU or converter IC. The block is arranged around it. |
| Board index | For a design of several boards: a short table in the project notes that lists each board's KiCad project, its function, its alternative versions and the boards it connects to. |
| Block | A functional block as the layout helper records it: a named KiCad group of parts around an anchor part. A layout script places and routes the block's parts in the anchor's own coordinates, as the anchor lies at rotation 0, so moving or turning the anchor moves or turns the whole block. |
| Canary rule | A custom DRC rule that always produces a violation. If it does not appear in the report, KiCad did not load the rule file. |
| Candidate | A copy of a board that holds one alternative layout, such as a block turned another way. The layout helper's `compare` builds candidates in a `candidates` folder beside the board and measures each against the board's stored set without changing either. |
| Courtyard area | The area a part's courtyard covers, in square millimetres. `pcb_layout.py` adds it up per side and per block and compares each side's total with the area inside the outline. The total leaves out the room between parts that routing needs, so it is a lower bound on how full a side is. |
| Default severity | The severity a PCB linter rule reports unless the project's config sets another in `[severity]`. A rule defaults to warning when at least 80 % of its labelled corpus findings were real or style, and to info otherwise. |
| Drawing script | A Python script that draws a new schematic through the schematic writer. It is the record of that drawing: to change the drawing, edit the script and run it again. |
| Finding | One reported issue from DRC or the PCB linter. It has a rule code, a location and a message. |
| Layout helper | The bundled `pcblayout` package and its `pcb_layout.py` command. It places parts and draws tracks, vias, zones and the outline through KiCad's `pcbnew` module, and is the only bundled tool that writes the board. |
| Layout script | A short Python script that builds a placement or a routing through the layout helper. It is the record of that layout: to change the layout, edit the script and run it again. |
| Lint exception | A recorded reason that suppresses a PCB linter finding, like `# noqa` in code: a `pcblint` field on the part, an `[[ignore]]` entry or a disabled rule in the project's linter config. |
| Linter config | The project's `pcblint.toml` beside the board: thresholds, name patterns, severities and lint exceptions. The linter, the check command and `compare` read it without `--config`, and the report names the file it read. |
| Floorplan | The assignment of functional blocks to board regions before individual parts are placed. |
| Frame | A set of coordinates in a layout script measured from a point and turned by a rotation. A block is a frame measured from its anchor part. |
| Full check | `pcb_check.py --full`: the PCB linter, KiCad's DRC with schematic parity beside it, and a canary check that the custom rule file loads. Run at the end of a stage, with `--strict`, and at milestones. |
| Harness table | The definition of one board-to-board connection, pin by pin: signal, which side drives it, its rail and return, its state while either side is unpowered, unused contacts and driver combinations that must never occur. Both ends are checked against it. |
| Hot loop | The current loop in a switching converter that carries switched current, such as the input capacitor and both switches of a buck converter. |
| Pin-owned part | A part that serves one specific pin, such as a decoupling capacitor, feedback divider, crystal, series resistor or ESD diode. It belongs next to that pin. |
| Placement review | The measured check of a placement before routing: pin ownership, ratsnest crossings and length, signal flow, rotation and alignment. |
| Project brief | The one record of a design's constraints and preferences, reused through schematic, PCB and ordering. A design of several boards has one brief: the shared constraints once, then each board's differences. |
| Quick check | `pcb_check.py` without `--full`: the PCB linter alone, compared with its stored set. Run after each placement or routing change. |
| Reference plane | The copper area, usually ground, that carries a signal's return current directly under its trace. |
| Run | A continuous routed path between meaningful endpoints such as pads, vias and branch points. Not a single KiCad track segment, and not a whole net. |
| Supply pin | An IC pin that takes supply current: a schematic pin of type power input, or, where the board has no pin types, an IC pin on a supply net. PL001 expects a decoupling capacitor within reach of each. |
| Schematic writer | The bundled `schwriter` package and its `sch_writer.py` command. It draws new KiCad projects from a drawing script with symbols from the installed KiCad's libraries, has KiCad re-save every sheet, and refuses to overwrite a sheet edited since it last saved it. |
| Stage | How far a board is: placement, routing or release. It decides which PCB linter rules run, and a strict check at its end decides whether the next stage may start. |
| Stored set | The PCB linter's record of the findings it knows for one board. A finding not in it is new and stays new until it is fixed, gets a lint exception, or is accepted with `--accept`. Fixed findings leave it by themselves. |
