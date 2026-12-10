#!/usr/bin/env python3
"""Optional cross-board design profile -- declare a fact once, reuse it.

WHAT THIS IS
------------
A *profile* is a small JSON file of facts that are genuinely true across
boards:

  * a part number's dielectric / rated voltage / Vdss / Rds(on) -- physical
    properties of the component, identical on every board that solders it;
  * a net's DC voltage, but only when the board's own evidence does not
    contradict it.

It is OPTIONAL. Without --profile the tool behaves exactly as before, and a
board whose nets/parts are absent from the profile is audited exactly as
before. Nothing in a profile ever turns an unknown into a "known" value by
guessing: a profile entry is used only when it matches an EXPLICIT key
(part number or net name) present on this board, and only when it agrees
with the board's own evidence.

WHAT IT IS NOT
--------------
It is not a fuzzy resolver. `VCC` on one board may be 3.3 V and on another
5 V, so net names are matched byte-for-byte and never normalised. It is not
a licence to skip questions: when a profile entry is ignored, the original
question stays in place.

The output is a *declared fragment* in the same shape audit.py already
accepts. The caller merges it UNDER any user --declared file, so an explicit
human answer always wins.

Usage:
    python profile.py --profile profile.json \\
        --facts facts.json --inferred inferred.json \\
        --out profile_declared.json
"""
from __future__ import annotations

import argparse
import json
import re
from pathlib import Path
from typing import Any

SAFE_FIELDS_CAP = ("dielectric", "vrated", "vdc", "required", "value")
SAFE_FIELDS_MOS = ("vds_rated", "rds_on", "package")


def _load(path: str | Path) -> dict[str, Any]:
    p = Path(path)
    if not p.exists():
        raise FileNotFoundError(f"profile/input not found: {p}")
    d = json.loads(p.read_text(encoding="utf-8"))
    if not isinstance(d, dict):
        raise ValueError(f"expected a JSON object: {p}")
    return d


def _norm_part(s: Any) -> str:
    """Normalise a part number for matching: case/space/separator only.

    This is deliberately conservative: no prefix stripping, no fuzzy match,
    no treating '2305-B' as '2305B' unless the punctuation is literally
    inserted/removed (a real alias across distributors).
    """
    raw = str(s or "").strip().upper()
    return re.sub(r"[\s\-_/.]", "", raw)


def _num(v: Any) -> float | None:
    if isinstance(v, bool) or v is None:
        return None
    try:
        return float(v)
    except (TypeError, ValueError):
        return None


def _conflicts(existing: Any, incoming: Any) -> bool:
    """True when two non-empty values disagree. Never silently overwrite."""
    if incoming in (None, "", {}, []):
        return False
    if existing in (None, "", {}, []):
        return False
    a, b = _num(existing), _num(incoming)
    if a is not None and b is not None:
        return abs(a - b) > 1e-9
    return str(existing).strip().lower() != str(incoming).strip().lower()


def build_profile_declaration(profile: dict[str, Any],
                              facts: dict[str, Any],
                              inferred: dict[str, Any]) -> dict[str, Any]:
    """Expand a profile into a declared fragment scoped to THIS board.

    Returns a dict with the declared fragment plus a `trace` describing
    every hit, skip and conflict, so the report can explain why a question
    disappeared (or stayed).
    """
    caps_by_part = profile.get("parts") or {}
    nets_spec = profile.get("nets") or {}
    if not isinstance(caps_by_part, dict):
        caps_by_part = {}
    if not isinstance(nets_spec, dict):
        nets_spec = {}

    cap_items = list(inferred.get("capacitors") or [])
    mos_items = list(inferred.get("mosfets") or [])
    net_items = inferred.get("nets") or []
    if isinstance(net_items, dict):
        net_items = [dict(v, net=k) for k, v in net_items.items()]
    board_nets = {str(n.get("net")) for n in net_items if n.get("net")}

    parts_index: dict[str, dict[str, Any]] = {}
    for key, spec in caps_by_part.items():
        if isinstance(spec, dict):
            parts_index[_norm_part(key)] = spec

    trace: list[dict[str, Any]] = []
    declared_caps: list[dict[str, Any]] = []
    declared_mos: list[dict[str, Any]] = []
    declared_nets: dict[str, Any] = {}

    # --- parts: dielectric / rated voltage / Vds / Rds -------------------
    for cap in cap_items:
        ref = str(cap.get("ref") or "")
        if not ref:
            continue
        part = cap.get("supplier_part") or cap.get("part") or ""
        spec = parts_index.get(_norm_part(part))
        if not spec:
            continue
        fields: dict[str, Any] = {"ref": ref}
        for field in SAFE_FIELDS_CAP + SAFE_FIELDS_MOS:
            if field not in spec:
                continue
            if field in SAFE_FIELDS_MOS and cap.get("role") != "mosfet":
                # Vdss/Rds belong to a MOS, not a capacitor sharing a part code.
                continue
            incoming = spec[field]
            if _conflicts(cap.get(field), incoming):
                trace.append({"scope": "part", "key": str(part), "ref": ref,
                              "field": field, "action": "conflict_ignored",
                              "board": cap.get(field), "profile": incoming})
                continue
            if cap.get(field) not in (None, "", {}, []):
                continue  # board already knows; no need to declare
            fields[field] = incoming
            trace.append({"scope": "part", "key": str(part), "ref": ref,
                          "field": field, "action": "filled",
                          "value": incoming})
        if len(fields) > 1:
            declared_caps.append(fields)

    for mos in mos_items:
        ref = str(mos.get("ref") or "")
        part = mos.get("part") or mos.get("supplier_part") or ""
        spec = parts_index.get(_norm_part(part))
        if not ref or not spec:
            continue
        fields: dict[str, Any] = {"ref": ref}
        for field in SAFE_FIELDS_MOS:
            if field not in spec:
                continue
            incoming = spec[field]
            if _conflicts(mos.get(field), incoming):
                trace.append({"scope": "part", "key": str(part), "ref": ref,
                              "field": field, "action": "conflict_ignored",
                              "board": mos.get(field), "profile": incoming})
                continue
            if mos.get(field) not in (None, "", {}, []):
                trace.append({"scope": "part", "key": str(part), "ref": ref,
                              "field": field, "action": "board_already_knows",
                              "value": mos.get(field)})
                continue
            fields[field] = incoming
            trace.append({"scope": "part", "key": str(part), "ref": ref,
                          "field": field, "action": "filled",
                          "value": incoming})
        if len(fields) > 1:
            declared_mos.append(fields)

    # --- nets: voltage, exact name only, only when not on the board already
    for net, spec in nets_spec.items():
        name = str(net or "")
        if not name or name not in board_nets or not isinstance(spec, dict):
            if name not in board_nets:
                trace.append({"scope": "net", "key": name,
                              "action": "not_on_board"})
            continue
        board = next((n for n in net_items if n.get("net") == name), {}) or {}
        if _conflicts(board.get("voltage"), spec.get("voltage")):
            trace.append({"scope": "net", "key": name, "field": "voltage",
                          "action": "conflict_ignored",
                          "board": board.get("voltage"),
                          "profile": spec.get("voltage")})
            continue
        if board.get("voltage") not in (None, "", {}, []):
            trace.append({"scope": "net", "key": name, "field": "voltage",
                          "action": "board_already_knows",
                          "value": board.get("voltage")})
            continue
        declared_nets[name] = {k: v for k, v in spec.items()
                               if k in ("voltage", "voltage_basis")}
        declared_nets[name].setdefault("voltage_basis",
                                       f"cross-board profile (net '{name}')")
        trace.append({"scope": "net", "key": name, "field": "voltage",
                      "action": "filled", "value": spec.get("voltage"),
                      "basis": declared_nets[name]["voltage_basis"]})

    fragment: dict[str, Any] = {
        "_note": "generated by profile.py from an optional design profile; "
                 "explicit --declared values still win",
        "capacitors": declared_caps,
        "nets": declared_nets,
        "mosfets": declared_mos,
        "trace": trace,
    }
    return fragment


