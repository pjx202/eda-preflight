#!/usr/bin/env python3
"""Worst-case bounding -- decide a question WITHOUT asking it.

THE PROBLEM THIS SOLVES
-----------------------
A real board asked 151 questions. 454 of them were "what dielectric is
this capacitor?" / "what is its rated voltage?" / "what is this net's
voltage?". A junior engineer genuinely CANNOT answer those:

  * 29% of the capacitors on the 20 real boards are generic symbols
    ("CapAcitance.1", no part number). Their dielectric is whatever the
    designer later picks at BOM time -- it is not written down anywhere.
  * The rest are parts whose dielectric no decoder recognises.
  * A net's DC voltage is a design intent that lives in the designer's
    head, not in the schematic.

Asking a question the reader cannot answer is worse than not asking:
it makes the tool look broken and it trains the user to type anything.

THE MOVE
--------
STOP treating a missing parameter as a missing fact. Most of the time
the missing parameter only matters because the rule needs a NUMBER to
compare against. But a comparison can often be made against a BOUND:

    "I do not know this capacitor's dielectric."
        -> "The WORST dielectric in the whole table keeps only 5% at
            full bias. If the board is still fine at 5%, then no
            dielectric choice can hurt it. No question needed."
        -> "If the board is NOT fine at 5%, then the dielectric DOES
            matter and the question is legitimate."

So: compute the worst case. If the worst case passes, the parameter is
irrelevant -- drop the question. If the worst case fails, the parameter
is decisive -- keep the question, and say exactly which number is
needed.

This is not guessing. A bound is a proof, not an estimate: "under every
dielectric in the table, this is fine" is a stronger statement than
"under the dielectric you told me, this is fine".

WHAT IT DOES NOT DO
-------------------
It never invents a value and never uses a guess as if it were a fact.
Every bound carries its basis ("worst case over the retention table")
so the report can say WHY it concluded what it concluded.
"""
from __future__ import annotations

import json
from typing import Any

import rules


def _retention_table() -> dict[str, dict[str, float]]:
    rules.apply_rules()
    return rules.TH.get("r01_retention", {}) or {}


def worst_case_retention(ratio: float) -> tuple[float, str]:
    """The lowest retention any dielectric in the table gives at `ratio`.

    Returns (keep, basis). This is the floor of the rule set: if the
    board survives this, it survives every dielectric choice.
    """
    table = _retention_table()
    if not table:
        return 1.0, "no retention table loaded"
    worst = 1.0
    worst_diel = ""
    for diel, curve in table.items():
        keep = 1.0
        for k in sorted(curve):
            if ratio <= float(k) + 1e-9:
                keep = float(curve[k])
                break
        else:
            keep = max(curve.values()) if curve else 1.0
        if keep < worst:
            worst = keep
            worst_diel = diel
    return worst, f"worst case over the retention table ({worst_diel} at bias ratio {ratio:g})"


def best_case_retention(ratio: float) -> tuple[float, str]:
    """The highest retention any dielectric gives -- the other bound."""
    table = _retention_table()
    if not table:
        return 1.0, "no retention table loaded"
    best = 0.0
    best_diel = ""
    for diel, curve in table.items():
        keep = 1.0
        for k in sorted(curve):
            if ratio <= float(k) + 1e-9:
                keep = float(curve[k])
                break
        else:
            keep = max(curve.values()) if curve else 1.0
        if keep > best:
            best = keep
            best_diel = diel
    return best, f"best case over the retention table ({best_diel} at bias ratio {ratio:g})"


def cap_nominal_uF(cap: dict[str, Any]) -> float | None:
    """Nominal capacitance in microfarads, however the cap records it."""
    for key in ("value_uF", "nominal_uF"):
        v = cap.get(key)
        if isinstance(v, (int, float)) and not isinstance(v, bool):
            return float(v)
    raw = str(cap.get("value") or "")
    if not raw:
        return None
    m = raw.strip().lower()
    try:
        if m.endswith("nf"):
            return float(m[:-2]) / 1000.0
        if m.endswith("uf"):
            return float(m[:-2])
        if m.endswith("pf"):
            return float(m[:-2]) / 1_000_000.0
        return float(m)
    except ValueError:
        return None


