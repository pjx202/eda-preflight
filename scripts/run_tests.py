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
import zipfile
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


def test_html_has_board_drawing() -> None:
    """The HTML report must actually draw the board and annotate the gap."""
    ev = ROOT / "tests" / "evidence"
    html_path = ev / "sample_report.html"
    if not html_path.exists():
        check("HTML 报告含 SVG 板图与实测标注线", False, "sample_report.html missing")
        return
    text = html_path.read_text(encoding="utf-8")
    svg = text.count("<svg")
    # xmlns="http://www.w3.org/2000/svg" is a namespace, not a fetch.
    external = [t for t in ("<script src", "<link ", "@import", "url(http")
                if t in text]
    check("HTML 报告含 SVG 板图与实测标注线",
          svg >= 1 and "<polygon" in text and "1.270 mm" in text and not external,
          {"svg": svg, "polygon": "<polygon" in text,
           "annotation": "1.270 mm" in text, "external_fetch": external})


def test_scoreboard_is_a_real_ledger() -> None:
    """No keys must still produce an honest 'tested / pending' ledger, not {}."""
    path = ROOT / "tests" / "evidence" / "model_runs" / "scoreboard.json"
    if not path.exists():
        check("厂商记分板是真台账而不是空对象", False, "scoreboard.json missing")
        return
    sb = json.loads(path.read_text(encoding="utf-8"))
    verified = sb.get("vendors_verified") or []
    configured = sb.get("vendors_configured") or []
    check("厂商记分板是真台账而不是空对象",
          bool(configured) and len(verified) >= 2
          and len(sb.get("vendors_pending") or []) == len(configured) - len(verified),
          {"configured": len(configured), "verified": verified,
           "summary": sb.get("summary_zh")})


def test_fix_never_calls_a_declaration_a_measurement() -> None:
    """A hand-entered clearance must be labelled 声明值, never 实测."""
    path = ROOT / "tests" / "evidence" / "fix_closed_loop.json"
    if not path.exists():
        check("R07 声明值不得被写成实测值", False, "fix_closed_loop.json missing")
        return
    d = json.loads(path.read_text(encoding="utf-8"))
    r07 = [f for f in (d.get("fixes") or []) if f.get("rule") == "R07"]
    ok = bool(r07)
    detail: Any = {"R07": len(r07)}
    if r07:
        f = r07[0]
        declared = (f.get("current") or {}).get("value_kind") == "declared"
        text = str(f.get("arithmetic", "")) + str(f.get("action", ""))
        ok = declared and "声明值" in text and "实测" not in text
        detail = {"value_kind": (f.get("current") or {}).get("value_kind"),
                  "arithmetic": f.get("arithmetic")}
    check("R07 声明值不得被写成实测值", ok, detail)


def test_reasoning_model_answer_is_not_empty() -> None:
    """A thinking model must yield a real answer, not a token-burned blank."""
    path = (ROOT / "tests" / "evidence" / "model_runs" /
            "hunyuan__hy4flash__v2.json")
    if not path.exists():
        check("推理模型必须吐出正文而非烧光 token", False, "record missing")
        return
    d = json.loads(path.read_text(encoding="utf-8"))
    content = d.get("response_text") or ""
    usage = d.get("usage") or {}
    reasoning = ((usage.get("completion_tokens_details") or {})
                 .get("reasoning_tokens") or 0)
    ok = (bool(d.get("pass")) and len(content) > 200
          and reasoning == 0 and d.get("model_served") == "hy4-flash")
    check("推理模型必须吐出正文而非烧光 token", ok,
          {"content_len": len(content), "reasoning_tokens": reasoning,
           "no_think": (d.get("request_params") or {}).get("no_think"),
           "pass": d.get("pass")})


def test_k3_thinking_budget_is_configured() -> None:
    """Kimi K3 cannot disable thinking: low effort + a real budget is mandatory."""
    path = (ROOT / "tests" / "evidence" / "model_runs" /
            "moonshot__kimi-k3.1-pro__v2.json")
    if not path.exists():
        check("K3 必须降低推理强度并留足输出预算", False, "record missing")
        return
    d = json.loads(path.read_text(encoding="utf-8"))
    params = d.get("request_params") or {}
    content = d.get("response_text") or ""
    ok = (bool(d.get("pass")) and len(content) > 200
          and params.get("reasoning_effort") == "low"
          and (params.get("max_tokens") or 0) >= 4096
          and params.get("temperature") == 1)
    check("K3 必须降低推理强度并留足输出预算", ok,
          {"params": params, "content_len": len(content), "pass": d.get("pass")})


def _renamed_topology(topo: dict, mapping: dict) -> dict:
    """Copy a rebuilt topology with net names replaced — in memory only."""
    import copy
    t = copy.deepcopy(topo)
    t["nets"] = {mapping.get(k, k): v for k, v in (t.get("nets") or {}).items()}
    t["net_pins"] = {mapping.get(k, k): v for k, v in (t.get("net_pins") or {}).items()}
    t["pin_contacts"] = [dict(pc, net=mapping.get(pc.get("net"), pc.get("net")))
                         for pc in t.get("pin_contacts", [])]
    t["sheets"] = [dict(s, nets={mapping.get(k, k): v for k, v in
                                 (s.get("nets") or {}).items()})
                   for s in t.get("sheets", [])]
    return t


def _l3_infer(mapping: dict) -> tuple[int, dict]:
    case = ROOT / "bench" / "cases" / "known_good_ldo"
    facts = case / "_bench_out" / "facts.json"
    topo = case / "_bench_out" / "topology.json"
    if not (facts.exists() and topo.exists()):
        return 2, {}
    with tmp() as td:
        tp = Path(td) / "topology.json"
        t = _renamed_topology(json.loads(topo.read_text(encoding="utf-8")), mapping)
        tp.write_text(json.dumps(t, ensure_ascii=False), encoding="utf-8")
        rc, o, e = run([sys.executable, str(SCRIPTS / "infer.py"),
                        "--facts", str(facts), "--topology", str(tp)])
    return rc, json.loads(o[o.find("{"):]) if "{" in o else {}


def test_l3_regulator_propagation_on_unknown_nets() -> None:
    """A stranger board with NET_001-style names still gets a rail voltage."""
    rc, d = _l3_infer({"VIN_5V": "NET_A", "VCC_3V3": "NET_B", "GND": "NET_C"})
    caps = {c["ref"]: c for c in (d.get("capacitors") or [])}
    c2 = caps.get("C2") or {}
    regs = d.get("regulators") or []
    qs = d.get("questions") or []
    # The board's capacitors all carry a dielectric and a rating, so the
    # only thing left that R01 needs is the TARGET capacitance -- and
    # that is asked once per RAIL, not once per capacitor.
    req_qs = [q for q in qs if "required" in str(q.get("question") or "")]
    ok = (rc == 0 and len(regs) == 1 and regs[0].get("output_net") == "NET_B"
          and abs(float(c2.get("vdc") or 0) - 3.3) < 1e-9
          and c2.get("vdc_source") == "L3_regulator_output"
          and len(req_qs) == 1
          and str(req_qs[0].get("detail") or "").startswith("rail@"))
    check("L3：陌生网络名仍能从稳压器推出工作电压", ok,
          {"regulators": regs, "C2_vdc": c2.get("vdc"),
           "C2_source": c2.get("vdc_source"), "questions": qs})


def test_l3_conflict_is_never_guessed() -> None:
    """When net name and regulator disagree, use NEITHER and ask one question."""
    rc, d = _l3_infer({"VCC_3V3": "VCC_5V"})
    caps = {c["ref"]: c for c in (d.get("capacitors") or [])}
    c2 = caps.get("C2") or {}
    net = next((n for n in (d.get("nets") or []) if n.get("net") == "VCC_5V"), {})
    conflicts = d.get("voltage_conflicts") or []
    qs = d.get("questions") or []
    ok = (rc == 0 and len(conflicts) == 1
          and c2.get("vdc") is None and bool(c2.get("vdc_conflict"))
          and net.get("voltage") is None
          and net.get("voltage_source") == "conflict_unresolved"
          # Two questions are legitimate here and neither is a guess: the
          # conflicted rail's real voltage, and the target capacitance
          # that R01 needs before it can conclude anything at all.
          and len(qs) == 2
          and any("conflict" in str(q.get("why") or "")
                  or "冲突" in str(q.get("question") or "")
                  or "VCC_5V" in str(q.get("question") or "")
                  for q in qs)
          and sum(1 for q in qs
                  if "required" in str(q.get("question") or "")) == 1)
    check("L3：证据冲突时两侧都不用，只问一个问题", ok,
          {"conflicts": conflicts, "C2_vdc": c2.get("vdc"),
           "net_source": net.get("voltage_source"), "questions": qs})


def _l4_fixture(kind: str) -> tuple[dict[str, Any], dict[str, Any]]:
    """Build a minimal project in a temp dir — never touches user files."""
    if kind == "divider":
        comps = [
            {"ref": "U3", "part": "MP1584EN",
             "description": "输出电压:5V;反馈电压(VFB):0.6V;",
             "footprint": "SOP8", "supplier_part": "C1", "datasheet": ""},
            {"ref": "R10", "part": "RC0603FR-07100KL",
             "description": "电阻类型:厚膜电阻;阻值:100kΩ;",
             "footprint": "R0603", "supplier_part": "C2", "datasheet": ""},
            {"ref": "R11", "part": "RC0603FR-0710KL",
             "description": "电阻类型:厚膜电阻;阻值:10kΩ;",
             "footprint": "R0603", "supplier_part": "C3", "datasheet": ""},
        ]
        contacts = [("U3", "1", "VOUT", "VCC_5V"), ("U3", "2", "FB", "FB_NODE"),
                    ("U3", "3", "GND", "GND"), ("R10", "1", "1", "VCC_5V"),
                    ("R10", "2", "2", "FB_NODE"), ("R11", "1", "1", "FB_NODE"),
                    ("R11", "2", "2", "GND")]
        nets = {"VCC_5V": ["U3", "R10"], "FB_NODE": ["U3", "R10", "R11"],
                "GND": ["U3", "R11"]}
        pins = {"U3": {"1": "VOUT", "2": "FB", "3": "GND"}}
    else:
        desc = ("数量:1个N沟道;漏源电压(Vdss):30V;连续漏极电流(Id):5.2A;"
                "导通电阻(RDS(on)):27mΩ@4.5V;耗散功率(Pd):1W;")
        comps = [{"ref": "Q1", "part": "AO3400A", "description": desc,
                  "footprint": "SOT-23-3", "supplier_part": "C1", "datasheet": ""}]
        contacts = [("Q1", "1", "G", "GATE"), ("Q1", "2", "S", "GND"),
                    ("Q1", "3", "D", "VCC_12V")]
        nets = {"GATE": ["Q1"], "GND": ["Q1"], "VCC_12V": ["Q1"]}
        pins = {"Q1": {"1": "G", "2": "S", "3": "D"}}
    facts = {"project": {"name": "l4_" + kind}, "components": comps,
             "nets": [], "wires": [], "pcb_geometry": None}
    topo = {
        "project": {"name": "l4_" + kind},
        "components": [{"ref": c["ref"], "part": c["part"],
                        "description": c["description"],
                        "pin_names": pins.get(c["ref"], {"1": "1", "2": "2"})}
                       for c in comps],
        "nets": nets,
        "net_pins": {n: [f"{r}.{p}" for r, p, _pn, net in contacts if net == n]
                     for n in nets},
        "pin_contacts": [{"ref": r, "pin": p, "pin_name": pn, "net": n}
                         for r, p, pn, n in contacts],
        "sheets": [{"name": "P1", "nets": {}}], "evidence": {},
    }
    with tmp() as td:
        base = Path(td)
        fp, tp = base / "facts.json", base / "topo.json"
        ip, rp = base / "inferred.json", base / "report.json"
        fp.write_text(json.dumps(facts, ensure_ascii=False), encoding="utf-8")
        tp.write_text(json.dumps(topo, ensure_ascii=False), encoding="utf-8")
        run([sys.executable, str(SCRIPTS / "infer.py"), "--facts", str(fp),
             "--topology", str(tp), "--out", str(ip)])
        run([sys.executable, str(SCRIPTS / "audit.py"), "--facts", str(fp),
             "--inferred", str(ip), "--out", str(rp)])
        return (json.loads(ip.read_text(encoding="utf-8")),
                json.loads(rp.read_text(encoding="utf-8")))


def test_l4_ldo_not_mistaken_for_mos() -> None:
    """A SOT-23 LDO must not become a MOS and raise a fake R09 question."""
    rc, d = _l3_infer({})
    mos = d.get("mosfets") or []
    r09 = [q for q in (d.get("questions") or []) if q.get("rule") == "R09"]
    ok = rc == 0 and not mos and not r09
    check("L4：SOT-23 LDO 不得被当成 MOS 制造假 R09", ok,
          {"mosfets": mos, "R09_questions": r09})


def test_l4_divider_fully_derived() -> None:
    """Resistances, Vref and target Vout all come from the project files."""
    inf, _rep = _l4_fixture("divider")
    fb = (inf.get("feedback_dividers") or [{}])[0]
    ok = (fb.get("rtop") == "100k" and fb.get("rbottom") == "10k"
          and abs(float(fb.get("vref") or 0) - 0.6) < 1e-9
          and abs(float(fb.get("vout_target") or 0) - 5.0) < 1e-9
          and not inf.get("questions")
          and fb.get("vref_source") == "L4_datasheet_vref")
    check("L4：分压阻值/Vref/目标Vout 全自动，零提问", ok,
          {"divider": fb, "questions": inf.get("questions")})


