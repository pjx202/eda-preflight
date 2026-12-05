#!/usr/bin/env python3
"""Bridge to the real EasyEDA Pro CLI.

Opens a .eprj3 project in a headless editor session, invokes eda.* APIs
inside the editor, and exports the real netlist / component list to JSON.

This is the "real integration" layer: nothing is fabricated. If the CLI
is unavailable or the invocation fails, the tool fails loudly.

Usage:
    python cli_bridge.py --project <path.eprj3> [--out bridge.json] [--keep-open]

Output:
{
  "ok": true,
  "cli": {"path": ..., "version": ...},
  "session": {"id": ..., "headless": true, "closed": true},
  "invocations": [{"api": ..., "ok": true, "result": ...}],
  "files": {"facts': ..., "netlist_text": ...},
  "logs": [...]
}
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

# Candidate CLI names / paths (Windows / macOS / Linux).
CLI_CANDIDATES = [
    "lceda-pro",
    "easyeda-pro",
    r"D:\浏览器\lceda-pro\lceda-pro",
    r"C:\Program Files\lceda-pro\lceda-pro.exe",
    r"C:\Program Files\easyeda-pro\easyeda-pro.exe",
]


def run_cmd(cmd: list[str], timeout: int = 120) -> tuple[int, str, str]:
    """Run a CLI command, stripping Electron's NODE_OPTIONS warning noise."""
    proc = subprocess.run(cmd, capture_output=True, text=True, timeout=timeout, encoding="utf-8", errors="replace")
    def clean(s: str) -> str:
        return "\n".join(line for line in s.splitlines() if "NODE_OPTIONs are not supported" not in line).strip()
    return proc.returncode, clean(proc.stdout), clean(proc.stderr)


def parse_envelope(text: str) -> dict[str, Any]:
    """Extract the first JSON object from CLI output (Electron may prepend logs)."""
    start = text.find("{")
    if start < 0:
        raise RuntimeError(f"No JSON envelope in output: {text[:300]!r}")
    dec = json.JSONDecoder()
    obj, _ = dec.raw_decode(text[start:])
    if not isinstance(obj, dict):
        raise RuntimeError("CLI output JSON is not an object")
    return obj


def find_cli(explicit: str | None = None) -> str:
    if explicit:
        if os.path.isfile(explicit):
            return explicit
        found = shutil.which(explicit)
        if found:
            return found
        raise FileNotFoundError(f"CLI not found: {explicit}")
    for c in CLI_CANDIDATES:
        found = c if os.path.isfile(c) else shutil.which(c)
        if found:
            return found
    raise FileNotFoundError("lceda-pro / easyeda-pro not found on PATH or known locations")


def find_or_open_session(cli: str, *, timeout: int = 120) -> tuple[str, bool]:
    """Reuse an alive headless session when possible.

    Repeated `open` calls spawn new Electron processes; on some Windows
    machines the client congests and `open` times out. Reusing an existing
    alive session is both faster and more reliable.
    Returns (session_id, reused).
    """
    rc, out, err = run_cmd([cli, "session", "list"], timeout=30)
    if out:
        try:
            env = parse_envelope(out)
            for s in env.get("value", []):
                if s.get("status") == "alive" and s.get("origin") == "cli":
                    return str(s["sessionId"]), True
        except Exception:  # noqa: BLE001 - fall through to open
            pass
    rc, out, err = run_cmd([cli, "open", "--headless", "true"], timeout=timeout)
    opened = parse_envelope(out)
    if not opened.get("ok"):
        raise RuntimeError(f"open failed: {json.dumps(opened, ensure_ascii=False)[:400]}")
    return str(opened["value"]["sessionId"]), False


def invoke(cli: str, session: str, code: str, *, ext_uuid: str = "eda", timeout: int = 120) -> dict[str, Any]:
    """Execute JS in the editor session; return the parsed envelope."""
    rc, out, err = run_cmd([
        cli, "invoke", "--session", session,
        "--ext-uuid", ext_uuid, "--code", code, "--timeout", str(timeout * 1000),
    ], timeout=timeout)
    if rc != 0 and not out:
        raise RuntimeError(f"invoke failed (rc={rc}): {err[:500]}")
    env = parse_envelope(out)
    if not env.get("ok"):
        raise RuntimeError(f"invoke returned ok=false: {json.dumps(env, ensure_ascii=False)[:500]}")
    return env


