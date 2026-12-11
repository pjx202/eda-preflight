#!/usr/bin/env python3
"""Render an audit report as ONE self-contained HTML file.

WHY
---
A report that only exists as JSON is unreadable for the person it is
supposed to help: a board reviewer, a hardware lead, a competition judge.
The data for a drawing is already there -- `pcb_geometry` carries the board
outline, every pad, via, trace and pour, each one attributed to its own
net, plus the measured copper-edge distance between two nets.

So the report DRAWS the board: the outline, the copper in net colours, the
two nets of the offending pair highlighted, and a dimension line carrying
the measured clearance. Under it hang the findings with their arithmetic,
the coverage (which rules could actually run), the questions the tool still
needs answered, and the gate rejections (what was checked and dropped).

Everything is inlined -- no CDN, no fonts, no images -- so the file can be
opened from a USB stick, attached to a mail, or pasted into a PR.

Usage:
    python report_html.py --facts facts.json --report report.json
                          [--inferred inferred.json] [--topology topology.json]
                          [--out report.html] [--title "..."]
"""
from __future__ import annotations

import argparse
import html
import json
import re
import sys
from datetime import datetime, timezone
from pathlib import Path
from typing import Any

from extract import evaluate_geometry_gate
from auto_mode import plain_verdict

MIL_MM = 0.0254

SEVERITY_COLOR = {
    "critical": "#c92a2a",
    "high": "#e8590c",
    "medium": "#f08c00",
    "low": "#2f9e44",
}

NET_PALETTE = [
    "#1c7ed6", "#e8590c", "#2f9e44", "#9c36b5", "#f03e3e",
    "#0c8599", "#e64980", "#f59f00", "#5f3dc4", "#37b24d",
]

CSS = """
:root{
  --bg:#f6f7f9; --card:#ffffff; --ink:#1a1d21; --muted:#6b7280;
  --line:#e3e6ea; --accent:#1c7ed6; --ok:#2f9e44;
  --head:#111418; --shadow:0 1px 2px rgba(16,24,40,.06),0 8px 24px rgba(16,24,40,.06);
}
*{box-sizing:border-box}
body{margin:0;background:var(--bg);color:var(--ink);
  font:14px/1.6 -apple-system,BlinkMacSystemFont,"Segoe UI","PingFang SC",
  "Hiragino Sans GB","Microsoft YaHei",sans-serif;}
header{background:var(--head);color:#fff;padding:28px 32px 24px}
header h1{margin:0 0 6px;font-size:22px;letter-spacing:.3px}
header .sub{color:#aeb6c2;font-size:13px}
.wrap{max-width:1080px;margin:0 auto;padding:24px 20px 60px}
.hero{background:var(--card);border:1px solid var(--line);border-radius:10px;
  box-shadow:var(--shadow);margin:0 0 18px;padding:16px 18px 18px}
.hero h2{margin:0 0 4px;font-size:15px;display:flex;align-items:center;gap:10px}
.hero h2 .tag{margin-left:auto;font-size:12px;color:var(--muted);font-weight:400}
.hero .lead{color:var(--muted);font-size:12.5px;margin:0 0 14px}
.tiles{display:grid;grid-template-columns:repeat(auto-fit,minmax(150px,1fr));gap:11px}
.tile{border:1px solid var(--line);border-radius:9px;padding:12px 14px;background:#fbfcfd}
.tile .v{font-size:30px;font-weight:700;line-height:1.12;letter-spacing:-.5px;
  font-variant-numeric:tabular-nums}
.tile .v small{font-size:14px;font-weight:600;color:var(--muted);margin-left:2px}
.tile .k{font-size:13px;font-weight:600;margin-top:3px}
.tile .d{font-size:11.5px;color:var(--muted);margin-top:2px;line-height:1.45}
.tile.hot .v{color:#c92a2a}
.tile.hot{border-color:#f1c2c2;background:#fff5f5}
.card{background:var(--card);border:1px solid var(--line);border-radius:10px;
  box-shadow:var(--shadow);margin:0 0 18px;overflow:hidden}
.card>h2{margin:0;padding:14px 18px;font-size:15px;border-bottom:1px solid var(--line);
  background:#fbfcfd;display:flex;align-items:center;gap:10px}
.card>h2 .tag{margin-left:auto;font-size:12px;color:var(--muted);font-weight:400}
.card .body{padding:16px 18px}
.chips{display:flex;flex-wrap:wrap;gap:8px}
.chip{border:1px solid var(--line);border-radius:999px;padding:3px 11px;
  font-size:12.5px;background:#fff;color:#3f4650}
.chip.on{border-color:#b2f2bb;background:#ebfbee;color:#2b8a3e}
.chip.off{border-color:#ffd8a8;background:#fff4e6;color:#d9480f}
.chip.blocked{border-color:#e9ecef;background:#f1f3f5;color:#868e96}
table{width:100%;border-collapse:collapse;font-size:13px}
th,td{text-align:left;padding:8px 10px;border-bottom:1px solid var(--line);
  vertical-align:top}
th{color:var(--muted);font-weight:600;font-size:12px;text-transform:uppercase;
  letter-spacing:.4px;background:#fbfcfd}
tr:last-child td{border-bottom:none}
code,.mono{font-family:ui-monospace,SFMono-Regular,Menlo,Consolas,monospace;
  font-size:12.5px}
.sev{display:inline-block;padding:1px 8px;border-radius:5px;color:#fff;
  font-size:11.5px;font-weight:600;letter-spacing:.3px}
.rule{font-weight:600;font-size:13px}
.finding{border:1px solid var(--line);border-radius:8px;padding:0;
  margin:0 0 12px;overflow:hidden}
.finding .fh{padding:11px 14px;display:flex;gap:10px;align-items:baseline;
  background:#fbfcfd;border-bottom:1px solid var(--line)}
.finding .fb{padding:12px 14px}
.kv{display:grid;grid-template-columns:150px 1fr;gap:3px 12px;font-size:13px}
.kv div:nth-child(odd){color:var(--muted)}
pre{margin:8px 0 0;background:#f8f9fa;border:1px solid var(--line);border-radius:6px;
  padding:10px 12px;overflow:auto;font-size:12.5px;max-height:340px}
.sugg{margin-top:10px;padding:9px 12px;border-left:3px solid var(--accent);
  background:#f0f7ff;border-radius:0 6px 6px 0}
.src{display:inline-block;font-size:11.5px;color:#5f3dc4;background:#f3f0ff;
  border-radius:4px;padding:1px 7px}
.empty{color:var(--muted);padding:6px 0}
details{margin:2px 0}details summary{cursor:pointer;color:var(--accent);
  font-weight:600;font-size:13px;padding:6px 0;user-select:none}
details[open] summary{margin-bottom:8px}

/* ---- the plain-language verdict card (first screen) ---- */
.verdict{border-radius:12px;padding:18px 20px;margin:0 0 18px;
  border:1px solid var(--line);background:#fff;box-shadow:var(--shadow)}
.verdict .vh{display:flex;align-items:baseline;gap:12px;flex-wrap:wrap}
.verdict .vh .say{font-size:22px;font-weight:700;letter-spacing:.2px}
.verdict .vh .why{color:var(--muted);font-size:13px}
.verdict.red{border-left:6px solid #c92a2a}
.verdict.red .say{color:#c92a2a}
.verdict.yellow{border-left:6px solid #f08c00}
.verdict.yellow .say{color:#b06e00}
.verdict.green{border-left:6px solid #2f9e44}
.verdict.green .say{color:#237a34}
.verdict .vgrid{display:grid;grid-template-columns:repeat(4,1fr);gap:10px;margin:14px 0 4px}
.verdict .vgrid div{background:#f7f8fa;border:1px solid var(--line);
  border-radius:9px;padding:10px 12px}
.verdict .vgrid b{display:block;font-size:19px;line-height:1.25}
.verdict .vgrid span{color:var(--muted);font-size:12px}
.verdict table{margin-top:12px}
.verdict .path{margin-top:12px;font-size:12.5px;color:var(--muted)}
.verdict .path code{background:#f1f3f5;padding:1px 6px;border-radius:4px}
.doubt{background:#fff8e6;border:1px solid #ffe0a3;border-radius:8px;
  padding:10px 12px;margin-top:8px}
.doubt .tagd{color:#b06e00;font-weight:600}
.q{border:1px solid #ffe8cc;background:#fff9f0;border-radius:7px;padding:10px 12px;
  margin:0 0 9px}
.q .why{color:var(--muted);font-size:12.5px;margin-top:4px}
footer{color:var(--muted);font-size:12.5px;padding:8px 4px 0}
svg{width:100%;height:auto;display:block;background:#fbfcfd;border-radius:8px}
.legend{display:flex;flex-wrap:wrap;gap:14px;margin-top:10px;font-size:12.5px;
  color:#3f4650}
.legend i{display:inline-block;width:13px;height:13px;border-radius:3px;
  margin-right:6px;vertical-align:-2px}
.note{font-size:12.5px;color:var(--muted);margin-top:10px}
"""

