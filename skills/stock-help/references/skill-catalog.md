# 12 个 Skill 命令清单

> help skill 的子文件。help 触发时按需加载本文件，不需要把 12 段命令重复加载到主上下文。

## 1. 单股分析 - `/stock`

按意图选择模式，可直接要求快评、完整分析、专家讨论或纯技术分析。

```text
/stock <股票名称或代码>              # 快速分析（默认）
/stock <股票名称或代码> quick        # 3 分钟快评
/stock <股票名称或代码> full         # 五层完整分析
/stock <股票名称或代码> debate       # 8 人专家圆桌辩论（5 长线 + 3 短线）
/stock <股票名称或代码> debate 长线  # 仅长线 5 人专家
/stock <股票名称或代码> debate 短线  # 仅短线 3 人专家
/stock <股票代码> technical        # 技术分析（原 /technical）
/stock <股票代码> technical quick  # 快速技术扫描
/stock <股票代码> technical full   # 完整报告+缠论+战法
```

**示例**：`/stock 贵州茅台` / `/stock 600519 full` / `/stock sh600989 debate` / `/stock sh600989 technical`

## 2. 大盘复盘 - `/market`

```text
/market              # 快评（默认）
/market full         # 完整复盘
/market quick        # 3 分钟快评
/market intraday     # 分时复盘
```

## 3. 板块分析 - `/sector`

```text
/sector <板块名称>              # 板块全景
/sector <板块名称> compare      # 核心标的对比
/sector <板块名称> stock        # 板块内个股筛选
```

**示例**：`/sector 半导体` / `/sector 新能源 compare`

## 4. 选股策略 - `/screener`

```text
/screener                        # 均衡精选（默认）
/screener --strategy balanced    # 均衡精选
/screener --strategy quality_value  # 质量价值
/screener --strategy growth_momentum  # 成长动量
/screener --strategy defensive   # 防守低波
/screener --strategy turning_point  # 拐点修复
/screener --strategy ma_volume_momentum  # 量价动量
/screener --sector 资源          # 指定板块筛选
/screener init                   # 初始化股票池（原 /stock-init）
/screener init force             # 强制重新初始化
/screener init default           # 使用预置数据（离线可用）
/screener init top 30            # 每板块取 Top 30
```

## 5. 持仓检查 - `/portfolio`

```text
/portfolio              # 健康检查（默认）
/portfolio health       # 健康检查
/portfolio rebalance    # 调仓建议
/portfolio health --full  # 持仓明细；标的比较用 stock 或 sector
```

## 6. 深度研究 - `/research`

整合原 `/financial-analyst` 和 `/investment-researcher`，支持两种子命令：

```text
/research financial <任务描述>    # 财务建模（排雷/杜邦/DCF），原 /financial-analyst
/research report <任务描述>       # 全维度研究报告，原 /investment-researcher
```

**示例**：`/research financial 分析贵州茅台的财务健康状况` / `/research report 研究新能源汽车行业投资机会`

## 7. 策略回测 - `/backtest`

```text
/backtest                        # 默认均衡精选，60 天回测
/backtest --strategy quality_value  # 质量价值策略
/backtest --all                  # 比较所有策略
/backtest --days 120             # 回测 120 天
/backtest --codes 600519,000858  # 指定股票池
```


## 8. 纯技术面 - `/stock-technical`

```text
/stock-technical <代码>            # 技术面快扫（均线/MACD/KDJ/BOLL/RSI/缠论/战法）
/stock-technical <代码> 指标       # 指标详解
/stock-technical <代码> 战法       # 本土战法（打板/低吸/一进二）
```

## 9. Web 录入 - `/portfolio-web`

```text
/portfolio-web                     # 启动 Web 服务（默认 127.0.0.1:8765）
/portfolio-web --port 9000         # 指定端口
/portfolio-web --virtual           # 虚拟持仓模式
```

API 需 Bearer token（`~/.config/stock-analyzer/portfolio_web.token`），详见其 SKILL.md。

## 10. 自然语言持仓 - `/portfolio-natural`

```text
/portfolio-natural 我买了1000股宝丰能源 成本18.5
/portfolio-natural 减仓一半贵州茅台
```

NL → `/portfolio` 标准命令映射；执行仍由 `/portfolio` 完成。

## 11. 学习路径 - `/learn`

```text
/learn basics                      # 新手入门（PE/ROE/PB/EPS）
/learn valuation                   # 估值方法
/learn technical                   # 技术指标（MA/MACD/KDJ）
```

## 12. 功能索引 - `/stock-help`

按使用目标查入口、参数与组合示例，不执行分析。

## 进阶场景对照

| 场景           | 推荐 skill                  | 说明                           |
| -------------- | --------------------------- | ------------------------------ |
| 多空分歧大时   | `/stock debate`             | 8 人专家圆桌（5+3）         |
| 估值分歧时     | `/research financial`       | 财务建模、预测、场景分析       |
| 重大投资决策   | `/research report`          | 深度研究、尽调、多维度评估     |
| 验证策略有效性 | `/backtest --all`           | 比较 6 种策略的历史表现        |
| 批量选股       | `/screener --sector <板块>` | 指定板块内多因子筛选           |

### Skill 边界

- `/stock`：做**判断**（买/卖/持有），适合交易决策
- `/research financial`：做**建模**（预测/场景/敏感性），适合估值分析
- `/research report`：做**报告**（深度研究/尽调），适合重大决策和存档

## 盘前/盘后 Routine

### 盘前（开盘前）

1. `/market quick` — 了解隔夜消息和市场预期
2. `/portfolio health` — 检查持仓健康状态
3. `/portfolio-web` — 启动 Web 录入服务（持仓 CRUD + 推送通道）

### 盘后（收盘后）

1. `/market full` — 完整复盘
2. `/portfolio health` — 检查弱势持仓
3. `/stock <弱势持仓> technical` — 技术面复查
4. `/screener` — 寻找替代候选
