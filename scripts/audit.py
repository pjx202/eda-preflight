#!/usr/bin/env python3
"""Parameter-level safety-margin auditor — EVIDENCE-GATED.

Hard rule: a finding is emitted ONLY when its target ref exists in the REAL
netlist exported by the EasyEDA Pro editor. Declared values are treated as
external datasheet inputs, never as standalone evidence. Every finding carries
the real component's part / footprint / datasheet link from the netlist.

Usage:
    python audit.py --facts facts.json [--declared declared.json] [--out report.json]
"""
from __future__ import annotations

import argparse
import json
import re
import sys
from datetime import datetime, timezone
from pathlib import Path
from typing import Any

from extract import evaluate_geometry_gate
from infer import consolidate_questions, infer_role, role_strength

import rules
import toolmeta

ROOT = Path(__file__).resolve().parent.parent

# The rule set is data, not code: rules.json at the repository root holds the
# thresholds together with their stated basis, and a company file can replace
# any of them (`--rules company.json`). Until a company file is applied, this
# is the built-in set.
rules.apply_rules()

SEV = {"critical": 0, "high": 1, "medium": 2, "low": 3, "info": 4}


# Word-boundary patterns for R05's fallback classification. Kept at module
# level so tests exercise the SAME regex the auditor uses.
# "SCLK" (I2S bit clock) must NOT be read as I2C SCL; "SCL1" must be.
I2C_FALLBACK_RE = re.compile(r"(?:^|_)(?:I2C_?)?S(?:DA|CL)\d*(?:$|_)", re.I)
RESET_FALLBACK_RE = re.compile(
    r"(?:^|_)(?:NRST|RESET|RST_N|RESET_N|BOOT\d?)(?:$|_)", re.I)


def fallback_signal_kind(net: str) -> str | None:
    """Classify a net name by token boundaries, or None when no token matches."""
    if I2C_FALLBACK_RE.search(net or ""):
        return "i2c"
    if RESET_FALLBACK_RE.search(net or ""):
        return "reset"
    return None

# Backwards-compatible alias. The tables themselves live in rules.json now;
# this name stays because fix.py and the tests import it.
RETENTION = rules.TH.get("r01_retention", {})
SURGE_K = rules.TH.get("r02_surge_k", {})


def cap_f(s: str) -> float | None:
    if not s:
        return None
    s = str(s).strip().replace("μ", "u").replace("µ", "u")
    m = re.match(r"^([0-9.]+)\s*([pnumu]?)f?$", s, re.I)
    if m:
        return float(m.group(1)) * {"": 1, "p": 1e-12, "n": 1e-9, "u": 1e-6, "m": 1e-3}.get(m.group(2).lower(), 1)
    return None


def ohm(s: str) -> float | None:
    if not s:
        return None
    s = str(s).replace("Ω", "").replace("R", "").replace("r", "").strip()
    m = re.match(r"^([0-9.]+)\s*([kKmM]?)$", s)
    return float(m.group(1)) * {"": 1, "k": 1e3, "K": 1e3, "m": 1e6, "M": 1e6}[m.group(2)] if m else None


def retention(dielectric: str, ratio: float) -> float:
    """Conservative DC-bias retention, read from the active rule set."""
    table = rules.retention_table(dielectric)
    for k in sorted(table):
        if ratio <= k + 1e-9:
            return table[k]
    return max(table.values()) if table else 1.0


def rail_capacitance_budget(caps: list[dict[str, Any]],
                            nets: list[dict[str, Any]]) -> list[dict[str, Any]]:
    """Per-DC-rail nominal vs DC-biased effective capacitance.

    This is a PHYSICAL OBSERVATION, not a verdict. No target capacitance is
    assumed, no threshold is crossed, no finding is emitted: the tool reports
    what the parts on this very board actually contribute after DC bias and
    leaves the design decision to the reader. Every number is traceable to
    real refs and to the active (unmodified) retention rule set.

    Only rails whose voltage is KNOWN from the project (net name, regulator
    output or user declaration) are budgeted. Capacitors lacking dielectric,
    rating or DC voltage are skipped and counted, never guessed.
    """
    # `declared["nets"]` is a dict keyed by net name after the inferred merge;
    # callers outside audit() may hand us the inferred list form. Accept both.
    net_items: list[dict[str, Any]] = []
    if isinstance(nets, dict):
        net_items = [dict(spec, net=name) if isinstance(spec, dict) else {"net": name}
                     for name, spec in nets.items()]
    else:
        net_items = [n for n in (nets or []) if isinstance(n, dict)]

    volts: dict[str, float] = {}
    for n in net_items:
        name = n.get("net")
        v = n.get("voltage")
        if name and isinstance(v, (int, float)) and not isinstance(v, bool) and v > 0:
            volts[str(name)] = float(v)

    groups: dict[str, list[dict[str, Any]]] = {}
    skipped: dict[str, int] = {}
    for c in caps or []:
        net = str(c.get("net") or "")
        if net not in volts:
            continue
        cn = cap_f(c.get("value") or c.get("cn") or "")
        vr = c.get("vrated")
        vd = c.get("vdc")
        d = str(c.get("dielectric") or "").lower()
        if not cn or not vr or vd is None or d not in RETENTION:
            skipped[net] = skipped.get(net, 0) + 1
            continue
        vdc = float(vd)
        vrated = float(vr)
        if vrated <= 0 or vdc < 0:
            skipped[net] = skipped.get(net, 0) + 1
            continue
        ratio = vdc / vrated
        keep = retention(d, ratio)
        groups.setdefault(net, []).append({
            "ref": str(c.get("ref") or ""),
            "dielectric": d,
            "vrated": vrated,
            "vdc": vdc,
            "bias_ratio": round(ratio, 3),
            "retention": round(keep, 3),
            "nominal_uF": round(cn * 1e6, 6),
            "effective_uF": round(cn * keep * 1e6, 6),
        })

    out: list[dict[str, Any]] = []
    for net in sorted(groups):
        items = groups[net]
        # A one-cap "budget" invites a conclusion from a single data point.
        if len(items) < 2:
            continue
        nominal = round(sum(i["nominal_uF"] for i in items), 6)
        effective = round(sum(i["effective_uF"] for i in items), 6)
        pct = round(100.0 * effective / nominal, 1) if nominal else 0.0
        worst = sorted((i for i in items if i["retention"] < 0.7),
                       key=lambda i: -i["nominal_uF"] * (1 - i["retention"]))
        alerts = [{
            "ref": i["ref"], "nominal_uF": i["nominal_uF"],
            "effective_uF": i["effective_uF"],
            "retention": i["retention"], "dielectric": i["dielectric"],
            "vrated": i["vrated"], "vdc": i["vdc"],
        } for i in worst]
        options: list[str] = []
        if alerts:
            # Quantify an UPGRADE PATH without picking a part number: assume a
            # dielectric with >=70% retention at the same bias, which is what
            # the active table gives X7R at ratio <= 0.5. Labelled an option,
            # never a finding or a recommendation of a specific component.
            recovered = round(sum(a["nominal_uF"] * 0.7 for a in alerts)
                              + (effective - sum(a["effective_uF"] for a in alerts)), 6)
            refs = "、".join(a["ref"] for a in alerts[:6])
            more = f" 等 {len(alerts)} 颗" if len(alerts) > 6 else ""
            options.append(
                f"选项（非结论）：{refs}{more} 的偏压保持率低于 70%；"
                f"若在同位置改用偏压保持率≥70% 的介质且耐压≥2×Vdc，"
                f"本网络有效容值可回升至约 {recovered:g}µF。是否必要取决于你的纹波/瞬态目标。")
        out.append({
            "kind": "rail_capacitance_budget",
            "net": net,
            "rail_voltage": volts[net],
            "caps_counted": len(items),
            "caps_skipped": skipped.get(net, 0),
            "nominal_uF": nominal,
            "effective_uF": effective,
            "retention_pct": pct,
            "alerts": alerts,
            "options": options,
            "basis": "真实网表位号 + 料号介质/耐压 + 网络已知直流电压 + rules.json 降额表（未改动）",
            "note": "物理观察，不是判定：未假设目标容值，未产生 finding，"
                    "也不计入待确认。是否够用由设计目标决定。",
        })
    return out


