"""Behaviour of the PCB linter's rules, configuration and command line."""
from collections.abc import Sequence
import contextlib
from dataclasses import replace
import hashlib
import importlib.util
import io
import json
import math
import os
from pathlib import Path
import re
import shutil
import sys
import tempfile
import unittest
from unittest import mock

scripts = Path(__file__).resolve().parents[1] / "kicad-pcb/scripts"
sys.path.insert(0, str(scripts))

from pcblint import assembly, check, cli, drc, kicad_backend, placement, report, routing, state
from pcblint import rules as registry
from pcblint.geometry import distance
from pcblint.model import Board, Config, Finding, Footprint, Ignore, Pad, Text, Track, Via


def pad(number: str, net: str, x: float, y: float, size: float = 0.5,
        layers: frozenset[str] = frozenset({"F.Cu"}), pour: str = "") -> Pad:
    """Return a square pad centred at (x, y)."""
    half = size / 2
    return Pad(number, net, x, y, (x - half, y - half, x + half, y + half), layers, pour)


def part(ref: str, x: float, y: float, nets: tuple[str, ...] = ("A", "B"), rotation: float = 0.0,
         footprint: str = "C_0402", sheet: str = "/", pitch: float = 1.0, side: str = "F",
         value: str = "", text: Text | None = None, pours: tuple[str, ...] = ()) -> Footprint:
    """Return a footprint with pads in a horizontal row centred at (x, y)."""
    start = x - pitch * (len(nets) - 1) / 2
    pads = tuple(
        pad(str(i + 1), net, start + i * pitch, y, pour=pours[i] if i < len(pours) else "")
        for i, net in enumerate(nets)
    )
    half = pitch * len(nets) / 2
    return Footprint(ref, footprint, x, y, rotation, side, sheet, (x - half, y - 0.5, x + half, y + 0.5),
                     pads, value, text)


def track(net: str, x1: float, y1: float, x2: float, y2: float, width: float = 0.2, layer: str = "F.Cu") -> Track:
    """Return a straight track."""
    return Track(net, layer, x1, y1, x2, y2, width, distance(x1, y1, x2, y2))


def rules(findings: Sequence[Finding]) -> list[str]:
    """Return the rule codes of the findings, sorted."""
    return sorted(f.rule for f in findings)


