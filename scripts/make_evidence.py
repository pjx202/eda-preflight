#!/usr/bin/env python3
"""Regenerate every file under tests/evidence/ from the real fixtures.

    python scripts/make_evidence.py [--out tests/evidence] [--quiet]

WHY THIS EXISTS
---------------
    Every number in tests/evidence/ must be traceable to a real engineering
    file. A hand-typed JSON is worthless as proof. This script re-runs the
    whole pipeline over the committed fixtures and writes the results, so:

      * the README tables can be regenerated, not hand-maintained;
      * CI can diff the evidence against a fresh run and catch drift;
      * a reviewer can run one command and get the same numbers.

    It never fabricates a value. If a stage fails, the script says so and
    exits non-zero instead of writing a plausible-looking file.
"""
from __future__ import annotations

import argparse
import json
import subprocess
import sys
import tempfile
from pathlib import Path
from typing import Any

ROOT = Path(__file__).resolve().parent.parent
SCRIPTS = ROOT / "scripts"
sys.path.insert(0, str(SCRIPTS))


def run(args: list[str]) -> tuple[int, str, str]:
    p = subprocess.run(args, capture_output=True, text=True, cwd=str(ROOT),
                       encoding="utf-8", errors="replace")
    return p.returncode, p.stdout, p.stderr


def load(path: Path) -> Any:
    return json.loads(path.read_text(encoding="utf-8"))


def dump(path: Path, obj: Any) -> None:
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text(json.dumps(obj, ensure_ascii=False, indent=2) + "\n",
                    encoding="utf-8")


class Evidence:
    """Collects every produced artefact so the index can describe them all."""

    def __init__(self) -> None:
        self.items: list[dict[str, Any]] = []

    def add(self, name: str, path: Path, what: str, extra: Any = None) -> None:
        entry: dict[str, Any] = {"file": name, "what": what}
        if extra is not None:
            entry["result"] = extra
        self.items.append(entry)
        print(f"  [ok] {name:<34} {what}")

    def index(self, out: Path) -> None:
        dump(out / "evidence_index.json",
             {"tool": "eda-preflight", "artefacts": self.items})


def extract(project: Path, out: Path) -> dict[str, Any]:
    rc, o, e = run([sys.executable, str(SCRIPTS / "extract.py"), str(project),
                     "--out", str(out)])
    if rc != 0:
        raise RuntimeError(f"extract failed for {project}: {e[:300]}")
    return load(out)


def topology(project: Path, out: Path) -> dict[str, Any]:
    rc, o, e = run([sys.executable, str(SCRIPTS / "connectivity.py"), str(project),
                     "--out", str(out)])
    if rc != 0:
        raise RuntimeError(f"connectivity failed for {project}: {e[:300]}")
    return load(out)


def infer(facts: Path, topo: Path, out: Path) -> dict[str, Any]:
    rc, o, e = run([sys.executable, str(SCRIPTS / "infer.py"), "--facts", str(facts),
                    "--topology", str(topo), "--out", str(out)])
    if rc != 0:
        raise RuntimeError(f"infer failed: {e[:300]}")
    return load(out)


def audit(facts: Path, out: Path, declared: Path | None = None,
          inferred: Path | None = None) -> dict[str, Any]:
    cmd = [sys.executable, str(SCRIPTS / "audit.py"), "--facts", str(facts),
           "--out", str(out)]
    if declared:
        cmd += ["--declared", str(declared)]
    if inferred:
        cmd += ["--inferred", str(inferred)]
    rc, o, e = run(cmd)
    if rc != 0:
        raise RuntimeError(f"audit failed: {e[:400]}")
    return load(out)


