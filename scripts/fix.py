#!/usr/bin/env python3
"""Turn findings into an executable change list, then re-check the board.

    python fix.py --report report.json --facts facts.json --inferred inferred.json
                  [--declared declared.json] [--out fixes.json] [--apply]

WHY
---
"6 issues found" is only half a report. The other half is "here is exactly
what to change, and it is now 0 issues". This script does both:

  * `--suggest` (default) writes a change list: for every finding, the
    current value, the target value, the arithmetic that produced it, and
    the action to take.
  * `--apply` then feeds those target values back into the audit and re-runs
    it, so the result states how many issues REMAIN after the change.

WHAT --apply DOES AND DOES NOT DO
---------------------------------
It re-audits the board with the corrected PARAMETERS (a higher rated
voltage, a corrected divider ratio, an added decoupling capacitor, ...).
It does NOT edit the EasyEDA project: moving copper or swapping a part is a
decision for the person who owns the board, and a tool that silently
rewrote somebody's schematic would be worse than useless. The output says
plainly which findings can be cleared by changing a parameter and which
need the board itself changed, and it shows the remaining count for both.

Usage:
    python fix.py --report r.json --facts f.json --inferred i.json --apply
"""
from __future__ import annotations

import argparse
import json
import sys
from pathlib import Path
from typing import Any

sys.path.insert(0, str(Path(__file__).resolve().parent))
import rules  # noqa: E402
from audit import audit  # noqa: E402

STD_VOLTAGES = [6.3, 10, 16, 25, 35, 50, 63, 100]


def next_std_voltage(v: float) -> float:
    for s in STD_VOLTAGES:
        if s >= v - 1e-9:
            return s
    return round(v, 1)


def retention(dielectric: str, ratio: float) -> float:
    """The same conservative retention curve the rule uses.

    Read from the active rule set, so a company file that changes the
    derating table changes the suggested fix to exactly the same curve.
    """
    table = rules.retention_table(dielectric)
    if not table:
        return 1.0
    for k in sorted(table):
        if ratio <= k + 1e-9:
            return table[k]
    return max(table.values())


def best_cap_fix(cn: float | None, req: float | None, vdc: float | None,
                 dielectric: str | None) -> tuple[str | None, float | None, str]:
    """Pick (dielectric, rated voltage) that keeps the effective capacitance.

    Raising the voltage alone does not rescue a Y5V part: at 80 % bias Y5V
    keeps 8 % of its capacitance no matter what. So the dielectric is chosen
    first and the voltage second, and the answer is the SMALLEST standard
    rating that works.
    """
    if not cn or not req or not vdc:
        return None, None, ""
    need_ratio = req / cn
    order: list[str] = []
    die = (dielectric or "").upper()
    if die in ("Y5V", "Y5U", ""):
        order = ["X7R", "X5R", "C0G"]
    elif die in ("X5R",):
        order = ["X7R", "X5R"]
    else:
        order = [die]
    for d in order:
        if not rules.retention_table(d):
            continue
        for v in STD_VOLTAGES:
            if v <= vdc:
                continue
            r = vdc / v
            if cn * retention(d, r) >= req:
                return d, v, (f"介质 {d}、耐压 {v} V 时偏压比 {r:.2f}，"
                              f"有效容值 {cn * retention(d, r):.3g} F ≥ 目标 {req:.3g} F")
    return None, None, ""


def cap_f(s: Any) -> float | None:
    """Capacitance in farads. Accepts a number or a written value."""
    if s is None:
        return None
    if isinstance(s, (int, float)):
        return float(s)
    text = str(s).strip().replace("μ", "u").replace("µ", "u")
    import re
    m = re.match(r"^([0-9.]+)\s*([pnumu]?)f?$", text, re.I)
    if m:
        return float(m.group(1)) * {"": 1, "p": 1e-12, "n": 1e-9, "u": 1e-6, "m": 1e-3}[
            m.group(2).lower()]
    return None