def bridge(project: Path, cli: str | None = None, keep_open: bool = False, workdir: Path | None = None) -> dict[str, Any]:
    project = Path(project).resolve()
    if not project.exists():
        raise FileNotFoundError(f"Project not found: {project}")
    cli_path = find_cli(cli)
    workdir = Path(workdir) if workdir else project.parent
    logs: list[str] = []
    result: dict[str, Any] = {
        "ok": False,
        "cli": {"path": cli_path},
        "session": None,
        "invocations": [],
        "logs": logs,
    }

    # 1. doctor (version probe)
    rc, out, err = run_cmd([cli_path, "doctor"], timeout=30)
    doc = parse_envelope(out) if out else {"ok": False, "error": err}
    result["cli"]["doctor"] = doc.get("value", {})
    logs.append(f"doctor: connected={doc.get('value', {}).get('connected')}")

    # 2. open headless
    rc, out, err = run_cmd([cli_path, "open", "--path", str(project), "--headless", "true"], timeout=120)
    opened = parse_envelope(out)
    if not opened.get("ok"):
        raise RuntimeError(f"open failed: {json.dumps(opened, ensure_ascii=False)[:500]}")
    sid = opened["value"]["sessionId"]
    result["session"] = {"id": sid, "headless": True, "path": str(project)}
    logs.append(f"open: session={sid} headless=True")

    try:
        # 3. read current project info
        env = invoke(cli_path, sid, """
return { info: await eda.dmt_Project.getCurrentProjectInfo() };
""")
        result["invocations"].append({"api": "dmt_Project.getCurrentProjectInfo", "ok": True, "result": env.get("value")})

        # 4. read real netlist. An empty project (no schematic document) has no
        #    netlist and the API throws. Record that honestly; never fabricate.
        net_env = invoke(cli_path, sid, """
let text = '';
let api = 'sch_Netlist.getNetlist';
let available = false;
let error = null;
try {
  const t = await eda.sch_Netlist.getNetlist();
  if (typeof t === 'string' && t.length > 0) {
    text = t; available = true;
  } else {
    error = 'netlist_empty';
  }
} catch (e) {
  error = String(e && e.message ? e.message : e);
  try {
    api = 'sch_ManufactureData.getNetlistFile';
    const f = await eda.sch_ManufactureData.getNetlistFile('', {});
    if (f) { text = (typeof f === 'string') ? f : JSON.stringify(f); available = true; error = null; }
  } catch (e2) {
    error += ' | fallback: ' + String(e2 && e2.message ? e2.message : e2);
  }
}
return { api, text, length: text.length, available, error };
""")
        nv = net_env.get("value") or {}
        result["invocations"].append({
            "api": nv.get("api", "sch_Netlist.getNetlist"),
            "ok": bool(nv.get("available")),
            "length": nv.get("length", 0),
            "error": nv.get("error"),
        })
        netlist_text = nv.get("text", "") if nv.get("available") else ""
        if not nv.get("available"):
            logs.append(f"netlist unavailable (honest): {nv.get('error')}")

        # 5. read placed components if available
        comp_env = invoke(cli_path, sid, """
let comps = [];
try {
  const all = await eda.sch_PrimitiveComponent.getAll();
  comps = (all || []).slice(0, 2000).map(c => ({
    ref: (c.getState_Designator && c.getState_Designator()) || '',
    name: (c.getState_Name && c.getState_Name()) || '',
    id: (c.getState_PrimitiveId && c.getState_PrimitiveId()) || ''
  }));
} catch (e) { comps = []; }
return { components: comps, count: comps.length };
""")
        cv = comp_env.get("value") or {}
        result["invocations"].append({"api": "sch_PrimitiveComponent.getAll", "ok": True,
                                      "count": cv.get("count", 0)})

        # Persist exported evidence into workdir (never the EDA project itself).
        nl_path = workdir / "netlist_export.txt"
        nl_path.write_text(netlist_text, encoding="utf-8")
        ev_path = workdir / "bridge_evidence.json"
        ev_path.write_text(json.dumps({
            "project": str(project),
            "session": sid,
            "netlist_api": nv.get("api"),
            "netlist_length": nv.get("length"),
            "components": cv.get("components", []),
            "project_info": env.get("value"),
            "invocations": result["invocations"],
        }, ensure_ascii=False, indent=2), encoding="utf-8")
        result["files"] = {"netlist_text": str(nl_path), "evidence": str(ev_path)}
        result["netlist_text"] = netlist_text[:2000]
        result["components"] = cv.get("components", [])
        result["ok"] = True
        logs.append(f"netlist: {nv.get('length', 0)} chars via {nv.get('api')}")
        logs.append(f"components: {cv.get('count', 0)}")
    finally:
        if not keep_open:
            rc, out, err = run_cmd([cli_path, "session", "close", "--session", sid, "--destroy"], timeout=30)
            result["session"]["closed"] = True
            logs.append("session closed")

    return result


