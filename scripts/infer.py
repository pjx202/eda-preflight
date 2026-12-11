#!/usr/bin/env python3
"""Derive design intent from a REAL project — zero manual declaration.

READ-ONLY. Consumes `facts.json` (netlist + PCB geometry) and the
connectivity rebuilt by `connectivity.py`, and emits `inferred.json`: the
subset of `declared.json` that can be derived from the project itself.

THE POINT
---------
A judge who drops an unfamiliar board into this tool must not be told
"please fill in declared.json first". Every rule must declare what it needs:

    netlist       -> derivable from the editor netlist / schematic geometry
    library       -> derivable from the part's own datasheet-grade naming
                     (e.g. an MLCC series code carries dielectric + voltage)
    design_intent -> NOT derivable from any file. Must come from the user.
    geometry      -> derivable from the .epcb2 copper geometry

This module produces everything in the first three buckets that can be
earned honestly, and it says so explicitly when it cannot.

WHAT IS AND IS NOT DERIVABLE
----------------------------
DERIVABLE from real files:
  * device role (LED / capacitor / resistor / potentiometer / MOS / IC /
    varistor) from Manufacturer Part + Description + FootprintName
  * capacitor dielectric and rated voltage from VERIFIED capacitor series
    codes only (Samsung CLxx, plus explicit "10uF/25V/X7R" forms). Codes
    that are not verified (Murata GRM / TDK C-series) are NOT decoded —
    asking is always preferred over guessing.
  * capacitor nominal value from the same code
  * resistor value from the series code
  * power-domain membership from net-name naming convention
    (3V3 / 5V / VBUS / VDD / AGND / PGND / GND ...)
  * which nets carry which components (connectivity.py)
  * I2C bus detection from SDA/SCL net names AND an IC pin on that net
  * feedback divider topology from the FB/VSENSE pin's net
  * decoupling topology from the power pin's net

NOT DERIVABLE (never guessed):
  * the actual DC voltage a rail sits at, beyond what the net name states
  * the required capacitance a design demands
  * the target output voltage of a converter
  * which cross-domain connections are intentional
  * a component's real operating point (I_rms, Vds, Rds(on))

Every inferred item carries `source` and `confidence`. Anything that needs a
human is emitted as a `question` the tool asks, not as a silent default.

Usage:
    python infer.py --facts facts.json [--topology topology.json] [--out inferred.json]
"""
from __future__ import annotations

import argparse
import json
import re
import sys
from pathlib import Path
from typing import Any

try:  # the structured-description parser is shared with the library client
    from library_lookup import parse_description
except Exception:  # noqa: BLE001 - fall back to "no description source"
    def parse_description(desc: str) -> dict[str, Any]:
        return {}

# ---------------------------------------------------------------------------
# Device role inference
# ---------------------------------------------------------------------------
# Order matters: the first pattern that matches wins. Footprint patterns are
# checked FIRST because a footprint name is a stronger statement about what
# the part physically is than a free-text description.
ROLE_BY_FOOTPRINT: list[tuple[str, str]] = [
    ("led", r"^led"),
    # A crystal's footprint is SMD3225-4P / 3225-4P / SMD5032-4P -- a 4-pad
    # package that shares no marker with a capacitor. Matched before the
    # capacitor rule for the same reason as in ROLE_BY_DESCRIPTION: a
    # crystal must never be filed as a capacitor.
    ("oscillator", r"(?:^|[-_])?(?:xtal|crystal|osc)(?:[-_]|$)"),
    # In a V3 .epro2 archive the footprint is a UUID, not a package name:
    # "c016f9dc46cfa19e" starts with "c" followed by digits and used to
    # match the capacitor pattern -- so a buck converter (U1) was filed
    # as a capacitor and the tool asked for its "dielectric". A UUID
    # footprint carries no type information at all, so it is excluded
    # before any pattern is tried.
    ("capacitor", r"^c\d{3,4}|capacitor|_\bcap\b"),
    ("resistor", r"^r\d{3,4}|resistor"),
    ("potentiometer", r"^res-adj|potentiometer|trimmer"),
    ("varistor", r"varistor|mov"),
    ("diode", r"^do_|diode|led"),
    ("inductor", r"^l\d{3,4}|inductor"),
    ("mosfet", r"to-247|to252|to-252|sot-?23"),
    ("ic", r"^qfn|^lqfp|^tqfp|^sop|^soic|^dip-|^msop|^dfn|^qfp"),
]

ROLE_BY_PART: list[tuple[str, str]] = [
    ("connector", r"wafer|header|connector|socket|排针|排母|接插件|端子|插座"),
    ("led", r"led|tled|发光|共阴|共阳|\brgb\b"),
    ("oscillator", r"晶振|晶体谐振|谐振器|振荡器|\bcrystal\b|\bxtal\b|\bosc\b"),
    ("capacitor", r"\bmlcc\b|(?<!负载)电容|capacitor|\bcap\b|np0|c0g|x5r|x7r|y5v"),
    ("varistor", r"压敏|varistor|\bmov\b"),
    ("potentiometer", r"电位器|potentiometer|\bvr\d|可调电阻"),
    ("resistor", r"电阻|resistor|\bres\b|精密电阻|厚膜"),
    ("mosfet", r"\bmos\b|场效应|\bfet\b|hy5204|ao3400|si230|dmg101"),
    ("ic", r"stm32|mcu|芯片|运算放大器|opamp|\bic\b|\bldo\b|稳压"),
]

ROLE_BY_DESCRIPTION: list[tuple[str, str]] = [
    # A header/connector must be recognised BEFORE anything else: the vendor
    # description says "插孔结构:2x20P;间距:2.54mm" and nothing else. Missing
    # this made a 2x20 pin header count as an IC -- which then "needed"
    # decoupling capacitors and "needed" I2C pull-ups on a bus that leaves the
    # board through that very header (the pull-ups live on the module).
    ("connector", r"插孔结构|插针结构|排针|排母|接插件|连接器|端子|插座"
                  r"|header|wafer|connector|socket"),
    ("led", r"led|发光"),
    # A crystal oscillator's description carries "负载电容:20pF" -- the
    # oscillator's LOAD capacitance, a spec of the resonator, not a
    # discrete capacitor on the board. The word 电容 therefore used to match
    # the capacitor rule, and the crystal was filed as a capacitor: it then
    # entered the R01/R02 catalogue and the tool asked the user for its
    # "dielectric" and "rated voltage" -- questions no engineer can answer,
    # because a crystal has neither. The resonator role must be matched
    # BEFORE the capacitor role, and the capacitor word must not fire on a
    # load-capacitance spec.
    ("oscillator", r"晶振|晶体谐振|谐振器|振荡器|crystal|oscillator"),
    ("capacitor", r"(?<!负载)电容|capacitor|multilayer|容值[::]|材质\(温度系数\)"),
    ("resistor", r"电阻|resistor|阻值[::]"),
    ("inductor", r"电感|inductor|感值[::]"),
    ("mosfet", r"mos|场效应|fet"),
    ("ic", r"mcu|芯片|放大器|稳压|regulator|controller"),
]

# Last resort, and a weaker claim than any of the above: the reference
# designator prefix. It is the designer's own statement of what the part is,
# it is stable across every export format, and it survives a library that
# supplies neither a readable footprint nor an English description (a V3
# archive names its footprints by UUID, so "0402" never appears). Only the
# unambiguous prefixes are used, and the basis string says so.
ROLE_BY_DESIGNATOR: list[tuple[str, str]] = [
    ("capacitor", r"^C\d"),
    ("resistor", r"^R\d"),
    ("inductor", r"^(L|FB)\d"),
    ("diode", r"^D\d"),
    ("ic", r"^(U|IC)\d"),
    # X is the near-universal convention for a crystal or oscillator in
    # electronics, and a crystal carries no dielectric and no rated voltage
    # -- so misfiling it as a capacitor produces questions the user cannot
    # answer. Kept last: it only applies when nothing readable said what
    # the part is.
    ("oscillator", r"^X\d"),
]


UUID_FOOTPRINT_RE = re.compile(
    r"^(?:[0-9a-f]{8}-[0-9a-f]{4}-[0-9a-f]{4}-[0-9a-f]{4}-[0-9a-f]{12}"
    r"|[0-9a-f]{16}|[0-9a-f]{8}-[0-9a-f]{8})$", re.I)


def is_uuid_footprint(fp: str) -> bool:
    """Is this footprint name a UUID rather than a package name?

    A V3 .epro2 archive names footprints by UUID ("c016f9dc46cfa19e").
    Such a string carries no type information, yet it can accidentally
    match a type pattern -- "c016f9dc..." starts with "c" followed by
    digits, which is exactly the capacitor pattern. That filed a buck
    converter as a capacitor and the tool then asked for its dielectric.
    """
    return bool(UUID_FOOTPRINT_RE.match(str(fp or "").strip()))


def infer_role(c: dict[str, Any]) -> tuple[str, str]:
    """Infer the real device role from netlist fields. Returns (role, why)."""
    fp = str(c.get("footprint") or "")
    part = str(c.get("part") or "")
    desc = str(c.get("description") or "")
    lname = str(c.get("lcsc_part_name") or "")
    if fp and not is_uuid_footprint(fp):
        for role, pat in ROLE_BY_FOOTPRINT:
            if re.search(pat, fp, re.I):
                return role, f"footprint '{fp}' matches {role}"
    for role, pat in ROLE_BY_PART:
        if part and re.search(pat, part, re.I):
            return role, f"manufacturer part '{part}' matches {role}"
    for role, pat in ROLE_BY_DESCRIPTION:
        if desc and re.search(pat, desc, re.I):
            return role, f"description '{desc[:60]}' matches {role}"
    if lname and re.search(r"\bmlcc\b|电容", lname, re.I):
        return "capacitor", f"LCSC part name '{lname}' matches capacitor"
    ref = str(c.get("ref") or "")
    for role, pat in ROLE_BY_DESIGNATOR:
        if ref and re.search(pat, ref, re.I):
            return role, (f"designator prefix of '{ref}' -> {role} "
                          f"(the part carried no readable role field)")
    return "unknown", "no role pattern matched netlist fields"


