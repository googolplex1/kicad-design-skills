# Layout scripts

Place parts and draw tracks from short Python scripts. Do not work out
coordinates, pad positions or clearances in your reasoning. A script is the
record of the layout: to change the layout, edit the script and run it again.

## The method

1. **Print the board first.** `pcb_layout.py` lists every part with its size
   and every net with its pads. Plan from these tables.
2. **Write the placement script in the first minutes and run it.** A rough
   placement that is on the board can be measured. A careful one in your head
   cannot, and it is lost when the context is.
3. **Work one functional block at a time.** Add the block's lines, run the
   script, read what it prints, run the quick check, then start the next block.
4. **Never work out where a pad is, or what a rotation does.** Name the pad,
   as in `U1.7`. `beside` puts a part at a pad, `at_edge` puts a connector at
   a board edge with its opening outwards, `row` lines parts up, and `near`
   gives a position next to a pad. None of them needs an angle from you.
5. **Never check a collision by reasoning.** `save()` prints the parts that
   overlap, by how much, and the parts off the board. Move a part by that
   much and run again. The check command measures everything else.
6. **Keep the reason with the line.** A comment such as `# input capacitor
   closes the hot loop` makes the script the layout's notes.

Use one script per stage: `place.py` for the outline and the placement, then
`route.py` for tracks, vias and zones. `route.py` starts with
`clear_tracks()`, and with `clear_zones()` when it draws zones, so running it
again rebuilds the routing instead of drawing it twice. Track ends named by
pad follow their parts: after a change in `place.py`, run both scripts again.

## Commands

Run everything with KiCad's bundled Python, which provides `pcbnew`:

```text
python scripts/pcb_layout.py board.kicad_pcb           # all parts and nets
python scripts/pcb_layout.py board.kicad_pcb U1 J2     # pads and shape of U1 and J2
python place.py board.kicad_pcb                        # your script; it saves the board
python scripts/pcb_check.py board.kicad_pcb --stage placement
```

The second form also shows each part as it lies at rotation 0: where its
courtyard and pads are around its origin. A connector whose courtyard reaches
further to one side than its pads has its body or opening there.

`pcb_layout.py` never writes the board. A layout script writes it only in
`save()`, after every line ran without an error, so a failed script leaves
the board as it was. Close the board in KiCad's editor first, or reload it
afterwards.

## The helper

A script imports `Layout` from the `pcblayout` package in the skill's
`scripts` folder. Copy the [placement example](../assets/layout-example/place.py)
and the [routing example](../assets/layout-example/route.py) as a start. The
unit tests run both on a test board.

```python
layout = Layout("board.kicad_pcb")
layout.outline([(0, 0), (50, 0), (50, 40), (0, 40)])
layout.at_edge("J1", "left", along=20, facing="down")   # J1's own lower side points out
layout.place("U1", 30, 25, rotation=90)        # anchor part
layout.beside("C1", "U1.3")                    # decoupling capacitor at its pin
layout.row(["R1", "R2", "R3"], 40, 25, direction="down", pitch=2.5)
layout.save()
```

Values are millimetres and degrees in KiCad's board coordinates: x grows to
the right and y grows downwards. Directions are `left`, `right`, `up` and
`down` as the editor shows the board, so `up` is towards smaller y. A part is
named by its reference; a pad by part and pad number, as in `U1.7`.

| Call | What it does |
| --- | --- |
| `place(part, x, y, rotation=None, side=None)` | Moves the part's origin. `side` is `front` or `back`. What is not given stays. |
| `at_edge(part, edge, along, facing=None, overhang=0.0)` | Puts the part's courtyard at the board edge in that direction, centred at `along` on the edge. `facing` names the part's own side, as it lies at rotation 0, that must point out of the board; the helper turns the part. `overhang` lets it stick out, or keeps it inside when negative. |
| `beside(part, "U1.7", direction=None, gap=0.2)` | Puts the part outside U1's courtyard at that pad, on the nearest edge unless a direction is given. Its pad on the same net lines up with the target pad and faces it. A part with no pad on that net is refused. |
| `beside(part, "C4", direction, gap=0.2)` | Puts the part next to another part, centred on it. Use it to stack parts that cannot all sit at their pins. |
| `row(parts, x, y, direction="right", pitch=None, gap=0.2)` | Lines parts up from (x, y) with one shared coordinate and an even pitch. Without `pitch`, equal parts end up `gap` apart. |
| `shift(parts, dx, dy)` | Moves a group and keeps its arrangement. |
| `track(*points, width=None, layer="F.Cu", bend=None)` | Draws a run through pad names and (x, y) positions. The net comes from the pads; pads of two nets in one run are refused, and so is a pad with no copper on the layer. `bend="straight"` or `"diagonal"` joins points with a 45-degree corner and says which piece comes first. |
| `via(position_or_pad, net=None, size=None, drill=None)` | Adds a through via. A position needs `net`. |
| `near("U1.7", direction, distance)` | Returns the position that far from a pad, for a track end or a via. |
| `zone(net, layer, points, priority=0)` | Adds a copper zone with the board's default zone settings. |
| `outline(points, *cutouts)` | Replaces the board outline with a closed polygon. |
| `text(text, x, y, layer="F.SilkS", size=1.0)` | Adds a board text. |
| `clear_tracks(nets=None)`, `clear_zones()`, `clear_texts()` | Delete what a script is about to draw again. They also delete work done by hand. |
| `part(ref)`, `pad("U1.7")`, `pads(ref)`, `nets()`, `own_frame(ref)` | Return current positions, sizes and nets, and a part's shape at rotation 0, for your own calculations in the script. |
| `problems()`, `save(path=None)` | `save` refills zones, writes the board and prints one summary line and the problems: each pair of overlapping parts with the size of the overlap, and the parts off the board. With `path` it writes a copy and leaves the board as it was. |

Without `width`, `size` or `drill`, the net class's values apply. A mistake,
such as an unknown part or a pad on the wrong net, raises `ValueError` with
the reason. Fix the line and run the script again.

## What it does not do

- It does not choose a placement or a route. Every position is yours, stated
  relative to pads and parts where possible.
- It creates no parts and no nets. Circuit changes belong in the schematic.
- It moves a locked part only when the script says `Layout(board,
  move_locked=True)`. A lock marks a fixed position.
- It draws straight tracks and through vias. Arcs, blind vias, differential
  pairs and length tuning are done in KiCad's editor.
- It does not move reference designators. They follow their part; review the
  markings after placement.
- Its problem list is a quick aid, not a check. Stage completion is decided
  by the [check command](pcb-lint.md#the-check-command).
