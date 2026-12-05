# eda-preflight · 出板前参数级安全裕量审查

> **DRC 清零 ≠ 能点亮。**
>
> ERC/DRC 回答"连接是否符合规则"，`eda-preflight` 回答"参数是否落在物理边界内"。

#嘉立创EDA AI生态热身赛

## 一句话说明

面向嘉立创EDA专业版 `.eprj3` 工程的 WorkBuddy Skill：读取**真实编辑器导出的网表**与**真实 PCB 几何**（`.epcb2`），执行 9 条参数级安全裕量规则，输出带计算过程、带真实器件定位、带复现命令的审查报告。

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
| **真实 PCB 几何** | 用户在嘉立创画的 NFC 工程 `.epcb2` | `tests/fixtures/real_nfc_pcb/pcb/PCB1.epcb2`（290KB、板框 5 点、4 焊盘、3 过孔） |
| 审查报告 | `scripts/audit.py` | `tests/evidence/*.report.json` |

**关于 Datasheet**：编辑器导出的网表确实有 `Datasheet` 字段，但当前夹具里 6 个器件的该字段**全为空字符串**。工具如实提取并输出空值，不伪造链接。真实工程中使用库器件时该字段由编辑器填充。

## 规则库（R01–R09）

| ID | 规则 | 严重度 | 证据来源 |
|---|---|---|---|
| R01 | MLCC 直流偏压（DC-Bias）容值降额 | high | 网表位号 + 类型门禁 + 手册输入 |
| R02 | 电容额定电压对浪涌/尖峰裕量 | high | 网表位号 + 类型门禁 + 手册输入 |
| R03 | 反馈分压电阻功耗与精度漂移 | high | 网表位号 + 手册输入 |
| R04 | 去耦电容有效性 | high/medium | 网表位号 + 手册输入 |
| R05 | 上拉/下拉缺失（浮空输入） | high | 网表位号 + 设计意图 |
| R06 | 跨电源域直连 | high/medium | 网表位号 + 设计意图 |
| R07 | **高压网络爬电距离（PCB 几何实测）** | critical | **`.epcb2` 板框/焊盘坐标 + 电压声明** |
| R08 | 网表画法可读性（AI 生成原理图坏味道） | medium | `.esch2` 记录统计 |
| R09 | MOS/二极管功率与 SOA 粗筛 | high | 网表位号 + **真实封装** + 类型门禁 + 手册输入 |

完整输入/计算/证据定义见 [`references/rules.md`](references/rules.md)。

### R07 的实质升级

旧版靠手填 `clearance_mm` 当测量值——那只是"声明值计算器"。现在：

- 从 `.epcb2` 的 `OUTLINE` 层读真实板框（NFC 夹具读出 5 个顶点）；
- 从 `PAD` / `VIA` 记录读真实焊盘/过孔中心与尺寸（4 焊盘、3 过孔）；
- 自动算出焊盘铜箔到板边的最小距离 = **0.864mm**；
- 用户只提供电压差（310V，这是设计参数，不在 PCB 文件里），工具按 IEC 60664 算要求值 2.0mm，判定不足。

证据：`tests/evidence/real_nfc_pcb.report.json`，其中 `measurement_basis = "measured_pad_to_outline_from_epcb2"`。

## 目录结构

```
eda-preflight/
├── SKILL.md
├── scripts/
│   ├── cli_bridge.py             # CLI 桥接（会话复用 / selftest）
│   ├── build_live_fixture.js     # 真实编辑器内建工程
│   ├── wire_live_fixture.js      # 按真实引脚坐标连线
│   ├── extract.py                # 解析网表 + .esch2 + .epcb2 几何
│   └── audit.py                  # 双门禁规则引擎 R01–R09
├── references/  assets/
└── tests/
    ├── README.md                 # 目标验收表（全部按实测数字填写）
    ├── fixtures/
    │   ├── live_project/         # 真实编辑器工程 + 原生网表
    │   └── real_nfc_pcb/         # 真实 PCB 几何工程（290KB）
    └── evidence/                 # 真实运行证据
```

## 安装

```bash
cp -r eda-preflight ~/.workbuddy/skills/
```

环境：Python 3.10+（无第三方依赖）；CLI 桥接需嘉立创EDA专业版 4.1.79+。

## 使用方法（可复现命令）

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

### 4) 验证 PCB 几何实测（核心亮点）

```bash
python scripts/extract.py tests/fixtures/real_nfc_pcb --out pcb.facts.json
python scripts/audit.py --facts pcb.facts.json \
  --declared tests/fixtures/real_nfc_pcb/declared_pcb.json --out pcb.report.json
# 期望：R07 critical，actual_mm=0.864，measurement_basis=measured_pad_to_outline_from_epcb2
```

### 5) CLI 真实接入自测

