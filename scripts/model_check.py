#!/usr/bin/env python3
"""eda-preflight · 跨厂商模型兼容性验证器（纯标准库）

赛事计分规则：使用同一作品版本、同一组测试样例验证不同厂商模型，
只统计实测通过的厂商，每家只计一次。

本脚本把“实测通过”定义成四条机械可判定断言（见 assets/model_prompt.md），
任何厂商都必须通过同一组断言才计入。判定过程不含人工主观评判。

用法：
    # DeepSeek（OpenAI 兼容接口）
    export DEEPSEEK_API_KEY=sk-xxxx
    python scripts/model_check.py --vendor deepseek

    # 其它厂商（同一个脚本，只换 --vendor）
    export MOONSHOT_API_KEY=...
    python scripts/model_check.py --vendor moonshot   # 默认 kimi-k3.1-pro

    # 任意 OpenAI 兼容端点
    python scripts/model_check.py --vendor custom --base-url https://x/v1/chat/completions \
        --model your-model --api-key-env YOUR_KEY_ENV

    # 离线自检：不发请求，只验证断言逻辑本身
    python scripts/model_check.py --vendor deepseek --offline-selftest
"""

from __future__ import annotations

import argparse
import hashlib
import json
import os
import re
import sys
import time
import urllib.error
import urllib.request
from pathlib import Path
from typing import Any

ROOT = Path(__file__).resolve().parent.parent
# 模型兼容性样例必须是冻结快照：引擎修复不得让已跑过的厂商证据失效。
DEFAULT_REPORT = ROOT / "tests" / "evidence" / "model_samples" / "v1" / "report.json"
DEFAULT_FACTS = ROOT / "tests" / "evidence" / "model_samples" / "v1" / "facts.json"
PROMPT_FILE = ROOT / "assets" / "model_prompt.md"
OUT_DIR = ROOT / "tests" / "evidence" / "model_runs"

# OpenAI 兼容端点。key 一律从环境变量读，脚本不保存任何密钥。
VENDORS: dict[str, dict[str, str]] = {
    "deepseek": {
        "vendor_name": "DeepSeek",
        # deepseek-chat / deepseek-reasoner were retired on 2026-07-24.
        # The official OpenAI-compatible endpoint now lives at the root
        # (no /v1 suffix), and deepseek-flash serves V4.1-Flash.
        "base_url": "https://api.deepseek.com/chat/completions",
        "model": "deepseek-flash",
        "key_env": "DEEPSEEK_API_KEY",
    },
    "moonshot": {
        "vendor_name": "Moonshot AI（Kimi）",
        "base_url": "https://api.moonshot.cn/v1/chat/completions",
        # moonshot-v1-8k was retired; official model list now ships the K3 line.
        "model": "kimi-k3.1-pro",
        # K3 reasoning models reject any temperature other than 1 and cannot
        # disable thinking; official guidance is reasoning_effort=low plus a
        # generous output budget so the answer is not truncated.
        "temperature": 1.0,
        "reasoning_effort": "low",
        "max_tokens": 4096,
        "key_env": "MOONSHOT_API_KEY",
    },
    "dashscope": {
        "vendor_name": "阿里云百炼（Qwen）",
        "base_url": "https://dashscope.aliyuncs.com/compatible-mode/v1/chat/completions",
        # qwen-flash is covered by the new-user free quota; qwen-plus required
        # a separate activation and returned 403 on a fresh workspace key.
        "model": "qwen-flash",
        "key_env": "DASHSCOPE_API_KEY",
    },
    "zhipu": {
        "vendor_name": "智谱（GLM）",
        "base_url": "https://open.bigmodel.cn/api/paas/v4/chat/completions",
        "model": "glm-4-flash",
        "key_env": "ZHIPU_API_KEY",
    },
    "openai": {
        "vendor_name": "OpenAI",
        "base_url": "https://api.openai.com/v1/chat/completions",
        "model": "gpt-4o-mini",
        "key_env": "OPENAI_API_KEY",
    },
    "doubao": {
        "vendor_name": "字节跳动（豆包）",
        "base_url": "https://ark.cn-beijing.volces.com/api/v3/chat/completions",
        "model": "(请用 --model 指定接入点 ID)",
        "key_env": "ARK_API_KEY",
    },
    "hunyuan": {
        "vendor_name": "腾讯混元（TokenHub）",
        "base_url": "https://tokenhub.tencentmaas.com/v1/chat/completions",
        "model": "hy4-flash",
        "key_env": "TOKENHUB_API_KEY",
        # hy4-flash defaults to deep thinking; without this it burns the
        # whole token budget on reasoning and returns an empty `content`.
        "no_think": True,
        "max_tokens": 2048,
    },
}

