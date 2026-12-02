"""Behaviour of the PCB linter's rules, configuration and command line."""
import contextlib
import importlib.util
import io
import json
from pathlib import Path
import sys
import tempfile
import unittest

script = Path(__file__).resolve().parents[1] / "kicad-pcb/scripts/pcb_lint.py"
spec = importlib.util.spec_from_file_location("pcb_lint", script)
assert spec is not None and spec.loader is not None
lint = importlib.util.module_from_spec(spec)
sys.modules["pcb_lint"] = lint
spec.loader.exec_module(lint)


def pad(number: str, net: str, x: float, y: float, size: float = 0.5,
        layers: frozenset[str] = frozenset({"F.Cu"})) -> "lint.Pad":
    """Return a square pad centred at (x, y)."""
    half = size / 2
    return lint.Pad(number, net, x, y, (x - half, y - half, x + half, y + half), layers)


def part(ref: str, x: float, y: float, nets: tuple[str, ...] = ("A", "B"), rotation: float = 0.0,
         footprint: str = "C_0402", sheet: str = "/", pitch: float = 1.0) -> "lint.Footprint":
    """Return a footprint with pads in a horizontal row centred at (x, y)."""
    start = x - pitch * (len(nets) - 1) / 2
    pads = tuple(pad(str(i + 1), net, start + i * pitch, y) for i, net in enumerate(nets))
    half = pitch * len(nets) / 2
    return lint.Footprint(ref, footprint, x, y, rotation, "F", sheet, (x - half, y - 0.5, x + half, y + 0.5), pads)


def track(net: str, x1: float, y1: float, x2: float, y2: float, width: float = 0.2) -> "lint.Track":
    """Return a straight F.Cu track."""
    return lint.Track(net, "F.Cu", x1, y1, x2, y2, width, lint.distance(x1, y1, x2, y2))


def rules(findings: list["lint.Finding"]) -> list[str]:
    """Return the rule codes of the findings, sorted."""
    return sorted(f.rule for f in findings)


