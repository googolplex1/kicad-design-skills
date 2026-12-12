"""Regressions for incomplete or misleading physical pin inventories."""
import contextlib
import copy
import importlib.util
import io
import json
from pathlib import Path
import shutil
import tempfile
import unittest
import xml.etree.ElementTree as ET


script = Path(__file__).resolve().parents[1] / "kicad-schematic/scripts/check_pinmap.py"
spec = importlib.util.spec_from_file_location("pinmap_check", script)
checker = importlib.util.module_from_spec(spec)
spec.loader.exec_module(checker)
NETLIST = Path(__file__).resolve().parent / "fixtures/pinmap/netlist.xml"  # made by make_netlist.py beside it


def pin_map(part, names):
    """Return an expected map for a test part; names are in pin order from 1, aliases after a '|'."""
    pins = []
    for number, name in enumerate(names, start=1):
        main_name, *aliases = name.split("|")
        pins.append({"number": str(number), "name": main_name, **({"aliases": aliases} if aliases else {})})
    return {"part": part, "package": "Test package", "source": "Test fixture: KiCad's stock symbol names",
            "pins": pins}


ATTINY = pin_map("ATtiny85-20S", ["~{RESET}/PB5", "XTAL1/PB3", "XTAL2/PB4", "GND", "AREF/PB0", "PB1", "PB2", "VCC"])
LM317 = pin_map("LM317 TO-263", ["ADJ", "VO", "VI"])
LM358 = pin_map("LM358", ["OUTA|~", "-", "+", "V-", "+", "-", "OUTB|~", "V+"])


class PinmapTests(unittest.TestCase):
    def setUp(self):
        self.expected = {
            "part": "Test-3", "package": "Three balls", "source": "Test fixture",
            "pins": [{"number": "A1", "name": "VIN"},
                     {"number": "A2", "name": "GND"},
                     {"number": "B1", "name": "OUT", "aliases": ["VOUT"]}],
        }
        self.actual = {"found": True, "pins": copy.deepcopy(self.expected["pins"])}

    def test_valid_map_and_reviewed_alias(self):
        self.actual["pins"][2]["name"] = "VOUT"
        result = checker.compare(self.expected, self.actual)
        self.assertEqual(result["status"], "pass")
        self.assertEqual(len(result["aliases_used"]), 1)

    def test_same_count_wrong_number_fails(self):
        self.actual["pins"][1]["number"] = "B2"
        result = checker.compare(self.expected, self.actual)
        self.assertEqual(result["status"], "fail")
        self.assertEqual(result["missing"], ["A2"])
        self.assertEqual(result["unexpected"], ["B2"])

    def test_group_text_does_not_replace_physical_pins(self):
        self.actual["pins"] = [{"number": "A1/A2", "name": "VIN"},
                               {"number": "GND balls", "name": "GND"},
                               {"number": "B1", "name": "OUT"}]
        result = checker.compare(self.expected, self.actual)
        self.assertEqual(result["matching_identifiers"], 1)
        self.assertEqual(result["missing"], ["A1", "A2"])

    def test_swapped_functions_fail_with_complete_number_set(self):
        self.actual["pins"][0]["name"] = "GND"
        self.actual["pins"][1]["name"] = "VIN"
        result = checker.compare(self.expected, self.actual)
        self.assertEqual(result["status"], "fail")
        self.assertEqual(len(result["name_mismatches"]), 2)

    def test_duplicate_cannot_mask_omission(self):
        self.actual["pins"][1] = copy.deepcopy(self.actual["pins"][0])
        result = checker.compare(self.expected, self.actual)
        self.assertEqual(result["actual_duplicate_identifiers"], ["A1"])
        self.assertEqual(result["missing"], ["A2"])

    def test_bad_reference_is_not_accepted(self):
        del self.expected["source"]
        with self.assertRaises(ValueError):
            checker.compare(self.expected, self.actual)

    def test_missing_symbol_or_empty_maps_cannot_pass(self):
        self.actual["found"] = False
        with self.assertRaises(ValueError):
            checker.compare(self.expected, self.actual)
        self.actual["found"] = True
        self.actual["pins"] = []
        self.expected["pins"] = []
        with self.assertRaises(ValueError):
            checker.compare(self.expected, self.actual)


