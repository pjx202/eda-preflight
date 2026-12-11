#!/usr/bin/env python3
"""eda-preflight · one command, whole pipeline.

    python preflight.py <project-folder> [--out out/] [--declared declared.json]
                        [--library library.json] [--html report.html]

WHAT IT DOES
------------
    1. extract.py      read the real project files (netlist, .esch2, .epcb2)
    2. connectivity.py rebuild pin -> net from the schematic GEOMETRY
    3. infer.py        derive the design intent from the project files alone
    4. audit.py        run the rules against facts + inferred + declaration
    5. report_html.py  render one self-contained HTML report

The point of the chain is that a STRANGER'S board can be dropped in and
audited with no hand-written declaration: steps 2 and 3 replace the
declaration with evidence taken from the project itself. A declaration is
still accepted, and when it contradicts the files the contradiction is
reported rather than silently obeyed.

EXIT CODE
---------
    0  no findings
    1  findings were reported (or a stage failed) -- CI can gate on this
"""
from __future__ import annotations

import argparse
import json
import platform
import subprocess
import sys
import tempfile
from pathlib import Path
from typing import Any

import toolmeta

ROOT = Path(__file__).resolve().parent.parent
SCRIPTS = ROOT / "scripts"

# Where the tool lives vs. where the output may live.
#
# A Skill package is a COPY of this repository, dropped into a host's skill
# directory and run FROM there. If the working directory happens to be the
# package itself, the default output path (cwd/<project>_preflight) lands
# inside the installed skill -- the agent then writes 14 MB of run artefacts
# into the directory it was supposed to only read. That has happened.
#
# The rule the tool enforces on itself: artefacts never go into the tool's
# own installation tree. When they would, they go to the user's working
# directory instead, and the tool says so out loud.
SKILL_INSTALL_MARKERS = ("SKILL.md", "scripts/preflight.py")


def _is_inside(child: Path, parent: Path) -> bool:
    """True when `child` is `parent` or lives under it."""
    try:
        child.resolve().relative_to(parent.resolve())
        return True
    except ValueError:
        return False


def _looks_like_install_dir(path: Path) -> bool:
    """True when `path` is a Skill package rather than a normal working dir."""
    try:
        return all((path / m).exists() for m in SKILL_INSTALL_MARKERS)
    except OSError:
        return False


def choose_output_dir(project_name: str, explicit: str | None,
                      cwd: Path | None = None) -> tuple[Path, str]:
    """Decide where the run artefacts go, and say why.

    Returns (directory, reason). The reason is not decoration: it is printed
    into the report's own output so that a reader can tell whether the files
    they are looking at were written where they asked.
    """
    base = cwd or Path.cwd()
    if explicit:
        return Path(explicit).resolve(), "用户指定"

    default = base / f"{project_name}_preflight"

    # The tool may not litter its own installation tree. This check runs on
    # the CWD, because that is what decides the default output path.
    if _looks_like_install_dir(base):
        alt = Path.home() / "eda-preflight-runs" / f"{project_name}_preflight"
        return alt, ("当前目录是工具安装目录，产物改写到 %s"
                     % alt.parent)

    # And it may not write into the tool's source tree either, even when the
    # CWD is a subfolder of it.
    if _is_inside(default, ROOT):
        alt = Path.home() / "eda-preflight-runs" / f"{project_name}_preflight"
        return alt, ("默认产物目录位于工具源码树内，产物改写到 %s" % alt.parent)

    return default, "默认（当前目录下）"

# The one environment fact this tool cannot take for granted. A Skill is only a
# manual: the scripts are run by whatever interpreter the host happens to have.
MIN_PYTHON = toolmeta.MIN_PYTHON


