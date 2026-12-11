---
name: eda-preflight
description: This skill should be used when a user asks to check a 嘉立创EDA专业版 / EasyEDA Pro .eprj3 project for the physical quantities ordinary ERC/DRC cannot show — DC-Bias derating, surge voltage margin, FB divider drift, decoupling effectiveness, cross-domain shorts, creepage, netlist-style schematics, MOS SOA. It reads the real netlist and real PCB geometry (.epcb2) and reports each number with its calculation, so the user sees what to look at. Trigger phrases include "检查这块板", "出板前检查", "DRC 过了但会不会烧板", "电容降额", "安全裕量检查", "preflight an .eprj3 project". It works read-only via the real lceda-pro CLI and/or by parsing .eprj3 text, never mutating the user's project. It is NOT a pass/fail gate: it gives a parameter check, and rules whose evidence is missing stay explicitly unevaluated rather than being reported as passed.
agent_created: true
---

# EDA Preflight — 出板前参数级安全裕量审查

## Overview

`eda-preflight` 对嘉立创EDA专业版 `.eprj3` 工程做**参数级安全裕量审查**：找出 ERC/DRC 不会报、但会导致烧板或隐性失效的问题（电容 DC-Bias 降额、浪涌耐压不足、反馈分压温漂、去耦失效、跨电源域直连、爬电距离不足、网表画法、MOS SOA）。

定位边界（必须遵守，避免与官方工具重复）：
- 官方 DRC / easyeda-eprj3-skill 检查「连接是否符合规则」。
- 本 Skill 检查「参数是否落在物理边界内」。
- 二者互补，不互相替代；报告中不得声称"替代 DRC"。

## 前置条件（执行任何命令之前先确认）

本文件是**说明书**，不携带运行时。真正执行 `scripts/*.py` 的是宿主环境的解释器，所以**先确认解释器存在，再动手**：

| 检查 | 命令 | 通过条件 |
|---|---|---|
| 1. 找解释器 | 先 `python3 --version`；`command not found` 再试 `python --version` | 打印 `Python 3.10.x` 或更高 |
| 2. 自检整条链路 | `python3 scripts/preflight.py --self-check` | 打印 `OK`，并列 5 个 stage 全部可导入 |
| 3. 依赖 | 不需要执行 | **只依赖标准库，不要 `pip install` 任何包** |

**失败时的行为（硬性要求，不许静默）**：

- 两个命令都是 `command not found` → **停**。明确告诉用户「本机没有 Python，本工具需要 Python 3.10+，只依赖标准库」，给出 <https://www.python.org/downloads/>，然后结束本轮。**不许假装已检查、不许编造审查结果、不许降级成「看起来没问题」。**
- 版本低于 3.10 → **停**，报出实际版本号与要求版本，不要尝试运行（标准库行为与语法可能不同）。
- `--self-check` 返回非 0 → 把它的**原始输出**贴给用户，不要吞掉、不要只说自己「试过了」。

**命令里的 `python` 是占位符**：Windows 通常叫 `python`，macOS / Linux 新版通常只有 `python3`。下面所有命令若本机 `python` 不存在，**等价替换为 `python3`**。

## 铁律（违反即停止）

