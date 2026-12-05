"""Load a board through KiCad's ``pcbnew`` module into the plain model.

This is the only module that touches the KiCad API. Porting the linter to
another backend, such as KiCad's IPC API, means replacing ``load_board``.
"""

from __future__ import annotations

from pathlib import Path
from typing import Any

from .model import Board, Footprint, Pad, Point, Rect, Text, Track, Via

MIN_KICAD = 10


def check_version(version: str) -> None:
    """Raise RuntimeError unless ``version``, such as ``"10.0.7"``, is KiCad 10 or later.

    Older ``pcbnew`` modules lack functions the backend calls. Boards saved
    by older KiCad versions load in KiCad 10, so only the interpreter matters.
    """
    major = version.split(".", 1)[0]
    if not major.isdigit() or int(major) < MIN_KICAD:
        raise RuntimeError(
            f"pcbnew {version} found; the linter needs KiCad {MIN_KICAD} or later. Run it with KiCad "
            f'{MIN_KICAD}\'s bundled Python, such as "C:/Program Files/KiCad/{MIN_KICAD}.0/bin/python.exe"')


def _mm(value: Any) -> float:
    """Convert KiCad internal units (nanometres) to millimetres."""
    return float(value) / 1e6


def _rect(box: Any) -> Rect:
    """Convert a KiCad box to an (xmin, ymin, xmax, ymax) rectangle in mm."""
    return (_mm(box.GetLeft()), _mm(box.GetTop()), _mm(box.GetRight()), _mm(box.GetBottom()))