def self_check() -> int:
    """Report the interpreter and whether the five stages can be imported.

    This exists so that "no Python / wrong Python" fails with a sentence that
    says so, instead of a stack trace or -- worse -- a run that looks clean
    because nothing executed.
    """
    info: dict[str, Any] = {
        "tool": "eda-preflight",
        "python": sys.version.split()[0],
        "executable": sys.executable,
        "platform": f"{platform.system()} {platform.machine()}",
        "required": f"{MIN_PYTHON[0]}.{MIN_PYTHON[1]}+",
        "dependencies": "standard library only -- never run pip install",
    }
    ok = True
    if sys.version_info < MIN_PYTHON:
        ok = False
        info["error"] = (
            f"python {info['python']} is older than the required {info['required']}; "
            "install a newer interpreter from https://www.python.org/downloads/ "
            "and run the audit again. Do not expect a verdict from this run."
        )
    stages = ["extract", "connectivity", "infer", "audit", "report_html"]
    sys.path.insert(0, str(SCRIPTS))
    loaded: dict[str, str] = {}
    for name in stages:
        try:
            __import__(name)
            loaded[name] = "ok"
        except Exception as exc:  # noqa: BLE001 - the point is to name the failure
            loaded[name] = f"{type(exc).__name__}: {exc}"
            ok = False
    info["stages"] = loaded
    info["ok"] = ok
    print(json.dumps(info, ensure_ascii=False, indent=2))
    return 0 if ok else 2


def run(args: list[str]) -> tuple[int, str, str]:
    p = subprocess.run(args, capture_output=True, text=True, cwd=str(ROOT),
                       encoding="utf-8", errors="replace")
    return p.returncode, p.stdout, p.stderr


def stage(name: str, args: list[str]) -> tuple[bool, str, str]:
    rc, out, err = run(args)
    ok = rc == 0
    detail = ""
    if out.strip():
        try:
            detail = json.dumps(json.loads(out.strip().splitlines()[-1]),
                                ensure_ascii=False)[:300]
        except (ValueError, IndexError):
            detail = out.strip()[-300:]
    return ok, detail, err.strip()[-400:]


