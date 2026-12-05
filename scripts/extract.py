#!/usr/bin/env python3
"""Extract verifiable facts from a REAL EasyEDA Pro .eprj3 project.

READ-ONLY. Never writes into the project directory (two-way sync corrupts it).

Two evidence sources, both from the real editor:
  1. editor_netlist.json  - netlist JSON exported by sch_Netlist.getNetlist()
                            inside the live editor (real LCSC parts,
                            footprints, datasheet links, vendor parameters).
  2. sch/**/*.esch2       - on-disk schematic records: PART + ATTR(Designator)
                            + PIN(partId) + WIRE(netName).

Actual record schema observed in EasyEDA Pro 4.1.93: COMPONENT records only
describe title-block symbols; real parts are PART records whose designator
lives in a separate ATTR record keyed by partId.

Usage:
    python extract.py <project.eprj3> [--out facts.json]
"""
from __future__ import annotations

import argparse
import json
import re
import sys
from pathlib import Path
from typing import Any


def parse_records(path: Path) -> list[tuple[dict[str, Any], dict[str, Any]]]:
    """Parse .esch2: one logical record per line, 'head||payload|'."""
    out: list[tuple[dict[str, Any], dict[str, Any]]] = []
    buf = ""
    for raw in path.read_text(encoding="utf-8", errors="replace").splitlines():
        if not buf and "||" not in raw:
            continue
        buf += raw.strip()
        if not buf.endswith("|"):
            continue
        line = buf[:-1]
        buf = ""
        if "||" not in line:
            continue
        head, payload = line.split("||", 1)
        try:
            h = json.loads(head)
            p = json.loads(payload) if payload.strip() else {}
        except json.JSONDecodeError:
            continue
        if isinstance(h, dict) and isinstance(p, dict):
            out.append((h, p))
    return out


def extract_sheet(path: Path) -> dict[str, Any]:
    recs = parse_records(path)
    types: dict[str, list[dict[str, Any]]] = {}
    attrs: dict[str, dict[str, Any]] = {}
    for h, p in recs:
        t = h.get("type", "UNKNOWN")
        types.setdefault(t, []).append(p)
        if t == "ATTR" and p.get("partId"):
            attrs.setdefault(str(p["partId"]), {})[p.get("key")] = p.get("value")

    parts: list[dict[str, Any]] = []
    for p in types.get("PART", []):
        title = str(p.get("title", ""))
        if not re.search(r"\.\d+$", title):
            continue
        pid = title
        designator = attrs.get(pid, {}).get("Designator", "")
        parts.append({"partId": pid, "part": title.rsplit(".", 1)[0],
                      "ref": str(designator) if designator else "", "attrs": attrs.get(pid, {})})

    pins: list[dict[str, Any]] = []
    for p in types.get("PIN", []):
        pid = str(p.get("partId", ""))
        m = re.match(r"^(.*)\.(\d+)$", pid)
        pins.append({"partId": m.group(1) if m else pid,
                     "number": m.group(2) if m else "", "name": str(p.get("pinName", "")),
                     "x": p.get("x"), "y": p.get("y"), "raw_id": pid})

    wires: list[dict[str, Any]] = []
    for p in types.get("WIRE", []):
        wires.append({"net": str(p.get("netName") or ""), "id": str(p.get("id") or ""), "raw": p})
    labels = [{"text": str(p.get("text", "")), "net": str(p.get("netName", ""))}
              for p in types.get("NETLABEL", [])]

    return {"name": path.stem, "path": str(path),
            "counts": {k: len(v) for k, v in sorted(types.items())},
            "parts": parts, "pins": pins, "wires": wires, "netlabels": labels}


def extract_netlist(path: Path) -> list[dict[str, Any]]:
    """Read editor-exported netlist JSON (sch_Netlist.getNetlist output)."""
    try:
        obj = json.loads(path.read_text(encoding="utf-8"))
    except (OSError, json.JSONDecodeError):
        return []
    out: list[dict[str, Any]] = []
    for cid, c in (obj.get("components") or {}).items():
        props = c.get("props") or {}
        if not props.get("Designator"):
            continue
        out.append({"ref": str(props["Designator"]),
                    "part": str(props.get("Manufacturer Part") or props.get("DeviceName") or ""),
                    "footprint": str(props.get("FootprintName") or props.get("Supplier Footprint") or ""),
                    "datasheet": str(props.get("Datasheet") or ""),
                    "supplier_part": str(props.get("Supplier Part") or ""),
                    "description": str(props.get("Description") or ""),
                    "props": props, "net_id": cid})
    return out