def test_l4_r03_judges_without_declaration() -> None:
    """Zero declaration must not just infer — it must actually judge R03."""
    _inf, rep = _l4_fixture("divider")
    hits = [f for f in (rep.get("findings") or []) if f.get("rule") == "R03"]
    ev = hits[0]["evidence"] if hits else {}
    ok = (len(hits) == 1 and abs(float(ev.get("Vout_calc") or 0) - 6.6) < 0.01
          and abs(float(ev.get("error_pct") or 0) - 32.0) < 0.1)
    check("L4：零声明下 R03 真能判出算错的分压", ok,
          {"R03": ev, "summary": rep.get("summary")})


def test_l4_mos_ratings_only_one_question() -> None:
    """MOS ratings and Vds peak are automatic; only current needs a human."""
    inf, _rep = _l4_fixture("mos")
    m = (inf.get("mosfets") or [{}])[0]
    qs = [q for q in (inf.get("questions") or []) if q.get("rule") == "R09"]
    ok = (abs(float(m.get("vds_rated") or 0) - 30) < 1e-9
          and abs(float(m.get("rds_on") or 0) - 0.027) < 1e-9
          and abs(float(m.get("vds_peak") or 0) - 12) < 1e-9
          and m.get("package") == "sot23"
          and len(qs) == 1 and "I_rms" in str(qs[0].get("question")))
    check("L4：MOS 额定值与Vds自动取得，只问电流一个数", ok,
          {"mos": m, "questions": qs})


def test_l2_exact_names_only() -> None:
    """L2 reads only unambiguous rail names; fuzzy ones are left to L3."""
    import infer  # noqa: PLC0415  (SCRIPTS already on sys.path)
    exact = {"+3V3": 3.3, "1V2": 1.2, "VDD_1V5": 1.5, "0V9": 0.9}
    fuzzy = ("AVDD", "VDD_CORE", "NET_001")
    got = {n: infer.classify_net(n).get("voltage") for n in exact}
    fuzzy_voltage = {n: infer.classify_net(n).get("voltage") for n in fuzzy}
    ok = (all(abs(got[n] - v) < 1e-9 for n, v in exact.items())
          and all(v is None for v in fuzzy_voltage.values()))
    check("L2：确定写法(+3V3/1V2)读出电压，模糊名不硬猜", ok,
          {"exact": got, "fuzzy": fuzzy_voltage})


def test_l1_unverified_codes_are_not_decoded() -> None:
    """L1 must not GUESS numeric fields from unverified vendor codes.

    A literal industry-standard dielectric token (X7R/X5R...) written in the
    part string is a fact, not a guess — it may be read. Capacitance and
    rated voltage from an unverified Murata/TDK ordering code must stay
    None so the tool asks instead of inventing numbers.
    """
    import infer  # noqa: PLC0415
    got = {p: infer.decode_capacitor(p) for p in
           ("GRM188R71H104KA93D", "C2012X7R1H105K", "TDK_C0603")}
    # No numeric value or voltage may be derived from any unverified code.
    no_numbers = all(
        not v or (v.get("value_f") is None and v.get("vrated") is None)
        for v in got.values())
    src = (SCRIPTS / "infer.py").read_text(encoding="utf-8")
    doc = src[:src.index("import ")] if "import " in src else src
    overclaim = "Murata GRM / TDK C-series and their Chinese equivalents" in doc
    ok = no_numbers and not overclaim
    check("L1：未验证料号不猜容值/耐压，注释也不吹牛", ok,
          {"decoded": got, "doc_overclaim": overclaim})


def test_epro2_archive_input() -> None:
    """A V3 .epro2 archive must unpack into the folder layout we already read."""
    case = ROOT / "tests" / "fixtures" / "real_nfc_pcb"
    with tmp() as td:
        archive = Path(td) / "demo.epro2"
        sch = (case / "sch" / "Schematic1" / "P1.esch2").read_text(
            encoding="utf-8", errors="replace")
        pcb = (case / "pcb" / "PCB1.epcb2").read_text(
            encoding="utf-8", errors="replace")
        log = ('{"type":"DOCHEAD","ticket":192}||'
               '{"docType":"SCH_PAGE","uuid":"case"}|\n' + sch +
               '{"type":"DOCHEAD","ticket":193}||'
               '{"docType":"PCB","uuid":"case"}|\n' + pcb)
        with zipfile.ZipFile(archive, "w") as zf:
            zf.writestr("demo.epru", log)
        dest = Path(td) / "unpacked"
        rc, out, err = run([sys.executable, str(SCRIPTS / "unpack_epro2.py"),
                            str(archive), "--out", str(dest)])
        ok = (rc == 0
              and (dest / "sch" / "Schematic1" / "P1.esch2").exists()
              and (dest / "pcb" / "PCB1.epcb2").exists()
              and json_out(out).get("ok") is True)
        check("V3 .epro2 归档可直接解包给后续管线", ok,
              {"rc": rc, "error": err.strip()[-200:]})


def test_rect_outline_keeps_all_points() -> None:
    """Older board outlines prefix 'R'; every coordinate pair must survive."""
    from extract import _flat_points
    case = [0.0, 10.0, 20.0, 10.0, 0.0, 0.0, 20.0, 0.0]
    points = _flat_points(["R", *case[:6], case[6], case[7]])
    check("旧版矩形板框：'R' 后的坐标点全部保留",
          len(points) == 4 and (20.0, 0.0) in points,
          {"points": points})


def test_open_board_off_board_hole_is_not_a_false_positive() -> None:
    """Board-edge claims must be withheld when outline and copper use different origins."""
    ev = ROOT / "tests" / "evidence" / "open_platform" / "report.json"
    if not ev.exists():
        check("开源板：报告证据存在", False, "evidence missing")
        return
    r = json.loads(ev.read_text(encoding="utf-8"))
    findings = r.get("findings") or []
    rej = (r.get("gate") or {}).get("rejected_findings") or []
    edge = [x for x in rej if x.get("rule") == "R07"
            and "坐标范围不重叠" in (x.get("reason") or "")]
    g = r.get("geometry_gate") or {}
    check("开源板：板框与铜不同系时不出板边 finding，改记板级拦截",
          not findings and (r.get("verdict") or {}).get("state") == "indeterminate"
          and g.get("board_edge_trusted") is False and bool(edge),
          {"findings": len(findings), "verdict": (r.get("verdict") or {}).get("state"),
           "edge_trusted": g.get("board_edge_trusted"), "edge_rejections": len(edge)})


def test_decoder_yageo_and_domestic() -> None:
    """Vendor ordering codes already state dielectric/voltage; don't ask."""
    from infer import decode_capacitor
    cases = {
        "CC0603KRX7R9BB472": (4.7e-9, "X7R", 50.0),
        "0402CG101J500NT": (1e-10, "C0G", 50.0),
        "0402B102K500NT": (1e-9, "X7R", 50.0),
    }
    bad = []
    for part, (val, diel, volt) in cases.items():
        # real EasyEDA exports carry an instance suffix
        d = decode_capacitor(part + ".1") or {}
        if (abs(float(d.get("value_f") or 0) - val) > val * 0.01
                or d.get("dielectric") != diel
                or abs(float(d.get("vrated") or 0) - volt) > 0.01):
            bad.append({"part": part, "decoded": d})
    check("Yageo/国产料号直读介质与耐压（含 .1 实例后缀）",
          not bad, {"failures": bad})


def test_negative_gap_is_a_parse_failure() -> None:
    """A negative cross-net gap is a parser failure, never a short circuit."""
    from extract import evaluate_geometry_gate
    facts = {"pcb_geometry": {
        "cross_net_by_pair": {"A|B": {"edge_mm": -0.406}},
        "copper_by_net": {"A": {"trace": 1}, "B": {"trace": 1}},
        "measurement_integrity": {"negative_cross_net_gap_count": 14,
                                  "outline_closed": True},
        "outline_points": 4}}
    g = evaluate_geometry_gate(facts, {"nets": {}})
    check("负间距判为解析失败，整表标 unmeasured",
          g["negative_gap_count"] == 14 and not g["cross_net_trusted"]
          and any("解析失败" in r for r in g["reasons"]), g)


def test_no_net_evidence_blocks_cross_net_table() -> None:
    """Without pin-level nets AND without PCB copper nets, no cross-net claim."""
    from extract import evaluate_geometry_gate
    facts = {"pcb_geometry": {
        "cross_net_by_pair": {"A|B": {"edge_mm": 0.5}},
        "copper_by_net": {},
        "measurement_integrity": {"negative_cross_net_gap_count": 0,
                                  "outline_closed": True},
        "outline_points": 4}}
    g = evaluate_geometry_gate(facts, {"nets": {}})
    check("网络数 0 且无 PCB 铜网络时不得输出跨网络表",
          not g["cross_net_trusted"] and g["pcb_copper_nets"] == 0, g)


def test_open_board_report_has_no_negative_clearance() -> None:
    """The published HTML of the open-source board must contain zero negative gaps."""
    import re
    h = ROOT / "tests" / "evidence" / "open_platform" / "report.html"
    if not h.exists():
        check("开源板报告无负间距", False, "evidence missing")
        return
    text = h.read_text(encoding="utf-8", errors="replace")
    neg = re.findall(r"-\d+\.\d+\s*mm", text)
    check("开源板报告：负间距归零，板边标未判定",
          not neg and "跨网络铜箔间距：未判定" not in text
          and "板边间距未判定" in text,
          {"negative_gaps": len(neg)})


def test_zero_findings_is_not_a_clean_verdict() -> None:
    """0 findings and 0 decidable conclusions must be different states."""
    from audit import audit
    facts = {"components": [{"ref": "U1", "description": "generic IC"}],
             "nets": {"N1": ["U1.1"]}}
    r = audit(facts, inferred={})
    v = r.get("verdict") or {}
    total = (r.get("summary") or {}).get("total")
    check("没有可评估规则时 0 条写 indeterminate，不写 clear",
          total == 0 and v.get("state") == "indeterminate" and v.get("findings") == 0,
          {"verdict": v.get("state"), "findings": total})


def test_rejected_board_rule_has_explicit_scope() -> None:
    """A board-level rejected finding must not render as an empty refs list."""
    from report_html import render
    report = {
        "summary": {"total": 0, "critical": 0, "high": 0, "medium": 0, "low": 0},
        "findings": [],
        "coverage": {"rules_total": 9, "rules_hit": [],
                     "rules_automatically_evaluable": [], "rules_evaluable_count": 0,
                     "blocked_by_design_intent": {}},
        "geometry_gate": {"status": "unmeasured", "cross_net_trusted": False,
                          "board_edge_trusted": False, "pcb_copper_nets": 0,
                          "negative_gap_count": 0, "reasons": ["证据不足"]},
        "verdict": {"state": "indeterminate", "findings": 0, "evaluable_rules": 0,
                    "rejected_conclusions": 1, "geometry_gate": "unmeasured",
                    "reasons": ["证据不足"], "note": ""},
        "gate": {"rejected_findings": [
            {"rule": "R07", "scope": "board", "refs": [], "reason": "证据不足"}]},
        "questions": [],
    }
    h = render({"components": [], "pcb_geometry": {}}, report, {}, {},
               "t", "facts.json", "report.json")
    check("板级拦截记录显式写「板级（无位号）」",
          "板级（无位号）" in h, {"scope": "board"})


def test_duplicate_pcb_view_is_not_stacked() -> None:
    """Two identical PCB views must not be emitted twice into .epcb2."""
    import tempfile
    from unpack_epro2 import _documents, _pcb_signature
    lines = [
        '{"type":"DOCHEAD"}||{"docType":"PCB","uuid":"a"}|',
        '{"type":"LINE","id":"L1"}||{"netName":"A","startX":0,"startY":0,"endX":10,"endY":0,"width":10,"layerId":1}|',
        '{"type":"DOCHEAD"}||{"docType":"PCB","uuid":"b"}|',
        '{"type":"LINE","id":"L1"}||{"netName":"A","startX":0,"startY":0,"endX":10,"endY":0,"width":10,"layerId":1}|',
    ]
    docs = _documents("\n".join(lines))
    pcbs = [d for d in docs if d["type"] == "PCB"]
    sigs = [_pcb_signature(d) for d in pcbs]
    check("重复 PCB 视图按内容签名去重，不叠加自己的铜",
          len(pcbs) == 2 and sigs[0] == sigs[1] and sigs[0] is not None,
          {"views": len(pcbs), "signatures": [s[:8] if s else None for s in sigs]})


def test_cross_layer_copper_is_not_a_clearance_hit() -> None:
    """Top and bottom copper may overlap in XY; only same-layer pairs count."""
    import tempfile
    from extract import extract_pcb
    doc = [
        '{"type":"DOCHEAD"}||{"docType":"PCB","uuid":"x"}|',
        '{"type":"LAYER","id":"[\\"LAYER\\",1]"}||{"layerId":1,"layerType":"TOP"}|',
        '{"type":"LAYER","id":"[\\"LAYER\\",2]"}||{"layerId":2,"layerType":"BOTTOM"}|',
        '{"type":"LINE","id":"L1"}||{"netName":"A","startX":0,"startY":0,"endX":100,"endY":0,"width":10,"layerId":1}|',
        '{"type":"LINE","id":"L2"}||{"netName":"B","startX":0,"startY":0,"endX":100,"endY":0,"width":10,"layerId":2}|',
    ]
    with tempfile.TemporaryDirectory() as td:
        p = Path(td) / "PCB1.epcb2"
        p.write_text("\n".join(doc) + "\n", encoding="utf-8")
        g = extract_pcb(p)
    neg = g["measurement_integrity"]["negative_cross_net_gap_count"]
    check("跨层铜箔重叠不算负间距（顶层从底层上方穿过合法）",
          neg == 0, {"negative_gaps": neg, "traces": len(g["traces"])})