def merge_declared(base: dict[str, Any], explicit: dict[str, Any]) -> dict[str, Any]:
    """Overlay an explicit human declaration on a profile-derived fragment.

    A non-empty value in `explicit` always wins. Empty/null fields in the
    explicit file never erase a profile value (the pre-filled draft lists
    every field, most of them null). The profile `trace` is preserved in
    the merged result so the report can explain what was reused.
    """
    merged = json.loads(json.dumps(base, ensure_ascii=False))  # deep copy
    explicit = explicit or {}
    for key in ("capacitors", "mosfets", "feedback_dividers", "ics", "domains",
                "clearances"):
        src = explicit.get(key)
        if not isinstance(src, list):
            continue
        dst = merged.setdefault(key, [])
        by_ref = {str(x.get("ref") or x.get("ic") or ""): x for x in dst
                  if isinstance(x, dict)}
        for item in src:
            if not isinstance(item, dict):
                continue
            ident = str(item.get("ref") or item.get("ic") or "")
            if not ident:
                continue
            if ident in by_ref:
                cur = by_ref[ident]
                for field, value in item.items():
                    if value not in (None, "", {}, []):
                        cur[field] = value
            else:
                dst.append(dict(item))
                by_ref[ident] = dst[-1]
    nets = explicit.get("nets")
    if isinstance(nets, dict):
        merged_nets = merged.setdefault("nets", {})
        for name, spec in nets.items():
            cur = merged_nets.get(name)
            if not isinstance(cur, dict):
                cur = {}
                merged_nets[name] = cur
            for field, value in (spec or {}).items():
                if value not in (None, "", {}, []):
                    cur[field] = value
    merged["_note"] = (merged.get("_note", "") +
                       " | explicit --declared overlaid (human values win)").strip(" |")
    return merged


def main(argv: list[str] | None = None) -> int:
    ap = argparse.ArgumentParser(description=__doc__,
                                 formatter_class=argparse.RawDescriptionHelpFormatter)
    ap.add_argument("--profile", required=True, help="design profile JSON (optional by design)")
    ap.add_argument("--facts", required=True)
    ap.add_argument("--inferred", required=True)
    ap.add_argument("--out", required=True)
    args = ap.parse_args(argv)

    profile = _load(args.profile)
    facts = _load(args.facts)
    inferred = _load(args.inferred)
    result = build_profile_declaration(profile, facts, inferred)
    out = Path(args.out)
    out.parent.mkdir(parents=True, exist_ok=True)
    out.write_text(json.dumps(result, ensure_ascii=False, indent=2) + "\n",
                   encoding="utf-8")
    filled = sum(1 for t in result["trace"] if t.get("action") == "filled")
    conflicts = sum(1 for t in result["trace"] if t.get("action") == "conflict_ignored")
    print(json.dumps({"ok": True, "out": str(out), "filled": filled,
                      "conflicts": conflicts, "trace": len(result["trace"])},
                     ensure_ascii=False))
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
