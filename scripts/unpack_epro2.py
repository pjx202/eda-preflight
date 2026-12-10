#!/usr/bin/env python3
"""Unpack a V3 .epro2 archive into the folder layout eda-preflight reads.

READ-ONLY with respect to the archive. The destination is a throwaway folder
(a temp dir when called from preflight.py), never the user's project.

Why this exists
---------------
EasyEDA Pro V3 offline projects are SQLite .eprj2 databases. Their portable
archive is a ZIP named .epro2 containing one .epru log file. That log is the
same record stream as .esch2 / .epcb2, with several documents concatenated
behind DOCHEAD markers. Grouping those documents reproduces the folder
layout the rest of the pipeline already understands:

    sch/Schematic1/P1.esch2   <- SYMBOL + DEVICE + SCH + SCH_PAGE + BLOB
    pcb/PCB1.epcb2            <- PCB + FONT

FOOTPRINT documents are deliberately NOT emitted as board copper: their PAD
records are library-local coordinates around (0,0), not placed board pads.
Counting them would invent pads at the origin and fabricate clearance hits.
Real placed pads, when present, live in the PCB document itself.

Usage:
    python unpack_epro2.py <file.epro2> --out <folder>
"""
from __future__ import annotations

import argparse
import json
import sys
import zipfile
from pathlib import Path
from typing import Any

SCH_DOC_TYPES = {"SYMBOL", "DEVICE", "SCH", "SCH_PAGE", "BLOB", "GROUP"}
PCB_DOC_TYPES = {"PCB", "FONT"}
# Editor 4.1.126+ keeps pad copper in FOOTPRINT library documents and stores
# only placement (COMPONENT) + pad-to-net wiring (PAD_NET) in the PCB document.
# Expanding each placement against its footprint is the only way to get real
# board pads; skipping it yields pads=0 and a clearance table that silently
# covers traces and vias only.
PAIR_TYPES = {"COMPONENT", "ATTR", "PAD_NET", "LINE", "PAD"}


def _documents(text: str) -> list[dict[str, Any]]:
    """Split an .epru log into its DOCHEAD-delimited documents."""
    docs: list[dict[str, Any]] = []
    current: dict[str, Any] | None = None
    for line in text.splitlines():
        if line.startswith('{"type":"DOCHEAD"') and "||" in line:
            head, payload = line.split("||", 1)
            try:
                if json.loads(head).get("type") != "DOCHEAD":
                    raise ValueError("not a DOCHEAD")
                meta = json.loads(payload.rstrip("|"))
            except ValueError:
                meta = {}
            current = {"type": str(meta.get("docType") or ""),
                       "uuid": str(meta.get("uuid") or ""), "lines": []}
            docs.append(current)
        if current is not None:
            current["lines"].append(line)
    return docs


def _pcb_signature(doc: dict[str, Any]) -> str | None:
    """Fingerprint a PCB document by its copper/outline record ids.

    Two views of one physical board (normal + assembly drawing) differ only
    in metadata/title but repeat the same LINE/VIA/PAD/POLY records. A
    signature over those record ids catches that duplicate without relying
    on Chinese text in document titles.
    """
    import hashlib
    ids: list[str] = []
    for line in doc.get("lines") or []:
        if "||" not in line or not line.startswith('{"type":'):
            continue
        head = line.split("||", 1)[0]
        try:
            h = json.loads(head)
        except json.JSONDecodeError:
            continue
        if h.get("type") in {"LINE", "VIA", "PAD", "POLY", "FILL", "NET"}:
            ids.append(str(h.get("id") or ""))
    if not ids:
        return None
    return hashlib.sha256("\n".join(ids).encode("utf-8")).hexdigest()


def _records(lines: list[str]) -> list[tuple[dict[str, Any], dict[str, Any]]]:
    """Parse 'head||payload|' log lines into (head, payload) pairs."""
    out: list[tuple[dict[str, Any], dict[str, Any]]] = []
    for line in lines:
        if "||" not in line or not line.startswith('{"type"'):
            continue
        head, payload = line.split("||", 1)
        try:
            h = json.loads(head)
            b = json.loads(payload.rstrip("|"))
        except ValueError:
            continue
        out.append((h, b))
    return out


def _id_parts(rid: Any) -> list[str]:
    """Record ids are either real JSON arrays or the SAME array as a string.

    EasyEDA writes some ids as ``["PAD_NET","e0","1","ie1"]`` (a list) and
    others as that exact text inside a string. Both appear in ONE file, so a
    reader that only accepts lists silently drops every pad-to-net binding.
    """
    if isinstance(rid, list):
        return [str(x) for x in rid]
    if isinstance(rid, str) and rid.strip().startswith("["):
        try:
            val = json.loads(rid)
        except ValueError:
            return []
        if isinstance(val, list):
            return [str(x) for x in val]
    return []