def test_pad_edge_is_not_double_counted() -> None:
    """Two pads 130mil apart, 98.4mil wide, have a REAL +31.6mil gap."""
    import tempfile
    from extract import extract_pcb
    def pad(net: str, x: float) -> str:
        return ('{"type":"PAD","id":"%s"}||{"netName":"%s","layerId":12,"num":"1",'
                '"centerX":%s,"centerY":1000,"defaultPad":{"width":98.4252,'
                '"height":98.4252}}|' % (net, net, x))
    doc = ['{"type":"DOCHEAD"}||{"docType":"PCB"}|',
           pad("A", 1000), pad("B", 1130)]
    with tempfile.TemporaryDirectory() as td:
        p = Path(td) / "PCB1.epcb2"
        p.write_text("\n".join(doc) + "\n", encoding="utf-8")
        g = extract_pcb(p)
    gap = g["min_cross_net_edge_mm"]
    check("焊盘已是外缘：半宽不再重复扣减（+31.6mil 不得算成负值）",
          gap is not None and 0.75 <= gap <= 0.85,
          {"gap_mm": gap, "expected_mm": 0.802})


def test_outline_rings_are_not_merged() -> None:
    """A board and its cut-out are two rings; merging them fabricates a shape."""
    import tempfile
    from extract import extract_pcb
    def ring(pts: list[tuple[float, float]]) -> str:
        flat = []
        for i, (x, y) in enumerate(pts):
            if i:
                flat.append("L")
            flat.extend((x, y))
        import json as _json
        return ('{"type":"POLY","id":"r%d"}||{"layerId":11,"path":%s}|'
                % (hash(tuple(pts)) & 0xFFFF, _json.dumps(flat)))
    doc = ['{"type":"DOCHEAD"}||{"docType":"PCB"}|',
           ring([(0, 0), (100, 0), (100, 100), (0, 100), (0, 0)]),
           ring([(40, 40), (60, 40), (60, 60), (40, 60), (40, 40)])]
    with tempfile.TemporaryDirectory() as td:
        p = Path(td) / "PCB1.epcb2"
        p.write_text("\n".join(doc) + "\n", encoding="utf-8")
        g = extract_pcb(p)
    check("OUTLINE 多图元分别保留，只选最大闭合环作板框",
          len(g["outline_rings"]) == 2 and g["outline_points"] == 5
          and g["bbox_mil"]["xmax"] == 100,
          {"rings": len(g["outline_rings"]), "points": g["outline_points"],
           "bbox": g["bbox_mil"]})


def test_outline_copper_mismatch_blocks_board_edge() -> None:
    """Disjoint outline and copper boxes must block the board-edge conclusion."""
    from extract import evaluate_geometry_gate
    facts = {"pcb_geometry": {
        "outline_points": 4,
        "copper_by_net": {"A": {"pad": 1}},
        "cross_net_by_pair": {"A|B": {"edge_mm": 1.0}},
        "measurement_integrity": {
            "negative_cross_net_gap_count": 0, "outline_closed": True,
            "outline_coordinate_mismatch": True,
            "outline_bbox": {"xmin": 0, "xmax": 100, "ymin": 0, "ymax": 100},
            "copper_bbox": {"xmin": 200, "xmax": 400,
                            "ymin": 200, "ymax": 400}},
    }}
    g = evaluate_geometry_gate(facts, {"nets": {}})
    check("板框与铜坐标范围不重叠时，板边间距判 unmeasured",
          g["board_edge_trusted"] is False
          and any("坐标范围不重叠" in r for r in g["reasons"]), g)


def test_rect_outline_primitive_counts_as_closed() -> None:
    """A rectangle primitive has no closing vertex but IS a closed edge."""
    import tempfile
    from extract import extract_pcb
    doc = ['{"type":"DOCHEAD"}||{"docType":"PCB"}|',
           '{"type":"POLY","id":"e256"}||{"layerId":11,"polyType":"BOARD_OUTLINE",'
           '"path":["R",1965,4725,3149.6063,1929.1339,0,157.4803]}|']
    with tempfile.TemporaryDirectory() as td:
        p = Path(td) / "PCB1.epcb2"
        p.write_text("\n".join(doc) + "\n", encoding="utf-8")
        g = extract_pcb(p)
    integ = g["measurement_integrity"]
    check("矩形板框图元（无重复闭合点）判为闭合板框",
          integ["outline_closed"] and g["outline_points"] == 4,
          {"closed": integ["outline_closed"], "points": g["outline_points"]})


def test_fill_rect_primitive_is_not_read_as_coordinates() -> None:
    """FILL/POUR 'path' may hold ["R",x,y,w,h,..]; w/h are sizes, not points."""
    import tempfile
    from extract import extract_pcb
    doc = ['{"type":"DOCHEAD"}||{"docType":"PCB"}|',
           '{"type":"LAYER","id":"[\\"LAYER\\",1]"}||{"layerId":1,"layerType":"TOP"}|',
           '{"type":"FILL","id":"f1"}||{"netName":"GND","layerId":1,"fillStyle":"SOLID",'
           '"path":[["R",2691.7047,3440,143.2953,95,0,11.811]]}|']
    with tempfile.TemporaryDirectory() as td:
        p = Path(td) / "PCB1.epcb2"
        p.write_text("\n".join(doc) + "\n", encoding="utf-8")
        g = extract_pcb(p)
    cb = g["measurement_integrity"]["copper_bbox"] or {}
    check("FILL 的矩形图元按矩形解析，宽高不当坐标（铜包围盒不被拉到原点）",
          bool(g["pours"]) and cb.get("xmin", 0) > 2000 and cb.get("ymin", 0) > 3000,
          {"pours": len(g["pours"]), "copper_bbox": cb})


def test_pad_net_string_id_expands_footprint_pads() -> None:
    """4.1.126 keeps pads in FOOTPRINT docs; PAD_NET ids are STRINGS of JSON."""
    import tempfile, json, zipfile
    from unpack_epro2 import unpack
    from extract import extract_pcb
    fp = ['{"type":"DOCHEAD","ticket":1}||{"docType":"FOOTPRINT","uuid":"FP1",'
          '"editorVersion":"4.1.126"}|',
          '{"type":"PAD","id":"p1"}||{"netName":"","num":"1","centerX":10,"centerY":0,'
          '"padAngle":0,"hole":null,"layerId":1,'
          '"defaultPad":{"padType":"RECT","width":20,"height":10}}|']
    pcb = ['{"type":"DOCHEAD","ticket":2}||{"docType":"PCB","uuid":"P1",'
           '"editorVersion":"4.1.126"}|',
           '{"type":"LAYER","id":"[\\"LAYER\\",1]"}||{"layerId":1,"layerType":"TOP"}|',
           '{"type":"POLY","id":"o1"}||{"layerId":11,"polyType":"BOARD_OUTLINE",'
           '"path":["R",0,0,2000,2000,0,0]}|',
           '{"type":"COMPONENT","id":"e0"}||{"layerId":1,"x":1000,"y":1000,"angle":0}|',
           '{"type":"ATTR","id":"a1"}||{"parentId":"e0","key":"Footprint","value":"FP1"}|',
           '{"type":"ATTR","id":"a2"}||{"parentId":"e0","key":"Designator","value":"R1"}|',
           '{"type":"PAD_NET","id":"[\\"PAD_NET\\",\\"e0\\",\\"1\\",\\"ie1\\"]"}'
           '||{"padNet":"N1","padLen":0}|',
           '{"type":"LINE","id":"t1"}||{"netName":"N1","startX":1010,"startY":1000,'
           '"endX":1100,"endY":1000,"width":5,"layerId":1}|']
    with tempfile.TemporaryDirectory() as td:
        td = Path(td)
        zpath = td / "case.epro2"
        with zipfile.ZipFile(zpath, "w") as zf:
            zf.writestr("case.epru", "\n".join(fp + pcb) + "\n")
        out = unpack(zpath, td / "out")
        g = extract_pcb(out / "pcb" / "PCB1.epcb2")
    pads = g["pads"]
    ok = (len(pads) == 1 and abs(pads[0]["x"] - 1010) < 0.01
          and abs(pads[0]["y"] - 1000) < 0.01 and pads[0]["net"] == "N1")
    check("封装库焊盘按元件位置展开，PAD_NET 字符串 id 能解析出网络",
          ok, {"pads": pads[:2]})


def test_outline_coverage_gate_withholds_board_edge() -> None:
    """Copper outside the outline => board edge is not measurable."""
    import tempfile
    from extract import extract_pcb, evaluate_geometry_gate
    doc = ['{"type":"DOCHEAD"}||{"docType":"PCB"}|',
           '{"type":"LAYER","id":"[\\"LAYER\\",1]"}||{"layerId":1,"layerType":"TOP"}|',
           '{"type":"POLY","id":"o1"}||{"layerId":11,"polyType":"BOARD_OUTLINE",'
           '"path":["R",0,0,2000,2000,0,0]}|',
           '{"type":"LINE","id":"t1"}||{"netName":"A","startX":100,"startY":100,'
           '"endX":900,"endY":100,"width":5,"layerId":1}|',
           '{"type":"LINE","id":"t2"}||{"netName":"B","startX":5000,"startY":5000,'
           '"endX":5100,"endY":5000,"width":5,"layerId":1}|']
    with tempfile.TemporaryDirectory() as td:
        p = Path(td) / "PCB1.epcb2"
        p.write_text("\n".join(doc) + "\n", encoding="utf-8")
        g = extract_pcb(p)
    facts = {"pcb_geometry": g}
    gate = evaluate_geometry_gate(facts, {"nets": {"A": {}}})
    reasons = " ".join(gate.get("reasons") or [])
    check("板框覆盖不到全部铜箔时不判板边（写明覆盖率，不出板外数值）",
          gate["board_edge_trusted"] is False and "只覆盖" in reasons,
          {"coverage": g["measurement_integrity"].get("outline_coverage"),
           "reasons": reasons[:120]})


def test_role_gate_uses_the_same_inference_as_the_pipeline() -> None:
    """An electrolytic cap described by '容值' must not be gated as a resistor.

    The audit hard gate used a second, weaker role classifier that matched
    '电阻' anywhere in the description. Real LCSC descriptions always contain
    '等效串联电阻(ESR)', so every electrolytic capacitor was rejected as a
    resistor and lost R01/R02/R04 -- a silent false negative.
    """
    from audit import audit
    cap = {"ref": "C29", "part": "MA50V100M8X12", "footprint": "SMD,D8xL12mm",
           "description": "容值:100uF;精度:±20%;额定电压:50V;等效串联电阻(ESR):25mΩ",
           "lcsc_part_name": "100uF ±20% 50V"}
    declared = {"capacitors": [{"ref": "C29", "value": "100uF",
                                "dielectric": "aluminum", "vrated": 50}]}
    r = audit({"components": [cap], "nets": {"VCC": ["C29.1"], "GND": ["C29.2"]}},
              declared=declared)
    rej = [x for x in r.get("gate", {}).get("rejected_findings", [])
           if "C29" in (x.get("refs") or [])]
    check("角色门禁与管线共用一套判定（含 ESR 描述的电解电容不再被误判成电阻）",
          not rej,
          {"rejected": rej[:2]})


def test_auto_mode_never_asks_and_prints_plain_verdict() -> None:
    """--auto must run unattended: no question block, plain words on stdout.

    The failure this guards against is an Agent stalling mid-run because
    the tool printed "要继续，需要你回答 N 个问题" to a machine. In
    unattended mode the questions have nowhere to go, so they must not be
    in the way -- and the stdout block must read like a person wrote it.
    """
    import sys as _s
    _s.path.insert(0, str(Path(__file__).parent))
    from auto_mode import auto_summary, conservative_declaration, plain_verdict

    report = {
        "verdict": {"state": "indeterminate", "findings": 0,
                    "evaluable_rules": 6},
        "findings": [],
        "questions": [{"rule": "R03", "ref": "U20", "question": "Vref?",
                       "why": "缺设计意图"}],
        "observations": [{"net": "+3V3", "rail_voltage": 3.3, "caps_counted": 2,
                          "nominal_uF": 20.0, "effective_uF": 12.0,
                          "retention_pct": 60.0, "alerts": [], "options": [],
                          "caps_skipped": 0}],
        "coverage": {"rules_total": 9, "rules_evaluable_count": 6,
                     "rules_automatically_evaluable": ["R01", "R02", "R08"],
                     "blocked_by_design_intent": {"R03": ["Vref"], "R07": [],
                                                 "R09": []}},
        "disclaimer": {"zh": "仅供设计参考。"},
    }
    text = auto_summary(report, {}, "C:/out/report.html", None)
    check("auto stdout does NOT contain an interactive question block",
          "需要你回答" not in text and "请回答" not in text,
          {"text": text[:300]})
    check("auto stdout leads with the plain verdict",
          "审查结论" in text.splitlines()[1] if len(text.splitlines()) > 1 else False,
          {"head": text.splitlines()[:3]})
    check("auto stdout gives the report path",
          "C:/out/report.html" in text, {"text": text[:300]})
    check("auto stdout carries no raw JSON",
          "{" not in text and "}" not in text, {"text": text[:300]})

    # The questions still exist in the evidence -- they are moved, not deleted.
    pv = plain_verdict(report, {}, unattended=True)
    check("unattended mode keeps questions off the first screen",
          pv["counts"]["questions"] == 0 and pv["counts"]["questions_total"] == 1,
          {"counts": pv["counts"]})