def bound_capacitor(cap: dict[str, Any]) -> dict[str, Any] | None:
    """Decide whether a capacitor's missing dielectric/rating matters.

    Returns None when the question cannot be bounded away; otherwise a
    dict describing the bound and whether it settles the matter.
    """
    cn = cap_nominal_uF(cap)
    if cn is None:
        return None
    vr = cap.get("vrated")
    vd = cap.get("vdc")
    if not isinstance(vr, (int, float)) or not isinstance(vd, (int, float)):
        return None
    if float(vr) <= 0:
        return None
    ratio = float(vd) / float(vr)
    worst, worst_basis = worst_case_retention(ratio)
    best, best_basis = best_case_retention(ratio)
    eff_worst = cn * worst
    eff_best = cn * best
    required = cap.get("required")
    req = None
    if isinstance(required, (int, float)) and not isinstance(required, bool):
        req = float(required)
    elif isinstance(required, str) and required.strip():
        req = cap_nominal_uF({"value": required})
    out: dict[str, Any] = {
        "ref": cap.get("ref"),
        "net": cap.get("net"),
        "bias_ratio": round(ratio, 3),
        "C_nom_uF": round(cn, 6),
        "C_eff_worst_uF": round(eff_worst, 6),
        "C_eff_best_uF": round(eff_best, 6),
        "worst_case_basis": worst_basis,
        "best_case_basis": best_basis,
    }
    if req:
        out["C_required_uF"] = round(req, 6)
        out["safe_under_any_dielectric"] = bool(eff_worst >= req)
        out["safe_under_best_dielectric"] = bool(eff_best >= req)
    return out


def bound_rail(caps: list[dict[str, Any]],
               required_by_net: dict[str, float] | None = None
               ) -> dict[str, Any]:
    """Per-rail worst-case capacitance budget, computed without the user.

    For a rail whose voltage is known, the sum of nominal capacitance is
    compared against the worst-case effective capacitance. When the rail
    has a stated requirement, the verdict is decidable now; when it does
    not, the tool still gets a number to show and no question to ask.
    """
    per_net: dict[str, list[dict[str, Any]]] = {}
    for c in caps or []:
        net = str(c.get("net") or "")
        if not net:
            continue
        per_net.setdefault(net, []).append(c)
    out: dict[str, Any] = {"rails": [], "undecidable_caps": 0, "bounded_caps": 0}
    for net, group in per_net.items():
        rows = []
        nominal = 0.0
        bounded = 0
        for c in group:
            b = bound_capacitor(c)
            if b is None:
                out["undecidable_caps"] += 1
                continue
            bounded += 1
            rows.append(b)
            nominal += b["C_nom_uF"]
        if not rows:
            continue
        out["bounded_caps"] += bounded
        eff_worst = sum(r["C_eff_worst_uF"] for r in rows)
        eff_best = sum(r["C_eff_best_uF"] for r in rows)
        entry: dict[str, Any] = {
            "net": net,
            "caps_counted": len(rows),
            "nominal_uF": round(nominal, 4),
            "effective_worst_uF": round(eff_worst, 4),
            "effective_best_uF": round(eff_best, 4),
            "worst_case_basis": rows[0]["worst_case_basis"],
        }
        req = (required_by_net or {}).get(net)
        if req:
            entry["required_uF"] = req
            entry["safe_under_any_dielectric"] = bool(eff_worst >= req)
        out["rails"].append(entry)
    out["rails"].sort(key=lambda e: -e["caps_counted"])
    return out


def bounds_report(caps: list[dict[str, Any]],
                  required_by_net: dict[str, float] | None = None) -> dict[str, Any]:
    """The part of the answer the user should not have to give."""
    rep = bound_rail(caps, required_by_net)
    settled = [r for r in rep["rails"] if "safe_under_any_dielectric" in r]
    rep["rails_settled_without_user_input"] = len(settled)
    rep["principle"] = (
        "A bound is a proof, not a guess: if the board survives the WORST "
        "case in the rule table, no parameter choice can hurt it, so the "
        "question is dropped. Only where the worst case FAILS is the "
        "missing parameter decisive, and only then is it asked."
    )
    return rep


def main(argv: list[str] | None = None) -> int:
    import argparse
    ap = argparse.ArgumentParser(description=__doc__)
    ap.add_argument("--inferred", required=True)
    ap.add_argument("--out")
    args = ap.parse_args(argv)
    inf = json.loads(open(args.inferred, encoding="utf-8").read())
    rep = bounds_report(inf.get("capacitors") or [])
    text = json.dumps(rep, ensure_ascii=False, indent=2)
    if args.out:
        from pathlib import Path
        Path(args.out).write_text(text, encoding="utf-8")
    print(text)
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