1. **只读**：绝不对用户 `.eprj3` 工程目录写入任何文件。`.eprj3` 与编辑器双向同步，并发写会损坏工程。所有产物写入独立工作目录。
2. **产物不进工具目录**：Skill 目录是**安装副本**，不是工作区。绝不在 Skill 目录、仓库目录或其子目录里生成 `*_preflight/`、`_unpack_*` 等产物目录——那会让 89MB 的技能目录变成垃圾场，也会让「技能已安装」和「仓库已更新」两件事互相污染。工具已内置守卫：在安装目录里跑会自动把产物改写到 `~/eda-preflight-runs/`，并在输出里说明改写原因。若你看到「产物目录：…（…改写到…）」这行提示，照它给的路径找报告。
2. **双门禁（不造假）**：① **位号门禁** — 每条 finding 的位号必须在真实网表中存在；② **器件类型门禁** — 从真实网表的 Manufacturer Part / Description 反推器件角色（LED / 电容 / 电阻 / 电位器 / MOS / IC），声明角色与之矛盾时拒绝输出并记入 `gate.rejected_findings`。声明文件只提供外部手册数据与电压/设计意图，绝不单独定义器件类型或间距。
3. **CLI 优先**：能用 `lceda-pro` 真实读到网表时，优先用 `scripts/cli_bridge.py`；CLI 不可用时用 `scripts/extract.py` 读取 `editor_netlist.json`（编辑器原生网表落盘）+ `.esch2` + `.epcb2`。无网表但有真实 PCB 几何时进入**纯几何模式**，只输出 `.epcb2` 自证的 R07 类结论；绝不接受空工程 + 纯声明出报告。R07 的间距只允许取自**声明的那一对网络各自的铜箔**，取不到就输出 `unmeasured`，不得用别的铜箔顶替。
4. **区分事实与推断**：`retention` 查表是保守估计，报告中必须标注"依厂家曲线浮动"。

## Workflow

### Step 0 — 默认动作：`--auto`，先出结论再谈细节

**默认就用 `--auto`。** 不要先问路径、先讲环境、先要声明文件，也不要先跑一个
会产生提问的流程。理由很实际：WorkBuddy 这类宿主**不一定能追问**——如果工具
停下来等一个人回答，而宿主没法把问题递出去，这次审查就半路晾住，只剩一个
没人看的中间目录。v0.7.0 之前正是这个失败模式：18 问 → 3 组必答 → 无人应答 →
流程停在半路。

```bash
# 找到工程（当前目录及子目录里的 .eprj3 工程目录 / .epro2 归档）
python scripts/preflight.py "<工程路径>" --auto
```

`--auto` 的契约（由 `scripts/skill_smoke.py` 逐条校验）：

| | `--auto`（默认） | `--answer`（交互补问时用） |
|---|---|---|
| 提问 | **不产生任何提问** | 列出合并后的必答问题 |
| stdout | **只有中文结论 + 要点 + 报告路径**（JSON 在 stderr） | 中文结论 + 问题 + 报告路径（JSON 在 stderr） |
| 缺证据的规则 | 用**保守默认**补齐可界界的部分并标注为假设；设计真值不补 | 提问问用户 |
| 报告首屏 | 大白话结论卡（红/黄/绿 + 四个关键数字） | 价值速览 + 覆盖范围 |
| 未评估项 | 移到报告末尾**「未评估与存疑项」折叠区** | 首屏可见 |

**决策树**（按顺序判断，命中即停）：

1. 用户说了「别问我」「直接跑」「全自动」「直接出结果」「我要结果」→ **`--auto`**。
2. 宿主**能追问**，且用户**明确表示愿意回答问题** → 走 `--auto` 拿结论，
   再按 Step 0.5 用 `--answer` 补问。
3. 宿主**不能追问**（无法把问题递给用户、或用户不在线）→ **`--auto`**，
   然后**直接汇报**，不要停在提问上。
4. 拿不准 → **`--auto`**。默认路径永远是不会卡住的那条。

**如果你不知道工程在哪**：先在用户提到的目录里找 `.epro2` 归档和含 `.eprj3`
描述文件的目录；找到多个就列出来让用户选，找到零个再问路径。

### Step 0-B — 汇报硬规则（违反即视为本轮失败）

工具跑完后，**必须读 stdout 的结论块，用中文汇报给用户**。以下每一条都是硬要求：

**必须包含（缺一条就是汇报不合格）：**