SVG_W = 1000


def esc(x: Any) -> str:
    return html.escape(str(x if x is not None else ""))


_HOME_RE = re.compile(r"^(?:[A-Za-z]:\\Users\\[^\\]+|/home/[^/]+|/Users/[^/]+)", re.I)
_TEMP_RE = re.compile(
    r"(?:[A-Za-z]:\\Users\\[^\\]+\\AppData\\Local\\Temp|/tmp|/var/folders/[^/]+/[^/]+/T)",
    re.I)


def display_path(p: Any) -> str:
    """报告会被公开分发：把本机绝对路径里的用户名与临时目录名压成占位符。

    只改显示，不改语义 —— 读文件仍然用真实路径。
    """
    s = str(p if p is not None else "")
    if not s:
        return s
    m = _TEMP_RE.search(s)
    if m:
        return "<临时目录>" + s[m.end():]
    m = _HOME_RE.search(s)
    if m:
        return "<用户目录>" + s[m.end():]
    return s


def net_colors(nets: list[str]) -> dict[str, str]:
    return {n: NET_PALETTE[i % len(NET_PALETTE)] for i, n in enumerate(nets)}


def fmt_mm(v: Any) -> str:
    try:
        return f"{float(v):.3f} mm"
    except (TypeError, ValueError):
        return "—"