class PlacementTests(unittest.TestCase):
    def setUp(self) -> None:
        self.config = lint.Config()
        self.ic = part("U1", 0, 0, ("+3V3", "GND", "SIG"), footprint="QFN", pitch=0.5)

    def test_decoupling_capacitor_near_its_pin_passes(self) -> None:
        cap = part("C1", -0.5, 1.5, ("+3V3", "GND"))
        board = lint.Board((self.ic, cap))
        self.assertEqual(lint.check_pin_ownership(board, self.config), [])

    def test_distant_decoupling_capacitor_is_reported(self) -> None:
        cap = part("C1", -0.5, 6.0, ("+3V3", "GND"))
        findings = lint.check_pin_ownership(lint.Board((self.ic, cap)), self.config)
        self.assertEqual(rules(findings), ["PL001"])
        self.assertIn("U1 pin 1", findings[0].message)

    def test_part_between_capacitor_and_pin_is_reported(self) -> None:
        cap = part("C1", -1.5, 2.5, ("+3V3", "GND"))
        blocker = part("R9", -1.25, 1.25, ("X", "Y"), footprint="R_0402")
        findings = lint.check_pin_ownership(lint.Board((self.ic, cap, blocker)), self.config)
        self.assertIn("R9 in between", findings[0].message)

    def test_filter_capacitor_on_a_signal_net_is_not_decoupling(self) -> None:
        cap = part("C1", 0.5, 8.0, ("SIG", "GND"))
        self.assertEqual(lint.check_pin_ownership(lint.Board((self.ic, cap)), self.config), [])

    def test_ground_capacitors_do_not_block_and_two_make_a_supply(self) -> None:
        ic = part("U1", 0, 0, ("RAIL", "GND"), footprint="QFN", pitch=0.5)
        near = part("C1", -0.25, 1.2, ("RAIL", "GND"))
        other = part("C2", -1.0, 2.0, ("OTHER", "GND"))
        far = part("C3", -0.25, 2.2, ("RAIL", "GND"))
        board = lint.Board((ic, near, other, far))
        self.assertEqual(lint.supply_nets(board, self.config), {"RAIL"})
        self.assertEqual(lint.check_pin_ownership(board, self.config), [])

    def test_crystal_is_checked_and_oscillator_with_supply_pin_is_skipped(self) -> None:
        ic = part("U1", 0, 0, ("XIN", "XOUT", "+3V3", "EN"), footprint="QFN", pitch=0.5)
        crystal = part("Y1", 0, 9, ("XIN", "GND", "XOUT", "GND"))
        oscillator = part("Y2", 9, 9, ("EN", "GND", "CLK", "+3V3"))
        board = lint.Board((ic, crystal, oscillator))
        self.assertEqual([f.subjects for f in lint.check_pin_ownership(board, self.config)], [("Y1", "U1")])

    def test_near_miss_alignment_is_reported_and_exact_alignment_passes(self) -> None:
        near = lint.Board((part("C1", 0, 0), part("C2", 0.15, 3)))
        exact = lint.Board((part("C1", 0, 0), part("C2", 0, 3)))
        self.assertEqual(rules(lint.check_alignment(near, self.config)), ["PL002"])
        self.assertEqual(lint.check_alignment(exact, self.config), [])

    def test_rotation_compares_axes_for_plain_passives_and_full_turns_otherwise(self) -> None:
        flipped = lint.Board((part("R1", 0, 0, rotation=0), part("R2", 0, 2, rotation=180)))
        turned = lint.Board((part("R1", 0, 0, rotation=0), part("R2", 0, 2, rotation=90)))
        leds = lint.Board((part("D1", 0, 0, footprint="LED_0603", rotation=0),
                           part("D2", 0, 2, footprint="LED_0603", rotation=180)))
        self.assertEqual(lint.check_rotation(flipped, self.config), [])
        self.assertEqual(rules(lint.check_rotation(turned, self.config)), ["PL003"])
        self.assertEqual(rules(lint.check_rotation(leds, self.config)), ["PL003"])

    def test_stranded_part_is_reported(self) -> None:
        near = lint.Board((self.ic, part("R1", 3, 3, ("SIG", "N1")), part("R2", 4, 3, ("N1", "N2"))))
        far = lint.Board((self.ic, part("R1", 30, 30, ("SIG", "N1")), part("R2", 0, 4, ("N1", "SIG"))))
        self.assertEqual(lint.check_stranded(near, self.config), [])
        reported = {s for f in lint.check_stranded(far, self.config) for s in f.subjects}
        self.assertIn("R1", reported)
        self.assertNotIn("R2", reported)

    def test_metrics_count_crossing_ratsnest_lines(self) -> None:
        board = lint.Board((part("R1", 0, 0, ("N1", "N2"), pitch=4), part("R2", 0, 4, ("N2", "N1"), pitch=4)))
        metrics = lint.placement_metrics(board, self.config)
        self.assertEqual(metrics["ratsnest_crossings"], 1)
        self.assertEqual(metrics["ratsnest_edges"], 2)


class RoutingTests(unittest.TestCase):
    def setUp(self) -> None:
        self.config = lint.Config()
        self.parts = (part("R1", 0, 0, ("A", "N")), part("R2", 10, 0, ("N", "B")))

    def board(self, *tracks: "lint.Track", vias: tuple["lint.Via", ...] = ()) -> "lint.Board":
        return lint.Board(self.parts, tracks, vias)

    def test_width_change_inside_a_run_is_reported(self) -> None:
        board = self.board(track("N", 0.5, 0, 5, 0, 0.3), track("N", 5, 0, 9.5, 0, 0.2))
        self.assertIn("RT001", rules(lint.check_routing_geometry(board, self.config)))

    def test_width_change_at_a_via_passes(self) -> None:
        via = lint.Via("N", 5, 0, 0.6)
        board = self.board(track("N", 0.5, 0, 5, 0, 0.3), track("N", 5, 0, 9.5, 0, 0.2), vias=(via,))
        self.assertEqual(lint.check_routing_geometry(board, self.config), [])

    def test_short_neck_down_into_a_pad_passes_and_narrow_insert_does_not(self) -> None:
        escape = self.board(track("N", 0.5, 0, 1.5, 0, 0.15), track("N", 1.5, 0, 9.5, 0, 0.3))
        insert = self.board(track("N", 0.5, 0, 4, 0, 0.3), track("N", 4, 0, 4.5, 0, 0.15),
                            track("N", 4.5, 0, 9.5, 0, 0.3))
        self.assertNotIn("RT001", rules(lint.check_routing_geometry(escape, self.config)))
        self.assertIn("RT001", rules(lint.check_routing_geometry(insert, self.config)))

    def test_chamfered_corner_is_not_a_jog(self) -> None:
        board = self.board(track("N", 0.5, 0, 5, 0), track("N", 5, 0, 5.1, 0.1), track("N", 5.1, 0.1, 5.1, 6),
                           track("N", 5.1, 6, 9.5, 0))
        self.assertFalse(any("jog" in f.message for f in lint.check_routing_geometry(board, self.config)))

    def test_collinear_pieces_are_info_and_jogs_are_warnings(self) -> None:
        straight = self.board(track("N", 0.5, 0, 5, 0), track("N", 5, 0, 9.5, 0))
        jog = self.board(track("N", 0.5, 0, 5, 0), track("N", 5, 0, 5, 0.1), track("N", 5, 0.1, 9.5, 0.1))
        info = lint.check_routing_geometry(straight, self.config)
        self.assertEqual([(f.rule, f.severity) for f in info], [("RT003", "info")])
        self.assertTrue(any("jog" in f.message for f in lint.check_routing_geometry(jog, self.config)))

    def test_acute_corner_is_reported(self) -> None:
        board = self.board(track("N", 0.5, 0, 5, 3), track("N", 5, 3, 4, 0))
        self.assertTrue(any("acute" in f.message for f in lint.check_routing_geometry(board, self.config)))

    def test_long_detour_is_reported(self) -> None:
        board = self.board(track("N", 0.5, 0, 0.5, 8), track("N", 0.5, 8, 9.5, 8), track("N", 9.5, 8, 9.5, 0))
        self.assertEqual(rules(lint.check_detours(board, self.config)), ["RT002"])