1. **结论** — 查出了什么，或为什么现在还下不了结论。
2. **风险条数** — 实测风险 N 条；有分级就带上分级（严重/高）。
3. **规则覆盖率** — 「规则覆盖 X/9」，并说明剩下几条**为什么没评估**。
4. **未评估项** — 哪几条规则因缺设计意图未评估。**未评估 ≠ 通过**。
5. **HTML 报告路径** — 完整路径，让用户能直接打开。
6. **免责声明** — 本审查不替代 ERC/DRC，仍需在嘉立创EDA里跑一遍 DRC。

**禁止：**

- ❌ **只甩文件路径**。「报告在 xxx.html」不算汇报——用户要的是结论，不是快递地址。
- ❌ **把「未评估」说成「通过」**。stdout 写「未发现确凿风险（部分规则缺设计意图，未评估）」时，
  你要说「已评估的规则没有发现确凿风险，另有 N 条规则因缺设计意图未评估」，
  **不许**说「检查通过」「没问题」「一切正常」。
- ❌ **把「疑似」说成实锤**。低置信度项在报告里标了「疑似·需人工复核」，
  汇报时要带上这个限定。
- ❌ **自己读 JSON 重新总结**。工具已经写好了中文结论块，**原样转述**。
  由你转述一定会丢掉严重度、漏掉位号，或者把「证据不足」说成「没问题」。
- ❌ **编造工具没输出的数字**。报告里没有的数，你不能说。

**推荐的汇报骨架**（照抄结构，填工具给的数）：

```
这块板查出 N 条需要处理的问题：<逐条：规则号 + 严重度 + 位号 + 怎么改>
另外算出 M 条物理事实（电容账本这类可直接看数的事实），在报告里能直接看。
规则覆盖 X/9，剩下 R03/R07/R09 因缺设计意图未评估——未评估不等于通过。
完整报告：<绝对路径>
说明：本审查不替代 ERC/DRC，仍需在嘉立创EDA里跑一遍 DRC。
```

### Step 0.5 — 需要补问时：一次问完 → 回灌 → 复跑

只有当**宿主能追问**、且上面的结论里有「要继续，需要你回答 N 个问题」时，
才走这一步。把那几个问题**一次问完**（它们已经按同类合并过了：一次回答覆盖
几十个位号）。然后：

```bash
# 1) 把用户的答案写回预填声明稿（不用让用户碰 JSON）
python scripts/apply_answers.py --draft <预填稿> --out <新稿> \
  --set dielectric=X7R --set vrated=16 --set net:+3V3=3.3 --set mos:Q7.i_rms=1.5

# 2) 用答案复跑，重新出报告
python scripts/preflight.py "<工程路径>" --declared <新稿> --html --answer
```

答案字段：`dielectric=` / `vrated=`（一次覆盖全部待填电容）、
`net:<网络名>=<电压>`、`mos:<位号>.i_rms=` / `.vds_peak=`、`fb:<位号>.vref=`。
写错的字段名会被拒绝并说明原因，不会静默忽略。

**答案回灌后，覆盖率会上升、问题会变少** —— 这是应该出现的现象。如果
重跑后覆盖率没变，说明答案没落到正确的字段上。

**如果工具说「不用你回答任何问题」，那就真的不用问** —— 20 块真实板实测
16 块零提问。剩下的只影响报告里的观察，不影响任何结论。

**降级路径**：任何一步卡住（用户不答、追问失败、`apply_answers` 报错），
**立刻退回 `--auto` 的结果并汇报它**，不要停在半路等一个不会来的回答。
`--auto` 的结论始终是可交付的。

### Step 0-C — 出错时怎么办（不许静默、不许编）