class PlacementTests(unittest.TestCase):
    def setUp(self) -> None:
        self.config = Config()
        self.ic = part("U1", 0, 0, ("+3V3", "GND", "SIG"), footprint="QFN", pitch=0.5)

    def test_decoupling_capacitor_near_its_pin_passes(self) -> None:
        cap = part("C1", -0.5, 1.5, ("+3V3", "GND"))
        self.assertEqual(placement.check_pin_ownership(Board((self.ic, cap)), self.config), [])

    def test_distant_decoupling_capacitor_is_reported(self) -> None:
        cap = part("C1", -0.5, 6.0, ("+3V3", "GND"))
        findings = placement.check_pin_ownership(Board((self.ic, cap)), self.config)
        self.assertEqual(rules(findings), ["PL001"])
        self.assertIn("U1 pin 1", findings[0].message)

    def test_part_between_capacitor_and_pin_is_reported(self) -> None:
        cap = part("C1", -1.5, 2.5, ("+3V3", "GND"))
        blocker = part("R9", -1.25, 1.25, ("X", "Y"), footprint="R_0402")
        findings = placement.check_pin_ownership(Board((self.ic, cap, blocker)), self.config)
        self.assertIn("R9 in between", findings[0].message)

    def test_row_of_parallel_capacitors_is_judged_by_its_first(self) -> None:
        row = tuple(part(f"C{i}", -0.5 - 1.5 * i, 1.5, ("+3V3", "GND")) for i in range(1, 4))
        self.assertEqual(placement.check_pin_ownership(Board((self.ic, *row)), self.config), [])
        far_row = tuple(part(f"C{i}", -0.5 - 1.5 * i, 4.5, ("+3V3", "GND")) for i in range(1, 4))
        findings = placement.check_pin_ownership(Board((self.ic, *far_row)), self.config)
        self.assertEqual([f.subjects for f in findings], [("C1", "C2", "C3", "U1")])

    def test_bulk_capacitor_behind_the_one_at_the_pin_joins_its_row(self) -> None:
        at_pin = part("C1", -0.5, 1.5, ("+3V3", "GND"))
        # A wider capacitor 1.0 mm behind it; its supply pad is 2.1 mm from C1's and 3.2 mm from the pin.
        bulk = part("C2", -0.5, 3.5, ("GND", "+3V3"), pitch=3.0, footprint="C_1206")
        self.assertEqual(placement.check_pin_ownership(Board((self.ic, at_pin, bulk)), self.config), [])
        apart = part("C2", -0.5, 3.6, ("GND", "+3V3"), pitch=3.0, footprint="C_1206")  # 1.1 mm behind
        findings = placement.check_pin_ownership(Board((self.ic, at_pin, apart)), self.config)
        self.assertEqual([f.subjects for f in findings], [("C2", "U1")])

    def test_bulk_capacitor_nearer_another_ics_enable_pin_still_joins_its_row(self) -> None:
        enable = Footprint("U2", "SOT-23-5", -0.5, 6.0, 0, "F", "/", (-1.5, 5.5, 0.5, 6.5),
                           (replace(pad("1", "+3V3", -0.5, 5.0), pin_type="input"),))
        at_pin = part("C1", -0.5, 1.5, ("+3V3", "GND"))
        bulk = part("C2", -0.5, 3.0, ("GND", "+3V3"), pitch=3.0, footprint="C_1206")  # nearest pad: U2's enable
        self.assertEqual(placement.check_pin_ownership(Board((self.ic, enable, at_pin, bulk)), self.config), [])

    def test_oscillator_with_a_power_pin_owns_its_capacitor(self) -> None:
        oscillator = Footprint("Y1", "Oscillator_2016", 20, 0, 0, "F", "/", (19, -1, 21, 1),
                               (replace(pad("1", "+3V3", 19.5, 0), pin_type="power_in"),
                                replace(pad("2", "GND", 20.5, 0), pin_type="power_in")))
        cap = part("C9", 20, 1.6, ("+3V3", "GND"))
        typed_ic = replace(self.ic, pads=tuple(replace(p, pin_type="power_in") for p in self.ic.pads))
        board = Board((typed_ic, part("C1", -0.5, 1.5, ("+3V3", "GND")), oscillator, cap))
        self.assertEqual(placement.check_pin_ownership(board, self.config), [])
        alone = placement.check_pin_ownership(Board((typed_ic, part("C1", -0.5, 1.5, ("+3V3", "GND")), oscillator,
                                                     part("C9", 20, 12, ("+3V3", "GND")))), self.config)
        self.assertIn("Y1 pin 1 (+3V3) has no decoupling capacitor", alone[0].message)

    def test_filter_capacitor_on_a_signal_net_is_not_decoupling(self) -> None:
        cap = part("C1", 0.5, 8.0, ("SIG", "GND"))
        self.assertEqual(placement.check_pin_ownership(Board((self.ic, cap)), self.config), [])

    def test_ground_capacitors_do_not_block_and_two_make_a_supply(self) -> None:
        ic = part("U1", 0, 0, ("RAIL", "GND"), footprint="QFN", pitch=0.5)
        near = part("C1", -0.25, 1.2, ("RAIL", "GND"))
        other = part("C2", -1.0, 2.0, ("OTHER", "GND"))
        far = part("C3", -0.25, 2.2, ("RAIL", "GND"))
        board = Board((ic, near, other, far))
        self.assertEqual(placement.supply_nets(board, self.config), {"RAIL"})
        self.assertEqual(placement.check_pin_ownership(board, self.config), [])

    def test_shield_frames_and_back_side_smd_parts_do_not_block(self) -> None:
        cap = part("C1", -1.0, 1.8, ("+3V3", "GND"))
        shield = Footprint("J9", "Shield_Frame", 0, 0, 0, "F", "/", (-20, -20, 20, 20), (pad("1", "GND", 19, 19),))
        back = part("R9", -1.0, 0.9, ("X", "Y"), footprint="R_0402", side="B")
        front = part("R9", -1.0, 0.9, ("X", "Y"), footprint="R_0402")
        self.assertIn("R9 in between", placement.check_pin_ownership(Board((self.ic, cap, front)), self.config)[0].message)
        self.assertEqual(placement.enclosures(Board((self.ic, cap, shield))), {"J9"})
        self.assertEqual(placement.check_pin_ownership(Board((self.ic, cap, shield, back)), self.config), [])

    def test_every_supply_pin_needs_a_capacitor_within_reach(self) -> None:
        def ic(*types: str) -> Footprint:
            pads = (pad("1", "+3V3", -3, 0), pad("2", "+3V3", 2, 0), pad("3", "GND", 0, 0), pad("4", "+3V3", 3, 0))
            return Footprint("U1", "QFN", 0, 0, 0, "F", "/", (-4, -1, 4, 1),
                             tuple(replace(p, pin_type=t) for p, t in zip(pads, types or ("",) * 4)))

        cap = part("C1", -3, 1.6, ("+3V3", "GND"))
        typed = placement.check_pin_ownership(Board((ic("power_in", "input", "power_in", "power_in+no_connect"), cap)),
                                              self.config)
        self.assertEqual([(f.subjects, f.message.split(";")[0]) for f in typed],
                         [(("U1", "+3V3"), "U1 pin 4 (+3V3) has no decoupling capacitor within 2.0 mm")])
        self.assertIn("the nearest, C1, is 6.10 mm from pin 4", typed[0].message)
        far = placement.check_pin_ownership(Board((ic("power_in", "input", "power_in", "input"),
                                                   part("C1", -3, 13, ("+3V3", "GND")))), self.config)
        self.assertIn("the nearest capacitor on +3V3, C1, is 12.5 mm away, so the pin has none of its own",
                      far[0].message)
        untyped = placement.check_pin_ownership(Board((ic(), cap)), self.config)
        self.assertEqual([f.message.split(" (")[0] for f in untyped], ["U1 pins 2, 4"])
        self.assertEqual(placement.check_pin_ownership(Board((ic(),)), self.config), [])

    def test_missing_pin_types_on_most_ic_pads_are_reported_once(self) -> None:
        self.assertEqual([(f.rule, f.severity) for f in placement.check_pin_data(Board((self.ic,)), self.config)],
                         [("LN003", "info")])
        typed = replace(self.ic, pads=tuple(replace(p, pin_type="passive") for p in self.ic.pads))
        self.assertEqual(placement.check_pin_data(Board((typed,)), self.config), [])

    def test_automatically_named_filter_nodes_are_not_supplies(self) -> None:
        amp = part("U1", 0, 0, ("Net-(U1A-+)", "GND"), footprint="SOIC-8", pitch=0.5)
        caps = (part("C1", 0, 8, ("Net-(U1A-+)", "GND")), part("C2", 3, 8, ("Net-(U1A-+)", "GND")))
        self.assertEqual(placement.supply_nets(Board((amp, *caps)), self.config), set())

    def test_crystal_is_checked_and_oscillator_with_supply_pin_is_skipped(self) -> None:
        ic = part("U1", 0, 0, ("XIN", "XOUT", "+3V3", "EN"), footprint="QFN", pitch=0.5)
        crystal = part("Y1", 0, 9, ("XIN", "GND", "XOUT", "GND"))
        oscillator = part("Y2", 9, 9, ("EN", "GND", "CLK", "+3V3"))
        findings = placement.check_pin_ownership(Board((ic, crystal, oscillator)), self.config)
        self.assertEqual([f.subjects for f in findings], [("Y1", "U1")])

    def test_decoupling_capacitor_on_the_other_side_is_reported(self) -> None:
        same = part("C1", -0.5, 1.5, ("+3V3", "GND"))
        other = part("C2", -0.5, 1.5, ("+3V3", "GND"), side="B")
        self.assertEqual(placement.check_decoupling_side(Board((self.ic, same)), self.config), [])
        self.assertEqual(rules(placement.check_decoupling_side(Board((self.ic, other)), self.config)), ["PL006"])

    def test_protection_part_must_be_nearest_the_connector(self) -> None:
        connector = part("J1", 0, 0, ("USB_DP",), footprint="USB_C")
        esd = part("U2", 6, 0, ("USB_DP", "GND"), footprint="SOT-23-6", value="USBLC6-2SC6")
        resistor = part("R1", 3, 3, ("USB_DP", "MCU_DP"), footprint="R_0402")
        first = part("R1", 9, 3, ("USB_DP", "MCU_DP"), footprint="R_0402")
        self.assertEqual(rules(placement.check_esd_order(Board((connector, esd, resistor)), self.config)), ["PL005"])
        self.assertEqual(placement.check_esd_order(Board((connector, esd, first)), self.config), [])

    def test_near_miss_alignment_is_reported_and_exact_alignment_passes(self) -> None:
        near = Board((part("C1", 0, 0), part("C2", 0.15, 3)))
        exact = Board((part("C1", 0, 0), part("C2", 0, 3)))
        self.assertEqual(rules(placement.check_alignment(near, self.config)), ["PL002"])
        self.assertEqual(placement.check_alignment(exact, self.config), [])

    def test_rotation_compares_axes_for_plain_passives_and_full_turns_otherwise(self) -> None:
        flipped = Board((part("R1", 0, 0, rotation=0), part("R2", 0, 2, rotation=180)))
        turned = Board((part("R1", 0, 0, rotation=0), part("R2", 0, 2, rotation=90)))
        leds = Board((part("D1", 0, 0, footprint="LED_0603", rotation=0),
                      part("D2", 0, 2, footprint="LED_0603", rotation=180)))
        self.assertEqual(placement.check_rotation(flipped, self.config), [])
        self.assertEqual(rules(placement.check_rotation(turned, self.config)), ["PL003"])
        self.assertEqual(rules(placement.check_rotation(leds, self.config)), ["PL003"])

    def test_stranded_part_is_reported(self) -> None:
        near = Board((self.ic, part("R1", 3, 3, ("SIG", "N1")), part("R2", 4, 3, ("N1", "N2"))))
        far = Board((self.ic, part("R1", 30, 30, ("SIG", "N1")), part("R2", 0, 4, ("N1", "SIG"))))
        self.assertEqual(placement.check_stranded(near, self.config), [])
        reported = {s for f in placement.check_stranded(far, self.config) for s in f.subjects}
        self.assertIn("R1", reported)
        self.assertNotIn("R2", reported)

    def test_metrics_count_crossing_ratsnest_lines(self) -> None:
        board = Board((part("R1", 0, 0, ("N1", "N2"), pitch=4), part("R2", 0, 4, ("N2", "N1"), pitch=4)))
        metrics = placement.placement_metrics(board, self.config)
        self.assertEqual(metrics["ratsnest_crossings"], 1)
        self.assertEqual(metrics["ratsnest_edges"], 2)
        self.assertEqual(metrics["per_block"], {})

    def test_metrics_are_counted_per_block_when_the_board_has_blocks(self) -> None:
        def grouped(ref: str, x: float, y: float, nets: tuple[str, str], block: str) -> Footprint:
            return replace(part(ref, x, y, nets, pitch=4), block=block)

        board = Board((grouped("R1", 0, 0, ("N1", "N2"), "in"), grouped("R2", 0, 4, ("N2", "N1"), "in"),
                       grouped("R3", 10, 0, ("N1", "N3"), "")))
        metrics = placement.placement_metrics(board, self.config)
        self.assertEqual(metrics["per_block"], {
            "(between blocks)": {"edges": 1, "length_mm": 7.2, "crossings": 0},
            "in": {"edges": 2, "length_mm": 11.3, "crossings": 1}})
        self.assertEqual(report.metric_lines(metrics, per_group=True)[1:], [
            "  (between blocks): 1 lines, 7.2 mm, 0 crossings", "  block in: 2 lines, 11.3 mm, 1 crossings"])
        no_blocks = placement.placement_metrics(Board(tuple(replace(fp, block="") for fp in board.footprints)),
                                                self.config)
        self.assertEqual(report.metric_lines(no_blocks, per_group=True)[1:], ["  /: 3 lines, 18.5 mm, 1 crossings"])


