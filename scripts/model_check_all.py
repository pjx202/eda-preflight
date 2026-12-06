#!/usr/bin/env python3
"""Run the cross-vendor compatibility check against EVERY vendor that has a key.

    export ARK_API_KEY=... ZHIPU_API_KEY=... DEEPSEEK_API_KEY=...
    python scripts/model_check_all.py

WHY
---
The competition counts one point per vendor that was ACTUALLY tested and
passed. "The adapter exists" is not "the vendor was verified". This script
therefore does two things and refuses to do a third:

  1. runs the real check against every vendor whose API key is present in
     the environment;
  2. writes a scoreboard that lists, per vendor, whether it was tested, and
     whether it passed.

A vendor without a key is reported as `skipped` -- never as a pass. The
script never stores a key, and the scoreboard never contains one.

Usage:
    python scripts/model_check_all.py [--out-dir tests/evidence/model_runs]
                                      [--slug-suffix __v2]
"""
from __future__ import annotations

import argparse
import json
import os
import subprocess
import sys
from pathlib import Path
from typing import Any

ROOT = Path(__file__).resolve().parent.parent
SCRIPTS = ROOT / "scripts"
sys.path.insert(0, str(SCRIPTS))
from model_check import VENDORS  # noqa: E402


def main() -> int:
    ap = argparse.ArgumentParser(description="Run every configured vendor check")
    ap.add_argument("--out-dir", default=str(ROOT / "tests" / "evidence" / "model_runs"))
    ap.add_argument("--slug-suffix", default="__v2")
    ap.add_argument("--report", default=str(ROOT / "tests" / "evidence" /
                                            "model_samples" / "v1" / "report.json"))
    ap.add_argument("--facts", default=str(ROOT / "tests" / "evidence" /
                                           "model_samples" / "v1" / "facts.json"))
    ap.add_argument("--prompt", default=str(ROOT / "assets" / "model_prompt.md"))
    ap.add_argument("--only", help="comma-separated vendor ids to run")
    args = ap.parse_args()

    only = {v.strip() for v in args.only.split(",")} if args.only else None
    results: list[dict[str, Any]] = []

    for vid, cfg in sorted(VENDORS.items()):
        if only and vid not in only:
            continue
        key_env = cfg.get("key_env", "")
        key = os.environ.get(key_env, "") if key_env else ""
        model = cfg.get("model", "")
        if not key:
            results.append({"vendor": vid, "model": model, "status": "skipped",
                            "reason": f"environment variable {key_env} not set",
                            "counts_toward_score": False})
            continue
        if not model or model.startswith("("):
            results.append({"vendor": vid, "model": model, "status": "skipped",
                            "reason": "no model id configured for this vendor",
                            "counts_toward_score": False})
            continue
        cmd = [sys.executable, str(SCRIPTS / "model_check.py"), "--vendor", vid,
               "--model", model, "--out-dir", args.out_dir,
               "--report", args.report, "--facts", args.facts, "--prompt", args.prompt,
               "--slug", f"{model}{args.slug_suffix}"]
        proc = subprocess.run(cmd, capture_output=True, text=True, cwd=str(ROOT),
                              encoding="utf-8", errors="replace")
        record: dict[str, Any] = {"vendor": vid, "model": model, "key_env": key_env}
        try:
            payload = json.loads(proc.stdout.strip().splitlines()[-1])
        except (ValueError, IndexError):
            payload = {"ok": False, "error": (proc.stderr or proc.stdout)[-400:]}
        record["status"] = "passed" if payload.get("pass") else "failed"
        record["pass"] = bool(payload.get("pass"))
        record["counts_toward_score"] = bool(payload.get("pass"))
        record["assertions"] = payload.get("assertions")
        record["record_file"] = payload.get("record")
        if not record["pass"]:
            record["error"] = payload.get("error")
        results.append(record)

    tested = [r for r in results if r.get("counts_toward_score")]

    # ---- merge the RECORDED evidence -------------------------------------
    # The scoreboard must not depend on whether a key happens to be set on
    # this machine: a vendor that was tested and passed has a record on
    # disk, and that record is the evidence. Vendors without a record are
    # 'not verified' no matter what the adapters support.
    recorded: dict[str, list[str]] = {}
    desktop_only: list[str] = []
    out_dir = Path(args.out_dir)
    for f in sorted(out_dir.glob("*.json")):
        if f.name == "scoreboard.json":
            continue
        try:
            rec = json.loads(f.read_text(encoding="utf-8"))
        except (OSError, ValueError):
            continue
        vid = rec.get("vendor_id")
        if not vid or not rec.get("pass"):
            continue
        model_name = str(rec.get("model") or "")
        if "模式" in model_name:
            # desktop-client path: reproducible only by hand, so it is shown
            # separately and does not count as an API-verified vendor
            desktop_only.append(f.name)
            continue
        recorded.setdefault(vid, []).append(f.name)

    for r in results:
        if r.get("status") == "skipped" and r["vendor"] in recorded:
            r["status"] = "verified_from_record"
            r["counts_toward_score"] = True
            r["record_files"] = recorded[r["vendor"]]

    verified = sorted({r["vendor"] for r in results if r.get("counts_toward_score")})
    configured = sorted(VENDORS)
    pending = [v for v in configured if v not in verified]
    scoreboard = {
        "tool": "eda-preflight",
        "kind": "vendor_scoreboard",
        "summary_zh": (f"{len(verified)} 家已实测通过 / {len(pending)} 家待测"
                       + (f"（待测：{', '.join(pending)}）" if pending else "")),
        "principle": "A vendor counts only when the check was actually run "
                     "against that vendor's API and all four assertions passed. "
                     "A vendor without a passing record is 'skipped', never a pass.",
        "vendors_configured": configured,
        "vendors_tested_and_passed": len(verified),
        "vendors_verified": verified,
        "vendors_pending": pending,
        "desktop_client_records_not_counted": desktop_only,
        "results": results,
    }
    out = out_dir / "scoreboard.json"
    out.parent.mkdir(parents=True, exist_ok=True)
    out.write_text(json.dumps(scoreboard, ensure_ascii=False, indent=2), encoding="utf-8")

    print(json.dumps({"ok": True, "scoreboard": str(out),
                      "vendors_tested_and_passed": len(verified),
                      "verified": verified,
                      "results": [{"vendor": r["vendor"], "status": r["status"]}
                                  for r in results]}, ensure_ascii=False, indent=2))
    return 0 if verified else 1


if __name__ == "__main__":
    raise SystemExit(main())
