#!/usr/bin/env python3
"""Render an audit report as a PLAIN-TEXT digest a human reads in 30 seconds.

WHY
---
The HTML report is for people who want the board drawing, the full component
table and every gate rejection. That is a lot of page. A reviewer often wants
something smaller first: *what did this run actually conclude, and what do you
need from me?* This digest answers exactly that, in UTF-8 plain text that
opens in Notepad, on a phone, in a terminal, with no browser and no install.

It is derived ONLY from report.json (+ the two small JSONs when present). No
hand-written conclusions, no re-derivation of the rules -- the numbers here
are the numbers the audit produced.

Usage:
    python report_digest.py --report report.json [--facts facts.json]
                            [--inferred inferred.json]
                            [--out 审查结论.txt] [--title "..."]
"""
from __future__ import annotations

import argparse
import json
import sys
from pathlib import Path
from typing import Any

WIDTH = 72


def _rule(v: Any, default: str = "—") -> str:
    return str(v) if v not in (None, "") else default


def build(report: dict[str, Any], facts: dict[str, Any] | None,
          inferred: dict[str, Any] | None, title: str) -> str:
    verdict = report.get("verdict") or {}
    summary = report.get("summary") or {}
    findings = report.get("findings") or []
    observations = report.get("observations") or []
    coverage = report.get("coverage") or {}
    questions = report.get("questions") or inferred.get("questions") or []
    cov_eval = coverage.get("rules_automatically_evaluable") or verdict.get("core_evaluated") or []
    cov_block = coverage.get("blocked_by_design_intent") or {}
    n_total = int(coverage.get("rules_total") or 9)

    L: list[str] = []
    L.append("=" * WIDTH)
    L.append(title)
    L.append("=" * WIDTH)

    # ---- the one-line answer, first ----
    state = verdict.get("state") or "unknown"
    state_zh = {"findings": "有发现", "clear": "无发现", "clear_core": "核心项通过",
                "indeterminate": "无法判定"}.get(state, state)
    n_block = int(verdict.get("blocking_findings") or 0)
    L.append("")
    L.append("【本次结论】")
    L.append(f"  {state_zh}：{len(findings)} 条发现（其中需处理 {n_block} 条），"
             f"可自动评估 {len(cov_eval)}/{n_total} 条规则。")
    L.append("  未评估的规则不等于通过；下方列出还缺什么。")

    # ---- findings ----
    L.append("")
    L.append("【发现清单】")
    if not findings:
        L.append("  无。")
    for i, f in enumerate(findings, 1):
        L.append(f"  {i}. [{_rule(f.get('rule'))}] {_rule(f.get('title'))}")
        L.append(f"     严重度 {_rule(f.get('severity'))} / 置信度 {_rule(f.get('confidence'))}"
                 f" / 类别 {_rule(f.get('rule_class'))}")
        ev = f.get("evidence") or {}
        for k, v in ev.items():
            if isinstance(v, (list, dict)):
                continue
            L.append(f"     · {k}: {v}")
        if f.get("suggestion"):
            L.append(f"     建议：{f['suggestion']}")

    # ---- physical observations (the numbers a reviewer actually wants) ----
    L.append("")
    L.append("【物理观察 · 电源容值账本】")
    if not observations:
        L.append("  无。")
    for o in observations:
        net = _rule(o.get("net"))
        L.append(f"  · {net}（{_rule(o.get('rail_voltage'))}V）：计入 "
                 f"{o.get('caps_counted', '?')} 颗电容，标称 "
                 f"{_rule(o.get('nominal_uF'))}µF → 直流偏压后有效 "
                 f"{_rule(o.get('effective_uF'))}µF，保持率 "
                 f"{_rule(o.get('retention_pct'))}%。")
        alerts = o.get("alerts") or []
        if alerts:
            worst = sorted(alerts, key=lambda a: (a.get("effective_uF") or 0))[:5]
            L.append(f"    衰减最大的 {len(worst)} 颗：")
            for a in worst:
                L.append(f"      - {_rule(a.get('ref'))}: {_rule(a.get('nominal_uF'))}µF → "
                         f"{_rule(a.get('effective_uF'))}µF "
                         f"({_rule(a.get('dielectric'))}, {_rule(a.get('vrated'))}V)")

    # ---- coverage: what could and could not be judged ----
    L.append("")
    L.append("【规则覆盖】")
    L.append(f"  已评估：{', '.join(cov_eval) if cov_eval else '无'}")
    if cov_block:
        L.append("  未评估（缺证据/设计意图，非通过）：")
        for rule, need in cov_block.items():
            need_s = "、".join(str(x) for x in need) if isinstance(need, list) else str(need)
            L.append(f"    · {rule}：需 {need_s}")

    # ---- questions ----
    L.append("")
    L.append(f"【待你确认的问题】{len(questions)} 条")
    if not questions:
        L.append("  无。")
    for i, q in enumerate(questions, 1):
        L.append(f"  {i}. [{_rule(q.get('rule'))}] {_rule(q.get('ref'))}")
        L.append(f"     {_rule(q.get('question'))}")

    # ---- provenance ----
    tool = report.get("tool") or {}
    if isinstance(tool, str):
        tool = {"name": tool}
    L.append("")
    L.append("-" * WIDTH)
    L.append(f"工具 {_rule(tool.get('name'), 'eda-preflight')} "
             f"{_rule(tool.get('version'))} · 规则集 "
             f"{_rule(tool.get('rules_version'))} · 生成于 "
             f"{_rule(report.get('generated_at'))}")
    dis = (report.get("disclaimer") or {}).get("zh") or ""
    if dis:
        L.append(f"声明：{dis}")
    L.append("完整数字、板图与逐条证据见原始产物 report.json / report.html（含 facts/topology/inferred）。")
    return "\n".join(L) + "\n"


def main() -> int:
    ap = argparse.ArgumentParser(description="Render a plain-text audit digest")
    ap.add_argument("--report", required=True)
    ap.add_argument("--facts")
    ap.add_argument("--inferred")
    ap.add_argument("--out", default="审查结论.txt")
    ap.add_argument("--title", default="eda-preflight 参数级安全裕量审查 · 结论摘要")
    args = ap.parse_args()
    try:
        report = json.loads(Path(args.report).read_text(encoding="utf-8"))
        facts = (json.loads(Path(args.facts).read_text(encoding="utf-8"))
                 if args.facts and Path(args.facts).exists() else None)
        inferred = (json.loads(Path(args.inferred).read_text(encoding="utf-8"))
                    if args.inferred and Path(args.inferred).exists() else None)
        text = build(report, facts, inferred, args.title)
        Path(args.out).write_text(text, encoding="utf-8")
    except Exception as exc:  # noqa: BLE001
        print(json.dumps({"ok": False, "error": str(exc)}, ensure_ascii=False),
              file=sys.stderr)
        return 2
    print(json.dumps({"ok": True, "out": args.out,
                      "bytes": len(text.encode("utf-8")),
                      "lines": len(text.splitlines())}, ensure_ascii=False))
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