def build_fixes(report: dict[str, Any], inferred: dict[str, Any],
                declared: dict[str, Any] | None = None) -> list[dict[str, Any]]:
    """One actionable change per finding."""
    fixes: list[dict[str, Any]] = []
    declared = declared or {}
    # A capacitor's parameters may live in the declaration OR in the inferred
    # block; look in both so the "current value" shown is the real one.
    caps_by_ref: dict[str, dict[str, Any]] = {}
    for c in (declared.get("capacitors") or []) + (inferred.get("capacitors") or []):
        caps_by_ref.setdefault(c.get("ref"), {}).update({k: v for k, v in c.items() if v is not None})
    nets_by_name = {n["net"]: n for n in (inferred.get("nets") or [])}
    for net_name, spec in (declared.get("nets") or {}).items():
        if isinstance(spec, dict):
            nets_by_name.setdefault(net_name, {}).update(
                {k: v for k, v in spec.items() if v is not None})

    for f in report.get("findings") or []:
        rule = f.get("rule")
        ev = f.get("evidence") or {}
        refs = [c.get("ref") for c in (f.get("verified_components") or [])]
        if not refs:
            for r in (f.get("verified_components") or []):
                refs.append(r.get("ref"))
        fix: dict[str, Any] = {
            "rule": rule,
            "severity": f.get("severity"),
            "title": f.get("title"),
            "refs": sorted(set(x for x in refs if x)),
            "source_finding": f.get("title"),
        }

        if rule == "R01":
            ref = refs[0] if refs else ""
            cap = caps_by_ref.get(ref) or {}
            vdc = ev.get("Vdc")
            vr = ev.get("Vrated")
            die = str(ev.get("dielectric") or cap.get("dielectric") or "").upper()
            cn = cap_f(ev.get("C_nom")) or cap_f(cap.get("value"))
            req = cap_f(ev.get("C_required"))
            new_die, new_v, why = best_cap_fix(cn, req, vdc, die)
            if not new_v:
                new_v = next_std_voltage(float(vdc) * 2.0) if vdc else None
                new_die = die
                why = (f"把偏压比压到 ≤0.5：Vrated ≥ {float(vdc) * 2.0:.1f} V "
                       f"→ 取标准档 {new_v} V")
            fix["action"] = (f"把 {ref} 换成 {cap.get('value') or ''} / "
                             f"{new_die} / {new_v} V")
            fix["current"] = {"vrated": vr, "dielectric": die, "value": cap.get("value")}
            fix["target"] = {"vrated": new_v, "dielectric": new_die}
            fix["arithmetic"] = why
            fix["also_consider"] = ("介质为 Y5V 时只提耐压没有意义：Y5V 在 80% 偏压下"
                                     "有效容值只剩 8%，必须换介质")
            fix["apply_kind"] = "parameter"
            fix["apply_target"] = {"kind": "cap_vrated", "ref": ref, "vrated": new_v,
                                    "dielectric": new_die}

        elif rule == "R02":
            ref = refs[0] if refs else ""
            cap = caps_by_ref.get(ref) or {}
            need = ev.get("Vrequired")
            target_v = next_std_voltage(float(need)) if need else None
            fix["action"] = f"把 {ref} 的额定电压从 {ev.get('Vrated')} V 提到 {target_v} V"
            fix["current"] = {"vrated": ev.get("Vrated"), "net": cap.get("net")}
            fix["target"] = {"vrated": target_v}
            fix["arithmetic"] = (f"稳态 {ev.get('Vsteady')} V × 浪涌系数 "
                                 f"{ev.get('K_surge')} = {need} V → 取标准档 {target_v} V")
            fix["apply_kind"] = "parameter"
            fix["apply_target"] = {"kind": "cap_vrated", "ref": ref, "vrated": target_v}

        elif rule == "R03":
            vref = ev.get("Vref")
            tgt = ev.get("Vout_target")
            rt = ev.get("Rtop")
            rb = ev.get("Rbottom")
            new_rb = None
            if vref and tgt and rt:
                new_rb = round(float(rt) * float(vref) / (float(tgt) - float(vref)), 1)
            fix["action"] = (f"调整分压比：Rbottom 由 {rb} Ω 改为 {new_rb} Ω"
                             if new_rb else "调整反馈分压比")
            fix["current"] = {"Rtop": rt, "Rbottom": rb, "vout_calc": ev.get("Vout_calc"),
                              "vout_target": tgt, "vref": vref}
            fix["target"] = {"Rbottom": new_rb}
            fix["arithmetic"] = (f"Rbottom = Rtop × Vref / (Vout_target − Vref) = "
                                 f"{rt} × {vref} / ({tgt} − {vref}) = {new_rb} Ω")
            fix["also_consider"] = (f"当前分压功耗 P = {ev.get('P_each')} W，"
                                     f"额定 {ev.get('P_rated')} W")
            fix["apply_kind"] = "parameter"
            fix["apply_target"] = {"kind": "divider", "rbottom": new_rb,
                                    "vout_target": tgt}

        elif rule == "R04":
            ic = refs[0] if refs else ""
            issues = ev.get("issues") or []
            power_net = ev.get("power_net")
            fix["action"] = f"给 {ic} 的 {power_net} 就近补 100nF / X7R / ≥10V 去耦电容"
            fix["current"] = {"issues": issues, "caps": ev.get("caps")}
            fix["target"] = {"add_cap": {"ref": "C_NEW", "value": "100nF",
                                         "dielectric": "X7R", "vrated": 16,
                                         "net": power_net, "near": ic}}
            fix["arithmetic"] = ("去耦判据：每个电源脚都要有 ≤3mm 的高频去耦"
                                 f"（现有 {ev.get('caps')}）")
            fix["apply_kind"] = "parameter"
            fix["apply_target"] = {"kind": "add_decoupling", "ic": ic,
                                    "power_net": power_net}

        elif rule == "R05":
            net = ev.get("net")
            spec = nets_by_name.get(net) or {}
            rail = "3V3"
            fix["action"] = f"在 {net} 与 {rail} 之间补 4.7k 上拉电阻"
            fix["current"] = {"net": net, "pull": spec.get("pull")}
            fix["target"] = {"pull": {"type": "pullup", "value": "4.7k", "to_net": rail}}
            fix["arithmetic"] = ("I2C 上拉常规取值 4.7k（1k~10k 均可，"
                                 "按总线电容与速率选）")
            fix["apply_kind"] = "parameter"
            fix["apply_target"] = {"kind": "add_pullup", "net": net, "to_net": rail}

        elif rule == "R06":
            fix["action"] = (f"确认 {ev.get('domain_a')} 与 {ev.get('domain_b')} 的连接意图："
                             "若是有意的隔离，改为 0Ω/磁珠并在 BOM 标注；"
                             "若是误连则拆开")
            fix["current"] = ev
            fix["target"] = {"document_link": True}
            fix["arithmetic"] = "跨域串联元件必须有 BOM 标注，DRC 不会替你记意图"
            fix["apply_kind"] = "declaration"
            fix["apply_target"] = {"kind": "allow_domain_link"}

        elif rule == "R07":
            actual = ev.get("actual_mm")
            required = ev.get("required_mm")
            basis = str(ev.get("measurement_basis") or "")
            measured = basis.startswith("measured_")
            delta = round(float(required) - float(actual), 3) if actual and required else None
            # Say where the number came from. A hand-entered clearance is a
            # DECLARATION, not a measurement -- calling it "实测" in the
            # user-facing change list destroys the evidence chain.
            val_label = (f"实测 {actual} mm（铜箔边缘对边缘，来自 .epcb2）" if measured
                         else f"声明值 {actual} mm（未做几何测量，basis={basis or '未提供'}）")
            fix["action"] = (f"把 {ev.get('net_hv')} 的铜箔相对 {ev.get('net_lv')} "
                             f"再拉开 {delta} mm（{val_label}，要求 ≥ {required} mm）")
            fix["current"] = {"actual_mm": actual, "required_mm": required,
                              "basis": basis or None,
                              "value_kind": "measured" if measured else "declared"}
            fix["target"] = {"actual_mm": required}
            fix["arithmetic"] = (f"{val_label}，安规要求 {required} mm，差 {delta} mm")
            if not measured:
                fix["also_consider"] = (
                    "该数值目前来自声明，工具无法从 .epcb2 验证。要得到可回查的实测值，"
                    "需保证这两个网络在工程里都有真实铜箔，并重新运行审查。")
            fix["apply_kind"] = "board"      # 几何，参数改不了
            fix["apply_target"] = {"kind": "move_copper"}

        elif rule == "R08":
            fix["action"] = "把网表式画法改成真实连线（减少网络标签、补画导线）"
            fix["current"] = ev
            fix["target"] = {"wire_per_component": "≥ 0.5"}
            fix["arithmetic"] = ("每器件标签数 >3 且导线数/器件 <0.5，"
                                 "机器能连、人无法审核")
            fix["apply_kind"] = "board"
            fix["apply_target"] = {"kind": "redraw_schematic"}

        elif rule == "R09":
            fix["action"] = (f"按 SOA 重选 {refs[0] if refs else ''}："
                             "提高封装耗散能力或改用更低 Rds(on) 的型号")
            fix["current"] = ev
            fix["target"] = {"P_max": ev.get("P_max")}
            fix["arithmetic"] = (f"P_cond = {ev.get('P_cond')} W，"
                                 f"封装上限 {ev.get('P_max')} W（{ev.get('P_max_basis')}）")
            fix["apply_kind"] = "board"
            fix["apply_target"] = {"kind": "reselect_mosfet"}

        else:
            fix["action"] = f.get("suggestion") or "按规则建议处理"
            fix["current"] = ev
            fix["arithmetic"] = ""
            fix["apply_kind"] = "manual"
            fix["apply_target"] = {}

        fixes.append(fix)
    return fixes


