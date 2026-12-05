# 参数级安全裕量审查规则库 (Safety Margin Rules)

本规则库只收录**ERC/DRC 不会报、但会导致烧板或隐性失效**的工程问题。
定位：`eda-preflight` 做"参数是否在物理边界内"的审查，官方 DRC 做"连接是否符合规则"的检查，二者互补不重叠。

每条规则包含：输入条件、计算/推理过程、证据输出、严重度、置信度。

## 执行前必须过双门禁

1. **位号门禁**：finding 引用的每个位号必须在真实编辑器导出的网表里存在；不存在 → 记入 `gate.rejected_findings`，不输出。
2. **器件类型门禁**：从网表的 `Manufacturer Part` / `Description` 反推真实角色（LED / 电容 / 电阻 / 电位器 / 压敏 / MOS / IC / unknown），与声明中的角色比对；矛盾 → 拒绝并记原因。例：`C1` 声明为电容但真实料号是 `1615-TLED-共阴` → 推断 LED，拒绝。电位器按电阻处理（分压数学等价）。

声明文件只提供**手册参数**（介质、耐压、工作点）与**设计意图**（电压等级、电源域），绝不单独定义"这个位号是什么器件"或"间距是多少"。这是"结果不预设"的机制保证。

---

## R01 · MLCC 直流偏压（DC-Bias）容值降额

**工程问题**：X5R/X7R/Y5V 类高介电常数 MLCC，在施加直流偏压后有效容值会大幅下降（典型 0805 X5R 10uF 在 80% 额定电压下可掉 60–80%）。DRC 只看"有没有电容、容值多少"，不看"偏压下还剩多少"。后果：LC 滤波器谐振点漂移、纹波超标、LDO 环路不稳定。

**输入**：
- 电容的网络名（判断是否为直流轨：VIN/VCC/+5V/3V3/VBUS 等）
- 电容的介质（X5R/X7R/Y5V/C0G/NP0）与额定电压、封装、标称容值
- 该网络的直流电压（用户声明或由网络名推断）

**判定**：
```
Vbias_ratio = Vdc / V_rated
derated_C = C_nom × retention(Vbias_ratio, dielectric)
if derated_C < C_required × (1 - tolerance)  →  风险
```
retention 保守查表（无厂家曲线时的下限估计）：

| 介质 | 20% Vr | 50% Vr | 80% Vr | 100% Vr |
|------|--------|--------|--------|---------|
| C0G/NP0 | 0.98 | 0.97 | 0.96 | 0.95 |
| X7R | 0.90 | 0.70 | 0.40 | 0.30 |
| X5R | 0.85 | 0.60 | 0.30 | 0.20 |
| Y5V | 0.50 | 0.20 | 0.08 | 0.05 |

**证据**：`{ref, net, dielectric, Vdc, Vr, C_nom, C_derated, C_required, verdict}`
**严重度**：high（电源滤波） / medium（信号耦合） / low（非关键）
**置信度**：高（物理规律明确；具体保留率依厂家曲线浮动，报告注明"保守估计"）

---

## R02 · 电容额定电压对浪涌/尖峰的裕量

**工程问题**：VBUS/USB 口、继电器/电机负载旁的电容，选型时按稳态电压选 6.3V/10V，忽略插拔浪涌与感性尖峰，长期工作后击穿短路。DRC 不查耐压。

**输入**：网络类型（USB VBUS / 电机 / 继电器 / 普通 LDO 输出）、电容额定电压、稳态电压。
**判定**：
```
要求耐压 ≥ Vsteady × K_surge
K_surge: USB VBUS = 1.5 (5V→7.5V, 推荐 10V/16V)
         电机/继电器 = 2.0 (12V→24V, 推荐 25V/35V)
         普通 LDO = 1.3
```
**证据**：`{ref, net, net_type, Vsteady, Vrated, K_surge, Vrequired, verdict}`
**严重度**：high
**置信度**：高

---

## R03 · 反馈分压电阻的功耗与精度漂移

**工程问题**：Buck/LDO 反馈分压用 0402 电阻、总阻值过小（如 10k 以下在 12V 下），电阻自热导致阻值漂移，输出电压随温度跑偏；或分压比算错导致 Vout 不在目标范围。DRC 不知道哪个网络是 FB。

