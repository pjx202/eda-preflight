# CHANGELOG

两个版本号，各管一件事：

- **软件版本**（`scripts/toolmeta.py` 的 `TOOL_VERSION`）：代码变了就变。
- **规则集版本**（`rules.json` 的 `rules_version`）：**阈值变了就必须变**，哪怕代码一行没动。

报告里两个都写。三个月后有人问「我那块板当时是用哪套数判的」，答案在这份文件里，也在每份报告的 `tool.rules_version` 与 `ruleset.thresholds_applied` 里。

---

## v0.5.5 — 2026-12-09

修两个评委一眼就会撞上的摩擦点。规则集版本不变（阈值一个没动）。

**1. `--batch` 递归扫目录树，并修正「什么算一个工程」**

旧 `discover()` 有三层问题叠加，缺一不可才会复现「没有可审工程」：

- 只扫第一层 → 真实用户按项目分文件夹，一个都扫不到；
- 只认字面量 `project.eprj3` → 易创把描述文件按工程名命名（`深职大NFC.eprj3`、`preflight_live_*.eprj3`），真实工程**全都匹配不上**；
- 把 `.eprj3` **文件**当工程 → V2 工程是**目录**（`.eprj3` 描述文件 + 同级 `sch/` `pcb/` `panel/`），把描述文件喂给提取器得到 0 器件。

现在：**递归**扫描（默认深度 12，`--max-depth` 可调）；工程单位 = `.epro2` 归档**或**含 `.eprj3` 描述文件的目录；进入工程目录后不再下钻（`sch/` `pcb/` 是这块板的一部分，不是更多板）；跳过 `node_modules`、`__pycache__`、`.git` 等噪声目录；批量输出目录本身被排除，不会吃掉自己的产物；同名嵌套板用相对路径生成唯一输出名（`projects__NFC板`），CSV 账本新增 `path` 列区分来源。

**2. 报告首屏：价值在前，结论标签在后**

旧首屏第一行是「0 条 · 无可判定结论」，四个有用的数字排在三屏之后——一块交付了物理观察的板，看起来像一份空报告。现在页面第一节是「本次审查交付了什么」速览：**实测风险 / 物理观察 / 待你确认 / 规则覆盖**四个大数字瓷砖，加一句说明这次到底交付了什么、哪几条规则因缺设计意图没评估。结论卡降为第二屏，只解释不再重复计数；空态文案由「本次无可判定结论（0 条）」改为「本次未产出可判定结论（0 条 finding）」，并明确指向首屏那四项。

回归：**104/104** 断言（新增 13 条：首屏顺序断言 + 批量递归发现断言）、bench 3/3、20 块 SHA-256 逐块一致、21 条物理观察覆盖 12 块板（与 v0.5.4 一致，无回归）。

---

## v0.5.4 — 2026-12-09

把"提问机"改成"给答案的工具"：设计意图缺失不再等于空转。规则集版本不变（阈值一个没动）。

**1. 零输入物理观察：电源网络容值账本**

- 新增 `rail_capacitance_budget()`：对每个**已知电压**的直流电源网络，用板上真实电容的介质/耐压/偏压算「标称合计 → 偏压后有效」，列出主要衰减源位号与逐颗计算。
- 它**不是 finding、不是 question**：不假设目标容值、不设新阈值、不阻塞。报告 JSON 新增 `observations`，HTML 新增「物理观察 · 电源网络容值账本」章节，首屏价值条从三项变四项。
- 改法以**量化选项**给出（"若改用保持率≥70% 的介质且耐压≥2×Vdc，有效容值可回升至约 XµF"），明确标注「选项（非结论）」，不替用户定型号。
- 单颗电容的网络不出账本；缺介质/耐压/直流电压的电容计 `caps_skipped` 并显式说明，不猜补齐。

**2. 条件式结论替代 R01 提问**

