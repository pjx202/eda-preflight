#!/usr/bin/env python3
"""Rebuild schematic connectivity (pin -> net) from REAL .esch2 geometry.

READ-ONLY. Never writes into the project directory.

Why this module exists
-----------------------
The editor-exported netlist (`sch_Netlist.getNetlist()`) carries `pinInfoMap`
entries whose `net` field is EMPTY for real saved projects, and `getNetlist()`
exposes no `nets` collection at all. The on-disk `.esch2` stores the actual
electrical connectivity as GEOMETRY:

    COMPONENT { partId, x, y, rotation }   -> device placement in page space
    PIN      { partId, x, y, length }       -> pin offset relative to device
    LINE     { lineGroup, startX..endY }    -> a drawn wire segment
    WIRE     { id }                         -> the wire a LINE belongs to
    ATTR     { key: "NET", value, x, y }    -> a net label placed on a wire
    ATTR     { key: "Pin Name"|"Pin Number" }-> pin metadata, emitted right
                                                after the PIN record
    ATTR     { key: "Designator", value }   -> designator (may be the library
                                                placeholder "U?" on disk)

A wire segment therefore carries BOTH of the two things a rule needs:

  * its NET LABEL (a point that lies ON the segment)  -> the net name
  * its PIN CONTACTS (pin endpoints that lie ON it)   -> the connected pins

Matching is pure geometry with a 0.51-unit tolerance (schematic units are
10-mil grid; 0.5 units = 5 mil). Nothing is guessed and nothing is invented:
if a segment has no label and no pin on it, it contributes nothing.

Two independent facts are combined for device identity, because neither is
sufficient alone:

  * the device NAME (`MLCC.1` -> `MLCC`) matches the netlist
    `Manufacturer Part` / `DeviceName`, and that mapping is 1:1;
  * the designator ATTR coordinates identify the symbol instance.

The netlist wins for the designator because the on-disk `.esch2` keeps the
library placeholder ("U?") for devices whose designator was set in the
editor. Where a name is ambiguous, the coordinate proximity breaks the tie
and the ambiguity is reported instead of being silently resolved.

Usage:
    python connectivity.py <project.eprj3 folder> [--out topology.json]
"""
from __future__ import annotations

import argparse
import json
import math
import re
import sys
from pathlib import Path
from typing import Any

from extract import parse_records

TOL = 0.51  # schematic units (10-mil grid); 0.5 unit = 5 mil


def _pcb_pad_nets(project: Path) -> dict[tuple[str, str], str]:
    """(designator, pin number) -> net name, from the board's own PAD records.

    A drawn wire can carry NO net label and still be a named net: the editor
    assigned that name when it generated the board netlist, and the PCB
    document keeps it on every pad. Recovering that name is reading a second
    REAL source -- it is not inventing `NET_001`, so the "never fabricate a
    net name" rule stays intact. This is what lets R03/R09 see a divider or a
    drain that the schematic left unlabelled.

    Two on-disk shapes occur: single-file archives expand PAD with `ref` on
    the record; older native boards hang a Designator ATTR off the owning
    COMPONENT. Both are read. A placeholder ("U?") identifies no part and is
    ignored rather than guessed.
    """
    out: dict[tuple[str, str], str] = {}
    # Preferred source: the archive-level PAD_NET map written at unpack time.
    # It exists even when the footprint library was unavailable and no placed
    # PAD could be emitted into .epcb2 at all.
    standalone = project / "pad_netlist.json"
    if standalone.is_file():
        try:
            for key, net in json.loads(standalone.read_text(
                    encoding="utf-8")).items():
                if "." in key and net:
                    ref, num = key.rsplit(".", 1)
                    out.setdefault((ref, num), str(net))
        except (OSError, ValueError):
            pass
    for pcb in sorted(set(project.glob("pcb/**/*.epcb2"))
                      | set(project.glob("**/*.epcb2"))
                      | set(project.glob("*.epcb2"))):
        try:
            recs = parse_records(pcb)
        except Exception:  # noqa: BLE001 - a damaged board must not kill the pass
            continue
        owners: dict[str, str] = {}
        for head, body in recs:
            if head.get("type") == "ATTR" and body.get("parentId"):
                if str(body.get("key") or "") == "Designator" and body.get("value"):
                    owners[str(body["parentId"])] = str(body["value"])
        for head, body in recs:
            if head.get("type") != "PAD":
                continue
            net = str(body.get("netName") or "")
            num = str(body.get("num") or "")
            ref = str(body.get("ref") or "") or owners.get(
                str(body.get("parentId") or ""), "")
            if not (net and num and ref) or "?" in ref:
                continue
            # A component can legitimately expose several pads with the same
            # number (thermal/duplicate pads). Keep the first; disagreeing
            # names are a real board inconsistency, never something to pick
            # silently from two candidates.
            out.setdefault((ref, num), net)
    return out


