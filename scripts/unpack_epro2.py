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
            pcb_lines.append(body)

    if not sch_lines and not pcb_lines:
        raise ValueError(f"no SCH/PCB documents found in {archive.name}")

    sch_dir = dest / "sch" / "Schematic1"
    sch_dir.mkdir(parents=True, exist_ok=True)
    (sch_dir / "P1.esch2").write_text("".join(sch_lines), encoding="utf-8")
    if pcb_lines:
        pcb_dir = dest / "pcb"
        pcb_dir.mkdir(parents=True, exist_ok=True)
        (pcb_dir / "PCB1.epcb2").write_text("".join(pcb_lines), encoding="utf-8")
    return dest


def main() -> int:
    ap = argparse.ArgumentParser(description="Unpack EasyEDA Pro V3 .epro2 for eda-preflight")
    ap.add_argument("archive", help="Path to a .epro2 archive")
    ap.add_argument("--out", required=True, help="Destination folder")
    args = ap.parse_args()
    try:
        dest = unpack(Path(args.archive), Path(args.out))
        print(json.dumps({"ok": True, "archive": str(Path(args.archive).resolve()),
                          "out": str(dest)}, ensure_ascii=False))
    except Exception as exc:
        print(json.dumps({"ok": False, "error": str(exc)}, ensure_ascii=False),
              file=sys.stderr)
        return 2
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
