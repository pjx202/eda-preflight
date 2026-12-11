# 目标验收表（Acceptance）

官方要求的可核对验收表。所有数字来自真实工程与已落盘证据，生成方式见文末。
| 案例 | 目标 | 预期 | 实测 | 证据 |
|---|---|---|---|---|
| extract 真实工程 | 从原生网表读到真实器件 | components ≥ 5 | **6** ✅ | `evidence/live.facts.json` |
| extract 落盘原理图 | 从 `.esch2` 读到真实 WIRE | wires ≥ 5 | **10** ✅ | `evidence/live.facts.json` |
| extract 真实 PCB | 从 `.epcb2` 读到板框与铜箔 | pads ≥ 4, outline ≥ 4 | **4 pads / 3 vias / 5 points / 3 traces** ✅ | `evidence/real_nfc.facts.json` |
| case1_safe | 声明值在边界内 → 不误报 | total = 0 | **0** ✅ | `evidence/case1_safe.report.json` |
| case2_unsafe | 多规则命中且绑定真实位号 | total ≥ 5, critical ≥ 1 | **6（critical 1 / high 5）** ✅ | `evidence/case2_unsafe.report.json` |
| 类型门禁 | LED 冒充电容被拒 | rejected ≥ 1 | **C1 被拒** ✅ | `evidence/case2_unsafe.report.json` |
| case3 幽灵位号 | 不存在的位号被拒 | total=0, rejected≥1 | **0 / 1** ✅ | `evidence/case3_ghost.report.json` |
| case3 R08 | 网表画法命中 | R08 ≥ 1 | **1（R08）** ✅ | `evidence/case3_r08.report.json` |
| **R07 跨网络实测（多网络铜板）** | 从 PCB 文件自测两个网络之间的铜箔间距 | 命中且来源=epcb2 | **HV_BUS↔GND 实测 1.27mm < 2.0mm，critical** ✅ | `evidence/hv_clearance.report.json` |
| **R07 合规对照（同块板）** | 同一块板上的合规网络对不应误报 | total = 0 | **0（HV_AUX↔GND 实测 9.454mm）** ✅ | `evidence/hv_clearance_safe.report.json` |
| **R07 归属诚实性（真实 NFC 工程）** | 测不出来的量不得编数字 | total=0 且报 unmeasured | **0 / unmeasured** ✅ | `evidence/real_nfc_pcb.report.json` |
| **开源板负间距归零** | 半宽只扣一次，负值不得残留 | 14 → 0 | **0 个负间距 / 跨网表可信** ✅ | `evidence/open_platform/report.json` |
| **开源板板边门禁** | 板框与铜不同系时不得出板边结论 | 0 finding + 板边 unmeasured | **0 条 / R07 板级拦截** ✅ | `evidence/open_platform/report.json` + `report.html` |
| **零声明路径（3 块板）** | 不填 declared.json 也能审 | total=0 且 auto ≥ 5 | **0 / 0 / 0，auto=6** ✅ | `evidence/*_ldo.stm32.mos.zero_decl.report.json`、`evidence/coverage_matrix.json` |
| **连通性重建 = 编辑器网表** | 离线几何重建不得与编辑器打架 | 逐网络完全一致 | **一致，pin_contacts=20，ambiguities=0** ✅ | `evidence/connectivity_vs_editor.json` |
| **假阳性回归台** | 已知合规板任何一条报出来就是 FP | 0 命中 | **3/3 全静默** ✅ | `evidence/bench.json` |
| **料号解码器 vs 真实库** | 解码不得靠猜 | 逐项一致 | **5/5** ✅ | `evidence/decoder_check.json` |
| **闭环复验** | 改参数后要真的清掉问题 | after < before | **before 3 → after 2，board_edits_needed=[R07,R09]** ✅ | `evidence/fix_closed_loop.json` |
| **单文件 HTML 报告** | 报告要能直接发出去 | 0 外部引用 | **0 外部引用，含 1.270mm 实测标注线** ✅ | `evidence/sample_report.html` |
| CLI 真实接入 | 编辑器内建工程+导出网表 | ok=true, 6 器件 | **通过** ✅ | `evidence/live_build_raw.txt` |
| CLI selftest | 连通性与 API 可调用 | ok=true, 版本非空 | **4.1.93** ✅ | `evidence/selftest_evidence.json` |
| **全自动模式 `--auto`** | 无人值守时也要给出结论 | 退出码 0 + stdout 无提问 + 有结论 | **退出码 0，stdout 无「需要你回答」，首行即判定** ✅ | `evidence/v070_taishan3m/auto_stdout.txt` |
| **跨页同名标签不合并** | 同名不同网不得并成一个网 | VCC 引脚数收敛 + 冲突归零 | **VCC 294 → 55 引脚，net 659 → 667，voltage_conflicts 1 → 0** ✅ | `evidence/v070_taishan3m/regression_v070.json` |
| **坐标疑似不失败退出码** | 疑似非缺陷项不得让板子判失败 | 退出码 0 + 真阳性仍是 critical | **退出码 0；真实 1.27mm 夹具仍 blocking critical，合规对照仍 0** ✅ | `evidence/v070_taishan3m/regression_v070.json` + `scripts/run_tests.py` |
| **Skill 默认路径** | 默认命令不得产生提问（宿主可能无法追问） | Step 0 含 `--auto` + 决策树 | **默认 `--auto`；四条决策分支写死；降级路径写死** ✅ | `scripts/run_tests.py` 的 `test_skill_md_default_path_is_auto` |
| **汇报硬规则** | 结论 / 风险数 / 覆盖率 / 未评估项 / 路径 / 免责声明，六项缺一不可 | 规则成文 + 三条禁止项 | **六项必含；禁「只甩路径」、禁「未评估说成通过」、禁「疑似说成实锤」** ✅ | `scripts/run_tests.py` 的 `test_skill_md_default_path_is_auto` |
| **产物不进技能目录** | Skill 是安装副本，不是工作区 | 守卫改写 + 目录无污染 | **在技能目录跑 → 自动改写到 `~/eda-preflight-runs/`；技能目录 89MB → 4.5MB，运行产物 3 → 0** ✅ | `scripts/skill_smoke.py` 的产物守卫用例 + `scripts/sync_skill.py --check` |
| **技能目录与仓库不漂移** | 装好的技能必须等于仓库的运行时子集 | 哈希校验 + 剪枝 | **missing 0 / differing 0 / extra 0 / artefacts 0**；宿主 `_user_meta.json` 保留不删 | `python scripts/sync_skill.py --check` |
| **命令契约自检** | SKILL.md 承诺的行为必须真的成立 | 17 条逐条校验 | **17/17 通过**（`--auto` 不提问、stdout 无 JSON、`--answer` 一次问完、退出码语义、产物守卫） ✅ | `python scripts/skill_smoke.py` |
| **模型在环边界成文** | 判定必须在确定性内核，模型不产生安全数值 | README 有边界表 | **判定/测量/阈值全在内核；模型只做编排·解读·回灌** ✅ | `README.md` 的「模型在环的边界」 |
| 机械断言总表 | 上面每条都要有断言 | 全部通过 | 全部通过（条数以脚本实时输出为准，不在文档里钉死） ✅ | `python scripts/run_tests.py` |