def _pub_path(p: Any) -> str:
    """Collapse a local absolute path to placeholders before it is published.

    report.json is distributed as evidence, so it must not carry the analyst's
    home directory or temp folder. Same rule report_html uses for display:
    keep the tail (which is the meaningful part), drop the prefix.
    """
    s = str(p if p is not None else "")
    if not s:
        return s
    m = re.search(r"[A-Za-z]:\\Users\\[^\\]+\\AppData\\Local\\Temp|/tmp|/var/folders/[^/]+/[^/]+/T",
                  s, re.I)
    if m:
        return "<临时目录>" + s[m.end():]
    m = re.search(r"^(?:[A-Za-z]:\\Users\\[^\\]+|/home/[^/]+|/Users/[^/]+)", s, re.I)
    if m:
        return "<用户目录>" + s[m.end():]
    return s


def _recompute_coverage(auto_rules: list[str],
                        blocked: dict[str, Any],
                        declared: dict[str, Any],
                        facts: dict[str, Any] | None = None) -> tuple[list[str], dict[str, Any]]:
    """Upgrade coverage for rules the human has just unblocked.

    The inferred coverage says "R01 needs a capacitor dielectric and a
    rated voltage". If the human then supplied both, R01 IS now judgeable
    -- but the inferred block, computed before the answer existed, still
    says it is blocked. This pass promotes those rules.

    It ONLY PROMOTES. A rule that inference could already judge stays
    judged, even when this function cannot see why (R07 needs PCB copper
    geometry, R06 needs a domain mapping -- neither is derivable from the
    merged declaration alone). Downgrading here would silently weaken the
    verdict, which is the opposite of what this tool exists to prevent.
    """
    caps = [c for c in (declared.get("capacitors") or [])
            if isinstance(c, dict)]
    nets = declared.get("nets") or {}
    net_items: list[dict[str, Any]] = []
    if isinstance(nets, dict):
        net_items = [dict(v, net=k) for k, v in nets.items()
                     if isinstance(v, dict)]
    elif isinstance(nets, list):
        net_items = [n for n in nets if isinstance(n, dict)]

    with_params = [c for c in caps
                   if c.get("dielectric") and c.get("vrated") is not None]
    with_rail = [c for c in caps
                 if c.get("vrated") is not None and c.get("vdc") is not None]
    # R01 only CONCLUDES when there is something to fall short of: the
    # target capacitance. Without it the rule can still compute the
    # derated value, but "3.3uF effective" is a number, not a verdict --
    # so the rule is judgeable only when at least one capacitor has a
    # stated requirement. Saying "R01 blocked by dielectric" while the
    # real blocker is "nobody said what capacitance was needed" would
    # point the user at the wrong question.
    with_requirement = [c for c in with_params
                         if c.get("required") not in (None, "", [])]
    ics = [i for i in (declared.get("ics") or []) if isinstance(i, dict)]
    ics_with_power = [i for i in ics if i.get("power_net")]
    nets_have_ic_pin = any(n.get("has_ic_pin") for n in net_items)
    hv_nets = [n for n in net_items if (n.get("voltage") or 0) >= 60]
    pcb_geometry = bool(((facts or {}).get("pcb_geometry") or {}).get("pads")) \
        or bool(((facts or {}).get("pcb_geometry") or {}).get("cross_net_by_pair"))
    fb = [f for f in (declared.get("feedback_dividers") or [])
          if isinstance(f, dict)]
    fb_ready = bool(fb) and all(
        f.get("rtop") and f.get("rbottom") and f.get("vref") is not None
        and f.get("vout_target") is not None for f in fb)
    mos = [m for m in (declared.get("mosfets") or []) if isinstance(m, dict)]
    mos_ready = bool(mos) and all(
        m.get("i_rms") is not None and m.get("vds_peak") is not None
        and m.get("rds_on") is not None and m.get("vds_rated") is not None
        for m in mos)

    now: dict[str, bool] = {
        "R01": bool(with_requirement),
        "R02": bool(with_rail),
        "R03": fb_ready,
        "R04": bool(ics_with_power),
        "R05": nets_have_ic_pin,
        "R06": bool(declared.get("domains")),
        "R07": bool(hv_nets) and pcb_geometry,
        "R08": True,
        "R09": mos_ready,
    }
    reasons = {
        "R01": ["capacitor dielectric / rated voltage"],
        "R02": ["capacitor rated voltage / steady rail voltage"],
        "R03": ["Vref / target Vout / divider resistances"],
        "R04": ["IC power net (a pin named VDD/VCC/... must be wired)"],
        "R05": ["a net that actually reaches a device pin"],
        "R06": ["two named domains to compare"],
        "R07": ["a high-voltage rail (>60V) and real PCB copper geometry"],
        "R08": [],
        "R09": ["working I_rms and Vds peak (ratings from datasheet)"],
    }
    auto = set(auto_rules)
    for rule, ok in now.items():
        if ok:
            auto.add(rule)
    auto_rules = sorted(auto)
    blocked = {k: reasons.get(k, []) for k in reasons if k not in auto}
    return auto_rules, blocked


