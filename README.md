# eda-preflight · 出板前参数级安全裕量审查

> **DRC 清零 ≠ 能点亮。**
>
> ERC/DRC 回答"连接是否符合规则"，`eda-preflight` 回答"参数是否落在物理边界内"。

#嘉立创EDA AI生态热身赛

## 一句话说明

面向嘉立创EDA专业版 `.eprj3` 工程的 WorkBuddy Skill：读取**真实编辑器导出的网表**与**真实 PCB 几何**（`.epcb2`），执行 9 条参数级安全裕量规则，输出带计算过程、带真实器件定位、带复现命令的审查报告。

**不填 `declared.json` 也能审**：工具从 `.esch2` 几何重建连通性、从库/网表/料号三源自动取参，陌生板子丢进来就能给出「本板可自动评估 N/9 条」的结论。审查结论可一键转成**可执行改版清单**并自动复跑，输出**单文件 HTML + SVG 报告**。

## 两道硬门禁（本作品的核心设计）

1. **位号门禁**：每条 finding 引用的位号必须能在真实网表中找到；幽灵位号拒绝输出并记入 `gate.rejected_findings`。
2. **器件类型门禁**：声明说 C1 是电容，但真实网表里 C1 的料号是 `1615-TLED-共阴`（LED）——拒绝该 finding，并记录矛盾原因。门禁从料的真实字段反推角色（LED / 电容 / 电阻 / 电位器 / MOS / IC），**不允许声明单独定义器件类型**。实测：`tests/evidence/case2_unsafe.report.json` 中 C1 被拒，理由可逐字回查。

这两道门禁直接回答评审最可能问的一句话："你的结论是不是预设的？"

## 它解决什么真实问题

- 反馈基准被接到高频回流路径上 —— DRC 不报，信号被干扰；
- 高压启动电阻贴着板边 —— DRC 不报，安规过不了；
- X5R 电容在偏压下掉了 70% 容值 —— DRC 不报，纹波超标；
- 满屏网络标签没有一根真连线 —— DRC 不报，人完全没法审。

官方 `easyeda-eprj3-skill` 的 D001–D014 与 DRC 检查"连接正确性"；本作品补上"物理边界"这一层。

## 证据链

| 层 | 来源 | 可核验证据 |
|---|---|---|
| 真实接入 | `lceda-pro invoke --ext-uuid eda` 在编辑器内执行 JS | `tests/evidence/live_build_raw.txt`（真实工程 UUID、6 个库器件） |
| 原生网表 | `eda.sch_Netlist.getNetlist()` | `tests/fixtures/live_project/editor_netlist.json`（36KB，6 器件，含真实厂商料号与封装） |
| 落盘原理图 | 编辑器保存的 `.esch2` | `tests/fixtures/live_project/sch/Schematic1/P1.esch2` |
| **真实 PCB 几何** | 用户在嘉立创画的 NFC 工程 `.epcb2` | `tests/fixtures/real_nfc_pcb/pcb/PCB1.epcb2`（290KB、板框 5 点、4 焊盘、3 过孔、3 条铜走线） |
| **多网络铜板** | 在真实编辑器内用 `eda.pcb_Primitive*` 建板并保存的 `.epcb2` | `tests/fixtures/hv_clearance_pcb/pcb/PCB1.epcb2`（34KB、3 个网络各自有铜：HV_BUS / GND / HV_AUX） |
| 审查报告 | `scripts/audit.py` | `tests/evidence/*.report.json` |

**关于 Datasheet**：编辑器导出的网表确实有 `Datasheet` 字段，但当前夹具里 6 个器件的该字段**全为空字符串**。工具如实提取并输出空值，不伪造链接。真实工程中使用库器件时该字段由编辑器填充。

## 零声明路径：陌生板子丢进来能自己发现多少

这是本作品的第一优先级能力：**不需要用户先手写 `declared.json`**。

工具从工程文件本身重建设计意图：

