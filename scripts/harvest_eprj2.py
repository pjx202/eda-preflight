#!/usr/bin/env python3
"""Harvest a legacy .eprj2/.eprj project into a reviewable folder, via LCEDA CLI.

Old single-file projects cannot be parsed offline (their document payload is
stored in a private encrypted SQLite blob). But the OFFICIAL EasyEDA Pro CLI
opens them and exposes the editor's own document source. This script drives
that supported API, writes the resulting .esch2/.epcb2 files into an OUTPUT
folder (never into the user's project), and hands them to preflight.py.

Usage:
    python harvest_eprj2.py <project.eprj2> [--out <folder>] [--report]

Requirements:
    lceda-pro on PATH (EasyEDA Pro 4.1.79+, CLI with `invoke`).
"""
from __future__ import annotations

import argparse
import json
import os
import shutil
import subprocess
import sys
import tempfile
from pathlib import Path
from typing import Any

CLI = shutil.which("lceda-pro") or r"D:\浏览器\lceda-pro\lceda-pro.EXE"
ROOT = Path(__file__).resolve().parent.parent
SCRIPTS = ROOT / "scripts"
PROBE = """const info = await eda.dmt_Project.getCurrentProjectInfo();
const pages = [], pcbs = [];
for (const b of (info.data || [])) {
  for (const p of (((b.schematic || {}).page) || [])) pages.push({kind:'sch',board:b.name,name:p.name,uuid:p.uuid});
  if (b.pcb && b.pcb.uuid) pcbs.push({kind:'pcb',board:b.name,name:b.name,uuid:b.pcb.uuid});
}
const all=[...pages,...pcbs], d=all[__CLI__.args.index];
await eda.dmt_EditorControl.openDocument(d.uuid);
const s=await eda.sys_FileManager.getDocumentSource();
return {kind:d.kind,board:d.board,name:d.name,total:all.length,len:s?s.length:0,source:s||''};
"""


def call(cli: str, args: list[str], timeout: int = 180000) -> dict[str, Any]:
    p = subprocess.run([cli, *args], capture_output=True, text=True,
                       encoding="utf-8", errors="replace", timeout=timeout // 1000 + 30)
    for line in reversed(p.stdout.splitlines()):
        if line.startswith('{"ok"'):
            try:
                return json.loads(line)
            except ValueError:
                pass
    raise RuntimeError(f"lceda-pro returned no JSON: {p.stdout[-400:]} {p.stderr[-300:]}")


def harvest(project: Path, out: Path) -> dict[str, Any]:
    project = Path(project).resolve()
    out = Path(out).resolve()
    out.mkdir(parents=True, exist_ok=True)
    code = Path(tempfile.mkstemp(suffix=".js")[1])
    code.write_text(PROBE, encoding="utf-8")
    session = None
    try:
        opened = call(CLI, ["open", "--path", str(project), "--headless", "true"])
        session = opened.get("value", {}).get("sessionId")
        if not session:
            raise RuntimeError(f"failed to open project: {opened}")
        # wait for the document tree to be fully loaded
        call(CLI, ["invoke", "--session", session, "--timeout", "180000",
                   "--code", "await eda.dmt_Project.waitForReady({timeoutMs:90000}); return true;"])
        docs = []
        idx = 0
        while True:
            res = call(CLI, ["invoke", "--session", session, "--code-file", str(code),
                             "--args", json.dumps({"index": idx}), "--timeout", "180000"])
            if not res.get("ok"):
                raise RuntimeError(f"harvest {idx}: {res.get('error')}")
            v = res["value"]
            docs.append({"kind": v["kind"], "board": v["board"], "name": v["name"],
                         "len": v["len"]})
            safe = v["name"].replace("/", "_").replace("\\", "_")
            if v["kind"] == "sch":
                folder = out / "sch" / v["board"]
                name = safe + ".esch2"
            else:
                folder = out / "pcb"
                name = safe + ".epcb2"
            folder.mkdir(parents=True, exist_ok=True)
            (folder / name).write_text(v["source"], encoding="utf-8")
            idx += 1
            if idx >= v["total"]:
                break
        return {"ok": True, "project": str(project), "out": str(out), "documents": docs}
    finally:
        if session:
            try:
                call(CLI, ["session", "close", session])
            except Exception:
                pass
        # On Windows the CLI may still hold the temp .js open for a moment.
        # A failed cleanup must never turn a successful harvest into an error.
        try:
            code.unlink(missing_ok=True)
        except OSError:
            pass


def main() -> int:
    ap = argparse.ArgumentParser(description="Harvest legacy .eprj2 via EasyEDA Pro CLI")
    ap.add_argument("project", help="Path to a .eprj2 / .eprj project")
    ap.add_argument("--out", help="Output folder (default: <project>_review)")
    ap.add_argument("--report", action="store_true", help="Run preflight.py afterwards")
    args = ap.parse_args()
    project = Path(args.project).resolve()
    if not project.exists():
        print(json.dumps({"ok": False, "error": f"not found: {project}"}, ensure_ascii=False))
        return 2
    if not Path(CLI).exists():
        print(json.dumps({"ok": False, "error": f"lceda-pro not found: {CLI}"}, ensure_ascii=False))
        return 2
    out = Path(args.out).resolve() if args.out else project.parent / f"{project.stem}_review"
    try:
        result = harvest(project, out)
        if args.report:
            p = subprocess.run([sys.executable, str(SCRIPTS / "preflight.py"), str(out),
                                "--out", str(out / "_preflight"), "--html"],
                               capture_output=True, text=True, encoding="utf-8",
                               errors="replace", cwd=str(ROOT))
            try:
                result["preflight"] = json.loads(p.stdout)
            except ValueError:
                result["preflight"] = {"stdout": p.stdout[-500:], "stderr": p.stderr[-500:]}
        print(json.dumps(result, ensure_ascii=False, indent=2))
        return 0
    except Exception as exc:
        print(json.dumps({"ok": False, "error": str(exc)}, ensure_ascii=False), file=sys.stderr)
        return 2


if __name__ == "__main__":
    raise SystemExit(main())