def main() -> int:
    ap = argparse.ArgumentParser(description="regenerate all test evidence")
    ap.add_argument("--out", default=str(ROOT / "tests" / "evidence"))
    ap.add_argument("--quiet", action="store_true")
    args = ap.parse_args()
    out = Path(args.out).resolve()
    out.mkdir(parents=True, exist_ok=True)
    ev = Evidence()
    tmp = tempfile.TemporaryDirectory()
    work = Path(tmp.name)

    fixtures = ROOT / "tests" / "fixtures"
    live = fixtures / "live_project"
    nfc = fixtures / "real_nfc_pcb"
    hv = fixtures / "hv_clearance_pcb"
    case3 = ROOT / "tests" / "case3_boundary"

    print("1. facts from the three real fixtures")
    live_facts = work / "live.facts.json"
    f = extract(live, live_facts)
    dump(out / "live.facts.json", f)
    ev.add("live.facts.json", out / "live.facts.json",
           f"真实编辑器工程抽取：{len(f.get('components') or [])} 器件 / "
           f"{len(f.get('wires') or [])} 导线")

    nfc_facts = work / "nfc.facts.json"
    f = extract(nfc, nfc_facts)
    dump(out / "real_nfc.facts.json", f)
    geo = f.get("pcb_geometry") or {}
    outline = geo.get("outline_polygon") or geo.get("outline") or []
    ev.add("real_nfc.facts.json", out / "real_nfc.facts.json",
           f"用户 NFC 工程抽取：{len(geo.get('pads') or [])} 焊盘 / "
           f"{len(outline)} 板框点")

    hv_facts = work / "hv.facts.json"
    f = extract(hv, hv_facts)
    dump(out / "hv_clearance.facts.json", f)
    ev.add("hv_clearance.facts.json", out / "hv_clearance.facts.json",
           "多网络铜板抽取（HV_BUS / GND / HV_AUX）")

    c3_facts = work / "case3.facts.json"
    f = extract(case3, c3_facts)
    dump(out / "case3_esch2.facts.json", f)
    ev.add("case3_esch2.facts.json", out / "case3_esch2.facts.json",
           "网表画法原理图抽取")

    print("2. the three declaration cases (legacy path, unchanged)")
    rep = audit(live_facts, out / "case1_safe.report.json",
                declared=ROOT / "tests" / "case1_safe" / "declared.json")
    ev.add("case1_safe.report.json", out / "case1_safe.report.json",
           "合规声明 → 不误报",
           {"total": (rep.get("summary") or {}).get("total")})

    rep = audit(live_facts, out / "case2_unsafe.report.json",
                declared=ROOT / "tests" / "case2_unsafe" / "declared.json")
    s = rep.get("summary") or {}
    ev.add("case2_unsafe.report.json", out / "case2_unsafe.report.json",
           "问题声明 → 多规则命中",
           {"total": s.get("total"), "critical": s.get("critical"),
            "high": s.get("high"),
            "rules_hit": (rep.get("coverage") or {}).get("rules_hit")})

    rep = audit(live_facts, out / "case3_ghost.report.json",
                declared=ROOT / "tests" / "case3_boundary" / "declared.json")
    ev.add("case3_ghost.report.json", out / "case3_ghost.report.json",
           "不存在的位号被硬门禁拒掉",
           {"total": (rep.get("summary") or {}).get("total"),
            "rejected": len((rep.get("gate") or {}).get("rejected_findings") or [])})

    rep = audit(c3_facts, out / "case3_r08.report.json",
                declared=ROOT / "tests" / "case3_boundary" / "declared.json")
    ev.add("case3_r08.report.json", out / "case3_r08.report.json",
           "网表画法命中 R08",
           {"rules_hit": (rep.get("coverage") or {}).get("rules_hit")})

    print("3. R07 measured clearance (violating pair / compliant pair / unmeasurable)")
    rep = audit(hv_facts, out / "hv_clearance.report.json",
                declared=hv / "declared_hv.json")
    r07 = [f for f in (rep.get("findings") or []) if f.get("rule") == "R07"]
    ev.add("hv_clearance.report.json", out / "hv_clearance.report.json",
           "HV_BUS↔GND 实测间距不足",
           {"total": (rep.get("summary") or {}).get("total"),
            "actual_mm": (r07[0].get("evidence") or {}).get("actual_mm") if r07 else None,
            "basis": (r07[0].get("evidence") or {}).get("measurement_basis") if r07 else None})

    rep = audit(hv_facts, out / "hv_clearance_safe.report.json",
                declared=hv / "declared_hv_safe.json")
    ev.add("hv_clearance_safe.report.json", out / "hv_clearance_safe.report.json",
           "同板合规网络对 → 不误报",
           {"total": (rep.get("summary") or {}).get("total")})

    rep = audit(nfc_facts, out / "real_nfc_pcb.report.json",
                declared=nfc / "declared_pcb.json")
    rejected = (rep.get("gate") or {}).get("rejected_findings") or []
    ev.add("real_nfc_pcb.report.json", out / "real_nfc_pcb.report.json",
           "测不出来就如实说测不出来",
           {"total": (rep.get("summary") or {}).get("total"),
            "rejected": [r.get("reason") for r in rejected]})

    print("4. zero-declaration path on the known-good bench boards")
    bench_dir = ROOT / "bench" / "cases"
    coverage_matrix: dict[str, Any] = {}
    for slug in ("known_good_stm32", "known_good_ldo", "known_good_mos"):
        case = bench_dir / slug
        if not case.exists():
            continue
        extract(case, work / f"{slug}.facts.json")
        topo = topology(case, work / f"{slug}.topo.json")
        inf = infer(work / f"{slug}.facts.json", work / f"{slug}.topo.json",
                    work / f"{slug}.inferred.json")
        dump(out / f"{slug}.topology.json", topo)
        dump(out / f"{slug}.inferred.json", inf)
        rep = audit(work / f"{slug}.facts.json", out / f"{slug}.zero_decl.report.json",
                    inferred=work / f"{slug}.inferred.json")
        cov = rep.get("coverage") or {}
        auto = cov.get("rules_automatically_evaluable") or []
        coverage_matrix[slug] = {
            "findings": (rep.get("summary") or {}).get("total"),
            "rules_automatically_evaluable": auto,
            "rules_need_design_intent": cov.get("rules_need_design_intent"),
            "nets_rebuilt": sorted((topo.get("nets") or {}).keys()),
        }
        ev.add(f"{slug}.zero_decl.report.json",
               out / f"{slug}.zero_decl.report.json",
               f"零声明审查（{slug}）",
               {"total": (rep.get("summary") or {}).get("total"),
                "auto_rules": len(auto)})
        ev.add(f"{slug}.inferred.json", out / f"{slug}.inferred.json",
               f"从工程文件自行推断的设计意图（{slug}）")
        ev.add(f"{slug}.topology.json", out / f"{slug}.topology.json",
               f"从 .esch2 几何重建的连通性（{slug}）")

    dump(out / "coverage_matrix.json",
         {"tool": "eda-preflight",
          "what": "每块板在零声明条件下实际能自动评估哪几条规则",
          "boards": coverage_matrix})

    print("5. connectivity rebuild vs the editor's own netlist")
    case = bench_dir / "known_good_stm32"
    topo = load(out / "known_good_stm32.topology.json")
    nl = load(case / "editor_netlist.json")
    editor: dict[str, list[str]] = {}
    for cid, c in (nl.get("components") or {}).items():
        ref = str((c.get("props") or {}).get("Designator") or "")
        for pn, info in (c.get("pinInfoMap") or {}).items():
            net = str((info or {}).get("net") or "")
            if ref and net:
                editor.setdefault(net, []).append(ref)
    editor_s = {k: sorted(set(v)) for k, v in editor.items()}
    rebuilt = {k: sorted(set(v)) for k, v in (topo.get("nets") or {}).items()}
    match = rebuilt == editor_s
    dump(out / "connectivity_vs_editor.json",
         {"tool": "eda-preflight",
          "board": "known_good_stm32",
          "what": "离线几何重建的连通性 vs 编辑器自己导出的网表，逐网络比对",
          "identical": match,
          "rebuilt": rebuilt, "editor_netlist": editor_s,
          "pin_contacts": len(topo.get("pin_contacts") or []),
          "ambiguities": len(topo.get("ambiguities") or [])})
    ev.add("connectivity_vs_editor.json", out / "connectivity_vs_editor.json",
           "重建结果 == 编辑器网表", {"identical": match})
    if not match:
        raise RuntimeError("connectivity rebuild != editor netlist")

    print("6. part-number decoder vs the vendor library")
    rc, o, e = run([sys.executable, str(SCRIPTS / "decoder_check.py"), "--json"])
    payload = json.loads(o[o.find("{"):]) if "{" in o else {}
    dump(out / "decoder_check.json", payload)
    ev.add("decoder_check.json", out / "decoder_check.json",
           "料号解码器与真实器件库逐项一致",
           {"checked": payload.get("checked"), "ok": payload.get("ok")})
    if not payload.get("ok"):
        raise RuntimeError("decoder check failed")

    print("7. false-positive bench")
    rc, o, e = run([sys.executable, str(SCRIPTS / "bench.py"), "--json"])
    payload = json.loads(o[o.find("{"):]) if "{" in o else {}
    dump(out / "bench.json", payload)
    ev.add("bench.json", out / "bench.json",
           "已知合规板必须 0 命中",
           {"passed": payload.get("passed"), "total": payload.get("total")})
    if not payload.get("ok"):
        raise RuntimeError("bench failed")

    print("8. closed loop: declare → fix → re-audit")
    loop_dir = work / "loop"
    loop_dir.mkdir(parents=True, exist_ok=True)
    run([sys.executable, str(SCRIPTS / "preflight.py"), str(live),
         "--declared", str(ROOT / "tests" / "case2_unsafe" / "declared.json"),
         "--out", str(loop_dir)])
    rc, o, e = run([sys.executable, str(SCRIPTS / "fix.py"),
                    "--report", str(loop_dir / "report.json"),
                    "--facts", str(loop_dir / "facts.json"),
                    "--inferred", str(loop_dir / "inferred.json"),
                    "--declared", str(ROOT / "tests" / "case2_unsafe" / "declared.json"),
                    "--out", str(loop_dir / "fixes.json"), "--apply"])
    fixes = load(loop_dir / "fixes.json")
    dump(out / "fix_closed_loop.json", fixes)
    ev.add("fix_closed_loop.json", out / "fix_closed_loop.json",
           "改参数后自动复跑",
           {"before": fixes.get("before"), "after": fixes.get("after"),
            "board_edits_needed": fixes.get("board_edits_needed")})

    print("9. single-file HTML report (self-contained, WITH the board drawing)")
    # Use the multi-net copper board: it has a real 5-point outline and three
    # networks with real copper. The old sample used live_project, which has
    # NO pcb_geometry at all -- so it could never contain an SVG. That was a
    # sample-selection bug, not a renderer bug.
    html_dir = work / "html_case"
    run([sys.executable, str(SCRIPTS / "preflight.py"), str(hv),
         "--declared", str(hv / "declared_hv.json"),
         "--out", str(html_dir), "--html", "--html-out",
         str(out / "sample_report.html"),
         "--title", "eda-preflight 审查报告 · 多网络铜板（R07 实测 1.27mm）"])
    html = out / "sample_report.html"
    text = html.read_text(encoding="utf-8") if html.exists() else ""
    # SVG's xmlns="http://www.w3.org/2000/svg" is a namespace identifier,
    # NOT a network fetch. Only flag constructs that actually request bytes.
    external = [tok for tok in ("<script src", "<link ", "@import", "url(http")
                if tok in text]
    svg_count = text.count("<svg")
    has_dim = "1.270 mm" in text or "1.27 mm" in text
    ev.add("sample_report.html", html,
           "单文件 HTML+SVG 报告（0 外部引用，SVG 板图 + 实测标注线）",
           {"bytes": len(text.encode("utf-8")), "external_refs": external,
            "svg_count": svg_count, "has_1_27mm_annotation": has_dim})
    if external:
        raise RuntimeError(f"HTML report is not self-contained: {external}")
    if svg_count < 1:
        raise RuntimeError("HTML report has NO <svg> -- the board drawing is missing")

    print("10. vendor scoreboard")
    # model_check_all.py writes the scoreboard file itself; it does not take
    # a --json flag. Reading the file it wrote is the honest source -- parsing
    # its stdout used to overwrite the ledger with {} when no key was set.
    # model_check_all.py exits 1 when NO vendor was actually executed in
    # this run (no API keys in the environment). That is not a generator
    # failure -- its job is still to write the honest ledger from recorded
    # evidence. Judge the FILE, not the exit code.
    run([sys.executable, str(SCRIPTS / "model_check_all.py")])
    sb_path = out / "model_runs" / "scoreboard.json"
    sb = load(sb_path) if sb_path.exists() else {
        "tool": "eda-preflight", "kind": "vendor_scoreboard",
        "error": "model_check_all.py did not produce a scoreboard",
    }
    if not sb.get("vendors_configured"):
        raise RuntimeError(f"scoreboard is empty/invalid: {sb}")
    ev.add("model_runs/scoreboard.json", sb_path,
           "跨厂商实测记分板",
           {"verified": (sb.get("vendors_verified") or []),
            "passed": sb.get("vendors_tested_and_passed"),
            "configured": len(sb.get("vendors_configured") or [])})

    ev.index(out)
    print(f"\nevidence regenerated into {out}")
    return 0


if __name__ == "__main__":
    try:
        raise SystemExit(main())
    except Exception as exc:  # noqa: BLE001
        print(f"EVIDENCE GENERATION FAILED: {exc}", file=sys.stderr)
        raise SystemExit(1)
