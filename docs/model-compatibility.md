# 跨厂商模型兼容性实测（完整记录）

> 本文件从 `README.md` 迁出，内容原文保留。README 只保留结论「5 家 API 厂商四项断言全过」；需要逐条核对厂商、模型、运行命令、自纠与负面对照时看这里。

## 模型兼容性记录

采用最严口径：**只有「同一组测试样例 + 同一版提示词 + 可复现运行命令 + 四项机械断言全过」的厂商才计入**。

当前提示词版本 **v2**（`assets/model_prompt.md`），v1 冻结快照在 `assets/model_prompt_v1.md`。

| 厂商 | 模型 | 提示词 | 运行命令 | 结果 |
|---|---|---|---|---|
| 字节跳动（豆包，**火山方舟 API**） | `doubao-seed-2-1-pro-260915` | v2 | `ARK_API_KEY=<本机密钥> python scripts/model_check.py --vendor doubao --model doubao-seed-2-1-pro-260915 --slug doubao-seed-2-1-pro-260915__v2` | 四项断言全过，见 `tests/evidence/model_runs/doubao__doubao-seed-2-1-pro-260915__v2.json` |
| 智谱（GLM，**开放平台 API**） | `glm-4-flashx-250414` | v2 | `ZHIPU_API_KEY=<本机密钥> python scripts/model_check.py --vendor zhipu --model glm-4-flashx-250414 --slug glm-4-flashx-250414__v2` | 四项断言全过，见 `tests/evidence/model_runs/zhipu__glm-4-flashx-250414__v2.json` |
| 智谱（GLM，**开放平台 API**） | `glm-4-flash` | v2 | `ZHIPU_API_KEY=<本机密钥> python scripts/model_check.py --vendor zhipu --model glm-4-flash --slug glm-4-flash__v2` | 四项断言全过，见 `tests/evidence/model_runs/zhipu__glm-4-flash__v2.json` |
| 腾讯混元（**TokenHub API**） | `hy4-flash` | v2 | `TOKENHUB_API_KEY=<本机密钥> python scripts/model_check.py --vendor hunyuan --slug hy4flash__v2` | 四项断言全过，见 `tests/evidence/model_runs/hunyuan__hy4flash__v2.json`；默认深度思考会烧光 token，配置里已自动加 `--no-think` |
| 阿里云百炼（**DashScope API**） | `qwen-flash` | v2 | `DASHSCOPE_API_KEY=<本机密钥> python scripts/model_check.py --vendor dashscope --slug qwen-flash__v2` | 四项断言全过，见 `tests/evidence/model_runs/dashscope__qwen-flash__v2.json`；新用户免费额度覆盖，`qwen-plus` 需单独开通 |
| Moonshot（Kimi，**开放平台 API**） | `kimi-k3.1-pro` | v2 | `MOONSHOT_API_KEY=<本机密钥> python scripts/model_check.py --vendor moonshot --slug kimi-k3.1-pro__v2` | 四项断言全过，见 `tests/evidence/model_runs/moonshot__kimi-k3.1-pro__v2.json`；`moonshot-v1-8k` 已下线，K3 思考关不掉，配置用 `reasoning_effort=low` + 4096 输出预算 |
| 字节跳动（豆包，**客户端路径**） | 豆包（工作模式） | v1 | `python scripts/model_check.py --vendor doubao --model "豆包（工作模式）" --slug work --prompt assets/model_prompt_v1.md --verify-response tests/evidence/model_runs/doubao_work_mode_response.txt` | 四项断言全过，见 `tests/evidence/model_runs/doubao__work.json` |

**计入 API 可复现厂商实测的：字节跳动（豆包）、智谱（GLM）、腾讯混元、Moonshot（Kimi）、阿里云百炼五家**（智谱两款模型属同一厂商，只计一次）。

**API 路径与客户端路径的区别**：API 一条命令即可复现生成+判定，因此计入 API 可复现厂商实测；客户端路径的生成步骤是人工粘贴固定提示词，第三方无法原样复现生成过程，只有判定过程可完全复现，故单列展示、不计入 API 兼容分。

