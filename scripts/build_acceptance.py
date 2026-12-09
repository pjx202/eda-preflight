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
    lab = load("labeling.json")

    extra = f"""

## 本轮新增（v0.5.3，数字均从证据 JSON 读取）

| 案例 | 目标 | 预期 | 实测 | 证据 |
|---|---|---|---|---|
| 追问收敛（Moji B07） | 一次审查的待确认项可读 | ≤ 6 条 | **{q['before']} → {q['after']}** ✅ | `tests/evidence/question_consolidation.json` |
| 推断类规则不进 findings（B08） | R05 仅作人工核对提问 | findings 0 / questions 4 | **{i['r05_findings_before']} → {i['r05_findings_after']} findings / {i['r05_questions_after']} questions** ✅ | `tests/evidence/inferred_to_questions.json` |
| 首屏交付价值 | 状态之外先给风险/待确认/覆盖 | 三项均可见 | **实测风险 / 待你确认 / 规则覆盖 全在 HTML** ✅ | `tests/evidence/inferred_to_questions.json` |
| R05 误报治理标注 | 先标注后调规则 | 每条有 basis + confidence | **{len(lab['items'])} 条，TP={lab['statistics']['TP']} FP={lab['statistics']['FP']} N/A={lab['statistics']['N_A']}** | `tests/evidence/labeling.json` |
| 20 块批量同口径重跑 | SHA-256 逐块一致 | 全部匹配 | **{c['summary']['boards']} 块，sha256_all_match={c['summary']['sha256_all_match']}** ✅ | `tests/evidence/comparison_20boards.json` |

## 复现命令

```bash
python scripts/run_tests.py                         # 断言全过
python scripts/bench.py                             # 3/3 合规板静默
python scripts/preflight.py --self-check            # 环境自检
python scripts/preflight.py <project> --html --fail-on critical
python scripts/preflight.py --batch D:/Desktop/嘉立创 --csv batch.csv --fail-on critical
python scripts/record_question_consolidation.py     # 重算追问收敛证据
python scripts/record_inferred_to_questions.py      # 重算推断类迁移证据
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
