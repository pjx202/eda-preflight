#!/usr/bin/env python3
"""Sync the repository into the installed Skill directory, and prove it matches.

WHY THIS EXISTS
---------------
    A WorkBuddy Skill is a COPY of this repository, dropped into a host skill
    directory. Nothing keeps the two in step: the copy drifts the moment the
    repository moves on, and the person using the Skill has no way to tell.
    A stale Skill that still claims to be v0.7.0 while the repository is at
    v0.8.0 is worse than no Skill, because it fails silently.

    Two jobs, and they are separate on purpose:

      * SYNC  -- copy the runtime subset from the repository to the installed
                 directory, overwriting what is there.
      * CHECK -- compare the two and report every difference, changing
                 nothing. This is the gate you run before a demo, because
                 "I think I synced it" is not a fact you can put on camera.

    The runtime subset is what the Skill needs to RUN, not what the
    repository needs to develop. Run artefacts, caches and the 70 MB of
    evidence dumps are deliberately excluded -- a Skill is not a development
    environment.

    Usage:
        python scripts/sync_skill.py --check          # report drift, change nothing
        python scripts/sync_skill.py --sync            # copy + report
        python scripts/sync_skill.py --sync --clean    # also remove run artefacts
        python scripts/sync_skill.py --list            # show what is inside the subset

    Exit code: 0 when the installed copy matches (or after a successful
    sync), 1 when --check finds drift, 2 when the paths do not make sense.
"""
from __future__ import annotations

import argparse
import fnmatch
import hashlib
import shutil
import subprocess
import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent

# Directories and files that make up a runnable Skill. Everything here is
# either code, a rule table, or documentation the agent reads at runtime.
RUNTIME_DIRS = ("scripts", "references", "assets", "examples")
RUNTIME_FILES = ("SKILL.md", "README.md", "ACCEPTANCE.md", "CHANGELOG.md",
                 "rules.json", "requirements.txt", "LICENSE")

# The test tree is included, but only what the Skill can actually use:
# the fixtures are needed by skill_smoke.py (the command contract check),
# and the bench cases are needed by the false-positive regression. The
# evidence directory is included by GIT TRACKED SET only -- the working copy
# also holds 70 MB of re-run dumps that no Skill needs.
INCLUDED_TEST_DIRS = ("tests/fixtures", "tests/case1_safe", "tests/case2_unsafe",
                      "tests/case3_boundary", "tests/case3_esch2", "bench/cases")
INCLUDED_TEST_FILES = ("tests/README.md",)

# Never copied: development-only material.
EXCLUDED_DIRS = (".git", ".github", "__pycache__")
EXCLUDED_GLOBS = ("*.pyc", "*.pyo", ".DS_Store", "*.tmp")
EXCLUDED_PARTS = ("__pycache__", "_bench_out")

# Artefacts a previous run left inside the Skill directory. These are the
# symptoms of the bug this script also prevents: the tool used to write its
# output into whatever directory it was run from, and the Skill directory is
# exactly where an agent tends to run it from.
RUN_ARTEFACT_GLOBS = ("*_preflight", "*_preflight/*", "_unpack_*", "_unpack_*/*",
                       "_bench_out", "_bench_out/*", "_preflight", "_preflight/*",
                       "compare_runs", "labeling_runs")

DEFAULT_TARGET = Path.home() / ".workbuddy/skills/eda-preflight"


def sha256(path: Path) -> str:
    h = hashlib.sha256()
    with path.open("rb") as fh:
        for chunk in iter(lambda: fh.read(1 << 20), b""):
            h.update(chunk)
    return h.hexdigest()


def has_excluded_part(rel: Path) -> bool:
    return any(part in EXCLUDED_PARTS for part in rel.parts)


def is_excluded(rel: Path) -> bool:
    if rel.parts and rel.parts[0] in EXCLUDED_DIRS:
        return True
    return any(fnmatch.fnmatch(rel.name, g) for g in EXCLUDED_GLOBS)


