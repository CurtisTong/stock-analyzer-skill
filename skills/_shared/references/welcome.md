# 欢迎使用 Stock Analyzer

直接描述你想做的事，或从下方选一条命令。查看帮助时只展示用法，不执行分析或记账。

## 第一次使用

1. `/stock sh600519` 默认给快评。想看完整五层分析，用 `/stock sh600519 full`。
2. `/market quick` 查看今天的市场和板块表现。
3. `/screener` 按策略找候选股。股票池未就绪时可用 `/screener init default` 加载离线预置数据。

也可以说“看看贵州茅台”。分析前会先核对证券代码和市场。加载预置股票池可离线完成，获取最新行情通常需要联网。数据缺失时请留意报告中的缺口和降级说明。

## 按目标选入口

| 想做什么 | 用法 |
| --- | --- |
| 了解医药板块的景气和交易强弱 | `/sector 医药` |
| 比较板块内的核心标的 | `/sector 医药 compare` |
| 深入分析指定个股，和同业比较 | `/sector 医药 stock 恒瑞医药` |
| 在板块内按策略筛选候选股 | `/screener --sector 医药` |
| 看持仓风险 | `/portfolio health` |
| 用模拟盘练习录入，关闭通知 | `/portfolio-web --virtual --no-notify` |
| 听长短线专家讨论 | “请试算 sh600519 的专家圆桌，不记录预测” |
| 做财务建模 | `/research financial 贵州茅台` |
| 理解回测概念 | `/learn 什么是回测` |
| 查回测命令的用法 | `/stock-help 回测怎么用` |
| 验证策略历史表现 | `/backtest --strategy balanced --days 60` |

单独运行 `/portfolio-web` 默认打开实盘持仓。正式 `/stock sh600519 debate` 在数据允许时会记录预测供后续校准。

用 `/stock-help` 查完整命令清单，用 `/learn` 查看学习路径。更多说明见 [快速入门](../../../docs/quick-start.md) 和 [使用指南](../../../docs/user-guide.md)。

分析仅供参考，不构成投资建议。
