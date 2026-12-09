#!/usr/bin/env python3
"""Emit a PRE-FILLED declaration draft from the project's own evidence.

The old UX handed the user an empty template and asked them to type five
values from scratch. This module does the opposite: every field the tool
already derived (net voltage, capacitor dielectric/rating/DC voltage,
regulator Vout, MOS ratings, feedback divider) is written in with its basis;
only fields that are genuinely unknown are left null and listed in _missing.

Nothing here is invented. A null stays null -- the auditor keeps treating it
as unknown. The draft is meant to be edited in two minutes, not studied.
"""
from __future__ import annotations

import argparse
import json
import sys
from pathlib import Path
from typing import Any

try:
    import toolmeta
except ImportError:  # pragma: no cover - executed as a script from anywhere
    sys.path.insert(0, str(Path(__file__).resolve().parent))
    import toolmeta


HINT = (
    "这是 eda-preflight 从你的工程文件自动预填的声明稿。只改你不同意的字段；"
    "留空的字段工具仍按『未知』处理，不会猜。改完用 --declared 指回本文件重跑。"
)


def build_declared(inferred: dict[str, Any]) -> dict[str, Any]:
    """Build a pre-filled declared.json from inferred.json. Pure function."""
    inferred = inferred or {}
    out: dict[str, Any] = {
        "_hint": HINT,
        "_generated_by": toolmeta.TOOL_VERSION,
        "capacitors": [],
        "nets": {},
        "feedback_dividers": [],
        "ics": [],
        "regulators": [],
        "mosfets": [],
        "domains": [],
    }

    cap_fields = ("value", "dielectric", "vrated", "vdc", "required")
    for c in inferred.get("capacitors") or []:
        if not isinstance(c, dict) or not c.get("ref"):
            continue
        item: dict[str, Any] = {
            "ref": c.get("ref"),
            "net": c.get("net"),
            "footprint": c.get("footprint"),
        }
        missing = []
        for f in cap_fields:
            v = c.get(f)
            item[f] = v if v not in (None, "", [], {}) else None
            if item[f] is None and f != "required":
                missing.append(f)
        if c.get("dc_bias_applicability") == "signal_no_dc":
            # Explicitly record WHY vdc is not applicable; don't look like a
            # field the user forgot to fill.
            item["_vdc_note"] = "此网络为交流耦合/差分信号，不适用直流偏压"
            missing = [m for m in missing if m != "vdc"]
        if c.get("value_basis"):
            item["_value_basis"] = c["value_basis"]
        if missing:
            item["_missing"] = missing
        out["capacitors"].append(item)

    net_items: list[dict[str, Any]] = []
    nets = inferred.get("nets")
    if isinstance(nets, dict):
        net_items = [dict(v, net=k) if isinstance(v, dict) else {"net": k}
                     for k, v in nets.items()]
    elif isinstance(nets, list):
        net_items = [n for n in nets if isinstance(n, dict)]
    for n in net_items:
        name = n.get("net")
        if not name:
            continue
        spec: dict[str, Any] = {}
        for f in ("kind", "domain", "voltage", "signal", "pull"):
            v = n.get(f)
            if v not in (None, "", [], {}):
                spec[f] = v
        if n.get("voltage_source"):
            spec["_voltage_basis"] = n["voltage_source"]
        if n.get("signal_refuted"):
            spec["_signal_note"] = n["signal_refuted"]
        out["nets"][str(name)] = spec

    for key in ("feedback_dividers", "ics", "regulators", "mosfets", "domains"):
        for item in inferred.get(key) or []:
            if isinstance(item, dict):
                out[key].append(dict(item))

    return out


def main(argv: list[str] | None = None) -> int:
    ap = argparse.ArgumentParser(description=__doc__)
    ap.add_argument("--inferred", required=True)
    ap.add_argument("--out", required=True)
    args = ap.parse_args(argv)
    inferred = json.loads(Path(args.inferred).read_text(encoding="utf-8"))
    draft = build_declared(inferred)
    Path(args.out).write_text(json.dumps(draft, ensure_ascii=False, indent=2),
                              encoding="utf-8")
    print(json.dumps({"ok": True, "out": args.out,
                      "capacitors": len(draft["capacitors"]),
                      "nets": len(draft["nets"]),
                      "prefilled_vdc": sum(1 for c in draft["capacitors"]
                                           if c.get("vdc") is not None),
                      "missing_caps": sum(1 for c in draft["capacitors"]
                                          if c.get("_missing"))},
                     ensure_ascii=False))
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