def _footprint_library(text: str) -> dict[str, list[dict[str, Any]]]:
    """uuid -> PAD records of that footprint, relative to its own origin.

    Pad coordinates inside a FOOTPRINT doc are canvas coordinates, while a
    COMPONENT's x/y is that canvas's ORIGIN, not (0,0). The doc states the
    offset in its CANVAS record. Ignoring it shifts every pad of the part by
    that vector -- invisible on symmetric parts (origin 0,0) and catastrophic
    on the rest: a screw pad placed 290 mil off lands on top of a signal pin
    and manufactures a negative clearance. Normalise here, once, so every
    consumer can treat pad coordinates as origin-relative.
    """
    lib: dict[str, list[dict[str, Any]]] = {}
    for doc in _documents(text):
        if doc["type"] != "FOOTPRINT" or not doc["uuid"]:
            continue
        recs = _records(doc["lines"])
        ox = oy = 0.0
        for h, b in recs:
            if h.get("type") == "CANVAS":
                ox = float(b.get("originX") or 0.0)
                oy = float(b.get("originY") or 0.0)
                break
        pads = [b for h, b in recs
                if h.get("type") == "PAD" and b.get("centerX") is not None]
        if not pads:
            continue
        if ox or oy:
            for p in pads:
                p["centerX"] = float(p["centerX"]) - ox
                p["centerY"] = float(p["centerY"]) - oy
        lib[doc["uuid"]] = pads
    return lib


def _place(x: float, y: float, comp: dict[str, Any], mirror: str, sign: int
           ) -> tuple[float, float]:
    """Footprint-local point -> board point for one placed component."""
    import math
    lx, ly = float(x), float(y)
    # Only a component mounted on the BOTTOM side is mirrored. Applying the
    # same mirror to top-side parts swaps their pads left/right, which lands
    # real traces on foreign pads and fabricates clearance hits.
    if int(comp.get("layerId") or 1) == 2:
        if mirror == "y":
            lx = -lx
        elif mirror == "x":
            ly = -ly
    a = math.radians(float(comp.get("angle") or 0.0) * sign)
    cx, cy = math.cos(a), math.sin(a)
    return (float(comp.get("x") or 0.0) + lx * cx - ly * cy,
            float(comp.get("y") or 0.0) + lx * cy + ly * cx)


def _score_layout(pads: list[tuple[float, float, str]],
                  ends: dict[str, list[tuple[float, float]]],
                  bbox: dict[str, float] | None) -> float:
    """Agreement score for one mirror/rotation convention.

    Two independent facts must line up for a convention to be right: pads must
    land inside the board outline, and a pad must sit on a copper track of its
    own net (tracks end ON pads). Wrong conventions score near zero.
    """
    if not pads:
        return -1.0
    inside = 0
    if bbox:
        for x, y, _net in pads:
            if (bbox["xmin"] - 1 <= x <= bbox["xmax"] + 1
                    and bbox["ymin"] - 1 <= y <= bbox["ymax"] + 1):
                inside += 1
    hit = 0
    for x, y, net in pads:
        if not net:
            continue
        for ex, ey in ends.get(net, ())[:80]:
            if abs(ex - x) <= 3.0 and abs(ey - y) <= 3.0:
                hit += 1
                break
    return inside / max(1, len(pads)) + hit / max(1, len(pads))


