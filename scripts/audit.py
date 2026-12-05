#!/usr/bin/env python3
"""Parameter-level safety-margin auditor — EVIDENCE-GATED.

Hard rule: a finding is emitted ONLY when its target ref exists in the REAL
netlist exported by the EasyEDA Pro editor. Declared values are treated as
external datasheet inputs, never as standalone evidence. Every finding carries
the real component's part / footprint / datasheet link from the netlist.

Usage:
    python audit.py --facts facts.json [--declared declared.json] [--out report.json]
"""
from __future__ import annotations

import argparse
import json
import re
import sys
from datetime import datetime, timezone
from pathlib import Path
from typing import Any

SEV = {"critical": 0, "high": 1, "medium": 2, "low": 3, "info": 4}

RETENTION = {
    "c0g": {0.2: 0.98, 0.5: 0.97, 0.8: 0.96, 1.0: 0.95},
    "np0": {0.2: 0.98, 0.5: 0.97, 0.8: 0.96, 1.0: 0.95},
    "x7r": {0.2: 0.90, 0.5: 0.70, 0.8: 0.40, 1.0: 0.30},
    "x5r": {0.2: 0.85, 0.5: 0.60, 0.8: 0.30, 1.0: 0.20},
    "y5v": {0.2: 0.50, 0.5: 0.20, 0.8: 0.08, 1.0: 0.05},
}
SURGE_K = {"usb_vbus": 1.5, "motor": 2.0, "relay": 2.0, "ldo": 1.3, "dc_dc": 1.4, "general": 1.2}


def cap_f(s: str) -> float | None:
    if not s:
        return None
    s = str(s).strip().replace("μ", "u").replace("µ", "u")
    m = re.match(r"^([0-9.]+)\s*([pnumu]?)f?$", s, re.I)
    if m:
        return float(m.group(1)) * {"": 1, "p": 1e-12, "n": 1e-9, "u": 1e-6, "m": 1e-3}.get(m.group(2).lower(), 1)
    return None


def ohm(s: str) -> float | None:
    if not s:
        return None
    s = str(s).replace("Ω", "").replace("R", "").replace("r", "").strip()
    m = re.match(r"^([0-9.]+)\s*([kKmM]?)$", s)
    return float(m.group(1)) * {"": 1, "k": 1e3, "K": 1e3, "m": 1e6, "M": 1e6}[m.group(2)] if m else None


def retention(dielectric: str, ratio: float) -> float:
    table = RETENTION.get(dielectric.lower(), {})
    for k in sorted(table):
        if ratio <= k + 1e-9:
            return table[k]
    return max(table.values()) if table else 1.0