def audit(facts: dict[str, Any], declared: dict[str, Any] | None = None,
          inferred: dict[str, Any] | None = None,
          topology: dict[str, Any] | None = None) -> dict[str, Any]:
    declared = declared or {}
    inferred = inferred or {}
    real: dict[str, dict[str, Any]] = {c["ref"]: c for c in facts.get("components", [])}
    # Refs whose pin sits on a DRAWN wire that carries no net name. The wire
    # exists but the drawing does not resolve it, so the connectivity around
    # this part is incomplete: a rule must not conclude "missing" from it.
    # (Pins with no wire at all are NOT counted -- those are genuine NC pins.)
    dangling_refs: set[str] = set()
    for pc in ((topology or {}).get("pin_contacts") or []):
        if pc.get("ref") and not pc.get("net"):
            dangling_refs.add(str(pc["ref"]))
    geo_only = bool((facts.get("pcb_geometry") or {}).get("pads"))
    if not real and not geo_only:
        return {"ok": True, "tool": "eda-preflight", "summary": {"total": 0},
                "findings": [],
                "coverage": {
                    "rules_total": 9, "rules_hit": [],
                    "rules_automatically_evaluable": [],
                    "rules_evaluable_count": 0,
                    "blocked_by_design_intent": {},
                    "note": "No project files: nothing could be evaluated.",
                },
                "verdict": {
                    "state": "indeterminate", "findings": 0, "evaluable_rules": 0,
                    "rejected_conclusions": 0, "geometry_gate": "no_geometry",
                    "reasons": ["这个目录里没有原理图、网表或 PCB 几何，"
                                "没有任何东西被检查过"],
                    "note": "Nothing was read, so nothing was cleared. This is an "
                            "input error, not a pass.",
                },
                "questions": [],
                "gate": {"blocked": True,
                "reason": "No components in real editor netlist and no real PCB geometry; refusing to emit findings from declarations alone."}}
    if not real:
        # Geometry-only mode: component-bound rules are refused, but R07 keeps
        # the voltage/design intent from declarations and measures clearance
        # from the real .epcb2 instead of trusting a hand-typed distance.
        declared = {"clearances": declared.get("clearances", [])} if declared else {}

    # --- Merge inferred design intent (zero-declaration path) ---------------
    # The inferred block is derived entirely from the real project files
    # (netlist + schematic geometry + PCB copper). It is merged UNDER the
    # user's declaration: an explicit human value always wins, and inferred
    # values only fill gaps. `source` on each finding records which was used.
    merged_sources: dict[str, str] = {}
    if inferred:
        for key in ("capacitors", "nets", "ics", "feedback_dividers", "mosfets", "domains"):
            if key == "nets":
                merged_nets = dict(declared.get("nets") or {})
                # `inferred["nets"]` is a LIST of net records; the declared
                # form is a DICT keyed by net name. Normalise both.
                inferred_nets = inferred.get("nets") or []
                if isinstance(inferred_nets, dict):
                    inferred_items = [dict(v, net=k) for k, v in inferred_nets.items()]
                else:
                    inferred_items = list(inferred_nets)
                for spec in inferred_items:
                    net = spec.get("net")
                    if not net:
                        continue
                    cur = merged_nets.get(net)
                    if not cur:
                        merged_nets[net] = dict(spec)
                        merged_sources[f"net:{net}"] = "<inferred>"
                    else:
                        for k, v in spec.items():
                            if cur.get(k) in (None, {}, [], "") and v not in (None, {}, [], ""):
                                cur[k] = v
                                merged_sources[f"net:{net}.{k}"] = "<inferred>"
                declared["nets"] = merged_nets
                continue
            merged_list = list(declared.get(key) or [])
            have = {str(item.get("ref")) for item in merged_list if item.get("ref")}
            for item in (inferred.get(key) or []):
                ident = str(item.get("ref") or item.get("ic") or "")
                if not ident:
                    continue
                if ident in have:
                    # The ref exists on BOTH sides. Merge FIELD BY FIELD
                    # instead of dropping the inferred item: the pre-filled
                    # draft lists every capacitor with the fields it could
                    # not derive left as null, so skipping the whole
                    # inferred record would discard the very parameters the
                    # human was asked about. A human value always wins; the
                    # inferred value fills a gap; a genuine disagreement is
                    # recorded as a conflict rather than silently resolved.
                    cur = next((m for m in merged_list
                                if str(m.get("ref") or m.get("ic") or "") == ident),
                               None)
                    if cur is None:
                        continue
                    for k, v in item.items():
                        if v in (None, {}, [], ""):
                            continue
                        if cur.get(k) in (None, {}, [], ""):
                            cur[k] = v
                            merged_sources[f"{key}:{ident}.{k}"] = "<inferred>"
                        elif cur.get(k) != v and k not in ("source",):
                            # Human value vs derived value disagree. Keep
                            # both: the project's own file wins downstream,
                            # and the conflict stays on the record.
                            cur.setdefault("_conflicts", []).append(
                                {"field": k, "declared": cur.get(k),
                                 "inferred": v})
                    continue
                merged_list.append(item)
                merged_sources[f"{key}:{ident}"] = "<inferred>"
            declared[key] = merged_list

    findings: list[dict[str, Any]] = []
    rejected: list[dict[str, Any]] = []
    # Observations that are real but NOT verdicts: a physical number the tool
    # can compute, paired with an intent it does not know. They are surfaced as
    # questions so the information is not lost, and they never become findings.
    soft_questions: list[dict[str, Any]] = []

    # --- Declared-vs-real consistency gate ---------------------------------
    # A declaration that contradicts the real engineering file is itself a
    # finding-worthy defect: it means the person (or the earlier tool) that
    # wrote it was working from a wrong picture of the board. Detecting it
    # is the strongest possible answer to "is your conclusion preset?" —
    # the tool checks the user's own input against the project.
    if inferred and inferred.get("nets"):
        real_members = {n["net"]: set(n.get("members") or []) for n in inferred["nets"]}
        for net, spec in (declared.get("nets") or {}).items():
            if net not in real_members or not spec.get("members"):
                continue
            claimed = {m for m in spec.get("members") or []}
            actual = real_members[net]
            extra = sorted(claimed - actual)
            if extra:
                rejected.append({
                    "rule": "DECL-CONSISTENCY", "refs": extra,
                    "reason": f"declared net '{net}' lists {extra} as members, but the "
                              f"real connectivity shows '{net}' carries only "
                              f"{sorted(actual) or '(no component)'}",
                    "net": net,
                })
                # A claim contradicted by the file cannot support a finding.
                spec["_membership_contradicted"] = True

    # --- Component-role consistency gate (no declaration) ---
    # The hard gate used to check only "does this ref exist". That allowed a
    # declared capacitor to bind to an LED. Infer the actual role from the
    # REAL netlist and reject contradictions with an auditable reason.
    #
    # Use infer.infer_role -- the SAME inference the rest of the pipeline uses.
    # A second, weaker copy used to live here: it concatenated only part +
    # description and matched "电阻|resistor", so an electrolytic cap whose
    # description said "容值:100uF ... 等效串联电阻(ESR)" was classified as a
    # resistor and silently lost R01/R02/R04. Two implementations of one
    # decision are two chances to disagree; keep exactly one.
    def role_ok(ref: str, expected: str) -> tuple[bool, str]:
        role, why = infer_role(real.get(ref, {}))
        basis = f"{why}; real netlist part='{real.get(ref, {}).get('part')}'"
        if role == "unknown" or role == expected:
            return True, basis
        # A potentiometer is still a resistor for divider math; allow it.
        if expected == "resistor" and role == "potentiometer":
            return True, basis + " (potentiometer accepted as resistor)"
        return False, f"{basis} => inferred '{role}', declared '{expected}'"

    def role_evidence(ref: str) -> dict[str, Any]:
        """How the part's type was established, and how strong that claim is.

        A part typed by its manufacturer part number or its library field is
        a fact about the part. A part typed only by its designator prefix
        ("C12" -> capacitor) is a convention -- on 20 real boards 781 parts
        rested on nothing stronger. That difference belongs in the record:
        a reader can then judge how much a finding deserves.
        """
        role, why = infer_role(real.get(ref, {}))
        strength = role_strength(why)
        return {"role": role, "basis": why, "strength": strength}

    def emit(rule: str, severity: str, confidence: str, title: str,
             refs: list[str], evidence: dict[str, Any], suggestion: str,
             source: str = "<netlist+datasheet>") -> None:
        missing = [r for r in refs if r not in real]
        if missing:
            rejected.append({"rule": rule, "refs": missing,
                             "reason": "ref not present in real editor netlist"})
            return
        attached = []
        for r in refs:
            c = real[r]
            attached.append({"ref": r, "part": c.get("part"), "footprint": c.get("footprint"),
                             "datasheet": c.get("datasheet"), "supplier_part": c.get("supplier_part"),
                             "net_id": c.get("net_id"),
                             "role_evidence": role_evidence(r)})
        # Rule class comes from the EVIDENCE TYPE of the rule, not from how
        # often it fired. Inferred rules (R04/R05/R06) decide from net names
        # and connectivity semantics, not from a physical measurement. They
        # are NOT verdicts at all: emit them as a question with the full
        # evidence attached, never as a finding. That keeps `findings` a
        # list of things the tool actually established, and removes the
        # contradictory "HIGH · non-blocking" label from the report.
        rc = rules.rule_class(rule)
        if rc != "measured":
            soft_questions.append({
                "rule": rule, "ref": ", ".join(str(r) for r in (refs or [])[:6])
                        or "板级",
                "question": f"【推断类·请人工核对】{title}（规则 {rule}）",
                "detail": json.dumps({"evidence": evidence, "severity_label": severity,
                                      "suggestion": suggestion}, ensure_ascii=False),
                "why": "该规则按网络名/连通性推断，非实测证据；"
                       "按标注基准不得作为判定结论，仅供人工核对",
            })
            return
        findings.append({"rule": rule, "severity": severity, "confidence": confidence,
                         "rule_class": rc, "blocking": True,
                         "title": title, "evidence": evidence, "suggestion": suggestion,
                         "source": source, "verified_components": attached})

    caps = declared.get("capacitors", [])
    nets = declared.get("nets", {})

    def audit_ref(rule: str, ref: str | None, context: str) -> bool:
        """Gate check: record any declared ref absent from the real netlist."""
        if not ref:
            return False
        if ref not in real:
            rejected.append({"rule": rule, "refs": [ref], "context": context,
                             "reason": "declared ref not present in real editor netlist"})
            return False
        return True

    # Role-consistency gate: reject declared parts whose real netlist role
    # contradicts the rule (e.g. an LED declared as a capacitor).
    for cap in caps:
        ref = cap.get("ref")
        if audit_ref("R01/R02/R04", ref, "declared capacitor"):
            ok, why = role_ok(ref, "capacitor")
            if not ok:
                rejected.append({"rule": "R01/R02/R04", "refs": [ref], "context": "role gate",
                                 "reason": "declared capacitor but " + why})
    for mos in declared.get("mosfets", []):
        ref = mos.get("ref")
        if audit_ref("R09", ref, "declared mosfet"):
            ok, why = role_ok(ref, "mosfet")
            if not ok:
                rejected.append({"rule": "R09", "refs": [ref], "context": "role gate",
                                 "reason": "declared mosfet but " + why})
    for ic in declared.get("ics", []):
        ref = ic.get("ref")
        if audit_ref("R04", ref, "declared ic"):
            ok, why = role_ok(ref, "ic")
            if not ok:
                rejected.append({"rule": "R04", "refs": [ref], "context": "role gate",
                                 "reason": "declared ic but " + why})

    for net_name, spec in nets.items():
        for r in (spec.get("members") or []):
            audit_ref("R05", r, f"net {net_name}")
    for item in declared.get("domains", []):
        for r in (item.get("members") or []):
            audit_ref("R06", r, "domain")
    for item in declared.get("clearances", []):
        for r in (item.get("members") or []):
            audit_ref("R07", r, "clearance")
    for fb in declared.get("feedback_dividers", []):
        for r in (fb.get("ref_top"), fb.get("ref_bottom")):
            audit_ref("R03", r, "feedback divider")

    for cap in caps:
        ref = cap.get("ref")
        if not ref or ref not in real:
            continue
        if not role_ok(ref, "capacitor")[0]:
            continue
        d = str(cap.get("dielectric", "")).lower()
        if d not in RETENTION:
            continue
        cn, vr, vd = cap_f(cap.get("value", "")), cap.get("vrated"), cap.get("vdc")
        if not cn or not vr or vd is None:
            continue
        ratio = float(vd) / float(vr); keep = retention(d, ratio); eff = cn * keep
        declared_req = cap_f(cap.get("required", "")) if cap.get("required") else 0.0
        if not declared_req:
            # Without a stated requirement there is nothing to be SHORT of.
            # The physics is NOT hidden as a "please tell me your target"
            # question any more: rail_capacitance_budget() reports the same
            # number as a first-class observation with an explicit upgrade
            # OPTION, so the reader gets an answer without typing anything.
            continue
        if eff < declared_req * 0.8:
            # The suggestion must carry the NUMBER the reader has to hit.
            # "目标有效容值达标" tells them they are short of something
            # without saying what; the required value is right here in
            # the evidence, so it goes into the sentence. A target the
            # reader cannot write down is not a target.
            emit("R01", "high", "high", f"{ref} 直流偏压下有效容值不足", [ref],
                 {"dielectric": d, "Vdc": vd, "Vrated": vr, "bias_ratio": round(ratio, 3),
                  "C_nom": cn, "retention": keep, "C_eff": round(eff, 12),
                  "C_required": declared_req},
                 f"目标有效容值 ≥ {declared_req * 1e6:g}µF"
                 f"（当前 {eff * 1e6:.2g}µF，缺口 {max(declared_req - eff, 0) * 1e6:.2g}µF）："
                 f"改用 C0G/NP0、加大封装或提升耐压。")

    for cap in caps:
        ref = cap.get("ref")
        if not ref or ref not in real:
            continue
        if not role_ok(ref, "capacitor")[0]:
            continue
        net = str(cap.get("net", "")); nt = nets.get(net, {}).get("type", "") or "general"
        for k in rules.TH.get("r02_surge_k", {}):
            if k == "default":
                continue
            if k in net.lower():
                nt = k; break
        vr = cap.get("vrated"); vs = cap.get("vdc") or nets.get(net, {}).get("voltage")
        if not vr or vs is None:
            continue
        k_surge = rules.surge_k(nt)
        need = float(vs) * k_surge
        if float(vr) < need:
            emit("R02", "high", "high", f"{ref} 耐压不足以承受浪涌", [ref],
                 {"net": net, "net_type": nt, "Vsteady": vs, "Vrated": vr,
                  "K_surge": k_surge, "Vrequired": round(need, 2)},
                 f"耐压至少选到 {need:.1f}V。")

    for fb in declared.get("feedback_dividers", []):
        refs = [r for r in (fb.get("ref_top"), fb.get("ref_bottom")) if r]
        rt, rb = ohm(fb.get("rtop", "")), ohm(fb.get("rbottom", ""))
        vref, tgt = fb.get("vref"), fb.get("vout_target")
        if not rt or not rb or vref is None or tgt is None:
            continue
        vout = float(vref) * (1 + rt / rb); p = vout ** 2 / (rt + rb)
        pk = str(fb.get("package", "0402")).lower()
        pr = rules.resistor_power_w(pk)
        pe = max(p * rt / (rt + rb), p * rb / (rt + rb))
        err = abs(vout - float(tgt)) / float(tgt)
        if err > rules.r03().get("vout_tolerance", 0.05) or pe > rules.r03().get("power_derating", 0.5) * pr:
            # Name the resistor value that hits the target instead of saying
            # "raise the divider". Rbottom = Rtop x Vref / (Vout_target -
            # Vref) is the same arithmetic the fix list uses, so the
            # suggestion and the change list cannot drift apart.
            rb_need = round(float(rt) * float(vref) / (float(tgt) - float(vref)), 1) \
                if float(tgt) != float(vref) else None
            emit("R03", "high", "medium", "反馈分压输出偏差或功耗过大", refs,
                 {"refs": refs, "Rtop": rt, "Rbottom": rb, "Vref": vref,
                  "Vout_calc": round(vout, 4), "Vout_target": tgt,
                  "error_pct": round(err * 100, 2), "P_each": round(pe, 5), "P_rated": pr},
                 (f"把 Rbottom 由 {rb} Ω 改为 {rb_need} Ω，使输出由 {vout:.3g} V 达到 {tgt} V"
                  f"（当前偏差 {err * 100:.1f}%）；" if rb_need else
                  f"输出应为 {tgt} V（当前 {vout:.3g} V，偏差 {err * 100:.1f}%）；")
                 + f"单只耗散 {pe:.3g} W，额定 {pr} W；提高分压阻值或改用更大封装。")

    for ic in declared.get("ics", []):
        ref = ic.get("ref")
        if not ref or ref not in real:
            continue
        if not role_ok(ref, "ic")[0]:
            continue
        net = ic.get("power_net", "")
        if not net:
            # No power pin was identified on this IC, so "which capacitors
            # decouple it" has no answer: an empty list would be read as
            # "no decoupling" and produce a finding out of missing input.
            # Staying silent here keeps R04 out of the evaluable list too.
            continue
        cs = [c for c in caps if c.get("net") == net]
        issues = []
        max_uf = float(rules.r04().get("single_cap_max_uf", 10.0))
        max_dist = float(rules.r04().get("max_distance_mm", 3.0))
        if not cs:
            issues.append("no_decoupling")
        elif len(cs) == 1 and (cap_f(cs[0].get("value", "")) or 0) > max_uf * 1e-6:
            issues.append("no_hf_decoupling")
        for c in cs:
            if c.get("distance_mm") is not None and float(c["distance_mm"]) > max_dist:
                issues.append(f"too_far:{c.get('ref')}")
        if issues:
            emit("R04", "high" if "no_decoupling" in issues else "medium", "medium",
                 f"{ref} 去耦有效性不足", [ref],
                 {"ic": ref, "power_net": net, "caps": [c.get("ref") for c in cs], "issues": issues},
                 f"每个电源脚就近放 100nF（<{max_dist:g}mm）。")

    for net, spec in nets.items():
        members = [r for r in spec.get("members", []) if r]
        if not members:
            continue
        # Authoritative symbol pin names (e.g. JTMS-SWDIO / TRACESWO) can
        # refute a net-name-based I2C/reset class. When refuted, never let the
        # name fallback re-introduce the class -- that is the whole point of
        # the refutation. Keep it as a soft question, not a finding.
        if spec.get("signal_refuted"):
            soft_questions.append({
                "rule": "R05", "ref": net,
                "question": (f"网络 {net} 的分类被符号引脚名推翻："
                             f"{spec['signal_refuted']}。请确认这是不是 I2C/复位信号。"),
                "why": "引脚名（来自符号库）比网络名权威，不据可疑网络名判缺上拉",
            })
            continue
        st = str(spec.get("signal", "")).lower()
        if not st:
            # A naive substring test used to classify "SCLK" (the I2S bit
            # clock on audio codecs like ES8311) as I2C SCL, inventing a
            # missing pull-up on a net that has no I2C role at all.
            st = fallback_signal_kind(net) or ""
        if st not in ("i2c", "reset", "enable"):
            continue
        # PRECONDITION (fixed after a false-positive review): a pull-up
        # requirement only makes sense on a net that actually reaches a
        # device pin. A resistor plus an MCU with no shared signal net is
        # not an I2C bus — it is two unrelated parts. Without an IC pin on
        # the net, the rule is skipped rather than guessing.
        if not spec.get("has_ic_pin", False):
            continue
        if spec.get("pull"):
            continue  # a pull-up IS drawn and was found: nothing to report
        # No pull-up found. That is a legitimate finding ONLY if the net is
        # fully resolved; a two-terminal part sitting on an unnamed wire means
        # the drawing does not connect, so the honest answer is a question, not
        # "the board is missing a pull-up".
        dangling = sorted({str(m) for m in members if str(m) in dangling_refs
                           and (role_ok(m, "resistor")[0] or role_ok(m, "capacitor")[0]
                                or role_ok(m, "diode")[0] or role_ok(m, "inductor")[0])})
        if dangling:
            soft_questions.append({
                "rule": "R05", "ref": net,
                "question": (f"网络 {net} 上 {', '.join(dangling)} 有引脚落在没有网络名的"
                             f"导线上，无法确认是否已有上拉/下拉。请核对这些连线。"),
                "why": "连通性不完整时不能判定「缺上拉」",
            })
            continue
        emit("R05", "high", "medium", f"网络 {net} 缺少确定电平（{st}）", members,
             {"net": net, "signal_type": st, "members": members, "pull": None,
              "has_ic_pin": True},
             "I2C 加 4.7k 上拉；RESET/BOOT/EN 加确定电平。")

    # R06 — cross-domain connection.
    #
    # FALSE-POSITIVE FIX (after a review round): the old check reported a
    # short whenever two declared domains merely shared a COMPONENT. A
    # decoupling capacitor between VCC_3V3 and GND is normal and correct;
    # flagging it is a defect in the rule, not in the board.
    #
    # The corrected rule asks a connectivity question:
    #   * Are the two domains actually the SAME electrical net?  -> short
    #   * Are they joined by a series element (0R / ferrite bead)?
    #     -> a deliberate link; only worth a note when undocumented
    #   * Otherwise they are merely coupled through a capacitor or a
    #     multi-terminal device -> NOT a domain violation.
    def _is_series_link(ref: str) -> bool:
        """True for a 0R / 0-ohm / ferrite bead style link component."""
        c = real.get(ref, {})
        text = " ".join(str(c.get(k, "")) for k in ("part", "description")).lower()
        if re.search(r"0\s*(?:ω|ohm|欧|r\b)|零欧|磁珠|bead|ferrite", text):
            return True
        if re.search(r"^r\d+", str(c.get("footprint") or ""), re.I):
            # a resistor whose value decodes to 0 ohm
            rd = (inferred.get("catalogue") or [])
            for entry in rd:
                if entry.get("ref") == ref:
                    val = (entry.get("res_decode") or {}).get("value_ohm")
                    return val is not None and float(val) <= 0.5
        return False

    # Build the electrical graph: nets are nodes, multi-terminal devices are
    # edges. Two domain nets are "the same net" only if they are literally
    # the same net name.
    domain_nets: dict[str, set[str]] = {}
    for item in declared.get("domains", []):
        a, b = item.get("a", ""), item.get("b", "")
        for net in (a, b):
            if net:
                domain_nets.setdefault(net, set()).add(net)
    net_domain_of: dict[str, str] = {}
    for item in declared.get("domains", []):
        for net in (item.get("a", ""), item.get("b", "")):
            if net:
                net_domain_of.setdefault(net, item.get("a", ""))

    for item in declared.get("domains", []):
        a, b = item.get("a", ""), item.get("b", "")
        refs = [r for r in (item.get("members") or []) if r]
        if not a or not b:
            continue

        # Case 1: the two domains ARE the same net -> genuine short.
        if a == b:
            emit("R06", "high", "medium", f"电源域 {a} 与 {b} 同名直连", refs,
                 {"domain_a": a, "domain_b": b, "connection": "same_net",
                  "members": refs},
                 "确认该网络是否应拆分。")
            continue

        # Case 2: joined by a series element -> deliberate link.
        link_refs = []
        for r in refs:
            if _is_series_link(r):
                link_refs.append(r)
        # A component that sits on BOTH nets is the actual bridge.
        bridge = []
        for r in refs:
            on_a = r in (nets.get(a, {}).get("members") or [])
            on_b = r in (nets.get(b, {}).get("members") or [])
            if on_a and on_b:
                bridge.append(r)

        if bridge and any(_is_series_link(r) for r in bridge):
            via = bridge[0]
            if not item.get("allowed_direct") and not item.get("via_documented"):
                emit("R06", "medium", "medium",
                     f"电源域 {a}/{b} 经 {via} 连接未在 BOM 标注", [via],
                     {"domain_a": a, "domain_b": b, "via": item.get("via") or via,
                      "connection": "series_element", "members": bridge},
                     "在 BOM 与原理图标注连接意图。")
            continue

        # Case 3: a capacitor / multi-terminal part merely touches both
        # domains -> that is normal coupling, NOT a violation. The old rule
        # reported this; it was the false positive. Recorded as checked, not
        # as a finding.
        if bridge and not any(_is_series_link(r) for r in bridge):
            rejected.append({
                "rule": "R06", "refs": bridge,
                "reason": "domains coupled only through a non-series component "
                          "(e.g. decoupling capacitor); not an electrical short",
                "domain_a": a, "domain_b": b,
            })
            continue

        # No shared component at all -> nothing to report.
        rejected.append({
            "rule": "R06", "refs": refs,
            "reason": f"no electrical connection between '{a}' and '{b}' "
                      f"found in the real connectivity graph",
            "domain_a": a, "domain_b": b,
        })

    # R07: high-voltage clearance / creepage.
    #
    # The measurement MUST be the distance between the copper of the declared
    # HV net and the copper of the declared LV net. A previous version fell
    # back to "min distance from ANY pad/via to the board outline", which is a
    # different physical quantity: it silently attributed an unrelated (often
    # net-less) copper feature to the declared net pair. When the declared
    # pair cannot be measured, the result is reported as `unmeasured` — never
    # substituted with a number that does not belong to the named nets.
    geo = facts.get("pcb_geometry") or {}
    ggate = evaluate_geometry_gate(facts, topology)
    measured_edge_mm = (geo.get("min_pad_to_edge_mm")
                        if ggate["board_edge_trusted"] else None)
    measured_cross_mm = (geo.get("min_cross_net_edge_mm")
                         if ggate["cross_net_trusted"] else None)
    outline_pts = geo.get("outline_points", 0)
    copper_by_net = geo.get("copper_by_net") or {}
    cross_by_pair = (geo.get("cross_net_by_pair") or {}
                     if ggate["cross_net_trusted"] else {})
    unmeasured: list[dict[str, Any]] = []

    for item in declared.get("clearances", []):
        refs = [r for r in (item.get("members") or []) if r]
        v, cl = item.get("vdiff"), item.get("clearance_mm")
        if v is None:
            continue
        net_hv = item.get("net_hv") or "HV"
        net_lv = item.get("net_lv") or "LV"
        req = rules.creepage_mm(v)

        # Only copper that actually belongs to one of the two declared nets
        # may serve as the measurement.
        hv_copper = copper_by_net.get(net_hv)
        lv_copper = copper_by_net.get(net_lv)
        pair_key = "|".join(sorted([net_hv, net_lv]))
        pair = cross_by_pair.get(pair_key)
        # True when the project has a real .epcb2 to measure against at all.
        has_geometry = bool(copper_by_net) or bool(cross_by_pair) or bool(geo.get("pads"))

        if pair is not None:
            actual = pair["edge_mm"]
            basis = "measured_cross_net_copper_from_epcb2"
            owner = {"a": pair["a"], "b": pair["b"]}
        elif not has_geometry:
            # No PCB geometry in this project at all. A declared clearance is
            # then the only input, and it is reported as such — never mixed
            # with, or upgraded to, a measured value.
            if cl is None:
                unmeasured.append({"rule": "R07", "net_hv": net_hv, "net_lv": net_lv,
                                   "reason": "no PCB geometry and no declared clearance",
                                   "required_mm": req})
                continue
            actual, basis, owner = float(cl), "declared_only_no_pcb_geometry", None
        elif hv_copper and lv_copper:
            # Both nets have copper but no pair was measured (e.g. identical
            # geometry on the same layer). Still not measurable.
            unmeasured.append({"rule": "R07", "net_hv": net_hv, "net_lv": net_lv,
                               "reason": "both nets have copper but no cross-net pair measured",
                               "required_mm": req})
            continue
        elif hv_copper is None and not copper_by_net.get(""):
            unmeasured.append({"rule": "R07", "net_hv": net_hv, "net_lv": net_lv,
                               "reason": f"net '{net_hv}' has no copper in the .epcb2",
                               "required_mm": req})
            continue
        elif lv_copper is None and not copper_by_net.get(""):
            unmeasured.append({"rule": "R07", "net_hv": net_hv, "net_lv": net_lv,
                               "reason": f"net '{net_lv}' has no copper in the .epcb2",
                               "required_mm": req})
            continue
        elif cl is not None:
            # Geometry exists but does not cover this net pair. A declared
            # value is still usable as an explicitly-labelled fallback.
            actual, basis, owner = float(cl), "declared_only_no_measurable_copper_pair", None
        else:
            unmeasured.append({"rule": "R07", "net_hv": net_hv, "net_lv": net_lv,
                               "reason": "no measurable copper for the declared net pair",
                               "required_mm": req})
            continue

        if actual < req:
            ev = {"Vdiff": v, "required_mm": req, "actual_mm": actual,
                  "measurement_basis": basis, "declared_clearance_mm": cl,
                  "outline_points": outline_pts, "pcb_bytes": geo.get("bytes"),
                  "net_hv": net_hv, "net_lv": net_lv}
            if owner:
                ev["measured_between"] = owner
            emit("R07", "critical", "high" if basis.startswith("measured") else "medium",
                 f"{net_hv} 与 {net_lv} 间距不足", refs, ev,
                 f"加大间距至 ≥{req}mm，按 IEC 60664 复核。")

    # R07-GEO: board-edge clearance detected directly from the PCB file, no
    # declaration required. This is a DIFFERENT physical quantity from the
    # net-to-net creepage above, and it is reported as such: the owner (which
    # net the copper belongs to) is carried in the evidence.
    edge_owner = geo.get("min_pad_to_edge_owner") or {}
    # A negative distance larger than a small tolerance means the copper
    # centre is OUTSIDE the board outline. In older projects those objects
    # are usually mechanical mounting holes stored at off-board coordinates,
    # not signal copper. Reporting them as "copper too close to edge" is a
    # false positive, so we hold the finding and ask instead of asserting a
    # physical violation from a coordinate that cannot be a board feature.
    implausible_edge = (measured_edge_mm is not None and measured_edge_mm < -1.0)
    edge_min = float(rules.r07().get("board_edge_min_mm", 0.25))
    if measured_edge_mm is not None and measured_edge_mm < edge_min and not implausible_edge:
        geo_refs = [c.get("ref") for c in facts.get("components", [])][:1]
        emit("R07", "high", "high", "铜箔到板边间距过小（PCB 几何实测）", [],
             {"actual_mm": measured_edge_mm, "min_mm": edge_min,
              "measurement_basis": "measured_copper_to_board_outline_from_epcb2",
              "owner_net": edge_owner.get("net", ""),
              "owner_kind": edge_owner.get("kind"),
              "outline_points": outline_pts, "pcb_bytes": geo.get("bytes")},
             f"将铜箔内缩至距板边 ≥{edge_min:g}mm。", source="<epcb2>")
    elif implausible_edge:
        # This is NOT a clearance defect and must never be presented as one.
        # The copper sits outside the outline, so the "distance to the board
        # edge" is negative -- a coordinate artefact (a mounting hole stored
        # off-board, or two different origins), not copper that is too close
        # to the edge. Asserting a physical violation from such a coordinate
        # is a false positive, and a FALSE POSITIVE THAT FAILS THE BUILD is
        # the worst kind: on the 泰山派3M board this single medium finding
        # made the tool exit 1 on a clean board.
        #
        # So it is recorded in the gate's rejected list -- kept, auditable,
        # visible in the report as "not measured" -- but it is NOT a finding
        # and it does NOT affect the exit code. The real clearance check
        # (the branch above) is untouched: a measured violation is still a
        # blocking high finding.
        rejected.append({
            "rule": "R07", "refs": [], "scope": "board",
            "reason": "unmeasured: 板框与公司坐标可能不匹配，板边间距未判定",
            "detail": {
                "reported_edge_mm": measured_edge_mm,
                "owner_net": edge_owner.get("net", ""),
                "owner_kind": edge_owner.get("kind"),
                "why": "copper centre lies outside the outline; likely a "
                       "mounting hole or a coordinate-system mismatch, "
                       "not a clearance defect",
                "outline_points": outline_pts, "pcb_bytes": geo.get("bytes"),
            },
            "suggestion": "确认板框坐标与焊盘坐标是否同一坐标系，再复测板边间距。",
            "severity_label": "medium", "confidence": "low",
            # Informational: this records that a measurement was NOT made.
            # It must not flip the board's verdict -- the board is judged by
            # what was measured, and a coordinate suspicion is not a
            # measurement. It also stays OUT of the first screen.
            "informational": True,
        })

    if unmeasured:
        for u in unmeasured:
            rejected.append({"rule": u["rule"], "refs": [], "scope": "board",
                             "reason": "unmeasured: " + u["reason"],
                             "net_hv": u.get("net_hv"), "net_lv": u.get("net_lv")})

    if geo and not ggate["board_edge_trusted"]:
        edge_reason = next((r for r in (ggate.get("reasons") or []) if "板边" in r),
                           "板框未闭合或证据不足，板边间距未判定")
        rejected.append({"rule": "R07", "refs": [], "scope": "board",
                         "reason": "unmeasured: " + edge_reason})

    for sheet in facts.get("sheets", []):
        cnt = sheet.get("counts", {})
        parts = sum(1 for k, v in cnt.items() if k in ("PART", "COMPONENT")) or 1
        labels, wires = cnt.get("NETLABEL", 0), cnt.get("WIRE", 0)
        lpc, wpc = labels / parts, wires / parts
        # "Netlist-style": many labels but almost no wires relative to labels.
        # A single token wire must not mask 30 labels on 1 part.
        label_to_wire = labels / max(wires, 1)
        r08 = rules.r08()
        if (lpc > r08.get("label_per_component", 3.0)
                and (wpc <= r08.get("wire_per_component", 0.5)
                     or label_to_wire >= r08.get("label_to_wire", 5.0))):
            emit("R08", "medium", "high", f"图页 {sheet.get('name')} 疑似网表画法", [],
                 {"sheet": sheet.get("name"), "netlabels": labels, "wires": wires,
                  "parts": parts, "labels_per_part": round(lpc, 2), "wires_per_part": round(wpc, 2)},
                 "为关键网络补真实导线。", source="<esch2>")

    def footprint_package(fp: str) -> str | None:
        """Derive a package class from the REAL netlist footprint string."""
        s = fp.lower()
        if "to247" in s or "to-247" in s:
            return "to247"
        if "to252" in s or "to-252" in s:
            return "to252"
        if "to220" in s or "to-220" in s:
            return "to220"
        if "sot23" in s or "sot-23" in s:
            return "sot23"
        if "sop8" in s or "so8" in s or "so-8" in s:
            return "sop8"
        return None

    for mos in declared.get("mosfets", []):
        ref = mos.get("ref")
        if not ref or ref not in real:
            continue
        if not role_ok(ref, "mosfet")[0]:
            continue
        i, vds, rds, vr = mos.get("i_rms"), mos.get("vds_peak"), mos.get("rds_on"), mos.get("vds_rated")
        if not i or not rds or not vr:
            continue
        p = float(i) ** 2 * float(rds)
        declared_pk = str(mos.get("package") or "").lower() or None
        fp = str(real[ref].get("footprint") or "")
        net_pk = footprint_package(fp)
        # 真实网表封装优先；声明只作对照。豆包在跨模型测试中抓到过
        # 声明 sot23 / 网表 TO-247 导致 P_max 算错 200 倍的真 bug。
        pk = net_pk or declared_pk or "sot23"
        conflict = bool(declared_pk and net_pk and declared_pk != net_pk)
        pm = rules.package_max_w(pk)
        issues = []
        r09 = rules.r09()
        if p > r09.get("cond_derating", 0.6) * pm:
            issues.append("power")
        if vds and float(vds) > r09.get("vds_derating", 0.8) * float(vr):
            issues.append("vds")
        if issues:
            # Same rule as R01/R03: the suggestion must carry the number
            # the reader has to hit. For the voltage item that number is
            # the rated voltage the part needs; for the power item it is
            # the dissipation the package has to absorb.
            need_vds = round(float(vds) / r09.get("vds_derating", 0.8)) if vds else None
            need_p = round(float(p) / r09.get("cond_derating", 0.6), 4)
            emit("R09", "high", "medium", f"MOS {ref} 功耗或耐压裕量不足", [ref],
                 {"ref": ref, "I_rms": i, "Vds_peak": vds, "Vds_rated": vr, "Rds_on": rds,
                  "P_cond": round(p, 4), "P_max": pm,
                  "package_declared": declared_pk, "package_from_netlist": net_pk,
                  "netlist_footprint": fp, "package_conflict": conflict,
                  "P_max_basis": "netlist_footprint" if net_pk else "declared",
                  "issues": issues},
                 (f"选 Vds 额定 ≥ {need_vds} V 的型号（工作 Vds {vds} V）；" if need_vds else "")
                 + (f"选封装耗散 ≥ {need_p} W 的型号（当前耗散 {p:.3g} W，"
                    f"该封装上限 {pm:g} W）；" if need_p else "")
                 + "必要时降低 Rds(on)；复核 SOA 曲线。")


    findings.sort(key=lambda f: (SEV.get(f["severity"], 9), f["rule"]))
    # Coverage: which rules could actually be evaluated, and why not.
    rules_total = 9
    hit = sorted({f["rule"] for f in findings})
    auto = (inferred.get("coverage") or {}).get("per_rule") if inferred else None
    if auto:
        auto_rules = sorted(k for k, v in auto.items() if v.get("auto"))
        blocked = {k: v.get("blocked_by") for k, v in auto.items() if not v.get("auto")}
        # The inferred coverage was computed from the DERIVED parameters.
        # Once a human has answered a question, the merged declaration
        # carries values that inference never had, so coverage must be
        # recomputed from what is now actually known -- otherwise a board
        # that has just been unblocked still reports "R01 blocked by
        # capacitor dielectric / rated voltage", and the user is asked
        # for an answer they already gave.
        auto_rules, blocked = _recompute_coverage(auto_rules, blocked, declared,
                                                   facts)
    else:
        auto_rules = hit
        blocked = {}
    # "0 findings" is not the same statement as "nothing was decidable".
    # Keep the distinction in the data, so the HTML cannot silently collapse
    # a gated, unevaluated board into a clean bill of health.
    gate_reasons: list[str] = []
    if ggate.get("status") == "unmeasured":
        gate_reasons.extend(ggate.get("reasons") or [])
    if inferred is not None and not auto_rules:
        gate_reasons.append("没有可自动评估的规则，0 条不代表通过")
    # A board where most rules never got their numbers is NOT cleared. Saying
    # "clear" here would be the exact claim this project exists to refuse: the
    # report would read "no risk" when 8 of 9 rules were never checked.
    if blocked and not findings:
        gate_reasons.append(
            f"只评估了 {len(auto_rules)}/{rules_total} 条规则，"
            f"另外 {len(blocked)} 条缺设计意图（{', '.join(sorted(blocked))}）未评估，"
            "不能据此判为无风险")
    if rejected:
        gate_reasons.append(f"{len(rejected)} 条结论被证据门禁拦下，未参与结论")
    # ---- Rule classes + the fourth verdict state ---------------------------
    # MEASURED rules (R01/R02/R03/R07/R08/R09) decide from a physical number
    # or a device parameter; they are blocking. INFERRED rules (R04/R05/R06)
    # decide from a net name / connectivity semantics; they are informational
    # and can never enter the core verdict. This split is by evidence type,
    # NOT by sample size or observed precision.
    core_findings = [f for f in findings if rules.is_core_rule(f["rule"])]
    info_findings = [f for f in findings if not rules.is_core_rule(f["rule"])]
    measured_all = sorted(rules.MEASURED_RULES)
    core_evaluated = [r for r in measured_all if r in auto_rules]
    core_blocked = [r for r in measured_all if r not in auto_rules]
    # clear_core requires a MEANINGFUL majority of measured rules evaluated
    # and clean (>= half of the 6 measured rules). Both ends matter:
    #   * too strict (require all 6) -> unreachable on real boards where
    #     R03/R07/R09 always need design intent;
    #   * too loose (require >=1) -> a board evaluating only R08 (1/9) would
    #     be called "core passed", which is exactly '部分评估判通过'.
    # The threshold is a structural property of the rule set (>= half of the
    # measured class), NOT a tuned hit/precision number.
    core_min = (len(measured_all) + 1) // 2
    core_complete = len(core_evaluated) >= core_min
    # Hard gates that no 'clear'-flavoured state may ever wrap.
    # An entry marked informational records that something was NOT measured;
    # it is not itself a reason to withhold a verdict on what WAS measured.
    blocking_rejected = [r for r in rejected if not r.get("informational")]
    hard_gate_fail = (bool(blocking_rejected)
                      or ggate.get("status") == "unmeasured"
                      or (inferred is not None and not auto_rules))
    core_notes = []
    if core_blocked:
        core_notes.append(
            "核心项未覆盖：" + ", ".join(core_blocked) +
            "（缺设计意图/几何，未评估；未评估不等于通过）")
    if info_findings:
        core_notes.append(
            "推断类提示（" + ", ".join(sorted({f['rule'] for f in info_findings})) +
            "）按网络名/连通性推断，非实测，不进入核心判据，仅供人工核对")

    if core_findings:
        # Only a MEASURED hit blocks. Inferred hits alone never reach here.
        verdict_state = "findings"
    elif hard_gate_fail:
        verdict_state = "indeterminate"
    elif not findings and len(auto_rules) == rules_total and not blocked:
        # Strict 'clear' UNCHANGED: all 9 evaluated, none hit.
        verdict_state = "clear"
    elif core_complete and not findings:
        # Fourth state: a majority of measured rules evaluated and clean;
        # inferred rules produced no finding either. Missing design-intent
        # rules stay listed, never called a pass.
        verdict_state = "clear_core"
        core_notes.append(
            f"测量类核心项 {len(core_evaluated)}/{len(measured_all)} 已评估且未命中"
            f"（门槛 ≥{core_min}）；全规则评估 {len(auto_rules)}/{rules_total}")
    elif core_complete and info_findings:
        # Measured core clean, but inferred rules raised informational findings.
        # Not blocking, yet honest: keep it distinguishable from a clean core.
        verdict_state = "clear_core"
        core_notes.append(
            f"测量类核心项 {len(core_evaluated)}/{len(measured_all)} 已评估且未命中"
            f"（门槛 ≥{core_min}）；另有推断类提示（不阻塞）")
    else:
        # Some core rules were never evaluated -> indeterminate, never a pass.
        verdict_state = "indeterminate"

    verdict = {
        "state": verdict_state,
        "findings": len(findings),
        "blocking_findings": len(core_findings),
        "informational_findings": len(info_findings),
        "evaluable_rules": len(auto_rules),
        "core_rules": measured_all,
        "core_evaluated": core_evaluated,
        "core_blocked": core_blocked,
        "core_notes": core_notes,
        "rejected_conclusions": len(rejected),
        "geometry_gate": ggate.get("status"),
        "reasons": gate_reasons,
        "note": ("indeterminate = 证据门禁未过或无规则可评估，不是通过；"
                 "clear = 九条全评估且无命中；"
                 "clear_core = 测量类核心项全评估且无命中，"
                 "推断类规则不进入核心判据，缺设计意图的规则未评估不等于通过。"),
    }

    # Which bytes were judged. preflight.py injects the digest of the file the
    # user actually handed over; when audit.py runs on its own we fall back to
    # the project path recorded in facts.json. Either way it is a hash of the
    # input, never a claim that the input was "the current version".
    _input_block = dict(facts.get("input") or {})
    if not _input_block.get("sha256"):
        _pp = (facts.get("project") or {}).get("path")
        if _pp:
            _input_block = toolmeta.digest_input(Path(str(_pp)))

    _tool = toolmeta.tool_block(ROOT)
    _ruleset = rules.meta()
    _tool["rules_version"] = _ruleset.get("version") or _tool.get("rules_version")

    return {
        "ok": True, "tool": _tool,
        "generated_at": datetime.now(timezone.utc).isoformat(),
        "ruleset": {
            "version": _ruleset.get("version"),
            "basis": _ruleset.get("basis"),
            "overridden": bool(_ruleset.get("overridden")),
            "overrides": _ruleset.get("overrides") or {},
            "source": _ruleset.get("source"),
            # The thresholds that were actually applied, copied into the report.
            # Three months later "which numbers did you use?" has to be
            # answerable from this file alone, not from a git checkout.
            "thresholds_applied": rules.TH,
        },
        "disclaimer": {
            "zh": toolmeta.DISCLAIMER,
            "en": toolmeta.DISCLAIMER_EN,
            "basis": "references/rules.md",
        },
        "input": _input_block,
        "project": {**facts.get("project", {}),
                    "path": _pub_path((facts.get("project") or {}).get("path"))},
        "geometry_gate": ggate,
        "gate": {"blocked": False, "real_netlist_components": len(real),
                 "geometry_only": geo_only and not real,
                 "pcb_geometry_source": _pub_path((facts.get("pcb_geometry") or {}).get("path")),
                 "rejected_findings": rejected,
                 "inferred_merged": bool(inferred),
                 "note": "Findings from declarations alone are systematically rejected. "
                         "In geometry-only mode, only .epcb2-derived checks are emitted."},
        "summary": {"total": len(findings),
                    **{s: sum(1 for f in findings if f["severity"] == s)
                       for s in ("critical", "high", "medium", "low")}},
        "verdict": verdict,
        "findings": findings,
        # Zero-input physics: nominal vs DC-biased effective capacitance per
        # known power rail. Observations are NOT findings and NOT questions:
        # they are numbers the tool can stand behind without design intent.
        "observations": rail_capacitance_budget(
            declared.get("capacitors") or [], declared.get("nets") or []),
        "coverage": {
            "rules_total": rules_total,
            "rules_hit": hit,
            "rules_automatically_evaluable": auto_rules,
            "rules_evaluable_count": len(auto_rules),
            "blocked_by_design_intent": blocked,
            "note": "Untested rules mean no evidence was supplied; not a pass. "
                    "'rules_automatically_evaluable' lists the rules this project "
                    "could be judged on with zero manual declaration.",
        },
        "questions": consolidate_questions(
            _drop_answered(
                (list(inferred.get("questions") or []) if inferred else [])
                + soft_questions,
                declared)),
    }