## 案例 2 的 6 条 finding（全部绑定真实位号）

| 规则 | 严重度 | 位号 | 真实器件（网表字段） |
|---|---|---|---|
| R07 | critical | Q1, C2 | HY5204 / MLCC |
| R01 | high | C2 | MLCC |
| R05 | high | R1, U1 | 压敏电阻 / STM32F103RET6 |
| R05 | high | R2, U1 | 电位器 / STM32F103RET6 |
| R06 | high | C2, U1 | MLCC / STM32F103RET6 |
| R09 | high | Q1 | HY5204 |

**被门禁拒绝的项**：`C1` 在声明里写成电容（X5R 10uF），但真实网表料号是 `1615-TLED-共阴`（LED）。引擎从真实料号反推角色为 `led`，与声明的 `capacitor` 矛盾，拒绝输出并记入 `gate.rejected_findings`。这一条是"结果不预设"的直接证据。

## R07 跨网络实测的证据明细

### 多网络铜板（真实编辑器内建，`fixtures/hv_clearance_pcb/`）

```
pcb_geometry.copper_by_net          = {"HV_BUS": {pad:1, trace:1}, "GND": {pad:1, via:1, trace:1}, "HV_AUX": {trace:1}}
pcb_geometry.cross_net_by_pair["GND|HV_BUS"]  -> 1.27   mm
pcb_geometry.cross_net_by_pair["GND|HV_AUX"]  -> 9.454  mm
finding.evidence.actual_mm           = 1.27
finding.evidence.required_mm         = 2.0      (Vdiff=310V, IEC 60664)
finding.evidence.measurement_basis   = measured_cross_net_copper_from_epcb2
finding.evidence.measured_between    = {"a": {"kind":"trace","net":"HV_BUS"}, "b": {"kind":"trace","net":"GND"}}
```

