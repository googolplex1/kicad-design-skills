"""Behaviour of the layout helper that layout scripts use to place parts and draw tracks."""
from collections.abc import Callable
import contextlib
import importlib.util
import io
from itertools import pairwise
import json
import math
import os
from pathlib import Path
import shutil
import subprocess
import sys
import tempfile
import unittest
from unittest import mock

root = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(root / "kicad-pcb/scripts"))

from pcblayout import Block, Layout, candidates, circle, cli, compare, drawing, geometry, new_board, plot, view
from pcblayout.geometry import with_corners as _with_corners
from pcblint import cli as lint_cli
from pcblint import drc, kicad_backend, placement, state
from pcblint import rules as registry
from pcblint.model import Board, Config

FIXTURE = root / "tests/fixtures/smoke/smoke.kicad_pcb"
EXAMPLE = root / "kicad-pcb/assets/layout-example"
HAS_PCBNEW = importlib.util.find_spec("pcbnew") is not None
HAS_PILLOW = importlib.util.find_spec("PIL") is not None


class CornerTests(unittest.TestCase):
    def test_bend_adds_one_45_degree_corner_between_points_out_of_line(self) -> None:
        self.assertEqual(_with_corners([(0, 0), (5, 2)], diagonal_first=False), [(0, 0), (3, 0), (5, 2)])
        self.assertEqual(_with_corners([(0, 0), (5, 2)], diagonal_first=True), [(0, 0), (2, 2), (5, 2)])
        self.assertEqual(_with_corners([(0, 0), (-1, -4)], diagonal_first=False), [(0, 0), (0, -3), (-1, -4)])

    def test_bend_leaves_points_in_line_alone(self) -> None:
        run = [(0.0, 0.0), (4.0, 0.0), (6.0, 2.0), (6.0, 9.0)]
        self.assertEqual(_with_corners(run, diagonal_first=True), run)

    def test_auto_bend_puts_the_45_degree_piece_between_straight_halves_or_a_stub_at_the_pad(self) -> None:
        self.assertEqual(geometry.octilinear([(0, 0), (6, 2)], []), [(0, 0), (2.0, 0.0), (4.0, 2.0), (6, 2)])
        # 0.1 mm of straight remainder is a stub: it goes at the pad end, here the start
        self.assertEqual(geometry.octilinear([(0, 0), (2.1, 2)], [(0, 0)]), [(0, 0), (0.1, 0.0), (2.1, 2)])
        self.assertEqual(geometry.octilinear([(0, 0), (3, 0), (3, 3)], []), [(0, 0), (3, 0), (3, 3)])

    def test_right_angles_are_cut_except_where_other_copper_joins(self) -> None:
        corner = [(0.0, 0.0), (5.0, 0.0), (5.0, 5.0)]
        self.assertEqual(geometry.chamfered(corner, 0.2, []), [(0.0, 0.0), (4.6, 0.0), (5.0, 0.4), (5.0, 5.0)])
        self.assertEqual(geometry.chamfered(corner, 0.2, [(5.0, 0.0)]), corner)
        z = [(0.0, 0.0), (5.0, 0.0), (5.0, 0.5), (10.0, 0.5)]  # a short middle piece: one 45-degree piece
        self.assertEqual(geometry.chamfered(z, 0.2, []), [(0.0, 0.0), (4.75, 0.0), (5.25, 0.5), (10.0, 0.5)])
        u = [(0.0, 0.0), (5.0, 0.0), (5.0, 0.8), (0.0, 0.8)]  # a U keeps a straight piece between its cuts
        cut = geometry.chamfered(u, 0.2, [])
        self.assertAlmostEqual(math.dist(cut[2], cut[3]), geometry.LEG_MM)
        diagonal = [(0.0, 0.0), (3.0, 0.0), (5.0, 2.0), (5.0, 6.0)]
        self.assertEqual(geometry.chamfered(diagonal, 0.2, []), diagonal)  # no right angle: as it was


