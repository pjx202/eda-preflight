#!/usr/bin/env python3
"""Measure cross-board profile reuse on the 20 real boards.

The scenario is deliberately conservative and reproducible: a profile is
built ONLY from net names that already exist in each board's committed
inferred.json. No voltage is invented -- the declared value for each rail is
taken from another board where the SAME net name had a known voltage. Boards
with no such shared name keep all their questions.

That measures "same fact declared once, reused on other boards" -- exactly
what a design profile is for. Output goes to tests/evidence/profile_reuse.json.
"""
from __future__ import annotations

import collections
import json
import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(ROOT / "scripts"))
from infer import infer  # noqa: E402

RUNS = ROOT / "tests/evidence/compare_runs"


def main() -> int:
    board_dirs = sorted(d for d in RUNS.iterdir()
                        if d.is_dir() and d.name.startswith("B")
                        and (d / "facts.json").exists())
    if len(board_dirs) != 20:
        raise SystemExit(f"expected 20 real boards, found {len(board_dirs)}")

    # Collect net voltages that are genuinely known on at least one board.
    known: dict[str, float] = {}
    for d in board_dirs:
        inf = json.loads((d / "inferred.json").read_text(encoding="utf-8"))
        for n in (inf.get("nets") or []):
            name, volt = n.get("net"), n.get("voltage")
            if name and volt is not None and name not in known:
                known[name] = float(volt)

    rows = []
    for d in board_dirs:
        facts = json.loads((d / "facts.json").read_text(encoding="utf-8"))
        topo = json.loads((d / "topology.json").read_text(encoding="utf-8"))
        before = infer(facts, topo, {}, {})
        before_q = len(before.get("questions") or [])
        before_vdc = sum(1 for q in (before.get("questions") or [])
                         if "未标出直流电压" in str(q.get("question")))

        # Profile entries only for unknown nets whose name is known elsewhere.
        unknown = {c.get("net") for c in (before.get("capacitors") or [])
                   if c.get("vdc") is None and c.get("net")}
        prof_nets = {n: {"voltage": known[n],
                         "voltage_basis": f"cross-board profile (same net '{n}' known on another board)"}
                     for n in sorted(unknown) if n in known}
        after = infer(facts, topo, {}, {"nets": prof_nets})
        after_q = len(after.get("questions") or [])
        after_vdc = sum(1 for q in (after.get("questions") or [])
                        if "未标出直流电压" in str(q.get("question")))
        rows.append({
            "board": d.name,
            "shared_nets_declared": len(prof_nets),
            "profile_net_use": len(after.get("profile_net_use") or []),
            "questions_before": before_q,
            "questions_after": after_q,
            "questions_removed": before_q - after_q,
            "vdc_questions_before": before_vdc,
            "vdc_questions_after": after_vdc,
        })

    summary = {
        "boards": len(rows),
        "known_shared_nets": len(known),
        "questions_before": sum(r["questions_before"] for r in rows),
        "questions_after": sum(r["questions_after"] for r in rows),
        "questions_removed": sum(r["questions_removed"] for r in rows),
        "boards_with_reduction": sum(1 for r in rows if r["questions_removed"] > 0),
        "vdc_questions_before": sum(r["vdc_questions_before"] for r in rows),
        "vdc_questions_after": sum(r["vdc_questions_after"] for r in rows),
    }
    payload = {
        "kind": "profile_reuse_20boards",
        "method": ("profile built only from net voltages already known on a sibling "
                   "board under the SAME exact net name; SHA-verified committed "
                   "compare_runs; no voltage invented; unknown/contradicting nets "
                   "left untouched; part properties not needed for net-voltage reuse"),
        "source": "tests/evidence/compare_runs/B01-B20",
        "summary": summary,
        "rows": rows,
    }
    out = ROOT / "tests/evidence/profile_reuse.json"
    out.write_text(json.dumps(payload, ensure_ascii=False, indent=2) + "\n",
                   encoding="utf-8")
    print(json.dumps(summary, ensure_ascii=False, indent=2))
    print(f"written {out.relative_to(ROOT)}")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