# How much a role claim is worth, by the evidence it rests on.
#
# The rules need to know what KIND of thing a part is. A manufacturer part
# number or a library field states it; a reference designator prefix only
# SUGGESTS it. On the 20 real boards, 781 of ~2800 parts could be typed only
# by their designator prefix ("C12" -> capacitor) and another 228 could not
# be typed at all. That is a lot of parts whose role rests on a convention
# rather than on a fact.
#
# So the strength is reported alongside the role, and the audit treats a
# weak claim differently from a strong one: a weak one may raise a
# QUESTION, but it must not carry a FINDING on its own.
ROLE_BASIS_STRENGTH = {
    "footprint": "strong",      # the package name names the part
    "manufacturer part": "strong",  # the ordering code names the part
    "description": "strong",    # the vendor's structured description
    "LCSC part name": "strong",
    "designator prefix": "weak",  # a convention, not a statement about the part
    "no role pattern": "none",
}


def role_strength(why: str) -> str:
    """'strong' | 'weak' | 'none' for an infer_role() basis string."""
    for marker, strength in ROLE_BASIS_STRENGTH.items():
        if marker in why:
            return strength
    return "weak"


# ---------------------------------------------------------------------------
# Parameter extraction: three independent sources, cross-checked
# ---------------------------------------------------------------------------
#
# A capacitor's value / dielectric / voltage rating can come from three
# places, in descending order of authority:
#
#   1. the DEVICE LIBRARY -- the vendor's own structured description for
#      the exact LCSC item the designer chose;
#   2. the NETLIST DESCRIPTION -- that same structured string as it was
#      exported with the project;
#   3. the PART NUMBER -- a manufacturer ordering code, read position by
#      position.
#
# Source 3 is the weakest and the easiest to get wrong, so it is only used
# for schemes VERIFIED against the real library, and every decoded value is
# CROSS-CHECKED against sources 1/2 whenever they exist. A disagreement is
# never silently resolved: the value is dropped and the tool asks. A wrong
# parameter is worse than a missing one -- a missing one produces a question,
# a wrong one produces a false finding.
#
# Verified against the real device library (see tests/fixtures/library_samples.json):
#   CL10B104KB8NNNC  100nF  50V  X7R  0603   CL|10|B|104|K|B
#   CL10A105KP8NNNC  1uF   10V  X5R  0603   CL|10|A|105|K|P
#   CL10B102KB8NNNC  1nF   50V  X7R  0603   CL|10|B|102|K|B
#   CL10C102JB8NNNC  1nF   50V  C0G  0603   CL|10|C|102|J|B
#   CL21A106KAYNNNE  10uF  25V  X5R  0805   CL|21|A|106|K|A
#
# Samsung ordering code layout used here:
#   CL | size(2) | dielectric(1) | value(3) | tolerance(1) | rated voltage(1)
#
SAMSUNG_DIELECTRIC = {"A": "X5R", "B": "X7R", "C": "C0G"}
SAMSUNG_VOLTAGE = {"A": 25, "B": 50, "P": 10}
SAMSUNG_SIZE = {"03": "0201", "05": "0402", "10": "0603",
                "21": "0805", "31": "1206", "32": "1210"}

# Fenghua / generic domestic MLCC: 0402CG101J500NT =
#   size(4) | dielectric | value(3) | tolerance | voltage(3) | terminal | packing
#   CG=C0G(NP0), B=X7R, F=Y5V, X=X5R, E=Z5U
#   voltage: 500=50V, 501=500V, 101=100V, 6R3=6.3V
# Source: Fenghua high-MLCC ordering guide (distributor publication).
DOMESTIC_DIELECTRIC = {"CG": "C0G", "B": "X7R", "F": "Y5V",
                       "X": "X5R", "E": "Z5U"}
DOMESTIC_SIZE = {"0201", "0402", "0603", "0805", "1206", "1210", "1812"}

# Yageo CC/AC MLCC: CC0603KRX7R9BB472 =
#   series | size(4) | tolerance | packing | dielectric | voltage | terminal | terminal | value(3)
#   voltage digit: 4=4V 5=6.3V 6=10V 7=16V 8=25V 9=50V 0=100V
# Source: Yageo CC-series ordering guide (distributor publication).
YAGEO_VOLTAGE = {"4": 4.0, "5": 6.3, "6": 10.0, "7": 16.0,
                 "8": 25.0, "9": 50.0, "0": 100.0}
YAGEO_DIELECTRIC = {"X7R": "X7R", "X5R": "X5R", "C0G": "C0G",
                    "NP0": "C0G", "Y5V": "Y5V"}


def _voltage_3digit(code: str) -> float | None:
    """Fenghua voltage field: 500 -> 50V, 501 -> 500V, 6R3 -> 6.3V."""
    c = code.upper()
    if not c:
        return None
    if "R" in c:
        try:
            return float(c.replace("R", "."))
        except ValueError:
            return None
    if len(c) == 3 and c.isdigit():
        return float(int(c[:2]) * (10 ** int(c[2])))
    return None


def _eia3_to_farads(code: str) -> float | None:
    """3-digit EIA capacitor code -> farads. 104 = 10 x 10^4 pF = 100 nF."""
    if len(code) != 3 or not code.isdigit() or code[0] == "0":
        return None
    mantissa = int(code[:2])
    zeros = int(code[2])
    return mantissa * (10 ** zeros) * 1e-12


def fmt_cap(f: float | None) -> str:
    """Format a capacitance the way an engineer writes it."""
    if f is None:
        return ""
    if f >= 1e-6:
        return f"{f * 1e6:g}uF"
    if f >= 1e-9:
        return f"{f * 1e9:g}nF"
    if f >= 1e-12:
        return f"{f * 1e12:g}pF"
    return f"{f:g}F"


def fmt_res(ohms: float | None) -> str:
    """Format a resistance the way an engineer writes it."""
    if ohms is None:
        return ""
    if ohms >= 1e6:
        return f"{ohms / 1e6:g}MΩ"
    if ohms >= 1e3:
        return f"{ohms / 1e3:g}kΩ"
    return f"{ohms:g}Ω"


def decode_capacitor(part: str) -> dict[str, Any] | None:
    """Decode a capacitor ordering code into value / dielectric / voltage.

    Returns None when the code is not one of the VERIFIED schemes — the
    tool then asks the user instead of inventing numbers.
    """
    s = re.sub(r"[\s_]+", "", part or "").upper()
    # EasyEDA exports instance suffixes like "CL10B104KB8NNNC.1"; they are
    # not part of the manufacturer ordering code.
    s = re.sub(r"\.\d+$", "", s)
    if not s:
        return None

    # Samsung CL-series: CL|size|dielectric|value|tolerance|voltage
    m = re.match(r"^CL(\d{2})([A-Z])(\d{3})([A-Z])([A-Z0-9])", s)
    if m:
        size_code, dcode, val3, _tol, vcode = m.groups()
        farads = _eia3_to_farads(val3)
        return {
            "value_f": farads,
            "dielectric": SAMSUNG_DIELECTRIC.get(dcode),
            "vrated": SAMSUNG_VOLTAGE.get(vcode),
            "package": SAMSUNG_SIZE.get(size_code),
            "code": "Samsung CL-series ordering code",
            "read_from": f"size={size_code} dielectric={dcode} value={val3} voltage={vcode}",
            "verified": True,
        }

    # Yageo CC / AC series. The dielectric is written literally; the voltage
    # digit and the trailing 3-digit value come from Yageo's ordering table.
    m = re.match(r"^(?:CC|AC)(\d{4})([A-Z])([A-Z])?(X7R|X5R|C0G|NP0|Y5V)"
                 r"([0-9])([A-Z])([A-Z])(\d{3})$", s)
    if m:
        size, _tol, _pack, dcode, vcode, _t1, _t2, val3 = m.groups()
        farads = _eia3_to_farads(val3)
        if (farads is not None and dcode in YAGEO_DIELECTRIC
                and vcode in YAGEO_VOLTAGE):
            return {"value_f": farads, "dielectric": YAGEO_DIELECTRIC[dcode],
                    "vrated": YAGEO_VOLTAGE[vcode], "package": size,
                    "code": "Yageo CC/AC ordering code",
                    "read_from": (f"size={size} dielectric={dcode} "
                                  f"voltage_digit={vcode} value={val3}"),
                    "verified": True}

    # Fenghua / domestic generic MLCC: 0402CG101J500NT.
    m = re.match(r"^(\d{4})(CG|B|F|X|E)(\d{3})([A-Z])(6R3|\d{3})([NSC])([TC])$", s)
    if m:
        size, dcode, val3, _tol, vcode, _term, _pack = m.groups()
        farads = _eia3_to_farads(val3)
        vrated = _voltage_3digit(vcode)
        if farads is not None and vrated is not None:
            return {"value_f": farads, "dielectric": DOMESTIC_DIELECTRIC[dcode],
                    "vrated": vrated,
                    "package": size if size in DOMESTIC_SIZE else None,
                    "code": "Fenghua/domestic MLCC ordering code",
                    "read_from": (f"size={size} dielectric={dcode} "
                                  f"value={val3} voltage={vcode}"),
                    "verified": True}

    # Generic explicit form: "10uF/25V/X7R" written by a distributor.
    m = re.search(r"(\d+(?:\.\d+)?)\s*(UF|NF|PF|MF)\s*[/,xX]\s*(\d+(?:\.\d+)?)\s*V", s)
    if m:
        val, unit, volt = m.groups()
        mult = {"UF": 1e-6, "NF": 1e-9, "PF": 1e-12, "MF": 1e-3}[unit]
        return {"value_f": float(val) * mult, "dielectric": None,
                "vrated": float(volt), "package": None,
                "code": "explicit value/voltage written in the part string",
                "read_from": f"value={val}{unit} voltage={volt}V",
                "verified": True}
    m = re.search(r"(X7R|X5R|Y5V|C0G|NP0|X6S|X5S|X7S|X5U)", s)
    if m:
        return {"value_f": None, "dielectric": m.group(1).lower(), "vrated": None,
                "package": None, "code": "explicit dielectric in the part string",
                "read_from": f"dielectric={m.group(1)}", "verified": True}
    return None


