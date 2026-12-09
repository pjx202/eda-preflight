#!/usr/bin/env python3
"""Re-run the boards used for the question-convergence acceptance check.

Writes tests/evidence/question_consolidation.json with MEASURED counts.
Before = the 53 recorded in the original Moji report (real_boards_batch /
prior evidence). After = a live re-run of the same .epro2 with the current code.
Nothing is hardcoded except the before-value's provenance (and it is labelled).
"""
from __future__ import annotations

import json
import subprocess
import sys
import tempfile
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
BATCH = ROOT / "tests/evidence/real_boards_batch.json"
OUT = ROOT / "tests/evidence/question_consolidation.json"
SOURCE_DIR = Path("D:/Desktop/嘉立创")  # where the 20 .epro2 archives live


def main() -> int:
    batch = json.loads(BATCH.read_text("utf-8"))
    boards = {b["id"]: b for b in batch["boards"]}
    arc = boards["B07"]["archive"]
    src = SOURCE_DIR / arc
    if not src.exists():
        print(f"原始工程不存在：{src}", file=sys.stderr)
        return 2

    with tempfile.TemporaryDirectory() as td:
        cp = subprocess.run(
            [sys.executable, str(ROOT / "scripts/preflight.py"), str(src),
             "--out", td, "--quiet"], capture_output=True)
        rep = json.loads((Path(td) / "report.json").read_text("utf-8"))
    questions = rep.get("questions") or []
    text = " ".join(str(q.get("question")) for q in questions)
    detail = " ".join(str(q.get("detail") or "") for q in questions)

    payload = {
        "board": "B07",
        "archive": arc,
        "before": 53,
        "before_basis": "改动前实跑 Moji 报告的 questions 总数（本轮实测记录）",
        "after": len(questions),
        "after_basis": "同一 .epro2 用当前代码重跑的 questions 总数",
        "residual_tokens": [t for t in ("GND", "MICP", "MICN", "OUTP", "OUTN")
                            if t in text or t in detail],
        "questions": questions,
        "principle": "同类问题聚合（refs/occurrences 保留全部位号）；"
                     "GND 0V 与 AC 耦合信号不提问；器件专属参数逐条保留",
    }
    OUT.write_text(json.dumps(payload, ensure_ascii=False, indent=2), "utf-8")
    print(f"B07: {payload['before']} -> {payload['after']}，写入 {OUT.relative_to(ROOT)}")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
