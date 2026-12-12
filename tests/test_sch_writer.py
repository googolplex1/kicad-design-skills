"""Tests of the schematic writer. Drawing tests need KiCad 10's kicad-cli and check KiCad's own netlist."""

import contextlib
import io
from pathlib import Path
import shutil
import sys
import tempfile
import unittest

root = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(root / "kicad-schematic/scripts"))

from schwriter import Project, checks, cli, geometry, library, sexpr
from schwriter.sexpr import Atom

LIBRARY = """(kicad_symbol_lib (version 20251024) (generator "test")
  (symbol "BASE" (pin_names (offset 0.5)) (exclude_from_sim no) (in_bom yes) (on_board yes)
    (property "Reference" "U" (at 0 5.08 0) (effects (font (size 1.27 1.27))))
    (property "Value" "BASE" (at 0 -5.08 0) (effects (font (size 1.27 1.27))))
    (property "Footprint" "Package:BASE" (at 0 0 0) (hide yes) (effects (font (size 1.27 1.27))))
    (symbol "BASE_0_1" (rectangle (start -2.54 2.54) (end 2.54 -2.54) (stroke (width 0)) (fill (type none))))
    (symbol "BASE_1_1"
      (pin input line (at -5.08 0 0) (length 2.54) (name "IN" (effects (font (size 1.27 1.27))))
        (number "1" (effects (font (size 1.27 1.27)))))
      (pin output line (at 5.08 0 180) (length 2.54) (name "OUT" (effects (font (size 1.27 1.27))))
        (number "2" (effects (font (size 1.27 1.27))))))
    (symbol "BASE_2_1"
      (pin power_in line (at 0 5.08 270) (length 2.54) (hide yes) (name "VCC" (effects (font (size 1.27 1.27))))
        (number "3" (effects (font (size 1.27 1.27)))))))
  (symbol "DERIVED" (extends "BASE") (in_bom no)
    (property "Reference" "U" (at 0 5.08 0) (effects (font (size 1.27 1.27))))
    (property "Value" "DERIVED" (at 0 -5.08 0) (effects (font (size 1.27 1.27))))
    (property "Description" "A derived symbol" (at 0 0 0) (hide yes) (effects (font (size 1.27 1.27))))))
"""


def kicad() -> Path | None:
    """Return a kicad-cli whose file format the writer knows, or None."""
    try:
        found = library.find_kicad_cli()
        major, _ = library.kicad_version(found)
    except (OSError, RuntimeError):
        return None
    return found if major in library.FILE_VERSIONS else None


KICAD = kicad()
NEEDS_KICAD = unittest.skipUnless(KICAD, "needs kicad-cli of KiCad 10")


class SexprTests(unittest.TestCase):
    def test_round_trip_keeps_atoms_strings_escapes_and_order(self) -> None:
        text = '(a "x \\"q\\" \\\\" 1.270 yes (b 1 2) hide (c "line\\nbreak"))'
        tree = sexpr.parse(text)
        self.assertEqual(tree[1], 'x "q" \\')
        self.assertIsInstance(tree[2], Atom)
        self.assertEqual(sexpr.parse(sexpr.dump(tree)), tree)
        self.assertEqual([item if isinstance(item, str) else item[0] for item in tree], ["a", tree[1], "1.270", "yes",
                                                                                          "b", "hide", "c"])

    def test_first_token_is_always_a_bare_keyword(self) -> None:
        self.assertEqual(sexpr.dump(["kicad_sch", ["version", Atom("1")], ["paper", "A3"]]),
                         '(kicad_sch\n\t(version 1)\n\t(paper "A3")\n)')

    def test_numbers_have_no_trailing_zeros_or_negative_zero(self) -> None:
        self.assertEqual([sexpr.number(v) for v in (1.27, 2.0, -0.0, 0.00001, -3.81)], ["1.27", "2", "0", "0", "-3.81"])

    def test_unbalanced_text_is_refused(self) -> None:
        for text in ("(a (b)", ")", "x (a)"):
            with self.subTest(text=text), self.assertRaises(ValueError):
                sexpr.parse(text)