# ---------------------------------------------------------------------------
# PCB drawing
# ---------------------------------------------------------------------------
def build_svg(geo: dict[str, Any], highlight: dict[str, Any] | None,
              light: bool = True) -> tuple[str, str]:
    """Draw the board: outline, copper per net, and the measured clearance.

    light=True (the default) draws only the outline, the highlighted pair and
    the measurement/scale bar. Full per-track copper on a dense board is the
    single largest source of file size -- 4.6 MB on one 33-page project -- and
    buries the conclusion. Pass --full to render every pad/via/trace/pour.
    """
    poly = geo.get("outline_polygon") or []
    pads = geo.get("pads") or []
    vias = geo.get("vias") or []
    traces = geo.get("traces") or []
    pours = geo.get("pours") or []

    if not poly:
        bbox = geo.get("bbox_mil") or {}
        if not bbox:
            return ""
        poly = [[bbox["xmin"], bbox["ymin"]], [bbox["xmax"], bbox["ymin"]],
                [bbox["xmax"], bbox["ymax"]], [bbox["xmin"], bbox["ymax"]]]

    xs = [p[0] for p in poly]
    ys = [p[1] for p in poly]
    xmin, xmax = min(xs), max(xs)
    ymin, ymax = min(ys), max(ys)
    w_mil = max(xmax - xmin, 1.0)
    h_mil = max(ymax - ymin, 1.0)

    margin = 46
    scale = (SVG_W - 2 * margin) / w_mil          # svg px per mil
    svg_h = h_mil * scale + 2 * margin

    def X(mx: float) -> float:
        return margin + (mx - xmin) * scale

    def Y(my: float) -> float:
        return margin + (ymax - my) * scale        # y up in the drawing

    nets = sorted({p.get("net") for p in pads if p.get("net")} |
                   {p.get("net") for p in vias if p.get("net")} |
                   {t.get("net") for t in traces if t.get("net")} |
                   {p.get("net") for p in pours if p.get("net")})
    colors = net_colors(nets)

    hot = set()
    if highlight:
        hot = {highlight.get("a_net"), highlight.get("b_net")} - {None}

    out: list[str] = []
    out.append(f'<svg viewBox="0 0 {SVG_W} {svg_h:.1f}" '
               f'xmlns="http://www.w3.org/2000/svg" role="img" '
               f'aria-label="PCB copper geometry">')

    # board outline
    pts = " ".join(f"{X(p[0]):.2f},{Y(p[1]):.2f}" for p in poly)
    out.append(f'<polygon points="{pts}" fill="#ffffff" stroke="#39424e" '
               f'stroke-width="2" stroke-linejoin="round"/>')

    # Full copper detail -- skipped in light mode. The counts are still
    # reported in the legend so nothing about the board is concealed; only
    # the per-object vector paths (the multi-megabyte part) are omitted.
    if not light:
        # pours (bottom layer copper)
        for pr in pours:
            c = colors.get(pr.get("net"), "#adb5bd")
            for pp in pr.get("polys") or []:
                pp_pts = " ".join(f"{X(p[0]):.2f},{Y(p[1]):.2f}" for p in pp)
                out.append(f'<polygon points="{pp_pts}" fill="{c}" fill-opacity="0.18" '
                           f'stroke="{c}" stroke-width="1" stroke-opacity="0.6"/>')

        # traces
        for t in traces:
            c = colors.get(t.get("net"), "#adb5bd")
            tp = t.get("points") or []
            if len(tp) < 2:
                continue
            d = " ".join(("M" if i == 0 else "L") + f"{X(p[0]):.2f},{Y(p[1]):.2f}"
                         for i, p in enumerate(tp))
            wpx = max(float(t.get("width") or 10) * scale, 1.6)
            op = "1" if t.get("net") in hot else "0.62"
            out.append(f'<path d="{d}" fill="none" stroke="{c}" stroke-width="{wpx:.2f}" '
                       f'stroke-opacity="{op}" stroke-linecap="round" stroke-linejoin="round"/>')

        # pads
        for p in pads:
            c = colors.get(p.get("net"), "#adb5bd")
            w = max(float(p.get("width") or 60) * scale, 3)
            h = max(float(p.get("height") or 60) * scale, 3)
            op = "1" if p.get("net") in hot else "0.7"
            out.append(f'<rect x="{X(p["x"]) - w / 2:.2f}" y="{Y(p["y"]) - h / 2:.2f}" '
                       f'width="{w:.2f}" height="{h:.2f}" rx="1.5" fill="{c}" '
                       f'fill-opacity="{op}" stroke="#ffffff" stroke-width="0.8"/>')

        # vias
        for v in vias:
            c = colors.get(v.get("net"), "#adb5bd")
            r = max(float(v.get("diameter") or 40) * scale / 2, 2.5)
            op = "1" if v.get("net") in hot else "0.7"
            out.append(f'<circle cx="{X(v["x"]):.2f}" cy="{Y(v["y"]):.2f}" r="{r:.2f}" '
                       f'fill="{c}" fill-opacity="{op}" stroke="#ffffff" stroke-width="0.8"/>')

    # the measurement
    if highlight and highlight.get("pa") and highlight.get("pb"):
        pa, pb = highlight["pa"], highlight["pb"]
        ax, ay = X(pa[0]), Y(pa[1])
        bx, by = X(pb[0]), Y(pb[1])
        col = SEVERITY_COLOR.get(highlight.get("severity", "high"), "#e8590c")
        out.append(f'<line x1="{ax:.2f}" y1="{ay:.2f}" x2="{bx:.2f}" y2="{by:.2f}" '
                   f'stroke="{col}" stroke-width="2.4" stroke-dasharray="7 4"/>')
        for (px, py) in ((ax, ay), (bx, by)):
            out.append(f'<circle cx="{px:.2f}" cy="{py:.2f}" r="3.4" fill="{col}"/>')
        label = highlight.get("label") or ""
        lx, ly = (ax + bx) / 2, (ay + by) / 2
        tw = 7.4 * len(label) + 14
        out.append(f'<rect x="{lx - tw / 2:.2f}" y="{ly - 12:.2f}" width="{tw:.2f}" '
                   f'height="22" rx="5" fill="{col}" fill-opacity="0.95"/>')
        out.append(f'<text x="{lx:.2f}" y="{ly + 4:.2f}" fill="#fff" font-size="13" '
                   f'font-weight="600" text-anchor="middle" '
                   f'font-family="ui-monospace,Menlo,Consolas,monospace">{esc(label)}</text>')

    # scale bar: 5 mm
    bar_mm = 5.0
    bar_mil = bar_mm / MIL_MM
    bx0 = margin
    by0 = svg_h - 18
    out.append(f'<line x1="{bx0:.2f}" y1="{by0}" x2="{bx0 + bar_mil * scale:.2f}" '
               f'y2="{by0}" stroke="#39424e" stroke-width="2.4"/>')
    for xx in (bx0, bx0 + bar_mil * scale):
        out.append(f'<line x1="{xx:.2f}" y1="{by0 - 5}" x2="{xx:.2f}" y2="{by0 + 5}" '
                   f'stroke="#39424e" stroke-width="2.4"/>')
    out.append(f'<text x="{bx0 + bar_mil * scale / 2:.2f}" y="{by0 - 9}" fill="#39424e" '
               f'font-size="12" text-anchor="middle" '
               f'font-family="ui-monospace,Menlo,Consolas,monospace">5 mm</text>')

    out.append("</svg>")

    if light:
        # No per-object copper is drawn, so a colour legend would be a lie.
        # State plainly what was omitted and prove the counts are still known.
        legend = ("轻量视图：仅绘板框与测量标注，已省略 "
                  f"{len(traces)} 条走线 / {len(pads)} 个焊盘 / {len(vias)} 个过孔 / "
                  f"{len(pours)} 个铺铜的矢量细节（数值全部来自原始 facts.json）。"
                  "需要逐条铜箔图时用 --full 重新渲染。")
    else:
        legend = "".join(
            f'<span><i style="background:{colors[n]}"></i>{esc(n)}</span>' for n in nets)
    return ("\n".join(out), legend)


