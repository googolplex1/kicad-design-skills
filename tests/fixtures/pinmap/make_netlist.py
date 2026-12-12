"""Draw the pin-map check's test project with the schematic writer and save KiCad's XML netlist of it.

    python tests/fixtures/pinmap/make_netlist.py

Needs kicad-cli of KiCad 10. The project is drawn in a temporary folder;
only netlist.xml beside this script is kept, with the absolute source path
and the date replaced, so that the fixture names no local folder.

The parts: U1, an ATtiny85 with every pin connected except PB4, which has
a no-connect mark as an intentionally unused GPIO; U2, an LM317 in TO-263,
whose footprint's tab shares pad number 2; U3, a dual op-amp with all three
units placed and connected.
"""

from pathlib import Path
import re
import sys
import tempfile
import xml.etree.ElementTree as ET

ROOT = Path(__file__).resolve().parents[3]
sys.path.insert(0, str(ROOT / "kicad-schematic/scripts"))

from schwriter import Project, checks

HERE = Path(__file__).resolve().parent


def draw(folder: Path) -> Project:
    """Draw and save the project."""
    project = Project(folder, "pinmap")
    sheet = project.root
    mcu = sheet.place("MCU_Microchip_ATtiny:ATtiny85-20S", "U1", (101.6, 101.6),
                      footprint="Package_SO:SOIC-8_5.3x5.3mm_P1.27mm")
    for pin, net in (("1", "RESET"), ("2", "XTAL1"), ("5", "MOSI"), ("6", "MISO"), ("7", "SCK")):
        sheet.label(net, mcu[pin])
    sheet.no_connect(mcu["3"])  # PB4, intentionally unused
    sheet.power("+5V", mcu["VCC"])
    sheet.power("GND", mcu["GND"])
    regulator = sheet.place("Regulator_Linear:LM317_TO-263", "U2", (50.8, 101.6))
    sheet.label("RAW", regulator["VI"])
    sheet.power("+5V", regulator["VO"], symbol="power:+5V")
    sheet.label("ADJ", regulator["ADJ"])
    for unit, (x, y) in enumerate(((152.4, 76.2), (152.4, 114.3), (190.5, 101.6)), start=1):
        amp = sheet.place("Amplifier_Operational:LM358", "U3", (x, y), unit=unit,
                          footprint="Package_SO:SOIC-8_3.9x4.9mm_P1.27mm")
        if unit < 3:
            for pin, _ in amp.ends():
                sheet.label(f"A{unit}_{pin.number}", amp[pin.number])
        else:
            sheet.power("+5V", amp["V+"])
            sheet.power("GND", amp["V-"])
    project.save()
    return project


def main() -> None:
    with tempfile.TemporaryDirectory() as folder:
        project = draw(Path(folder))
        tree = checks.netlist(project.cli, Path(folder) / "pinmap.kicad_sch")
    source = tree.find("design/source")
    if source is not None:
        source.text = "pinmap.kicad_sch"
    date = tree.find("design/date")
    if date is not None:
        date.text = "2026-12-12"
    text = ET.tostring(tree, encoding="unicode")
    if re.search(r"(?<![A-Za-z])[A-Za-z]:[\\/]|(?<!/)/(home|Users|tmp)/", text):  # a drive, not http://
        raise SystemExit("the netlist still names a local folder; not written")
    (HERE / "netlist.xml").write_text(text + "\n", encoding="utf-8")
    print(f"Wrote {HERE / 'netlist.xml'}")


if __name__ == "__main__":
    main()