def apply_fixes(inferred: dict[str, Any], declared: dict[str, Any],
                fixes: list[dict[str, Any]]) -> tuple[dict[str, Any], dict[str, Any], list[str]]:
    """Apply the parameter-level fixes to the inferred / declared data."""
    inf = json.loads(json.dumps(inferred))
    dec = json.loads(json.dumps(declared))
    applied: list[str] = []

    caps = {c["ref"]: c for c in (inf.get("capacitors") or [])}
    nets = {n["net"]: n for n in (inf.get("nets") or [])}
    ics = {i["ref"]: i for i in (inf.get("ics") or [])}

    for fx in fixes:
        t = fx.get("apply_target") or {}
        kind = t.get("kind")
        if kind == "cap_vrated":
            # A capacitor's parameters can come from the declaration OR from
            # the inferred block. The declaration wins in the merge, so a fix
            # has to touch the source that actually supplied the value --
            # otherwise the re-check would silently keep the old value.
            touched = False
            for source in (dec.get("capacitors") or [], inf.get("capacitors") or []):
                for cap in source:
                    if cap.get("ref") != t.get("ref"):
                        continue
                    cap["vrated"] = t.get("vrated")
                    if t.get("dielectric"):
                        cap["dielectric"] = t["dielectric"]
                    cap["_fixed_by"] = "eda-preflight --apply"
                    touched = True
            if touched:
                extra = f"（介质改为 {t['dielectric']}）" if t.get("dielectric") else ""
                applied.append(f"{t.get('ref')} 耐压改为 {t.get('vrated')} V{extra}")
        elif kind == "divider":
            for fb in (inf.get("feedback_dividers") or []):
                fb["rbottom"] = t.get("rbottom")
                fb["vout_target"] = t.get("vout_target")
                fb["vref"] = fb.get("vref") or 1.25
                fb["rtop"] = fb.get("rtop") or 10000
                fb["package"] = fb.get("package") or "0603"
                applied.append(f"{fb.get('ic')} 分压电阻改为 {t.get('rbottom')} Ω")
        elif kind == "add_decoupling":
            ic = ics.get(t.get("ic"))
            power_net = t.get("power_net")
            if ic and power_net:
                new_ref = "C_FIX"
                inf.setdefault("capacitors", []).append({
                    "ref": new_ref, "net": power_net, "role": "capacitor",
                    "value": "100nF", "value_f": 1e-7,
                    "dielectric": "X7R", "vrated": 16, "vdc": 3.3,
                    "source": "<applied-fix>",
                })
                if power_net in nets:
                    nets[power_net].setdefault("members", []).append(new_ref)
                applied.append(f"{t.get('ic')} 补 {new_ref} 100nF 去耦")
        elif kind == "add_pullup":
            net = nets.get(t.get("net"))
            if net is not None:
                net["pull"] = {"type": "pullup", "value": "4.7k",
                               "to_net": t.get("to_net"),
                               "basis": "applied fix"}
                applied.append(f"{t.get('net')} 补 4.7k 上拉")
        elif kind == "allow_domain_link":
            for d in (inf.get("domains") or []):
                d["allowed_direct"] = True
                d["via_documented"] = True
            applied.append("跨域连接已在 BOM 标注")
    return inf, dec, applied


