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
SKIP_GLOBS = ("*.pyc", "*.key", "*.tmp", ".env", ".env.*", "sid_*.txt", "probe_*.js")
SQLITE_NAME = re.compile(r"^[0-9a-f]{32}$")
SECRET = re.compile(
    rb"(?:sk-[A-Za-z0-9]{20,}|(?:ARK|ZHIPU|DEEPSEEK|MOONSHOT|DASHSCOPE|OPENAI)"
    rb"_API_KEY\s*=\s*['\"][^'\"]{8,})")


def collect(root: Path) -> list[tuple[Path, str]]:
    chosen: list[tuple[Path, str]] = []
    for p in sorted(root.rglob("*")):
        rel = p.relative_to(root)
        if any(part in SKIP_DIRS for part in rel.parts):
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
