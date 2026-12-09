#!/usr/bin/env python3
"""Record evidence for the two friction points fixed in v0.5.5.

1. `--batch` finds projects in a NESTED tree, and treats a folder that
   contains a .eprj3 descriptor as the project (the descriptor may be
   named after the project -- 易创 does that, not "project.eprj3").
2. The HTML first screen leads with the four delivered counts, and the
   null verdict no longer opens the report.

Every number below is measured at record time: a synthetic nested tree
is built in a temp dir, the real fixtures are scanned, and the real
report of a real board is rendered. Nothing is hard-coded.
"""
from __future__ import annotations

import json
import subprocess
import sys
import tempfile
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
SCRIPTS = ROOT / "scripts"
sys.path.insert(0, str(SCRIPTS))
from batch import discover, slug_for  # noqa: E402

OUT = ROOT / "tests" / "evidence" / "batch_recursion_and_first_screen.json"
FIXTURES = ROOT / "tests" / "fixtures"


def build_nested_tree(root: Path) -> None:
    """A tree shaped like a real user layout: one folder per board,
    nested two levels deep, descriptor named after the project."""
    a = root / "projects" / "NFC板"
    a.mkdir(parents=True)
    (a / "深职大NFC.eprj3").write_text("{}", encoding="utf-8")
    (a / "sch").mkdir()
    b = root / "projects" / "Power"
    b.mkdir(parents=True)
    (b / "power_board.epro2").write_bytes(b"x")
    noise = root / "projects" / "node_modules" / "junk"
    noise.mkdir(parents=True)
    (noise / "junk.epro2").write_bytes(b"x")


def main() -> int:
    sys.path.insert(0, str(SCRIPTS))
    with tempfile.TemporaryDirectory(prefix="eda_nested_") as td:
        tree = Path(td)
        build_nested_tree(tree)
        found = [p.relative_to(tree).as_posix() for p in discover(tree)]

    fixtures = sorted(
        p.relative_to(FIXTURES).as_posix()
        for p in discover(FIXTURES))

    # The real report of a real board, rendered by the real pipeline.
    html = ""
    report = {}
    board_dir = FIXTURES / "live_project"
    if board_dir.exists():
        with tempfile.TemporaryDirectory(prefix="eda_html_") as td:
            subprocess.run([sys.executable, str(SCRIPTS / "preflight.py"),
                            str(board_dir), "--out", td, "--html", "--quiet"],
                           capture_output=True)
            hp = Path(td) / "report.html"
            rp = Path(td) / "report.json"
            if hp.exists():
                html = hp.read_text(encoding="utf-8")
            if rp.exists():
                report = json.loads(rp.read_text(encoding="utf-8"))

    hero_at = html.find('<section class="hero">')
    verdict_at = html.find("审查结论")
    risk_at = html.find("实测风险")
    payload = {
        "note": "Measured at record time. The nested tree is synthetic but "
                "shaped like a real user layout; the fixtures and the HTML "
                "are real.",
        "batch_recursion": {
            "nested_tree_found": found,
            "found_nested_project_folder": "projects/NFC板" in found,
            "found_nested_archive": "projects/Power/power_board.epro2" in found,
            "skipped_noise_dir": not any("node_modules" in f for f in found),
            "descriptor_may_be_named_after_project": "projects/NFC板" in found,
            "fixtures_found": fixtures,
            "fixtures_count": len(fixtures),
        },
        "slug_uniqueness": {
            "same_name_different_folders_differ":
                slug_for(Path("/root/a/b.epro2"), Path("/root"))
                != slug_for(Path("/root/c/b.epro2"), Path("/root")),
        },
        "first_screen": {
            "hero_is_first_section": 0 < hero_at < verdict_at,
            "counts_precede_verdict_card": 0 < risk_at < verdict_at,
            "null_verdict_not_in_html": "0 条 · 无可判定结论" not in html,
            "tiles": html.count('class="tile"'),
            "has_all_four_labels": all(
                t in html for t in ("实测风险", "物理观察", "待你确认", "规则覆盖")),
            "verdict_state": (report.get("verdict") or {}).get("state"),
            "observations": len(report.get("observations") or []),
            "questions": len(report.get("questions") or []),
        },
    }
    payload["all_pass"] = all([
        payload["batch_recursion"]["found_nested_project_folder"],
        payload["batch_recursion"]["found_nested_archive"],
        payload["batch_recursion"]["skipped_noise_dir"],
        payload["batch_recursion"]["fixtures_count"] == 3,
        payload["slug_uniqueness"]["same_name_different_folders_differ"],
        payload["first_screen"]["hero_is_first_section"],
        payload["first_screen"]["counts_precede_verdict_card"],
        payload["first_screen"]["null_verdict_not_in_html"],
        payload["first_screen"]["tiles"] == 4,
        payload["first_screen"]["has_all_four_labels"],
    ])
    OUT.write_text(json.dumps(payload, ensure_ascii=False, indent=2),
                   encoding="utf-8")
    print(json.dumps({"ok": payload["all_pass"], "out": str(OUT),
                      "nested_found": found,
                      "fixtures": fixtures,
                      "first_screen": payload["first_screen"]},
                     ensure_ascii=False))
    return 0 if payload["all_pass"] else 2


if __name__ == "__main__":
    raise SystemExit(main())