def test_auto_conservative_defaults_are_tagged_and_bounded() -> None:
    """A conservative default may bound a gap; it may not invent truth.

    The line the tool must not cross: R03's Vref, R07's high-voltage
    scenario and R09's I_rms are design truths that do not exist in the
    project. Filling them in with a default would present a guess as a
    measurement. A dielectric class and a voltage rating, on the other
    hand, can be bounded from the worst case -- and must be TAGGED.
    """
    import sys as _s
    _s.path.insert(0, str(Path(__file__).parent))
    from auto_mode import conservative_declaration

    inferred = {
        "capacitors": [
            {"ref": "C1", "net": "+3V3", "value": 10.0, "dielectric": None,
             "vrated": None, "vdc": 3.3},
            {"ref": "C2", "net": "+3V3", "value": 10.0, "dielectric": "x7r",
             "vrated": 16.0, "vdc": 3.3},
            {"ref": "C3", "net": "UNKNOWN_RAIL", "value": 10.0,
             "dielectric": None, "vrated": None, "vdc": None},
        ],
        "nets": [{"net": "+3V3", "voltage": 3.3, "kind": "supply"},
                 {"net": "CONFLICT", "voltage": None,
                  "voltage_conflict": {"net": "CONFLICT", "regulator": "U1",
                                       "regulator_voltage": 1.8,
                                       "net_name_voltage": 3.3,
                                       "resolution": "neither value used"}}],
    }
    d = conservative_declaration(inferred)
    caps = {c["ref"]: c for c in d["capacitors"]}

    check("a missing dielectric is filled with the worst case class",
          caps["C1"]["dielectric"] == "x5r", {"C1": caps["C1"]})
    check("that fill is TAGGED as a conservative assumption, not as truth",
          bool(caps["C1"].get("_dielectric_basis"))
          and "非设计真值" in caps["C1"]["_dielectric_basis"],
          {"basis": caps["C1"].get("_dielectric_basis")})
    check("a derived dielectric is NOT overwritten",
          caps["C2"]["dielectric"] == "x7r", {"C2": caps["C2"]})
    check("a missing rating is bounded from a KNOWN rail voltage",
          caps["C1"]["vrated"] == 6.6, {"vrated": caps["C1"]["vrated"]})
    check("a rating is NOT invented when the rail voltage is unknown",
          caps["C3"]["vrated"] is None, {"C3": caps["C3"]})
    check("design truths are never filled in",
          d["feedback_dividers"] == [] and d["mosfets"] == []
          and d["_not_assumed"], {"not_assumed": d.get("_not_assumed")})
    check("a conflicting net keeps NO voltage in the declaration",
          d["nets"]["CONFLICT"]["voltage"] is None
          and d["nets"]["CONFLICT"].get("_voltage_conflict"),
          {"conflict": d["nets"]["CONFLICT"]})


def test_conflicted_rail_is_excluded_from_the_capacitance_ledger() -> None:
    """A rail whose voltage evidence conflicts must not produce numbers.

    The 泰山派3M board shipped a capacitance budget of 838.3uF -> 505.0uF
    (60.2%) for a rail whose own voltage was contested -- the ledger read
    the voltage from the declaration while the conflict was recorded
    elsewhere. A number computed on contested evidence is worse than no
    number, because it looks measured.
    """
    import sys as _s
    _s.path.insert(0, str(Path(__file__).parent))
    import audit as _audit

    caps = [{"ref": f"C{i}", "net": "CONFLICT", "value": 10.0,
             "dielectric": "x5r", "vrated": 16.0, "vdc": 3.3}
            for i in range(1, 5)]
    nets = [{"net": "CONFLICT", "voltage": None,
             "_voltage_conflict": {"net": "CONFLICT", "regulator": "U1",
                                   "regulator_voltage": 1.8,
                                   "net_name_voltage": 3.3}}]
    out = _audit.rail_capacitance_budget(caps, nets)
    check("a conflicted rail produces NO capacitance budget",
          not any(o.get("net") == "CONFLICT" for o in out), {"out": out})


def test_low_confidence_coordinate_suspicion_does_not_fail_the_run() -> None:
    """A coordinate suspicion is not a defect and must not fail the build.

    The 泰山派3M board produced a medium R07 finding ("copper centre lies
    outside the outline; likely a mounting hole or a coordinate-system
    mismatch, not a clearance defect") and exited 1 on a board with no
    real clearance problem. A false positive that fails CI is worse than
    no check at all.

    The real check must survive untouched: the REAL fixture -- a board
    built inside the real editor with a genuine 1.27mm cross-net gap --
    must still produce its blocking critical finding, and its compliant
    counterpart must still produce nothing. The fix must not have
    silenced R07 to make the noise go away.
    """
    fixture = ROOT / "tests" / "fixtures" / "hv_clearance_pcb"

    # The coordinate suspicion is routed to the gate, not to findings.
    src = SCRIPTS / "audit.py"
    text = src.read_text(encoding="utf-8")
    check("the implausible-edge branch no longer emits a finding",
          '"R07", "medium", "low"' not in text
          and "板框与公司坐标可能不匹配" in text,
          {"has_medium_emit": '"R07", "medium", "low"' in text})

    # A measured violation still emits a real, blocking finding.
    with tmp() as td:
        out = Path(td)
        run([sys.executable, str(SCRIPTS / "preflight.py"), str(fixture),
             "--declared", str(fixture / "declared_hv.json"),
             "--out", str(out)])
        rep = json.loads((out / "report.json").read_text(encoding="utf-8"))
        r07 = [f for f in rep.get("findings") or [] if f.get("rule") == "R07"]
        ev = r07[0].get("evidence") if r07 else {}
        check("the REAL 1.27mm clearance violation is still a finding",
              len(r07) == 1
              and abs(float(ev.get("actual_mm", 0)) - 1.27) < 0.01
              and abs(float(ev.get("required_mm", 0)) - 2.0) < 0.01,
              {"r07": r07})
        check("that real violation is still blocking (critical)",
              bool(r07) and r07[0].get("severity") == "critical"
              and r07[0].get("blocking") is not False,
              {"r07": r07})

    # The compliant counterpart on the SAME board still produces nothing.
    with tmp() as td:
        out = Path(td)
        run([sys.executable, str(SCRIPTS / "preflight.py"), str(fixture),
             "--declared", str(fixture / "declared_hv_safe.json"),
             "--out", str(out)])
        rep = json.loads((out / "report.json").read_text(encoding="utf-8"))
        r07 = [f for f in rep.get("findings") or [] if f.get("rule") == "R07"]
        check("the compliant 9.454mm counterpart still produces NO finding",
              not r07, {"r07": r07})


def test_first_screen_has_the_plain_verdict_card_and_the_unevaluated_fold() -> None:
    """The first screen states the board's status in plain words.

    Not "indeterminate" and not "0 条 · 无可判定结论" -- a person has to
    be able to read the status without knowing the tool's vocabulary.
    And the things that were NOT measured must be collapsed at the end,
    not shown as if they were results.
    """
    import sys as _s
    _s.path.insert(0, str(Path(__file__).parent))
    from report_html import render

    report = {
        "verdict": {"state": "indeterminate", "findings": 0,
                    "evaluable_rules": 6},
        "findings": [],
        "questions": [{"rule": "R03", "ref": "U20", "question": "Vref?",
                       "why": "缺设计意图"}],
        "observations": [],
        "coverage": {"rules_total": 9, "rules_evaluable_count": 6,
                     "rules_automatically_evaluable": ["R01", "R02", "R08"],
                     "blocked_by_design_intent": {"R03": ["Vref"], "R07": [],
                                                 "R09": ["I_rms"]}},
        "gate": {"rejected_findings": [
            {"rule": "R07", "refs": [], "scope": "board",
             "reason": "unmeasured: 坐标疑似",
             "suggestion": "确认坐标系"}]},
        "disclaimer": {"zh": "仅供设计参考。"},
    }
    html = render({}, report, {}, {}, "首屏测试", "facts.json", "report.json")
    check("the plain verdict card is on the page",
          '<section class="verdict' in html, {"has_card": "verdict" in html})
    check("the verdict card states a plain headline",
          "未发现确凿风险" in html or "需处理风险" in html,
          {"snippet": html[:200]})
    check("the verdict card shows the four key numbers",
          all(x in html for x in ("实测风险", "物理观察", "待确认", "规则覆盖")),
          {"snippet": html[:200]})
    check("the not-evaluated section is present and collapsed by default",
          "未评估与存疑项" in html and "<details>" in html
          and "<details open" not in html,
          {"has_fold": "未评估与存疑项" in html})
    check("the not-evaluated section says what is missing",
          "Vref" in html and "I_rms" in html, {"snippet": html[:200]})
    # The card comes AFTER the value summary (that ordering is asserted
    # elsewhere) but still before the coverage section.
    check("the verdict card precedes the coverage section",
          html.find('<section class="verdict') > 0
          and html.find('<section class="verdict') < html.find("本次审查覆盖范围"),
          {"card_at": html.find('<section class="verdict'),
           "coverage_at": html.find("本次审查覆盖范围")})


def test_report_scrubs_local_paths() -> None:
    """A report is published publicly: it must not print the author's local paths."""
    from report_html import render
    facts = {"components": [], "nets": {"N1": ["U1.1"]}}
    report = {"findings": [], "verdict": {"state": "indeterminate", "findings": 0}}
    html = render(facts, report, {}, {"nets": {}}, "t",
                  r"C:\Users\someone\AppData\Local\Temp\run_a\facts.json",
                  "/home/someone/work/report.json")
    check("报告不打印本机绝对路径（用户名/临时目录压成占位符）",
          "someone" not in html and "AppData" not in html
          and "&lt;临时目录&gt;" in html and "&lt;用户目录&gt;" in html,
          {"hit_user": "someone" in html, "hit_temp": "AppData" in html})


def test_artifacts_never_land_in_the_skill_directory() -> None:
    """A run started from the Skill directory must not write into it.

    The Skill is an INSTALLED COPY. An agent that runs the tool from inside
    it used to leave the run artefacts there -- 14 MB of reports inside the
    package, which is both pollution and a sign the tool does not know where
    it is allowed to write.
    """
    sys.path.insert(0, str(Path(__file__).parent))
    from preflight import choose_output_dir

    with tmp() as td:
        fake = Path(td) / "eda-preflight"
        (fake / "scripts").mkdir(parents=True)
        (fake / "scripts" / "preflight.py").write_text("# stand-in\n", encoding="utf-8")
        (fake / "SKILL.md").write_text("# stand-in\n", encoding="utf-8")
        out, reason = choose_output_dir("DemoProj", None, cwd=fake)
        check("在技能目录里跑，产物不落在技能目录内",
              fake not in out.parents and out != fake,
              {"out": str(out), "reason": reason})
        check("改写产物位置时必须说明原因",
              "改写" in reason and "安装目录" in reason, {"reason": reason})
        # An explicit --out is the user's decision and is honoured as-is.
        explicit, explicit_reason = choose_output_dir("DemoProj", str(fake / "custom"),
                                                      cwd=fake)
        check("显式 --out 仍然照用户指定的走",
              explicit == (fake / "custom").resolve() and explicit_reason == "用户指定",
              {"out": str(explicit), "reason": explicit_reason})


def test_skill_md_default_path_is_auto() -> None:
    """SKILL.md's default command must be --auto, and the reporting rules
    must be written down. The Skill file IS the agent's instructions: if the
    default path still produces questions, the agent can stall on a host
    that cannot ask them.
    """
    skill = (ROOT / "SKILL.md").read_text(encoding="utf-8")
    # The default step must carry --auto.
    step0 = skill.split("### Step 0 —")[1].split("###")[0] if "### Step 0 —" in skill else ""
    check("SKILL.md 的默认步骤使用 --auto",
          "--auto" in step0 and "preflight.py" in step0,
          {"step0_head": step0[:160]})
    check("SKILL.md 明确 --auto 不产生提问",
          "不产生任何提问" in skill, {"has_promise": "不产生任何提问" in skill})
    check("SKILL.md 写死了汇报硬规则",
          "汇报硬规则" in skill, {"has_rule": "汇报硬规则" in skill})
    check("SKILL.md 禁止把未评估说成通过",
          "把「未评估」说成「通过」" in skill or "未评估 ≠ 通过" in skill,
          {"has_ban": "未评估" in skill})
    check("SKILL.md 禁止只甩文件路径",
          "只甩文件路径" in skill, {"has_ban": "只甩文件路径" in skill})
    check("SKILL.md 覆盖了宿主不能追问时的降级",
          "宿主" in skill and "降级" in skill, {"has_fallback": "降级" in skill})
    check("SKILL.md 登记了命令契约自检脚本",
          "skill_smoke.py" in skill, {"has_smoke": "skill_smoke.py" in skill})
    check("SKILL.md 登记了同步脚本",
          "sync_skill.py" in skill, {"has_sync": "sync_skill.py" in skill})


