#!/usr/bin/env python3
"""False-positive regression bench.

Every board in `bench/cases/` is a KNOWN-GOOD board: a real project whose
design is correct. Running the auditor on any of them must produce ZERO
findings. A single finding means the rule produced a false positive, and
the bench fails.

Why this matters
-----------------
A rule set that only ever reports problems looks impressive and is
useless. The only way to prove a safety checker does not cry wolf is to
show it staying silent on boards that are fine. The bench is that proof,
and it is regression-protected: a rule change that starts flagging correct
boards breaks the build.

Cases are REAL project folders (`.eprj3` layout) with real netlists and
real `.esch2` geometry — not hand-written fact files. Each case declares
what it is proving and why it must stay silent.

Usage:
    python bench.py [--json] [--verbose]
"""
from __future__ import annotations

import argparse
import json
import subprocess
import sys
from pathlib import Path
from typing import Any

ROOT = Path(__file__).resolve().parent.parent
BENCH_DIR = ROOT / "bench" / "cases"
SCRIPTS = ROOT / "scripts"


def run(cmd: list[str], cwd: Path) -> tuple[int, str, str]:
    p = subprocess.run(cmd, capture_output=True, text=True, cwd=str(cwd),
                       encoding="utf-8", errors="replace")
    return p.returncode, p.stdout, p.stderr


def run_case(case_dir: Path, verbose: bool = False) -> dict[str, Any]:
    """Audit one bench case; it must produce zero findings."""
    name = case_dir.name
    meta_path = case_dir / "bench.json"
    meta: dict[str, Any] = {}
    if meta_path.exists():
        meta = json.loads(meta_path.read_text(encoding="utf-8"))

    work = case_dir / "_bench_out"
    work.mkdir(exist_ok=True)
    facts = work / "facts.json"
    topo = work / "topology.json"
    inferred = work / "inferred.json"
    report = work / "report.json"

    rc, out, err = run([sys.executable, str(SCRIPTS / "extract.py"), str(case_dir),
                         "--out", str(facts)], ROOT)
    if rc != 0:
        return {"case": name, "ok": False, "stage": "extract", "error": err[:400]}

    rc, out, err = run([sys.executable, str(SCRIPTS / "connectivity.py"), str(case_dir),
                         "--out", str(topo)], ROOT)
    if rc != 0:
        return {"case": name, "ok": False, "stage": "connectivity", "error": err[:400]}

    # The zero-declaration path: derive the design intent from the project
    # files alone. A bench case is audited exactly the way a stranger's
    # board would be — no hand-written declaration.
    rc, out, err = run([sys.executable, str(SCRIPTS / "infer.py"), "--facts", str(facts),
                         "--topology", str(topo), "--out", str(inferred)], ROOT)
    if rc != 0:
        return {"case": name, "ok": False, "stage": "infer", "error": err[:400]}

    cmd = [sys.executable, str(SCRIPTS / "audit.py"), "--facts", str(facts),
           "--inferred", str(inferred)]
    declared = case_dir / "declared.json"
    if declared.exists():
        cmd += ["--declared", str(declared)]
    cmd += ["--out", str(report)]
    rc, out, err = run(cmd, ROOT)
    if rc != 0:
        return {"case": name, "ok": False, "stage": "audit", "error": err[:400]}

    rep = json.loads(report.read_text(encoding="utf-8"))
    findings = rep.get("findings") or []
    result = {
        "case": name,
        "title": meta.get("title", name),
        "proves": meta.get("proves", ""),
        "why_silent": meta.get("why_silent", ""),
        "ok": len(findings) == 0,
        "findings": findings,
        "summary": rep.get("summary", {}),
        "coverage": (rep.get("coverage") or {}).get("rules_automatically_evaluable", []),
    }
    if verbose and findings:
        result["detail"] = json.dumps(findings, ensure_ascii=False)[:1200]
    return result


def main() -> int:
    ap = argparse.ArgumentParser(description="False-positive regression bench")
    ap.add_argument("--json", action="store_true", help="emit machine-readable output")
    ap.add_argument("--verbose", action="store_true")
    args = ap.parse_args()

    if not BENCH_DIR.exists():
        print(json.dumps({"ok": False, "error": f"bench dir not found: {BENCH_DIR}"},
                         ensure_ascii=False), file=sys.stderr)
        return 2

    cases = sorted(d for d in BENCH_DIR.iterdir() if d.is_dir() and not d.name.startswith("_"))
    results = [run_case(c, args.verbose) for c in cases]
    failed = [r for r in results if not r.get("ok")]

    payload = {
        "ok": not failed,
        "total": len(results),
        "passed": len(results) - len(failed),
        "failed": len(failed),
        "cases": results,
        "principle": "Every bench case is a known-correct board. Any finding "
                     "on a known-correct board is a false positive and fails "
                     "the bench.",
    }
    if args.json:
        print(json.dumps(payload, ensure_ascii=False, indent=2))
    else:
        print(f"bench: {payload['passed']}/{payload['total']} known-good boards stayed silent")
        for r in results:
            mark = "PASS" if r.get("ok") else "FAIL"
            print(f"  [{mark}] {r['case']}: {r.get('title', '')}")
            if not r.get("ok"):
                if r.get("stage"):
                    print(f"         stage={r['stage']} error={r.get('error','')[:300]}")
                for f in (r.get("findings") or [])[:5]:
                    print(f"         FP -> {f.get('rule')} {f.get('severity')} {f.get('title')}")
    return 0 if payload["ok"] else 1


if __name__ == "__main__":
    raise SystemExit(main())
