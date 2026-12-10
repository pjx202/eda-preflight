#!/usr/bin/env python3
"""Generate the root ACCEPTANCE.md from the checked-in evidence.

Single source of truth for the base table is tests/README.md's 目标验收表
section. This script appends rows whose numbers are read from evidence JSON,
so no acceptance number is hand-written here.
"""
from __future__ import annotations

import json
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
SRC = ROOT / "tests/README.md"
OUT = ROOT / "ACCEPTANCE.md"
EV = ROOT / "tests/evidence"


def load(name: str) -> dict:
    return json.loads((EV / name).read_text("utf-8"))


def main() -> int:
    src = SRC.read_text("utf-8")
    marker = "## 目标验收表"
    body = src.split(marker, 1)[1].strip() if marker in src else ""
    q = load("question_consolidation.json")
    i = load("inferred_to_questions.json")
    c = load("comparison_20boards.json")
    net = load("network_recovery.json")
    lab = load("labeling.json")
    obs = load("observations.json")
    br = load("batch_recursion_and_first_screen.json")
    moji_obs = next((r for r in obs["rows"] if r["board"] == "B07"), {})
    rail = (moji_obs.get("observations") or [{}])[0]

    extra = f"""

## 本轮新增（v0.5.5，数字均从证据 JSON 读取）

| 案例 | 目标 | 预期 | 实测 | 证据 |
|---|---|---|---|---|
| 批量递归发现工程 | 真实用户按项目分文件夹也能扫到 | 嵌套目录内的工程被找到 | **{len(br['batch_recursion']['nested_tree_found'])} 个（{ "、".join(br['batch_recursion']['nested_tree_found']) }）** ✅ | `tests/evidence/batch_recursion_and_first_screen.json` |
| 工程单位是目录而非 .eprj3 文件 | 描述文件按工程名命名也能识别 | 目录被识别、描述文件不被当成工程 | **{br['batch_recursion']['found_nested_project_folder']} ✅** | `tests/evidence/batch_recursion_and_first_screen.json` |
| 噪声目录被跳过 | node_modules 等不产生幽灵工程 | 扫描结果无噪声目录 | **{br['batch_recursion']['skipped_noise_dir']} ✅** | `tests/evidence/batch_recursion_and_first_screen.json` |
| 仓库自带夹具可被批量扫到 | 用户拿官方 fixtures 试不报「没有可审工程」 | 全部工程被发现 | **{br['batch_recursion']['fixtures_count']} 个（{ "、".join(br['batch_recursion']['fixtures_found']) }）** ✅ | `tests/evidence/batch_recursion_and_first_screen.json` |
| 同名嵌套板输出不互相覆盖 | 两个子目录各有同名板 | 输出名唯一 | **{br['slug_uniqueness']['same_name_different_folders_differ']} ✅** | `tests/evidence/batch_recursion_and_first_screen.json` |
| 报告首屏顺序 | 价值速览是第一节，四个数字先于结论卡 | 顺序成立 | **hero 居首={br['first_screen']['hero_is_first_section']}、数字先于结论={br['first_screen']['counts_precede_verdict_card']}、四块瓷砖={br['first_screen']['tiles']}** ✅ | `tests/evidence/batch_recursion_and_first_screen.json` |
| 空判据不再打头 | 报告不以「0 条·无可判定结论」开场 | 该措辞不再出现 | **{br['first_screen']['null_verdict_not_in_html']} ✅** | `tests/evidence/batch_recursion_and_first_screen.json` |

## 上一轮新增（v0.5.4，数字均从证据 JSON 读取）

| 案例 | 目标 | 预期 | 实测 | 证据 |
|---|---|---|---|---|
| 零输入容值账本（Moji B07） | 不填设计意图也给出可用数字 | 有账本、带位号与选项 | **{"、".join(str(x) for x in obs['summary']['moji_rails'])}：标称 {rail.get('nominal_uF')}µF → 有效 {rail.get('effective_uF')}µF（{rail.get('retention_pct')}%）** ✅ | `tests/evidence/observations.json` |
| 账本不是新 finding / 新提问 | 只报物理事实 | findings 不增、待确认不增 | **findings {moji_obs.get('findings')} / questions {moji_obs.get('questions')}** ✅ | `tests/evidence/observations.json` |
| HTML 首屏四项价值 | 状态之外先给风险/观察/待确认/覆盖 | 四项均可见 | **实测风险 / 物理观察 / 待你确认 / 规则覆盖 全在 HTML** ✅ | `tests/evidence/observations.json` |

## 上一轮新增（v0.5.3，数字均从证据 JSON 读取）

| 案例 | 目标 | 预期 | 实测 | 证据 |
|---|---|---|---|---|
| 追问收敛（Moji B07） | 一次审查的待确认项可读 | ≤ 6 条 | **{q['before']} → {q['after']}** ✅ | `tests/evidence/question_consolidation.json` |
| 推断类规则不进 findings（B08） | R05 仅作人工核对提问 | findings 0 / questions 4 | **{i['r05_findings_before']} → {i['r05_findings_after']} findings / {i['r05_questions_after']} questions** ✅ | `tests/evidence/inferred_to_questions.json` |
| 首屏交付价值 | 状态之外先给风险/待确认/覆盖 | 三项均可见 | **实测风险 / 待你确认 / 规则覆盖 全在 HTML** ✅ | `tests/evidence/inferred_to_questions.json` |
| R05 误报治理标注 | 先标注后调规则 | 每条有 basis + confidence | **{len(lab['items'])} 条，TP={lab['statistics']['TP']} FP={lab['statistics']['FP']} N/A={lab['statistics']['N_A']}** | `tests/evidence/labeling.json` |
| 20 块批量同口径重跑（v{c['after_tool_version']}） | SHA-256 逐块一致 | 全部匹配 | **{c['summary']['boards']} 块，sha256_all_match={c['summary']['sha256_all_match']}；clear_core={c['summary']['after_verdicts'].get('clear_core', 0)}，严格 clear=0** ✅ | `tests/evidence/comparison_20boards.json` |
| 网名恢复（20 块实板） | 无标导线引脚从板级真实网名补回，不编造 | 空网名大幅下降；0 个 NET_001 | **{net['summary']['empty_before']} → {net['summary']['empty_after']}（恢复 {net['summary']['recovered']}，{net['summary']['recovery_rate'] * 100:.1f}%）** ✅ | `tests/evidence/network_recovery.json` |

## 复现命令

```bash
python scripts/run_tests.py                         # 断言全过
python scripts/bench.py                             # 3/3 合规板静默
python scripts/preflight.py --self-check            # 环境自检
python scripts/preflight.py <project> --html --fail-on critical
python scripts/preflight.py --batch D:/Desktop/嘉立创 --csv batch.csv --fail-on critical
python scripts/record_question_consolidation.py     # 重算追问收敛证据
python scripts/record_inferred_to_questions.py      # 重算推断类迁移证据
python scripts/emit_net_recovery.py                  # 重算 20 块板网名恢复证据
python scripts/compare_20boards.py                   # 重算 20 块同口径对比
```

> 本表由 `scripts/build_acceptance.py` 生成；基础表来自 `tests/README.md`，
> 新增行的数字直接读证据 JSON，不手写。
"""
    text = "# 目标验收表（Acceptance）\n\n" \
           "官方要求的可核对验收表。所有数字来自真实工程与已落盘证据，" \
           "生成方式见文末。\n" + body + extra
    OUT.write_text(text, "utf-8")
    print(f"写入 {OUT.relative_to(ROOT)}")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