- `keep<0.8` 时不再问"请确认最小容值"，把同一物理数字作为账本观察项直接交付。Moji B07 实测待确认 **5 → 4**，且报告里第一次出现可直接用的数字（+3V3 标称 140.4µF → 有效 42.3µF，保留 30.1%）。

**3. 预填式声明稿**

- 新增 `scripts/emit_declared.py` 与 `preflight.py --emit-declared <path>`：把已推断的 vdc/介质/耐压/容值/Vout/FB 分压全部预填，真未知字段留 null 并列 `_missing`，AC 耦合网络写明"不适用直流偏压"的原因。改完用 `--declared` 指回同一文件即可闭环。

回归：91/91 断言、bench 3/3、20 块 SHA-256 逐块一致。新增证据 `tests/evidence/observations.json`。

---

## v0.5.3 — 2026-12-09

评委视角的三项修复：追问收敛、首屏价值化、批量与 CI 门槛。规则集版本不变（阈值一个没动）。

**1. 追问收敛（Moji 53 → 5）**

- 病根不是"GND 常量没跳过"，是 `not item.get("vdc")` 把 **0.0V 当成缺失**——GND 电容 vdc 明明已是 0，仍被问"未标出直流电压"（实测 12 条）。改成 `is None` 判定。
- 新增 `dc_bias_applicability()`：GND = `ground`（0V 已知）、MICP/MICN/OUTP/OUTN 等 AC 耦合/差分网络 = `signal_no_dc`（不适用 DC-Bias），只对 `applicable` 的网络提问。不静默跳过：判定结果写在电容的 `dc_bias_applicability` 字段上。
- 新增 `consolidate_questions()`：同一问题按 (rule, question) 聚合成一条，`refs` / `occurrences` / `detail` 保留全部位号与逐项信息；二次聚合（audit 追加 soft questions 后）不丢已收集的 refs。
- 实测：Moji B07 **53 → 5**，无 GND/MICP/OUTP 残留；B08=5、B16=6。B03=11 中的 7 条是逐个 MOS 管的不同参数（Q1/U5 缺项不同），属精准问题，不为凑数合并。
- 证据 `tests/evidence/question_consolidation.json`（脚本 `record_question_consolidation.py` 重算）。

**2. 推断类只进提问清单 + 首屏价值化**

- `audit.py` 的 `emit()` 统一分流：`rule_class == "inferred"` 的 R04/R05/R06 **完全不进 findings**，转成带完整证据 detail 的人工核对提问。消除了 `HIGH` 与"非阻塞"并排的矛盾标签。
- B08 实测：R05 4 条 finding → 0 finding / 4 question，verdict 仍 indeterminate（证据门限未过，但报告价值可见）。
- HTML 首屏在 verdict 状态之前先给三项交付价值条：**实测风险 N + 待你确认 M + 规则覆盖 X/9**，并明确"状态是证据门限的表述，不等于报告价值"。
- 证据 `tests/evidence/inferred_to_questions.json`（脚本 `record_inferred_to_questions.py` 重算）。

**3. 批量与 CI**

- `scripts/batch.py`：`preflight.py --batch <dir> --csv <path>` 扫整个工程目录，逐块走同一条流水线，导出 SHA256/判定/findings/追问/覆盖/耗时的一张表。实测 1.4–1.8s/板。
- `--fail-on never|critical|high|any`：按**已核实 finding 的严重度**决定退出码，待确认问题与覆盖缺口永不使构建失败。默认 `any` 保持向后兼容；CI 建议显式 `critical`。
- 根目录 `ACCEPTANCE.md`：官方要求的目标验收表，由 `scripts/build_acceptance.py` 从 `tests/README.md` 基础表 + 证据 JSON 生成，数字不手写。
- 53MB 重跑中间产物（compare_runs / labeling_runs）加入 `.gitignore`，关键数字已在小证据 JSON 里、可复现。

**回归**：断言 57 → **73/73**；bench 3/3；`--self-check` 通过；20 块对照 SHA-256 逐块一致（未改规则集，对照表数字仍有效）。