class NewBoardTests(unittest.TestCase):
    """new_board in an empty temporary folder."""

    def setUp(self) -> None:
        folder = tempfile.TemporaryDirectory()
        self.addCleanup(folder.cleanup)
        self.folder = Path(folder.name)

    def test_refuses_what_it_cannot_create_before_loading_kicad(self) -> None:
        (self.folder / "taken.kicad_pcb").write_text("", encoding="utf-8")
        (self.folder / "motor.kicad_pro").write_text("{}", encoding="utf-8")
        refused: list[tuple[Callable[[], object], type[Exception], str]] = [
            (lambda: new_board(self.folder / "taken.kicad_pcb"), FileExistsError, "never overwrites"),
            (lambda: new_board(self.folder / "x.kicad_pcb", copper_layers=3), ValueError, "an even number"),
            (lambda: new_board(self.folder / "x.kicad_pcb", thickness=0), ValueError, "board thickness"),
            (lambda: new_board(self.folder / "x.kicad_sch"), ValueError, "ends in .kicad_pcb"),
            (lambda: new_board(self.folder / "x.kicad_pcb"), ValueError, "name the board motor.kicad_pcb"),
        ]
        for call, error, message in refused:
            with self.subTest(message=message), self.assertRaisesRegex(error, message):
                call()
        self.assertFalse((self.folder / "x.kicad_pcb").exists())

    @unittest.skipUnless(HAS_PCBNEW, "needs the pcbnew module of KiCad's bundled Python")
    def test_creates_a_board_with_layers_and_thickness_and_keeps_the_project(self) -> None:
        import pcbnew  # type: ignore[import-not-found]

        project = self.folder / "motor.kicad_pro"
        project.write_text('{"meta": {"filename": "motor.kicad_pro", "version": 3}, "builder": "kept"}',
                           encoding="utf-8")
        board = new_board(self.folder / "motor.kicad_pcb", copper_layers=4, thickness=1.2)
        self.assertEqual(Layout(board).copper_layers, ["F.Cu", "In1.Cu", "In2.Cu", "B.Cu"])
        self.assertAlmostEqual(pcbnew.ToMM(pcbnew.LoadBoard(str(board)).GetDesignSettings().GetBoardThickness()), 1.2)
        self.assertIn('"builder"', project.read_text(encoding="utf-8"))
        alone = self.folder / "alone"
        alone.mkdir()
        new_board(alone / "alone.kicad_pcb")
        self.assertTrue((alone / "alone.kicad_pro").is_file())
        self.assertEqual(Layout(alone / "alone.kicad_pcb").copper_layers, ["F.Cu", "B.Cu"])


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

    def test_box_model_gives_parts_without_a_model_a_body_the_linter_finds(self) -> None:
        name = str(self.layout._find("R1").GetFPID().GetLibItemName())
        changed = self.layout.box_model(name, (1.6, 0.8), 0.45)
        self.assertIn("R1", changed)
        body = (self.folder / "smoke.3dshapes" / f"{name}.wrl").read_text(encoding="utf-8")
        self.assertTrue(body.startswith("#VRML V2.0 utf8") and "IndexedFaceSet" in body)
        self.assertIn("0.3150 0.1575 0.1772", body)  # 0.8 mm, 0.4 mm and 0.45 mm in 0.1 inch units
        mf003 = {f.subjects[0] for f in registry.lint(self.saved(), Config(), "routing").findings if f.rule == "MF003"}
        self.assertFalse(set(changed) & mf003)
        self.assertEqual(Layout(self.board).box_model(name, (1.6, 0.8), 0.45), [])  # now found: left alone
        with self.assertRaisesRegex(ValueError, "no part on the board has the footprint"):
            self.layout.box_model("Nothing_0000", (1, 1), 1)

    def test_bare_track_opens_the_mask_and_keeps_it_through_corner_cuts(self) -> None:
        import pcbnew

        pad = self.layout.pads("R3")[0]
        self.layout.track(pad.name, (pad.x, pad.y - 3), (pad.x + 3, pad.y - 3), bare=True)
        self.saved()
        tracks = [t for t in pcbnew.LoadBoard(str(self.board)).GetTracks()
                  if t.GetClass() == "PCB_TRACK" and t.GetNetname() == pad.net and t.HasSolderMask()]
        self.assertGreaterEqual(len(tracks), 3)  # two legs and the 45-degree cut, all bare
        self.assertTrue(all(t.IsOnLayer(pcbnew.F_Mask) for t in tracks))

    def test_beside_names_a_target_this_script_never_placed(self) -> None:
        self.layout.beside("C2", "U1.4")
        stale = "C2 was placed beside U1.4, but this script had not placed U1; its saved position was used"
        self.assertIn(stale, self.layout.problems())
        fresh = Layout(self.board)
        fresh.place("U1", 20, 15)
        fresh.beside("C2", "U1.4")
        fresh.beside("C1", "C2", "down")  # C2 was placed by the call before
        self.assertFalse([p for p in fresh.problems() if "this script had not placed" in p])

    def test_beside_away_from_stacks_a_part_behind_another(self) -> None:
        self.layout.place("U1", 20, 15)
        self.layout.beside("C1", "U1.4")
        self.layout.beside("C2", "C1", away_from="U1")
        u1, c1, c2 = (self.layout.part(key).x for key in ("U1", "C1", "C2"))
        self.assertLess(u1, c1)
        self.assertLess(c1, c2)  # further out on the same side, not along the pin row
        self.assertAlmostEqual(self.layout.part("C2").y, self.layout.part("C1").y, places=3)
        with self.assertRaisesRegex(ValueError, "either a direction or away_from"):
            self.layout.beside("C2", "C1", "down", away_from="U1")

    def test_tracks_and_vias_take_a_net_class_assigned_by_pattern(self) -> None:
        folder = self.folder / "classes"
        folder.mkdir()
        board = folder / FIXTURE.name
        shutil.copy2(FIXTURE, board)
        default = {"name": "Default", "clearance": 0.2, "track_width": 0.2, "via_diameter": 0.6, "via_drill": 0.3,
                   "priority": 2147483647}
        power = dict(default, name="Power", track_width=0.45, via_diameter=0.8, via_drill=0.4, priority=0)
        project = {"meta": {"filename": "smoke.kicad_pro", "version": 3},
                   "net_settings": {"classes": [default, power], "meta": {"version": 5},
                                    "netclass_patterns": [{"netclass": "Power", "pattern": "+3V3"}]}}
        board.with_suffix(".kicad_pro").write_text(json.dumps(project), encoding="utf-8")
        import pcbnew

        layout = Layout(board)  # the project is read on this, the first load of the folder
        pad = next(p for p in layout.pads("C1") if p.net == "+3V3")
        before = {str(item.m_Uuid.AsString()) for item in layout._board.GetTracks()}
        layout.track(pad.name, (pad.x, pad.y - 2.0))
        layout.via((pad.x, pad.y - 2.0), net="+3V3")
        added = [item for item in layout._board.GetTracks() if str(item.m_Uuid.AsString()) not in before]
        widths = {item.GetClass(): round(pcbnew.ToMM(item.GetWidth(pcbnew.F_Cu) if item.GetClass() == "PCB_VIA"
                                                     else item.GetWidth()), 3) for item in added}
        self.assertEqual(widths, {"PCB_TRACK": 0.45, "PCB_VIA": 0.8})  # Default would give 0.2 and 0.6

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
        mid = [t for t in board.tracks if t.net == "MID"]  # 1.4 mm across, 4 mm down: straight, 45 degrees, straight
        self.assertEqual(sorted((t.x1, t.y1, t.x2, t.y2, t.width, t.layer) for t in mid),
                         [(19.35, 12.7, 19.35, 14.0, 0.25, "F.Cu"), (20.75, 10.0, 20.75, 11.3, 0.25, "F.Cu"),
                          (20.75, 11.3, 19.35, 12.7, 0.25, "F.Cu")])
        test = [t for t in board.tracks if t.net == "TEST"]
        self.assertEqual(sorted((t.x1, t.y1, t.x2, t.y2) for t in test),
                         [(20.85, 14.0, 25.0, 14.0), (25.0, 14.0, 26.0, 14.0), (26.0, 14.0, 30.0, 10.0)])
        self.assertEqual({t.width for t in test}, {0.2})

    def test_save_cuts_right_angles_unless_another_track_joins_the_corner(self) -> None:
        def pieces(net: str) -> list[tuple[float, float, float, float]]:
            return sorted((t.x1, t.y1, t.x2, t.y2) for t in self.saved().tracks if t.net == net)

        self.layout.clear_tracks()
        self.layout.track("R1.2", (20.75, 12.0), (19.35, 12.0), "R2.1", width=0.2)  # down, left, down
        self.assertEqual(pieces("MID"), [(19.35, 12.4, 19.35, 14.0), (19.75, 12.0, 19.35, 12.4),  # cuts of 2 widths
                                         (20.35, 12.0, 19.75, 12.0), (20.75, 10.0, 20.75, 11.6),
                                         (20.75, 11.6, 20.35, 12.0)])
        self.layout.clear_tracks()
        self.layout.track("R1.2", (20.75, 12.0), (19.35, 12.0), "R2.1", width=0.2)
        self.layout.track((20.75, 12.0), (22.0, 12.0), net="MID", width=0.2)  # a branch ends at the first corner
        self.layout.track("R2.2", (20.85, 16.0), (25.0, 16.0), width=0.2, corners="keep")
        with contextlib.redirect_stdout(io.StringIO()) as out:
            self.layout.save()
        self.assertIn((20.75, 10.0, 20.75, 12.0), pieces("MID"))  # the joined corner stays
        self.assertIn((20.85, 14.0, 20.85, 16.0), pieces("TEST"))
        self.assertEqual(out.getvalue().count("kept right-angle corners"), 0)
        self.layout.track("R1.2", (23.0, 10.0), (23.0, 12.0), width=0.2)
        self.layout.track((22.8, 9.0), (22.8, 10.0), net="MID", width=0.2)  # ends on it 0.2 mm before its corner
        with contextlib.redirect_stdout(io.StringIO()) as out:
            self.layout.save()
        self.assertIn("1 run kept right-angle corners", out.getvalue())
        self.assertIn((20.75, 10.0, 23.0, 10.0), pieces("MID"))
        self.layout.track("R1.2", (25.0, 4.0), width=0.2, bend="direct")
        self.assertIn((20.75, 10.0, 25.0, 4.0), pieces("MID"))

    def test_designators_go_beside_their_parts_or_are_hidden(self) -> None:
        import pcbnew

        self.layout.place("C2", 35.0, 25.0, side="back")
        placed = self.layout.place_designators()
        self.assertEqual((placed.shown, placed.hidden), (["C1", "C2", "R1", "R2", "R3", "TP1", "U1"], []))
        found = registry.lint(self.saved(), Config(), "placement").findings
        self.assertEqual([f for f in found if f.rule in ("MK001", "MK002")], [])
        label = pcbnew.LoadBoard(str(self.board)).FindFootprintByReference("C2").Reference()
        self.assertEqual((label.GetLayer(), label.IsMirrored(), label.IsVisible()), (pcbnew.B_SilkS, True, True))
        nowhere = self.layout.place_designators(["R1"], reach=-1.0)  # no spot is near enough: hidden
        self.assertEqual((nowhere.shown, nowhere.hidden), ([], ["R1"]))
        self.assertIn("hidden: 1 (R1)", nowhere.text())
        self.assertTrue(self.layout._find("U1").Reference().IsVisible())  # the others stay as they were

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

    def test_every_pad_name_the_helper_prints_names_one_pad(self) -> None:
        import pcbnew  # type: ignore[import-not-found]

        board = pcbnew.LoadBoard(str(self.board))
        for pad in board.FindFootprintByReference("R3").Pads():
            pad.SetNumber("2")
        board.FindFootprintByReference("TP1").SetReference("R1")
        pcbnew.SaveBoard(str(self.board), board, True)
        layout = Layout(self.board)
        with self.assertRaisesRegex(ValueError, r"R3 has 2 pads numbered '2'; name one of them: "
                                                r"R3\.2#1 at \(.*\), R3\.2#2 at \(31\.000, 18\.000\)"):
            layout.pad("R3.2")
        names = [name for members in layout.nets().values() for name in members]
        names += [pad.name for part in layout.parts() for pad in layout.pads(part.key)]
        names += [name for c in layout.unrouted() for name in (c.first, c.second)]
        self.assertIn("R3.2#1", names)
        self.assertFalse([name for name in names if name.startswith("R1.")], "a shared reference names no pad")
        for name in names:
            with self.subTest(name=name):
                self.assertEqual(layout.pad(name).name, name)
        self.assertEqual((layout.pad("R3.2#2").net, layout.pad("R3.2#2").at), ("GND", (31.0, 18.0)))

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

    def test_courtyards_that_touch_count_as_overlapping_as_drc_counts_them(self) -> None:
        # KiCad builds a courtyard polygon 5 um inside its drawn line: U1's ends at x 12.045 and
        # y 10.845, and C1's reaches 1.045 and 0.545 from its origin.
        touch = ("C1", "U1", 0.0, 0.0)
        self.layout.place("C1", 13.09, 10.0)  # along U1's right side
        self.assertEqual(self.layout.overlaps(), [touch])
        self.assertEqual(self.layout.problems(), ["C1 and U1 courtyards touch, which DRC reports as an overlap"])
        self.layout.place("C1", 13.09, 11.39)  # corner to corner
        self.assertEqual(self.layout.overlaps(), [touch])
        self.layout.place("C1", 13.091, 10.0)  # 1 um apart
        self.assertEqual(self.layout.overlaps(), [])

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
        self.layout.at_edge("C1", "top", along=12)  # an alias of up, as is bottom of down
        self.assertEqual((state()[1][1], round((state()[1][0] + state()[1][2]) / 2, 3)), (0.0, 12.0))
        self.layout.at_edge("C1", "bottom", along=12)
        self.assertEqual(state()[1][3], 30.0)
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
        self.assertIsNone(layout.board_area())
        self.assertEqual(cli.areas(layout, layout.parts()),
                         "Area in square mm: no outline yet; courtyards on the front 27.69, on the back 0.00")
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
        lines = out.getvalue().splitlines()
        self.assertEqual(lines[:2], [
            "Saved copy.kicad_pcb: parts 7, tracks 24, vias 4, unrouted connections 3, problems 1",
            "  problem: C1 and U1 overlap by 2.19 mm along x and 1.19 mm along y"])
        self.assertEqual([line.split(":")[0] for line in lines[2:]], ["  unrouted"] * 3)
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
        self.assertEqual((lines[0][-11:], lines[21]), ("problems 21", "  and 1 more"))
        self.assertTrue(all(line.startswith("  unrouted: ") for line in lines[22:]))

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

    def test_move_locked_can_name_the_parts_that_may_move(self) -> None:
        import pcbnew

        board = pcbnew.LoadBoard(str(self.board))
        for ref in ("U1", "C1"):
            board.FindFootprintByReference(ref).SetLocked(True)
        pcbnew.SaveBoard(str(self.board), board, True)
        for allowed in (["U1"], "U1"):
            layout = Layout(self.board, move_locked=allowed)
            layout.place("U1", 1, 1)
            with self.assertRaisesRegex(ValueError, r"C1 is locked.*move_locked=\['C1'\]"):
                layout.place("C1", 1, 1)
        with self.assertRaisesRegex(ValueError, "no part 'X9'"):
            Layout(self.board, move_locked=["X9"])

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

    def test_courtyard_areas_count_by_side_and_leave_out_graphics(self) -> None:
        import pcbnew  # type: ignore[import-not-found]

        self.assertEqual(round(self.layout.courtyard_area("U1"), 3), 6.912)  # its box is 7.50: the corners are cut
        cut = Layout(self.board)
        cut.outline([(0, 0), (40, 0), (40, 30), (0, 30)], [(25, 5), (35, 5), (35, 15), (25, 15)])
        self.assertAlmostEqual(cut.board_area() or 0.0, 1100.0)
        self.layout.place("C1", 20, 20, side="back")
        self.assertEqual(cli.areas(self.layout, self.layout.parts()),
                         "Area in square mm: outline 1200.00; courtyards on the front 25.41 "
                         "(2 % of the outline), on the back 2.28 (0 %)")
        board = pcbnew.LoadBoard(str(self.board))
        logo = pcbnew.FOOTPRINT(board)
        logo.SetReference("G1")
        art = pcbnew.PCB_SHAPE(logo, pcbnew.SHAPE_T_RECTANGLE)
        art.SetLayer(pcbnew.F_SilkS)
        art.SetStart(pcbnew.VECTOR2I(pcbnew.FromMM(30), pcbnew.FromMM(20)))
        art.SetEnd(pcbnew.VECTOR2I(pcbnew.FromMM(38), pcbnew.FromMM(28)))
        logo.Add(art)
        board.Add(logo)
        pcbnew.SaveBoard(str(self.board), board, True)
        self.assertEqual(Layout(self.board).courtyard_area("G1"), 0.0)

    def test_command_prints_parts_nets_and_pads(self) -> None:
        with contextlib.redirect_stdout(io.StringIO()) as out:
            self.assertEqual(cli.main([str(self.board)]), 0)
        lines = out.getvalue().splitlines()
        self.assertEqual(lines[0], "Board: outline 40.00 x 30.00 mm from (0.00, 0.00); copper layers F.Cu, B.Cu")
        self.assertEqual(lines[1], "Area in square mm: outline 1200.00; courtyards on the front 27.69 "
                                   "(2 % of the outline), on the back 0.00 (0 %)")
        self.assertEqual([line.split()[0] for line in lines[5:12]], ["C1", "C2", "R1", "R2", "R3", "TP1", "U1"])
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
        self.assertEqual(lines[-1], "Courtyards of U1 together: 6.91 square mm")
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
        self.assertEqual(counts, {"TP001": 1, "MK001": 1, "MH001": 1, "MF003": 6})  # the made-up parts have no models