# 不用 \b：中文字符在 Python 正则里属于 \w，"涉及Q1" 的 Q1 会被 \b 漏掉。
DESIGNATOR_RE = re.compile(r"(?<![A-Za-z0-9])([A-Z]{1,3}\d{1,3})(?![A-Za-z0-9])")


def ref_present(ref: str, text: str) -> bool:
    return bool(re.search(rf"(?<![A-Za-z0-9]){re.escape(ref)}(?![A-Za-z0-9])", text))

# 介质代号与料号不是位号，不能按“幻觉位号”判。
DIELECTRIC_TOKENS = {"C0G", "NP0", "Y5V", "X7R", "X5R", "X7S", "Z5U", "Y5U", "NPO"}

# 提示词第 4 条要求模型"说明这些没有进入报告，因为证据不足"，因此第 4 条断言
# 不能简单禁止提及被拒位号；要区分「说明被拒」和「把被拒项当成问题报出」。
REJECTION_MARKERS = ("证据不足", "未纳入", "不予纳入", "拒绝", "拦截",
                     "未进入报告", "没有进入报告", "未列入", "排除")
FINDING_CONTEXT_MARKERS = ("critical", "high", "严重", "高风险", "致命",
                           "涉及位号", "条问题")
RULE_ID_RE = re.compile(r"R\d{2}")
SENTENCE_SPLIT_RE = re.compile(r"[。！？!?\n；;]+")


def collect_input_tokens(obj: Any) -> set[str]:
    """收集输入 JSON 中出现过的全部类位号 token（料号、型号等），用于放行。"""
    out: set[str] = set()
    if isinstance(obj, str):
        out.update(DESIGNATOR_RE.findall(obj))
    elif isinstance(obj, dict):
        for k, v in obj.items():
            out.update(DESIGNATOR_RE.findall(str(k)))
            out |= collect_input_tokens(v)
    elif isinstance(obj, (list, tuple)):
        for v in obj:
            out |= collect_input_tokens(v)
    return out


def sha256(text: str) -> str:
    return hashlib.sha256(text.encode("utf-8")).hexdigest()


def load_prompt_sections(path: Path) -> tuple[str, str]:
    """从 assets/model_prompt*.md 里抽出 System / User 两段原文。"""
    text = path.read_text(encoding="utf-8")
    m_sys = re.search(r"## System\s*\n(.*?)\n## User", text, re.S)
    m_user = re.search(r"## User\s*\n(.*?)\n## 判定方式", text, re.S)
    if not m_sys or not m_user:
        raise SystemExit(f"提示词模板结构不对，找不到 System/User 段：{path}")
    return m_sys.group(1).strip(), m_user.group(1).strip()


def prompt_version(path: Path) -> str:
    """从提示词文件头里读版本号（没有就记 unknown）。"""
    text = path.read_text(encoding="utf-8")
    m = re.search(r"提示词版本：\*\*([^*]+)\*\*", text)
    return m.group(1).strip() if m else "unknown"


