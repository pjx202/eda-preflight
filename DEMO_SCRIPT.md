# 演示视频脚本（3–5 分钟，无需露脸）

赛事要求：说明使用场景 → 真实输入与操作 → 可核验结果 → 条件变化/异常处理 → 完成情况与限制。
按下面 6 镜录屏即可，每段都对着真实终端输出，不需要剪辑技巧。

---

## 镜头 1（0:00–0:30）· 立项目标与痛点

**画面**：README 顶部 + 规则表。

**口播**：
> 我是彭俊溪，这个作品叫 eda-preflight。ERC/DRC 回答"连接对不对"，我回答"参数会不会烧板"。官方的 DRC 和 eprj3 skill 已经做了 D001 到 D014，我补的是物理边界这一层——X5R 电容偏压下掉容、爬电距离不够、满屏网络标签没真连线。口号是：DRC 清零不等于能点亮。

**要点**：明确"不与官方工具重复"。

---

## 镜头 2（0:30–1:20）· 真实工程与真实接入

**画面**：打开嘉立创EDA专业版 → 显示真实 NFC 工程 → 终端跑：

```bash
python scripts/cli_bridge.py --selftest --workdir tests/evidence
```

**口播**：
> 这不是预设数据。这是 lceda-pro 4.1.93 在真实编辑器里执行 JS 导出的网表，证据文件里记录了每个 API 的真实返回值。任务板上有 6 个真实库器件、10 条真实导线。

**展示**：`tests/evidence/live_build_raw.txt` 里真实的工程 UUID 和器件列表。

---

## 镜头 3（1:20–2:20）· 核心亮点：从 PCB 文件自己测出间距

**画面**：打开 `tests/fixtures/real_nfc_pcb/pcb/PCB1.epcb2`（290KB，肉眼看是密密麻麻的坐标），然后终端跑：

```bash
python scripts/extract.py tests/fixtures/real_nfc_pcb --out pcb.facts.json
python scripts/audit.py --facts pcb.facts.json \
  --declared tests/fixtures/real_nfc_pcb/declared_pcb.json --out pcb.report.json
```

**口播**：
> 这是我在嘉立创画的真实 NFC 工程。工具从 OUTLINE 层读出板框 5 个顶点，从 PAD 和 VIA 记录读出 4 个焊盘、3 个过孔的坐标，自动算出铜箔到板边最小 0.864 毫米。用户只提供电压 310V——这是设计参数，PCB 文件里没有。工具按 IEC 60664 算出要求 2.0 毫米，判定不合格。注意证据里的 measurement_basis 写的是 measured_pad_to_outline_from_epcb2，不是我手填的。

**展示**：`pcb.report.json` 的 `actual_mm=0.864`、`measurement_basis` 字段。

---

## 镜头 4（2:20–3:10）· 条件变化：改一个值，结论跟着变

**画面**：终端展示两次运行对比。先跑安全声明（把电压改成 24V）：

```bash
# 用编辑器打开 declared_pcb.json，把 vdiff 从 310 改成 24，另存为 declared_safe.json
python scripts/audit.py --facts pcb.facts.json \
  --declared tests/fixtures/real_nfc_pcb/declared_safe.json --out safe.json
# 期望：total=0（24V 要求 0.5mm，实测 0.864mm 合格）
```

**口播**：
> 现在我只改一个值：电压从 310 伏改成 24 伏。24 伏要求 0.5 毫米，实测 0.864 毫米，结论翻转成合格，零告警。这证明结论是算出来的，不是写死的。

---

## 镜头 5（3:10–4:00）· 双门禁：拒绝假数据

**画面**：终端跑 case2 和 case3：

```bash
python scripts/audit.py --facts facts.json \
  --declared tests/case2_unsafe/declared.json --out c2.json
python scripts/audit.py --facts facts.json \
  --declared tests/case3_boundary/declared.json --out ghost.json
```

**口播**：
> 首道门禁是位号：声明里写 GHOST_999，真实网表没有，被拒。第二道门禁是器件类型：声明说 C1 是 X5R 电容，但网表里它的料号是 1615-TLED-共阴——一颗 LED。工具从料号反推角色，判定矛盾，拒绝这条，并把原因写进证据。这两道门禁是我对"结果不预设"的机制保证。

**展示**：`c2.json` 的 `gate.rejected_findings` 里那句完整原因。

---

## 镜头 6（4:00–4:30）· 完成情况与限制

**口播**：
> 已实现：9 条规则、双门禁、CLI 真接入、PCB 几何实测、从零可复现。限制如实说：手册参数比如介质、耐压、工作点仍需用户提供，因为这些信息本来就不在原理图里；板边距离用轴对齐包围盒做保守近似；不替代 ERC/DRC。仓库有连续 commit 记录、中文 README、目标验收表和 5 个可运行测试案例。

**结尾字幕**：`#嘉立创EDA AI生态热身赛`

---

## 录前检查清单

- [ ] 终端字体够大，命令和输出能看清
- [ ] `python scripts/extract.py tests/fixtures/live_project` 先跑通一次
- [ ] 准备 `declared_safe.json`（复制 declared_pcb.json，vdiff 改 24）
- [ ] 全部命令在仓库根目录执行
- [ ] 视频简介/话题栏**原样**填 `#嘉立创EDA AI生态热身赛`
