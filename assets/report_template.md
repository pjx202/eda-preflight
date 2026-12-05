# EDA 出板前安全裕量审查报告

**项目**：`{{project_path}}`
**运行时间**：{{generated_at}}
**CLI 版本**：{{cli_version}}（{{integration_mode}}）
**审查工具**：eda-preflight · 规则库 R01–R09

> 本报告检查「参数是否落在物理边界内」，**不替代 ERC/DRC**。提交生产前仍需在嘉立创EDA专业版中跑一遍 DRC。

## 结论摘要

| 严重度 | 数量 |
|---|---|
| Critical | {{critical}} |
| High | {{high}} |
| Medium | {{medium}} |
| Low | {{low}} |

{{verdict_sentence}}

## 风险清单

| # | 规则 | 严重度 | 标题 | 证据来源 |
|---|---|---|---|---|
{{findings_table}}

## 逐条详情

{{findings_detail}}

## 覆盖情况

本次执行规则：{{rules_executed}}
未覆盖规则：{{rules_uncovered}}

> 未覆盖 ≠ 通过检查。未覆盖项表示本次输入未提供对应证据。

## 证据与复现

- 网表来源：{{netlist_source}}
- 证据文件：{{evidence_files}}
- 运行命令：

```bash
{{commands}}
```

## 统一参赛话题

#嘉立创EDA CLI API AI硬件开发工具生态热身赛
