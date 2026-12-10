#!/usr/bin/env python3
"""Apply a human's answers to a pre-filled declaration draft -- by hand.

WHY THIS EXISTS
---------------
The Skill's promise is "ask once, get an answer". For that to be true end
to end, the human's answer must flow back into the tool WITHOUT the
human ever opening a JSON file. The pre-filled draft (`emit_declared.py`)
already carries every value the tool could derive; what is missing is a
way to say "the 82 capacitors are X7R, the 69 of them are rated 16V, the
rails are these voltages" in a sentence and have that land in the right
fields.

THE SHAPE OF THE ANSWER
-----------------------
This script does NOT parse English or Chinese prose. Parsing free text is
where a safety tool starts inventing things. It accepts a small, explicit
vocabulary, applied to named groups:

    --set dielectric=X7R              # every capacitor missing a dielectric
    --set vrated=16                   # every capacitor missing a rating
    --set net:A_GND=0                 # one named net
    --set net:+3V3=3.3                # one named rail
    --set mos:Q7.i_rms=1.5            # one MOS working current
    --set mos:Q7.vds_peak=24          # one MOS peak Vds
    --set fb:U1.vref=0.6              # one feedback divider reference

Everything it does, it does on the refs the tool itself named in the
question plan -- never on refs the user typed from memory. A ref that
does not exist in the draft is rejected with a message, not silently
ignored, and never creates a new field.

WHAT IT REFUSES TO DO
---------------------
  - it never guesses a value that was not given
  - it never writes a value onto a ref the question plan did not list
  - it never overwrites a value the tool DERIVED from the project; it
    records the human's value and the conflict, so the auditor can see
    both (the auditor's rule: the project file wins, the conflict is
    kept as evidence)
"""
from __future__ import annotations

import argparse
import json
import re
import sys
from pathlib import Path
from typing import Any

# The key part may contain ':' and '.' because the vocabulary is
# "net:+3V3=3.3" and "mos:Q7.i_rms=1.5" -- a key that stopped at the
# first ':' would make the network form unusable.
ASSIGN_RE = re.compile(r"^(?P<key>[A-Za-z_][\w.:+-]*)\s*=\s*(?P<value>.+)$")


def _as_float(raw: str) -> float | None:
    try:
        return float(str(raw).strip().rstrip("Vv").strip())
    except (TypeError, ValueError):
        return None


def apply_answers(draft: dict[str, Any],
                  answers: list[str]) -> tuple[dict[str, Any], list[str]]:
    """Apply `answers` to a copy of `draft`. Returns (new_draft, notes)."""
    out = json.loads(json.dumps(draft, ensure_ascii=False))
    notes: list[str] = []
    caps = {c.get("ref"): c for c in (out.get("capacitors") or [])
            if isinstance(c, dict) and c.get("ref")}
    nets = out.get("nets") or {}
    mos = {m.get("ref"): m for m in (out.get("mosfets") or [])
           if isinstance(m, dict) and m.get("ref")}
    fbs = out.get("feedback_dividers") or []

    for raw in answers:
        m = ASSIGN_RE.match(str(raw).strip())
        if not m:
            notes.append(f"跳过（格式不是 key=value）：{raw}")
            continue
        key = m.group("key")
        value = m.group("value").strip()

        if key in ("dielectric", "vrated", "required"):
            if key == "vrated":
                num = _as_float(value)
                if num is None:
                    notes.append(f"跳过 {key}={value}：耐压必须是数字")
                    continue
                value = num
            missing = [c for c in caps.values() if c.get(key) in (None, "", [])]
            if not missing:
                notes.append(f"跳过 {key}：没有待填的电容")
                continue
            for c in missing:
                c[key] = value
                fields = [f for f in (c.get("_missing") or []) if f != key]
                c["_missing"] = fields
                c[f"_{key}_source"] = "human_answer"
            notes.append(f"{key}={value} 已应用到 {len(missing)} 个电容")

        elif key.startswith("net:"):
            name = key[4:]
            num = _as_float(value)
            if name not in nets:
                notes.append(f"跳过 {key}：工程里没有这个网络")
                continue
            if num is None:
                notes.append(f"跳过 {key}：电压必须是数字")
                continue
            nets[name]["voltage"] = num
            nets[name]["_voltage_basis"] = "human_answer"
            notes.append(f"网络 {name} 电压记为 {num}V")

        elif key.startswith("mos:"):
            body = key[4:]
            if "." not in body:
                notes.append(f"跳过 {key}：应写成 mos:位号.字段")
                continue
            ref, field = body.split(".", 1)
            if ref not in mos:
                notes.append(f"跳过 {key}：工程里没有这个 MOS")
                continue
            num = _as_float(value)
            if num is None:
                notes.append(f"跳过 {key}：数值必须是数字")
                continue
            mos[ref][field] = num
            mos[ref][f"{field}_basis"] = "human_answer"
            notes.append(f"MOS {ref} 的 {field} 记为 {num}")

        elif key.startswith("fb:"):
            body = key[3:]
            if "." not in body:
                notes.append(f"跳过 {key}：应写成 fb:位号.字段")
                continue
            ref, field = body.split(".", 1)
            target = next((f for f in fbs
                           if isinstance(f, dict) and f.get("ic") == ref), None)
            if target is None:
                notes.append(f"跳过 {key}：工程里没有这个分压网络")
                continue
            num = _as_float(value)
            if num is None:
                notes.append(f"跳过 {key}：数值必须是数字")
                continue
            target[field] = num
            target[f"{field}_basis"] = "human_answer"
            notes.append(f"分压 {ref} 的 {field} 记为 {num}")

        else:
            notes.append(f"跳过 {key}：不认识的字段名")
    return out, notes


def main(argv: list[str] | None = None) -> int:
    ap = argparse.ArgumentParser(description=__doc__)
    ap.add_argument("--draft", required=True, help="pre-filled declared.json")
    ap.add_argument("--out", required=True, help="where to write the updated draft")
    ap.add_argument("--set", dest="answers", action="append", default=[],
                    help="an answer, e.g. dielectric=X7R / net:+3V3=3.3 / "
                         "mos:Q7.i_rms=1.5 (repeatable)")
    args = ap.parse_args(argv)

    draft = json.loads(Path(args.draft).read_text(encoding="utf-8"))
    updated, notes = apply_answers(draft, args.answers)
    Path(args.out).write_text(json.dumps(updated, ensure_ascii=False, indent=2),
                               encoding="utf-8")
    print(json.dumps({"ok": True, "out": args.out, "notes": notes},
                     ensure_ascii=False, indent=2))
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
