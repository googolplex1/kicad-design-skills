"""Sample linter findings from the corpus, draw views of each, and build a page to label them.

Run it with a Python that has PyMuPDF (``fitz``), from the repository root,
after tools/lint_corpus.py has written a routing-stage snapshot::

    python tools/label_findings.py build
    python tools/label_findings.py table

``build`` samples 15 findings for each of the ten rules with the most
findings, spread over the boards, and keeps that sample on later runs so
that labels stay attached to their findings. For each finding it draws:

- ``render``: KiCad's 3D render (``kicad-cli pcb render``), seen from the
  finding's side, when the render can be matched to the board outline;
- ``assembly``: the copper, fab, courtyard and silkscreen layers of that side;
- ``copper``: the copper layers the finding names, others dimmed;
- ``context``: the assembly layers over an area three times as wide;
- ``render-other`` and ``assembly-other``: the render and assembly layers of
  the other side, for rules whose findings span both sides (PL006: a
  capacitor on one side decoupling an IC on the other). They are centred
  between the finding and the part it names on that side, wide enough to
  show both, with a ring drawn at the finding.

Every view is centred on the finding. The views, a contact sheet per rule
and view for pre-labelling, and the page ``index.html`` go to
``CORPUS/labels``, which Git ignores. Rerunning ``build`` redraws only
missing views and embeds ``prelabels.json`` when it exists.

``table`` reads the labels exported from the page and prints the precision
table and the default severity each rule earns. Only the findings that are
warnings count, findings labelled unsure count as unlabelled, and findings
the latest snapshot no longer has (the rule was changed since labelling)
(matched by board, rule, position and subjects) are listed apart: a rule
stays a warning when at least 12 in 15 (80 %) of its labelled warning
findings are real or style. Info findings are tallied beside them, as
candidates for removal.
"""

from __future__ import annotations

import argparse
from collections import Counter
from collections.abc import Iterable, Sequence
from dataclasses import asdict, dataclass, field
import json
import math
from pathlib import Path
import random
import re
import shutil
import subprocess
import sys
from typing import Any

import fitz  # type: ignore[import-untyped]

REPO = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(REPO / "kicad-pcb/scripts"))

from pcblint.drc import find_kicad_cli
from pcblint.rules import RULES

RULE_COUNT = 10
PER_RULE = 15
BAR = 12
SEED = 20261203
PIXELS = 480
CELL = 300
COLUMNS = 5
NEAR_MM = {"MK001": 8.0, "MK002": 8.0, "RT003": 6.0, "MF001": 6.0, "PW001": 6.0, "RT005": 8.0, "PL006": 12.0}
DEFAULT_NEAR_MM = 10.0
CONTEXT_FACTOR = 3.0
RENDER_PPM = 30.0
MAX_RENDER = 6000
PT_PER_MM = 72 / 25.4
BACKGROUND = "#001023"
LABELS = ("real", "style", "not real", "unsure")
VIEWS = ("render", "assembly", "copper", "context")
OTHER_SIDE_VIEWS = ("render-other", "assembly-other")
OTHER_SIDE_RULES = frozenset({"PL006"})
COPPER = re.compile(r"\b(?:F|B|In\d+)\.Cu\b")
WINDOWS_CLI = Path("C:/Program Files/KiCad/10.0/bin/kicad-cli.exe")


@dataclass
class Item:
    """One sampled finding and the files of its views, relative to the labels folder."""

    id: str
    rule: str
    title: str
    category: str
    severity: str
    board: str
    subjects: list[str]
    message: str
    x: float
    y: float
    side: str
    copper: list[str]
    near_mm: float
    views: dict[str, str] = field(default_factory=dict)


@dataclass(frozen=True)
class Calibration:
    """Where a board's outline box lies in its 3D render, in pixels per mm and offsets.

    The bottom render is seen from below, so x runs from the outline's right
    edge to its left.
    """

    path: Path
    width: int
    height: int
    scale: float
    left: float
    top: float
    outline: tuple[float, float, float, float]
    mirrored: bool

    def to_pixels(self, x: float, y: float) -> tuple[float, float]:
        """Return the render pixel of a board point in mm."""
        x0, y0, x1, _ = self.outline
        dx = (x1 - x) if self.mirrored else (x - x0)
        return self.left + dx * self.scale, self.top + (y - y0) * self.scale


def kicad_cli() -> Path:
    """Return ``kicad-cli`` as the linter finds it, or at KiCad 10's default Windows location."""
    try:
        return find_kicad_cli()
    except FileNotFoundError:
        if WINDOWS_CLI.is_file():
            return WINDOWS_CLI
        raise