```bash
python scripts/cli_bridge.py --selftest --workdir tests/evidence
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
| **PCB 几何 R07** | **0.864mm < 2.0mm → critical，实测来源** |
| CLI selftest | `ok=true`，真实版本 4.1.93 |

详见 [`tests/README.md`](tests/README.md)。

## 已知限制（如实告知）

- 9 条规则里，R01/R02/R03/R04/R06/R09 的**手册参数**（介质、耐压、偏压、工作点）仍需用户提供——这些信息本来就不在原理图里。工具负责的是"用真实位号绑定 + 类型门禁 + 计算过程"，不假装从文件里读到不存在的东西。
- R07 的板边距离用轴对齐包围盒做保守近似，异形板需人工复核。
- 本 Skill 不做几何 DRC、不做布局布线、不生成工程；不替代 ERC/DRC。
- 保留率查表为保守下限，精确分析需厂家 DC-Bias 曲线。

## 模型兼容性记录

采用最严口径：**只有「同一组测试样例 + 同一版提示词 + 可复现运行命令 + 四项机械断言全过」的厂商才计入**。

当前提示词版本 **v2**（`assets/model_prompt.md`），v1 冻结快照在 `assets/model_prompt_v1.md`。

| 厂商 | 模型 | 提示词 | 运行命令 | 结果 |
|---|---|---|---|---|
| 字节跳动（豆包，**火山方舟 API**） | `doubao-seed-2-1-pro-260915` | v2 | `ARK_API_KEY=<本机密钥> python scripts/model_check.py --vendor doubao --model doubao-seed-2-1-pro-260915 --slug doubao-seed-2-1-pro-260915__v2` | 四项断言全过，见 `tests/evidence/model_runs/doubao__doubao-seed-2-1-pro-260915__v2.json` |
| 智谱（GLM，**开放平台 API**） | `glm-4-flashx-250414` | v2 | `ZHIPU_API_KEY=<本机密钥> python scripts/model_check.py --vendor zhipu --model glm-4-flashx-250414 --slug glm-4-flashx-250414__v2` | 四项断言全过，见 `tests/evidence/model_runs/zhipu__glm-4-flashx-250414__v2.json` |
| 智谱（GLM，**开放平台 API**） | `glm-4-flash` | v2 | `ZHIPU_API_KEY=<本机密钥> python scripts/model_check.py --vendor zhipu --model glm-4-flash --slug glm-4-flash__v2` | 四项断言全过，见 `tests/evidence/model_runs/zhipu__glm-4-flash__v2.json` |
| 字节跳动（豆包，**客户端路径**） | 豆包（工作模式） | v1 | `python scripts/model_check.py --vendor doubao --model "豆包（工作模式）" --slug work --prompt assets/model_prompt_v1.md --verify-response tests/evidence/model_runs/doubao_work_mode_response.txt` | 四项断言全过，见 `tests/evidence/model_runs/doubao__work.json` |

**计入 API 可复现厂商实测的：字节跳动（豆包）、智谱（GLM）两家**（智谱两款模型属同一厂商，只计一次）。

**API 路径与客户端路径的区别**：API 一条命令即可复现生成+判定，因此计入 API 可复现厂商实测；客户端路径的生成步骤是人工粘贴固定提示词，第三方无法原样复现生成过程，只有判定过程可完全复现，故单列展示、不计入 API 兼容分。

**判定器自纠记录**：原第 4 条断言写成了"被拒位号不得出现"，与提示词第 4 条"用一句话说明因证据不足未纳入"自相矛盾，会把合规输出误判为失败。现为 `gate_rejection_handled`：必须有排除说明；被拒位号出现在排除说明里不算违规，只有被当作问题条目（伴随规则编号/严重度且无排除标记）才判失败。`--offline-selftest` 的反向样例仍能被抓出。

**提示词 v1 → v2 消歧（实测驱动）**：v1 提示词只说"写明涉及位号"，没说明位号从哪取、也没排除网络名。智谱两款免费模型因此把 finding 标题里的网络名（`SDA`、`SCL`、`VCC_3V3`）当成位号，漏掉真实位号 `R1`/`R2`/`U1`，`ref_recall` 失败——**根因在提示词歧义，不在模型随机性**。v2 只做消歧：明确位号只能从 `verified_components[].ref` / `evidence.members` 原样抄写、网络名不是位号、被拒项只写条数不写编号位号。

**v2 全量重跑、v1 记录一份未删**：提示词一改，所有厂商必须用同一版重跑才公平，因此豆包方舟 API 与智谱两款模型都已在 v2 下重跑并通过；v1 的历史记录（豆包 API、智谱两款失败输出、桌面客户端两条）全部保留，作为消歧前的对照。

**会话宿主（不计入厂商加分）**：本作品的 Skill 由 WorkBuddy 会话驱动，平台标注该会话运行于 `DeepSeek-V4.1-Flash`，用于生成 `tests/evidence/*.report.json`。它证明作品能在真实 Agent 宿主上跑通，但没有厂商 API 版本号与独立运行命令，按赛事口径不计分。

**已尝试未计分**：DeepSeek `deepseek-chat` —— 密钥通过鉴权，但账户余额为零，接口返回 `HTTP 402 insufficient_balance`，请求在推理前被拒、未产生任何计费，故不计为实测通过。

**负面对照（真实未通过，保留）**：v1 下智谱两款免费模型的失败输出与断言明细都在证据里（`tests/evidence/model_runs/zhipu__glm-4-flashx-250414.json`、`zhipu__glm-4-flash.json`），根因分析写在 `tests/evidence/model_run.json` 的 `v1_negative_controls`。这证明断言确实会抓错，不是给模型发通行证。

### 如何新增一家厂商（一条命令）

```bash
export DEEPSEEK_API_KEY=sk-xxx     # 或 MOONSHOT_API_KEY / DASHSCOPE_API_KEY / ZHIPU_API_KEY / OPENAI_API_KEY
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