class FrameMathTests(unittest.TestCase):
    def test_a_turned_frame_turns_points_counter_clockwise_on_screen(self) -> None:
        self.assertEqual(geometry.to_board((10.0, 5.0), 90, (2.0, 0.0)), (10.0, 3.0))
        self.assertEqual(geometry.to_board((10.0, 5.0), 180, (2.0, 1.0)), (8.0, 4.0))
        for rotation in (0.0, 30.0, 90.0, 215.0):
            board = geometry.to_board((3.0, -2.0), rotation, (1.25, -3.5))
            back = geometry.to_frame((3.0, -2.0), rotation, board)
            self.assertAlmostEqual(back[0], 1.25, places=5)
            self.assertAlmostEqual(back[1], -3.5, places=5)

    def test_frame_directions_turn_with_the_frame(self) -> None:
        self.assertEqual(geometry.turned_direction("right", 90), "up")
        self.assertEqual(geometry.turned_direction("down", 180), "up")
        self.assertEqual(geometry.turned_direction("left", -90), "up")
        with self.assertRaisesRegex(ValueError, "multiple of 90 degrees"):
            geometry.turned_direction("right", 30)

    def test_segment_tests_find_boxes_and_crossings(self) -> None:
        self.assertTrue(geometry.segment_meets_box((0, 0), (10, 10), (4, 4, 5, 5)))
        self.assertFalse(geometry.segment_meets_box((0, 0), (10, 0), (4, 1, 5, 2)))
        self.assertTrue(geometry.segment_meets_box((4.5, -1), (4.5, 1), (4, 0, 5, 3)))
        self.assertTrue(geometry.segments_cross(((0, 0), (2, 2)), ((0, 2), (2, 0))))
        self.assertFalse(geometry.segments_cross(((0, 0), (2, 0)), ((0, 1), (2, 1))))