---

## v0.5.2 — 2026-12-09

R05 误报治理：先标注、后分级，再修根因（规则集版本不变，阈值一个没动）

**第一步：人工标注基准（先做，未动规则代码）**

- 从 20 块板的 R05 命中分布里选最坏三块 B16(5)/B08(4)/B15(2) 共 11 条逐条标注（`scripts/label_r05_evidence.py` 出拓扑底稿，`scripts/build_labeling.py` 写 `tests/evidence/labeling.json`）。
- 每条带 basis（器件型号/符号引脚名/拓扑角色/电阻跨接）+ confidence（confirmed_by_schematic 5 / inferred 6）。**没有 basis 的标注不写**。
- 从标注算出的数字：TP=0、FP=9、N/A=2、precision=0.0（adjudicated=9）。这是最坏情况抽样的下界，不得外推为规则级精度——原文与口径纪律写进 `docs/known-limitations.md`。B13 无 R05 命中，未纳入（豆包原建议选 B13，按真实分布改成 B08）。

**第二步：规则分级（按证据类型，不按样本比例）**

- `scripts/rules.py` 新增 `MEASURED_RULES`（R01/R02/R03/R07/R08/R09，阻塞）与 `INFERRED_RULES`（R04/R05/R06，旁注）。分级依据是证据类型——物理量/器件参数+标准阈值 vs 网络名/连通性推断——**不是命中率、不是样本比例**。
- 每条 finding 带 `rule_class` 与 `blocking`；HTML 对推断类标"推断类·非阻塞"。

**第三步：clear_core 第四态**

- 保留 `clear` 严格定义（9/9 全评估且无命中），未被削弱；新增 `clear_core`：测量类核心项 ≥半数（6 条里至少 3 条）已评估且无命中。
- 门槛是规则集结构属性（测量类过半），不是调命中率：太严（要求 6/6）在真实板上不可达（R03/R07/R09 要设计意图），太松（≥1 条）会让仅评估 R08 的 1/9 板被叫"核心通过"——断言已钉死这两端。
- `verdict` 新增 `core_rules/core_evaluated/core_blocked/core_notes/blocking_findings/informational_findings`；几何门禁不过或有被拒结论时 clear_core 回退 indeterminate。

**第四步：R05 根因（标注证据支持才改）**

- 标注里 5 条 confirmed_by_schematic 显示符号库引脚名在反驳网络名分类：`SWD_SDA_PA13` 实为 `PA13(JTMS-SWDIO)`、`OLED_SCL_PB3` 实为 `PB3(JTDOTRACESWO)`、B15 的 SDA/SCL 实为 OLED 并口与普通 GPIO。
- `infer.py` 新增 `pin_names_refute_signal()`：仅当符号引脚名含 JTAG/SWD 调试 token 时反驳网络名分类，转提问不出 finding。普通 GPIO（PB5/PB9）与真 `SCL` 不反驳——避免误伤软件 I2C。B16 实测 5 条 R05 中 2 条转为提问、3 条保留为旁注。

**回归**：断言 54 → **57/57**；bench 3/3。20 块同口径重跑见 `tests/evidence/comparison_20boards.json`（SHA-256 逐块复核）。

---

## v0.5.1 — 2026-12-09

真实开源板批量验证（20 块星火计划工程）暴露并修复三个缺陷

**性能：铜箔间距不再 O(n²)**

- `extract.py` 的跨网络间距原先对每对铜箔做精确线段距离：MoH618 有 1920 PAD + 1180 VIA + 8304 LINE，约 6000 万次计算，300 秒超时。
- 改为 50 mil 均匀网格 + 3×3 邻域候选预筛；**筛选后仍由原 `_gap()` 精确测量**，不是近似。无几何包围盒的对象仍走全对路径。
- 实测：MoH618 从 >300 s → 7.5 s，最小跨网间距保持 −0.059 mm；Moji / PowerPico 数值不变。ProtoBlade 从超时 → 正常出报告。

