#!/usr/bin/env python3
"""The project's test suite: mechanical assertions over REAL fixtures.

Every assertion here is decided by a number that came out of a real
engineering file -- a netlist exported from the editor, a .esch2 schematic
saved by the editor, a .epcb2 board saved by the editor. Nothing is
asserted against a hand-written expectation of what the tool "should" say
about its own output.

    python scripts/run_tests.py [--json]

Exit code 0 = every assertion held.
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

RESULTS: list[dict[str, Any]] = []


def check(name: str, ok: bool, detail: Any = "") -> bool:
    RESULTS.append({"test": name, "pass": bool(ok), "detail": detail})
    return bool(ok)


def run(args: list[str]) -> tuple[int, str, str]:
    p = subprocess.run(args, capture_output=True, text=True, cwd=str(ROOT),
                       encoding="utf-8", errors="replace")
    return p.returncode, p.stdout, p.stderr


def json_out(out: str) -> dict[str, Any]:
    for line in reversed(out.strip().splitlines()):
        line = line.strip()
        if line.startswith("{"):
            try:
                return json.loads(line)
            except ValueError:
                continue
    return {}


def tmp() -> tempfile.TemporaryDirectory:
    return tempfile.TemporaryDirectory()


# ---------------------------------------------------------------------------
def test_false_positive_bench() -> None:
    """Known-good boards must stay silent. Any finding is a false positive."""
    rc, out, err = run([sys.executable, str(SCRIPTS / "bench.py"), "--json"])
    payload = json.loads(out[out.find("{"):]) if "{" in out else {}
    check("假阳性回归台：已知合规板必须 0 命中",
          rc == 0 and payload.get("ok") and payload.get("failed") == 0,
          {"passed": payload.get("passed"), "total": payload.get("total"),
           "failed": payload.get("failed"),
           "cases": [c.get("case") for c in payload.get("cases", [])]})


def test_true_positive_rules() -> None:
    """The unsafe board must still report the real problems -- and only those."""
    with tmp() as td:
        out = Path(td)
        rc, o, e = run([sys.executable, str(SCRIPTS / "preflight.py"),
                        str(ROOT / "tests" / "fixtures" / "live_project"),
                        "--declared", str(ROOT / "tests" / "case2_unsafe" / "declared.json"),
                        "--out", str(out)])
        rep = json.loads((out / "report.json").read_text(encoding="utf-8"))
        hit = sorted((rep.get("coverage") or {}).get("rules_hit") or [])
        check("真阳性：问题板仍命中 R01/R07/R09",
              hit == ["R01", "R07", "R09"], {"rules_hit": hit})
        check("误报修复：R05/R06 不再在合规连接上误报",
              "R05" not in hit and "R06" not in hit, {"rules_hit": hit})
        titles = [f.get("title") for f in rep.get("findings") or []]
        check("真阳性：R07 的间距结论来自实测",
              any("间距" in t for t in titles), {"titles": titles})


def test_measured_clearance() -> None:
    """The clearance number must be the measured one, not a declared one."""
    with tmp() as td:
        out = Path(td)
        run([sys.executable, str(SCRIPTS / "preflight.py"),
             str(ROOT / "tests" / "fixtures" / "hv_clearance_pcb"),
             "--declared", str(ROOT / "tests" / "fixtures" / "hv_clearance_pcb" /
                               "declared_hv.json"),
             "--out", str(out)])
        rep = json.loads((out / "report.json").read_text(encoding="utf-8"))
        r07 = [f for f in rep.get("findings") or [] if f.get("rule") == "R07"]
        ok = False
        detail: Any = {"findings": len(r07)}
        if r07:
            ev = r07[0]["evidence"]
            ok = (abs(float(ev.get("actual_mm", 0)) - 1.27) < 0.01
                  and abs(float(ev.get("required_mm", 0)) - 2.0) < 0.01
                  and ev.get("measurement_basis") == "measured_cross_net_copper_from_epcb2")
            detail = {"actual_mm": ev.get("actual_mm"), "required_mm": ev.get("required_mm"),
                      "basis": ev.get("measurement_basis")}
        check("R07：间距是 .epcb2 实测值 1.27mm，要求 2.0mm", ok, detail)


def test_zero_declaration_path() -> None:
    """A stranger's board must be auditable with NO declaration at all."""
    case = ROOT / "bench" / "cases" / "known_good_stm32"
    if not case.exists():
        check("零声明路径：bench 样例存在", False, "bench case missing")
        return
    with tmp() as td:
        out = Path(td)
        run([sys.executable, str(SCRIPTS / "preflight.py"), str(case), "--out", str(out)])
        rep = json.loads((out / "report.json").read_text(encoding="utf-8"))
        auto = (rep.get("coverage") or {}).get("rules_automatically_evaluable") or []
        check("零声明路径：不填 declared.json 也能给出结论",
              rep.get("summary", {}).get("total") == 0 and len(auto) >= 5,
              {"findings": rep.get("summary"), "auto_rules": auto})


