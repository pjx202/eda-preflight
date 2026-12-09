#!/usr/bin/env python3
"""Build the EVIDENCE DRAFT for manual R05 labeling.

This script does NOT decide TP/FP. It only assembles, for every R05 finding in
a batch, the topology facts a human needs to label it:

  * every pin contact on the net (ref, pin NUMBER, pin NAME from the symbol
    library) -- pin names are authoritative because they come from the symbol,
    not from the net label;
  * the inferred role of every member (ic / connector / resistor / ...);
  * whether any resistor bridges this net to a rail (drawn pull-up);
  * the raw net name and the signal kind the tool inferred from it.

The output is a DRAFT. A human writes tests/evidence/labeling.json with a
basis + confidence per item; this script never writes that file.
"""
from __future__ import annotations

import argparse
import json
import sys
from pathlib import Path
from typing import Any

ROOT = Path(__file__).resolve().parent.parent
SCRIPTS = ROOT / "scripts"
sys.path.insert(0, str(SCRIPTS))

# Boards with the most R05 hits, chosen by the ACTUAL batch distribution
# (B16=5, B08=4, B15=2). B13 has zero R05 hits and was deliberately excluded.
LABEL_BOARDS = ["B16", "B08", "B15"]


def load(path: Path) -> dict[str, Any]:
    return json.loads(path.read_text(encoding="utf-8"))


def pin_contacts_for_net(topology: dict[str, Any], net: str) -> list[dict[str, str]]:
    out = []
    for c in topology.get("pin_contacts") or []:
        if str(c.get("net") or "") != net:
            continue
        out.append({
            "ref": str(c.get("ref") or ""),
            "pin": str(c.get("pin") or ""),
            "pin_name": str(c.get("pin_name") or ""),
        })
    return sorted(out, key=lambda x: (x["ref"], x["pin"]))


def resistor_bridges(net: str, inferred: dict[str, Any]) -> list[dict[str, str]]:
    """List resistors that touch the net and what their OTHER net is."""
    roles = inferred.get("roles") or {}
    nets = inferred.get("nets") or []
    members: dict[str, list[str]] = {}
    for n in nets:
        name = str(n.get("net") or "")
        if name:
            members[name] = [str(m) for m in (n.get("members") or []) if m]
    hits = []
    for m in members.get(net, []):
        if roles.get(m) != "resistor":
            continue
        for other, others in members.items():
            if other != net and m in others:
                hits.append({"ref": m, "other_net": other})
    return hits


def main() -> int:
    ap = argparse.ArgumentParser(description=__doc__)
    ap.add_argument("--runs", default=str(ROOT / "tests" / "evidence" / "labeling_runs"),
                    help="directory holding B08/B16/B15 preflight outputs")
    ap.add_argument("--batch", default=str(ROOT / "tests" / "evidence" / "real_boards_batch.json"))
    ap.add_argument("--out", default=str(ROOT / "tests" / "evidence" / "r05_evidence_draft.json"))
    args = ap.parse_args()

    runs = Path(args.runs)
    batch = load(Path(args.batch))
    draft: dict[str, Any] = {
        "kind": "r05_evidence_draft",
        "purpose": "human labeling input; NOT a verdict, NOT a precision claim",
        "boards_labeled": LABEL_BOARDS,
        "selection_basis": "top R05-hit boards by actual batch distribution (B16=5,B08=4,B15=2); "
                           "B15 also has 2 hits; B13 excluded (0 R05 hits)",
        "note": "pin_name comes from the symbol library and is authoritative over the net label",
        "items": [],
    }

    by_id = {b["id"]: b for b in batch.get("boards", [])}
    for bid in LABEL_BOARDS:
        run_dir = runs / bid
        if not (run_dir / "inferred.json").exists():
            print(f"[skip] {bid}: no inferred.json yet", file=sys.stderr)
            continue
        topology = load(run_dir / "topology.json")
        inferred = load(run_dir / "inferred.json")
        roles = inferred.get("roles") or {}
        nets = {str(n.get("net") or ""): n for n in (inferred.get("nets") or [])}

        for f in by_id.get(bid, {}).get("findings", []):
            if f.get("rule") != "R05":
                continue
            ev = f.get("evidence") or {}
            net = str(ev.get("net") or "")
            nrec = nets.get(net, {})
            item = {
                "board": bid,
                "archive": by_id[bid].get("archive", ""),
                "net": net,
                "tool_signal_type": ev.get("signal_type"),
                "members": ev.get("members", []),
                "member_roles": {m: roles.get(m, "unknown") for m in ev.get("members", [])},
                "has_ic_pin": ev.get("has_ic_pin"),
                "pull_detected_by_tool": ev.get("pull"),
                "pin_contacts": pin_contacts_for_net(topology, net),
                "resistors_touching_net": resistor_bridges(net, inferred),
                "net_signal_field": nrec.get("signal"),
                # left blank for the human:
                "label": None,
                "basis": None,
                "confidence": None,
            }
            draft["items"].append(item)

    out = Path(args.out)
    out.parent.mkdir(parents=True, exist_ok=True)
    out.write_text(json.dumps(draft, ensure_ascii=False, indent=2), encoding="utf-8")
    print(json.dumps({"items": len(draft["items"]), "out": str(out)}, ensure_ascii=False))
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