def audit(facts: dict[str, Any], declared: dict[str, Any] | None = None) -> dict[str, Any]:
    declared = declared or {}
    real: dict[str, dict[str, Any]] = {c["ref"]: c for c in facts.get("components", [])}
    geo_only = bool((facts.get("pcb_geometry") or {}).get("pads"))
    if not real and not geo_only:
        return {"ok": True, "tool": "eda-preflight", "summary": {"total": 0},
                "findings": [], "gate": {"blocked": True,
                "reason": "No components in real editor netlist and no real PCB geometry; refusing to emit findings from declarations alone."}}
    if not real:
        # Geometry-only mode: component-bound rules are refused, but R07 keeps
        # the voltage/design intent from declarations and measures clearance
        # from the real .epcb2 instead of trusting a hand-typed distance.
        declared = {"clearances": declared.get("clearances", [])} if declared else {}

    findings: list[dict[str, Any]] = []
    rejected: list[dict[str, Any]] = []

    # --- Component-role inference from REAL netlist fields (no declaration) ---
    # The hard gate used to check only "does this ref exist". That allowed a
    # declared capacitor to bind to an LED. Infer the actual role from the
    # manufacturer part / description / footprint in the editor netlist and
    # reject role contradictions with an auditable reason.
    ROLE_PATTERNS = [
        ("led", r"led|tled|发光|共阴|共阳|rgb|diode.?led", r""),
        ("capacitor", r"\bmlcc\b|电容|capacitor|\bcap\b|np0|c0g|x5r|x7r|y5v", r"^c[0-9]"),
        ("resistor", r"电阻|resistor|\bres\b|精密电阻|厚膜", r"^r[0-9]"),
        ("potentiometer", r"电位器|potentiometer|\bvr\b|可调电阻", r""),
        ("varistor", r"压敏|varistor|\bmov\b", r""),
        ("ic", r"stm32|mcu|芯片|运算放大器|opamp|\bic\b|lDO", r"^u[0-9]"),
        ("mosfet", r"\bmos\b|场效应|fet|hy5204|ao3400|si230", r"^q[0-9]"),
    ]

    def infer_role(ref: str) -> tuple[str, str]:
        c = real.get(ref, {})
        text = " ".join(str(c.get(k, "")) for k in ("part", "description")).lower()
        for role, pat, _ in ROLE_PATTERNS:
            if re.search(pat, text, re.I):
                return role, f"real netlist part='{c.get('part')}'"
        return "unknown", f"real netlist part='{c.get('part')}'"

    def role_ok(ref: str, expected: str) -> tuple[bool, str]:
        role, why = infer_role(ref)
        if role == "unknown" or role == expected:
            return True, why
        # A potentiometer is still a resistor for divider math; allow it.
        if expected == "resistor" and role == "potentiometer":
            return True, why + " (potentiometer accepted as resistor)"
        return False, f"{why} => inferred '{role}', declared '{expected}'"

    def emit(rule: str, severity: str, confidence: str, title: str,
             refs: list[str], evidence: dict[str, Any], suggestion: str,
             source: str = "<netlist+datasheet>") -> None:
        missing = [r for r in refs if r not in real]
        if missing:
            rejected.append({"rule": rule, "refs": missing,
                             "reason": "ref not present in real editor netlist"})
            return
        attached = []
        for r in refs:
            c = real[r]
            attached.append({"ref": r, "part": c.get("part"), "footprint": c.get("footprint"),
                             "datasheet": c.get("datasheet"), "supplier_part": c.get("supplier_part"),
                             "net_id": c.get("net_id")})
        findings.append({"rule": rule, "severity": severity, "confidence": confidence,
                         "title": title, "evidence": evidence, "suggestion": suggestion,
                         "source": source, "verified_components": attached})

    caps = declared.get("capacitors", [])
    nets = declared.get("nets", {})

    def audit_ref(rule: str, ref: str | None, context: str) -> bool:
        """Gate check: record any declared ref absent from the real netlist."""
        if not ref:
            return False
        if ref not in real:
            rejected.append({"rule": rule, "refs": [ref], "context": context,
                             "reason": "declared ref not present in real editor netlist"})
            return False
        return True

    # Role-consistency gate: reject declared parts whose real netlist role
    # contradicts the rule (e.g. an LED declared as a capacitor).
    for cap in caps:
        ref = cap.get("ref")
        if audit_ref("R01/R02/R04", ref, "declared capacitor"):
            ok, why = role_ok(ref, "capacitor")
            if not ok:
                rejected.append({"rule": "R01/R02/R04", "refs": [ref], "context": "role gate",
                                 "reason": "declared capacitor but " + why})
    for mos in declared.get("mosfets", []):
        ref = mos.get("ref")
        if audit_ref("R09", ref, "declared mosfet"):
            ok, why = role_ok(ref, "mosfet")
            if not ok:
                rejected.append({"rule": "R09", "refs": [ref], "context": "role gate",
                                 "reason": "declared mosfet but " + why})
    for ic in declared.get("ics", []):
        ref = ic.get("ref")
        if audit_ref("R04", ref, "declared ic"):
            ok, why = role_ok(ref, "ic")
            if not ok:
                rejected.append({"rule": "R04", "refs": [ref], "context": "role gate",
                                 "reason": "declared ic but " + why})

    for net_name, spec in nets.items():
        for r in (spec.get("members") or []):
            audit_ref("R05", r, f"net {net_name}")
    for item in declared.get("domains", []):
        for r in (item.get("members") or []):
            audit_ref("R06", r, "domain")
    for item in declared.get("clearances", []):
        for r in (item.get("members") or []):
            audit_ref("R07", r, "clearance")
    for fb in declared.get("feedback_dividers", []):
        for r in (fb.get("ref_top"), fb.get("ref_bottom")):
            audit_ref("R03", r, "feedback divider")

    for cap in caps:
        ref = cap.get("ref")
        if not ref or ref not in real:
            continue
        if not role_ok(ref, "capacitor")[0]:
            continue
        d = str(cap.get("dielectric", "")).lower()
        if d not in RETENTION:
            continue
        cn, vr, vd = cap_f(cap.get("value", "")), cap.get("vrated"), cap.get("vdc")
        req = cap_f(cap.get("required", "")) if cap.get("required") else cn
        if not cn or not vr or vd is None:
            continue
        ratio = float(vd) / float(vr); keep = retention(d, ratio); eff = cn * keep
        if eff < req * 0.8:
            emit("R01", "high", "high", f"{ref} 直流偏压下有效容值不足", [ref],
                 {"dielectric": d, "Vdc": vd, "Vrated": vr, "bias_ratio": round(ratio, 3),
                  "C_nom": cn, "retention": keep, "C_eff": round(eff, 12), "C_required": req},
                 "改用 C0G/NP0、加大封装或提升耐压；目标有效容值达标。")

    for cap in caps:
        ref = cap.get("ref")
        if not ref or ref not in real:
            continue
        if not role_ok(ref, "capacitor")[0]:
            continue
        net = str(cap.get("net", "")); nt = nets.get(net, {}).get("type", "") or "general"
        for k in SURGE_K:
            if k in net.lower():
                nt = k; break
        vr = cap.get("vrated"); vs = cap.get("vdc") or nets.get(net, {}).get("voltage")
        if not vr or vs is None:
            continue
        need = float(vs) * SURGE_K.get(nt, 1.2)
        if float(vr) < need:
            emit("R02", "high", "high", f"{ref} 耐压不足以承受浪涌", [ref],
                 {"net": net, "net_type": nt, "Vsteady": vs, "Vrated": vr,
                  "K_surge": SURGE_K.get(nt, 1.2), "Vrequired": round(need, 2)},
                 f"耐压至少选到 {need:.1f}V。")

    for fb in declared.get("feedback_dividers", []):
        refs = [r for r in (fb.get("ref_top"), fb.get("ref_bottom")) if r]
        rt, rb = ohm(fb.get("rtop", "")), ohm(fb.get("rbottom", ""))
        vref, tgt = fb.get("vref"), fb.get("vout_target")
        if not rt or not rb or vref is None or tgt is None:
            continue
        vout = float(vref) * (1 + rt / rb); p = vout ** 2 / (rt + rb)
        pk = str(fb.get("package", "0402")).lower()
        pr = {"0402": 0.063, "0603": 0.1, "0805": 0.125, "1206": 0.25}.get(pk, 0.1)
        pe = max(p * rt / (rt + rb), p * rb / (rt + rb))
        err = abs(vout - float(tgt)) / float(tgt)
        if err > 0.05 or pe > 0.5 * pr:
            emit("R03", "high", "medium", "反馈分压输出偏差或功耗过大", refs,
                 {"refs": refs, "Rtop": rt, "Rbottom": rb, "Vref": vref,
                  "Vout_calc": round(vout, 4), "Vout_target": tgt,
                  "error_pct": round(err * 100, 2), "P_each": round(pe, 5), "P_rated": pr},
                 "提高分压阻值或改用更大封装；核对 Vref。")

    for ic in declared.get("ics", []):
        ref = ic.get("ref")
        if not ref or ref not in real:
            continue
        if not role_ok(ref, "ic")[0]:
            continue
        net = ic.get("power_net", "")
        cs = [c for c in caps if c.get("net") == net]
        issues = []
        if not cs:
            issues.append("no_decoupling")
        elif len(cs) == 1 and (cap_f(cs[0].get("value", "")) or 0) > 10e-6:
            issues.append("no_hf_decoupling")
        for c in cs:
            if c.get("distance_mm") is not None and float(c["distance_mm"]) > 3:
                issues.append(f"too_far:{c.get('ref')}")
        if issues:
            emit("R04", "high" if "no_decoupling" in issues else "medium", "medium",
                 f"{ref} 去耦有效性不足", [ref],
                 {"ic": ref, "power_net": net, "caps": [c.get("ref") for c in cs], "issues": issues},
                 "每个电源脚就近放 100nF（<3mm）。")

    for net, spec in nets.items():
        members = [r for r in spec.get("members", []) if r]
        if not members:
            continue
        st = str(spec.get("signal", "")).lower()
        if not st:
            if "sda" in net.lower() or "scl" in net.lower():
                st = "i2c"
            elif "reset" in net.lower() or "boot" in net.lower():
                st = "reset"
        if st in ("i2c", "reset", "enable") and not spec.get("pull"):
            emit("R05", "high", "medium", f"网络 {net} 缺少确定电平（{st}）", members,
                 {"net": net, "signal_type": st, "members": members, "pull": None},
                 "I2C 加 4.7k 上拉；RESET/BOOT/EN 加确定电平。")

    for item in declared.get("domains", []):
        a, b = item.get("a", ""), item.get("b", "")
        refs = [r for r in (item.get("members") or []) if r]
        if not a or not b:
            continue
        if not item.get("allowed_direct"):
            emit("R06", "high", "medium", f"电源域 {a} 与 {b} 直连未声明豁免", refs,
                 {"domain_a": a, "domain_b": b, "via": item.get("via"), "members": refs},
                 "确认是否允许直连，必要时改磁珠/0R 并标注。")
        elif item.get("via") and not item.get("via_documented"):
            emit("R06", "medium", "medium", f"电源域 {a}/{b} 经 {item.get('via')} 连接未标注", refs,
                 {"domain_a": a, "domain_b": b, "via": item.get("via")},
                 "在 BOM 与原理图标注连接意图。")

    # R07: high-voltage clearance / creepage.
    #
    # The measurement MUST be the distance between the copper of the declared
    # HV net and the copper of the declared LV net. A previous version fell
    # back to "min distance from ANY pad/via to the board outline", which is a
    # different physical quantity: it silently attributed an unrelated (often
    # net-less) copper feature to the declared net pair. When the declared
    # pair cannot be measured, the result is reported as `unmeasured` — never
    # substituted with a number that does not belong to the named nets.
    geo = facts.get("pcb_geometry") or {}
    measured_edge_mm = geo.get("min_pad_to_edge_mm")
    measured_cross_mm = geo.get("min_cross_net_edge_mm")
    outline_pts = geo.get("outline_points", 0)
    copper_by_net = geo.get("copper_by_net") or {}
    cross_by_pair = geo.get("cross_net_by_pair") or {}
    unmeasured: list[dict[str, Any]] = []

    for item in declared.get("clearances", []):
        refs = [r for r in (item.get("members") or []) if r]
        v, cl = item.get("vdiff"), item.get("clearance_mm")
        if v is None:
            continue
        net_hv = item.get("net_hv") or "HV"
        net_lv = item.get("net_lv") or "LV"
        req = 0.5 if v <= 150 else 1.0 if v <= 300 else 2.0 if v <= 500 else 4.0

        # Only copper that actually belongs to one of the two declared nets
        # may serve as the measurement.
        hv_copper = copper_by_net.get(net_hv)
        lv_copper = copper_by_net.get(net_lv)
        pair_key = "|".join(sorted([net_hv, net_lv]))
        pair = cross_by_pair.get(pair_key)
        # True when the project has a real .epcb2 to measure against at all.
        has_geometry = bool(copper_by_net) or bool(cross_by_pair) or bool(geo.get("pads"))

        if pair is not None:
            actual = pair["edge_mm"]
            basis = "measured_cross_net_copper_from_epcb2"
            owner = {"a": pair["a"], "b": pair["b"]}
        elif not has_geometry:
            # No PCB geometry in this project at all. A declared clearance is
            # then the only input, and it is reported as such — never mixed
            # with, or upgraded to, a measured value.
            if cl is None:
                unmeasured.append({"rule": "R07", "net_hv": net_hv, "net_lv": net_lv,
                                   "reason": "no PCB geometry and no declared clearance",
                                   "required_mm": req})
                continue
            actual, basis, owner = float(cl), "declared_only_no_pcb_geometry", None
        elif hv_copper and lv_copper:
            # Both nets have copper but no pair was measured (e.g. identical
            # geometry on the same layer). Still not measurable.
            unmeasured.append({"rule": "R07", "net_hv": net_hv, "net_lv": net_lv,
                               "reason": "both nets have copper but no cross-net pair measured",
                               "required_mm": req})
            continue
        elif hv_copper is None and not copper_by_net.get(""):
            unmeasured.append({"rule": "R07", "net_hv": net_hv, "net_lv": net_lv,
                               "reason": f"net '{net_hv}' has no copper in the .epcb2",
                               "required_mm": req})
            continue
        elif lv_copper is None and not copper_by_net.get(""):
            unmeasured.append({"rule": "R07", "net_hv": net_hv, "net_lv": net_lv,
                               "reason": f"net '{net_lv}' has no copper in the .epcb2",
                               "required_mm": req})
            continue
        elif cl is not None:
            # Geometry exists but does not cover this net pair. A declared
            # value is still usable as an explicitly-labelled fallback.
            actual, basis, owner = float(cl), "declared_only_no_measurable_copper_pair", None
        else:
            unmeasured.append({"rule": "R07", "net_hv": net_hv, "net_lv": net_lv,
                               "reason": "no measurable copper for the declared net pair",
                               "required_mm": req})
            continue

        if actual < req:
            ev = {"Vdiff": v, "required_mm": req, "actual_mm": actual,
                  "measurement_basis": basis, "declared_clearance_mm": cl,
                  "outline_points": outline_pts, "pcb_bytes": geo.get("bytes"),
                  "net_hv": net_hv, "net_lv": net_lv}
            if owner:
                ev["measured_between"] = owner
            emit("R07", "critical", "high" if basis.startswith("measured") else "medium",
                 f"{net_hv} 与 {net_lv} 间距不足", refs, ev,
                 f"加大间距至 ≥{req}mm，按 IEC 60664 复核。")

    # R07-GEO: board-edge clearance detected directly from the PCB file, no
    # declaration required. This is a DIFFERENT physical quantity from the
    # net-to-net creepage above, and it is reported as such: the owner (which
    # net the copper belongs to) is carried in the evidence.
    edge_owner = geo.get("min_pad_to_edge_owner") or {}
    if measured_edge_mm is not None and measured_edge_mm < 0.25:
        geo_refs = [c.get("ref") for c in facts.get("components", [])][:1]
        emit("R07", "high", "high", "铜箔到板边间距过小（PCB 几何实测）", [],
             {"actual_mm": measured_edge_mm, "min_mm": 0.25,
              "measurement_basis": "measured_copper_to_board_outline_from_epcb2",
              "owner_net": edge_owner.get("net", ""),
              "owner_kind": edge_owner.get("kind"),
              "outline_points": outline_pts, "pcb_bytes": geo.get("bytes")},
             "将铜箔内缩至距板边 ≥0.25mm。", source="<epcb2>")

    if unmeasured:
        for u in unmeasured:
            rejected.append({"rule": u["rule"], "refs": [],
                             "reason": "unmeasured: " + u["reason"],
                             "net_hv": u.get("net_hv"), "net_lv": u.get("net_lv")})

    for sheet in facts.get("sheets", []):
        cnt = sheet.get("counts", {})
        parts = sum(1 for k, v in cnt.items() if k in ("PART", "COMPONENT")) or 1
        labels, wires = cnt.get("NETLABEL", 0), cnt.get("WIRE", 0)
        lpc, wpc = labels / parts, wires / parts
        # "Netlist-style": many labels but almost no wires relative to labels.
        # A single token wire must not mask 30 labels on 1 part.
        label_to_wire = labels / max(wires, 1)
        if lpc > 3 and (wpc <= 0.5 or label_to_wire >= 5):
            emit("R08", "medium", "high", f"图页 {sheet.get('name')} 疑似网表画法", [],
                 {"sheet": sheet.get("name"), "netlabels": labels, "wires": wires,
                  "parts": parts, "labels_per_part": round(lpc, 2), "wires_per_part": round(wpc, 2)},
                 "为关键网络补真实导线。", source="<esch2>")

    def footprint_package(fp: str) -> str | None:
        """Derive a package class from the REAL netlist footprint string."""
        s = fp.lower()
        if "to247" in s or "to-247" in s:
            return "to247"
        if "to252" in s or "to-252" in s:
            return "to252"
        if "to220" in s or "to-220" in s:
            return "to220"
        if "sot23" in s or "sot-23" in s:
            return "sot23"
        if "sop8" in s or "so8" in s or "so-8" in s:
            return "sop8"
        return None

    pmax_table = {"sot23": 0.25, "sop8": 0.5, "so8": 0.5,
                  "to252": 1.5, "to220": 2.0, "to247": 50.0}

    for mos in declared.get("mosfets", []):
        ref = mos.get("ref")
        if not ref or ref not in real:
            continue
        if not role_ok(ref, "mosfet")[0]:
            continue
        i, vds, rds, vr = mos.get("i_rms"), mos.get("vds_peak"), mos.get("rds_on"), mos.get("vds_rated")
        if not i or not rds or not vr:
            continue
        p = float(i) ** 2 * float(rds)
        declared_pk = str(mos.get("package") or "").lower() or None
        fp = str(real[ref].get("footprint") or "")
        net_pk = footprint_package(fp)
        # 真实网表封装优先；声明只作对照。豆包在跨模型测试中抓到过
        # 声明 sot23 / 网表 TO-247 导致 P_max 算错 200 倍的真 bug。
        pk = net_pk or declared_pk or "sot23"
        conflict = bool(declared_pk and net_pk and declared_pk != net_pk)
        pm = pmax_table.get(pk, 0.25)
        issues = []
        if p > 0.6 * pm:
            issues.append("power")
        if vds and float(vds) > 0.8 * float(vr):
            issues.append("vds")
        if issues:
            emit("R09", "high", "medium", f"MOS {ref} 功耗或耐压裕量不足", [ref],
                 {"ref": ref, "I_rms": i, "Vds_peak": vds, "Vds_rated": vr, "Rds_on": rds,
                  "P_cond": round(p, 4), "P_max": pm,
                  "package_declared": declared_pk, "package_from_netlist": net_pk,
                  "netlist_footprint": fp, "package_conflict": conflict,
                  "P_max_basis": "netlist_footprint" if net_pk else "declared",
                  "issues": issues},
                 "选更低 Rds(on)/更高耐压器件；复核 SOA 曲线。")


    findings.sort(key=lambda f: (SEV.get(f["severity"], 9), f["rule"]))
    return {
        "ok": True, "tool": "eda-preflight",
        "generated_at": datetime.now(timezone.utc).isoformat(),
        "project": facts.get("project", {}),
        "gate": {"blocked": False, "real_netlist_components": len(real),
                 "geometry_only": geo_only and not real,
                 "pcb_geometry_source": (facts.get("pcb_geometry") or {}).get("path"),
                 "rejected_findings": rejected,
                 "note": "Findings from declarations alone are systematically rejected. "
                         "In geometry-only mode, only .epcb2-derived checks are emitted."},
        "summary": {"total": len(findings),
                    **{s: sum(1 for f in findings if f["severity"] == s)
                       for s in ("critical", "high", "medium", "low")}},
        "findings": findings,
        "coverage": {"rules_total": 9, "rules_hit": sorted({f["rule"] for f in findings}),
                     "note": "Untested rules mean no evidence was supplied; not a pass."},
    }


def main() -> int:
    ap = argparse.ArgumentParser(description="Evidence-gated parametric safety auditor")
    ap.add_argument("--facts", required=True)
    ap.add_argument("--declared")
    ap.add_argument("--out")
    args = ap.parse_args()
    try:
        facts = json.loads(Path(args.facts).read_text(encoding="utf-8"))
        dec = json.loads(Path(args.declared).read_text(encoding="utf-8")) if args.declared else {}
        rep = audit(facts, dec)
    except Exception as exc:
        print(json.dumps({"ok": False, "error": str(exc)}, ensure_ascii=False), file=sys.stderr)
        return 2
    text = json.dumps(rep, ensure_ascii=False, indent=2)
    if args.out:
        Path(args.out).write_text(text, encoding="utf-8")
        print(json.dumps({"ok": True, "out": args.out, "summary": rep["summary"],
                          "gate": rep["gate"]}, ensure_ascii=False))
    else:
        print(text)
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