要点：电压差来自用户声明（设计参数），**间距是工具从 `.epcb2` 里的铜箔自己算的**——按铜箔边缘对铜箔边缘（走线段-段最短距离 − 两侧半宽）。声明里即使把 `clearance_mm` 写成 99，结论也不会变。

设计值与实测值一致：两条走线中心距 60 mil、线宽 10 mil → 铜箔边缘间距 50 mil = **1.27mm**。

### 同一块板上的合规对照

```
declared: HV_AUX vs GND, Vdiff=310V
实测: 9.454mm >= 2.0mm  →  total = 0
```

同一个电压、同一块板、同一套测量代码，只换网络对就改变结论——证明判定不是常数。

### 真实 NFC 工程（`fixtures/real_nfc_pcb/`）：测不出来就如实说测不出来

```
pcb_geometry.copper_by_net          = {"": {pad:2, via:1}, "NFC_ANT": {pad:2, via:2, trace:3}}
pcb_geometry.min_cross_net_edge_mm  = null      ← 该板只有 NFC_ANT 一个网络带铜
pcb_geometry.min_pad_to_edge_mm     = 0.864
pcb_geometry.min_pad_to_edge_owner  = {"kind":"via","net":"","num":null}   ← 这 0.864mm 属于一块无网络过孔
finding                             = （无）
gate.rejected_findings              = [{"rule":"R07","reason":"unmeasured: ...","net_hv":"NFC_ANT","net_lv":"GND"}]
```

**这一条是本次修订的核心。** 早先版本会把"任意焊盘/过孔到板框的最小距离 = 0.864mm"报成"NFC_ANT 与 GND 间距不足，critical"。问题有三层：

1. 0.864mm 那块过孔的 `netName` 是**空字符串**，跟 `NFC_ANT` 没关系（`NFC_ANT` 自己的最近焊盘是 2.057mm）；
2. 该工程里**根本没有 `GND` 网络的铜箔**，比"哪个网络"更根本的问题是不存在被比较的第二个网络；
3. 给 13.56MHz 天线标 310V 本身不合物理。

现在这三件事分别被处理：归属写进 `min_pad_to_edge_owner`；测不到就输出 `unmeasured`；310V 场景改用新建的多网络铜板，那里的 310V 是真实的隔离爬电电压。

## 硬门禁说明

`audit.py` 的 `emit()` 与角色推断共同构成双门禁：

- 位号不存在 → 拒绝，写入 `gate.rejected_findings`；
- 位号存在但器件类型与声明角色矛盾 → 拒绝，写入矛盾原因；
- 两者都通过 → 附上真实器件字段，写入 `verified_components`。

R07 在几何层面还有第三道约束：**测量值必须来自声明的那一对网络**。取不到就记 `unmeasured` 进 `gate.rejected_findings`，不允许用别的铜箔顶替。

## 关于 CLI 自测的诚实说明

CLI selftest 在复用会话上部分业务 API 可能返回错误（多次 `open --headless` 后会话进入脏状态）。工具如实记录每个 API 的返回值，`ok=true` 只表示"CLI 真实连通 + JS 在编辑器内真实执行"，不代表每个业务 API 都成功。干净会话下的完整链路证据在 `evidence/live_build_raw.txt`。

## 运行命令

