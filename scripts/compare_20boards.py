#!/usr/bin/env python3
"""Re-run all 20 open-source boards with the SAME pipeline and build a
before/after comparison table.

'Before' numbers come from the committed real_boards_batch.json (tool v0.5.1,
rules 2026-12-09). 'After' numbers come from re-running each .epro2 through the
current preflight.py on the identical input bytes (SHA-256 re-verified).

Writes tests/evidence/comparison_20boards.json. Never modifies source projects.
"""
from __future__ import annotations

import hashlib
import json
import subprocess
import sys
import time
from pathlib import Path
from typing import Any

ROOT = Path(__file__).resolve().parent.parent
SCRIPTS = ROOT / "scripts"
sys.path.insert(0, str(SCRIPTS))
import toolmeta  # noqa: E402
BATCH = ROOT / "tests" / "evidence" / "real_boards_batch.json"
OUT = ROOT / "tests" / "evidence" / "comparison_20boards.json"
RUNS = ROOT / "tests" / "evidence" / "compare_runs"
SRC = Path("D:/Desktop/嘉立创")


def sha256(path: Path) -> str:
    h = hashlib.sha256()
    with path.open("rb") as fh:
        for chunk in iter(lambda: fh.read(1 << 20), b""):
            h.update(chunk)
    return h.hexdigest()


def main() -> int:
    batch = json.loads(BATCH.read_text(encoding="utf-8"))
    rows: list[dict[str, Any]] = []
    RUNS.mkdir(parents=True, exist_ok=True)
    for b in batch["boards"]:
        archive = str(b["archive"])
        src = SRC / archive
        row: dict[str, Any] = {
            "id": b["id"], "archive": archive,
            "sha256_expected": b.get("sha256"),
            "before": {
                "verdict": b.get("verdict"),
                "findings_total": b.get("findings_total"),
                "rules_hit": sorted({f.get("rule") for f in b.get("findings", []) if f.get("rule")}),
                "evaluable": b.get("evaluable_rules"),
            },
        }
        if not src.exists():
            row["after"] = {"error": "source archive missing"}
            row["sha256_match"] = False
            rows.append(row)
            print(f"{b['id']}: source missing", flush=True)
            continue
        actual = sha256(src)
        row["sha256_actual"] = actual
        row["sha256_match"] = (actual == b.get("sha256"))
        out = RUNS / b["id"]
        # Never reuse a previous run's artefacts. A failed rerun that silently
        # reads a stale report.json is evidence contamination: B15 once kept a
        # v0.5.2 report (209 questions) inside a v0.5.4 comparison table.
        # Compare mtime instead of deleting directories (bulk-delete guards
        # refuse to remove a whole run tree, and deletion is unnecessary).
        started = time.time()
        r = subprocess.run(
            [sys.executable, str(SCRIPTS / "preflight.py"), str(src),
             "--out", str(out), "--quiet"],
            capture_output=True, text=True, encoding="utf-8", errors="replace",
            timeout=600)
        rep = out / "report.json"
        if not rep.exists():
            row["after"] = {"error": (r.stderr or "")[:300], "exit": r.returncode}
            print(f"{b['id']}: no report (exit {r.returncode})", flush=True)
            rows.append(row)
            continue
        if rep.stat().st_mtime < started - 1:
            row["after"] = {"error": "stale report from a previous run",
                            "exit": r.returncode}
            print(f"{b['id']}: stale report (mtime before rerun)", flush=True)
            rows.append(row)
            continue
        d = json.loads(rep.read_text(encoding="utf-8"))
        current_version = toolmeta.TOOL_VERSION
        if (d.get("tool") or {}).get("version") != current_version:
            row["after"] = {"error": "stale/wrong tool version in report",
                            "exit": r.returncode,
                            "reported_version": (d.get("tool") or {}).get("version")}
            print(f"{b['id']}: stale report version", flush=True)
            rows.append(row)
            continue
        v = d.get("verdict") or {}
        findings = d.get("findings") or []
        row["after"] = {
            "verdict": v.get("state"),
            "findings_total": len(findings),
            "blocking": v.get("blocking_findings"),
            "informational": v.get("informational_findings"),
            "rules_hit": sorted({f.get("rule") for f in findings if f.get("rule")}),
            "evaluable": v.get("evaluable_rules"),
            "core_evaluated": v.get("core_evaluated"),
            "core_blocked": v.get("core_blocked"),
            "observations": len(d.get("observations") or []),
            "questions": len(d.get("questions") or []),
            "tool_version": (d.get("tool") or {}).get("version"),
            "rules_version": (d.get("ruleset") or {}).get("version"),
        }
        print(f"{b['id']}: {row['before']['verdict']}/{row['before']['findings_total']}"
              f" -> {row['after']['verdict']}/{row['after']['findings_total']}"
              f"  sha={'ok' if row['sha256_match'] else 'MISMATCH'}", flush=True)
        rows.append(row)

    # Summary computed from the actual rows -- no hard-coded numbers.
    ok = [r for r in rows if "error" not in r.get("after", {})]
    from collections import Counter
    before_v = Counter(r["before"]["verdict"] for r in ok)
    after_v = Counter(r["after"]["verdict"] for r in ok)
    out_obj = {
        "kind": "before_after_comparison_20boards",
        "method": "same pipeline, identical input bytes (SHA-256 verified); "
                  "before from committed batch, after from live re-run",
        "before_tool_version": batch.get("tool_version"),
        "before_rules_version": batch.get("rules_version"),
        "after_tool_version": (ok[0]["after"].get("tool_version") if ok else None),
        "after_rules_version": (ok[0]["after"].get("rules_version") if ok else None),
        "summary": {
            "boards": len(rows), "rerun_ok": len(ok),
            "sha256_all_match": all(r.get("sha256_match") for r in rows),
            "before_verdicts": dict(before_v), "after_verdicts": dict(after_v),
            "before_findings_total": sum(r["before"]["findings_total"] for r in ok),
            "after_findings_total": sum(r["after"]["findings_total"] for r in ok),
            "before_r05": sum(1 for r in ok if "R05" in r["before"]["rules_hit"]),
            "after_r05": sum(1 for r in ok if "R05" in r["after"]["rules_hit"]),
            "after_observations_total": sum(r["after"].get("observations") or 0 for r in ok),
            "after_boards_with_observations": sum(
                1 for r in ok if (r["after"].get("observations") or 0) > 0),
            "after_questions_total": sum(r["after"].get("questions") or 0 for r in ok),
        },
        "rows": rows,
    }
    OUT.write_text(json.dumps(out_obj, ensure_ascii=False, indent=2), encoding="utf-8")
    print(json.dumps(out_obj["summary"], ensure_ascii=False, indent=2), flush=True)
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