def test_connectivity_matches_editor() -> None:
    """The rebuilt connectivity must equal the EDITOR's own netlist."""
    case = ROOT / "bench" / "cases" / "known_good_stm32"
    if not case.exists():
        check("连通性重建 = 编辑器网表", False, "bench case missing")
        return
    with tmp() as td:
        out = Path(td)
        run([sys.executable, str(SCRIPTS / "connectivity.py"), str(case),
             "--out", str(out / "topology.json")])
        topo = json.loads((out / "topology.json").read_text(encoding="utf-8"))
        rebuilt = {k: sorted(set(v)) for k, v in (topo.get("nets") or {}).items()}
        nl = json.loads((case / "editor_netlist.json").read_text(encoding="utf-8"))
        editor: dict[str, set[str]] = {}
        for cid, c in (nl.get("components") or {}).items():
            ref = str((c.get("props") or {}).get("Designator") or "")
            pins = c.get("pinInfoMap") or {}
            for pn, info in pins.items():
                net = str((info or {}).get("net") or "")
                if ref and net:
                    editor.setdefault(net, set()).add(ref)
        editor_s = {k: sorted(v) for k, v in editor.items()}
        check("连通性重建结果与编辑器网表完全一致",
              rebuilt == editor_s, {"rebuilt": rebuilt, "editor": editor_s})


def test_decoder_against_library() -> None:
    """The ordering-code decoder must agree with the vendor's own data."""
    rc, out, err = run([sys.executable, str(SCRIPTS / "decoder_check.py"), "--json"])
    payload = json.loads(out[out.find("{"):]) if "{" in out else {}
    check("料号解码器与真实器件库逐项一致",
          rc == 0 and payload.get("ok") and payload.get("checked", 0) >= 5,
          {"checked": payload.get("checked"), "failures": payload.get("failures")})


def test_unit_parsing() -> None:
    """Unit handling: 100nF is 1e-7 F and 10k is 10000 Ohm, not 100 and 10."""
    from library_lookup import parse_description
    cap = parse_description("容值:100nF;精度:±10%;额定电压:50V;温度系数:X7R;")
    res = parse_description("电阻类型:厚膜电阻;阻值:10kΩ;精度:±1%;功率:100mW;")
    ok = (abs(cap.get("value", 0) - 1e-7) < 1e-12
          and abs(cap.get("vrated", 0) - 50) < 1e-9
          and abs(res.get("resistance", 0) - 10000) < 1e-6)
    check("厂商参数解析：单位不串（100nF=1e-7F, 10kΩ=10000Ω）", ok,
          {"value": cap.get("value"), "vrated": cap.get("vrated"),
           "resistance": res.get("resistance")})


def test_fix_closed_loop() -> None:
    """A parameter-level fix must actually clear the finding it addresses."""
    with tmp() as td:
        out = Path(td)
        run([sys.executable, str(SCRIPTS / "preflight.py"),
             str(ROOT / "tests" / "fixtures" / "live_project"),
             "--declared", str(ROOT / "tests" / "case2_unsafe" / "declared.json"),
             "--out", str(out)])
        rc, o, e = run([sys.executable, str(SCRIPTS / "fix.py"),
                        "--report", str(out / "report.json"),
                        "--facts", str(out / "facts.json"),
                        "--inferred", str(out / "inferred.json"),
                        "--declared", str(ROOT / "tests" / "case2_unsafe" / "declared.json"),
                        "--out", str(out / "fixes.json"), "--apply"])
        payload = json.loads((out / "fixes.json").read_text(encoding="utf-8"))
        before = payload.get("before")
        after = payload.get("after")
        board = payload.get("board_edits_needed") or []
        check("闭环复验：改参数后 R01 被清掉，且需改板项如实列出",
              before is not None and after is not None and after < before
              and "R01" not in board and "R07" in board,
              {"before": before, "after": after, "board_edits_needed": board})


def test_netlist_style_case() -> None:
    """The netlist-style schematic case must still be reported."""
    with tmp() as td:
        out = Path(td)
        run([sys.executable, str(SCRIPTS / "preflight.py"),
             str(ROOT / "tests" / "case3_boundary"), "--out", str(out)])
        rep = json.loads((out / "report.json").read_text(encoding="utf-8"))
        hit = (rep.get("coverage") or {}).get("rules_hit") or []
        check("网表画法案例：R08 被报出", "R08" in hit, {"rules_hit": hit})


def main() -> int:
    ap = argparse.ArgumentParser(description="eda-preflight test suite")
    ap.add_argument("--json", action="store_true")
    args = ap.parse_args()

    for fn in (test_false_positive_bench, test_true_positive_rules,
               test_measured_clearance, test_zero_declaration_path,
               test_connectivity_matches_editor, test_decoder_against_library,
               test_unit_parsing, test_fix_closed_loop, test_netlist_style_case):
        try:
            fn()
        except Exception as exc:  # noqa: BLE001
            check(fn.__name__, False, f"exception: {exc}")

    passed = sum(1 for r in RESULTS if r["pass"])
    payload = {"ok": passed == len(RESULTS), "passed": passed, "total": len(RESULTS),
               "results": RESULTS}
    if args.json:
        print(json.dumps(payload, ensure_ascii=False, indent=2))
    else:
        for r in RESULTS:
            print(f"  [{'PASS' if r['pass'] else 'FAIL'}] {r['test']}")
            if not r["pass"]:
                print(f"         {json.dumps(r['detail'], ensure_ascii=False)[:400]}")
        print(f"\n{passed}/{len(RESULTS)} assertions passed")
    return 0 if payload["ok"] else 1


if __name__ == "__main__":
    raise SystemExit(main())