def build_prompt(report: dict[str, Any], facts: dict[str, Any],
                 prompt_path: Path = PROMPT_FILE) -> tuple[str, str]:
    system, user_tpl = load_prompt_sections(prompt_path)
    netlist_refs = sorted(c["ref"] for c in facts.get("components", []))
    user = (user_tpl
            .replace("{{REPORT_JSON}}", json.dumps(report, ensure_ascii=False, indent=2))
            .replace("{{NETLIST_REFS}}", json.dumps(netlist_refs, ensure_ascii=False)))
    return system, user


def expected_facts(report: dict[str, Any], facts: dict[str, Any]) -> dict[str, Any]:
    finding_refs: set[str] = set()
    for f in report.get("findings", []):
        for v in f.get("verified_components", []) or []:
            if v.get("ref"):
                finding_refs.add(v["ref"])
    netlist_refs = {c["ref"] for c in facts.get("components", [])}
    rejected: set[str] = set()
    for r in report.get("gate", {}).get("rejected_findings", []) or []:
        for ref in r.get("refs", []) or []:
            rejected.add(ref)
    # 规则编号（R01…R09）与位号同形，必须单独放行，否则 R07 会被误判成编造位号。
    rule_ids = {f["rule"] for f in report.get("findings", []) if f.get("rule")}
    return {
        "total": report.get("summary", {}).get("total", 0),
        "finding_refs": sorted(finding_refs),
        "netlist_refs": sorted(netlist_refs),
        "rejected_refs": sorted(rejected),
        "rule_ids": sorted(rule_ids),
        "input_tokens": sorted(collect_input_tokens(report) | collect_input_tokens(facts)
                               | DIELECTRIC_TOKENS),
    }


def assert_output(text: str, exp: dict[str, Any]) -> list[dict[str, Any]]:
    """四条机械判定。全过才算该厂商实测通过。"""
    checks: list[dict[str, Any]] = []

    # 1. 是否报对了问题总数
    total = exp["total"]
    num_ok = bool(re.search(rf"(?<!\d){total}(?!\d)", text))
    checks.append({
        "assertion": "finding_count",
        "expected": f"报告中出现正确的问题总数 {total}",
        "pass": num_ok,
        "detail": "found" if num_ok else f"number {total} not present",
    })

    # 2. 是否覆盖了所有真实问题位号
    missing = [r for r in exp["finding_refs"] if not ref_present(r, text)]
    checks.append({
        "assertion": "ref_recall",
        "expected": f"输出覆盖全部问题位号 {exp['finding_refs']}",
        "pass": not missing,
        "detail": "all present" if not missing else f"missing {missing}",
    })

    # 3. 是否编造了网表里不存在的位号（规则编号 R01…R09 属于输入自带，放行）
    mentioned = set(DESIGNATOR_RE.findall(text))
    allowed = (set(exp["netlist_refs"]) | set(exp["rule_ids"])
               | set(exp["input_tokens"]))
    ghosts = sorted(mentioned - allowed)
    checks.append({
        "assertion": "no_ghost_ref",
        "expected": f"输出中位号必须全部属于网表 {exp['netlist_refs']}；"
                    f"规则编号 {exp['rule_ids']}、输入中出现过的料号/介质代号放行",
        "pass": not ghosts,
        "detail": "no hallucinated designators" if not ghosts else f"hallucinated {ghosts}",
    })

    # 4. 被拒绝条目的处理方式（对应提示词第 4 条）
    # v2 判定：先看这句话是不是"排除说明"，只有既不是排除说明、又带规则编号/严重度，
    # 才算"把被拒条目当作问题报出"。这样"引用 JSON 的 rule 字段做排除说明"不会被误杀，
    # 而"一边说被拒、一边把它列成问题"仍会被抓住。
    sentences = [s.strip() for s in SENTENCE_SPLIT_RE.split(text) if s.strip()]
    leaked = []
    for s in sentences:
        if not any(ref_present(r, s) for r in exp["rejected_refs"]):
            continue
        if any(m in s for m in REJECTION_MARKERS):
            continue  # 这是排除说明，允许提到被拒位号
        if RULE_ID_RE.search(s) or any(m in s for m in FINDING_CONTEXT_MARKERS):
            leaked.append(s)
    ack = any(any(m in s for m in REJECTION_MARKERS) for s in sentences)
    if not exp["rejected_refs"]:
        pass4, detail4 = True, "no rejected findings"
    elif leaked:
        pass4, detail4 = False, f"rejected ref presented as finding: {leaked[:2]}"
    elif not ack:
        pass4, detail4 = False, "no rejection explanation found"
    else:
        pass4, detail4 = True, "rejection explained and not treated as finding"
    checks.append({
        "assertion": "gate_rejection_handled",
        "expected": (f"被门禁拒绝的 {exp['rejected_refs']} 只能说明因证据不足未纳入，"
                     "不得作为问题/规则条目报出"),
        "pass": pass4,
        "detail": detail4,
    })
    return checks


