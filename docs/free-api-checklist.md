# 免费 / 可直接接的 API 清单（2026-12-06 核实）

> 只写核实过的事实，不猜。来源见文末。
> 目标是给 `eda-preflight` 补厂商实测数：**目前 2 家已过（豆包、智谱），4 家待测**。

## 结论先行：有四家"真免费"，两家"要花钱"

| 厂商 | 免费性质 | 够不够跑一次实测 | 项目里已接 | 建议 |
|---|---|---|---|---|
| **智谱 GLM** | `GLM-4-Flash` **永久免费** | ✅ 已通过 | ✅ | 已计入，不用动 |
| **阿里云百炼 DashScope** | 新用户实名 **7000万+ tokens / 90天** | ✅ 绰绰有余 | ✅ | **第一优先，零成本** |
| **讯飞星火** | `Spark Lite` **永久免费**（QPS 2） | ✅ 够 | ❌ 需加 vendor | 想再多一家就接 |
| **商汤 SenseNova** | Token Plan **公测全免费**（1500次/5小时） | ✅ 够 | ❌ 需加 vendor | OpenAI 兼容，好接 |
| **Moonshot Kimi** | 新用户实名送 **15 元券 / 30天**（各来源 15 元/3 个月口径不一，以控制台为准） | ✅ 够 | ✅ | 第二优先 |
| **硅基流动** | 新用户实名 **14 元券 / 180天** | ✅ 够 | ❌ 需加 vendor | 聚合 DeepSeek/Qwen/GLM |
| DeepSeek | **无免费层**，按量计费 | ⚠️ 需充值 | ✅ | 极便宜，非免费 |
| OpenAI | 无免费层 | ❌ | ✅ | 不必凑 |

**豆包原问题"有没有免费可以接的 API"的答案**：
 DashScope（阿里云百炼）、Moonshot（Kimi）在项目的 4 家待测名单里，且都能**零成本实测通过**——这两个是性价比最高的加分。

## 照着敲（这两条命令决定能不能加分）

### 1. 阿里云百炼 DashScope（推荐第一个做）

```bash
# 0. 注册并实名：https://bailian.console.aliyun.com/ （新用户自动发 7000万+ tokens，90 天）
# 1. 控制台创建 API Key（sk- 开头），只显示一次，立刻复制
export DASHSCOPE_API_KEY=sk-你的key

# 2. 一条命令实测（v2 提示词 + 冻结样例 + 四项机械断言）
python scripts/model_check.py --vendor dashscope --model qwen-plus \
  --slug qwen-plus__v2

# 3. 生成可引用的记分板
python scripts/model_check_all.py
```

预期：`pass: true`，四项断言全过，证据落到 `tests/evidence/model_runs/dashscope__qwen-plus__v2.json`。
免费 token 只够 90 天，注册后尽快用。

### 2. Moonshot Kimi

```bash
# 0. 注册并实名：https://platform.moonshot.cn/ （新用户券自动到余额，30 天）
# 1. 控制台创建 API Key
export MOONSHOT_API_KEY=sk-你的key

# 2. 一条命令实测
python scripts/model_check.py --vendor moonshot --model moonshot-v1-8k \
  --slug moonshot-v1-8k__v2

# 3. 记分板
python scripts/model_check_all.py
```

> `moonshot-v1-8k` 是项目默认配置。若该模型在新账户下不可用，控制台看现行模型 ID，
> 用 `--model <现行ID>` 覆盖即可，脚本本身不用改。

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

> "兼容性实测 2/6 家已通过（豆包、智谱）；另有 4 家适配器就绪，其中 DashScope 和
> Moonshot 提供新用户免费额度，拿到 key 后一条命令即可加入记分板——不虚报未实测的厂商。"

## 来源（核实日期 2026-12-06）

- DeepSeek 官方文档 `https://api-docs.deepseek.com/`：base_url `https://api.deepseek.com`，
  model `deepseek-flash`，curl 示例为 `/chat/completions`；`deepseek-chat` 已退役。
- AI 图鉴《免费 AI API 额度总表》`https://aitujian.cn/free-ai-api.html`：
  GLM-4-Flash 永久免费、DashScope 新用户免费 token、Kimi 实名券、Spark Lite 永久免费、
  SenseNova 公测免费、硅基流动 14 元券。
- 阿里云开发者社区：新用户实名 7000万+ tokens / 90 天。
- 阿里云帮助中心：免费额度有效期 90 天，开通后开始计算。
- Kimi 开放平台入口 `https://platform.moonshot.cn/`：新用户券，控制台余额可见。