class GeometryTests(unittest.TestCase):
    def test_rotations_turn_counter_clockwise_and_mirrors_follow(self) -> None:
        # A pin end 2 mm right of and 1 mm above the origin, in symbol coordinates (y upwards).
        cases = {(0, None): (2, -1), (90, None): (-1, -2), (180, None): (-2, 1), (270, None): (1, 2),
                 (0, "x"): (2, 1), (0, "y"): (-2, -1), (90, "x"): (-1, 2), (90, "y"): (1, -2)}
        for (rotation, mirror), expected in cases.items():
            with self.subTest(rotation=rotation, mirror=mirror):
                self.assertEqual(geometry.transform(2, 1, rotation, mirror), expected)

    def test_grid_and_segments(self) -> None:
        self.assertTrue(geometry.on_grid((2.54, 101.6)))
        self.assertFalse(geometry.on_grid((2.5, 0)))
        self.assertTrue(geometry.inside((1.27, 0), (0, 0), (2.54, 0)))
        self.assertFalse(geometry.inside((0, 0), (0, 0), (2.54, 0)))
        self.assertFalse(geometry.inside((1.27, 1.27), (0, 0), (2.54, 0)))


class LibraryTests(unittest.TestCase):
    def setUp(self) -> None:
        self.folder = Path(tempfile.mkdtemp())
        self.addCleanup(shutil.rmtree, self.folder, ignore_errors=True)
        (self.folder / "Test.kicad_sym").write_text(LIBRARY, encoding="utf-8")
        (self.folder / "Device.kicad_sym").write_text("(kicad_symbol_lib)", encoding="utf-8")

    def test_derived_symbol_is_flattened_and_renamed_as_a_schematic_embeds_it(self) -> None:
        symbol = library.Libraries(self.folder).symbol("Test:DERIVED")
        self.assertEqual(symbol.node[1], "Test:DERIVED")
        self.assertEqual([s[1] for s in sexpr.children(symbol.node, "symbol")], ["DERIVED_0_1", "DERIVED_1_1",
                                                                                  "DERIVED_2_1"])
        self.assertIsNone(sexpr.child(symbol.node, "extends"))
        self.assertEqual(sexpr.value(symbol.node, "in_bom"), "no")
        self.assertEqual(str(symbol.property("Value")[2]), "DERIVED")
        self.assertEqual(str(symbol.property("Footprint")[2]), "Package:BASE")  # inherited from the parent
        self.assertEqual(symbol.units, 2)
        self.assertEqual([(p.number, p.name, p.unit, p.hidden) for p in symbol.unit_pins(2)], [("3", "VCC", 2, True)])
        self.assertIn((-2.54, 2.54), symbol.outline(1))

    def test_project_table_comes_first_and_unknown_names_get_suggestions(self) -> None:
        project = self.folder / "project"
        project.mkdir()
        shutil.copy(self.folder / "Test.kicad_sym", project / "Mine.kicad_sym")
        (project / "sym-lib-table").write_text(
            '(sym_lib_table (version 7) (lib (name "Mine") (type "KiCad") (uri "${KIPRJMOD}/Mine.kicad_sym") '
            '(options "") (descr "")))', encoding="utf-8")
        libraries = library.Libraries(self.folder, project)
        self.assertEqual(libraries.symbol("Mine:BASE").lib_id, "Mine:BASE")
        with self.assertRaisesRegex(ValueError, "close names: BASE"):
            libraries.symbol("Mine:BASS")
        with self.assertRaisesRegex(ValueError, "no symbol library 'Other'"):
            libraries.symbol("Other:X")
        with self.assertRaisesRegex(ValueError, "Library:Name"):
            libraries.symbol("BASE")