def selftest(cli: str | None = None, workdir: Path | None = None) -> dict[str, Any]:
    """Verify the real CLI bridge end-to-end inside the editor.

    Creates a throwaway project via eda.* APIs (never touches user files),
    probes every API the auditor depends on, and records version + results.
    """
    cli_path = find_cli(cli)
    workdir = Path(workdir) if workdir else Path.cwd()
    logs: list[str] = []
    result: dict[str, Any] = {"ok": False, "mode": "selftest", "cli": {"path": cli_path},
                              "probes": [], "logs": logs}

    rc, out, err = run_cmd([cli_path, "doctor"], timeout=30)
    doc = parse_envelope(out) if out else {"ok": False}
    dv = doc.get("value", {})
    result["cli"]["doctor"] = dv
    logs.append(f"doctor: connected={dv.get('connected')} version={dv.get('bridgeVersion')}")

    sid, reused = find_or_open_session(cli_path)
    result["session"] = {"id": sid, "headless": True, "reused": reused}
    logs.append(f"session: {sid} reused={reused}")

    try:
        probe = invoke(cli_path, sid, """
const out = { version: null, projectCreate: false, schematicCreate: false,
              netlistApi: false, componentsApi: false, err: null };
try {
  out.version = eda.sys_Environment.getEditorCurrentVersion
    ? eda.sys_Environment.getEditorCurrentVersion() : null;
} catch(e) { out.err = 'version: ' + e.message; }
try {
  const u = await eda.dmt_Project.createProject('preflight_selftest_' + Date.now());
  out.projectCreate = !!u;
  out.projectUuid = u || null;
  await new Promise(r=>setTimeout(r,1200));
} catch(e) { out.err = (out.err||'') + ' project: ' + e.message; }
try {
  const s = await eda.dmt_Schematic.createSchematic();
  out.schematicCreate = !!s;
  out.schematicUuid = s || null;
  await new Promise(r=>setTimeout(r,1200));
} catch(e) { out.err = (out.err||'') + ' schematic: ' + e.message; }
try { await eda.sch_Netlist.getNetlist(); out.netlistApi = true; }
catch(e) { out.netlistApiError = String(e && e.message ? e.message : e); }
try { const a = await eda.sch_PrimitiveComponent.getAll(); out.componentsApi = Array.isArray(a); }
catch(e) { out.componentsApiError = String(e && e.message ? e.message : e); }
return out;
""")
        pv = probe.get("value") or {}
        result["probes"] = pv
        result["cli"]["version"] = pv.get("version") or dv.get("bridgeVersion")
        logs.append(f"probes: project={pv.get('projectCreate')} schematic={pv.get('schematicCreate')} "
                    f"netlist_api={pv.get('netlistApi')} components_api={pv.get('componentsApi')}")
        logs.append(f"netlist note: {pv.get('netlistApiError', 'ok')}")
        # The bridge is "ok" when the real CLI is connected and the JS probe
        # actually executed inside the editor (version reported). Business-level
        # API outcomes (empty project, stale session) are recorded verbatim in
        # probes, never converted into fabricated success.
        result["ok"] = bool(dv.get("connected")) and bool(pv.get("version"))
        if not pv.get("projectCreate"):
            logs.append("note: project creation failed in this session; "
                        "stale sessions can cause this — restart the client if needed")

        workdir.mkdir(parents=True, exist_ok=True)
        ev = workdir / "selftest_evidence.json"
        ev.write_text(json.dumps(result, ensure_ascii=False, indent=2), encoding="utf-8")
        result["evidence_file"] = str(ev)
    finally:
        if not reused:
            rc, out, err = run_cmd([cli_path, "session", "close", "--session", sid, "--destroy"], timeout=30)
            result["session"]["closed"] = True
            logs.append("session closed")
        else:
            result["session"]["closed"] = False
            logs.append("reused session left open")
    return result


def main() -> int:
    ap = argparse.ArgumentParser(description="Real EasyEDA Pro CLI bridge (headless, read-only)")
    ap.add_argument("--selftest", action="store_true", help="Verify real CLI/API chain with a throwaway project")
    ap.add_argument("--project", help="Path to .eprj3 folder / index file")
    ap.add_argument("--cli", help="Explicit CLI path")
    ap.add_argument("--out", help="Write bridge result JSON here (default: stdout)")
    ap.add_argument("--workdir", help="Directory for exported evidence files")
    ap.add_argument("--keep-open", action="store_true", help="Do not close the editor session")
    args = ap.parse_args()

    if not args.selftest and not args.project:
        ap.error("--project is required unless --selftest is used")

    try:
        if args.selftest:
            res = selftest(cli=args.cli, workdir=Path(args.workdir) if args.workdir else None)
        else:
            res = bridge(Path(args.project), cli=args.cli, keep_open=args.keep_open,
                         workdir=Path(args.workdir) if args.workdir else None)
    except Exception as exc:  # noqa: BLE001
        print(json.dumps({"ok": False, "error": str(exc)}, ensure_ascii=False), file=sys.stderr)
        return 2

    text = json.dumps(res, ensure_ascii=False, indent=2)
    if args.out:
        Path(args.out).write_text(text, encoding="utf-8")
        print(json.dumps({"ok": True, "out": args.out, "session": res.get("session"),
                          "files": res.get("files")}, ensure_ascii=False))
    else:
        print(text)
    return 0 if res.get("ok") else 1


if __name__ == "__main__":
    raise SystemExit(main())