class RoutingTests(unittest.TestCase):
    def setUp(self) -> None:
        self.config = Config()
        self.parts = (part("R1", 0, 0, ("A", "N")), part("R2", 10, 0, ("N", "B")))

    def board(self, *tracks: Track, vias: tuple[Via, ...] = ()) -> Board:
        return Board(self.parts, tracks, vias)

    def test_width_change_inside_a_run_is_reported(self) -> None:
        board = self.board(track("N", 0.5, 0, 5, 0, 0.3), track("N", 5, 0, 9.5, 0, 0.2))
        self.assertIn("RT001", rules(routing.check_routing_geometry(board, self.config)))

    def test_width_change_at_a_via_passes(self) -> None:
        board = self.board(track("N", 0.5, 0, 5, 0, 0.3), track("N", 5, 0, 9.5, 0, 0.2), vias=(Via("N", 5, 0, 0.6),))
        self.assertEqual(routing.check_routing_geometry(board, self.config), [])

    def test_short_neck_down_into_a_pad_passes_and_narrow_insert_does_not(self) -> None:
        escape = self.board(track("N", 0.5, 0, 1.5, 0, 0.15), track("N", 1.5, 0, 9.5, 0, 0.3))
        insert = self.board(track("N", 0.5, 0, 4, 0, 0.3), track("N", 4, 0, 4.5, 0, 0.15),
                            track("N", 4.5, 0, 9.5, 0, 0.3))
        self.assertNotIn("RT001", rules(routing.check_routing_geometry(escape, self.config)))
        self.assertIn("RT001", rules(routing.check_routing_geometry(insert, self.config)))

    def test_long_escape_that_widens_on_the_courtyard_edge_passes(self) -> None:
        qfp = Footprint("U1", "LQFP-48", 0, 0, 0, "F", "/", (-4.0, -4.0, 4.0, 4.0), (pad("1", "N", -3.5, 0, 0.3),))
        load = part("C1", 12, 0, ("N", "GND"))
        def board(step: float) -> Board:
            return Board((qfp, load), (track("N", -3.5, 0, step, 0, 0.15), track("N", step, 0, 11.5, 0, 0.3)))

        self.assertNotIn("RT001", rules(routing.check_routing_geometry(board(3.95), self.config)))  # on the line
        self.assertNotIn("RT001", rules(routing.check_routing_geometry(board(4.4), self.config)))
        self.assertIn("RT001", rules(routing.check_routing_geometry(board(2.0), self.config)))  # inside the package
        self.assertIn("RT001", rules(routing.check_routing_geometry(board(5.0), self.config)))  # 1 mm past it
        stub = Board((qfp, load), (track("N", -3.5, 0, 10.5, 0, 0.15), track("N", 10.5, 0, 11.5, 0, 0.3)))
        self.assertNotIn("RT001", rules(routing.check_routing_geometry(stub, self.config)))  # a 1 mm wider entry

    def test_chamfered_corner_is_not_a_jog(self) -> None:
        board = self.board(track("N", 0.5, 0, 5, 0), track("N", 5, 0, 5.1, 0.1), track("N", 5.1, 0.1, 5.1, 6),
                           track("N", 5.1, 6, 9.5, 0))
        self.assertFalse(any("jog" in f.message for f in routing.check_routing_geometry(board, self.config)))

    def test_jogs_are_warnings_but_collinear_pieces_and_invisible_offsets_pass(self) -> None:
        straight = self.board(track("N", 0.5, 0, 5, 0), track("N", 5, 0, 9.5, 0))
        jog = self.board(track("N", 0.5, 0, 5, 0), track("N", 5, 0, 5, 0.1), track("N", 5, 0.1, 9.5, 0.1))
        offset = self.board(track("N", 0.5, 0, 5, 0), track("N", 5, 0, 5, 0.05), track("N", 5, 0.05, 9.5, 0.05))
        self.assertEqual(routing.check_routing_geometry(straight, self.config), [])
        self.assertEqual(routing.check_routing_geometry(offset, self.config), [])
        found = [f for f in routing.check_routing_geometry(jog, self.config) if f.rule == "RT003"]
        self.assertEqual([f.severity for f in found], ["warning"])
        self.assertIn("jog", found[0].message)

    def test_acute_and_right_angle_corners(self) -> None:
        acute = self.board(track("N", 0.5, 0, 5, 3), track("N", 5, 3, 4, 0))
        square = self.board(track("N", 0.5, 0, 5, 0), track("N", 5, 0, 5, 4), track("N", 5, 4, 9.5, 0))
        self.assertTrue(any("acute" in f.message for f in routing.check_routing_geometry(acute, self.config)))
        self.assertIn(("RT006", "info"), [(f.rule, f.severity) for f in routing.check_routing_geometry(square, self.config)])

    def test_long_detour_is_reported(self) -> None:
        board = self.board(track("N", 0.5, 0, 0.5, 8), track("N", 0.5, 8, 9.5, 8), track("N", 9.5, 8, 9.5, 0))
        self.assertEqual(rules(routing.check_detours(board, self.config)), ["RT002"])

    def test_pieces_off_the_45_degree_directions_are_reported(self) -> None:
        on_grid = self.board(track("N", 0.5, 0, 3, 0), track("N", 3, 0, 5, -2), track("N", 5, -2, 5, 3))
        self.assertEqual(routing.check_off_angle(on_grid, self.config), [])
        slanted = self.board(track("N", 0.5, 0, 9.5, -3))  # 18 degrees
        (found,) = routing.check_off_angle(slanted, self.config)
        self.assertEqual((found.rule, found.subjects), ("RT009", ("N", "F.Cu")))
        self.assertIn("at 18°", found.message)
        self.assertEqual(registry.RULES["RT009"].severity, "info")
        short = self.board(track("N", 0.5, 0, 0.6, -0.1), track("N", 0.6, -0.1, 0.65, -0.12))  # 45 and 22 degrees
        self.assertEqual(routing.check_off_angle(short, self.config), [])
        inside = self.board(track("N", 0.4, 0.1, 0.6, -0.1), track("N", 0.4, -0.2, 0.6, 0.0))  # within R1's pad
        self.assertEqual(routing.check_off_angle(inside, self.config), [])
        turned = Board((part("U1", 0, 0, ("A", "N"), rotation=30, footprint="QFN"),),
                       (track("N", 0.5, 0, 0.5 + 2 * math.cos(math.radians(30)), -2 * math.sin(math.radians(30))),))
        self.assertEqual(routing.check_off_angle(turned, self.config), [])  # in line with its turned part


class FastSignalTests(unittest.TestCase):
    def setUp(self) -> None:
        self.config = Config()
        self.parts = (part("U1", 0, 10, ("SPI_CLK", "GND")), part("U2", 20, 10, ("GND", "SPI_CLK")))
        self.track = track("SPI_CLK", 0.5, 10, 19.5, 10)

    def board(self, copper: dict[str, str], *, vias: tuple[Via, ...] = (), tracks: tuple[Track, ...] = (),
              outline: tuple[tuple[tuple[float, float], ...], ...] = ()) -> Board:
        def copper_at(layer: str, x: float, y: float) -> str | None:
            for span, net in copper.items():
                low, high = (float(v) for v in span.split(":"))
                if layer == "B.Cu" and low <= x < high:
                    return net
            return None
        return Board(self.parts, tracks or (self.track,), vias, copper_at=copper_at, outline=outline)

    def test_reference_gap_and_split_are_reported(self) -> None:
        solid = self.board({"-99:99": "GND"})
        gap = self.board({"-99:8": "GND", "9:99": "GND"})
        split = self.board({"-99:10": "GND", "10:99": "+3V3"})
        self.assertEqual(routing.check_reference(solid, self.config), [])
        self.assertIn("detours ≥10 mm", routing.check_reference(gap, self.config)[0].message)
        self.assertIn("between GND, +3V3", routing.check_reference(split, self.config)[0].message)

    def test_short_void_passes_and_long_slot_is_reported(self) -> None:
        def plane_with_void(half_length: float) -> Board:
            def copper_at(layer: str, x: float, y: float) -> str | None:
                inside = 8.5 <= x <= 9.5 and abs(y - 10) <= half_length
                return None if layer != "B.Cu" or inside else "GND"
            return Board(self.parts, (self.track,), copper_at=copper_at)
        self.assertEqual(routing.check_reference(plane_with_void(0.5), self.config), [])
        self.assertEqual(rules(routing.check_reference(plane_with_void(6.0), self.config)), ["RT004"])

    def test_reference_rule_is_skipped_without_zone_data(self) -> None:
        self.assertEqual(routing.check_reference(Board(self.parts, (self.track,)), self.config), [])

    def test_layer_change_needs_a_nearby_ground_via(self) -> None:
        tracks = (track("SPI_CLK", 0.5, 10, 10, 10), track("SPI_CLK", 10, 10, 19.5, 10, layer="B.Cu"))
        signal = Via("SPI_CLK", 10, 10, 0.6)
        stitched = self.board({}, tracks=tracks, vias=(signal, Via("GND", 11, 10, 0.6)))
        missing = self.board({}, tracks=tracks, vias=(signal, Via("GND", 15, 10, 0.6)))
        self.assertEqual(routing.check_stitching(stitched, self.config), [])
        self.assertEqual(rules(routing.check_stitching(missing, self.config)), ["RT005"])

    def test_layer_change_sharing_a_reference_layer_passes(self) -> None:
        tracks = (track("SPI_CLK", 0.5, 10, 10, 10), track("SPI_CLK", 10, 10, 19.5, 10, layer="In2.Cu"))
        board = Board(self.parts, tracks, (Via("SPI_CLK", 10, 10, 0.6),),
                      copper_layers=("F.Cu", "In1.Cu", "In2.Cu", "B.Cu"))
        self.assertEqual(routing.check_stitching(board, self.config), [])

    def test_capacitor_closes_the_return_over_a_power_plane(self) -> None:
        tracks = (track("SPI_CLK", 0.5, 10, 10, 10), track("SPI_CLK", 10, 10, 19.5, 10, layer="B.Cu"))
        cap = part("C1", 11, 11, ("+3V3", "GND"))
        board = Board((*self.parts, cap), tracks, (Via("SPI_CLK", 10, 10, 0.6),),
                      copper_at=lambda layer, x, y: "+3V3" if layer == "F.Cu" else "GND")
        self.assertEqual(routing.check_stitching(board, self.config), [])

    def test_fast_signal_near_the_edge_is_reported(self) -> None:
        wide = ((-5.0, -5.0), (25.0, -5.0), (25.0, 25.0), (-5.0, 25.0))
        tight = ((-5.0, 8.5), (25.0, 8.5), (25.0, 25.0), (-5.0, 25.0))
        self.assertEqual(routing.check_edge_distance(self.board({}, outline=(wide,)), self.config), [])
        self.assertEqual(rules(routing.check_edge_distance(self.board({}, outline=(tight,)), self.config)), ["RT007"])

    def test_slow_nets_are_not_checked(self) -> None:
        slow = track("LED_EN", 0.5, 10, 19.5, 10)
        board = Board(self.parts, (slow,), copper_at=lambda layer, x, y: None)
        self.assertEqual(routing.check_reference(board, self.config), [])