| 情况 | 动作 |
|---|---|
| 没有 Python / 版本 < 3.10 | **停**，报出实际版本与要求版本，说明本工具需要 Python 3.10+ 且只依赖标准库，给出 python.org 下载地址 |
| `--self-check` 非 0 | 把它的**原始输出**贴给用户，不要吞掉、不要只说"试过了" |
| 某个 stage 失败 | 如实说哪个 stage 失败、退出码多少，**不要**说"检查通过" |
| 退出码 1 | 这是「查出了 finding」，不是「工具崩了」。**先看 stdout 结论块**再决定怎么汇报 |
| 退出码 2 | 工具自身失败（输入不对、缺文件），**必须**如实报错，不许降级成「看起来没问题」 |
| 报告没生成 | 说清楚哪个 stage 失败、产物目录在哪，不要只说"报告已生成" |

### Step 1 — 确认输入

需要一样必需的东西：
- `.eprj3` 工程路径（文件夹或索引文件），或 `.esch2` 图页源文件。

可选：用户声明文件 `declared.json`（设计意图：反馈分压参数、电源域映射、高压场景电压、MOS 工作点）。
**没有声明也能审** —— 这是本 Skill 的默认路径：`connectivity.py` 从 `.esch2` 几何重建 pin→net，`infer.py` 从网表字段 + 重建连通性 + 料号解码三源交叉取参，自动得出介质/耐压/封装/阻值/电源域/IC 引脚归属。声明只用于补足**文件里读不出来的设计意图**（R03 / R07 电压 / R09 工作点）。

向用户索取声明时，只问规则真正需要的字段，不要一次问一大堆。参见 `references/rules.md` 的"输入"小节。

### Step 1.5 — 一条命令（推荐路径）

```bash
python scripts/preflight.py "<path>.eprj3" --html --fix --apply
# extract → connectivity → infer → audit → HTML 报告 → 改参数 → 自动复跑 → 再出一次 HTML
# 本机没有 python 时换成 python3（macOS/Linux 常见）；两者都没有见「前置条件」，停下并告知用户。
```

退出码：0 = 无问题，1 = 有 finding（可直接用于 CI 门禁）。

### Step 1.6 — 提问计划（批量，且只问能改变结论的）

工具内部把逐器件的提问合并成**板级批量提问**：同一个决策只问一次，
一次覆盖几十个位号。

```bash
python scripts/askplan.py --report <report.json>
```

输出分成两堆：

- `batched` / `must_ask_total` — **要问用户的**。判据是：这一问能解锁一条
  当前评估不了的规则。给用户看的是 `question` 那句话，不是 `refs` 列表。
- `notes` / `notes_total` — **不问的**。对应的规则本来就能评估，答了也只是
  锦上添花；这些仍然完整留在报告里，只是不占用用户的时间。

`blocked_rules_answered` 标出这一问能解锁哪条规则，**按它排序问**：
先问能解锁 R01/R03/R07/R09 的，最划算。

20 块真实板 v0.6.4 同口径实测（证据 `tests/evidence/question_triage_v064.json`）：audit 层 **187** 条 → askplan 合并 **108** 条 → 其中 **35 条必答**（1.75 条/板，答案能解锁 blocked 规则），其余 **73 条**进 `notes` 只留报告。注意 **12 条 / 16 板零提问是 v0.6.1 历史口径**：v0.6.3 网名恢复后 R03/R09 能提出具体问题，提问数随解析能力上升，两个版本口径不可混用。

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

零声明路径（推荐）：

```bash
python scripts/connectivity.py "<path>.eprj3" --out topology.json
python scripts/infer.py --facts facts.json --topology topology.json --out inferred.json
python scripts/audit.py --facts facts.json --inferred inferred.json --out report.json
```

若 Step 2 用了 CLI 桥接，把 `bridge_evidence.json` 中的组件/网表信息并入 `facts.json` 再审查。

审查引擎按 `references/rules.md` 逐条执行 R01–R09，输出结构化 findings（rule / severity / confidence / title / evidence / suggestion / source）。

**覆盖率必须基于实际可评估性判定**，不得照模板写死：每条规则声明自己依赖 `netlist` / `library` / `design_intent` / `geometry`，报告开头写「本板可自动评估 N/9 条，其余需设计意图」。

### Step 4 — 生成人读报告