# Which parameter each kind of question asks for. A question is dropped
# once the merged declaration already carries that value for its refs --
# the human answered it, so asking again is noise, and the whole point of
# the question plan is that the count reflects ANSWERS still needed.
_QUESTION_FIELD = {
    "capacitor_dielectric": "dielectric",
    "capacitor_vrated": "vrated",
    "net_vdc": "voltage",
    "mos_working_point": "i_rms",
}


def _drop_answered(questions: list[dict[str, Any]],
                    declared: dict[str, Any]) -> list[dict[str, Any]]:
    """Remove questions whose answer is already present in the declaration."""
    from askplan import _kind_of, _refs_of

    caps = {c.get("ref"): c for c in (declared.get("capacitors") or [])
            if isinstance(c, dict) and c.get("ref")}
    nets = declared.get("nets") or {}
    mos = {m.get("ref"): m for m in (declared.get("mosfets") or [])
           if isinstance(m, dict) and m.get("ref")}

    out: list[dict[str, Any]] = []
    for q in questions or []:
        kind = _kind_of(q)
        field = _QUESTION_FIELD.get(kind)
        if not field:
            out.append(q)
            continue
        refs = _refs_of(q)
        if not refs:
            out.append(q)
            continue
        answered = 0
        for r in refs:
            if kind == "capacitor_dielectric":
                c = caps.get(r)
                if c and c.get("dielectric") not in (None, "", []):
                    answered += 1
            elif kind == "capacitor_vrated":
                c = caps.get(r)
                if c and c.get("vrated") not in (None, "", []):
                    answered += 1
            elif kind == "net_vdc":
                spec = nets.get(r)
                if isinstance(spec, dict) and spec.get("voltage") not in (None, "", []):
                    answered += 1
            elif kind == "mos_working_point":
                m = mos.get(r)
                if m and m.get("i_rms") not in (None, "", []):
                    answered += 1
        # Only drop it when EVERY ref it covers is answered. A group that is
        # half answered must stay, otherwise the unanswered half disappears.
        if refs and answered == len(refs):
            continue
        out.append(q)
    return out