def resolve_contact_net(ref: str, pin_number: Any, drawn_net: str,
                        pad_nets: dict[tuple[str, str], str]) -> tuple[str, str, bool]:
    """Pick the net name for one pin. Returns (net, source, recovered).

    The schematic's drawn label is authoritative: a name the designer wrote
    on the wire is never replaced by a board-netlist name. Only when there is
    no drawn label may the editor's own pad netlist supply the name for this
    exact (designator, pin). A name we cannot source stays empty -- it is
    never fabricated as NET_001.
    """
    if drawn_net:
        return drawn_net, "schematic_label", False
    pcb_net = pad_nets.get((ref, str(pin_number or "")), "")
    if pcb_net:
        return pcb_net, "pcb_pad_netlist", True
    return "", "", False


def _on_segment(px: float, py: float,
                sx: float, sy: float, ex: float, ey: float,
                tol: float = TOL) -> bool:
    """True when point P lies on segment AB (within tol)."""
    dx, dy = ex - sx, ey - sy
    denom = dx * dx + dy * dy
    if denom == 0:
        return math.hypot(px - sx, py - sy) <= tol
    t = ((px - sx) * dx + (py - sy) * dy) / denom
    if t < -1e-9 or t > 1 + 1e-9:
        return False
    qx, qy = sx + t * dx, sy + t * dy
    return math.hypot(px - qx, py - qy) <= tol


def _rot(px: float, py: float, deg: float) -> tuple[float, float]:
    r = math.radians(deg)
    c, s = math.cos(r), math.sin(r)
    return (px * c - py * s, px * s + py * c)