class PowerAndDecouplingTests(unittest.TestCase):
    def setUp(self) -> None:
        self.config = Config()
        self.ic = part("U1", 0, 0, ("+3V3", "GND"), footprint="QFN", pitch=0.5)

    def test_decoupling_ground_needs_a_via_pour_or_direct_track(self) -> None:
        cap = part("C1", -0.25, 1.5, ("+3V3", "GND"))
        poured = part("C1", -0.25, 1.5, ("+3V3", "GND"), pours=("", "solid"))
        stub = (track("GND", 0.25, 1.5, 3, 1.5),)
        direct = (track("GND", 0.25, 1.5, 0.25, 0),)
        self.assertEqual(rules(routing.check_decoupling_vias(Board((self.ic, cap), stub), self.config)), ["RT008"])
        via = Board((self.ic, cap), stub, vias=(Via("GND", 1.0, 1.5, 0.6),))
        self.assertEqual(routing.check_decoupling_vias(via, self.config), [])
        self.assertEqual(routing.check_decoupling_vias(Board((self.ic, poured)), self.config), [])
        self.assertEqual(routing.check_decoupling_vias(Board((self.ic, cap), direct), self.config), [])

    def test_unrouted_decoupling_ground_is_left_to_the_unrouted_count(self) -> None:
        cap = part("C1", -0.25, 1.5, ("+3V3", "GND"))
        self.assertEqual(routing.check_decoupling_vias(Board((self.ic, cap)), self.config), [])

    def test_wide_supply_track_needs_more_than_one_via(self) -> None:
        load = (self.ic, part("U2", 10, 0, ("+5V", "GND")))
        wide = (track("+5V", 9.5, 0, 5, 0, 0.8),)
        single = Board(load, wide, (Via("+5V", 5, 0, 0.6),))
        double = Board(load, wide, (Via("+5V", 5, 0, 0.6), Via("+5V", 5, 1, 0.6)))
        self.assertEqual(rules(routing.check_power_vias(single, self.config)), ["PW001"])
        self.assertEqual(routing.check_power_vias(double, self.config), [])

    def test_unequal_pad_connections_of_small_passives(self) -> None:
        equal = Board((part("R1", 0, 0, ("N1", "N2"), footprint="R_0402"),),
                      (track("N1", -0.5, 0, -3, 0, 0.2), track("N2", 0.5, 0, 3, 0, 0.2)))
        unequal = Board((part("R1", 0, 0, ("N1", "N2"), footprint="R_0402"),),
                        (track("N1", -0.5, 0, -3, 0, 0.2), track("N2", 0.5, 0, 3, 0, 0.6)))
        cap = part("C1", 0, 0, ("+3V3", "GND"), footprint="C_0402", pours=("", "solid"))
        poured = Board((cap,), (track("+3V3", -0.5, 0, -3, 0, 0.2),))
        self.assertEqual(assembly.check_tombstoning(equal, self.config), [])
        self.assertEqual(rules(assembly.check_tombstoning(unequal, self.config)), ["MF001"])
        self.assertIn("solid pour", assembly.check_tombstoning(poured, self.config)[0].message)
        self.assertEqual(assembly.check_tombstoning(Board((cap,)), self.config), [])


class AssemblyTests(unittest.TestCase):
    def setUp(self) -> None:
        self.config = Config()

    def test_hidden_designator_is_reported(self) -> None:
        hidden = part("R1", 0, 0, text=Text("F.Silkscreen", False, (-0.5, 1.0, 0.5, 1.8)))
        self.assertEqual(rules(assembly.check_hidden_designators(Board((hidden,)), self.config)), ["MK001"])

    def test_parts_outside_the_bom_need_no_designator(self) -> None:
        hidden = Text("F.Silkscreen", False, (-0.5, 1.0, 0.5, 1.8))
        net_tie = Footprint("NT1", "NetTie-2_SMD", 0, 0, 0, "F", "/", (-1, -1, 1, 1),
                            (pad("1", "A", -0.5, 0), pad("2", "B", 0.5, 0)), "", hidden, in_bom=False)
        self.assertEqual(assembly.check_hidden_designators(Board((net_tie,)), self.config), [])

    def test_holes_net_ties_and_shield_cans_need_no_designator_even_in_the_bom(self) -> None:
        hidden = Text("F.Silkscreen", False, (-0.5, 1.0, 0.5, 1.8))
        hole = Footprint("H1", "MountingHole_3.2mm_M3_Pad", 30, 0, 0, "F", "/", (28, -2, 32, 2),
                         (pad("1", "GND", 30, 0, 3.0),), "", hidden)
        net_tie = Footprint("NT1", "NetTie-2_SMD_Pad0.5mm", 40, 0, 0, "F", "/", (39, -1, 41, 1),
                            (pad("1", "A", 39.5, 0), pad("2", "B", 40.5, 0)), "", hidden)
        can = Footprint("J9", "Shield_Can_20x20", 0, 0, 0, "F", "/", (-10, -10, 10, 10),
                        (pad("1", "GND", 9.5, 0),), "", hidden)
        board = Board((hole, net_tie, can, part("R1", 0, 0, text=hidden)))
        self.assertEqual([f.subjects for f in assembly.check_hidden_designators(board, self.config)], [("R1",)])

    def test_a_shield_can_wall_leaves_no_room_beside_a_part(self) -> None:
        text = Text("F.Silkscreen", True, (-0.5, 6.0, 0.5, 6.8))
        crowd = [part(f"C{i}", x, y) for i, (x, y) in enumerate(
            [(-2, -1.1), (2, -1.1), (-2, 0), (2, 0), (-2, 1.1), (0, 1.1), (2, 1.1)], start=10)]
        wall = Pad("1", "GND", 0, -1.1, (-1.0, -1.6, 1.0, -0.6), frozenset({"F.Cu"}), "")
        can = Footprint("J9", "Shield_Can_20x20", 0, 0, 0, "F", "/", (-10, -10, 10, 10), (wall,))
        open_side = Board((part("R1", 0, 0, text=text), *crowd))
        walled = Board((part("R1", 0, 0, text=text), *crowd, can))
        self.assertIn("room beside it", assembly.check_designator_placement(open_side, self.config)[0].message)
        self.assertEqual(assembly.check_designator_placement(walled, self.config), [])

    def test_designator_inside_a_shield_frame_is_not_nearer_the_frame(self) -> None:
        good = part("R1", 0, 0, text=Text("F.Silkscreen", True, (-0.5, 0.8, 0.5, 1.6)))
        shield = Footprint("J9", "Shield_Frame", 0, 0, 0, "F", "/", (-20, -20, 20, 20), (pad("1", "GND", 19, 19),))
        self.assertEqual(assembly.check_designator_placement(Board((good, shield)), self.config), [])

    def test_designator_beside_its_part_passes(self) -> None:
        good = part("R1", 0, 0, text=Text("F.Silkscreen", True, (-0.5, 0.7, 0.5, 1.5)))
        self.assertEqual(assembly.check_designator_placement(Board((good,)), self.config), [])

    def test_designator_far_on_other_side_or_nearer_another_part(self) -> None:
        far = part("R1", 0, 0, text=Text("F.Silkscreen", True, (-0.5, 3.0, 0.5, 3.8)))
        back = part("R1", 0, 0, text=Text("B.Silkscreen", True, (-0.5, 0.7, 0.5, 1.5)))
        neighbour = part("R2", 0, 4.4)
        self.assertIn("nearer to R2", assembly.check_designator_placement(Board((far, neighbour)), self.config)[0].message)
        self.assertIn("on the back", assembly.check_designator_placement(Board((back,)), self.config)[0].message)

    def test_distant_designator_passes_only_where_there_is_no_room_beside_the_part(self) -> None:
        text = Text("F.Silkscreen", True, (-0.5, 6.0, 0.5, 6.8))
        crowd = [part(f"C{i}", x, y) for i, (x, y) in enumerate(
            [(-2, -1.1), (0, -1.1), (2, -1.1), (-2, 0), (2, 0), (-2, 1.1), (0, 1.1), (2, 1.1)], start=10)]
        lone = assembly.check_designator_placement(Board((part("R1", 0, 0, text=text),)), self.config)
        crowded = assembly.check_designator_placement(Board((part("R1", 0, 0, text=text), *crowd)), self.config)
        self.assertIn("room beside it", lone[0].message)
        self.assertEqual(crowded, [])
        nearer_c11 = Text("F.Silkscreen", True, (-0.5, -2.4, 0.5, -1.7))
        ambiguous = Board((part("R1", 0, 0, text=nearer_c11), *crowd))
        self.assertEqual(assembly.check_designator_placement(ambiguous, self.config), [])
        roomy = Board((part("R1", 0, 0, text=nearer_c11), crowd[1]))
        self.assertIn("nearer to C11", assembly.check_designator_placement(roomy, self.config)[0].message)

    def test_testpoint_needs_ground_nearby_and_a_large_enough_pad(self) -> None:
        def testpoint(ref: str, x: float, net: str, size: float = 1.0) -> Footprint:
            return Footprint(ref, "TestPoint_Pad", x, 0, 0, "F", "/", (x - 0.6, -0.6, x + 0.6, 0.6),
                             (pad("1", net, x, 0, size),))
        signal, ground, far_ground = testpoint("TP1", 0, "SIG"), testpoint("TP2", 5, "GND"), testpoint("TP2", 30, "GND")
        self.assertEqual(assembly.check_testpoints(Board((signal, ground)), self.config), [])
        self.assertEqual(rules(assembly.check_testpoints(Board((signal, far_ground)), self.config)), ["TP001"])
        small = Board((testpoint("TP1", 0, "SIG", 0.5), ground))
        self.assertEqual(rules(assembly.check_testpoints(small, self.config)), ["TP002"])

    def test_parts_need_a_3d_model_that_kicad_can_find(self) -> None:
        def modelled(ref: str, models: tuple[tuple[str, str], ...] | None, footprint: str = "C_0402") -> Footprint:
            return replace(part(ref, 0, 0, footprint=footprint), models=models)

        board = Board((modelled("C1", (("${KICAD10_3DMODEL_DIR}/C.step", "found"),)), modelled("C2", ()),
                       modelled("C3", (("${KIPRJMOD}/x.wrl", "missing"),)), modelled("C4", (("${NOPE}/x.step", "unresolved"),)),
                       modelled("C5", None), modelled("H1", (), "MountingHole_3.2mm"), modelled("TP1", (), "TestPoint"),
                       modelled("JP1", (), "SolderJumper-2_P1.3mm_Open")))
        found = {f.subjects[0]: f.message for f in assembly.check_models(board, self.config)}
        self.assertEqual(sorted(found), ["C2", "C3", "C4"])
        self.assertIn("has no 3D model", found["C2"])
        self.assertIn("the file is not there", found["C3"])
        self.assertIn("its path variable is not set", found["C4"])
        self.assertEqual(registry.RULES["MF003"].stage, "routing")

    def test_model_paths_resolve_as_kicad_resolves_them(self) -> None:
        with tempfile.TemporaryDirectory() as folder:
            root = Path(folder)
            (root / "stock" / "C.3dshapes").mkdir(parents=True)
            (root / "stock" / "C.3dshapes" / "C_0402.step").write_text("", encoding="utf-8")
            (root / "project").mkdir()
            (root / "project" / "own.wrl").write_text("", encoding="utf-8")
            variables = {"KICAD10_3DMODEL_DIR": str(root / "stock"), "KICAD8_3DMODEL_DIR": str(root / "stock"),
                         "KIPRJMOD": str(root / "project")}

            def state(name: str) -> str:
                return kicad_backend.model_state(name, variables, root / "project")

            self.assertEqual(state("${KICAD8_3DMODEL_DIR}/C.3dshapes/C_0402.wrl"), "found")  # STEP stands in
            self.assertEqual(state("${KIPRJMOD}/own.wrl"), "found")
            self.assertEqual(state("C.3dshapes/C_0402.step"), "found")  # a bare name: the stock folder
            self.assertEqual(state("${KIPRJMOD}/gone.step"), "missing")
            self.assertEqual(state("${MY_MODELS}/x.step"), "unresolved")
            self.assertEqual(state("kicad-embed://x.step"), "found")

    def test_missing_mounting_holes_are_info(self) -> None:
        bare = Board((part("R1", 0, 0),))
        held = Board((part("R1", 0, 0), part("H1", 5, 5, ("",), footprint="MountingHole_3.2mm_M3")))
        self.assertEqual([(f.rule, f.severity) for f in assembly.check_mounting(bare, self.config)], [("MH001", "info")])
        self.assertEqual(assembly.check_mounting(held, self.config), [])

    def test_open_outline_is_reported_at_the_middle_of_its_box(self) -> None:
        box = ((0.0, 0.0), (40.0, 0.0), (40.0, 30.0), (0.0, 30.0))
        closed = Board((part("R1", 5, 5),), outline=(box,))
        open_outline = Board((part("R1", 5, 5),), outline=(box,), outline_closed=False)
        self.assertEqual(assembly.check_outline(closed, self.config), [])
        found = assembly.check_outline(open_outline, self.config)
        self.assertEqual([(f.rule, f.severity, f.x, f.y) for f in found], [("MF002", "warning", 20.0, 15.0)])


