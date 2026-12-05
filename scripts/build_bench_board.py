#!/usr/bin/env python3
"""Build a KNOWN-GOOD bench board in the real EasyEDA Pro editor.

The board is described by a spec file in `bench/specs/<slug>.json`. This
script renders the spec into `scripts/bench_board.js`, runs it inside a real
headless editor session, and copies the resulting project into
`bench/cases/<slug>/`.

The build is SELF-VERIFYING: the editor computes the real netlist, and the
builder compares it pin-by-pin against the spec. A board whose connectivity
does not match the spec is rejected — a fixture that does not really wire the
way it claims is worse than no fixture at all, because it turns the bench
into a machine for manufacturing false positives.

Usage:
    python build_bench_board.py --spec bench/specs/known_good_stm32.json
    python build_bench_board.py --all
"""
from __future__ import annotations

import argparse
import json
import os
import shutil
import subprocess
import sys
import time
from pathlib import Path
from typing import Any

sys.path.insert(0, str(Path(__file__).resolve().parent))
from cli_bridge import find_cli, parse_envelope, run_cmd  # noqa: E402

ROOT = Path(__file__).resolve().parent.parent
TEMPLATE = ROOT / "scripts" / "bench_board.js"
SPECS = ROOT / "bench" / "specs"
CASES = ROOT / "bench" / "cases"
DEFAULT_PROJECTS = Path.home() / "Documents" / "LCEDA-Pro" / "projects"


# --------------------------------------------------------------------------
# session handling
# --------------------------------------------------------------------------
def list_sessions(cli: str) -> list[dict[str, Any]]:
    rc, out, err = run_cmd([cli, "session", "list"], timeout=30)
    if not out:
        return []
    try:
        env = parse_envelope(out)
        return env.get("value") or []
    except Exception:  # noqa: BLE001
        return []


def kill_editor() -> None:
    """The client congests after a while; a stale process poisons the library
    API with a confusing `reading 'lists'` error. Killing it is the fix."""
    for name in ("lceda-pro.exe", "easyeda-pro.exe"):
        subprocess.run(["taskkill", "/F", "/IM", name], capture_output=True, text=True,
                       encoding="utf-8", errors="replace")
    time.sleep(1.5)


def fresh_session(cli: str) -> str:
    """Always start from a clean editor process."""
    for s in list_sessions(cli):
        sid = s.get("sessionId")
        if sid:
            run_cmd([cli, "session", "close", "--session", str(sid), "--destroy"], timeout=30)
    kill_editor()
    rc, out, err = run_cmd([cli, "open", "--headless", "true"], timeout=180)
    if not out:
        raise RuntimeError(f"open failed (rc={rc}): {err[:300]}")
    env = parse_envelope(out)
    if not env.get("ok"):
        raise RuntimeError(f"open failed: {json.dumps(env, ensure_ascii=False)[:300]}")
    return str(env["value"]["sessionId"])


def invoke_file(cli: str, session: str, js_path: Path, timeout: int = 240) -> dict[str, Any]:
    rc, out, err = run_cmd([
        cli, "invoke", "--session", session, "--ext-uuid", "eda",
        "--code-file", str(js_path), "--timeout", str(timeout * 1000),
    ], timeout=timeout)
    if not out:
        raise RuntimeError(f"invoke produced no output (rc={rc}): {err[:400]}")
    env = parse_envelope(out)
    if not env.get("ok"):
        raise RuntimeError(f"invoke ok=false: {json.dumps(env, ensure_ascii=False)[:600]}")
    return env.get("value") or {}


# --------------------------------------------------------------------------
# build
# --------------------------------------------------------------------------
def render_js(spec: dict[str, Any]) -> str:
    tmpl = TEMPLATE.read_text(encoding="utf-8")
    if "__SPEC__" not in tmpl:
        raise RuntimeError("template has no __SPEC__ placeholder")
    return tmpl.replace("__SPEC__", json.dumps(spec, ensure_ascii=False))


def find_project_dir(projects_dir: Path, project_name: str) -> Path:
    cand = projects_dir / project_name
    if cand.exists():
        return cand
    hits = sorted(projects_dir.glob(project_name + "*"))
    if hits:
        return hits[-1]
    raise FileNotFoundError(f"project folder not found: {project_name}")