```bash
# 0) 一条命令重生成全部证据（本目录所有数字的来源）
python scripts/make_evidence.py

# 0b) 11 条机械断言（CI 跑的就是它）
python scripts/run_tests.py

# 0c) 假阳性回归台
python scripts/bench.py --verbose

# 1. 提取三套夹具
python scripts/extract.py tests/fixtures/live_project --out facts.json
python scripts/extract.py tests/fixtures/real_nfc_pcb --out pcb.facts.json
python scripts/extract.py tests/fixtures/hv_clearance_pcb --out hv.facts.json

# 2. 三案例
python scripts/audit.py --facts facts.json --declared tests/case1_safe/declared.json --out c1.json
python scripts/audit.py --facts facts.json --declared tests/case2_unsafe/declared.json --out c2.json
python scripts/audit.py --facts facts.json --declared tests/case3_boundary/declared.json --out ghost.json

# 3. R08（必须用 case3 自身 .esch2 夹具）
python scripts/extract.py tests/case3_boundary --out case3.facts.json
python scripts/audit.py --facts case3.facts.json --declared tests/case3_boundary/declared.json --out r08.json

# 4. R07 跨网络实测（违规对 / 合规对 / 测不出来）
python scripts/audit.py --facts hv.facts.json --declared tests/fixtures/hv_clearance_pcb/declared_hv.json --out hv.json
python scripts/audit.py --facts hv.facts.json --declared tests/fixtures/hv_clearance_pcb/declared_hv_safe.json --out hv_safe.json
python scripts/audit.py --facts pcb.facts.json --declared tests/fixtures/real_nfc_pcb/declared_pcb.json --out pcb.json

# 5. 零声明路径（不填 declared.json）
python scripts/preflight.py bench/cases/known_good_ldo --html --out /tmp/ldo
python scripts/preflight.py bench/cases/known_good_mos --html --out /tmp/mos

# 6. 闭环：建议 → 应用 → 复跑
python scripts/preflight.py tests/fixtures/live_project \
  --declared tests/case2_unsafe/declared.json --fix --apply --out /tmp/loop

# 7. CLI 自测
python scripts/cli_bridge.py --selftest --workdir tests/evidence
```

## 跨厂商模型兼容性实测（四项机械断言）

同一份冻结样例（`evidence/model_samples/v1/`）+ 同一版提示词（v2 = `assets/model_prompt.md`）+ 四项断言：

| 厂商 | 模型 | 提示词 | 结果 | 证据 |
|---|---|---|---|---|
| 字节跳动（豆包） | `doubao-seed-2-1-pro-260915` | v2 | 四项全过 | `evidence/model_runs/doubao__doubao-seed-2-1-pro-260915__v2.json` |
| 智谱（GLM） | `glm-4-flashx-250414` | v2 | 四项全过 | `evidence/model_runs/zhipu__glm-4-flashx-250414__v2.json` |
| 智谱（GLM） | `glm-4-flash` | v2 | 四项全过 | `evidence/model_runs/zhipu__glm-4-flash__v2.json` |
| 字节跳动（豆包，桌面客户端） | 工作模式 / 对话模式 | v1 | 四项全过 | `evidence/model_runs/doubao__work.json`、`doubao__chat.json` |
| 智谱（GLM） | `glm-4-flashx-250414` / `glm-4-flash` | v1 | **未通过**（负面对照） | `evidence/model_runs/zhipu__glm-4-flashx-250414.json`、`zhipu__glm-4-flash.json` |

```bash
# 现行版本（v2）
ARK_API_KEY=<本机密钥> python scripts/model_check.py --vendor doubao \
    --model doubao-seed-2-1-pro-260915 --slug doubao-seed-2-1-pro-260915__v2
ZHIPU_API_KEY=<本机密钥> python scripts/model_check.py --vendor zhipu \
    --model glm-4-flashx-250414 --slug glm-4-flashx-250414__v2

# 复现 v1 历史记录
python scripts/model_check.py --vendor zhipu --model glm-4-flashx-250414 \
    --prompt assets/model_prompt_v1.md

# 只验证断言逻辑本身（不发请求）
python scripts/model_check.py --vendor doubao --offline-selftest
```

**v1 → v2 的原因**：v1 提示词没说明位号来源、也没排除网络名，智谱两款免费模型把 finding 标题里的网络名（`SDA`/`SCL`/`VCC_3V3`）当成位号，漏掉 `R1`/`R2`/`U1`，`ref_recall` 失败。v2 只做消歧，样例与断言口径都没放宽；v1 的失败记录一份未删。

## 本轮新增（v0.5.5，数字均从证据 JSON 读取）

