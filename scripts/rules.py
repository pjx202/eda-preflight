#!/usr/bin/env python3
"""The rule set as data, so a company can replace it without touching code.

The thresholds used to be literals inside audit.py, which meant the only way
to change them was to edit the tool -- exactly what a standard review cannot
accept, and exactly what makes two reports incomparable: same tool, different
numbers, no way to tell.

The defaults live in rules.json next to their stated basis. A company file is
merged over the defaults key by key. An unknown key is an ERROR, never a
silent no-op: a typo in a standard file that quietly changes nothing is worse
than a crash, because the report would claim a standard it did not apply.
"""
from __future__ import annotations

import json
from pathlib import Path
from typing import Any

ROOT = Path(__file__).resolve().parent.parent
DEFAULT_PATH = ROOT / "rules.json"

TH: dict[str, Any] = {}
META: dict[str, Any] = {}


def _merge(base: dict, over: dict, path: str = "") -> tuple[dict, dict]:
    """Deep-merge `over` onto `base`; return (merged, changed_leaves)."""
    out = dict(base)
    changed: dict[str, Any] = {}
    for k, v in over.items():
        p = f"{path}.{k}" if path else k
        if k not in out:
            raise ValueError(
                f"未知的阈值项 '{p}'：内置规则集里没有这一项。"
                "拼错的名字不会被忽略——请核对 rules.json 的键名。")
        if isinstance(v, dict) and isinstance(out[k], dict):
            sub, sub_changed = _merge(out[k], v, p)
            out[k] = sub
            changed.update(sub_changed)
        else:
            out[k] = v
            changed[p] = v
    return out, changed


def load(path: str | Path | None = None) -> dict[str, Any]:
    """Load the built-in rule set, optionally overridden by a company file."""
    default = json.loads(DEFAULT_PATH.read_text(encoding="utf-8"))
    thresholds = default.get("thresholds") or {}
    meta: dict[str, Any] = {
        "version": default.get("rules_version"),
        "basis": default.get("basis"),
        "overridden": False,
        "overrides": {},
        "source": "default",
    }
    if path:
        p = Path(path)
        if not p.exists():
            raise FileNotFoundError(f"找不到阈值文件：{p}")
        try:
            user = json.loads(p.read_text(encoding="utf-8"))
        except ValueError as exc:
            raise ValueError(f"阈值文件不是合法 JSON：{p}（{exc}）") from exc
        merged, changed = _merge(thresholds, user.get("thresholds") or {})
        thresholds = merged
        meta["version"] = user.get("rules_version") or meta["version"]
        meta["basis"] = user.get("basis") or meta["basis"]
        meta["overridden"] = bool(changed) or bool(user.get("rules_version"))
        meta["overrides"] = changed
        meta["source"] = str(p)
    return {"thresholds": thresholds, "meta": meta}


def apply_rules(path: str | Path | None = None) -> dict[str, Any]:
    """Load a rule set into the module state that audit.py and fix.py read."""
    global TH, META
    data = load(path)
    TH = data["thresholds"]
    META = data["meta"]
    return META


def meta() -> dict[str, Any]:
    if not META:
        apply_rules()
    return dict(META)


# --------------------------------------------------------------------------
# accessors: the rule code asks for a number, not for a JSON path
# --------------------------------------------------------------------------
def retention_table(dielectric: str) -> dict[float, float]:
    t = (TH.get("r01_retention") or {}).get(str(dielectric).lower(), {})
    return {float(k): float(v) for k, v in t.items()}


def surge_k(net_type: str) -> float:
    table = TH.get("r02_surge_k") or {}
    default = float(table.get("default", 1.2))
    try:
        return float(table.get(net_type, default))
    except (TypeError, ValueError):
        return default


def resistor_power_w(package: str) -> float:
    table = (TH.get("r03") or {}).get("resistor_power_w") or {}
    return float(table.get(str(package).lower(), table.get("default", 0.1)))


def creepage_mm(volts: float) -> float:
    """Required creepage for the voltage band, in mm."""
    bands = (TH.get("r07") or {}).get("creepage_mm") or {}
    v = float(volts)
    if v <= 150:
        key = "60-150"
    elif v <= 300:
        key = "150-300"
    elif v <= 500:
        key = "300-500"
    else:
        key = ">500"
    try:
        return float(bands.get(key, 0.5))
    except (TypeError, ValueError):
        return 0.5


def package_max_w(package_key: str) -> float:
    table = (TH.get("r09") or {}).get("package_max_w") or {}
    return float(table.get(package_key, table.get("default", 0.25)))


def r03() -> dict[str, Any]:
    return TH.get("r03") or {}


def r04() -> dict[str, Any]:
    return TH.get("r04") or {}


def r08() -> dict[str, Any]:
    return TH.get("r08") or {}


def r09() -> dict[str, Any]:
    return TH.get("r09") or {}


def r07() -> dict[str, Any]:
    return TH.get("r07") or {}