def git_tracked(root: Path, subdir: str) -> set[Path]:
    """The git-tracked files under `subdir`, relative to `root`.

    The working copy of tests/evidence holds 70 MB of re-run dumps that are
    not in git. Copying the whole directory into the Skill would put 70 MB of
    scratch data where a person has to look for the tool. Only what is
    tracked -- the evidence a reviewer checks -- gets copied.
    """
    out: set[Path] = set()
    try:
        p = subprocess.run(["git", "-C", str(root), "ls-files", "--", subdir],
                           capture_output=True, text=True, encoding="utf-8",
                           errors="replace")
    except OSError:
        return out
    if p.returncode != 0:
        return out
    for line in p.stdout.splitlines():
        if line.strip():
            out.add(Path(line.strip()))
    return out


def runtime_files(root: Path) -> list[Path]:
    """Every file of the runtime subset, relative to `root`."""
    out: list[Path] = []
    for d in RUNTIME_DIRS:
        base = root / d
        if not base.is_dir():
            continue
        for p in sorted(base.rglob("*")):
            if not p.is_file():
                continue
            rel = p.relative_to(root)
            if is_excluded(rel) or has_excluded_part(rel):
                continue
            out.append(rel)
    for f in RUNTIME_FILES:
        if (root / f).is_file():
            out.append(Path(f))
    for d in INCLUDED_TEST_DIRS:
        base = root / d
        if not base.is_dir():
            continue
        for p in sorted(base.rglob("*")):
            if not p.is_file():
                continue
            rel = p.relative_to(root)
            if is_excluded(rel) or has_excluded_part(rel):
                continue
            out.append(rel)
    for f in INCLUDED_TEST_FILES:
        if (root / f).is_file():
            out.append(Path(f))
    # Evidence: tracked files only.
    tracked = git_tracked(root, "tests/evidence")
    for rel in sorted(tracked):
        if (root / rel).is_file():
            out.append(rel)
    return sorted(set(out))


def find_run_artefacts(target: Path) -> list[Path]:
    """Top-level entries in the installed Skill that are run leftovers."""
    if not target.is_dir():
        return []
    hits: list[Path] = []
    for p in sorted(target.iterdir()):
        for g in RUN_ARTEFACT_GLOBS:
            if fnmatch.fnmatch(p.name, g):
                hits.append(p)
                break
    return hits


def compare(root: Path, target: Path) -> tuple[list[str], list[str], list[str]]:
    """Return (missing, differing, extra) relative paths."""
    src_files = runtime_files(root)
    missing: list[str] = []
    differing: list[str] = []
    for rel in src_files:
        src = root / rel
        dst = target / rel
        if not dst.is_file():
            missing.append(rel.as_posix())
        elif sha256(src) != sha256(dst):
            differing.append(rel.as_posix())

    wanted = {rel.as_posix() for rel in src_files}
    extra: list[str] = []
    for rel in runtime_files(target):
        r = rel.as_posix()
        if r not in wanted:
            extra.append(r)
    return missing, differing, extra