def latest_snapshot(corpus: Path) -> dict[str, Any]:
    """Return the newest routing-stage snapshot of tools/lint_corpus.py.

    Raises
    ------
    FileNotFoundError
        If the corpus has no routing-stage snapshot yet.
    """
    paths = sorted((corpus / "corpus-runs").glob("*-routing.json"))
    if not paths:
        raise FileNotFoundError(f"no routing-stage snapshot in {corpus / 'corpus-runs'}; run tools/lint_corpus.py")
    data: dict[str, Any] = json.loads(paths[-1].read_text(encoding="utf-8"))
    return data


def draw_sample(snapshot: dict[str, Any]) -> list[Item]:
    """Return 15 findings for each of the ten rules with the most findings, taken from the boards in turn.

    A finding that repeats one already picked, with the same parts, message
    and position, is skipped: variants of one design share their findings.
    """
    by_rule: dict[str, dict[str, list[dict[str, Any]]]] = {}
    for board, entry in snapshot["boards"].items():
        for finding in entry.get("findings", []):
            by_rule.setdefault(finding["rule"], {}).setdefault(board, []).append(finding)
    totals = {rule: sum(len(f) for f in boards.values()) for rule, boards in by_rule.items()}
    top = sorted(totals, key=lambda rule: (-totals[rule], rule))[:RULE_COUNT]
    rng = random.Random(SEED)
    items: list[Item] = []
    for rule in sorted(top):
        groups = {board: rng.sample(found, len(found)) for board, found in sorted(by_rule[rule].items())}
        order = sorted(groups)
        rng.shuffle(order)
        picked: list[tuple[str, dict[str, Any]]] = []
        seen: set[tuple[Any, ...]] = set()
        while len(picked) < PER_RULE and any(groups.values()):
            for board in order:
                while groups[board] and len(picked) < PER_RULE:
                    finding = groups[board].pop()
                    key = (tuple(finding["subjects"]), finding["message"], round(finding["x"], 1), round(finding["y"], 1))
                    if key not in seen:
                        seen.add(key)
                        picked.append((board, finding))
                        break
        for number, (board, finding) in enumerate(picked, 1):
            bottom = set(snapshot["boards"][board].get("bottom", []))
            side = "B" if finding["subjects"] and finding["subjects"][0] in bottom else "F"
            items.append(Item(
                f"{rule}-{number:02d}", rule, RULES[rule].title, RULES[rule].category, finding["severity"], board,
                list(finding["subjects"]), finding["message"], finding["x"], finding["y"], side,
                list(dict.fromkeys(COPPER.findall(finding["message"]))), NEAR_MM.get(rule, DEFAULT_NEAR_MM),
            ))
    return items


Stack = list[tuple[str, str, float]]


def views_for(item: Item) -> tuple[str, ...]:
    """Return the views drawn for a finding: the other side's too when its rule spans both sides."""
    return VIEWS + OTHER_SIDE_VIEWS if item.rule in OTHER_SIDE_RULES else VIEWS


def view_side(item: Item, view: str) -> str:
    """Return the board side a view shows: the finding's, or the other one for an ``-other`` view."""
    if view.endswith("-other"):
        return "B" if item.side == "F" else "F"
    return item.side


def view_frame(item: Item, view: str, entry: dict[str, Any]) -> tuple[float, float, float]:
    """Return a view's centre and width in mm.

    An ``-other`` view is centred between the finding and the first part it
    names on the other side, such as PL006's IC, and is wide enough to show
    both. Without that part's position it is centred on the finding.
    """
    size = item.near_mm * (CONTEXT_FACTOR if view == "context" else 1.0)
    if not view.endswith("-other"):
        return item.x, item.y, size
    places: dict[str, list[float]] = entry.get("places", {})
    bottom = set(entry.get("bottom", []))
    side = view_side(item, view)
    for ref in item.subjects:
        if ref in places and ("B" if ref in bottom else "F") == side:
            x, y = places[ref]
            return (item.x + x) / 2, (item.y + y) / 2, max(size, math.dist((item.x, item.y), (x, y)) + 8)
    return item.x, item.y, size


