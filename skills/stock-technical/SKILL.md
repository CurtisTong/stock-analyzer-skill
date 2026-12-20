---
name: stock-technical
description: 具体标的的纯技术面分析：K 线、均线、MACD、KDJ、BOLL、RSI、量能、筹码、缠论和战法，判断支撑阻力与失效条件。用户只想看图形、指标或技术买卖点时使用；需要估值、基本面或综合投资结论时用 stock。
version: 1.39.0
allowed-tools: Bash(python3 scripts/technical.py *) Bash(python3 scripts/kline.py *) Read(./workflow.md) Read(./skills/_shared/references/*.md) Read(./skills/_shared/contracts/*.json) Bash(stock-analyzer scripts/technical.py *) Bash(stock-analyzer scripts/kline.py *)
---

# Stock Technical Analysis

> 运行目录：脚本默认在包根目录（含 `scripts/` 与 `skills/`）执行；若 cwd 不在包根目录（Claude Code 插件/全局安装），改用 `stock-analyzer scripts/<name>.py ...`（launcher 会解析真实包根目录），或在确认包根目录后再运行脚本。完整约定见 [脚本目录](../_shared/references/script-catalog.md)。

纯技术分析子模块。本文档从 `/stock` 拆分（Step 5），仅覆盖技术面。

## Usage

```text
/stock-technical <代码>                  # 完整技术分析（不含缠论）
/stock-technical <代码> --classify       # 含缠论+个股分类+本土战法+市场自适应
/stock-technical <代码> --classify --no-chan  # 跳过缠论
/stock-technical <代码> --quick           # 快速模式（核心指标摘要）
/stock-technical <代码> --chip            # 附加成本分布（筹码）：套牢盘/密集区/上方抛压
```

## 输出维度

- **均线系统**：MA5/MA10/MA20/MA60 多头/空头排列
- **MACD**：金叉/死叉/柱状图方向
- **KDJ**：超买/超卖/钝化
- **BOLL**：上中下轨 + 开口/收口
- **RSI**：14 主周期 + 6/12/24 三档参考；P1 起附底背离（辅助加分，确认延迟 5 根）、趋势回调（RSI14<40 & MA5>MA20）、多周期上下文、复权/涨跌停数据质量标记。⚠️ 超卖仅状态、不单独构成买入；超买不作中期卖出；顶背离只提示不卖出。
- **量能**：量比、量价配合、OBV 背离、连续缩量
- **成本分布（筹码）**：获利盘/套牢盘比例、平均成本、主密集区、收复密集区所需反弹幅度（`--chip` 时启用）。⚠️ 模型推算值（三角分布+换手衰减），非交易所观测数据；用于判断上方解套抛压
- **缠论**：分型/笔/段/中枢（`--classify` 时启用，`--no-chan` 关闭）。⚠️ 非标准简化实现，笔/段/中枢为简化口径（笔已按标准链式构建：严格交替、首尾相接、间隔 ≥2 根独立 K 线；线段不区分第一/第二种情况，中枢为笔中枢），买卖点仅作辅助参考，不作为交易依据
- **本土战法**：本土 7 种形态 + 海龟突破/回踩年线 + 经典 K 线形态库（13 种：锤子/吊颈/射击之星/倒锤头/十字星/吞没×2/曙光/乌云/孕线/晨暮星/三鸦；v1.24.0 最多展示最近 10 个形态，早于该窗口的检测在 summary 中不重复列出）
  - 三阴一阳/三阳一阴：量比、跌幅、反弹比例三维评分
  - 老鸭头、美人肩、双针探底、涨停双响炮、断板反包、底部首板
- **组合策略**：MA10/MA21 + 放量 2.5x + 突破前高（3 条件任意 2 条触发；单股最优 71.4% 胜率、+6.39% 平均收益，5 只平均 59.7%）
  > ⚠️ **样本内拟合**：基于 5 只股票 × 200 日回测，`oos_validated: false`，未经外样本验证，不构成稳定有效的实盘依据

## 共享约定

- 代码前缀：`../_shared/references/code-prefix.md`
- 脚本目录：`../_shared/references/script-catalog.md`

详细调用见 [`/stock`](../stock/SKILL.md) 主文档。

## Instructions

使用中文输出。技术分析必须基于最新 K 线数据（`scripts/kline.py`），不要凭历史记忆判断。

按 [统一输出规范](../_shared/references/output-template.md) 保留脚本的数据完整性首行，随后回答问题；页脚列出时间、来源、降级项和免责声明。技术特征按 [technical 契约](../_shared/contracts/technical.schema.json) 读取，交接到下游时按 [handoff 契约](../_shared/contracts/handoff.schema.json) 写入 `technical_trigger` 与 `data_quality`。`conclusions_allowed=false` 时只列已核实数据和缺口，不给方向判断。

子模块细分：

- `--quick` 模式输出核心指标摘要（评分/均线/MACD/量能/支撑阻力）
- `--classify` 模式额外输出股票类型（成长/周期/防御/题材）+ 缠论 + 市场自适应
- 缠论仅在 `--classify` 时启用（`--no-chan` 关闭）

## Guardrails

- 技术分析输出买卖信号供参考，不构成买卖建议（决策在 `/stock` 主流程）
- 不替代 `/stock full` 的基本面判断
- 仅基于技术面给出的操作建议须标注"仅供参考"
- 数据 stale 时（>3 个交易日）必须警告用户