def copy_case(src_project: Path, dst: Path) -> list[str]:
    """Copy the real schematic + netlist into the bench case folder."""
    if dst.exists():
        shutil.rmtree(dst)
    dst.mkdir(parents=True)
    copied: list[str] = []
    sch_dir = src_project / "sch"
    if sch_dir.exists():
        for sheet in sorted(sch_dir.iterdir()):
            if not sheet.is_dir():
                continue
            for f in sorted(sheet.glob("*.esch2")):
                target = dst / "sch" / sheet.name / f.name
                target.parent.mkdir(parents=True, exist_ok=True)
                shutil.copy2(f, target)
                copied.append(str(target.relative_to(dst)))
    pcb = src_project / "pcb"
    if pcb.exists():
        for f in sorted(pcb.glob("*.epcb2")):
            target = dst / "pcb" / f.name
            target.parent.mkdir(parents=True, exist_ok=True)
            shutil.copy2(f, target)
            copied.append(str(target.relative_to(dst)))
    return copied


def build(spec_path: Path, *, cli: str | None = None, projects_dir: Path | None = None,
          keep_session: bool = False) -> dict[str, Any]:
    spec = json.loads(spec_path.read_text(encoding="utf-8"))
    slug = spec.get("slug") or spec_path.stem
    spec["slug"] = slug
    cli_path = find_cli(cli)
    projects = projects_dir or DEFAULT_PROJECTS

    js = render_js(spec)
    js_path = ROOT / "scripts" / ".bench_build.js"
    js_path.write_text(js, encoding="utf-8")

    session = fresh_session(cli_path)
    try:
        value = invoke_file(cli_path, session, js_path)
    finally:
        if not keep_session:
            run_cmd([cli_path, "session", "close", "--session", session, "--destroy"], timeout=30)
            kill_editor()

    if not value.get("ok"):
        dbg = ROOT / "scripts" / ".bench_netlist_debug.json"
        if value.get("netlistText"):
            dbg.write_text(value["netlistText"], encoding="utf-8")
        return {"ok": False, "slug": slug, "stage": "self-check",
                "mismatches": value.get("mismatches"),
                "netlist_shape": value.get("netlistShape"),
                "debug_netlist": str(dbg) if value.get("netlistText") else None,
                "log": value.get("log")}

    # the editor writes the project asynchronously; give it a moment
    time.sleep(2.0)
    src_project = find_project_dir(projects, str(value["projectName"]))

    dst = CASES / slug
    copied = copy_case(src_project, dst)

    nl_text = value.get("netlistText")
    if nl_text:
        (dst / "editor_netlist.json").write_text(nl_text, encoding="utf-8")
        copied.append("editor_netlist.json")

    meta = {
        "slug": slug,
        "title": spec.get("title", slug),
        "proves": spec.get("proves", ""),
        "why_silent": spec.get("why_silent", ""),
        "built_in": "EasyEDA Pro 4.1.93 (real editor, real library parts)",
        "project_name": value.get("projectName"),
        "parts": [{"ref": p.get("ref"), "device": p.get("device"), "supplier": p.get("supplierId"),
                   "description": p.get("desc"), "footprint": p.get("fp")}
                  for p in value.get("placed", [])],
        "nets": [{"net": r["net"], "pins": [f"{r['ref']}.{r['name'] or r['pin']}"]}
                 for r in value.get("routed", [])],
        "self_check": "editor netlist matched the spec pin-by-pin",
        "source_project": str(src_project),
    }
    (dst / "bench.json").write_text(json.dumps(meta, ensure_ascii=False, indent=2), encoding="utf-8")
    (ROOT / "scripts" / ".bench_build.js").unlink(missing_ok=True)

    return {"ok": True, "slug": slug, "case": str(dst), "files": copied,
            "parts": meta["parts"], "nets": meta["nets"]}


def main() -> int:
    ap = argparse.ArgumentParser(description="Build a known-good bench board in the real editor")
    ap.add_argument("--spec", help="path to a board spec JSON")
    ap.add_argument("--all", action="store_true", help="build every spec")
    ap.add_argument("--cli", help="path to the lceda-pro CLI")
    ap.add_argument("--projects-dir", help="where the editor stores projects")
    args = ap.parse_args()

    specs: list[Path] = []
    if args.spec:
        specs = [Path(args.spec)]
    elif args.all:
        specs = sorted(SPECS.glob("*.json"))
    else:
        print("need --spec or --all", file=sys.stderr)
        return 2

    projects_dir = Path(args.projects_dir) if args.projects_dir else None
    results = []
    for s in specs:
        try:
            r = build(s, cli=args.cli, projects_dir=projects_dir)
        except Exception as exc:  # noqa: BLE001
            r = {"ok": False, "slug": s.stem, "error": str(exc)}
        results.append(r)
        mark = "OK " if r.get("ok") else "FAIL"
        print(f"[{mark}] {r.get('slug')}")
        if not r.get("ok"):
            print("     " + json.dumps(r, ensure_ascii=False)[:900])
    return 0 if all(r.get("ok") for r in results) else 1


if __name__ == "__main__":
    raise SystemExit(main())