def do_sync(root: Path, target: Path, prune: bool = False) -> int:
    """Copy the runtime subset, and optionally remove what the subset does not
    cover (stale files from an older layout, whole directories that are not
    part of a Skill any more).

    The prune rule is deliberately conservative about WHAT it may delete:
    a file is only removed when it is reproducible from the source tree --
    either it exists in the source repository at the same relative path, or
    it matches a known run-artefact pattern. Anything else in the installed
    directory is left alone and reported, because it might be the host's own
    bookkeeping (e.g. _user_meta.json) and silently deleting it would break
    the host's view of the Skill.
    """
    wanted = runtime_files(root)
    copied = 0
    for rel in wanted:
        src = root / rel
        dst = target / rel
        dst.parent.mkdir(parents=True, exist_ok=True)
        shutil.copy2(src, dst)
        copied += 1
    print(f"synced {copied} file(s) -> {target}")

    if not prune:
        return 0

    wanted_set = {rel.as_posix() for rel in wanted}
    removed = 0
    kept: list[str] = []
    for p in sorted(target.rglob("*")):
        if not p.is_file():
            continue
        rel = p.relative_to(target)
        r = rel.as_posix()
        if r in wanted_set:
            continue
        if any(part in EXCLUDED_PARTS for part in rel.parts):
            p.unlink()
            removed += 1
            continue
        reproducible = (root / rel).is_file()
        is_artefact = any(fnmatch.fnmatch(p.name, g) for g in RUN_ARTEFACT_GLOBS)
        if reproducible or is_artefact:
            p.unlink()
            removed += 1
        else:
            kept.append(r)
    # Drop directories that the prune emptied.
    for d in sorted(target.rglob("*"), key=lambda x: len(x.parts), reverse=True):
        if d.is_dir() and not any(d.iterdir()):
            d.rmdir()
    if kept:
        print(f"kept {len(kept)} file(s) not reproducible from the source tree:")
        for r in kept[:10]:
            print(f"  {r}")
    if removed:
        print(f"pruned {removed} stale item(s)")
    return 0


def do_clean(target: Path) -> int:
    hits = find_run_artefacts(target)
    if not hits:
        print("no run artefacts in the installed Skill directory")
        return 0
    for p in hits:
        size = sum(f.stat().st_size for f in p.rglob("*") if f.is_file()) \
            if p.is_dir() else p.stat().st_size
        print(f"removing run artefact: {p.name} ({size / 1048576:.1f} MB)")
        if p.is_dir():
            shutil.rmtree(p)
        else:
            p.unlink()
    return len(hits)


def main() -> int:
    ap = argparse.ArgumentParser()
    ap.add_argument("--source", default=str(ROOT), help="repository root")
    ap.add_argument("--target", default=str(DEFAULT_TARGET),
                    help="installed Skill directory")
    ap.add_argument("--check", action="store_true",
                    help="report drift without changing anything")
    ap.add_argument("--sync", action="store_true", help="copy the runtime subset")
    ap.add_argument("--prune", action="store_true",
                    help="with --sync: remove files in the installed directory that "
                         "the runtime subset does not cover")
    ap.add_argument("--clean", action="store_true",
                    help="remove run artefacts from the installed Skill directory")
    ap.add_argument("--list", action="store_true",
                    help="list the runtime subset and exit")
    args = ap.parse_args()

    root = Path(args.source).resolve()
    target = Path(args.target).resolve()
    if not (root / "scripts" / "preflight.py").is_file():
        print(f"not a repository root: {root}", file=sys.stderr)
        return 2

    if args.list:
        for rel in runtime_files(root):
            print(rel.as_posix())
        return 0

    if args.clean:
        if not target.is_dir():
            print(f"installed Skill directory not found: {target}", file=sys.stderr)
            return 2
        do_clean(target)

    if args.sync:
        target.mkdir(parents=True, exist_ok=True)
        do_sync(root, target, prune=args.prune)

    if args.check or not (args.sync or args.clean):
        missing, differing, extra = compare(root, target)
        artefacts = find_run_artefacts(target)
        print(f"installed: {target}")
        print(f"  missing   {len(missing)}")
        print(f"  differing {len(differing)}")
        print(f"  extra     {len(extra)}")
        print(f"  run artefacts in the installed directory: {len(artefacts)}")
        for rel in missing[:20]:
            print(f"    [missing]   {rel}")
        for rel in differing[:20]:
            print(f"    [differing] {rel}")
        for rel in extra[:20]:
            print(f"    [extra]     {rel}")
        for p in artefacts[:20]:
            print(f"    [artefact]  {p.name}")
        if missing or differing:
            print("DRIFT: run  python scripts/sync_skill.py --sync --clean")
            return 1
        print("in sync")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
