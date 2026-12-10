#!/usr/bin/env python3
"""Re-run net-name recovery over the 20 committed board archives and write
tests/evidence/network_recovery.json.

    python scripts/emit_net_recovery.py [--source-dir D:/Desktop/嘉立创]

The 20 archives are the ones already committed in real_boards_batch.json.
Every input is SHA-256 checked against that ledger, so a reviewer can tell
that the numbers came from the SAME bytes used for the batch comparison.

Nothing here writes to a source project. The result records, per board:

  * pin_contacts   -- schematic/PCB contacts rebuilt by connectivity.py
  * empty_before   -- contacts with no net before recovery
  * recovered      -- contacts whose name came from the board's own pad netlist
  * empty_after    -- contacts still unnamed (never filled with NET_001)
  * net_sources    -- where each surviving name came from

`empty_before` is derived as empty_after + recovered: recovery only ever
touches a contact that had no drawn schematic label.
"""
from __future__ import annotations

import argparse
import hashlib
import json
import sys
import tempfile
from collections import Counter
from pathlib import Path
from typing import Any

ROOT = Path(__file__).resolve().parent.parent
SCRIPTS = ROOT / "scripts"
sys.path.insert(0, str(SCRIPTS))

import toolmeta  # noqa: E402
import unpack_epro2 as up  # noqa: E402
from connectivity import extract_topology  # noqa: E402

BATCH = ROOT / "tests" / "evidence" / "real_boards_batch.json"
OUT = ROOT / "tests" / "evidence" / "network_recovery.json"


def sha256(path: Path) -> str:
    h = hashlib.sha256()
    with path.open("rb") as fh:
        for chunk in iter(lambda: fh.read(1 << 20), b""):
            h.update(chunk)
    return h.hexdigest()


def main() -> int:
    ap = argparse.ArgumentParser(description=__doc__)
    ap.add_argument("--batch", type=Path, default=BATCH)
    ap.add_argument("--source-dir", type=Path,
                    default=Path("D:/Desktop/嘉立创"),
                    help="directory holding the 20 committed .epro2 archives")
    ap.add_argument("--out", type=Path, default=OUT)
    args = ap.parse_args()

    batch = json.loads(args.batch.read_text(encoding="utf-8"))
    rows: list[dict[str, Any]] = []
    total = {"contacts": 0, "empty_before": 0, "recovered": 0,
             "empty_after": 0, "conflicts": 0}
    source_counts: Counter[str] = Counter()
    sha_ok = True

    for b in batch["boards"]:
        name = str(b["archive"])
        archive = args.source_dir / name
        if not archive.exists():
            raise RuntimeError(f"missing committed archive: {archive}")
        actual = sha256(archive)
        expected = str(b.get("sha256") or "")
        match = (not expected) or actual == expected
        if not match:
            sha_ok = False

        with tempfile.TemporaryDirectory() as td:
            topo = extract_topology(up.unpack(archive, Path(td)))

        evidence = topo["evidence"]
        recovery = evidence.get("net_name_recovery") or {}
        empty_after = int(evidence.get("pin_contacts_without_net") or 0)
        recovered = int(recovery.get("recovered_contacts") or 0)
        contacts = int(evidence.get("pin_contacts") or 0)

        sources = Counter(
            (str(c.get("net_source") or "none") for c in topo.get("pin_contacts") or [])
        )
        source_counts.update(sources)
        conflicts = int(recovery.get("conflicts") or 0)

        rows.append({
            "id": b.get("id"),
            "archive": name,
            "sha256_expected": expected or None,
            "sha256_actual": actual,
            "sha256_match": match,
            "pin_contacts": contacts,
            "empty_before": empty_after + recovered,
            "recovered": recovered,
            "empty_after": empty_after,
            "pcb_pad_entries": int(recovery.get("pcb_pad_entries") or 0),
            "conflicts": conflicts,
            "net_sources": dict(sorted(sources.items())),
        })
        total["contacts"] += contacts
        total["empty_before"] += empty_after + recovered
        total["recovered"] += recovered
        total["empty_after"] += empty_after
        total["conflicts"] += conflicts

    result = {
        "kind": "net_name_recovery_20boards",
        "method": ("same committed archives as real_boards_batch.json, SHA-256 "
                   "verified; unpack then extract_topology, source projects "
                   "are read only"),
        "tool_version": toolmeta.TOOL_VERSION,
        "rules_version": batch.get("rules_version"),
        "source_dir": str(args.source_dir),
        "summary": {
            "boards": len(rows),
            "sha256_all_match": sha_ok,
            "pin_contacts": total["contacts"],
            "empty_before": total["empty_before"],
            "recovered": total["recovered"],
            "empty_after": total["empty_after"],
            "recovery_rate": (round(total["recovered"] / total["empty_before"], 6)
                              if total["empty_before"] else None),
            "conflicts": total["conflicts"],
            "net_sources": dict(sorted(source_counts.items())),
        },
        "rows": rows,
    }
    args.out.parent.mkdir(parents=True, exist_ok=True)
    args.out.write_text(json.dumps(result, ensure_ascii=False, indent=2) + "\n",
                        encoding="utf-8")
    s = result["summary"]
    print(f"wrote {args.out}")
    print(f"boards={s['boards']} contacts={s['pin_contacts']} "
          f"empty_before={s['empty_before']} recovered={s['recovered']} "
          f"empty_after={s['empty_after']} rate={s['recovery_rate']} "
          f"sha256_all_match={s['sha256_all_match']}")
    return 0 if sha_ok else 1


if __name__ == "__main__":
    raise SystemExit(main())