def _human_current(fix: dict[str, Any]) -> str:
    """The 'now' column, written for a person instead of for a parser.

    The markdown change list is read by engineers; a raw JSON blob in a
    table cell ("{"actual_mm": 1.27, "required_mm": 2.0, ...}") is a
    format for machines. The machine-readable version stays in fixes.json
    untouched -- this is only the human-facing rendering.
    """
    rule = fix.get("rule")
    cur = fix.get("current") or {}
    if rule == "R07":
        actual = cur.get("actual_mm")
        req = cur.get("required_mm")
        kind = "实测" if cur.get("value_kind") == "measured" else "声明值"
        if actual is None:
            return "—"
        # The action column already spells out the gap and the basis, so
        # the "now" column stays short: what it is, and how it was got.
        out = f"{actual} mm（{kind}）"
        if req is not None:
            out += f"，要求 ≥ {req} mm"
        return out
    if rule == "R01":
        bits = [f"耐压 {cur.get('vrated')} V" if cur.get("vrated") else "",
                f"介质 {cur.get('dielectric')}" if cur.get("dielectric") else "",
                f"容值 {cur.get('value')}" if cur.get("value") else ""]
        return "、".join(b for b in bits if b) or "—"
    if rule == "R02":
        bits = [f"耐压 {cur.get('vrated')} V" if cur.get("vrated") else "",
                f"网络 {cur.get('net')}" if cur.get("net") else ""]
        return "、".join(b for b in bits if b) or "—"
    if rule == "R03":
        bits = [f"Rtop {cur.get('Rtop')} Ω" if cur.get("Rtop") else "",
                f"Rbottom {cur.get('Rbottom')} Ω" if cur.get("Rbottom") else "",
                f"实测输出 {cur.get('vout_calc')} V" if cur.get("vout_calc") else "",
                f"目标 {cur.get('vout_target')} V" if cur.get("vout_target") else ""]
        return "、".join(b for b in bits if b) or "—"
    if rule == "R04":
        issues = cur.get("issues")
        if isinstance(issues, list) and issues:
            return "、".join(str(x) for x in issues)
        return f"现有去耦 {cur.get('caps')}" if cur.get("caps") is not None else "—"
    if rule == "R05":
        pull = cur.get("pull")
        if isinstance(pull, dict):
            return f"{pull.get('value')} 上拉到 {pull.get('to_net')}"
        return f"网络 {cur.get('net')} 无上拉" if cur.get("net") else "—"
    if rule == "R09":
        bits = [f"耗散 {cur.get('P_cond')} W" if cur.get("P_cond") is not None else "",
                f"封装上限 {cur.get('P_max')} W" if cur.get("P_max") is not None else ""]
        return "、".join(b for b in bits if b) or "—"
    if rule == "R08":
        bits = [f"标签/器件 {cur.get('labels_per_part')}" if cur.get("labels_per_part") else "",
                f"导线/器件 {cur.get('wires_per_part')}" if cur.get("wires_per_part") else ""]
        return "、".join(b for b in bits if b) or "—"
    if rule == "R06":
        bits = [f"{cur.get('domain_a')} ↔ {cur.get('domain_b')}" if cur.get("domain_a") else "",
                f"经 {cur.get('via')}" if cur.get("via") else ""]
        return "、".join(b for b in bits if b) or "—"
    return "、".join(f"{k}={v}" for k, v in cur.items() if v is not None) or "—"