class EmptyBoardTests(unittest.TestCase):
    def test_an_empty_board_gets_no_findings(self) -> None:
        self.assertEqual(registry.lint(Board(()), Config()).findings, ())


class NetNameTests(unittest.TestCase):
    def test_ground_variants_are_ground_and_signals_are_not(self) -> None:
        config = Config()
        for net in ("GND", "AGND", "GNDA", "GND_S", "GND_USB", "/sub/GNDD", "VSS", "0V"):
            self.assertTrue(config.is_ground(net), net)
        for net in ("REF_10V", "SIG_GND_SENSE_EN", "+3V3", "SENSE"):
            self.assertFalse(config.is_ground(net), net)


def pl002_as_warning(case: unittest.TestCase) -> None:
    """Report PL002 as a warning during a test, as the command-line tests use its near miss to fail a run."""
    patcher = mock.patch.dict(registry.RULES, {"PL002": replace(registry.RULES["PL002"], severity="warning")})
    patcher.start()
    case.addCleanup(patcher.stop)


class ConfigAndCliTests(unittest.TestCase):
    def setUp(self) -> None:
        pl002_as_warning(self)
        self.board = Board((part("C1", 0, 0), part("C2", 0.15, 3), part("H1", 9, 9, ("",), footprint="MountingHole")))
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
            stored = () if {"--state", "--no-state"} & set(args) else ("--no-state",)
            code = cli.main(["board.kicad_pcb", *stored, *args], loader=lambda path, refill: self.board)
        return code, out.getvalue()

    def test_every_rule_code_is_registered_with_a_category(self) -> None:
        checks = ("placement.py", "routing.py", "assembly.py", "rules.py")
        sources = "".join((scripts / "pcblint" / name).read_text(encoding="utf-8") for name in checks)
        reported = set(re.findall(r'Finding\(\s*"([A-Z]{2}\d{3})"', sources))
        declared = {code for _, codes in registry.CHECKS for code in codes} | set(registry.LINTER_RULES)
        self.assertEqual(reported, set(registry.RULES))
        self.assertEqual(declared, set(registry.RULES))
        self.assertTrue(all(rule.category in registry.CATEGORIES for rule in registry.RULES.values()))

    def test_rules_below_the_precision_bar_report_info_unless_the_config_raises_them(self) -> None:
        board = Board((part("C1", 0, 0), part("C2", 0.15, 3)))

        def severities(config: Config) -> list[str]:
            return [f.severity for f in registry.lint(board, config).findings if f.rule == "PL002"]

        with mock.patch.dict(registry.RULES, {"PL002": replace(registry.RULES["PL002"], severity="info")}):
            self.assertEqual(severities(Config()), ["info"])
            self.assertEqual(severities(Config(severity={"PL002": "warning"})), ["warning"])
        self.assertEqual(severities(Config(severity={"PL002": "info"})), ["info"])

    def test_severity_table_needs_known_rules_and_levels(self) -> None:
        config = cli.load_config(self.write("s.toml", '[severity]\nPL002 = "info"\nMK001 = "warning"\n'))
        self.assertEqual(dict(config.severity), {"PL002": "info", "MK001": "warning"})
        for text in ('[severity]\nPL999 = "info"\n', '[severity]\nPL002 = "error"\n', 'severity = "info"\n'):
            with self.assertRaises(ValueError):
                cli.load_config(self.write("t.toml", text))

    def test_ignore_with_reason_suppresses_matching_findings(self) -> None:
        config = cli.load_config(self.write("a.toml", '[[ignore]]\nrule = "PL002"\nsubjects = ["C*"]\nreason = "Test"\n'))
        self.assertEqual(registry.lint(self.board, config).findings, ())

    def test_ignore_matching_all_names_one_part_on_one_net_down_to_its_pins(self) -> None:
        pads = (pad("1", "+3V3", -3, 0), pad("2", "+3V3", 2, 0), pad("3", "GND", 0, 0), pad("4", "+3V3", 3, 0))
        board = Board((Footprint("U1", "QFN", 0, 0, 0, "F", "/", (-4, -1, 4, 1), pads),
                       part("C1", -3, 1.6, ("+3V3", "GND"))))
        (finding,) = [f for f in registry.lint(board, Config()).findings if f.rule == "PL001"]
        self.assertEqual((finding.subjects, finding.pins), (("U1", "+3V3"), ("U1.2", "U1.4")))

        def kept(match: str, *patterns: str) -> bool:
            config = Config(ignores=(Ignore("PL001", patterns, "Test", match),))
            return any(f.rule == "PL001" for f in registry.lint(board, config).findings)

        self.assertFalse(kept("all", "U1", "+3V3", "U1.[24]"))
        self.assertTrue(kept("all", "U1", "+3V3", "U1.2"))  # pin 4 is not named, so the finding stays
        self.assertTrue(kept("all", "U1", "U1.*"))  # nor is the net
        self.assertFalse(kept("any", "U1.4"))
        config = cli.load_config(self.write("all.toml", '[[ignore]]\nrule = "PL001"\nmatch = "all"\n'
                                                        'subjects = ["U1", "+3V3", "U1.?"]\nreason = "Test"\n'))
        self.assertEqual(config.ignores[0].match, "all")
        for text in ('match = "every"\n', 'mode = "all"\n'):
            with self.assertRaises(ValueError):
                cli.load_config(self.write("bad.toml", f'[[ignore]]\nrule = "PL001"\n{text}'
                                                       'subjects = ["U1"]\nreason = "Test"\n'))

    def test_ignore_without_reason_and_unknown_setting_are_errors(self) -> None:
        with self.assertRaises(ValueError):
            cli.load_config(self.write("b.toml", '[[ignore]]\nrule = "PL002"\nsubjects = ["C1"]\n'))
        with self.assertRaises(ValueError):
            cli.load_config(self.write("c.toml", "near_mis_mm = 0.2\n"))
        with self.assertRaises(ValueError):
            cli.load_config(self.write("c2.toml", 'stranded_mm = "far"\n'))

    def test_example_config_matches_the_defaults(self) -> None:
        self.assertEqual(cli.load_config(scripts.parent / "assets/pcblint.toml"), Config())

    def test_disable_and_thresholds_apply(self) -> None:
        disabled = cli.load_config(self.write("d.toml", 'disable = ["PL002"]\n'))
        strict = cli.load_config(self.write("e.toml", "near_miss_mm = 0.1\n"))
        self.assertEqual(registry.lint(self.board, disabled).findings, ())
        self.assertEqual(registry.lint(self.board, strict).findings, ())

    def test_config_beside_the_board_is_read_unless_another_or_none_is_asked_for(self) -> None:
        board = str(self.dir / "board.kicad_pcb")

        def run(*args: str) -> tuple[int, str]:
            with contextlib.redirect_stdout(io.StringIO()) as out, contextlib.redirect_stderr(io.StringIO()):
                code = cli.main([board, "--no-state", *args], loader=lambda path, refill: self.board)
            return code, out.getvalue()

        code, out = run()
        self.assertEqual((code, out.splitlines()[1]), (1, "Config: none, default settings "
                                                          "(pcblint.toml beside the board is read when there is one)"))
        beside = self.write("pcblint.toml", 'disable = ["PL002"]\n')
        code, out = run()
        self.assertEqual((code, out.splitlines()[1]), (0, f"Config: {beside}"))
        self.assertEqual(json.loads(run("--format", "json")[1])["summary"]["config"], str(beside))
        self.assertEqual(run("--no-config")[0], 1)
        other = self.write("other.toml", "near_miss_mm = 0.3\n")
        code, out = run("--config", str(other))
        self.assertEqual((code, out.splitlines()[1]), (1, f"Config: {other}"))

    def test_cli_exit_codes_and_json_output(self) -> None:
        code, out = self.run_cli("--format", "json")
        self.assertEqual(code, 1)
        self.assertEqual(json.loads(out)["findings"][0]["rule"], "PL002")

    def test_stored_set_reports_only_changes_and_keeps_new_findings_new(self) -> None:
        stored = str(self.dir / "stored.json")
        hole = part("H1", 90, 90, ("",), footprint="MountingHole")
        first_pair = (part("C1", 0, 0), part("C2", 0.15, 3))
        second_pair = (part("R1", 20, 0, footprint="R_0402"), part("R2", 20.2, 3, footprint="R_0402"))
        self.board = Board((*first_pair, hole))
        code, out = self.run_cli("--state", stored)
        self.assertEqual((code, out.split(";")[0]), (0, "pcblint routing: first run, 1 warning and 0 info stored as known"))
        self.assertEqual(self.run_cli("--state", stored)[0], 0)
        self.board = Board((*first_pair, *second_pair, hole))
        for _ in range(2):
            code, out = self.run_cli("--state", stored)
            self.assertEqual(code, 1)
            self.assertIn("1 new warning,", out)
            self.assertIn("R1 and R2", out)
            self.assertNotIn("C1 and C2", out)
        aligned = (part("C1", 0, 0), part("C2", 0, 3))
        self.board = Board((*aligned, *second_pair, hole))
        code, out = self.run_cli("--state", stored)
        self.assertEqual(code, 1)
        self.assertIn("1 fixed", out)
        self.assertIn("Fixed (1):\n  PL002 C1, C2", out)
        self.assertEqual(self.run_cli("--state", stored, "--accept")[0], 0)
        self.assertEqual(self.run_cli("--state", stored)[0], 0)
        self.board = Board((*first_pair, *second_pair, hole))
        code, out = self.run_cli("--state", stored, "--format", "json")
        data = json.loads(out)
        self.assertEqual((code, data["summary"]["new_warnings"]), (1, 1))
        self.assertEqual({f["subjects"][0]: f["status"] for f in data["findings"]}, {"C1": "new", "R1": "known"})

    def test_rules_that_did_not_run_keep_their_stored_entries(self) -> None:
        stored = str(self.dir / "stored.json")
        self.assertEqual(self.run_cli("--state", stored)[0], 0)
        self.write("off.toml", 'disable = ["PL002"]\n')
        code, out = self.run_cli("--state", stored, "--config", str(self.dir / "off.toml"))
        self.assertEqual(code, 0)
        self.assertNotIn("fixed;", out.replace("0 fixed;", ""))
        self.assertIn("0 new warnings", self.run_cli("--state", stored)[1])

    def test_findings_sharing_rule_and_subjects_are_told_apart_by_position(self) -> None:
        def jog(x: float) -> Finding:
            return Finding("RT003", "warning", ("N", "F.Cu"), "jog", x, 0)
        stored = state.stored_from([jog(0), jog(10)])
        change = state.compare(stored, [jog(0.5), jog(10.2), jog(30)], frozenset({"RT003"}))
        self.assertEqual([f.x for f in change.new], [30])
        self.assertEqual(change.kept, {("RT003", "N", "F.Cu"): [(0.5, 0), (10.2, 0)]})
        gone = state.compare(stored, [jog(10.2)], frozenset({"RT003"}))
        self.assertEqual((gone.new, gone.fixed), ((), ((("RT003", "N", "F.Cu"), (0, 0)),)))

    def test_stored_set_files_are_named_per_board(self) -> None:
        a, b = state.default_path(Path("x/board.kicad_pcb")), state.default_path(Path("y/board.kicad_pcb"))
        self.assertNotEqual(a, b)
        self.assertEqual(a, state.default_path(Path("x/../x/board.kicad_pcb")))
        self.assertTrue(a.name.startswith("board-"))

    def test_bad_stored_set_and_accept_without_one_exit_with_2(self) -> None:
        self.assertEqual(self.run_cli("--state", str(self.write("bad.json", "[]")))[0], 2)
        self.assertEqual(self.run_cli("--no-state", "--accept")[0], 2)

    def test_footprint_exception_suppresses_its_rule_and_reports_misuse(self) -> None:
        def with_field(fp: Footprint, field: str) -> Footprint:
            return Footprint(fp.ref, fp.footprint, fp.x, fp.y, fp.rotation, fp.side, fp.sheet, fp.bbox, fp.pads,
                             lint_exception=field)
        c1, c2 = part("C1", 0, 0), part("C2", 0.15, 3)
        config = Config(disabled=frozenset({"MH001"}))
        excused = registry.lint(Board((with_field(c1, "PL002: row follows the connector pitch"), c2)), config)
        self.assertEqual(rules(excused.findings), [])
        no_reason = registry.lint(Board((with_field(c1, "PL002"), c2)), config)
        self.assertEqual(rules(no_reason.findings), ["LN001", "PL002"])
        unused = registry.lint(Board((with_field(c1, "PL003: kept for later"), c2)), config)
        self.assertEqual(rules(unused.findings), ["LN002", "PL002"])

    def test_suppressed_findings_are_counted_by_mechanism(self) -> None:
        c1, c2, c3, c4 = part("C1", 0, 0), part("C2", 0.15, 3), part("R1", 20, 0), part("R2", 20.1, 3)
        excused = Footprint(c1.ref, c1.footprint, c1.x, c1.y, c1.rotation, c1.side, c1.sheet, c1.bbox, c1.pads,
                            lint_exception="PL002: follows the connector pitch")
        board = Board((excused, c2, c3, c4, part("H1", 9, 9, ("",), footprint="MountingHole")))
        ignore = Ignore("PL002", ("R*",), "Test")
        result = registry.lint(board, Config(ignores=(ignore,)))
        self.assertEqual((result.findings, result.excepted, result.ignored, result.disabled), ((), 1, 1, 0))
        disabled = registry.lint(board, Config(disabled=frozenset({"PL002"})))
        self.assertEqual((disabled.findings, disabled.disabled), ((), 2))
        self.assertNotIn("PL002", disabled.evaluated)

    def test_text_report_is_compact_until_asked_for_more(self) -> None:
        self.board = Board(tuple(part(f"C{i}", 10.0 * i, 0) for i in range(30))
                           + tuple(part(f"C{i}", 10.0 * (i - 30) + 0.1, 3) for i in range(30, 60))
                           + (part("H1", 900, 9, ("",), footprint="MountingHole"),))
        code, out = self.run_cli()
        self.assertEqual(code, 1)
        self.assertIn(f"first {report.DETAIL_LIMIT} of", out)
        self.assertLess(len(out.splitlines()), report.DETAIL_LIMIT + 8)
        self.assertIn("readability:", out)
        full = self.run_cli("--select", "readability")[1]
        self.assertGreater(len(full.splitlines()), report.DETAIL_LIMIT + 8)
        self.assertEqual(len(self.run_cli("--all")[1].splitlines()), len(full.splitlines()))

    def test_json_report_carries_categories_and_suppression(self) -> None:
        data = json.loads(self.run_cli("--format", "json")[1])
        self.assertEqual(data["findings"][0]["category"], "readability")
        self.assertEqual(data["summary"]["warnings"], 1)
        self.assertIn("lint_exceptions", data["summary"]["suppressed"])

    def test_every_error_exits_with_2(self) -> None:
        def broken(path: Path, refill: bool) -> Board:
            raise KeyError("bug")
        with contextlib.redirect_stderr(io.StringIO()) as err:
            self.assertEqual(cli.main(["x.kicad_pcb"], loader=broken), 2)
        self.assertIn("internal error", err.getvalue())
        self.assertEqual(self.run_cli("--config", str(self.dir / "missing.toml"))[0], 2)
        self.assertEqual(self.run_cli("--select", "PL999")[0], 2)

    def test_placement_stage_runs_placement_rules_without_a_zone_fill(self) -> None:
        widths = (track("N", 30.5, 0, 34, 0, 0.3), track("N", 34, 0, 39.5, 0, 0.2))
        self.board = Board((*self.board.footprints, part("R1", 30, 0, ("A", "N")), part("R2", 40, 0, ("N", "B"))),
                           widths)
        refills = []

        def loader(path: Path, refill: bool) -> Board:
            refills.append(refill)
            return self.board
        with contextlib.redirect_stdout(io.StringIO()) as out:
            cli.main(["b.kicad_pcb", "--no-state", "--stage", "placement", "--format", "json"], loader=loader)
        placed = json.loads(out.getvalue())
        self.assertEqual({f["rule"] for f in placed["findings"]}, {"PL002"})
        routed = json.loads(self.run_cli("--format", "json")[1])
        self.assertEqual({f["rule"] for f in routed["findings"]}, {"PL002", "RT001"})
        self.assertEqual(refills, [False])
        self.assertNotIn("RT001", registry.lint(self.board, Config(), "placement").evaluated)

    def test_strict_fails_on_every_warning_and_release_implies_it(self) -> None:
        stored = str(self.dir / "stored.json")
        self.assertEqual(self.run_cli("--state", stored)[0], 0)
        code, out = self.run_cli("--state", stored, "--strict")
        self.assertEqual(code, 1)
        self.assertIn("Warnings to fix or record a reason for (1):", out)
        self.assertIn("Strict check of the routing stage: failed, 1 warning left", out)
        self.assertEqual(self.run_cli("--state", stored, "--stage", "release")[0], 1)
        self.board = Board((part("C1", 0, 0), part("C2", 0, 3), self.board.footprints[2]))
        code, out = self.run_cli("--state", stored, "--stage", "placement", "--strict")
        self.assertEqual(code, 0)
        self.assertIn("Strict check of the placement stage: passed", out)

    def test_exception_for_a_rule_that_did_not_run_is_not_reported_unused(self) -> None:
        c1 = part("C1", 0, 0)
        excused = Footprint(c1.ref, c1.footprint, c1.x, c1.y, c1.rotation, c1.side, c1.sheet, c1.bbox, c1.pads,
                            lint_exception="MF001: hand-soldered prototype")
        board = Board((excused, part("H1", 9, 9, ("",), footprint="MountingHole")))
        self.assertEqual(rules(registry.lint(board, Config(), "placement").findings), [])
        self.assertEqual(rules(registry.lint(board, Config(), "routing").findings), ["LN002"])
        with self.assertRaises(ValueError):
            registry.lint(board, Config(), "layout")

    def test_report_shows_unrouted_connections(self) -> None:
        self.board = Board(self.board.footprints, unrouted=3)
        self.assertIn("3 connections unrouted", self.run_cli()[1])
        self.assertEqual(json.loads(self.run_cli("--format", "json")[1])["metrics"]["unrouted_connections"], 3)
        self.board = Board(self.board.footprints, unrouted=1)
        self.assertIn("1 connection unrouted", self.run_cli()[1])

    def test_pcbnew_older_than_kicad_10_is_refused(self) -> None:
        kicad_backend.check_version("10.0.7")
        for old in ("9.0.0", "8.0.4", "unknown"):
            with self.assertRaisesRegex(RuntimeError, "KiCad 10"):
                kicad_backend.check_version(old)

    def test_missing_pcbnew_exits_with_2(self) -> None:
        def no_pcbnew(path: Path, refill: bool) -> Board:
            raise ModuleNotFoundError("No module named 'pcbnew'", name="pcbnew")
        with contextlib.redirect_stderr(io.StringIO()) as err:
            self.assertEqual(cli.main(["x.kicad_pcb"], loader=no_pcbnew), 2)
        self.assertIn("bundled Python", err.getvalue())