def main() -> int:
    ap = argparse.ArgumentParser(description="eda-preflight end-to-end audit")
    ap.add_argument("project", nargs="?", help="project folder (.eprj3), fixture folder, "
                                               "or V3 .epro2 archive")
    ap.add_argument("--self-check", action="store_true",
                    help="print the interpreter, the required version and whether all "
                         "five stages import; exit 2 if the environment cannot run the tool")
    ap.add_argument("--out", default=None,
                    help="output folder (default: ./<project-name>_preflight, "
                         "never inside the project)")
    ap.add_argument("--declared", help="optional declaration JSON (optional!)")
    ap.add_argument("--profile",
                    help="optional cross-board design profile: part numbers and "
                         "net voltages declared once and reused. Only explicit "
                         "matches are used; unknown boards/keys keep the normal "
                         "per-board questions. An explicit --declared wins.")
    ap.add_argument("--library", help="optional library.json from library_lookup.py")
    ap.add_argument("--rules", help="optional company rule set (JSON) overriding the "
                                    "built-in thresholds in rules.json; the report "
                                    "records the version and whether it was overridden")
    ap.add_argument("--html", action="store_true", help="also render the HTML report")
    ap.add_argument("--html-out", default=None)
    ap.add_argument("--title", default=None)
    ap.add_argument("--fix", action="store_true",
                    help="also write the executable change list (fixes.json / fixes.md)")
    ap.add_argument("--apply", action="store_true",
                    help="apply the parameter-level fixes and re-audit (needs --fix)")
    ap.add_argument("--quiet", action="store_true")
    ap.add_argument("--answer", action="store_true",
                    help="print a ready-to-read Chinese answer instead of JSON: "
                         "what was found, the batched questions worth asking back, "
                         "and where the report is. Use this when an Agent has to "
                         "reply to a person -- the wording is written by the tool, "
                         "so nothing gets paraphrased or dropped on the way out.")
    ap.add_argument("--version", action="store_true",
                    help="print tool version, rule-set version and build commit, then exit")
    ap.add_argument("--batch", metavar="DIR",
                    help="batch mode: audit every .epro2/.eprj3 in DIR with the same pipeline")
    ap.add_argument("--csv", metavar="PATH",
                    help="with --batch: write a per-board CSV ledger here")
    ap.add_argument("--fail-on", choices=("never", "critical", "high", "any"),
                    default="any",
                    help="CI gate: which finding severity makes the exit code 1 "
                         "(default: any finding, for backwards compatibility; "
                         "CI should pass 'critical'; questions never fail the build)")
    ap.add_argument("--emit-declared", metavar="PATH",
                    help="write a pre-filled declared.json draft: every field "
                         "derived from the project is filled in; only truly "
                         "unknown fields stay null")
    ap.add_argument("--auto", action="store_true",
                    help="unattended mode: never ask, never wait for stdin. "
                         "Fills what the tool can derive and bounds what it "
                         "can only bound (worst-case dielectric, minimum "
                         "voltage margin), tags every such value as a "
                         "conservative assumption, and prints a plain-language "
                         "verdict plus the report path on stdout. Design "
                         "truths that only the designer knows (Vref, target "
                         "Vout, I_rms, Vds peak) are NEVER filled in -- they "
                         "stay in the report's 'not evaluated' section. "
                         "Implies --html.")
    args = ap.parse_args()

    if args.batch:
        if not args.csv:
            ap.error("--batch requires --csv <path>")
        from batch import main as batch_main
        return batch_main(["--batch", args.batch, "--csv", args.csv,
                           "--fail-on", args.fail_on]
                          + (["--html"] if args.html else [])
                          + (["--quiet"] if args.quiet else []))
    if args.self_check:
        return self_check()
    if args.version:
        print(json.dumps({"tool": toolmeta.tool_block(ROOT),
                          "python": sys.version.split()[0],
                          "requires": f"{toolmeta.MIN_PYTHON[0]}.{toolmeta.MIN_PYTHON[1]}+"},
                         ensure_ascii=False, indent=2))
        return 0
    if not args.project:
        ap.error("a project path is required (or pass --self-check to test the environment)")

    given = Path(args.project).resolve()
    if not given.exists():
        print(json.dumps({"ok": False, "error": f"project not found: {given}"},
                         ensure_ascii=False), file=sys.stderr)
        return 2

    # Hash the input the user handed over BEFORE anything is unpacked or
    # rewritten. This is the number an auditor can check their own copy against.
    input_digest = toolmeta.digest_input(given)

    # A missing threshold file must not be silently ignored: the report would
    # then claim a company standard it never applied.
    if args.rules and not Path(args.rules).exists():
        print(json.dumps({"ok": False,
                          "error": f"找不到阈值文件：{args.rules}"},
                         ensure_ascii=False), file=sys.stderr)
        return 2
    temp_ctx: tempfile.TemporaryDirectory[str] | None = None
    source_archive: Path | None = None
    if given.is_file() and given.suffix.lower() == ".epro2":
        sys.path.insert(0, str(SCRIPTS))
        from unpack_epro2 import unpack  # local import: only needed for archives
        temp_ctx = tempfile.TemporaryDirectory(prefix="eda-preflight-epro2-")
        source_archive = given
        project = unpack(given, Path(temp_ctx.name))
        default_name = given.stem
    elif given.is_file() and given.suffix.lower() in {".eprj2", ".epro"}:
        print(json.dumps({
            "ok": False,
            "error": ("旧版单文件工程不能直接读取。请在嘉立创EDA专业版中打开它，"
                      "再用 文件 → 另存为/导出 → 本地工程归档(.epro2) 导出，"
                      "然后把 .epro2 路径传给本工具。"),
            "given": str(given),
        }, ensure_ascii=False), file=sys.stderr)
        return 2
    else:
        project = given
        # Never write inside the user's project: .eprj3 is two-way synced with
        # the editor and a stray folder there is both surprising and unsafe.
        default_name = given.name

    out_dir, out_reason = choose_output_dir(default_name, args.out)
    out_dir.mkdir(parents=True, exist_ok=True)

    facts = out_dir / "facts.json"
    topo = out_dir / "topology.json"
    inferred = out_dir / "inferred.json"
    report = out_dir / "report.json"

    py = sys.executable
    log: list[dict[str, Any]] = []

    ok, detail, err = stage("extract", [py, str(SCRIPTS / "extract.py"), str(project),
                                        "--out", str(facts)])
    log.append({"stage": "extract", "ok": ok, "detail": detail, "error": err})
    if not ok:
        print(json.dumps({"ok": False, "stage": "extract", "error": err},
                         ensure_ascii=False), file=sys.stderr)
        return 2

    # Stamp the input fingerprint into facts.json so that audit.py and the HTML
    # report both carry it: "which bytes were judged" belongs in the report.
    try:
        _fx = json.loads(facts.read_text(encoding="utf-8"))
        _fx["input"] = input_digest
        facts.write_text(json.dumps(_fx, ensure_ascii=False), encoding="utf-8")
    except (OSError, ValueError) as exc:
        print(json.dumps({"ok": False, "stage": "extract",
                          "error": f"无法把输入指纹写入 facts.json：{exc}"},
                         ensure_ascii=False), file=sys.stderr)
        return 2

    # A folder that yields no netlist and no geometry is an INPUT ERROR, not a
    # clean board. Producing "0 findings" from it would be the single most
    # misleading thing this tool could do, so refuse before auditing.
    try:
        _fx = json.loads(facts.read_text(encoding="utf-8"))
    except Exception:  # noqa: BLE001
        _fx = {}
    _comps = _fx.get("components") or []
    _pads = (_fx.get("pcb_geometry") or {}).get("pads") or []
    _nets = _fx.get("nets") or {}
    if not _comps and not _pads and not _nets:
        has_decl = any(p.name.startswith("declared") and p.suffix == ".json"
                       for p in (project.iterdir() if project.is_dir() else []))
        hint = ("目录里只有 declared.json，声明不能单独作为输入。"
                if has_decl else "")
        print(json.dumps({
            "ok": False,
            "stage": "extract",
            "error": ("这个目录里没有原理图、网表或 PCB 几何，没有任何东西被检查过。"
                      "这不是「没发现风险」，是输入不成立。" + hint +
                      "请传入 .eprj3 工程目录，或 .epro2 归档文件。"),
            "given": str(given),
        }, ensure_ascii=False), file=sys.stderr)
        return 2

    ok, detail, err = stage("connectivity", [py, str(SCRIPTS / "connectivity.py"),
                                              str(project), "--out", str(topo)])
    log.append({"stage": "connectivity", "ok": ok, "detail": detail, "error": err})
    if not ok:
        print(json.dumps({"ok": False, "stage": "connectivity", "error": err},
                         ensure_ascii=False), file=sys.stderr)
        return 2

    infer_cmd = [py, str(SCRIPTS / "infer.py"), "--facts", str(facts),
                 "--topology", str(topo)]
    if args.library and Path(args.library).exists():
        infer_cmd += ["--library", str(args.library)]
    if args.profile and Path(args.profile).exists():
        # Net voltages are injected at infer time, before questions are
        # generated -- otherwise the question is created and cannot be
        # retracted later. Part properties are applied at audit time below.
        infer_cmd += ["--profile", str(args.profile)]
    infer_cmd += ["--out", str(inferred)]
    ok, detail, err = stage("infer", infer_cmd)
    log.append({"stage": "infer", "ok": ok, "detail": detail, "error": err})
    if not ok:
        print(json.dumps({"ok": False, "stage": "infer", "error": err},
                         ensure_ascii=False), file=sys.stderr)
        return 2

    # Optional cross-board profile -> a declared fragment scoped to this board.
    # Never writes into the project; the fragment lives in the output folder.
    # An explicit --declared is overlaid on top, so a human answer always wins.
    declared_for_audit = None
    if args.profile and Path(args.profile).exists():
        from profile_reuse import build_profile_declaration, merge_declared
        fd = json.loads(facts.read_text(encoding="utf-8"))
        inf = json.loads(inferred.read_text(encoding="utf-8"))
        prof = json.loads(Path(args.profile).read_text(encoding="utf-8"))
        fragment = build_profile_declaration(prof, fd, inf)
        if args.declared and Path(args.declared).exists():
            frag_path = out_dir / "profile_declared.json"
            merged = merge_declared(
                fragment, json.loads(Path(args.declared).read_text(encoding="utf-8")))
            frag_path.write_text(json.dumps(merged, ensure_ascii=False, indent=2),
                                 encoding="utf-8")
            declared_for_audit = frag_path
        else:
            declared_for_audit = out_dir / "profile_declared.json"
            declared_for_audit.write_text(
                json.dumps(fragment, ensure_ascii=False, indent=2), encoding="utf-8")
        log.append({"stage": "profile", "ok": True,
                    "detail": json.dumps({"filled": sum(1 for t in fragment.get("trace", [])
                                                        if t.get("action") == "filled"),
                                          "conflicts": sum(1 for t in fragment.get("trace", [])
                                                           if t.get("action") == "conflict_ignored"),
                                          "trace": fragment.get("trace", [])},
                                         ensure_ascii=False), "error": ""})

    audit_cmd = [py, str(SCRIPTS / "audit.py"), "--facts", str(facts),
                 "--inferred", str(inferred), "--topology", str(topo)]
    auto_assumptions: dict[str, Any] | None = None
    # An explicit --declared (or a profile fragment) is the HUMAN's answer.
    # It always wins over the conservative defaults: the auto declaration
    # exists to unblock an unattended run, never to overrule a person.
    explicit_declared = None
    if declared_for_audit and Path(declared_for_audit).exists():
        explicit_declared = declared_for_audit
    elif args.declared and Path(args.declared).exists():
        explicit_declared = Path(args.declared)
    if args.auto and explicit_declared is None:
        # Unattended mode: run the audit against a declaration that fills
        # what the tool derived and BOUNDS what it can only bound. This
        # happens BEFORE the audit so the numbers in the report already
        # reflect the declared values -- the report is not post-processed.
        from auto_mode import conservative_declaration
        _inf_for_auto = json.loads(inferred.read_text(encoding="utf-8"))
        auto_assumptions = conservative_declaration(_inf_for_auto)
        auto_decl_path = out_dir / "auto_declared.json"
        auto_decl_path.write_text(
            json.dumps(auto_assumptions, ensure_ascii=False, indent=2),
            encoding="utf-8")
        explicit_declared = auto_decl_path
    if explicit_declared is not None:
        audit_cmd += ["--declared", str(explicit_declared)]
    if args.rules:
        audit_cmd += ["--rules", str(args.rules)]
    audit_cmd += ["--out", str(report)]
    ok, detail, err = stage("audit", audit_cmd)
    log.append({"stage": "audit", "ok": ok, "detail": detail, "error": err})
    if not ok:
        print(json.dumps({"ok": False, "stage": "audit", "error": err},
                         ensure_ascii=False), file=sys.stderr)
        return 2

    rep = json.loads(report.read_text(encoding="utf-8"))
    inf = json.loads(inferred.read_text(encoding="utf-8"))
    top = json.loads(topo.read_text(encoding="utf-8"))

    declared_draft = None
    if args.emit_declared or args.auto:
        # Zero-effort hand-off: the user edits only what the tool could not
        # derive, then re-runs with --declared pointing at this very file.
        # Unattended mode always writes the draft too -- it is the record of
        # what the run assumed, and the file a human edits later.
        from emit_declared import build_declared
        draft = build_declared(inf)
        if args.auto:
            draft["_auto"] = True
            draft["_assumption_note"] = (
                "本文件由 --auto 自动预填：工具能推导的已填，"
                "按最不利条件保守估算的已标注，设计真值仍为空。")
        draft_path = Path(args.emit_declared) if args.emit_declared else (
            out_dir / "declared_draft.json")
        draft_path.write_text(json.dumps(draft, ensure_ascii=False, indent=2),
                              encoding="utf-8")
        declared_draft = str(draft_path)

    html_path = None
    if args.html or args.html_out or args.auto:
        html_path = Path(args.html_out) if args.html_out else (out_dir / "report.html")
        title = args.title or f"eda-preflight 审查报告 · {project.name}"
        ok, detail, err = stage("report_html",
                                [py, str(SCRIPTS / "report_html.py"),
                                 "--facts", str(facts), "--report", str(report),
                                 "--inferred", str(inferred), "--topology", str(topo),
                                 "--out", str(html_path), "--title", title])
        log.append({"stage": "report_html", "ok": ok, "detail": detail, "error": err})
        if not ok:
            html_path = None

    fixes_path = None
    fix_result = None
    if args.fix:
        fixes_path = out_dir / "fixes.json"
        fixes_md = out_dir / "fixes.md"
        fix_cmd = [py, str(SCRIPTS / "fix.py"), "--report", str(report),
                   "--facts", str(facts), "--inferred", str(inferred),
                   "--out", str(fixes_path), "--md", str(fixes_md)]
        if args.declared and Path(args.declared).exists():
            fix_cmd += ["--declared", str(args.declared)]
        if args.rules:
            fix_cmd += ["--rules", str(args.rules)]
        if args.apply:
            fix_cmd += ["--apply"]
        ok, detail, err = stage("fix", fix_cmd)
        log.append({"stage": "fix", "ok": ok, "detail": detail, "error": err})
        if ok:
            try:
                fix_result = json.loads(fixes_path.read_text(encoding="utf-8"))
            except (OSError, ValueError):
                fix_result = None
            if args.apply and fix_result:
                # re-render the HTML so it shows the post-fix state too
                after_path = out_dir / "report_after_fix.html"
                ok2, detail2, err2 = stage("report_html(after fix)",
                                           [py, str(SCRIPTS / "report_html.py"),
                                            "--facts", str(facts), "--report", str(report),
                                            "--inferred", str(inferred),
                                            "--topology", str(topo),
                                            "--out", str(after_path),
                                            "--title", (args.title or
                                                        f"eda-preflight 审查报告 · {project.name}")
                                            + "（改参数后复验）"])
                log.append({"stage": "report_html_after_fix", "ok": ok2,
                            "detail": detail2, "error": err2})

    payload = {
        "ok": True,
        "tool": toolmeta.tool_block(ROOT),
        "project": str(project),
        "source_archive": str(source_archive) if source_archive else None,
        "out_dir": str(out_dir),
        "input": input_digest,
        "findings": rep.get("summary", {}),
        "rules_hit": (rep.get("coverage") or {}).get("rules_hit", []),
        "rules_automatically_evaluable": (rep.get("coverage") or {}).get(
            "rules_automatically_evaluable", []),
        "questions": len(rep.get("questions") or []),
        "observations": len(rep.get("observations") or []),
        "declared_draft": declared_draft,
        "nets_rebuilt": len(top.get("nets") or {}),
        "pin_contacts": len(top.get("pin_contacts") or []),
        "components": len(top.get("components") or []),
        "html": str(html_path) if html_path else None,
        "fixes": ({"file": str(fixes_path),
                   "count": len(fix_result.get("fixes") or []) if fix_result else 0,
                   "before": fix_result.get("before") if fix_result else None,
                   "after": fix_result.get("after") if fix_result else None,
                   "board_edits_needed": fix_result.get("board_edits_needed")
                   if fix_result else None} if fixes_path else None),
        "log": log,
    }
    # stdout carries the JSON for machines; the answer goes to stderr so
    # the two never interleave in a captured stream.
    #
    # --answer is the HUMAN mode, and it must not mix the two. An Agent
    # that captures stdout gets one clean block of Chinese prose, not JSON
    # followed by prose -- interleaved formats in one stream are how a
    # reply ends up quoting raw field names at the user. So with --answer
    # the JSON moves to stderr and stdout carries only the answer.
    if args.answer:
        print(json.dumps(payload, ensure_ascii=False, indent=2),
              file=sys.stderr)
        _print_answer(rep, out_dir, html_path, out_reason)
    elif args.auto:
        # Unattended mode: stdout carries ONE block of plain Chinese and
        # nothing else. No JSON (an Agent must not have to parse it), no
        # question list (there is nobody to answer them), no raw field
        # names. The JSON payload moves to stderr, exactly as in --answer.
        print(json.dumps(payload, ensure_ascii=False, indent=2),
              file=sys.stderr)
        from auto_mode import auto_summary
        summary_text = auto_summary(rep, inf,
                                    str(html_path) if html_path else None,
                                    auto_assumptions)
        if out_reason and out_reason != "默认（当前目录下）":
            summary_text += (f"\n产物目录：{out_dir}\n"
                             f"（{out_reason}）\n")
        print(summary_text)
    else:
        print(json.dumps(payload, ensure_ascii=False, indent=2))
        _print_human_summary(payload, rep, out_dir, html_path, fixes_path,
                             input_digest, out_reason)
    # CI gate by severity: --fail-on never/critical/high/any. Questions and
    # coverage gaps never fail a build -- they are input for a human, not a
    # broken board. Default stays 'any finding -> 1' for backwards behaviour.
    if args.fail_on == "never":
        return 0
    total = (rep.get("summary") or {}).get("total") or 0
    if not total:
        return 0
    if args.fail_on == "any":
        return 1
    sevs = {str(f.get("severity") or "").lower() for f in (rep.get("findings") or [])}
    if args.fail_on == "high":
        return 1 if sevs & {"critical", "high"} else 0
    return 1 if "critical" in sevs else 0