优先出**单文件 HTML + SVG**（可自包含、可直接发出去）：

```bash
python scripts/report_html.py --facts facts.json --report report.json \
  --inferred inferred.json --topology topology.json --out report.html
```

若只需 Markdown，把 `report.json` 转成 Markdown 报告，必须包含：
- 项目路径、运行时间、CLI 版本（若用了 CLI）、证据来源说明。
- 按严重度排序的 findings 表：规则号、严重度、标题、关键证据、建议。
- 每条 finding 展开"计算过程"（例如 `C_eff = C_nom × retention(bias_ratio)` 的代入值）。
- coverage 段：列出本次未覆盖的规则及原因（"输入未提供证据"）。
- 明确声明：本报告不替代 ERC/DRC，仍需在嘉立创EDA中跑一遍 DRC。

### Step 4.5 — 给出可执行的改法（可选但推荐）

```bash
python scripts/fix.py --report report.json --facts facts.json \
  --inferred inferred.json --out fixes.json --md fixes.md   # 建议
python scripts/fix.py ... --apply                              # 应用参数级修复并复跑
```

每条建议必须带 `current` / `target` / `arithmetic` / `also_consider`，不能只写"建议加大耐压"。
**需要改板的（几何、封装、画法）如实列入 `board_edits_needed`，不计入"已修"。**

### Step 5 — 交付与留证

- 报告与 JSON 证据放在工作目录，不放进 `.eprj3` 工程目录。
- 记录运行命令、CLI 版本、模型名称与版本（若通过 Agent 宿主执行），供赛事"兼容性加分"核验。
- 演示时展示真实输入 → 真实输出 → 条件变化（改一个声明值）→ 结论变化。

## Resources

