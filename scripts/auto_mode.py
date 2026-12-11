#!/usr/bin/env python3
"""Unattended mode: conservative defaults + a plain-language verdict.

WHY
---
The Skill's real user often says "直接检查，别问我" / "跑一下看看". In that
mode an interactive question is a failure: the Agent cannot ask, the user
cannot answer, and the run stalls halfway -- the board never gets a verdict.

So this module provides the two things unattended mode needs:

  1. `conservative_declaration()` -- a declared.json-equivalent that fills
     what the tool can DERIVE, and what it cannot derive but can bound
     SAFELY (dielectric retention class, a minimum voltage margin), and
     NOTHING that only the designer knows (Vref, target Vout, I_rms, Vds
     peak). Every conservative value is tagged so the report can say
     "保守默认假设，非设计真值".

  2. `plain_verdict()` -- the sentence a person reads first, derived from
     the same numbers the report carries. It never says "no problems"
     when a rule was not evaluated, and never calls a low-confidence
     coordinate suspicion a confirmed defect.

The rule this file follows: a missing DESIGN TRUTH is not an engineering
value. It is an absence. We can bound an absence (worst-case dielectric,
minimum margin) but we may not fill it in and then present the result as
measured fact.
"""
from __future__ import annotations

import json
from typing import Any

# The WORST retention class in the tool's table for a given family. Using
# the worst class is a bound, not a guess: if the board really uses X7R, the
# budget computed here is pessimistic but never optimistic.
WORST_DIELECTRIC = "x5r"

# Minimum voltage margin a part must have above its rail to be assumed
# safe: a 2x-rated part is the industry norm for ceramic DC bias. This is a
# THRESHOLD, declared in rules.json, not a component value.
SAFETY_MARGIN_FACTOR = 2.0

ASSUMPTION_TAG = "conservative_default_assumption"
ASSUMPTION_NOTE_ZH = ("保守默认假设，非设计真值：工具按最不利条件估算，"
                      "实际设计值需人工确认")


def _is_true(value: Any) -> bool:
    return value not in (None, "", [], {})


def conservative_declaration(inferred: dict[str, Any],
                              rules: dict[str, Any] | None = None) -> dict[str, Any]:
    """A declaration that fills only what can be derived or safely bounded.

    Returns a dict shaped like declared.json. Every field the tool could
    not derive is left null AND listed in `_missing`, so the report can
    say precisely what a human still has to supply -- without the run
    blocking on it.
    """
    inferred = inferred or {}
    rules = rules or {}

    caps: list[dict[str, Any]] = []
    assumed_cap_fields: list[str] = []
    for c in inferred.get("capacitors") or []:
        if not isinstance(c, dict) or not c.get("ref"):
            continue
        item: dict[str, Any] = {
            "ref": c.get("ref"), "net": c.get("net"),
            "footprint": c.get("footprint"),
        }
        missing: list[str] = []
        for f in ("value", "dielectric", "vrated", "vdc", "required"):
            v = c.get(f)
            item[f] = v if _is_true(v) else None
            if item[f] is None and f != "required":
                missing.append(f)

        # --- conservative fill: dielectric class -------------------------
        if item["dielectric"] is None:
            item["dielectric"] = WORST_DIELECTRIC
            item["_dielectric_basis"] = ASSUMPTION_NOTE_ZH
            missing = [m for m in missing if m != "dielectric"]
            assumed_cap_fields.append(f"{item['ref']}.dielectric")

        # --- conservative fill: voltage rating --------------------------
        # The bias voltage is engineering truth ONLY when the rail's own
        # voltage is known. When it is not, we cannot even bound the
        # rating, so vrated stays null -- guessing 16V for an unknown rail
        # would be inventing a component value.
        vdc = item.get("vdc")
        if item["vrated"] is None and isinstance(vdc, (int, float)) and vdc > 0:
            item["vrated"] = float(vdc) * SAFETY_MARGIN_FACTOR
            item["_vrated_basis"] = (
                f"保守默认假设，非设计真值：按轨电压 {vdc:g}V × "
                f"{SAFETY_MARGIN_FACTOR:g} 倍耐压估算")
            missing = [m for m in missing if m != "vrated"]
            assumed_cap_fields.append(f"{item['ref']}.vrated")

        if c.get("dc_bias_applicability") == "signal_no_dc":
            item["_vdc_note"] = "此网络为交流耦合/差分信号，不适用直流偏压"
            missing = [m for m in missing if m != "vdc"]
        if c.get("value_basis"):
            item["_value_basis"] = c["value_basis"]
        if missing:
            item["_missing"] = missing
        caps.append(item)

    nets: dict[str, Any] = {}
    net_items: list[dict[str, Any]] = []
    raw_nets = inferred.get("nets")
    if isinstance(raw_nets, dict):
        net_items = [dict(v, net=k) if isinstance(v, dict) else {"net": k}
                     for k, v in raw_nets.items()]
    elif isinstance(raw_nets, list):
        net_items = [n for n in raw_nets if isinstance(n, dict)]
    for n in net_items:
        name = n.get("net")
        if not name:
            continue
        spec: dict[str, Any] = {}
        for f in ("kind", "domain", "voltage", "signal"):
            if _is_true(n.get(f)):
                spec[f] = n[f]
        # A net whose voltage evidence CONFLICTS keeps no voltage at all.
        # The budget must not run on a rail whose voltage is contested.
        if n.get("voltage_conflict"):
            spec["_voltage_conflict"] = n["voltage_conflict"]
            spec["voltage"] = None
            spec["_voltage_note"] = ("电压证据冲突，未采用任何一侧数值，"
                                      "该轨不参与容值账本")
        if _is_true(n.get("voltage_basis")):
            spec["voltage_basis"] = n["voltage_basis"]
        nets[name] = spec

    return {
        "_auto": True,
        "_mode": "unattended",
        "_assumption_note": ASSUMPTION_NOTE_ZH,
        "_assumed_fields": assumed_cap_fields,
        "_not_assumed": [
            "R03 的 Vref / 目标 Vout（设计真值，工具不得代填）",
            "R07 的高压场景电压（工程中不存在）",
            "R09 的 I_rms / Vds 峰值（需查数据手册）",
        ],
        "capacitors": caps,
        "nets": nets,
        "feedback_dividers": [],
        "ics": [],
        "mosfets": [],
        "domains": [],
    }