def extract_pcb(path: Path) -> dict[str, Any]:
    """Read REAL PCB geometry from .epcb2: PAD / VIA centers, net names, extents.

    EasyEDA Pro stores coordinates in mil. Edge clearance is computed as the
    minimum distance from any pad/via copper edge to the board outline, using
    the board bounding box from POLY records as a conservative approximation.
    """
    import math
    pads: list[dict[str, Any]] = []
    vias: list[dict[str, Any]] = []
    outline_pts: list[tuple[float, float]] = []
    layer_names: dict[int, str] = {}
    for h, p in parse_records(path):
        t = h.get("type", "")
        if t == "LAYER" and p.get("layerId") is not None:
            layer_names[int(p["layerId"])] = str(p.get("layerType") or "")
        if t == "PAD" and p.get("centerX") is not None:
            d = p.get("defaultPad") or {}
            pads.append({"net": str(p.get("netName") or ""), "num": str(p.get("num") or ""),
                         "x": p.get("centerX"), "y": p.get("centerY"),
                         "width": d.get("width"), "height": d.get("height"),
                         "layer": p.get("layerId")})
        elif t == "VIA" and p.get("centerX") is not None:
            vias.append({"net": str(p.get("netName") or ""),
                         "x": p.get("centerX"), "y": p.get("centerY"),
                         "diameter": p.get("viaDiameter") or p.get("holeDiameter")})
        elif t == "POLY":
            # Board outline is layerId 11 / layerType OUTLINE in EasyEDA Pro.
            lid = p.get("layerId")
            is_outline = (lid == 11 or layer_names.get(int(lid), "") == "OUTLINE") if lid is not None else False
            if not is_outline:
                continue
            path_pts = p.get("path") or []
            nums = [float(v) for v in path_pts if isinstance(v, (int, float))]
            for i in range(0, len(nums) - 1, 2):
                outline_pts.append((nums[i], nums[i + 1]))
    # Board outline bounding box (only OUTLINE layer, not all geometry).
    bbox = None
    if outline_pts:
        xs, ys = [p[0] for p in outline_pts], [p[1] for p in outline_pts]
        bbox = {"xmin": min(xs), "xmax": max(xs), "ymin": min(ys), "ymax": max(ys)}
    # Real pad-to-outline edge distance (conservative: axis-aligned bbox).
    edge_distances: list[dict[str, Any]] = []
    if bbox:
        for c in pads + vias:
            if not isinstance(c.get("x"), (int, float)) or not isinstance(c.get("y"), (int, float)):
                continue
            hw = (c.get("width") or c.get("diameter") or 0) / 2
            hh = (c.get("height") or c.get("diameter") or 0) / 2
            dx = min(c["x"] - bbox["xmin"], bbox["xmax"] - c["x"]) - hw
            dy = min(c["y"] - bbox["ymin"], bbox["ymax"] - c["y"]) - hh
            d_mil = min(dx, dy)
            edge_distances.append({"kind": "via" if "diameter" in c else "pad",
                                   "net": c["net"], "num": c.get("num"),
                                   "x": c["x"], "y": c["y"],
                                   "edge_mil": round(d_mil, 2),
                                   "edge_mm": round(d_mil * 0.0254, 3)})
        edge_distances.sort(key=lambda d: d["edge_mil"])
    # Cross-net minimum center distance (copper edge approximated by radius).
    pairs: list[dict[str, Any]] = []
    copper = [("pad", c) for c in pads if c["net"]] + [("via", c) for c in vias if c["net"]]
    for i in range(len(copper)):
        for j in range(i + 1, len(copper)):
            ka, a = copper[i]
            kb, b = copper[j]
            if not a["net"] or not b["net"] or a["net"] == b["net"]:
                continue
            if not isinstance(a["x"], (int, float)) or not isinstance(b["x"], (int, float)):
                continue
            import math
            center = math.hypot(a["x"] - b["x"], a["y"] - b["y"])
            ra = (a.get("width") or a.get("diameter") or 0) / 2
            rb = (b.get("width") or b.get("diameter") or 0) / 2
            pairs.append({"a": {"kind": ka, "net": a["net"], "num": a.get("num")},
                          "b": {"kind": kb, "net": b["net"], "num": b.get("num")},
                          "center_mil": round(center, 2),
                          "edge_mil": round(center - ra - rb, 2),
                          "edge_mm": round((center - ra - rb) * 0.0254, 3)})
    pairs.sort(key=lambda p: p["edge_mil"])
    return {"path": str(path), "bytes": path.stat().st_size,
            "pads": pads, "vias": vias,
            "outline_points": len(outline_pts), "outline_layer": "OUTLINE (layerId=11)",
            "bbox_mil": bbox, "edge_distances": edge_distances[:20],
            "min_pad_to_edge_mm": edge_distances[0]["edge_mm"] if edge_distances else None,
            "cross_net_pairs": pairs[:30],
            "cross_net_pair_count": len(pairs),
            "min_cross_net_edge_mm": pairs[0]["edge_mm"] if pairs else None}


