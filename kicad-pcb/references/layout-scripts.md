# Layout scripts

Place parts and draw tracks from short Python scripts. Do not work out
coordinates, pad positions or clearances in your reasoning. A script is the
record of the layout: to change the layout, edit the script and run it again.

## The method

1. **Print the board first.** `pcb_layout.py` lists every part with its size
   and every net with its pads. Its second line compares the courtyard area
   of each side with the area inside the outline. Plan from these tables, and
   settle the board size before the floorplan; see
   [Placement](placement.md#order-of-work).
2. **Write the placement script in the first minutes and run it.** A rough
   placement that is on the board can be measured. A careful one in your head
   cannot, and it is lost when the context is.
3. **Make each functional block a block.** `layout.block("buck", "U2", x, y,
   rotation=180)` places the block's anchor part. The block's other parts,
   tracks and vias then take positions in the anchor's own coordinates, so
   moving or turning the whole block is a one-line edit. See [Blocks](#blocks).
4. **Work one block at a time.** Add the block's lines, run the script, read
   what it prints, run the quick check, look at the block with `--view`,
   then start the next block.
5. **Never work out where a pad is, or what a rotation does.** Name the pad,
   as in `U1.7`. `beside` puts a part at a pad, `at_edge` puts a connector at
   a board edge with its opening outwards, `row` lines parts up, and `near`
   gives a position next to a pad. None of them needs an angle from you.
6. **Never check a collision or a missing connection by reasoning.** `save()`
   prints the parts that overlap and by how much, the parts off the board,
   each block's unrouted connections, and, when few are left, what lies in
   the way of each one. Move a part by that much and run again. The check
   command measures everything else.
7. **Measure alternatives instead of arguing them.** When a block could sit
   or turn more than one way, build each way on a copy of the board with
   `compare` and choose from its table. See
   [Comparing candidates](#comparing-candidates).
8. **Keep the reason with the line.** A comment such as `# input capacitor
   closes the hot loop` makes the script the layout's notes.

Use one script per stage: `place.py` for the outline and the placement, then
`route.py` for tracks, vias and zones. `route.py` starts with
`clear_tracks()`, and with `clear_zones()` when it draws zones, so running it
again rebuilds the routing instead of drawing it twice. Track ends named by
pad follow their parts: after a change in `place.py`, run both scripts again.
When `route.py` imports `place.py`, run it with `python -B`: Python can
otherwise reuse a stale compiled copy of an edit made within the same second.

## Commands

Run everything with KiCad's bundled Python, which provides `pcbnew`:

```text
python scripts/pcb_layout.py board.kicad_pcb              # all parts and nets
python scripts/pcb_layout.py board.kicad_pcb U1 J2        # pads and shape of U1 and J2
python scripts/pcb_layout.py board.kicad_pcb --unrouted   # what is unrouted and what is in the way
python scripts/pcb_layout.py board.kicad_pcb --compare a.kicad_pcb b.kicad_pcb   # copies side by side
python scripts/pcb_layout.py board.kicad_pcb --view buck  # a picture of block buck: views/buck.png
python scripts/pcb_layout.py board.kicad_pcb --copper buck --layers In2.Cu,B.Cu   # its copper: views/buck-copper.png
python scripts/pcb_layout.py board.kicad_pcb --silk buck  # its silkscreen over the parts: views/buck-silk.png
python place.py board.kicad_pcb                           # your script; it saves the board
python scripts/pcb_check.py board.kicad_pcb --stage placement
```

The second form also shows each part as it lies at rotation 0: where its
courtyard and pads are around its origin. A connector whose courtyard reaches
further to one side than its pads has its body or opening there. The `own x`
and `own y` of an anchor's pads are the coordinates of its block. For a part
turned on the front, a line says where its own sides face on the board,
which is where the directions of a block around it point. The last
line adds up the courtyard areas of the named parts, for example of the parts
meant to sit under a shield can, to compare with the can's inner area.

`--unrouted` lists every connection that copper does not make yet, with what
its straight ratsnest line crosses: the courtyards of other parts, and on
each copper layer the tracks, vias and zones of other nets and track
keepouts. A layer marked `clear` is free for a direct route. Add
`--block NAME` to list only the connections that reach one block. It also
names bundles in reverse order: three lines or more between two parts, from
one side of each, whose pairs must mostly cross. Pins that leave a package
on the side away from the other part wrap around it, and their order
reverses. Every pair then crosses once, which costs a layer change for most
lines. Turn or mirror a part, move it, or swap interchangeable pins while the
schematic is still open.

`--view TARGET` writes a square picture of a block, a part, a pad such as
`U1.7`, or a point such as `20,15`, cut from KiCad's 3D render of the saved
board. The unrouted connections in it are drawn as yellow lines and listed
under the file name. Look at the picture after the numbers say a block is
done: it shows crowded labels, odd rotations and long detours that no count
catches. `--size MM` sets the side of the square, by default the target with
2 mm around it. A part on the back is seen from below, with left and right
swapped; `--side top` or `--side bottom` chooses. `-o FILE` names the
picture, which by default goes to `views/TARGET.png` beside the board. The
`views` folder holds a `.gitignore` that keeps Git out of it, so the project
needs no entry of its own. Each view renders the board twice and takes a few
seconds.

The 3D view hides copper under the solder mask. For routing, `--copper
TARGET` draws the copper layers flat instead: each layer in KiCad's colour,
zone fills as a tint and tracks, pads and vias strongly, drill holes black,
the outline and courtyards as thin lines and unrouted connections yellow.
`--layers` picks the layers, such as a signal layer and its reference plane.
For markings, `--silk TARGET` draws one side's silkscreen in black over the
pads, the fabrication layer and the courtyards, so that a reader can see
which marking belongs to which part. Both take `--size`, `--side` and `-o`
as `--view` does, need no `kicad-cli` and take a second or less.

`pcb_layout.py` never writes the board; `--view`, `--copper` and `--silk`
write only their picture. A
layout script writes the board only in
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
ic = layout.block("ic", "U1", 30, 25, rotation=90)       # anchor part of the block
ic.beside("C1", "U1.3")                                  # decoupling capacitor at its pin
ic.row(["R1", "R2", "R3"], 4, 0, direction="down", pitch=2.5)
layout.save()
```

Values are millimetres and degrees in KiCad's board coordinates: x grows to
the right and y grows downwards. Directions are `left`, `right`, `up` and
`down` as the editor shows the board, so `up` is towards smaller y. A part is
named by its reference; a pad by part and pad number, as in `U1.7`. When
several pads of a part share a number, as a connector's shield pads do, each
name adds `#1`, `#2` and so on in the footprint's order, as in `J2.1#2`. The
command, `pads()`, `nets()` and `unrouted()` print these names. Pads with one
number are not joined inside the footprint: a SOT-223's pin 2 and its tab,
`U4.2#1` and `U4.2#2`, need copper between them, or DRC lists them as
unconnected.

| Call | What it does |
| --- | --- |
| `place(part, x, y, rotation=None, side=None)` | Moves the part's origin. `side` is `front` or `back`. What is not given stays. |
| `at_edge(part, edge, along, facing=None, overhang=0.0)` | Puts the part's courtyard at the board edge in that direction (`left`, `right`, `up` or `top`, `down` or `bottom`), centred at `along` on the edge. `facing` names the part's own side, as it lies at rotation 0, that must point out of the board; the helper turns the part. `overhang` lets it stick out, or keeps it inside when negative. |
| `beside(part, "U1.7", direction=None, gap=0.2)` | Puts the part outside U1's courtyard at that pad, on the nearest edge unless a direction is given. Its pad on the same net lines up with the target pad and faces it. A part with no pad on that net is refused. |
| `beside(part, "C4", direction, gap=0.2)` | Puts the part next to another part, centred on it. Use it to stack parts that cannot all sit at their pins. |
| `beside(part, "C4", away_from="U1")` | Stacks the part behind C4, on the side away from U1's centre: a bulk capacitor behind the one at U1's pin, growing away from the package rather than along its pin row. |
| `row(parts, x, y, direction="right", pitch=None, gap=0.2)` | Lines parts up from (x, y) with one shared coordinate and an even pitch. Without `pitch`, equal parts end up `gap` apart. |
| `shift(parts, dx, dy)` | Moves a group and keeps its arrangement. |
| `block(name, anchor, x=None, y=None, rotation=None)` | Returns a [block](#blocks). With `x` and `y` it places the anchor first. |
| `frame(x, y, rotation=0)` | Returns a frame: the calls of a block, measured from a fixed point, without a group. |
| `compare(board, build, stage="placement", config=None, move_locked=False, **option)` | A function of the package, not a layout call: builds one [candidate](#comparing-candidates) per value of the one option and prints their table. |
| `new_board(board, copper_layers=2, thickness=1.6)` | A function of the package: creates an empty board with that many copper layers and that thickness in mm. See [A new board](#a-new-board). |
| `update_from_schematic(schematic=None)` | Brings the schematic's parts and nets onto the board, and later schematic changes; returns what changed. See [A new board](#a-new-board). |
| `add_board_part(lib_id, reference)` | Adds a board-only part, such as a mounting hole, once; place it like any other. |
| `box_model(footprint, size, height, standoff=0, offset=(0, 0))` | Gives every part with that footprint a box-shaped 3D body where KiCad finds no model, written beside the board; returns their references. Take the sizes from the package drawing. |
| `track(*points, width=None, layer="F.Cu", bend="auto", corners="cut", bare=False)` | Draws a run through pad names and (x, y) positions. The net comes from the pads; pads of two nets in one run are refused, and so is a pad with no copper on the layer. Every piece runs at 0, 45 or 90 degrees: `bend="auto"` splits a step between two points into straight halves around a 45-degree piece, with a short remainder at the pad or via end; `"straight"` or `"diagonal"` says which piece comes first; `"direct"` draws any angle. With `corners="cut"`, `save()` cuts the run's right angles to 45 degrees, except at corners where other copper joins; see [Corners](#corners). `bare=True` opens the solder mask over the run, as for a [guard ring](electrical-layout.md#high-impedance-and-low-leakage-nodes). |
| `via(position_or_pad, net=None, size=None, drill=None, tenting=None, filled=None, capped=None)` | Adds a through via. A position needs `net`. `tenting` is `both`, `front`, `back` or `none`; `filled=True, capped=True` mark a via in a pad. |
| `near("U1.7", direction, distance)` | Returns the position that far from a pad, for a track end or a via. |
| `zone(net, layer, points, priority=0, clearance=None, name=None, pads=None, min_width=None, thermal_gap=None, spoke_width=None, remove_islands=None)` | Adds a copper zone. Settings not given come from `zone_defaults()`, then from the board's default zone settings. `pads` is `solid`, `thermal` or `none`. |
| `zone_defaults(clearance=None, pads=None, min_width=None, thermal_gap=None, spoke_width=None, remove_islands=None)` | Sets what the script's later zones take where they give nothing. Call it before the first zone; see [Pours](#pours). |
| `keepout(name, points, layers=None, zones=False, tracks=False, vias=False, pads=False, footprints=False)` | Adds a named keepout that keeps the chosen kinds out of the polygon, on all copper layers unless `layers` names some. `circle(centre, radius)` from the package gives the corners around a hole; `pads()` gives a pad's `drill`. |
| `pad_connection("U1.7", connection, spoke_width=None, gap=None)` | Sets how zones join one pad, over the zone's setting. |
| `outline(points, *cutouts)` | Replaces the board outline with a closed polygon. |
| `text(text, x, y, layer="F.SilkS", size=1.0, rotation=0, bold=False)`, `line(*points, layer="F.SilkS", width=0.15)` | Add a board text or straight lines, such as a marking. |
| `designator(part, x=None, y=None, size=None, rotation=None, visible=True)` | Moves, sizes, turns, shows or hides a reference designator. It follows later moves of its part, so set it after placing. |
| `place_designators(parts=None, size=1.0, thickness=0.15)` | Puts each designator beside its part where it fits and hides the others; returns both lists. See [Markings](#markings). |
| `clear_tracks(nets=None)`, `clear_zones()`, `clear_keepouts(names=None)`, `clear_texts()`, `clear_lines()` | Delete what a script is about to draw again. They also delete work done by hand, so give `clear_keepouts` name patterns, such as `["* pour keepout"]`, when the board has keepouts drawn in the editor. `clear_zones` leaves keepouts alone. |
| `part(ref)`, `pad("U1.7")`, `pads(ref)`, `nets()`, `own_frame(ref)`, `blocks()` | Return current positions, sizes, nets and blocks, and a part's shape at rotation 0, for your own calculations in the script. |
| `courtyard_area(ref)`, `board_area()` | Return the area of a part's courtyard and the area inside the outline, in square millimetres. A part without a courtyard counts with its box; a footprint without pads, such as a logo, counts as 0. `board_area()` is `None` without an outline. |
| `unrouted()`, `explain(connection)` | Return the unrouted connections and what lies along one of them, as `--unrouted` prints them. |
| `problems()`, `save(path=None)` | `save` refills zones, writes the board and prints one summary line, the problems, each block's parts and unrouted connections inside it, the parts in no block, and the unrouted connections when there are 10 or fewer. A problem is a pair of parts whose courtyards overlap, with the size of the overlap, or only touch, which DRC reports as an overlap too; a part off the board; or a `beside` call whose target part the script never placed, so that the target's saved position, possibly an old one, decided where the part went. With `path` it writes a copy and leaves the board as it was. |

Without `width`, `size` or `drill`, the values of the net's class apply, as
KiCad resolves it: assigned to the net or matched by a pattern in the project's
net classes. A mistake,
such as an unknown part or a pad on the wrong net, raises `ValueError` with
the reason. Fix the line and run the script again.

`Layout(board, move_locked=["H1"])` lets the script move the locked parts it
names. `move_locked=True` unlocks every part; use it only when the user asked
for the fixed positions to change.

## Blocks

A block is a functional block as the helper records it: a named KiCad group
of parts around an anchor part. Its coordinates are the anchor's own, as the
part lies at rotation 0, which are the `own x` and `own y` columns that
`pcb_layout.py ANCHOR` prints. A block reads the anchor's position each time
it is used, so everything placed and drawn through it follows the anchor.

```python
# place.py
BUCK_ROTATION = 180                               # turning the block is this one edit
buck = layout.block("buck", "U2", 87.4, 68.25, rotation=BUCK_ROTATION)
buck.place("C11", 3.3, 0, rotation=270)           # 3.3 mm along U2's own x
buck.beside("C14", "U2.4")
buck.row(["R5", "R6"], -3.7, 0.3, direction="down", pitch=1.8, rotation=180)

# route.py
buck = layout.block("buck", "U2")                 # the anchor stays where place.py put it
buck.track("U2.8", (1.45, 0.25), "C11.1", width=0.6, bend="straight")
buck.via(buck.near("C11.2", "down", 0.96), net="GND")
```

- A block takes the calls `place`, `beside`, `row`, `near`, `track`, `via`,
  `zone`, `keepout`, `text`, `line` and `designator`, with positions, directions and
  rotations in the block's coordinates. `at("U2.4")` returns a pad's
  position in them.
- A part placed in a block always has a stated rotation, 0 by default, so
  that turning the anchor turns the part with it.
- Directions in `beside` and `row` need an anchor turned by a multiple of
  90 degrees. They are the anchor's own directions, so they turn with it;
  see [A turned anchor](#a-turned-anchor).
- Parts placed through a block join it. `add("J1", "C3")` or
  `add(["J1", "C3"])` takes in parts placed otherwise, such as a connector
  placed with `at_edge`, and `remove` lets them go the same way. A part
  belongs to one block.
- The group stays on the board after the script ends. The linter reports
  its ratsnest per block, and KiCad's editor moves the group as one.
- The group holds parts only. Re-run `route.py` after moving a block in the
  editor; its copper is drawn from the script.

A block turns as a whole, and its own connections stay routed. Its links to
the rest of the board and its neighbours do not turn with it: zones and
tracks drawn outside the block keep their place. `save()` reports what that
breaks.

### A turned anchor

With the anchor at rotation 0, a block's directions are the board's. Once
the anchor turns, they turn with it, and a direction written in the block no
longer names the side it names on the board. With U2 at rotation 90:

```python
buck = layout.block("buck", "U2", 40, 30, rotation=90)
buck.beside("L1", "U2.5", "right")  # U2's own right faces up: L1 goes ABOVE U2 on the board
buck.place("C3", 0, 4)              # 4 mm along U2's own y, which points right: C3 is right of U2
buck.direction("right")             # returns "up"
```

| Anchor rotation | Block `right` faces | `down` faces | `left` faces | `up` faces |
| --- | --- | --- | --- | --- |
| 0 | right | down | left | up |
| 90 | up | right | down | left |
| 180 | left | up | right | down |
| 270 | down | left | up | right |

To put a part on a given side of the board, look up the block direction
that faces it, or ask: `pcb_layout.py board.kicad_pcb U2` prints where a
turned part's own sides face. Then check the result with `--view`. For one
part in board directions, place it with the layout's own call and take it
into the block: `layout.beside("C9", "U2.3", "down")`, then `buck.add("C9")`.

## Corners

`track()` draws each piece at 0, 45 or 90 degrees, so name the points that
matter, such as pads, vias and the corners of a detour, and let it split the
steps between them. RT009 reports pieces at other angles.

Right angles are cut to 45 degrees when the board is saved, not when the
track is drawn. Only then does the helper know every place where other
copper joins a run. A corner where another track ends, or a via or pad sits,
stays square. A run whose cut would move its path away from a track that ends
on it, as at a T-junction, keeps all its points, and `save()` says how many
runs did. The cut is about twice the track width. Where two cuts would leave
a piece shorter than 0.3 mm between them, a Z-shape becomes one 45-degree
piece, so no jog is left for RT003. Give `corners="keep"` for a run whose
right angles are deliberate.

## Pours

A zone copies the board's default zone settings for everything the script
does not give. Board Setup > Text & Graphics > Defaults sets them in the
project's `.kicad_pro`; a new project has KiCad's 0.5 mm clearance, 0.5 mm
thermal gap and 0.5 mm spokes. On a board
with 0603 parts or fine-pitch ICs, that clearance keeps the fill off small
pads beside other nets, and a via placed next to a pad to reach the fill
stays unconnected. `save()` notes every zone that kept the 0.5 mm clearance.
State the settings at the top of the routing script, from the net classes
and the fabricator's limits:

```python
layout.clear_zones()
layout.zone_defaults(clearance=0.2, thermal_gap=0.3, spoke_width=0.3, min_width=0.25)
layout.zone("GND", "B.Cu", ground_outline, name="GND plane")
```

Lessons from routing a dense 4-layer board with pours:

- A fill cannot reach a fine-pitch pin, at 0.4 to 0.5 mm pitch, between
  pins of other nets: its clearance leaves no copper there. Give each such pin
  a short escape track into the pad or out to the pour.
- A pour outline drawn 0.05 mm around a pad leaves no room for spokes, and
  DRC reports a starved thermal. Draw it a spoke length beyond the pad.
- Two relief gaps between close pads leave a thin band of fill that fails a
  neck rule. Narrow the gap for those pads, or set the zone's `min_width` to
  the neck rule's width, so that the filler drops such bands.
- DRC reports a zone's `connection_width` finding at the zone's first corner,
  not at the neck. Look for the neck near the pads the zone joins.
- A second pour of the same net over a fill makes the starved-thermal counts
  hard to read. Draw one pour per net and layer where they overlap.
- On a pour layer, a long track of another net that reaches two edges of the
  pour cuts it in two, and a piece without its own connection drops out of
  the fill. Keep long tracks off pour layers, or stitch the pour across the
  track with vias on both sides and a bridge on another layer.

On one board, fills came as close to unplated holes as the board's hole
clearance floor in Board Setup > Constraints, 0.19 mm, although a custom
rule asked for 0.2 mm, and DRC then reported them. Keep fills away from
mounting holes and plastic pegs with keepouts, named so that the script can
remove its own before drawing them again:

```python
from pcblayout import Layout, circle

layout.clear_keepouts(["* pour keepout"])
for hole in layout.pads("H1"):
    layout.keepout("H1 pour keepout", circle(hole.at, hole.drill / 2 + 1.4), zones=True)  # screw head and washer
```

## Outlines and mechanics

`outline(points, *cutouts)` takes the board as one polygon and each cutout
as another; tracks, pours and courtyards respect both. A slot round three
sides of a tongue, a "diving board" that keeps board stress off a
reference, a strain gauge or a sensor, is one cutout:

```python
def slot_around(left, top, right, bottom, root, width):
    """Return a U-shaped slot round a tongue that stays joined to the board between root[0] and root[1]."""
    a, b, c, d, s = left, right, top, bottom, width
    return [(root[0], d), (a, d), (a, c), (b, c), (b, d), (root[1], d), (root[1], d + s),
            (b + s, d + s), (b + s, c - s), (a - s, c - s), (a - s, d + s), (root[0], d + s)]

layout.outline([(0, 0), (80, 0), (80, 65), (0, 65)], slot_around(25, 15, 55, 40, (35, 45), 1.0))
```

When several boards share mechanics, such as one set of posts and a cover,
or two versions of a board that fit the same place, keep the shared numbers
in one module that every board's script imports: outline sizes, hole
centres, the room each post, spacer and washer needs, connector positions
and cable exits, and the cover's walls and height. Then each board draws them
the same way:

```python
# mechanics.py, imported by each board's place.py
INSET, SEAT = 5.0, 4.0   # hole centre from each edge; radius kept clear for post, spacer and washer

def frame(layout, width, height, *cutouts):
    """Draw a board's outline and seat its four posts; the cover's walls drop outside the edge."""
    layout.outline([(0, 0), (width, 0), (width, height), (0, height)], *cutouts)
    layout.clear_keepouts(["H* seat"])
    corners = [(INSET, INSET), (width - INSET, INSET), (width - INSET, height - INSET), (INSET, height - INSET)]
    for number, at in enumerate(corners, start=1):
        layout.add_board_part("MountingHole:MountingHole_3.2mm_M3", f"H{number}")
        layout.place(f"H{number}", *at)
        layout.keepout(f"H{number} seat", circle(at, SEAT), zones=True, tracks=True, vias=True)
```

A shield-can footprint checks only the can. Check the cover, the posts and
the cables of every version that can be fitted in the 3D view, with model
heights from the drawings.

## Markings

Place the designators from a script once the copper is drawn, in
`markings.py` or at the end of `route.py`:

```python
designators = layout.place_designators()  # 1.0 mm text with a 0.15 mm stroke
print(designators.text())                 # how many were shown, and which were hidden
layout.save()
```

Each designator goes on its part's side, upright or turned by 90 degrees,
beside the part or in line with it above and below. Upright text above or
below comes first; turned text in line with an upright part is the spot that
fits a narrow column, such as between a slot and an IC's pads. It takes the
nearest spot that keeps 0.2 mm from pads, mask openings and holes,
0.15 mm from other silkscreen and 0.3 mm from the edge, stays off every
part's body, and lies within 1 mm of its own part with no other part nearer,
as MK002 measures it. A part of 12 mm² or more with no room beside it takes
its designator inside its outline. Connectors and ICs go first, then the
other parts from largest to smallest. Mounting holes and net ties get none.
`parts=` limits the call to some parts, and keyword options change the
clearances; see `markings.place_designators`.

A hidden designator needs a decision with the user, recorded as described in
[accepting a finding](pcb-lint.md#accepting-a-finding), and an assembly
drawing that shows it:

```text
python scripts/pcb_layout.py board.kicad_pcb --assembly   # assembly/board-assembly-top.pdf, -bottom.pdf
```

It plots every part's outline and reference from the fabrication layers,
with pads sketched, values left out and parts not fitted crossed out; the
bottom is mirrored, as seen from below. It leaves out the title block, which
at the page-filling scale would cover a corner of the board. Function
markings, such as connector pin labels and polarity, stay the script's own
`text()` and `line()` calls.

## Comparing candidates

A candidate is a copy of the board with one alternative layout. `compare`
builds one candidate for each value of one option and prints a table that
measures them side by side with the board as it is. Write the placement as a
function whose parameter is the choice, so that the same lines serve the
board and the candidates:

```python
# place.py
def place(layout: Layout, buck_rotation: float = 180) -> None:
    buck = layout.block("buck", "U2", 87.4, 68.25, rotation=buck_rotation)
    buck.place("C11", 3.3, 0, rotation=270)
    ...

if __name__ == "__main__":
    layout = Layout(sys.argv[1])
    place(layout)
    layout.save()

# compare_buck.py, run with python -B
from pcblayout import compare
from place import place
compare(sys.argv[1], place, buck_rotation=[0, 90, 180, 270])
```

`compare` copies the board, with its `.kicad_pro` and `.kicad_dru`, into a
`candidates` folder beside it, calls `place(layout, buck_rotation=90)` on
each copy and saves the copy. The function may also call the routing
functions, so that a candidate is measured routed. A value whose function
raises `ValueError` appears as failed, with the reason under the table.

```text
Candidates for board.kicad_pcb, placement stage, compared with its stored set
                           current  buck_rotation=0  buck_rotation=90  ...
overlapping pairs          0        2                4
parts off the board        0        0                0
new warnings               0        1                1
fixed findings             0        2                1
unrouted connections       0        2                2
unrouted inside blocks     0        0                0
ratsnest mm                37.3     37.3             37.3
ratsnest crossings         0        0                0
buck: mm, crossings        18.2, 0  18.2, 0          18.2, 0
(no block): mm, crossings  19.1, 0  19.1, 0          19.1, 0
Files: candidates/board-buck_rotation-0.kicad_pcb, ...
```

New warnings and fixed findings count against the board's
[stored set](pcb-lint.md#the-stored-set), as the quick check would, but the
stored set is only read. Run the quick check on the board first; without a
stored set, every warning counts as new. `stage=` and `config=` take the
check command's stage and configuration file; without `config=`, the
`pcblint.toml` beside the board applies, as in the check command. Unrouted connections need the
routing in the candidate; on a placement alone they count every connection.

Choose a candidate by editing the default in the script and running it on
the board. Do not copy a candidate over the board: the script is the record.
To compare copies made another way, such as with `layout.save(path)`, pass
them to `pcb_layout.py --compare`. Delete the `candidates` folder once the
choice is made. Like `views`, it holds a `.gitignore`, so Git leaves it out
until then.

## A new board

When the project has no board yet, create an empty one with its copper layer
count and thickness, then bring the parts in from the schematic:

```python
from pcblayout import Layout, new_board

new_board("motor.kicad_pcb", copper_layers=4, thickness=1.6)
layout = Layout("motor.kicad_pcb")
print("\n".join(layout.update_from_schematic()))   # every part, beside the board, with its nets
for hole in ("H1", "H2", "H3", "H4"):
    layout.add_board_part("MountingHole:MountingHole_3.2mm_M3", hole)
layout.save()
```

`update_from_schematic` exports the schematic's netlist with `kicad-cli` and
loads each footprint from the project's `fp-lib-table`, the global one or
KiCad's stock libraries. Parts arrive in rows to the right of the board
outline, or of x = 0 before there is one. Each pad gets its pin's net, name and
type, so PL001 can tell supply inputs apart. Value, DNP mark, sheet and the
schematic's fields come along. Fields such as an MPN go on the fabrication
layer, hidden: a field added with `SetField` alone appears on the front
silkscreen. `add_board_part` adds parts that belong to the board alone, such as
mounting holes and fiducials. They are marked board-only and left out of the
bill of materials, so schematic parity ignores them. Run the
[full check](pcb-lint.md#the-check-command) afterwards; its schematic parity
must be clean.

It reads KiCad's S-expression netlist because that format keeps net names as
the board stores them: a slash inside a label or pin name stays `{slash}`,
as in `/A{slash}B` or `unconnected-(U8-GPIO26{slash}ADC0-Pad41)`. The XML
netlist writes `/A/B`, which reads like a sheet path, and gives pin names with
the pin number appended.

Name the board after the project, `motor.kicad_pcb` beside
`motor.kicad_pro`; `new_board` refuses another name when the folder holds a
project, and it never overwrites a board. KiCad 10's Python cannot set the
stackup, so the board has none. Set it in Board Setup under Physical
Stackup when the fabrication needs one, such as for controlled impedance or
a fabricator's named stackup ([JLCPCB](jlcpcb.md)).

The `.kicad_pro` has two writers. It holds the schematic's settings next to
the board's net classes and design rules. `new_board` creates one only when
the folder has none, and the layout helper never writes it. KiCad's editor
writes it on every save, and keeps keys it does not know. When a schematic
tool writes the `.kicad_pro` after the board exists, check that the net
classes and design rules still say what the board needs.

### Updating the board from the schematic

After a schematic change, such as a pin swap made for routing, run the same
call on the placed board:

```python
layout = Layout("motor.kicad_pcb")
print("\n".join(layout.update_from_schematic()))
layout.save()
```

It prints one line per change: a pad's net (`U2.6: net /A0 -> /A2`), a
footprint replaced in place, on the same side and turned alike, parts added
beside the board, pins without a pad, and parts on the board that the
schematic lacks. It deletes nothing that is not board-only; delete such a
part in KiCad's editor. Tracks stay where they are, so a changed net leaves
copper on the old net: re-run `route.py`, then the full check. Run it before
placing when the schematic changed during layout, and whenever schematic
parity reports a difference.

`kicad-tool pcb sync` (revision `a74dbcb` and its `main` branch in December
2026) stopped with `block does not start with (footprint` as soon as one
part lay on the back; `update_from_schematic` has no such limit.

## Custom footprints

When no library footprint fits a part, make one in a project library and
assign it in the schematic. Do not draw the part's pads on the board.

1. Keep the footprint in `<project>.pretty` beside the project, and list that
   folder in the project's `fp-lib-table` with the path
   `${KIPRJMOD}/<project>.pretty`, so that the project carries it.
2. Build it from the datasheet's land pattern: pads numbered like the
   symbol's pins, a courtyard around pads and body on `F.CrtYd`, the body
   outline and `${REFERENCE}` on `F.Fab`, and a silkscreen outline and
   pin 1 mark that stay off the pads.
3. Save it through KiCad's own file format. For the first footprint of a new
   library, name the format: `pcbnew.FootprintSave` cannot tell the type of
   an empty folder and fails.

   ```python
   import pcbnew

   io = pcbnew.PCB_IO_MGR.FindPlugin(pcbnew.PCB_IO_MGR.KICAD_SEXP)
   io.FootprintSave("motor.pretty", footprint)
   ```

4. Assign `motor:<name>` to the symbol and update the board from the
   schematic. Then print the part with `pcb_layout.py board.kicad_pcb U7` and
   compare its pads and courtyard with the datasheet before placing it.
5. Give it a 3D model, path `${KIPRJMOD}/<project>.3dshapes/<name>.step` or
   `.wrl`: a library model of the same package, or a simple body of the
   datasheet's size and height. KiCad 10's VRML reader did not place `Box`
   and `Cylinder` primitives as VRML defines them: boxes came out centred on
   the board surface and cylinders not at all. `box_model()` writes a simple
   body as explicit face sets (`IndexedFaceSet`); look at it in a `--view`.
   MF003 reports parts without a model. Library footprints can name a model
   that KiCad does not ship: KiCad 10.0.7 named STEP files that do not exist
   for `QFN-60-1EP_7x7mm_P0.4mm_EP3.4x3.4mm` and
   `RJ45_Wuerth_7499010121A_Horizontal`. Give those a body with `box_model()`
   too.

## What it does not do

- It does not choose a placement or a route. Every position is yours, stated
  relative to pads, parts and anchors where possible. It has no autorouter:
  on a dense board, most of the routing time goes into clearance arithmetic,
  so route the critical nets first and keep the rest in short, simple runs.
- It creates parts and nets only from the schematic, through
  `update_from_schematic`, and board-only parts through `add_board_part`.
  Circuit changes belong in the schematic.
- It sets no board stackup, because KiCad 10's Python cannot.
- It moves a locked part only when the script names it in `move_locked`. A
  lock marks a fixed position.
- A block's anchor must be on the front. Parts of the block may go to the
  back.
- It draws straight tracks and through vias. Arcs, blind vias, differential
  pairs and length tuning are done in KiCad's editor.
- It places no function markings, such as pin labels or polarity, by
  itself. Reference designators follow their part; `place_designators`
  places them all, `designator` moves one. Review the markings with `--silk`.
- Its problem list is a quick aid, not a check. Stage completion is decided
  by the [check command](pcb-lint.md#the-check-command).