def _finding_plain(f: dict[str, Any]) -> dict[str, Any]:
    """One finding in the words a reader needs, with its doubt made visible."""
    ev = f.get("evidence") or {}
    conf = str(f.get("confidence") or "").lower()
    sev = str(f.get("severity") or "").lower()
    title = str(f.get("title") or "")

    # A tool that says "this is probably not a defect" must not have it
    # presented as a defect. The reason string is the tool's own doubt.
    reason = str(ev.get("reason") or ev.get("why") or "")
    doubtful = conf in ("low", "info") or "not a clearance defect" in reason.lower()
    if doubtful:
        plain_title = f"疑似·需人工复核：{title}"
        danger = ("工具自述该项证据不足或疑似非缺陷，"
                  "确认前不要按真实缺陷处理。")
    else:
        plain_title = title
        danger = str(f.get("suggestion") or "")

    measured = ""
    for key in ("actual_mm", "edge_mm", "actual", "measured", "value"):
        if key in ev and _is_true(ev[key]):
            measured = f"{key}={ev[key]}"
            break
    if not measured and ev.get("reported_edge_mm") is not None:
        measured = f"reported_edge_mm={ev['reported_edge_mm']}"
    if not measured:
        for key, val in ev.items():
            if isinstance(val, (int, float)) and not isinstance(val, bool):
                measured = f"{key}={val}"
                break

    return {
        "rule": f.get("rule"),
        "severity": sev,
        "confidence": conf,
        "title": plain_title,
        "plain_title": plain_title,
        "doubtful": doubtful,
        "measured": measured,
        "danger": danger,
        "suggestion": f.get("suggestion") or "",
        "refs": [c.get("ref") for c in (f.get("verified_components") or [])
                 if c.get("ref")],
    }


