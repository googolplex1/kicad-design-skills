"""Behaviour of the layout helper that layout scripts use to place parts and draw tracks."""
from collections.abc import Callable
import contextlib
import importlib.util
import io
from pathlib import Path
import shutil
import subprocess
import sys
import tempfile
import unittest

root = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(root / "kicad-pcb/scripts"))

from pcblayout import Layout, cli
from pcblayout.layout import _with_corners
from pcblint import kicad_backend
from pcblint import rules as registry
from pcblint.model import Board, Config

FIXTURE = root / "tests/fixtures/smoke/smoke.kicad_pcb"
EXAMPLE = root / "kicad-pcb/assets/layout-example"
HAS_PCBNEW = importlib.util.find_spec("pcbnew") is not None


class CornerTests(unittest.TestCase):
    def test_bend_adds_one_45_degree_corner_between_points_out_of_line(self) -> None:
        self.assertEqual(_with_corners([(0, 0), (5, 2)], diagonal_first=False), [(0, 0), (3, 0), (5, 2)])
        self.assertEqual(_with_corners([(0, 0), (5, 2)], diagonal_first=True), [(0, 0), (2, 2), (5, 2)])
        self.assertEqual(_with_corners([(0, 0), (-1, -4)], diagonal_first=False), [(0, 0), (0, -3), (-1, -4)])

    def test_bend_leaves_points_in_line_alone(self) -> None:
        run = [(0.0, 0.0), (4.0, 0.0), (6.0, 2.0), (6.0, 9.0)]
        self.assertEqual(_with_corners(run, diagonal_first=True), run)