def decode_resistor(part: str) -> dict[str, Any] | None:
    """Decode a resistance written out in the part number.

    Only EXPLICIT forms are accepted. A 4-digit ordering code is NOT decoded
    here: several manufacturers use different tables for the same shape of
    code (`RC0603FR-0710KL` and `0603WGF1002TCE` are both 10k but encode it
    differently), and guessing between them produces wrong values. The
    netlist description and the device library both state the resistance
    explicitly, so there is no reason to decode a code to find out.
    """
    s = re.sub(r"[\s_]+", "", part or "").upper()
    if not s:
        return None
    # 10K / 10KOHM / 10KΩ -- the unit must not run into another letter,
    # otherwise `RC0603FR-0710KL` would decode as 710 kΩ.
    m = re.search(r"(?<![0-9A-Za-z])(\d+(?:\.\d+)?)\s*(K|M|R|Ω)(?:OHMS?|Ω)?(?![0-9A-Za-z])", s)
    if m:
        v, u = m.groups()
        mult = {"K": 1e3, "M": 1e6, "R": 1.0, "Ω": 1.0}[u]
        return {"value_ohm": float(v) * mult,
                "code": "explicit resistance in the part string",
                "read_from": f"value={v}{u}"}
    return None


# ---------------------------------------------------------------------------
# Net-name semantics
# ---------------------------------------------------------------------------
POWER_PATTERNS = [
    (r"^(?:V?BUS|USB_?VBUS|VBUS)$", "usb_vbus", 5.0),
    # A leading "+" is a common schematic-net prefix ("+3V3", "+1V8") and
    # does not change the semantics. All voltages here are UNambiguous:
    # the name states the rail exactly. Fuzzy names (AVDD, VDD_CORE) are
    # deliberately absent — L3 must earn those from a regulator instead.
    (r"^(?:\+?3V3|VCC_?3V3|VDD_?3V3|3\.3V)$", "dc_rail", 3.3),
    (r"^(?:\+?5V|VCC_?5V|VDD_?5V|VIN_?5V|5\.0V)$", "dc_rail", 5.0),
    (r"^(?:\+?1V8|VCC_?1V8|VDD_?1V8|1\.8V)$", "dc_rail", 1.8),
    (r"^(?:\+?1V5|VCC_?1V5|VDD_?1V5|1\.5V)$", "dc_rail", 1.5),
    (r"^(?:\+?1V2|VCC_?1V2|VDD_?1V2|1\.2V)$", "dc_rail", 1.2),
    (r"^(?:1V05|VCC_?1V05|1\.05V)$", "dc_rail", 1.05),
    (r"^(?:0V9|VCC_?0V9|0\.9V)$", "dc_rail", 0.9),
    (r"^(?:2V5|VCC_?2V5|2\.5V)$", "dc_rail", 2.5),
    (r"^(?:12V|VCC_?12V|VIN_?12V)$", "dc_rail", 12.0),
    (r"^(?:24V|VCC_?24V)$", "dc_rail", 24.0),
    (r"^(?:GND|AGND|DGND|PGND|SGND|VSS|0V|地)$", "ground", 0.0),
]

DOMAIN_PATTERNS = [
    (r"AGND", "analog"), (r"PGND", "power"), (r"DGND", "digital"),
    (r"GND", "ground"), (r"^V(CC|DD)", "supply"),
]

I2C_RE = re.compile(r"(?:^|_)(?:SDA|SCL|I2C_?SDA|I2C_?SCL)(?:$|_)", re.I)
RESET_RE = re.compile(r"(?:^|_)(?:NRST|RESET|RST_N|RESET_N|BOOT\d?|EN)(?:$|_)", re.I)


def classify_net(name: str) -> dict[str, Any]:
    """Classify a net by its NAME only. Reports which convention matched."""
    n = (name or "").strip()
    out: dict[str, Any] = {"net": n, "kind": "signal", "voltage": None,
                            "domain": None, "matched": None}
    for pat, kind, volt in POWER_PATTERNS:
        if re.match(pat, n, re.I):
            out["kind"] = kind
            out["voltage"] = volt
            out["matched"] = pat
            break
    for pat, dom in DOMAIN_PATTERNS:
        if re.search(pat, n, re.I):
            out["domain"] = dom
            break
    if I2C_RE.search(n):
        out["kind"] = "i2c"
        out["i2c"] = True
    if RESET_RE.search(n):
        out["kind"] = "reset"
        out["reset"] = True
    return out


# Symbol-library pin names that PROVE a net is a debug/trace port, not I2C.
# Kept deliberately narrow: only names that carry an explicit JTAG/SWD token.
# Plain GPIO names (PB3, PB5, PB9) are NOT反驳 -- software I2C legitimately uses
# GPIO. This is a refutation, not a general re-classifier: absence of a debug
# token never turns a real I2C net off.
DEBUG_PIN_RE = re.compile(
    r"JTM[SDI]|JTMS|JTDI|JTDO|JTCK|TRACESWO|SWDIO|SWCLK|SWO\b", re.I)


def pin_names_refute_signal(net: str, pin_contacts: list[dict[str, Any]]) -> str | None:
    """Return a reason when authoritative pin names refute an inferred signal.

    Only debug-port pin names refute a net-name classification. Called with the
    net's own contacts; a net whose symbol pins say JTMS-SWDIO / TRACESWO is a
    debug port regardless of a 'SDA'/'SCL' substring in its name.
    """
    for c in pin_contacts:
        if str(c.get("net") or "") != net:
            continue
        pn = str(c.get("pin_name") or "")
        if pn and DEBUG_PIN_RE.search(pn):
            return f"符号引脚名 '{pn}' 指向 JTAG/SWD 调试口，反驳网络名的 I2C 分类"
    return None


def is_ground(net: str) -> bool:
    """Is this net a ground reference?

    Real boards name grounds in many ways, and the separated forms are
    the common ones: A_GND, M_GND, PGND_1, GND_A, +5V_GND, GND2. The old
    exact-match list only knew GND/AGND/DGND/PGND/SGND/VSS/0V, so on the
    20 real boards it MISSED A_GND (16 capacitors) and M_GND (2
    capacitors) -- which then got treated as live rails and asked for a
    DC-bias derating of a 0 V node, which is meaningless.

    The rule now accepts a ground word anywhere in the name, with an
    optional separator on either side. It is deliberately broad: a false
    positive here means "no bias derating to compute", which loses a
    question; a false negative means the tool asks a 0 V node about its
    DC voltage, which is nonsense the reader cannot answer.
    """
    n = str(net or "").strip()
    if not n:
        return False
    if re.match(r"^(?:GND|AGND|DGND|PGND|SGND|VSS|0V)$", n, re.I):
        return True
    # A ground word with a prefix and/or suffix: A_GND, M_GND, GND_A,
    # PGND_1, GND2, +5V_GND.
    if re.search(r"(?:^|[_+.\-/])(?:GND|VSS)(?:$|[_+.\-\d])", n, re.I):
        return True
    # Two-letter ground names keep their own prefix (AGND/DGND/PGND/SGND),
    # so PGND_1 is a ground while PGROUND is not.
    return bool(re.search(r"(?:^|[_+.\-/])(?:AGND|DGND|PGND|SGND)(?:$|[_+.\-\d])",
                           n, re.I))


def choose_decoupling_rail(power_nets: list[str]) -> str | None:
    """Pick the SUPPLY rail to check decoupling against.

    Never return a ground net: a decoupling cap connects a rail to ground,
    so "no caps on GND" is a meaningless statement. When only grounds were
    found, return None so R04 stays unevaluated instead of emitting a
    finding built from missing evidence.
    """
    for net in power_nets or []:
        if net and not is_ground(net):
            return net
    return None


# A capacitor's DC-bias derating only makes sense on a node that actually
# carries a DC level. These nets are AC-coupled signals or differential pairs
# (microphone / speaker / analog ADC): their instantaneous voltage is set by
# the signal, not by a supply rail, so "what is this net's DC voltage?" has no
# single answer. Asking it produced 20 of the 53 questions on a real board.
# The classification is deliberately narrow: only explicit AC/differential
# tokens -- unknown nets are still asked about, never silently skipped.
DC_BIAS_NA_RE = re.compile(
    r"^(?:MIC[PN+-]?|OUT[PN+-]?|SPK[+-]?|LINE[PN+-]?|AUX[PN+-]?|"
    r"HP[PN+-]?|ADC\d*|D[+-]|USB_D[+-]|DP$|DM$)", re.I)


def _worst_case_margin(cap: dict[str, Any]) -> dict[str, Any] | None:
    """How much room does this capacitor have under the WORST dielectric?

    Returns None when the bound cannot be computed (no rated voltage yet,
    no nominal value, no rail voltage). Otherwise returns the numbers that
    let the tool decide the question WITHOUT asking:

      safe_under_any_dielectric -- true means the board is fine under
        every dielectric in the table, so the missing dielectric cannot
        change the verdict and the question is dropped.
    """
    try:
        from worstcase import bound_capacitor
    except Exception:  # noqa: BLE001 - never let this break the pipeline
        return None
    try:
        b = bound_capacitor(cap)
    except Exception:  # noqa: BLE001
        return None
    if not b or "safe_under_any_dielectric" not in b:
        return None
    return b


def dc_bias_applicability(net: str, cls: dict[str, Any] | None = None) -> str:
    """Why DC-bias does/doesn't apply to a capacitor on `net`.

    Returns 'ground' (0 V is known), 'signal_no_dc' (AC/differential node),
    or 'applicable'. Never returns 'unknown' for a ground-like name.
    """
    n = (net or "").strip()
    if is_ground(n) or (cls or {}).get("kind") == "ground":
        return "ground"
    if DC_BIAS_NA_RE.match(n):
        return "signal_no_dc"
    return "applicable"


def consolidate_questions(questions: list[dict[str, Any]]) -> list[dict[str, Any]]:
    """Collapse per-component duplicates into one question with all refs.

    The question text itself is the grouping key: two questions asking the
    exact same thing about different refs become one entry carrying 'refs'
    (all of them) and 'ref' (the first, for backwards compatibility). Nothing
    is dropped -- every original ref appears, and 'occurrences' records how
    many duplicates were folded. Rule/why come from the first member.
    """
    groups: dict[tuple[str, str], dict[str, Any]] = {}
    for q in questions:
        key = (str(q.get("rule") or ""), str(q.get("question") or ""))
        g = groups.get(key)
        if g is None:
            groups[key] = dict(q)
            # An already-consolidated question carries its own 'refs' and
            # 'occurrences'. Preserve them (audit.py consolidates a second
            # time after appending its own soft questions).
            groups[key]["refs"] = list(q.get("refs") or
                                       ([q["ref"]] if q.get("ref") is not None else []))
            groups[key]["occurrences"] = int(q.get("occurrences") or 1)
        else:
            n = int(q.get("occurrences") or 1)
            if q.get("ref") is not None and q["ref"] not in g["refs"]:
                g["refs"].append(q["ref"])
            for r in (q.get("refs") or []):
                if r not in g["refs"]:
                    g["refs"].append(r)
            # Merge per-item detail so consolidation never loses information.
            d = q.get("detail")
            if d and d not in (g.get("detail") or ""):
                prior = g.get("detail")
                g["detail"] = (prior + "；" + d) if prior else str(d)
            g["occurrences"] += n
    out: list[dict[str, Any]] = []
    for g in groups.values():
        refs = g["refs"]
        if len(refs) > 1:
            g["ref"] = refs[0]
            g["refs"] = refs
        out.append(g)
    return out


