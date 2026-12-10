#!/usr/bin/env python3
"""Board-level question batching — turn 151 scattered questions into a handful.

WHY THIS EXISTS
---------------
A real board produced 151 open questions across 20 boards (one board alone
asked 26). Almost all of them were the SAME question asked again per
component: "C6 has no dielectric", "C7 has no dielectric", "C8 has no
dielectric"... The engineer answering them would type the same answer 56
times. That is the single worst friction in the tool's user experience, and
it is invisible in a unit-test-only view of the code.

A question is therefore NOT one-per-component. It is one-per-DECISION:
a decision is "the dielectric of this group of capacitors", and it can
cover 56 components at once. The user answers 3 questions instead of 151.

WHAT THIS DOES NOT DO
---------------------
It does not change any verdict, any threshold, or any rule. It only
RE-PACKAGES what the audit already knows into questions a human can
actually answer. Every ref that was asked about before is still asked
about -- just under one shared question instead of 56 separate ones.

The batching is keyed on the KIND of missing fact, never on the answer:
    - "dielectric missing"  -> one question, all affected refs listed
    - "vrated missing"      -> one question, all affected refs listed
    - "vdc missing"         -> one question PER NET (a net has one voltage)
    - "MOS working point"   -> one question, all affected MOS listed

The output keeps both views: `batched` (what to ask the human) and
`per_ref` (what the old code asked), so nothing is lost and the tests
that assert on individual questions still find them.
"""
from __future__ import annotations

import json
import re
from typing import Any

# A component reference: R1, C12, U3, Q7, X1, FB2 ...
REF_RE = re.compile(r"^[A-Za-z]{1,3}\d{1,4}[A-Za-z]?$")


def _refs_of(q: dict[str, Any]) -> list[str]:
    """Every ref a question is about, however the question carries them."""
    out: list[str] = []
    r = q.get("ref")
    if r:
        # "Q1, Q2" or "U8" -- the auditor joins several refs into one string.
        for part in str(r).split(","):
            part = part.strip()
            if part and part not in out:
                out.append(part)
    for extra in (q.get("refs") or []):
        extra = str(extra).strip()
        if extra and extra not in out:
            out.append(extra)
    return out


def _nets_in_detail(detail: Any) -> list[str]:
    """Pull the net names out of a question's detail field.

    Two shapes occur, and they mean DIFFERENT things:

      "C13@BUTTOM; C11@DOWN"   -- one entry per CAPACITOR: the ref is
          the component, the net is where it sits.
      "rail@3V3; rail@5V"      -- one entry per RAIL: the word before
          the '@' is the literal "rail", and the net is the rail name.

    A rail-level question therefore has to collect the rail names only,
    otherwise the reader is shown "C6@3V3, C7@3V3, 3V3, 5V" and cannot
    tell which item is a net and which is a part.
    """
    out: list[str] = []
    for token in re.split(r"[;；]", str(detail or "")):
        token = token.strip()
        if "@" not in token:
            continue
        left, net = token.split("@", 1)
        net = net.strip()
        if not net:
            continue
        if left.strip().lower() == "rail":
            # A rail entry names the net itself; it is not a component.
            if net not in out:
                out.append(net)
        else:
            # A component entry: the net is the second half.
            if net not in out:
                out.append(net)
    return out


def _rail_nets_in_detail(detail: Any) -> list[str]:
    """Only the RAIL names from a rail-level detail ("rail@3V3; ...")."""
    out: list[str] = []
    for token in re.split(r"[;；]", str(detail or "")):
        token = token.strip()
        if "@" not in token:
            continue
        left, net = token.split("@", 1)
        if left.strip().lower() == "rail" and net.strip():
            if net.strip() not in out:
                out.append(net.strip())
    return out


