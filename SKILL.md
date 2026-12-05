---
name: eda-preflight
description: This skill should be used when a user asks to audit, review, or check a 嘉立创EDA专业版 / EasyEDA Pro .eprj3 project for safety risks that ordinary ERC/DRC does not catch — DC-Bias derating, surge voltage margin, FB divider drift, decoupling effectiveness, cross-domain shorts, creepage, netlist-style schematics, MOS SOA. Trigger phrases include "审查这个 PCB 工程", "出板前检查", "DRC 过了但会不会烧板", "电容降额", "安全裕量审查", "preflight an .eprj3 project". It works read-only via the real lceda-pro CLI and/or by parsing .eprj3 text, never mutating the user's project.
agent_created: true
---

# EDA Preflight — 出板前参数级安全裕量审查

## Overview

`eda-preflight` 对嘉立创EDA专业版 `.eprj3` 工程做**参数级安全裕量审查**：找出 ERC/DRC 不会报、但会导致烧板或隐性失效的问题（电容 DC-Bias 降额、浪涌耐压不足、反馈分压温漂、去耦失效、跨电源域直连、爬电距离不足、网表画法、MOS SOA）。

定位边界（必须遵守，避免与官方工具重复）：
- 官方 DRC / easyeda-eprj3-skill 检查「连接是否符合规则」。
- 本 Skill 检查「参数是否落在物理边界内」。
- 二者互补，不互相替代；报告中不得声称"替代 DRC"。

## 铁律（违反即停止）

1. **只读**：绝不对用户 `.eprj3` 工程目录写入任何文件。`.eprj3` 与编辑器双向同步，并发写会损坏工程。所有产物写入独立工作目录。
2. **双门禁（不造假）**：① **位号门禁** — 每条 finding 的位号必须在真实网表中存在；② **器件类型门禁** — 从真实网表的 Manufacturer Part / Description 反推器件角色（LED / 电容 / 电阻 / 电位器 / MOS / IC），声明角色与之矛盾时拒绝输出并记入 `gate.rejected_findings`。声明文件只提供外部手册数据与电压/设计意图，绝不单独定义器件类型或间距。
3. **CLI 优先**：能用 `lceda-pro` 真实读到网表时，优先用 `scripts/cli_bridge.py`；CLI 不可用时用 `scripts/extract.py` 读取 `editor_netlist.json`（编辑器原生网表落盘）+ `.esch2` + `.epcb2`。无网表但有真实 PCB 几何时进入**纯几何模式**，只输出 `.epcb2` 自证的 R07 类结论；绝不接受空工程 + 纯声明出报告。R07 的间距只允许取自**声明的那一对网络各自的铜箔**，取不到就输出 `unmeasured`，不得用别的铜箔顶替。
4. **区分事实与推断**：`retention` 查表是保守估计，报告中必须标注"依厂家曲线浮动"。

## Workflow

### Step 1 — 确认输入

需要两样东西：
- `.eprj3` 工程路径（文件夹或索引文件），或 `.esch2` 图页源文件。
- 可选：用户声明文件 `declared.json`（电容介质/耐压/偏压、反馈分压参数、电源域映射、间距、MOS 工作点）。没有声明时，只能跑 R08 这类可从文件直接推断的规则，并在报告中说明覆盖受限。

向用户索取声明时，只问规则真正需要的字段，不要一次问一大堆。参见 `references/rules.md` 的"输入"小节。

### Step 2 — 真实接入并取数

优先走 CLI 桥接（真实、可复核）：

```bash
python scripts/cli_bridge.py --project "<path>.eprj3" \
  --out bridge.json --workdir ./evidence
```

产物：`bridge.json`、`evidence/netlist_export.txt`、`evidence/bridge_evidence.json`。核对 `ok:true` 与 `invocations[].count/length`，失败则如实报错，不得用预设网表冒充。

CLI 不可用时，降级为本地只读解析：

```bash
python scripts/extract.py "<path>.eprj3" --out facts.json
```

### Step 3 — 合并事实与声明，跑审查

```bash
python scripts/audit.py --facts facts.json \
  --declared declared.json --out report.json
```

若 Step 2 用了 CLI 桥接，把 `bridge_evidence.json` 中的组件/网表信息并入 `facts.json` 再审查。

审查引擎按 `references/rules.md` 逐条执行 R01–R09，输出结构化 findings（rule / severity / confidence / title / evidence / suggestion / source）。

### Step 4 — 生成人读报告

把 `report.json` 转成 Markdown 报告，必须包含：
- 项目路径、运行时间、CLI 版本（若用了 CLI）、证据来源说明。
- 按严重度排序的 findings 表：规则号、严重度、标题、关键证据、建议。
- 每条 finding 展开"计算过程"（例如 `C_eff = C_nom × retention(bias_ratio)` 的代入值）。
- coverage 段：列出本次未覆盖的规则及原因（"输入未提供证据"）。
- 明确声明：本报告不替代 ERC/DRC，仍需在嘉立创EDA中跑一遍 DRC。

### Step 5 — 交付与留证

- 报告与 JSON 证据放在工作目录，不放进 `.eprj3` 工程目录。
- 记录运行命令、CLI 版本、模型名称与版本（若通过 Agent 宿主执行），供赛事"兼容性加分"核验。
- 演示时展示真实输入 → 真实输出 → 条件变化（改一个声明值）→ 结论变化。

## Resources

### scripts/
- `cli_bridge.py` — 通过 `lceda-pro` headless 会话在真实编辑器内 `invoke` eda.* API，导出网表与器件事实。**真实接入层**。
- `extract.py` — 只读解析编辑器原生网表 `editor_netlist.json`、`.esch2`（PART / ATTR / PIN / WIRE）与 `.epcb2`（OUTLINE 板框 / PAD / VIA / LINE 走线 / FILL 覆铜；按 `netName` 分组计算跨网络铜箔边缘间距与铜箔到板边距离）。
- `build_live_fixture.js` / `wire_live_fixture.js` — 在真实编辑器内建工程、放库器件、按真实引脚坐标连线、导出原生网表。
- `build_hv_fixture.js` — 在真实编辑器内建多网络铜板（三个网络各自带铜）并保存 `.epcb2`，用于 R07 跨网络实测的夹具。
- `audit.py` — 双门禁规则引擎，执行 R01–R09 + R07 跨网络铜箔实测，输出带证据来源与器件角色的 findings；测不出来的量输出 `unmeasured` 而非编造数值。

### references/
- `rules.md` — 规则库全文（每条的输入/计算/证据/严重度/置信度）。执行审查前必须读取。
- `eprj3-intro.md` — 嘉立创官方 `.eprj3` 文件夹格式说明（只读解析时参考）。

### assets/
- `declared_template.json` — 用户声明文件模板，按需复制填写。
- `report_template.md` — Markdown 报告模板。

## 已知限制（如实告知用户）

- CLI 不支持直接跑 SPICE 仿真；本 Skill 不做仿真。
- 本 Skill 不做几何 DRC、不做布局布线、不生成工程。
- 声明值（介质、偏压、目标电压、工作点）由用户提供；未提供时相关规则不执行，不会猜测。
- 保留率查表是保守下限，精确分析需厂家 DC-Bias 曲线。
