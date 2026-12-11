# eda-preflight · 出板前参数级安全裕量审查

![ci](https://github.com/pjx202/eda-preflight/actions/workflows/ci.yml/badge.svg)

> **DRC 清零 ≠ 能点亮。**
>
> ERC/DRC 回答"连接是否符合规则"，`eda-preflight` 回答"参数是否落在物理边界内"。

**参赛话题**：#嘉立创EDA AI生态热身赛

> **演示视频**：[**待录入 — 提交作品前把录屏链接替换到这里**](https://github.com/pjx202/eda-preflight)（仓库链接仅作占位，请勿当视频用）

<img src="assets/demo.svg" alt="WorkBuddy 对话演示：一句话触发审查，自动给出中文结论" width="680">

**三个可运行案例**（clone 后直接跑；无需工程文件、无需网络、无需账号）：

| 输入（仓库自带） | 命令 | 预期结果 |
|---|---|---|
| `tests/fixtures/live_project` · 含真实违规 | `python scripts/preflight.py tests/fixtures/live_project --declared tests/case2_unsafe/declared.json --out /tmp/case1` | 命中 **R01/R07/R09**，退出码 **1**，报告给出位号与证据来源 |
| `tests/fixtures/hv_clearance_pcb` · 9.454mm 合规对照 | `python scripts/preflight.py tests/fixtures/hv_clearance_pcb --declared tests/fixtures/hv_clearance_pcb/declared_hv_safe.json --out /tmp/case2` | **0 finding**，退出码 **0**（低置信度坐标疑似不触发失败） |
| `tests/fixtures/real_nfc_pcb` · 真实板零声明 | `python scripts/preflight.py tests/fixtures/real_nfc_pcb --auto --out /tmp/case3` | **全程零提问**，stdout 只有中文结论 + 报告路径 |

---

## 在 WorkBuddy 里三步用起来

**① 装成技能**（一次性）：把仓库克隆下来，同步到 WorkBuddy 的技能目录。

```bash
git clone https://github.com/pjx202/eda-preflight.git
cd eda-preflight
python scripts/sync_skill.py --sync --clean
```

这条命令把**运行时子集**（scripts / references / assets / examples / 规则表 / 文档，
60 个文件）复制进 `~/.workbuddy/skills/eda-preflight/`，并清掉历史上误写进去的
运行产物。它**不会**复制 70MB 的证据转储——技能目录是给人用的，不是开发环境。
校验漂移用 `python scripts/sync_skill.py --check`（只查不改，有差异退出码 1）。

**② 说一句人话**（每次）：

> 「帮我检查一下这块板子 <工程路径>」

**③ 拿到结论**：Agent 跑完会自动把结论讲给你听——查出了什么、覆盖率多少、
哪几条规则没评估、报告在哪，然后**不会**说"检查通过"，因为没评估过的规则
不算通过。

不需要 Python 依赖（只用标准库）、不需要声明文件、不需要手动填表。

### 一句话演示（视频主镜头就是这段对话，不是命令行）

```
用户：帮我看看这块板能不能打板 D:\嘉立创活动\ProPrj_立创·泰山派3M.epro2
Agent：这块板查出 0 条需要处理的问题。
       规则覆盖 6/9，R03/R07/R09 因缺设计意图未评估——未评估不等于通过。
       另外算出 4 条物理事实（VCC 上 40 颗电容标称 283.2µF，通电后有效 90.6µF，
       保持率 32%），在报告里能直接看数。
       完整报告：C:\Users\<你>\eda-preflight-runs\...\report.html
       说明：本审查不替代 ERC/DRC，仍需在嘉立创EDA里跑一遍 DRC。
```

### 模型在环的边界（这条很重要）

这个工具**不靠模型判安全**。分工是写死的：

| 谁 | 做什么 | 不做什么 |
|---|---|---|
| **确定性 Python 内核** | 全部判定：几何测量、偏压降额查表、阈值比较、门禁、证据留痕 | — |
| **模型（WorkBuddy Agent）** | 编排：找工程、跑命令、选模式；解读：把结论讲成人话；问答回灌：把用户的答案写回声明稿 | **不产生任何安全数值**——不估容值、不算间距、不判裕量、不编阈值 |

所以：

- 断言逐条锁死规则行为，**数量以 `python scripts/run_tests.py` 实时输出为准（当前 176）**，CI 在 Python 3.10 与 3.12 上都跑；
- 换一个模型，**结论不变**——因为结论根本不是模型算的；
- 报告里每个数字都能追到它的来源文件与计算式（`evidence` 字段自带）；
- 工具会**拒绝**在证据不足时给结论（双门禁），"测不了"就写"未评估"，不写"通过"。

模型在这个工具里的角色是**翻译器和搬运工**，不是裁判。

---
> **关于版本号**：本文出现的 `v0.6.4` 是**20 块开源板冻结证据的生成版本**（SHA-256 逐块锁死，不随工具升级重跑，便于复核）；`v0.7.1` 是**当前工具版本**（v0.7.0 新增 `--auto` 全自动模式并修复三个实测缺陷；v0.7.1 修 Skill 主线：默认路径改为 `--auto`、产物不再写进技能目录、新增同步脚本与命令契约自检）。两者描述不同对象，不是口径漂移。

| 数据：开源 CyberDuck 板的两套坐标实测（诊断图，按真实 bbox 重排） | 结论：同一块板的结论区 + 门禁区（真实报告截图） |
|:---:|:---:|
| ![两套坐标](docs/report-preview.svg) | ![结论与门禁](docs/report-verdict.png) |

**左图证明什么**：这是从 `.epcb2` 真实 bbox 画出的诊断图：OUTLINE 主环 `x[-721,696]`、铜箔 `x[-94,4013]`，交集为空、铜中心落在框外——所以板边间距判 `unmeasured`，不拿假板框算 `-34mm`。同一份文件里 7 个 OUTLINE 图元（主环/R 矩形/4 个圆孔）也从未被拼成一个多边形。
**右图证明什么**：同一块开源板：`0 条 · 无可判定结论`（`indeterminate`），「4/9 条规则由工程文件自动评估」与「未经检验不等于通过」同时可见；门禁区逐条写下**被拦下**的 2 条结论及理由——R06 那 6 个位号只是通过去耦电容耦合，不是短路；R07 是板框与铜箔坐标范围不重叠，板边间距无从判定。原始工程不进仓库，证据只有本报告与诊断图。

**30 秒复现**（两条命令：先看一条真风险，再看证据不足时长什么样）：

```bash
git clone https://github.com/pjx202/eda-preflight.git && cd eda-preflight

# ① 带设计意图 → 1 条 critical：HV_BUS↔GND 实测 1.27mm < 要求 2.0mm
python scripts/preflight.py tests/fixtures/hv_clearance_pcb \
  --declared tests/fixtures/hv_clearance_pcb/declared_hv.json --html
# 打开 ./hv_clearance_pcb_preflight/report.html

# ② 同一块板，不给设计意图 → indeterminate（只评估 1/9 条），不是"没风险"
python scripts/preflight.py tests/fixtures/hv_clearance_pcb --html --out hv_no_declared
# 打开 ./hv_no_declared/report.html，两份报告可以并排看
```

产物落在**当前目录**的 `./<工程名>_preflight/`，不会写进你的工程目录（`.eprj3` 与编辑器双向同步，工具全程只读）。

`verdict.state` 有四种取值：`findings` 有实测风险、`indeterminate` 证据不足未判定、`clear` **九条规则全部评估过且都没命中**（严格态，缺设计意图的板不会出现）、`clear_core` **测量类核心项（R01/R02/R03/R07/R08/R09）≥半数已评估且全部未命中**。规则按**证据类型**分级，不按命中比例：测量类（有物理量/器件参数+标准阈值）才进 `findings` 并可阻塞；推断类（R04/R05/R06，靠网络名/连通性推断）**完全不进 findings**，只作为带完整证据的人工核对提问列出，不进核心判据。报告首屏先给「实测风险 N + **物理观察 N** + 待你确认 M + 规则覆盖 X/9」四项交付价值，再显示状态标签。**物理观察是零输入答案**：对每个已知电压的电源网络，用板上真实器件的介质/耐压/偏压算出「标称合计 → 偏压后有效」的账本、列出主要衰减源位号，并给出量化后的改法选项（明确标注「选项（非结论）」，是否必要由你的纹波/瞬态目标决定）。它不进 `findings`、不计入待确认——不再把最值钱的数字藏进"请补充目标容值"的提问里。R05 的标注基线见 [`docs/known-limitations.md`](docs/known-limitations.md) 的"假阳性基线"——数字全部来自人工标注，不预设。

## 一句话说明

**DRC 之后，把电容、间距、工作点这些看不见的物理量摊开给你看；缺的参数，一次问完。**

面向嘉立创EDA专业版 `.eprj3` 工程目录或 V3 `.epro2` 归档的 WorkBuddy Skill / 命令行工具：读取**真实编辑器导出的网表**与**真实 PCB 几何**（`.epcb2`），执行 9 条参数级安全裕量规则（R01–R09），输出带计算过程、带真实器件定位、带复现命令的审查报告。

**它给的是「参数体检」，不是「审查通过 / 不通过」**：20 块真实板同口径重跑（v0.6.4，SHA-256 逐块一致）里，
0 块能拿到严格 `clear`（9 条规则全评估），2 块有实测风险，4 块 `clear_core`（测量类核心项已评估且全部未命中），
其余 14 块是 `indeterminate`（证据不足，**不是没问题**）。原因是 R03/R07/R09 需要设计意图；
早期版本「29% 引脚触点无网名」是**修复前基线**，v0.6.4 已从板级真实网表恢复 5364 → 22（99.6%，见
`tests/evidence/network_recovery.json`）——网名只解决「看不见链」，Vref/Vout/I_rms 仍是设计意图，只能问。
不是板子都干净。详见 [`docs/known-limitations.md`](docs/known-limitations.md)。
**不替代 ERC/DRC，也不构成设计放行依据。**

**「0 块 clear」不是没结论，是判据严格 + 真抓到了问题。** 严格 `clear` 要求 9/9 条全评估，开源板普遍缺
Vref / Vout / I_rms 这类设计意图，所以拿不到——但同一批板里工具**实测抓出 2 条 R07 high**，都是真实
`.epcb2` 铜箔几何测量（非推断、非网络名猜测），详见
[`tests/evidence/r07_real_board_findings.json`](tests/evidence/r07_real_board_findings.json)（SHA 逐块一致）：

| 开源板 | 对象 | 实测铜到板边 | 要求 | 缺口 |
|---|---|---|---|---|
| FOC 力反馈方向盘手柄（B05） | GND 网络**过孔** | **−0.192 mm**（负值＝铜已越过板框） | ≥ 0.25 mm | 0.442 mm |
| STM32 智能桌面宠物（B11） | GND 网络**焊盘** | **0.155 mm** | ≥ 0.25 mm | 0.095 mm |

这两条是「证据不足 ≠ 没问题」的反面实证：工具不是只能说不知道，它在别人没注意的接地铜箔上量出了越界。

**输入格式**：直接传 `.eprj3` 目录或 `.epro2` 归档（自动解包到临时目录，绝不写回工程）。编辑器 4.1.126 起的单文件 `.epru` 归档同样支持：焊盘不在 PCB 文档里，而是按 `COMPONENT` 位置 + `PAD_NET` 网络从 69 个封装库文档里展开成板上焊盘——**且必须减去封装自己的 `CANVAS.originX/originY`**，因为焊盘存的是画布坐标、器件位置指向画布原点，漏减会让整块封装平移（实测 289.9mil，足以让螺丝盘压到信号盘上）。同一份归档里**原理图页不含引脚记录**：引脚在 `SYMBOL` 文档里按库件存一份，放置后的器件只提供原点与旋转，所以 pin→net 要按「符号库引脚 × 器件位置」重建（4 页实测 1293 个引脚触点、120 条网络）；器件参数（容值/耐压/封装/料号）则在 `DEVICE` 文档的 META 里，必须并进实例属性，否则参数类规则看到的是 253 个匿名器件。旧版单文件 `.eprj2` / `.eprj` 由 `harvest_eprj2.py` 通过嘉立创官方 CLI 读出编辑器原生文档源码（不碰私有 blob），一条命令出报告：

```bash
python scripts/harvest_eprj2.py <工程.eprj2> --report
```

**不填 `declared.json` 也能审**：工具从 `.esch2` 几何重建连通性，四层自动取参（L1 料号/库 → L2 网络名 → L3 稳压器输出传播 → L4 分压/MOS 拓扑反推），陌生板丢进来直接给「本板可自动评估 N/9 条」。结论可一键转成**可执行改版清单**并自动复跑，输出**单文件 HTML + SVG 报告**。

**规则总数 9 条，能自动评估几条，取决于这块板本身带了多少信息**——四个实测点，全部可在仓库里复核：

| 板 | 可自动评估 | 出处 |
|---|---|---|
| STM32 最小系统（网表齐全、料号带参数） | **6/9** | `tests/evidence/coverage_matrix.json` |
| 5V→3.3V LDO 电源板 | **4/9** | 同上 |
| N-MOS 负载开关 | **2/9** | 同上 |
| 完全没有设计意图的陌生板（= 首屏 ② 那条不带 `--declared` 的命令） | **1/9** | `tests/fixtures/hv_clearance_pcb` 实跑 |

其余逐条标「未评估」，**未评估不等于通过**。报告的 `verdict.state` 明确区分四态：`findings` 有实测风险、`indeterminate` 证据不足未判定、`clear` 九条全评估且都没命中、`clear_core` 测量类核心项干净但全规则未占满——**部分评估永远拿不到严格的 `clear`**；`clear_core` 只覆盖测量类，推断类 R04/R05/R06 与缺设计意图的规则都单列、不算通过。

它补的是 DRC 的盲区——**电气连接完全正确、但物理参数越界**：反馈基准接在高频回流路径上、高压启动电阻贴着板边、X5R 电容在偏压下掉 70% 容值、AI 生成的原理图满屏网络标签却没有一根真线。

## 两道硬门禁

1. **位号门禁**：每条 finding 引用的位号必须能在真实网表中找到；幽灵位号拒绝输出并记入 `gate.rejected_findings`。
2. **器件类型门禁**：声明说 C1 是电容，但网表里 C1 的真实料号是 `1615-TLED-共阴`（LED）——拒绝该 finding 并记录矛盾。角色从料的真实字段反推，**不允许声明单独定义器件类型**。

证据可逐字回查：`tests/evidence/case2_unsafe.report.json`（C1 被拒）、`case3_ghost.report.json`（`GHOST_999` 被拒，0 finding）。

## 零声明四层推断（L1–L4）

| 层 | 从哪来 | 拿到什么 | 不做什么 |
|---|---|---|---|
| L1 | 料号 / 器件库 / 网表 description | 容值、介质、耐压、阻值、封装（**三源交叉验证**，不一致记入 `decoder_disagreements`，绝不静默替换） | 未验证私有码不猜数值；三星 CL 5/5 对库核对，另支持国巨 CC/AC、风华/国产 0402xxx |
| L2 | 网络名 | 确定写法（`+3V3`、`1V2`、`VDD_1V5`）的工作电压 | 模糊名（`AVDD`、`VDD_CORE`）不硬猜，留给 L3 |
| L3 | 稳压器 datasheet 字段 + 真实连通图 | 固定输出沿 VOUT 脚传播到整条网的电容；网络名与稳压器冲突时**两侧都不用**，只问一个数 | 可调范围（`0.8~3.3V`）与料号后缀不反解 |
| L4 | FB 分压拓扑 / MOS 漏极网络 | 分压阻值、Vref、目标 Vout、Vdss、Rds(on)、Vds 峰值 | **SOT-23 不能单独当 MOS 判据**（LDO 同封装），必须有 datasheet 标记或 G/D/S 引脚名 |

实测：把 `known_good_ldo` 网络名改成 `NET_A/NET_B/NET_C`，C2/C3 仍自动得到 3.3V，只在 C1 上问 1 个数；构造 100k/10k 分压零声明算出 Vout=6.6V（误差 32%）并判出 R03；AO3400A 的 30V/27mΩ/sot23 全自动，只剩工作电流问一次。

## 30 秒复现

```bash
cp -r eda-preflight ~/.workbuddy/skills/          # 装成 Skill（Windows: %USERPROFILE%\.workbuddy\skills\）
python scripts/preflight.py --self-check          # 先确认解释器能跑整条链路，打印 OK 再往下
python scripts/preflight.py <工程目录或归档.epro2> --html --fix --apply
python scripts/run_tests.py                       # 断言数以实时输出为准（当前 176）
python scripts/bench.py --verbose                 # 期望 3/3 合规板静默
python scripts/preflight.py --batch <工程目录> --csv batch.csv --fail-on critical   # 批量审查 + CI 门槛
python scripts/preflight.py <工程目录或归档.epro2> --auto   # 全自动：全程不问，stdout 直接给结论 + 报告路径
```

命令里的 `python` 是占位符：**Windows 通常叫 `python`，macOS / Linux 新版通常只有 `python3`**，不存在就整条替换。两个都没有 → 本工具跑不了，装一个 Python 3.10+ 再来（见下条）；此时任何"审查通过"都不成立。

无第三方依赖（Python 3.10+，CI 在 3.10 与 3.12 上跑，**不需要 `pip install` 任何东西**）；CLI 取数需嘉立创EDA专业版 4.1.79+。夹具证据由 `python scripts/make_evidence.py` 一条命令重生成；开源板证据来自公开 `.epro2` 实测，原始工程不入库，SHA256 与复现命令见 `tests/evidence/open_platform/source.json`。逐条复现命令与每步期望数字见 [`tests/README.md`](tests/README.md)。

**不联网也能跑**：9 条规则是纯规则引擎，不需要网络或任何 API key；LLM 只用于解释与追问，模型挂了规则结论照旧。

## 作为 Agent Skill 使用（推荐路径）

**Agent 闭环（每一步都可复现）**：

```
自然语言触发 → CLI 执行（只读 .eprj3/.epro2）→ --auto 拿结论 → Agent 中文汇报
   →（宿主能追问且用户愿答）→ apply_answers 回灌声明 → 自动复跑 → 单文件 HTML 报告
```

模型参与的是「触发 / 转述 / 追问 / 回灌」这段对话闭环，规则判定与几何测量由纯 Python 规则引擎完成——
所以模型换厂商、甚至临时不可用，结论照旧不变（可复现运行记录在
[`docs/model-compatibility.md`](docs/model-compatibility.md)：**5 家厂商 API 全过 + 负面对照 + DeepSeek 402 余额不足如实记为未通过**，同一版冻结样例 + 四项机械断言）。

用法是**说一句话**，不需要知道有 Python、有脚本、有命令行：

```
1. 把本仓库同步成技能（一条命令，见文首「三步用起来」）
   python scripts/sync_skill.py --sync --prune --clean
2. 对 Agent 说：「帮我检查一下这块板 D:\work\我的板.eprj3」
   （也可以说「这块板出板前有什么风险」，触发词见 SKILL.md 的 description）
3. Agent 跑完 CLI，把结论讲给你听：查出了什么、覆盖率多少、哪几条规则没评估、
   报告在哪，并明确说明本审查不替代 DRC
```

Agent 侧的触发条件、只读约束、**默认 `--auto` 决策树**、**汇报硬规则**，
全部写在 [`SKILL.md`](SKILL.md)；它不新增任何能力，只是把上面的 CLI 调用包成对话入口。

**安装与漂移**：`sync_skill.py` 只复制**运行时子集**（脚本 + 规则库 + 夹具 + 文档），
不复制工作副本里 70MB 的证据转储——技能目录是给人用的，不是开发环境。
`--check` 会用哈希逐文件比对，漂移就退出码 1：

```bash
python scripts/sync_skill.py --check      # 只查不改
python scripts/sync_skill.py --sync --prune --clean   # 同步 + 清陈旧文件与运行产物
```

**产物不进技能目录**：工具检测到自己在安装目录里运行时，会把产物自动改写到
`~/eda-preflight-runs/`，并在输出里说明改写原因。技能目录只读不写。

**但要说清一件事：Skill 是说明书，不是运行时。** `SKILL.md` 本身不执行任何代码，真正跑 `scripts/*.py` 的是**宿主环境的解释器**。所以"要不要装 Python"的正确问法是"跑这个 Skill 的环境里有没有 Python 3.10+"：

- WorkBuddy / 豆包这类本地 Agent：宿主自带解释器，用户全程不用装（本文档实测环境为 Python 3.13）。
- 纯云端 Agent、或只装了 `python3` 的 macOS / Linux：命令里的 `python` 要换成 `python3`。
- 两者都没有：**跑不了**。此时 `SKILL.md` 要求 Agent 停下并明确告诉你缺 Python，**不许静默失败、不许给出一份"看起来没问题"的结论**——这也是本工具对用户唯一的承诺：不知道就说不知道。

### 调用边界（`SKILL.md` 固定）

- **输入**：`.eprj3` 目录 / `.epro2` 归档 / 旧版 `.eprj2`（先走 `harvest_eprj2.py`）。
- **输出**：`report.json`（结论）、`report.html`（人读）、`fixes.json`（改版清单）。
- **不作弊**：不手工补位号、不替用户填设计意图；缺证据写 `unmeasured`，只问一个精准问题。
- **可回查**：每条 finding 带 `measurement_basis` 与复现命令。
- **不碰工程**：全程只读，任何产物写到独立工作目录。
- **默认不问**：`SKILL.md` 的默认命令是 `--auto`，不产生提问——宿主不一定能追问，
  停在提问上就等于这次审查白跑。宿主能追问时，才走 `--answer` 补问再回灌复跑。
- **汇报有硬规则**：结论 / 风险数 / 覆盖率 / 未评估项 / 报告路径 / 免责声明，六项缺一不可；
  **禁止**只甩文件路径，**禁止**把"未评估"说成"通过"，**禁止**把"疑似"说成实锤。
- **契约可验**：`python scripts/skill_smoke.py` 逐条验证上面这些承诺（17/17）。

官方专用 Agent 开放后，适配只在输入层（工程来源），规则与证据门禁不变。

## 全自动模式（`--auto`）：没人能回答问题时，工具也要给出结论

用户说「直接检查」「别问我」「跑一下看看」时，交互式提问就是失败——Agent 问不出、
用户答不上，流程卡在一半，板子永远拿不到结论。`--auto` 就是为这种场景存在的：

```bash
python scripts/preflight.py <工程目录或归档.epro2> --auto
```

它的行为是：

- **全程不问、不等 stdin**，不输出任何「需要你回答 N 个问题」的交互段。
- **stdout 只有一段大白话**：第一行是判定（`未发现确凿风险` / `发现 N 条需处理风险` /
  `已测规则未发现确凿风险（部分规则缺设计意图，未评估）`），随后 3–5 条要点，最后给报告路径。
  JSON 移到 stderr，Agent 不需要解析任何结构。
- **自动跑零声明路径**并自动生成 `declared_draft.json`（工具能推导的都填好了）。
- **报告首屏**新增大白话结论卡：红/黄/绿状态 + 四个关键数字 + findings 大白话表。
  低置信度或工具自述「疑似非缺陷」的项，标为 **疑似·需人工复核**，不写成实锤。
- **未评估项移出首屏**：缺设计意图的规则、被门禁拦下的结论、电压冲突、标签冲突，
  全部收进报告末尾的「未评估与存疑项」折叠区，逐条写清缺什么、为什么没测、不影响哪些结论。
  **证据 JSON 完整保留**，只是不再挡在结论前面。

### 保守默认的边界

`--auto` 会用最不利条件补齐一部分空缺，但**只补「可以界定」的空缺**：

| 字段 | `--auto` 的做法 | 依据 |
|---|---|---|
| 电容介质 | 缺失时按最差 `X5R` 假设 | 留痕标注 `_dielectric_basis`，报告里写明「保守默认假设，非设计真值」 |
| 电容耐压 | 轨电压**已知**时按 2× 估算 | 留痕标注 `_vrated_basis`；轨电压未知则**不猜** |
| R03 的 Vref / 目标 Vout | **绝不代填** | 设计真值，只能由设计者给 |
| R07 的高压场景电压 | **绝不代填** | 工程里不存在这个参数 |
| R09 的 I_rms / Vds 峰值 | **绝不代填** | 需查数据手册 |

**保守假设只能界定缺口，不能伪造真值。** 一个被标注的假设比一个静默的猜测诚实得多：
它让「板子确实没问题」和「工具没测过」在报告里分得清清楚楚。

> v0.7.0 起，电压证据冲突的电源轨**不再产出容值账本**（此前会拿冲突中的一侧电压去算，
> 得到一个看起来像实测的数字）。该轨改为在报告里标注「存疑：电压证据冲突」。

## 证据表

**来源可核验**：

| 层 | 来源 | 文件 |
|---|---|---|
| 真实接入 | `lceda-pro invoke --ext-uuid eda` 编辑器内跑 JS（真实版本 4.1.93） | `tests/evidence/live_build_raw.txt` |
| 原生网表 | `eda.sch_Netlist.getNetlist()`，36,521 字符 / 6 器件 | `tests/fixtures/live_project/editor_netlist.json` |
| 真实 PCB 几何（开源工程） | OSHWHub 开源 CyberDuck 板 `.epro2` 内 `PCB1.epcb2`（1.26MB） | `tests/evidence/open_platform/source.json` |
| 4.1.126 单文件归档实测 | 253 个器件 / 4 页原理图重建出 120 条网络、1293 个引脚触点 / 1065 个展开焊盘 / **0 个负间距**、板框覆盖 100% → 几何门禁 trusted、9 条规则可自动评估 6 条 | `tests/evidence/open_platform_126/summary.json` |
| 开源板审查报告 | 19 器件 / 25 铜网络 / 0 条 finding / 14 个负值归零 / 板边 unmeasured | `tests/evidence/open_platform/report.json` |
| 多网络铜板 | 真实编辑器内用 `eda.pcb_Primitive*` 建（34KB，3 网络各有铜） | `tests/fixtures/hv_clearance_pcb/` |
| **星火计划开源板批量实测（20 块）** | 用户从嘉立创开源平台下载的 20 个 `.epro2`，改前（v0.5.1）：7 块 indeterminate、13 块有 finding（共 31 条）、0 超时、**0 块 clear**；改后（v0.6.4，同一批 SHA-256 逐块复核）：2 块 findings（R07 实测越界，阻塞）、14 块 indeterminate、4 块 clear_core、0 块 clear（严格 9/9）；**finding 总数 31→2、R05 命中 9→0 块板**，另产出 **22 条零输入物理观察、覆盖 12 块板**、187 条待确认提问。网名恢复另计：18246 触点中 5364 个空网名恢复 5342 个（99.6%），剩 22 个不编造，逐板明细见 `tests/evidence/network_recovery.json`。0 clear 源于 `clear` 严格要求 9/9 全评估，而 R03/R07/R09 需设计意图——**是定义严格，不是工具失效**；4 块 clear_core 是网名恢复后测量类核心项（6 项中至少 3 项）真实可评估且无命中，未评估项仍列在报告里。13→2 块 findings 是因为 R04/R05/R06 不再进 findings、R01 降额改为观察项（物理事实与位号仍在报告里）。逐块对照见 `tests/evidence/comparison_20boards.json` | `tests/evidence/real_boards_batch.json`（改前）/ `tests/evidence/comparison_20boards.json`（改后）/ `tests/evidence/network_recovery.json`（网名恢复） |

**结论可重跑**：

| 检查项 | 结果 |
|---|---|
| case2_unsafe 真阳性 | 6 findings（critical 1 / high 5），全部绑定真实位号 |
| case1_safe + 3 块合规板 | 0 findings（bench 3/3 全静默） |
| **R07 跨网络实测** | HV_BUS↔GND **1.27mm** < 2.0mm → critical，来源真实铜箔几何 |
| **R07 合规对照** | 同块板 HV_AUX↔GND **9.454mm** ≥ 2.0mm → 0 findings |
| **R07 诚实边界** | 开源 CyberDuck 板板框 7 图元与铜不同系 → 板边 unmeasured，不拿假板框算 -34mm |
| 零声明路径 | 3 块板 0 findings；自动可评估 6/9、4/9、2/9（`coverage_matrix.json`） |
| 连通性重建 | 离线 `.esch2` 几何重建 == 编辑器导出网表，逐网络一致 |
| 料号解码器 | 三星 CL 5/5 与真实器件库逐项一致（`decoder_check.json`）；国巨/国产 3/3 断言 |
| 闭环复验 | 改参数 before 3 → after 2，需改板项进 `board_edits_needed` |
| HTML 报告 | 单文件、0 外部引用、SVG 含 1.270mm 实测标注线 |
| 机械断言 | 以 `python scripts/run_tests.py` 的实时输出为准（断言数随护栏增加，不在文档里钉死），含负间距/网络数门禁、0 条≠无风险、板级拦截标注、重复视图/跨层铜去重、半宽不重复扣减、OUTLINE 不拼接、板框与铜不同系门禁、4.1.126 封装库焊盘展开、符号库引脚按旋转放置、记录 id 按文档隔离、+3V3 类电源轨识别、板框覆盖率门禁、报告不泄漏本机路径、无工程文件必须报错、部分评估不判 clear、封装 CANVAS 原点、证据 JSON 可解析、运行前置条件已声明且自检可用、推断类不进核心判据、clear_core 触发且 clear 严格态不削弱、符号引脚名反驳 JTAG/SWD 误判、追问聚合与 0V 不误判、推断类只进提问清单、首屏四项价值条、容值账本不假设目标值且保留全部位号、预填声明稿不猜未知量、批量 CSV 与 `--fail-on` 门槛、**首屏顺序断言**（价值速览必须是第一节且四个数字先于结论卡）、**批量递归发现**（嵌套目录/任意命名 .eprj3/噪声目录跳过/工程单位是目录）、**晶振不被当电容**（描述里的"负载电容:20pF"不再命中电容正则）、**`--answer` 输出不含 JSON**（stdout 首字符不是 `{`）、**提问按同类聚合**（同网络多个位号合并成一条，位号不省略） |
| 批量与 CI | `--batch <dir> --csv <path>` **递归**扫描整个工程目录树（默认深度 12，`--max-depth` 可调），实测 1.1–1.9s/板；工程单位 = `.epro2` 归档**或**含 `.eprj3` 描述文件的**目录**（V2 工程的描述文件可任意命名，不再只认字面量 `project.eprj3`）；CSV 账本含 `path` 列区分同名的嵌套板；`--fail-on never\|critical\|high\|any` 按已核实 finding 的严重度决定退出码，待确认问题永不使构建失败 |
| 零输入 / 低摩擦 | 电源网络容值账本自动算「标称 → 偏压后有效」并给量化选项（不需填目标容值）；`--emit-declared <path>` 生成**预填**声明稿：能从工程推的 vdc/介质/耐压/Vout 全填好，真未知的留空并写明原因，改完用 `--declared` 指回即可 |
| 追问收敛 | 同一块 Moji 板、同一份冻结证据下 **53 → 4** 项（GND 0V 与 AC 耦合网络不再问，同类问题聚合成一条并保留全部位号）；这是 **v0.5.3 旧口径**，见 `tests/evidence/question_consolidation.json` 与 `ACCEPTANCE.md`。v0.6.4 批量重跑口径下该板为 **6 问**（网名恢复让原本看不见链的规则进入提问，是能力升级不是回归），见 `tests/evidence/comparison_20boards.json` 的 B07 行；两组数字版本不同，不可混用 |

规则定义 / 计算式 / 证据字段：[`references/rules.md`](references/rules.md)　·　R01–R09 速览与 R07 实测细节：[`docs/rules-overview.md`](docs/rules-overview.md)　·　CI：`.github/workflows/ci.yml`（Python 3.10/3.12，跑案例断言 + bench + 解码器 + 产物检查）

## 已知限制（如实告知）

- **还需要人给的只有两处**：R07 的高压场景电压声明、文件里物理上不存在的工作点（如 MOS 工作电流）。报告只问那一个数，缺参数的规则不标「已通过」。
- **R06 边界**：同名直连、经 0R/磁珠串联报；仅经 LDO/电容这类**多端器件**耦合判 FP。非常规耦合（光耦、磁珠阵列）需人工确认。
- **R05 边界**：只对**有 IC 引脚**的网络判浮空，纯 RC 网络不报。
- **R07 边界**：按铜箔边缘计算，板框用轴对齐包围盒保守近似，异形板需人工复核；两个网络不是都真有铜就报 `unmeasured`——宁可报不出，也不拿别的铜箔数字顶上。
- 覆铜按多边形轮廓参与计算，内部挖空与铜皮分割未细分。
- 保留率查表为保守下限，精确分析需厂家 DC-Bias 曲线。
- 不做几何 DRC、不做布局布线、不生成工程，**不替代 ERC/DRC**。
- **几何证据门禁**：负间距一律判解析失败、整表不输出；板框 <4 点不判板边。开源 CyberDuck 板 14 个负值来自焊盘/过孔半宽被重复扣减，修复后归零；板框层 7 个图元与铜坐标不重叠，板边间距判 `unmeasured`，报告里 0 处负数字。
- 跨厂商实测 **5 家通过 / 2 家待测**（DeepSeek 余额为零 HTTP 402 未计分），未实测不虚报：[`docs/model-compatibility.md`](docs/model-compatibility.md)。

完整清单（含哪些料号不解码、哪些格式打不开）：[`docs/known-limitations.md`](docs/known-limitations.md)。

## 深入阅读

| 想看什么 | 去哪 |
|---|---|
| 规则完整定义 | [`references/rules.md`](references/rules.md) |
| R01–R09 速览、R07 实测细节、bench 构建 | [`docs/rules-overview.md`](docs/rules-overview.md) |
| 目标验收表（官方交付物） | [`ACCEPTANCE.md`](ACCEPTANCE.md) |
| 逐条复现命令与验收数字 | [`tests/README.md`](tests/README.md) |
| 跨厂商实测全表、判定器自纠、负面对照 | [`docs/model-compatibility.md`](docs/model-compatibility.md) |
| 主动列出的做不到的事（格式/几何/解码边界） | [`docs/known-limitations.md`](docs/known-limitations.md) |
| 免费 API 额度与领取入口 | [`docs/free-api-checklist.md`](docs/free-api-checklist.md) |

## License

MIT