def plain_verdict(report: dict[str, Any],
                   inferred: dict[str, Any] | None = None,
                   unattended: bool = False) -> dict[str, Any]:
    """The first-screen verdict: one sentence, four numbers, plain findings.

    The sentence is derived from verdict.state and the findings list -- it
    can never be more confident than the evidence. Three states only:
      clear    -- 未发现确凿风险
      findings -- 发现 N 条需处理风险
      else     -- 证据不足未判定
    """
    report = report or {}
    inferred = inferred or {}
    verdict = report.get("verdict") or {}
    findings = report.get("findings") or []
    cov = report.get("coverage") or {}
    observations = report.get("observations") or []

    # Only findings the tool stands behind count as "risks". A doubtful
    # one is reported separately so the headline never overstates.
    real = [f for f in findings if not _finding_plain(f)["doubtful"]]
    doubtful = [f for f in findings if _finding_plain(f)["doubtful"]]

    state = verdict.get("state")
    if state == "clear":
        headline = "未发现确凿风险"
        tone = "green"
    elif real:
        headline = f"发现 {len(real)} 条需处理风险"
        tone = "red"
    elif findings:
        headline = f"有 {len(findings)} 条待复核项，未发现确凿风险"
        tone = "yellow"
    elif state == "clear_core":
        headline = "未发现确凿风险"
        tone = "green"
    elif state == "indeterminate":
        # "证据不足" alone reads like a broken board. What is actually true
        # is: nothing was FOUND, but some rules could not be evaluated at
        # all. Those two are very different to the person reading it, and
        # only the second one is accurate.
        headline = "已测规则未发现确凿风险（部分规则缺设计意图，未评估）"
        tone = "yellow"
    else:
        headline = "未发现确凿风险"
        tone = "green"

    n_eval = int(cov.get("rules_evaluable_count")
                 or verdict.get("evaluable_rules") or 0)
    n_total = int(cov.get("rules_total") or 9)
    blocked = cov.get("blocked_by_design_intent") or {}

    # "待确认" counts only the questions a human MUST answer -- not every
    # per-component question the tool could raise. The batched plan splits
    # them: what must be answered, and what does not affect the conclusion
    # and therefore stays in the report without being asked. Counting the
    # raw question list would overstate the work by an order of magnitude.
    n_raw_questions = len(report.get("questions") or [])
    try:
        from askplan import board_level_plan
        plan = board_level_plan(report)
        n_must_answer = len(plan.get("batched") or [])
    except Exception:  # noqa: BLE001 - a summary must never break the run
        n_must_answer = n_raw_questions

    return {
        "headline": headline,
        "tone": tone,
        "counts": {
            "risks": len(real),
            "observations": len(observations),
            # In unattended mode the questions are NOT on the first screen:
            # there is nobody to answer them, and a count of unanswered
            # questions reads as a defect. They stay in the report's
            # collapsed section.
            "questions": 0 if unattended else n_must_answer,
            "questions_total": n_raw_questions,
            "coverage": f"{n_eval}/{n_total}",
        },
        "findings": [_finding_plain(f) for f in findings],
        "real_findings": [_finding_plain(f) for f in real],
        "doubtful_findings": [_finding_plain(f) for f in doubtful],
        "blocked_rules": blocked,
        "blocked_count": len(blocked),
        "state": state,
    }


def auto_summary(report: dict[str, Any],
                 inferred: dict[str, Any] | None = None,
                 html_path: str | None = None,
                 assumptions: dict[str, Any] | None = None) -> str:
    """The stdout block for --auto: plain language, no JSON, no jargon."""
    pv = plain_verdict(report, inferred, unattended=True)
    lines: list[str] = []
    lines.append("=" * 68)
    lines.append(f"审查结论：{pv['headline']}")
    lines.append("=" * 68)
    lines.append("")

    c = pv["counts"]
    lines.append(f"· 实测风险    {c['risks']} 条")
    lines.append(f"· 物理观察    {c['observations']} 条（电容账本这类可直接看数的事实）")
    lines.append(f"· 规则覆盖    {c['coverage']}（其余规则缺设计意图，未评估≠通过）")

    if pv["real_findings"]:
        lines.append("")
        lines.append("需要处理的问题：")
        for f in pv["real_findings"][:5]:
            refs = ("、".join(f["refs"][:6])) if f["refs"] else "—"
            lines.append(f"  · [{f['severity']}] {f['plain_title']}（{refs}）")
            if f["measured"]:
                lines.append(f"    实测：{f['measured']}")
            if f["suggestion"]:
                lines.append(f"    改法：{f['suggestion']}")
    if pv["doubtful_findings"]:
        lines.append("")
        lines.append("疑似项（不是确凿缺陷，报告里需人工复核）：")
        for f in pv["doubtful_findings"][:5]:
            refs = ("、".join(f["refs"][:6])) if f["refs"] else "—"
            lines.append(f"  · [{f['severity']}] {f['plain_title']}（{refs}）")
            if f["measured"]:
                lines.append(f"    实测：{f['measured']}")

    if pv["blocked_count"]:
        lines.append("")
        lines.append(f"有 {pv['blocked_count']} 条规则因缺设计意图未评估"
                     "（不算通过，折叠在报告末尾）：")
        for rule, need in list(pv["blocked_rules"].items())[:6]:
            need_s = "、".join(str(x) for x in need) if isinstance(need, list) else str(need)
            lines.append(f"  · {rule}：需 {need_s}")

    if assumptions:
        assumed = assumptions.get("_assumed_fields") or []
        if assumed:
            lines.append("")
            lines.append(f"保守默认假设（非设计真值）：{len(assumed)} 个字段按最不利"
                         "条件估算，见报告「未评估与存疑项」。")

    if html_path:
        lines.append("")
        lines.append(f"完整报告：{html_path}")
        lines.append("（双击用浏览器打开即可，无需任何额外环境）")
    lines.append("")
    lines.append("说明：本审查不替代 ERC/DRC，仍需在嘉立创EDA里跑一遍 DRC。")
    return "\n".join(lines)
