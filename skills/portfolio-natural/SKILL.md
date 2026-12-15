---
name: portfolio-natural
description: 将“我买了”“卖了一半”“再加一手”“清仓”等口语记账请求解析为持仓命令，补齐歧义并确认后交给 portfolio。查看持仓风险或讨论调仓方案直接用 portfolio。
version: 1.33.1
allowed-tools: Bash(python3 scripts/quote.py *) Bash(python3 -c *) Bash(python3 scripts/portfolio_web.py *) Read(./scripts/data/portfolio.json) Read(./skills/_shared/references/*.md)
---

# Portfolio Natural Language

持仓操作的自然语言触发词典。本文档从 `/portfolio` 拆分，专注于 NL → 命令映射。

> 本 skill 是 `/portfolio` 的 **NL 触发词典**子模块（共享 `scripts/portfolio_web.py` 入口），非独立 CLI 进程；持仓 CRUD 主流程见 [`/portfolio`](./../portfolio/SKILL.md)，Web HTTP API 见 [`/portfolio-web`](./../portfolio-web/SKILL.md)。

## 口语化触发 → 操作映射

| 自然语言 | 等价命令 |
| --- | --- |
| "我的持仓怎么样" / "看看持仓" | `/portfolio health` |
| "持仓健康检查" | `/portfolio health` |
| "帮我看看持仓" | `/portfolio health` |
| "我买了 XX" | `/portfolio add <code> <qty> <cost>` |
| "加仓 XX" | `/portfolio add <code> <qty> <cost>` |
| "再加一手 XX" | `/portfolio add <code> 100 <cost>` |
| "减仓 XX" / "卖了一半" | `/portfolio reduce <code> <qty>` |
| "止盈了 XX" | `/portfolio reduce <code> <qty>` |
| "清仓 XX" | `/portfolio remove <code>` |
| "破位止损 XX" | `/portfolio remove <code>` |
| "帮我调仓" / "再平衡" | `/portfolio rebalance` |
| "持仓对比" | `/portfolio compare`（未实现，见 portfolio SKILL） |

完整 CRUD 命令见 [`/portfolio`](../portfolio/SKILL.md)。

## Instructions

使用中文输出。当用户用自然语言描述持仓操作时，本 skill 负责把口语化表达解析为标准命令，
然后调用 [`/portfolio`](../portfolio/SKILL.md) 执行。

歧义消解规则：

- "我买了 XX" 需追问：数量、成本价（除非用户提供）
- “减仓 XX”未说数量或比例时追问；“卖了一半”才按确认的当前持仓计算 50%，超量会触发清仓，务必核对
- "清仓 XX" 必须二次确认（避免误操作）

## Guardrails

- 持仓和自选变更保留 2 步确认：先展示账户、代码、操作、数量和适用的价格，再等用户确认后执行。只读查询直接交给 `portfolio`，不触发记账
- 模糊表达（如"调一下仓"）必须追问，禁止直接执行
- 触发"破位止损""清仓"等高风险关键词时，先用 `/portfolio health` 给出当前状态
