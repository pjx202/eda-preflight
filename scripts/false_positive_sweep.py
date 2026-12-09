#!/usr/bin/env python3
"""Batch-audit a folder of known-good boards and report false positives.

    python scripts/false_positive_sweep.py <boards_dir> [--out FILE]
    python scripts/false_positive_sweep.py --selftest

WHY THIS EXISTS
---------------
"20 known-good boards, 0 hits" is the number an enterprise asks for. But that
number is worthless unless every board carries a human-stated reason it is
known good, and unless boards where no rule could be evaluated are excluded
from the denominator instead of silently counted as "passed".

This script therefore refuses to print a false-positive rate unless a manifest
declares, per board, WHY it is known good. It never calls a finding a false
positive by itself: a hit is listed under `flagged` for a human to judge.

Three buckets, deliberately kept separate:
  clean      - 0 findings AND >=1 rule was actually evaluated     -> denominator
  unverified - 0 findings BUT no rule could be evaluated          -> NOT counted
  flagged    - >=1 finding                                        -> NOT counted
                                                       (needs a human verdict)
"""
from __future__ import annotations

import argparse
import json
import subprocess
import sys
import tempfile
from datetime import datetime, timezone
from pathlib import Path
from typing import Any

ROOT = Path(__file__).resolve().parent.parent
SCRIPTS = ROOT / "scripts"
sys.path.insert(0, str(SCRIPTS))
import toolmeta  # noqa: E402

MANIFEST = "known_good.json"


def run(args: list[str]) -> tuple[int, str, str]:
    p = subprocess.run(args, capture_output=True, text=True, cwd=str(ROOT),
                       encoding="utf-8", errors="replace")
    return p.returncode, p.stdout, p.stderr


def load_manifest(boards_dir: Path) -> dict[str, Any]:
    """A manifest is mandatory. Without a stated reason, a board is not known good."""
    mpath = boards_dir / MANIFEST
    if not mpath.exists():
        return {}
    try:
        data = json.loads(mpath.read_text(encoding="utf-8"))
    except (OSError, ValueError) as exc:
        print(f"manifest unreadable: {exc}", file=sys.stderr)
        return {}
    return data if isinstance(data, dict) else {}


def discover(boards_dir: Path) -> list[Path]:
    """One board = one subdirectory, or one .epro2 archive."""
    items: list[Path] = []
    for p in sorted(boards_dir.iterdir()):
        if p.name.startswith(".") or p.name == MANIFEST:
            continue
        if p.is_dir() or p.suffix.lower() == ".epro2":
            items.append(p)
    return items


def audit_one(board: Path, out_dir: Path) -> dict[str, Any]:
    rc, _stdout, stderr = run([sys.executable, str(SCRIPTS / "preflight.py"),
                               str(board), "--out", str(out_dir)])
    rp = out_dir / "report.json"
    if rc not in (0, 1) or not rp.exists():
        return {"error": f"preflight exited {rc}",
                "detail": stderr.strip()[:400], "verdict": "error"}
    try:
        rep = json.loads(rp.read_text(encoding="utf-8"))
    except (OSError, ValueError) as exc:
        return {"error": f"report unreadable: {exc}", "verdict": "error"}
    v = rep.get("verdict") or {}
    cov = rep.get("coverage") or {}
    summ = rep.get("summary") or {}
    findings = int(summ.get("total") or v.get("findings") or 0)
    evaluable = int(cov.get("rules_evaluable_count") or v.get("evaluable_rules") or 0)
    if findings > 0:
        bucket = "flagged"
    elif evaluable == 0:
        bucket = "unverified"
    else:
        bucket = "clean"
    return {
        "verdict": v.get("state"),
        "findings": findings,
        "rules_evaluable": evaluable,
        "evaluated": cov.get("rules_automatically_evaluable") or [],
        "questions": len(rep.get("questions") or []),
        "bucket": bucket,
        "tool": (rep.get("tool") or {}).get("version"),
        "ruleset_version": (rep.get("ruleset") or {}).get("version"),
        "input_sha256": (rep.get("input") or {}).get("sha256"),
    }


def sweep(boards_dir: Path, out_file: Path) -> dict[str, Any]:
    manifest = load_manifest(boards_dir)
    boards = discover(boards_dir)
    if not boards:
        print("no boards found", file=sys.stderr)
        return {}
    rows: list[dict[str, Any]] = []
    for board in boards:
        why = (manifest.get("boards") or {}).get(board.name)
        why = why.get("why_known_good") if isinstance(why, dict) else why
        row: dict[str, Any] = {"board": board.name}
        if not why:
            row.update({"bucket": "unverified",
                        "note": "no declared reason in known_good.json -- "
                                "excluded from denominator"})
        else:
            row["why_known_good"] = why
            with tempfile.TemporaryDirectory(prefix="fp-sweep-") as td:
                row.update(audit_one(board, Path(td)))
        rows.append(row)

    clean = [r for r in rows if r.get("bucket") == "clean"]
    unver = [r for r in rows if r.get("bucket") == "unverified"]
    flag = [r for r in rows if r.get("bucket") == "flagged"]
    denom = len(clean)
    result = {
        "ok": True,
        "generated_at": datetime.now(timezone.utc).isoformat(),
        "tool": toolmeta.tool_block(ROOT),
        "method": "per board: preflight.py with zero manual declaration; "
                  "a board counts as clean only if >=1 rule was actually evaluated",
        "denominator_rule": "only `clean` boards enter the denominator; "
                            "`unverified` and `flagged` never do",
        "counts": {"total_boards": len(rows), "clean": denom,
                   "unverified": len(unver), "flagged": len(flag)},
        "rate": (f"{len(flag)}/0" if not denom and flag else
                 "not_reported" if not denom else
                 f"{len(flag)}/{denom} (flagged does not equal false positive)"),
        "note": "A flagged finding is not automatically a false positive; "
                "a human must judge it against the board's real design.",
        "rows": rows,
    }
    out_file.parent.mkdir(parents=True, exist_ok=True)
    out_file.write_text(json.dumps(result, ensure_ascii=False, indent=2) + "\n",
                        encoding="utf-8")
    return result


def selftest() -> int:
    rc, out, err = run([sys.executable, str(SCRIPTS / "preflight.py"), "--version"])
    ok = rc == 0 and "0.5" in out
    print(json.dumps({"selftest": "ok" if ok else "failed",
                      "version_output": (out or err).strip()[:200]}, ensure_ascii=False))
    return 0 if ok else 1


def main() -> int:
    ap = argparse.ArgumentParser(description=__doc__)
    ap.add_argument("boards_dir", nargs="?", help="folder of known-good boards")
    ap.add_argument("--out", default=str(ROOT / "tests/evidence/false_positive_sweep.json"))
    ap.add_argument("--selftest", action="store_true")
    args = ap.parse_args()
    if args.selftest:
        return selftest()
    if not args.boards_dir:
        ap.error("boards_dir is required (or --selftest)")
    d = Path(args.boards_dir).resolve()
    if not d.is_dir():
        print(f"not a directory: {d}", file=sys.stderr)
        return 2
    res = sweep(d, Path(args.out).resolve())
    if not res:
        return 2
    c = res["counts"]
    print(json.dumps({"ok": True, "out": args.out,
                      "boards": c["total_boards"], "clean": c["clean"],
                      "unverified": c["unverified"], "flagged": c["flagged"],
                      "rate": res["rate"]}, ensure_ascii=False, indent=2))
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