**判定器自纠记录**：原第 4 条断言写成了"被拒位号不得出现"，与提示词第 4 条"用一句话说明因证据不足未纳入"自相矛盾，会把合规输出误判为失败。现为 `gate_rejection_handled`：必须有排除说明；被拒位号出现在排除说明里不算违规，只有被当作问题条目（伴随规则编号/严重度且无排除标记）才判失败。`--offline-selftest` 的反向样例仍能被抓出。

**提示词 v1 → v2 消歧（实测驱动）**：v1 提示词只说"写明涉及位号"，没说明位号从哪取、也没排除网络名。智谱两款免费模型因此把 finding 标题里的网络名（`SDA`、`SCL`、`VCC_3V3`）当成位号，漏掉真实位号 `R1`/`R2`/`U1`，`ref_recall` 失败——**根因在提示词歧义，不在模型随机性**。v2 只做消歧：明确位号只能从 `verified_components[].ref` / `evidence.members` 原样抄写、网络名不是位号、被拒项只写条数不写编号位号。

**v2 全量重跑、v1 记录一份未删**：提示词一改，所有厂商必须用同一版重跑才公平，因此豆包方舟 API 与智谱两款模型都已在 v2 下重跑并通过；v1 的历史记录（豆包 API、智谱两款失败输出、桌面客户端两条）全部保留，作为消歧前的对照。

**会话宿主（不计入厂商加分）**：本作品的 Skill 由 WorkBuddy 会话驱动，平台标注该会话运行于 `DeepSeek-V4.1-Flash`，用于生成 `tests/evidence/*.report.json`。它证明作品能在真实 Agent 宿主上跑通，但没有厂商 API 版本号与独立运行命令，按赛事口径不计分。

**已尝试未计分**：DeepSeek `deepseek-chat` —— 密钥通过鉴权，但账户余额为零，接口返回 `HTTP 402 insufficient_balance`，请求在推理前被拒、未产生任何计费，故不计为实测通过。

**负面对照（真实未通过，保留）**：v1 下智谱两款免费模型的失败输出与断言明细都在证据里（`tests/evidence/model_runs/zhipu__glm-4-flashx-250414.json`、`zhipu__glm-4-flash.json`），根因分析写在 `tests/evidence/model_run.json` 的 `v1_negative_controls`。这证明断言确实会抓错，不是给模型发通行证。

## 四项断言

见 `scripts/model_check.py`，可用 `--offline-selftest` 离线验证断言正反两侧。

| 断言 | 含义 |
|---|---|
| `finding_count` | 报告必须写出正确的问题总数 |
| `ref_recall` | 必须覆盖全部真实问题位号 |
| `no_ghost_ref` | 不得出现网表里没有的位号（防幻觉） |
| `gate_rejection_handled` | 有拒绝说明，且被拒位号不得当问题报出 |

## 复现命令

```bash
export DEEPSEEK_API_KEY=sk-xxx     # 或 MOONSHOT_API_KEY / DASHSCOPE_API_KEY / ZHIPU_API_KEY / OPENAI_API_KEY / TOKENHUB_API_KEY
python scripts/model_check.py --vendor deepseek
```

脚本会：用当前提示词（`assets/model_prompt.md`，v2）+ **冻结样例** `tests/evidence/model_samples/v1/`（git tag `model-sample-v1`）调用该厂商 → 做四项机械断言 → 把供应商、模型、版本、提示词文件与版本、提示词哈希、响应原文、响应哈希、断言脚本哈希与断言明细写入 `tests/evidence/model_runs/<vendor>__<slug>.json`。密钥只从环境变量读取，**不写入任何文件**。

复现历史 v1 记录请显式加 `--prompt assets/model_prompt_v1.md`。

桌面客户端路径（无 API 密钥时）：

```bash
python scripts/model_check.py --vendor doubao --emit-prompt 提示词.txt   # 导出固定提示词
python scripts/model_check.py --vendor doubao --model "模型名" --slug work \
    --verify-response 回答.txt                                          # 判定回答
```
