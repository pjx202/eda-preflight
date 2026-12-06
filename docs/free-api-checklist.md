# 免费 / 可直接接的 API 清单（2026-12-06 核实）

> 只写核实过的事实，不猜。来源见文末。
> 目标是给 `eda-preflight` 补厂商实测数：**目前 5 家已过（豆包、智谱、腾讯混元、Moonshot Kimi、阿里云百炼 DashScope），2 家待测（DeepSeek / OpenAI，均无免费层）**。

## 结论先行：有四家"真免费"，两家"要花钱"

| 厂商 | 免费性质 | 够不够跑一次实测 | 项目里已接 | 建议 |
|---|---|---|---|---|
| **智谱 GLM** | `GLM-4-Flash` **永久免费** | ✅ 已通过 | ✅ | 已计入，不用动 |
| **腾讯混元 TokenHub** | 新用户实名 **每模型 100 万 tokens / 1 年** | ✅ **已通过** | ✅ | WorkBuddy 自己背后的模型，已计入 |
| **阿里云百炼 DashScope** | 新用户实名 **7000万+ tokens / 90天** | ✅ **已通过** | ✅ | `qwen-flash` 四项断言全过，已计入 |
| **讯飞星火** | `Spark Lite` **永久免费**（QPS 2） | ✅ 够 | ❌ 需加 vendor | 想再多一家就接 |
| **商汤 SenseNova** | Token Plan **公测全免费**（1500次/5小时） | ✅ 够 | ❌ 需加 vendor | OpenAI 兼容，好接 |
| **Moonshot Kimi** | 新用户实名送 **15 元券 / 30天**（各来源 15 元/3 个月口径不一，以控制台为准） | ✅ **已通过** | ✅ | 已计入，`kimi-k3.1-pro` 四项断言全过 |
| **硅基流动** | 新用户实名 **14 元券 / 180天** | ✅ 够 | ❌ 需加 vendor | 聚合 DeepSeek/Qwen/GLM |
| DeepSeek | **无免费层**，按量计费 | ⚠️ 需充值 | ✅ | 极便宜，非免费 |
| OpenAI | 无免费层 | ❌ | ✅ | 不必凑 |

**豆包原问题"有没有免费可以接的 API"的答案**：
 Moonshot（Kimi）与 DashScope（阿里云百炼）均已零成本实测通过；剩下 DeepSeek / OpenAI 无免费层。

## 腾讯混元（已实测通过，WorkBuddy 自己背后的模型）

**领取入口**（三步，全程三分钟）：

1. https://cloud.tencent.com/product/tokenhub — 注册 + 实名（硬门槛）
2. https://console.cloud.tencent.com/tokenhub/models — 右上角「新用户福利 免费体验」→ 勾 **Hy4** → 立即领取（每模型 100 万 tokens / 1 年）
3. https://console.cloud.tencent.com/tokenhub/apikey — 创建 Key，范围选「全选」，**Secret Key 只显示一次，立刻复制**

**一条命令实测**（配置已内置 `hy4-flash` + `--no-think`，不用记任何 flag）：

```bash
export TOKENHUB_API_KEY=sk-你的key
python scripts/model_check.py --vendor hunyuan --slug hy4flash__v2
```

**踩过的坑（已修，写成断言）**：混元 hy 系列默认**深度思考**，不关的话会把 `max_tokens` 全烧在 `reasoning_tokens`，`content` 返回空字符串，四项断言挂三项。官方 `thinking: {"type":"disabled"}` + `reasoning_effort: "no_think"` 两个字段都要发，配置里已自动带上。回归断言「推理模型必须吐出正文而非烧光 token」会卡住这个坑。

> 口径提醒：TokenHub 一个 Key 还能调 DeepSeek / Kimi / GLM 等第三方模型，但从这里调它们**不应**算作对应厂商的独立实测——赛事口径按厂商计，走各自官网 endpoint 才算。本项目只把混元自家 `hy4-flash` 计入。

## 照着敲（这两条命令决定能不能加分）

### 1. 阿里云百炼 DashScope（推荐第一个做）