class NetlistTests(unittest.TestCase):
    """KiCad's own XML netlist: library pins, the part's units and the nets its pins are on."""

    def setUp(self):
        self.tree = ET.parse(NETLIST).getroot()

    def libpart(self, part):
        return next(p for p in self.tree.iter("libpart") if p.get("part") == part)

    def remove_pin(self, ref, part, number):
        """Remove a pin from the library symbol, the part's units and its net, as if the symbol omitted it."""
        for parent in self.libpart(part).iter("pins"):
            for pin in [p for p in parent if p.get("num") == number]:
                parent.remove(pin)
        comp = next(c for c in self.tree.iter("comp") if c.get("ref") == ref)
        for parent in comp.iter("pins"):
            for pin in [p for p in parent if p.get("num") == number]:
                parent.remove(pin)
        self.remove_nodes(ref, [number])

    def remove_nodes(self, ref, numbers):
        for net in self.tree.iter("net"):
            for node in [n for n in net if n.get("ref") == ref and n.get("pin") in numbers]:
                net.remove(node)

    def test_complete_part_passes_with_an_unused_gpio_marked(self):
        result = checker.compare_netlist(ATTINY, self.tree, "U1")
        self.assertEqual(result["status"], "pass", result)
        self.assertEqual(result["marked_unused"], ["3"])
        self.assertEqual(result["actual_lib_id"], "MCU_Microchip_ATtiny:ATtiny85-20S")
        self.assertEqual(checker.compare_netlist(LM358, self.tree, "U3")["status"], "pass")

    def test_swapped_pin_fails(self):
        pins = {p.get("num"): p for p in self.libpart("ATtiny85-20S").iter("pin")}
        pins["6"].set("name", "PB2")
        pins["7"].set("name", "PB1")
        result = checker.compare_netlist(ATTINY, self.tree, "U1")
        self.assertEqual(result["status"], "fail")
        self.assertEqual([m["number"] for m in result["name_mismatches"]], ["6", "7"])

    def test_omitted_hidden_pin_fails_in_every_view(self):
        self.remove_pin("U1", "ATtiny85-20S", "8")
        result = checker.compare_netlist(ATTINY, self.tree, "U1")
        self.assertEqual(result["status"], "fail")
        self.assertEqual((result["missing"], result["instance_missing"]), (["8"], ["8"]))

    def test_pin_without_a_mark_or_a_connection_fails(self):
        node = next(n for n in self.tree.iter("node") if n.get("ref") == "U1" and n.get("pin") == "3")
        node.set("pintype", "bidirectional")  # the no-connect mark forgotten
        result = checker.compare_netlist(ATTINY, self.tree, "U1")
        self.assertEqual((result["status"], result["unconnected"], result["marked_unused"]), ("fail", ["3"], []))

    def test_unplaced_unit_has_its_pins_on_no_net(self):
        self.remove_nodes("U3", ["5", "6", "7"])  # what KiCad exports when unit B is never placed
        result = checker.compare_netlist(LM358, self.tree, "U3")
        self.assertEqual((result["status"], result["not_on_any_net"]), ("fail", ["5", "6", "7"]))
        self.assertEqual(result["instance_missing"], [])  # the units list names unit B all the same

    def test_no_connect_pin_on_a_net_fails(self):
        next(p for p in self.libpart("ATtiny85-20S").iter("pin") if p.get("num") == "6").set("type", "no_connect")
        result = checker.compare_netlist(ATTINY, self.tree, "U1")
        self.assertEqual(result["no_connect_pins_on_nets"], [{"number": "6", "net": "/MISO"}])
        self.assertEqual(result["status"], "fail")

    def test_unnamed_pins_read_as_tilde(self):
        strict = copy.deepcopy(LM358)
        strict["pins"][0].pop("aliases")
        result = checker.compare_netlist(strict, self.tree, "U3")
        self.assertEqual(result["name_mismatches"], [{"number": "1", "expected_names": ["OUTA"], "actual_name": "~"}])

    def test_unknown_part_is_invalid_input(self):
        with self.assertRaisesRegex(ValueError, "no part 'U9'"):
            checker.compare_netlist(ATTINY, self.tree, "U9")

    def test_command_line_with_a_footprint_whose_tab_shares_a_pad_number(self):
        folder = Path(tempfile.mkdtemp())
        self.addCleanup(shutil.rmtree, folder, ignore_errors=True)
        expected = folder / "lm317.json"
        expected.write_text(json.dumps(LM317), encoding="utf-8")
        tab = folder / "SOT-223-3_TabPin2.kicad_mod"  # pads as in KiCad's stock footprint, plus a paste pad
        tab.write_text('(footprint "x" (pad "1" smd) (pad "2" smd) (pad "3" smd) (pad "2" smd) (pad "" smd))',
                       encoding="utf-8")
        args = [str(expected), str(NETLIST), "--ref", "U2", "--footprint", str(tab)]
        with contextlib.redirect_stdout(io.StringIO()) as out:
            self.assertEqual(checker.main(args), 0)
        report = json.loads(out.getvalue())
        self.assertEqual((report["footprint"]["shared_pad_numbers"], report["footprint"]["unnumbered_pads"]), (["2"], 1))
        tab.write_text('(footprint "x" (pad "1" smd) (pad "2" smd))', encoding="utf-8")
        with contextlib.redirect_stdout(io.StringIO()) as out:
            self.assertEqual(checker.main(args), 1)
        self.assertEqual(json.loads(out.getvalue())["footprint"]["pins_without_pad"], ["3"])
        with contextlib.redirect_stdout(io.StringIO()) as out:
            self.assertEqual(checker.main([str(expected), str(NETLIST)]), 2)
        self.assertIn("needs --ref", json.loads(out.getvalue())["error"])


if __name__ == "__main__":
    unittest.main()