def is_power_rail(net: str) -> bool:
    # The leading '+' is NOT optional in practice: "+3V3", "+5V" and "+1V2" are
    # the most common rail names in EasyEDA/KiCad schematics, and the previous
    # pattern required the name to START with V or a digit, so every '+'-prefixed
    # rail was classified as a signal. That silently disabled pull-up detection
    # on every I2C bus of this board while the pull-ups were right there.
    return bool(re.match(r"^\+?(?:V(?:CC|DD|BAT|IN|BUS)|[0-9]+V[0-9]*|[0-9]+\.[0-9]+V)",
                         net or "", re.I))


# ---------------------------------------------------------------------------
# L3: regulator output -> rail voltage propagation
# ---------------------------------------------------------------------------
# A rail's voltage is not always written in its NAME. A regulator's own
# datasheet field states its FIXED output ("输出电压:3.3V" / "Output Voltage:
# 3.3V"), and the schematic connectivity tells us exactly which net that
# output pin reaches. Together they give a HIGH-confidence rail voltage even
# on a board whose nets are all named NET_001, NET_002, ...
#
# NEVER decode the voltage from an ordering-code suffix (XC6206P332MR etc.):
# those suffixes are not standardised across vendors. A wrong rail voltage
# is worse than a missing one — a missing one produces a question, a wrong
# one produces a false finding. An adjustable output written as a range is
# likewise refused: no single voltage can be assigned to the rail.
REGULATOR_OUTPUT_PIN = re.compile(
    r"^(?:VOUT|VO|OUT|VREG|LDO_OUT|OUTPUT|VOUT_?\d+)$", re.I)
REGULATOR_VOUT_RE = re.compile(
    r"(?:输出电压|输出電壓|Output\s*Voltage)\s*[:：=]?\s*"
    r"([0-9]+(?:\.[0-9]+)?)\s*V\b", re.I)


def regulator_output_voltage(c: dict[str, Any]) -> tuple[float | None, str]:
    """Read a FIXED output voltage from explicit datasheet text.

    Returns (volts, basis). Ordering-code suffixes and adjustable ranges are
    deliberately not decoded — see the note above.
    """
    text = " ".join(str(c.get(k) or "") for k in
                    ("description", "part", "lcsc_part_name"))
    for m in REGULATOR_VOUT_RE.finditer(text):
        if re.match(r"\s*[~～\-—到]", text[m.end():m.end() + 3]):
            continue  # "3.3~5V" — adjustable, no single rail voltage
        return float(m.group(1)), f"datasheet field '{m.group(0).strip()}'"
    props = c.get("props") or {}
    for key in ("Output Voltage", "输出电压", "Vout"):
        val = props.get(key)
        if not val:
            continue
        m = re.match(r"^\s*([0-9]+(?:\.[0-9]+)?)\s*V\b", str(val), re.I)
        if m and not re.match(r"\s*[~～\-—到]", str(val)[m.end():m.end() + 2]):
            return float(m.group(1)), f"props.{key} = '{val}'"
    return None, ""


# ---------------------------------------------------------------------------
# L4: topology-derived operating points (feedback divider + MOS)
# ---------------------------------------------------------------------------
# R03 needs the two divider resistors, the chip's FB reference and the
# target Vout; R09 needs the MOS ratings and its real working point.
# Resistances, ratings and the package are IN the project files. Vref is
# read only when the datasheet states it explicitly. Vds peak comes from
# the drain net's voltage (L2/L3). Current comes ONLY from an explicitly
# named sense resistor. Anything still missing becomes one precise
# question — never a convenient default.
# The label itself may contain nested parentheses: "导通电阻(RDS(on)):27mΩ".
# Skip non-digits up to the value instead of trying to balance brackets.
REGULATOR_VREF_RE = re.compile(
    r"(?:反馈电压|基准电压|参考电压|V\s*ref|FB\s*Voltage|Reference\s*Voltage)"
    r"[^0-9]{0,40}([0-9]+(?:\.[0-9]+)?)\s*V\b", re.I)
MOS_VDS_RE = re.compile(
    r"(?:漏源电压|Vdss|Vds(?:_?rated)?|Drain[- ]Source\s*Voltage)"
    r"[^0-9]{0,40}([0-9]+(?:\.[0-9]+)?)\s*V\b", re.I)
MOS_RDS_RE = re.compile(
    r"(?:导通电阻|Rds\s*\(?on\)?|Rds_on)"
    r"[^0-9]{0,40}([0-9]+(?:\.[0-9]+)?)\s*(m?\s*Ω|m?\s*ohms?)", re.I)
SENSE_NET_RE = re.compile(r"(?:ISENSE|I_SENSE|SHUNT|RSENSE|CS_?SENSE)", re.I)
DRAIN_PIN_RE = re.compile(r"^(?:D|DRAIN|COLLECTOR|C)$", re.I)


def parse_vref(c: dict[str, Any]) -> tuple[float | None, str]:
    """FB reference voltage, only when the datasheet says it outright."""
    m = REGULATOR_VREF_RE.search(str(c.get("description") or ""))
    if m:
        return float(m.group(1)), f"datasheet field '{m.group(0).strip()}'"
    return None, ""


def parse_mos_ratings(c: dict[str, Any]) -> dict[str, Any]:
    """Read Vdss and Rds(on) from the vendor's own description text."""
    text = " ".join(str(c.get(k) or "") for k in ("description", "part"))
    out: dict[str, Any] = {}
    m = MOS_VDS_RE.search(text)
    if m:
        out["vds_rated"] = float(m.group(1))
        out["vds_rated_basis"] = f"datasheet field '{m.group(0).strip()}'"
    m = MOS_RDS_RE.search(text)
    if m:
        val = float(m.group(1))
        unit = re.sub(r"\s+", "", m.group(2)).lower()
        out["rds_on"] = val / 1000 if unit.startswith("m") else val
        out["rds_on_basis"] = f"datasheet field '{m.group(0).strip()}'"
    return out


def resistance_of(ref: str, catalogue: list[dict[str, Any]]) -> tuple[str | None, str]:
    """A resistance string audit.ohm() can read, plus its basis."""
    for e in catalogue:
        if e.get("ref") != ref:
            continue
        rd = e.get("res_decode") or {}
        if rd.get("value_ohm") is not None:
            v = float(rd["value_ohm"])
            text = (f"{v / 1e6:g}M" if v >= 1e6 else
                    f"{v / 1e3:g}k" if v >= 1e3 else f"{v:g}")
            return text, f"part-number code '{rd.get('read_from')}'"
        dsc = e.get("netlist_description") or {}
        if dsc.get("resistance") is not None:
            v = float(dsc["resistance"])
            text = (f"{v / 1e6:g}M" if v >= 1e6 else
                    f"{v / 1e3:g}k" if v >= 1e3 else f"{v:g}")
            return text, "netlist description"
    return None, ""


def package_from_footprint(fp: str) -> str | None:
    s = (fp or "").lower()
    for key, val in (("sot-23", "sot23"), ("sot23", "sot23"),
                     ("sop8", "sop8"), ("soic", "so8"),
                     ("to-252", "to252"), ("to252", "to252"),
                     ("to-220", "to220"), ("to220", "to220"),
                     ("to247", "to247"),
                     ("0402", "0402"), ("0603", "0603"),
                     ("0805", "0805"), ("1206", "1206")):
        if key in s:
            return val
    return None


# ---------------------------------------------------------------------------
# Inference
# ---------------------------------------------------------------------------

def _library_entry(c: dict[str, Any], lib_parts: dict[str, Any]) -> dict[str, Any] | None:
    """Find this component's record in the real device library."""
    if not lib_parts:
        return None
    for key in (c.get("supplier_part"), c.get("part"), c.get("device_name")):
        if key and key in lib_parts:
            rec = lib_parts[key]
            return {
                "matched_by": rec.get("matched_by"),
                "library_name": rec.get("name"),
                "manufacturer": rec.get("manufacturer"),
                "supplier_id": rec.get("supplier_id"),
                "footprint": rec.get("footprint"),
                "library_description": rec.get("library_description"),
                "parameters": rec.get("parameters") or {},
                "source": "<easyeda-device-library>",
            }
    return None