def violation(kind: str, severity: str = "error", *items: str, excluded: bool = False,
              comment: str = "") -> dict[str, object]:
    """Return one violation as ``kicad-cli pcb drc --format json`` writes it."""
    entry: dict[str, object] = {
        "type": kind, "severity": severity, "description": f"{kind} found",
        "items": [{"description": item, "pos": {"x": 1.0, "y": 2.0}, "uuid": "0"} for item in items or ("Pad 1",)],
    }
    if excluded:
        entry |= {"excluded": True, "comment": comment}
    return entry


class DrcDigestTests(unittest.TestCase):
    def setUp(self) -> None:
        self.report = {
            "violations": [
                violation("courtyards_overlap"), violation("clearance", "error", "Track [A] on F.Cu"),
                violation("clearance", "error", "Segment on Edge.Cuts", "Footprint U1"),
                violation("lib_footprint_issues", "warning"), violation("invalid_outline", "error", "Footprint U1"),
                violation("clearance", "error", excluded=True), violation("hole_clearance", "error", excluded=True,
                                                                          comment="checked with the fab"),
            ],
            "unconnected_items": [violation("unconnected_items")],
            "schematic_parity": [],
            "ignored_checks": [{"key": "missing_courtyard", "description": "Footprint has no courtyard"}],
        }

    def test_placement_fails_only_on_courtyards_and_the_board_outline_and_edge(self) -> None:
        result = drc.digest(self.report, "Found 4 violations", "placement", 1.0)
        self.assertEqual(sorted(v.type for v in result.failing), ["clearance", "courtyards_overlap", "invalid_outline"])
        self.assertTrue(all("Edge.Cuts" in " ".join(v.items) for v in result.failing if v.type == "clearance"))
        text = "\n".join(drc.format_text(result))
        self.assertIn("1 unconnected (expected before routing)", text)
        self.assertIn("Counted, not failing: clearance 1 error, lib_footprint_issues 1 warning", text)
        self.assertIn("Ignored checks: missing_courtyard", text)
        self.assertIn("Exclusions: clearance 1 error, hole_clearance 1 error; 1 without a reason", text)

    def test_routing_fails_on_every_error_and_unconnected_item(self) -> None:
        result = drc.digest(self.report, "", "routing", 1.0)
        self.assertEqual(len(result.failing), 5)
        self.assertFalse(result.passed)
        clean = drc.digest({"violations": [violation("lib_footprint_issues", "warning")]}, "", "routing", 1.0)
        self.assertTrue(clean.passed)

    def test_parity_fails_at_every_stage_and_a_skipped_parity_test_is_reported(self) -> None:
        self.report["schematic_parity"] = [violation("missing_footprint", "error", "Symbol R9")]
        self.report["violations"] = []
        result = drc.digest(self.report, "", "placement", 1.0)
        self.assertEqual([v.type for v in result.failing], ["missing_footprint"])
        skipped = drc.digest({"violations": []}, "Failed to fetch schematic netlist for parity tests.", "routing", 1.0)
        self.assertFalse(skipped.parity_checked)
        self.assertIn("parity not checked", drc.format_text(skipped)[0])
        self.assertIsNone(drc.to_json(skipped)["parity"])

    def test_canary_needs_no_drc_without_a_rule_file_or_with_a_known_one(self) -> None:
        with tempfile.TemporaryDirectory() as folder, mock.patch.dict(
                os.environ, {"LOCALAPPDATA": folder, "XDG_CACHE_HOME": folder}):
            board = Path(folder) / "b.kicad_pcb"
            board.write_text("", encoding="utf-8")
            fake_cli = Path(sys.executable)
            self.assertEqual(drc.CanaryCheck(fake_cli, board).result().status, "none")
            board.with_suffix(".kicad_dru").write_bytes(b"(version 1)\n")
            installed = f"{fake_cli.resolve()}|{fake_cli.stat().st_mtime_ns}|".encode()
            key = hashlib.sha256(installed + b"(version 1)\n").hexdigest()
            state.cache_dir().mkdir(parents=True)
            (state.cache_dir() / "canary.json").write_text(
                json.dumps({key: {"status": "loaded", "checked": "2026-12-03"}}), encoding="utf-8")
            check = drc.CanaryCheck(fake_cli, board)
            self.assertIsNone(check.job)
            self.assertEqual(check.result().text(), "Custom rules: loaded; the canary rule fired for this rule "
                             "file on 2026-12-03")