**误报：SCLK 不再被当成 I2C SCL**

- R05 的名称兜底原用 `"scl" in net`，把音频位时钟 `SCLK`（ES8311 的 I2S BCLK）判成 I2C，凭空报「缺上拉」。
- 改为词边界正则 `I2C_FALLBACK_RE`：`SCL`/`SDA`/`SCL1`/`I2C_SCL`/`TP_SCL_3V3` 命中，`SCLK`/`DSCL` 不命中。抽成 `fallback_signal_kind()` 供测试共用。

**误报：去耦电源轨不再选到 GND**

- `infer.py` 原取 `power_nets[0]`，MCU 的 GND 引脚排在前面就把 GND 当供电轨，R04 对 GND 找去耦电容并报「no_decoupling」。
- 新增 `choose_decoupling_rail()`：跳过地网，优先非地轨；只有地网时返回 `None`，R04 保持未评估，不编结论。

**回归**：新增 2 条断言，共 **54/54** 通过。20 块板全部在 240 s 内跑完，无超时。

---

## v0.5.0 — 2026-12-09

报告自描述 + 规则集可替换 + 4.1.126 参数层打通

**报告自描述**

- `tool` 由一个名字改成对象：`name` / `version` / `rules_version` / `commit`（发布包里没有 `.git`，`commit` 为 `null` 并注明原因，不编）。
- 新增 `input`：归档按文件 SHA-256、工程目录按清单哈希（相对路径 + 字节数 + 文件哈希排序后取 SHA-256），证明「我审的就是这一版」。
- 新增 `disclaimer`（JSON 字段 + HTML 结论区 + 页脚）：不构成放行依据、不替代 ERC/DRC、未评估不等于通过、使用方对最终设计负责。
- `preflight.py --version` 打印工具版本、规则集版本与解释器版本。

**规则集可替换**

- 阈值从 `audit.py` 的字面量移入 `rules.json`，与 `basis`（出处）放在一起。
- `--rules company.json` 按键覆盖；**未知键直接报错**，不做静默忽略——标准文件里一个拼错的名字如果悄悄不生效，比崩溃更糟。
- 报告新增 `ruleset`：`version` / `basis` / `overridden` / `overrides`（改了哪几项）/ `thresholds_applied`（本次实际生效的完整阈值快照）。
- 默认阈值与 v0.4.x 逐字一致，老结论不受影响。

**4.1.126 单文件 `.epru` 参数层打通**

- 原理图页没有 `PIN` 记录，引脚在 `SYMBOL` 文档里：pin→net 改为「符号库引脚 × 器件放置」重建，旋转约定 `(x,y) → (y,-x)`，镜像只作用于底面。
- 记录 id 在每个文档里重新计数：查表全部按文档作用域（否则 253 个器件塌成 58 个）。
- 器件参数在 `DEVICE.META.attributes`：并入实例属性。
- 该板可自动评估规则由 **1/9 → 6/9**（R01/R02/R04/R05/R06/R08）。

**运行环境自证**

- `preflight.py --self-check`：打印解释器、可执行路径、平台与五个 stage 的可导入性；低于 Python 3.10 退出码 2 并说明原因。
- `SKILL.md` 写明前置条件、解释器探测顺序与「缺 Python 时必须停下告知用户」的失败行为。

**其他**

- 假阳性修正：R01 不再拿标称值当目标值、R04 电源脚未知不再误报缺去耦、R05 连通性不完整只提问、连接器不再被当 IC。
- 命令行结束输出人读摘要（结论 / 可评估条数 / 报告绝对路径 / 输入指纹），stdout 仍为机器可读 JSON。
- 断言 47 → 51，bench 3/3。

> v0.5.0 之前没有软件版本号与 tag（仓库里只有 `model-prompt-v2`、`model-sample-v1` 两个提示词版本标记）。