def _print_human_summary(payload: dict[str, Any], rep: dict[str, Any],
                          out_dir: Path, html_path: Path | None,
                          fixes_path: Path | None, inp: dict[str, Any],
                          out_reason: str = "") -> None:
    """The part a human actually reads.

    stdout stays machine-readable JSON; this goes to stderr so that whoever ran
    the command sees, without scrolling, what was judged, where the report is,
    and that the fingerprint of the input is on the record.
    """
    verdict = rep.get("verdict") or {}
    state = verdict.get("state")
    total = (rep.get("summary") or {}).get("total") or 0
    if state == "findings":
        head = f"发现 {total} 条风险"
    elif state == "clear":
        head = "九条规则全部评估过且未命中（clear）"
    else:
        head = f"证据不足，未判定（indeterminate，{total} 条 finding）——不是「没问题」"
    auto = (rep.get("coverage") or {}).get("rules_automatically_evaluable") or []
    questions = len(rep.get("questions") or [])
    sha = (inp or {}).get("sha256")
    lines = [
        "",
        "─" * 68,
        f"审查完成：{head}",
        f"  可评估规则  {len(auto)}/9"
        + (f"（{' '.join(auto)}）" if auto else ""),
        f"  待确认问题  {questions}",
        f"  报告(HTML)  {html_path}" if html_path else "  报告(HTML)  未生成（加 --html）",
        f"  改版清单    {fixes_path}" if fixes_path else "  改版清单    未生成（加 --fix）",
        f"  输入指纹    sha256:{sha[:16]}…（{(inp or {}).get('bytes', 0)} 字节）"
        if sha else "  输入指纹    未计算",
        f"  工具版本    {payload.get('tool', {}).get('version')} · "
        f"规则集 {payload.get('tool', {}).get('rules_version')}",
        f"  产物目录    {out_dir}" + (f"（{out_reason}）"
                                     if out_reason and out_reason != "默认（当前目录下）"
                                     else ""),
        "─" * 68,
        "",
    ]
    print("\n".join(lines), file=sys.stderr)


