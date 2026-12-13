"""Box-shaped 3D bodies for footprints whose model KiCad cannot find.

KiCad 10's VRML reader did not place ``Box`` primitives as VRML defines
them, so the body is written as explicit faces (``IndexedFaceSet``), in
VRML's unit for KiCad models, 0.1 inch.
"""

from __future__ import annotations

from typing import TYPE_CHECKING

if TYPE_CHECKING:
    from .layout import Layout

UNIT_MM = 2.54  # one VRML unit of a KiCad model


def box_wrl(size: tuple[float, float], height: float, standoff: float = 0.0,
            offset: tuple[float, float] = (0.0, 0.0)) -> str:
    """Return a VRML box of ``size`` (x, y) and ``height`` in mm, ``standoff`` above the board, centred at ``offset``.

    ``offset`` is in footprint coordinates, y downwards; VRML's y points up.
    """
    (sx, sy), (cx, cy) = size, offset
    xs = (cx - sx / 2, cx + sx / 2)
    ys = (-cy - sy / 2, -cy + sy / 2)
    zs = (standoff, standoff + height)
    points = [(x / UNIT_MM, y / UNIT_MM, z / UNIT_MM) for z in zs for y in ys for x in xs]
    faces = [(0, 2, 3, 1), (4, 5, 7, 6), (0, 1, 5, 4), (2, 6, 7, 3), (0, 4, 6, 2), (1, 3, 7, 5)]
    coords = ", ".join(f"{x:.4f} {y:.4f} {z:.4f}" for x, y, z in points)
    index = ", ".join(", ".join(map(str, face)) + ", -1" for face in faces)
    return ("#VRML V2.0 utf8\nShape {\n  appearance Appearance { material Material { diffuseColor 0.25 0.25 0.28 } }\n"
            f"  geometry IndexedFaceSet {{\n    coord Coordinate {{ point [ {coords} ] }}\n"
            f"    coordIndex [ {index} ]\n  }}\n}}\n")


def box_model(layout: Layout, footprint: str, size: tuple[float, float], height: float, standoff: float = 0.0,
              offset: tuple[float, float] = (0.0, 0.0)) -> list[str]:
    """Give every part with a footprint a box body where KiCad finds no model; return their references.

    ``footprint`` is the footprint's name, such as ``QFN-60-1EP_7x7mm_P0.4mm``,
    or its ``Library:Name``. The body is written to ``<board>.3dshapes`` beside
    the board and named ``${KIPRJMOD}/<board>.3dshapes/<name>.wrl``. A part
    whose model KiCad finds keeps it. Take the size, height and standoff
    from the datasheet's package drawing; a guessed height defeats the
    clearance check the model is for.
    """
    from pcblint.kicad_backend import model_state, model_variables

    kicad, board = layout._kicad, layout._board  # the helper's own board
    if min(*size, height) <= 0:
        raise ValueError("a box body needs a positive size and height")
    name = footprint.partition(":")[2] or footprint
    major = str(kicad.Version()).split(".", 1)[0]
    variables = model_variables(layout.path, major)
    folder = layout.path.with_name(f"{layout.path.stem}.3dshapes")
    changed = []
    for fp in board.GetFootprints():
        lib_id = str(fp.GetFPID().GetUniStringLibId())
        if name not in (lib_id, str(fp.GetFPID().GetLibItemName())) and footprint != lib_id:
            continue
        shown = [m for m in fp.Models() if m.m_Show]
        if shown and any(model_state(str(m.m_Filename), variables, layout.path.parent) == "found" for m in shown):
            continue
        folder.mkdir(exist_ok=True)
        (folder / f"{name}.wrl").write_text(box_wrl(size, height, standoff, offset), encoding="utf-8")
        fp.Models().clear()
        model = kicad.FP_3DMODEL()
        model.m_Filename = f"${{KIPRJMOD}}/{folder.name}/{name}.wrl"
        fp.Models().push_back(model)
        changed.append(str(fp.GetReference()))
    if not changed and not any(name in (str(fp.GetFPID().GetLibItemName()), str(fp.GetFPID().GetUniStringLibId()))
                               for fp in board.GetFootprints()):
        raise ValueError(f"no part on the board has the footprint {footprint!r}")
    return sorted(changed)