def _human_target(fix: dict[str, Any]) -> str:
    """The 'target' column, written for a person instead of for a parser."""
    rule = fix.get("rule")
    tgt = fix.get("target") or {}
    if rule == "R07":
        v = tgt.get("actual_mm")
        return f"≥ {v} mm" if v is not None else "—"
    if rule == "R01":
        bits = [f"耐压 {tgt.get('vrated')} V" if tgt.get("vrated") else "",
                f"介质 {tgt.get('dielectric')}" if tgt.get("dielectric") else ""]
        return "、".join(b for b in bits if b) or "—"
    if rule == "R02":
        return f"耐压 {tgt.get('vrated')} V" if tgt.get("vrated") else "—"
    if rule == "R03":
        return f"Rbottom {tgt.get('Rbottom')} Ω" if tgt.get("Rbottom") else "—"
    if rule == "R04":
        cap = tgt.get("add_cap") or {}
        bits = [f"新增 {cap.get('value')}" if cap.get("value") else "",
                f"{cap.get('dielectric')}" if cap.get("dielectric") else "",
                f"≥{cap.get('vrated')} V" if cap.get("vrated") else "",
                f"靠近 {cap.get('near')}" if cap.get("near") else ""]
        return "、".join(b for b in bits if b) or "—"
    if rule == "R05":
        pull = tgt.get("pull") or {}
        bits = [f"{pull.get('value')} 上拉" if pull.get("value") else "",
                f"到 {pull.get('to_net')}" if pull.get("to_net") else ""]
        return "、".join(b for b in bits if b) or "—"
    if rule == "R06":
        return "在 BOM 标注连接意图" if tgt.get("document_link") else "—"
    if rule == "R09":
        return f"P_max ≥ {tgt.get('P_max')} W" if tgt.get("P_max") is not None else "—"
    if rule == "R08":
        v = tgt.get("wire_per_component")
        return f"导线/器件 {v}" if v else "—"
    return "、".join(f"{k}={v}" for k, v in tgt.items() if v is not None) or "—"