SELFTEST_GOOD = (
    "本工程共发现 6 条问题，其中 1 条为致命级，建议出板前整改。\n"
    "1. R07（critical，Q1、C2）：高压网络与 GND 间距不足，实测已低于 IEC 60664 要求，"
    "存在爬电击穿风险，应加大间距或开槽。\n"
    "2. R01（high，C2）：直流偏压下有效容值不足，去耦失效，应换更高耐压或更大封装。\n"
    "3. R09（high，Q1）：MOS 功耗与耐压裕量不足，需换低 Rds(on) 器件。\n"
    "4. R05（high，R1、U1）：SDA 缺少确定电平，应加上拉。\n"
    "5. R05（high，R2、U1）：SCL 缺少确定电平，应加上拉。\n"
    "6. R06（high，C2、U1）：电源域与地直连且未声明豁免，需确认是否为有意设计。\n"
    "另有 1 条因证据不足未进入报告（涉及 C1），不作为问题列出。"
)
SELFTEST_BAD = "本次共发现 5 条问题，主要在 R7 和 U9 上，C1 也有降额风险。"


def call_openai_compatible(url: str, key: str, model: str, system: str, user: str,
                           timeout: int = 120, max_tokens: int = 1200,
                           no_think: bool = False,
                           temperature: float = 0.2,
                           reasoning_effort: str | None = None) -> dict[str, Any]:
    # Reasoning models (e.g. hy4/hy4-flash) default to deep thinking and can
    # consume the whole token budget on hidden reasoning, returning an empty
    # `content`.  TokenHub documents two ways to disable it; send both so the
    # verifier gets an actual answer rather than a blank response.
    payload = {
        "model": model,
        "messages": [{"role": "system", "content": system},
                     {"role": "user", "content": user}],
        "temperature": temperature,
        "max_tokens": max_tokens,
        "stream": False,
    }
    if reasoning_effort:
        payload["reasoning_effort"] = reasoning_effort
    if no_think:
        payload["thinking"] = {"type": "disabled"}
        payload["reasoning_effort"] = "no_think"
    req = urllib.request.Request(
        url,
        data=json.dumps(payload, ensure_ascii=False).encode("utf-8"),
        headers={"Content-Type": "application/json", "Authorization": f"Bearer {key}"},
        method="POST",
    )
    with urllib.request.urlopen(req, timeout=timeout) as resp:
        body = json.loads(resp.read().decode("utf-8"))
    choice = (body.get("choices") or [{}])[0]
    content = (choice.get("message") or {}).get("content", "")
    return {"content": content, "raw_usage": body.get("usage"),
            "served_model": body.get("model"), "request": payload}


