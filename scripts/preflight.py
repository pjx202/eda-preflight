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

ROOT = Path(__file__).resolve().parent.parent
SCRIPTS = ROOT / "scripts"

# The one environment fact this tool cannot take for granted. A Skill is only a
# manual: the scripts are run by whatever interpreter the host happens to have.
MIN_PYTHON = (3, 10)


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
    ap.add_argument("--library", help="optional library.json from library_lookup.py")
    ap.add_argument("--html", action="store_true", help="also render the HTML report")
    ap.add_argument("--html-out", default=None)
    ap.add_argument("--title", default=None)
    ap.add_argument("--fix", action="store_true",
                    help="also write the executable change list (fixes.json / fixes.md)")
    ap.add_argument("--apply", action="store_true",
                    help="apply the parameter-level fixes and re-audit (needs --fix)")
    ap.add_argument("--quiet", action="store_true")
    args = ap.parse_args()

    if args.self_check:
        return self_check()
    if not args.project:
        ap.error("a project path is required (or pass --self-check to test the environment)")

    given = Path(args.project).resolve()
    if not given.exists():
        print(json.dumps({"ok": False, "error": f"project not found: {given}"},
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
        default_out = Path.cwd() / f"{given.stem}_preflight"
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
        default_out = Path.cwd() / f"{given.name}_preflight"

    out_dir = Path(args.out).resolve() if args.out else default_out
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
    infer_cmd += ["--out", str(inferred)]
    ok, detail, err = stage("infer", infer_cmd)
    log.append({"stage": "infer", "ok": ok, "detail": detail, "error": err})
    if not ok:
        print(json.dumps({"ok": False, "stage": "infer", "error": err},
                         ensure_ascii=False), file=sys.stderr)
        return 2

    audit_cmd = [py, str(SCRIPTS / "audit.py"), "--facts", str(facts),
                 "--inferred", str(inferred), "--topology", str(topo)]
    if args.declared and Path(args.declared).exists():
        audit_cmd += ["--declared", str(args.declared)]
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

    html_path = None
    if args.html or args.html_out:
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
        "project": str(project),
        "source_archive": str(source_archive) if source_archive else None,
        "out_dir": str(out_dir),
        "findings": rep.get("summary", {}),
        "rules_hit": (rep.get("coverage") or {}).get("rules_hit", []),
        "rules_automatically_evaluable": (rep.get("coverage") or {}).get(
            "rules_automatically_evaluable", []),
        "questions": len(rep.get("questions") or []),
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
    print(json.dumps(payload, ensure_ascii=False, indent=2))
    return 1 if (rep.get("summary") or {}).get("total") else 0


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
