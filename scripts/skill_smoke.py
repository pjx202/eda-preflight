#!/usr/bin/env python3
"""Check that the Skill's COMMAND CONTRACT still holds.

WHY THIS EXISTS
---------------
    SKILL.md tells an agent to run certain commands and expect certain
    output shapes: `--auto` never asks a question, `--answer` asks in one
    batch, stdout carries prose and stderr carries JSON, the exit code means
    something specific. Those promises are only worth something if something
    checks them. Otherwise the Skill drifts: a refactor changes the output
    shape, the instructions keep claiming the old shape, and the agent
    follows instructions that no longer match the tool.

    This script is the contract test. It runs the real commands against the
    real fixtures and asserts the promises that SKILL.md makes.

    It is deliberately separate from run_tests.py: that suite tests the
    RULE ENGINE, this one tests the INTERFACE. A rule change should not
    require touching this file, and an interface change should never be
    allowed to pass silently.

    Usage:
        python scripts/skill_smoke.py [--json]

    Exit code 0 when every contract holds, 1 when one is broken.
"""
from __future__ import annotations

import argparse
import json
import subprocess
import sys
import tempfile
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
SCRIPTS = ROOT / "scripts"

# The fixture that carries a real, measured risk: 1.27 mm between HV_BUS and
# GND against a 2.0 mm requirement. It is committed, tiny, and exercises the
# finding path end to end.
HV_FIXTURE = ROOT / "tests" / "fixtures" / "hv_clearance_pcb"
HV_DECLARED = HV_FIXTURE / "declared_hv.json"

RESULTS: list[dict] = []

# With --json, stdout must be a single parseable document, so the per-check
# lines go quiet and the summary becomes the only thing printed there.
QUIET = False


def check(name: str, ok: bool, detail: str = "") -> bool:
    RESULTS.append({"check": name, "ok": bool(ok), "detail": detail})
    if not QUIET:
        print(f"  [{'PASS' if ok else 'FAIL'}] {name}"
              + (f" -- {detail}" if detail and not ok else ""))
    return bool(ok)


def run(args: list[str]) -> subprocess.CompletedProcess:
    return subprocess.run([sys.executable, *args], capture_output=True, text=True,
                          encoding="utf-8", errors="replace", cwd=str(ROOT))


def has_json_block(text: str) -> bool:
    """True when the text contains something that parses as a JSON object."""
    start = text.find("{")
    if start < 0:
        return False
    try:
        json.loads(text[start:text.rfind("}") + 1])
        return True
    except (ValueError, json.JSONDecodeError):
        return False


def test_self_check() -> None:
    p = run([str(SCRIPTS / "preflight.py"), "--self-check"])
    ok = p.returncode == 0 and '"ok": true' in p.stdout.replace(" ", " ")
    check("--self-check exits 0 and reports ok", ok,
          f"rc={p.returncode} out={p.stdout[:200]!r}")


def test_version() -> None:
    # The expected version is read from the tool itself, never hard-coded
    # here: a hard-coded string would fail on every release, which is the
    # fastest way to make people stop running this check.
    sys.path.insert(0, str(SCRIPTS))
    import toolmeta
    p = run([str(SCRIPTS / "preflight.py"), "--version"])
    out = p.stdout + p.stderr
    ok = p.returncode == 0 and toolmeta.TOOL_VERSION in out
    check("--version prints the tool version", ok,
          f"rc={p.returncode} want={toolmeta.TOOL_VERSION} out={out[:200]!r}")


def test_auto_never_asks() -> None:
    """The headline promise: --auto produces no questions and no JSON on stdout."""
    with tempfile.TemporaryDirectory(prefix="eda_smoke_") as td:
        out = Path(td) / "auto"
        p = run([str(SCRIPTS / "preflight.py"), str(HV_FIXTURE),
                 "--auto", "--out", str(out)])
        stdout = p.stdout
        ok_exit = p.returncode in (0, 1)
        check("--auto exits 0 or 1", ok_exit, f"rc={p.returncode}")
        check("--auto stdout carries no JSON payload",
              not has_json_block(stdout), stdout[:300])
        check("--auto stdout is Chinese prose, not an object",
              "审查结论" in stdout, stdout[:200])
        check("--auto asks no question", "需要你回答" not in stdout
              and "要继续" not in stdout, stdout[:300])
        check("--auto writes an HTML report",
              (out / "report.html").is_file(), str(out))