def extract(project: Path) -> dict[str, Any]:
    project = Path(project).resolve()
    result: dict[str, Any] = {
        "project": {"name": project.name, "path": str(project)},
        "source_files": [], "sheets": [], "components": [],
        "wires": [], "nets": [], "evidence": {}, "pcb_geometry": None
    }

    for nl in [project / "editor_netlist.json", *project.glob("**/editor_netlist.json")]:
        if nl.exists():
            comps = extract_netlist(nl)
            if comps:
                result["components"] = comps
                result["source_files"].append(str(nl))
                result["evidence"]["netlist_source"] = str(nl)
                break

    for sch in sorted(project.glob("sch/**/*.esch2")):
        s = extract_sheet(sch)
        result["sheets"].append({"name": s["name"], "path": s["path"], "counts": s["counts"]})
        result["wires"].extend(s["wires"])
        result["nets"].extend({"name": w["net"]} for w in s["wires"])
        result["source_files"].append(str(sch))
        for part in s["parts"]:
            ref = part["ref"]
            if not ref:
                continue
            comp = next((c for c in result["components"] if c["ref"] == ref), None)
            if comp:
                comp["partId"] = part["partId"]
                comp["pins"] = [p for p in s["pins"] if p["partId"] == part["partId"]]

    for pcb in sorted(project.glob("**/*.epcb2")):
        g = extract_pcb(pcb)
        if g["pads"] or g["vias"]:
            result["pcb_geometry"] = g
            result["source_files"].append(str(pcb))
            result["evidence"]["pcb_source"] = str(pcb)
            result["evidence"]["pcb_pads"] = len(g["pads"])
            result["evidence"]["pcb_vias"] = len(g["vias"])
            result["evidence"]["min_cross_net_edge_mm"] = g["min_cross_net_edge_mm"]
            result["evidence"]["min_pad_to_edge_mm"] = g["min_pad_to_edge_mm"]
            result["evidence"]["outline_points"] = g["outline_points"]
            break

    result["evidence"]["netlist_components"] = len(result["components"])
    result["evidence"]["schematic_wires"] = len(result["wires"])
    result["evidence"]["pins_attached"] = sum(len(c.get("pins", [])) for c in result["components"])
    result["summary"] = {
        "components": len(result["components"]),
        "sheets": len(result["sheets"]),
        "wires": len(result["wires"]),
        "pins": result["evidence"]["pins_attached"],
        "source_files": len(result["source_files"]),
    }
    return result


def main() -> int:
    ap = argparse.ArgumentParser(description="Read-only fact extractor for real EasyEDA Pro .eprj3 projects")
    ap.add_argument("project", help="Path to .eprj3 folder project")
    ap.add_argument("--out", help="Write JSON facts here (default: stdout)")
    args = ap.parse_args()
    try:
        facts = extract(Path(args.project))
    except Exception as exc:
        print(json.dumps({"ok": False, "error": str(exc)}, ensure_ascii=False), file=sys.stderr)
        return 2
    text = json.dumps(facts, ensure_ascii=False, indent=2)
    if args.out:
        Path(args.out).write_text(text, encoding="utf-8")
        print(json.dumps({"ok": True, "out": args.out, "summary": facts["summary"],
                          "evidence": facts["evidence"]}, ensure_ascii=False))
    else:
        print(text)
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