@unittest.skipUnless(HAS_PCBNEW, "needs the pcbnew module of KiCad's bundled Python")
class LayoutTests(unittest.TestCase):
    """Change copies of the fixture board; tests/fixtures/make_smoke_board.py says what it holds."""

    def setUp(self) -> None:
        folder = tempfile.TemporaryDirectory()
        self.addCleanup(folder.cleanup)
        self.folder = Path(folder.name)
        self.board = self.folder / FIXTURE.name
        shutil.copy2(FIXTURE, self.board)
        self.layout = Layout(self.board)

    def saved(self, layout: Layout | None = None) -> Board:
        """Save the layout without printing and return the board as the linter reads it."""
        with contextlib.redirect_stdout(io.StringIO()):
            (layout or self.layout).save()
        return kicad_backend.load_board(self.board)

    def gap(self, first: str, second: str, axis: int) -> float:
        """Return the distance between two parts' courtyard boxes along x (0) or y (1)."""
        a, b = self.layout.part(first).box, self.layout.part(second).box
        return max(a[axis] - b[axis + 2], b[axis] - a[axis + 2])

    def test_place_moves_rotates_and_flips_and_pads_follow(self) -> None:
        self.layout.place("C1", 20, 20, rotation=90, side="back")
        part = self.layout.part("C1")
        self.assertEqual((part.x, part.y, part.rotation, part.side), (20.0, 20.0, 90.0, "back"))
        self.assertEqual(self.layout.pad("C1.1").at, (20.0, 20.5))
        self.assertEqual(self.layout.pad("C1.1").layers, ("B.Cu",))
        self.layout.place("C1", 5, 5)
        self.assertEqual((self.layout.part("C1").rotation, self.layout.part("C1").side), (90.0, "back"))

    def test_shift_keeps_the_arrangement(self) -> None:
        self.layout.shift(["R1", "R2"], 2, -1)
        self.assertEqual((self.layout.part("R1").x, self.layout.part("R1").y), (22.0, 9.0))
        self.assertAlmostEqual(self.layout.part("R2").x, 22.1)

    def test_row_shares_one_coordinate_and_an_even_pitch(self) -> None:
        self.layout.row(["R1", "R2", "R3"], 5, 20, pitch=4, rotation=90)
        places = [(self.layout.part(ref).x, self.layout.part(ref).y, self.layout.part(ref).rotation)
                  for ref in ("R1", "R2", "R3")]
        self.assertEqual(places, [(5.0, 20.0, 90.0), (9.0, 20.0, 90.0), (13.0, 20.0, 90.0)])

    def test_row_without_pitch_leaves_the_gap_between_equal_parts(self) -> None:
        self.layout.row(["R1", "R2"], 5, 20, direction="down", gap=0.3)
        self.assertEqual(self.layout.part("R1").x, self.layout.part("R2").x)
        self.assertAlmostEqual(self.gap("R1", "R2", 1), 0.3, places=3)

    def test_beside_a_pad_goes_to_the_nearest_edge_and_faces_the_pad(self) -> None:
        self.layout.beside("C2", "U1.4")
        own, target = self.layout.pad("C2.1"), self.layout.pad("U1.4")
        self.assertEqual((own.net, own.y), (target.net, target.y))
        self.assertLess(own.x, self.layout.pad("C2.2").x)
        self.assertGreater(own.x, target.x)
        self.assertAlmostEqual(self.gap("C2", "U1", 0), 0.2, places=3)
        self.assertNotIn("PL001", {f.rule for f in registry.lint(self.saved(), Config(), "placement").findings})

    def test_beside_a_pad_takes_a_direction_and_a_rotation(self) -> None:
        self.layout.beside("C2", "U1.4", "down", gap=0.5, rotation=0)
        own, target = self.layout.pad("C2.1"), self.layout.pad("U1.4")
        self.assertAlmostEqual(own.x, target.x)
        self.assertEqual(self.layout.part("C2").rotation, 0.0)
        self.assertAlmostEqual(self.gap("C2", "U1", 1), 0.5, places=3)

    def test_beside_a_part_centres_on_it_and_keeps_the_rotation(self) -> None:
        self.layout.place("R2", 0, 0, rotation=90)
        self.layout.beside("R2", "R1", "down", gap=0.5)
        first, second = self.layout.part("R1").box, self.layout.part("R2").box
        self.assertAlmostEqual((first[0] + first[2]) / 2, (second[0] + second[2]) / 2)
        self.assertEqual(self.layout.part("R2").rotation, 90.0)
        self.assertAlmostEqual(self.gap("R1", "R2", 1), 0.5, places=3)

    def test_beside_follows_the_target_to_the_back(self) -> None:
        self.layout.place("U1", 10, 10, side="back")
        self.layout.beside("C2", "U1.4")
        self.assertEqual(self.layout.part("C2").side, "back")
        self.assertEqual(self.layout.pad("C2.1").y, self.layout.pad("U1.4").y)

    def test_beside_refuses_a_part_that_does_not_belong_to_the_pad(self) -> None:
        with self.assertRaisesRegex(ValueError, r"R1 has no pad on the net of U1\.1 \(\+3V3\)"):
            self.layout.beside("R1", "U1.1")
        with self.assertRaisesRegex(ValueError, "give a direction"):
            self.layout.beside("C2", "U1")
        with self.assertRaisesRegex(ValueError, "unknown direction 'north'"):
            self.layout.beside("C2", "U1", "north")

    def test_track_takes_its_net_and_ends_from_pads(self) -> None:
        self.layout.clear_tracks()
        self.layout.track("R1.2", "R2.1", width=0.25)
        self.layout.track("R2.2", (25.0, 14.0), "TP1.1", bend="straight")
        board = self.saved()
        mid = [t for t in board.tracks if t.net == "MID"]
        self.assertEqual([(t.x1, t.y1, t.x2, t.y2, t.width, t.layer) for t in mid],
                         [(20.75, 10.0, 19.35, 14.0, 0.25, "F.Cu")])
        test = [t for t in board.tracks if t.net == "TEST"]
        self.assertEqual(sorted((t.x1, t.y1, t.x2, t.y2) for t in test),
                         [(20.85, 14.0, 25.0, 14.0), (25.0, 14.0, 26.0, 14.0), (26.0, 14.0, 30.0, 10.0)])
        self.assertEqual({t.width for t in test}, {0.2})

    def test_track_refuses_mixed_nets_missing_copper_and_missing_nets(self) -> None:
        cases = [
            (("R1.2", "U1.1"), {}, r"U1\.1 is on net '\+3V3', but the run is on 'MID'"),
            (("R1.2", (1.0, 1.0)), {"layer": "B.Cu"}, r"R1\.2 has no copper on B\.Cu"),
            (((1.0, 1.0), (2.0, 2.0)), {}, "needs net="),
            (("R1.2",), {}, "at least two points"),
            (("R1.2", (1.0, 1.0)), {"layer": "In1.Cu"}, r"no copper layer 'In1\.Cu'.*F\.Cu, B\.Cu"),
            (("R1.2", (1.0, 1.0)), {"net": "SIG"}, "is on net 'MID'"),
            (("R1.9", (1.0, 1.0)), {}, "R1 has no pad '9'; its pads are 1, 2"),
            (("R9.1", (1.0, 1.0)), {}, "no part 'R9'"),
            (((1.0, 1.0), (2.0, 2.0)), {"net": "NOPE"}, "no net 'NOPE'"),
            (("R1.2", "R2.1"), {"bend": "round"}, "unknown bend"),
        ]
        before = len(self.saved().tracks)
        for points, options, message in cases:
            with self.subTest(points=points, options=options), self.assertRaisesRegex(ValueError, message):
                self.layout.track(*points, **options)  # type: ignore[arg-type]
        self.assertEqual(len(self.saved().tracks), before)

    def test_via_goes_next_to_a_pad_with_the_net_class_size(self) -> None:
        spot = self.layout.near("U1.2", "down", 0.9)
        self.assertEqual(spot, (9.5, 10.9))
        self.assertEqual(self.layout.near((1.0, 2.0), "left", 0.5), (0.5, 2.0))
        self.layout.clear_tracks()
        self.layout.via(spot, net="GND")
        self.layout.via("R3.2", size=0.8, drill=0.4)
        vias = sorted((v.net, v.x, v.y, v.diameter) for v in self.saved().vias)
        self.assertEqual(vias, [("GND", 9.5, 10.9, 0.6), ("GND", 31.0, 18.0, 0.8)])
        with self.assertRaisesRegex(ValueError, "needs net="):
            self.layout.via(spot)
        with self.assertRaisesRegex(ValueError, "R3.2 is on net 'GND', not 'SIG'"):
            self.layout.via("R3.2", net="SIG")

    def test_clear_tracks_takes_all_or_only_some_nets(self) -> None:
        grounds = sum(1 for t in self.saved().tracks if t.net == "GND") + sum(
            1 for v in self.saved().vias if v.net == "GND")
        self.assertEqual(self.layout.clear_tracks(["GND"]), grounds)
        board = self.saved()
        self.assertNotIn("GND", {t.net for t in board.tracks} | {v.net for v in board.vias})
        self.assertIn("SIG", {t.net for t in board.tracks})
        self.layout.clear_tracks()
        self.assertEqual((self.saved().tracks, self.saved().vias), ((), ()))

    def test_problems_name_overlapping_parts_and_pads_off_the_board(self) -> None:
        self.assertEqual(self.layout.problems(), [])
        self.layout.place("C1", 10, 10)
        self.layout.place("R3", 45, 10)
        self.layout.place("TP1", -3, 10)
        outside = "parts with pads outside the board outline (2): TP1, R3"
        overlap = "C1 and U1 overlap by 2.19 mm along x and 1.19 mm along y"
        self.assertEqual(self.layout.problems(), [overlap, outside])
        self.layout.place("C1", 12.5, 10.8)
        self.assertEqual(self.layout.problems(), ["C1 and U1 overlap by 0.69 mm along x and 0.69 mm along y", outside])
        self.layout.shift(["C1"], 0.7, 0)
        self.assertEqual(self.layout.problems(), [outside])
        self.layout.place("C1", 10, 10, side="back")
        self.assertEqual(self.layout.problems(), [outside])

    def test_at_edge_turns_the_named_side_outwards_and_meets_the_edge(self) -> None:
        def state() -> tuple[float, tuple[float, ...], bool, bool]:
            """Return C1's rotation and box, and whether its pad 1 lies above and left of its pad 2."""
            part, first, second = self.layout.part("C1"), self.layout.pad("C1.1"), self.layout.pad("C1.2")
            return part.rotation, tuple(round(v, 3) for v in part.box), first.y < second.y, first.x < second.x

        # At rotation 0, pad 1 is on C1's own left side, on the front and on the back.
        self.layout.at_edge("C1", "up", along=20, facing="left")
        rotation, box, above, _ = state()
        self.assertEqual((rotation, box[1], (box[0] + box[2]) / 2, above), (270.0, 0.0, 20.0, True))
        self.layout.at_edge("C1", "right", along=10, facing="left", overhang=1.0)
        rotation, box, _, left = state()
        self.assertEqual((rotation, box[2], (box[1] + box[3]) / 2, left), (180.0, 41.0, 10.0, False))
        self.layout.at_edge("C1", "down", along=5, overhang=-2)
        rotation, box, _, _ = state()
        self.assertEqual((rotation, box[3], round((box[0] + box[2]) / 2, 3)), (180.0, 28.0, 5.0))
        self.layout.place("C1", 0, 0, side="back")
        self.layout.at_edge("C1", "left", along=7, facing="left")
        rotation, box, _, left = state()
        self.assertEqual((rotation, box[0], (box[1] + box[3]) / 2, left), (0.0, 0.0, 7.0, True))
        self.layout.at_edge("C1", "up", along=20, facing="left")
        self.assertEqual((state()[0], state()[2]), (270.0, True))
        with self.assertRaisesRegex(ValueError, "unknown direction 'top'"):
            self.layout.at_edge("C1", "top", along=1)
        with self.assertRaisesRegex(ValueError, "unknown direction 'front'"):
            self.layout.at_edge("C1", "up", along=1, facing="front")

    def test_own_frame_shows_a_part_as_it_lies_at_rotation_0(self) -> None:
        self.layout.place("C1", 20, 20, rotation=90)
        box, offsets = self.layout.own_frame("C1")
        self.assertEqual([round(v, 3) for v in box], [-1.095, -0.595, 1.095, 0.595])
        self.assertEqual(offsets, [(-0.5, 0.0), (0.5, 0.0)])
        self.assertEqual((self.layout.part("C1").rotation, self.layout.pad("C1.1").at), (90.0, (20.0, 20.5)))

    def test_board_without_edge_cuts_has_no_outline_to_be_outside_of(self) -> None:
        import pcbnew  # type: ignore[import-not-found]

        board = pcbnew.LoadBoard(str(self.board))
        for item in [d for d in board.GetDrawings() if d.GetLayer() == pcbnew.Edge_Cuts]:
            board.Delete(item)
        pcbnew.SaveBoard(str(self.board), board, True)
        layout = Layout(self.board)
        self.assertIsNone(layout.board_box())
        layout.place("R3", 500, 500)
        self.assertEqual(layout.problems(), [])
        with self.assertRaisesRegex(ValueError, "the board has no outline yet"):
            layout.at_edge("R3", "left", along=5)
        self.assertEqual(self.layout.board_box(), (0.0, 0.0, 40.0, 30.0))
        self.assertEqual(self.layout.copper_layers, ["F.Cu", "B.Cu"])

    def test_save_prints_a_summary_and_writes_only_the_board(self) -> None:
        original = self.board.read_bytes()
        copy = self.folder / "copy.kicad_pcb"
        self.layout.place("C1", 10, 10)
        with contextlib.redirect_stdout(io.StringIO()) as out:
            found = self.layout.save(copy)
        self.assertEqual(found, ["C1 and U1 overlap by 2.19 mm along x and 1.19 mm along y"])
        self.assertEqual(out.getvalue().splitlines(), [
            "Saved copy.kicad_pcb: parts 7, tracks 24, vias 4, unrouted connections 3, problems 1",
            "  problem: C1 and U1 overlap by 2.19 mm along x and 1.19 mm along y"])
        self.assertEqual(self.board.read_bytes(), original)
        self.assertEqual(sorted(p.name for p in self.folder.iterdir()), ["copy.kicad_pcb", FIXTURE.name])
        self.assertEqual(Layout(copy).part("C1").x, 10.0)

    def test_save_prints_the_first_problems_and_counts_the_rest(self) -> None:
        for part in self.layout.parts():
            self.layout.place(part.key, 20, 15)
        with contextlib.redirect_stdout(io.StringIO()) as out:
            found = self.layout.save()
        lines = out.getvalue().splitlines()
        self.assertEqual(len(found), 21)
        self.assertEqual((len(lines), lines[0][-11:], lines[-1]), (22, "problems 21", "  and 1 more"))

    def test_locked_part_moves_only_on_request(self) -> None:
        import pcbnew

        board = pcbnew.LoadBoard(str(self.board))
        board.FindFootprintByReference("U1").SetLocked(True)
        pcbnew.SaveBoard(str(self.board), board, True)
        layout = Layout(self.board)
        moves: list[Callable[[], None]] = [
            lambda: layout.place("U1", 1, 1), lambda: layout.shift(["U1"], 1, 1),
            lambda: layout.row(["C1", "U1"], 1, 1), lambda: layout.beside("U1", "C1.1"),
            lambda: layout.at_edge("U1", "left", along=5)]
        for move in moves:
            with self.assertRaisesRegex(ValueError, "U1 is locked"):
                move()
        self.assertTrue(layout.part("U1").locked)
        self.assertEqual(layout.part("U1").x, 10.0)
        Layout(self.board, move_locked=True).place("U1", 1, 1)

    def test_parts_that_share_a_reference_go_by_their_id(self) -> None:
        import pcbnew

        board = pcbnew.LoadBoard(str(self.board))
        board.FindFootprintByReference("R2").SetReference("R1")
        pcbnew.SaveBoard(str(self.board), board, True)
        layout = Layout(self.board)
        with self.assertRaisesRegex(ValueError, "2 parts share the reference 'R1'; name one by its id instead"):
            layout.place("R1", 1, 1)
        keys = [part.key for part in layout.parts() if part.ref == "R1"]
        self.assertEqual(len(set(keys)), 2)
        self.assertNotIn("R1", keys)
        layout.place(keys[0], 1, 2)
        self.assertEqual((layout.part(keys[0]).x, layout.part(keys[0]).y), (1.0, 2.0))

    def test_outline_zones_and_texts_are_replaced_by_the_script(self) -> None:
        self.assertEqual(self.layout.clear_zones(), 1)
        self.layout.outline([(0, 0), (35, 0), (35, 25), (0, 25)], [(25, 20), (30, 20), (30, 22), (25, 22)])
        self.layout.zone("GND", "B.Cu", [(0.5, 0.5), (34.5, 0.5), (34.5, 24.5), (0.5, 24.5)])
        self.layout.zone("+3V3", "F.Cu", [(5, 5), (15, 5), (15, 8), (5, 8)], priority=1, clearance=0.3)
        self.layout.text("IN", 5, 22)
        self.layout.text("BACK", 15, 22, layer="B.SilkS", size=0.8, rotation=90)
        board = self.saved()
        xs = [x for x, _ in board.outline[0]]
        self.assertEqual((min(xs), max(xs)), (0.0, 35.0))
        self.assertTrue(board.outline_closed)
        self.assertEqual(board.zone_nets, frozenset({"GND", "+3V3"}))
        assert board.copper_at is not None
        self.assertEqual(board.copper_at("B.Cu", 20.0, 15.0), "GND")
        self.assertIsNone(board.copper_at("B.Cu", 27.0, 21.0))
        self.assertEqual({layer: len(rects) for layer, rects in board.silk.items()},
                         {"F.Silkscreen": 1, "B.Silkscreen": 1})
        self.assertEqual(board.unrouted, 1)
        self.assertEqual(self.layout.clear_texts(), 2)
        self.assertEqual(self.layout.clear_zones(), 2)
        refused: list[tuple[Callable[[], None], str]] = [
            (lambda: self.layout.outline([(0, 0), (1, 1)]), "an outline needs at least three"),
            (lambda: self.layout.zone("GND", "F.SilkS", [(0, 0), (1, 0), (1, 1)]), "no copper layer"),
            (lambda: self.layout.text("X", 1, 1, layer="Nope"), "no layer 'Nope'")]
        for call, message in refused:
            with self.assertRaisesRegex(ValueError, message):
                call()

    def test_command_prints_parts_nets_and_pads(self) -> None:
        with contextlib.redirect_stdout(io.StringIO()) as out:
            self.assertEqual(cli.main([str(self.board)]), 0)
        lines = out.getvalue().splitlines()
        self.assertEqual(lines[0], "Board: outline 40.00 x 30.00 mm from (0.00, 0.00); copper layers F.Cu, B.Cu")
        self.assertEqual([line.split()[0] for line in lines[4:11]], ["C1", "C2", "R1", "R2", "R3", "TP1", "U1"])
        self.assertIn("U1    IC_4                  IC_4                  front  10.00  10.00  0         4.19   1.79    4",
                      lines)
        self.assertIn("+3V3  C1.1 C2.1 U1.1 U1.4", lines)
        with contextlib.redirect_stdout(io.StringIO()) as out:
            self.assertEqual(cli.main([str(self.board), "U1"]), 0)
        lines = out.getvalue().splitlines()
        self.assertEqual(lines[3:5], [
            "U1 IC_4: origin at (10.00, 10.00), rotation 0, front",
            "At rotation 0 its courtyard spans own x -2.10 to 2.10 and own y -0.89 to 0.89"])
        self.assertIn("U1.4  +3V3  11.500  10.000  1.500   0.000  0.60   1.20    F.Cu", lines)
        for arguments in ([str(self.board), "U9"], [str(self.folder / "missing.kicad_pcb")]):
            with contextlib.redirect_stderr(io.StringIO()) as err:
                self.assertEqual(cli.main(arguments), 2)
            self.assertIn("pcb_layout.py: ", err.getvalue())

    def test_example_scripts_place_and_route_the_fixture_board(self) -> None:
        for script, summary in (("place.py", "unrouted connections 10, problems 0"),
                                ("route.py", "unrouted connections 0, problems 0")):
            done = subprocess.run([sys.executable, str(EXAMPLE / script), str(self.board)],
                                  capture_output=True, text=True, check=True)
            self.assertIn(summary, done.stdout)
        counts: dict[str, int] = {}
        for finding in registry.lint(kicad_backend.load_board(self.board), Config()).findings:
            counts[finding.rule] = counts.get(finding.rule, 0) + 1
        self.assertEqual(counts, {"TP001": 1, "MK001": 1, "MH001": 1})


if __name__ == "__main__":
    unittest.main()