def infer(facts: dict[str, Any], topology: dict[str, Any] | None = None,
          library: dict[str, Any] | None = None,
          profile: dict[str, Any] | None = None) -> dict[str, Any]:
    """Produce inferred.json from facts + rebuilt connectivity + library."""
    components = list(facts.get("components") or [])
    topo = topology or {}
    library = library or {}
    lib_parts = library.get("parts") or {}
    topo_components = {c["ref"]: c for c in (topo.get("components") or [])}
    nets_members: dict[str, list[str]] = dict(topo.get("nets") or {})
    pin_contacts = topo.get("pin_contacts") or []

    # Component catalogue with inferred role and parameters.
    catalogue: list[dict[str, Any]] = []
    roles: dict[str, str] = {}
    for c in components:
        merged = dict(c)
        tc = topo_components.get(c.get("ref"))
        if tc:
            merged["pin_names"] = tc.get("pin_names") or {}
        role, why = infer_role(merged)
        roles[c["ref"]] = role
        entry: dict[str, Any] = {
            "ref": c.get("ref"), "part": c.get("part"), "role": role,
            "role_basis": why, "footprint": c.get("footprint"),
            "datasheet": c.get("datasheet"), "supplier_part": c.get("supplier_part"),
            "description": c.get("description"),
            "pin_names": merged.get("pin_names") or {},
            "source": "<netlist>",
        }
        if role == "capacitor":
            dec = decode_capacitor(str(c.get("part") or "")) or \
                  decode_capacitor(str(c.get("description") or ""))
            entry["cap_decode"] = dec
        elif role in ("resistor", "potentiometer"):
            entry["res_decode"] = decode_resistor(str(c.get("part") or "")) or \
                                  decode_resistor(str(c.get("description") or ""))
        # The netlist carries the vendor's own structured description of the
        # part ("容值:100nF;精度:±10%;额定电压:50V;温度系数:X7R;" /
        # "阻值:10kΩ;..."). It is the same string the device library returns,
        # so it is a first-class parameter source -- and unlike a decoded
        # ordering code it needs no interpretation.
        entry["netlist_description"] = parse_description(str(c.get("description") or "")) or None
        # Library lookup: the vendor's own datasheet-grade parameters, taken
        # from the SAME library the designer chose the part in. This is the
        # difference between "please fill in the declaration" and "the tool
        # already knows". When the library is unavailable the entry simply
        # has no library block and the questions list asks for the value.
        entry["library"] = _library_entry(c, lib_parts)
        catalogue.append(entry)

    # ---- Net classification + domain inference ----------------------------
    net_classes: dict[str, dict[str, Any]] = {}
    for net in nets_members:
        net_classes[net] = classify_net(net)

    def _close(a: float, b: float) -> bool:
        scale = max(abs(a), abs(b), 1e-30)
        return abs(a - b) / scale <= 0.02

    questions: list[dict[str, Any]] = []
    decoder_disagreements: list[dict[str, Any]] = []

    # ---- L3: regulator output voltage -> rail voltage ---------------------
    # L2 read the net NAME. L3 reads the REGULATOR and follows its output pin
    # through the connectivity rebuilt by connectivity.py — so a net named
    # NET_005 still gets 3.3V if U2's VOUT pin is really wired to it.
    regulators: list[dict[str, Any]] = []
    voltage_conflicts: list[dict[str, Any]] = []
    propagated_nets: dict[str, dict[str, Any]] = {}

    for c in components:
        vout, vout_basis = regulator_output_voltage(c)
        if vout is None:
            continue
        ref = c.get("ref")
        out_contacts = [
            pc for pc in pin_contacts
            if pc.get("ref") == ref
            and REGULATOR_OUTPUT_PIN.match(str(pc.get("pin_name") or ""))
            and pc.get("net")
        ]
        if not out_contacts:
            continue
        for pc in out_contacts:
            net = pc["net"]
            cls = net_classes.get(net) or {}
            # A net that already carries an unresolved conflict stays
            # unresolved. Without this lock the LAST regulator on the net
            # wins by accident of iteration order: on the 泰山派3M board
            # U98(2.8V) set the voltage, U97(1.8V) recorded a conflict and
            # cleared it, then U72(3.3V) set it again -- and the rail was
            # then budgeted against one of the three voltages while the
            # conflict marker sat unread next to it. The order of the
            # component list must never decide a voltage.
            if cls.get("voltage_conflict"):
                conflict = cls["voltage_conflict"]
                # Keep the record complete: a second regulator on the same
                # net is additional evidence, not a second conflict entry.
                others = conflict.setdefault("other_regulators", [])
                if not any(o.get("regulator") == ref for o in others):
                    others.append({"regulator": ref, "regulator_voltage": vout,
                                   "regulator_basis": vout_basis,
                                   "output_pin": f"{ref}.{pc.get('pin')} "
                                                 f"({pc.get('pin_name')})"})
                conflict["resolution"] = ("neither value used; ask the user "
                                          "(multiple regulators disagree)")
                cls["voltage"] = None
                cls["voltage_source"] = "conflict_unresolved"
                continue
            named = cls.get("voltage")
            # Evidence conflict: the name says 5V but the regulator on that
            # very net says 3.3V. Take NEITHER — ask one precise question.
            if named is not None and not _close(float(named), vout):
                voltage_conflicts.append({
                    "net": net, "regulator": ref,
                    "regulator_voltage": vout, "regulator_basis": vout_basis,
                    "net_name_voltage": named,
                    "output_pin": f"{ref}.{pc.get('pin')} ({pc.get('pin_name')})",
                    "resolution": "neither value used; ask the user",
                })
                cls["voltage_conflict"] = voltage_conflicts[-1]
                # Neither side is trusted. Clearing the L2 value keeps the
                # rules from judging on evidence we know is contradictory.
                cls["voltage"] = None
                cls["voltage_source"] = "conflict_unresolved"
                continue
            basis = (f"{ref} 输出脚 {pc.get('pin_name')} = {vout:g}V"
                     f"（{vout_basis}）")
            if named is not None:
                basis += f"；与网络名 '{net}' 标注一致"
            cls["voltage"] = vout
            cls["voltage_basis"] = basis
            cls["voltage_source"] = "L3_regulator_output"
            cls["voltage_confidence"] = "high"
            propagated_nets[net] = {
                "voltage": vout, "basis": basis, "regulator": ref,
                "via": f"{ref}.{pc.get('pin')} ({pc.get('pin_name')})",
            }
            regulators.append({
                "ref": ref, "part": c.get("part"), "vout": vout,
                "vout_basis": vout_basis, "output_net": net,
                "output_pin": pc.get("pin"), "output_pin_name": pc.get("pin_name"),
                "propagated_to": sorted(set(nets_members.get(net, []))),
                "confidence": "high", "source": "<datasheet-field+connectivity>",
            })

    # L4a -- optional cross-board profile (explicit, conservative) ---------
    # A profile can state a net's DC voltage once for many boards. It is used
    # ONLY for nets still unknown after L1-L3, and only for an EXACT net-name
    # match. A board that already knows the voltage (or has an unresolved
    # conflict) is never overwritten -- so a profile can never mask evidence
    # or turn an unknown into a guess. Each injection carries an auditable
    # basis and is recorded for the report.
    profile_net_use: list[dict[str, Any]] = []
    profile = profile or {}
    for pnet, pspec in (profile.get("nets") or {}).items():
        name = str(pnet or "")
        if name not in net_classes or not isinstance(pspec, dict):
            continue
        cls = net_classes[name]
        if cls.get("voltage") is not None or cls.get("voltage_conflict"):
            continue
        pv = pspec.get("voltage")
        if pv is None:
            continue
        try:
            pv = float(pv)
        except (TypeError, ValueError):
            continue
        cls["voltage"] = pv
        cls["voltage_basis"] = str(pspec.get("voltage_basis") or
                                   f"cross-board profile: net '{name}'")
        cls["voltage_source"] = "L4a_profile"
        cls["voltage_confidence"] = "declared"
        profile_net_use.append({
            "net": name, "voltage": pv,
            "basis": cls["voltage_basis"], "source": "L4a_profile",
        })

    for conflict in voltage_conflicts:
        questions.append({
            "rule": "R01/R02", "ref": conflict["regulator"],
            "question": (
                f"网络 '{conflict['net']}' 的名字标注 {conflict['net_name_voltage']:g}V，"
                f"但接在该网络上的 {conflict['regulator']} 输出脚为 "
                f"{conflict['regulator_voltage']:g}V。该网络实际工作电压是多少？"),
            "why": "两处证据冲突，任取一个都可能误判；按工具原则不猜测",
        })

    # A net that carries an IC pin is a candidate for the rules that need
    # "this net reaches a real device" (R05 precondition).
    ic_refs = {r for r, role in roles.items() if role == "ic"}
    nets_with_ic: set[str] = set()
    for pc in pin_contacts:
        if pc.get("net") and pc.get("ref") in ic_refs:
            nets_with_ic.add(pc["net"])

    # ---- Capacitors: value / dielectric / voltage / bias ------------------
    #
    # Three sources, cross-checked:
    #   library  >  netlist description  >  part-number decode
    # The highest-authority source that has the value wins; a lower-authority
    # source that disagrees is recorded as evidence (and counted in
    # `evidence.decoder_disagreements`, which the decoder cross-check test
    # asserts to be zero). A value is never silently replaced by a guess.
    capacitors: list[dict[str, Any]] = []
    # Capacitors whose dielectric is unknown, held back until the rail's
    # target capacitance is known: only then can the tool tell whether the
    # dielectric can change the verdict at all.
    _deferred_dielectric: list[str] = []

    for entry in catalogue:
        if entry["role"] != "capacitor":
            continue
        ref = entry["ref"]
        dec = entry.get("cap_decode") or {}
        lib = entry.get("library") or {}
        libp = lib.get("parameters") or {}
        dsc = entry.get("netlist_description") or {}
        # Which net is this cap on? A decoupling capacitor sits on TWO nets
        # (rail and ground), and taking whichever came first put 92 of them on
        # GND -- where the rail voltage is unknowable by definition, so the
        # tool asked "what is the DC voltage of GND?" 92 times. The cap's
        # working voltage is the NON-GROUND side, so that side is preferred,
        # and among several the one whose voltage is known wins.
        home = [n for n, members in nets_members.items() if ref in members]

        def _net_rank(n: str) -> tuple[int, str]:
            cls = net_classes.get(n) or {}
            is_gnd = str(cls.get("kind") or "").lower() == "ground"
            return (0 if (not is_gnd and cls.get("voltage") is not None)
                    else 1 if not is_gnd else 2, n)

        net = sorted(home, key=_net_rank)[0] if home else ""
        cls = net_classes.get(net) or {}
        item: dict[str, Any] = {
            "ref": ref, "net": net, "role": "capacitor",
            "source": "<netlist+part-code>",
        }

        def _resolve(field: str, decode_value: Any) -> tuple[Any, str]:
            """Highest-authority value for one field, plus its basis."""
            if libp.get(field) is not None:
                return libp[field], "device library"
            if dsc.get(field) is not None:
                return dsc[field], "netlist description"
            if decode_value is not None:
                return decode_value, "part-number code"
            return None, ""

        value, value_basis = _resolve("value", dec.get("value_f"))
        if value is not None:
            item["value"] = fmt_cap(value)
            item["value_f"] = value
            item["value_basis"] = value_basis
        diel, diel_basis = _resolve("dielectric", dec.get("dielectric"))
        if diel:
            item["dielectric"] = diel
            item["dielectric_basis"] = diel_basis
        vr, vr_basis = _resolve("vrated", dec.get("vrated"))
        if vr is not None:
            item["vrated"] = vr
            item["vrated_basis"] = vr_basis
        # The package comes from the real netlist footprint, not from a
        # decoded size code: the footprint is what the board actually uses.
        if entry.get("footprint"):
            item["package"] = entry["footprint"]
            item["package_basis"] = "netlist FootprintName"
        elif dec.get("package"):
            item["package"] = dec["package"]
            item["package_basis"] = "part-number code"
        if lib.get("library_description"):
            item["library_description"] = lib["library_description"]
        if dsc:
            item["netlist_description"] = dsc
        if dec.get("read_from"):
            item["decode_read_from"] = dec["read_from"]
        if dec.get("code"):
            item["decode_code"] = dec["code"]
        # Cross-check the decode against the vendor data.
        vendor_value = libp.get("value", dsc.get("value"))
        if dec.get("value_f") and vendor_value and not _close(float(dec["value_f"]), float(vendor_value)):
            decoder_disagreements.append({
                "ref": ref, "part": entry.get("part"),
                "decoded": fmt_cap(dec.get("value_f")), "vendor": fmt_cap(vendor_value),
                "used": item.get("value"), "used_basis": item.get("value_basis"),
            })
        # DC bias from the rail this cap sits on. L2 reads the net NAME;
        # L3 propagates a regulator's own output voltage through the real
        # connectivity. Both carry their basis — neither is guessed.
        if cls.get("voltage_conflict"):
            item["vdc_conflict"] = cls["voltage_conflict"]
        if cls.get("voltage") is not None:
            item["vdc"] = cls["voltage"]
            item["vdc_basis"] = cls.get("voltage_basis") or \
                f"net name '{net}' states {cls['voltage']}V"
            item["vdc_source"] = cls.get("voltage_source") or "L2_net_name"
            item["vdc_confidence"] = cls.get("voltage_confidence") or "high"
        # DC-bias applicability is decided ONCE per net and recorded on the
        # capacitor. A question is only emitted when the derating check would
        # actually need the missing value -- not for every capacitor on every
        # AC-coupled signal.
        applicability = dc_bias_applicability(net, cls)
        item["dc_bias_applicability"] = applicability
        # A missing dielectric is only worth asking about when it could
        # change the answer. If the board survives the WORST dielectric in
        # the whole table at this bias ratio, no dielectric choice can hurt
        # it -- so the question is dropped. That is a proof, not a guess:
        # "fine under every dielectric" is stronger than "fine under the
        # one you told me about".
        #
        # When the target capacitance is unknown (the usual case), the
        # bound cannot close the question -- but the question is then
        # board-level anyway (one number per rail), not per capacitor.
        _worst_note = None
        if not item.get("dielectric") and applicability == "applicable":
            _worst_note = _worst_case_margin(item)
        if not item.get("dielectric") and applicability == "applicable" \
                and _worst_note is None:
            # Deferred, not asked yet: whether the dielectric matters is
            # decided by the TARGET capacitance (a rail-level number,
            # asked once further down). Asking per capacitor before that
            # is asking 82 times for something that may not matter at all.
            _deferred_dielectric.append(ref)
        elif _worst_note is not None:
            item["dielectric_bound"] = _worst_note
        if not item.get("vrated") and applicability == "applicable":
            questions.append({
                "rule": "R01/R02", "ref": ref,
                "question": "以下电容的额定电压无法从料号或器件库解析，请补充 vrated",
                "why": "偏压比例 Vdc/Vrated 与浪涌裕量都以额定电压为基准",
            })
        # `not item.get("vdc")` used to be TRUE for 0.0 -- so every capacitor
        # on GND was asked "what is GND's DC voltage?" even though vdc was
        # already known to be 0. Test against None, not falsiness.
        if (item.get("vdc") is None and net and applicability == "applicable"
                and not cls.get("voltage_conflict")):
            questions.append({
                "rule": "R01/R02", "ref": ref,
                "question": "以下电容所在网络未标出直流电压，请补充 vdc",
                "detail": f"{ref}@{net}",
                "why": "偏压比例与浪涌倍数都需要该轨的实际电压",
            })
        capacitors.append(item)

    # ---- The target capacitance: ONE question per rail, not per capacitor
    #
    # R01's verdict is "the derated capacitance falls short of what the
    # design needs". The derated value is physics the tool computes; the
    # NEED is a design intent that exists nowhere in the file. Without it
    # the rule can produce a number but never a conclusion.
    #
    # It used to be missing entirely: the tool asked for the dielectric of
    # every capacitor (82 of them on one board) and never once asked the
    # one question that decides the rule. So even a user who answered
    # everything still got no R01 verdict.
    #
    # The target is a property of the RAIL, not of a capacitor, so it is
    # asked once per rail -- a board with six rails asks six numbers, not
    # eighty-two.
    _req_done: set[str] = set()
    for c in capacitors:
        if c.get("required") not in (None, "", []):
            continue
        net = str(c.get("net") or "")
        if not net or net in _req_done:
            continue
        if dc_bias_applicability(net, net_classes.get(net)) != "applicable":
            continue
        _req_done.add(net)
        questions.append({
            "rule": "R01", "ref": net,
            "question": "以下电源轨需要给出目标有效容值，请补充 required",
            "detail": f"rail@{net}",
            "why": "偏压降额后还剩多少够用，只有设计目标能回答；"
                   "这一条决定 R01 能不能给出结论",
        })

    # ---- Now that the target capacitance is on the table, decide whether
    # the missing dielectric is worth asking about at all.
    #
    # Two cases:
    #   * the target is known -> compute the worst-case effective value
    #     over the whole retention table. If the board passes under the
    #     WORST dielectric, no dielectric choice can hurt it, so the
    #     question is dropped entirely.
    #   * the target is unknown -> the dielectric question cannot be
    #     answered into a verdict either way, so it is asked once per
    #     RAIL (not once per capacitor), because a rail's capacitors
    #     normally share one part.
    if _deferred_dielectric:
        by_rail: dict[str, list[str]] = {}
        for c in capacitors:
            if c.get("ref") in _deferred_dielectric:
                by_rail.setdefault(str(c.get("net") or ""), []).append(c["ref"])
        for net, refs in by_rail.items():
            if not net:
                continue
            _asked = False
            for c in capacitors:
                if c.get("ref") not in refs:
                    continue
                bound = _worst_case_margin({**c, "required": None})
                if bound and bound.get("safe_under_any_dielectric"):
                    _asked = True
                    c["dielectric_bound"] = bound
                    break
            if _asked:
                continue
            questions.append({
                "rule": "R01", "ref": net,
                "question": "以下电源轨上的电容缺少介质型号，请补充 dielectric",
                "detail": "rail@" + net + "；" + "；".join(
                    f"{r}@{net}" for r in refs[:40]),
                "why": "偏压保留率取决于介质；同一轨上的电容通常是同一个型号，"
                       "答一次即可覆盖该轨全部电容",
            })

    # ---- Nets: signal classification + pull-up topology --------------------
    nets_out: list[dict[str, Any]] = []
    for net, cls in net_classes.items():
        members = nets_members.get(net, [])
        item = {
            "net": net, "members": members, "source": "<netlist+net-name>",
            "kind": cls["kind"], "domain": cls["domain"],
            "voltage": cls["voltage"], "has_ic_pin": net in nets_with_ic,
        }
        for k in ("voltage_basis", "voltage_source", "voltage_confidence",
                  "voltage_conflict"):
            if cls.get(k):
                item[k] = cls[k]
        # Authoritative symbol pin names can refute a name-based signal class.
        # E.g. net 'SWD_SDA_PA13' whose pin is 'PA13(JTMS-SWDIO)' is a debug
        # port, not I2C. When refuted, drop the signal class so R05 cannot
        # fire on it; keep the evidence for the report. This is deliberately
        # narrow (debug tokens only) -- GPIO-named pins are NOT refuted.
        refute = pin_names_refute_signal(net, pin_contacts)
        if refute and (cls.get("i2c") or cls.get("reset")):
            item["signal_refuted"] = refute
        elif cls.get("i2c"):
            item["signal"] = "i2c"
        elif cls.get("reset"):
            item["signal"] = "reset"
        # pull-up detection: is there a resistor between this net and a rail?
        pull = find_pull_up(net, nets_members, roles)
        item["pull"] = pull
        nets_out.append(item)

    # ---- IC power pins -> decoupling topology -----------------------------
    ics: list[dict[str, Any]] = []
    for entry in catalogue:
        if entry["role"] != "ic":
            continue
        ref = entry["ref"]
        pin_names = entry.get("pin_names") or {}
        power_pins = []
        for pin, pname in pin_names.items():
            if not pname:
                continue
            # `VDD_1` / `VSS_4` / `AVDD` / `VDDA` / `VCC` / `GND` / `PVDD`.
            # The optional trailing group must be allowed, so the pattern
            # anchors on the power token itself rather than a word boundary
            # that a "_1" suffix would break.
            if re.match(r"^(?:A|D|P)?VDD(?:_\d+)?$|^VDDA$|^VSSA$|^VCC(?:_\d+)?$"
                        r"|^AVDD$|^DVDD$|^PVDD$|^VDDIO\d*$|^V(CC|DD|IN|OUT|BAT|CCA)$"
                        r"|^GND(?:_\d+)?$|^AGND$|^DGND$|^PGND$|^VSS(?:_\d+)?$|^VS$",
                        pname, re.I):
                power_pins.append({"pin": pin, "pin_name": pname})
        # a pin is only "on a net" if the connectivity rebuild found it there
        power_nets = []
        for pc in pin_contacts:
            if pc.get("ref") == ref and pc.get("pin") in {p["pin"] for p in power_pins}:
                if pc.get("net"):
                    power_nets.append(pc["net"])
        item = {"ref": ref, "power_pins": power_pins, "power_nets": power_nets,
                "source": "<netlist+schematic-geometry>"}
        # A decoupling capacitor sits between a SUPPLY rail and ground. Picking
        # the first power pin (pin 19 = GND on many MCUs) made R04 compare caps
        # against GND itself and invent "no_decoupling" on a healthy board.
        # Prefer a non-ground rail; if the only rails found are grounds, leave
        # power_net empty so R04 stays unevaluated instead of emitting a lie.
        chosen = choose_decoupling_rail(power_nets)
        if chosen is not None:
            item["power_net"] = chosen
            item["decoupling_candidates"] = [
                c["ref"] for c in capacitors if c.get("net") == chosen]
        elif power_nets:
            item["ground_only_rails"] = sorted(set(power_nets))
        ics.append(item)

    # ---- Feedback divider topology + L4 operating point -------------------
    feedback: list[dict[str, Any]] = []
    for entry in catalogue:
        # A real FB pin plus a real divider is sufficient. Don't depend on
        # the part name matching an "IC" role pattern — DC-DC ordering codes
        # frequently don't contain any of those words.
        ref = entry["ref"]
        fb_nets = []
        for pc in pin_contacts:
            if pc.get("ref") != ref or not pc.get("net"):
                continue
            pname = pc.get("pin_name") or ""
            if re.match(r"^(?:FB|VFB|FB_?DIV|VSENSE|CS_?FB|SENSE_?FB|ADJ|TRIM)", pname, re.I):
                fb_nets.append(pc["net"])
        for net in fb_nets:
            chain = find_divider_chain(net, nets_members, roles)
            if not chain:
                continue
            rt_ref, rb_ref = chain.get("top"), chain.get("bottom")
            rt_text, rt_basis = resistance_of(rt_ref, catalogue)
            rb_text, rb_basis = resistance_of(rb_ref, catalogue)
            vref, vref_basis = parse_vref(entry)
            # The target output is the voltage on this IC's own VOUT net,
            # already established by L2/L3. No VOUT field means adjustable.
            vout, vout_basis = None, ""
            out_net = next((pc.get("net") for pc in pin_contacts
                            if pc.get("ref") == ref and pc.get("net")
                            and REGULATOR_OUTPUT_PIN.match(str(pc.get("pin_name") or ""))), None)
            if out_net:
                cls = net_classes.get(out_net) or {}
                if cls.get("voltage") is not None:
                    vout = cls["voltage"]
                    vout_basis = cls.get("voltage_basis") or \
                        f"net '{out_net}' states {vout}V"
            pkg = next((package_from_footprint(e.get("footprint") or "")
                        for e in catalogue
                        if e.get("ref") in (rt_ref, rb_ref)
                        and package_from_footprint(e.get("footprint") or "")), None)
            item: dict[str, Any] = {
                "ic": ref, "net": net,
                "ref_top": rt_ref, "ref_bottom": rb_ref,
                "source": "<netlist+schematic-geometry+datasheet>",
            }
            if rt_text:
                item["rtop"] = rt_text
                item["rtop_basis"] = rt_basis
            if rb_text:
                item["rbottom"] = rb_text
                item["rbottom_basis"] = rb_basis
            if vref is not None:
                item["vref"] = vref
                item["vref_basis"] = vref_basis
                item["vref_source"] = "L4_datasheet_vref"
            if vout is not None:
                item["vout_target"] = vout
                item["vout_target_basis"] = vout_basis
                item["vout_target_source"] = "L2_L3_output_net"
            if pkg:
                item["package"] = pkg
            missing = []
            if not rt_text or not rb_text:
                missing.append("分压电阻阻值")
            if vref is None:
                missing.append("FB 基准电压 Vref")
            if vout is None:
                missing.append("目标输出电压 Vout")
            if missing:
                questions.append({
                    "rule": "R03", "ref": ref,
                    "question": (f"{ref} 的 FB 分压网络 '{net}' 还缺："
                                 + "、".join(missing) + "。请补这些数。"),
                    "why": "阻值与封装已从真实网表取得；其余是设计意图，不猜",
                })
            feedback.append(item)

    # ---- L4: MOS ratings + real working point -----------------------------
    mosfets: list[dict[str, Any]] = []

    # The board's highest KNOWN rail. A MOS whose drain net carries no
    # name cannot have its working Vds read off the schematic, but the
    # worst case is bounded: the drain cannot sit higher than the
    # highest rail the board actually has. Using that as the Vds peak
    # turns "I do not know this net's voltage" into "at most this much",
    # which is enough for the SOA comparison -- and it is the CONSERVATIVE
    # direction, so a pass under it is a real pass.
    _board_max_v = 0.0
    _board_max_net = ""
    for _n, _c in net_classes.items():
        _v = _c.get("voltage")
        if isinstance(_v, (int, float)) and not isinstance(_v, bool) and _v > _board_max_v:
            _board_max_v = float(_v)
            _board_max_net = str(_n)

    for entry in catalogue:
        if entry["role"] != "mosfet":
            continue
        # SOT-23 alone is NOT a MOS: most LDOs use the same footprint. Require
        # a real datasheet marker or G/D/S pin names before treating the part
        # as a switch — otherwise U2 (XC6206 LDO) would produce a fake R09
        # question on an otherwise clean board.
        mtext = " ".join(str(entry.get(k) or "")
                         for k in ("part", "description"))
        mpins = {str(p).upper() for p in (entry.get("pin_names") or {}).values()}
        has_gds = {"G", "D", "S"}.issubset(mpins)
        # An INTEGRATED FET is not a discrete MOSFET. TI's LM66100 is an
        # ideal-diode controller: its description says "具有集成式 FET", the
        # word "fet" matched the marker below, and the tool then asked for
        # the "Vds peak and I_rms" of a part that is an IC with no drain,
        # gate or source pin of its own -- a question nobody can answer.
        #
        # So the text marker alone is not enough any more. A part that
        # carries real G/D/S pin names is a switch; a part whose text
        # merely mentions a FET, and whose pins do not say G/D/S, is an IC
        # that happens to contain one.
        _integrated_fet = bool(re.search(r"集成式?\s*FET|integrated\s+FET|"
                                         r"ideal\s+diode|理想二极管", mtext, re.I))
        _text_marker = bool(re.search(r"mos|fet|场效应|沟道|Vdss|RDS\(on\)|Vgs\(th\)",
                                      mtext, re.I))
        if not (has_gds or (_text_marker and not _integrated_fet)):
            continue
        ref = entry["ref"]
        ratings = parse_mos_ratings(entry)
        pkg = package_from_footprint(entry.get("footprint") or "")
        item: dict[str, Any] = {
            "ref": ref, "part": entry.get("part"),
            "source": "<netlist+datasheet+connectivity>",
        }
        for k in ("vds_rated", "rds_on"):
            if ratings.get(k) is not None:
                item[k] = ratings[k]
                item[k + "_basis"] = ratings[k + "_basis"]
        if pkg:
            item["package"] = pkg
            item["package_basis"] = "netlist FootprintName"
        # Vds peak: only the drain net's voltage, when L2/L3 established one.
        drain_net = next((pc.get("net") for pc in pin_contacts
                          if pc.get("ref") == ref and pc.get("net")
                          and DRAIN_PIN_RE.match(str(pc.get("pin_name") or ""))), None)
        if drain_net:
            item["drain_net"] = drain_net
            cls = net_classes.get(drain_net) or {}
            if cls.get("voltage") is not None:
                item["vds_peak"] = cls["voltage"]
                item["vds_peak_basis"] = cls.get("voltage_basis") or \
                    f"drain net '{drain_net}' states {cls['voltage']}V"
            elif _board_max_v > 0:
                # The drain net exists but has no readable voltage. The
                # highest rail on the board is an upper bound for it, and
                # the upper bound is the safe direction to assume: if the
                # SOA check passes at the bound, it passes at the truth.
                item["vds_peak"] = _board_max_v
                item["vds_peak_basis"] = (
                    f"漏极网络 '{drain_net}' 无电压标注，取全板最高轨 "
                    f"'{_board_max_net}' 的 {_board_max_v:g}V 作为上界（保守取值）")
                item["vds_peak_is_upper_bound"] = True
        # Current: ONLY an explicitly named sense resistor in the source
        # path, with a voltage the project actually established.
        i_rms, i_basis = None, ""
        sense_net = next((pc.get("net") for pc in pin_contacts
                          if pc.get("ref") == ref and pc.get("net")
                          and re.match(r"^(?:S|SOURCE|EMITTER)$",
                                       str(pc.get("pin_name") or ""), re.I)
                          and SENSE_NET_RE.search(pc["net"])), None)
        if sense_net:
            cls = net_classes.get(sense_net) or {}
            sense_v = cls.get("voltage")
            if sense_v is not None:
                for e in catalogue:
                    if e.get("role") != "resistor":
                        continue
                    r = (e.get("res_decode") or {}).get("value_ohm")
                    if r and float(r) > 0:
                        i_rms = round(float(sense_v) / float(r), 6)
                        i_basis = (f"{e.get('ref')}={fmt_res(float(r))} on sense "
                                   f"net '{sense_net}' at {sense_v:g}V")
                        break
        if i_rms is not None:
            item["i_rms"] = i_rms
            item["i_rms_basis"] = i_basis
        missing = []
        if item.get("vds_rated") is None:
            missing.append("Vds 额定值")
        if item.get("rds_on") is None:
            missing.append("Rds(on)")
        if item.get("vds_peak") is None:
            missing.append("工作 Vds 峰值")
        if i_rms is None:
            missing.append("工作电流 I_rms")
        if missing:
            questions.append({
                "rule": "R09", "ref": ref,
                "question": f"{ref} 还缺：" + "、".join(missing) + "。请补这些数。",
                "why": "额定值取自器件库描述、封装取自真实网表；工作点不猜",
            })
        mosfets.append(item)

    # ---- Power domains ----------------------------------------------------
    domains = infer_domains(nets_members, net_classes, roles)

    # ---- Coverage ---------------------------------------------------------
    #
    # HONEST coverage. A rule counts as "automatically evaluable" only when
    # the evidence needed to JUDGE it is actually present. Knowing that a
    # board has capacitors is not the same as being able to evaluate the
    # DC-bias rule on them: without a dielectric, a rating and the rail
    # voltage, the rule cannot run, and claiming it can is exactly the
    # kind of overstatement this tool exists to catch.
    fb_ready = bool(feedback) and all(
        f.get("rtop") and f.get("rbottom") and f.get("vref") is not None
        and f.get("vout_target") is not None for f in feedback)
    mos_ready = bool(mosfets) and all(
        m.get("i_rms") is not None and m.get("vds_peak") is not None
        and m.get("rds_on") is not None and m.get("vds_rated") is not None
        for m in mosfets)
    caps_with_params = [c for c in capacitors
                        if c.get("dielectric") and c.get("vrated") is not None]
    caps_with_rail = [c for c in capacitors
                      if c.get("vrated") is not None and c.get("vdc") is not None]
    ics_with_power = [i for i in ics if i.get("power_net")]
    # A rule counts as evaluable when it has at least one fully-parameterised
    # subject to judge. Requiring EVERY part to be complete silently disabled
    # whole rules on real boards (one capacitor without a dielectric turned
    # off the entire DC-bias check for 93 others) -- and the coverage table
    # then contradicted the findings, which did run on the complete parts.
    # The judged/total counts below keep the partial coverage visible instead
    # of hiding it behind a boolean.
    caps_have_params = bool(caps_with_params)
    caps_have_rail = bool(caps_with_rail)
    ics_have_power = bool(ics_with_power)
    nets_have_ic_pin = any(n.get("has_ic_pin") for n in nets_out)
    hv_nets = [n for n in nets_out if (n.get("voltage") or 0) >= 60]
    pcb_geometry = bool(facts.get("pcb_geometry"))

    coverage = {
        "R01": {"needs": ["netlist", "library"], "auto": caps_have_params,
                "blocked_by": ([] if caps_have_params else
                               ["capacitor dielectric / rated voltage"]),
                "evidence": {"capacitors": len(capacitors),
                             "judged": len(caps_with_params),
                             "judged_with_rail_voltage": len(caps_with_rail),
                             "partial": len(caps_with_params) < len(capacitors)}},
        "R02": {"needs": ["netlist", "library"], "auto": caps_have_rail,
                "blocked_by": ([] if caps_have_rail else
                               ["capacitor rated voltage / steady rail voltage"]),
                "evidence": {"capacitors_on_known_rails": len(caps_with_rail),
                             "capacitors": len(capacitors),
                             "partial": len(caps_with_rail) < len(capacitors)}},
        "R03": {"needs": ["netlist", "design_intent"], "auto": fb_ready,
                "blocked_by": ([] if fb_ready else
                               ["Vref / target Vout / divider resistances"]),
                "evidence": {"dividers_found": len(feedback),
                             "dividers_fully_derived": sum(
                                 1 for f in feedback if f.get("rtop") and
                                 f.get("rbottom") and f.get("vref") is not None
                                 and f.get("vout_target") is not None)}},
        "R04": {"needs": ["netlist", "geometry"], "auto": ics_have_power,
                "blocked_by": ([] if ics_have_power else
                               ["IC power net (a pin named VDD/VCC/... must be wired)"]),
                "evidence": {"ics": len(ics),
                             "ics_with_power_net": len(ics_with_power),
                             "partial": len(ics_with_power) < len(ics)}},
        "R05": {"needs": ["netlist"], "auto": nets_have_ic_pin,
                "blocked_by": ([] if nets_have_ic_pin else
                               ["a net that actually reaches a device pin"]),
                "evidence": {"nets_with_ic_pin": sum(1 for n in nets_out if n.get("has_ic_pin"))}},
        "R06": {"needs": ["netlist", "design_intent"], "auto": bool(domains),
                "blocked_by": ([] if domains else ["two named domains to compare"]),
                "evidence": {"cross_domain_pairs": len(domains)}},
        "R07": {"needs": ["geometry", "design_intent"],
                "auto": bool(hv_nets) and pcb_geometry,
                "blocked_by": ([] if (hv_nets and pcb_geometry) else
                               ["a high-voltage rail (>60V) and real PCB copper geometry"]),
                "evidence": {"hv_nets": [n.get("net") for n in hv_nets],
                             "pcb_geometry": pcb_geometry}},
        "R08": {"needs": ["netlist"], "auto": True, "blocked_by": [],
                "evidence": {"sheets": len(topo.get("sheets") or [])}},
        "R09": {"needs": ["netlist", "design_intent"], "auto": mos_ready,
                "blocked_by": ([] if mos_ready else
                               ["working I_rms and Vds peak (ratings from datasheet)"]),
                "evidence": {"mosfets_in_netlist": sum(1 for r, x in roles.items() if x == "mosfet"),
                             "mosfets_fully_derived": sum(
                                 1 for m in mosfets if m.get("i_rms") is not None
                                 and m.get("vds_peak") is not None
                                 and m.get("rds_on") is not None
                                 and m.get("vds_rated") is not None)}},
    }
    auto_rules = sorted(r for r, v in coverage.items() if v["auto"])
    auto_count = len(auto_rules)

    return {
        "tool": "eda-preflight",
        "kind": "inferred",
        "principle": "Everything here is derived from the real project files. "
                     "Nothing is assumed. Items that need a human are listed "
                     "in 'questions', never guessed.",
        "catalogue": catalogue,
        "roles": roles,
        "nets": nets_out,
        "capacitors": capacitors,
        "ics": ics,
        "feedback_dividers": feedback,
        "mosfets": mosfets,
        "domains": domains,
        "regulators": regulators,
        "voltage_conflicts": voltage_conflicts,
        "profile_net_use": profile_net_use,
        "questions": consolidate_questions(questions),
        "coverage": {
            "rules_total": 9,
            "rules_automatically_evaluable": auto_count,
            "rules_automatically_evaluable_list": auto_rules,
            "per_rule": coverage,
            "note": "A rule is 'auto' only when the evidence needed to JUDGE it "
                    "is present in the project files. 'blocked_by' lists what "
                    "is still missing. An untested rule is never reported as "
                    "a pass.",
        },
        "evidence": {
            "components": len(components),
            "nets_rebuilt": len(nets_members),
            "pin_contacts": len(pin_contacts),
            "netlist_source": topo.get("evidence", {}).get("netlist_source"),
            "decoder_disagreements": decoder_disagreements,
            "regulators_found": len(regulators),
            "voltage_propagated_nets": sorted(propagated_nets),
            "voltage_conflicts": len(voltage_conflicts),
        },
    }


