"""The assembly drawing: every part's outline and reference, top and bottom, as PDF files from ``kicad-cli``.

The silkscreen shows the designators that fit beside their parts; the
assembly drawing shows all of them, on the fabrication layers, so that a
designator left off the board can still be found. The bottom is mirrored,
as seen from below. The board is never written.
"""

from __future__ import annotations

from pathlib import Path
import subprocess

from .layout import Layout

# Pads sketched, values left out (the bill of materials has them), parts not fitted crossed out, no drill marks.
# No border or title block: at the scale that fills the page, the title block covers a corner of the board.
OPTIONS = ("--sketch-pads-on-fab-layers", "--exclude-value", "--crossout-DNP-footprints-on-fab-layers",
           "--scale", "0", "--black-and-white", "--drill-shape-opt", "0", "--mode-single")


def assembly(board: str | Path, folder: str | Path, cli: Path | None = None) -> str:
    """Write the assembly drawing of a board into a folder and return what was written.

    ``<board>-assembly-top.pdf`` shows the front fabrication layer with the
    outline; ``<board>-assembly-bottom.pdf`` the back, mirrored, and only
    when parts sit on the back.

    Raises
    ------
    RuntimeError
        If ``kicad-cli`` fails.
    """
    from pcblint.drc import find_kicad_cli

    board = Path(board)
    layout = Layout(board)
    executable = cli or find_kicad_cli()
    folder = Path(folder)
    folder.mkdir(parents=True, exist_ok=True)
    back = [part.key for part in layout.parts() if part.side == "back" and part.pads]
    written = []
    for side, layers, mirrored in (("top", "F.Fab,Edge.Cuts", False), ("bottom", "B.Fab,Edge.Cuts", True)):
        if side == "bottom" and not back:
            continue
        out = folder / f"{board.stem}-assembly-{side}.pdf"
        command = [str(executable), "pcb", "export", "pdf", "--layers", layers, *OPTIONS,
                   *(["--mirror"] if mirrored else []), "-o", str(out), str(board)]
        done = subprocess.run(command, capture_output=True, text=True, check=False)
        if done.returncode != 0 or not out.is_file():
            raise RuntimeError(f"kicad-cli could not plot the {side} assembly drawing: "
                               f"{(done.stderr or done.stdout).strip()[-300:]}")
        written.append(out)
    lines = [f"Wrote {out.name}" for out in written]
    lines.append(f"Parts on the back: {len(back)}" + ("; the bottom drawing is mirrored, as seen from below" if back else ""))
    return "\n".join(lines)