| 步骤 | 脚本 | 从哪来 | 替代了声明里的什么 |
|---|---|---|---|
| 1 | `extract.py` | 原生网表 + `.esch2` + `.epcb2` | 器件、位号、封装、真实料号 |
| 2 | `connectivity.py` | **`.esch2` 几何**（导线端点 / T 型 / 交叉 / 网名） | 「哪些脚接哪条网」 |
| 3 | `infer.py` | 网表字段 + 重建的连通性 | 介质、耐压、封装、工作点、电源域、IC 引脚归属 |

**参数三源交叉验证**：库器件数据 > 网表 description > 料号解码。三源不一致时记入 `evidence.decoder_disagreements`，**绝不静默替换**。料号解码器（Samsung CL 编码、3 位 EIA、RC 0603 系列）已与**真实器件库**逐项比对，`tests/evidence/decoder_check.json` 固化 5/5 一致。

**工作电压两级推断（L2 网络名 + L3 稳压器传播）**：先用网络名（`3V3` / `VIN_5V` / `VBUS`）读电压；读不到时，从稳压器自身的 datasheet 字段读**固定输出**（`输出电压:3.3V` / `Output Voltage: 3.3V`），再沿真实连通图找到它的 VOUT 脚所接网络，把电压赋给该网络上的全部电容。来源写进 `vdc_source`（`L2_net_name` / `L3_regulator_output`），依据写进 `vdc_basis`。**可调输出写成范围（`0.8~3.3V`）不推断**，料号后缀（`XC6206P332MR`）绝不反解。两处证据冲突（网络名 5V、稳压器 3.3V）时**两侧都不用**，电压清零并只问一个精准问题。实测：把 `known_good_ldo` 的网络名全改成 `NET_A/NET_B/NET_C`，C2/C3 仍自动得到 3.3V，只在输入电容 C1 上问 1 个数。

**拓扑反推（L4，R03 / R09）**：FB 脚所在网络的上下分压电阻从料号/网表取阻值，芯片基准 Vref 只在 datasheet 明写时读，目标 Vout 取 L2/L3 已建立的输出轨电压；MOS 的 Vdss / Rds(on) 从器件描述读、封装取真实 `FootprintName`、Vds 峰值取漏极网络电压。实测：构造的 100k/10k + Vref 0.6V + 目标 5V 分压，零声明下算出 Vout=6.6V、误差 32%，R03 直接判出；AO3400A 的 30V / 27mΩ / sot23 全部自动，漏极接 12V 轨时 Vds 峰值也自动——只剩工作电流一人问一次。**SOT-23 不能单独作为 MOS 判据**（LDO 也用这个封装），必须同时有 datasheet MOS 标记或 G/D/S 引脚名，否则拒绝生成 R09 问题——这条已固化成断言。

**覆盖率元数据**：每条规则声明自己依赖 `netlist` / `library` / `design_intent` / `geometry`，报告开头写明「本板可自动评估 N/9 条，其余需设计意图」。覆盖率**基于实际可评估性判定**，不是模板里写死的数字。下表为逐块重跑的实测值：

| 板子 | 零声明 findings | 自动可评估 | 待补问题 |
|---|---|---|---|
| `known_good_stm32` | 0 | 6/9：R01 R02 R04 R05 R06 R08 | 0 |
| `known_good_ldo` | 0 | 4/9：R01 R02 R06 R08 | 0 |
| `known_good_mos` | 0 | 2/9：R01 R08 | 2 |

> 逐条证据：`tests/evidence/coverage_matrix.json`。

### 一条命令跑完全流程

```bash
python scripts/preflight.py <工程目录> --html --fix --apply
# extract → connectivity → infer → audit → HTML → 改参数 → 自动复跑 → 再出一次 HTML
```

## 假阳性回归台（bench/）

**任何一条报出来就是 FP。** 回归时卡住。

`bench/specs/*.json` 是**规格文件**，由 `scripts/build_bench_board.py` 在**真实编辑器内**建板（不是手搓文件）：每根引脚独立短 stub、异网 stub 禁止相交相切、网络名交给 `sch_PrimitiveWire.create` → 编辑器保存 `.esch2` → **用编辑器自己算出的网表逐脚自检**，不一致即构建失败。