def copper_stack(item: Item) -> Stack:
    """Return the copper view's drawings, bottom first, as (source, layer, opacity).

    Source ``full`` is the board as saved; ``bare`` is a copy without zone
    fills, so tracks and pads stand out from the faint pours. The layers the
    finding names, or its side's copper, lie on top; other outer layers are
    dimmed.
    """
    named = item.copper or [f"{item.side}.Cu"]
    others = [layer for layer in ("F.Cu", "B.Cu") if layer not in named]
    stack: Stack = []
    for layer in others:
        stack += [("full", layer, 0.12), ("bare", layer, 0.4)]
    for layer in named:
        stack += [("full", layer, 0.3), ("bare", layer, 0.9)]
    return [*stack, ("full", "Edge.Cuts", 1.0)]


def assembly_stack(side: str) -> Stack:
    """Return the assembly view's drawings of one side, bottom first, as (source, layer, opacity)."""
    layers = [(f"{side}.Cu", 0.55), (f"{side}.Fab", 1.0), (f"{side}.Courtyard", 1.0), (f"{side}.Silkscreen", 1.0),
              ("Edge.Cuts", 1.0)]
    return [("full", layer, opacity) for layer, opacity in layers]


def without_fills(text: str) -> str:
    """Return a board file's text without its zone fills.

    Raises
    ------
    ValueError
        If a ``filled_polygon`` expression is not closed.
    """
    parts: list[str] = []
    pos = 0
    parens = re.compile(r"[()]")
    while (start := text.find("(filled_polygon", pos)) >= 0:
        parts.append(text[pos:start])
        depth = 0
        for match in parens.finditer(text, start):
            depth += 1 if match.group() == "(" else -1
            if depth == 0:
                pos = match.end()
                break
        else:
            raise ValueError("a filled_polygon expression is not closed")
    parts.append(text[pos:])
    return "".join(parts)


def run(args: Sequence[str | Path]) -> None:
    """Run a ``kicad-cli`` command and raise with its output when it fails."""
    done = subprocess.run([str(a) for a in args], capture_output=True, text=True, encoding="utf-8", errors="replace",
                          check=False)
    if done.returncode != 0:
        raise RuntimeError(f"{' '.join(map(str, args[:3]))} failed: {(done.stderr or done.stdout).strip()[-400:]}")


def alpha_box(path: Path) -> tuple[int, int, int, int, int, int]:
    """Return the image size and the box of its opaque pixels: width, height, x0, x1, y0, y1."""
    pix = fitz.Pixmap(str(path))
    width, height, n = int(pix.width), int(pix.height), int(pix.n)
    alpha = bytes(pix.samples)[n - 1::n]
    opaque = re.compile(rb"[\x81-\xff]")
    rows = [y for y in range(height) if opaque.search(alpha, y * width, (y + 1) * width)]
    if not rows:
        raise RuntimeError(f"{path} has no opaque pixels")
    lefts, rights = [], []
    for y in rows:
        line = alpha[y * width:(y + 1) * width]
        first = opaque.search(line)
        last = opaque.search(line[::-1])
        if first and last:
            lefts.append(first.start())
            rights.append(width - 1 - last.start())
    return width, height, min(lefts), max(rights), rows[0], rows[-1]


def render_board(cli: Path, board: Path, side: str, outline: Sequence[float] | None, out: Path) -> Calibration | None:
    """Render one side of a board and match it to the outline; return None when they do not match within 1 %.

    A part that reaches past the board edge makes the opaque box larger
    than the outline on one axis, so its two scales differ.
    """
    if outline is None:
        return None
    x0, y0, x1, y1 = (float(v) for v in outline)
    if not out.is_file():
        size = min(MAX_RENDER, int(max(x1 - x0, y1 - y0) * RENDER_PPM) + 64)
        run([cli, "pcb", "render", "--side", "top" if side == "F" else "bottom", "--background", "transparent",
             "-w", str(size), "-h", str(size), "-o", out, board])
    width, height, px0, px1, py0, py1 = alpha_box(out)
    sx, sy = (px1 - px0 + 1) / (x1 - x0), (py1 - py0 + 1) / (y1 - y0)
    if abs(sx - sy) > 0.01 * max(sx, sy):
        return None
    return Calibration(out, width, height, (sx + sy) / 2, px0, py0, (x0, y0, x1, y1), side == "B")


def layer_body(path: Path) -> str:
    """Return the drawing inside one layer's SVG file, without its root element, title and description."""
    text = path.read_text(encoding="utf-8")
    root = re.search(r"<svg\b[^>]*>", text)
    if root is None:
        raise RuntimeError(f"{path} is not an SVG file")
    body = text[root.end():text.rfind("</svg>")]
    return re.sub(r"<title>.*?</title>|<desc>.*?</desc>", "", body, flags=re.DOTALL)


