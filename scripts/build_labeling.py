#!/usr/bin/env python3
"""Write tests/evidence/labeling.json from HUMAN labels + the evidence draft.

This encodes a manual review of the 11 R05 findings on the three highest-hit
boards (B16=5, B08=4, B15=2). Every label carries:
  - basis: the concrete topology fact used to decide (never empty);
  - confidence: inferred | confirmed_by_schematic.

`confirmed_by_schematic` is reserved for a label where the symbol-library pin
NAME plus the real device part number together settle the question (e.g. a pin
named JTMS-SWDIO on a named SWD header cannot be an I2C SDA). `inferred` is used
where the conclusion rests on topology/architecture reasoning without a
schematic annotation.

The script recomputes counts from the labels it writes. It never hard-codes a
precision number, and it refuses to write a label with an empty basis.
"""
from __future__ import annotations

import json
import sys
from collections import Counter
from pathlib import Path
from typing import Any

ROOT = Path(__file__).resolve().parent.parent
DRAFT = ROOT / "tests" / "evidence" / "r05_evidence_draft.json"
OUT = ROOT / "tests" / "evidence" / "labeling.json"

# (board, net) -> (label, basis, confidence, rule_class)
# label: TP = true positive (a real missing pull-up / undriven level)
#        FP = false positive (should never have been reported)
#        N_A = cannot be adjudicated from the available evidence
# rule_class: measured | inferred  (R05 is an INFERENCE rule: signal type is
# deduced from the net name, not measured from the board)
LABELS: dict[tuple[str, str], tuple[str, str, str, str]] = {
    # ---- B16: STM32F405 smart cup mat -------------------------------------
    ("B16", "OLED_SCL_PB3_SUB"): (
        "FP",
        "U9 is part '1.65寸屏幕NV3007' (a display module; pin name SCL) reached "
        "only via FPC2, a 6P FPC connector. This is a board-to-module breakout: "
        "the bus master and its pull-ups live on the module side, not on this "
        "board. No board-side IC signal pin is undriven.",
        "inferred", "inferred"),
    ("B16", "OLED_SDA_PB5_SUB"): (
        "FP",
        "Same display breakout as SCL: U9 (NV3007 display, pin SDA) + FPC2 "
        "connector only. Pull-ups belong to the module/master side; reporting "
        "'this board lacks a pull-up' misattributes a modular interface.",
        "inferred", "inferred"),
    ("B16", "OLED_SCL_PB3"): (
        "FP",
        "U16 = STM32F405RGT6; the contact on this net is U16.55 with symbol pin "
        "name 'PB3(JTDOTRACESWO)' -- an SWO/JTAG trace pin, NOT an I2C SCL. "
        "Net name 'OLED_SCL_PB3' is a designer label, but the authoritative "
        "symbol pin name refutes the I2C classification.",
        "confirmed_by_schematic", "inferred"),
    ("B16", "OLED_SDA_PB5"): (
        "FP",
        "U16.57 pin name is 'PB5' (plain GPIO, not I2C SDA); peer is FPC1.2 "
        "connector. Classified I2C purely by the net label 'OLED_SDA_PB5'.",
        "confirmed_by_schematic", "inferred"),
    ("B16", "SWD_SDA_PA13"): (
        "FP",
        "P1 part = 'STM32-2.54下载针-五线SWD' (5-wire SWD download header); "
        "U16.46 pin name = 'PA13(JTMS-SWDIO)' and U16.55 = "
        "'PB3(JTDOTRACESWO)'. This is the SWD debug port. The 'SDA' in the net "
        "name means SWD data, not I2C data -- signal type misclassified.",
        "confirmed_by_schematic", "inferred"),
    # ---- B08: Pocket-KVM ---------------------------------------------------
    ("B08", "I2C_SCL"): (
        "N_A",
        "U4 = TC358743XBG HDMI bridge, pin H4 symbol name 'I2C_SCL' (supports "
        "I2C); peer FPC4.21 is a 30P FPC connector to another board. The "
        "controller/master and its required pull-ups may sit on the far side "
        "of the connector; no board-side resistor and no schematic note settle "
        "whether THIS board must supply them. Cannot adjudicate.",
        "inferred", "inferred"),
    ("B08", "I2C_SDA"): (
        "N_A",
        "U4 pin G4 symbol name 'I2C_SDA' (supports I2C); peer FPC4.22 is the "
        "same 30P FPC breakout. As with SCL, whether pull-ups belong here or "
        "to the module on the other side is undecidable from these files.",
        "inferred", "inferred"),
    ("B08", "TP_SCL_3V3"): (
        "FP",
        "Q1 = 2N7002 NMOS used as a level shifter: source S on TP_SCL_3V3, "
        "drain D on TP_SCL_1V8. The pull-up R3 (VCC<->TP_SCL_1V8) is present "
        "and the tool DOES detect it on the 1V8 side. The 3V3 side is a "
        "bidirectional level-shifter node, not an I2C bus; 'TP' = test point. "
        "Net name contains SCL but the topology and pin names refute I2C.",
        "inferred", "inferred"),
    ("B08", "TP_SDA_3V3"): (
        "FP",
        "Q2 = 2N7002 level shifter, S on TP_SDA_3V3, D on TP_SDA_1V8; pull-up "
        "R6 (VCC<->TP_SDA_1V8) detected on the 1V8 side. Level-shifter node "
        "misread as I2C SDA by net-name fallback.",
        "inferred", "inferred"),
    # ---- B15: 6-axis robot arm ---------------------------------------------
    ("B15", "SDA"): (
        "FP",
        "OLED1 part '0.42 OLED' contacts D1/D2 are parallel display data pins, "
        "not I2C; U2 = CH32V203C8T6 pin PB9 (plain GPIO), U3 = MT6816 magnetic "
        "sensor pin 'PB9'. The board ALSO has a real I2C_SDA net with R28 pull-"
        "down, proving the designer names true I2C nets 'I2C_SDA'. This net is "
        "a GPIO/parallel-data bus mislabeled by the name-fallback.",
        "confirmed_by_schematic", "inferred"),
    ("B15", "SCL"): (
        "FP",
        "OLED1 pin D0 is a parallel display data pin; U2/U3 pin PB8 plain GPIO. "
        "The genuine I2C_SCL net on this board carries R27 pull-up to VCC_3V3. "
        "This net is misclassified solely from the 'SCL' substring.",
        "confirmed_by_schematic", "inferred"),
}