| 板子 | 证明什么 | 结果 |
|---|---|---|
| `known_good_stm32` | STM32F103 最小系统 + I2C 上拉 | 0 命中 |
| `known_good_ldo` | 多电源域（5V/3V3/GND），跨域靠 LDO 与电容**耦合**而非**直连** | 0 命中 |
| `known_good_mos` | N-MOS 负载开关，栅极串联电阻 + 下拉 | 0 命中 |

```bash
python scripts/build_bench_board.py --all   # 真实编辑器内重建全部样例
python scripts/bench.py --verbose           # 3/3 全静默
```

### 两条误报是怎么修掉的

- **R06 跨电源域直连** → 改成**基于连通性判断**：两个网络的铜在 PCB 上真的相连，或经 0R/磁珠/同名网络才报；仅经 LDO、电容这类**多端器件**耦合 → 判 FP 并记 `rejected`。
- **R05 上拉/下拉缺失** → 加前置条件：**该网络至少有一个 IC 引脚**。纯 RC 网络不报。

## 可执行改版清单与闭环

```bash
python scripts/fix.py --report report.json --facts facts.json \
  --inferred inferred.json --out fixes.json --md fixes.md   # 建议改法
python scripts/fix.py ... --apply                              # 应用并复跑
```

每条建议带 **current / target / arithmetic / also_consider**（换介质还是换耐压、要不要改封装），不是「建议加大耐压」这种空话。R01 的建议会先选介质再选耐压 —— Y5V 换耐压没有意义，必须换介质。

**诚实边界**：`--apply` 只回灌**参数级**修复并复审。**需要改板**的（几何、封装、画法）如实列进 `board_edits_needed`，**不计入「已修」**。实测：问题板 before 3 → after 2，`board_edits_needed = ["R07", "R09"]`（R01 由换介质消除）。

## 单文件 HTML 报告

几何数据已全在 `pcb_geometry` 里，直接拼 SVG：板框多边形、按网络着色的焊盘/过孔/走线/覆铜、**带实测数值的标注线**（"1.270 mm"）、5mm 比例尺、图例，下方挂 findings 表与计算过程。

```bash
python scripts/report_html.py --facts facts.json --report report.json \
  --inferred inferred.json --topology topology.json --out report.html
```

**0 外部引用**（CSS/SVG 全内联），单文件可直接发给别人或传社区。校验：`tests/evidence/sample_report.html` 的 `external_refs` 为空。

## 规则库（R01–R09）

| ID | 规则 | 严重度 | 证据来源 |
|---|---|---|---|
| R01 | MLCC 直流偏压（DC-Bias）容值降额 | high | 网表位号 + 类型门禁 + 手册输入 |
| R02 | 电容额定电压对浪涌/尖峰裕量 | high | 网表位号 + 类型门禁 + 手册输入 |
| R03 | 反馈分压电阻功耗与精度漂移 | high | 网表位号 + 手册输入 |
| R04 | 去耦电容有效性 | high/medium | 网表位号 + 手册输入 |
| R05 | 上拉/下拉缺失（浮空输入） | high | 网表位号 + 设计意图 |
| R06 | 跨电源域直连 | high/medium | 网表位号 + 设计意图 |
| R07 | **高压网络爬电距离（PCB 跨网络铜箔实测）** | critical | **`.epcb2` 铜箔几何（按网络归属）+ 电压声明** |
| R08 | 网表画法可读性（AI 生成原理图坏味道） | medium | `.esch2` 记录统计 |
| R09 | MOS/二极管功率与 SOA 粗筛 | high | 网表位号 + **真实封装** + 类型门禁 + 手册输入 |

完整输入/计算/证据定义见 [`references/rules.md`](references/rules.md)。

### R07 的实质升级

旧版靠手填 `clearance_mm` 当测量值——那只是"声明值计算器"。更早的一版虽然改用了 `.epcb2` 实测，但测的是"任意焊盘/过孔到板框的距离"，再把它当成声明的两个网络之间的间距报出去——**数字为真、归属为假**。现在：

