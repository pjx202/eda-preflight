#!/usr/bin/env python3
"""Build the distributable zip with a strict exclusion list.

    python scripts/make_zip.py [--out ../eda-preflight.zip]

WHY
---
A previous release shipped a 400 KB SQLite session file that EasyEDA Pro
dropped in the project root. gitignore cannot remove a file from disk, and
an ad-hoc `zip -r` happily packs it. This script makes the exclusion list
explicit, testable, and reproducible.

It refuses to include:
  * .git, __pycache__, *.pyc
  * editor scratch: any 32-character bare filename (SQLite session)
  * scratch output dirs: _bench_out/, _preflight/, .ci_out/, .ci_*/
  * secrets: .env*, *.key, sid_*.txt
  * any file containing a live API key pattern
"""
from __future__ import annotations

import argparse
import fnmatch
import re
import sys
import zipfile
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
SKIP_DIRS = {"__pycache__", ".git", "_bench_out", "_preflight",
             ".ci_out", ".ci_zero", ".ci_zero2"}
# Re-run intermediates: the measured numbers live in the small evidence JSONs
# (comparison_20boards.json / labeling.json / question_consolidation.json).
# The full per-board runs are 53 MB and are already gitignored -- the release
# zip must track the same set the repository tracks, or the published package
# is 70x larger than the checkout it came from.
SKIP_DIRS.update({"compare_runs", "labeling_runs"})
# Per-board run output dirs: "<project>_preflight/" and unpacked project
# scratch. These are tool OUTPUT, not source; git already ignores them
# ("*_preflight/"), so the package must too.
SKIP_DIR_SUFFIX = ("_preflight",)
SKIP_DIR_PREFIX = ("_unpack_", "live_project_")
SKIP_GLOBS = ("*.pyc", "*.key", "*.tmp", ".env", ".env.*", "sid_*.txt", "probe_*.js")
SQLITE_NAME = re.compile(r"^[0-9a-f]{32}$")
SECRET = re.compile(
    rb"(?:sk-[A-Za-z0-9]{20,}|(?:ARK|ZHIPU|DEEPSEEK|MOONSHOT|DASHSCOPE|OPENAI)"
    rb"_API_KEY\s*=\s*['\"][^'\"]{8,})")


def _skipped_dir(rel: Path) -> str | None:
    """Return the reason this directory is excluded, or None to keep it."""
    for part in rel.parts:
        if part in SKIP_DIRS:
            return f"[skip dir] {part}"
    for part in rel.parts:
        if part.endswith(SKIP_DIR_SUFFIX):
            return f"[skip run output] {part}"
        if part.startswith(SKIP_DIR_PREFIX):
            return f"[skip scratch] {part}"
    return None


def collect(root: Path) -> list[tuple[Path, str]]:
    chosen: list[tuple[Path, str]] = []
    for p in sorted(root.rglob("*")):
        rel = p.relative_to(root)
        if p.is_dir():
            reason = _skipped_dir(rel)
            if reason:
                print(f"  {reason}: {rel}", file=sys.stderr)
                continue
        if any(part in SKIP_DIRS for part in rel.parts):
            continue
        if any(part.endswith(SKIP_DIR_SUFFIX) or part.startswith(SKIP_DIR_PREFIX)
               for part in rel.parts):
            continue
        if SQLITE_NAME.match(p.name):
            print(f"  [skip editor scratch] {rel}", file=sys.stderr)
            continue
        if any(fnmatch.fnmatch(p.name, g) for g in SKIP_GLOBS):
            continue
        if p.is_file():
            data = p.read_bytes()
            if SECRET.search(data):
                print(f"  [REFUSED: possible secret] {rel}", file=sys.stderr)
                raise SystemExit("refusing to package a file containing an API key")
            chosen.append((p, str(Path(root.name) / rel)))
    return chosen


def main() -> int:
    ap = argparse.ArgumentParser(description="build the release zip")
    ap.add_argument("--out", default=str(ROOT.parent / "eda-preflight.zip"))
    args = ap.parse_args()
    out = Path(args.out).resolve()
    out.parent.mkdir(parents=True, exist_ok=True)

    files = collect(ROOT)
    with zipfile.ZipFile(out, "w", zipfile.ZIP_DEFLATED, compresslevel=9) as z:
        for p, arc in files:
            z.write(p, arc)

    with zipfile.ZipFile(out) as z:
        bad = z.testzip()
        names = z.namelist()
    if bad:
        raise SystemExit(f"corrupt zip entry: {bad}")
    leaked = [n for n in names if SQLITE_NAME.match(n.rsplit("/", 1)[-1])]
    if leaked:
        raise SystemExit(f"SQLite scratch still packaged: {leaked}")
    print(f"zip: {out}")
    print(f"files: {len(names)}  size: {out.stat().st_size} bytes")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
