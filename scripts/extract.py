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
import math
import re
import sys
from pathlib import Path
from typing import Any

# EasyEDA Pro layer types that carry copper.
COPPER_LAYER_TYPES = {"TOP", "BOTTOM", "MULTI", "SIGNAL"}


def _is_copper_layer(lid: Any, layer_names: dict[int, str]) -> bool:
    """True when a layerId refers to a copper layer.

    layerType 'SIGNAL' is used for inner signal layers (MULTI is the
    equivalent for inner copper used by some board stacks).
    """
    if lid is None:
        return False
    try:
        lid_i = int(lid)
    except (TypeError, ValueError):
        return False
    if lid_i in (1, 2, 12):  # TOP / BOTTOM / MULTI
        return True
    return layer_names.get(lid_i, "") in COPPER_LAYER_TYPES


def _flat_points(path: Any) -> list[tuple[float, float]]:
    """Parse a POLY 'path' (flat [x, y, 'L', x2, y2, ...]) into points.

    Older board outlines prefix the path with 'R' (rectangle/polyline marker)
    followed by literal corner pairs. The marker is a string and is skipped
    naturally by the numeric filter; the coordinate pairs must all be kept.
    """
    nums = [float(v) for v in (path or []) if isinstance(v, (int, float))]
    return [(nums[i], nums[i + 1]) for i in range(0, len(nums) - 1, 2)]


def _ring_area(pts: list[tuple[float, float]]) -> float:
    """Absolute shoelace area of one closed ring."""
    a = 0.0
    for (x1, y1), (x2, y2) in zip(pts, pts[1:] + pts[:1]):
        a += x1 * y2 - x2 * y1
    return abs(a) / 2.0


def _ring_bbox(pts: list[tuple[float, float]]) -> dict[str, float]:
    xs = [p[0] for p in pts]
    ys = [p[1] for p in pts]
    return {"xmin": min(xs), "xmax": max(xs), "ymin": min(ys), "ymax": max(ys)}


def _ring_closed(pts: list[tuple[float, float]], tol: float = 1.0) -> bool:
    """A ring is closed when its last point returns to the first (within 1 mil)."""
    if len(pts) < 4:
        return False
    return math.hypot(pts[0][0] - pts[-1][0], pts[0][1] - pts[-1][1]) <= tol


def _ring_is_closed(r: dict[str, Any]) -> bool:
    """Closed either because the geometry says so, or because the primitive is
    inherently closed (a rectangle has no separate closing vertex)."""
    return bool(r.get("closed_by_shape")) or _ring_closed(r["pts"])


def _bbox_overlap(a: dict[str, float] | None, b: dict[str, float] | None) -> float:
    """Overlapping area of two axis-aligned boxes (0 when disjoint)."""
    if not a or not b:
        return 0.0
    w = max(0.0, min(a["xmax"], b["xmax"]) - max(a["xmin"], b["xmin"]))
    h = max(0.0, min(a["ymax"], b["ymax"]) - max(a["ymin"], b["ymin"]))
    return w * h


def _fill_polys(path: Any) -> list[list[tuple[float, float]]]:
    """Parse a FILL / POUR 'path' into closed polygons.

    A path element is either a point stream (["L", x, y, ...]) or a rectangle
    primitive ["R", x, y, width, height, rotation, corner_radius]. Reading the
    rectangle's width/height as COORDINATES manufactures a triangle somewhere
    near the origin -- which then drags the copper bounding box to (0,0) and
    makes every board-edge number garbage.
    """
    polys: list[list[tuple[float, float]]] = []
    for poly in (path or []):
        if not isinstance(poly, list) or not poly:
            continue
        if isinstance(poly[0], str) and poly[0] == "R":
            nums = [float(v) for v in poly if isinstance(v, (int, float))]
            if len(nums) < 4:
                continue
            x, y, w, h = nums[:4]
            if w == 0 or h == 0:
                continue
            polys.append([(x, y), (x + w, y), (x + w, y - h), (x, y - h)])
            continue
        pts = _flat_points(poly)
        if len(pts) >= 3:
            polys.append(pts)
    return polys


def _seg_point_dist(px: float, py: float,
                    x1: float, y1: float, x2: float, y2: float) -> float:
    """Distance from point P to segment AB."""
    dx, dy = x2 - x1, y2 - y1
    if dx == 0 and dy == 0:
        return math.hypot(px - x1, py - y1)
    t = max(0.0, min(1.0, ((px - x1) * dx + (py - y1) * dy) / (dx * dx + dy * dy)))
    return math.hypot(px - (x1 + t * dx), py - (y1 + t * dy))


def _seg_seg_dist(a: tuple[float, float, float, float],
                  b: tuple[float, float, float, float]) -> float:
    """Minimum distance between two 2D segments (0 when they intersect)."""
    ax1, ay1, ax2, ay2 = a
    bx1, by1, bx2, by2 = b

    def cross(ox: float, oy: float, ux: float, uy: float,
              vx: float, vy: float) -> float:
        return (ux - ox) * (vy - oy) - (uy - oy) * (vx - ox)

    d1 = cross(ax1, ay1, ax2, ay2, bx1, by1)
    d2 = cross(ax1, ay1, ax2, ay2, bx2, by2)
    d3 = cross(bx1, by1, bx2, by2, ax1, ay1)
    d4 = cross(bx1, by1, bx2, by2, ax2, ay2)
    if ((d1 > 0) != (d2 > 0)) and ((d3 > 0) != (d4 > 0)):
        return 0.0
    return min(
        _seg_point_dist(ax1, ay1, bx1, by1, bx2, by2),
        _seg_point_dist(ax2, ay2, bx1, by1, bx2, by2),
        _seg_point_dist(bx1, by1, ax1, ay1, ax2, ay2),
        _seg_point_dist(bx2, by2, ax1, ay1, ax2, ay2),
    )