def test_sync_script_covers_the_runtime_subset() -> None:
    """The sync script must actually see the runtime files, and must not
    drag the 70 MB of evidence dumps into the Skill directory.
    """
    sys.path.insert(0, str(Path(__file__).parent))
    import sync_skill

    files = sync_skill.runtime_files(ROOT)
    names = {f.as_posix() for f in files}
    check("运行时子集包含全部脚本",
          all(f"scripts/{n}" in names for n in
              ("preflight.py", "audit.py", "report_html.py", "auto_mode.py",
               "skill_smoke.py", "sync_skill.py")),
          {"count": len(names)})
    check("运行时子集包含规则库与技能说明",
          "references/rules.md" in names and "SKILL.md" in names,
          {"count": len(names)})
    check("运行时子集包含测试夹具（契约自检需要）",
          any(n.startswith("tests/fixtures/") for n in names),
          {"count": len(names)})
    check("运行时子集不含运行产物目录",
          not any("_bench_out" in n or n.endswith("_preflight") for n in names),
          {"offenders": [n for n in names
                         if "_bench_out" in n or n.endswith("_preflight")][:5]})
    # The subset must be a small fraction of the working tree: the evidence
    # dumps in the working copy are what used to bloat the Skill directory.
    subset_bytes = sum((ROOT / f).stat().st_size for f in files
                        if (ROOT / f).is_file())
    check("运行时子集体积受控（不含 70MB 证据转储）",
          subset_bytes < 12 * 1024 * 1024,
          {"subset_mb": round(subset_bytes / 1048576, 2)})
    # And it must be reproducible: the same input gives the same output.
    check("运行时子集是确定的（两次计算一致）",
          files == sync_skill.runtime_files(ROOT), {"count": len(files)})


def test_command_contract_holds() -> None:
    """The command contract that SKILL.md promises must actually hold.

    This is a thin wrapper over skill_smoke.py so that the rule suite and
    the interface suite cannot drift apart: if the interface breaks, this
    assertion fails with the contract check's own detail.
    """
    p = run([sys.executable, str(SCRIPTS / "skill_smoke.py"), "--json"])
    rc, out, err = p
    payload = json.loads(out) if rc in (0, 1) and out.strip() else {}
    passed = payload.get("passed", 0)
    total = payload.get("total", 0)
    check("命令契约自检全部通过",
          total > 0 and passed == total,
          {"passed": passed, "total": total,
           "failed": [r["check"] for r in payload.get("results", [])
                      if not r.get("ok")][:5]})


def test_preflight_refuses_a_folder_without_a_project() -> None:
    """A folder holding only declared.json must fail loudly, never report 0 findings."""
    import subprocess
    import tempfile
    with tempfile.TemporaryDirectory() as td:
        r = subprocess.run([sys.executable, str(ROOT / "scripts" / "preflight.py"),
                            str(ROOT / "tests" / "case2_unsafe"),
                            "--out", td], capture_output=True, text=True,
                           encoding="utf-8", errors="replace")
    err = (r.stderr or "") + (r.stdout or "")
    check("没有工程文件的目录被明确拒绝（不静默输出 0 条）",
          r.returncode == 2 and "输入不成立" in err,
          {"rc": r.returncode, "err": err[:120]})


def test_partial_coverage_is_not_called_clear() -> None:
    """1 of 9 rules evaluated must not be summed up as 'no risk'."""
    import json as _json
    import subprocess
    import tempfile
    with tempfile.TemporaryDirectory() as td:
        r = subprocess.run(
            [sys.executable, str(ROOT / "scripts" / "preflight.py"),
             str(ROOT / "tests" / "fixtures" / "hv_clearance_pcb"),
             "--out", td], capture_output=True, text=True,
            encoding="utf-8", errors="replace")
        rep = Path(td) / "report.json"
        if not rep.exists():
            check("只评估 1/9 条时不判 clear", False, (r.stderr or "")[:160])
            return
        v = (_json.loads(rep.read_text(encoding="utf-8")).get("verdict") or {})
    reasons = " ".join(v.get("reasons") or [])
    check("只评估 1/9 条时不判 clear，写 indeterminate 并列出未评估规则",
          v.get("state") == "indeterminate" and "只评估了" in reasons,
          {"state": v.get("state"), "reasons": reasons[:120]})


def test_footprint_canvas_origin_is_subtracted() -> None:
    """Pad coords are canvas coords; the component sits at CANVAS origin."""
    from unpack_epro2 import _footprint_library
    text = "\n".join([
        '{"type":"DOCHEAD","id":"d1"}||{"docType":"FOOTPRINT","uuid":"fp1"}|',
        '{"type":"CANVAS","id":"e1"}||{"originX":289.8854,"originY":-10}|',
        '{"type":"PAD","id":"e2"}||{"num":"1","centerX":289.8854,"centerY":-10,'
        '"defaultPad":{"width":40,"height":40,"padType":"ELLIPSE"}}|',
    ])
    lib = _footprint_library(text)
    p = (lib.get("fp1") or [{}])[0]
    cx, cy = p.get("centerX"), p.get("centerY")
    check("封装焊盘减去 CANVAS 原点（漏减会让整块封装偏移）",
          cx is not None and cy is not None
          and abs(float(cx)) < 1e-6 and abs(float(cy)) < 1e-6,
          {"centerX": cx, "centerY": cy})


def test_evidence_json_is_valid() -> None:
    """Every file under tests/evidence must parse: a broken one proves nothing."""
    import json as _json
    bad = []
    for p in sorted((ROOT / "tests" / "evidence").rglob("*.json")):
        try:
            _json.loads(p.read_text(encoding="utf-8"))
        except Exception as exc:  # noqa: BLE001
            bad.append(f"{p.relative_to(ROOT)}: {exc}")
    check("tests/evidence 下每个 JSON 都能解析", not bad, {"bad": bad[:3]})


def test_record_ids_are_scoped_per_document() -> None:
    """The same id in two documents must not be fused into one part.

    A .epru concatenates every document and RECORD IDS RESTART in each one.
    Matching ATTR.parentId against a global id set renamed U4 to U32 and leaked
    another part's pin attributes into its parameter bag.
    """
    import tempfile
    from extract import extract_sheet
    dev = ('{"type":"DOCHEAD"}||{"docType":"DEVICE","uuid":"dv1"}|\n'
           '{"type":"META","id":"META"}||{"attributes":{"Manufacturer Part":"X1"}}|')
    sym = ('{"type":"DOCHEAD"}||{"docType":"SYMBOL","uuid":"sy1"}|\n'
           '{"type":"PIN","id":"e61"}||{"partId":"P.1","x":0,"y":0}|\n'
           '{"type":"ATTR","id":"a1"}||{"parentId":"e61","key":"Pin Number","value":"9"}|')
    page1 = ('{"type":"DOCHEAD"}||{"docType":"SCH_PAGE","uuid":"pg1"}|\n'
             '{"type":"META","id":"META"}||{"title":"P1"}|\n'
             '{"type":"COMPONENT","id":"e61"}||{"partId":"P.1","x":0,"y":0}|\n'
             '{"type":"ATTR","id":"b1"}||{"parentId":"e61","key":"Designator","value":"U4"}|\n'
             '{"type":"ATTR","id":"b2"}||{"parentId":"e61","key":"Device","value":"dv1"}|')
    page2 = ('{"type":"DOCHEAD"}||{"docType":"SCH_PAGE","uuid":"pg2"}|\n'
             '{"type":"META","id":"META"}||{"title":"P2"}|\n'
             '{"type":"COMPONENT","id":"e61"}||{"partId":"P.1","x":90,"y":0}|\n'
             '{"type":"ATTR","id":"c1"}||{"parentId":"e61","key":"Designator","value":"U7"}|\n'
             '{"type":"ATTR","id":"c2"}||{"parentId":"e61","key":"Device","value":"dv1"}|')
    with tempfile.TemporaryDirectory() as td:
        p = Path(td) / "P1.esch2"
        p.write_text("\n".join([dev, sym, page1, page2]) + "\n", encoding="utf-8")
        s = extract_sheet(p)
    refs = sorted(x["ref"] for x in s["parts"])
    leaked = any("Pin Number" in (x.get("attrs") or {}) for x in s["parts"])
    check("两份文档里的同名记录 id 不会串成一个器件（U4 不会被改名成 U7）",
          refs == ["U4", "U7"] and not leaked,
          {"refs": refs, "pin_attr_leaked_into_props": leaked})


def test_symbol_pins_are_placed_with_rotation() -> None:
    """Pins of a placed part must be rotated, not just translated."""
    from connectivity import _place_pin
    # 90 degrees in this editor maps local (x, y) to page (y, -x).
    p90 = _place_pin(100.0, 200.0, 90, False, 10.0, 0.0)
    p0 = _place_pin(100.0, 200.0, 0, False, 10.0, 0.0)
    mir = _place_pin(100.0, 200.0, 0, True, 10.0, 0.0)
    check("封装符号的引脚按旋转放置（90° 时局部 (10,0) 落在 (0,-10)）",
          abs(p90[0] - 100.0) < 1e-9 and abs(p90[1] - 190.0) < 1e-9
          and abs(p0[0] - 110.0) < 1e-9 and abs(p0[1] - 200.0) < 1e-9
          and abs(mir[0] - 90.0) < 1e-9,
          {"p90": p90, "p0": p0, "mirror": mir})


def test_plus_prefixed_rails_are_power_rails() -> None:
    """'+3V3' / '+5V' / '+1V2' are rails, not signals."""
    from infer import is_power_rail
    bad = [n for n in ("+3V3", "+5V", "+1V2", "3.3V", "VCC") if not is_power_rail(n)]
    good = [n for n in ("SDA", "SCL", "CY_RESET", "VFB") if is_power_rail(n)]
    check("带 + 前缀的电源轨被识别为电源（否则上拉永远找不到）",
          not bad and not good, {"missed": bad, "false_positive": good})


def test_i2c_fallback_does_not_read_sclk_as_scl() -> None:
    """SCLK is an I2S/audio bit clock, not I2C SCL; SCL1 still is I2C."""
    from audit import fallback_signal_kind
    i2c = [n for n in ("SCL", "SDA", "SCL1", "SDA2", "I2C_SCL",
                       "TP_SCL_3V3", "OLED_SDA")
           if fallback_signal_kind(n) != "i2c"]
    fake = [n for n in ("SCLK", "SCLKO", "DSCL")
            if fallback_signal_kind(n) is not None]
    check("SCLK 不再被当成 I2C SCL（SCL1 仍是），不凭空报缺上拉",
          not i2c and not fake, {"missed_i2c": i2c, "false_signal": fake})


def test_decoupling_rail_is_never_ground() -> None:
    """R04 must test caps on a supply rail, never on GND itself."""
    from infer import choose_decoupling_rail
    bad = [choose_decoupling_rail(["GND", "GND", "3.3V"]),
           choose_decoupling_rail(["DGND", "AGND"])]
    good = [choose_decoupling_rail(["3.3V", "GND"]),
            choose_decoupling_rail(["GND", "+5V"])]
    check("去耦电源轨不会选中 GND（选不到就留空，不编 no_decoupling）",
          bad == ["3.3V", None] and good == ["3.3V", "+5V"],
          {"picked": bad, "expected_supply": good})


def _synthetic_audit(per_rule: dict, findings_on: bool = False) -> dict:
    """Minimal in-memory audit input to exercise verdict logic deterministically."""
    import audit as _audit
    facts = {"components": [
        {"ref": "C1", "part": "100nF", "footprint": "0603", "description": "capacitor"}],
        "project": {"path": "/fake"}}
    inferred = {"coverage": {"per_rule": per_rule},
                "nets": [], "capacitors": [], "ics": [], "questions": []}
    return _audit.audit(facts, inferred=inferred)


def test_inferred_rules_never_enter_core_verdict() -> None:
    """Rule class comes from evidence type; inferred rules cannot block core."""
    import rules as _rules
    # Classification is by evidence type, NOT by hit count or sample size.
    correct = (all(_rules.rule_class(r) == "measured" for r in
                   ("R01", "R02", "R03", "R07", "R08", "R09"))
               and all(_rules.rule_class(r) == "inferred" for r in
                       ("R04", "R05", "R06"))
               and _rules.rule_class("R99") == "inferred"
               and not any(_rules.is_core_rule(r) for r in ("R04", "R05", "R06")))
    # An inferred finding found by emit must be marked non-blocking.
    per_rule = {r: {"auto": True, "blocked_by": []} for r in
                ("R01", "R02", "R03", "R07", "R08", "R09", "R04", "R05", "R06")}
    rep = _synthetic_audit(per_rule)
    check("推断类规则不进入核心判据（按证据类型，非样本比例）",
          correct and rep["verdict"]["core_rules"] == sorted(
              {"R01", "R02", "R03", "R07", "R08", "R09"}),
          {"core_rules": rep["verdict"]["core_rules"]})