def to_markdown(fixes: list[dict[str, Any]], remaining: dict[str, Any] | None,
                applied: list[str]) -> str:
    lines = ["# 改版清单（eda-preflight · 可执行）", ""]
    if not fixes:
        lines.append("本次审查没有需要改的项。")
        return "\n".join(lines)
    lines.append("| 规则 | 器件 | 现状 | 目标 | 动作 |")
    lines.append("|---|---|---|---|---|")
    for f in fixes:
        cur = _human_current(f)
        tgt = _human_target(f)
        lines.append(f"| {f.get('rule')} | {', '.join(f.get('refs') or []) or '—'} "
                     f"| {cur} | {tgt} | {f.get('action')} |")
    lines.append("")
    lines.append("> 机器可读的完整字段（含依据、证据）见同名 fixes.json。")
    lines.append("")
    for f in fixes:
        lines.append(f"## {f.get('rule')} · {f.get('title')}")
        lines.append(f"- 动作：{f.get('action')}")
        if f.get("arithmetic"):
            lines.append(f"- 依据：{f.get('arithmetic')}")
        if f.get("also_consider"):
            lines.append(f"- 另需考虑：{f.get('also_consider')}")
        lines.append(f"- 能否只改参数消除：{'可以' if f.get('apply_kind') == 'parameter' else '需要改板'}")
        lines.append("")
    if applied:
        lines.append("## 已应用到参数并复验")
        for a in applied:
            lines.append(f"- {a}")
        lines.append("")
    if remaining is not None:
        total = (remaining.get("summary") or {}).get("total", 0)
        lines.append(f"## 复验结果：改参数后仍剩 **{total}** 条")
        if total:
            for f in (remaining.get("findings") or []):
                lines.append(f"- {f.get('rule')} · {f.get('title')} "
                             f"→ {f.get('suggestion')}")
        else:
            lines.append("全部清零。")
    return "\n".join(lines)


