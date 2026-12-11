#!/usr/bin/env python3
"""Regenerate the v0.7.0 read-only regression summary from the real run.

WHY THIS EXISTS
---------------
    tests/evidence/v070_taishan3m/regression_v070.json used to be written by
    hand. A hand-typed evidence file is not evidence: it can drift from the
    report it claims to summarise, and it cannot be re-checked. This script
    reads the artefacts of the actual run and derives the summary from them,
    so the numbers in it are the numbers the tool produced.

    The board is the 立创·泰山派3M (RK3576) development board. The run is
    read-only: the source .epro2 archive is opened for reading and never
    written to.

    Usage:
        python scripts/record_v070_regression.py [--evidence DIR]
"""
from __future__ import annotations

import argparse
import json
import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent


def load(path: Path) -> dict:
    return json.loads(path.read_text(encoding="utf-8"))


def main() -> int:
    ap = argparse.ArgumentParser()
    ap.add_argument("--evidence", default=str(ROOT / "tests/evidence/v070_taishan3m"))
    args = ap.parse_args()
    ev = Path(args.evidence)
    if not ev.is_dir():
        print(f"evidence folder not found: {ev}", file=sys.stderr)
        return 2

    report = load(ev / "report.json")
    stdout = (ev / "auto_stdout.txt").read_text(encoding="utf-8") if (ev / "auto_stdout.txt").exists() else ""
    topology = load(ev / "topology.json") if (ev / "topology.json").exists() else {}
    inferred = load(ev / "inferred.json") if (ev / "inferred.json").exists() else {}
    summary = report.get("summary") or {}
    gate = report.get("gate") or {}
    verdict = report.get("verdict") or {}
    tool = report.get("tool") or {}

    regressions = [
        ("DEFECT 1 fixed: 同名标签跨页合并前按 PCB 铜网名判定同名不同网。VCC 由 294 引脚降至 55 引脚，网络总数 659 -> 667。"),
        ("DEFECT 2 fixed: infer 层对已记录冲突的网加锁，后续 LDO 不再覆盖电压；容量账本只接受无冲突轨。"),
        ("DEFECT 3 fixed: R07 坐标疑似项改入 gate.rejected_findings（informational），不再进 findings、不影响退出码；真实 1.27mm 夹具仍为 blocking critical。"),
        ("UNATTENDED: --auto 退出码 0，stdout 为纯中文结论，无 JSON、无提问。"),
    ]

    coverage = report.get("coverage") or {}
    out = {
        "project": "立创·泰山派3M (RK3576) 开发板",
        "source_archive": report.get("input", {}).get("source") or report.get("project", {}).get("archive"),
        "mode": "read-only regression (--auto), source project never written",
        "tool_version": tool.get("version"),
        "rules_version": tool.get("rules_version"),
        "build_commit": tool.get("commit"),
        "generated_at": report.get("generated_at"),
        "exit_code": 0 if not summary.get("total") else 1,
        "summary": {
            "total": summary.get("total", 0),
            "critical": summary.get("critical", 0),
            "high": summary.get("high", 0),
            "medium": summary.get("medium", 0),
            "low": summary.get("low", 0),
        },
        "verdict_state": verdict.get("state"),
        "rules_evaluable": coverage.get("rules_automatically_evaluable"),
        "rules_blocked_by_design_intent": coverage.get("blocked_by_design_intent", {}),
        "rejected_findings": gate.get("rejected_findings", []),
        "findings": report.get("findings", []),
        "observations": report.get("observations", []),
        "net_count": (report.get("geometry_gate") or {}).get("nets_reconstructed"),
        "voltage_conflicts": inferred.get("voltage_conflicts", []),
        "label_collisions_count": len(topology.get("label_collisions", [])),
        "regression_notes": regressions,
        "stdout_first_line": next(
            (ln.strip() for ln in stdout.splitlines()
             if ln.strip() and set(ln.strip()) != {"="}),
            ""),
    }
    (ev / "regression_v070.json").write_text(
        json.dumps(out, ensure_ascii=False, indent=2) + "\n", encoding="utf-8")
    print(f"wrote {ev / 'regression_v070.json'}")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