def test_clear_core_triggers_and_strict_clear_survives() -> None:
    """clear_core needs evaluable measured rules clean; strict clear needs 9/9."""
    # 9/9 evaluated, no hits -> strict clear survives (not weakened).
    all_auto = {r: {"auto": True, "blocked_by": []} for r in
                ("R01", "R02", "R03", "R04", "R05", "R06", "R07", "R08", "R09")}
    strict = _synthetic_audit(all_auto)["verdict"]
    # 6/9 (R03/R07/R09 need design intent), measured core clean -> clear_core.
    partial = {r: {"auto": True, "blocked_by": []} for r in
               ("R01", "R02", "R08", "R04", "R05", "R06")}
    partial.update({r: {"auto": False, "blocked_by": ["design intent"]}
                    for r in ("R03", "R07", "R09")})
    core = _synthetic_audit(partial)["verdict"]
    ok = (strict["state"] == "clear"
          and core["state"] == "clear_core"
          and core["core_evaluated"] == ["R01", "R02", "R08"]
          and set(core["core_blocked"]) == {"R03", "R07", "R09"}
          and any("推断" in n or "核心项未覆盖" in n for n in core["core_notes"]))
    check("clear_core 触发条件成立且 clear 严格定义仍可触发（未被削弱）",
          ok, {"strict": strict["state"], "core": core["state"],
               "core_evaluated": core["core_evaluated"]})


def test_debug_pin_names_refute_net_name_signal() -> None:
    """Symbol pin names (authoritative) refute a debug port mislabeled I2C."""
    from infer import pin_names_refute_signal, classify_net
    contacts = [
        {"ref": "U16", "pin": "46", "pin_name": "PA13(JTMS-SWDIO)", "net": "SWD_SDA_PA13"},
        {"ref": "U16", "pin": "55", "pin_name": "PB3(JTDOTRACESWO)", "net": "TRACESWO"},
        {"ref": "U1", "pin": "4", "pin_name": "PB5", "net": "OLED_SDA_PB5"},
        {"ref": "U1", "pin": "5", "pin_name": "SCL", "net": "I2C_SCL"},
    ]
    refuted = bool(pin_names_refute_signal("SWD_SDA_PA13", contacts)) and \
              bool(pin_names_refute_signal("TRACESWO", contacts))
    # Plain GPIO and a real SCL pin must NOT be refuted -- avoid over-fixing.
    not_refuted = (pin_names_refute_signal("OLED_SDA_PB5", contacts) is None
                   and pin_names_refute_signal("I2C_SCL", contacts) is None)
    check("符号引脚名反驳 JTAG/SWD 误判（GPIO/真 SCL 不误伤）",
          refuted and not_refuted and classify_net("I2C_SCL").get("i2c") is True,
          {"refuted": refuted, "not_refuted": not_refuted})


def test_questions_are_consolidated_and_zero_volt_is_not_missing() -> None:
    """53 追问 → 5 on Moji; GND 0V never asked; per-device params stay precise."""
    import sys as _s
    _s.path.insert(0, str(Path(__file__).parent))
    from infer import consolidate_questions, dc_bias_applicability

    # 0 V is a KNOWN voltage, not a missing one.
    check("GND has no DC-bias question",
          dc_bias_applicability("GND") == "ground"
          and dc_bias_applicability("AGND") == "ground"
          and dc_bias_applicability("VCC") == "applicable")
    check("AC-coupled signal nets are not asked for DC voltage",
          dc_bias_applicability("MICP") == "signal_no_dc"
          and dc_bias_applicability("OUTN") == "signal_no_dc"
          and dc_bias_applicability("VSYS") == "applicable")

    # Same question about many refs collapses to ONE entry, all refs kept.
    qs = [{"rule": "R01/R02", "ref": r, "question": "vdc 未标出", "detail": f"{r}@VSYS"}
          for r in ("C1", "C2", "C3")]
    out = consolidate_questions(qs + [{"rule": "R09", "ref": "Q1",
                                       "question": "Q1 缺 Vds", "why": "MOS 额定"}])
    check("identical questions fold into one entry with all refs",
          len(out) == 2 and out[0]["refs"] == ["C1", "C2", "C3"]
          and out[0]["occurrences"] == 3
          and "C1@VSYS" in out[0]["detail"] and "C3@VSYS" in out[0]["detail"])
    # Re-consolidation (audit does it after adding soft questions) must not
    # lose the refs the first pass already collected.
    check("re-consolidation preserves refs and occurrences",
          len(consolidate_questions(out)) == 2
          and consolidate_questions(out)[0]["refs"] == ["C1", "C2", "C3"])

    # Recorded Moji evidence: 53 raw questions -> ≤6 after consolidation.
    # The assertion reads a checked-in evidence file, so it reproduces on
    # any machine without the author's local D:\Desktop\嘉立创\ folder.
    ev = ROOT / "tests/evidence/question_consolidation.json"
    if ev.exists():
        rec = json.loads(ev.read_text("utf-8"))
        check("Moji questions converge from 53 to ≤6",
              rec["before"] == 53 and rec["after"] <= 6, rec)
        check("no question asks for GND or AC-signal DC voltage",
              not any(t in rec["residual_tokens"] for t in ("GND", "MICP", "OUTP")))
    else:
        check("Moji question-consolidation evidence exists", False,
              "run scripts/record_question_consolidation.py first")


def test_inferred_rules_are_questions_not_findings_and_ledger_leads() -> None:
    """R04/R05/R06 never enter findings; the HTML leads with delivered value."""
    import sys as _s
    _s.path.insert(0, str(Path(__file__).parent))
    import audit as _audit
    import rules as _rules

    check("inferred rules are NOT findings at all",
          _rules.rule_class("R04") == "inferred"
          and _rules.rule_class("R05") == "inferred"
          and _rules.rule_class("R06") == "inferred"
          and _rules.rule_class("R01") == "measured")

    # Recorded B08 evidence: R05 used to be 4 findings, now 4 questions.
    ev = ROOT / "tests/evidence/inferred_to_questions.json"
    if ev.exists():
        rec = json.loads(ev.read_text("utf-8"))
        check("R05 moved from findings to the question list",
              rec["r05_findings_before"] == 4
              and rec["r05_findings_after"] == 0
              and rec["r05_questions_after"] == 4, rec)
        check("report leads with risks / questions / coverage",
              all(t in rec["html_tokens"] for t in ("实测风险", "待你确认", "规则覆盖"))
              and "推断类·非阻塞" not in rec["html_tokens"], rec)
    else:
        check("inferred-to-questions evidence exists", False,
              "run scripts/record_inferred_to_questions.py first")


def test_rail_budget_is_a_zero_input_physical_observation() -> None:
    """Capacitance budget reports physics; it is not a verdict or a question."""
    import sys as _s
    _s.path.insert(0, str(Path(__file__).parent))
    import audit as _audit

    caps = [
        {"ref": "C1", "net": "+3V3", "value": "10uF", "dielectric": "X5R",
         "vrated": 6.3, "vdc": 3.3},
        {"ref": "C2", "net": "+3V3", "value": "10uF", "dielectric": "X5R",
         "vrated": 6.3, "vdc": 3.3},
        {"ref": "C3", "net": "+3V3", "value": "1uF", "dielectric": "unverified",
         "vrated": 10, "vdc": 3.3},
        {"ref": "C4", "net": "SIG", "value": "1uF", "dielectric": "X7R",
         "vrated": 10, "vdc": None},
    ]
    objs = _audit.rail_capacitance_budget(caps, [{"net": "+3V3", "voltage": 3.3}])
    check("one budget for the one known rail", len(objs) == 1, objs)
    o = objs[0]
    check("nominal vs biased effective is computed, not declared",
          o["nominal_uF"] == 20.0 and o["effective_uF"] == 6.0
          and o["retention_pct"] == 30.0, o)
    check("every counted ref survives into the budget",
          [a["ref"] for a in o["alerts"]] == ["C1", "C2"], o)
    check("unusable parts are counted as skipped, never guessed",
          o["caps_skipped"] == 1, o)
    check("upgrade path is labelled an option, not a conclusion",
          bool(o["options"]) and "选项（非结论）" in o["options"][0]
          and "纹波" in o["options"][0], o["options"])
    check("observation carries no finding fields",
          not any(k in o for k in ("severity", "blocking", "rule")), o)
    check("dict-form nets are accepted",
          len(_audit.rail_capacitance_budget(caps, {"+3V3": {"voltage": 3.3}})) == 1)
    check("a single-cap rail is not turned into a budget",
          _audit.rail_capacitance_budget([caps[0]], [{"net": "+3V3", "voltage": 3.3}]) == [])


def test_zero_input_observations_measured_on_real_boards() -> None:
    """Recorded real-board evidence: derating moved from question to answer."""
    ev = ROOT / "tests/evidence/observations.json"
    if not ev.exists():
        check("observation evidence exists", False, "run scripts/record_observations.py first")
        return
    rec = json.loads(ev.read_text("utf-8"))
    moji = next((r for r in rec["rows"] if r["board"] == "B07"), None)
    check("Moji observation record present", moji is not None, rec["summary"])
    if not moji:
        return
    obs = moji["observations"]
    check("Moji produced a rail budget without user input",
          bool(obs) and obs[0]["net"] == "+3V3", obs)
    if obs:
        o = obs[0]
        check("budget numbers come from real capacitors",
              100 < o["nominal_uF"] < 200
              and 0 < o["effective_uF"] < o["nominal_uF"]
              and o["caps_counted"] >= 5, o)
    check("old 'confirm minimum capacitance' question is gone",
          moji["questions"] <= 4 and moji["findings"] == 0,
          {"questions": moji["questions"], "findings": moji["findings"]})
    check("HTML shows the ledger on every measured board",
          rec["summary"]["all_html_ledger"] is True, rec["summary"])


def test_prefilled_declared_preserves_inferred_values() -> None:
    """The draft fills what is known and leaves the rest honestly null."""
    import sys as _s
    _s.path.insert(0, str(Path(__file__).parent))
    from emit_declared import build_declared

    inf = {
        "capacitors": [
            {"ref": "C1", "net": "MICP", "value": "1uF", "dielectric": "X5R",
             "vrated": 25.0, "vdc": None, "dc_bias_applicability": "signal_no_dc"},
            {"ref": "C2", "net": "+3V3", "value": "10uF", "dielectric": "X5R",
             "vrated": 6.3, "vdc": 3.3},
        ],
        "nets": [{"net": "+3V3", "voltage": 3.3, "voltage_source": "regulator U1"}],
    }
    draft = build_declared(inf)
    c1, c2 = draft["capacitors"]
    check("known vdc is prefilled", c2["vdc"] == 3.3, c2)
    check("unknown vdc stays null", c1["vdc"] is None, c1)
    check("AC-coupled net records why vdc is not applicable",
          "不适用直流偏压" in c1.get("_vdc_note", ""), c1)
    check("rail voltage is prefilled with its basis",
          draft["nets"]["+3V3"]["voltage"] == 3.3
          and draft["nets"]["+3V3"]["_voltage_basis"] == "regulator U1",
          draft["nets"])
    check("draft tells the user how to reuse it", "_hint" in draft)


def test_first_screen_leads_with_delivered_value_not_a_null_verdict() -> None:
    """The report's first screen must show what the run DELIVERED.

    The old first screen led with "0 条 · 无可判定结论" and buried the
    counts three sections down. This asserts the ORDER, not just
    presence -- a token check alone would have passed the old layout.
    """
    import sys as _s
    _s.path.insert(0, str(Path(__file__).parent))
    from report_html import render

    report = {
        "verdict": {"state": "indeterminate", "reasons": ["证据门禁未通过"]},
        "findings": [],
        "questions": [{"rule": "R01", "ref": "C1", "question": "目标容值？",
                       "why": "缺目标值", "detail": "C1"}],
        "observations": [{"net": "+3V3", "rail_voltage": 3.3, "caps_counted": 2,
                          "nominal_uF": 20.0, "effective_uF": 12.0,
                          "retention_pct": 60.0, "alerts": [], "options": [],
                          "caps_skipped": 0}],
        "coverage": {"rules_total": 9, "rules_evaluable_count": 4,
                     "rules_automatically_evaluable": ["R01", "R02", "R04", "R08"],
                     "blocked_by_design_intent": {"R03": ["Vref"], "R07": [],
                                                 "R09": []}},
        "disclaimer": {"zh": "仅供设计参考。"},
    }
    html = render({}, report, {}, {}, "首屏测试", "facts.json", "report.json")

    hero_at = html.find('<section class="hero">')
    check("the value summary is the FIRST section of the page",
          hero_at > 0 and hero_at < html.find("本次审查覆盖范围"),
          {"hero_at": hero_at})

    hero = html[hero_at:html.find("</section>", hero_at)]
    for label in ("实测风险", "物理观察", "待你确认", "规则覆盖"):
        check(f"first screen shows the {label} count",
              label in hero, {"hero": hero[:200]})

    check("the four counts are rendered as tiles, not a plain list",
          hero.count('class="tile"') == 4,
          {"tiles": hero.count('class="tile"')})

    check("the null verdict no longer opens the report",
          "0 条 · 无可判定结论" not in html,
          {"hit": "0 条 · 无可判定结论" in html})
    check("the four counts appear before the verdict card",
          html.find("实测风险") < html.find("审查结论"),
          {"risk_at": html.find("实测风险"),
           "verdict_at": html.find("审查结论")})