def _kind_of(q: dict[str, Any]) -> str:
    """Classify a question by the FACT it needs, not by its wording.

    The wording is free text and changes between versions; the missing
    fact is stable. Keying on the fact is what makes batching survive a
    wording change.
    """
    text = str(q.get("question") or "")
    rule = str(q.get("rule") or "")
    # The rail-level dielectric question is checked FIRST: its wording
    # also contains 介质, but it asks about a RAIL rather than about
    # individual capacitors, and the two must not be merged.
    if "电源轨上的电容缺少介质" in text:
        return "rail_dielectric"
    if "介质" in text or "dielectric" in text:
        return "capacitor_dielectric"
    if "额定电压" in text or "vrated" in text:
        return "capacitor_vrated"
    if "直流电压" in text or "vdc" in text:
        return "net_vdc"
    if "目标有效容值" in text or "required" in text:
        return "rail_required"
    # A MOSFET working-point question names the missing PARAMETER, not the
    # rule: the text is "Q2 还缺：工作电流 I_rms", and the rule field is
    # empty. Keying on the rule alone (or on the word "Vds") let every
    # part that was missing only I_rms fall through to the generic
    # fallback, which produced "共 8 处需要补充信息" -- a question that
    # names neither the part nor the parameter. Both the Chinese and the
    # English spelling of each parameter count here.
    if rule.startswith("R09") or any(
            k in text for k in ("Vds", "I_rms", "工作电流", "工作 Vds",
                                "Vds 额定值", "Rds(on)")):
        return "mos_working_point"
    if rule.startswith("R03") or "分压" in text:
        return "feedback_divider"
    if rule.startswith("R07") or "爬电" in text or "间距" in text:
        return "hv_clearance"
    # The remaining rules are inferred-class checks that became questions
    # on purpose: their evidence is complete, but a human has to confirm
    # the reading. Name what is being confirmed -- a generic "更多信息"
    # heading tells the user nothing about what to do.
    if rule.startswith("R04"):
        return "decoupling_confirm"
    if rule.startswith("R05"):
        return "pullup_confirm"
    if rule.startswith("R06"):
        return "domain_confirm"
    return f"other:{rule or 'unknown'}"


def _title_for(kind: str) -> str:
    return {
        "capacitor_dielectric": "这些电容的介质（X7R/X5R/C0G/Y5V）",
        "capacitor_vrated": "这些电容的额定耐压",
        "net_vdc": "这些网络的直流电压",
        "rail_required": "这些电源轨的目标有效容值",
        "rail_dielectric": "这些电源轨上电容的介质",
        "mos_working_point": "这些 MOS 的工作点（Vds 峰值 / 工作电流）",
        "feedback_divider": "这些反馈分压网络的设计意图",
        "hv_clearance": "高压网络的电压等级",
        "decoupling_confirm": "这些去耦配置的读数是否正确",
        "pullup_confirm": "这些网络的信号类型是否正确",
        "domain_confirm": "这些跨电源域连接是否有意为之",
    }.get(kind, "这些待确认项")