def load_board(path: Path, refill: bool = True) -> Board:
    """Load a board, converting to millimetres.

    With ``refill``, zones are refilled in memory first, so zone-dependent
    rules see current copper. The board file is never written.
    """
    import pcbnew  # type: ignore[import-not-found]

    check_version(str(pcbnew.Version()))
    if not path.is_file():
        raise FileNotFoundError(f"board file not found: {path}")
    board = pcbnew.LoadBoard(str(path))
    if refill:
        pcbnew.ZONE_FILLER(board).Fill(board.Zones())
    board.BuildConnectivity()
    unrouted = int(board.GetConnectivity().GetUnconnectedCount(False))
    layer_ids = list(board.GetEnabledLayers().CuStack())
    layer_name = {lid: str(board.GetLayerName(lid)) for lid in layer_ids}

    zones = [z for z in board.Zones() if not z.GetIsRuleArea() and not z.IsTeardropArea()]
    fills: dict[str, list[tuple[str, Any, Any, Any]]] = {}
    for zone in zones:
        for lid in layer_ids:
            if zone.IsOnLayer(lid):
                polys = zone.GetFilledPolysList(lid)
                if polys.OutlineCount():
                    fills.setdefault(layer_name[lid], []).append((str(zone.GetNetname()), polys.BBox(), polys, zone))

    def point(x: float, y: float) -> Any:
        return pcbnew.VECTOR2I(round(x * 1e6), round(y * 1e6))

    def copper_at(layer: str, x: float, y: float) -> str | None:
        pt = point(x, y)
        for net, box, polys, _ in fills.get(layer, []):
            if box.Contains(pt) and polys.Contains(pt):
                return net
        return None

    inherited = pcbnew.ZONE_CONNECTION_INHERITED

    def pour(pad: Any, fp: Any, layers: list[str]) -> str:
        override = pad.GetLocalZoneConnection()
        if override == inherited:
            override = fp.GetLocalZoneConnection()
        pt, net = pad.GetPosition(), str(pad.GetNetname())
        smd = pad.GetAttribute() == pcbnew.PAD_ATTRIB_SMD
        for layer in layers:
            for zone_net, _, polys, zone in fills.get(layer, []):
                if zone_net != net or not zone.Outline().Contains(pt):
                    continue
                mode = zone.GetPadConnection() if override == inherited else override
                if mode == pcbnew.ZONE_CONNECTION_FULL or (mode == pcbnew.ZONE_CONNECTION_THT_THERMAL and smd):
                    if polys.Contains(pt):
                        return "solid"
                elif mode in (pcbnew.ZONE_CONNECTION_THERMAL, pcbnew.ZONE_CONNECTION_THT_THERMAL):
                    return "thermal"
        return ""

    netclasses: dict[str, str] = {}
    footprints = []
    for fp in board.GetFootprints():
        ref = str(fp.GetReference())
        if ref.startswith("#"):
            continue
        side = "B" if fp.IsFlipped() else "F"
        courtyard = fp.GetCourtyard(pcbnew.B_CrtYd if side == "B" else pcbnew.F_CrtYd)
        box = courtyard.BBox() if courtyard.OutlineCount() else fp.GetBoundingBox(False, False)
        pads = []
        for pad in fp.Pads():
            layers = [layer_name[lid] for lid in pad.GetLayerSet().CuStack() if lid in layer_name]
            net = str(pad.GetNetname())
            netclasses.setdefault(net, str(pad.GetNetClassName()))
            pads.append(Pad(
                str(pad.GetNumber()), net, _mm(pad.GetPosition().x), _mm(pad.GetPosition().y),
                _rect(pad.GetBoundingBox()), frozenset(layers), pour(pad, fp, layers), str(pad.GetPinType()),
            ))
        fields = {str(f.GetName()).lower(): str(f.GetText()) for f in fp.GetFields()}
        label = fp.Reference()
        text = Text(str(label.GetLayerName()), bool(label.IsVisible()), _rect(label.GetEffectiveTextShape().BBox()))
        group = fp.GetParentGroup()
        footprints.append(Footprint(
            ref, str(fp.GetFPID().GetLibItemName()), _mm(fp.GetPosition().x), _mm(fp.GetPosition().y),
            float(fp.GetOrientationDegrees()) % 360, side, str(fp.GetSheetname()), _rect(box), tuple(pads),
            str(fp.GetValue()), text, not fp.IsExcludedFromBOM(), fields.get("pcblint", ""),
            str(group.GetName()) if group is not None else "",
        ))

    tracks, vias = [], []
    for item in board.GetTracks():
        net = str(item.GetNetname())
        netclasses.setdefault(net, str(item.GetNetClassName()))
        if item.GetClass() == "PCB_VIA":
            vias.append(Via(net, _mm(item.GetPosition().x), _mm(item.GetPosition().y), _mm(item.GetWidth(pcbnew.F_Cu))))
        else:
            start, end = item.GetStart(), item.GetEnd()
            tracks.append(Track(net, str(item.GetLayerName()), _mm(start.x), _mm(start.y), _mm(end.x), _mm(end.y),
                                _mm(item.GetWidth()), _mm(item.GetLength())))

    silk: dict[str, list[Rect]] = {}
    for item in board.GetDrawings():
        layer = str(item.GetLayerName())
        if not layer.endswith("Silkscreen"):
            continue
        if item.GetClass() == "PCB_SHAPE" and item.GetShape() in (pcbnew.SHAPE_T_RECT, pcbnew.SHAPE_T_SEGMENT):
            half = _mm(item.GetWidth()) / 2
            (x0, y0), (x1, y1) = ((_mm(p.x), _mm(p.y)) for p in (item.GetStart(), item.GetEnd()))
            if item.GetShape() == pcbnew.SHAPE_T_SEGMENT:
                edges = [(x0, y0, x1, y1)]
            else:
                edges = [(x0, y0, x1, y0), (x1, y0, x1, y1), (x1, y1, x0, y1), (x0, y1, x0, y0)]
            silk.setdefault(layer, []).extend(
                (min(a, c) - half, min(b, d) - half, max(a, c) + half, max(b, d) + half) for a, b, c, d in edges)
        else:
            silk.setdefault(layer, []).append(_rect(item.GetBoundingBox()))

    # KiCad reports failure both without Edge.Cuts and with an outline that is not closed. In the second
    # case it returns a box around the Edge.Cuts items, which its 3D view uses too, so keep that box.
    has_edges = any(item.GetLayer() == pcbnew.Edge_Cuts for item in board.GetDrawings()) or any(
        item.GetLayer() == pcbnew.Edge_Cuts for fp in board.GetFootprints() for item in fp.GraphicalItems())
    shape = pcbnew.SHAPE_POLY_SET()
    closed = bool(board.GetBoardPolygonOutlines(shape, True))
    outline: list[tuple[Point, ...]] = []
    if has_edges:
        for i in range(shape.OutlineCount()):
            chain = shape.Outline(i)
            outline.append(tuple((_mm(chain.CPoint(j).x), _mm(chain.CPoint(j).y)) for j in range(chain.PointCount())))

    return Board(
        tuple(footprints), tuple(tracks), tuple(vias),
        frozenset(str(z.GetNetname()) for z in zones if z.GetNetname()),
        tuple(layer_name[lid] for lid in layer_ids), tuple(outline), netclasses, copper_at,
        {layer: tuple(rects) for layer, rects in silk.items()}, unrouted, outline_closed=closed or not has_edges,
    )
