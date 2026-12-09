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

# Two real shapes of an EasyEDA Pro project, and they are NOT interchangeable:
#
#   .epro2  a single self-contained archive file. Auditing it means
#           unpacking it first (preflight.py does that).
#
#   .eprj3  a PROJECT FOLDER. The .eprj3 file inside is only the project
#           descriptor (a few KB of JSON); the actual design lives in the
#           sibling sch/ pcb/ panel/ folders. Handing the .eprj3 FILE to
#           the extractor yields zero components -- the folder is the unit.
#
# The old rule ("a directory containing a file literally named
# project.eprj3") matched almost nothing in the wild: EasyEDA names the
# descriptor after the project (深职大NFC.eprj3, preflight_live_*.eprj3).
ARCHIVE_SUFFIX = ".epro2"
DESCRIPTOR_SUFFIX = ".eprj3"

# Directories that never contain a board but do contain a lot of files.
SKIP_DIR_NAMES = {
    ".git", ".hg", ".svn", "node_modules", "__pycache__", ".venv", "venv",
    ".idea", ".vscode", ".pytest_cache", ".mypy_cache", "dist", "build",
}

# Guard against pathological trees; real project layouts are 1-3 deep.
DEFAULT_MAX_DEPTH = 12


def is_project_dir(d: Path) -> bool:
    """True when `d` is an EasyEDA Pro project FOLDER.

    A project folder is identified by the .eprj3 descriptor it contains,
    whatever that descriptor happens to be named.
    """
    try:
        for child in d.iterdir():
            if child.is_file() and child.suffix.lower() == DESCRIPTOR_SUFFIX:
                return True
    except OSError:
        return False
    return False


def discover(directory: Path, max_depth: int = DEFAULT_MAX_DEPTH,
             exclude: set[Path] | None = None) -> list[Path]:
    """Every auditable project under `directory`, at any depth.

    Real users keep one folder per board, so a scan that only looks at the
    top level finds nothing on a real project tree. Returns the units that
    can actually be audited: .epro2 archive files, and project FOLDERS.
    """
    root = Path(directory).resolve()
    skip = {p.resolve() for p in (exclude or set())}
    found: list[Path] = []
    seen: set[Path] = set()

    def walk(d: Path, depth: int) -> None:
        try:
            d = d.resolve()
        except OSError:
            return
        if d in skip or d in seen:
            return
        seen.add(d)
        if depth > max_depth:
            return
        try:
            children = sorted(d.iterdir(), key=lambda p: p.name.lower())
        except OSError:
            return
        for p in children:
            if p.is_file() and p.suffix.lower() == ARCHIVE_SUFFIX:
                if p not in found:
                    found.append(p)
        if is_project_dir(d):
            # The folder IS the project. Do not descend: its sch/ pcb/
            # panel/ children are parts of this board, not more boards.
            if d not in found:
                found.append(d)
            return
        for p in children:
            if p.is_dir() and p.name not in SKIP_DIR_NAMES and not p.name.startswith("."):
                walk(p, depth + 1)

    walk(root, 0)
    return sorted(found, key=lambda p: str(p).lower())


def _rel(project: Path, root: Path) -> str:
    """Path of the project relative to the scanned root (POSIX separators).

    Two boards in different subfolders can share a file name; the relative
    path is what tells them apart in the CSV ledger.
    """
    try:
        return project.resolve().relative_to(root.resolve()).as_posix()
    except ValueError:
        return project.name


def slug_for(project: Path, root: Path) -> str:
    """A unique, filesystem-safe output name for a project.

    Nested boards can share a file name (two subfolders each holding
    "board.epro2"), so the relative path is folded in instead of the
    bare stem -- otherwise one board's output silently overwrites
    another's.
    """
    try:
        rel = project.resolve().relative_to(root.resolve())
    except ValueError:
        rel = Path(project.name)
    parts = list(rel.parts)
    if parts:
        parts[-1] = Path(parts[-1]).stem
    raw = "__".join(p for p in parts if p) or project.stem
    return "".join(ch if (ch.isalnum() or ch in "-_") else "_" for ch in raw)[:120]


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
    ap.add_argument("--max-depth", type=int, default=DEFAULT_MAX_DEPTH,
                    help="how deep to scan for projects (default: %(default)s)")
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
    csv_path = Path(args.csv).resolve()
    csv_path.parent.mkdir(parents=True, exist_ok=True)
    batch_out = csv_path.parent / "batch_out"
    # The output tree lives next to the CSV. If the user points --batch at
    # a folder that contains it, the scan must not eat its own output.
    projects = discover(folder, max_depth=args.max_depth, exclude={batch_out})
    if not projects:
        print(json.dumps({
            "ok": False,
            "error": (f"no auditable project under {folder} "
                      f"(searched up to depth {args.max_depth}; an .epro2 archive "
                      f"or a folder containing a .eprj3 descriptor both count)"),
        }, ensure_ascii=False), file=sys.stderr)
        return 2

    rows: list[dict[str, Any]] = []
    t_all = time.monotonic()

    for proj in projects:
        t0 = time.monotonic()
        out_dir = batch_out / slug_for(proj, folder)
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
            "path": _rel(proj, folder),
            "sha256": ((payload.get("input") or {}).get("sha256") or "")[:16],
            "status": "ok" if payload.get("ok") else "error",
            "verdict": v.get("state") or "—",
            "findings": (rep.get("summary") or {}).get("total", 0),
            "critical": crit, "high": high,
            "questions": len(rep.get("questions") or []),
            "observations": len(rep.get("observations") or []),
            "coverage": f"{cov.get('rules_evaluable_count', 0)}/{cov.get('rules_total', 9)}",
            "rules_hit": ";".join(cov.get("rules_hit") or []),
            "seconds": elapsed,
            "error": str(payload.get("error") or "")[:120],
        })

    fields = ["project", "path", "sha256", "status", "verdict", "findings",
              "critical", "high", "observations", "questions", "coverage",
              "rules_hit", "seconds", "error"]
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