def find_pull_up(net: str, nets_members: dict[str, list[str]],
                 roles: dict[str, str]) -> dict[str, Any] | None:
    """Find a resistor between `net` and a power rail -> that IS a pull-up."""
    members = nets_members.get(net, [])
    for m in members:
        if roles.get(m) not in ("resistor", "potentiometer"):
            continue
        # find the resistor's other net
        for other, omembers in nets_members.items():
            if other == net:
                continue
            if m not in omembers:
                continue
            if is_power_rail(other) or is_ground(other):
                return {"type": "pullup" if is_power_rail(other) else "pulldown",
                        "ref": m, "to_net": other,
                        "basis": f"{m} connects '{net}' to '{other}'"}
    return None


def find_divider_chain(net: str, nets_members: dict[str, list[str]],
                       roles: dict[str, str]) -> dict[str, Any] | None:
    """Find the two resistors forming a divider around `net`."""
    top = bottom = None
    for other, omembers in nets_members.items():
        if other == net:
            continue
        if not (is_power_rail(other) or is_ground(other)):
            continue
        for m in omembers:
            if m in nets_members.get(net, []) and roles.get(m) in ("resistor", "potentiometer"):
                if is_power_rail(other):
                    top = m
                elif is_ground(other):
                    bottom = m
    if top and bottom:
        return {"top": top, "bottom": bottom}
    return None