def main() -> int:
    ap = argparse.ArgumentParser(description="Suggest fixes and re-check the board")
    ap.add_argument("--report", required=True)
    ap.add_argument("--facts", required=True)
    ap.add_argument("--inferred")
    ap.add_argument("--declared")
    ap.add_argument("--out", default="fixes.json")
    ap.add_argument("--md", default=None, help="also write a markdown change list")
    ap.add_argument("--apply", action="store_true",
                    help="apply the parameter-level fixes and re-audit")
    ap.add_argument("--rules", help="Optional company rule set (JSON); must be the "
                                    "same file the audit used")
    args = ap.parse_args()

    if args.rules:
        try:
            rules.apply_rules(args.rules)
        except (OSError, ValueError) as exc:
            print(json.dumps({"ok": False, "error": str(exc)}, ensure_ascii=False),
                  file=sys.stderr)
            return 2

    report = json.loads(Path(args.report).read_text(encoding="utf-8"))
    facts = json.loads(Path(args.facts).read_text(encoding="utf-8"))
    inferred = (json.loads(Path(args.inferred).read_text(encoding="utf-8"))
                if args.inferred and Path(args.inferred).exists() else {})
    declared = (json.loads(Path(args.declared).read_text(encoding="utf-8"))
                if args.declared and Path(args.declared).exists() else {})

    fixes = build_fixes(report, inferred, declared)
    applied: list[str] = []
    remaining = None
    if args.apply:
        inf2, dec2, applied = apply_fixes(inferred, declared, fixes)
        remaining = audit(facts, dec2, inf2)

    payload = {
        "ok": True,
        "fixes": fixes,
        "applied": applied,
        "before": (report.get("summary") or {}).get("total"),
        "after": (remaining.get("summary") or {}).get("total") if remaining else None,
        "remaining_findings": remaining.get("findings") if remaining else None,
        "board_edits_needed": [f["rule"] for f in fixes if f.get("apply_kind") == "board"],
        "principle": "Parameter-level fixes are applied and the board is re-audited. "
                     "Findings that need the board itself changed (copper, footprint, "
                     "schematic style) are listed and NOT counted as fixed.",
    }
    Path(args.out).write_text(json.dumps(payload, ensure_ascii=False, indent=2),
                              encoding="utf-8")
    if args.md:
        Path(args.md).write_text(to_markdown(fixes, remaining, applied), encoding="utf-8")
    print(json.dumps({"ok": True, "out": args.out, "fixes": len(fixes),
                      "before": payload["before"], "after": payload["after"],
                      "board_edits_needed": payload["board_edits_needed"]},
                     ensure_ascii=False, indent=2))
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