**输入**：FB 网络上的电阻分压链（从上轨到 GND）、各电阻阻值与封装、芯片 Vref、目标 Vout。
**判定**：
```
Vout_calc = Vref × (1 + Rtop/Rbottom)
P_total = Vout² / (Rtop + Rbottom)
电阻额定功率（按封装）: 0402=0.063W, 0603=0.1W, 0805=0.125W
if P_resistor > 0.5 × P_rated  →  温漂风险（降额要求）
if |Vout_calc - Vout_target| / Vout_target > tolerance  →  分压比错误
```
**证据**：`{refs, Rtop, Rbottom, Vref, Vout_calc, Vout_target, P_total, P_rated, verdict}`
**严重度**：high
**置信度**：中（依赖 Vref 与目标值准确）

---

## R04 · 去耦电容的有效性与布局距离

**工程问题**：每个 IC 电源脚都要有去耦电容，但"有电容"不等于"有效"：容值过大（如 10uF 当唯一去耦，高频阻抗高）、距离过远（>3mm 引线电感抵消去耦）、共用一个电容给多个 IC。DRC 只查连接。

**输入**：IC 电源脚、同网络的电容及其容值/封装/坐标、IC 坐标。
**判定**：
```
对每个 IC 电源脚：
  - 同网络电容数量 == 0        → CRITICAL: 无去耦
  - 仅单个电容且 C > 10uF      → MEDIUM: 缺高频去耦(需并联 100nF)
  - 电容到 IC 距离 > 3mm        → MEDIUM: 布局过远
  - 多个 IC 共用单个电容        → MEDIUM: 去耦共享
```
**证据**：`{ic_ref, power_pin, caps:[{ref, C, dist_mm}], issues:[]}`
**严重度**：critical/high/medium
**置信度**：中（距离需从布局或用户声明获取）

---

## R05 · 上拉/下拉缺失（浮空输入）

**工程问题**：I2C SDA/SCL 无上拉、复位脚/BOOT/使能脚无默认状态，导致上电随机、通信失败。DRC 的 unconnected pin 检查在"网络标签连着但没实物上拉"时可能不报。

**输入**：网络名（含 I2C_SDA/SCL/RESET_n/BOOT/EN 等关键字）、该网络是否有上拉/下拉电阻或内部上拉声明。
**判定**：
```
I2C 信号 → 必须有上拉电阻到 VCC（4.7k 典型）或声明内部上拉
RESET_n / BOOT / EN → 必须有默认状态（上拉或下拉）
```
**证据**：`{net, signal_type, pull:{type, ref, value}, verdict}`
**严重度**：high
**置信度**：中高

---

## R06 · 跨电源域直连（0Ω/磁珠隔离需声明）

**工程问题**：模拟地/数字地、3V3/1V8 等不同域被直接短接，或通过 0Ω/磁珠连接但未在 BOM 标注。DRC 只看到"连通"，不知道这是两个域。

**输入**：网络名列表、用户声明的域映射（如 `AGND|PGND` 应隔离）、连接元件（0R/磁珠）。
**判定**：
```
if 两个不同域名出现在同一连通网络 且 未声明允许直连 → HIGH
if 通过 0R/磁珠连接 且 未在声明白名单 → MEDIUM (需确认意图)
```
**证据**：`{nets, domains, connection, verdict}`
**严重度**：high/medium
**置信度**：中（强依赖用户声明的域映射）

---

## R07 · 高压网络爬电距离与安规间距

**工程问题**：AC 市电、POE、高压直流（>60V）网络之间或高压对低压的 PCB 间距不足，安规过不了或击穿。DRC 只按普通线宽间距查，不按安规等级。

**输入**：网络电压等级（用户声明，属设计参数，不在 PCB 文件里）；间距由工具**从 `.epcb2` 真实读取**，用户手填的 `clearance_mm` 仅作对照、不参与判定。
**几何测量（extract.py，只读）**：
- 从 `LAYER` 记录找 `layerType=OUTLINE`（layerId=11）的 `POLY.path`，取真实板框顶点；
- 铜箔对象来自 `PAD` / `VIA` / `LINE`（走线）/ `POLY`、`FILL`（覆铜，且层必须为铜层）；
- **每一块铜箔都记录它自己的 `netName`**，按网络分组输出 `copper_by_net`；
- 跨网络间距按**铜箔边缘对铜箔边缘**计算：走线段-段最短距离 − 两侧半宽（焊盘/过孔按等效半径，覆铜按多边形轮廓）；
- 铜箔到板框的距离单独计算，并带归属（`min_pad_to_edge_owner`）。

