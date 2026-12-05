#!/usr/bin/env python3
"""Cross-check the part-number decoder against the REAL device library.

The decoder reads a manufacturer's ordering code. That is the weakest
evidence source in the tool -- an off-by-one position or a wrong unit
produces a confident, wrong number, and a wrong number produces a false
finding. So every decoded value is checked here against what the device
library itself says about the same part.

The library descriptions were recorded once from the real editor (see
tests/fixtures/library_samples.json), so this test runs offline and needs
no account, no key and no network.

Usage:
    python scripts/decoder_check.py [--json]
"""
from __future__ import annotations

import argparse
import json
import sys
from pathlib import Path
from typing import Any

ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(ROOT / "scripts"))

from infer import decode_capacitor, fmt_cap  # noqa: E402
from library_lookup import parse_description  # noqa: E402

SAMPLES = ROOT / "tests" / "fixtures" / "library_samples.json"


def close(a: float, b: float) -> bool:
    scale = max(abs(a), abs(b), 1e-30)
    return abs(a - b) / scale <= 0.01


def _size(pkg: str) -> str:
    """Package size without the series prefix ("C0603" -> "0603")."""
    digits = "".join(ch for ch in str(pkg) if ch.isdigit())
    return digits or str(pkg)


def main() -> int:
    ap = argparse.ArgumentParser(description="Check the decoder against the library")
    ap.add_argument("--json", action="store_true")
    args = ap.parse_args()

    data = json.loads(SAMPLES.read_text(encoding="utf-8"))
    parts: dict[str, Any] = data.get("parts") or {}

    rows: list[dict[str, Any]] = []
    failures: list[str] = []

    for part, sample in parts.items():
        # 1. the structured-description parser must read the vendor string
        parsed = parse_description(sample.get("library_description") or "")
        if not close(float(parsed.get("value", 0.0)), float(sample["value"])):
            failures.append(f"{part}: description parser value {parsed.get('value')} "
                            f"!= library {sample['value']}")
        if not close(float(parsed.get("vrated", 0.0)), float(sample["vrated"])):
            failures.append(f"{part}: description parser vrated {parsed.get('vrated')} "
                            f"!= library {sample['vrated']}")
        if str(parsed.get("dielectric", "")).upper() != str(sample["dielectric"]).upper():
            failures.append(f"{part}: description parser dielectric "
                            f"{parsed.get('dielectric')} != library {sample['dielectric']}")

        # 2. the part-number decoder must agree with the library
        dec = decode_capacitor(part)
        if not dec:
            failures.append(f"{part}: decoder returned nothing")
            continue
        if dec.get("value_f") is None or not close(float(dec["value_f"]),
                                                   float(sample["value"])):
            failures.append(f"{part}: decoder value {fmt_cap(dec.get('value_f'))} "
                            f"!= library {fmt_cap(sample['value'])}")
        if dec.get("vrated") is None or not close(float(dec["vrated"]),
                                                  float(sample["vrated"])):
            failures.append(f"{part}: decoder vrated {dec.get('vrated')} "
                            f"!= library {sample['vrated']}")
        if str(dec.get("dielectric") or "").upper() != str(sample["dielectric"]).upper():
            failures.append(f"{part}: decoder dielectric {dec.get('dielectric')} "
                            f"!= library {sample['dielectric']}")
        # the library footprint carries a package-series prefix ("C0603"),
        # the decoder produces the bare size ("0603") -- compare the sizes
        if dec.get("package") and _size(dec["package"]) != _size(str(sample.get("footprint") or "")):
            failures.append(f"{part}: decoder package {dec.get('package')} "
                            f"!= library footprint {sample.get('footprint')}")

        rows.append({
            "part": part,
            "library": {"value": fmt_cap(sample["value"]), "vrated": sample["vrated"],
                        "dielectric": sample["dielectric"],
                        "footprint": sample.get("footprint")},
            "decoded": {"value": fmt_cap(dec.get("value_f")), "vrated": dec.get("vrated"),
                        "dielectric": dec.get("dielectric"),
                        "package": dec.get("package")},
        })

    payload = {
        "ok": not failures,
        "tool": "eda-preflight",
        "kind": "decoder_crosscheck",
        "principle": "The part-number decoder is only allowed to speak about "
                     "parts whose code has been verified against the vendor's "
                     "own library description. Anything it cannot decode is "
                     "asked for, never guessed.",
        "checked": len(rows),
        "rows": rows,
        "failures": failures,
    }
    if args.json:
        print(json.dumps(payload, ensure_ascii=False, indent=2))
    else:
        print(f"decoder cross-check: {len(rows) - len(failures)}/{len(rows)} parts agree "
              f"with the device library")
        for r in rows:
            print(f"  {r['part']:<20} library {r['library']['value']:>7} "
                  f"{r['library']['vrated']:>5}V {r['library']['dielectric']:<5} "
                  f"| decoded {r['decoded']['value']:>7} {r['decoded']['vrated']:>5}V "
                  f"{r['decoded']['dielectric']}")
        for f in failures:
            print("  FAIL " + f)
    return 0 if not failures else 1


if __name__ == "__main__":
    raise SystemExit(main())
