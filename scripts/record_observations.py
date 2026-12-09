#!/usr/bin/env python3
"""Record zero-input observation evidence from REAL boards.

Every number here is measured at run time; nothing is hard-coded. Run this
script after changing the observation logic so the assertions read fresh
evidence rather than a remembered value.
"""
from __future__ import annotations

import json
import subprocess
import sys
import tempfile
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
BATCH = json.loads((ROOT / "tests/evidence/real_boards_batch.json").read_text("utf-8"))
ARCHIVE = {b["id"]: b["archive"] for b in BATCH["boards"]}
SOURCE = Path("D:/Desktop/嘉立创")


def run_board(board_id: str, out: Path) -> dict:
    src = SOURCE / ARCHIVE[board_id]
    cp = subprocess.run([sys.executable, str(ROOT / "scripts/preflight.py"), str(src),
                         "--out", str(out), "--html", "--quiet"],
                        capture_output=True)
    rep = json.loads((out / "report.json").read_text("utf-8"))
    html = (out / "report.html").read_text("utf-8")
    return {
        "board": board_id,
        "exit": cp.returncode,
        "findings": len(rep.get("findings") or []),
        "questions": len(rep.get("questions") or []),
        "observations": rep.get("observations") or [],
        "html_tokens": {t: (t in html) for t in (
            "物理观察", "电源网络容值账本", "零输入即可算出的数字", "选项（非结论）")},
    }


def main() -> int:
    rows = []
    with tempfile.TemporaryDirectory(prefix="eda_obs_") as td:
        for bid in ("B07", "B16"):  # Moji (low voltage, many caps) + a second board
            rows.append(run_board(bid, Path(td) / bid))
    moji = next(r for r in rows if r["board"] == "B07")
    out = {
        "note": "Measured at record time from the original .epro2 files. "
                "No target capacitance was supplied by the user.",
        "rows": rows,
        "summary": {
            "boards": len(rows),
            "moji_observations": len(moji["observations"]),
            "moji_questions": moji["questions"],
            "moji_rails": [o["net"] for o in moji["observations"]],
            "all_html_ledger": all(all(r["html_tokens"].values()) for r in rows),
        },
    }
    dest = ROOT / "tests/evidence/observations.json"
    dest.write_text(json.dumps(out, ensure_ascii=False, indent=2), encoding="utf-8")
    print(json.dumps({"ok": True, "out": str(dest), "summary": out["summary"]},
                     ensure_ascii=False))
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