**判定**：
```
V>60V 与 V<=60V 之间最小间距要求（污染等级2, 海平面）:
  60-150V: 0.5mm
  150-300V: 1.0mm
  300-500V: 2.0mm
  >500V: 按 IEC 60664 查表

# 只接受"声明的那一对网络"之间的实测距离
actual = cross_net_by_pair[sort(net_hv, net_lv)]   # 来自两个网络各自的真实铜箔
if actual 不可得:
    → 不出 finding，记 unmeasured 到 gate.rejected_findings
      （原因区分：网络无铜 / 两网络都有铜但无跨网络对 / 无几何）
if actual < required → critical, measurement_basis = measured_cross_net_copper_from_epcb2
```

**为什么不允许回退到"任意铜箔到板框的距离"**：那是另一个物理量。把它当作跨网络间距报出去，等于用一块无网络的过孔去代表一对根本不存在的网络——数字为真、归属为假，比测不出来更危险。测不出来就如实写 `unmeasured`。

无网表但有真实 PCB 几何时进入纯几何模式，只输出本规则的几何结论；声明中的 `clearance_mm` 不覆盖实测值。
**证据**：`{net_hv, net_lv, Vdiff, required_mm, actual_mm, measurement_basis, declared_clearance_mm, outline_points, pcb_bytes}`
**严重度**：critical
**置信度**：高（间距来自工程文件实测）；纯声明时为中，并在 `measurement_basis` 中标注 `declared_only_no_pcb_geometry`。

---

## R08 · 网表画法可读性（AI 生成原理图的典型坏味道）

**工程问题**：AI 生成的原理图大量使用网络标签而几乎不画真实导线（"网表画法"），机器能连、人无法审核，后续改版和维护风险极高。这是 EDA 社群公认的 AI 出板痛点，但 DRC 完全不报。

**输入**：原理图页的 NETLABEL 数量、WIRE 数量、COMPONENT 数量。
**判定**：
```
label_per_component = NETLABEL_count / max(COMPONENT_count, 1)
wire_per_component  = WIRE_count / max(COMPONENT_count, 1)
if label_per_component > 3 且 wire_per_component < 0.5 → HIGH: 疑似网表画法
```
**证据**：`{sheet, netlabels, wires, components, ratio, verdict}`
**严重度**：medium（工程可维护性）
**置信度**：中高

---

## R09 · MOS/二极管 功率与 SOA 粗筛

**工程问题**：MOS 用于开关大电流时，Rds(on)×I² 功耗或 Vds 峰值超出 SOA，手册没细看就选型，上来就烧。DRC 不查功率。

**输入**：器件型号（可查库）、流经电流、Vds、导通电阻（用户声明或库数据）；**封装取自真实网表的 `FootprintName`，声明里的 `package` 只作对照**。
**判定**：
```
P_cond = I_rms² × Rds_on
pk = 从网表 FootprintName 识别的封装类；识别不到才退回声明的 package
P_max_pkg = 封装热阻推算（SOT23≈0.25W, SO8≈0.5W, TO252≈1.5W,
            TO220≈2.0W, TO247≈50W（需散热条件），其余保守取 0.25W）
if P_cond > 0.6 × P_max_pkg → HIGH
if Vds_peak > 0.8 × Vds_rated → HIGH
if 声明 package ≠ 网表封装类 → 在证据中记 package_conflict=true，结论仍以网表为准
```
**为什么要以网表为准**：跨模型验证时豆包发现过一个真 bug——夹具声明写 `sot23`，网表实际是 `TO-247-3`，按 SOT23 的 0.25W 上限会把 0.29W 误判成"功耗超标"，而真实 TO-247 的 50W 上限下这一项根本不成立。声明值与工程文件冲突时，以工程文件为准；冲突本身作为证据保留，不悄悄抹掉。

**证据**：`{ref, part, I_rms, Vds_peak, Rds_on, P_cond, P_max, P_max_basis, package_declared, package_from_netlist, netlist_footprint, package_conflict, Vds_rated, issues}`
**严重度**：high
**置信度**：中（依赖准确的工作点）

---

## 规则优先级与输出约定

- 一条规则命中即生成一条 Finding，含 `rule_id / severity / confidence / evidence / suggestion / source`。
- `source` 标注证据来自：`<netlist>`（实际网表）、`<declared>`（用户声明）、`<inferred>`（规则推断）。三者必须在报告中区分。
- 不对"未在输入中找到证据"的情况报风险（避免幻觉），只在报告中列"未覆盖检查项"。
- 严重度排序：critical > high > medium > low。