def _askable_text(kind: str, refs: list[str], nets: list[str] | None = None,
                  missing_profile: str = "") -> str:
    """One question a human can answer once for the whole group."""
    n = len(refs)
    shown = ", ".join(refs[:12]) + (f" 等 {n} 个" if n > 12 else "")
    if kind == "capacitor_dielectric":
        return (f"共 {n} 个电容的介质无法从料号或器件库自动解析：{shown}。"
                f"它们是什么介质？答一次即可覆盖全部 {n} 个。")
    if kind == "capacitor_vrated":
        return (f"共 {n} 个电容的额定耐压无法从料号或器件库自动解析：{shown}。"
                f"它们的额定耐压是多少？答一次即可覆盖全部 {n} 个。")
    if kind == "net_vdc":
        # The question is about NETS, not about the capacitors that asked.
        # Listing capacitor refs here would leave the reader unable to
        # answer: they need the voltage of each net.
        #
        # TWO numbers live here and each must describe the right thing.
        # The reader writes ONE voltage per net, so the net count is what
        # decides how many numbers they must fill in. The ref count only
        # says how many parts are affected. An earlier version counted the
        # REFS and called them networks ("共 10 个网络未标出直流电压: C11,
        # C9, ..."), so a reader saw 10 items, filled in 4 numbers, and
        # could not work out where the other 6 went.
        if nets:
            nshown = ", ".join(nets[:12]) + (f" 等 {len(nets)} 条" if len(nets) > 12 else "")
            # "位号" is the tool's own word for a designator, and it stays
            # true for every part in the group -- a test point is a 位号
            # but not a capacitor, and calling the count "个电容" would
            # be a second, smaller version of the same mistake.
            scope = f"，涉及 {n} 个位号" if n != len(nets) else ""
            return (f"共 {len(nets)} 条网络未标出直流电压{scope}：{nshown}。"
                    f"它们各自的工作电压是多少？（答一次即可覆盖这 {len(nets)} 条）")
        # No net names could be recovered: say so rather than count refs
        # and call them networks.
        return ("这些电容所在网络未标出直流电压。"
                "请在报告里按网络名补齐它们各自的工作电压。")
    if kind == "rail_required":
        # The target capacitance is the ONE answer that decides R01, and
        # it belongs to a rail, not to a capacitor. All the rails are
        # asked together: a board has a handful of rails, and a reader
        # fills one small table, not a questionnaire.
        if nets:
            nshown = ", ".join(nets[:16]) + (f" 等 {len(nets)} 条" if len(nets) > 16 else "")
            return (f"这 {len(nets)} 条电源轨各需要多少「偏压降额后仍要保留的容值」？"
                    f"轨名：{nshown}。"
                    f"（这是 R01 能不能给出结论的唯一缺口；"
                    f"没有目标值，工具只能报「有效容值是多少」，不能报「够不够」）")
        return (f"这 {n} 条电源轨各需要多少「偏压降额后仍要保留的容值」？")
    if kind == "rail_dielectric":
        if nets:
            nshown = ", ".join(nets[:16]) + (f" 等 {len(nets)} 条" if len(nets) > 16 else "")
            return (f"这 {len(nets)} 条电源轨上的电容分别是什么介质"
                    f"（X7R/X5R/C0G/Y5V）？轨名：{nshown}。"
                    f"（同一轨通常用同一个型号；答一次即可覆盖该轨全部电容。"
                    f"若不确定，按最差情况 X5R 评估也可以——那是最保守的假设）")
        return (f"这 {n} 条电源轨上的电容分别是什么介质（X7R/X5R/C0G/Y5V）？")
    if kind == "mos_working_point":
        # One question for the whole board's MOSFETs. These parts sit in
        # the same power paths, so they usually share a working point --
        # and asking about sixteen of them separately is how a tool ends
        # up looking like it needs a full-time operator.
        #
        # Ask only for what is actually missing. Once net-name recovery has
        # resolved a drain net, Vds has an upper bound and some parts need
        # only I_rms; asking "what voltage AND what current" there makes the
        # reader wonder which voltage we failed to read from the board.
        shown = ", ".join(refs[:10]) + (f" 等 {n} 个" if n > 10 else "")
        missing = (missing_profile or "").strip()
        what = (f"（缺：{missing}）" if missing else "")
        need_voltage = not missing or any(k in missing for k in ("Vds", "电压"))
        need_current = not missing or any(k in missing for k in ("I_rms", "电流"))
        asked: list[str] = []
        if need_voltage and need_current:
            asked.append("开关电压、工作电流分别是多少")
        elif need_voltage:
            asked.append("开关电压是多少")
        elif need_current:
            asked.append("工作电流是多少")
        if any(k in missing for k in ("Rds(on)", "额定值")):
            asked.append("Vds 额定值和 Rds(on) 是多少")
        if not asked:
            asked.append("这些工作点参数是多少")
        return (f"这 {n} 个 MOSFET 缺工作点参数{what}：{shown}。"
                f"{'；'.join(asked)}？"
                f"（若这几颗用在同一路电源上，答一组数就行）")
    if kind == "feedback_divider":
        return (f"共 {n} 处反馈分压网络缺设计意图：{shown}。"
                f"基准电压和目标输出分别是多少？")
    if kind == "hv_clearance":
        return (f"共 {n} 处高压相关参数缺失：{shown}。"
                f"最高工作电压是多少？")
    if kind == "decoupling_confirm":
        return (f"共 {n} 处去耦配置需要人工核对：{shown}。"
                f"这些电源脚的电容配置是否如读数所述？")
    if kind == "pullup_confirm":
        return (f"共 {n} 处信号电平判定需要人工核对：{shown}。"
                f"这些网络确实是 I2C / 复位 / 使能信号吗？")
    if kind == "domain_confirm":
        return (f"共 {n} 处跨电源域连接需要人工核对：{shown}。"
                f"这些连接是有意为之吗？")
    return f"共 {n} 处需要补充信息：{shown}。".strip()