@unittest.skipUnless(HAS_PCBNEW, "needs the pcbnew module of KiCad's bundled Python")
class SchematicImportTests(unittest.TestCase):
    """A schematic drawn by the schematic writer, brought onto a new board and updated after a change."""

    def setUp(self) -> None:
        sys.path.insert(0, str(root / "kicad-schematic/scripts"))
        folder = tempfile.TemporaryDirectory()
        self.addCleanup(folder.cleanup)
        self.folder = Path(folder.name)
        stock = Path(sys.executable).resolve().parents[1] / "share/kicad/footprints"
        header = (stock / "Connector_PinHeader_2.54mm.pretty/PinHeader_1x02_P2.54mm_Vertical.kicad_mod")
        (self.folder / "proj.pretty").mkdir()
        (self.folder / "proj.pretty/MyHeader.kicad_mod").write_text(
            header.read_text(encoding="utf-8").replace('"PinHeader_1x02_P2.54mm_Vertical"', '"MyHeader"', 1),
            encoding="utf-8")

    def draw(self, changed: bool = False) -> None:
        """Draw the schematic: a child sheet, a DNP part, slashes in net names, a tab and a project footprint."""
        from schwriter import Project

        project = Project(self.folder, "imp", cli=drc.find_kicad_cli())
        project.footprint_library("proj", "proj.pretty")
        s = project.root
        mcu = s.place("MCU_Microchip_ATtiny:ATtiny85-20S", "U1", (101.6, 101.6),
                      footprint="Package_SO:SOIC-8_5.3x5.3mm_P1.27mm")
        for pin, net in (("5", "A/B"), ("6", "E" if changed else "C/D"), ("7", "SCK"), ("1", "RST"), ("2", "X1")):
            s.label(net, mcu[pin])
        s.no_connect(mcu["3"])  # XTAL2/PB4: its unconnected net's name has a slash
        s.power("+5V", mcu["VCC"])
        s.power("GND", mcu["GND"])
        r1 = s.place("Device:R", "R1", (63.5, 101.6), value="10k", dnp=True, fields={"MPN": "RC0603FR-0710KL"},
                     footprint=f"Resistor_SMD:R_{'0805_2012' if changed else '0603_1608'}Metric")
        s.label("A/B", r1["1"])
        s.label("C/D", r1["2"])
        reg = s.place("Regulator_Linear:LM317_TO-263", "U2", (50.8, 63.5),
                      footprint="Package_TO_SOT_SMD:SOT-223-3_TabPin2")  # the tab shares pad number 2
        s.label("RAW", reg["VI"])
        s.power("+5V", reg["VO"])
        s.label("ADJ", reg["ADJ"])
        j1 = s.place("Connector_Generic:Conn_01x02", "J1", (152.4, 63.5), footprint="proj:MyHeader")
        s.label("RAW", j1["1"])
        s.power("GND", j1["2"])
        child = s.sheet("Child", "child.kicad_sch", (177.8, 88.9), (25.4, 15.24))
        r10 = child.place("Device:R", "R10", (101.6, 101.6), value="1k", footprint="Resistor_SMD:R_0603_1608Metric")
        wire_pad = child.place("Connector_Generic:Conn_01x01", "J2", (127.0, 101.6),
                               footprint="TestPoint:TestPoint_Pad_D1.0mm")  # a pad for a soldered wire
        child.label("WIRE", r10["2"])
        child.label("WIRE", wire_pad["1"])
        s.connect(child.port("SCK", r10["1"]), (170.18, 96.52))
        s.label("SCK", (170.18, 96.52))
        with contextlib.redirect_stdout(io.StringIO()):
            project.save()

    def parity(self, board: Path) -> list[str]:
        """Return KiCad's schematic parity findings for the board."""
        report = self.folder / "drc.json"
        subprocess.run([str(drc.find_kicad_cli()), "pcb", "drc", "--schematic-parity", "--format", "json", "-o",
                        str(report), str(board)], capture_output=True, check=False)
        return [v["description"] for v in json.loads(report.read_text(encoding="utf-8"))["schematic_parity"]]

    def test_import_then_update_keeps_schematic_parity(self) -> None:
        self.draw()
        board = new_board(self.folder / "imp.kicad_pcb")
        layout = Layout(board)
        lines = layout.update_from_schematic()
        self.assertEqual(lines[0], "From the schematic: 6 parts; added 6 beside the board, replaced 0 footprints, "
                                   "changed the net of 0 pads")
        layout.add_board_part("MountingHole:MountingHole_3.2mm_M3", "H1")
        layout.add_board_part("MountingHole:MountingHole_3.2mm_M3", "H1")  # a second run changes nothing
        self.assertEqual([(p.name, p.net) for p in layout.pads("U2")],
                         [("U2.1", "/ADJ"), ("U2.2#1", "+5V"), ("U2.2#2", "+5V"), ("U2.3", "/RAW")])
        self.assertEqual(layout.pad("R1.1").net, "/A{slash}B")  # a label's slash, not a sheet path
        mpn = next(f for f in layout._find("R1").GetFields() if str(f.GetName()) == "MPN")
        import pcbnew

        self.assertEqual((mpn.IsVisible(), mpn.GetLayer(), layout._find("R1").IsDNP()), (False, pcbnew.F_Fab, True))
        layout.place("R1", 10, 10)
        with contextlib.redirect_stdout(io.StringIO()):
            layout.save()
        self.assertEqual(self.parity(board), [])
        self.draw(changed=True)
        layout = Layout(board)
        lines = layout.update_from_schematic()
        self.assertIn("U1.6: net /C{slash}D -> /E", lines)
        self.assertIn("R1: footprint replaced by Resistor_SMD:R_0805_2012Metric in place; check its pads' copper", lines)
        self.assertEqual((layout.part("R1").x, layout.part("R1").y), (10.0, 10.0))
        with contextlib.redirect_stdout(io.StringIO()):
            layout.save()
        self.assertEqual(self.parity(board), [])

    def test_parts_the_schematic_lacks_are_named_not_deleted(self) -> None:
        self.draw()
        board = new_board(self.folder / "imp.kicad_pcb")
        layout = Layout(board)
        layout.update_from_schematic()
        layout._find("R10").SetReference("R99")  # as if R10 had been renamed or deleted in the schematic
        layout._index()
        lines = layout.update_from_schematic()
        self.assertIn("R99 is on the board but not in the schematic; delete it in KiCad, or mark it board-only if "
                      "it belongs to the board alone", lines)
        self.assertTrue(layout.part("R99"))
        with self.assertRaisesRegex(ValueError, "already on the board as"):
            layout.add_board_part("MountingHole:MountingHole_2.2mm_M2", "R1")