def infer_domains(nets_members: dict[str, list[str]],
                   net_classes: dict[str, dict[str, Any]],
                   roles: dict[str, str]) -> list[dict[str, Any]]:
    """List the CROSS-DOMAIN PAIRS that R06 has to judge.

    Two nets belong to different domains when their names say so -- a ground
    versus a supply, analog versus digital, or two different rails. Each such
    pair is a candidate for "somebody shorted the domains", and the rule
    then decides it from the REAL connectivity:

      * a component that sits on BOTH nets is a bridge;
        - a 0R / ferrite bead is a deliberate link (worth a note);
        - a capacitor is normal coupling (NOT a violation);
      * no bridge at all means the domains are properly separated.

    A membership-based check ("both domains mention C1") cannot tell a
    decoupling capacitor from a short, which is why the rule asks about
    connectivity instead.
    """
    # domain label per net, from the net name only
    label: dict[str, str] = {}
    for net, cls in net_classes.items():
        dom = cls.get("domain")
        if not dom:
            continue
        # rails of a different voltage are different domains even when they
        # share a name pattern ("supply")
        volt = cls.get("voltage")
        if dom == "supply" and volt is not None:
            label[net] = f"supply@{volt:g}V"
        else:
            label[net] = dom

    nets = sorted(label)
    out: list[dict[str, Any]] = []
    for i, a in enumerate(nets):
        for b in nets[i + 1:]:
            if label[a] == label[b]:
                continue
            members = sorted(set(nets_members.get(a, [])) | set(nets_members.get(b, [])))
            out.append({
                "a": a, "b": b,
                "domain_a": label[a], "domain_b": label[b],
                "members": members,
                "source": "<net-name-convention+real-connectivity>",
            })
    return out