def _not_evaluated_section(report: dict[str, Any],
                           inferred: dict[str, Any] | None,
                           rejected: list[dict[str, Any]],
                           label_collisions: list[dict[str, Any]] | None = None
                           ) -> str:
    """The collapsed 'not evaluated / doubtful' section.

    Everything the tool could NOT establish lives here: rules that need
    design intent, conclusions the gate refused, voltage conflicts, and
    label collisions. Each entry says what is missing, why it was not
    measured, and what it does NOT affect -- so the reader can tell the
    difference between "not measured" and "measured and fine".

    The evidence stays in the JSON; this is only where it is shown.
    """
    inferred = inferred or {}
    cov = report.get("coverage") or {}
    blocked = cov.get("blocked_by_design_intent") or {}
    rows: list[str] = []

    for rule, need in blocked.items():
        need_s = "、".join(str(x) for x in need) if isinstance(need, list) else str(need)
        rows.append(f'<tr><td><code>{esc(rule)}</code></td>'
                    f'<td>未评估</td>'
                    f'<td>缺设计意图：{esc(need_s)}</td>'
                    f'<td>缺的是只有设计者知道的参数，工具不猜。'
                    f'不影响已评估规则的结论。</td></tr>')

    for r in rejected:
        det = r.get("detail") or {}
        why = det.get("why") or r.get("reason") or ""
        rows.append(f'<tr><td><code>{esc(r.get("rule"))}</code></td>'
                    f'<td>未判定</td>'
                    f'<td>{esc(why)}</td>'
                    f'<td>{esc(r.get("suggestion") or "不影响已评估规则的结论。")}</td></tr>')

    for c in inferred.get("voltage_conflicts") or []:
        rows.append(f'<tr><td><code>R01/R02</code></td>'
                    f'<td>存疑</td>'
                    f'<td>网络 <code>{esc(c.get("net"))}</code> 的名称标注 '
                    f'{esc(c.get("net_name_voltage"))}V，但 '
                    f'{esc(c.get("regulator"))} 输出脚为 '
                    f'{esc(c.get("regulator_voltage"))}V</td>'
                    f'<td>两侧证据冲突，任取一个都可能误判；该轨不参与容值账本。'
                    f'</td></tr>')

    for c in (label_collisions or inferred.get("label_collisions") or []):
        rows.append(f'<tr><td><code>连通性</code></td>'
                    f'<td>存疑</td>'
                    f'<td>标签 <code>{esc(c.get("label"))}</code> 在同一工程里'
                    f'对应多个不同的 PCB 铜网，判定为同名不同网，未合并</td>'
                    f'<td>该标签下的成员按各自铜网名分别统计，不影响其他网络。</td></tr>')

    if not rows:
        return ""

    return ('<section class="card"><h2>未评估与存疑项'
            f'<span class="tag">{len(rows)} 条</span></h2><div class="body">'
            '<details><summary>展开查看（默认收起，不影响上面的结论）</summary>'
            '<table><thead><tr><th>规则</th><th>状态</th><th>缺什么 / 为什么没测</th>'
            '<th>说明</th></tr></thead><tbody>'
            + "".join(rows) +
            '</tbody></table>'
            '<p class="note">这些项<b>没有</b>被测过，因此<b>不构成</b>通过或失败的'
            '结论。它们全部保留在 report.json 中可追溯。</p>'
            '</div></section>')


# ---------------------------------------------------------------------------
# report assembly
# ---------------------------------------------------------------------------
def pick_highlight(report: dict[str, Any], geo: dict[str, Any],
                   gate: dict[str, Any] | None = None) -> dict[str, Any] | None:
    """Pick the pair to annotate, but only when the evidence gate passes.

    A negative or net-less measurement must never be annotated onto the board
    drawing -- the drawing is where a judge looks first.
    """
    if gate is not None and not gate.get("cross_net_trusted", True):
        return None
    by_pair = geo.get("cross_net_by_pair") or {}
    for f in report.get("findings") or []:
        ev = f.get("evidence") or {}
        a = ev.get("net_hv") or ev.get("a") or ev.get("net_a")
        b = ev.get("net_lv") or ev.get("b") or ev.get("net_b")
        key = "|".join(sorted([a, b])) if a and b else None
        if key and key in by_pair:
            p = by_pair[key]
            return {
                "a_net": a, "b_net": b,
                "pa": p.get("pa"), "pb": p.get("pb"),
                "severity": f.get("severity", "high"),
                "label": fmt_mm(p.get("edge_mm")),
            }
    if by_pair:
        key = min(by_pair, key=lambda k: by_pair[k].get("edge_mil", 1e9))
        p = by_pair[key]
        a, b = key.split("|", 1)
        return {"a_net": a, "b_net": b, "pa": p.get("pa"), "pb": p.get("pb"),
                "severity": "low", "label": fmt_mm(p.get("edge_mm"))}
    return None