@unittest.skipUnless(HAS_PCBNEW, "needs the pcbnew module of KiCad's bundled Python")
class BlockTests(unittest.TestCase):
    """Blocks and frames on copies of the fixture board: U1 with C1 and C2 on its supply pins."""

    def setUp(self) -> None:
        folder = tempfile.TemporaryDirectory()
        self.addCleanup(folder.cleanup)
        self.folder = Path(folder.name)
        self.board = self.folder / FIXTURE.name
        shutil.copy2(FIXTURE, self.board)

    def save(self, layout: Layout) -> list[str]:
        """Save a layout and return the lines it printed."""
        with contextlib.redirect_stdout(io.StringIO()) as out:
            layout.save()
        return out.getvalue().splitlines()

    def build(self, rotation: float) -> tuple[Layout, Block, list[str]]:
        """Place and route U1, C1 and C2 as one block, turned by ``rotation``, and save it."""
        layout = Layout(self.board)
        layout.clear_tracks()
        ic = layout.block("ic", "U1", 20, 22, rotation=rotation)
        ic.place("C1", -1.5, 2.0, rotation=270)
        ic.beside("C2", "U1.4", "right")
        ic.track("U1.1", "C1.1", width=0.3)
        ic.track("U1.4", "C2.1", width=0.3)
        ic.track("U1.1", (-1.5, -1.5), (1.5, -1.5), "U1.4", width=0.3)
        for pad, direction in (("U1.2", "down"), ("C1.2", "down"), ("C2.2", "right")):
            spot = ic.near(pad, direction, 1.2)
            ic.track(pad, spot)
            ic.via(spot, net="GND")
        return layout, ic, self.save(layout)

    def test_block_coordinates_are_the_anchors_own(self) -> None:
        layout = Layout(self.board)
        ic = layout.block("ic", "U1", 20, 22, rotation=90)
        _, offsets = layout.own_frame("U1")
        for pad, (own_x, own_y) in zip(layout.pads("U1"), offsets):
            at = ic.at(pad.name)
            self.assertAlmostEqual(at[0], own_x, places=6)
            self.assertAlmostEqual(at[1], own_y, places=6)
        self.assertEqual(ic.pose(), (20.0, 22.0, 90.0))
        ic.place("R3", 2, 0)
        self.assertEqual((layout.part("R3").x, layout.part("R3").y, layout.part("R3").rotation), (20.0, 20.0, 90.0))

    def test_turning_the_anchor_turns_the_whole_block_and_keeps_it_routed(self) -> None:
        arrangements = []
        for rotation in (0, 90, 180, 270):
            layout, ic, lines = self.build(rotation)
            with self.subTest(rotation=rotation):
                self.assertIn("  block ic: parts 3, unrouted inside 0", lines)
                self.assertIn("  parts in no block (4): R1, R2, R3, TP1", lines)
                self.assertEqual(layout.part("C1").rotation, (270 + rotation) % 360)
            arrangements.append([tuple(round(v, 4) for v in ic.at(pad))
                                 for pad in ("C1.1", "C1.2", "C2.1", "C2.2")])
        self.assertEqual(arrangements[1:], arrangements[:1] * 3)

    def test_blocks_are_kicad_groups_that_outlive_the_script(self) -> None:
        layout = Layout(self.board)
        layout.block("ic", "U1").add("C1", "C2")
        self.assertIn("  block ic: parts 3, unrouted inside 0", self.save(layout))
        linted = kicad_backend.load_board(self.board)
        self.assertEqual({fp.ref: fp.block for fp in linted.footprints if fp.block}, {"U1": "ic", "C1": "ic", "C2": "ic"})
        self.assertIn("ic", placement.placement_metrics(linted, Config())["per_block"])
        again = Layout(self.board)
        self.assertEqual(again.blocks(), {"ic": ["C1", "C2", "U1"]})
        self.assertEqual(again.part("C1").block, "ic")
        ic = again.block("ic", "U1")
        self.assertEqual(ic.parts(), ["U1", "C1", "C2"])
        ic.remove("C2")
        self.assertEqual(ic.parts(), ["U1", "C1"])
        again.block("caps", "C2").add("C1")
        self.assertEqual(again.blocks(), {"ic": ["U1"], "caps": ["C1", "C2"]})
        with contextlib.redirect_stdout(io.StringIO()) as out:
            self.assertEqual(cli.main([str(self.board)]), 0)
        lines = out.getvalue().splitlines()
        self.assertEqual(lines[2], "Courtyards of each block in square mm: ic 11.47")  # U1 6.91, C1 and C2 2.28 each
        self.assertIn("block", lines[5])

    def test_a_turned_anchor_says_where_its_directions_face(self) -> None:
        layout = Layout(self.board)
        ic = layout.block("ic", "U1", 20, 22, rotation=90)
        self.assertEqual([ic.direction(d) for d in ("right", "down", "left", "up")], ["up", "right", "down", "left"])
        ic.beside("C2", "U1.4", "right")  # U1's own right faces up on the board
        self.assertLess(layout.part("C2").box[3], layout.part("U1").box[1])
        ic.add(["C1", "R3"])
        ic.remove(["R3"])
        self.assertEqual(ic.parts(), ["U1", "C1", "C2"])
        self.save(layout)
        with contextlib.redirect_stdout(io.StringIO()) as out:
            self.assertEqual(cli.main([str(self.board), "U1"]), 0)
        self.assertIn("Turned by 90, its own right, down, left and up face up, right, down and left on the board; "
                      "so do the directions of a block around it", out.getvalue().splitlines())

    def test_block_refuses_what_would_confuse_it(self) -> None:
        layout = Layout(self.board)
        ic = layout.block("ic", "U1")
        ic.add("C1")
        refused: list[tuple[Callable[[], object], str]] = [
            (lambda: layout.block("other", "R1").add("C1"), "C1 is already in block 'ic'"),
            (lambda: ic.place("U1", 0, 0), "U1 is the anchor of block 'ic'"),
            (lambda: layout.block("ic", "R2"), "block 'ic' already has the anchor U1"),
            (lambda: layout.block(" ", "U1"), "a block needs a name"),
            (lambda: layout.block("x", "R3", 5), "give both x and y"),
            (lambda: ic.remove("U1"), "anchor of block 'ic' and stays in it"),
            (lambda: ic.remove("R3"), "R3 is not in block 'ic'"),
            (lambda: layout.frame(0, 0, 30).beside("C2", "U1.4", "right"), "multiple of 90 degrees")]
        for call, message in refused:
            with self.subTest(message=message), self.assertRaisesRegex(ValueError, message):
                call()
        layout.place("R3", 30, 18, side="back")
        with self.assertRaisesRegex(ValueError, "R3 is on the back"):
            layout.block("r", "R3")

    def test_frame_measures_from_its_origin_and_bends_along_its_axes(self) -> None:
        import pcbnew

        layout = Layout(self.board)
        layout.clear_tracks()
        corner = layout.frame(10, 5, rotation=90)
        corner.place("R3", 2, 0)
        self.assertEqual((layout.part("R3").x, layout.part("R3").y, layout.part("R3").rotation), (10.0, 3.0, 90.0))
        self.assertEqual(corner.near("R3.1", "right", 1.0), (corner.at("R3.1")[0] + 1.0, corner.at("R3.1")[1]))
        turned = layout.frame(0, 0, rotation=30)
        turned.track((5, 5), (8, 6), net="SIG", bend="straight")
        corner.line((0, 0), (1, 0))
        self.save(layout)
        board = pcbnew.LoadBoard(str(self.board))
        ends = sorted((round(t.GetStart().x / 1e6, 4), round(t.GetStart().y / 1e6, 4), round(t.GetEnd().x / 1e6, 4),
                       round(t.GetEnd().y / 1e6, 4)) for t in board.GetTracks())
        corners = [turned.to_board(p) for p in [(5.0, 5.0), (7.0, 5.0), (8.0, 6.0)]]
        self.assertEqual(ends, sorted((round(a[0], 4), round(a[1], 4), round(b[0], 4), round(b[1], 4))
                                      for a, b in pairwise(corners)))
        lines = [(s.GetStart().x / 1e6, s.GetStart().y / 1e6, s.GetEnd().x / 1e6, s.GetEnd().y / 1e6)
                 for s in board.GetDrawings() if s.GetClass() == "PCB_SHAPE" and s.GetLayerName() == "F.Silkscreen"]
        self.assertEqual(lines, [(10.0, 5.0, 10.0, 4.0)])

    def test_via_zone_pad_and_designator_settings_reach_the_board(self) -> None:
        import pcbnew

        layout = Layout(self.board)
        layout.via((5, 25), net="GND", tenting="front", filled=True, capped=True)
        layout.zone("+3V3", "F.Cu", [(2, 20), (6, 20), (6, 24), (2, 24)], name="rail", pads="solid",
                    min_width=0.15, thermal_gap=0.3, spoke_width=0.25, remove_islands=False)
        layout.pad_connection("R3.2", "thermal", spoke_width=0.2, gap=0.25)
        layout.designator("C1", 8.5, 14.0, size=0.8, rotation=0)
        layout.designator("R1", visible=False)
        layout.text("BOLD", 20, 25, bold=True)
        layout.line((1, 1), (5, 1), (5, 3))
        refused: list[tuple[Callable[[], object], str]] = [
            (lambda: layout.via((5, 25), net="GND", tenting="top"), "unknown tenting 'top'"),
            (lambda: layout.zone("GND", "F.Cu", [(0, 0), (1, 0), (1, 1)], pads="full"), "unknown pad connection"),
            (lambda: layout.designator("C1", 1), "give both x and y"),
            (lambda: layout.line((1, 1)), "at least two points")]
        for call, message in refused:
            with self.subTest(message=message), self.assertRaisesRegex(ValueError, message):
                call()
        self.save(layout)
        board = pcbnew.LoadBoard(str(self.board))
        via = next(v for v in board.GetTracks() if v.GetClass() == "PCB_VIA" and v.GetPosition().x == 5_000_000)
        self.assertEqual((via.GetFrontTentingMode(), via.GetBackTentingMode(), via.GetFillingMode(),
                          via.GetCappingMode()),
                         (pcbnew.TENTING_MODE_TENTED, pcbnew.TENTING_MODE_NOT_TENTED, pcbnew.FILLING_MODE_FILLED,
                          pcbnew.CAPPING_MODE_CAPPED))
        zone = next(z for z in board.Zones() if z.GetZoneName() == "rail")
        self.assertEqual((zone.GetPadConnection(), zone.GetMinThickness(), zone.GetThermalReliefGap(),
                          zone.GetThermalReliefSpokeWidth(), zone.GetIslandRemovalMode()),
                         (pcbnew.ZONE_CONNECTION_FULL, 150_000, 300_000, 250_000, pcbnew.ISLAND_REMOVAL_MODE_NEVER))
        pad = board.FindFootprintByReference("R3").Pads()[1]
        self.assertEqual((pad.GetLocalZoneConnection(), pad.GetLocalThermalSpokeWidthOverride(),
                          pad.GetLocalThermalGapOverride()), (pcbnew.ZONE_CONNECTION_THERMAL, 200_000, 250_000))
        label = board.FindFootprintByReference("C1").Reference()
        self.assertEqual((label.GetTextPos().x, label.GetTextPos().y, label.GetTextHeight(), label.GetTextAngleDegrees()),
                         (8_500_000, 14_000_000, 800_000, 0.0))
        self.assertFalse(board.FindFootprintByReference("R1").Reference().IsVisible())
        self.assertTrue(next(t for t in board.GetDrawings() if t.GetClass() == "PCB_TEXT").IsBold())
        self.assertEqual(Layout(self.board).clear_lines(), 2)

    def test_zone_defaults_and_keepouts_reach_the_board(self) -> None:
        import pcbnew

        def mm(x: float, y: float) -> object:
            return pcbnew.VECTOR2I(pcbnew.FromMM(x), pcbnew.FromMM(y))

        board = pcbnew.LoadBoard(str(self.board))
        mount = pcbnew.FOOTPRINT(board)
        mount.SetReference("H9")
        board.Add(mount)
        hole = pcbnew.PAD(mount)
        hole.SetAttribute(pcbnew.PAD_ATTRIB_NPTH)
        hole.SetShape(pcbnew.F_Cu, pcbnew.PAD_SHAPE_CIRCLE)
        hole.SetSize(pcbnew.F_Cu, mm(2.7, 2.7))
        hole.SetDrillSize(mm(2.7, 2.7))
        hole.SetLayerSet(pcbnew.PAD.UnplatedHoleMask())
        mount.Add(hole)
        mount.SetPosition(mm(35, 25))
        pcbnew.SaveBoard(str(self.board), board, True)

        layout = Layout(self.board)
        square = [(2, 20), (6, 20), (6, 24), (2, 24)]
        layout.zone("GND", "F.Cu", square, name="wide")  # the fixture has no project: KiCad's 0.5 mm applies
        layout.zone_defaults(clearance=0.2, thermal_gap=0.3, spoke_width=0.3, pads="thermal")
        layout.zone("+3V3", "B.Cu", square, name="narrow", spoke_width=0.4)
        (drilled,) = layout.pads("H9")
        self.assertEqual((drilled.drill, layout.pad("R3.1").drill), (2.7, 0.0))
        layout.keepout("H9 pour keepout", circle(drilled.at, drilled.drill / 2 + 1.0), zones=True)
        layout.keepout("edge", [(0, 0), (3, 0), (3, 3)], ["F.Cu"], tracks=True, vias=True)
        refused: list[tuple[Callable[[], object], str]] = [
            (lambda: layout.keepout("none", square), "keeps nothing out"),
            (lambda: layout.keepout(" ", square, zones=True), "needs a name"),
            (lambda: layout.zone_defaults(pads="full"), "unknown pad connection")]
        for call, message in refused:
            with self.subTest(message=message), self.assertRaisesRegex(ValueError, message):
                call()
        lines = self.save(layout)
        self.assertIn("  note: zones wide have KiCad's default zone clearance of 0.5 mm, which keeps fills off small "
                      "pads beside other nets; set it with zone_defaults() or clearance=", lines)
        board = pcbnew.LoadBoard(str(self.board))
        narrow = next(z for z in board.Zones() if z.GetZoneName() == "narrow")
        self.assertEqual((narrow.GetLocalClearance(), narrow.GetThermalReliefGap(), narrow.GetThermalReliefSpokeWidth(),
                          narrow.GetPadConnection()), (200_000, 300_000, 400_000, pcbnew.ZONE_CONNECTION_THERMAL))
        areas = {z.GetZoneName(): z for z in board.Zones() if z.GetIsRuleArea()}
        keep = areas["H9 pour keepout"]
        self.assertEqual((keep.GetDoNotAllowZoneFills(), keep.GetDoNotAllowTracks()), (True, False))
        self.assertEqual(list(keep.GetLayerSet().CuStack()), list(board.GetEnabledLayers().CuStack()))
        self.assertGreater(keep.Outline().Area(), math.pi * (1.35 + 1.0) ** 2 * 1e12)
        edge = areas["edge"]
        self.assertEqual((edge.GetDoNotAllowTracks(), edge.GetDoNotAllowVias(), edge.GetDoNotAllowZoneFills(),
                          list(edge.GetLayerSet().CuStack())), (True, True, False, [pcbnew.F_Cu]))
        again = Layout(self.board)
        self.assertEqual((again.clear_keepouts(["H9 *"]), again.clear_keepouts(), again.clear_keepouts()), (1, 1, 0))

    def test_unrouted_connections_say_what_lies_between_their_pads(self) -> None:
        layout = Layout(self.board)
        connections = layout.unrouted()
        self.assertEqual([(c.net, c.first, c.second, round(c.length, 2)) for c in connections],
                         [("GND", "C2.2", "R3.2", 19.06)])
        self.assertEqual(layout.explain(connections[0]), "no part in between; F.Cu crosses TEST; B.Cu clear")
        self.assertEqual(self.save(layout)[-1],
                         "  unrouted: C2.2 to R3.2 (GND), 19.1 mm: no part in between; F.Cu crosses TEST; B.Cu clear")
        layout.place("R2", 21, 17.3)
        self.assertEqual(layout.explain(connections[0]).split(";")[0], "crosses R2")
        with contextlib.redirect_stdout(io.StringIO()) as out:
            self.assertEqual(cli.main([str(self.board), "--unrouted"]), 0)
        self.assertEqual(out.getvalue().splitlines()[0], "Unrouted connections: 1")
        with contextlib.redirect_stderr(io.StringIO()) as err:
            self.assertEqual(cli.main([str(self.board), "--unrouted", "--block", "ic"]), 2)
        self.assertIn("no block 'ic'", err.getvalue())


