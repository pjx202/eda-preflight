#!/usr/bin/env python3
"""Fetch real manufacturer parameters from the EasyEDA Pro device library.

READ-ONLY with respect to the project; the only thing written is the output
JSON file.

WHY
---
A safety rule needs datasheet-grade numbers (dielectric, rated voltage,
resistance). Those numbers are NOT in the schematic. They are, however,
published by the vendor and mirrored by the library that the editor itself
uses. Querying that library turns a "please fill in the declaration" step
into an automatic one — which is what makes the tool usable on a board it
has never seen.

The library is queried THROUGH the real editor (`eda.lib_Device.*`), so the
answer comes from the same source the designer picked the part from.

Two lookup paths, both real:
  * `getByLcscIds(lcscId)` — exact lookup by the LCSC code already present
    in the netlist (`Supplier Part`).
  * `search(key)` — keyword lookup when the netlist carries a manufacturer
    part number instead.

The library's `description` field is a structured, machine-written string,
e.g. `容值:100nF;精度:±10%;额定电压:50V;温度系数:X7R;`. It is parsed, not
pattern-matched against prose.

WHEN IT DOES NOT WORK
---------------------
The library is a CLOUD service. When the client is offline, not signed in,
or the headless session is stale, the call fails. This script then reports
`ok:false` with the real error — it never fabricates a value and never
falls back to a guess. The caller (infer.py) treats a failed lookup as
"this parameter is still unknown" and asks the user for it.

Usage:
    python library_lookup.py --project <eprj3 folder> --out library.json
    python library_lookup.py --lcsc C1591,C26413 --out library.json
"""
from __future__ import annotations

import argparse
import json
import re
import subprocess
import sys
from pathlib import Path
from typing import Any

CLI_CANDIDATES = [
    "lceda-pro",
    "easyeda-pro",
    r"D:\浏览器\lceda-pro\lceda-pro",
    r"C:\Program Files\lceda-pro\lceda-pro.exe",
]

# The description format written by the library, e.g.
#   "容值:100nF;精度:±10%;额定电压:50V;温度系数:X7R;"
#   "阻值:10kΩ;精度:±1%;额定功率:0.1W;"
FIELD_PATTERNS: list[tuple[str, str]] = [
    ("value", r"容值[:：]\s*([0-9.]+)\s*(pF|nF|uF|µF|mF|F|p|n|u|m)"),
    ("vrated", r"额定电压[:：]\s*([0-9.]+)\s*V"),
    ("dielectric", r"温度系数[:：]\s*([A-Za-z0-9]+)"),
    ("tolerance", r"精度[:：]\s*([±\+\-0-9.]+%?)"),
    ("resistance", r"阻值[:：]\s*([0-9.]+)\s*(kΩ|KΩ|mΩ|MΩ|Ω|R)"),
    ("power_rating", r"额定功率[:：]\s*([0-9.]+)\s*W"),
    ("vds_rated", r"(?:漏源电压|VDSS|VDS)[^:：]{0,20}[:：]\s*([0-9.]+)\s*V"),
    ("rds_on", r"导通电阻[^:：]{0,20}[:：]\s*([0-9.]+)\s*(mΩ|Ω)"),
    ("i_rms", r"(?:连续漏极电流|漏极电流)[^:：]{0,20}[:：]\s*([0-9.]+)\s*A"),
]

# Unit tables are keyed by the WHOLE unit token as it appears in the
# description ("nF", "kΩ"), not by its first letter. Keying by one letter
# silently turned 100nF into 100 F -- the kind of error that survives a
# hundred runs because every assertion downstream is also written in Farads.
CAP_MULT = {"pf": 1e-12, "nf": 1e-9, "uf": 1e-6, "µf": 1e-6, "mf": 1e-3, "f": 1.0,
            "p": 1e-12, "n": 1e-9, "u": 1e-6, "µ": 1e-6, "m": 1e-3}
RES_MULT = {"kω": 1e3, "mω": 1e6, "ω": 1.0, "r": 1.0, "Ω": 1.0, "k": 1e3, "m": 1e6}