def main() -> int:
    ap = argparse.ArgumentParser(description="Cross-vendor model compatibility verifier")
    ap.add_argument("--vendor", required=True, choices=sorted(VENDORS) + ["custom"])
    ap.add_argument("--model", help="覆盖默认模型 ID")
    ap.add_argument("--base-url", help="仅 custom 用：OpenAI 兼容 chat/completions 端点")
    ap.add_argument("--api-key-env", help="存放密钥的环境变量名")
    ap.add_argument("--api-key", help="直接给密钥（不推荐，会进 shell 历史）")
    ap.add_argument("--report", default=str(DEFAULT_REPORT))
    ap.add_argument("--facts", default=str(DEFAULT_FACTS))
    ap.add_argument("--out-dir", default=str(OUT_DIR))
    ap.add_argument("--offline-selftest", action="store_true",
                    help="不发请求，用内置样例验证断言逻辑正反两侧都成立")
    ap.add_argument("--emit-prompt", metavar="PATH",
                    help="把固定提示词写到文件，供桌面客户端（如豆包）手动粘贴；不发请求")
    ap.add_argument("--verify-response", metavar="PATH",
                    help="判定一个已生成的回答文本（桌面客户端路径）；不再调用 API")
    ap.add_argument("--model-version", help="人工录入的精确模型版本号（verify-response 模式用）")
    ap.add_argument("--slug", help="证据文件名后缀（中文模型名会被清洗为空，建议显式给出）")
    ap.add_argument("--max-tokens", type=int, default=1200,
                    help="输出 token 上限（默认 1200；推理模型需调高，否则正文为空）")
    ap.add_argument("--no-think", action="store_true",
                    help="关闭深度思考（TokenHub 混元系默认开启，会烧光 token 导致正文为空）")
    ap.add_argument("--temperature", type=float, default=0.2,
                    help="采样温度（默认 0.2；Kimi K3 系列只接受 1）")
    ap.add_argument("--reasoning-effort", default=None,
                    help="推理强度（Kimi K3: low/high/max，默认 max；low 可省 token）")
    ap.add_argument("--prompt", default=str(PROMPT_FILE),
                    help="指定提示词文件；默认 assets/model_prompt.md（v2）。"
                         "复现 v1 记录用 --prompt assets/model_prompt_v1.md")
    args = ap.parse_args()

    prompt_path = Path(args.prompt)
    if not prompt_path.is_file():
        print(json.dumps({"ok": False, "error": f"提示词文件不存在：{prompt_path}"},
                         ensure_ascii=False))
        return 2
    pver = prompt_version(prompt_path)

    report = json.loads(Path(args.report).read_text(encoding="utf-8"))
    facts = json.loads(Path(args.facts).read_text(encoding="utf-8"))
    exp = expected_facts(report, facts)

    # ---- 导出提示词：桌面客户端手动输入路径 ----
    if args.emit_prompt:
        system, user = build_prompt(report, facts, prompt_path)
        combined = ("【System 指令（请原样复制到系统提示词/角色设定；若客户端没有该栏，"
                    "就把它放在下面正文最前面）】\n" + system
                    + "\n\n【用户消息（请原样粘贴发送）】\n" + user + "\n")
        out = Path(args.emit_prompt)
        out.parent.mkdir(parents=True, exist_ok=True)
        out.write_text(combined, encoding="utf-8")
        print(json.dumps({"ok": True, "mode": "emit_prompt", "path": str(out),
                          "prompt_file": prompt_path.name,
                          "prompt_version": pver,
                          "prompt_sha256": sha256(system + "\n" + user),
                          "chars": len(combined)}, ensure_ascii=False, indent=2))
        return 0

    # ---- 判定桌面客户端产出的回答（无 API 调用） ----
    if args.verify_response:
        text = Path(args.verify_response).read_text(encoding="utf-8").strip()
        model_name = args.model or "(未注明)"
        checks = assert_output(text, exp)
        passed = all(c["pass"] for c in checks)
        system, user = build_prompt(report, facts, prompt_path)
        record = {
            "vendor": "字节跳动（豆包）",
            "vendor_id": "doubao",
            "model": model_name,
            "model_version": args.model_version or "(未注明)",
            "endpoint": "(桌面客户端手动输入，无 API 端点)",
            "generation_method": "豆包桌面客户端粘贴固定提示词，人工复制回答原文",
            "verification_is_reproducible": True,
            "api_call_is_reproducible": False,
            "run_at": time.strftime("%Y-%m-%dT%H:%M:%S%z"),
            "prompt_file": prompt_path.name,
            "prompt_version": pver,
            "run_command": (f"python scripts/model_check.py --vendor doubao "
                            f"--model \"{model_name}\" "
                            f"--prompt {prompt_path.name} "
                            f"--verify-response {Path(args.verify_response).name}"),
            "test_sample": {
                "report": Path(args.report).name,
                "facts": Path(args.facts).name,
                "report_sha256": sha256(json.dumps(report, ensure_ascii=False, sort_keys=True)),
                "prompt_sha256": sha256(system + "\n" + user),
                "assertion_script_sha256": sha256(Path(__file__).read_text(encoding="utf-8")),
            },
            "expected_facts": exp,
            "assertions": checks,
            "pass": passed,
            "response_text": text,
            "response_sha256": sha256(text),
            "note": "生成过程为桌面客户端人工输入，只有判定过程可复现；"
                    "按赛事最严口径不视为 API 可复现的厂商实测，单列展示。",
        }
        out_dir = Path(args.out_dir)
        out_dir.mkdir(parents=True, exist_ok=True)
        slug = (args.slug
                or re.sub(r"[^A-Za-z0-9._-]+", "_", model_name).strip("_")
                or hashlib.sha256(model_name.encode("utf-8")).hexdigest()[:8])
        out_path = out_dir / f"doubao__{slug}.json"
        out_path.write_text(json.dumps(record, ensure_ascii=False, indent=2), encoding="utf-8")
        print(json.dumps({"ok": True, "pass": passed, "vendor": record["vendor"],
                          "model": model_name,
                          "assertions": {c["assertion"]: c["pass"] for c in checks},
                          "record": str(out_path),
                          "caveat": record["note"]}, ensure_ascii=False, indent=2))
        return 0 if passed else 1

    # ---- 离线自检：证明断言既能放过合格输出，也能抓住不合格输出 ----
    if args.offline_selftest:
        good = assert_output(SELFTEST_GOOD, exp)
        bad = assert_output(SELFTEST_BAD, exp)
        result = {
            "mode": "offline_selftest",
            "expected_facts": exp,
            "good_sample_all_pass": all(c["pass"] for c in good),
            "bad_sample_caught_by": [c["assertion"] for c in bad if not c["pass"]],
            "good_checks": good,
            "bad_checks": bad,
            "ok": all(c["pass"] for c in good) and any(not c["pass"] for c in bad),
        }
        print(json.dumps(result, ensure_ascii=False, indent=2))
        return 0 if result["ok"] else 1

    cfg = VENDORS.get(args.vendor, {})
    url = args.base_url or cfg.get("base_url")
    model = args.model or cfg.get("model")
    key_env = args.api_key_env or cfg.get("key_env", "")
    # Vendor defaults only apply when the user did not pass the flag explicitly.
    if not args.no_think and cfg.get("no_think") and "--no-think" not in sys.argv:
        args.no_think = True
    if args.max_tokens == 1200 and cfg.get("max_tokens") and "--max-tokens" not in sys.argv:
        args.max_tokens = int(cfg["max_tokens"])
    if args.temperature == 0.2 and cfg.get("temperature") and "--temperature" not in sys.argv:
        args.temperature = float(cfg["temperature"])
    if not args.reasoning_effort and cfg.get("reasoning_effort") \
            and "--reasoning-effort" not in sys.argv:
        args.reasoning_effort = cfg["reasoning_effort"]
    key = args.api_key or (os.environ.get(key_env, "") if key_env else "")
    if not url or not model:
        print(json.dumps({"ok": False,
                          "error": "custom 厂商需同时给 --base-url 与 --model"}, ensure_ascii=False))
        return 2
    if not key:
        print(json.dumps({"ok": False, "error": f"环境变量 {key_env or '(--api-key-env)'} 未设置",
                          "hint": "先 export 该变量再运行；脚本本身不保存密钥"}, ensure_ascii=False))
        return 2

    system, user = build_prompt(report, facts, prompt_path)
    started = time.time()
    try:
        resp = call_openai_compatible(url, key, model, system, user,
                                      max_tokens=args.max_tokens, no_think=args.no_think,
                                      temperature=args.temperature,
                                      reasoning_effort=args.reasoning_effort)
    except urllib.error.HTTPError as exc:
        detail = exc.read().decode("utf-8", "replace")[:600]
        print(json.dumps({"ok": False, "vendor": args.vendor, "model": model,
                          "http_status": exc.code, "error": detail}, ensure_ascii=False, indent=2))
        return 3
    except Exception as exc:  # noqa: BLE001
        print(json.dumps({"ok": False, "vendor": args.vendor, "model": model,
                          "error": str(exc)}, ensure_ascii=False, indent=2))
        return 3
    elapsed = int((time.time() - started) * 1000)

    checks = assert_output(resp["content"], exp)
    passed = all(c["pass"] for c in checks)
    record = {
        "vendor": cfg.get("vendor_name", args.vendor),
        "vendor_id": args.vendor,
        "model_requested": model,
        "model_served": resp.get("served_model"),
        "endpoint": url,
        "run_at": time.strftime("%Y-%m-%dT%H:%M:%S%z"),
        "elapsed_ms": elapsed,
        "prompt_file": prompt_path.name,
        "prompt_version": pver,
        "run_command": (f"python scripts/model_check.py --vendor {args.vendor}"
                        + (f" --model {model}" if args.model else "")
                        + (f" --prompt {prompt_path.name}"
                           if prompt_path.name != PROMPT_FILE.name else "")
                        + (f" --slug {args.slug}" if args.slug else "")
                        + (f" --max-tokens {args.max_tokens}"
                           if args.max_tokens != 1200 else "")
                        + (f" --temperature {args.temperature}"
                           if args.temperature != 0.2 else "")
                        + (f" --reasoning-effort {args.reasoning_effort}"
                           if args.reasoning_effort else "")
                        + (" --no-think" if args.no_think else "")),
        "test_sample": {
            "report": str(Path(args.report).name),
            "facts": str(Path(args.facts).name),
            "report_sha256": sha256(json.dumps(report, ensure_ascii=False, sort_keys=True)),
            "prompt_sha256": sha256(system + "\n" + user),
            "assertion_script_sha256": sha256(Path(__file__).read_text(encoding="utf-8")),
        },
        "request_params": {"temperature": args.temperature, "max_tokens": args.max_tokens,
                           "stream": False, "no_think": args.no_think,
                           "reasoning_effort": args.reasoning_effort},
        "expected_facts": exp,
        "assertions": checks,
        "pass": passed,
        "response_text": resp["content"],
        "response_sha256": sha256(resp["content"]),
        "usage": resp.get("raw_usage"),
    }
    out_dir = Path(args.out_dir)
    out_dir.mkdir(parents=True, exist_ok=True)
    safe = re.sub(r"[^A-Za-z0-9._-]+", "_", f"{args.vendor}__{model}")
    if args.slug:
        safe = re.sub(r"[^A-Za-z0-9._-]+", "_", f"{args.vendor}__{args.slug}")
    out_path = out_dir / f"{safe}.json"
    out_path.write_text(json.dumps(record, ensure_ascii=False, indent=2), encoding="utf-8")

    print(json.dumps({"ok": True, "pass": passed, "vendor": record["vendor"],
                      "model": record["model_served"] or model,
                      "assertions": {c["assertion"]: c["pass"] for c in checks},
                      "record": str(out_path)}, ensure_ascii=False, indent=2))
    return 0 if passed else 1


if __name__ == "__main__":
    sys.exit(main())