def _expand_placed_pads(doc: dict[str, Any],
                        lib: dict[str, list[dict[str, Any]]]) -> tuple[list[str], int]:
    """Emit a PAD record per placed pad, from COMPONENT + PAD_NET + footprint.

    Returns (record lines, placed pad count). The transform convention is not
    guessed: all mirror/rotation candidates are scored against the board's own
    copper, and the best one wins. That keeps the expansion correct even if the
    editor changes its rotation sign.
    """
    recs = _records(doc["lines"])
    if any(h.get("type") == "PAD" for h, _ in recs):
        # Older archives already carry placed pads; never double them.
        return [], 0
    comps: dict[str, dict[str, Any]] = {}
    attrs: dict[str, dict[str, str]] = {}
    padnets: dict[tuple[str, str], str] = {}
    ends: dict[str, list[tuple[float, float]]] = {}
    for h, b in recs:
        t = h.get("type")
        rid = h.get("id")
        if t == "COMPONENT" and isinstance(rid, str):
            comps[rid] = b
        elif t == "ATTR":
            pid, key = b.get("parentId"), b.get("key")
            if pid and key in ("Footprint", "Designator"):
                attrs.setdefault(str(pid), {})[str(key)] = str(b.get("value") or "")
        elif t == "PAD_NET":
            parts = _id_parts(rid)
            if len(parts) >= 3:
                padnets[(parts[1], parts[2])] = str(b.get("padNet") or "")
        elif t == "LINE" and b.get("startX") is not None and b.get("netName"):
            net = str(b["netName"])
            ends.setdefault(net, []).extend([(b["startX"], b["startY"]),
                                             (b["endX"], b["endY"])])
    placed_comps = [(cid, c, attrs.get(cid, {}).get("Footprint", ""))
                    for cid, c in comps.items()]
    placed_comps = [(cid, c, fp) for cid, c, fp in placed_comps if fp in lib]
    if not placed_comps:
        return [], 0

    # Score against the copper's own extent: tracks were drawn on the board,
    # so any transform that scatters pads away from them is wrong.
    bbox = None
    if ends:
        ex = [pt[0] for pts in ends.values() for pt in pts]
        ey = [pt[1] for pts in ends.values() for pt in pts]
        bbox = {"xmin": min(ex), "xmax": max(ex), "ymin": min(ey), "ymax": max(ey)}

    best: tuple[float, str, int] | None = None
    for mirror in ("y", "x", "none"):
        for sign in (1, -1):
            probe: list[tuple[float, float, str]] = []
            for cid, comp, _fp in placed_comps:
                for pad in lib[_fp]:
                    net = padnets.get((cid, str(pad.get("num") or "")), "")
                    px, py = _place(pad["centerX"], pad["centerY"], comp, mirror, sign)
                    probe.append((px, py, net))
            score = _score_layout(probe, ends, bbox)
            if best is None or score > best[0]:
                best = (score, mirror, sign)
    _score, mirror, sign = best if best else (0.0, "y", 1)

    lines: list[str] = []
    for cid, comp, fp in placed_comps:
        bottom = int(comp.get("layerId") or 1) == 2
        for pad in lib[fp]:
            num = str(pad.get("num") or "")
            net = padnets.get((cid, num), "")
            if not net or not num:
                continue
            px, py = _place(pad["centerX"], pad["centerY"], comp, mirror, sign)
            d = pad.get("defaultPad") or {}
            w = float(d.get("width") or 0.0)
            hh = float(d.get("height") or 0.0)
            ang = (float(comp.get("angle") or 0.0) + float(pad.get("padAngle") or 0.0)) % 180.0
            if 45.0 < ang < 135.0:
                w, hh = hh, w
            through = bool(pad.get("hole"))
            payload = {
                "netName": net, "num": num,
                # The placed COMPONENT already carries its Designator in
                # `attrs`. Dropping it here used to sever the only link that
                # can recover a net name for a pin on an unlabeled schematic
                # wire: the board's own pad netlist knows (ref, pin) -> net.
                "ref": attrs.get(cid, {}).get("Designator", ""),
                # A plated hole spans every copper layer, so it carries no
                # single layer id -- the clearance pass then compares it
                # against all layers instead of skipping it as "other layer".
                "layerId": None if through else (2 if bottom else 1),
                "centerX": round(px, 4), "centerY": round(py, 4),
                "padAngle": 0,
                "defaultPad": {"padType": str(d.get("padType") or "RECT"),
                               "width": w, "height": hh,
                               "radius": d.get("radius")},
                "plated": bool(pad.get("plated")),
                "hole": pad.get("hole"),
            }
            head = json.dumps({"type": "PAD", "id": f"px{cid}.{num}"}, ensure_ascii=False)
            lines.append(head + "||" + json.dumps(payload, ensure_ascii=False) + "|\n")
    return lines, len(lines)


def _pad_net_map(text: str) -> dict[str, str]:
    """(designator, pin) -> net, read straight from the archive's PAD_NET.

    Emitting placed PAD records into .epcb2 needs a resolved footprint (for
    coordinates and shape), but a NET NAME needs no geometry at all. Boards
    whose footprint library is unavailable therefore lose their pad netlist
    on unpack even though PAD_NET still carries every (component, pin) -> net
    binding. Keeping that mapping as its own small file makes the name
    recoverable regardless of whether the footprint could be expanded.
    """
    out: dict[str, str] = {}
    for doc in _documents(text):
        if doc["type"] not in PCB_DOC_TYPES:
            continue
        refs: dict[str, str] = {}
        padnets: dict[tuple[str, str], str] = {}
        for head, body in _records(doc["lines"]):
            t = head.get("type")
            if t == "ATTR" and body.get("parentId"):
                if str(body.get("key") or "") == "Designator" and body.get("value"):
                    refs[str(body["parentId"])] = str(body["value"])
            elif t == "PAD_NET":
                parts = _id_parts(head.get("id"))
                if len(parts) >= 3:
                    padnets[(parts[1], parts[2])] = str(body.get("padNet") or "")
        for (cid, num), net in padnets.items():
            ref = refs.get(cid, "")
            if ref and num and net and "?" not in ref:
                out.setdefault(f"{ref}.{num}", net)
    return out