def parse_description(desc: str) -> dict[str, Any]:
    """Parse the library's structured description into typed parameters."""
    out: dict[str, Any] = {}
    if not desc:
        return out
    for key, pat in FIELD_PATTERNS:
        m = re.search(pat, desc, re.I)
        if not m:
            continue
        raw = m.group(1)
        try:
            if key == "value":
                num, unit = float(m.group(1)), m.group(2).lower()
                mult = CAP_MULT.get(unit)
                if mult is None:
                    continue
                out[key] = num * mult
                out["value_text"] = f"{m.group(1)}{m.group(2)}"
            elif key == "resistance":
                num = float(m.group(1))
                unit = m.group(2).lower()
                mult = RES_MULT.get(unit)
                if mult is None:
                    continue
                out[key] = num * mult
                out["resistance_text"] = f"{m.group(1)}{m.group(2)}"
            elif key in ("vrated", "vds_rated"):
                out[key] = float(raw)
            elif key == "rds_on":
                num, unit = float(m.group(1)), m.group(2).lower()
                out[key] = num * (1e-3 if unit in ("mω", "mΩ") else 1.0)
            elif key in ("power_rating", "i_rms"):
                out[key] = float(raw)
            else:
                out[key] = raw
        except ValueError:
            continue
    return out


def run_cli(cmd: list[str], timeout: int = 120) -> tuple[int, str, str]:
    p = subprocess.run(cmd, capture_output=True, text=True, timeout=timeout,
                       encoding="utf-8", errors="replace")
    clean = lambda s: "\n".join(l for l in s.splitlines()
                                if "NODE_OPTIONs are not supported" not in l).strip()
    return p.returncode, clean(p.stdout), clean(p.stderr)


def parse_envelope(text: str) -> dict[str, Any]:
    start = text.find("{")
    if start < 0:
        raise RuntimeError(f"no JSON envelope: {text[:200]!r}")
    obj, _ = json.JSONDecoder().raw_decode(text[start:])
    return obj if isinstance(obj, dict) else {}


def find_cli(explicit: str | None = None) -> str:
    import os
    import shutil
    if explicit:
        if os.path.isfile(explicit):
            return explicit
        found = shutil.which(explicit)
        if found:
            return found
        raise FileNotFoundError(f"CLI not found: {explicit}")
    for c in CLI_CANDIDATES:
        if os.path.isfile(c):
            return c
        found = shutil.which(c)
        if found:
            return found
    raise FileNotFoundError("lceda-pro / easyeda-pro not found on PATH")


def _ensure_session(cli: str) -> tuple[str, bool]:
    """Reuse an alive CLI session, or open a fresh headless one."""
    rc, out, _ = run_cli([cli, "session", "list"], timeout=30)
    if out:
        try:
            env = parse_envelope(out)
            for s in env.get("value", []):
                if s.get("status") == "alive" and s.get("origin") == "cli":
                    return str(s["sessionId"]), True
        except Exception:  # noqa: BLE001
            pass
    rc, out, _ = run_cli([cli, "open", "--headless", "true"], timeout=120)
    env = parse_envelope(out)
    if not env.get("ok"):
        raise RuntimeError(f"open failed: {json.dumps(env, ensure_ascii=False)[:300]}")
    return str(env["value"]["sessionId"]), False


def _invoke(cli: str, session: str, code: str, timeout: int = 150) -> dict[str, Any]:
    rc, out, err = run_cli([
        cli, "invoke", "--session", session, "--ext-uuid", "eda",
        "--code", code, "--timeout", str(timeout * 1000),
    ], timeout=timeout)
    env = parse_envelope(out)
    if not env.get("ok"):
        raise RuntimeError(f"invoke failed: {json.dumps(env, ensure_ascii=False)[:300]}")
    return env.get("value") or {}


