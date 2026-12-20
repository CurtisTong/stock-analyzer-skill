---
name: stock-help
description: Stock Analyzer 使用帮助、首次上手、命令清单和技能选择。用于查询某个命令怎么用、参数含义与区别、功能入口，或不确定该用哪个技能时；投资概念教学用 learn，不执行分析或记账。
version: 1.38.0
allowed-tools: Read(./skills/_shared/references/*.md) Read(./skills/stock-help/references/skill-catalog.md) Read(./workflow.md) Read(./methodology.md)
---

# /stock-help · Stock Analyzer 帮助

> **你不需要全看——告诉我你想做什么就行**。本指南是"我大概看一下"就够了，命令清单在底部。
>
> ⚠️ **风险提示**：所有分析仅供参考，不构成投资建议。

## 🎯 按目标选入口

### 核心（日常必用）

| 你的目标                        | 命令                   | 会得到什么                                        |
| ------------------------------- | ---------------------- | ------------------------------------------------- |
| 📊 看今天大盘涨跌               | `/market quick`        | 三大指数 + 板块 Top3 + 一句话策略                 |
| 🔍 找几只值得买的股票           | `/screener`            | 6 策略 × 9 因子筛选 → 候选池 + 跟踪清单           |
| 🎤 听 8 位 active 专家圆桌（16 份人设中 8 active = 5 长线 + 3 短线）辩论一只股票 | `/stock <代码> debate` | 8 active（5 长 + 3 短）投票 + 最终方向 + 仓位 |

### 进阶（组合管理）

| 你的目标                  | 命令               | 会得到什么                              |
| ------------------------- | ------------------ | --------------------------------------- |
| 💼 看看我的持仓           | `/portfolio`       | 涨跌 + 板块集中度 + 风险预警 + 调仓建议 |
| 🌐 某个板块怎么样         | `/sector <板块>`   | 板块全景，区分行业景气与交易强弱 |
| 在板块内筛选候选股        | `/screener --sector 医药` | 按策略筛选指定板块的候选股 |
| 🔬 深度研究一只股票       | `/research <任务>` | 财务建模 + 排雷 + DCF + 投资建议        |
| 🧪 验证选股策略的历史表现 | `/backtest`        | 胜率 + 收益 + 夏普 + 回撤 + 基准对比    |

### 辅助（按需使用）

| 你的目标                      | 命令       | 会得到什么                           |
| ----------------------------- | ---------- | ------------------------------------ |
| 📚 学投资基础（PE/ROE/MACD）  | `/learn`   | 系统化学习路径，从概念到策略         |

## 🚀 第一次使用

1. `/stock sh600519` 默认给快评，`/stock sh600519 full` 展开五层分析。
2. `/market quick` 看今天的市场。
3. `/screener` 找候选股。股票池未就绪时，可用 `/screener init default` 加载离线预置数据。

想先体验圆桌，可说“请试算 sh600519 的专家圆桌，不记录预测”。正式 `/stock sh600519 debate` 在数据允许时会记录预测供后续校准。学习投资概念用 `/learn`。

## 12 个 Skill 一句话速查

### 核心 8 个

| Skill        | 命令                                             | 用途                                  |
| ------------ | ------------------------------------------------ | ------------------------------------- |
| `/stock`     | `<代码或名称> [quick\|full\|debate\|technical\|history\|thesis\|valuation\|calibration]`  | 默认快评 / 完整五层分析 / 专家圆桌 / 技术面 / 研究复盘 |
| `/market`    | `[full\|quick\|intraday]`                        | 大盘复盘（指数/板块/风格/资金）       |
| `/sector`    | `<板块> [overview\|compare\|stock <个股>]`        | 板块全景 / 标的对比 / 深入分析指定个股 |
| `/portfolio` | `[health\|daily\|ledger\|nav\|risk-budget\|attribution\|stress\|profile\|rebalance]`                            | 体检 / 日报 / 成交核账 / 归因 / 压力测试 / 专家画像 / 调仓 |
| `/screener`  | `[--sector 板块] [--strategy 策略]`              | 6 策略 × 9 因子批量选股 + 股票池 init |
| `/research`  | `[earnings\|financial\|report] <任务>`                     | 财报对比 / 财务建模 / 全维度研究报告             |
| `/backtest`  | `[--strategy 策略] [--all]`                      | 策略历史胜率 + 收益 + 夏普 + 回撤     |
| `/learn`     | `[basics\|valuation\|technical\|strategy\|risk]` | 系统化投资学习路径                    |

### 变体 4 个

| Skill                | 命令                        | 用途                              |
| -------------------- | --------------------------- | --------------------------------- |
| `/stock-technical`   | `<代码> [指标\|战法\|缠论]` | 纯技术面分析（从 stock 拆出）     |
| `/portfolio-web`     | `--port 8765`               | Web 录入服务（从 portfolio 拆出） |
| `/portfolio-natural` | `<自然语言>`                | 自然语言 → 命令映射               |
| `/stock-help`        |                             | 本帮助页（meta 索引）             |

> 📌 股票代码格式：`sh600519`（沪）/ `sz000858`（深）/ `bj920001`（北交所）/ `600519`（自动推断）/ `600519.SH`（后缀容错）。对话里可用名称，核实代码和市场后再传给 CLI。

## 4 个组合使用流程

### A. 自上而下选股（最常用）

```
/market quick
  → /sector 资源
    → /screener --sector 资源 --strategy quality_value
      → /stock 候选股 quick
        → /stock-technical 候选股
          → /portfolio
```

### B. 诊断现有持仓

```
/portfolio
  → /stock 持仓股 debate
    → /stock-technical 持仓股
```

### C. 深度研究单股

```
/stock 贵州茅台 debate
  → /research financial 贵州茅台
    → /research report 贵州茅台
```

### D. 持仓再平衡

```
/portfolio rebalance
  → /market quick
    → /screener --strategy balanced
      → /stock 候选 quick
        → /portfolio rebalance
```

## 共享约定

- 12 个 skill = 8 核心 + 4 变体（`/technical`、`/stock <代码> technical` 视作 `/stock-technical` 等价入口，`/stock-init` → `/screener init`，`/financial-analyst` + `/investment-researcher` → `/research`；旧命令名不再单独可用，用新命令）
- 所有分析仅供参考，不构成投资建议
- 数据源：腾讯 / 东财 / 新浪 / 雪球 / 同花顺 / 通达信 / AkShare / efinance（37 个 fetcher 类，熔断器自动故障转移）

## 🆘 获取更多帮助

- 完整工作流：[`workflow.md`](../../workflow.md)
- 投资方法论：[`methodology.md`](../../methodology.md)
- 8 位 active 专家档案（16 份人设中 8 active = 5 长线 + 3 短线）：[`experts/`](../../experts/)
- 完整文档：[`README.md`](../../README.md) · [`docs/user-guide.md`](../../docs/user-guide.md) · [`docs/quick-start.md`](../../docs/quick-start.md)

## 当用户触发此 skill 时

`/stock-help` 是只读索引。用户可以直接描述任务，例如“回测均衡策略最近 60 天”或“让长短线专家讨论 sh600519”。请求用法说明时只展示示例，不执行分析。
触发后流程：

1. 第一次使用或询问如何开始时，展示[欢迎卡](../_shared/references/welcome.md)，不重复列出整张命令表。
2. 需要完整清单时展示 12 个技能速查表，查询参数时只摘录[命令清单](references/skill-catalog.md)中的相关示例。
3. “怎么用回测命令”在此展示用法，“什么是回测”用 `learn` 解释，明确要求“回测均衡策略近 60 天”才交给 `backtest`。
4. 询问板块内指定个股时举例 `/sector 医药 stock 恒瑞医药`，按条件找候选股时举例 `/screener --sector 医药`。

不修改任何持仓/数据；不调用任何 `scripts/*.py`；不向外部 API 发送请求。

## 注意事项

- `/stock-help` 是只读索引 skill，**不**修改任何文件、**不**执行投资决策。
- 风险提示：所有分析仅供参考，**不构成投资建议**。
- 用户问"哪个 skill 适合我"时，根据意图（看持仓/选股/回测/研究/学习）给出 1-2 个最相关的入口。
- 12 个 skill 之间的依赖关系（market → sector → screener → stock → portfolio）详见 `workflow.md`。
- 历史合并的 4 个 skill（`/technical` `/stock-init` `/financial-analyst` `/investment-researcher`）已删除，请使用新命令：`/stock-technical` `/screener init` `/research financial` `/research report`。
