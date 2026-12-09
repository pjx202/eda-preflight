#!/usr/bin/env python3
"""Batch mode for eda-preflight.

Scan a directory of projects / .epro2 archives, audit each one with the SAME
pipeline as a single board, and emit one CSV ledger. No special-casing: the
per-board numbers come from each child preflight run's stdout JSON.

Exit codes (--fail-on):
  never   always 0 (report-only)
  any       1 if any board emitted any finding (default, backwards compatible)
  critical  1 if any board emitted a critical finding (recommended for CI)
  high      1 if any board emitted critical or high

`--fail-on` is intentionally about VERDICTS, not about questions or coverage:
a board needing human confirmation is not a failed board.
"""
from __future__ import annotations

import argparse
import csv
import json
import subprocess
import sys
import time
from pathlib import Path
from typing import Any

ROOT = Path(__file__).resolve().parent.parent
SCRIPTS = ROOT / "scripts"
PROJECT_SUFFIXES = {".epro2", ".eprj3"}


def discover(directory: Path) -> list[Path]:
    """Projects in one directory, sorted by name for reproducible ledgers."""
    out = [p for p in directory.iterdir()
           if p.is_file() and p.suffix.lower() in PROJECT_SUFFIXES]
    out += [p for p in directory.iterdir()
            if p.is_dir() and (p / "project.eprj3").exists()]
    return sorted(out, key=lambda p: p.name.lower())


def severity_of(rep: dict[str, Any]) -> tuple[int, int]:
    """(critical, high) counts from a report.json's findings."""
    crit = high = 0
    for f in rep.get("findings") or []:
        sev = str(f.get("severity") or "").lower()
        if sev == "critical":
            crit += 1
        elif sev == "high":
            high += 1
    return crit, high


def should_fail(rows: list[dict[str, Any]], policy: str) -> bool:
    if policy == "never":
        return False
    if policy == "any":
        return any(int(r["findings"]) > 0 for r in rows)
    if policy == "high":
        return any(int(r["critical"]) + int(r["high"]) > 0 for r in rows)
    return any(int(r["critical"]) > 0 for r in rows)  # critical (default)


def main(argv: list[str] | None = None) -> int:
    ap = argparse.ArgumentParser(description="Batch-audit projects and emit a CSV ledger")
    ap.add_argument("--batch", required=True, help="folder containing .epro2/.eprj3 projects")
    ap.add_argument("--csv", required=True, help="CSV ledger path")
    ap.add_argument("--fail-on", choices=("never", "critical", "high", "any"),
                    default="any", help="which finding severity makes the exit code 1 "
                                        "(default: any; CI should use critical)")
    ap.add_argument("--html", action="store_true", help="render an HTML report per board")
    ap.add_argument("--quiet", action="store_true")
    args = ap.parse_args(argv)

    folder = Path(args.batch).resolve()
    if not folder.is_dir():
        print(json.dumps({"ok": False, "error": f"not a directory: {folder}"},
                         ensure_ascii=False), file=sys.stderr)
        return 2
    projects = discover(folder)
    if not projects:
        print(json.dumps({"ok": False, "error": f"no .epro2/.eprj3 projects in {folder}"},
                         ensure_ascii=False), file=sys.stderr)
        return 2

    csv_path = Path(args.csv).resolve()
    csv_path.parent.mkdir(parents=True, exist_ok=True)
    rows: list[dict[str, Any]] = []
    t_all = time.monotonic()

    for proj in projects:
        t0 = time.monotonic()
        out_dir = csv_path.parent / "batch_out" / proj.stem
        cmd = [sys.executable, str(SCRIPTS / "preflight.py"), str(proj),
               "--out", str(out_dir), "--quiet"]
        if args.html:
            cmd.append("--html")
        cp = subprocess.run(cmd, capture_output=True, text=True)
        elapsed = round(time.monotonic() - t0, 2)
        try:
            payload = json.loads(cp.stdout)
        except (ValueError, TypeError):
            payload = {"ok": False, "error": (cp.stderr or cp.stdout)[-300:]}
        rep_path = out_dir / "report.json"
        rep = json.loads(rep_path.read_text("utf-8")) if rep_path.exists() else {}
        crit, high = severity_of(rep)
        v = rep.get("verdict") or {}
        cov = rep.get("coverage") or {}
        rows.append({
            "project": proj.name,
            "sha256": ((payload.get("input") or {}).get("sha256") or "")[:16],
            "status": "ok" if payload.get("ok") else "error",
            "verdict": v.get("state") or "—",
            "findings": (rep.get("summary") or {}).get("total", 0),
            "critical": crit, "high": high,
            "questions": len(rep.get("questions") or []),
            "coverage": f"{cov.get('rules_evaluable_count', 0)}/{cov.get('rules_total', 9)}",
            "rules_hit": ";".join(cov.get("rules_hit") or []),
            "seconds": elapsed,
            "error": str(payload.get("error") or "")[:120],
        })

    fields = ["project", "sha256", "status", "verdict", "findings", "critical",
              "high", "questions", "coverage", "rules_hit", "seconds", "error"]
    with csv_path.open("w", newline="", encoding="utf-8-sig") as fh:
        w = csv.DictWriter(fh, fieldnames=fields)
        w.writeheader()
        w.writerows(rows)

    total_s = round(time.monotonic() - t_all, 2)
    payload = {
        "ok": True, "boards": len(rows), "csv": str(csv_path),
        "fail_on": args.fail_on, "total_seconds": total_s,
        "by_verdict": {s: sum(1 for r in rows if r["verdict"] == s)
                       for s in sorted({r["verdict"] for r in rows})},
        "fail": should_fail(rows, args.fail_on),
        "rows": rows,
    }
    if not args.quiet:
        print(json.dumps(payload, ensure_ascii=False, indent=2))
    return 1 if payload["fail"] else 0


if __name__ == "__main__":
    raise SystemExit(main())