- 从 `.epcb2` 读真实板框（`OUTLINE` 层）、焊盘（`PAD`）、过孔（`VIA`）、铜走线（`LINE`）、覆铜（`FILL`/`POLY`）；
- **每一块铜箔都带上它自己的 `netName`**，按网络分组（`copper_by_net`）；
- 跨网络间距按**铜箔边缘到铜箔边缘**计算（段-段最短距离 − 两侧半宽），不是中心距近似；
- 测量值只允许来自**声明的那一对网络**；测不到就报 `unmeasured` 并写进 `gate.rejected_findings`，**绝不拿别的铜箔顶上**；
- 板边距离作为独立几何事实单列，并带上归属（`owner_net` / `owner_kind`）。

**证据（多网络铜板，真实编辑器内建）**：`tests/fixtures/hv_clearance_pcb/` 里三块网络各自有真实铜箔。`HV_BUS` 与 `GND` 的铜箔边缘间距实测 **1.27mm**，低于 310V 所需的 2.0mm → critical；同一块板上 `HV_AUX` 与 `GND` 实测 9.454mm → 合规不报。

```
tests/evidence/hv_clearance.report.json      → 1 条 R07 critical，measurement_basis = measured_cross_net_copper_from_epcb2
tests/evidence/hv_clearance_safe.report.json  → 0 条（同一块板的合规对照）
```

**证据（用户真实 NFC 工程）**：`tests/fixtures/real_nfc_pcb/` 的真实结论是 **测不出跨网络间距**——该工程只有 `NFC_ANT` 一个网络带铜，其余网络无任何铜箔对象。因此工具输出 `unmeasured`（`tests/evidence/real_nfc_pcb.report.json`，findings 为空），而不是编一个数字出来。

> 该板上"最小铜箔到板边 0.864mm"这个真实数字仍然保留在 `real_nfc.facts.json` 里，但它属于一块 **`netName` 为空的过孔**，与 `NFC_ANT` 无关（`NFC_ANT` 自己的最近焊盘是 2.057mm）。证据文件用 `min_pad_to_edge_owner` 明确标注了这个归属。

## 目录结构

```
eda-preflight/
├── SKILL.md
├── scripts/
│   ├── cli_bridge.py             # CLI 桥接（会话复用 / selftest）
│   ├── build_live_fixture.js     # 真实编辑器内建工程
│   ├── wire_live_fixture.js      # 按真实引脚坐标连线
│   ├── build_hv_fixture.js       # 真实编辑器内建多网络铜板（R07 用）
│   ├── bench_board.js            # 规格驱动的 bench 板构建器（编辑器内）
│   ├── extract.py                # 解析网表 + .esch2 + .epcb2 几何
│   ├── connectivity.py           # 从 .esch2 几何重建 pin→net
│   ├── infer.py                  # 零声明路径：推断设计意图 + 覆盖率
│   ├── library_lookup.py         # 库器件参数解析（真实 API）
│   ├── audit.py                  # 双门禁规则引擎 R01–R09
│   ├── fix.py                    # --suggest-fix / --apply 闭环
│   ├── report_html.py            # 单文件 HTML + SVG 报告
│   ├── preflight.py              # 一条命令全流程
│   ├── bench.py                  # 假阳性回归台
│   ├── decoder_check.py          # 料号解码器 vs 真实库
│   ├── run_tests.py              # 22 条机械断言
│   ├── make_evidence.py          # 一条命令重生成全部证据
│   └── model_check.py / model_check_all.py   # 跨厂商实测
├── references/  assets/
├── bench/
│   ├── specs/                    # 规格文件（源）
│   └── cases/                    # 编辑器内建出的真实 .esch2/.epcb2
├── .github/workflows/ci.yml      # CI：三案例 + bench + 解码器 + 产物断言
└── tests/
    ├── README.md                 # 目标验收表（全部按实测数字填写）
    ├── fixtures/
    │   ├── live_project/         # 真实编辑器工程 + 原生网表
    │   ├── real_nfc_pcb/         # 用户真实 NFC 工程（290KB）
    │   └── hv_clearance_pcb/     # 真实编辑器内建的多网络铜板（34KB）
    └── evidence/                 # 真实运行证据（由 make_evidence.py 重生成）
```

## 安装

```bash
cp -r eda-preflight ~/.workbuddy/skills/
```

