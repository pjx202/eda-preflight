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

## 镜头 3（1:20–2:20）· 核心亮点：从 PCB 文件自己测出两个网络之间的真实间距

**画面**：打开 `tests/fixtures/hv_clearance_pcb/pcb/PCB1.epcb2`（34KB，坐标密集），然后终端跑：

```bash
python scripts/extract.py tests/fixtures/hv_clearance_pcb --out hv.facts.json
python scripts/audit.py --facts hv.facts.json \
  --declared tests/fixtures/hv_clearance_pcb/declared_hv.json --out hv.report.json
```

**口播**：
> 这块板是我用 lceda-pro 在真实嘉立创编辑器里建的，三个网络各自都有真实铜箔：HV_BUS、GND、HV_AUX。工具读出每块铜箔自己的 netName，按网络分组，然后按铜箔边缘到铜箔边缘算间距——不是中心距近似。HV_BUS 和 GND 的走线边缘间距实测 1.27 毫米。用户只提供电压 310 伏，这是设计参数，PCB 文件里没有；工具按 IEC 60664 算出要求 2.0 毫米，判定不合格。注意证据里的 measurement_basis 写的是 measured_cross_net_copper_from_epcb2，还记了 measured_between，是哪两块铜箔。

**展示**：`hv.report.json` 的 `actual_mm=1.27`、`measurement_basis`、`measured_between` 字段。

---

## 镜头 4（2:20–3:10）· 换一组网络，结论跟着变；测不出来就如实说测不出来

**画面**：终端展示两次运行对比。

```bash
# 4a. 同一块板，换成合规的那对网络：应 0 findings
python scripts/audit.py --facts hv.facts.json \
  --declared tests/fixtures/hv_clearance_pcb/declared_hv_safe.json --out hv_safe.json
# 期望：total=0（HV_AUX↔GND 实测 9.454mm ≥ 2.0mm）

# 4b. 用户真实 NFC 工程：该板只有一个网络带铜，应报 unmeasured
python scripts/audit.py --facts pcb.facts.json \
  --declared tests/fixtures/real_nfc_pcb/declared_pcb.json --out pcb.report.json
# 期望：total=0，rejected_findings 里写着 unmeasured
```

**口播**：
> 先看 4a。同一块板、同样 310 伏，我只把比较的网络换成 HV_AUX 和 GND，实测 9.454 毫米，合格，零告警。同一套代码、同一个几何，换一组网络结论就变——说明它是算出来的。
>
> 再看 4b，这是我自己在嘉立创画的真实 NFC 工程。这里我要坦白一件事：早先的版本会报一条"NFC_ANT 与 GND 间距 0.864 毫米，不合格"。那个 0.864 其实是一块 netName 为空的过孔到板边的距离，跟 NFC_ANT 没关系；而且这块板只有 NFC_ANT 一个网络带铜，根本不存在 GND 的铜箔。所以我把这条改掉了：测不出来就写 unmeasured，不编数字。一个测不出来的量，报一个别的铜箔的数字，比报不出来危险得多。

**展示**：`hv_safe.json` 的 `total=0`；`pcb.report.json` 的 `gate.rejected_findings` 里那行 `unmeasured`，以及 `real_nfc.facts.json` 里 `min_pad_to_edge_owner` 标明这块 0.864 属于无网络过孔。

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
> 已实现：9 条规则、两道硬门禁、CLI 真接入、PCB 跨网络铜箔实测、L1–L4 零声明自动推断、改动后可复验的闭环，从零可复现。限制如实说：介质和耐压从料号解码、工作电压从网络名和稳压器输出推断、分压和 MOS 额定值从拓扑反推，但仍有少数物理上不存在的值——比如高压场景的电压声明、MOS 工作电流——要问你一次，工具只问那一个数，不把缺参数的规则当成已通过；铜箔间距按边缘算，覆铜内部的挖空没细分；板边距离用轴对齐包围盒做保守近似；不替代 ERC/DRC。仓库有连续 commit 记录、中文 README、目标验收表，以及 case1/2/3 三个可运行测试案例和 3 块合规板回归。

**结尾字幕**：`#嘉立创EDA AI生态热身赛`

---

## 录前检查清单

- [ ] 终端字体够大，命令和输出能看清
- [ ] `python scripts/extract.py tests/fixtures/live_project` 先跑通一次
- [ ] `python scripts/extract.py tests/fixtures/hv_clearance_pcb` 先跑通一次
- [ ] 全部命令在仓库根目录执行
- [ ] 视频简介/话题栏**原样**填 `#嘉立创EDA AI生态热身赛`