class CheckTests(unittest.TestCase):
    def setUp(self) -> None:
        pl002_as_warning(self)

    def test_full_check_fails_on_any_part_and_names_it(self) -> None:
        metrics = placement.placement_metrics(Board(()), Config())
        outcome = report.Outcome(registry.LintResult((), frozenset()), metrics, 1.0)
        clean = drc.digest({"violations": []}, "", "routing", 2.0)
        failing = drc.digest({"violations": [violation("clearance")]}, "", "routing", 2.0)
        loaded, broken = drc.RulesStatus(Path("b.kicad_dru"), "loaded"), drc.RulesStatus(Path("b.kicad_dru"), "not loaded")
        self.assertEqual(check.FullResult(outcome, clean, loaded, 2.0).exit_code(), 0)
        result = check.FullResult(outcome, failing, broken, 2.0)
        self.assertEqual(result.problems(), ["DRC 1 failing", "custom rules not loaded"])
        self.assertIn("Full check (routing): failed: DRC 1 failing; custom rules not loaded",
                      check.format_text(result, None, False))

    def test_quick_check_is_the_linter(self) -> None:
        board = Board((part("C1", 0, 0), part("C2", 0.15, 3), part("H1", 9, 9, ("",), footprint="MountingHole")))
        with contextlib.redirect_stdout(io.StringIO()) as out:
            code = check.main(["b.kicad_pcb", "--no-state"], loader=lambda path, refill: board)
        self.assertEqual(code, 1)
        self.assertIn("PL002", out.getvalue())
        with contextlib.redirect_stderr(io.StringIO()):
            self.assertEqual(check.main(["missing.kicad_pcb", "--full"], loader=lambda path, refill: board), 2)



