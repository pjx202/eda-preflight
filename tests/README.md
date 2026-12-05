# 测试案例与运行证据（真实工程版）

所有数字均来自 `evidence/` 下已落盘的 JSON，不是手算或预估。本目录含**两套真实夹具**：

1. `fixtures/live_project/` — `lceda-pro` 在真实编辑器内创建的工程，含 6 个真实库器件、10 条真实 WIRE、36KB 原生网表。
2. `fixtures/real_nfc_pcb/` — 用户在嘉立创EDA画的 NFC 工程，含 290KB 真实 PCB（板框 5 点、4 焊盘、3 过孔）。

## 目标验收表

| 案例 | 目标 | 预期 | 实测 | 证据 |
|---|---|---|---|---|
| extract 真实工程 | 从原生网表读到真实器件 | components ≥ 5 | **6** ✅ | `evidence/live.facts.json` |
| extract 落盘原理图 | 从 `.esch2` 读到真实 WIRE | wires ≥ 5 | **10** ✅ | `evidence/live.facts.json` |
| extract 真实 PCB | 从 `.epcb2` 读到板框与铜箔 | pads ≥ 4, outline ≥ 4 | **4 pads / 3 vias / 5 points** ✅ | `evidence/real_nfc.facts.json` |
| case1_safe | 声明值在边界内 → 不误报 | total = 0 | **0** ✅ | `evidence/case1_safe.report.json` |
| case2_unsafe | 多规则命中且绑定真实位号 | total ≥ 5, critical ≥ 1 | **6（critical 1 / high 5）** ✅ | `evidence/case2_unsafe.report.json` |
| 类型门禁 | LED 冒充电容被拒 | rejected ≥ 1 | **C1 被拒** ✅ | `evidence/case2_unsafe.report.json` |
| case3 幽灵位号 | 不存在的位号被拒 | total=0, rejected≥1 | **0 / 1** ✅ | `evidence/case3_ghost.report.json` |
| case3 R08 | 网表画法命中 | R08 ≥ 1 | **1（R08）** ✅ | `evidence/case3_r08.report.json` |
| **R07 几何实测** | 从 PCB 文件自测间距 | 命中且来源=epcb2 | **0.864mm < 2.0mm，critical** ✅ | `evidence/real_nfc_pcb.report.json` |
| CLI 真实接入 | 编辑器内建工程+导出网表 | ok=true, 6 器件 | **通过** ✅ | `evidence/live_build_raw.txt` |
| CLI selftest | 连通性与 API 可调用 | ok=true, 版本非空 | **4.1.93** ✅ | `evidence/selftest_evidence.json` |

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

## R07 几何实测的证据明细

```
pcb_geometry.outline_points      = 5        (OUTLINE layer, layerId=11)
pcb_geometry.pads                = 4
pcb_geometry.vias                = 3
pcb_geometry.min_pad_to_edge_mm  = 0.864
finding.evidence.actual_mm       = 0.864
finding.evidence.required_mm     = 2.0      (Vdiff=310V, IEC 60664)
finding.evidence.measurement_basis = measured_pad_to_outline_from_epcb2
finding.evidence.declared_clearance_mm = 0.864  (仅作对照，不作为测量值)
```

要点：电压差来自用户声明（设计参数），间距是工具**从 `.epcb2` 自己读的**。声明里即使把 `clearance_mm` 写成 99，结论也不会变——因为实际距离由几何决定。

## 硬门禁说明

`audit.py` 的 `emit()` 与角色推断共同构成双门禁：

- 位号不存在 → 拒绝，写入 `gate.rejected_findings`；
- 位号存在但器件类型与声明角色矛盾 → 拒绝，写入矛盾原因；
- 两者都通过 → 附上真实器件字段，写入 `verified_components`。

## 关于 CLI 自测的诚实说明

CLI selftest 在复用会话上部分业务 API 可能返回错误（多次 `open --headless` 后会话进入脏状态）。工具如实记录每个 API 的返回值，`ok=true` 只表示"CLI 真实连通 + JS 在编辑器内真实执行"，不代表每个业务 API 都成功。干净会话下的完整链路证据在 `evidence/live_build_raw.txt`。

## 运行命令

```bash
# 1. 提取两套夹具
python scripts/extract.py tests/fixtures/live_project --out facts.json
python scripts/extract.py tests/fixtures/real_nfc_pcb --out pcb.facts.json

# 2. 三案例
python scripts/audit.py --facts facts.json --declared tests/case1_safe/declared.json --out c1.json
python scripts/audit.py --facts facts.json --declared tests/case2_unsafe/declared.json --out c2.json
python scripts/audit.py --facts facts.json --declared tests/case3_boundary/declared.json --out ghost.json

# 3. R08（必须用 case3 自身 .esch2 夹具）
python scripts/extract.py tests/case3_boundary --out case3.facts.json
python scripts/audit.py --facts case3.facts.json --declared tests/case3_boundary/declared.json --out r08.json

# 4. PCB 几何实测
python scripts/audit.py --facts pcb.facts.json --declared tests/fixtures/real_nfc_pcb/declared_pcb.json --out pcb.json

# 5. CLI 自测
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