def render(facts: dict[str, Any], report: dict[str, Any],
           inferred: dict[str, Any] | None, topology: dict[str, Any] | None,
           title: str, facts_path: str, report_path: str,
           light: bool = True, html_path: str | None = None) -> str:
    inferred = inferred or {}
    topology = topology or {}
    geo = facts.get("pcb_geometry") or {}
    ggate = report.get("geometry_gate") or evaluate_geometry_gate(facts, topology)
    findings = report.get("findings") or []
    cov = report.get("coverage") or {}
    auto = cov.get("rules_automatically_evaluable") or []
    blocked = cov.get("blocked_by_design_intent") or {}
    questions = report.get("questions") or inferred.get("questions") or []
    rejected = ((report.get("gate") or {}).get("rejected_findings")) or []
    observations = report.get("observations") or []

    # ---------- the four numbers ----------
    # Computed up front because the FIRST thing on the page must be what
    # this run actually delivered -- not a verdict label. A board with
    # "0 条 · 无可判定结论" on top and the useful counts buried three
    # sections down reads as an empty report, even when the tool just
    # delivered 21 physical observations.
    verdict = report.get("verdict") or {}
    n_risks = len(findings)
    n_obs = len(observations)
    n_q = len(questions)
    n_cov = int(cov.get("rules_evaluable_count")
                or verdict.get("evaluable_rules") or 0)
    n_total = int(cov.get("rules_total") or 9)
    n_blocked = len(blocked)

    hl = pick_highlight(report, geo, ggate)

    # ---------- head ----------
    parts: list[str] = []
    parts.append("<!DOCTYPE html><html lang=\"zh-CN\"><head><meta charset=\"utf-8\">")
    parts.append(f"<meta name=\"viewport\" content=\"width=device-width,initial-scale=1\">")
    parts.append(f"<title>{esc(title)}</title><style>{CSS}</style></head><body>")
    ts = datetime.now(timezone.utc).astimezone().strftime("%Y-%m-%d %H:%M:%S %Z")
    _tool = report.get("tool") or {}
    if isinstance(_tool, str):
        _tool = {"name": _tool}
    parts.append(f'<header><h1>{esc(title)}</h1>'
                 f'<div class="sub">eda-preflight · 参数级安全裕量审查 · 生成于 {esc(ts)}'
                 f' · 工具 {esc(str(_tool.get("version") or "未知"))}'
                 f' · 规则集 {esc(str(_tool.get("rules_version") or "未知"))}'
                 f'</div></header>')
    parts.append('<div class="wrap">')

    # ---------- first screen: what this run delivered ----------
    # The order here is the whole point: VALUE first, verdict label second.
    # The four tiles are the report's answer; the conclusion card below
    # explains them. Leading with "0 条 · 无可判定结论" hid real output
    # behind a null verdict.
    tiles = [
        ("实测风险", n_risks, "条", "已核实的判定，逐条附证据",
         n_risks > 0),
        ("物理观察", n_obs, "条", "零输入即可算出的物理事实",
         False),
        ("待你确认", n_q, "项", "只能由你提供的参数，工具不替你决定",
         False),
        ("规则覆盖", f"{n_cov}/{n_total}", "", "已评估的规则；未评估≠通过",
         False),
    ]
    tile_html = "".join(
        f'<div class="tile{" hot" if hot else ""}"><div class="v">{esc(val)}'
        f'{f"<small>{esc(unit)}</small>" if unit else ""}</div>'
        f'<div class="k">{esc(name)}</div>'
        f'<div class="d">{esc(desc)}</div></div>'
        for name, val, unit, desc, hot in tiles)

    state = verdict.get("state") or "—"
    if state == "findings":
        lead = (f"本次审查在 {n_risks} 条已核实风险之外，还交付了 "
                f"{n_obs} 条物理观察、{n_q} 项待确认，"
                f"覆盖 {n_cov}/{n_total} 条规则。")
    elif state == "indeterminate":
        lead = (f"证据门禁未通过，工具没有替你下「没问题」的结论；"
                f"它交付了 {n_obs} 条物理观察、{n_q} 项待确认，"
                f"并评估了 {n_cov}/{n_total} 条规则。")
    elif state == "clear_core":
        lead = (f"测量类规则（核心项）全部评估且未命中；"
                f"另有 {n_obs} 条物理观察、{n_q} 项待确认，"
                f"覆盖 {n_cov}/{n_total} 条规则。")
    else:
        lead = (f"本次未发现风险；覆盖 {n_cov}/{n_total} 条规则，"
                f"另有 {n_obs} 条物理观察、{n_q} 项待确认。")
    if n_blocked:
        lead += f" 另有 {n_blocked} 条规则因缺设计意图未评估——未经检验不等于通过。"

    parts.append('<section class="hero"><h2>本次审查交付了什么'
                 f'<span class="tag">结论状态 {esc(state)}</span></h2>'
                 f'<p class="lead">{esc(lead)}</p>'
                 f'<div class="tiles">{tile_html}</div></section>')

    # ---------- the plain-language verdict card -------------------------
    # The hero above says what the RUN delivered. This card says what the
    # board's status IS, in one sentence, in colours a person can read at
    # a glance -- and it never says more than the evidence supports.
    #
    # Order note: the hero stays the FIRST section (an assertion pins
    # that), so this card sits right after it -- still above the fold on
    # any normal screen.
    pv = plain_verdict(report, inferred)
    tone = pv["tone"]
    why = {"red": "以下每条都附了实测值与改法。",
           "yellow": "已测的规则没有发现确凿风险，但仍有规则因缺设计意图没评估。",
           "green": "已评估的规则全部通过。"}[tone]
    vrows = ""
    for f in pv["real_findings"]:
        refs = ("、".join(str(x) for x in f["refs"][:8])) if f["refs"] else "—"
        vrows += (f'<tr><td><code>{esc(f["rule"])}</code></td>'
                  f'<td>{esc(f["severity"])}</td>'
                  f'<td>{esc(f["confidence"] or "—")}</td>'
                  f'<td>{esc(refs)}</td>'
                  f'<td class="mono">{esc(f["measured"] or "—")}</td>'
                  f'<td>{esc(f["danger"] or f["suggestion"] or "—")}</td></tr>')
    drows = ""
    for f in pv["doubtful_findings"]:
        refs = ("、".join(str(x) for x in f["refs"][:8])) if f["refs"] else "—"
        drows += (f'<tr><td><code>{esc(f["rule"])}</code></td>'
                  f'<td>{esc(f["severity"])}</td>'
                  f'<td>{esc(f["confidence"] or "—")}</td>'
                  f'<td>{esc(refs)}</td>'
                  f'<td class="mono">{esc(f["measured"] or "—")}</td>'
                  f'<td>{esc(f["suggestion"] or "—")}</td></tr>')
    vgrid = (f'<div class="vgrid">'
             f'<div><b>{pv["counts"]["risks"]}</b><span>实测风险</span></div>'
             f'<div><b>{pv["counts"]["observations"]}</b><span>物理观察</span></div>'
             f'<div><b>{pv["counts"]["questions"]}</b><span>待确认</span></div>'
             f'<div><b>{esc(pv["counts"]["coverage"])}</b><span>规则覆盖</span></div>'
             f'</div>')
    parts.append(f'<section class="verdict {tone}">'
                 f'<div class="vh"><span class="say">{esc(pv["headline"])}</span>'
                 f'<span class="why">{esc(why)}</span></div>'
                 f'{vgrid}')
    if vrows:
        parts.append('<table><thead><tr><th>规则</th><th>严重度</th><th>置信度</th>'
                     '<th>涉及位号</th><th>实测值</th><th>为什么危险 / 怎么改</th>'
                     f'</tr></thead><tbody>{vrows}</tbody></table>')
    if drows:
        parts.append(f'<div class="doubt"><span class="tagd">疑似项·需人工复核</span>'
                     f'<p class="note">以下不是确凿缺陷，工具自述证据不足或疑似非缺陷，'
                     f'确认前不要按真实缺陷处理。</p>'
                     '<table><thead><tr><th>规则</th><th>严重度</th><th>置信度</th>'
                     '<th>涉及位号</th><th>实测值</th><th>建议</th></tr></thead>'
                     f'<tbody>{drows}</tbody></table></div>')
    # The report's own path and how to open it -- a person who was sent
    # this file needs to know what it is and that it needs nothing else.
    # The path shown is THIS file (the one they just opened), not the JSON
    # it was rendered from.
    shown_path = html_path or report_path
    # The path is shown with the machine-specific prefix masked (this file
    # may be distributed), but the FOLDER NAME is what the reader needs to
    # find it again, so the tail is kept readable.
    parts.append(f'<p class="path">本报告文件：<code>{esc(display_path(shown_path))}</code>'
                 f' ｜ 双击用浏览器打开即可，无需任何额外环境。</p>')
    parts.append('</section>')

    # ---------- not-evaluated & doubtful items (collapsed, end of page) ----
    # Everything the tool could NOT establish goes here, collapsed, with
    # what is missing and why it was not measured. It is NOT on the first
    # screen and it does NOT block the report.
    noteval = _not_evaluated_section(report, inferred, rejected,
                                     topology.get("label_collisions") or [])
    if noteval:
        parts.append(noteval)

    # ---------- coverage ----------
    chips = []
    for r in [f"R{i:02d}" for i in range(1, 10)]:
        if r in auto:
            chips.append(f'<span class="chip on">{r} 已评估</span>')
        elif r in blocked:
            chips.append(f'<span class="chip off">{r} 缺设计意图</span>')
        else:
            chips.append(f'<span class="chip blocked">{r} 无证据</span>')
    parts.append('<section class="card"><h2>本次审查覆盖范围'
                 f'<span class="tag">{len(auto)}/9 条规则由工程文件自动评估</span></h2>'
                 '<div class="body"><div class="chips">' + "".join(chips) + '</div>'
                 '<p class="note">「已评估」表示这条规则所需的证据确实在工程文件里，'
                 '结论成立；「缺设计意图」表示还缺只能由人提供的参数（目标容值、目标输出电压、'
                 '工作点等），工具不猜，会在下方明确提问；「无证据」表示工程文件里没有相关对象，'
                 '按规则约定不作结论——<b>未经检验不等于通过</b>。</p></div></section>')

    # ---------- pcb ----------
    # Rendered into a variable and emitted AFTER the verdict: the conclusion is
    # what a reader needs first, and the board figure can be thousands of
    # pixels tall -- it used to push "审查结论" below the fold on any board
    # whose outline and copper do not share an origin.
    pcb_section = ""
    if geo:
        body = ""
        if geo.get("outline_polygon"):
            svg, legend = build_svg(geo, hl, light=light)
            body += svg
            if legend:
                body += f'<div class="legend">{legend}</div>'
        else:
            body = '<p class="empty">该工程没有 PCB 几何数据，无法绘图。</p>'
        rows = []
        if ggate.get("cross_net_trusted"):
            for key, p in (geo.get("cross_net_by_pair") or {}).items():
                a, b = key.split("|", 1)
                rows.append(f"<tr><td><code>{esc(a)}</code> ↔ <code>{esc(b)}</code></td>"
                            f"<td>{esc(p.get('edge_mm'))} mm</td>"
                            f"<td>{esc(p.get('a', {}).get('kind'))} / "
                            f"{esc(p.get('b', {}).get('kind'))}</td></tr>")
        if rows:
            body += ("<h3 style=\"font-size:13.5px;margin:18px 0 6px\">跨网络铜箔间距实测"
                     "（铜箔边缘对铜箔边缘）</h3><table><thead><tr><th>网络对</th>"
                     "<th>实测间距</th><th>对象类型</th></tr></thead><tbody>"
                     + "".join(rows) + "</tbody></table>")
        else:
            why = "；".join(ggate.get("reasons") or ["证据不足"])
            body += ("<h3 style=\"font-size:13.5px;margin:18px 0 6px\">"
                     "跨网络铜箔间距：未判定</h3>"
                     f'<p class="empty">证据门禁未通过，整表不输出：{esc(why)}。'
                     "负间距不会被裁成 0，也不会被当成短路结论。</p>")
        edge_state = ("板边间距已实测" if ggate.get("board_edge_trusted")
                      else "板边间距未判定")
        pcb_section = (f'<section class="card"><h2>PCB 几何与间距实测'
                       f'<span class="tag">板框 {esc(geo.get("outline_points"))} 点 · '
                       f'{esc(edge_state)} · '
                       f'数据源 {esc(Path(str(geo.get("path"))).name)}</span></h2>'
                       f'<div class="body">{body}'
                       '<p class="note">图形由 .epcb2 真实几何直接生成。只有连通图建立、'
                       '且不出现负间距时，铜箔间距才作为实测结论输出；否则整表标注未判定。'
                       '未经检验不等于通过。</p>'
                       '</div></section>')

    # ---------- findings ----------
    if findings:
        fcards = []
        for f in findings:
            sev = (f.get("severity") or "medium").lower()
            col = SEVERITY_COLOR.get(sev, "#f08c00")
            ev = f.get("evidence") or {}
            ev_json = json.dumps(ev, ensure_ascii=False, indent=2)
            fc = (f'<div class="finding"><div class="fh">'
                  f'<span class="sev" style="background:{col}">'
                  f'{esc(sev.upper())}</span>'
                  f'<span class="rule">{esc(f.get("rule"))}</span>'
                  + (f'<span class="src">推断类·非阻塞</span>'
                     if f.get("rule_class") == "inferred" else '')
                  + f'<span>{esc(f.get("title"))}</span>'
                  f'<span class="src" style="margin-left:auto">'
                  f'{esc(f.get("source"))}</span></div><div class="fb">')
            if f.get("confidence"):
                fc += (f'<div class="kv"><div>置信度</div><div>'
                       f'{esc(f.get("confidence"))}</div>')
            vc = f.get("verified_components") or []
            if vc:
                rows = "".join(
                    f"<tr><td><code>{esc(c.get('ref'))}</code></td>"
                    f"<td>{esc(c.get('part'))}</td>"
                    f"<td>{esc(c.get('footprint'))}</td>"
                    f"<td>{esc(c.get('supplier_part'))}</td></tr>" for c in vc)
                fc += (f'<div>证据器件（已核对真实网表）</div></div>'
                       f'<table><thead><tr><th>位号</th><th>型号</th><th>封装</th>'
                       f'<th>供应商料号</th></tr></thead><tbody>{rows}</tbody></table>')
            fc += f"<pre>{esc(ev_json)}</pre>"
            if f.get("suggestion"):
                fc += f'<div class="sugg"><b>建议</b>：{esc(f.get("suggestion"))}</div>'
            fc += "</div></div>"
            fcards.append(fc)
        body = "".join(fcards)
        verdict_tag = f"{len(findings)} 条已核实风险"
    elif verdict.get("state") == "indeterminate":
        why = "；".join(str(x) for x in (verdict.get("reasons") or [])[:3])
        body = ('<p class="empty"><b>本次未产出可判定结论（0 条 finding）。</b>'
                '这不等于"板子没有问题"：证据门禁未通过，或没有规则能被评估，'
                '0 条只表示没有产出判定结论。'
                '上面的四项数字是本次实际交付的内容——物理观察与待确认项'
                '同样来自真实工程文件。' + esc(why) + '</p>')
        verdict_tag = "未判定 · 证据门禁未通过"
    elif verdict.get("state") == "clear_core":
        notes = "；".join(str(x) for x in (verdict.get("core_notes") or []))
        info_n = int(verdict.get("informational_findings") or 0)
        body = ('<p class="empty"><b>核心项通过。</b>'
                '测量类规则（R01/R02/R03/R07/R08/R09）全部评估且未命中；'
                'R04/R05/R06 为推断类，按网络名/连通性推断，非实测，'
                '不进入核心判据。缺设计意图的规则未评估，不等于通过。'
                + esc(notes) + '</p>')
        verdict_tag = f"核心项通过 · 推断类旁注 {info_n} 条"
    else:
        body = ('<p class="empty">本次审查没有发现风险项。'
                '注意：这只覆盖上面「已评估」的规则，未评估的规则不等于通过。</p>')
        verdict_tag = "未发现风险项"
    # The four numbers now live in the hero at the top of the page. They
    # are not repeated here: the conclusion card explains what was found,
    # it does not re-list the same counters the reader just read.
    state_line = (f'<p class="note">结论状态：<b>{esc(verdict.get("state") or "—")}</b>'
                  f'。状态是证据门限的表述，不等于报告价值；'
                  f'页面最上方的四项数字才是这份报告实际交付的东西。</p>')
    body = body + state_line
    body += ('<p class="note"><b>适用范围声明</b>：'
             + esc((report.get("disclaimer") or {}).get("zh") or "")
             + '</p>')
    parts.append(f'<section class="card"><h2>审查结论'
                 f'<span class="tag">{verdict_tag}</span></h2>'
                 f'<div class="body">{body}</div></section>')

    # ---------- zero-input physical observations ----------
    # These are the numbers the tool can stand behind WITHOUT any user
    # declaration. They come before the questions on purpose: a reader gets
    # an answer first, and only then the things the tool cannot decide.
    if observations:
        def _obs_row(o: dict[str, Any]) -> str:
            alerts = o.get("alerts") or []
            src = "、".join(
                f"{a.get('ref')}（{a.get('nominal_uF'):g}µF "
                f"{str(a.get('dielectric') or '').upper()} {a.get('vrated'):g}V"
                f"→{a.get('effective_uF'):g}µF）" for a in alerts[:6])
            if len(alerts) > 6:
                src += f" 等 {len(alerts)} 颗"
            opts = "".join(f'<div class="why">{esc(x)}</div>'
                           for x in (o.get("options") or []))
            skip = (f'<div class="why">另有 {o.get("caps_skipped")} 颗因缺介质/耐压/'
                    '直流电压未计入，未猜测补齐</div>') if o.get("caps_skipped") else ""
            return (
                f'<tr><td><code>{esc(o.get("net"))}</code>'
                f'<div class="why">{o.get("rail_voltage"):g}V · '
                f'{o.get("caps_counted")} 颗计入</div></td>'
                f'<td>{o.get("nominal_uF"):g}µF</td>'
                f'<td><b>{o.get("effective_uF"):g}µF</b></td>'
                f'<td><b>{o.get("retention_pct"):g}%</b></td>'
                f'<td>{esc(src) or "—"}{opts}{skip}</td></tr>')

        obs_rows = "".join(_obs_row(o) for o in observations)
        parts.append(
            f'<section class="card"><h2>物理观察 · 电源网络容值账本'
            f'<span class="tag">{len(observations)} 条</span></h2><div class="body">'
            '<p class="note">以下数字只依赖板上真实器件与已确定的网络电压，'
            '<b>不需要你输入设计意图</b>。它们是物理事实，不是判定，也不计入待确认；'
            '是否够用取决于你的纹波/瞬态目标。选项只是量化后的改法，不是替你定方案。</p>'
            '<table><thead><tr><th>电源网络</th><th>标称合计</th>'
            '<th>偏压后有效</th><th>保留</th><th>主要衰减源与选项</th></tr></thead>'
            f'<tbody>{obs_rows}</tbody></table></div></section>')

    # ---------- questions ----------
    if questions:
        def _q_html(q: dict[str, Any]) -> str:
            refs = q.get("refs") or ([q["ref"]] if q.get("ref") else [])
            label = "、".join(str(x) for x in refs[:12])
            if len(refs) > 12:
                label += f" 等 {len(refs)} 项"
            n = q.get("occurrences") or 0
            count = (f'<span class="why">（合并 {n} 条同类追问，位号未省略）</span>'
                     if n > 1 else "")
            detail = (f'<div class="why">逐项：{esc(q.get("detail"))}</div>'
                      if q.get("detail") else "")
            return (f'<div class="q"><b>{esc(q.get("rule", ""))} · {esc(label)}</b> '
                    f'{esc(q.get("question"))}{count}{detail}'
                    f'<div class="why">为什么要问：{esc(q.get("why"))}</div></div>')

        qs = "".join(_q_html(q) for q in questions)
        parts.append(f'<section class="card"><h2>还需要你确认的 '
                     f'{len(questions)} 项</h2><div class="body">{qs}'
                     '<p class="note">这些是工程文件里读不出来的参数，工具不替人做决定，'
                     '也不拿默认值凑一条结论。</p></div></section>')

    # ---------- gate ----------
    if rejected:
        def ref_cell(r: dict[str, Any]) -> str:
            refs = r.get("refs") or []
            if refs:
                return esc("、".join(str(x) for x in refs))
            return "板级（无位号）" if r.get("scope") == "board" else "—"

        rows = "".join(
            f"<tr><td><code>{esc(r.get('rule'))}</code></td>"
            f"<td>{ref_cell(r)}</td>"
            f"<td>{esc(r.get('reason'))}</td></tr>" for r in rejected)
        parts.append(f'<section class="card"><h2>门禁拦下的结论'
                     f'<span class="tag">{len(rejected)} 条</span></h2><div class="body">'
                     '<table><thead><tr><th>规则</th><th>涉及位号</th><th>拦截原因</th>'
                     f'</tr></thead><tbody>{rows}</tbody></table>'
                     '<p class="note">这些结论没有被输出：位号在真实网表里不存在、'
                     '器件真实类型与声明矛盾、声明与真实连通性冲突；'
                     '或几何证据未通过门禁（此时为板级规则，无位号）。</p></div></section>')

    if pcb_section:
        parts.append(pcb_section)

    # ---------- components ----------
    comps = facts.get("components") or []
    if comps:
        rows = "".join(
            f"<tr><td><code>{esc(c.get('ref'))}</code></td>"
            f"<td>{esc(c.get('part'))}</td>"
            f"<td>{esc(c.get('footprint'))}</td>"
            f"<td>{esc(c.get('supplier_part'))}</td>"
            f"<td class=\"mono\">{esc((c.get('description') or '')[:90])}</td></tr>"
            for c in comps)
        parts.append(f'<section class="card"><h2>工程文件中的器件清单'
                     f'<span class="tag">{len(comps)} 个</span></h2><div class="body">'
                     '<details><summary>展开 976 行完整清单（默认收起，结论在前）</summary>'
                     '<table><thead><tr><th>位号</th><th>型号</th><th>封装</th>'
                     '<th>料号</th><th>厂商参数</th></tr></thead><tbody>'
                     f'{rows}</tbody></table></details></div></section>')

    # ---------- provenance ----------
    nets = topology.get("nets") or {}
    gate_word = {"trusted": "通过", "unmeasured": "未通过（结论已保留为未判定）",
                 "no_geometry": "无几何"}.get(ggate.get("status"), "未知")
    tool = report.get("tool") or {}
    if isinstance(tool, str):          # older reports carried only a name
        tool = {"name": tool}
    inp = report.get("input") or {}
    ruleset = report.get("ruleset") or {}
    prov = [
        ("审查输入（网表/几何）", display_path(facts_path)),
        ("结论文件", display_path(report_path)),
        ("工具版本", f"{tool.get('name', 'eda-preflight')} {tool.get('version', '未知')}"),
        ("规则集版本", str(ruleset.get("version") or tool.get("rules_version") or "未知")),
        ("规则集是否被覆盖", "否（使用内置阈值）" if not ruleset.get("overridden")
         else "是（企业自定义阈值，详见 ruleset.overrides）"),
        ("构建提交号", str(tool.get("commit") or tool.get("commit_note") or "未知")),
        ("输入指纹 SHA-256", (str(inp.get("sha256")) if inp.get("sha256")
                              else "未计算（输入不可读）")),
        ("输入大小 / 文件数", f"{inp.get('bytes', 0)} 字节 / {inp.get('files', 0)} 个文件"
         if inp else "未知"),
        ("报告生成时间", str(report.get("generated_at") or "未知")),
        ("引脚级连通网络数", f"{len(nets)}"),
        ("引脚-网络接触点", f"{len(topology.get('pin_contacts') or [])}"),
        ("PCB 铜网络数（来自 .epcb2）", f"{ggate.get('pcb_copper_nets', 0)}"),
        ("几何证据门禁", gate_word),
    ]
    rows = "".join(f"<tr><td>{esc(k)}</td><td class=\"mono\">{esc(v)}</td></tr>"
                   for k, v in prov)
    disclaimer = (report.get("disclaimer") or {}).get("zh") or ""
    parts.append('<section class="card"><h2>数据来源与本次审查的版本</h2><div class="body">'
                 f'<table><tbody>{rows}</tbody></table>'
                 '<p class="note">所有数字都来自上面的工程文件与真实编辑器；'
                 '本报告不含任何手工填写的结论。引脚级网络与 PCB 铜网络是两类'
                 '独立证据：纯 PCB 工程中前者为 0 是正常的，跨网络结论只在'
                 '铜网络存在且间距无负值时输出。</p>'
                 f'<p class="note"><b>适用范围声明</b>：{esc(disclaimer)}</p>'
                 '</div></section>')

    parts.append('<footer>eda-preflight · 规则库与实现见仓库 references/rules.md '
                 '· 本文件自包含，无外部依赖 · '
                 + esc(disclaimer) + '</footer>')
    parts.append("</div></body></html>")
    return "\n".join(parts)