def _print_answer(rep: dict[str, Any], out_dir: Path,
                  html_path: Path | None,
                  out_reason: str = "") -> None:
    """The reply an Agent can read out verbatim -- no JSON, no jargon.

    This exists because the Skill's real user is a person who asked
    "检查这块板" and expects a sentence, not a report object. An Agent that
    has to summarise a 40-field JSON itself will paraphrase, drop severity
    and invent emphasis. So the tool writes the sentence itself, from the
    same numbers the JSON carries, and the Agent only has to relay it.

    Three parts, in the order the reader cares about:
      1. what was found (or, honestly, that nothing could be concluded yet)
      2. the few questions worth asking back -- batched, so the count is
         the number of ANSWERS needed, not the number of components
      3. where the full report is
    """
    findings = rep.get("findings") or []
    verdict = rep.get("verdict") or {}
    state = verdict.get("state")
    cov = rep.get("coverage") or {}
    obs = rep.get("observations") or []

    lines: list[str] = []
    if findings:
        crit = sum(1 for f in findings if f.get("severity") == "critical")
        high = sum(1 for f in findings if f.get("severity") == "high")
        head = (f"这块板查出 {len(findings)} 条需要处理的问题"
                + (f"（其中 {crit} 条严重、{high} 条高优先级）"
                   if (crit or high) else "") + "：")
        lines.append(head)
        for f in findings[:8]:
            refs = [c.get("ref") for c in (f.get("verified_components") or [])
                    if c.get("ref")]
            ref_txt = ("、".join(refs[:6]) + ("…" if len(refs) > 6 else "")
                       ) if refs else "—"
            lines.append(f"  · [{f.get('severity') or '—'}] {f.get('title') or ''}"
                         f"（{ref_txt}）")
            # Say how the part's type was established when it was weak. A
            # role known only from the designator prefix ("C12" -> cap) is a
            # convention, and the reader is entitled to know that before
            # acting on the line.
            weak = [c.get("ref") for c in (f.get("verified_components") or [])
                    if (c.get("role_evidence") or {}).get("strength") == "weak"]
            if weak:
                lines.append(f"    注意：{', '.join(weak[:6])} 的器件类型"
                             f"仅按位号前缀推定，结论请人工复核")
            if f.get("suggestion"):
                lines.append(f"    改法：{f['suggestion']}")
        if len(findings) > 8:
            lines.append(f"  · 另有 {len(findings) - 8} 条，详见报告")
    elif state == "clear":
        lines.append("这块板的 9 条规则全部评估过，没有命中任何一条。")
    else:
        lines.append("这块板现在还下不了「没问题」的结论——证据不够。")

    if obs:
        lines.append(f"另外算出 {len(obs)} 条物理事实（标称 → 偏压后有效容值这类账），"
                     "在报告里可以直接看数。")

    # The batched question plan is what the user should actually be asked.
    try:
        from askplan import board_level_plan
        plan = board_level_plan(rep)
        entries = plan.get("batched") or []
        notes = plan.get("notes") or []
        if entries:
            lines.append("")
            lines.append(f"要继续，需要你回答 {len(entries)} 个问题"
                         f"（原本是 {plan.get('original_total', 0)} 条逐个器件的"
                         f"提问，已按同类合并；"
                         f"另有 {len(notes)} 条不影响结论，只留在报告里不问）：")
            for e in entries:
                lines.append(f"  {e.get('question')}")
        elif notes:
            lines.append("")
            lines.append(f"不用你回答任何问题——剩下的 {len(notes)} 条都属于"
                         f"「不影响结论」那类，报告里能直接看。")
    except Exception as exc:  # noqa: BLE001 - never let the summary break the run
        lines.append(f"（提问计划生成失败：{exc}）")

    if html_path:
        lines.append("")
        lines.append(f"完整报告：{html_path}")
    if out_reason and out_reason != "默认（当前目录下）":
        lines.append("")
        lines.append(f"产物目录：{out_dir}（{out_reason}）")
    lines.append("")
    lines.append("说明：本审查不替代 ERC/DRC，仍需在嘉立创EDA里跑一遍 DRC。")
    # stdout on purpose: with --answer this function owns stdout, and the
    # JSON has already been moved to stderr by the caller.
    print("\n".join(lines), file=sys.stdout)


if __name__ == "__main__":
    if sys.version_info < MIN_PYTHON:
        print(
            f"eda-preflight needs Python {MIN_PYTHON[0]}.{MIN_PYTHON[1]}+; this "
            f"interpreter is {sys.version.split()[0]} ({sys.executable}). "
            "Install a newer Python from https://www.python.org/downloads/ and retry. "
            "Nothing was audited in this run.",
            file=sys.stderr,
        )
        raise SystemExit(2)
    raise SystemExit(main())