| 案例 | 目标 | 预期 | 实测 | 证据 |
|---|---|---|---|---|
| 批量递归发现工程 | 真实用户按项目分文件夹也能扫到 | 嵌套目录内的工程被找到 | **2 个（projects/NFC板、projects/Power/power_board.epro2）** ✅ | `tests/evidence/batch_recursion_and_first_screen.json` |
| 工程单位是目录而非 .eprj3 文件 | 描述文件按工程名命名也能识别 | 目录被识别、描述文件不被当成工程 | **True ✅** | `tests/evidence/batch_recursion_and_first_screen.json` |
| 噪声目录被跳过 | node_modules 等不产生幽灵工程 | 扫描结果无噪声目录 | **True ✅** | `tests/evidence/batch_recursion_and_first_screen.json` |
| 仓库自带夹具可被批量扫到 | 用户拿官方 fixtures 试不报「没有可审工程」 | 全部工程被发现 | **3 个（hv_clearance_pcb、live_project、real_nfc_pcb）** ✅ | `tests/evidence/batch_recursion_and_first_screen.json` |
| 同名嵌套板输出不互相覆盖 | 两个子目录各有同名板 | 输出名唯一 | **True ✅** | `tests/evidence/batch_recursion_and_first_screen.json` |
| 报告首屏顺序 | 价值速览是第一节，四个数字先于结论卡 | 顺序成立 | **hero 居首=True、数字先于结论=True、四块瓷砖=4** ✅ | `tests/evidence/batch_recursion_and_first_screen.json` |
| 空判据不再打头 | 报告不以「0 条·无可判定结论」开场 | 该措辞不再出现 | **True ✅** | `tests/evidence/batch_recursion_and_first_screen.json` |

## 上一轮新增（v0.5.4，数字均从证据 JSON 读取）

| 案例 | 目标 | 预期 | 实测 | 证据 |
|---|---|---|---|---|
| 零输入容值账本（Moji B07） | 不填设计意图也给出可用数字 | 有账本、带位号与选项 | **+3V3：标称 140.4µF → 有效 42.3µF（30.1%）** ✅ | `tests/evidence/observations.json` |
| 账本不是新 finding / 新提问 | 只报物理事实 | findings 不增、待确认不增 | **findings 0 / questions 4** ✅ | `tests/evidence/observations.json` |
| HTML 首屏四项价值 | 状态之外先给风险/观察/待确认/覆盖 | 四项均可见 | **实测风险 / 物理观察 / 待你确认 / 规则覆盖 全在 HTML** ✅ | `tests/evidence/observations.json` |

## 上一轮新增（v0.5.3，数字均从证据 JSON 读取）

| 案例 | 目标 | 预期 | 实测 | 证据 |
|---|---|---|---|---|
| 追问收敛（Moji B07） | 一次审查的待确认项可读 | ≤ 6 条 | **53 → 4** ✅ | `tests/evidence/question_consolidation.json` |
| 推断类规则不进 findings（B08） | R05 仅作人工核对提问 | findings 0 / questions 4 | **4 → 0 findings / 4 questions** ✅ | `tests/evidence/inferred_to_questions.json` |
| 首屏交付价值 | 状态之外先给风险/待确认/覆盖 | 三项均可见 | **实测风险 / 待你确认 / 规则覆盖 全在 HTML** ✅ | `tests/evidence/inferred_to_questions.json` |
| R05 误报治理标注 | 先标注后调规则 | 每条有 basis + confidence | **11 条，TP=0 FP=9 N/A=2** | `tests/evidence/labeling.json` |
| 20 块批量同口径重跑（v0.6.4） | SHA-256 逐块一致 | 全部匹配 | **20 块，sha256_all_match=True；clear_core=4，严格 clear=0** ✅ | `tests/evidence/comparison_20boards.json` |
| 网名恢复（20 块实板） | 无标导线引脚从板级真实网名补回，不编造 | 空网名大幅下降；0 个 NET_001 | **5364 → 22（恢复 5342，99.6%）** ✅ | `tests/evidence/network_recovery.json` |

## 复现命令

```bash
python scripts/run_tests.py                         # 断言全过
python scripts/bench.py                             # 3/3 合规板静默
python scripts/preflight.py --self-check            # 环境自检
python scripts/preflight.py <project> --html --fail-on critical
python scripts/preflight.py --batch D:/Desktop/嘉立创 --csv batch.csv --fail-on critical
python scripts/record_question_consolidation.py     # 重算追问收敛证据
python scripts/record_inferred_to_questions.py      # 重算推断类迁移证据
python scripts/emit_net_recovery.py                  # 重算 20 块板网名恢复证据
python scripts/compare_20boards.py                   # 重算 20 块同口径对比
```

> 本表由 `scripts/build_acceptance.py` 生成；基础表来自 `tests/README.md`，
> 新增行的数字直接读证据 JSON，不手写。