@unittest.skipUnless(HAS_PCBNEW, "needs the pcbnew module of KiCad's bundled Python")
class CompareTests(unittest.TestCase):
    """Candidates built on copies of the fixture board, with the stored sets in a temporary cache folder."""

    def setUp(self) -> None:
        folder = tempfile.TemporaryDirectory()
        self.addCleanup(folder.cleanup)
        self.folder = Path(folder.name)
        self.cache = self.folder / "cache"
        patch = mock.patch.dict(os.environ, {"LOCALAPPDATA": str(self.cache), "XDG_CACHE_HOME": str(self.cache)})
        patch.start()
        self.addCleanup(patch.stop)
        self.board = self.folder / "work" / FIXTURE.name
        self.board.parent.mkdir()
        shutil.copy2(FIXTURE, self.board)

    def compare(self, build: Callable[..., object], **option: list[object]) -> list[str]:
        """Run compare without printing and return its table's lines."""
        with contextlib.redirect_stdout(io.StringIO()):
            return compare(self.board, build, **option).splitlines()

    @staticmethod
    def cells(lines: list[str], name: str) -> list[str]:
        """Return the cells of the table row that starts with ``name``."""
        line = next(line for line in lines if line.startswith(name))
        return line[len(name):].split()

    @staticmethod
    def place(layout: Layout, rotation: float) -> None:
        """Place U1, C1 and C2 as one block turned by ``rotation``."""
        ic = layout.block("ic", "U1", 20, 22, rotation=rotation)
        ic.place("C1", -1.5, 2.0, rotation=270)
        ic.beside("C2", "U1.4", "right")

    def test_candidates_are_copies_and_the_board_and_stored_set_stay_as_they_were(self) -> None:
        before = self.board.read_bytes()
        lines = self.compare(self.place, rotation=[0, 90])
        self.assertEqual(self.board.read_bytes(), before)
        self.assertFalse(self.cache.exists())
        made = sorted(p.name for p in (self.board.parent / "candidates").iterdir())
        self.assertEqual(made, [".gitignore", "smoke-rotation-0.kicad_pcb", "smoke-rotation-90.kicad_pcb"])
        self.assertEqual(lines[-1], "Files: candidates/smoke-rotation-0.kicad_pcb, candidates/smoke-rotation-90.kicad_pcb")
        self.assertIn("no stored set yet", lines[0])
        self.assertEqual(lines[1].split(), ["current", "rotation=0", "rotation=90"])
        self.assertEqual(self.cells(lines, "overlapping pairs"), ["0", "0", "0"])
        self.assertEqual(self.cells(lines, "ic: mm, crossings")[0], "-")
        self.assertEqual(Layout(self.board.parent / "candidates/smoke-rotation-90.kicad_pcb").blocks(),
                         {"ic": ["C1", "C2", "U1"]})

    def test_new_warnings_are_counted_against_the_boards_stored_set(self) -> None:
        with contextlib.redirect_stdout(io.StringIO()):
            self.assertEqual(lint_cli.main([str(self.board), "--stage", "placement"]), 0)
        stored = state.default_path(self.board).read_bytes()

        def build(layout: Layout, c1: str) -> None:
            if c1 == "far":
                layout.place("C1", 35, 5)

        lines = self.compare(build, c1=["near", "far"])
        self.assertIn("compared with its stored set", lines[0])
        new = self.cells(lines, "new warnings")
        self.assertEqual(new[:2], ["0", "0"])
        self.assertGreater(int(new[2]), 0)
        self.assertEqual(state.default_path(self.board).read_bytes(), stored)

    def test_a_candidate_that_cannot_be_built_is_listed_with_its_reason(self) -> None:
        lines = self.compare(self.place, rotation=[90, 45])
        self.assertEqual(self.cells(lines, "new warnings")[2], "failed")
        self.assertTrue(any(line.startswith("rotation=45 failed: directions need a frame") for line in lines))

    def test_compare_refuses_anything_but_one_option_with_values(self) -> None:
        for option in ({}, {"a": [1], "b": [2]}, {"a": "90"}, {"a": []}):
            with self.assertRaisesRegex(ValueError, "one option|list of values"):
                compare(self.board, self.place, **option)

    def test_the_command_compares_copies_made_by_hand(self) -> None:
        copy = self.board.with_name("by-hand.kicad_pcb")
        layout = Layout(self.board)
        layout.place("C1", 35, 5)
        with contextlib.redirect_stdout(io.StringIO()):
            layout.save(copy)
        with contextlib.redirect_stdout(io.StringIO()) as out:
            self.assertEqual(cli.main([str(self.board), "--compare", str(copy)]), 0)
        lines = out.getvalue().splitlines()
        self.assertEqual(lines[1].split(), ["current", "by-hand"])
        self.assertEqual(lines[-1], "Files: by-hand.kicad_pcb")