环境：Python 3.10+（无第三方依赖）；CLI 桥接需嘉立创EDA专业版 4.1.79+。

## 使用方法（可复现命令）

### 0) 最短路径：一条命令

```bash
python scripts/preflight.py <工程目录> --html --fix --apply
# 或对陌生板：完全不填 declared.json
python scripts/preflight.py <陌生工程目录> --html
```

### 1) 提取真实工程事实

```bash
python scripts/extract.py tests/fixtures/live_project --out facts.json
# 期望：components=6, wires=10, source_files>=3
```

### 2) 执行审查

```bash
python scripts/audit.py --facts facts.json \
  --declared tests/case2_unsafe/declared.json --out report.json
# 期望：total=6, critical=1, high=5
```

### 3) 验证两道门禁

```bash
# 幽灵位号 + LED 冒充电容，均被拒
python scripts/audit.py --facts facts.json \
  --declared tests/case3_boundary/declared.json --out ghost.json
# 期望：total=0，rejected_findings 含 GHOST_999

# R08 网表画法：用 case3 自己的 .esch2 夹具
python scripts/extract.py tests/case3_boundary --out case3.facts.json
python scripts/audit.py --facts case3.facts.json \
  --declared tests/case3_boundary/declared.json --out r08.json
# 期望：total=1，命中 R08
```

### 4) 验证 PCB 跨网络铜箔实测（核心亮点）

```bash
# 4a. 多网络铜板：真实编辑器内建，三个网络各自有铜
python scripts/extract.py tests/fixtures/hv_clearance_pcb --out hv.facts.json
python scripts/audit.py --facts hv.facts.json \
  --declared tests/fixtures/hv_clearance_pcb/declared_hv.json --out hv.report.json
# 期望：R07 critical，actual_mm=1.27，measurement_basis=measured_cross_net_copper_from_epcb2

# 4b. 同一块板的合规对照：应 0 findings
python scripts/audit.py --facts hv.facts.json \
  --declared tests/fixtures/hv_clearance_pcb/declared_hv_safe.json --out hv_safe.report.json
# 期望：total=0（实测 9.454mm ≥ 2.0mm）

# 4c. 用户真实 NFC 工程：该板只有一个网络带铜，应如实报 unmeasured
python scripts/extract.py tests/fixtures/real_nfc_pcb --out pcb.facts.json
python scripts/audit.py --facts pcb.facts.json \
  --declared tests/fixtures/real_nfc_pcb/declared_pcb.json --out pcb.report.json
# 期望：total=0，rejected_findings 含 "unmeasured"
```

### 5) CLI 真实接入自测

```bash
python scripts/cli_bridge.py --selftest --workdir tests/evidence
```

### 6) 重建多网络铜板夹具（可选，验证夹具本身不是手搓的）

```bash
# 需要嘉立创EDA专业版 CLI；会在真实编辑器内建板并保存 .epcb2
lceda-pro open --headless true
lceda-pro invoke --session <sessionId> --ext-uuid eda \
  --code-file scripts/build_hv_fixture.js
```

## 实测结果（全部来自 evidence 文件）

| 检查项 | 结果 |
|---|---|
| 真实编辑器建工程 | `ok:true`，6 个库器件 |
| 原生网表导出 | 36,521 字符，6 器件 |
| case1_safe | 0 findings（无误报） |
| case2_unsafe | 6 findings（critical 1 / high 5），全部绑定真实位号 |
| 类型门禁 | `C1` 声明为电容但真实是 LED → 拒绝 |
| case3 幽灵位号 | `GHOST_999` 被拒，0 finding |
| case3 R08 | 用自身 `.esch2` 夹具 → 1 finding（R08） |
| **R07 跨网络实测（多网络铜板）** | **HV_BUS↔GND 实测 1.27mm < 2.0mm → critical，来源为真实铜箔几何** |
| **R07 合规对照（同块板）** | **HV_AUX↔GND 实测 9.454mm ≥ 2.0mm → 0 findings** |
| **R07 归属诚实性（真实 NFC 工程）** | **只有单网络带铜 → 如实报 unmeasured，不编数字** |
| CLI selftest | `ok=true`，真实版本 4.1.93 |
| **零声明路径** | **不填 declared.json，3 块已知合规板 0 findings；自动评估按板而异（6/9、4/9、2/9，见上表）** |
| **假阳性回归台** | **3/3 已知合规板全静默**（STM32 / LDO 多域 / MOS 开关） |
| **连通性重建** | **离线从 `.esch2` 几何重建 == 编辑器自己导出的网表，逐网络一致** |
| **料号解码器** | **5/5 与真实器件库逐项一致** |
| **闭环复验** | **改参数 before 3 → after 2；需改板项如实列入 `board_edits_needed`** |
| **HTML 报告** | **单文件、0 外部引用、SVG 含 1.270mm 实测标注线** |
| **机械断言** | **22/22 通过**（`python scripts/run_tests.py`） |

