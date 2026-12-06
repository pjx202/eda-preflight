# 规则库 R01–R09 与 R07 实测细节

> 本文件从 `README.md` 迁出，内容原文保留。README 只保留能力结论与证据表；规则的完整输入 / 计算式 / 证据字段定义见 [`../references/rules.md`](../references/rules.md)。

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

完整输入/计算/证据定义见 [`../references/rules.md`](../references/rules.md)。

## R07 的实质升级

旧版靠手填 `clearance_mm` 当测量值，那只是"声明值计算器"。现在改为从真实 `.epcb2` 铜箔几何测量，且测量值必须归属到声明的那一对网络——**数字为真，归属也要为真**：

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

> 该板 `real_nfc.facts.json` 里的"最小铜箔到板边 0.864mm"属于一块 `netName` 为空的过孔，与 `NFC_ANT` 无关（其最近焊盘 2.057mm）；证据用 `min_pad_to_edge_owner` 标注归属。

## 假阳性回归台（bench/）的构建方式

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

## 两条误报是怎么修掉的

- **R06 跨电源域直连** → 改成**基于连通性判断**：两个网络的铜在 PCB 上真的相连，或经 0R/磁珠/同名网络才报；仅经 LDO、电容这类**多端器件**耦合 → 判 FP 并记 `rejected`。
- **R05 上拉/下拉缺失** → 加前置条件：**该网络至少有一个 IC 引脚**。纯 RC 网络不报。