def _seg_closest(a: tuple[float, float, float, float],
                 b: tuple[float, float, float, float]
                 ) -> tuple[tuple[float, float], tuple[float, float]]:
    """Closest point PAIR between two 2D segments (Ericson, RTCD 5.1.9)."""
    ax1, ay1, ax2, ay2 = a
    bx1, by1, bx2, by2 = b
    d1x, d1y = ax2 - ax1, ay2 - ay1
    d2x, d2y = bx2 - bx1, by2 - by1
    rx, ry = ax1 - bx1, ay1 - by1
    a_ = d1x * d1x + d1y * d1y
    e_ = d2x * d2x + d2y * d2y
    f = d2x * rx + d2y * ry

    def clamp(v: float) -> float:
        return 0.0 if v < 0.0 else (1.0 if v > 1.0 else v)

    if a_ <= 1e-12 and e_ <= 1e-12:
        return (ax1, ay1), (bx1, by1)
    if a_ <= 1e-12:
        s = 0.0
        t = clamp(f / e_) if e_ > 0 else 0.0
    else:
        c = d1x * rx + d1y * ry
        if e_ <= 1e-12:
            t = 0.0
            s = clamp(-c / a_)
        else:
            b_ = d1x * d2x + d1y * d2y
            denom = a_ * e_ - b_ * b_
            s = clamp((b_ * f - c * e_) / denom) if denom != 0 else 0.0
            t = (b_ * s + f) / e_
            if t < 0.0:
                t = 0.0
                s = clamp(-c / a_)
            elif t > 1.0:
                t = 1.0
                s = clamp((b_ - c) / a_)
    return (ax1 + d1x * s, ay1 + d1y * s), (bx1 + d2x * t, by1 + d2y * t)


def _closest_on_seg(px: float, py: float,
                    x1: float, y1: float, x2: float, y2: float
                    ) -> tuple[float, float]:
    """Projection of point P onto segment AB."""
    dx, dy = x2 - x1, y2 - y1
    L = dx * dx + dy * dy
    if L == 0:
        return x1, y1
    t = max(0.0, min(1.0, ((px - x1) * dx + (py - y1) * dy) / L))
    return x1 + t * dx, y1 + t * dy


def _point_in_poly(px: float, py: float, poly: list[tuple[float, float]]) -> bool:
    """Ray-casting point-in-polygon test."""
    inside = False
    n = len(poly)
    j = n - 1
    for i in range(n):
        xi, yi = poly[i]
        xj, yj = poly[j]
        if (yi > py) != (yj > py):
            xint = (xj - xi) * (py - yi) / (yj - yi) + xi
            if px < xint:
                inside = not inside
        j = i
    return inside


def _poly_point_dist(px: float, py: float, poly: list[tuple[float, float]]) -> float:
    """Distance from a point to a filled polygon (0 when inside)."""
    if _point_in_poly(px, py, poly):
        return 0.0
    n = len(poly)
    return min(_seg_point_dist(px, py, poly[i][0], poly[i][1],
                               poly[(i + 1) % n][0], poly[(i + 1) % n][1])
               for i in range(n))


def parse_records(path: Path) -> list[tuple[dict[str, Any], dict[str, Any]]]:
    """Parse .esch2 / .epcb2: one logical record per line, 'head||payload|'.

    Some editors omit the trailing '|' on the final record of a file. A record
    is therefore accepted once it contains a complete 'head||payload' pair,
    even if the line does not end with '|' — otherwise the last primitive in
    a real board file would be silently dropped.
    """
    out: list[tuple[dict[str, Any], dict[str, Any]]] = []
    buf = ""
    for raw in path.read_text(encoding="utf-8", errors="replace").splitlines():
        if not buf and "||" not in raw:
            continue
        buf += raw.strip()
        if not buf.endswith("|") and "||" not in buf:
            continue
        line = buf[:-1] if buf.endswith("|") else buf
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


def _split_docs(recs: list[tuple[dict[str, Any], dict[str, Any]]]
                ) -> list[dict[str, Any]]:
    """Split a concatenated record stream at every DOCHEAD.

    A .epru archive concatenates all documents into one stream, and RECORD IDS
    RESTART IN EVERY DOCUMENT: 'e61' exists in a SYMBOL, in a page, and in the
    PCB. Matching ATTR.parentId against a global set of ids therefore wires an
    attribute to a stranger -- it renamed U4 to U32 and leaked "Pin Name": "15"
    into a component's parameters. Everything below is scoped per document.
    """
    docs: list[dict[str, Any]] = []
    cur: dict[str, Any] | None = None
    for h, p in recs:
        if p.get("docType") and p.get("uuid"):
            cur = {"type": str(p["docType"]), "uuid": str(p["uuid"]), "recs": []}
            docs.append(cur)
        if cur is not None:
            cur["recs"].append((h, p))
    return docs


def _atoms(recs: list[tuple[dict[str, Any], dict[str, Any]]]
           ) -> tuple[set[str], dict[str, dict[str, Any]]]:
    """Component ids of ONE document, and the ATTRs that hang off them."""
    comp_ids = {str(h["id"]) for h, c in recs
                if h.get("type") == "COMPONENT" and h.get("id")}
    inst: dict[str, dict[str, Any]] = {}
    for h, p in recs:
        if h.get("type") != "ATTR":
            continue
        parent = str(p.get("parentId") or "")
        if parent and parent in comp_ids:
            inst.setdefault(parent, {})[p.get("key")] = p.get("value")
    return comp_ids, inst


def _device_library_attrs(recs: list[tuple[dict[str, Any], dict[str, Any]]]
                          ) -> dict[str, dict[str, Any]]:
    """device uuid -> the parameters the DEVICE document carries.

    A placed part does NOT repeat its own parameters: C64's instance ATTRs are
    just Symbol / Designator / Device. The value, tolerance, power rating,
    package and supplier part live once in the DEVICE document's META
    attributes ("100nF ±10% 50V", "CL05B104KB54PNC", "0402"). Without merging
    them in, every parameter rule sees a board of anonymous parts.
    """
    out: dict[str, dict[str, Any]] = {}
    for d in _split_docs(recs):
        if d["type"] != "DEVICE":
            continue
        for h, p in d["recs"]:
            if h.get("type") == "META":
                out[d["uuid"]] = dict(p.get("attributes") or {})
                break
    return out