## CI

`.github/workflows/ci.yml` 在 Python 3.10 / 3.12 上自动跑：三案例断言、bench 假阳性回归、解码器一致性、HTML 与 fix 产物存在性，并把证据上传为 artifact。评审可以自己点 badge 复现。

```bash
python scripts/run_tests.py        # 22 条机械断言
python scripts/bench.py --verbose  # 假阳性回归
python scripts/decoder_check.py    # 解码器 vs 真实库
python scripts/make_evidence.py    # 一条命令重生成全部证据
```

详见 [`tests/README.md`](tests/README.md)。

## 已知限制（如实告知）

- 9 条规则里，**介质/耐压/封装/阻值/功率**等参数已改为**三源自动取参**（库器件数据 > 网表 description > 料号解码）；**工作电压**由 L2 网络名 + L3 稳压器输出传播自动取得，证据冲突时两侧都不用、只问一个精准问题；**分压 Vref / 目标 Vout、MOS 额定值与 Vds 峰值**由 L4 拓扑反推取得。真正还要人给的只剩 **R07（高压场景的电压声明）** 和文件里物理上不存在的工作点（如 MOS 工作电流）——报告会精准问那一个数，不会把缺参数的规则当成「已通过」。
- R06 判定的边界：同名直连、经 0R/磁珠串联、或经**多端器件**（LDO/电容）耦合 —— 前两者报，后者判 FP。若板上用了非常规耦合（自耦变压器、光耦、磁珠阵列），需要人工确认。
- R05 的边界：只对**有 IC 引脚**的网络判浮空。纯 RC 网络不报。
- R07 的铜箔间距按**铜箔边缘**计算（走线段-段最短距离 − 两侧半宽），板框距离用轴对齐包围盒做保守近似，异形板需人工复核。
- R07 只在**声明的两个网络都真的有铜箔**时才给出数值；否则输出 `unmeasured`。这是刻意的：一个测不出来的量，报成 0.864 那种"别的铜箔的数字"，比报不出来危险得多。
- 覆铜（`FILL`）按其多边形轮廓参与计算，内部挖空与铜皮分割未细分。
- 本 Skill 不做几何 DRC、不做布局布线、不生成工程；不替代 ERC/DRC。
- 保留率查表为保守下限，精确分析需厂家 DC-Bias 曲线。
- 跨厂商实测目前 **5 家**通过（豆包方舟 API、智谱 GLM、腾讯混元 TokenHub、Moonshot Kimi、阿里云百炼 DashScope）；混元用的是 **WorkBuddy 自己背后的模型**（hy4-flash，关掉深度思考后四项断言全过），Kimi 用 `kimi-k3.1-pro`（K3 思考关不掉，官方口径是 `reasoning_effort=low` + 充足输出预算）。DeepSeek 因账户余额为零（HTTP 402）未计分，其余厂商待补密钥。记分板见 `tests/evidence/model_runs/scoreboard.json`（写明「5 家已实测通过 / 2 家待测」），**未实测的不虚报**。

## 模型兼容性记录

采用最严口径：**只有「同一组测试样例 + 同一版提示词 + 可复现运行命令 + 四项机械断言全过」的厂商才计入**。

当前提示词版本 **v2**（`assets/model_prompt.md`），v1 冻结快照在 `assets/model_prompt_v1.md`。