_LAST: dict[str, Any] = {}


def last_stats() -> dict[str, Any]:
    """Stats of the most recent unpack() call (placed pads, docs kept)."""
    return dict(_LAST)


def unpack(archive: Path, dest: Path) -> Path:
    """Extract .epro2 into dest and return dest."""
    archive = Path(archive).resolve()
    dest = Path(dest).resolve()
    if not zipfile.is_zipfile(archive):
        raise ValueError(f"not a .epro2 ZIP archive: {archive}")
    dest.mkdir(parents=True, exist_ok=True)

    with zipfile.ZipFile(archive) as zf:
        names = zf.namelist()
        epru = [n for n in names if n.lower().endswith(".epru")]
        if not epru:
            raise ValueError(f"no .epru document log inside {archive.name}")
        text = zf.read(epru[0]).decode("utf-8", errors="replace")
        # A netlist exported by the editor, when present, is pure evidence.
        for name in names:
            if Path(name).name == "editor_netlist.json":
                (dest / "editor_netlist.json").write_bytes(zf.read(name))

    sch_lines: list[str] = []
    pcb_lines: list[str] = []
    seen_pcb: set[str] = set()
    lib = _footprint_library(text)
    placed_pads = 0
    for doc in _documents(text):
        body = "\n".join(doc["lines"]) + "\n"
        if doc["type"] in SCH_DOC_TYPES:
            sch_lines.append(body)
        elif doc["type"] in PCB_DOC_TYPES:
            # A V3 archive may carry the SAME board twice under different
            # document titles (e.g. "<board>" and "<board>_贴片图", assembly
            # view). Their copper records are byte-identical. Emitting both
            # stacks every trace on top of itself and fabricates hundreds of
            # "negative clearance" hits. Keep one copy per distinct content.
            sig = _pcb_signature(doc)
            if sig is not None:
                if sig in seen_pcb:
                    continue
                seen_pcb.add(sig)
            pad_lines, count = _expand_placed_pads(doc, lib)
            placed_pads += count
            pcb_lines.append(body)
            if pad_lines:
                pcb_lines.append("".join(pad_lines))

    if not sch_lines and not pcb_lines:
        raise ValueError(f"no SCH/PCB documents found in {archive.name}")

    sch_dir = dest / "sch" / "Schematic1"
    sch_dir.mkdir(parents=True, exist_ok=True)
    (sch_dir / "P1.esch2").write_text("".join(sch_lines), encoding="utf-8")
    if pcb_lines:
        pcb_dir = dest / "pcb"
        pcb_dir.mkdir(parents=True, exist_ok=True)
        (pcb_dir / "PCB1.epcb2").write_text("".join(pcb_lines), encoding="utf-8")
    # Independent of footprint expansion: the board's real (ref, pin) -> net
    # names, kept even for boards whose package library cannot be resolved.
    pad_nets = _pad_net_map(text)
    if pad_nets:
        (dest / "pad_netlist.json").write_text(
            json.dumps(pad_nets, ensure_ascii=False, sort_keys=True), encoding="utf-8")

    _LAST.clear()
    _LAST.update({"footprints_in_library": len(lib),
                  "placed_pads": placed_pads,
                  "pad_net_mappings": len(pad_nets),
                  "sch_documents": len(sch_lines),
                  "pcb_documents": len(seen_pcb)})
    return dest


def main() -> int:
    ap = argparse.ArgumentParser(description="Unpack EasyEDA Pro V3 .epro2 for eda-preflight")
    ap.add_argument("archive", help="Path to a .epro2 archive")
    ap.add_argument("--out", required=True, help="Destination folder")
    args = ap.parse_args()
    try:
        dest = unpack(Path(args.archive), Path(args.out))
        print(json.dumps({"ok": True, "archive": str(Path(args.archive).resolve()),
                          "out": str(dest), **last_stats()}, ensure_ascii=False))
    except Exception as exc:
        print(json.dumps({"ok": False, "error": str(exc)}, ensure_ascii=False),
              file=sys.stderr)
        return 2
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