class ConfigAndCliTests(unittest.TestCase):
    def setUp(self) -> None:
        self.board = lint.Board((part("C1", 0, 0), part("C2", 0.15, 3)))
        self.tmp = tempfile.TemporaryDirectory()
        self.dir = Path(self.tmp.name)

    def tearDown(self) -> None:
        self.tmp.cleanup()

    def write(self, name: str, text: str) -> Path:
        path = self.dir / name
        path.write_text(text, encoding="utf-8")
        return path

    def run_cli(self, *args: str) -> tuple[int, str]:
        out = io.StringIO()
        with contextlib.redirect_stdout(out), contextlib.redirect_stderr(io.StringIO()):
            code = lint.main(["board.kicad_pcb", *args], loader=lambda _: self.board)
        return code, out.getvalue()

    def test_ignore_with_reason_suppresses_matching_findings(self) -> None:
        config = lint.load_config(self.write("a.toml", '[[ignore]]\nrule = "PL002"\nsubjects = ["C*"]\nreason = "Test"\n'))
        self.assertEqual(lint.lint(self.board, config), [])

    def test_ignore_without_reason_and_unknown_setting_are_errors(self) -> None:
        with self.assertRaises(ValueError):
            lint.load_config(self.write("b.toml", '[[ignore]]\nrule = "PL002"\nsubjects = ["C1"]\n'))
        with self.assertRaises(ValueError):
            lint.load_config(self.write("c.toml", "near_mis_mm = 0.2\n"))

    def test_example_config_matches_the_defaults(self) -> None:
        example = script.parents[1] / "assets/pcblint.toml"
        self.assertEqual(lint.load_config(example), lint.Config())

    def test_disable_and_thresholds_apply(self) -> None:
        disabled = lint.load_config(self.write("d.toml", 'disable = ["PL002"]\n'))
        strict = lint.load_config(self.write("e.toml", "near_miss_mm = 0.1\n"))
        self.assertEqual(lint.lint(self.board, disabled), [])
        self.assertEqual(lint.lint(self.board, strict), [])

    def test_cli_exit_codes_json_output_and_baseline(self) -> None:
        code, out = self.run_cli("--format", "json")
        self.assertEqual(code, 1)
        self.assertEqual(json.loads(out)["findings"][0]["rule"], "PL002")
        baseline = self.dir / "baseline.json"
        self.assertEqual(self.run_cli("--write-baseline", str(baseline))[0], 0)
        self.assertEqual(self.run_cli("--baseline", str(baseline))[0], 0)

    def test_missing_pcbnew_exits_with_2(self) -> None:
        def no_pcbnew(_: Path) -> "lint.Board":
            raise ModuleNotFoundError("pcbnew")
        with contextlib.redirect_stderr(io.StringIO()) as err:
            self.assertEqual(lint.main(["x.kicad_pcb"], loader=no_pcbnew), 2)
        self.assertIn("bundled Python", err.getvalue())


if __name__ == "__main__":
    unittest.main()