def test_answer_asks_once() -> None:
    """--answer must ask in one batch and keep JSON off stdout."""
    with tempfile.TemporaryDirectory(prefix="eda_smoke_") as td:
        out = Path(td) / "answer"
        p = run([str(SCRIPTS / "preflight.py"), str(HV_FIXTURE),
                 "--answer", "--out", str(out)])
        check("--answer stdout carries no JSON payload",
              not has_json_block(p.stdout), p.stdout[:300])
        check("--answer stdout is Chinese prose",
              "审查" in p.stdout or "这块板" in p.stdout, p.stdout[:200])
        check("--answer keeps the JSON on stderr",
              has_json_block(p.stderr), p.stderr[:200])


def test_declared_finding_is_reported() -> None:
    """A real measured risk must survive to the output, with its severity."""
    with tempfile.TemporaryDirectory(prefix="eda_smoke_") as td:
        out = Path(td) / "declared"
        p = run([str(SCRIPTS / "preflight.py"), str(HV_FIXTURE),
                 "--declared", str(HV_DECLARED), "--out", str(out),
                 "--html"])
        rep = json.loads((out / "report.json").read_text(encoding="utf-8"))
        findings = rep.get("findings") or []
        check("a declared clearance violation becomes a finding",
              len(findings) >= 1, json.dumps(rep.get("summary"), ensure_ascii=False))
        check("the finding names the rule and a severity",
              bool(findings) and findings[0].get("rule") and findings[0].get("severity"),
              json.dumps(findings[:1], ensure_ascii=False)[:300])
        check("a finding makes the exit code 1",
              p.returncode == 1, f"rc={p.returncode}")
        check("the report states it does not replace DRC",
              "不替代" in (out / "report.html").read_text(encoding="utf-8"),
              "report.html lacks the disclaimer")


def test_exit_codes() -> None:
    """--fail-on never must not fail the build even with findings present."""
    with tempfile.TemporaryDirectory(prefix="eda_smoke_") as td:
        out = Path(td) / "never"
        p = run([str(SCRIPTS / "preflight.py"), str(HV_FIXTURE),
                 "--declared", str(HV_DECLARED), "--out", str(out),
                 "--fail-on", "never"])
        check("--fail-on never keeps the exit code at 0", p.returncode == 0,
              f"rc={p.returncode}")


def test_artefacts_leave_the_skill_dir() -> None:
    """The Skill directory must never collect run artefacts.

    This is the regression lock for the bug where the tool wrote its output
    into the directory it was installed in: an agent running the Skill from
    the package directory used to leave 14 MB of reports there.
    """
    sys.path.insert(0, str(SCRIPTS))
    try:
        from preflight import choose_output_dir
    except Exception as exc:  # noqa: BLE001
        check("preflight exposes choose_output_dir", False, str(exc))
        return
    with tempfile.TemporaryDirectory(prefix="eda_smoke_inst_") as td:
        fake = Path(td) / "eda-preflight"
        (fake / "scripts").mkdir(parents=True)
        (fake / "scripts" / "preflight.py").write_text("# stand-in\n", encoding="utf-8")
        (fake / "SKILL.md").write_text("# stand-in\n", encoding="utf-8")
        out, reason = choose_output_dir("DemoProj", None, cwd=fake)
        check("a run from a Skill directory does not write into it",
              fake not in out.parents and out != fake,
              f"out={out} reason={reason}")
        check("the redirection is explained", "改写" in reason, reason)


def main() -> int:
    global QUIET
    ap = argparse.ArgumentParser()
    ap.add_argument("--json", action="store_true", help="print the results as JSON")
    args = ap.parse_args()
    QUIET = args.json

    if not HV_FIXTURE.is_dir():
        print(f"fixture missing: {HV_FIXTURE}", file=sys.stderr)
        return 2

    if not QUIET:
        print("eda-preflight command contract")
        print("-" * 52)
    test_self_check()
    test_version()
    test_auto_never_asks()
    test_answer_asks_once()
    test_declared_finding_is_reported()
    test_exit_codes()
    test_artefacts_leave_the_skill_dir()
    if not QUIET:
        print("-" * 52)

    passed = sum(1 for r in RESULTS if r["ok"])
    total = len(RESULTS)
    if args.json:
        # Pure JSON on stdout: a machine reads this file, and a header line
        # would make it unparseable.
        print(json.dumps({"passed": passed, "total": total, "results": RESULTS},
                         ensure_ascii=False, indent=2))
    else:
        print(f"{passed}/{total} contract checks passed")
    return 0 if passed == total else 1


if __name__ == "__main__":
    raise SystemExit(main())