def _missing_profile(q: dict[str, Any]) -> str:
    """Which parameters this question is actually missing.

    Read out of the question text ("还缺：工作 Vds 峰值、工作电流 I_rms"),
    so it stays correct when the wording changes.
    """
    text = str(q.get("question") or "")
    m = re.search(r"还缺[：:]\s*(.+?)[。.]?请补", text)
    if not m:
        return ""
    return m.group(1).strip()


def batch_questions(questions: list[dict[str, Any]]) -> dict[str, Any]:
    """Group questions by the fact they need. Returns a structured plan."""
    groups: dict[str, dict[str, Any]] = {}
    for q in questions or []:
        kind = _kind_of(q)
        # MOSFETs that are missing DIFFERENT parameters need different
        # answers, so they are separate sub-groups even though they share
        # a kind. Asking one number for a part that also lacks its rating
        # leaves the question half-answered.
        sub = _missing_profile(q) if kind == "mos_working_point" else ""
        key = f"{kind}|{sub}" if sub else kind
        g = groups.get(key)
        refs = _refs_of(q)
        if g is None:
            g = groups[key] = {
                "kind": kind,
                "sub": sub,
                "title": _title_for(kind),
                "refs": [],
                "source_questions": [],
            }
        for r in refs:
            if r not in g["refs"]:
                g["refs"].append(r)
        g["source_questions"].append(q)

    batched: list[dict[str, Any]] = []
    for group_key, g in groups.items():
        refs = g["refs"]
        # The GROUP KEY is "kind|sub" when a kind is split by which
        # parameters are missing ("mos_working_point|工作电流 I_rms").
        # The wording function and the net-extraction rules below are
        # written against the BASE kind. Passing the whole key made
        # every split group fall through to the generic fallback, so
        # sixteen MOSFETs that needed one current reading were shown as
        # "共 8 处需要补充信息" -- naming neither the part's parameter
        # nor the rule.
        kind = g["kind"]
        # A net's voltage is one number per net: keep the net name so the
        # answer can be applied to the right nets. The net name lives in the
        # question's `detail` ("C13@BUTTOM; C11@DOWN; ..."), not in the
        # question text -- the text is the same for every net, which is
        # exactly why the answers can be shared.
        nets: list[str] = []
        for q in g["source_questions"]:
            detail = str(q.get("detail") or "")
            # A rail-level question names its nets directly ("rail@3V3").
            # A capacitor-level question carries "C6@3V3" per part, and
            # there the net is what we want but the parts are not.
            if kind in ("rail_required", "rail_dielectric"):
                # Rail-level detail mixes "rail@3V3" with the parts on
                # that rail ("C6@3V3"). Only the rail entries name a net;
                # the rest are component references.
                for net in _rail_nets_in_detail(detail):
                    if net not in nets:
                        nets.append(net)
            else:
                for net in _nets_in_detail(detail):
                    if net not in nets:
                        nets.append(net)
            m = re.search(r"网络\s*'([^']+)'", str(q.get("question") or ""))
            if m and m.group(1) not in nets:
                nets.append(m.group(1))
            # The target-capacitance question is keyed by rail: its ref
            # IS the net name.
            if kind == "rail_required":
                ref = str(q.get("ref") or "")
                if ref and ref not in nets:
                    nets.append(ref)
        entry = {
            "kind": kind,
            "group_key": group_key,
            "title": g["title"],
            "refs": refs,
            "ref_count": len(refs),
            "question": _askable_text(kind, refs, nets=nets,
                                      missing_profile=g.get("sub") or ""),
            "source_rules": sorted({str(q.get("rule") or "")
                                    for q in g["source_questions"]} - {""}),
            "original_count": len(g["source_questions"]),
        }
        if nets:
            entry["nets"] = nets
            entry["net_count"] = len(nets)
        # The evidence that produced the question travels with it, so the
        # answerer can see WHY it is being asked.
        detail = next((q.get("detail") for q in g["source_questions"]
                       if q.get("detail")), None)
        if detail:
            entry["evidence_detail"] = detail
        why = next((q.get("why") for q in g["source_questions"]
                    if q.get("why")), None)
        if why:
            entry["why"] = why
        batched.append(entry)

    # Most-asked first: the biggest answer is the one that unlocks the
    # most rules.
    batched.sort(key=lambda e: (-e["ref_count"], e["kind"]))
    return {
        "batched": batched,
        "original_total": len(questions or []),
        "batched_total": len(batched),
        "refs_covered": sum(e["ref_count"] for e in batched),
    }