def lookup(lcsc_ids: list[str], part_names: list[str] | None = None,
           cli: str | None = None) -> dict[str, Any]:
    """Query the real device library. Returns per-part results plus errors."""
    cli_path = find_cli(cli)
    session, reused = _ensure_session(cli_path)
    result: dict[str, Any] = {
        "ok": False, "cli": cli_path, "session": session, "reused_session": reused,
        "parts": {}, "errors": [],
    }
    try:
        ids_json = json.dumps(lcsc_ids)
        names_json = json.dumps(part_names or [])
        code = f"""
const ids = {ids_json};
const names = {names_json};
const out = {{ byLcsc: {{}}, byName: {{}}, errors: [] }};
for (const id of ids) {{
  try {{
    const d = await eda.lib_Device.getByLcscIds(id);
    if (!d) {{ out.errors.push({{ id: id, error: 'not found in library' }}); continue; }}
    out.byLcsc[id] = {{
      name: d.name, manufacturer: d.manufacturer || '', supplierId: d.supplierId || '',
      description: d.description || '', footprintName: d.footprintName || '',
      otherProperty: d.otherProperty || []
    }};
  }} catch (e) {{
    out.errors.push({{ id: id, error: String(e && e.message ? e.message : e) }});
  }}
}}
for (const nm of names) {{
  try {{
    const r = await eda.lib_Device.search(nm, undefined, undefined, undefined, 8, 1);
    const arr = Array.isArray(r) ? r : [];
    out.byName[nm] = arr.map(x => ({{
      name: x.name, manufacturer: x.manufacturer || '', supplierId: x.supplierId || '',
      description: x.description || '', footprintName: x.footprintName || ''
    }}));
    if (!arr.length) out.errors.push({{ name: nm, error: 'no library match' }});
  }} catch (e) {{
    out.errors.push({{ name: nm, error: String(e && e.message ? e.message : e) }});
  }}
}}
return out;
"""
        value = _invoke(cli_path, session, code)
        by_lcsc = value.get("byLcsc") or {}
        by_name = value.get("byName") or {}
        for lid, rec in by_lcsc.items():
            params = parse_description(rec.get("description") or "")
            result["parts"][lid] = {
                "matched_by": "lcsc_id", "name": rec.get("name"),
                "manufacturer": rec.get("manufacturer"),
                "supplier_id": rec.get("supplierId"),
                "footprint": rec.get("footprintName"),
                "library_description": rec.get("description"),
                "parameters": params,
                "source": "<easyeda-device-library>",
            }
        for nm, arr in by_name.items():
            best = None
            for rec in arr:
                if rec.get("description"):
                    best = rec
                    break
            if not best and arr:
                best = arr[0]
            if not best:
                continue
            params = parse_description(best.get("description") or "")
            result["parts"][nm] = {
                "matched_by": "part_name", "name": best.get("name"),
                "manufacturer": best.get("manufacturer"),
                "supplier_id": best.get("supplierId"),
                "footprint": best.get("footprintName"),
                "library_description": best.get("description"),
                "parameters": params,
                "source": "<easyeda-device-library>",
            }
        result["errors"] = value.get("errors") or []
        result["ok"] = bool(result["parts"]) or not (lcsc_ids or part_names)
    except Exception as exc:  # noqa: BLE001
        result["errors"].append({"scope": "session", "error": str(exc)})
    finally:
        if not reused:
            run_cli([cli_path, "session", "close", "--session", session, "--destroy"], timeout=30)
    return result


def collect_targets(project: Path) -> tuple[list[str], list[str]]:
    """Collect LCSC codes and manufacturer part names from a real project."""
    lcsc: list[str] = []
    names: list[str] = []
    for nl in [project / "editor_netlist.json", *project.glob("**/editor_netlist.json")]:
        if not nl.exists():
            continue
        try:
            obj = json.loads(nl.read_text(encoding="utf-8"))
        except (OSError, json.JSONDecodeError):
            continue
        for _cid, c in (obj.get("components") or {}).items():
            props = c.get("props") or {}
            sp = str(props.get("Supplier Part") or "")
            if re.match(r"^C\d+", sp):
                lcsc.append(sp)
            mp = str(props.get("Manufacturer Part") or "")
            if mp and not re.match(r"^C\d+", mp):
                names.append(mp)
        break
    return sorted(set(lcsc)), sorted(set(names))


def main() -> int:
    ap = argparse.ArgumentParser(description="Query the real EasyEDA Pro device library")
    ap.add_argument("--project", help="Path to .eprj3 folder project")
    ap.add_argument("--lcsc", help="Comma-separated LCSC codes")
    ap.add_argument("--part-name", help="Comma-separated manufacturer part numbers")
    ap.add_argument("--cli")
    ap.add_argument("--out")
    args = ap.parse_args()

    lcsc_ids: list[str] = []
    names: list[str] = []
    if args.lcsc:
        lcsc_ids = [s.strip() for s in args.lcsc.split(",") if s.strip()]
    if args.part_name:
        names = [s.strip() for s in args.part_name.split(",") if s.strip()]
    if args.project:
        pl, pn = collect_targets(Path(args.project))
        lcsc_ids = sorted(set(lcsc_ids) | set(pl))
        names = sorted(set(names) | set(pn))
    if not lcsc_ids and not names:
        print(json.dumps({"ok": False, "error": "nothing to look up; use --project or --lcsc"},
                         ensure_ascii=False), file=sys.stderr)
        return 2

    try:
        res = lookup(lcsc_ids, names, cli=args.cli)
    except Exception as exc:  # noqa: BLE001
        print(json.dumps({"ok": False, "error": str(exc)}, ensure_ascii=False), file=sys.stderr)
        return 2

    text = json.dumps(res, ensure_ascii=False, indent=2)
    if args.out:
        Path(args.out).write_text(text, encoding="utf-8")
        print(json.dumps({"ok": res.get("ok"), "out": args.out,
                          "parts": len(res.get("parts") or {}),
                          "errors": res.get("errors")}, ensure_ascii=False))
    else:
        print(text)
    return 0 if res.get("ok") else 1


if __name__ == "__main__":
    raise SystemExit(main())