def compose(bodies: Iterable[tuple[str, float]], box: tuple[float, float, float, float]) -> Any:
    """Return a PyMuPDF document of layer drawings stacked over a dark background, in board mm."""
    x0, y0, x1, y1 = box
    w, h = x1 - x0, y1 - y0
    parts = [(f'<svg xmlns="http://www.w3.org/2000/svg" xmlns:xlink="http://www.w3.org/1999/xlink" '
              'xmlns:inkscape="http://www.inkscape.org/namespaces/inkscape" '
              f'width="{w:.4f}mm" height="{h:.4f}mm" viewBox="{x0:.4f} {y0:.4f} {w:.4f} {h:.4f}">'),
             f'<rect x="{x0:.4f}" y="{y0:.4f}" width="{w:.4f}" height="{h:.4f}" fill="{BACKGROUND}"/>']
    parts += [f'<g opacity="{opacity}">{body}</g>' for body, opacity in bodies]
    parts.append("</svg>")
    return fitz.open(stream="".join(parts).encode("utf-8"), filetype="svg")


def save_crop(page: Any, clip: Any, out: Path, ring: tuple[float, float] | None = None) -> None:
    """Rasterise a clip of a page to a square PNG of ``PIXELS`` pixels.

    ``ring`` draws a ring at a point of the page, for views not centred on
    the finding.
    """
    zoom = PIXELS / clip.width
    pixmap = page.get_pixmap(matrix=fitz.Matrix(zoom, zoom), clip=clip)
    if ring is None:
        pixmap.save(str(out))
        return
    canvas = fitz.open().new_page(width=pixmap.width, height=pixmap.height)
    canvas.insert_image(canvas.rect, pixmap=pixmap)
    centre = fitz.Point((ring[0] - clip.x0) * zoom, (ring[1] - clip.y0) * zoom)
    canvas.draw_circle(centre, 13, color=(0, 1, 1), width=2)
    canvas.get_pixmap().save(str(out))


def draw_board(cli: Path, corpus: Path, labels: Path, board: str, entry: dict[str, Any], items: list[Item]) -> None:
    """Draw every missing view of one board's sampled findings."""
    slug = re.sub(r"[^A-Za-z0-9]+", "_", board.removesuffix(".kicad_pcb")).strip("_")
    work = labels / "work" / slug
    crops = labels / "crops"
    work.mkdir(parents=True, exist_ok=True)
    crops.mkdir(parents=True, exist_ok=True)
    wanted = [(item, view) for item in items for view in views_for(item)
              if not (crops / f"{item.id}-{view}.png").is_file()]
    for item in items:
        item.views = {view: f"crops/{item.id}-{view}.png" for view in views_for(item)
                      if (crops / f"{item.id}-{view}.png").is_file()}
    if not wanted:
        return
    path = corpus / board
    stem = path.stem
    folders = {"full": work, "bare": work / "bare"}
    sides = {view_side(item, view) for item, view in wanted}
    used = {(source, layer) for item in items for source, layer, _ in copper_stack(item)}
    used |= {(source, layer) for side in sides for source, layer, _ in assembly_stack(side)}
    for source, folder in folders.items():
        layers = sorted(layer for src, layer in used if src == source)
        if not layers or all((folder / f"{stem}-{layer.replace('.', '_')}.svg").is_file() for layer in layers):
            continue
        board_file = path
        if source == "bare":
            folder.mkdir(exist_ok=True)
            board_file = folder / path.name
            board_file.write_text(without_fills(path.read_text(encoding="utf-8")), encoding="utf-8")
        run([cli, "pcb", "export", "svg", "--mode-multi", "--page-size-mode", "1", "--exclude-drawing-sheet",
             "--layers", ",".join(layers), "-o", folder, board_file])
    bodies = {(source, layer): layer_body(folders[source] / f"{stem}-{layer.replace('.', '_')}.svg")
              for source, layer in used}
    frames = [view_frame(item, view, entry) for item in items for view in views_for(item)]
    box = (min(x - size / 2 for x, _, size in frames) - 1, min(y - size / 2 for _, y, size in frames) - 1,
           max(x + size / 2 for x, _, size in frames) + 1, max(y + size / 2 for _, y, size in frames) + 1)
    stacks: dict[tuple[tuple[str, str, float], ...], Any] = {}

    def page_for(stack: Stack) -> Any:
        key = tuple(stack)
        if key not in stacks:
            stacks[key] = compose(((bodies[(source, layer)], opacity) for source, layer, opacity in stack), box)
        return stacks[key][0]

    renders = {side: render_board(cli, path, side, entry.get("outline"), work / f"render-{side}.png")
               for side in sorted(sides)}
    render_pages: dict[str, Any] = {}
    for item, view in wanted:
        out = crops / f"{item.id}-{view}.png"
        side = view_side(item, view)
        x, y, size = view_frame(item, view, entry)
        moved = (x, y) != (item.x, item.y)
        if view.startswith("render"):
            calibration = renders[side]
            if calibration is None:
                continue
            if side not in render_pages:
                doc = fitz.open()
                page = doc.new_page(width=calibration.width, height=calibration.height)
                page.draw_rect(page.rect, color=None, fill=tuple(int(BACKGROUND[i:i + 2], 16) / 255 for i in (1, 3, 5)))
                page.insert_image(page.rect, filename=str(calibration.path))
                render_pages[side] = page
            cx, cy = calibration.to_pixels(x, y)
            r = size / 2 * calibration.scale
            ring = calibration.to_pixels(item.x, item.y) if moved else None
            save_crop(render_pages[side], fitz.Rect(cx - r, cy - r, cx + r, cy + r), out, ring)
        else:
            stack = copper_stack(item) if view == "copper" else assembly_stack(side)
            r = size / 2
            clip = fitz.Rect((x - r - box[0]) * PT_PER_MM, (y - r - box[1]) * PT_PER_MM,
                             (x + r - box[0]) * PT_PER_MM, (y + r - box[1]) * PT_PER_MM)
            ring = ((item.x - box[0]) * PT_PER_MM, (item.y - box[1]) * PT_PER_MM) if moved else None
            save_crop(page_for(stack), clip, out, ring)
        item.views[view] = f"crops/{item.id}-{view}.png"