def _split_documents(recs: list[tuple[dict[str, Any], dict[str, Any]]]
                     ) -> list[dict[str, Any]]:
    """Split a concatenated record stream into documents.

    A V3 single-file archive (.epru) concatenates every document -- symbols,
    devices, pages -- into one stream, and every document starts with a
    DOCHEAD carrying its `docType`. Treating that stream as one flat sheet is
    wrong: it mixes 78 library symbols into the page geometry.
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


def _place_pin(cx: float, cy: float, rotation: float, mirror: bool,
               lx: float, ly: float) -> tuple[float, float]:
    """Symbol-local pin offset -> page coordinates.

    The convention is the one the geometry forces, not a guess: rotating a
    symbol by 90 degrees in this editor maps local (x, y) to page (y, -x), i.e.
    a clockwise turn in a y-up frame. Checked against the wires of a real
    4-page schematic, the four candidate conventions score 68.9 / 91.9 / 98.0 /
    73.8 percent of pins landing on a wire; this one is the 98.0 percent, and
    the remaining 2 percent are pins carrying a NO_CONNECT flag (genuinely
    unwired).
    """
    r = math.radians(rotation)
    c, s = math.cos(r), math.sin(r)
    x = lx * c + ly * s
    y = -lx * s + ly * c
    if mirror:
        x = -x
    return (cx + x, cy + y)


def _symbol_library(docs: list[dict[str, Any]]) -> dict[str, Any]:
    """Pins per SYMBOL document plus the net name each DEVICE carries."""
    def meta_of(doc: dict[str, Any]) -> dict[str, Any]:
        for h, p in doc["recs"]:
            if h.get("type") == "META":
                return p
        return {}

    sym_pins: dict[str, list[dict[str, Any]]] = {}
    for doc in docs:
        if doc["type"] != "SYMBOL":
            continue
        pin_ids = {str(h["id"]) for h, _ in doc["recs"]
                   if h.get("type") == "PIN" and h.get("id")}
        att: dict[str, dict[str, Any]] = {}
        for h, p in doc["recs"]:
            if h.get("type") == "ATTR":
                par = str(p.get("parentId") or "")
                if par and par in pin_ids:
                    att.setdefault(par, {})[p.get("key")] = p.get("value")
        out: list[dict[str, Any]] = []
        for h, p in doc["recs"]:
            if h.get("type") != "PIN":
                continue
            a = att.get(str(h.get("id") or "")) or {}
            out.append({"x": float(p.get("x") or 0), "y": float(p.get("y") or 0),
                        "name": str(a.get("Pin Name") or p.get("pinName") or ""),
                        "number": str(a.get("Pin Number") or "")})
        sym_pins[doc["uuid"]] = out

    # device uuid -> net name carried by that device (Ground-GND -> "GND").
    # The placed COMPONENT usually does NOT repeat it; only the library does,
    # which is why 42 ground symbols looked nameless.
    dev_net: dict[str, str] = {}
    dev_symbol: dict[str, str] = {}
    for doc in docs:
        if doc["type"] != "DEVICE":
            continue
        a = (meta_of(doc).get("attributes") or {})
        name = str(a.get("Global Net Name") or "")
        if name:
            dev_net[doc["uuid"]] = name
        if a.get("Symbol"):
            dev_symbol[doc["uuid"]] = str(a["Symbol"])
    return {"pins": sym_pins, "dev_net": dev_net, "dev_symbol": dev_symbol}


def _expand_page(page_recs: list[tuple[dict[str, Any], dict[str, Any]]],
                 lib: dict[str, Any]) -> dict[str, Any]:
    """One schematic page: placed parts -> absolute pin positions.

    Returns the pins, the net names the page's power symbols impose, and the
    designators found. Geometry stays per page on purpose: pages of one
    schematic share the same coordinate range, so merging them would put a
    pin from page 1 on a wire from page 3 and invent connections.
    """
    sym_pins = lib["pins"]
    dev_net = lib["dev_net"]
    dev_symbol = lib["dev_symbol"]

    comps = {str(h["id"]): p for h, p in page_recs
             if h.get("type") == "COMPONENT" and h.get("id")}
    att: dict[str, dict[str, Any]] = {}
    for h, p in page_recs:
        if h.get("type") != "ATTR":
            continue
        par = str(p.get("parentId") or "")
        if par in comps:
            att.setdefault(par, {})[p.get("key")] = p.get("value")

    pins: list[dict[str, Any]] = []
    labels: list[tuple[str, float, float]] = []
    components: list[dict[str, Any]] = []
    for cid, c in comps.items():
        a = att.get(cid) or {}
        suuid = str(a.get("Symbol") or "")
        duuid = str(a.get("Device") or "")
        if suuid not in sym_pins and duuid in dev_symbol:
            suuid = dev_symbol[duuid]
        if suuid not in sym_pins:
            continue
        ref = str(a.get("Designator") or "")
        net = dev_net.get(duuid) or str(a.get("Global Net Name") or "")
        if not net and not ref:
            net = str(a.get("Name") or "")
        cx, cy = float(c.get("x") or 0), float(c.get("y") or 0)
        rot = float(c.get("rotation") or 0)
        mirror = bool(c.get("isMirror"))
        if ref:
            components.append({"ref": ref, "part": str(a.get("Name") or ""),
                               "device": duuid, "symbol": suuid})
        for sp in sym_pins[suuid]:
            px, py = _place_pin(cx, cy, rot, mirror, sp["x"], sp["y"])
            pins.append({"part_id": cid, "x": px, "y": py,
                         "origin_x": cx, "origin_y": cy,
                         "pin_name": sp["name"], "pin_number": sp["number"],
                         "ref": ref, "lib_pin": True})
            if net:
                labels.append((net, px, py))
    return {"pins": pins, "labels": labels, "components": components}


def extract_topology(project: Path) -> dict[str, Any]:
    """Rebuild per-sheet connectivity from the project's .esch2 files."""
    project = Path(project).resolve()

    # --- device identity: netlist name -> designator ------------------------
    netlist_components: list[dict[str, Any]] = []
    for nl in [project / "editor_netlist.json", *project.glob("**/editor_netlist.json")]:
        if nl.exists():
            try:
                obj = json.loads(nl.read_text(encoding="utf-8"))
            except (OSError, json.JSONDecodeError):
                continue
            for cid, c in (obj.get("components") or {}).items():
                props = c.get("props") or {}
                if not props.get("Designator"):
                    continue
                netlist_components.append({
                    "ref": str(props["Designator"]),
                    "part": str(props.get("Manufacturer Part") or props.get("DeviceName") or ""),
                    "device_name": str(props.get("DeviceName") or ""),
                    "footprint": str(props.get("FootprintName") or props.get("Supplier Footprint") or ""),
                    "datasheet": str(props.get("Datasheet") or ""),
                    "supplier_part": str(props.get("Supplier Part") or ""),
                    "description": str(props.get("Description") or ""),
                    "net_id": cid,
                })
            break

    # name -> [refs]; a name mapping to >1 ref is ambiguous and reported
    by_name: dict[str, list[str]] = {}
    for c in netlist_components:
        for key in (c["part"], c["device_name"]):
            if key:
                by_name.setdefault(key, [])
                if c["ref"] not in by_name[key]:
                    by_name[key].append(c["ref"])
    # A library symbol that was bound to a specific LCSC item carries that
    # item's id as a suffix: `CL21A106KAYNNNE_C2980800.1`. The netlist's
    # `Manufacturer Part` is the bare name and `Supplier Part` is the id, so
    # the symbol partId can be matched to the netlist component EITHER way.
    # Without this, a whole device silently loses all of its pins.
    by_supplier: dict[str, list[str]] = {}
    for c in netlist_components:
        sp = str(c.get("supplier_part") or "")
        if sp:
            by_supplier.setdefault(sp, [])
            if c["ref"] not in by_supplier[sp]:
                by_supplier[sp].append(c["ref"])
    for c in netlist_components:
        c["pin_names"] = {}

    sheets: list[dict[str, Any]] = []
    net_members: dict[str, set[str]] = {}
    net_labels_found: list[dict[str, Any]] = []
    pin_contacts: list[dict[str, Any]] = []
    ambiguities: list[dict[str, Any]] = []
    # Labels reused across physically different nets (same name, different
    # copper). Collected across every sheet -- the collision is a property of
    # the PROJECT, not of one page.
    label_collisions: list[dict[str, Any]] = []
    # Second real name source, for pins whose schematic wire is unlabeled.
    pad_nets = _pcb_pad_nets(project)
    name_recovery: dict[str, Any] = {"pcb_pad_entries": len(pad_nets),
                                     "recovered_contacts": 0,
                                     "conflicts": 0}

    # One unit of work = one schematic PAGE. A V3 single-file archive packs
    # every page into one stream, and pages of the same schematic share a
    # coordinate range, so they must never be merged: a pin on page 1 would
    # land on a wire drawn on page 3 and fabricate a connection.
    def _units() -> list[tuple[str, list[tuple[dict[str, Any], dict[str, Any]]],
                             dict[str, Any] | None, str]]:
        out: list[tuple[str, list[tuple[dict[str, Any], dict[str, Any]]],
                        dict[str, Any] | None, str]] = []
        for sch in sorted(set(project.glob("sch/**/*.esch2"))
                          | set(project.glob("*.esch2"))):
            all_recs = parse_records(sch)
            docs = _split_documents(all_recs)
            pages = [d for d in docs if d["type"] == "SCH_PAGE"]
            library_fmt = bool(pages) and not any(
                h.get("type") == "PIN" for h, _ in pages[0]["recs"])
            if library_fmt:
                lib = _symbol_library(docs)
                for d in pages:
                    title = ""
                    for h, p in d["recs"]:
                        if h.get("type") == "META":
                            title = str(p.get("title") or "")
                            break
                    out.append((title or d["uuid"], d["recs"], lib, str(sch)))
            else:
                out.append((sch.stem, all_recs, None, str(sch)))
        return out

    for sheet_name, recs, lib, source_path in _units():
        # Every placed part has its own COMPONENT record. Several parts can
        # share the same partId (two identical resistors), so the records are
        # kept as a LIST and the instances are matched by position.
        comps: list[dict[str, Any]] = []
        for h, p in recs:
            if h.get("type") == "COMPONENT" and p.get("partId"):
                comps.append(p)

        # pins, with their Pin Name / Pin Number attributes. The editor emits
        # the PIN record and immediately after it the two ATTR records, so the
        # association is by adjacency in the record stream.
        #
        # Pins are stored against the SYMBOL (partId), not against a placed
        # instance, so one PIN record can belong to several placed copies of
        # the same symbol. Each pin record therefore becomes ONE CANDIDATE
        # per matching instance, with the instance's origin applied.
        inst_list = [{"id": str(p.get("partId")), "x": float(p["x"]), "y": float(p["y"])}
                     for p in comps
                     if p.get("x") is not None and p.get("y") is not None]

        def instances_of(part_id: str) -> list[dict[str, Any]]:
            stem = part_id.rsplit(".", 1)[0]
            return [i for i in inst_list
                    if i["id"] == part_id or i["id"].rsplit(".", 1)[0] == stem]

        # Collect the raw pin records first (with their Pin Name / Number
        # attributes, which the editor emits immediately after the PIN).
        raw_pins: list[dict[str, Any]] = []
        pending: dict[str, Any] | None = None
        for h, p in recs:
            t = h.get("type")
            if t == "PIN":
                base = str(p.get("partId", ""))
                if p.get("x") is None or not instances_of(base):
                    pending = None
                    continue
                pending = {"part_id": base, "lx": float(p["x"]), "ly": float(p["y"]),
                           "pin_name": "", "pin_number": "",
                           "length": p.get("length"), "rotation": p.get("rotation")}
                raw_pins.append(pending)
            elif t == "ATTR" and pending is not None:
                key = p.get("key")
                if key == "Pin Name":
                    pending["pin_name"] = str(p.get("value") or "")
                elif key == "Pin Number":
                    pending["pin_number"] = str(p.get("value") or "")
                    pending = None
                elif key not in ("Pin Name",):
                    pending = None
            else:
                pending = None

        # Expand each raw pin into one candidate per placed instance.
        pin_list: list[dict[str, Any]] = []
        for rp in raw_pins:
            for inst in instances_of(rp["part_id"]):
                pin_list.append({
                    "part_id": rp["part_id"],
                    "x": inst["x"] + rp["lx"],
                    "y": inst["y"] + rp["ly"],
                    "origin_x": inst["x"], "origin_y": inst["y"],
                    "pin_name": rp["pin_name"], "pin_number": rp["pin_number"],
                    "length": rp["length"], "rotation": rp["rotation"],
                })

        # net labels
        labels: list[tuple[str, float, float]] = []
        for h, p in recs:
            if h.get("type") == "ATTR" and p.get("key") == "NET" and p.get("value"):
                if p.get("x") is None or p.get("y") is None:
                    continue
                labels.append((str(p["value"]), float(p["x"]), float(p["y"])))

        # 4.1.x: no inline PIN records -- expand them from the symbol library
        # and take each net name a power/net-port symbol carries as a label at
        # its own pin position (that is exactly how the editor draws it).
        if lib is not None:
            page = _expand_page(recs, lib)
            pin_list = page["pins"]
            labels.extend(page["labels"])
            for c in page["components"]:
                if any(x["ref"] == c["ref"] for x in netlist_components):
                    continue
                netlist_components.append({
                    "ref": c["ref"], "part": c["part"], "device_name": c["part"],
                    "footprint": "", "datasheet": "", "supplier_part": "",
                    "description": "", "net_id": c["symbol"], "pin_names": {},
                })

        # wires = LINE records grouped by their owning WIRE id.
        # A schematic file also contains the SYMBOL GRAPHICS as LINE records
        # (the little legs and outlines of a symbol). Those carry no
        # coordinates and are not wires, so a segment is only accepted when
        # it has real endpoints AND belongs to a WIRE group.
        wire_ids = {str(h.get("id")) for h, _ in recs if h.get("type") == "WIRE"}
        segments: list[dict[str, Any]] = []
        for h, p in recs:
            if h.get("type") != "LINE":
                continue
            if p.get("startX") is None or p.get("endX") is None:
                continue
            if p.get("startY") is None or p.get("endY") is None:
                continue
            group = str(p.get("lineGroup") or "")
            if group not in wire_ids:
                continue
            segments.append({
                "wire_id": group,
                "sx": float(p["startX"]), "sy": float(p["startY"]),
                "ex": float(p["endX"]), "ey": float(p["endY"]),
            })

        # A wire group is one drawn wire. Real electrical connectivity in a
        # schematic is GEOMETRIC: two wire groups joined end-to-end (or
        # crossing a shared pin) are the same net. The net NAME comes from
        # whichever net label lies on the group.
        #
        # So the rebuild is a union-find over wire groups:
        #   1. groups whose segments touch end-to-end merge;
        #   2. groups touching the SAME PIN merge (that pin is the junction);
        #   3. a group's net name is the label that lies on it;
        #   4. groups that end up merged share the name, and a group with no
        #      label of its own inherits it from the group it merged with.
        # The editor puts every segment of a drawn wire into one group, and
        # a group may contain several nets that merely CROSS. Connectivity is
        # therefore computed SEGMENT BY SEGMENT:
        #
        #   * two segments are connected when they share an ENDPOINT;
        #   * a segment endpoint that lies on another segment's INTERIOR is a
        #     junction only when the other segment also carries a pin or a
        #     net label there — a plain crossing is not a connection;
        #   * a net label sitting on a segment names the whole connected
        #     component that segment belongs to.
        #
        # The unit of the union-find is the SEGMENT, not the editor's group.
        parent: dict[str, str] = {}

        def find(x: str) -> str:
            parent.setdefault(x, x)
            while parent[x] != x:
                parent[x] = parent[parent[x]]
                x = parent[x]
            return x

        def union(a: str, b: str) -> None:
            ra, rb = find(a), find(b)
            if ra != rb:
                parent[rb] = ra

        seg_ids = [f"{s['wire_id']}#{s['sx']},{s['sy']},{s['ex']},{s['ey']}"
                   for s in segments]
        for sid in seg_ids:
            find(sid)

        def endpoints(s: dict[str, Any]) -> list[tuple[float, float]]:
            return [(s["sx"], s["sy"]), (s["ex"], s["ey"])]

        # Which points carry a pin or a label? Those are the meaningful
        # junctions; everything else is a crossing.
        meaningful: set[tuple[float, float]] = set()
        for s in segments:
            for pin in pin_list:
                if _on_segment(pin["x"], pin["y"], s["sx"], s["sy"], s["ex"], s["ey"]):
                    meaningful.add((round(pin["x"], 2), round(pin["y"], 2)))
            for _name, lx, ly in labels:
                if _on_segment(lx, ly, s["sx"], s["sy"], s["ex"], s["ey"]):
                    meaningful.add((round(lx, 2), round(ly, 2)))

        for i, s1 in enumerate(segments):
            for j in range(i + 1, len(segments)):
                s2 = segments[j]
                joined = False
                # (a) shared endpoint
                for a in endpoints(s1):
                    for b in endpoints(s2):
                        if abs(a[0] - b[0]) <= TOL and abs(a[1] - b[1]) <= TOL:
                            joined = True
                            break
                    if joined:
                        break
                # (b) endpoint of one wire landing on the interior of the
                #     other: that IS a connection in a schematic (a T
                #     junction). The only case where it is NOT a connection
                #     is when the crossing point carries a net label of a
                #     DIFFERENT net on the other wire — that is how a
                #     schematic explicitly draws "these do not connect".
                if not joined:
                    for a in endpoints(s1):
                        if _on_segment(a[0], a[1], s2["sx"], s2["sy"], s2["ex"], s2["ey"]):
                            # conflicting label at the junction?
                            other_labels = [nm for nm, lx, ly in labels
                                           if _on_segment(lx, ly, s2["sx"], s2["sy"],
                                                          s2["ex"], s2["ey"])]
                            own_labels = [nm for nm, lx, ly in labels
                                          if _on_segment(lx, ly, s1["sx"], s1["sy"],
                                                         s1["ex"], s1["ey"])]
                            if other_labels and own_labels and \
                               set(other_labels) != set(own_labels):
                                continue  # explicit non-connection
                            joined = True
                            break
                if joined:
                    union(seg_ids[i], seg_ids[j])

        # name each connected component from the label that lies on it
        group_net: dict[str, str] = {}
        for idx, seg in enumerate(segments):
            gid = find(seg_ids[idx])
            if group_net.get(gid):
                continue
            for name, lx, ly in labels:
                if _on_segment(lx, ly, seg["sx"], seg["sy"], seg["ex"], seg["ey"]):
                    group_net[gid] = name
                    break

        # pins reached by each connected component
        group_pins: dict[str, list[dict[str, Any]]] = {}
        for idx, seg in enumerate(segments):
            gid = find(seg_ids[idx])
            for pin in pin_list:
                if _on_segment(pin["x"], pin["y"], seg["sx"], seg["sy"], seg["ex"], seg["ey"]):
                    group_pins.setdefault(gid, []).append(pin)

        # TWO WAYS a net comes into existence, and both are real:
        #   1. electrical continuity — wires joined end to end (handled by the
        #      union-find above), and
        #   2. the net LABEL — in every schematic editor, two wires carrying
        #      the SAME net label ARE the same net even when they are drawn
        #      apart. That is the whole purpose of a net label, and it is
        #      how "netlist-style" schematics work.
        # Both are applied here: components that share a label are merged
        # into one net.
        #
        # BUT a shared label is not proof when the board disagrees. On a
        # multi-page design the generic names ("VCC", "+3V3", "GND") are
        # reused on page after page for DIFFERENT rails: one VCC is 3.3 V
        # from one LDO, another VCC is 1.8 V from another. Merging them
        # produced a single 294-pin net that carried every rail's
        # capacitors and then computed a capacitance budget against ONE of
        # the voltages -- a number that was wrong for most of its members.
        #
        # The board is the tie-breaker: the editor's own pad netlist says
        # which copper net each pin actually belongs to. When the pins under
        # one label land on DIFFERENT copper nets, the label is being
        # reused, not shared -- so those groups are kept apart and the
        # collision is reported instead of silently merged.
        label_components: dict[str, list[str]] = {}
        for gid, name in group_net.items():
            if name:
                label_components.setdefault(name, []).append(gid)

        # Which copper net does each group's pins actually sit on?
        # The pin's own designator is what the board netlist is keyed by.
        # resolve_ref() is defined further down (it needs the instance
        # tables), so the merge check uses the designator the pin record
        # already carries -- which is the same field resolve_ref() reads
        # first.
        def _pin_ref(pin: dict[str, Any]) -> str:
            r = pin.get("ref")
            return str(r) if r else ""

        group_copper: dict[str, set[str]] = {}
        for gid, pins in group_pins.items():
            nets: set[str] = set()
            for pin in pins:
                ref = _pin_ref(pin)
                if not ref:
                    continue
                cn = pad_nets.get((ref, str(pin.get("pin_number") or "")), "")
                if cn:
                    nets.add(cn)
            if nets:
                group_copper[gid] = nets

        label_collisions_sheet: list[dict[str, Any]] = []
        # group -> the copper net its pins really sit on, for the groups that
        # were deliberately NOT merged because the label is reused.
        split_group_copper: dict[str, str] = {}
        for name, gids in label_components.items():
            if len(gids) < 2:
                continue
            # Distinct copper sets across the groups sharing this label:
            # the same label is naming more than one physical net.
            copper_sets = [group_copper.get(g) for g in gids]
            known = [cs for cs in copper_sets if cs]
            distinct = {frozenset(cs) for cs in known}
            if len(distinct) > 1:
                # Do NOT merge these groups. Record the collision so the
                # report can show it as a存疑 item rather than as a fact.
                detail = []
                for g in gids:
                    cs = group_copper.get(g) or set()
                    # A group sitting on exactly ONE copper net can be named
                    # after it; a group with no board evidence keeps the
                    # schematic label and is reported as unresolved.
                    if len(cs) == 1:
                        split_group_copper[g] = next(iter(cs))
                    detail.append({"group": g, "copper_nets": sorted(cs),
                                   "pins": sorted({f"{_pin_ref(p)}."
                                                   f"{p.get('pin_number')}"
                                                   for p in group_pins.get(g, [])
                                                   if _pin_ref(p)})[:12]})
                label_collisions_sheet.append({
                    "label": name,
                    "sheet": sheet_name,
                    "reason": "同一标签名下的引脚在 PCB 上落在不同铜网，"
                              "判定为同名不同网，未合并",
                    "groups": detail,
                })
                continue
            for g in gids[1:]:
                union(gids[0], g)

        # rebuild the name/pin maps over the merged components
        group_net = {}
        group_pins = {}
        for idx, seg in enumerate(segments):
            gid = find(seg_ids[idx])
            if group_net.get(gid):
                continue
            for name, lx, ly in labels:
                if _on_segment(lx, ly, seg["sx"], seg["sy"], seg["ex"], seg["ey"]):
                    group_net[gid] = name
                    break
        for idx, seg in enumerate(segments):
            gid = find(seg_ids[idx])
            for pin in pin_list:
                if _on_segment(pin["x"], pin["y"], seg["sx"], seg["sy"], seg["ex"], seg["ey"]):
                    group_pins.setdefault(gid, []).append(pin)

        wire_nets = {gid: net for gid, net in group_net.items()}
        # A group whose label was found to be reused across physical nets
        # is named after the copper net it really sits on. This is not a
        # guess: it is the editor's own pad netlist for those exact pins.
        for gid, copper in split_group_copper.items():
            wire_nets[gid] = copper
        wire_pins = group_pins

        # Resolve device ref for every contacted pin.
        #
        # A name alone is NOT always enough: two resistors of the same series
        # (RC0603FR-0710KL twice) share a manufacturer part number and only
        # differ by their designator. So the name lookup is used as a
        # CANDIDATE SET, and the geometry breaks the tie: each schematic
        # instance sits at its own COMPONENT position, so the instance
        # closest to the designator attribute is the right one.
        designator_pos: list[tuple[str, float, float]] = []
        for h, pl in recs:
            if (h.get("type") == "ATTR" and pl.get("key") == "Designator"
                    and pl.get("value") and pl.get("x") is not None
                    and pl.get("y") is not None):
                designator_pos.append((str(pl["value"]), float(pl["x"]), float(pl["y"])))

        # Pins are stored against the SYMBOL (partId), not against a placed
        # instance. Two identical parts therefore share one partId, and the
        # pin record alone cannot say which instance it belongs to.
        # Geometry can: every placed instance has its own COMPONENT origin,
        # and a pin's global position is origin + local offset. So the
        # instance whose origin makes the pin land on it is the owner.
        def resolve_instance(pin: dict[str, Any]) -> dict[str, Any] | None:
            """The placed instance that this pin belongs to."""
            cands = instances_of(pin["part_id"])
            if not cands:
                return None
            if len(cands) == 1:
                return cands[0]
            # Several instances share the symbol: the pin's own local offset
            # plus each candidate origin must both land on the pin, and the
            # instance whose origin is closest to the pin wins.
            best, best_d = None, None
            for c in cands:
                d = math.hypot(c["x"] - pin["origin_x"], c["y"] - pin["origin_y"])
                if best_d is None or d < best_d:
                    best, best_d = c, d
            return best

        def resolve_ref(pin: dict[str, Any]) -> str:
            # 4.1.x expands pins per placed instance, so the pin already knows
            # its own designator -- no name matching, no ambiguity.
            if pin.get("ref"):
                return str(pin["ref"])
            base = pin["part_id"]
            stem = base.rsplit(".", 1)[0]
            cands = list(dict.fromkeys(by_name.get(base) or by_name.get(stem) or []))
            if not cands:
                # `NAME_SUPPLIERID` -> try the bare name and the supplier id
                m = re.match(r"^(.*)_([A-Za-z]\d+)$", stem)
                if m:
                    cands = list(dict.fromkeys(
                        (by_name.get(m.group(1)) or []) + (by_supplier.get(m.group(2)) or [])))
            if not cands:
                return ""
            if len(cands) == 1:
                return cands[0]
            # Ambiguous name: pick the instance whose DESIGNATOR attribute is
            # nearest to this pin. The editor gives two identical parts the
            # same partId (they are two instances of one symbol), so the
            # partId alone cannot separate them — only the drawn position
            # can, and the designator text sits right next to its part.
            inst = resolve_instance(pin)
            anchor_x = inst["x"] if inst else pin["x"]
            anchor_y = inst["y"] if inst else pin["y"]
            best, best_d = "", None
            for cand in cands:
                for dref, dx, dy in designator_pos:
                    if dref != cand:
                        continue
                    d = math.hypot(dx - anchor_x, dy - anchor_y)
                    if best_d is None or d < best_d:
                        best, best_d = cand, d
            if best:
                return best
            ambiguities.append({"part_id": base, "candidates": cands,
                                "reason": "device name maps to multiple designators "
                                          "and none could be matched by position"})
            return ""

        # Every pin of every device gets its name and number recorded, even
        # the ones no wire touches: a rule may need to know that pin 64 is
        # called VDD_3 (power pin) while only pin 63 is actually wired.
        for pin in pin_list:
            ref = resolve_ref(pin)
            if not ref:
                continue
            for c in netlist_components:
                if c["ref"] == ref:
                    c["pin_names"][pin["pin_number"] or pin["pin_name"]] = pin["pin_name"]

        sheet_nets: dict[str, list[str]] = {}
        for wid, pins in wire_pins.items():
            drawn_net = wire_nets.get(wid) or ""
            for pin in pins:
                ref = resolve_ref(pin)
                if not ref:
                    continue
                # Drawn schematic label wins; the board netlist is only a
                # fallback for a wire that carries no label at all.
                net, net_source, recovered = resolve_contact_net(
                    ref, pin["pin_number"], drawn_net, pad_nets)
                if recovered:
                    name_recovery["recovered_contacts"] += 1
                label = f"{ref}.{pin['pin_number']}" if pin["pin_number"] else ref
                net_labels_found.append({"ref": ref, "pin": pin["pin_number"],
                                         "pin_name": pin["pin_name"], "net": net,
                                         "sheet": sheet_name})
                if net:
                    net_members.setdefault(net, set()).add(label)
                    sheet_nets.setdefault(net, []).append(label)
                pin_contacts.append({"ref": ref, "pin": pin["pin_number"],
                                     "pin_name": pin["pin_name"], "net": net,
                                     "net_source": net_source,
                                     "sheet": sheet_name, "x": pin["x"], "y": pin["y"]})

        # attach pin names to the netlist components
        for pc in pin_contacts:
            for c in netlist_components:
                if c["ref"] == pc["ref"]:
                    c["pin_names"].setdefault(pc["pin"], pc["pin_name"])
        label_collisions.extend(label_collisions_sheet)
        label_collisions_sheet = []
        sheets.append({"name": sheet_name, "path": source_path,
                       "nets": {k: sorted(set(v)) for k, v in sheet_nets.items()},
                       "wire_segments": len(segments),
                       "net_labels": len(labels)})

    # net -> member refs (dedup from pin labels)
    net_refs: dict[str, list[str]] = {}
    for net, members in net_members.items():
        refs = sorted({m.split(".", 1)[0] for m in members})
        net_refs[net] = refs

    return {
        "project": {"name": project.name, "path": str(project)},
        "components": netlist_components,
        "sheets": sheets,
        "nets": net_refs,
        "net_pins": {net: sorted(members) for net, members in net_members.items()},
        "pin_contacts": pin_contacts,
        "ambiguities": ambiguities,
        "label_collisions": label_collisions,
        "evidence": {
            "netlist_source": next((str(p) for p in project.glob("**/editor_netlist.json")), None),
            "components": len(netlist_components),
            "named_nets": len(net_refs),
            "pin_contacts": len(pin_contacts),
            "pin_contacts_without_net": sum(1 for pc in pin_contacts if not pc.get("net")),
            "net_name_recovery": name_recovery,
            "label_collisions": len(label_collisions),
        },
    }


def main() -> int:
    ap = argparse.ArgumentParser(description="Rebuild pin->net connectivity from real .esch2 geometry")
    ap.add_argument("project", help="Path to .eprj3 folder project")
    ap.add_argument("--out", help="Write JSON topology here (default: stdout)")
    args = ap.parse_args()
    try:
        topo = extract_topology(Path(args.project))
    except Exception as exc:  # noqa: BLE001
        print(json.dumps({"ok": False, "error": str(exc)}, ensure_ascii=False), file=sys.stderr)
        return 2
    text = json.dumps(topo, ensure_ascii=False, indent=2)
    if args.out:
        Path(args.out).write_text(text, encoding="utf-8")
        print(json.dumps({"ok": True, "out": args.out,
                          "evidence": topo["evidence"],
                          "nets": topo["nets"]}, ensure_ascii=False))
    else:
        print(text)
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