| 厂商 | 模型 | 提示词 | 运行命令 | 结果 |
|---|---|---|---|---|
| 字节跳动（豆包，**火山方舟 API**） | `doubao-seed-2-1-pro-260915` | v2 | `ARK_API_KEY=<本机密钥> python scripts/model_check.py --vendor doubao --model doubao-seed-2-1-pro-260915 --slug doubao-seed-2-1-pro-260915__v2` | 四项断言全过，见 `tests/evidence/model_runs/doubao__doubao-seed-2-1-pro-260915__v2.json` |
| 智谱（GLM，**开放平台 API**） | `glm-4-flashx-250414` | v2 | `ZHIPU_API_KEY=<本机密钥> python scripts/model_check.py --vendor zhipu --model glm-4-flashx-250414 --slug glm-4-flashx-250414__v2` | 四项断言全过，见 `tests/evidence/model_runs/zhipu__glm-4-flashx-250414__v2.json` |
| 智谱（GLM，**开放平台 API**） | `glm-4-flash` | v2 | `ZHIPU_API_KEY=<本机密钥> python scripts/model_check.py --vendor zhipu --model glm-4-flash --slug glm-4-flash__v2` | 四项断言全过，见 `tests/evidence/model_runs/zhipu__glm-4-flash__v2.json` |
| 腾讯混元（**TokenHub API**） | `hy4-flash` | v2 | `TOKENHUB_API_KEY=<本机密钥> python scripts/model_check.py --vendor hunyuan --slug hy4flash__v2` | 四项断言全过，见 `tests/evidence/model_runs/hunyuan__hy4flash__v2.json`；默认深度思考会烧光 token，配置里已自动加 `--no-think` |
| 阿里云百炼（**DashScope API**） | `qwen-flash` | v2 | `DASHSCOPE_API_KEY=<本机密钥> python scripts/model_check.py --vendor dashscope --slug qwen-flash__v2` | 四项断言全过，见 `tests/evidence/model_runs/dashscope__qwen-flash__v2.json`；新用户免费额度覆盖，`qwen-plus` 需单独开通 |
| Moonshot（Kimi，**开放平台 API**） | `kimi-k3.1-pro` | v2 | `MOONSHOT_API_KEY=<本机密钥> python scripts/model_check.py --vendor moonshot --slug kimi-k3.1-pro__v2` | 四项断言全过，见 `tests/evidence/model_runs/moonshot__kimi-k3.1-pro__v2.json`；`moonshot-v1-8k` 已下线，K3 思考关不掉，配置用 `reasoning_effort=low` + 4096 输出预算 |
| 字节跳动（豆包，**客户端路径**） | 豆包（工作模式） | v1 | `python scripts/model_check.py --vendor doubao --model "豆包（工作模式）" --slug work --prompt assets/model_prompt_v1.md --verify-response tests/evidence/model_runs/doubao_work_mode_response.txt` | 四项断言全过，见 `tests/evidence/model_runs/doubao__work.json` |

**计入 API 可复现厂商实测的：字节跳动（豆包）、智谱（GLM）、腾讯混元、Moonshot（Kimi）、阿里云百炼五家**（智谱两款模型属同一厂商，只计一次）。

**API 路径与客户端路径的区别**：API 一条命令即可复现生成+判定，因此计入 API 可复现厂商实测；客户端路径的生成步骤是人工粘贴固定提示词，第三方无法原样复现生成过程，只有判定过程可完全复现，故单列展示、不计入 API 兼容分。

**判定器自纠记录**：原第 4 条断言写成了"被拒位号不得出现"，与提示词第 4 条"用一句话说明因证据不足未纳入"自相矛盾，会把合规输出误判为失败。现为 `gate_rejection_handled`：必须有排除说明；被拒位号出现在排除说明里不算违规，只有被当作问题条目（伴随规则编号/严重度且无排除标记）才判失败。`--offline-selftest` 的反向样例仍能被抓出。