def contact_sheets(labels: Path, items: list[Item]) -> list[Path]:
    """Write one numbered sheet per rule and view, with a ring at each finding, for pre-labelling."""
    sheets = labels / "sheets"
    sheets.mkdir(exist_ok=True)
    written = []
    for rule in sorted({item.rule for item in items}):
        group = [item for item in items if item.rule == rule]
        for view in ("best", "copper", "context"):
            rows = math.ceil(len(group) / COLUMNS)
            doc = fitz.open()
            page = doc.new_page(width=COLUMNS * CELL, height=rows * CELL)
            page.draw_rect(page.rect, color=None, fill=(0, 0, 0))
            for n, item in enumerate(group):
                name = (item.views.get("render") or item.views.get("assembly")) if view == "best" else item.views.get(view)
                cell = fitz.Rect((n % COLUMNS) * CELL, (n // COLUMNS) * CELL, (n % COLUMNS + 1) * CELL,
                                 (n // COLUMNS + 1) * CELL)
                if name:
                    page.insert_image(cell + (2, 2, -2, -2), filename=str(labels / name))
                ring = CELL * (0.025 if view == "context" else 0.07)
                page.draw_circle(cell.tl + (CELL / 2, CELL / 2), ring, color=(0, 1, 1), width=2)
                tag = fitz.Rect(cell.x0 + 2, cell.y0 + 2, cell.x0 + 34, cell.y0 + 24)
                page.draw_rect(tag, color=None, fill=(0, 0, 0))
                page.insert_text(tag.bl + (4, -5), str(n + 1), fontsize=16, color=(1, 1, 1))
            out = sheets / f"{rule}-{view}.png"
            page.get_pixmap().save(str(out))
            written.append(out)
    return written


PAGE = """<!DOCTYPE html>
<html lang="en"><head><meta charset="utf-8"><title>pcblint: label sampled findings</title>
<style>
body{font:14px/1.45 system-ui,sans-serif;margin:0;background:#f3f3f1;color:#1b1b1b}
header{position:sticky;top:0;z-index:2;background:#fff;border-bottom:1px solid #ccc;padding:8px 16px}
header .row{display:flex;gap:14px;align-items:center;flex-wrap:wrap}
header p{margin:4px 0;max-width:1100px}
main{padding:4px 16px 40px}
h2{margin:26px 0 2px}
.stat{font-weight:600}.ok{color:#18794e}.low{color:#b42318}
.card{display:grid;grid-template-columns:auto minmax(320px,1fr);gap:14px;background:#fff;border:1px solid #ddd;
 border-left:6px solid #bbb;border-radius:6px;padding:10px;margin:10px 0}
.card.user{border-left-color:#18794e}
.crops{display:grid;grid-template-columns:repeat(2,230px);gap:6px}
.crop{position:relative;display:block;width:230px;height:230px;background:#001023;border-radius:3px;overflow:hidden}
.crop img{width:230px;height:230px;display:block}
.crop::after{content:"";position:absolute;left:50%;top:50%;width:26px;height:26px;margin:-13px 0 0 -13px;
 border:2px solid #0ff;border-radius:50%;pointer-events:none}
.crop.context::after{width:10px;height:10px;margin:-5px 0 0 -5px}
.crop.render-other::after,.crop.assembly-other::after{display:none}
.crop span{position:absolute;left:4px;bottom:4px;background:#000b;color:#fff;font-size:11px;padding:1px 5px;border-radius:2px}
.no-rings .crop::after{display:none}
.crop.missing{display:flex;align-items:center;justify-content:center;color:#9ab;font-size:12px;text-align:center}
.msg{font-family:ui-monospace,Consolas,monospace;font-size:13px;margin:6px 0}
.meta{color:#555;font-size:13px}
.pre{background:#eef2ff;border-radius:4px;padding:5px 8px;margin:8px 0}
.choices label{margin-right:14px;white-space:nowrap}
input.note{width:100%;box-sizing:border-box;margin-top:8px;padding:4px}
textarea{width:100%;height:120px;font:12px ui-monospace,Consolas,monospace}
</style></head><body>
<header>
 <div class="row"><strong>pcblint findings to label</strong>
  <label>Rule <select id="rule"><option value="">all</option></select></label>
  <label><input type="checkbox" id="rings" checked> rings at the finding</label>
  <button id="download">Download labels.json</button> <button id="copy">Copy labels as JSON</button>
  <span id="progress"></span></div>
 <p><b>real</b>: the finding is right and worth fixing, or worth a recorded reason, on this board.
 <b>style</b>: right, but only a matter of appearance or house style here; still worth a look.
 <b>not real</b>: the rule misread the board, or the layout is fine as it is.
 <b>unsure</b>: the views do not show enough to decide.
 A rule stays a warning if at least BAR in PER_RULE of its labelled warning findings are real or style.</p>
 <p>The pre-label is selected until you choose; your choices stay in this browser. When done, download
 <code>labels.json</code> and save it as <code>LABELS_DIR/labels.json</code>. Views are centred on the finding;
 the render and the bottom side are seen from that side, the other views from the top. Findings that span both
 sides, such as PL006, also show the render and assembly layers of the other side, centred between the finding
 and the part it names there, with a ring drawn at the finding. Click a view to open it.</p>
</header>
<main id="main"></main>
<script>
const ITEMS = ITEMS_JSON;
const PRE = PRE_JSON;
const KEY = "pcblint-labels-v1";
const CHOICES = LABELS_JSON;
const NAMES = {render: "3D render", assembly: "assembly", copper: "copper", context: "context, 3x",
  "render-other": "3D render, other side", "assembly-other": "assembly, other side"};
const OTHER_SIDE_RULES = OTHER_SIDE_RULES_JSON;
let saved = JSON.parse(localStorage.getItem(KEY) || "{}");
const esc = s => String(s).replace(/[&<>"]/g, c => ({"&": "&amp;", "<": "&lt;", ">": "&gt;", '"': "&quot;"}[c]));
function current(id) {
  if (saved[id] && saved[id].label) return {label: saved[id].label, source: "user", note: saved[id].note || ""};
  return {label: PRE[id] ? PRE[id].label : "", source: PRE[id] ? "pre" : "", note: (saved[id] || {}).note || ""};
}
function exportLabels() {
  const labels = {};
  for (const item of ITEMS) labels[item.id] = current(item.id);
  return JSON.stringify({version: 1, labels}, null, 1);
}
function stats() {
  let user = 0;
  const rules = {};
  for (const item of ITEMS) {
    const c = current(item.id);
    if (c.source === "user") user++;
    const r = rules[item.rule] || (rules[item.rule] = {n: 0, good: 0, open: 0});
    if (item.severity !== "warning") continue;
    if (!c.label || c.label === "unsure") { r.open++; continue; }
    r.n++;
    if (c.label === "real" || c.label === "style") r.good++;
  }
  document.getElementById("progress").textContent = `${user} of ${ITEMS.length} chosen by you`;
  for (const [rule, r] of Object.entries(rules)) {
    const el = document.getElementById("stat-" + rule);
    const warning = r.n > 0 && r.good * PER_RULE >= BAR * r.n;
    el.textContent = `warnings: ${r.good} of ${r.n} labelled real or style` + (r.open ? `, ${r.open} open` : "") +
      (warning ? ": stays a warning" : ": info");
    el.className = "stat " + (warning ? "ok" : "low");
  }
}
function choose(id, field, value) {
  saved[id] = Object.assign({}, saved[id] || {}, {[field]: value});
  if (field === "label") document.getElementById(id).classList.add("user");
  localStorage.setItem(KEY, JSON.stringify(saved));
  stats();
}
function build() {
  const main = document.getElementById("main");
  const select = document.getElementById("rule");
  let rule = null;
  for (const item of ITEMS) {
    if (item.rule !== rule) {
      rule = item.rule;
      main.insertAdjacentHTML("beforeend", `<h2 id="h-${rule}" data-rule="${rule}">${rule} ${esc(item.title)}</h2>
        <div class="meta" data-rule="${rule}">${item.category}, ${item.severity} today;
        <span id="stat-${rule}"></span></div>`);
      select.insertAdjacentHTML("beforeend", `<option>${rule}</option>`);
    }
    const c = current(item.id);
    const views = ["render", "assembly", "copper", "context"].concat(
      OTHER_SIDE_RULES.includes(item.rule) ? ["render-other", "assembly-other"] : []);
    const crops = views.map(v => item.views[v]
      ? `<a class="crop ${v}" href="${item.views[v]}" target="_blank"><img loading="lazy" src="${item.views[v]}" alt=""><span>${NAMES[v]}</span></a>`
      : `<div class="crop missing">${NAMES[v]}: not drawn</div>`).join("");
    const pre = PRE[item.id] ? `<div class="pre">Pre-label: <b>${esc(PRE[item.id].label)}</b>. ${esc(PRE[item.id].reason || "")}</div>` : "";
    const radios = CHOICES.map(l => `<label><input type="radio" name="${item.id}" value="${l}" ${c.label === l ? "checked" : ""}> ${l}</label>`).join("");
    main.insertAdjacentHTML("beforeend", `<div class="card ${c.source === "user" ? "user" : ""}" id="${item.id}" data-rule="${item.rule}">
      <div class="crops">${crops}</div>
      <div><div><b>${item.id}</b> <span class="meta">${esc(item.board)}, ${item.side === "B" ? "bottom" : "top"} side, at (${item.x.toFixed(2)}, ${item.y.toFixed(2)}) mm, view ${item.near_mm} mm wide</span></div>
      <div class="msg">${esc(item.message)}</div>${pre}
      <div class="choices">${radios}</div>
      <input class="note" placeholder="Note, optional" value="${esc(c.note)}"></div></div>`);
    const card = document.getElementById(item.id);
    card.querySelectorAll("input[type=radio]").forEach(r => r.addEventListener("change", () => choose(item.id, "label", r.value)));
    card.querySelector("input.note").addEventListener("change", e => choose(item.id, "note", e.target.value));
  }
  select.addEventListener("change", () => document.querySelectorAll("[data-rule]").forEach(
    el => el.style.display = !select.value || el.dataset.rule === select.value ? "" : "none"));
  document.getElementById("rings").addEventListener("change", e => document.body.classList.toggle("no-rings", !e.target.checked));
  document.getElementById("download").addEventListener("click", () => {
    const a = document.createElement("a");
    a.href = URL.createObjectURL(new Blob([exportLabels()], {type: "application/json"}));
    a.download = "labels.json";
    a.click();
  });
  document.getElementById("copy").addEventListener("click", () => navigator.clipboard.writeText(exportLabels()));
  stats();
}
const BAR = BAR_VALUE, PER_RULE = PER_RULE_VALUE;
build();
</script></body></html>
"""


def write_page(labels: Path, items: list[Item]) -> Path:
    """Write the labelling page with the sample and any pre-labels embedded."""
    pre_path = labels / "prelabels.json"
    pre = json.loads(pre_path.read_text(encoding="utf-8")) if pre_path.is_file() else {}

    def embed(value: Any) -> str:
        return json.dumps(value, ensure_ascii=False).replace("</", "<\\/")

    text = (PAGE.replace("BAR_VALUE", str(BAR)).replace("PER_RULE_VALUE", str(PER_RULE))
            .replace("BAR in PER_RULE", f"{BAR} in {PER_RULE}").replace("LABELS_DIR", labels.resolve().as_posix())
            .replace("LABELS_JSON", embed(list(LABELS))).replace("PRE_JSON", embed(pre))
            .replace("OTHER_SIDE_RULES_JSON", embed(sorted(OTHER_SIDE_RULES)))
            .replace("ITEMS_JSON", embed([asdict(i) for i in items])))
    page = labels / "index.html"
    page.write_text(text, encoding="utf-8")
    return page


def build(corpus: Path, resample: bool) -> int:
    """Sample findings (or reuse the sample), draw missing views and contact sheets, and write the page."""
    labels = corpus / "labels"
    labels.mkdir(exist_ok=True)
    sample_path = labels / "sample.json"
    snapshot = latest_snapshot(corpus)
    if sample_path.is_file() and not resample:
        items = [Item(**entry) for entry in json.loads(sample_path.read_text(encoding="utf-8"))]
    else:
        items = draw_sample(snapshot)
        for folder in ("crops", "sheets"):
            shutil.rmtree(labels / folder, ignore_errors=True)
    cli = kicad_cli()
    for board in sorted({item.board for item in items}):
        group = [item for item in items if item.board == board]
        print(f"{board}: {len(group)} findings", flush=True)
        draw_board(cli, corpus, labels, board, snapshot["boards"][board], group)
    sample_path.write_text(json.dumps([asdict(i) for i in items], indent=1), encoding="utf-8")
    sheets = contact_sheets(labels, items)
    page = write_page(labels, items)
    missing = sum(len(views_for(item)) - len(item.views) for item in items)
    print(f"{len(items)} findings, {missing} views not drawn, {len(sheets)} contact sheets; page {page}")
    return 0


def table(corpus: Path, labels_file: Path | None) -> int:
    """Print the precision table from exported labels and the default severity each rule earns."""
    labels = corpus / "labels"
    items = [Item(**entry) for entry in json.loads((labels / "sample.json").read_text(encoding="utf-8"))]
    data = json.loads((labels_file or labels / "labels.json").read_text(encoding="utf-8"))
    chosen: dict[str, dict[str, str]] = data["labels"]
    snapshot = latest_snapshot(corpus)
    produced = {(board, f["rule"], round(f["x"], 2), round(f["y"], 2), *f["subjects"])
                for board, entry in snapshot["boards"].items() for f in entry.get("findings", [])}
    current = [item for item in items
               if (item.board, item.rule, round(item.x, 2), round(item.y, 2), *item.subjects) in produced]
    print(f"Snapshot {snapshot.get('created', '?')} at commit {snapshot.get('commit', '?')}", end="\n\n")

    def count(group: list[Item], label: str) -> int:
        return sum(chosen.get(i.id, {}).get("label") == label for i in group)

    def good(group: list[Item]) -> int:
        return count(group, "real") + count(group, "style")

    print("| Rule | Title | Real | Style | Not real | Unsure | Real or style | Info findings real or style "
          "| Dropped since labelling: real or style | Default |")
    print("| --- | --- | ---: | ---: | ---: | ---: | ---: | ---: | ---: | --- |")
    for rule in sorted({item.rule for item in items}):
        warnings = [item for item in current if item.rule == rule and item.severity == "warning"]
        infos = [item for item in current if item.rule == rule and item.severity != "warning"]
        dropped = [item for item in items if item.rule == rule and item not in current]
        real, style, wrong, unsure = (count(warnings, label) for label in LABELS)
        decided = real + style + wrong
        default = "warning" if decided and (real + style) * PER_RULE >= BAR * decided else "info"
        info = f"{good(infos)} of {len(infos)}" if infos else "none sampled"
        gone = f"{good(dropped)} of {len(dropped)}" if dropped else "none"
        print(f"| {rule} | {RULES[rule].title} | {real} | {style} | {wrong} | {unsure} | "
              f"{real + style} of {decided} | {info} | {gone} | {default} |")
    sources = Counter(entry.get("source", "") for entry in chosen.values())
    print("\nLabels by source: " + ", ".join(f"{source or 'none'} {n}" for source, n in sorted(sources.items())))
    return 0


def main(argv: Sequence[str] | None = None) -> int:
    """Run ``build`` or ``table``."""
    parser = argparse.ArgumentParser(description="Sample corpus findings, draw them, and label them on a local page.")
    parser.add_argument("command", choices=("build", "table"))
    parser.add_argument("--corpus", type=Path, default=REPO / ".scratch", help="corpus folder (default: .scratch)")
    parser.add_argument("--resample", action="store_true", help="draw a new sample; labels of the old one no longer fit")
    parser.add_argument("--labels", type=Path, help="exported labels for table (default: CORPUS/labels/labels.json)")
    args = parser.parse_args(argv)
    try:
        return build(args.corpus, args.resample) if args.command == "build" else table(args.corpus, args.labels)
    except (OSError, ValueError, RuntimeError) as error:
        print(f"error: {error}", file=sys.stderr)
        return 2


if __name__ == "__main__":
    sys.exit(main())