def main() -> int:
    ap = argparse.ArgumentParser(description="Infer design intent from a real project")
    ap.add_argument("--facts", required=True)
    ap.add_argument("--topology")
    ap.add_argument("--library", help="Optional library.json from library_lookup.py")
    ap.add_argument("--profile",
                    help="Optional cross-board design profile. Only net voltages "
                         "are read here; part properties are applied downstream. "
                         "Unknown/contradicting nets are left untouched.")
    ap.add_argument("--out")
    args = ap.parse_args()
    try:
        facts = json.loads(Path(args.facts).read_text(encoding="utf-8"))
        topo = None
        if args.topology:
            topo = json.loads(Path(args.topology).read_text(encoding="utf-8"))
        lib = None
        if args.library:
            lib = json.loads(Path(args.library).read_text(encoding="utf-8"))
        prof = {}
        if args.profile and Path(args.profile).exists():
            prof = json.loads(Path(args.profile).read_text(encoding="utf-8"))
        res = infer(facts, topo, lib, prof)
    except Exception as exc:  # noqa: BLE001
        print(json.dumps({"ok": False, "error": str(exc)}, ensure_ascii=False), file=sys.stderr)
        return 2
    text = json.dumps(res, ensure_ascii=False, indent=2)
    if args.out:
        Path(args.out).write_text(text, encoding="utf-8")
        print(json.dumps({"ok": True, "out": args.out,
                          "coverage": res["coverage"]["rules_automatically_evaluable"],
                          "rules": res["coverage"]["rules_total"],
                          "questions": len(res["questions"]),
                          "evidence": res["evidence"]}, ensure_ascii=False))
    else:
        print(text)
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