@NEEDS_KICAD
class DrawingTests(unittest.TestCase):
    def setUp(self) -> None:
        self.folder = Path(tempfile.mkdtemp()) / "board"
        self.addCleanup(shutil.rmtree, self.folder.parent, ignore_errors=True)

    def project(self, **options: object) -> Project:
        return Project(self.folder, "board", cli=KICAD, **options)  # type: ignore[arg-type]

    def save(self, project: Project) -> str:
        with contextlib.redirect_stdout(io.StringIO()):
            return project.save()

    def test_every_rotation_and_mirror_reaches_the_pins_kicad_finds(self) -> None:
        project = self.project()
        combos = [(r, m) for m in (None, "x", "y") for r in (0, 90, 180, 270)]
        for i, (rotation, mirror) in enumerate(combos):
            at = (38.1 + (i % 4) * 50.8, 38.1 + (i // 4) * 50.8)
            part = project.root.place("Regulator_Linear:LM317_TO-263", f"U{i + 1}", at, rotation=rotation,
                                      mirror=mirror)
            for name in ("VI", "VO", "ADJ"):
                project.root.label(f"N{i + 1}_{name}", part[name])
        self.save(project)
        nets = project.netlist()
        for i in range(len(combos)):
            for number, name in (("1", "ADJ"), ("2", "VO"), ("3", "VI")):
                self.assertEqual(nets[f"U{i + 1}.{number}"], f"/N{i + 1}_{name}", combos[i])

    def test_tee_hierarchy_power_value_and_derived_symbol_connect_in_kicad(self) -> None:
        project = self.project()
        sheet = project.root
        left = sheet.place("Device:R", "R1", (50.8, 50.8), rotation=90)
        right = sheet.place("Device:R", "R2", (91.44, 50.8), rotation=90)
        down = sheet.place("Device:R", "R3", (71.12, 71.12))
        sheet.wire(left["2"], right["1"])
        sheet.wire((71.12, 50.8), down["1"])  # ends on the middle of the first wire
        regulator = sheet.place("Regulator_Linear:TLV76133DCY", "U1", (127.0, 50.8))  # extends another symbol
        sheet.power("+VA", regulator["VI"], symbol="power:VCC")
        sheet.power("GND", regulator["GND"])
        sheet.wire(regulator["VO"], (139.7, 50.8))
        child = sheet.sheet("Load", "load.kicad_sch", (152.4, 38.1), (25.4, 20.32))
        load = child.place("Device:R", "R10", (101.6, 101.6))
        child.power("GND", load["2"])
        sheet.connect((139.7, 50.8), child.port("VOUT", load["1"]), first="vertical")
        self.save(project)
        loose = sorted(problem.split(": ")[1].split(" ")[0] for problem in project.problems())
        self.assertEqual(loose, ["R1.1", "R2.2", "R3.2"])  # nothing else loose, and no wire crosses a body
        nets = project.netlist()
        self.assertEqual(len({nets["R1.2"], nets["R2.1"], nets["R3.1"]}), 1)
        self.assertEqual(len({nets["R1.1"], nets["R1.2"], nets["R2.2"]}), 3)
        self.assertEqual((nets["U1.3"], nets["U1.1"], nets["R10.2"]), ("+VA", "GND", "GND"))
        self.assertEqual(nets["U1.2"], nets["R10.1"])
        text = (self.folder / "board.kicad_sch").read_text(encoding="utf-8")
        self.assertIn("(junction\n\t\t(at 71.12 50.8)", text)
        self.assertIn('(generator "eeschema")', (self.folder / "load.kicad_sch").read_text(encoding="utf-8"))

    def test_problems_name_loose_ends_and_unplaced_units(self) -> None:
        project = self.project()
        sheet = project.root
        amp = sheet.place("Amplifier_Operational:LM358", "U1", (63.5, 63.5), unit=1)
        sheet.place("Amplifier_Operational:LM358", "U1", (63.5, 101.6), unit=3)
        sheet.wire(amp["+"], (50.8, 60.96))
        sheet.label("IN", (38.1, 38.1))
        sheet.no_connect(amp["-"])
        usb = sheet.place("Connector:USB_C_Receptacle_USB2.0_16P", "J1", (152.4, 101.6))
        sheet.wire(usb["A4"], (172.72, 86.36))
        across = sheet.place("Device:R", "R1", (101.6, 50.8), rotation=90)
        sheet.wire(across["1"], across["2"])  # straight through its own body
        problems = "\n".join(project.problems())
        self.assertIn("crosses the body of R1", problems)
        self.assertIn("U1.1 at", problems)  # the output: nothing attached
        self.assertNotIn("U1.2", problems)  # marked as unused
        self.assertIn("U1.4 (V-)", problems)
        self.assertIn("wire end at (50.8, 60.96)", problems)
        self.assertIn("label 'IN' at (38.1, 38.1): on no wire or pin", problems)
        self.assertIn("U1: units 2 of Amplifier_Operational:LM358 not placed", problems)
        self.assertNotIn("J1.A4", problems)  # wired; its hidden stack partners do not count as loose
        self.assertIn("J1.A5 (CC1)", problems)
        self.save(project)
        self.assertNotIn("(junction", (self.folder / "board.kicad_sch").read_text(encoding="utf-8"))

    def test_saving_again_gives_the_same_files_and_edits_are_protected(self) -> None:
        def build(**options: object) -> Project:
            project = self.project(**options)
            amp = project.root.place("Amplifier_Operational:LM358", "U1", (63.5, 63.5))
            project.root.label("IN", amp["+"])
            return project

        self.save(build())
        first = (self.folder / "board.kicad_sch").read_bytes()
        self.save(build())
        self.assertEqual((self.folder / "board.kicad_sch").read_bytes(), first)
        with (self.folder / "board.kicad_sch").open("a", encoding="utf-8") as stream:
            stream.write("\n")
        with self.assertRaisesRegex(RuntimeError, "changed since the writer saved it"):
            self.save(build())
        self.save(build(replace=True))
        self.assertEqual((self.folder / "board.kicad_sch").read_bytes(), first)
        (self.folder / ".schematic-writer.json").unlink()
        with self.assertRaisesRegex(RuntimeError, "was not written by the schematic writer"):
            self.save(build())

    def test_mistakes_are_refused_before_anything_is_written(self) -> None:
        project = self.project()
        sheet = project.root
        with self.assertRaisesRegex(ValueError, "off the 1.27 mm grid"):
            sheet.place("Device:R", "R1", (50.0, 50.8))
        resistor = sheet.place("Device:R", "R1", (50.8, 50.8))
        with self.assertRaisesRegex(ValueError, "already placed"):
            sheet.place("Device:R", "R1", (63.5, 50.8))
        with self.assertRaisesRegex(ValueError, "already a Device:R"):
            sheet.place("Device:C", "R1", (63.5, 50.8))
        with self.assertRaisesRegex(ValueError, "diagonal"):
            sheet.wire(resistor["1"], (60.96, 40.64))
        with self.assertRaisesRegex(ValueError, "has units 1 to 3"):
            sheet.place("Amplifier_Operational:LM358", "U1", (63.5, 63.5), unit=4)
        usb = sheet.place("Connector:USB_C_Receptacle_USB2.0_16P", "J1", (152.4, 101.6))
        with self.assertRaisesRegex(ValueError, r"several pins named 'D\+' \(A6, B6\)"):
            usb.pin("D+")
        amp = sheet.place("Amplifier_Operational:LM358", "U2", (101.6, 63.5))
        with self.assertRaisesRegex(ValueError, "in unit 2, not unit 1"):
            amp.pin("5")
        self.assertFalse(self.folder.exists())

    def test_labels_face_away_and_turned_fields_read_horizontally(self) -> None:
        project = self.project()
        sheet = project.root
        resistor = sheet.place("Device:R", "R1", (63.5, 50.8), value="10k", rotation=90)
        sheet.label("LEFT", resistor["1"])  # pin 1 is on the left once the resistor is turned by 90 degrees
        sheet.wire(resistor["2"], (76.2, 50.8))
        sheet.label("WIRE", (76.2, 50.8))
        self.save(project)
        tree = sexpr.parse((self.folder / "board.kicad_sch").read_text(encoding="utf-8"))
        labels = {str(n[1]): sexpr.child(n, "at")[3] for n in sexpr.children(tree, "label")}
        self.assertEqual(labels, {"LEFT": "180", "WIRE": "0"})
        symbol = next(sexpr.children(tree, "symbol"))
        fields = {str(p[1]): sexpr.child(p, "at")[1:] for p in sexpr.children(symbol, "property")}
        self.assertEqual(fields["Reference"][2], "90")
        self.assertLess(float(fields["Reference"][1]), float(fields["Value"][1]))  # Reference above Value
        self.assertLess(float(fields["Value"][1]), 50.8)  # both above the body

    def test_compare_reports_meaning_not_net_names_or_the_resave(self) -> None:
        def build(folder: Path, changed: bool, resave: bool = True) -> Path:
            project = Project(folder, "board", cli=KICAD)
            sheet = project.root
            r1 = sheet.place("Device:R", "R1", (50.8, 50.8), value="22k" if changed else "10k")
            r2 = sheet.place("Device:R", "R2", (76.2, 50.8), dnp=changed)
            name = "RENAMED" if changed else "A"
            sheet.label(name, r1["1"])
            sheet.label(name, r2["1"])
            if changed:
                sheet.label("C", r1["2"])
                sheet.label("C", r2["2"])
            with contextlib.redirect_stdout(io.StringIO()):
                project.save(resave=resave)
            return folder / "board.kicad_sch"

        before = build(self.folder / "before", False)
        self.assertIn("No difference", checks.compare(KICAD, before, build(self.folder / "raw", False, resave=False)))
        report = checks.compare(KICAD, before, build(self.folder / "after", True))  # type: ignore[arg-type]
        self.assertIn("Connections only before: 2\n  R1.2\n  R2.2", report)
        self.assertIn("Connections only after: 1\n  R1.2 R2.2", report)
        self.assertIn("R1: value '10k' -> '22k'", report)
        self.assertIn("R2: dnp 'no' -> 'yes'", report)
        self.assertNotIn("R1.1", report)  # the renamed net joins the same pins

    def test_command_line_finds_symbols_lists_pins_checks_and_plots(self) -> None:
        with contextlib.redirect_stdout(io.StringIO()) as out:
            self.assertEqual(cli.main(["find", "LM358"]), 0)
            self.assertEqual(cli.main(["pins", "Amplifier_Operational:LM358"]), 0)
        self.assertIn("Amplifier_Operational:LM358", out.getvalue())
        self.assertIn("Unit 3", out.getvalue())
        project = self.project()
        amp = project.root.place("Amplifier_Operational:LM358", "U1", (63.5, 63.5))
        project.root.no_connect(amp["1"])
        self.save(project)
        root_sheet = self.folder / "board.kicad_sch"
        with contextlib.redirect_stdout(io.StringIO()) as out:
            self.assertEqual(cli.main(["check", str(root_sheet)]), 0)
            self.assertEqual(cli.main(["render", str(root_sheet)]), 0)
        self.assertIn("ERC:", out.getvalue())
        self.assertIn("marked as intentionally unused: 1", out.getvalue())
        self.assertTrue((self.folder / "board.pdf").read_bytes().startswith(b"%PDF"))
        with contextlib.redirect_stderr(io.StringIO()) as err:
            self.assertEqual(cli.main(["pins", "Device:Nothing"]), 2)
        self.assertIn("no symbol 'Nothing'", err.getvalue())
        self.assertIn("unconnected", checks.summary(KICAD, root_sheet))  # type: ignore[arg-type]


if __name__ == "__main__":
    unittest.main()