### scripts/
- `cli_bridge.py` — 通过 `lceda-pro` headless 会话在真实编辑器内 `invoke` eda.* API，导出网表与器件事实。**真实接入层**。
- `extract.py` — 只读解析编辑器原生网表 `editor_netlist.json`、`.esch2`（PART / ATTR / PIN / WIRE）与 `.epcb2`（OUTLINE 板框 / PAD / VIA / LINE 走线 / FILL 覆铜；按 `netName` 分组计算跨网络铜箔边缘间距与铜箔到板边距离）。
- `connectivity.py` — 从 `.esch2` **几何**离线重建 pin→net（共享端点=连接；T 型=连接；交叉=不连接；同名网络标签=同一网络）。允许通过 0R/磁珠/同名网络串联元件传播连通性。
- `infer.py` — 零声明路径的核心：从网表字段 + 重建连通性 + 料号解码**三源交叉验证**（库 > 网表 description > 料号），产出介质/耐压/封装/阻值/电源域/IC 引脚归属，以及**基于证据**的规则覆盖率。
- `library_lookup.py` — 真实库器件 API 查询与参数解析（介质/耐压/容值/阻值/功率/MOS 字段）。
- `audit.py` — 双门禁规则引擎，执行 R01–R09 + R07 跨网络铜箔实测，输出带证据来源与器件角色的 findings；测不出来的量输出 `unmeasured` 而非编造数值。
- `fix.py` — `--suggest-fix` / `--apply`：把 finding 转成可执行改版清单，参数级修复自动回灌并复审。
- `report_html.py` — 单文件自包含 HTML + SVG 报告（板框/铜箔/实测标注线/比例尺/findings 表）。
- `preflight.py` — 一条命令跑完整条链路（extract → connectivity → infer → audit → HTML → fix → 复跑）。`--answer` 额外输出一段可直接转述给用户的中文回答（不含 JSON）；`--emit-declared` 输出预填声明稿；`--profile <json>` 复用跨板设计档案（网名电压/料号参数声明一次，多板复用）。
- `profile.py` — 可选跨板设计档案：只按**显式条目**命中（网名逐字匹配、料号规范化匹配），不猜、不模糊归一；与板上已知证据冲突时拒绝并记录；陌生板/未命中项保持原有逐板提问，功能零退化。用户 `--declared` 的值永远覆盖 profile。示例见 `examples/profile.example.json`。二十板实测见 `tests/evidence/profile_reuse.json`。
- `askplan.py` — 把逐器件提问合并成板级批量提问并分级（v0.6.4 二十板实测：187 → 合并 108 → 必答 35，位号一个不丢，见 `tests/evidence/question_triage_v064.json`），标出每问能解锁哪条规则。
- `apply_answers.py` — 把用户的回答按显式字段写回声明稿（`dielectric=` / `vrated=` / `net:X=` / `mos:X.i_rms=` / `fb:X.vref=`），用户全程不接触 JSON。
- `bench_board.js` / `build_bench_board.py` — 规格驱动的**已知合规板**构建器：在真实编辑器内建板，用编辑器自身网表逐脚自检。
- `bench.py` — 假阳性回归台：任何一条报出来就是 FP，回归时卡住。
- `decoder_check.py` — 料号解码器与真实器件库逐项比对。
- `run_tests.py` — 机械断言套件（真实夹具、真实数字；条数随护栏增加，以 `python scripts/run_tests.py` 实时输出为准，v0.7.0 为 158/158）。
- `auto_mode.py` — 全自动模式的核心：保守默认声明（只补可界界的空缺，全部留痕标注）与大白话判定/摘要。
- `make_evidence.py` — 一条命令重生成 `tests/evidence/` 全部证据。
- `record_v070_regression.py` — 从真实运行产物重生成 `tests/evidence/v070_taishan3m/regression_v070.json`（泰山派3M 只读回归摘要），手写证据一律换成脚本生成。
- `skill_smoke.py` — **命令契约自检**：逐条验证本文件承诺的行为（`--auto` 不提问、stdout 无 JSON、`--answer` 一次问完、退出码语义、产物不进技能目录）。**改完 SKILL.md 或 preflight 的参数后先跑它**，17/17 才算契约没破。录视频前也跑一次。
- `sync_skill.py` — 把仓库的运行时子集同步到已安装技能目录，并做哈希校验（`--check` 只查不改、`--sync` 复制、`--clean` 清运行产物、`--list` 打印子集）。技能目录与仓库漂移时用它收敛。
- `model_check.py` / `model_check_all.py` — 跨厂商实测与记分板。

### bench/
- `specs/*.json` — 已知合规板的**规格文件**（源）：器件、网络、每个引脚接哪条网。
- `cases/*/` — 编辑器内建出的真实 `.esch2` / `.epcb2` / `editor_netlist.json`。

### references/
- `rules.md` — 规则库全文（每条的输入/计算/证据/严重度/置信度）。执行审查前必须读取。
- `eprj3-intro.md` — 嘉立创官方 `.eprj3` 文件夹格式说明（只读解析时参考）。

### assets/
- `declared_template.json` — 用户声明文件模板，按需复制填写。
- `report_template.md` — Markdown 报告模板。

## 已知限制（如实告知用户）

- CLI 不支持直接跑 SPICE 仿真；本 Skill 不做仿真。
- 本 Skill 不做几何 DRC、不做布局布线、不生成工程。
- 介质/耐压/封装/阻值/功率已能自动取参（三源交叉验证）；但 **R03 / R07 的电压场景 / R09 工作点**属设计意图，文件里读不出来，需用户提供；未提供时这些规则不执行，报告里明确列为「需设计意图」，**不会当成"已通过"**。
- R06 只对**真的直连**（同名直连、经 0R/磁珠串联）判定；经 LDO/电容等多端器件的**耦合**判 FP。
- R05 只对**含 IC 引脚**的网络判浮空。
- 保留率查表是保守下限，精确分析需厂家 DC-Bias 曲线。
- R07 只在声明的两个网络都真有铜箔时给数值，否则输出 `unmeasured`。