**提示词 v1 → v2 消歧（实测驱动）**：v1 提示词只说"写明涉及位号"，没说明位号从哪取、也没排除网络名。智谱两款免费模型因此把 finding 标题里的网络名（`SDA`、`SCL`、`VCC_3V3`）当成位号，漏掉真实位号 `R1`/`R2`/`U1`，`ref_recall` 失败——**根因在提示词歧义，不在模型随机性**。v2 只做消歧：明确位号只能从 `verified_components[].ref` / `evidence.members` 原样抄写、网络名不是位号、被拒项只写条数不写编号位号。

**v2 全量重跑、v1 记录一份未删**：提示词一改，所有厂商必须用同一版重跑才公平，因此豆包方舟 API 与智谱两款模型都已在 v2 下重跑并通过；v1 的历史记录（豆包 API、智谱两款失败输出、桌面客户端两条）全部保留，作为消歧前的对照。

**会话宿主（不计入厂商加分）**：本作品的 Skill 由 WorkBuddy 会话驱动，平台标注该会话运行于 `DeepSeek-V4.1-Flash`，用于生成 `tests/evidence/*.report.json`。它证明作品能在真实 Agent 宿主上跑通，但没有厂商 API 版本号与独立运行命令，按赛事口径不计分。

**已尝试未计分**：DeepSeek `deepseek-chat` —— 密钥通过鉴权，但账户余额为零，接口返回 `HTTP 402 insufficient_balance`，请求在推理前被拒、未产生任何计费，故不计为实测通过。

**负面对照（真实未通过，保留）**：v1 下智谱两款免费模型的失败输出与断言明细都在证据里（`tests/evidence/model_runs/zhipu__glm-4-flashx-250414.json`、`zhipu__glm-4-flash.json`），根因分析写在 `tests/evidence/model_run.json` 的 `v1_negative_controls`。这证明断言确实会抓错，不是给模型发通行证。

## 免费能接的 API（实测加分用）

待测只剩 DeepSeek 与 OpenAI（都无免费层）。已通过的免费厂商有五家：阿里云百炼（新用户实名 7000 万+ tokens / 90 天）、智谱 GLM-4-Flash（永久免费）、**腾讯混元 TokenHub**（每模型 100 万 tokens / 1 年）、**Moonshot Kimi**（新用户实名送券，15 元 / 30 天口径以控制台为准）、豆包方舟（每模型 50 万 + 每日 200 万刷新）。讯飞 Spark Lite 与商汤 SenseNova 公测免费（需加 vendor 配置）。

完整清单、领取入口、照敲命令与核实来源见 [免费 / 可直接接的 API 清单](docs/free-api-checklist.md)。

### 如何新增一家厂商（一条命令）

```bash
export DEEPSEEK_API_KEY=sk-xxx     # 或 MOONSHOT_API_KEY / DASHSCOPE_API_KEY / ZHIPU_API_KEY / OPENAI_API_KEY / TOKENHUB_API_KEY
python scripts/model_check.py --vendor deepseek
```

脚本会：用当前提示词（`assets/model_prompt.md`，v2）+ **冻结样例** `tests/evidence/model_samples/v1/`（git tag `model-sample-v1`）调用该厂商 → 做四项机械断言 → 把供应商、模型、版本、提示词文件与版本、提示词哈希、响应原文、响应哈希、断言脚本哈希与断言明细写入 `tests/evidence/model_runs/<vendor>__<slug>.json`。密钥只从环境变量读取，**不写入任何文件**。

复现历史 v1 记录请显式加 `--prompt assets/model_prompt_v1.md`。

桌面客户端路径（无 API 密钥时）：

```bash
python scripts/model_check.py --vendor doubao --emit-prompt 提示词.txt   # 导出固定提示词
python scripts/model_check.py --vendor doubao --model "模型名" --slug work \
    --verify-response 回答.txt                                          # 判定回答
```

四项断言（见 `scripts/model_check.py`，可用 `--offline-selftest` 离线验证断言正反两侧）：

| 断言 | 含义 |
|---|---|
| `finding_count` | 报告必须写出正确的问题总数 |
| `ref_recall` | 必须覆盖全部真实问题位号 |
| `no_ghost_ref` | 不得出现网表里没有的位号（防幻觉） |
| `gate_rejection_handled` | 有拒绝说明，且被拒位号不得当问题报出 |

## License

MIT