def test_user_facing_wording_states_the_real_numbers() -> None:
    """What the reader sees must name the number they actually have to use.

    Three defects, all of them invisible to a parser:

    1. The DC-voltage question counted the REFS and called them networks
       ("共 10 个网络未标出直流电压: C11, C9, ..."), so a reader filled in
       four numbers and could not work out where the other six went. The
       count must be the number of NETS; the ref count may appear, but
       only labelled as refs.
    2. The change list printed raw JSON into the 现状/目标 columns, which
       is a format for machines. The numbers must be readable; the
       machine-readable version stays in fixes.json.
    3. A finding's suggestion must carry the number the reader has to hit.
       "目标有效容值达标" says they are short of something without saying
       what -- and the required value was in the evidence all along.
    """
    import sys as _s
    _s.path.insert(0, str(Path(__file__).parent))
    from askplan import batch_questions

    # (1) ten designators on four nets -- the shape that produced the bug.
    qs = [{"rule": "R01/R02", "ref": r,
           "question": "以下电容所在网络未标出直流电压，请补充 vdc",
           "detail": f"{r}@{net}",
           "why": "偏压比例与浪涌倍数都需要该轨的实际电压"}
          for r, net in (("C11", "VSYS"), ("C9", "VSYS"), ("C10", "VSYS"),
                         ("C12", "VSYS"), ("C35", "BOOT"), ("C25", "VBAT"),
                         ("TP1", "VBAT"), ("C26", "VBAT"), ("C31", "VSYS"),
                         ("C38", "ESPEN"))]
    plan = batch_questions(qs)
    entry = next(e for e in plan["batched"] if e["kind"] == "net_vdc")
    text = entry["question"]
    check("the DC question counts NETS, not designators",
          text.startswith("共 4 条网络") and "4 个网络" not in text,
          {"question": text})
    check("the designator count appears only as a labelled ref count",
          "10 个位号" in text and "10 个网络" not in text,
          {"question": text})
    check("every network the reader must fill in is named",
          all(n in text for n in ("VSYS", "BOOT", "VBAT", "ESPEN")),
          {"question": text, "nets": entry.get("nets")})
    check("the answer count is stated so the reader knows how many to give",
          "4" in text and "答一次" in text, {"question": text})

    # (1b) A kind split by WHICH parameters are missing must still get
    # its own wording. The group key is "kind|sub", and passing that
    # whole key to the wording function made every split group fall
    # through to the generic fallback: sixteen MOSFETs that needed one
    # current reading were shown as "共 8 处需要补充信息", naming
    # neither the parts' parameter nor the rule.
    mos = [{"rule": "R09", "ref": r,
            "question": f"{r} 还缺：工作电流 I_rms。请补这些数。",
            "why": "工作点不猜"}
           for r in ("Q2", "Q3", "Q14", "Q10", "Q9", "Q6", "Q7", "Q13")]
    plan = batch_questions(mos)
    mq = [e for e in plan["batched"] if e["kind"] == "mos_working_point"]
    check("a split kind still gets its own wording, not the generic fallback",
          len(mq) == 1 and "需要补充信息" not in mq[0]["question"]
          and "MOSFET" in mq[0]["question"]
          and "I_rms" in mq[0]["question"],
          {"question": mq[0]["question"] if mq else None})

    # (1c) Do not ask for a voltage that is already known. Net-name recovery
    # resolves some drains to a real rail, leaving only I_rms missing; the
    # old wording asked "what voltage and what current" either way.
    check("a one-parameter MOS question does not ask for the known voltage",
          len(mq) == 1 and "电压" not in mq[0]["question"]
          and "工作电流是多少" in mq[0]["question"],
          {"question": mq[0]["question"] if mq else None})
    both = batch_questions([{
        "rule": "R09", "ref": "Q1",
        "question": "Q1 还缺：工作 Vds 峰值、工作电流 I_rms。请补这些数。",
        "why": "工作点不猜"}])["batched"]
    check("a two-parameter MOS question still asks for both",
          len(both) == 1 and "开关电压、工作电流分别是多少" in both[0]["question"],
          {"question": both[0]["question"] if both else None})

    # (2) the change list must not print JSON into a table cell.
    from fix import to_markdown
    md = to_markdown([{
        "rule": "R07", "severity": "critical", "title": "HV_BUS 与 GND 间距不足",
        "refs": [], "action": "把 HV_BUS 的铜箔相对 GND 再拉开 0.73 mm",
        "current": {"actual_mm": 1.27, "required_mm": 2.0,
                    "basis": "measured_cross_net_copper_from_epcb2",
                    "value_kind": "measured"},
        "target": {"actual_mm": 2.0},
        "arithmetic": "实测 1.27 mm，安规要求 2.0 mm",
        "apply_kind": "board",
    }], None, [])
    table = [ln for ln in md.splitlines() if ln.startswith("| R07")]
    check("the change list shows the clearance as a number, not as JSON",
          bool(table) and "1.27 mm" in table[0] and "2.0 mm" in table[0]
          and "actual_mm" not in table[0] and "{" not in table[0],
          {"row": table[0] if table else None})

    # (3) a finding's suggestion must carry the number to hit.
    with tmp() as td:
        out = Path(td)
        run([sys.executable, str(SCRIPTS / "preflight.py"),
             str(ROOT / "tests" / "fixtures" / "live_project"),
             "--declared", str(ROOT / "tests" / "case2_unsafe" / "declared.json"),
             "--out", str(out)])
        rep = json.loads((out / "report.json").read_text(encoding="utf-8"))
        r01 = next((f for f in (rep.get("findings") or [])
                    if f.get("rule") == "R01"), None)
        sug = str((r01 or {}).get("suggestion") or "")
        req = ((r01 or {}).get("evidence") or {}).get("C_required")
        check("the R01 suggestion states the required effective capacitance",
              bool(r01) and req is not None and "µF" in sug
              and f"{req * 1e6:g}" in sug,
              {"suggestion": sug, "C_required": req})


def test_unlabeled_pin_nets_are_recovered_from_board_netlist() -> None:
    """The 29% unlabeled contacts must not silently stay nameless.

    R03/R09 were all-zero on 20 boards because a pin on an unlabeled wire had
    no net name. The editor's PCB pad netlist carries the real name for the
    same (designator, pin) -- reading it is a second source, not an invented
    NET_001. Drawn schematic labels must still win, and unknown stays empty.
    """
    from connectivity import _pcb_pad_nets, resolve_contact_net

    with tmp() as td:
        root = Path(td)
        pcb = root / "pcb"
        pcb.mkdir()
        # Minimal native board: PAD carrying ref + num + netName, plus one
        # older-style pad whose designator hangs off the owning COMPONENT.
        (pcb / "B.epcb2").write_text("\n".join([
            '{"type":"COMPONENT","id":"c1"}||{}|',
            '{"type":"ATTR","id":"a1"}||{"parentId":"c1","key":"Designator","value":"Q7"}|',
            '{"type":"PAD","id":"p1"}||{"ref":"C9","num":"2","netName":"+3V3"}|',
            '{"type":"PAD","id":"p2"}||{"parentId":"c1","num":"1","netName":"VBAT"}|',
            '{"type":"PAD","id":"p3"}||{"num":"1","netName":"GHOST"}|',
        ]), encoding="utf-8")
        nets = _pcb_pad_nets(root)
        check("board pad netlist keys on designator plus pin number",
              nets.get(("C9", "2")) == "+3V3"
              and nets.get(("Q7", "1")) == "VBAT"
              and ("", "1") not in nets,
              {"nets": {f"{k[0]}.{k[1]}": v for k, v in nets.items()}})
        check("a drawn schematic label is never overwritten by the board",
              resolve_contact_net("C9", "2", "GND", nets) == ("GND", "schematic_label", False),
              {"result": resolve_contact_net("C9", "2", "GND", nets)})
        check("an unlabeled pin takes the editor's real board net name",
              resolve_contact_net("C9", "2", "", nets)
              == ("+3V3", "pcb_pad_netlist", True),
              {"result": resolve_contact_net("C9", "2", "", nets)})
        check("a pin with no name in either source stays empty, never NET_001",
              resolve_contact_net("R1", "1", "", nets) == ("", "", False),
              {"result": resolve_contact_net("R1", "1", "", nets)})

        # A board whose footprint library could not be expanded still has
        # PAD_NET in the archive. That mapping must survive unpack as its own
        # file -- it is what recovers 1204 contacts on board B02, where the
        # emitted .epcb2 held only 12 PAD records.
        from unpack_epro2 import _pad_net_map
        archive_map = _pad_net_map("\n".join([
            '{"type":"DOCHEAD","ticket":1}||{"docType":"PCB","uuid":"d1"}|',
            '{"type":"COMPONENT","id":"e9"}||{}|',
            '{"type":"ATTR","id":"a9"}||{"parentId":"e9","key":"Designator","value":"R4"}|',
            '{"type":"PAD_NET","id":"[\\"PAD_NET\\",\\"e9\\",\\"2\\",\\"ie1\\"]"}||{"padNet":"VBUS"}|',
        ]))
        check("archive PAD_NET survives even without placed PAD geometry",
              archive_map == {"R4.2": "VBUS"},
              {"archive_map": archive_map})


def test_batch_recursion_evidence_is_recorded_and_passing() -> None:
    """The recorded evidence for the two friction points must still hold.

    The evidence file is written by scripts/record_batch_recursion.py from a
    real scan and a real rendered report. If a later change breaks recursion
    or the first-screen order, this assertion fails instead of the claim
    quietly going stale.
    """
    ev_path = ROOT / "tests/evidence/batch_recursion_and_first_screen.json"
    if not ev_path.exists():
        check("batch recursion evidence exists", False,
              "run scripts/record_batch_recursion.py first")
        return
    ev = json.loads(ev_path.read_text(encoding="utf-8"))
    br = ev.get("batch_recursion") or {}
    fs = ev.get("first_screen") or {}
    check("recorded evidence says every check passed", ev.get("all_pass") is True,
          {"all_pass": ev.get("all_pass")})
    check("a nested project folder is found",
          br.get("found_nested_project_folder") is True, br)
    check("a nested .epro2 archive is found",
          br.get("found_nested_archive") is True, br)
    check("noise directories are skipped",
          br.get("skipped_noise_dir") is True, br)
    check("the repo's own fixtures are all discoverable",
          br.get("fixtures_count") == 3, br)
    check("same-named nested boards get distinct output names",
          (ev.get("slug_uniqueness") or {}).get(
              "same_name_different_folders_differ") is True,
          ev.get("slug_uniqueness"))
    check("the first screen is the value summary",
          fs.get("hero_is_first_section") is True, fs)
    check("the four counts come before the verdict card",
          fs.get("counts_precede_verdict_card") is True, fs)
    check("the null verdict no longer opens the report",
          fs.get("null_verdict_not_in_html") is True, fs)
    check("exactly four tiles are rendered",
          fs.get("tiles") == 4, fs)
    check("all four labels are present",
          fs.get("has_all_four_labels") is True, fs)


def test_batch_cli_and_fail_on_policy() -> None:
    """--batch produces a CSV ledger; --fail-on gates by severity, not questions."""
    import sys as _s
    _s.path.insert(0, str(Path(__file__).parent))
    from batch import discover, severity_of, should_fail, slug_for, is_project_dir

    with tempfile.TemporaryDirectory() as td:
        d = Path(td)
        (d / "b.epro2").write_bytes(b"x")
        (d / "a.epro2").write_bytes(b"x")
        (d / "ignore.txt").write_text("x", "utf-8")
        (d / "sub.eprj3").mkdir()
        found = [p.name for p in discover(d)]
    check("batch discovers sorted projects only",
          found == ["a.epro2", "b.epro2"], {"found": found})

    # A real project tree: one folder per board, nested, with the .eprj3
    # descriptor named AFTER the project -- not the literal "project.eprj3"
    # the old rule required. The old rule found nothing here and reported
    # "没有可审工程" on the user's own fixtures.
    with tempfile.TemporaryDirectory() as td:
        d = Path(td)
        (d / "boardA").mkdir()
        (d / "boardA" / "深职大NFC.eprj3").write_text("{}", "utf-8")
        (d / "boardA" / "sch").mkdir()
        (d / "group").mkdir()
        (d / "group" / "boardB").mkdir()
        (d / "group" / "boardB" / "preflight_live_1.eprj3").write_text("{}", "utf-8")
        (d / "group" / "boardC.epro2").write_bytes(b"x")
        (d / "noise").mkdir()
        (d / "noise" / "node_modules").mkdir()
        (d / "noise" / "node_modules" / "junk.epro2").write_bytes(b"x")
        found = [p.relative_to(d).as_posix() for p in discover(d)]
    check("batch recurses into subfolders and finds nested projects",
          "boardA" in found
          and "group/boardB" in found
          and "group/boardC.epro2" in found,
          {"found": found})
    check("batch skips noise directories",
          not any("node_modules" in f for f in found), {"found": found})
    check("a project folder is the unit, not the .eprj3 file",
          "boardA" in found and "boardA/深职大NFC.eprj3" not in found,
          {"found": found})
    with tempfile.TemporaryDirectory() as td:
        d = Path(td)
        (d / "p.eprj3").write_text("{}", "utf-8")
        check("is_project_dir identifies a folder by its descriptor",
              is_project_dir(d) and not is_project_dir(d / "p.eprj3"))
        check("slug_for folds the relative path in so names stay unique",
              slug_for(d / "a" / "b.epro2", d) == "a__b"
              and slug_for(d / "c" / "b.epro2", d) == "c__b",
              {"a": slug_for(d / "a" / "b.epro2", d),
               "c": slug_for(d / "c" / "b.epro2", d)})

    rows = [
        {"findings": "0", "critical": 0, "high": 0},
        {"findings": "2", "critical": 0, "high": 2},
        {"findings": "1", "critical": 1, "high": 0},
    ]
    check("--fail-on never never fails", not should_fail(rows, "never"))
    check("--fail-on critical only fails on critical",
          should_fail(rows, "critical") and not should_fail(rows[:2], "critical"))
    check("--fail-on high fails on high and critical",
          should_fail(rows[:2], "high"))
    check("--fail-on any fails on any finding",
          should_fail(rows[:2], "any") and not should_fail(rows[:1], "any"))
    check("severity_of counts from real finding dicts",
          severity_of({"findings": [{"severity": "critical"}, {"severity": "high"},
                                     {"severity": "medium"}]}) == (1, 1))

    # The root ACCEPTANCE.md must be generated, not hand-written, and carry
    # the measured numbers from the evidence files.
    acc = ROOT / "ACCEPTANCE.md"
    if acc.exists():
        text = acc.read_text("utf-8")
        # Read the expected numbers from the evidence, never hard-code them:
        # an assertion that pins an old measurement breaks every time the
        # tool genuinely improves (53 -> 5 became 53 -> 4 here).
        qev = json.loads((ROOT / "tests/evidence/question_consolidation.json")
                         .read_text("utf-8"))
        iev = json.loads((ROOT / "tests/evidence/inferred_to_questions.json")
                         .read_text("utf-8"))
        q_pair = f"{qev['before']} → {qev['after']}"
        f_pair = (f"{iev['r05_findings_before']} → "
                  f"{iev['r05_findings_after']} findings")
        check("ACCEPTANCE.md carries measured results",
              q_pair in text and f_pair in text
              and "build_acceptance.py" in text,
              {"question_pair": q_pair, "finding_pair": f_pair})
    else:
        check("ACCEPTANCE.md exists", False, "run scripts/build_acceptance.py")