def main() -> int:
    draft = json.loads(DRAFT.read_text(encoding="utf-8"))
    items = draft["items"]
    records = []
    for it in items:
        key = (it["board"], it["net"])
        if key not in LABELS:
            print(f"[FAIL] no human label for {key}", file=sys.stderr)
            return 1
        label, basis, confidence, rclass = LABELS[key]
        if not basis.strip():
            print(f"[FAIL] empty basis for {key}", file=sys.stderr)
            return 1
        if confidence not in ("inferred", "confirmed_by_schematic"):
            print(f"[FAIL] bad confidence for {key}", file=sys.stderr)
            return 1
        rec = {
            "board": it["board"], "net": it["net"],
            "rule": "R05", "rule_class": rclass,
            "label": label, "basis": basis, "confidence": confidence,
            "evidence": {
                "members": it["members"], "member_roles": it["member_roles"],
                "pin_contacts": it["pin_contacts"],
                "tool_signal_type": it["tool_signal_type"],
                "resistors_touching_net": it["resistors_touching_net"],
            },
        }
        records.append(rec)

    n = len(records)
    labels = Counter(r["label"] for r in records)
    conf = Counter(r["confidence"] for r in records)
    tp, fp, na = labels["TP"], labels["FP"], labels["N_A"]
    # Precision is defined only over adjudicated items; N_A is excluded from
    # the denominator and reported separately. Never invent a number.
    denom = tp + fp
    precision = round(tp / denom, 4) if denom else None

    out = {
        "kind": "human_labeling_baseline",
        "purpose": "manual TP/FP/N-A baseline for R05; the ONLY source of any "
                   "precision figure in this project",
        "rules_for_labeling": {
            "TP": "a real, board-side undriven signal requiring a pull-up",
            "FP": "should not have been reported (wrong signal class, connector "
                  "breakout, level shifter, or tool miss-classification)",
            "N_A": "cannot be adjudicated from engineering files alone",
        },
        "sample": {
            "boards": ["B16", "B08", "B15"],
            "selection_basis": "top three R05-hit boards by the real batch: "
                               "B16=5, B08=4, B15=2 (11 of 20 R05 findings). "
                               "B13 excluded: zero R05 hits.",
            "total": n,
            "rule_class": "R05 is an INFERENCE rule (signal type deduced from "
                          "net name), not a MEASURED rule",
        },
        "statistics": {
            "TP": tp, "FP": fp, "N_A": na,
            "adjudicated": denom,
            "precision": precision,
            "precision_definition": "TP/(TP+FP); N_A excluded from denominator",
            "confidence_breakdown": dict(conf),
            "sample_size_note": ("11 labelled items total, but per-rule-class "
                                 "precision requires >=5 items of that class; "
                                 "R05 inference-class has 11 items here."),
            "caveat": "Sample is the three highest-hit boards, NOT a random "
                      "sample of all 20: it is a worst-case FP hunt, so this "
                      "precision is a lower bound and must not be extrapolated "
                      "to the whole batch.",
        },
        "items": records,
    }
    OUT.parent.mkdir(parents=True, exist_ok=True)
    OUT.write_text(json.dumps(out, ensure_ascii=False, indent=2), encoding="utf-8")
    print(json.dumps({"written": str(OUT), "items": n, "TP": tp, "FP": fp,
                      "N_A": na, "precision": precision, "confidence": dict(conf)},
                     ensure_ascii=False, indent=2))
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