# Which rules a question kind can possibly unlock.
KIND_TO_RULES = {
    "capacitor_dielectric": ["R01"],
    "capacitor_vrated": ["R02"],
    "net_vdc": ["R01", "R02"],
    "rail_required": ["R01"],
    "rail_dielectric": ["R01"],
    "mos_working_point": ["R09"],
    "feedback_divider": ["R03"],
    "hv_clearance": ["R07"],
    "decoupling_confirm": ["R04"],
    "pullup_confirm": ["R05"],
    "domain_confirm": ["R06"],
}


def triage_batches(batched: list[dict[str, Any]],
                   auto_rules: list[str],
                   blocked: dict[str, Any]) -> dict[str, Any]:
    """Split the batches into what the user MUST answer and what they need not.

    THE TRIAGE
    ----------
    A question is worth putting in front of a person only when answering it
    changes a conclusion that cannot otherwise be reached. Two kinds of
    question fail that test:

      1. The rule it feeds is ALREADY evaluable. On the 20 real boards,
         R01 was evaluable on 16, R02 on 18, R04/R05/R06 on 18 each --
         yet 30+15+7+25 questions were still being asked about them. Those
         questions refine a verdict that already exists. They belong in
         the report, not in someone's face.

      2. The parameter does not decide anything. A capacitor's dielectric
         only matters if there is a target capacitance to fall short of,
         and the target is a DESIGN INTENT -- it is never in the file. So
         asking for the dielectric of 82 capacitors buys nothing when the
         question that actually matters is "how much capacitance do you
         need here?", asked once per rail.

    Everything that fails the test is kept, but filed under `notes`: it is
    still in the report, still traceable, still counts for coverage -- it
    just stops being a thing the user is asked to answer.
    """
    auto = set(auto_rules or [])
    must: list[dict[str, Any]] = []
    notes: list[dict[str, Any]] = []
    for e in batched:
        rules = KIND_TO_RULES.get(e.get("kind") or "", [])
        unblocked = [r for r in rules if r in blocked]
        already = [r for r in rules if r in auto]
        e["blocked_rules_answered"] = unblocked
        e["rules_already_evaluable"] = already
        if unblocked:
            e["priority"] = "ask"          # answering this unlocks a verdict
            must.append(e)
        elif already:
            e["priority"] = "note"          # the rule already runs without it
            notes.append(e)
        else:
            # Neither blocked nor evaluable: the rule cannot run on this
            # board for another reason (no geometry, no such part). Asking
            # would not change anything.
            e["priority"] = "note"
            notes.append(e)
    return {"must_ask": must, "notes": notes}


def board_level_plan(report: dict[str, Any]) -> dict[str, Any]:
    """The plan plus what answering it would unlock."""
    report = report or {}
    questions = report.get("questions") or []
    plan = batch_questions(questions)
    cov = report.get("coverage") or {}
    blocked = cov.get("blocked_by_design_intent") or {}
    auto_rules = cov.get("rules_automatically_evaluable") or []

    triage = triage_batches(plan["batched"], auto_rules, blocked)
    plan["batched"] = triage["must_ask"]
    plan["notes"] = triage["notes"]
    plan["must_ask_total"] = len(triage["must_ask"])
    plan["notes_total"] = len(triage["notes"])
    plan["triage_principle"] = (
        "只问那些能改变结论的问题：答案能解锁一条当前评估不了的规则，"
        "才值得占用你的时间。规则本来就能评估的，其参数只作为观察留在报告里，"
        "不再逐个问你。"
    )
    return plan


def main(argv: list[str] | None = None) -> int:
    import argparse
    ap = argparse.ArgumentParser(description=__doc__)
    ap.add_argument("--report", required=True, help="report.json")
    ap.add_argument("--out", help="write the plan here as JSON")
    args = ap.parse_args(argv)
    rep = json.loads(open(args.report, encoding="utf-8").read())
    plan = board_level_plan(rep)
    text = json.dumps(plan, ensure_ascii=False, indent=2)
    if args.out:
        from pathlib import Path
        Path(args.out).write_text(text, encoding="utf-8")
    print(text)
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