FIXTURE = Path(__file__).resolve().parent / "fixtures/smoke/smoke.kicad_pcb"
HAS_PCBNEW = importlib.util.find_spec("pcbnew") is not None


@unittest.skipUnless(HAS_PCBNEW, "needs the pcbnew module of KiCad's bundled Python")
class BackendSmokeTests(unittest.TestCase):
    """Read the generated fixture board with KiCad; tests/fixtures/make_smoke_board.py says what it holds."""

    board: Board

    @classmethod
    def setUpClass(cls) -> None:
        cls.board = kicad_backend.load_board(FIXTURE)

    def test_backend_reads_parts_copper_and_connectivity(self) -> None:
        board = self.board
        self.assertEqual(sorted(fp.ref for fp in board.footprints), ["C1", "C2", "R1", "R2", "R3", "TP1", "U1"])
        self.assertEqual(len(board.vias), 4)
        self.assertEqual(board.zone_nets, frozenset({"GND"}))
        self.assertEqual(board.unrouted, 1)
        self.assertEqual(len(board.outline), 1)
        self.assertIsNotNone(board.copper_at)
        assert board.copper_at is not None
        self.assertEqual(board.copper_at("B.Cu", 20.0, 25.0), "GND")
        u1 = next(fp for fp in board.footprints if fp.ref == "U1")
        self.assertEqual({p.number: p.pin_type for p in u1.pads},
                         {"1": "power_in", "2": "power_in", "3": "output", "4": "power_in"})
        r3 = next(fp for fp in board.footprints if fp.ref == "R3")
        self.assertIsNotNone(r3.ref_text)
        self.assertFalse(r3.ref_text.visible if r3.ref_text else True)

    def test_linter_finds_the_planted_findings(self) -> None:
        result = registry.lint(self.board, Config())
        counts: dict[str, int] = {}
        for f in result.findings:
            counts[f.rule] = counts.get(f.rule, 0) + 1
        self.assertEqual(counts, {"PL001": 1, "PL002": 1, "RT001": 1, "TP001": 1, "MK001": 1, "MH001": 1,
                                  "RT006": 3, "MF003": 6})
        self.assertIn("C2", next(f for f in result.findings if f.rule == "PL001").subjects)

    def test_backend_keeps_the_box_of_an_outline_with_a_loose_line(self) -> None:
        import pcbnew  # type: ignore[import-not-found]

        board = pcbnew.LoadBoard(str(FIXTURE))
        line = pcbnew.PCB_SHAPE(board, pcbnew.SHAPE_T_SEGMENT)
        line.SetLayer(pcbnew.Edge_Cuts)
        line.SetStart(pcbnew.VECTOR2I(pcbnew.FromMM(5), pcbnew.FromMM(25)))
        line.SetEnd(pcbnew.VECTOR2I(pcbnew.FromMM(15), pcbnew.FromMM(25)))
        board.Add(line)
        with tempfile.TemporaryDirectory() as folder:
            path = Path(folder) / "loose.kicad_pcb"
            pcbnew.SaveBoard(str(path), board)
            loose = kicad_backend.load_board(path, refill=False)
        self.assertTrue(self.board.outline_closed)
        self.assertFalse(loose.outline_closed)
        xs = [x for polygon in loose.outline for x, _ in polygon]
        self.assertAlmostEqual(min(xs), -0.05, places=3)
        self.assertAlmostEqual(max(xs), 40.05, places=3)
        self.assertIn("MF002", {f.rule for f in registry.lint(loose, Config(), "placement").findings})

    def test_rules_check_only_proves_that_the_rule_file_loads(self) -> None:
        try:
            drc.find_kicad_cli()
        except FileNotFoundError:
            self.skipTest("needs kicad-cli")
        with tempfile.TemporaryDirectory() as folder, mock.patch.dict(
                os.environ, {"LOCALAPPDATA": folder, "XDG_CACHE_HOME": folder}):
            copy = Path(folder) / FIXTURE.name
            shutil.copy2(FIXTURE, copy)

            def run() -> tuple[int, str]:
                with contextlib.redirect_stdout(io.StringIO()) as out:
                    code = check.main([str(copy), "--rules"])
                return code, out.getvalue()

            self.assertEqual(run(), (0, "Custom rules: none; DRC checks the board setup and net classes only\n"))
            rules = copy.with_suffix(".kicad_dru")
            rules.write_text('(version 1)\n(rule "spokes" (constraint min_resolved_spokes (min 1)))\n', encoding="utf-8")
            code, out = run()
            self.assertEqual(code, 1)
            self.assertIn("NOT LOADED", out)
            rules.write_text('(version 1)\n(rule "spokes" (constraint min_resolved_spokes 1))\n', encoding="utf-8")
            code, out = run()
            self.assertEqual(code, 0)
            self.assertTrue(out.startswith("Custom rules: loaded"), out)

    def test_full_check_runs_drc_and_proves_the_rule_file_loads(self) -> None:
        try:
            drc.find_kicad_cli()
        except FileNotFoundError:
            self.skipTest("needs kicad-cli")
        with tempfile.TemporaryDirectory() as folder, mock.patch.dict(
                os.environ, {"LOCALAPPDATA": folder, "XDG_CACHE_HOME": folder}):
            copy = Path(folder) / FIXTURE.name
            shutil.copy2(FIXTURE, copy)
            copy.with_suffix(".kicad_dru").write_text(
                "(version 1)\n(rule \"power width\"\n  (condition \"A.NetName == '+3V3'\")\n"
                "  (constraint track_width (min 0.25mm)))\n", encoding="utf-8")
            with contextlib.redirect_stdout(io.StringIO()) as out:
                code = check.main([str(copy), "--full", "--no-state", "--format", "json"])
        data = json.loads(out.getvalue())
        self.assertEqual(code, 1)
        self.assertEqual(data["custom_rules"]["status"], "loaded")
        self.assertEqual(data["drc"]["unconnected"], 1)
        self.assertEqual([v["type"] for v in data["drc"]["failing"]], ["unconnected_items"])
        self.assertEqual(data["problems"], ["linter 10 warnings", "DRC 1 failing"])


if __name__ == "__main__":
    unittest.main()
