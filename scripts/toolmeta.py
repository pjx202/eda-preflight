#!/usr/bin/env python3
"""Identity and provenance of the tool itself.

A report that says "eda-preflight" and nothing else cannot answer the question
an auditor asks three months later: which build judged this board, and which
bytes of the project were judged? Everything here exists so that the answer
lives in the report file alone -- no log, no source tree, no memory.

The same rule that governs the rules applies to the tool: when something
cannot be determined (no git checkout -> no commit hash), it is reported as
unknown rather than filled in with a plausible-looking value.
"""
from __future__ import annotations

import hashlib
import subprocess
from pathlib import Path
from typing import Any

TOOL_NAME = "eda-preflight"
TOOL_VERSION = "0.7.0"

# The oldest interpreter this tool is willing to run on. Named in one place so
# the docs, the guard and the self-check can never disagree.
MIN_PYTHON = (3, 10)

# The version of the RULE SET, not of the code. It changes whenever a threshold
# or a retention table changes, because two reports with the same code but
# different rule sets are not comparable -- and the report has to say which.
RULES_VERSION = "2026-12-09"

DISCLAIMER = (
    "本报告为设计辅助检查结果，不构成设计放行依据；不替代 ERC/DRC、可靠性验证与安规认证。"
    "规则阈值与依据见 references/rules.md；未评估项不等于通过。"
    "使用方对最终设计负责。"
)

DISCLAIMER_EN = (
    "Design-assistance output only. Not a release gate, not a substitute for "
    "ERC/DRC, reliability validation or safety certification. Unevaluated is "
    "not passed. The user owns the final design."
)


def git_commit(root: Path) -> str | None:
    """Short commit hash of the checkout this ran from, or None."""
    if not (root / ".git").exists():
        return None
    try:
        out = subprocess.run(["git", "-C", str(root), "rev-parse", "--short=12", "HEAD"],
                             capture_output=True, text=True, encoding="utf-8",
                             errors="replace", timeout=10)
    except (OSError, subprocess.SubprocessError):
        return None
    return (out.stdout or "").strip() or None


def tool_block(root: Path) -> dict[str, Any]:
    """The `tool` block every report carries."""
    commit = git_commit(root)
    return {
        "name": TOOL_NAME,
        "version": TOOL_VERSION,
        "rules_version": RULES_VERSION,
        "commit": commit,
        "commit_note": ("构建该报告的提交号" if commit
                        else "非 git 检出（发布包），无法给出提交号"),
    }


def _sha256_file(p: Path) -> str:
    h = hashlib.sha256()
    with p.open("rb") as fh:
        for chunk in iter(lambda: fh.read(1 << 20), b""):
            h.update(chunk)
    return h.hexdigest()


def digest_input(path: Path) -> dict[str, Any]:
    """Hash exactly the bytes the user handed over.

    For an archive this is the archive itself -- same bytes, same hash, the one
    an auditor can compare against the file in their own vault. A project
    folder has no single byte string to point at, so it gets a manifest hash
    over every file (relative path, size, content hash), which changes if any
    file changes.
    """
    try:
        if path.is_file():
            return {"kind": "archive" if path.suffix.lower() == ".epro2" else "file",
                    "name": path.name, "bytes": path.stat().st_size,
                    "sha256": _sha256_file(path), "files": 1,
                    "hash_basis": "文件内容的 SHA-256"}
        if not path.is_dir():
            return {"kind": "unknown", "name": path.name, "bytes": 0, "sha256": None,
                    "files": 0, "hash_basis": "路径不存在，未计算哈希"}
        lines: list[str] = []
        total = 0
        for p in sorted(path.rglob("*")):
            if not p.is_file():
                continue
            rel = p.relative_to(path).as_posix()
            size = p.stat().st_size
            total += size
            lines.append(f"{rel}\t{size}\t{_sha256_file(p)}")
        manifest = hashlib.sha256("\n".join(lines).encode("utf-8")).hexdigest()
        return {"kind": "project", "name": path.name, "bytes": total, "sha256": manifest,
                "files": len(lines),
                "hash_basis": "清单哈希：按相对路径排序的 (相对路径, 字节数, 文件 SHA-256) 列表"}
    except OSError as exc:
        return {"kind": "unknown", "name": path.name, "bytes": 0, "sha256": None,
                "files": 0, "hash_basis": f"读取失败，未计算哈希：{exc}"}