class UntrackedFolderTests(unittest.TestCase):
    @unittest.skipUnless(shutil.which("git"), "needs git")
    def test_git_leaves_a_generated_folder_out(self) -> None:
        with tempfile.TemporaryDirectory() as folder:
            project = Path(folder)
            subprocess.run(["git", "init", "-q", str(project)], check=True)
            made = candidates.untracked_folder(project / "views")
            (made / "ic.png").write_bytes(b"png")
            (project / "board.kicad_pcb").write_text("board", encoding="utf-8")
            untracked = subprocess.run(["git", "-C", str(project), "status", "--porcelain", "--untracked-files=all"],
                                       capture_output=True, text=True, check=True).stdout.split()
            self.assertEqual(untracked, ["??", "board.kicad_pcb"])
            candidates.untracked_folder(made)  # a second call keeps the folder and its file
            self.assertEqual(sorted(p.name for p in made.iterdir()), [".gitignore", "ic.png"])


class BundleOrderTests(unittest.TestCase):
    def test_a_bundle_whose_order_is_reversed_is_named(self) -> None:
        from pcblayout.layout import Connection

        # Pins 1-3 of U2 face left at x = 0; J3's pins 1-3 lie to the right of U2, top to bottom.
        same = [Connection(f"N{i}", f"U2.{i}", f"J3.{i}", (0.0, float(i)), (20.0, float(i))) for i in (1, 2, 3)]
        reverse = [Connection(f"N{i}", f"U2.{i}", f"J3.{i}", (0.0, float(i)), (20.0, float(4 - i))) for i in (1, 2, 3)]
        self.assertEqual(cli.reversed_bundles(same), [])
        found = cli.reversed_bundles(reverse)
        self.assertEqual(len(found), 1)
        self.assertTrue(found[0].startswith("J3 to U2: 3 of 3 pairs of their 3 lines cross"))
        self.assertEqual(cli.reversed_bundles(reverse[:2]), [])  # two lines are no bundle

    def test_pins_that_leave_away_from_the_connector_wrap_and_reverse(self) -> None:
        from pcblayout.layout import Connection, PartInfo

        ic = PartInfo("U2", "U2", "MCU", "QFN", 2.0, 2.0, 0.0, "front", (0.0, 0.0, 4.0, 4.0), 24, False)
        connector = PartInfo("J3", "J3", "", "Header", 20.0, 2.0, 0.0, "front", (19.0, 0.0, 21.0, 4.0), 3, False)
        parts = {"U2": ic, "J3": connector}

        def bundle(pad_x: float, order: tuple[int, ...]) -> list[Connection]:
            return [Connection(f"N{i}", f"U2.{i}", f"J3.{j}", (pad_x, float(i)), (20.0, float(j)))
                    for i, j in zip((1, 2, 3), order)]

        # Pins on U2's left side, away from J3: straight lines in the same order must cross once they wrap.
        self.assertEqual(len(cli.reversed_bundles(bundle(0.3, (1, 2, 3)), parts)), 1)
        self.assertEqual(cli.reversed_bundles(bundle(0.3, (3, 2, 1)), parts), [])
        # Pins on U2's right side, facing J3: the straight lines tell.
        self.assertEqual(cli.reversed_bundles(bundle(3.7, (1, 2, 3)), parts), [])
        self.assertEqual(len(cli.reversed_bundles(bundle(3.7, (3, 2, 1)), parts)), 1)


class DesignatorCandidateTests(unittest.TestCase):
    def test_turned_text_is_tried_above_and_below_a_part(self) -> None:
        from pcblayout import markings

        # An upright 0603 between a slot and an IC: only turned text in line with it fits the column.
        spots = markings._around((30.89, 17.52, 32.45, 20.57), 1.77, 1.15)
        turned = {(round(x, 2), r) for x, y, r, _ in spots if r == 90 and 30.89 <= x <= 32.45}
        self.assertIn((31.67, 90), turned)
        above = min((s for s in spots if s[2] == 90 and s[1] < 17.52), key=lambda s: s[3])
        self.assertAlmostEqual(above[1], 17.52 - 0.05 - 1.77 / 2)
        costs = {(r, y < 17.52 or y > 20.57): c for _, y, r, c in spots if c < 0.1}
        self.assertEqual(set(costs), {(0, True)})  # upright above or below still comes first