def main() -> int:
    ap = argparse.ArgumentParser(description="Evidence-gated parametric safety auditor")
    ap.add_argument("--facts", required=True)
    ap.add_argument("--declared")
    ap.add_argument("--inferred", help="Optional inferred.json from infer.py (zero-declaration path)")
    ap.add_argument("--topology", help="Optional topology.json from connectivity.py")
    ap.add_argument("--rules", help="Optional company rule set (JSON) overriding the "
                                    "built-in thresholds in rules.json")
    ap.add_argument("--out")
    args = ap.parse_args()
    topology = None
    if args.topology and Path(args.topology).exists():
        topology = json.loads(Path(args.topology).read_text(encoding="utf-8"))
    try:
        if args.rules:
            rules.apply_rules(args.rules)
        facts = json.loads(Path(args.facts).read_text(encoding="utf-8"))
        dec = json.loads(Path(args.declared).read_text(encoding="utf-8")) if args.declared else {}
        inf = json.loads(Path(args.inferred).read_text(encoding="utf-8")) if args.inferred else {}
        rep = audit(facts, dec, inf, topology)
    except Exception as exc:
        print(json.dumps({"ok": False, "error": str(exc)}, ensure_ascii=False), file=sys.stderr)
        return 2
    text = json.dumps(rep, ensure_ascii=False, indent=2)
    if args.out:
        Path(args.out).write_text(text, encoding="utf-8")
        print(json.dumps({"ok": True, "out": args.out, "summary": rep["summary"],
                          "coverage": rep["coverage"],
                          "gate": rep["gate"]}, ensure_ascii=False))
    else:
        print(text)
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