```bash
# 0. 注册并实名：https://bailian.console.aliyun.com/ （新用户自动发 7000万+ tokens，90 天）
# 1. 控制台创建 API Key（sk- 开头），只显示一次，立刻复制
export DASHSCOPE_API_KEY=sk-你的key

# 2. 一条命令实测（v2 提示词 + 冻结样例 + 四项机械断言）
python scripts/model_check.py --vendor dashscope --slug qwen-flash__v2

# 3. 生成可引用的记分板
python scripts/model_check_all.py
```

预期：`pass: true`，四项断言全过，证据落到 `tests/evidence/model_runs/dashscope__qwen-flash__v2.json`。
免费 token 只够 90 天，注册后尽快用。

### 2. Moonshot Kimi

```bash
# 0. 注册并实名：https://platform.moonshot.cn/ （新用户券自动到余额，30 天）
# 1. 控制台创建 API Key
export MOONSHOT_API_KEY=sk-你的key

# 2. 一条命令实测（默认模型 kimi-k3.1-pro 已内置）
python scripts/model_check.py --vendor moonshot --slug kimi-k3.1-pro__v2

# 3. 记分板
python scripts/model_check_all.py
```

> **`moonshot-v1-8k` 已下线**（官方模型列表明确列入"已下线模型"），项目配置已改为现行
> `kimi-k3.1-pro`，**已实测四项断言全过**。
>
> K3 系列的三个坑（官方文档 + 实测确认）：① `temperature` 固定 1.0，传 0.2 直接 400；
> ② **思考关不掉**，只能靠 `reasoning_effort=low` 降低推理量；③ 默认输出预算巨大，
> 判定器原来 1200 token 会把正文截断（`reasoning_tokens=1197`、正文为空），
> 现配置自动带 `reasoning_effort=low` + `max_tokens=4096`，实测正文 804 字符。
> K2 系列 2026 年 12 月底全面下线，别选。

### 3. （可选）DeepSeek — 已修好过时的模型名

**本轮修了一个会让接入直接失败的坑**：项目原配置 `deepseek-chat` 已于 **2026-07-24 退役**，
且 base_url 多了 `/v1`。已按官方文档改为：

- base_url `https://api.deepseek.com/chat/completions`
- model `deepseek-flash`（官方现行名，服务 V4.1-Flash-1017）

要接的话仍需充值（最低充一点即可），不在"免费"之列：

```bash
export DEEPSEEK_API_KEY=sk-你的key
python scripts/model_check.py --vendor deepseek --slug deepseek-flash__v2
```

## 想再加两家（要改 6 行配置，我可以直接做）

项目 `scripts/model_check.py` 的 `VENDORS` 字典目前只有 6 家。讯飞、商汤、硅基流动是
**OpenAI 兼容**接口，加进去只要 3 个字段（vendor_name / base_url / model / key_env），
然后同样一条命令实测。赛事按"实测通过的厂商数"计分，每加一家就是一分。

## 一句话给评委的说法

> "兼容性实测 5/7 家已通过（豆包、智谱、混元、Moonshot、DashScope）；另有 2 家待测（DeepSeek / OpenAI，无免费层）。
> 已通过的五家里有四家靠免费额度跑完——不虚报未实测的厂商。"

## 来源（核实日期 2026-12-06）

- DeepSeek 官方文档 `https://api-docs.deepseek.com/`：base_url `https://api.deepseek.com`，
  model `deepseek-flash`，curl 示例为 `/chat/completions`；`deepseek-chat` 已退役。
- AI 图鉴《免费 AI API 额度总表》`https://aitujian.cn/free-ai-api.html`：
  GLM-4-Flash 永久免费、DashScope 新用户免费 token、Kimi 实名券、Spark Lite 永久免费、
  SenseNova 公测免费、硅基流动 14 元券。
- 阿里云开发者社区：新用户实名 7000万+ tokens / 90 天。
- 阿里云帮助中心：免费额度有效期 90 天，开通后开始计算。
- Kimi 开放平台入口 `https://platform.moonshot.cn/`：新用户券，控制台余额可见。
