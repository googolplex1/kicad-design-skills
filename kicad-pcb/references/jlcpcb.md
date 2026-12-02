# JLCPCB

Read this file only when the project orders from JLCPCB. It records
conventions that have stayed stable and points to the pages that hold the
current numbers. JLCPCB changes capabilities, prices and service tiers, and its
own pages sometimes disagree with each other. Look the values up when the
project starts, record them with the date in the project notes, and recheck
them before ordering.

## Where the current values are

| Need | Page |
| --- | --- |
| Track, space, drill, annular ring, mask and silkscreen minimums | [PCB capabilities](https://jlcpcb.com/capabilities/pcb-capabilities) |
| Assembly service tiers and their limits | [Assembly capabilities](https://jlcpcb.com/capabilities/pcb-assembly-capabilities) |
| Stackups for 4 and more layers | [Laminated structures](https://jlcpcb.com/help/article/364-multi-layer-pcb-standard-laminated-structures) |
| Trace geometry for a target impedance | [Impedance calculator](https://jlcpcb.com/pcb-impedance-calculator) |
| Board markings, such as order numbers and codes | [How to mark on PCB](https://jlcpcb.com/help/article/How-to-mark-on-PCB) |
| Parts stock, basic or extended status | [Parts library](https://jlcpcb.com/parts) |

When two JLCPCB pages disagree, use the stricter value or ask JLCPCB support,
and record which page was used.

## Conventions

- **Stackup:** for 4 and more layers, select one of JLCPCB's named stackups and
  record its name in the project notes, for example `JLC04161H-7628`. Enter its
  dielectric thicknesses in KiCad's stackup and calculate controlled-impedance
  geometry for that stackup.
- **Fabrication files:** Gerbers and Excellon drill files from the final saved
  board, with zones refilled. Follow JLCPCB's current KiCad export article for
  plot options; check the result in a Gerber viewer.
- **Assembly files:** the BOM needs the designator, value, footprint and the
  LCSC part number. The placement file needs the designator, centre position,
  rotation and side. KiCad's own placement export uses different column names,
  so convert it or use a plugin.
- **Plugin:** the [Fabrication Toolkit](https://github.com/bennymeg/Fabrication-Toolkit)
  writes the BOM and placement files in JLCPCB's format. Per-footprint fields
  such as `FT Rotation Offset` and `FT Position Offset` correct parts whose
  library orientation differs from JLCPCB's. Store these fields on the
  schematic symbol and update the PCB from the schematic before export.
  [KiKit](https://yaqwsx.github.io/KiKit/latest/fabrication/jlcpcb/) offers the
  same with a `JLCPCB_CORRECTION` field.
- **Placement preview:** check every polarized part, every IC and every
  bottom-side part in JLCPCB's placement preview before confirming the order.
  Rotation conventions for bottom-side parts have changed over time.
- **Parts:** choose LCSC part numbers during component selection. Extended
  parts add a setup fee per unique part; prefer basic parts for passives where
  the specification allows.
- **Vias:** vias are tented by default. Filled and capped vias for via-in-pad
  are an order option whose availability and cost depend on layer count.
  Confirm how it applies before relying on it for selected vias only.
- **Order number:** JLCPCB changed its marking options in 2026. Do not add the
  older placeholder text; follow the current marking article.
