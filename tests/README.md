# 测试案例与运行证据（真实工程版）

所有数字均来自 `evidence/` 下已落盘的 JSON，不是手算或预估。

> **case1 / case2 / case3 怎么跑**：这三个目录里**只有 `declared.json`（设计意图），没有原理图**，它们的输入是 `fixtures/live_project` 的真实网表。两步走：
> ```bash
> python scripts/extract.py tests/fixtures/live_project --out live.facts.json
> python scripts/audit.py --facts live.facts.json \
>   --declared tests/case2_unsafe/declared.json --out case2.report.json
> ```
> 把 `tests/case2_unsafe` 直接传给 `preflight.py` 会被**明确拒绝**（目录里没有工程文件），不会静默输出「0 条」。

> **夹具来源说明**：`fixtures/real_nfc_pcb/` 是用户提供的课程工程（原题含学校名称），仅作离线几何解析夹具使用，不含第三方商业资料。若权利人希望撤下，可直接删除该目录，几何规则改用 `fixtures/hv_clearance_pcb/` 复现。

> **4.1.126 单文件归档证据**：`evidence/open_platform_126/summary.json` 记录的是一块编辑器 4.1.126 的单文件 `.epru` 工程实测读数（238 个文档、1065 个从封装库展开的焊盘；修正封装 CANVAS 原点后负间距 66 → 0，板框覆盖 100%，几何门禁 trusted，参数层从符号库重建出 120 条网络、1293 个引脚触点，9 条规则可自动评估 6 条；结论仍是 indeterminate，因为 R03/R07/R09 缺设计意图，0 findings ≠ 通过）。不含位号、料号、几何文件或本地路径。
> **开源工程证据**：`evidence/open_platform/` 来自立创开源硬件平台（OSHWHub）公开工程「CyberDuck 低成本桌面级多模态具身智能开发平台」（作者 birdd）。仓库只保存本工具生成的报告与图形摘录，不含原始工程文件；归档 SHA256 与复现命令见 `source.json`。README 首屏两图均出自这块板。

> **夹具证据由 `python scripts/make_evidence.py` 一条命令重生成。**
> 任何一个数字都不是手写的：脚本跑真实夹具、真实解码器、真实 bench、真实闭环，然后把产物写进 `evidence/`。CI 也会跑这条命令。`open_platform/` 例外——它来自公开 `.epro2` 实测，原始工程不入库，SHA256 见 `source.json`。

本目录含**三套真实夹具 + 三块真实编辑器内建的 bench 板**：

1. `fixtures/live_project/` — `lceda-pro` 在真实编辑器内创建的工程，含 6 个真实库器件、10 条真实 WIRE、36KB 原生网表。
2. `fixtures/real_nfc_pcb/` — 用户在嘉立创EDA画的 NFC 工程，含 290KB 真实 PCB（板框 5 点、4 焊盘、3 过孔、3 条铜走线）。
3. `fixtures/hv_clearance_pcb/` — 在**真实编辑器内**用 `eda.pcb_Primitive*` 建的多网络铜板（34KB），三个网络各自带真实铜箔：HV_BUS / GND / HV_AUX。由 `scripts/build_hv_fixture.js` 生成。
4. `../bench/cases/` — **3 块已知合规板**，由 `scripts/build_bench_board.py` 在真实编辑器内按规格文件建出，编辑器自身网表逐脚自检通过。

## 目标验收表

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