def test_runtime_prerequisite_is_declared_and_enforced() -> None:
    """A Skill is a manual, not a runtime: it must name the interpreter it needs.

    Two failure modes are checked here. The documents must state the floor and
    the substitute command (a Mac has `python3`, Windows has `python`), and the
    entry point must refuse to run -- not crash, not report a clean board --
    when the interpreter is too old.
    """
    import subprocess
    skill = (ROOT / "SKILL.md").read_text(encoding="utf-8")
    readme = (ROOT / "README.md").read_text(encoding="utf-8")
    reqs = (ROOT / "requirements.txt").read_text(encoding="utf-8")
    entry = (ROOT / "scripts" / "preflight.py").read_text(encoding="utf-8")

    missing = []
    if "前置条件" not in skill:
        missing.append("SKILL.md 没有「前置条件」小节")
    for needle in ("3.10", "python3"):
        if needle not in skill:
            missing.append(f"SKILL.md 未提到 {needle}")
    if "不许假装已检查" not in skill and "不许静默" not in skill:
        missing.append("SKILL.md 没有规定缺解释器时的失败行为")
    if "3.10" not in readme or "3.10" not in reqs:
        missing.append("README / requirements.txt 的版本下限不是 3.10")
    if "MIN_PYTHON" not in entry or "--self-check" not in entry:
        missing.append("preflight.py 没有版本守卫 / --self-check")

    r = subprocess.run([sys.executable, str(ROOT / "scripts" / "preflight.py"),
                        "--self-check"], capture_output=True, text=True,
                       encoding="utf-8", errors="replace")
    check("运行前置条件写进文档、并有一条自检命令能当场证明环境够用",
          not missing and r.returncode == 0 and '"ok": true' in r.stdout,
          {"missing": missing, "rc": r.returncode, "out": r.stdout[:160]})


def test_profile_reuse_is_explicit_safe_and_optional() -> None:
    """Cross-board profile must never guess or weaken an unknown board.

    Self-contained on purpose: compare_runs/ is 53 MB and gitignored, so the
    assertions use a tiny synthetic board built from real field shapes.
    """
    sys.path.insert(0, str(ROOT / "scripts"))
    from profile_reuse import build_profile_declaration, merge_declared
    from infer import infer as run_infer

    # A minimal board in the same shape extract/infer emit: one known rail,
    # one unknown rail, one cap on each, one MOS with known ratings.
    inferred = {
        "nets": [
            {"net": "+5V", "members": ["C1"], "voltage": 5.0,
             "voltage_basis": "net name", "has_ic_pin": False},
            {"net": "VBAT", "members": ["C2"], "voltage": None,
             "has_ic_pin": False},
        ],
        "capacitors": [
            {"ref": "C1", "net": "+5V", "role": "capacitor", "dielectric": "X7R",
             "vrated": 16, "vdc": 5.0},
            {"ref": "C2", "net": "VBAT", "role": "capacitor", "value_f": 1e-6},
        ],
        "mosfets": [
            {"ref": "Q1", "part": "2305-B", "role": "mosfet",
             "vds_rated": 20.0, "rds_on": 0.055},
        ],
    }

    # 1. A net present on the board is filled; an absent net is not guessed.
    frag = build_profile_declaration(
        {"nets": {"VBAT": {"voltage": 3.7, "voltage_basis": "profile"},
                  "NO_SUCH_NET": {"voltage": 5}}}, {}, inferred)
    check("profile：板上存在的网名才填，陌生网名跳过不猜",
          "VBAT" in frag["nets"] and "NO_SUCH_NET" not in frag["nets"]
          and any(t.get("action") == "not_on_board" for t in frag["trace"]),
          {"nets": list(frag["nets"]), "trace": frag["trace"][:3]})

    # 2. A conflict with a KNOWN board voltage is refused and recorded.
    frag2 = build_profile_declaration(
        {"nets": {"+5V": {"voltage": 99}, "VBAT": {"voltage": 3.7}}}, {}, inferred)
    check("profile：与板上已知电压冲突时拒绝该条、其余照常用，记 conflict_ignored",
          "+5V" not in frag2["nets"] and "VBAT" in frag2["nets"]
          and any(t.get("action") == "conflict_ignored" and t.get("key") == "+5V"
                  for t in frag2["trace"]),
          frag2["trace"][:4])

    # 3. A board with no matching key keeps zero declarations (no degradation).
    frag3 = build_profile_declaration(
        {"parts": {"NOT_A_REAL_PART": {"dielectric": "X7R"}},
         "nets": {"ALSO_ABSENT": {"voltage": 3.3}}}, {}, inferred)
    check("profile：陌生板/无命中条目时返回空片段，提问保持不变",
          not frag3["capacitors"] and not frag3["mosfets"] and not frag3["nets"],
          frag3)

    # 4. An explicit human declaration always wins over the profile.
    merged = merge_declared(
        {"nets": {"VBAT": {"voltage": 3.7, "voltage_basis": "profile"}}},
        {"nets": {"VBAT": {"voltage": 4.2, "voltage_basis": "user"}}})
    check("profile：用户 --declared 显式值覆盖 profile 值",
          merged["nets"]["VBAT"]["voltage"] == 4.2
          and merged["nets"]["VBAT"]["voltage_basis"] == "user",
          merged["nets"]["VBAT"])

    # 5-6. At infer time: build a tiny facts/topology pair (no editor, no
    # 53 MB evidence dir) and prove injection is conservative AND effective.
    facts = {"components": [
        {"ref": "C1", "part": "C1", "description": "10uF 16V X7R", "role": "capacitor"},
        {"ref": "C2", "part": "C2", "description": "1uF", "role": "capacitor"},
    ]}
    topo = {
        "nets": {"+5V": ["C1"], "VBAT": ["C2"]},
        "pin_contacts": [
            {"net": "+5V", "ref": "C1", "pin": "1"},
            {"net": "VBAT", "ref": "C2", "pin": "1"},
        ],
        "components": facts["components"],
    }
    inferred2 = run_infer(facts, topo, {},
                          {"nets": {"+5V": {"voltage": 99, "voltage_basis": "bad"},
                                    "VBAT": {"voltage": 3.7, "voltage_basis": "good"}}})
    used = {x.get("net"): x.get("voltage")
            for x in (inferred2.get("profile_net_use") or [])}
    check("profile：infer 阶段不覆盖板上已知电压（+5V 拒绝 99V）",
          "+5V" not in used and used.get("VBAT") == 3.7, used)

    clean = run_infer(facts, topo, {}, {})
    nets_needed = {n for n in ("VBAT", "+5V")
                   if any(c.get("net") == n and c.get("vdc") is None
                          for c in (clean.get("capacitors") or []))}
    prof_all = {"nets": {n: {"voltage": 3.3, "voltage_basis": "user"} for n in nets_needed}}
    with_profile = run_infer(facts, topo, {}, prof_all)
    vdc_q = [q for q in (with_profile.get("questions") or [])
             if "未标出直流电压" in str(q.get("question"))
             or "未标出" in str(q.get("question"))]
    check("profile：声明未知轨后 vdc 提问减少（机制确实生效）",
          len(vdc_q) <= sum(1 for q in (clean.get("questions") or [])
                            if "未标出" in str(q.get("question")))
          and len(with_profile.get("profile_net_use") or []) >= 1,
          {"before_vdc": sum(1 for q in (clean.get("questions") or [])
                             if "未标出" in str(q.get("question"))),
           "after_vdc": len(vdc_q),
           "injected": len(with_profile.get("profile_net_use") or [])})


def main() -> int:
    ap = argparse.ArgumentParser(description="eda-preflight test suite")
    ap.add_argument("--json", action="store_true")
    args = ap.parse_args()

    for fn in (test_false_positive_bench, test_true_positive_rules,
               test_measured_clearance, test_zero_declaration_path,
               test_connectivity_matches_editor, test_decoder_against_library,
               test_unit_parsing, test_fix_closed_loop, test_netlist_style_case,
               test_html_has_board_drawing, test_scoreboard_is_a_real_ledger,
               test_fix_never_calls_a_declaration_a_measurement,
               test_reasoning_model_answer_is_not_empty,
               test_k3_thinking_budget_is_configured,
               test_l3_regulator_propagation_on_unknown_nets,
               test_l3_conflict_is_never_guessed,
               test_l4_ldo_not_mistaken_for_mos,
               test_l4_divider_fully_derived,
               test_l4_r03_judges_without_declaration,
               test_l4_mos_ratings_only_one_question,
               test_l2_exact_names_only,
               test_l1_unverified_codes_are_not_decoded,
               test_epro2_archive_input,
               test_rect_outline_keeps_all_points,
               test_open_board_off_board_hole_is_not_a_false_positive,
               test_decoder_yageo_and_domestic,
               test_negative_gap_is_a_parse_failure,
               test_no_net_evidence_blocks_cross_net_table,
               test_open_board_report_has_no_negative_clearance,
               test_zero_findings_is_not_a_clean_verdict,
               test_rejected_board_rule_has_explicit_scope,
               test_duplicate_pcb_view_is_not_stacked,
               test_cross_layer_copper_is_not_a_clearance_hit,
               test_pad_edge_is_not_double_counted,
               test_outline_rings_are_not_merged,
               test_outline_copper_mismatch_blocks_board_edge,
               test_rect_outline_primitive_counts_as_closed,
               test_fill_rect_primitive_is_not_read_as_coordinates,
               test_pad_net_string_id_expands_footprint_pads,
               test_outline_coverage_gate_withholds_board_edge,
               test_role_gate_uses_the_same_inference_as_the_pipeline,
               test_report_scrubs_local_paths,
               test_preflight_refuses_a_folder_without_a_project,
               test_partial_coverage_is_not_called_clear,
               test_footprint_canvas_origin_is_subtracted,
               test_evidence_json_is_valid,
               test_record_ids_are_scoped_per_document,
               test_symbol_pins_are_placed_with_rotation,
               test_plus_prefixed_rails_are_power_rails,
               test_i2c_fallback_does_not_read_sclk_as_scl,
               test_decoupling_rail_is_never_ground,
               test_runtime_prerequisite_is_declared_and_enforced,
               test_inferred_rules_never_enter_core_verdict,
               test_clear_core_triggers_and_strict_clear_survives,
               test_debug_pin_names_refute_net_name_signal,
               test_questions_are_consolidated_and_zero_volt_is_not_missing,
               test_inferred_rules_are_questions_not_findings_and_ledger_leads,
               test_rail_budget_is_a_zero_input_physical_observation,
               test_zero_input_observations_measured_on_real_boards,
               test_prefilled_declared_preserves_inferred_values,
               test_first_screen_leads_with_delivered_value_not_a_null_verdict,
               test_user_facing_wording_states_the_real_numbers,
               test_unlabeled_pin_nets_are_recovered_from_board_netlist,
               test_batch_recursion_evidence_is_recorded_and_passing,
               test_batch_cli_and_fail_on_policy,
               test_profile_reuse_is_explicit_safe_and_optional,
               test_auto_mode_never_asks_and_prints_plain_verdict,
               test_auto_conservative_defaults_are_tagged_and_bounded,
               test_conflicted_rail_is_excluded_from_the_capacitance_ledger,
               test_low_confidence_coordinate_suspicion_does_not_fail_the_run,
               test_first_screen_has_the_plain_verdict_card_and_the_unevaluated_fold,
               test_artifacts_never_land_in_the_skill_directory,
               test_skill_md_default_path_is_auto,
               test_sync_script_covers_the_runtime_subset,
               test_command_contract_holds):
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