def main() -> int:
    ap = argparse.ArgumentParser(description="Render a self-contained HTML report")
    ap.add_argument("--facts", required=True)
    ap.add_argument("--report", required=True)
    ap.add_argument("--inferred")
    ap.add_argument("--topology")
    ap.add_argument("--out", default="report.html")
    ap.add_argument("--title", default="eda-preflight 参数级安全裕量审查报告")
    ap.add_argument("--full", action="store_true",
                    help="draw every pad/via/trace/pour (multi-MB on dense boards); "
                         "default is the light outline+measurement view")
    args = ap.parse_args()
    try:
        facts = json.loads(Path(args.facts).read_text(encoding="utf-8"))
        report = json.loads(Path(args.report).read_text(encoding="utf-8"))
        inferred = (json.loads(Path(args.inferred).read_text(encoding="utf-8"))
                    if args.inferred and Path(args.inferred).exists() else None)
        topology = (json.loads(Path(args.topology).read_text(encoding="utf-8"))
                    if args.topology and Path(args.topology).exists() else None)
        html_text = render(facts, report, inferred, topology, args.title,
                           args.facts, args.report, light=not args.full,
                           html_path=args.out)
        Path(args.out).write_text(html_text, encoding="utf-8")
    except Exception as exc:  # noqa: BLE001
        print(json.dumps({"ok": False, "error": str(exc)}, ensure_ascii=False),
              file=sys.stderr)
        return 2
    print(json.dumps({"ok": True, "out": args.out,
                      "bytes": len(html_text.encode("utf-8")),
                      "findings": len(report.get("findings") or [])},
                     ensure_ascii=False))
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
