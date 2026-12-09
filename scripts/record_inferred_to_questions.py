#!/usr/bin/env python3
"""Re-run B08 (4 R05 findings under v0.5.2) and record the migration evidence.

Writes tests/evidence/inferred_to_questions.json with MEASURED numbers.
"""
from __future__ import annotations

import json
import subprocess
import sys
import tempfile
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
BATCH = ROOT / "tests/evidence/real_boards_batch.json"
OUT = ROOT / "tests/evidence/inferred_to_questions.json"
SOURCE_DIR = Path("D:/Desktop/嘉立创")


def main() -> int:
    batch = json.loads(BATCH.read_text("utf-8"))
    arc = next(b["archive"] for b in batch["boards"] if b["id"] == "B08")
    src = SOURCE_DIR / arc
    if not src.exists():
        print(f"原始工程不存在：{src}", file=sys.stderr)
        return 2
    with tempfile.TemporaryDirectory() as td:
        cp = subprocess.run(
            [sys.executable, str(ROOT / "scripts/preflight.py"), str(src),
             "--out", td, "--html", "--quiet"], capture_output=True)
        rep = json.loads((Path(td) / "report.json").read_text("utf-8"))
        html = (Path(td) / "report.html").read_text("utf-8")
    r05f = [f for f in rep["findings"] if f.get("rule") == "R05"]
    r05q = [q for q in rep["questions"] if q.get("rule") == "R05"]
    tokens = [t for t in ("实测风险", "待你确认", "规则覆盖", "推断类·非阻塞") if t in html]
    payload = {
        "board": "B08", "archive": arc,
        "r05_findings_before": 4,
        "before_basis": "v0.5.2 实跑 B08：4 条 R05 finding（见 comparison_20boards.json）",
        "r05_findings_after": len(r05f),
        "r05_questions_after": len(r05q),
        "html_tokens": tokens,
        "state_after": rep["verdict"]["state"],
        "principle": "推断类规则按证据类型不进 findings；证据写入提问的 detail，不丢信息",
    }
    OUT.write_text(json.dumps(payload, ensure_ascii=False, indent=2), "utf-8")
    print(f"B08 R05: 4 findings -> {len(r05f)} findings / {len(r05q)} questions")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
