"""Compare a sourced physical pin map with a KiCad symbol: kicad-tool query JSON, or KiCad's XML netlist.

Reads JSON, XML and footprint text only, never KiCad schematic files. Exit
0: maps agree; 1: mismatch; 2: invalid input. Agreement does not validate
the reference map or circuit.

With KiCad's XML netlist (``kicad-cli sch export netlist --format kicadxml``)
and ``--ref``, three views of one part are compared with the map: the
library symbol's pins, the part's pins per unit, and the nets its pins are
on. A pin with nothing attached fails unless it has a no-connect mark or is
a no-connect pin; the pins of a unit never placed are on no net. An unnamed
pin is read as "~", which a map can accept as an alias. With
``--footprint``, the footprint's numbered pads are compared with the pins;
pads that share a number, such as a tab, and unnumbered pads are listed.
"""

import argparse
from collections import Counter
import json
from pathlib import Path
import re
import sys
import xml.etree.ElementTree as ET


def pin_records(document, label):
    if not isinstance(document, dict):
        raise ValueError(f"{label}: expected a JSON object")
    pins = document.get("pins")
    if not isinstance(pins, list) or not pins:
        raise ValueError(f"{label}: pins must be a nonempty array")
    for pin in pins:
        if not isinstance(pin, dict):
            raise ValueError(f"{label}: each pin must be an object")
        for field in ("number", "name"):
            value = pin.get(field)
            if not isinstance(value, str) or not value.strip():
                raise ValueError(f"{label}: pin {field} must be a nonempty string")
        aliases = pin.get("aliases", [])
        if not isinstance(aliases, list) or any(
            not isinstance(alias, str) or not alias.strip() for alias in aliases
        ):
            raise ValueError(f"{label}: aliases must be an array of nonempty strings")
    return pins


def compare(expected, actual):
    wanted = pin_records(expected, "expected")
    for field in ("part", "package", "source"):
        if not isinstance(expected.get(field), str) or not expected[field].strip():
            raise ValueError(f"expected: {field} is required")
    observed = pin_records(actual, "actual")
    if actual.get("found") is not True:
        raise ValueError("actual: requires a successful full library-symbol query")

    want_counts = Counter(p["number"] for p in wanted)
    have_counts = Counter(p["number"] for p in observed)
    expected_duplicates = sorted(n for n, count in want_counts.items() if count > 1)
    actual_duplicates = sorted(n for n, count in have_counts.items() if count > 1)
    wanted_by_number = {p["number"]: p for p in wanted}
    missing = sorted(want_counts.keys() - have_counts.keys())
    unexpected = sorted(have_counts.keys() - want_counts.keys())
    name_mismatches = []
    aliases_used = []
    for pin in observed:
        reference = wanted_by_number.get(pin["number"])
        if reference is None:
            continue
        accepted = [reference["name"], *reference.get("aliases", [])]
        if pin["name"] not in accepted:
            name_mismatches.append({"number": pin["number"],
                                    "expected_names": accepted,
                                    "actual_name": pin["name"]})
        elif pin["name"] != reference["name"]:
            aliases_used.append({"number": pin["number"],
                                 "expected_name": reference["name"],
                                 "actual_name": pin["name"]})
    failures = (missing, unexpected, name_mismatches,
                expected_duplicates, actual_duplicates)
    return {
        "status": "fail" if any(failures) else "pass",
        "part": expected["part"],
        "package": expected["package"],
        "declared_source": expected["source"],
        "actual_lib_id": actual.get("lib_id"),
        "expected_distinct_identifiers": len(want_counts),
        "actual_records": len(observed),
        "actual_distinct_identifiers": len(have_counts),
        "matching_identifiers": len(want_counts.keys() & have_counts.keys()),
        "missing": missing,
        "unexpected": unexpected,
        "name_mismatches": name_mismatches,
        "expected_duplicate_identifiers": expected_duplicates,
        "actual_duplicate_identifiers": actual_duplicates,
        "aliases_used": aliases_used,
        "scope": "Symbol agreement with supplied map only. Source extraction, pin "
                 "types, placed units, nets, footprints and electrical behavior "
                 "are not validated by this helper.",
    }


def netlist_part(tree, ref):
    """Return one part's library pins, pins per unit and net nodes from a KiCad XML netlist."""
    comp = next((c for c in tree.iter("comp") if c.get("ref") == ref), None)
    if comp is None:
        raise ValueError(f"actual: the netlist has no part {ref!r}")
    source = comp.find("libsource")
    if source is None:
        raise ValueError(f"actual: part {ref} names no library symbol")
    lib, part = source.get("lib"), source.get("part")
    libpart = next((p for p in tree.iter("libpart") if p.get("lib") == lib and p.get("part") == part), None)
    if libpart is None:
        raise ValueError(f"actual: the netlist has no library symbol {lib}:{part}")
    # An unnamed pin has an empty name in the netlist; "~" is KiCad's own mark for it.
    library_pins = [{"number": p.get("num", ""), "name": p.get("name") or "~", "type": p.get("type", "")}
                    for p in libpart.iter("pin")]
    unit_pins = [p.get("num", "") for unit in comp.iter("unit") for p in unit.iter("pin")]
    nodes = {}
    for net in tree.iter("net"):
        for node in net.iter("node"):
            if node.get("ref") == ref:
                nodes[node.get("pin")] = (net.get("name", ""), node.get("pintype", ""))
    return {"lib_id": f"{lib}:{part}", "library_pins": library_pins, "unit_pins": unit_pins, "nodes": nodes}


