# CHANGELOG

两个版本号，各管一件事：

- **软件版本**（`scripts/toolmeta.py` 的 `TOOL_VERSION`）：代码变了就变。
- **规则集版本**（`rules.json` 的 `rules_version`）：**阈值变了就必须变**，哪怕代码一行没动。

报告里两个都写。三个月后有人问「我那块板当时是用哪套数判的」，答案在这份文件里，也在每份报告的 `tool.rules_version` 与 `ruleset.thresholds_applied` 里。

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
