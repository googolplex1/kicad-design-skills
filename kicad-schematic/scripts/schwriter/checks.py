"""Have KiCad re-save, check, export and plot a schematic through ``kicad-cli``."""

from __future__ import annotations

from collections import Counter
import json
from pathlib import Path
import subprocess
import tempfile
from typing import Any
import xml.etree.ElementTree as ET

SHOWN = 15  # findings listed by name in a summary


def _run(cli: Path, *arguments: str) -> subprocess.CompletedProcess[str]:
    return subprocess.run([str(cli), *arguments], capture_output=True, text=True, check=False)


def resave(cli: Path, sheet: Path) -> None:
    """Have KiCad load and save one sheet file in its own format.

    Raises
    ------
    RuntimeError
        If KiCad cannot load or save it.
    """
    done = _run(cli, "sch", "upgrade", "--force", str(sheet))
    if done.returncode != 0:
        raise RuntimeError(f"KiCad could not re-save {sheet.name}: {(done.stderr or done.stdout).strip()[-400:]}")


def erc(cli: Path, root: Path) -> dict[str, Any]:
    """Return KiCad's ERC report of a project, run from its root sheet, as parsed JSON.

    Raises
    ------
    RuntimeError
        If ``kicad-cli`` writes no report.
    """
    with tempfile.TemporaryDirectory() as folder:
        report = Path(folder) / "erc.json"
        done = _run(cli, "sch", "erc", "--severity-all", "--format", "json", "-o", str(report), str(root))
        if not report.is_file():
            raise RuntimeError(f"KiCad's ERC failed on {root.name}: {(done.stderr or done.stdout).strip()[-400:]}")
        data: dict[str, Any] = json.loads(report.read_text(encoding="utf-8"))
        return data


def netlist(cli: Path, root: Path) -> ET.Element:
    """Return KiCad's XML netlist of a project, exported from its root sheet.

    Raises
    ------
    RuntimeError
        If ``kicad-cli`` writes no netlist.
    """
    with tempfile.TemporaryDirectory() as folder:
        out = Path(folder) / "netlist.xml"
        done = _run(cli, "sch", "export", "netlist", "--format", "kicadxml", "-o", str(out), str(root))
        if not out.is_file():
            raise RuntimeError(f"KiCad could not export the netlist of {root.name}: "
                               f"{(done.stderr or done.stdout).strip()[-400:]}")
        return ET.parse(out).getroot()


def node_nets(tree: ET.Element) -> dict[str, str]:
    """Return each pin of an XML netlist, as ``"U1.3"``, with the name of its net."""
    return {f"{node.get('ref')}.{node.get('pin')}": str(net.get("name"))
            for net in tree.iter("net") for node in net.iter("node")}


def nets(cli: Path, root: Path) -> dict[str, str]:
    """Return each pin of a project, as ``"U1.3"``, with the name of its net."""
    return node_nets(netlist(cli, root))


def summary(cli: Path, root: Path) -> str:
    """Return a short account of a project's ERC findings and its unconnected pins."""
    report = erc(cli, root)
    violations = [v for sheet in report.get("sheets", []) for v in sheet.get("violations", [])]
    counts = Counter((v.get("severity", "?"), v.get("type", "?")) for v in violations)
    lines = [f"ERC: {len(violations)} findings" + (": " + ", ".join(
        f"{n} {severity} {kind}" for (severity, kind), n in sorted(counts.items())) if counts else "")]
    for v in sorted(violations, key=lambda v: (v.get("severity") != "error", v.get("type", "")))[:SHOWN]:
        where = "; ".join(item.get("description", "") for item in v.get("items", []))
        lines.append(f"  {v.get('severity')} {v.get('type')}: {v.get('description')} ({where})")
    if len(violations) > SHOWN:
        lines.append(f"  and {len(violations) - SHOWN} more")
    tree = netlist(cli, root)
    loose = [(net.get("name"), node) for net in tree.iter("net") for node in net.iter("node")
             if str(net.get("name", "")).startswith("unconnected-")]
    marked = [node for _, node in loose if "no_connect" in str(node.get("pintype", ""))]
    lines.append(f"Netlist: {sum(1 for _ in tree.iter('comp'))} parts, {sum(1 for _ in tree.iter('net'))} nets; "
                 f"unconnected pins: {len(loose)}, of which marked as intentionally unused: {len(marked)}")
    for _, node in [(name, node) for name, node in loose if node not in marked][:SHOWN]:
        lines.append(f"  {node.get('ref')}.{node.get('pin')} ({node.get('pinfunction')}): unconnected, not marked")
    return "\n".join(lines)


def _parts(tree: ET.Element) -> dict[str, dict[str, str]]:
    """Return each part of an XML netlist with its symbol, value, footprint, fields and DNP mark."""
    found = {}
    for comp in tree.iter("comp"):
        source = comp.find("libsource")
        fields = {f"field {field.get('name')}": field.text or "" for field in comp.iter("field")
                  if field.get("name") not in ("Footprint", "Datasheet", "Description")}
        found[str(comp.get("ref"))] = {
            "symbol": f"{source.get('lib')}:{source.get('part')}" if source is not None else "",
            "value": comp.findtext("value") or "", "footprint": comp.findtext("footprint") or "",
            "dnp": "yes" if comp.find("property[@name='dnp']") is not None else "no", **fields}
    return found


def _groups(tree: ET.Element) -> set[frozenset[str]]:
    """Return the nets of an XML netlist as sets of pins, without their names."""
    return {frozenset(f"{node.get('ref')}.{node.get('pin')}" for node in net.iter("node")) for net in tree.iter("net")}


def compare(cli: Path, before: Path, after: Path) -> str:
    """Return how two versions of a project differ in meaning: connections, and each part's fields.

    Nets are compared as sets of pins, so that a renamed net is no change
    and a pin that moved to another net is. A re-save, an upgrade or a
    purely visual edit should report no difference.
    """
    old, new = netlist(cli, before), netlist(cli, after)
    gone, added = _groups(old) - _groups(new), _groups(new) - _groups(old)
    old_parts, new_parts = _parts(old), _parts(new)
    lines = []
    for name, groups in (("Connections only before", gone), ("Connections only after", added)):
        if groups:
            lines.append(f"{name}: {len(groups)}")
            lines += [f"  {' '.join(sorted(group))}" for group in sorted(groups, key=sorted)[:SHOWN]]
    for reference in sorted(old_parts.keys() | new_parts.keys()):
        a, b = old_parts.get(reference), new_parts.get(reference)
        if a is None or b is None:
            lines.append(f"{reference}: only {'after' if a is None else 'before'}")
            continue
        changed = [f"{key} {a.get(key, '-')!r} -> {b.get(key, '-')!r}" for key in sorted(a.keys() | b.keys())
                   if a.get(key) != b.get(key)]
        if changed:
            lines.append(f"{reference}: {'; '.join(changed)}")
    return "\n".join(lines) or (f"No difference in connections or fields: {len(new_parts)} parts, "
                                f"{len(_groups(new))} nets")


def pdf(cli: Path, root: Path, out: Path) -> Path:
    """Plot every sheet of a project into one PDF and return its path.

    Raises
    ------
    RuntimeError
        If ``kicad-cli`` writes no PDF.
    """
    out.parent.mkdir(parents=True, exist_ok=True)
    done = _run(cli, "sch", "export", "pdf", "-o", str(out), str(root))
    if not out.is_file():
        raise RuntimeError(f"KiCad could not plot {root.name}: {(done.stderr or done.stdout).strip()[-400:]}")
    return out