def extract_sheet(path: Path) -> dict[str, Any]:
    recs = parse_records(path)
    device_attrs = _device_library_attrs(recs)
    types: dict[str, list[dict[str, Any]]] = {}
    attrs: dict[str, dict[str, Any]] = {}
    for h, p in recs:
        t = h.get("type", "UNKNOWN")
        types.setdefault(t, []).append(p)
        if t == "ATTR" and p.get("partId"):
            attrs.setdefault(str(p["partId"]), {})[p.get("key")] = p.get("value")

    # V3 archives (.epro2) store the placed instance as COMPONENT{id, partId}
    # and hang Designator / Value / Device ATTRs off the INSTANCE id.
    # V2 folders (.eprj3) hang them directly off the PART id. Support both.
    comp_part: dict[str, str] = {}
    for h, c in recs:
        if h.get("type") == "COMPONENT" and h.get("id") and c.get("partId"):
            comp_part[str(h["id"])] = str(c["partId"])
    for h, p in recs:
        if h.get("type") != "ATTR":
            continue
        pid = str(p.get("partId") or "")
        if not pid and p.get("parentId"):
            pid = comp_part.get(str(p["parentId"]), "")
        if pid:
            attrs.setdefault(pid, {})[p.get("key")] = p.get("value")

    # Attributes hung off a COMPONENT record belong to ONE PLACED PART, not to
    # the library part. Keeping them apart is what makes the BOM correct: in
    # the 4.1.x single-file format `partId` names the LIBRARY entry
    # ("BAT54AW.1"), so 254 placed parts can share 58 partIds. Keying the
    # instance list by partId therefore collapsed this schematic to 58 rows and
    # every rule downstream lost 3/4 of the board.
    docs = _split_docs(recs)
    page_docs = [d for d in docs if d["type"] == "SCH_PAGE"]
    library_format = bool(page_docs) and not any(
        h.get("type") == "PIN" for h, _ in page_docs[0]["recs"])

    parts: list[dict[str, Any]] = []
    seen: set[str] = set()
    if library_format:
        # 4.1.x: one COMPONENT record per placed instance, PER PAGE.
        for d in page_docs:
            _cids, inst = _atoms(d["recs"])
            for h, c in d["recs"]:
                if h.get("type") != "COMPONENT" or not h.get("id"):
                    continue
                cid = str(h["id"])
                a = inst.get(cid) or {}
                designator = str(a.get("Designator") or "")
                if not designator:
                    continue  # frames, title blocks, library placeholders
                pid = str(c.get("partId") or cid)
                # Library truth, then the instance's own overrides on top. A
                # non-empty instance value wins; an empty one must not erase the
                # library's ("Name": null is common on placed parts).
                props = dict(device_attrs.get(str(a.get("Device") or "")) or {})
                for k, v in a.items():
                    if v not in (None, ""):
                        props[k] = v
                dev = props.get("Manufacturer Part") or a.get("DeviceName") or ""
                if isinstance(dev, str) and dev.startswith("{"):
                    try:
                        dev = json.loads(dev).get("name", "")
                    except ValueError:
                        dev = ""
                if not dev:
                    dev = pid.rsplit(".", 1)[0] if re.search(r"\.\d+$", pid) else pid
                parts.append({"partId": cid, "part": str(dev), "ref": designator,
                              "attrs": props, "library_part": pid,
                              "doc": d["uuid"]})
                seen.add(cid)
    else:
        # V2 folders (.eprj3): PART records, keyed by the part's own id.
        for p in types.get("PART", []):
            title = str(p.get("title", ""))
            pid = title if re.search(r"\.\d+$", title) else str(p.get("id") or "")
            if not pid or pid in seen:
                continue
            designator = attrs.get(pid, {}).get("Designator", "")
            if not designator:
                continue
            seen.add(pid)
            parts.append({"partId": pid, "part": title.rsplit(".", 1)[0] if title else pid,
                          "ref": str(designator), "attrs": attrs.get(pid, {})})
        # V3 COMPONENT records themselves can introduce a part that has no
        # separate PART record in the combined schematic stream.
        for c in types.get("COMPONENT", []):
            pid = str(c.get("partId") or "")
            if not pid or pid in seen:
                continue
            designator = attrs.get(pid, {}).get("Designator", "")
            if not designator:
                continue
            seen.add(pid)
            dev = attrs.get(pid, {}).get("DeviceName") or pid
            if isinstance(dev, str) and dev.startswith("{"):
                try:
                    dev = json.loads(dev).get("name", pid)
                except ValueError:
                    dev = pid
            parts.append({"partId": pid, "part": str(dev), "ref": str(designator),
                          "attrs": attrs.get(pid, {})})

    # In 4.1.x the pin number/name are NOT in the PIN body: two ATTR records
    # follow it, keyed by the pin's own id. Reading only the body left every
    # pin with a number derived from the library part name ("BAT54AW.1" -> 1),
    # which is silently wrong for every multi-pin part.
    pins: list[dict[str, Any]] = []
    if library_format:
        # Pins live in SYMBOL documents, and their Pin Name / Pin Number ATTRs
        # are keyed by the pin id -- which also collides across documents, so
        # the lookup is done one document at a time.
        for d in docs:
            if d["type"] != "SYMBOL":
                continue
            pin_ids = {str(h["id"]) for h, _ in d["recs"]
                       if h.get("type") == "PIN" and h.get("id")}
            pattr: dict[str, dict[str, Any]] = {}
            for h, p in d["recs"]:
                if h.get("type") != "ATTR":
                    continue
                parent = str(p.get("parentId") or "")
                if parent and parent in pin_ids:
                    pattr.setdefault(parent, {})[p.get("key")] = p.get("value")
            for h, p in d["recs"]:
                if h.get("type") != "PIN":
                    continue
                pid = str(p.get("partId", ""))
                a = pattr.get(str(h.get("id") or "")) or {}
                pins.append({"partId": pid,
                             "number": str(a.get("Pin Number") or ""),
                             "name": str(a.get("Pin Name") or p.get("pinName") or ""),
                             "x": p.get("x"), "y": p.get("y"), "raw_id": pid})
    else:
        pin_ids = {str(h["id"]) for h, _ in recs
                   if h.get("type") == "PIN" and h.get("id")}
        pin_attrs: dict[str, dict[str, Any]] = {}
        for h, p in recs:
            if h.get("type") != "ATTR":
                continue
            parent = str(p.get("parentId") or "")
            if parent and parent in pin_ids:
                pin_attrs.setdefault(parent, {})[p.get("key")] = p.get("value")

        for h, p in recs:
            if h.get("type") != "PIN":
                continue
            pid = str(p.get("partId", ""))
            a = pin_attrs.get(str(h.get("id") or "")) or {}
            number = str(a.get("Pin Number") or "")
            if not number:
                m = re.match(r"^(.*)\.(\d+)$", pid)
                number = m.group(2) if m else ""
            pins.append({"partId": pid, "number": number,
                         "name": str(a.get("Pin Name") or p.get("pinName") or ""),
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
    """Read REAL PCB geometry from .epcb2: PAD / VIA / copper TRACK / copper POUR.

    EasyEDA Pro stores coordinates in mil. Copper layers are the ones whose
    LAYER record has layerType in COPPER_LAYER_TYPES (TOP / BOTTOM / MULTI /
    inner SIGNAL). Copper geometry is grouped BY NETWORK (netName) so that a
    clearance measurement is always attributable to the nets it compares.

    Every copper object carries the net it belongs to. Objects without a net
    are kept but flagged `net: ""` — they are never silently substituted for a
    named network when a rule asks "how far is net A from net B".

    Copper-to-copper distance is measured between copper EDGES (not centres),
    using conservative segment-to-segment distance minus the two half-widths.
    """
    pads: list[dict[str, Any]] = []
    vias: list[dict[str, Any]] = []
    traces: list[dict[str, Any]] = []
    pours: list[dict[str, Any]] = []
    outline_pts: list[tuple[float, float]] = []
    outline_rings: list[dict[str, Any]] = []
    outline_holes: list[dict[str, float]] = []
    layer_names: dict[int, str] = {}
    net_names: list[str] = []
    for h, p in parse_records(path):
        t = h.get("type", "")
        if t == "LAYER" and p.get("layerId") is not None:
            layer_names[int(p["layerId"])] = str(p.get("layerType") or "")
        elif t == "NET":
            nid = str(h.get("id") or "")
            m = re.search(r'\[\s*"NET"\s*,\s*"([^"]*)"\s*\]$', nid)
            if m:
                net_names.append(m.group(1))
        if t == "PAD" and p.get("centerX") is not None:
            d = p.get("defaultPad") or {}
            pads.append({"net": str(p.get("netName") or ""), "num": str(p.get("num") or ""),
                         # Kept so connectivity.py can map (ref, pin) -> net
                         # back onto schematic pins whose wire carries no
                         # drawn label. This is the editor's real netlist.
                         "ref": str(p.get("ref") or ""),
                         "x": p.get("centerX"), "y": p.get("centerY"),
                         "width": d.get("width"), "height": d.get("height"),
                         "shape": str(d.get("padType") or ""),
                         "hole": p.get("hole"),
                         "layer": p.get("layerId")})
        elif t == "VIA" and p.get("centerX") is not None:
            vias.append({"net": str(p.get("netName") or ""),
                         "x": p.get("centerX"), "y": p.get("centerY"),
                         "diameter": p.get("viaDiameter") or p.get("holeDiameter"),
                         "layer": None})
        elif t == "LINE" and p.get("startX") is not None:
            # Straight copper track. EasyEDA Pro stores these as LINE records
            # (a POLY record is a polyline/pour outline).
            if _is_copper_layer(p.get("layerId"), layer_names):
                traces.append({"net": str(p.get("netName") or ""),
                               "layer": p.get("layerId"), "width": p.get("width") or 0,
                               "points": [(p.get("startX"), p.get("startY")),
                                          (p.get("endX"), p.get("endY"))]})
        elif t == "POLY":
            # Board outline is layerId 11 / layerType OUTLINE in EasyEDA Pro.
            lid = p.get("layerId")
            is_outline = (lid == 11 or layer_names.get(int(lid), "") == "OUTLINE") if lid is not None else False
            if is_outline:
                # OUTLINE is NOT one polygon. A real board may store its edge
                # segments, rectangular cut-outs, circular holes and a 3D shell
                # as SEPARATE POLY records. Concatenating them manufactures a
                # polygon that never existed, so each record stays its own ring.
                raw_path = p.get("path") or []
                kind = str(raw_path[0]) if raw_path and isinstance(raw_path[0], str) else "PATH"
                nums = [float(v) for v in raw_path if isinstance(v, (int, float))]
                if kind == "CIRCLE":
                    if len(nums) >= 3:
                        outline_holes.append({"cx": nums[0], "cy": nums[1], "r": nums[2]})
                    continue
                if kind == "R":
                    # ["R", a, b, c, d, rotation, corner_radius]: what a..d
                    # MEAN differs between editor builds — two opposite
                    # corners, or one corner plus width/height. Keep the raw
                    # numbers and let the copper cloud below decide.
                    if len(nums) < 4:
                        continue
                    x1, y1, x2, y2 = nums[:4]
                    ring_pts = [(x1, y1), (x2, y1), (x2, y2), (x1, y2)]
                else:
                    ring_pts = _flat_points(raw_path)
                if len(ring_pts) >= 2:
                    # A rectangle primitive IS a closed loop: its four corners
                    # are the whole boundary, with no duplicate closing vertex.
                    # Requiring "last point == first point" here rejected every
                    # rectangular board outline the editor writes as ["R", ...].
                    outline_rings.append({"kind": kind, "pts": ring_pts,
                                          "r_params": tuple(nums[:4]) if kind == "R" else None,
                                          "closed_by_shape": kind == "R"})
            elif _is_copper_layer(lid, layer_names):
                pts = _flat_points(p.get("path"))
                if len(pts) >= 2:
                    traces.append({"net": str(p.get("netName") or ""),
                                   "layer": lid, "width": p.get("width") or 0,
                                   "points": pts})
        elif t == "FILL":
            lid = p.get("layerId")
            if _is_copper_layer(lid, layer_names):
                polys = _fill_polys(p.get("path"))
                if polys:
                    pours.append({"net": str(p.get("netName") or ""),
                                  "layer": lid, "polys": polys})
    # Pick THE board ring: the largest CLOSED ring. Cut-outs, holes and edge
    # segments stay separate; merging them fabricates a board that never was.
    bbox = None
    main_ring: dict[str, Any] | None = None
    if outline_rings:
        closed = [r for r in outline_rings if _ring_is_closed(r)]
        pool = closed or outline_rings
        main_ring = max(pool, key=lambda r: _ring_area(r["pts"]))
        outline_pts = main_ring["pts"]
        bbox = _ring_bbox(outline_pts)

    # ---- Copper objects grouped BY NETWORK ---------------------------------
    # Each copper item is reduced to a set of segments (centre line) plus a
    # half-width, so that distances can be measured copper-edge to copper-edge.
    copper: list[dict[str, Any]] = []
    for c in pads:
        w = float(c.get("width") or 0)
        h = float(c.get("height") or 0)
        x, y = c.get("x"), c.get("y")
        if not isinstance(x, (int, float)) or not isinstance(y, (int, float)):
            continue
        hw, hh = w / 2, h / 2
        shape = str(c.get("shape") or "").upper()
        if shape in ("ELLIPSE", "CIRCLE", "ROUND") and abs(w - h) < 1e-6:
            # A round pad is a circle, not a square. Treating it as its
            # bounding box adds up to 41% of phantom copper at the corners and
            # turns a legal 0.15mm clearance into a "negative" gap.
            copper.append({"kind": "pad", "net": c["net"], "num": c.get("num"),
                           "layer": c.get("layer"), "shape": shape,
                           "width": w, "height": h,
                           "x": x, "y": y, "half_width": hw,
                           "edge_segs": False,
                           "segs": [(x, y, x, y)]})
            continue
        copper.append({"kind": "pad", "net": c["net"], "num": c.get("num"),
                       "layer": c.get("layer"), "shape": shape,
                       "width": w, "height": h,
                       "x": x, "y": y, "half_width": max(hw, hh),
                       # segs already trace the copper EDGE; subtracting the
                       # half-width again would double-count it.
                       "edge_segs": True,
                       "segs": [(x - hw, y - hh, x + hw, y - hh),
                                (x + hw, y - hh, x + hw, y + hh),
                                (x + hw, y + hh, x - hw, y + hh),
                                (x - hw, y + hh, x - hw, y - hh)]})
    for c in vias:
        d = float(c.get("diameter") or 0)
        x, y = c.get("x"), c.get("y")
        if not isinstance(x, (int, float)) or not isinstance(y, (int, float)):
            continue
        r = d / 2
        copper.append({"kind": "via", "net": c["net"], "num": None,
                       "layer": None,
                       "x": x, "y": y, "half_width": r,
                       # A via is a circle: measure centre-to-centre, then
                       # subtract its own radius once (not twice).
                       "edge_segs": False,
                       "segs": [(x, y, x, y)]})
    for t in traces:
        pts = t["points"]
        segs = [(pts[i][0], pts[i][1], pts[i + 1][0], pts[i + 1][1])
                for i in range(len(pts) - 1)]
        if not segs:
            continue
        copper.append({"kind": "trace", "net": t["net"], "num": None,
                       "layer": t.get("layer"),
                       "x": pts[0][0], "y": pts[0][1],
                       "half_width": float(t["width"]) / 2,
                       # Track segs are CENTRE lines; half-width must be added.
                       "edge_segs": False,
                       "segs": segs})
    for pr in pours:
        for poly in pr["polys"]:
            segs = [(poly[i][0], poly[i][1], poly[(i + 1) % len(poly)][0],
                     poly[(i + 1) % len(poly)][1]) for i in range(len(poly))]
            copper.append({"kind": "pour", "net": pr["net"], "num": None,
                           "layer": pr.get("layer"),
                           "x": poly[0][0], "y": poly[0][1], "half_width": 0.0,
                           "edge_segs": True,
                           "segs": segs, "polys": [poly]})

    # Copper-to-copper distance between two items, edge to edge.
    def _gap(a: dict[str, Any], b: dict[str, Any]
             ) -> tuple[float | None, tuple[float, float] | None,
                        tuple[float, float] | None]:
        """Conservative minimum copper-edge distance in mil.

        Returns (distance_mil, point_on_a, point_on_b) so a report can DRAW
        the measurement instead of only quoting the number.
        """
        if a["kind"] == "pour" and b["kind"] == "pour":
            best = None
            pa = pb = None
            for poly in b["polys"]:
                for p in a["polys"][0]:
                    d = _poly_point_dist(p[0], p[1], poly)
                    if best is None or d < best:
                        best = d
                        pa, pb = (p[0], p[1]), (p[0], p[1])
            return best, pa, pb
        if a["kind"] == "pour" or b["kind"] == "pour":
            pour, other = (a, b) if a["kind"] == "pour" else (b, a)
            best = None
            pa = pb = None
            for poly in pour["polys"]:
                for seg in other["segs"]:
                    for pt in ((seg[0], seg[1]), (seg[2], seg[3])):
                        d = _poly_point_dist(pt[0], pt[1], poly)
                        if d is not None and (best is None or d < best):
                            best = d
                            pa, pb = pt, pt
            return best, pa, pb
        best = None
        pa = pb = None
        for s1 in a["segs"]:
            for s2 in b["segs"]:
                d = _seg_seg_dist(s1, s2)
                if best is None or d < best:
                    best = d
                    p1, p2 = _seg_closest(s1, s2)
                    pa, pb = p1, p2
        if best is None:
            return None, None, None
        # Only CENTRE-line geometry needs its half-width subtracted. Pads,
        # pours and vias already expose their copper edge (or a centre point
        # with radius), so subtracting again would double-count the width and
        # manufacture negative gaps on perfectly legal layouts.
        extra = (0.0 if a.get("edge_segs") else a["half_width"]) + \
                (0.0 if b.get("edge_segs") else b["half_width"])
        return best - extra, pa, pb

    # ---- Cross-network clearance, measured BETWEEN two named nets ----------
    #
    # PERFORMANCE (2026-12-09): real boards carry thousands of PAD/VIA/LINE
    # objects (one MoH618 board has 1920+1180+8304). The old all-pairs loop
    # did n*(n-1)/2 ~ 60M exact segment-segment calculations and timed out
    # even at 300 s. Copper clearance is a LOCAL property: two objects can
    # only be each other's nearest cross-net neighbour if their bounding
    # boxes are close. We bucket objects into a uniform grid and compare
    # only objects in the same or immediately neighbouring cells.
    #
    # This is a *candidate filter*, not an approximation of the measurement:
    # every surviving pair still goes through the unchanged exact _gap().
    # The filter is conservative — a cell is CELL_MIL wide and we scan a
    # 3x3 neighbourhood, so any pair whose geometry could be closer than
    # CELL_MIL is retained. Objects with no usable geometry fall back to
    # the old all-pairs path so nothing is silently dropped.
    CELL_MIL = 50.0

    def _obj_bbox(c: dict[str, Any]) -> tuple[float, float, float, float] | None:
        xs: list[float] = []
        ys: list[float] = []
        for s in c["segs"]:
            xs.extend((s[0], s[2]))
            ys.extend((s[1], s[3]))
        if not xs:
            return None
        pad = 0.0 if c.get("edge_segs") else c.get("half_width", 0.0) or 0.0
        return (min(xs) - pad, min(ys) - pad,
                max(xs) + pad, max(ys) + pad)

    boxes = [_obj_bbox(c) for c in copper]
    grid: dict[tuple[int, int], list[int]] = {}
    for idx, box in enumerate(boxes):
        if box is None:
            continue
        x0, y0, x1, y1 = box
        gx0, gy0 = math.floor(x0 / CELL_MIL), math.floor(y0 / CELL_MIL)
        gx1, gy1 = math.floor(x1 / CELL_MIL), math.floor(y1 / CELL_MIL)
        for gx in range(gx0, gx1 + 1):
            for gy in range(gy0, gy1 + 1):
                grid.setdefault((gx, gy), []).append(idx)

    def _candidate_indices():
        seen: set[tuple[int, int]] = set()
        for (gx, gy), members in grid.items():
            for dx in (-1, 0, 1):
                for dy in (-1, 0, 1):
                    for i in members:
                        for j in grid.get((gx + dx, gy + dy), ()):
                            if j <= i:
                                continue
                            pair = (i, j)
                            if pair not in seen:
                                seen.add(pair)
                                yield i, j
        # Objects whose geometry could not be boxed still get the exact test.
        orphan = [i for i, b in enumerate(boxes) if b is None]
        for pos, i in enumerate(orphan):
            for j in orphan[pos + 1:]:
                yield i, j
            for j in range(len(copper)):
                if boxes[j] is not None:
                    yield min(i, j), max(i, j)

    pairs: list[dict[str, Any]] = []
    for i, j in _candidate_indices():
            a, b = copper[i], copper[j]
            if not a["net"] or not b["net"] or a["net"] == b["net"]:
                continue
            la, lb = a.get("layer"), b.get("layer")
            if (la is not None and lb is not None and la != lb
                    and a["kind"] != "via" and b["kind"] != "via"):
                continue
            # A second, exact bbox pre-filter: grid cells are coarse; reject
            # pairs whose boxes are farther apart than CELL_MIL before doing
            # the expensive segment math. Distance between axis-aligned boxes.
            ba, bb = boxes[i], boxes[j]
            if ba is not None and bb is not None:
                dx = max(ba[0] - bb[2], bb[0] - ba[2], 0.0)
                dy = max(ba[1] - bb[3], bb[1] - ba[3], 0.0)
                if dx > CELL_MIL or dy > CELL_MIL:
                    continue
            edge_mil, pa, pb = _gap(a, b)
            if edge_mil is None:
                continue
            pairs.append({"a": {"kind": a["kind"], "net": a["net"], "num": a.get("num"),
                                "layer": a.get("layer"),
                                "shape": a.get("shape"), "w": a.get("width"),
                                "h": a.get("height")},
                          "b": {"kind": b["kind"], "net": b["net"], "num": b.get("num"),
                                "layer": b.get("layer"),
                                "shape": b.get("shape"), "w": b.get("width"),
                                "h": b.get("height")},
                          "edge_mil": round(edge_mil, 2),
                          "edge_mm": round(edge_mil * 0.0254, 3),
                          "pa": [round(pa[0], 2), round(pa[1], 2)] if pa else None,
                          "pb": [round(pb[0], 2), round(pb[1], 2)] if pb else None})
    pairs.sort(key=lambda p: p["edge_mil"])

    # A negative gap is either a real conflict or a parsing error, and a bare
    # count cannot tell them apart. Keep the offending pairs verbatim so the
    # reader can group them by copper type / layer / shape and see the pattern.
    pairs_negative = [p for p in pairs if p["edge_mil"] < 0][:400]

    # Per-net-pair minimum, so a rule can ask "how far is net A from net B?"
    by_pair: dict[str, dict[str, Any]] = {}
    for p in pairs:
        key = "|".join(sorted([p["a"]["net"], p["b"]["net"]]))
        if key not in by_pair:
            by_pair[key] = p

    # Does the chosen board ring actually cover the copper? If their boxes are
    # disjoint, the file mixes two coordinate systems (board vs company) and a
    # board-edge number would be arithmetic on incompatible origins.
    copper_bbox = None
    if copper:
        cxs: list[float] = []
        cys: list[float] = []
        for c in copper:
            for s in c["segs"]:
                cxs.extend((s[0], s[2]))
                cys.extend((s[1], s[3]))
        copper_bbox = {"xmin": min(cxs), "xmax": max(cxs),
                       "ymin": min(cys), "ymax": max(cys)}
    # ---- Resolve what a rectangular ["R", a, b, c, d] outline MEANS --------
    # Editor builds disagree: some store two opposite corners, others one
    # corner plus width/height. Rather than hard-code one guess per version,
    # score each reading by how much of the board's own copper it encloses.
    # The winner is reported, so a reader can see which reading was used.
    copper_points: list[tuple[float, float]] = []
    for c in copper:
        for sg in c["segs"]:
            copper_points.append((sg[0], sg[1]))
            copper_points.append((sg[2], sg[3]))

    def _coverage(box: dict[str, float]) -> float:
        if not copper_points:
            return 0.0
        hit = sum(1 for x, y in copper_points
                  if box["xmin"] - 1.0 <= x <= box["xmax"] + 1.0
                  and box["ymin"] - 1.0 <= y <= box["ymax"] + 1.0)
        return hit / len(copper_points)

    rect_reading = "corners"
    outline_coverage = None
    if main_ring is not None and main_ring.get("r_params"):
        a, b, c_, d_ = main_ring["r_params"]
        readings = [("corners", (a, b, c_, d_)),
                    ("corner+size-y-down", (a, b, a + c_, b - d_)),
                    ("corner+size-y-up", (a, b, a + c_, b + d_))]
        scored: list[tuple[float, float, str, dict[str, float]]] = []
        for name, (ax, ay, bx, by) in readings:
            box = {"xmin": min(ax, bx), "xmax": max(ax, bx),
                   "ymin": min(ay, by), "ymax": max(ay, by)}
            cov = _coverage(box)
            area = (box["xmax"] - box["xmin"]) * (box["ymax"] - box["ymin"])
            scored.append((cov, -area, name, box))
        cov, _neg_area, name, box = max(scored, key=lambda t: (t[0], t[1]))
        if copper_points and cov > 0.5:
            rect_reading = name
            outline_coverage = round(cov, 4)
            main_ring = {"kind": "R", "closed_by_shape": True,
                         "pts": [(box["xmin"], box["ymin"]), (box["xmax"], box["ymin"]),
                                 (box["xmax"], box["ymax"]), (box["xmin"], box["ymax"])]}
            outline_pts = main_ring["pts"]
            bbox = _ring_bbox(outline_pts)
    if outline_coverage is None and bbox:
        outline_coverage = round(_coverage(bbox), 4)

    # Bounding boxes can still touch at one corner while the copper as a whole
    # lives in a different coordinate system. Compare the CENTRE of the copper
    # cloud with the board ring instead: if it falls outside the ring's box,
    # the two were never drawn in the same origin.
    coordinate_mismatch = False
    if bbox and copper_bbox:
        ob_cx = (bbox["xmin"] + bbox["xmax"]) / 2.0
        ob_cy = (bbox["ymin"] + bbox["ymax"]) / 2.0
        cb_cx = (copper_bbox["xmin"] + copper_bbox["xmax"]) / 2.0
        cb_cy = (copper_bbox["ymin"] + copper_bbox["ymax"]) / 2.0
        coordinate_mismatch = not (bbox["xmin"] <= cb_cx <= bbox["xmax"]
                                   and bbox["ymin"] <= cb_cy <= bbox["ymax"])

    # ---- Copper-to-board-edge distance, attributed to its own net ----------
    edge_distances: list[dict[str, Any]] = []
    if bbox:
        for c in copper:
            x, y = c.get("x"), c.get("y")
            if not isinstance(x, (int, float)) or not isinstance(y, (int, float)):
                continue
            hw = c.get("half_width") or 0
            hh = c.get("half_width") or 0
            dx = min(x - bbox["xmin"], bbox["xmax"] - x) - hw
            dy = min(y - bbox["ymin"], bbox["ymax"] - y) - hh
            d_mil = min(dx, dy)
            edge_distances.append({"kind": c["kind"], "net": c["net"],
                                   "num": c.get("num"), "x": x, "y": y,
                                   "edge_mil": round(d_mil, 2),
                                   "edge_mm": round(d_mil * 0.0254, 3)})
        edge_distances.sort(key=lambda d: d["edge_mil"])

    copper_by_net: dict[str, dict[str, int]] = {}
    for c in copper:
        e = copper_by_net.setdefault(c["net"], {"pad": 0, "via": 0, "trace": 0, "pour": 0})
        e[c["kind"]] += 1

    # Measurement integrity is recorded alongside the raw numbers. A raw
    # measurement may be wrong (mixed coordinate systems, a 3-point outline);
    # the report layer must be able to tell "measured" from "parsed wrong".
    unique_outline = list(dict.fromkeys(
        (round(x, 4), round(y, 4)) for x, y in outline_pts))
    outline_area = 0.0
    for (x1, y1), (x2, y2) in zip(unique_outline,
                                  unique_outline[1:] + unique_outline[:1]):
        outline_area += x1 * y2 - x2 * y1
    integrity = {
        "negative_cross_net_gap_count": sum(1 for p in pairs if p["edge_mil"] < 0),
        "negative_cross_net_gap_pairs": pairs_negative,
        "outline_unique_points": len(unique_outline),
        "outline_closed": bool(main_ring
                               and _ring_is_closed(main_ring)
                               and abs(outline_area) > 0),
        "outline_rings": len(outline_rings),
        "outline_rect_reading": rect_reading,
        "outline_holes": len(outline_holes),
        "outline_bbox": bbox,
        "copper_bbox": copper_bbox,
        "outline_coordinate_mismatch": coordinate_mismatch,
        "outline_coverage": outline_coverage,
    }

    return {"path": str(path), "bytes": path.stat().st_size,
            "pads": pads, "vias": vias,
            "traces": traces, "pours": pours,
            "measurement_integrity": integrity,
            "outline_points": len(outline_pts), "outline_layer": "OUTLINE (layerId=11)",
            "outline_rect_reading": rect_reading,
            # the actual board polygon, so a report can DRAW the board
            "outline_polygon": [[float(x), float(y)] for x, y in outline_pts],
            # every OUTLINE primitive, kept separate: edge / cut-out / hole
            "outline_rings": [{"kind": r["kind"], "points": len(r["pts"]),
                               "closed": _ring_is_closed(r),
                               "bbox": _ring_bbox(r["pts"])}
                              for r in outline_rings],
            "outline_holes": outline_holes,
            "bbox_mil": bbox, "edge_distances": edge_distances[:20],
            "min_pad_to_edge_mm": edge_distances[0]["edge_mm"] if edge_distances else None,
            "min_pad_to_edge_owner": ({"kind": edge_distances[0]["kind"],
                                       "net": edge_distances[0]["net"],
                                       "num": edge_distances[0]["num"]}
                                      if edge_distances else None),
            "nets_declared": net_names,
            "copper_by_net": copper_by_net,
            "cross_net_pairs": pairs[:30],
            "cross_net_pair_count": len(pairs),
            "cross_net_by_pair": by_pair,
            "min_cross_net_edge_mm": pairs[0]["edge_mm"] if pairs else None}


def evaluate_geometry_gate(facts: dict[str, Any],
                           topology: dict[str, Any] | None = None) -> dict[str, Any]:
    """Decide whether PCB geometry may be reported as a *measurement*.

    Three independent gates, all physical/evidence based:

    1. The connectivity graph must exist. Copper carrying a `netName` string
       is NOT proof of a net when the pin->net graph is empty; otherwise a
       report would claim "0 nets rebuilt" and still print a cross-net table.
    2. Two copper shapes of different nets on one layer cannot overlap.
       A negative edge gap means the parser mixed coordinate systems, so the
       whole table is rejected as a parse failure -- never published as a
       short circuit, never clamped to zero.
    3. A board outline with fewer than four distinct points (or zero area)
       cannot bound an area, so copper-to-edge conclusions are withheld.

    The raw numbers are kept in facts for debugging; this gate only controls
    whether they are allowed to become a *conclusion*.
    """
    geo = facts.get("pcb_geometry") or {}
    if not geo:
        return {"status": "no_geometry", "cross_net_trusted": False,
                "board_edge_trusted": False, "nets_reconstructed": 0,
                "negative_gap_count": 0, "reasons": ["工程中没有 .epcb2 几何数据"]}

    integ = geo.get("measurement_integrity") or {}
    nets = ((topology or {}).get("nets") or {})
    nets_reconstructed = len(nets)
    copper_nets = [n for n in (geo.get("copper_by_net") or {}) if n]
    pcb_net_count = len(copper_nets)
    neg = int(integ.get("negative_cross_net_gap_count") or 0)
    reasons: list[str] = []

    if nets_reconstructed == 0:
        reasons.append("引脚级连通图为 0；跨网络结论仅依据 .epcb2 的铜网络属性")
    if neg > 0:
        reasons.append(f"跨网络铜箔边缘间距出现 {neg} 个负值，"
                       "违反物理不变量，判定为解析失败")

    # A PCB-only project legitimately has no pin-level graph, but its copper
    # still carries the editor's real net names. That is weaker evidence than
    # a reconstructed graph, so it is only accepted when the physical
    # invariant (no negative gap) holds. Coordinate failures are rejected.
    has_pairs = bool(geo.get("cross_net_by_pair"))
    cross_ok = neg == 0 and has_pairs and (nets_reconstructed > 0 or pcb_net_count > 0)
    if not cross_ok and not reasons:
        reasons.append("没有可测的跨网络铜箔对")

    outline_pts = int(geo.get("outline_points") or 0)
    mismatch = bool(integ.get("outline_coordinate_mismatch"))
    coverage = integ.get("outline_coverage")
    # Any copper outside the outline means the outline is partial (panel, or a
    # connector that really overhangs) -- not that the pad is a defect. Board
    # edge conclusions need the whole board, so one stray object is enough to
    # withhold them. Under-claiming beats a fabricated "-6.6 mm off board".
    coverage_bad = coverage is not None and float(coverage) < 0.999
    edge_ok = (bool(integ.get("outline_closed")) and outline_pts >= 4
               and not mismatch and not coverage_bad)
    if not edge_ok:
        # Both diagnoses can be true at once (a foreign coordinate system makes
        # the coverage collapse), and both are useful: the mismatch says WHY,
        # the coverage says HOW MUCH copper is outside. Report whichever apply
        # instead of hiding one behind the other.
        if mismatch:
            ob = integ.get("outline_bbox") or {}
            cb = integ.get("copper_bbox") or {}
            reasons.append(
                "板框与铜箔坐标范围不重叠（轮廓 x[%s,%s] vs 铜 x[%s,%s]），"
                "板边间距未判定" % (
                    round(float(ob.get("xmin", 0)), 1), round(float(ob.get("xmax", 0)), 1),
                    round(float(cb.get("xmin", 0)), 1), round(float(cb.get("xmax", 0)), 1)))
        if coverage_bad:
            reasons.append(
                "板框只覆盖 %.1f%% 的铜箔，有铜落在板框外（可能是拼版或多板工程），"
                "板边间距未判定" % (float(coverage) * 100.0))
        if not mismatch and not coverage_bad:
            reasons.append(f"板框只有 {outline_pts} 点或未闭合，板边间距未判定")

    return {"status": "trusted" if (cross_ok or edge_ok) else "unmeasured",
            "cross_net_trusted": cross_ok,
            "board_edge_trusted": edge_ok,
            "nets_reconstructed": nets_reconstructed,
            "pcb_copper_nets": pcb_net_count,
            "negative_gap_count": neg,
            "outline_points": outline_pts,
            "reasons": reasons}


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
            if comp is None and "netlist_source" not in result["evidence"] and "?" not in ref:
                # V3 .epro2 archives have no separate editor_netlist.json, but
                # the SYMBOL ATTRs carry the same vendor-grade facts
                # (Manufacturer Part / Supplier Part / Footprint). Use them
                # instead of requiring a hand-written declaration. Library
                # placeholders ("U?") are NOT real instances and must stay
                # silent on a known-good board.
                a = part.get("attrs") or {}
                comp = {"ref": ref,
                        "part": str(a.get("Manufacturer Part") or part.get("part") or ""),
                        # A V3 archive names the footprint by UUID; the human
                        # package ("0402") is the supplier footprint. Rules read
                        # the latter, so prefer it and keep the id available.
                        "footprint": str(a.get("Supplier Footprint")
                                         or a.get("Footprint") or ""),
                        "footprint_id": str(a.get("Footprint") or ""),
                        "datasheet": str(a.get("Datasheet") or ""),
                        "supplier_part": str(a.get("Supplier Part") or ""),
                        "lcsc_part_name": str(a.get("LCSC Part Name") or ""),
                        "description": str(a.get("Description") or ""),
                        "props": dict(a), "net_id": ""}
                result["components"].append(comp)
                result["source_files"].append(str(sch))
            if comp is not None:
                comp["partId"] = part["partId"]
                if part.get("library_part"):
                    # Symbol pins are stored per LIBRARY part and in symbol-local
                    # coordinates; the placed instance only adds origin/rotation.
                    # Record the library link here; absolute positions are
                    # rebuilt by connectivity.py, which owns the geometry.
                    comp["library_part"] = part["library_part"]
                want = part.get("library_part") or part["partId"]
                comp["pins"] = [p for p in s["pins"] if p["partId"] == want]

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