def compare_netlist(expected, tree, ref):
    """Compare a part in a KiCad XML netlist with the expected map: library pins, unit pins and nets."""
    found = netlist_part(tree, ref)
    report = compare(expected, {"found": True, "lib_id": found["lib_id"], "pins": found["library_pins"]})
    wanted = {p["number"] for p in expected["pins"]}
    units = set(found["unit_pins"])
    types = {p["number"]: p["type"] for p in found["library_pins"]}
    not_on_a_net, unconnected, marked, nc_connected = [], [], [], []
    for number in sorted(units, key=_natural):
        net, pintype = found["nodes"].get(number, (None, ""))
        no_connect = "no_connect" in pintype or types.get(number) == "no_connect"
        if net is None:
            not_on_a_net.append(number)
        elif net.startswith("unconnected-"):
            (marked if no_connect else unconnected).append(number)
        elif types.get(number) == "no_connect":
            nc_connected.append({"number": number, "net": net})
    report.update({
        "ref": ref,
        "instance_missing": sorted(wanted - units, key=_natural),
        "instance_unexpected": sorted(units - wanted, key=_natural),
        "not_on_any_net": not_on_a_net,
        "unconnected": unconnected,
        "marked_unused": marked,
        "no_connect_pins_on_nets": nc_connected,
    })
    if any(report[key] for key in ("instance_missing", "instance_unexpected", "not_on_any_net", "unconnected",
                                   "no_connect_pins_on_nets")):
        report["status"] = "fail"
    report["scope"] = ("Agreement of the library symbol, the part's units and its pin-to-net membership with "
                       "the supplied map. not_on_any_net usually means a unit was never placed; marked_unused "
                       "lists pins with a no-connect mark, for review. Source extraction, pin types and "
                       "electrical behavior are not validated by this helper.")
    return report


def footprint_pads(text):
    """Return the pad numbers of a .kicad_mod footprint, unnumbered pads as empty strings."""
    return re.findall(r'\(pad\s+"([^"]*)"', text)


def compare_pads(report, pins, pads, footprint):
    """Add the comparison of pin numbers with a footprint's numbered pads to a report."""
    numbered = Counter(pad for pad in pads if pad)
    report["footprint"] = {
        "file": footprint,
        "pads_without_pin": sorted(numbered.keys() - set(pins), key=_natural),
        "pins_without_pad": sorted(set(pins) - numbered.keys(), key=_natural),
        "shared_pad_numbers": sorted((n for n, count in numbered.items() if count > 1), key=_natural),
        "unnumbered_pads": sum(1 for pad in pads if not pad),
    }
    if report["footprint"]["pads_without_pin"] or report["footprint"]["pins_without_pad"]:
        report["status"] = "fail"
    return report


def _natural(text):
    return [int(part) if part.isdigit() else part for part in re.split(r"(\d+)", text)]


def main(argv=None):
    parser = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    parser.add_argument("expected", type=Path, help="the sourced pin map, JSON")
    parser.add_argument("actual", type=Path,
                        help="kicad-tool lib-symbol query JSON, or KiCad's XML netlist (.xml) with --ref")
    parser.add_argument("--ref", help="with an XML netlist: the part to check, such as U3")
    parser.add_argument("--footprint", type=Path, help="a .kicad_mod file whose pad numbers to compare")
    parser.add_argument("--output", type=Path)
    args = parser.parse_args(argv)
    try:
        expected = json.loads(args.expected.read_text(encoding="utf-8-sig"))
        text = args.actual.read_text(encoding="utf-8-sig")
        if args.actual.suffix.lower() == ".xml" or text.lstrip().startswith("<"):
            if not args.ref:
                raise ValueError("an XML netlist needs --ref to name the part")
            report = compare_netlist(expected, ET.fromstring(text), args.ref)
            pins = netlist_part(ET.fromstring(text), args.ref)["unit_pins"]
        else:
            actual = json.loads(text)
            report = compare(expected, actual)
            pins = [p["number"] for p in actual["pins"]]
        if args.footprint:
            pads = footprint_pads(args.footprint.read_text(encoding="utf-8"))
            report = compare_pads(report, pins, pads, args.footprint.name)
        exit_code = 0 if report["status"] == "pass" else 1
    except (OSError, ValueError, ET.ParseError) as error:
        report = {"status": "invalid_input", "error": str(error)}
        exit_code = 2
    output = json.dumps(report, indent=2, ensure_ascii=False) + "\n"
    if args.output:
        args.output.write_text(output, encoding="utf-8")
    else:
        sys.stdout.write(output)
    return exit_code


if __name__ == "__main__":
    raise SystemExit(main())