class ProjectionTests(unittest.TestCase):
    def test_bottom_views_run_from_the_outlines_right_edge(self) -> None:
        top = view.Projection(4.0, 20.0, 10.0, (0.0, 0.0, 40.0, 20.0), mirrored=False)
        bottom = view.Projection(4.0, 20.0, 10.0, (0.0, 0.0, 40.0, 20.0), mirrored=True)
        self.assertEqual(top.to_pixels(10, 5), (60.0, 30.0))
        self.assertEqual(bottom.to_pixels(10, 5), (140.0, 30.0))

    @unittest.skipUnless(HAS_PILLOW, "needs Pillow, which KiCad's bundled Python provides")
    def test_calibration_matches_the_opaque_area_to_the_outline(self) -> None:
        from PIL import Image

        image = Image.new("RGBA", (200, 100), (0, 0, 0, 0))
        image.paste((90, 90, 60, 255), (20, 10, 180, 90))
        projection = view._calibrate(image, (0.0, 0.0, 40.0, 20.0), mirrored=False)
        self.assertEqual((projection.scale, projection.left, projection.top), (4.0, 20, 10))
        with self.assertRaisesRegex(RuntimeError, "does not match the board outline"):
            view._calibrate(image, (0.0, 0.0, 40.0, 40.0), mirrored=False)


class MissingPackageTests(unittest.TestCase):
    """A Python with pcbnew but without Pillow or numpy is told which package is missing, before any work."""

    def setUp(self) -> None:
        self.folder = Path(tempfile.mkdtemp())
        self.addCleanup(shutil.rmtree, self.folder, ignore_errors=True)
        self.board = self.folder / "missing.kicad_pcb"  # never loaded: the check comes first

    def test_pictures_name_pillow(self) -> None:
        with mock.patch.dict(sys.modules, {"PIL": None}):
            with self.assertRaisesRegex(RuntimeError, "^a copper picture needs Pillow, which KiCad's bundled Python"):
                plot.copper(self.board, "U1", self.folder / "u1.png")
            with self.assertRaisesRegex(RuntimeError, "^a view needs Pillow"):
                view.view(self.board, "U1", self.folder / "u1.png")
            with contextlib.redirect_stderr(io.StringIO()) as err:
                self.assertEqual(cli.main([str(self.board), "--silk", "U1"]), 2)
        self.assertIn("pcb_layout.py: a silkscreen picture needs Pillow", err.getvalue())
        self.assertNotIn("pcbnew", err.getvalue())

    def test_designator_placement_names_numpy(self) -> None:
        from pcblayout import markings

        with (mock.patch.dict(sys.modules, {"numpy": None}),
              self.assertRaisesRegex(RuntimeError, "^placing designators needs numpy")):
            markings.place_designators(mock.Mock())


@unittest.skipUnless(HAS_PCBNEW and HAS_PILLOW, "needs KiCad's bundled Python with pcbnew and Pillow")
class FlatPictureTests(unittest.TestCase):
    def setUp(self) -> None:
        folder = tempfile.TemporaryDirectory()
        self.addCleanup(folder.cleanup)
        self.board = Path(folder.name) / FIXTURE.name
        shutil.copy2(FIXTURE, self.board)

    def colours(self, path: Path) -> set[tuple[int, int, int]]:
        """Return the colours a picture uses."""
        from PIL import Image

        with Image.open(path) as image:
            return {colour for _, colour in image.convert("RGB").getcolors(800 * 800) or []}

    def test_copper_shows_each_layer_in_its_colour_with_holes_and_unrouted_lines(self) -> None:
        with contextlib.redirect_stdout(io.StringIO()) as out:
            self.assertEqual(cli.main([str(self.board), "--copper", "U1"]), 0)
        lines = out.getvalue().splitlines()
        self.assertTrue(lines[0].startswith("Wrote U1-copper.png: copper of part U1, "), lines[0])
        self.assertIn("layers F.Cu red, B.Cu blue", lines[0])
        used = self.colours(self.board.parent / "views/U1-copper.png")
        self.assertIn((0, 0, 0), used)  # drill holes of the vias
        self.assertTrue(any(r > 150 and g < 100 and b < 100 for r, g, b in used))  # F.Cu red
        only = plot.copper(self.board, "R3", self.board.parent / "r3.png", ["B.Cu"], size=8)
        self.assertIn("layers B.Cu blue", only)
        self.assertIn("drawn in yellow: 1", only)  # R3.2 has no via to the ground pour
        self.assertIn(view.UNROUTED, self.colours(self.board.parent / "r3.png"))
        with self.assertRaisesRegex(ValueError, "no copper layer 'In1.Cu'"):
            plot.copper(self.board, "U1", self.board.parent / "x.png", ["In1.Cu"])

    def test_silkscreen_shows_markings_over_the_parts(self) -> None:
        text = plot.silkscreen(self.board, "U1", self.board.parent / "u1.png")
        self.assertTrue(text.startswith("Wrote u1.png: front silkscreen of part U1, "), text)
        used = self.colours(self.board.parent / "u1.png")
        self.assertIn(plot.PAPER, used)
        self.assertIn(plot.SILK, used)  # U1's designator
        self.assertIn("seen from below", plot.silkscreen(self.board, "U1", self.board.parent / "b.png", side="bottom"))


@unittest.skipUnless(HAS_PCBNEW and HAS_PILLOW, "needs KiCad's bundled Python with pcbnew and Pillow")
class ViewTests(unittest.TestCase):
    def setUp(self) -> None:
        try:
            drc.find_kicad_cli()
        except FileNotFoundError:
            self.skipTest("needs kicad-cli")
        folder = tempfile.TemporaryDirectory()
        self.addCleanup(folder.cleanup)
        self.board = Path(folder.name) / FIXTURE.name
        shutil.copy2(FIXTURE, self.board)

    def test_views_crop_the_render_and_draw_the_unrouted_connections(self) -> None:
        from PIL import Image

        layout = Layout(self.board)
        ic = layout.block("ic", "U1", 20, 22)
        ic.place("C1", -1.5, 2.0, rotation=270)
        ic.beside("C2", "U1.4", "right")
        with contextlib.redirect_stdout(io.StringIO()):
            layout.save()
        with contextlib.redirect_stdout(io.StringIO()) as out:
            self.assertEqual(cli.main([str(self.board), "--view", "ic"]), 0)
        lines = out.getvalue().splitlines()
        self.assertTrue(lines[0].startswith("Wrote ic.png: block ic, "), lines[0])
        self.assertRegex(lines[1], r"^Unrouted connections in view, drawn in yellow: [1-9]")
        with Image.open(self.board.parent / "views/ic.png") as image:
            self.assertEqual(image.size, (view.PIXELS, view.PIXELS))
            colours = {colour for _, colour in image.getcolors(view.PIXELS * view.PIXELS) or []}
        self.assertIn(view.UNROUTED, colours)
        self.assertEqual((self.board.parent / "views/.gitignore").read_text(encoding="utf-8").splitlines()[-1], "*")
        below = view.view(self.board, "R3", self.board.parent / "r3.png", size=6, side="bottom", pixels=120)
        self.assertIn("part R3, 6.0 mm square", below)
        self.assertIn("seen from below", below)
        with self.assertRaisesRegex(ValueError, "no block, part or pad 'X9'"):
            view.view(self.board, "X9", self.board.parent / "x.png")

    def test_assembly_drawing_has_a_bottom_page_only_with_parts_on_the_back(self) -> None:
        with contextlib.redirect_stdout(io.StringIO()) as out:
            self.assertEqual(cli.main([str(self.board), "--assembly"]), 0)
        folder = self.board.parent / "assembly"
        self.assertEqual(sorted(p.name for p in folder.iterdir()), ["smoke-assembly-top.pdf"])
        self.assertTrue((folder / "smoke-assembly-top.pdf").read_bytes().startswith(b"%PDF"))
        self.assertIn("Parts on the back: 0", out.getvalue())
        layout = Layout(self.board)
        layout.place("C2", 35.0, 25.0, side="back")
        with contextlib.redirect_stdout(io.StringIO()):
            layout.save()
        text = drawing.assembly(self.board, folder)
        self.assertIn("Wrote smoke-assembly-bottom.pdf", text)
        self.assertIn("mirrored, as seen from below", text)


if __name__ == "__main__":
    unittest.main()
