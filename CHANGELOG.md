<!-- markdownlint-disable MD024 MD033 MD022 MD032 MD050 -->

# Changelog

> 🟢 **一句话**：想知道每次发版改了什么？看这里。
>
> 🟢 **当前状态**：v1.40.1（2026-12-23）调度器收盘快照新鲜度检查注入市场时钟。此前：v1.40.0（2026-12-21）调度槽位改由 DSH 任务驱动并支持单任务硬超时 + 历史日指数/板块 ETF 回补与次日兜底 + screener 复用同日收盘快照 + 项目矢量图标。此前：v1.39.0（2026-12-20）全流程体检修复与调度扩展——持仓类 09:30/14:30/15:10 槽位、触发评估真实 runner、K 线备用源数据质量修复、缓存与取数稳健性、Claude Code/DSH/Codex 客户端冒烟与文档同步。此前：v1.38.0（2026-12-15）研究复盘、组合风险分析与历史回测；此前：v1.37.0（2026-12-15）研究数据质量追踪与回测输入复用 + 单标的数据源诊断；此前：v1.36.0（2026-12-15）组合只读日报 / 收益归因 / 压力测试 / 专家画像 + 技术缺口与对称派别 + 技能继承会话模型与按意图路由 + 回测与数据质量加固 + npm OIDC 发布链路；此前：v1.35.0（2026-12-03）RSI walk-forward 独立验证落地（新增 `scripts/rsi_walk_forward.py`，canonical 双池判定 fail，策略层不得把 RSI 门槛当已验证 alpha）+ 降级遥测从 `silent_fallback` 拆出 `common/fallback_telemetry.py`+ CHANGELOG 生成器收口（merge/revert 不再落入 Other，bot 只收录用户可感知类型）；此前：v1.34.0（2026-12-02）机器可读契约收口——`screener -j` 新增 `--json-contract append|envelope`（默认 append=裸数组，v2 再翻转）；公告/资金面/筹码的"标的有效但确无数据"改为降级信封 + exit 0（不再误报取数故障）；静默降级跑批统计 + 跨进程 wire 汇总；MIT License 一致性门禁；OOS official 刷新（K 线+财务预热+严格复跑）落地；此前：v1.33.1（2026-11-09）市场宽度 0/0 视同整体失败——上游涨跌家数字段失效（东财 rc=0 但 f104/f105 恒为 0）时宽度不再被当成真实数据，regime 不再恒判"震荡"且 confidence 如实降级（"降级当零值"第 4 次复发，v1.31.0 只堵了 None 路径）；宽度不可用改由"家数非 0/0"判定，0/0 + 哨兵 0.5 不再被定性成"震荡(宽度)"；payload 新增 breadth_degraded_reason 透出缺失原因；全量 2825 passed。此前：v1.33.0（2026-11-08）项目定位收敛与可复核性加固——定位单一事实源（`docs/positioning.md`，撤"AI 驱动选股/零门槛"等与 OOS 证据冲突表述）+ `/portfolio health` 默认单屏摘要（`--full` 保留全量）+ quick 报告模板分级 + README/安装主线换位（体检 + 复盘优先）+ 专家票证据链（维度分/数据源/时间戳）+ 板块归属置信度与 PE 分位口径标签 + 零安装冒烟门禁（离线首输出 ≤300s）；全量 2194 unit + 211 contracts + 62 e2e passed。此前：v1.32.0（2026-11-03）全 skill 逐个审查优化批——12 skill × 6 路并行审查，P0 示例持仓污染真实 portfolio.json（首条写入曾把示例股落进实盘）+ refresh_pool.py 自 v1.22.1 起任何调用崩溃 + 保护机制硬阻止面世即孤儿（熔断落盘但不拦截加仓）+ market_anchor 流动性估算 100 倍（volume 数据层为股、代码按手）+ research 排雷三信号（商誉/质押/应收）从零数据到 akshare 三接口实测 + DCF 两缺陷（显式 10% 被吞 / r=g 除零）+ quality 缺数据反而满分 + K 线过滤口径错位 + 回测失败伪装成胜率 0% + web Origin 白名单硬编码端口 403 + schema 向现实收（stock/technical 契约对齐 CLI 输出）+ OOS 宇宙指纹（双池可审计）+ sector_summary fltt=2 对齐 + 自审计检查器假阳性根因（带参命令全漏检）；全量 2768 passed。此前：v1.31.0（2026-11-02）市场宽度降级语义修复——宽度整体拉取失败不再以 0 兜底误判"市场普跌"（当日指数上涨却输出普跌的实测 P0）+ 两种降级区分（整体失败→宽度不可用/仅涨跌停降级→涨跌比定性）+ anchor regime 整体失败走 MA20+量比退化判定不再恒判震荡且 confidence 如实降级 + signals 消费端 None 容错。此前：v1.30.0（2026-11-01）技术指标模块审查修复——前低支撑坐标系错位（highs 索引误用于 lows）、aligned_macd 索引契约越界、连板阈值二次打折（+9.1% 非涨停计板）、封板容差与日期错配、ma_stop 止跌买点恒真（稳态上涨 93% 触发）、KDJ 超买口径误用 J 值（命中率 53.7%）、ATR 口径与回测引擎不一致、MACD n=34 金叉死叉错位；全量 2532 passed。此前：——情绪因子 IC 链路空转不再伪装成"因子无效"（零样本显式告警）、筹码档位判定顺序与文档对齐（深度套牢优先）、快照回填历史日不再写入今日数据、情绪降级数据不再当真实情绪计分、北交所 920 号段归一化；全量 2499 passed。此前：——2 个 P0（背驰方向丢失：看跌盘整背驰被当看涨加 8 分、顶背驰卖出信号永不可达；技术报告在 10~14 根 K 线场景必崩）+ 6 个 P1（多日窗口覆盖 market_detector 权威判定、换手率信号在 CLI 路径永久失效、评分归一化倒挂致首板得分低于无信号、形态评分依赖列表顺序、本土战法评分与信号层口径相反且海龟形态无评分、回测跳空止损与基准切块失真）；全量 2492 passed。此前：——一买/一卖时效窗口坐标错位（生产环境恒失效）、线段特征序列分型重构（此前全局极值判定致中枢退化为"全年区间"）、中枢改笔中枢口径、背驰方向/时点与零动能假阳性修复、ATR 回踩容差接线、三买三卖改笔口径；缠论专项单测 49→59，全量 2449 passed。此前：> 🟢 **当前状态**：v1.26.0（2026-10-30）情绪因子三阶段落地——个股级因子+历史面板+screener 参考列、回测 factor IC 链路接通（v3.0 空转修复 + 时点评分防前视）、市场级情绪 overlay 第5层、快照定时采集（工作日 15:30）、fix 扣非净利润同比累计口径。此前：v1.25.0（2026-10-29）v1.24.0 发版后独立复审 33 项 P1 全部闭环——screener 缺值修复生产可达化、回测跌停出场/网格对齐/DSR 符号/超额指标口径修复、数据血缘按 code 隔离、专家圆桌弃权与钳制修复、保护机制状态持久化+硬阻止、反思记忆回流打分、ST ±5% 涨跌停、成本参数 CLI 化；全量 2318 passed。此前：v1.24.0（2026-10-29）开源对标校准 21 项落地——①专家校准体系升级：按 horizon 分桶结算（长线 180d/行业·风控 90d/短线 14d）、胜率卡片强制样本数、slugging 赔率列、弃权第四态（abstain 不入投票基数）、反思记忆（错误 lesson 注入 debate）、确定性仓位钳制（单股 20% 上限+审计）；②4 个新数据域（均真实接口实测）：大宗交易、涨停原因归因、打新日历、可转债双低；③回测严谨性：最低佣金 5 元、alpha/beta/excess_sharpe 超额指标、deflated Sharpe 过拟合诊断、涨跌停精确价；④经典 K 线形态库 12 个 + 海龟/回踩年线；⑤组合保护三件套 + 逆波动率加权；⑥机器可读命令契约 commands.json + 数据血缘降级链；⑦screener 缺值填 0 缺陷修复。全量 2210 passed；v1.23.1（2026-10-19）修复与数据记录：①修正专家校准数据落盘路径越界一层（`experts/calibration.py` 曾把校准数据写到仓库外目录，debate 校准闭环无法落库）②记录双池外样本回测结果（balanced/ma_volume_momentum 均未达阈值，如实保持 in_sample）③修复 release 时 package.json 版本未同步；v1.23.0（2026-10-13）新增**成本分布（筹码）**分析维度（`scripts/chip_dist.py` CLI + `technical/chip_distribution.py` 算法 + `technical.py --chip` + stock/portfolio/stock-technical 技能接入）；v1.22.1（2026-09-02）修复：①portfolio health_report 未传行情自动拉实时价格（修复价格为 0 导致盈亏/支撑位/破位判定失真，web 与 manager 双路径对齐）②backtest walk-forward 输出错误窗口具体原因；v1.22.0（2026-08-28）工程化重构 + 修复：①死代码清理（portfolio/daily_report.py + performance.py + merge_phase_parts，~800 行）②technical 模块同名冲突解决（technical/analyzer.py 下沉，删 manager importlib hack）③portfolio/manager.py 拆分 health_report 系（1391→680 行）④CLI 统一到 cli_base（29 个顶层脚本）⑤统一市场状态检测（classify_market_state 唯一权威，三套调用）⑥CI 纳入 e2e/dispatch 测试（88 个测试点）⑦核心脚本补单测 11 个 + 覆盖率门槛 21→30 ⑧文档数字漂移修正（35 fetcher 类/9 因子/12 skill）；v1.21.1（2026-08-27）策略胜率复盘落地：双池 OOS 验证门槛 + ATR 止损/移动止盈 + 自校准最小池 30 + 权重优化跨窗口验证 + 技术模块审查修复；v1.21.0（2026-08-20）OOS 验证状态机 + sync_skill_count.py 接入 pre-commit + multi_stock_backtest --update-validation；v1.20.2（2026-08-13）mypy 白名单扩至 203 文件。
>
> 🔴 **风险提示**：本文件描述技术变更；任何"投资策略/选股结果/仓位建议"均不构成投资建议。

## 📑 目录

- 当前版本速览（见下方表格）
- 完整变更（按版本向下滚动）
- 版本说明与链接（见文末）

---

## 当前版本速览

| 版本 | 日期 | 一句话变更 |
| --- | --- | --- |
| 1.40.1 | 2026-12-23 | 调度器修复：收盘快照新鲜度检查注入市场时钟 |
| 1.40.0 | 2026-12-21 | 调度快照回补与项目图标：DSH 任务驱动槽位与单任务硬超时 + 历史日指数/板块 ETF 回补与 premarket/close_snapshot 次日兜底 + screener 复用同日收盘快照 + 项目矢量图标 |
| 1.39.0 | 2026-12-20 | 全流程体检修复与调度扩展：持仓类盘中/尾盘/止损槽位 + 触发评估真实 runner + K 线备用源质量披露 + 取数重试与缓存清理 + 三客户端冒烟 |
| 1.38.0 | 2026-12-15 | 按日期复核投资假设，比较财报与历史估值，回放账户净值，按个股和行业分析风险，使用历史股票池和滚动训练检验策略 |
| 1.37.0 | 2026-12-15 | 研究数据质量追踪与回测输入复用：报价来源证据贯穿缓存与组合视图 + 日线/财报质量校验 + 单标的数据源诊断 + 回测单次运行内复用输入并保留失败窗口 + 回测权重归一化跨 Python 版本一致 |
| 1.36.0 | 2026-12-15 | 组合只读日报 / 收益归因 / 压力测试 / 专家画像 + 技术缺口与对称派别 + 技能继承会话模型与按意图路由 + 回测与数据质量加固 + npm OIDC 发布链路 |
| 1.35.0 | 2026-12-03 | RSI walk-forward 独立验证（新增 `scripts/rsi_walk_forward.py`，滚动训练选臂→验证段执行→静态基线对照，canonical 双池 fail）+ 降级遥测拆出 `common/fallback_telemetry.py` + CHANGELOG 生成器收口（merge/revert 丢弃 / bot 只收 feat/fix/refactor/perf） |
| 1.34.0 | 2026-12-02 | 机器可读契约收口：screener JSON 契约版本参数（默认 append=裸数组）+ 空结果按标的有效性分流（降级信封 + exit 0）+ 静默降级跑批统计与跨进程 wire 汇总 + MIT License 一致性门禁 + OOS official 刷新（K 线+财务预热+严格复跑） |
| 1.33.1 | 2026-11-09 | 市场宽度 0/0 视同整体失败：上游涨跌家数字段失效（东财 rc=0 但 f104/f105 恒为 0）不再被当成真实宽度，regime 不再恒判"震荡"且 confidence 如实降级（"降级当零值"第 4 次复发） |
| 1.33.0 | 2026-11-08 | 项目定位收敛与可复核性加固：定位单一事实源（撤"AI 驱动选股/零门槛"等与 OOS 证据冲突的表述）+ health 默认单屏摘要 + quick 报告模板分级 + README/安装主线换位（体检 + 复盘）+ 专家票证据链（维度分/数据源/时间戳）+ 板块归属置信度与 PE 分位口径标签 + 零安装冒烟门禁（离线首输出 ≤300s） |
| 1.32.0 | 2026-11-03 | 全 skill 逐个审查优化批：P0 示例持仓污染 + refresh_pool 崩溃 + 硬阻止接线 + 流动性 100 倍 + research 排雷三数据源 + DCF/quality 边界 + schema 向现实收 + OOS 宇宙指纹 + checker 假阳性根因 + fltt=2 对齐（2768 绿） |
| 1.31.0 | 2026-11-02 | 市场宽度降级语义修复（market full 优化）：宽度整体拉取失败不再以 0 兜底误判"市场普跌"（当日指数上涨却输出普跌结论的实测 P0）+ 两种降级区分（整体失败→宽度不可用/仅涨跌停降级→涨跌比定性）+ anchor regime 整体失败走 MA20+量比退化判定不再恒判震荡且 confidence 如实降级 + signals.py 消费端 None 容错 |
| 1.30.0 | 2026-11-01 | 技术指标模块审查修复：前低支撑坐标系错位 + aligned_macd 索引契约 + 连板阈值二次打折（+9.1% 非涨停计板）+ 封板容差/日期错配 + ma_stop 止跌买点恒真(93%) + KDJ 超买口径误用 J 值 + ATR 口径不一致 + MACD n=34 交叉错位 |
| 1.29.0 | 2026-11-01 | 情绪因子与筹码分布审查修复：IC 零样本告警（空转不再伪装成因子无效）+ 筹码档位判定顺序与文档对齐 + 快照回填历史日写入今日数据 + 情绪降级数据不再当真实计分 + 北交所 920 号段归一化 |
| 1.28.0 | 2026-11-01 | 技术模块审查修复：2 个 P0（背驰方向丢失致顶背驰变看涨/报告在次新股崩溃）+ 6 个 P1（市场态被覆盖/换手率未接线/评分倒挂/形态顺序依赖/本土战法口径相反/回测执行失真） |
| 1.27.0 | 2026-11-01 | 缠论模块审查修复：一买/一卖坐标错位（生产恒失效）+ 线段特征序列分型重构 + 中枢改笔中枢 + 背驰方向/时点/假阳性修复 + ATR 容差接线 + 三买三卖改笔口径 |
| 1.26.0 | 2026-10-30 | 情绪因子三阶段落地：个股级因子+历史面板+screener 参考列 + 回测 factor IC 链路接通（v3.0 空转修复，时点评分防前视）+ 市场级情绪 overlay 第5层 + 快照定时采集（工作日 15:30）+ fix 扣非净利润同比累计口径 |
| 1.25.0 | 2026-10-29 | 发版后独立复审 33 项 P1 全闭环：screener 缺值修复生产可达化 + 回测（跌停出场/网格对齐/DSR 符号/超额指标口径/ST 涨跌停/成本参数 CLI）+ 数据血缘按 code 隔离 + 专家（弃权极值/slugging 符号/钳制一致性/教训回流打分）+ 保护机制持久化+硬阻止 + 形态趋势前提/海龟出场 + commands.json AST 契约+CI 守卫 |
| 1.24.0 | 2026-10-29 | 开源对标校准 P0+P1+P2 共 21 项：专家校准体系升级（horizon 分桶/样本数强制/slugging/弃权第四态/反思记忆/仓位钳制）+ 4 个新数据域（大宗/涨停归因/打新/可转债）+ 回测严谨性（最低佣金/超额指标/过拟合诊断/精确涨跌停）+ 经典形态库 + 保护三件套 + 命令契约/血缘降级链 |
| 1.23.1 | 2026-10-19 | 修复：专家校准数据落盘路径越界（校准闭环恢复）+ 记录双池 OOS 回测结果保持 in_sample + release 版本同步修复（package.json） |
| 1.23.0 | 2026-10-13 | 新增**成本分布（筹码）**分析维度：`scripts/chip_dist.py` + `technical/chip_distribution.py`（三角分布+换手衰减，不复权优先）+ `technical.py --chip` + stock/portfolio/stock-technical 技能接入 |
| 1.22.1 | 2026-09-02 | 修复：portfolio health_report 未传行情自动拉实时价格（web/manager 双路径对齐，盈亏/破位判定恢复）+ backtest walk-forward 输出错误窗口具体原因 |
| 1.22.0 | 2026-08-28 | 工程化重构：死代码清理（~800 行）+ technical 冲突解决 + manager 拆分（1391→680）+ CLI 统一 cli_base（29 脚本）+ 市场状态统一 + CI 纳入 e2e/dispatch + 文档数字漂移修正 |
| 1.21.1 | 2026-08-27 | 策略复盘落地：双源 OOS 验证门槛（evaluate_multi_pool）+ ATR 止损/移动止盈（可选）+ 自校准最小池 30 + 权重优化跨窗口验证 + 24 个新测试 |
| 1.21.0 | 2026-08-20 | OOS 验证状态机（双层架构：registry 默认 in_sample + `data/strategy_oos_validation.json` 运行时覆盖层）+ sync_skill_count.py 接入 pre-commit + multi_stock_backtest --update-validation + strategy-validation.md/experts-ARCHITECTURE.md 新文档 |
| 1.20.2 | 2026-08-13 | mypy 白名单扩至 203 文件（10 目录 + 5 顶层脚本）+ experts/config/dev 类型清零 + 修复 screener 主线偏离警告静默失效 bug + dcf/cyclical 双命名冲突回归修复 |
| 1.20.1 | 2026-08-12 | screener 整体任务超时 watchdog + sector_summary CLI + CI 黑块修复（black 19 文件 / ruff F601+F821 / sector 授权 sector_summary）+ 数据快照 |
| 1.20.0 | 2026-08-08 | screener 三段式漏斗 + 板块模式放宽容差 + regime 新增 RANGE_CHOPPY + 高波震荡动量提权 + akshare 行业补全 fetcher + market 数据时效三档 + 涨跌停软校验 + research 信号冲突检测强化 + stock 宝丰 v2 报告 |
| 1.19.0 | 2026-08-05 | 数据源降级可观测性 + P1 健康度：monitor 新增 akshare 探活 + baostock IP 风险 + 跨源校验；五层分析 data_sources 透传真实数据源名；缓存命中双重归一化修复 + 18 项数据源/导入/API/格式 Bug |
| 1.18.0 | 2026-08-05 | 市场分析降级可观测性 + 来源追踪：涨跌停降级改用涨跌比定性、`_degraded` 标记透传、宏观字段 `*_source` 与 `[fixture]` 渲染标注、`/market` SKILL.md 4 段硬约束 |
| 1.17.0 | 2026-08-05 | 移除 `/monitor` CLI skill + 新增题材概念数据层 + FinanceRecord 存货字段 + 多种战法因子 + VWAP 监控 + 周期股期货修复 |
| 1.16.1 | 2026-08-03 | fetchers 深度审查 P0–P2 修复 27+3+4 项 + technical H/M/L 回归 + skill schema 清洗 + 测试/文档对齐 |
| 1.16.0 | 2026-07-28 | finance 域 WP1-WP6 重构 + tests 框架重构 + 止损破位检测 + 38 个 [Unreleased] 折叠 |
| 1.15.0 | 2026-07-09 | 多轮审查修复 + 文档同步 + 数据域补齐 |
| 1.14.2 | 2026-06-29 | 异常分类 + 输出模板统一 + backtest 解耦 + 文档对齐 |
| 1.14.0 | 2026-06-24 | 回测增强 + 估值模型 + 事件驱动 + 架构重构 |
| 1.13.0 | 2026-06-18 | 动量派专家 + 用户体验优化 + 10 模块深度审查 |
| 1.12.0 | 2026-06-17 | V2 量化策略平台 + V2.1 维护（合并历史 tag） |

> 💡 完整变更向下滚动。语义说明：🟢 已发版 / 🟡 待发版 / 🔴 风险提示 / ⚫ 数据事实。

## [Unreleased] - 2026-12-25

### Changed
- **scheduler**: 加固 webhook 推送——按渠道字节上限分段（每段补水印关键词）、关键词环境变量、`errcode` 响应校验、URL 脱敏与 `--check`/`--test` 自检命令

### Fixed
- **scheduler**: 持仓类槽位（`gap_check`/`tail_decision`/`stop_review`）不再向内容 webhook 推送，遵循「不发群」约定
- **audit**: harden 2026-12-25 optimization batch and review regressions
- **backtest**: exclude unadjusted klines in frozen walk-forward
- **factor_ic**: persist saved IC in json mode

### Added
- **scheduler**: harden webhook channel delivery
- land 2027Q1 review batch across data, strategy, scheduler and MCP

## [1.40.1] - 2026-12-23（调度器收盘快照时钟修复）

### Fixed
- **scheduler**: inject market clock into close snapshot freshness check

## [1.40.0] - 2026-12-21（调度快照回补与项目图标）

### Added
- **scheduler**: drive slots via DSH with timeouts and snapshot backfill
- **assets**: add flat vector project icon and integrate into README and portfolio web

## [1.39.0] - 2026-12-20（全流程体检修复与调度扩展）

### Added
- **experts**: unify technical dimension with technical module features
- **mcp**: 增加只读 MCP 与 JSON 调用接口
- **research**: 增加多步研究可重放运行记录
- **valuation**: 增加确定性估值计算与校验脚本
- **rsi**: harden validation pipeline and add expanded pool
- **rsi**: add scheduled refresh and auto config apply
- **screener**: add industry-neutral ranking, deferred event scoring, and time OOS evidence
- **screener**: add broker sector pool and surface constraint rejections
- **skills**: complete orchestration hardening and scheduling config
- **scheduler**: complete follow-up gates, probe wiring, and eval workflow
- **scheduler**: hand off close snapshot slot to runner
- **scheduler**: complete P0-P1 slot owners, snapshot reuse, and content push
- **scheduler**: wire holdings-based intraday slots

### Fixed
- **scheduler**: 接入 09:30 `gap_check` / 14:30 `tail_decision` / 15:10 `stop_review` 持仓类槽位，读取真实持仓与可选条件单，只读落盘并遵守数据护栏
- **eval**: 触发评估真实 runner 改用 `stream-json` + `--tools Skill --max-turns 1`，支持解析多行事件与 max-turns 非零退出码；澄清 `stock-help`/`backtest` 的命令参数用法边界
- **data_quality**: clean K 线经备用源提供时以 `fallback_domains` 披露并保留结论强度，避免单源故障切换误杀技术面/综合评分
- **portfolio**: 移除过期的入库 `regime_state.json` 与指向 `/market full` 的无效提示，未记录/过期状态改为如实说明
- **monitor**: `--cleanup` 消费 `cache.max_size`/`cache.max_age` 并按文件数上限回收超限缓存
- **sources**: quote/kline 单源重试收敛为 1 次、财务主源 2 次，并放宽个股并行等待窗口，避免主源超时抽干故障转移预算
- **scheduler**: 新增 18:45 `calibration` 槽位，自动结算到期专家预测并更新校准库
- **packaging**: 外部 monitor 集成测试移出默认收集；明确定时调度脚本仅随仓库 runner 运行、不进入 npm skill 分发包
- **docs**: 同步产品架构版本、测试数量与调度文档
- **sector**: handle dict-shaped eastmoney diff in sector summary
- **dev**: allow gitignored runtime files in allowed-tools audit
- **data**: unify fetch failover guards and clean up fetch design
- **experts**: harden calibration scoring, statistics, and sync merge
- **screener**: harden data quality and factor scoring
- **screener**: close review findings and restore CI gates
- **skills**: align orchestration contracts and trim skill dispatch
- close health-check P1/P2 findings
- **eval**: run trigger eval with Claude Code stream-json

### Changed
- remove notification push module

## [1.38.0] - 2026-12-15（研究复盘、组合风险分析与历史回测）

### Added

- **研究复盘**。可查看到期的投资假设，追加复核结论和证据。按历史日期回看时，只显示当时已录入的信息。专家校准可按市场环境、投资期限和验证天数分组，动态权重试算不写入预测。
- **财报与估值**。`finance.py --changes` 支持比较单季环比、同比和累计同比，并列出推算依据。`stock.py --valuation-history` 可用本地文件或 Tushare 数据计算市盈率、市净率和滚动股息率的 3 年、5 年和 10 年历史分位。
- **组合核账与风险分析**。`portfolio_review.py ledger` 核对卖出成交，标记估算价格、疑似重复和无法核验的记录。`nav` 根据完整现金账户台账回放净值、时间加权收益和回撤。`risk-budget` 按个股和行业分解当前持仓的波动风险。
- **历史回测**。`--universe-history` 按成分变动的生效日期和信息可得日期重建历史股票池，列出缺失报价和未平仓头寸。`--walk-forward --train-weights` 在训练期选择权重，固定后再用下一个时间窗口检验。

### Changed

- 更新项目首页、快速入门和使用者指南，区分终端命令与对话命令，补充模拟盘操作、报告解读和数据缺失时的排查步骤。

### Fixed

- 回测区分财报期末和实际披露日期，延期披露的财报在可用后才纳入训练。成交盈亏按已记录的价格计算。
- 技术快评测试分别检查正常输出和数据不足时的保护行为。命令行契约测试使用隔离数据，减少外部接口波动造成的误报。

## [1.37.0] - 2026-12-15（研究数据质量追踪与回测输入复用 + 单标的数据源诊断）

### Added
- **单标的数据源诊断（`scripts/monitor.py`）**：`--probe` 支持 `--code`、`--domain quote|kline|finance` 与 `--strict`，逐域返回状态、来源、行数、耗时与原因；绕过本地行情缓存，默认只诊断指定样本，不代表全市场可用性。`--sources` 仍只展示配置与熔断状态，不发起行情请求。
- **日线与财报质量校验**：新增 `common.kline_quality.check_daily_kline` 与 `business.finance_quality`，检查日期错序、混合复权、超期与报告期重复/乱序/未来日期；日线质量不通过时暂停技术评分与结论。
- **回测输入复用（`backtest._run_inputs`）**：同一次策略比较、网格寻优或滚动验证内，按代码、深度、周期、收盘日期要求与复权口径复用行情、财报、指标和基准输入；代码、深度、周期或复权口径不同仍隔离，失败与空结果允许后续重取，并保留失败验证窗口、禁止将其填成零收益。

### Changed
- **报价来源证据**：`Quote.to_dict()` 与 `.copy()` 在进程内保留本次取数证据，报价来源、抓取时间、缓存命中与失败原因贯穿缓存和组合视图；`-j --json-envelope` 按去重请求输出 `requested_codes`、`missing_codes`、`degraded_codes`、`winners_by_code`、`sources_detail_by_code` 等核对字段，旧缓存缺少降级链时不再视为直接取数成功。
- **财报查询（`scripts/finance.py`）**：默认最近 4 期，`--periods` 取正整数，`-j --json-envelope` 额外提供 `records`、`finance_meta` 与 `data_quality`，逐股核对独立报告期、披露时限、缓存与来源；金额沿用亿元口径，未披露与无效值输出 `null`。
- **组合视图**：`daily`、`attribution`、`stress` 支持 `--no-cache`；自选股报价质量单列于 `health.watchlist_quote_quality`，缺失或降级报价不参与目标价触发判断。
- **npm 分发清单**：`files` 逐项列出运行时静态资源，保留时钟模块与版本来源；持仓、备份、锁、快照和个性化配置不随包发布。

### Fixed
- **回测（`scripts/backtest/cli.py`）**：权重归一化改用 `math.fsum`，消除 Python 3.11 与 3.12+ 内置 `sum` 浮点末位差异；修复 3.11 下同一权重向量被误判为额外试验导致的 `trial_count` 漂移与失败重试用例失配。
- **错误输出**：`common.cli_base.handle_errors` 在 `-j` 模式遇到未处理运行异常时输出含 `error` 与 `error_code` 的 JSON 对象（`timeout` / `rate_limited` / `compute_failed` / `interrupted`），`--debug` 堆栈仅写入标准错误。

## [1.36.0] - 2026-12-15（组合日报 / 归因 / 压力测试 / 专家画像 + 技术缺口与对称派别 + 技能意图路由 + 回测与数据质量加固）

### Added
- **组合复盘（`scripts/portfolio_review.py`）**：新增只读 `daily` / `attribution` / `stress` / `profile` 子命令。日报复用同一次报价与各证券最长日线窗口，输出健康检查、真实区间收益贡献（含沪深300基准对照）与压力测试；支持指数/行业/相关性冲击及自定义情景，并提供专家分期限命中画像。
- **技术分析**：新增跳空缺口识别（`gap.py`：向上/向下缺口、回补判定、缺口支撑阻力）、形态量度目标位（`measured.py`：对称派双顶/双底量度目标）与派别状态聚合（`factions.py`：均线派、布林派、前底派、缺口派、对称派、股票箱、整数派、波浪派），统一输出带状态标签的支撑/阻力清单，不构成买卖建议。
- **决策复盘**：新增本地决策日志（`experts/decision_journal.py`，追加式 JSONL，正式预测仅用于核对归属）与 `calibration.py history/decision`；预测按到期窗口分别保存收益与专家对错，私人记录不进入 Git 与 npm。
- **技能与路由**：12 个技能继承当前会话模型并按意图选择入口，支持自然语言回测与专家辩论；报告详略跟随请求，保留数据质量约束与写入确认；`AGENTS.md` 收敛为跨客户端共享指引，并补充技能发现契约测试。
- **发布链路**：npm 认证改为 OIDC Trusted Publishing 优先、`NPM_TOKEN` 兜底；新增 `workflow_dispatch` 补发/重跑（支持省略 `v` 前缀、`dry_run` 演练、GitHub Release 附 `npm pack` tarball）；`validate` / `publish` / `github-release` 最小权限化，「发布后校验」独立为 job，不再阻断 GitHub Release。

### Changed
- **组合与数据质量**：持仓体检、归因和压力测试复用经核验的市场数据；按账户隔离交易、风控与权益记录，模拟盘/示例账户不污染实盘，回撤基于账户权益与实际盈亏重建。行情按请求范围报告缺口，事件区分「成功但无数据」与查询失败；修复市场置信度、个股评分、单组圆桌与技术支撑边界。
- **回测**：按交易日截面排名选股，等额建仓并计入佣金与滑点，以成交价结算退出、按份额净值聚合；回测零调仓输出 `filter_stats` 与主要拒绝原因；策略验证保持 `in_sample`，跨池核验使用有效名单，不自动授予时间样本外认证。旧版历史指标未重算。
- **安装与卸载**：仅处理本项目产物并保留第三方内容；学习示例明确使用模拟账户与不记录模式。

### Fixed
- **technical**：修复 BOLL 首次触轨、均线止损与多头排列、KDJ 超买金叉评分、MACD 柱趋势数据不足、整数关口/箱体/波浪/突破量能与回踩窗口等 P1/P2 口径问题；补齐缺口与对称派别。
- **data / backtest**：修复研究数据质量、回测执行时点与风险指标口径（含 Sortino）问题；walk-forward 部分窗口失败标为降级并禁止结论。
- **test**：冷却期用例注入 `today`，修复时间炸弹。
- **ci**：补发旧 tag 时不回退 npm `latest` dist-tag，落实发布链路独立复核意见。

### Evidence
- 2026-12-14 用修复后的引擎实跑双池复验（60 日/5 日/top 5）：五个策略两池累计收益均为负，全部保持 `in_sample`；turning_point 无有效调仓期未写入。同期沪深300 −15.00%、中证500 −17.50%。
- 拐点策略零调仓排查：646 个股票日中 16 个通过前三层条件，但资金确认 0 个（15 个放量下跌，唯一放量上涨量比 1.01<1.2），属过滤严格而非数据错误。
- 时间样本外试点（54 只 large 池、120/60、2 窗口）：balanced/growth/ma_volume 的 IS 正收益在 OOS 转负（+14.34→−0.18、+46.32→−9.19、+19.78→−5.13）；turning_point 仅 1/2 窗口有效。全部仍为 `in_sample`。
- 删除虚构基准收益的归因默认值：缺真实行业收益或权重时不再输出配置/选择效应；VaR 摘要披露未计相关性及缺失波动按 20% 估算。

## [1.35.0] - 2026-12-03（RSI walk-forward 独立验证 / 降级遥测拆分 / CHANGELOG 生成器收口）
### Added（2026-12-03 RSI walk-forward 独立验证）
- **新增 `scripts/rsi_walk_forward.py`**：滚动训练选臂 → 验证段执行 → 静态基线对照，内置无前视测试；canonical 双池（core × extended，各 31 股 / 799 根 OOS）判定 **fail**——策略层不得把 RSI 阈值当"已验证 alpha"。`--bars-json` 可重复传入多池；不写决策记录，决策仍由 `rsi_iteration.py` 落 `docs/design/rsi-decision.json`。新增 `tests/unit/test_rsi_walk_forward.py`。
- **新增 `scripts/common/fallback_telemetry.py`**：把降级遥测的跑批计数 / 跨进程 wire（`FALLBACK_WIRE_ENV`）/ 汇总渲染 / merge 移入独立模块；`silent_fallback` 只保留日志+去重+限速热路径，统计 API 降为薄封装。telemetry 不反向依赖 exceptions（组合快照的 2 个去重派生值由 `silent_fallback_stats()` 释放 `_SEEN_LOCK` 后传入），锁序约定写进注释；195 处生产调用点与 7 个测试文件的 import 路径保持不变。
- **`rsi_evidence.py` 可复现 pack**：`pack` 支持 `SOURCE_DATE_EPOCH`（可复现构建标准）作为清单时间——同一快照字节 + 同一 epoch → 同一 pack 字节；未设置时回退快照 mtime（跨复制不保证确定性），归档比对请显式设置。

### Fixed（2026-12-03 RSI 闭环加固 / CHANGELOG 生成器 / 测试 time bomb）
- **RSI 迭代闭环严格对账（schema v3）**：参数从记录恢复、全字段 diff、配置指纹、多池 sha / 宇宙指纹 / Jaccard 去重、`arms_identical` 判 insufficient、pending 双向对账、`--require-clean`（工作树不干净不得出记录）。
- **RSI 第二轮证据门槛**：H2 时间分段验证、主假设 BH-FDR q≤0.1 + 最小样本量、停牌/一字板按不可成交过滤、评分回测不再污染输入。记录 `git.dirty=false` 且 commit 锚定，可复现性满足发布门禁（`9e9a979` 干净树重跑，结论不变：scoring `keep_disabled`，core pass / extended fail）。
- **`gen_changelog.py` 分类修复**：merge/revert 提交此前被 `parse_commit` 返回 None 后**落入 `### Other`**（现存 16 个 `### Other` 段中 7 个整段都是 merge 条目）；现回归纯解析 + `DROP_TYPES` 统一丢弃，`NOISE_PATTERNS` 增补 `^Merge\s`，并清理 `[Unreleased]` 段内 20 条 merge 噪声（已发布段逐字节未动）。
- **CHANGELOG bot 收口**：workflow `paths-ignore` 增补 `tests/**`、`.github/**`、`.gitignore`、`CLAUDE.md`、`AGENTS.md`、`scripts/dev/**`；生成器只收录用户可感知类型 `feat/fix/refactor/perf`，docs/chore/ci/test/style/build 直接丢弃（此前一次 `.gitignore` 改动也会产出 Maintenance 条目）。
- **K 线质量用例 time bomb**：`test_build_kline_quality_qfq_fresh_is_clean` 把末根写死 `2026-11-27` 却断言无降级，2026-11-30 之后必失败；改为从当天向前推算，并用 AST 污点传播审计全仓同类隐患（73 个候选中仅此一例，其余均已正确注入时钟）。
- **发布链路修复（Python 3.11–3.13，P0）**：`check_doc_numbers.py` 用 `importlib` 动态加载同目录 `check_docs_links.py` 时未注册 `sys.modules`；Python 3.11–3.13 的 `dataclasses` 处理 `@dataclass` 时会查 `sys.modules[cls.__module__]` 并抛 `AttributeError`（3.14+ 不复现，本地 3.15 长期漏检）。后果：「文档声明数字单源」门禁在 CI 与 release validate 恒红，v1.34.0 tag 的 release run 正是被它拦下（npm `latest` 至今停在 1.30.0）；同一根因让 3 个单测（`check_doc_numbers` / `check_docs_links` / `coverage_check`）在 CI 收集阶段即崩。修复：loader 先注册 `sys.modules` 再 `exec_module`；3 个测试的同类 loader 同步注册；新增 loader 注册契约回归测试。
- **CI 可选依赖缺失导致的假红（5 个用例）**：`test_baostock_stdout_purity` 在未装 baostock 时 monkeypatch 不存在的 `bs` 属性直接报错（改 `raising=False`）；`test_akshare_fetcher_writes_amount_none` 在未装 akshare 时 `ak` 未定义、异常被兜底吞掉（fetcher 显式 `ak = None`）；`test_backtest_cli_alias` 断言 argparse 固定拼接形式，3.13 及更早版本输出格式不同（改为「同一选项行同时出现两个 flag」）；`chan.py` 的 `valid=false` 路径只写 JSON 不写 stderr（补人类可读失败提示，符合聚合 CLI 失败契约）。
- **CI 时区假红（UTC 主机，2 个用例）**：`test_data_zt_market` 用 naive `datetime.now()`（本机墙钟）构造缓存时间戳，而 `market_snapshot._is_fresh` 按**北京时间**判定（P2-6）；GitHub runner 是 UTC，时间戳被当成北京墙上钟解释后差 8 小时 → 缓存误判过期，CI 三个 Python 版本全红（本地 Asia/Shanghai 因此漏检）。改为注入固定北京时间时钟 `FIXED_NOW`，并补「naive 旧缓存按北京墙上钟解释」的回归用例。
- **CI test job 超时与可观测性**：`test-suite.yml` 的 `--timeout=60` 在共享 runner 上偏紧（单跑实测最慢 36.6s，release test job 总时长 ~9 分钟），放宽到 `--timeout=180`（与 nightly-network 同口径）；失败时把 `FAILED/ERROR` 用例、超时线索与尾部摘要以 `::error::` / `::warning::` 注解输出——公共仓库 job 日志需鉴权，注解可匿名读取，正是靠它定位到下面这条 CI 假红。
- **CI 假红 / 生产缺陷：baostock 退避在「新启动主机」上失效**：退避节流条件为 `time.monotonic() - _last_backoff_ts >= 300`，而 `_last_backoff_ts` 初值写成 `0.0`；`monotonic()` 是自开机计的 uptime，GitHub runner 新启动 VM 的 uptime 常 < 300s，首次退避因此被静默跳过（生产同缺陷：主机启动 5 分钟内 baostock 连续失败不退避）。初值改为 `float("-inf")`「从未退避」哨兵；测试注入假时钟（uptime=100s）锁定该场景，`TestBaostockIpRisk` fixture 同步用 `-inf` 并在退出时还原外层状态。

### Documentation
- `CLAUDE.md` 新增「测试时点（新鲜度 / 过期判定）」开发约定：禁止写死日期断言新鲜度（含 `_build_kline_quality` → `stale_trading_days` 这类传递调用），固化五种时钟注入姿势与 AST 自查方法。
- 新增 `docs/graphify-update-shrink-guard.md`：记录 graphify `--update` 缩水保护误判的上游 issue 草稿（两次实测 + 根因定位 + 三种修法建议）。
- 修正 `CLAUDE.md` 中 `test_oos_validation.py` 用例数口径 27 → 35（实测 collect-only）。

### Maintenance
- 忽略外部 CLI 扫描产生的 `.tmp_*` 临时目录（仓库测试/脚本不生成，属并行会话残留）。
- `docs/design/rsi-decision.json` 干净树重跑：`git.dirty=false`、commit 锚定 `423e73b`，history 追加一条，结论不变。

> 验证：CI 矩阵 Python 3.11 / 3.12 / 3.13 全量 `pytest tests/ -m "not network"`（含 **TZ=UTC** 模拟 GitHub runner）→ **各 4558 passed / 4 skipped**；12 项发版门禁（版本一致性 / contracts schema / SKILL.md 版本与测试常量 / skill 数量 / CHANGELOG 段唯一性 / allowed-tools / script-catalog ×2 / 静默吞错 lint / 文档链接 / 文档数字单源 / 三入口门禁同步）在三版本全绿（修复前 3.11–3.13 的「文档声明数字单源」门禁与 3 个单测收集必崩，UTC 主机另有 2 个时区假红）；本地 3.15 定向回归 126 passed。

> 说明：本段替代此前由 changelog bot 误生成的 `[Unreleased]` 段——v1.34.0 发版时 tag 推送与 bot 取 `git describe` 存在竞态，bot 把 `v1.33.1..HEAD` 整轮（含已在 v1.34.0 发布的变更）重复写进了 `[Unreleased]`。本次只保留 v1.34.0 之后真实新增的内容，已发布段逐字节未动；`gen_changelog.py --append` 后续会按需重建 `[Unreleased]`。

## [1.34.0] - 2026-12-02（RSI 证据闭环 / 静默降级统计 / MIT License / JSON 契约 A1+A2 / OOS 官方刷新）
### Changed（2026-12-02 机器契约决策 A1/A2 落地，非破坏）

- **A1 = 方案 C：`screener -j` 契约版本参数**：新增 `--json-contract {append,envelope}`（默认 `append`=裸数组，逐字节保持 v1 行为；`envelope`={data_quality, rows, disclaimer}）；`--json-envelope` 保留为等价简写；`--json-envelope --json-contract append` 矛盾或非 `-j` 下显式传 `--json-contract` → exit 2。输出形状收敛到单一判定入口 `_resolve_json_contract`，为 v2 翻转默认留灰度路径。新增 14 项测试，扩充 `skills/screener/SKILL.md` JSON 契约说明。
- **A2 = 方案 B：空结果按标的有效性分流**（`announcements`/`研报`、`chip` 资金面、`chip_dist` 筹码）：标的无效或取数失败 → 原 `{"error","error_code":"no_data"/"compute_failed"}` + exit 1；标的**有效但确实没有该类数据** → 空结构 + `data_quality.status=degraded` + `empty_reason`（`no_events`/`no_chip_data`）+ **exit 0**（合法业务结论，不再误报取数故障）；有效性靠一次轻量行情探测（`common/cli_base.py::probe_code_exists`，复用行情降级链判别），探测失败/超时/限流一律按"未知"保守回退原错误。默认裸数组 CLI 保持裸 `[]` + stderr 提示以兼容 `jq '.[]'`。新增 31 项测试；既有契约测试的"无效代码"分支改为 mock 探测锁定，不依赖真实行情。
- **A3 = 保持现状**：`ScreeningService.screen()` 默认仍为裸 list（`envelope=True` opt-in），等出现服务层消费者再定。
- 决策记录与代码触点见 `docs/api-reference.md` 第七节；文档索引补 walk-forward 历史截止入口。



### Added（2026-12-02 RSI 自我迭代闭环：可复现 + 可交付）
- **证据快照工具**：新增 `scripts/rsi_evidence.py`（加载 `.json/.json.gz` / sha256 / manifest / 确定性 pack / verify）。真实行情受数据源协议限制不随仓库分发（腾讯明确禁止打包分发），通过 `pack` 产出外部 evidence pack；缺快照统一抛 `EvidenceError`，不再 traceback。
- **一条命令的迭代驱动**：新增 `scripts/rsi_iteration.py`——重跑事件研究 + 评分门槛 → 写 `docs/design/rsi-decision.json`，`--check` 对账 record ↔ `rsi.yaml`。`--require-oos` 默认开启，单池过线只给 `hold_for_oos` / `entry_filter_candidate`，不会自动改默认。
- **研报叙述真值化**：`rsi_event_study._key_findings(result, acceptance)` 由验收状态生成，删除写死的 `q<0.1`、`n=75`、`三档均为正`；H1/H2 缺失显示「样本不足」，切分异常告警；复现命令区分 online/offline，`--dump-bars` 写 `.sha256` sidecar，新增 `--sha256` 校验。
- **研究脚本缺快照友好失败**：`rsi_event_study` / `rsi_score_backtest` / `rsi_p2_validation` / `rsi_gate_ablation` 缺快照时统一 `[error]` + rc=2，默认路径不再指向已丢失的 `reports/` 快照。
- **CI 合成证据**：新增 `tests/fixtures/rsi/synthetic_bars.json.gz`（17 标的 × 800 根，固定种子）+ `synthetic_record.json` / `synthetic_decision.json`；新增 `tests/unit/test_rsi_evidence.py`、`tests/unit/test_rsi_iteration.py`、`tests/contracts/test_rsi_decision_contract.py`。
- **文档**：新增 `docs/design/rsi-evidence-loop.md`（三条证据通道、命令、记录字段、当前决策）；设计文档 §13.7 记录闭环，§8.5 历史数字与 2026-12-02 记录分栏说明，不再引用已丢失的快照。
- **提醒去重**：`rsi_alert.py --send` 增加水位线（`scripts/data/rsi_alert_state.json`，gitignore），默认只发新事件；`--all` 显式重发、`--reset-state` 清空；dry-run 加 `--only-new`。新增 3 项回归测试。
- **多池 OOS 能力**：`rsi_iteration.py` 支持重复 `--bars-json`，只在全部池 pass 时才给 `enable_candidate`；`scripts/dev/fetch_rsi_baostock.py` 生成 BSD-3 双池快照（31 股/池，已入 git）。
- **联网口径门禁**：`rsi_event_study` 联网模式默认跳过 `adjust != qfq` 的标的；`--allow-unknown-adjust` 仅作排查，不得作为证据。新增 `TestOnlineQualityGate`。
- **当前记录**：`docs/design/rsi-decision.json`——Baostock 双池 799 根 OOS，`scoring.enabled=false` 记为 `keep_disabled`（core pass / extended fail）；趋势回调 `display_only`（两池均未达 +10pp）；底背离 `display_only`；adaptive 保持关闭。快照 `tests/fixtures/rsi/baostock_core.json.gz`（`e63a9eb8…`）与 `baostock_extended.json.gz`（`2687cdec…`）已入 git，clean clone 可 `--strict` 复核。

### Added（2026-12-02 静默降级跑批统计 + 跨进程 wire 汇总 + MIT License 一致性门禁）
> 全量 `pytest tests/`（含本次改动）→ **4478 passed / 17 skipped**；12 项门禁 + black/ruff 全绿。
- **静默降级跑批统计（v1.34.0）**：`common/exceptions/silent_fallback.py` 新增线程安全计数（`warnings_emitted` / `suppressed` / `optional_dep_kinds` / `real_failure_sites`）与 `silent_fallback_stats()` / `merge_fallback_stats()` / `format_silent_fallback_summary()` / `reset_dedupe()` 扩展；`screener` 收尾打印一行降级汇总（JSON 模式走 stderr，不污染 stdout），watchdog `os._exit(2)` 超时路径也会结算一次汇总（此前"跑满 deadline"时 N 条告警散落无人汇总）。
- **跨进程 wire 汇总（v1.35.0）**：新增 `FALLBACK_WIRE_ENV`（`STOCK_FALLBACK_STATS_WIRE`）协议——`screener --analyze` 的子进程退出时向 stderr 打一行机器可读统计，父进程解析合并后统一汇总；不改既有日志格式，旧日志消费方不受影响。
- **MIT License 与一致性门禁（v1.34.0）**：新增根目录 `LICENSE`（MIT，2026 curtis）；`docs/data-source-license.md` 与 `docs/free-data-tools-research.md` 把"本项目 Apache 2.0"更正为 MIT，并澄清**第三方数据源协议与本项目协议相互独立**；README 许可段改为链接 LICENSE + 数据源合规说明。新增 `tests/contracts/test_license_consistency.py`：以 `LICENSE` 为单一真源，锁死 `package.json` / `.claude-plugin/plugin.json` / README badge+链接 / `docs/data-source-license.md` 五处表述，防止协议漂移再次发生（历史漂移：package.json 6 月已声明 MIT，文档 8 月仍写 Apache 2.0，并存近 4 个月）。
- 新增测试：`tests/unit/test_silent_fallback_summary.py`、`tests/unit/test_silent_fallback_wire.py`、`tests/unit/test_screener_watchdog_summary.py`、`tests/contracts/test_license_consistency.py`（38 项）。

### Fixed（2026-12-02 第十轮：OOS official 刷新落地 / 财务预热 / baostock stdout 契约）
> 依据：`docs/code-review-2026-11-30.md` §21.5 待办（第十轮）。全量 `pytest tests/`（干净 HEAD worktree）→ **4440 passed / 17 skipped**；12 项门禁 + 三层 mypy + black/ruff 全绿。
**OOS official 刷新真实落地（1 项）**
- **收盘后 `oos_refresh.py --official` 端到端验收**：16:02 首次运行被 `--strict-reproduce` 正确拦截——default 池 balanced 首跑 `-5.32%/50.0%` vs 复跑 `-12.99%/42.9%`（差 7.67pp），exit 1 并回滚；定位根因 = `balanced` 因子含估值/质量，**财务数据冷/热缓存不对称**（冷缓存部分 `get_finance` 失败→因子中性化），仅预热 K 线不足。
- **新增 `--warmup-finance`**（`--official` 默认开启）：与 `engine._fetch_finance` 完全同参 `get_finance(normalize_finance_code(code))`（periods 默认 4），在 K 线预热之后、跑池之前执行；报告 `warmup.finance`（`ok/degraded/failed/duration_sec/phase`），失败只 warning。+20 项离线测试。
- **16:39 全流程验收通过**：K 线预热 241/245（4 只为长期停牌/无效）、财务预热 245/245（0 降级 0 失败）、两池 131.8s/99.1s、写后校验通过、末根抽样 10/10、严格复跑 delta 全 0、快照指纹 `3e01e55a1196765e` 与上一轮一致（同数据快照）。最终 OOS：balanced `-11.83%/-11.68%`（胜率 42.9%/42.9%，n=224/54）、ma_volume_momentum `-22.59%/-14.37%`（35.7%/28.6%，n=224/54），四池全部 `in_sample`，`validated_at` 2026-12-02T16:39:17；同步 positioning / strategy-validation / methodology 与历史记录。
- 期间暴露并修复 **baostock login/logout 打印污染 stdout**（某次 K 线取数回落 baostock 时子进程首行 `login success!` 破坏 `-j` JSON 契约）：`fetchers/kline/baostock_kline.py` 用 `redirect_stdout(stderr)` 包裹 login/logout，+2 项回归测试。
**npm 全局安装 + 真实 claude CLI 分支实测（1 项，§19.6-5 关闭）**
- 隔离环境端到端验证：`npm pack` → `npm install -g <tarball> --prefix <tmp>`（前文 **rc=0**，postinstall 正常）→ postinstall 调用**真实 claude CLI 2.1.332**：`claude plugins marketplace add` ✔、`claude plugins install stock-analyzer` ✔（scope=user，v1.33.1），隔离 HOME 下 `installed_plugins.json` / `known_marketplaces.json` / `settings.json` 均正确写入；包内 `.dsh/skills` 生成 **12 个** skill 链接；缺 `scripts/init_pool.py` 时仅降级告警、exit 0（不阻断 npm install）。
- 结论：npm 分发路径（tarball 清单 + postinstall 生成 DSH 入口 + 真实 Claude Code 插件安装）全链路可用；无需再依赖人工安装验证。

### Fixed（2026-12-02 第九轮审查整改：OOS 稳定性 / 契约测试环境容错 / 契约决策备忘）
> 依据：`docs/code-review-2026-11-30.md` §20.5 遗留清单（第九轮）。全量 `pytest tests/` → **4378 passed / 21 skipped**；12 项门禁 + 三层 mypy + black/ruff 全绿。
**OOS 数值稳定性（1 项）**
- **`oos_refresh.py` 新增官方刷新模式与稳定性证据**：
  - `--warmup`：正式跑池前对所选池全部代码（跨池去重）做**同参数**日 K 预热（`datalen=130` 与回测引擎单源同口径；收盘后强制 `require_date=当日` 收线），统计 requested/ok/not_ready/failed、末根分布与耗时，失败只告警；
  - `--strict-reproduce`：复跑指标差异超 `--tolerance-pp` 即 **exit 1**（报告区分 `ok / structural_ok / within_tolerance`）；
  - `--official` 预设：`--warmup --reproduce --strict-reproduce --verify-last-bar 5`，与显式 `--no-*`/盘中无 `--force` 冲突时报错（exit 2）；
  - `--snapshot-sample N`：成功跑完后每池确定性抽样计算 `snapshot_fingerprint`（code/last_day/close/source/adjust），写入报告并与上一份报告对比，数据快照不同时告警。
  - 新增 33 项离线测试；`docs/strategy-validation.md` 更新推荐流程（**收盘后 16:00+、串行、无并行重网络任务**；盘中/历史窗口不适用），并记录 09:33 盘中未执行真实刷新、待收盘后按 `--official` 执行。
**网络型 CLI 契约测试环境容错（1 项）**
- 新增 `tests/helpers/cli_retry.py`：仅当"非成功 + stderr 命中环境关键词（429/限流/timeout/连接/no_data 等）+ stdout 不是合法 error JSON"时有限重试（默认 2 次/1s），**结构性/契约性失败与 `TimeoutExpired` 绝不重试**；结果带 `attempts`/`retry_note`/`cp.json()`。
- 接入 12 个数据源依赖用例（backtest/factor_ic/multi_stock 失败与成功路径、quote/kline/finance/block_trade/cb 等），结构性用例（screener halted、announcements/chip/industry_beta 等）保持一次性调用；新增 27 项 helper 测试；`tests/FRAMEWORK.md` 增"网络型 CLI 契约用例环境容错策略"章节。
**机器契约决策备忘（1 项）**
- `docs/api-reference.md` 新增"待确认的机器契约决策（2026-12-02）"：D1 `screener -j` 默认裸数组 vs 信封（A 现状/B 翻转/C 契约版本参数，建议 C）、D2 `announcements/chip/chip_dist` "空结果=失败"语义（建议按标的有效性区分 + `data_quality`）、D3 `ScreeningService.screen()` 默认形状；含影响面、代码触点、决策流程。**当前三项均保持现状**，等待产品确认。

### Fixed（2026-12-01 第八轮审查整改：OOS 首跑与回滚 / CI-only 门禁登记 / halted 契约）
> 依据：`docs/code-review-2026-11-30.md` §19.6 遗留清单（第八轮）。全量 `pytest tests/` → **4318 passed / 21 skipped**；12 项门禁 + 三层 mypy + black/ruff 全绿。
**OOS 刷新脚本真实首跑与写侧修复（2 项）**
- **写侧无效结果不再落盘**（`multi_stock_backtest.py`）：17:30 真实首跑暴露——balanced 回测失败（`total_return_pct=None`）时 `_update_validation` 仍按 `float(None or 0)=0` 落盘"胜率 0 / n=227"的无效池记录。修复：`result.error` 或 `total_return_pct is None` 一律跳过落盘并打日志；新增 3 项回归。
- **失败路径回滚**（`scripts/dev/oos_refresh.py`）：运行前对 tracked OOS JSON 做内存快照（SHA256），任一池失败/写后校验失败时**回滚到运行前快照**（原子写、若运行前不存在则删除本次写入），并把 rollback 结果写入 `-j` 摘要与 Markdown；新增 5 项快照/回滚/成功不回滚测试。
- **18:06 正式重跑成功**（串行两池 213s、写后校验通过、末根 2026-12-01）：balanced 双池 **-14.58% / -7.87%**（胜率 28.6% / 42.9%，n=224 / 52）、ma_volume_momentum 双池 **-24.87% / -18.07%**（胜率 21.4% / 42.9%，n=224 / 54），四池全部 `in_sample`；positioning / strategy-validation / methodology 同步。同日 16:01 手工重跑与 18:06 脚本重跑差异可达数 pp、17:30 一次因数据源瞬时状态失败（已回滚）——已在文档记录"OOS 指标对数据源/缓存状态敏感，正式刷新走脚本且建议 16:00 后无并行重网络任务时执行"。
**CI-only 门禁登记（1 项）**
- **覆盖率趋势门禁登记与完整性校验**（`scripts/dev/sync_ci_precommit.py`、`.pre-commit-config.yaml`、`ci.yml`、`release.yml`）：新增显式 `CI_ONLY_GATES` 白名单（`coverage_trend`：依赖同 job 的 coverage XML，pre-commit/release 不适用），校验"白名单门禁必须在 CI 存在且不得误入 pre-commit/release"；新增 `check_gate_registration()`——CI checks 中任何带阻断参数的 `scripts/dev` 命令必须登记（三入口或 CI-only），否则红。`developer-guide.md` 补"覆盖率趋势门禁与基线刷新"（XML 链路、基线刷新流程、CI-only 理由、如何新增门禁），门禁清单 12 → 13 项。新增 10 项测试。
**walk-forward 日期轴与 CLI 契约（2 项）**
- **日期轴 not_ready 语义分离**（`walk_forward.py`）：复用 screening 单源分类，`after_close_require_date` 新增 `not_ready_stale_count/codes`、`not_ready_invalid_count/codes`，告警分段"未刷新 N 只 / 无效或长期停牌 M 只"，旧聚合字段保留；新增 2 项测试。
- **宏观 RED 暂停选股的 JSON 契约**（`screener.py`）：`-j` 下 halted 此前输出裸 `[]` + exit 0（消费方无法区分"风控未执行"与"跑完没选到"）；现输出 `{"error","error_code":"halted_by_risk"}` + **exit 2**，文本模式保持原静默行为；新增 halted 回归测试，并更新聚合契约测试的错误码集合。

### Fixed（2026-12-01 第七轮审查整改：OOS 刷新脚本化 / not_ready 语义 / 覆盖率趋势基线）
> 依据：`docs/code-review-2026-11-30.md` §18.5 遗留清单（第七轮）。全量 `pytest tests/` → **4297 passed / 20 skipped**；12 项门禁 + 三层 mypy + black/ruff 全绿。
**OOS 刷新脚本化（1 项）**
- **`scripts/dev/oos_refresh.py`**：把第五/六轮的手工双池重跑固化为可复核入口——复用 `after_close_require_date` 门禁（交易日 ≥15:00 才放行，否则 exit 2，`--force` 放行并记风险）；串行执行两池 `multi_stock_backtest -j --update-validation`（首池失败即停）；写后校验 `validated_at` 时间窗口/宇宙指纹/状态机一致性（读侧同一 `evaluate_multi_pool` 复核，`oos_verified` 必须两池明细支撑）；`--verify-last-bar N` 抽样校验末根=当日；`--reproduce` 第二轮**不写 JSON** + SHA256 证明未被改写，差异只告警；`--dry-run`/`-j`/报告落盘 `reports/`。新增 33 项离线单测；`docs/strategy-validation.md` 补"一键重跑（脚本化）"章节（建议 16:00 后串行执行）。
**not_ready 语义分离（1 项）**
- **stale（未刷新）vs invalid（长期停牌/无效）**（`business/screening_service.py`、`backtest/engine.py`）：按 `DataNotReadyError.details.actual_date` 与 120 个交易日阈值分类（≈6 个月，对齐交易所长期停牌口径；`actual_date` 空/非法 → invalid）。引擎披露新增 `not_ready_stale_count/codes`、`not_ready_invalid_count/codes`、`not_ready_stale_max_trading_days`，保留旧聚合字段；告警分段为"未刷新 N 只 / 无效或长期停牌 M 只"。screening 批量告警同步分段，取数三元组形状不变。新增 19 项测试。
**覆盖率趋势门禁（1 项）**
- **`scripts/dev/coverage_check.py` + `data/coverage_baseline.json` + CI step**：解析两档 `coverage-{full,core}.xml` 的 line-rate，对比基线（full 59.46% / core 71.29%，取 CI 既有实测，非本机 3.15），**下降超过 1.0pp 即红**（补绝对阈值 48/57 的盲区）；`--update` 回写并保留来源/日期；缺 XML 跳过并告警；`-j` 纯 JSON。ci.yml checks 在两档覆盖率之后新增趋势门禁。新增 26 项测试。
**CLI 别名与文档（1 项）**
- `backtest` 新增 `--oos-end-date`（与 `--eval-end-date` 同 dest/同校验），`skills/backtest/SKILL.md` 补"历史截止"用法，重生成 `commands.json`；新增 5 项 CLI 别名测试。

### Fixed（2026-12-01 第六轮审查整改：require_date 收盘穿透 / 信封与 eval_end_date / 收盘后 OOS 重跑）
> 依据：`docs/code-review-2026-11-30.md` §17.5 遗留清单（第六轮）。全量 `pytest tests/` → **4218 passed / 20 skipped**；12 项门禁 + 三层 mypy + black/ruff 全绿。
**require_date 与收盘穿透（1 项，P0 级数据缺陷）**
- **防抖窗口内盘中半根 bar 被当收盘 bar 返回**（`data/__init__.py`）：收盘后 120s 穿透防抖会因"缓存末根日期 == require_date"把 14:30 取的半根日 K 交给调用方（第六轮实测：收盘后首跑 OOS 的 ma_volume/default 失真 4.3pp，-29.56% vs 稳定 -25.22%）。修复：**显式 `require_date` 调用绕过防抖强制重拉**；重拉失败不再回退盘中缓存，抛可重试 `DataNotReadyError`（新增 `reason` 字段）由调用方重试/剔除；非 require_date 调用保持"防抖期沿用缓存"语义。新增 4 项回归。
**API 入口（1 项）**
- **`ScreeningService.screen(envelope=False)`**：默认仍返回裸 list（旧行为不变）；`envelope=True` 复用 `data_quality.envelope_rows` 返回 `{rows, data_quality, data_warnings}`，空结果/全失败按 CLI `no_data` 语义判 failed。
- **`WalkForwardConfig.eval_end_date` + `--eval-end-date`**：历史截止场景下日期轴先截断到截止日再投票主末根、窗口前移锚定、按"截止日→今天"追加取数深度，轴/引擎均不传 `require_date`；非法日期/未配 walk-forward 均 exit 2。新增 17 项测试。
**收盘后 OOS 重跑（1 项）**
- **两池四组按 require_date 口径重跑**（15:46 收盘后，16:01 稳定值，两次独立复跑一致）：balanced default **-9.35% / 35.7% / 224**、large **-13.3% / 28.6% / 54**；ma_volume_momentum default **-25.22% / 28.6% / 224**、large **-19.29% / 35.7% / 54**，四池全部 `in_sample`（状态机判定，未手工改）。
- 两池末根**全部统一为 2026-12-01 收盘 bar**（default 224/224、large 54/54 独立校验）；`after_close_require_date.enabled=true`、`require_date="2026-12-01"`；池级 `validated_at` + `universe_fingerprint` 齐全（`83e73ccb` / `600558a3`）。
- 同步 `positioning.md` / `strategy-validation.md` / `methodology.md` 的收盘后新数字与日期；首跑（15:52）受上述防抖缺陷影响的瞬态值已被稳定重跑覆盖。

### Fixed（2026-12-01 第五轮审查整改：Quote 缺失消费端 / require_date 收口 / OOS 重算）
> 依据：`docs/code-review-2026-11-30.md` §16.5 遗留清单（第五轮）。全量 `pytest tests/` → **4198 passed / 20 skipped**；12 项门禁 + 三层 mypy + black/ruff 全绿。
**Quote 缺失语义收口（1 项）**
- **剩余消费端改用 `is_missing()`/`to_dict()`**（`sector.py`、`hot_rank.py`、`sector_etf_strength.py`、`business/screening_service.py`）：缺失 PE/换手/市值不再以 0 参与排序/筛选/展示——sector 表格缺失列显示 `-`、JSON 输出 `null` + `missing_fields`；hot_rank 换手缺失不再被当"零成交"剔除、热度分用中性代理并披露；`_hard_filter` 的 total_cap 缺失**不再误报"市值过小"**（跳过市值硬过滤并写 `data_warnings`），真实小市值仍拒。新增 16 项测试。
**跑批与 walk-forward 收口（2 项）**
- **`require_date` 重试预算**（`business/screening_service.py`）：默认 **2 次重试、×2 指数退避、单票总等待硬上限 10s**（`STOCK_KLINE_REQUIRE_DATE_RETRIES` / `_RETRY_DELAY` 可配），批量剔除告警按真实 attempts 显示；backtest 引擎告警同步改为真实重试次数，不再写死"已重试 1 次"。新增 7 项重试预算测试。
- **walk-forward 日期轴接 `require_date`**（`backtest/walk_forward.py`）：复用 `after_close_require_date` 单源判定——交易日 ≥15:00 且最新一日才传；历史窗口不传；`DataNotReadyError` 单次剔除候选并写 `errors`/披露（不重试、不用旧 bar）；`WalkForwardResult` 新增 `date_axis` 披露。新增 12 项测试。
**OOS 数据按新口径重算（1 项）**
- **两池四组重算**（`data/strategy_oos_validation.json`）：balanced default **-17.69% / 胜率 23.1% / 224 只**、large **-8.32% / 28.6% / 54 只**；ma_volume_momentum default **-27.02% / 23.1% / 224 只**、large **-11.48% / 35.7% / 54 只**（均 2026-12-01）。四池全部 **in_sample**（状态机判定，未手工改），池级 `validated_at` + `universe_fingerprint` 齐全（写侧 TTL/指纹实测生效）；default 池指纹更新为 `83e73ccb`。
- 同时修复 `multi_stock_backtest -j --update-validation` 的写侧进度污染 stdout（JSON 模式改 stderr，`json.loads` 恢复纯净）。
- 定位证据链同步：`docs/positioning.md` 证据行、`docs/strategy-validation.md` 表格/JSON 节选、`methodology.md` 现状披露全部更新为新数字与日期（消除"positioning 已更新、其它文档仍旧"的新漂移）。

### Fixed（2026-12-01 第四轮审查整改：因子缺失语义 / 收盘后 require_date / 数字日期 / npm 链路）
> 依据：`docs/code-review-2026-11-30.md` §15.5 遗留清单（第四轮）。全量 `pytest tests/` → **4163 passed / 20 skipped**；12 项门禁 + 三层 mypy + black/ruff 全绿。
**因子缺失语义（2 项）**
- **momentum 接 `amihud_missing`**（`strategies/factors/momentum.py`）：Amihud 缺失/键缺席时该分量**显式中性**并写 `momentum_missing=["amihud"]`（不再与"流动性最好"混同）；仅真实值参与 `>1e-7` 惩罚，残留占位值在 missing 标记下不误罚。
- **`Quote.missing_fields`**（`data/types.py`、`data/__init__.py`、`business/stock_analysis.py`）：缺失估值字段（PE/PB/总市值/流通市值/换手率）显式标记（保留 float 0.0 兼容，`to_dict()` 对缺失字段输出 None）；`_dict_to_quote` 单点判定（键缺席/None/空串/`-`/最小源 0 占位 = 缺失，非最小源显式 0 仍为真实值）；`stock_analysis` 估值/PEG 缺失时省略键、按中性 50 计算，并追加 `data_warnings` + `data_degraded`（最小源 → quote 域 degraded）。新增 22 项测试。
**收盘后跑批 require_date（1 项）**
- **`require_date` 接线**（`business/screening_service.py`、`business/screening_pipeline.py`、`screener.py`、`backtest/engine.py`、`backtest/cli.py`）：交易日 **≥15:00 + 日 K** 时，screener 批量（生产 pipeline 两阶段/单阶段）、单票与 backtest"最新一日"取数要求**当日收盘 bar**；盘中/非交易日/回测历史窗口不传（行为不变）。`DataNotReadyError` 重试 1 次（0.5s 可配）后仍失败 → 该票从当批剔除并计入 `data_warnings`/`survivorship_bias_disclosure.after_close_require_date`，不用旧/盘中 bar 顶替、不整批崩溃；CLI 告警走 stderr，`-j` stdout 保持纯 JSON。新增 21 项测试。
**工程/验证（2 项）**
- **`check_doc_numbers --fix` 自动维护日期**（`scripts/dev/check_doc_numbers.py`）：drift 类带日期声明在回写数字时同步刷新**北京时间当天**日期（幂等；`--check` 不校验日期，避免跨日 CI 误红；exact/floor 与"声明前日期"不动）。本轮刷新 collect 4179 / passed 4163 / skipped 20。
- **npm 安装链路隔离验证**（`tests/contracts/test_dsh_skill_support.py`）：`npm pack` → `npm install --ignore-scripts` → 手动 postinstall 全链路：无 `claude` CLI 时降级为 warning、**exit 0**、12 个 `.dsh/skills` 链接生成、`scripts/dev/experts_cli.py` 可执行；tarball 409 文件（无 `.dsh/`、dev 恰好 2 个）。未发现需修缺陷，补离线契约测试防回归。

### Fixed（2026-12-01 第三轮审查整改：缺失语义 / 收盘穿透 / 尾根对齐 / 覆盖率制品）
> 依据：`docs/code-review-2026-11-30.md` §14.5 遗留清单（第三轮）。全量 `pytest tests/` → **4109 passed / 19 skipped**；12 项门禁 + 三层 mypy + black/ruff 全绿。
**data 缺失语义与收盘穿透（3 项）**
- **K 线 amount 缺失当 0**（`data/types.py`、`data/__init__.py`、`technical/pipeline.py`、`strategies/regime/detector.py`、`hot_rank.py`）：新增 `KlineBar.amount_missing` 显式标记，无 amount 源（sina/akshare/efinance）写 None、`to_dict()` 序列化为 `null`；`_calc_amihud` 样本缺失返回 `None`（不再以 0 冒充"流动性最好"并在动量因子中免罚）；regime 只统计有 amount 的 bar，全部缺失时不出 `turnover` 键（不伪造缩量）；`hot_rank` 缺失时用 `volume×均价` 估算并披露 `amount_recent_estimated`。保留 `float 0.0` 占位 + 标记（最小侵入，避免全仓 `bar.amount > 0` 比较在 None 上 TypeError）。
- **新浪行情估值字段缺失当 0**（`common/parsers.py`）：PE/PB/总市值/流通市值/换手率空串改 None，并标 `is_minimal=True` + `is_realtime=True`；信封层 `neutralize_minimal_quotes` 置 None、quote 域 degraded、`conclusions_allowed=False`。
- **收盘后旧盘中日 K 穿透**（`data/__init__.py`）：`get_kline(scale=240)` 在"北京时间 ≥15:00 + 交易日 + 缓存 fetch_time 为当日 <15:00"时**强制重拉一次**（原子防抖 120s，并行 screener 不重复拉；重拉失败回退缓存 + warning），不再把未收线盘中价当收盘价。新增 29 项测试。
**回测与 CLI（2 项）**
- **尾根对齐改"多数末根"**（`backtest/engine.py`）：新增 `_pool_main_end`（严格多数众数；平局取较低中位数，偏截断不偏剔除）；晚于主末根截断半根、早于主末根剔除并披露 `main_end_basis/last_day_distribution/dropped_details`，停牌离群票不再缩短全池窗口；`walk_forward._pool_date_axis` 末日与引擎主末根对齐，数据不足窗口补机器可读 `reason`。新增 15 项测试。
- **backtest `-j` 免责**（`backtest/cli.py`）：默认/`--all`/`--walk-forward`/`--optimize` 失败与成功分支顶层统一 `attach_disclaimer`；engine 兼容 data 层 `amount_missing/None`（不伪造 0）。
**工程与门禁（2 项）**
- **覆盖率基线制品**（`.github/workflows/ci.yml`、`.gitignore`）：checks job 两档覆盖率输出 `coverage-full.xml` / `coverage-core.xml` 并 `upload-artifact@v4`（保留 14 天、artifact 名不同），阈值仍来自 `.coveragerc(-core)`，制品可复核；`.gitignore` 补 `coverage*.xml`。
- **数字单源 `--fix` 与死配置清理**（`scripts/dev/check_doc_numbers.py`、`scripts/config/scoring.yaml`、`scripts/data/helpers.py`）：`--fix` 仅回写 drift 类历史实测值（floor/exact 保持人工，幂等），本轮自动刷新 README/positioning 的 passed/collect/测试文件数；删除 `long_term_weights` 死配置并修正 helpers docstring。

### Fixed（2026-11-30 第二轮审查整改：data 层 P2 / CLI 契约第二半 / 回测口径 / 分发与门禁）
> 依据：`docs/code-review-2026-11-30.md` §13.5 遗留清单。全量 `pytest tests/` → **4047 passed / 19 skipped**，12 项门禁（含新增文档校验）+ 三层 mypy + black/ruff 全绿。
**data 层正确性（4 项）**
- **指数代码归一化**（P1-3）：`Quote.code` 语义改为**请求侧身份**，fetcher 回包 code 仅校验/留痕；腾讯批量行情按"裸码→请求归一化码"回填。`quote.py sh000001` 不再返回 `sz000001`、`sz399001` 补齐前缀；新增 16 项测试。
- **多标的行情血缘**（P1-4）：`data_quality.envelope_rows` 新增 `codes/requested_count`，按标的取降级链并统计 `missing_codes/missing_rows`；`quote.py --json-envelope` 不再把缺失标的的链贴到成功行。
- **时区口径统一北京时间**（P2-6）：`is_trading_day` / `sentiment_panel` / `zt_pool` / `market_snapshot` / `_now_iso` / `checked_at` 统一 `dev.clock.market_now()`；UTC 周五 16:30（=北京周六）不再误判交易日。
- **收盘后盘中价 staleness**（P2-3/P1-9）：`data_quality.envelope` 新增 `intraday_after_close`，收盘后仍读到当日 <15:00 的缓存盘价 → quote 域 degraded、`conclusions_allowed=False`；缓存命中 `data_time` 恒为数据自身 `fetch_time`。
**CLI 契约第二半（P1-1/P1-15 + 免责）**
- **失败/无数据统一 JSON + exit≠0**：`technical.py`、`sector.py`、`snapshots.py`（diff 缺快照）、`hot_rank.py`（缺股票池）、`chan.py`（`valid:false`）、`classifier.py`（行情/K 线不可用）、`stock.py`（核心域全失败，坏代码不再 exit 0）全部改走 `emit_error`；`partial` 仍保留 exit 0 降级信封。
- **JSON 免责统一**：`cli_base.attach_disclaimer` 接入 stock/technical/sector/screener/chan/classifier 的 `-j` 顶层；`stock.py --brief` 文本补免责；`portfolio-web` / `portfolio-natural` SKILL 补免责声明与持仓数据边界。`backtest` disclaimer 未接（遗留，见 §14.5）。
- 新增 `test_cli_contract_remainder.py`（18 项）；classifier 旧测试 mock 补有效 K 线。
**回测/策略正确性（4 项）**
- **PE 未知不再当亏损股**（P1-5）：`_build_hist_quote` 保持 `pe=None`；`valuation_score` 对未知 PE 返回中性 50（仅真实亏损 `eps<0` 走亏损分支）；实测累计期 `parts.valuation` 5→50。
- **OOS 90 天 TTL 写侧收口**（P1-6）：`multi_stock_backtest` 写侧采集池 `validated_at` 传入 `evaluate_multi_pool`；旧格式顶层时间迁移到池明细，旧池/缺时间戳池不再落盘 `oos_verified`。
- **walk-forward 改日期轴**（P1-3）：窗口偏移翻译为真实日期，`SimContext` 按每票日期 `bisect` 映射，异构历史长度股票池 IS/OOS 日期一致不重叠，消除边界泄漏。
- **多票尾根不一致不再整批失败**（P1-4）：`_align_pool_dates` 按公共末日对齐/剔除离群并披露，评估改池级日期网格，`min_stocks`/`effective_universe_size` 用可评估数。
- 新增 `test_backtest_round2.py`（14 项），3 处编码旧 bug 的测试按新语义精确化。
**工程/分发/门禁**
- **死代码清理**：删除 `business/long_term.py`（510 行）与 `strategies/factors/valuation_ext.py`（176 行）及专属测试（全仓引用确认后）。
- **npm 分发修复**（P1-23）：`install-plugin.js` postinstall 幂等生成 `.dsh/skills`（软链优先、失败降级副本、不阻断安装）；`package.json` 白名单 `scripts/dev/experts_cli.py` + `multi_fetch.py`；契约测试改为**真实 tarball + 生成逻辑**校验（负向可复现，替换原有"只查 package.json 文本"假绿）。
- **`.gitignore`**：补 `data/macro_history.csv` 与 `scripts/data/macro_history.csv`。
- **门禁对齐**：pre-commit 新增 `lint_silent_excepts --strict`、`gen_changelog --check`、`check-docs-links`、`check-doc-numbers`；`sync_ci_precommit.py` 升级为 **CI ↔ pre-commit ↔ release 三入口一致性**校验；release validate 补齐 11 条 CI 漂移门禁。
- **新增文档门禁**：`scripts/dev/check_docs_links.py`（INDEX 136 条相对链接，`--check` 断链即红）与 `scripts/dev/check_doc_numbers.py`（fetcher/测试/文档数单源，exact/floor/drift 三类规则，含 29 条声明对账）。
- **portfolio_web 安全**（B-1/B-2）：token 在 stderr 请求日志与 stdout URL 中脱敏；响应补 CSP / X-Frame-Options / X-Content-Type-Options / Referrer-Policy 四个安全头。

### Fixed（2026-11-30 深度审查整改：4 个 P0 + 主路径假警报 + CLI 契约）
> 依据：`docs/code-review-2026-11-30.md`（4 P0 / 24 P1）与 `docs/functional-review-2026-11-30.md`（7 角色）。本轮先收口 P0 与用户主路径 P1；全量 `pytest tests/ -q` → **3949 passed / 17 skipped**，12 项 CI 门禁 + 三层 mypy + black/ruff 全绿。
**P0 收口（4 项）**
- **`/stock` 评分静默失真**（`scripts/stock.py`、`scripts/common/__init__.py`、`scripts/technical/scoring.py`、`scripts/business/stock_analysis.py`）：按文档命令 `python3 scripts/stock.py sh600519` 运行时 `sys.path[0]` 只有 `scripts/`，顶层 `experts/` 不可导入 → 市场环境判定恒回退"震荡"、评分静默偏移（实测 37.2 偏空 vs 41.4 中性）且 `data_quality=ok`。现由 `common` 集中注入项目根（一处覆盖所有入口）+ `stock.py` 显式补充；`detect_market_environment` 导入失败显式回传 `degraded=["market_detector_import"]`，业务层写入 `data_warnings`/score 标记；新增子进程级回归（不设 `PYTHONPATH`）。修复后两种调用方式评分一致、stderr 无 `ModuleNotFoundError`。
- **`/stock debate` 空数据打分**（`scripts/dev/experts_cli.py`）：子进程硬编码 `"python3"`（macOS 默认 3.9）导致 quote/finance 子进程全失败后仍由 6/8 专家在空数据上打分、`exit 0`、stderr 为空。现全部改用 `sys.executable`；新增核心域守卫：全失败 → 8/8 专家弃权、`composite_score=None`、stderr 明确报错；部分失败保留打分但输出 `data_quality.status=partial`；`debate` 全失败不投票、不落库。新增 6 项回归。
- **缠论笔序列非法**（`scripts/chan/bi.py`）：原"相邻分型滑窗 + 间隔不足就跳过"会在错位分型上续配，250 根实测 41 笔中 14 对同向、21 对首尾不相接，且 `valid:true` 进入评分与买卖信号。重写为标准链式构建（同型更极端则延伸并同步上一笔端点、异型且 `idx` 差 ≥2 才收盘），实测 34 笔、同向/不连续均归零；中枢/线段/背驰/买卖点随合法序列重算；新增 12 项不变量性质测试（交替、首尾相接、间隔、方向端点一致）。SKILL 与 `chan/__init__.py` 同步口径说明。
- **复权口径契约失守**（`scripts/data/__init__.py`、`scripts/fetchers/kline/tencent_kline.py`、`scripts/common/exceptions/__init__.py`）：显式 `adjust="qfq"` 在前复权源不可用时可静默返回 `adjust="none"`（仅 debug 日志）；腾讯 K 线硬编码 `web.ifzq.gtimg.cn` 已被 WAF 恒 501。现 `get_kline` 在口径不一致时打 WARNING（不再 debug）、禁止写错口径缓存，新增 `strict_adjust=True` 抛 `KlineAdjustMismatchError` 供强口径调用方接管；缓存命中改为"口径必须相等"；腾讯 K 线改 host 兜底（`ifzq.gtimg.cn` 优先）；akshare（`adjust="qfq"`）/baostock（`adjustflag="2"`）标注 qfq 口径自证。新增 10 项回归。
**持仓主路径（5 项，`scripts/portfolio/*`）**
- **破位语义拆分**：成本 -5% 规则只称"浮亏超成本纪律线"（技术面未确认失守），只有 `technical.py features.breakdown` 才称"技术破位"；`--full` 拆两段表格；与 `skills/portfolio/SKILL.md:260` 权威口径一致。
- **缺 `total_assets` 假回撤**：报告侧与写侧均禁用回撤熔断（`drawdown=None` + 明确告警），不再出现 260% 假回撤/"建议暂停加仓"；连亏/冷却期不受影响。
- **集中度自适应**：top3 仅 N≥4、top5 仅 N≥6 时检查，结构性噪音消失；结论文本只统计集中度类告警（不再把保护告警计入）；摘要按严重度排序（保护 > 回撤降级 > 破位 > 成本线 > 停牌 > 单票 > 行业 > topN）。
- **自选股行情**：`_fetch_live_quotes_or_none` 并入 watchlist 代码，自选表不再恒 `0.0 / -100% / 可能停牌`。
- **停牌/无报价状态**：持仓行新增 `quote_ok/is_suspended`，显示"⏸ 停牌/无报价"，不再显示 🟢 健康；`pnl` 保持 None。
**监控与 CLI 机器契约（P1-1/2/21/22、P1-15）**
- **`monitor.py` 新增 `--probe` 真实探活**（quote/kline/finance 各打一次真实取数，输出可用性/耗时/数据源/错误）；`--sources` 明确标注"配置状态、不探活"；`skills/_shared/references/guardrails.md` 的排查指引同步改为 `--probe`——修复"数据源全挂时 monitor 仍全绿"。
- **聚合型 CLI 失败契约**：`screener`（空结果）、`announcements`、`chip`、`chip_dist`、`industry_beta`（beta=None）、`backtest --all/--walk-forward/--optimize`（无有效结果）在 `-j` 下统一输出 `{"error","error_code"}` + `exit 1`；`events` 区分"取数失败/标的无效"与"确实无事件"（无效代码 → `exit 1` JSON error，不再输出"近 30 日无重大事件"）。
- **`-j` stdout 纯 JSON**：`factor_ic`、`multi_stock_backtest`、`backtest -j --benchmark` 的进度/正文改 stderr。
- **`technical.py` K 线域质量透出**：`data_quality` 不再用实时行情价伪造 K 线域，改按 K 线自身的 source/adjust/陈旧度判级；`meta` 新增 `kline_source/kline_adjust/kline_count/kline_degraded`，文本报告在 `adjust=none/unknown` 时警告"MA/MACD/缠论/回测口径可能失真"。
**文档口径（定位核验整改）**
- `docs/positioning.md`：fetcher 统一为"39 个（核心故障转移链 37）"、测试 3869 项、测试文件 247 个；`docs/product-architecture.md` 修正 37/39 归因（去掉错误的 yfinance/pytdx 说法，实际是 `akshare_quote`/`efinance_quote` 两个间接子类）。
- `README.md`：同步 fetcher 数字与行情域真实故障转移顺序；"全量 2800+ passed"→实测 3857 passed；「30 秒上手」补 Python 3.11+ 前置警告（macOS 自带 python3=3.9 会 `TypeError`）。
- `scripts/demo.sh`：修 Python 版本守卫与不可重放步骤（`stock.py quick`→`--brief`、不存在的 `market.py`→指数快照）。

### Fixed（2026-11-30 RSI 自我迭代可用性审查整改，8 项）
- **评分回测对照臂失效**（`rsi_score_backtest.py`）：`cfg_off` 直接继承 `rsi.yaml` 的新默认 `scoring.enabled=true`，导致"门槛关/开"两臂同状态、默认开启的依据不可复现。新增 `build_arms()` 两臂显式置位，两臂结果相同则报告打警告；快照缺失时给出 `--dump-bars` 生成提示。
- **证据脚本与上线检测器分叉**（`rsi_event_study.py`）：删除本地 `detect_div` 副本（缺 `bottom_context_rsi`/`top_context_rsi` 过滤与 `cooldown`），改为直接调用 `technical.rsi.detect_divergence`；导入失败即报错，禁止静默降级。新增 `--dump-bars` 固化离线快照，便于精确复跑与归档。
- **`divergence.cooldown` 是死配置**：`rsi_events` 实施事件级 cooldown（同方向确认间隔 <N 根抑制），与证据脚本共用同一参数。
- **失真判定板限二次打折**（`rsi.py::_board_limit_ratio`）：9.5×0.95=9.03% 会把 **+9.1% 非涨停**误判连板（与 astock.py v1.28.0 修过的同类 bug 重复）。统一为 9.8/19.8/29.8、ST 4.8，判定处不再乘 0.95。
- **`distortion.extreme` 语义**：由 AND 改回设计 §5.1 的 OR（连续同向板 **或** RSI 触 100/0）。
- **失真/质量字段只写不读**（`signals.py`）：`distortion.persistent` 时抑制超卖买入候选并追加风险警示，`quality.degraded=raw_adjust` 时追加可信度警示；结构化字段新增 `rsi_oversold_suppressed/rsi_distortion_persistent/rsi_distortion_extreme/rsi_quality_degraded`；报告新增"连续涨停/跌停 N 根"失真行。
- **评分门槛顺序**（`scoring.py::_score_rsi`）：极端阈值"归中性"不再覆盖低波/强势归零（低波 + RSI<20 由 7 分改为 0 分），极端区不再叠加背离/趋势回调 bonus。
- **D8 未实现**：`technical.pipeline` 在 RSI 回退 50 时输出 `rsi_ok:false`（区分“中性”与“缺失”）。
- **配置装饰项清理**（`config/rsi.py`/`rsi.yaml`）：移除无读取方的 `divergence.use_top_as_sell`、`volatility.disable_oversold_reversal_below`、`multi_period`、`extreme`、`quality.min_bars`，固定策略改为注释说明。
- **防公式漂移**：新增 `tests/fixtures/rsi_golden.json`（§8.2）与 `tests/unit/test_rsi_fixes.py`（24 项回归），设计文档新增 §13.6 整改记录并修正 §12/§13.3 的矛盾表述，`methodology.md` 补 Wilder 口径与预热说明。

### Fixed（2026-11-30 补充：提醒预热与证据基线）
- **停牌/缺失交易日标记**（`technical/rsi.py::_quality`）：新增 `gap_days/max_gap_days/suspended`，基于 `data/a_share_holidays.json` 交易日历统计；`max_gap_days≥2` 记 `suspension_gap`；`report.py` 渲染警示、`signals.py` 追加"复牌跳空"提示。未覆盖年份保守跳过，避免长假误判。
- **`scripts/rsi_alert.py` 预热期噪音**：默认过滤确认日 < `warmup_warn_bars`（120）的 RSI 事件（这些事件质量标记必为 `warmup_insufficient`），新增 `--include-warmup` 保留历史；JSON 输出新增 `warmup/filtered_warmup` 字段。
- **证据基线对齐**（`docs/design/rsi-scheme-design.md` §8.5/§13.6）：改用可复跑快照 `reports/rsi-bars-2026-11-30.json`（34 标的 ×800 根，sha256 `0d3218…e752`）重跑；底背离 @10 日 +9.5pp/q=0.121、趋势回调 @20 日 +8.6pp/q=0.161，主假设均未过 BH-FDR；评分门槛 fixed-arm 三组均劣化、相关 0.9646–0.9759 → 维持 opt-in 默认关闭。
- **北交所实测**：`bj920002` 608 根 qfq、板限 29.8、+20%×2 不判连板 / +30%×2 判连板，北交所失真口径正常。

### Added（2026-11-30 补充：RSI 评分门槛分项消融）
- `scripts/rsi_gate_ablation.py`：把评分门槛拆为 low_vol/strong_env/downtrend/divergence/trend_pullback 五项，在 800 根快照上做 fixed-arm T+1 消融；hold5/hold10 均无单项满足“收益不降+回撤不劣化+相关>0.98”，故门槛维持 opt-in 默认关闭。
- RSI 截面 IC（T+1 10 日，108 截面）平均 +0.0146、ICIR 0.1 → 明确不注册 screener 因子、不接入 factor_ic live overlay。

### Added
- **RSI 事件与结构信号**（P1，`technical/rsi.py`）：新增 `rsi_series`（O(n)）、`rsi_events`（边沿触发、无前瞻）、底/顶背离（`_find_swing_points(confirm=True)`，确认延迟 5 根）、趋势回调（RSI14<40 & MA5>MA20）、20 日波动分层、复权/涨跌停 `quality/distortion` 标记、多周期上下文。`rsi_features(bars=..., code=...)` 只增字段。
- **信号语义按 T+1 证据收紧**（`signals.py`）：底背离/趋势回调为独立正向项；超卖改"需确认"且低波股抑制；`>70` 移出卖出列表（仅"不追高"）；顶背离不作卖出；结构化字段新增 `rsi_oversold_confirmed/rsi_bottom_divergence/rsi_top_divergence/rsi_trend_pullback/rsi_volatility_bucket`。
- **P2 评分门槛**（`scoring.py::_score_rsi`，**2026-11-30 整改后回滚为默认关闭**）：低波/强势市超卖归零、MA 空头 ×0.6、背离/趋势回调加分（合计封顶 8）、极端阈值归中性，作为 opt-in 能力保留（`rsi.scoring.enabled`）；`rsi.adaptive.enabled` 提供分位自适应阈值 opt-in。
- **P3 监控闭环**：新增 `scripts/monitor/rsi_alerts.py`（事件→提醒文案→`NotificationManager.send`）；快照行新增 `rsi/rsi_zone`；`experts_cli.kline_features` 新增 `rsi_zone/rsi_divergence/rsi_trend_pullback/rsi_volatility_bucket/rsi_quality` 证据链。
- **P3 提醒生产入口**（`scripts/rsi_alert.py`）：RSI 边沿事件 dry-run 查看 / `--send` 推送 / `-j` JSON；已加入 `commands.json`、`script-catalog.md` 与 `.claude/settings.json` 权限。
- **T+1 事件研究脚本**：新增 `scripts/rsi_event_study.py`（离线/联网、T+1 与 t 收盘对照、环境分层、BH-FDR、成本、JSON 明细），已加入 `commands.json` 与 `script-catalog.md`。
- **technical**: RSI 评分门槛经 T+1 回测默认开启（⚠️ 同日整改后已回滚为默认关闭，见本节 Fixed）
- **technical**: RSI P2 验证与背离合计封顶
- **technical**: RSI P0-P3 口径收敛与事件闭环
- **data**: 数据获取风控分级与数据源五维评分
- **data**: 新增铝价氧化铝价差数据并接入周期分析
- **scripts**: E₀ 敞口闸计算固化为带口径函数
- **scripts**: 事件研究统计工具落地仓库权威实现
- **scripts**: 添加 DeepSeek Harness 技能支持
- **sched**: 注册 08:45 取数探针并补槽位归属表
- **data**: get_kline 支持 require_date，区分「数据没到」与「没有数据」
- **quote**: 美股指数接到腾讯源，us:^gspc 不再依赖 yfinance/雪球
- **sched**: 新增调度基础设施 is_trading_day 与心跳 runner（P0）
- **research**: announcements/events 接入数据完整性信封
- **scripts**: 数据完整性降级改行级计数
- **scripts**: 记录胜出数据源，首行显示真实 provider
- **backtest**: 回测结果接入数据完整性信封
- **ci**: 静默吞错 lint 全仓清零，CI 改为一律阻断
- **sector**: sector/technical 接入数据完整性信封
- **ci**: 静默吞错 lint 支持分批目录阻断并清零第一批
- **market**: quote/kline 接入数据完整性信封
- **data**: 新增板块语义扫描工具并修正 12 处归类错配
- **scripts**: 加数据完整性信封，降级时禁止仓位建议
- **data**: tag sector confidence and PE percentile caliber
- **experts**: attach an evidence chain to every debate vote
- **portfolio**: make health default output a one-screen summary
- **technical**: 新增 RSI 事件提醒 CLI 与命令目录
- **technical**: RSI 评分门槛经 T+1 回测默认开启
- **technical**: RSI 评分门槛分项消融与 IC 决策
- **scripts**: 新增 OOS 双池刷新脚本（收盘后门禁/串行/写后校验/复跑）
- **scripts**: OOS 官方刷新模式（warmup/strict-reproduce/快照指纹）
- **technical**: 新增 RSI 双池 OOS 闭环与证据门禁
- **scripts**: 静默降级跑批统计与跨进程 wire 汇总

### Changed
- **RSI 阈值单一真源**：新增 `scripts/config/rsi.yaml` + `scripts/config/rsi.py`（`get_rsi_config()`）。五处硬编码阈值全部改读配置；默认值与 v1.33.1 完全一致。设计依据：`docs/design/rsi-scheme-design.md`（Q1–Q11 已拍板）。
- **RSI 计算实现收敛**：`technical/rsi.py` 为唯一实现；`backtest/engine._calc_rsi` 改为薄封装（保留函数名/签名），**修复完全平坦序列返回 100 的行为漂移**（现返回 50）。
- **口径 docstring 更正**：Wilder 与通达信/同花顺 SMA 公式数学恒等，真实差异来自初始化/预热与 2 位小数舍入；真正会大幅分叉的是 Cutler/EMA 口径（约 15%–17% 判定相反）。
- **报告/摘要接线**：`technical.py` RSI 段新增背离/趋势回调/多周期/数据质量行；`stock_analysis` 摘要保留完整 `rsi_data`；screener 结果新增 `rsi_zone`。
- **data**: 全市场行情改腾讯批量预取，5382 只 10.2s
- **scripts**: 删除死代码 long_term/valuation_ext 并补 .gitignore

### Fixed（2026-11-27 分模块深度审查 P0 × 5 + P1 × 30）
- **分模块深度审查（2026-11-27）P0 × 5 + P1 × 30 全量修复**（报告见 `docs/code-review-2026-11-27.md`，12 模块并行审查 + 关键项二次独立复现）：
  - **P0-1 CI 门禁从未生效**：`gen_script_catalog --check`（`chan.py` 模块 docstring 排在 import 之后 → 描述生成为"（无描述）"）、`lint_silent_excepts --strict`（2 处裸 except）、`black --check`（53 文件未格式化）在干净 HEAD 上恒失败，导致其后 mypy ×3 与 48%/57% 覆盖率门禁**从未执行**。已修三处根因并补齐 mypy 层 27 处类型错误（`market_breadth` 涨跌停 Optional 收敛、`xueqiu` NOT_HANDLED 哨兵类型、`data_quality` 内部 degraded 变量重名、`health_report`/`dispatch`/`macro`/`data` 等），三层 mypy 全绿。
  - **P0-2 腾讯行情总市值/流通市值字段取反**（`common/parsers.py` 44/45 段）：A 股总股本恒 ≥ 流通股本，而本仓 87 个腾讯缓存样本中 46 个出现"总市值 < 流通市值"；修复后实测中国移动 `total_cap=22639.79 亿 / circulating_cap=941.77 亿`（修复前颠倒）。同时 bump 缓存数据格式版本 v4→v5，让修复前写入的脏市值自动失效重拉。
  - **P0-3 回撤熔断缺初始权益点**（`portfolio/guardrails.py`）：权益曲线首点是"第一笔平仓之后"，峰值被低估——初始 10 万先亏 -2 万再亏 -5 万，真实 25% 回撤被算成 6.25% 且 `triggered=False`，熔断在"开局连亏"最危险区间静默失效。新增 `build_equity_curve()` 统一构造（含 t0 初始权益），`check_protections` / `sync_breakers` 共用同一口径；顺带修浮亏金额按持仓成本折算（原按 `total_assets` 放大，持仓占一半时误报 17.98% 假熔断）。
  - **P0-4 回测风险指标为毛口径**（`backtest/engine.py::_calc_daily_returns`）：日收益序列纯按收盘价算、不含交易成本，而 `total_return` 是净口径 → 同一份报告可同时出现"年化 -99.8% + 夏普 0.26 + 最大回撤 5.66%"，且 `--optimize` 以 sharpe 为目标函数时成本完全不可见。改为按几何方式把往返成本摊入每日净收益（`Π(1+net)=Π(1+gross)×(1−cost)` 严格成立）。
  - **P0-5 CLI 机器可读契约双向失效**：5 个脚本（`cb`/`block_trade`/`ipo_calendar`/`limit_up`/`industry_beta`）失败分支"打印中文 + exit 0"且不输出 JSON；`backtest -j` 的进度行全部打在 stdout 且失败仍 exit 0。新增 `common/cli_base.emit_error()` 统一失败出口（JSON 错误对象 + 非 0 退出码），`backtest` 进度改 stderr、错误分支 exit 1，`quote`/`kline`/`finance` 空结果同样收敛为 `error_code=no_data` + exit 1。
  - **P1 数据可信度**：`fetch_time` 在缓存写入时固化（此前 fetcher 从不写、缓存命中被重置为"读取时刻"，导致 `data_quality` 的 stale 判级永不触发）；`is_trading_hours()` 改用北京时间（原按本机时区，UTC 主机盘中判非交易 → 行情 TTL 从 90s 变 900s）；`data_source.yaml` 对 flow/lhb/event/chip/cb/ipo/block_trade/limit_up 8 个域的 priority/timeout/retry/enabled 真正生效（此前 8 个 manager getter 全仓零调用方）；pytdx 不复权源标注 `adjust="none"` 并降到前复权源之后；增减持摘要改四分支（`unchanged`/`unknown` 不再被渲染成"减持"）；情绪面板炸板池失败留 `None` + `degraded_pools`（不再被算成 0 → 封板率 100%）。
  - **P1 验证与验证机制**：OOS `get_validation` 改为用 `pools` 明细重算（手写 JSON 无法再伪造 `oos_verified`）、空/缺失池指纹判 `in_sample`、池结果加 90 天时效窗；宏观门限仓位上限修正为单调不增（原 YELLOW 0.5 < ORANGE 0.6 倒挂）；`multi_pool` 判定与 `registry` 默认值双层结构保持不变。
  - **P1 组合风控**：部分减仓（`partial_reduce`）不再触发 10 天冷却/连亏熔断；`undo()` 同步回滚 `trade_log` 并重算熔断（此前只回滚 portfolio.json，"撤销误清仓"后仍被硬阻止且统计被幽灵记录污染）。
  - **P1 降级可见性**：硬过滤软警告进入入选行（`ResultRowContext.warnings`）；`stock_analysis` 透传 `FinanceMeta` 与财报时效 → `/stock` 在财务字段残缺/财报过期时 `conclusions_allowed=false`；`/stock` 的 `features` 补 `chan_theory`/`limit_analysis`/`local_patterns`（此前丢弃已算出的缠论结果，与 `/stock-technical` 评分相差 13.8 分且跨档）；KDJ 高位金叉恢复 `*0.3` 惩罚；`stock.py` 对 `score=None` 渲染降级（`--no-finance` 不再崩溃）。
  - **P1 工程化**：`setup-test` 不再在 `--check` 前跑写模式同步（否则版本漂移被静默修好而非拦住）；Release 支持"npm 已有同版本 → publish skipped 时仍创建 GitHub Release"且 validate 补版本/契约门禁；`gen_changelog --append` 按条目级去重并定位首个 `[Unreleased]` 段（清理 CHANGELOG 尾部重复旧段，新增 `--check` 唯一性门禁）；pre-commit 的 `check-allowed-tools` 自行补 fixture（干净 checkout 不再恒红）；`scheduled_task` 增加 stale-running 判定与 deadline 告警（进程被杀不再永久静默 skip）；测试侧修时间耦合用例（盘中必红）、新增 fetcher 血缘重置 fixture（根治"单独跑绿、全量跑红"的顺序耦合）。
  - **P1 契约与可观测性**：`market_breadth`/`monitor` 支持 `-j`；`strategy_performance`/`sentiment_panel` 子命令 `-j` 不再覆盖全局；`calibration_sync`/`calibration_backfill`/`perf_bench` 实现 JSON 输出（此前"接受 -j 却忽略"）。
  - 验证：全量 **3704 passed / 17 skipped**；`black --check`（549 文件）、`ruff`、`lint_silent_excepts --strict`、三层 `mypy`、`sync_version`/`sync_skill_test_versions`/`sync_skill_count`/`gen_script_catalog`（含 `--check-json`）/`validate_contracts`/`gen_changelog --check`/`sync_ci_precommit` 全部通过。
- **`stock.py` 数据完整性信封误判 K 线域缺失**（`_with_data_quality`）：`field_map` 把 K 线域映射到不存在的 `kline` 键，而业务层实际产出 `kline_count`，导致 `_present()` 恒判缺失 → `status=partial` → `score` 等结论字段被按设计清空为 `null`（即使已取到 240 根 K 线）。映射改为 `kline_count` 后恢复正常：实测 CLI `status=ok`、`conclusions_allowed=true`、综合评分 45.2；补 4 项回归测试锁定"有值保留评分 / 真缺 K 线仍清空评分"，全量单测 2803 passed。

### Docs
- **投资专家视角**（methodology.md / docs/strategy-validation.md / docs/positioning.md / experts/*.md）：用 `data/strategy_oos_validation.json` 真实数据替换过期的 OOS 数字与虚构 `oos_verified` 示例，明确"全部 in_sample、外样本双池全负、非收益承诺"；补齐宇宙指纹校验、双池运行入口与多池联合判定闸门；新增「证据等级与偏差防护」章节（回测过拟合 / 幸存者偏差 / 样本量不足 / 选择性披露）；修复不存在的 `experts/yaml/industry_thresholds.yaml` 与失效案例报告链接；纠正 debate 长线 5 / 短线 3 人数、legacy 子分机制口径与「五层框架含第 6 层」结构矛盾。
- **用户专家视角**（README.md / docs/quick-start.md / docs/user-guide.md / docs/tutorials/ / docs/src/*.md）：README 首屏补齐「适不适合我」判定；5 分钟上手改用实跑真实输出并清除占位符；数据源挂 / 网络断 / 代码错三类错误统一为「症状 / 根因 / 下一步」+ `init_pool.py --default` 兜底；含买卖 / 仓位结论处补齐风险提示；12 个 gitbook skill 页从存根改造为可独立决策的介绍页；纠正 user-guide 中端点定义位置与过期测试数字 / 版本示例。
- **产品专家视角**（docs/product-architecture.md / docs/INDEX.md / docs/persona.md / docs/developer-guide.md / docs/api-reference.md / docs/scheduling.md / docs/code-review-2026-11-21.md）：架构事实核对（fetcher 双口径 37 对外 / 39 实测、CircuitBreaker 定义位置、11 数据域）；表格拆至 ≤5 列、决策流程改 mermaid；INDEX 文档数 41→81、版本与维护责任对齐；新增「添加新策略」「添加新专家」扩展路径；删除不存在的 `@silent_fallback` 装饰器示例，补齐 screener / stock CLI 与 OOS JSON 契约。
- **交叉口径收尾**（lead）：README 速查表「16 份专家圆桌」→「8 位活跃专家圆桌」、footer 日期对齐 CHANGELOG；CLAUDE.md「跨 7 数据域」纠正为 11；positioning.md 版本行 v1.33.0→v1.33.1 并标注修订日期；fetcher 数量差异采用「对外 37 / 源码实测 39」双口径并在架构文档承担核对责任。
- 验证：定位一致性测试 22 passed；版本同步门禁一致；326 条相对链接 0 失效；全量测试 3371 passed / 13 skipped（与基线一致，基线 2 项网络依赖用例为偶发波动）。
- 新增分模块深度审查报告与修复记录
- 新增免费数据工具调研与落地方案
- 深度优化投资用户产品三专家视角项目文档
- 记录整体代码审查与修复
- **skills**: 写清 data_quality 与 degraded_fields 的关系
- **readme**: lead with the daily portfolio and market entries
- **stock**: add a dedicated quick-mode report template
- **positioning**: establish single source of truth and drop unverified claims
- **technical**: 补北交所与停牌样本实测结论
- 记录第二轮审查整改与最终验证口径
- 同步 2026-11-30 审查修复记录与定位数字
- 新增 2026-11-30 深度审查与多角色功能审查报告
- 记录第三轮整改（缺失语义/收盘穿透/尾根对齐/覆盖率制品）
- 记录第四轮整改（因子缺失语义/收盘后 require_date/数字日期/npm 链路）
- 记录第五轮整改（Quote 缺失消费端/require_date 收口/OOS 重算）
- 记录第六轮整改（require_date 收盘穿透/信封与 eval_end_date/收盘后 OOS）
- 记录第七轮整改（OOS 脚本化/not_ready 语义/覆盖率趋势基线）
- 记录第八轮整改（OOS 首跑与回滚/CI-only 门禁/halted 契约）
- 记录第九轮整改（OOS 稳定性/契约测试容错/契约决策备忘）
- 新增待确认的机器契约决策备忘（screener 形状/空结果/screen 信封）
- 记录静默降级统计与 MIT License 变更
- 切换 MIT License 并新增许可证一致性门禁
- 记录第十轮（OOS official 刷新落地/财务预热/baostock 契约/npm 实测）

### Testing
- 新增 `tests/unit/test_rsi_alert_warmup.py`（4 项）：预热期过滤边界、默认过滤/`include_warmup` 行为；RSI 相关测试 66 项通过。
- 最新代码全量：3164 unit + 671 integration/contracts/e2e passed。
- 新增 `tests/unit/test_rsi_config.py`（12 项）与 `tests/unit/test_rsi_p1.py`（23 项）：默认值/一致性/事件无前瞻/背离/趋势回调/波动/失真/质量/P2 门槛/信号语义/报告/提醒/自适应阈值。
- T+1 复跑：底背离 10 日 +11.7pp（q=0.087）、趋势回调 20 日 +17.0pp（q=0.042）；超卖/多周期/超买/顶背离均不升级为独立买卖信号（`reports/rsi-t1-study-2026-11-29.md`）。
- P2 补充验证（`scripts/rsi_p2_validation.py`）：MACD 同向背离重叠 22.4%（<60%）；底背离高波组 10 日胜率仅 48%（低/中波 ~68%）；自适应阈值信号重叠 0–69%、不稳定（保持关闭）；评分门槛截面相关性 0.9957（>0.98）。
- 评分门槛 T+1 回测（`scripts/rsi_score_backtest.py`）：10 日/5 只 17.5%→35.5%、最大回撤 −24.8%→−17.1%；20 日/5 只 35.6%→58.7%；10 日/10 只 27.7%→29.9%；选股重叠 86.7–89.3%、评分相关 0.980–0.984 → `rsi.scoring.enabled` 默认 true。（⚠️ 2026-11-30 整改：该"关"臂实际未关闭、数字不可复现；修复后复跑为劣化，已回滚默认 false，见上文 Fixed）
- RSI 截面 IC（T+1 10 日）：76 个截面平均 IC +0.0262、ICIR 0.1、H1/H2≈0 → 原值非强横截面因子，暂不接入 factor_ic live overlay。
- **MACD/RSI 背离合计封顶**：MACD 已给底背离加分时，RSI 侧不重复加分（`_score_rsi(macd_bottom_divergence=...)`）。
- 全量回归：**2900 unit + 332 integration + 271 contracts + 63 e2e passed**；`ruff`、`black --check`（新增/RSI 相关文件；`backtest/engine.py` 既存格式差异除外）、`lint_silent_excepts --strict`、`gen_script_catalog --check`、`sync_version --check` 通过。
- **monitor**: back_to_80字段用null不用0，对齐权威账本
- **monitor**: 账本重建流程封装回归测试
- **monitor**: 持仓闸门账户级恒等校验回归测试
- **monitor**: 盘前价格基准日假红回归测试
- **portfolio**: 健康报告用例隔离 scripts/data，删除空断言分支
- **data**: 全市场池主板归属用例改为纯打桩并锁定主板合计
- block outbound network in unit tests
- **screener**: stub the event factor so unit tests stay offline
- use relative dates and deterministic portfolio fixtures
- **ci**: 加固筹码网络测试与冒烟脚本环境探测
- **ci**: 网络型 CLI 契约用例增加可审计的环境容错重试

### Fixed
- **scripts**: 修复 rebase 后暴露的 mypy 类型错误
- **scripts**: 补 verify_sector_names 吞错日志与 import 顺序
- **ci**: 恢复 CI 门禁与发版链路的真实拦截力
- **business**: 收口 OOS 验证、宏观门限与降级可见性
- **scripts**: 统一 CLI 机器可读契约（失败出 JSON + 非 0 退出）
- **portfolio**: 修正回撤熔断权益口径与回测净收益口径
- **data**: 修正腾讯市值字段取反与数据时间链语义
- **scripts**: 清理 dev 脚本裸 except 使 strict lint 归零
- **scripts**: 修复个股分析 K 线域误判缺失清空评分
- **ci**: 执行口径测试改 fixture 注入消除账本漂移
- **sleeve**: E₀ 回归基准三腿 0.7621 → 两腿 0.4379
- **ci**: 修复外部 monitor 测试缺依赖导致的 CI 失败
- **scripts**: β 输出强制带算法与数据源标识
- **market**: 宽度降级时涨跌停字段改 null 不填 0
- **macro**: CBOE VIX 脏报文整字段丢弃并标 dirty
- **macro**: VIX 改用真实报价时间并加数据新鲜度断言
- **scripts**: 修复CLI契约与技术分析误报
- **portfolio**: 修复风控接线与输入校验
- **backtest**: 修正回测口径与样本外验证
- **data**: 修复复权口径与数据层静默错误
- **ci**: 修复覆盖率与发布门禁假绿
- **data**: DataNotReadyError 补 details.attempts 字段对齐规格
- **portfolio**: 单只缺报价也标注"当日可能无法成交"
- **portfolio**: 自选股按目标区间判定状态，未持仓不再报"已破止损"
- **sched**: 节假日表整年缺失告警，--no-cache 真正生效
- **scripts**: 静默降级日志按同因去重，可选依赖缺失降为 debug
- **market**: 美债10Y 与 VIX 接入东财/CBOE 官方源
- **market**: 美元指数与 VIX 补可用兜底源
- **market**: 宏观指标加新浪外盘兜底，覆盖黄金/原油/离岸人民币
- **scripts**: 显式降级域与整域缺失冲突时只算 missing
- **scripts**: 信封支持显式降级域，screener 按报价缺失判级
- **data**: 未知板块名报错退出，删除四条无池子的死规则
- **data**: 按研判抽查结论修正 7 处语义错配并补 7 条近似归属
- **data**: is_st 补退市判定并剔除池内 ST/退市标的
- **data**: 语义工具补双口径计数、豁免理由字段与审计复现入口
- **data**: 重建板块池电力/光伏/新能源三块并补齐映射表
- **data**: 修复全市场池主板股被静默丢弃
- **data**: lhb 直接运行时 scripts/data 遮蔽 stdlib types
- **portfolio**: 回撤熔断改用权益口径消除假熔断
- **market**: treat zero-zero breadth as a total failure
- **experts**: guard breadth None in build_stock_data
- **technical**: 修复 RSI 证据链与失真判定并回滚评分门槛
- **technical**: 修复 RSI 失真抑制与背离证据链
- **scripts**: 兼容 akshare 接口改名避免数据源失效
- **technical**: RSI 提醒过滤预热期并对齐证据基线
- **technical**: RSI 标记停牌缺口并警示复牌跳空
- **backtest**: walk-forward 日期轴保留 engine.get_kline 取数入口
- **ci**: 三入口门禁对齐 + 文档链接/数字单源校验
- **ci**: npm 分发补 .dsh/skills 与 debate 依赖，契约测试防假绿
- **portfolio**: web token 脱敏与安全响应头
- **backtest**: PE 未知中性化/OOS 写侧 TTL/walk-forward 日期轴/尾根对齐
- **scripts**: CLI 失败契约第二半收口并统一 JSON 免责
- **data**: 指数身份/多标的血缘/北京时区/收盘后陈旧价四项收口
- **scripts**: demo.sh 修复不可重放步骤并加 Python 版本守卫
- **scripts**: 聚合型 CLI 失败契约 + events 假绿 + monitor 真实探活
- **portfolio**: 破位语义/假回撤/集中度/自选/停牌五项收口
- **technical**: K 线质量按事实判级并在文本/JSON 透出
- **data**: 复权口径契约显式化 + 腾讯 K 线 host 兜底
- **experts**: debate 子进程改 sys.executable 且空数据全弃权
- **stock**: 入口注入项目根，修复 /stock 评分静默失真
- **technical**: 缠论笔改标准链式构建，修复同向/不连续
- **ci**: 覆盖率 XML 基线制品 + 数字单源 --fix + 死配置清理
- **backtest**: 尾根对齐改多数末根 + 数据不足窗口披露 + JSON 免责
- **data**: amount/估值字段缺失语义 + 收盘后旧盘中日K穿透
- **ci**: 数字 --fix 自动维护日期 + npm 安装链路离线契约
- **scripts**: 收盘后跑批接线 require_date，半根 bar 不再静默当收盘
- **data**: 因子缺失语义收口（amihud_missing/Quote.missing_fields）
- **data**: 两池 OOS 按新口径重算并同步定位/验证证据
- **backtest**: walk-forward 日期轴接 require_date + 引擎告警真实重试次数
- **scripts**: Quote 缺失字段剩余消费端 + 市值缺失文案 + 重试预算
- **data**: 收盘后两池 OOS 重跑，末根统一 2026-12-01 收盘 bar
- **scripts**: ScreeningService 可选信封 + walk-forward eval_end_date 入口
- **data**: require_date 强制穿透收盘后防抖，杜绝盘中半根当收盘 bar
- **ci**: eval_end_date 别名 + 覆盖率趋势基线门禁
- **scripts**: not_ready 区分 stale（未刷新）与 invalid（长期停牌/无效）
- **data**: 用 oos_refresh 脚本正式重跑两池 OOS 并同步文档
- **ci**: CI-only 门禁白名单与登记完整性校验
- **scripts**: 宏观 RED 暂停选股的 JSON 契约（halted_by_risk + exit 2）
- **backtest**: walk-forward 日期轴 not_ready 区分 stale/invalid
- **scripts**: oos_refresh 增加失败路径快照回滚（防半套 OOS JSON 落盘）
- **scripts**: 回测失败结果不得落盘 OOS JSON
- **fetchers**: baostock login/logout 打印重定向到 stderr
- **data**: 收盘后 official 刷新 OOS 并纳入财务预热

### CI/CD
- 覆盖率门禁收敛到单一真相并启用夜间网络冒烟
- **install**: provision deps before the install smoke gate
- **install**: add offline install smoke gate

### Maintenance
- black 格式化合并后的新增文件
- 全仓 black 格式化 + 忽略知识图谱产物
- **ci**: 忽略分析 skill 生成的 reports 报告产物
- **test**: 修正歧义变量名l以满足ruff E741
- **data**: 因子 IC 移出 tracked 并加不可用守卫
- **scripts**: rebase 后重新生成 commands.json（合入远端 RSI 脚本）
- **ci**: 修复并行提交遗留的 black/ruff 违约

### Other
- merge: fixture 化执行口径测试 + E0 两腿基准
- merge: 同步主干 CHANGELOG 自动更新
- merge: 合入 β 算法数据源标识守卫
- merge: 合并远程 CHANGELOG 自动更新
- merge: 合并 origin/feat/sched-runner
- merge: 合并 origin/feat/kline-require-date
- merge: 合并 origin/feat/us-index-tencent
- merge: 合并 origin/fix/health-tests（内容已随 release 集成）
- Merge remote-tracking branch 'gh/fix/log-dedupe' into rel2
- Merge remote-tracking branch 'gh/chore/factor-ic-untracked' into rel2
- Merge remote-tracking branch 'gh/fix/sector-semantics' into rel2
- Merge remote-tracking branch 'gh/fix/macro-extra-sources' into rel2
- Merge remote-tracking branch 'gh/fix/macro-sina-fallback' into rel2
- Merge remote-tracking branch 'gh/ci/coverage-gates' into rel2
- Merge remote-tracking branch 'gh/feat/p0-4c-strict-batching' into rel2
- Merge remote-tracking branch 'gh/feat/p0-4a-data-quality' into rel2
- Merge branch 'feat/p0-4a-data-quality' into feat/p0-4c-strict-batching
- v1.33.0 — positioning convergence and reviewable evidence
- Merge CI auto CHANGELOG update (d12f65b)

## [1.33.1] - 2026-11-09（市场宽度 0/0 视同整体失败：禁止用哨兵 0.5 冒充真实宽度）

### Fixed

- **宽度 0/0 被当成真实宽度**（`market_breadth.get_market_breadth()` + `market_anchor._fetch_breadth()`）：上游涨跌家数字段失效时（东财 `ulist.np` 仍返回 `rc=0`，但 `f104/f105` 恒为 0 —— 2026-11-06 实测），宽度被算出 `up_ratio=0.5` 哨兵 → `market_anchor` 得到 `advance_ratio=0.5` → `regime` 恒判"震荡"、`regime_confidence=high`、`emotion_phase="震荡(宽度)"`，而当日实为普跌（板块家数聚合上涨占比 13.8%）。这与 v1.31.0 修过的"降级当零值"同族，属第 4 次复发（此前只堵了 `None` 路径）。修复：0/0 与 `None` 同语义处理——宽度字段置 `None`、`_degraded=True`，anchor 侧返回 `None` 走 MA20+量比退化判定并把 `regime_confidence` 强制降为 `low`
- **`get_market_state` 宽度可用性判定**（`scripts/market_breadth.py`）：宽度是否可用改由"涨跌家数非 0/0 且 `up_ratio` 非 None"决定，不再只看 `_degraded` 标记；0/0 + 哨兵 0.5 不再被定性成"震荡(宽度)"，而是"宽度不可用"（置信度低），禁止输出普跌/普涨方向性结论
- **payload 透出宽度缺失原因**：`market_anchor` 新增 `breadth_degraded_reason`（如"涨跌家数字段不可用（接口返回 0/0）"），markdown 渲染同步提示"regime 走 MA20/量比退化判定"，报告层无需再从 `breadth` 是否为 null 反推

### Changed

- **`skills/market/SKILL.md` 降级口径**：宽度降级判别补充第二类触发场景（字段失效的 0/0 = 整体失败），并明确禁止把 0.5 哨兵当"市场分化/震荡"的证据；替代证据仍为 `sector_summary.py` 板块 `up_count/down_count` 聚合

### Testing

- **`tests/unit/test_market_breadth_degraded.py` 新增 `TestZeroZeroWidthUnavailable`（8 项）**：锁住 0/0 → 宽度不可用（不是 0、不是 0.5）、`get_market_state` 不得定性普跌/普涨、anchor `_fetch_breadth` 返回 `None`、`emotion_phase` 为 `None`，以及真实家数主路径回归
- 全量 2202 unit + 211 contracts + 329 integration + 62 e2e + 21 dispatch = **2825 passed**

---

## [1.33.0] - 2026-11-08（项目定位收敛与可复核性加固：单一事实源 + 单屏摘要 + 报告分级 + 证据链 + 口径标签 + 零安装门禁）

### Changed（定位与用户面）

- **定位单一事实源**：新增 `docs/positioning.md`（一句话定位 / 品类 / ICP / 楔子 / 护城河 / 反定位 / 成功指标 / 依据），明确"不做选股收益承诺"——依据是策略外样本全部未达标（balanced -6.67%~-18.32%，胜率 21.4%~35.7%，保持 `in_sample`）
- **撤掉与证据冲突的表述**：产品架构删"AI 驱动的多因子选股，减少主观判断"、"零门槛/无需编程"改为"零编程，需终端环境"；"16 人专家圆桌"改为"8 位活跃专家圆桌（5 长线 + 3 短线）"
- **README / 安装提示主线换位**：首屏与 `install.sh` 的三步上手改为 `/portfolio health`（每日体检）+ `/market quick`（复盘），`/screener` 降为进阶场景
- **防漂移测试**：`tests/unit/test_positioning_consistency.py` 锁住禁用表述、活跃专家数、OOS 证据段落与首屏口径

### Added（可复核性）

- **`/portfolio health` 默认单屏摘要**：新增 `health_summary_markdown()`（≤40 行，仅"结论 / 需要处理（≤3）/ 下一步"），全量模板保留在 `--full`；`health_report_markdown()` 契约未动
- **quick 报告模板分级**：新增 `skills/stock/reports/quick-template.md`（单屏研判 + ≤4 条依据 + 最大风险 + 护栏），不再靠散文约束借用 full 模板
- **专家票证据链**：`format_debate_output` 新增"🔍 证据链"段——每票列出贡献最大的维度分，整轮列出数据源（行情/财务）、宽度降级标记与评分时间；缺 provenance 时显式写"数据源未标注"
- **零安装冒烟门禁**：`scripts/dev/check_install_smoke.py`（隔离 HOME → install.sh → 12×2 软链校验 → 离线首输出 → ≤300s），接入 CI `integration` job；测试只锁解析与软链判定逻辑，不引外网
- **板块归属置信度**：`build_stock_sector_compare` 新增 `sector_confidence`（high/medium/low），名称模糊匹配或归属未知时在 verdict 标注"板块归属低置信，结论请降权"
- **PE 分位口径标签**：`technical.py` 输出 `pe_percentile_caliber=industry_relative`，`experts_cli` 输出 `quote_api`/`unavailable`——两套口径不得互相印证，`guardrails.md` §6.1 固化

### Fixed

- **弃权票渲染崩溃**：`format_debate_output` 在 `score=None`（abstain）时仍调用阈值映射 → `TypeError`；改为显示"弃权"并跳过映射

---

## [1.32.0] - 2026-11-03（全 skill 逐个审查优化：P0 示例持仓污染 + refresh_pool 崩溃 + 硬阻止接线 + 排雷数据源 + schema 向现实收 + OOS 指纹）

### Fixed（P0/P1 代码缺陷）

- **portfolio 示例持仓污染真实数据文件**（P0）：`portfolio.json` 不存在时回退示例数据仅应展示，`atomic_update` 却把示例持仓直接写回真实文件——新装用户首条 `add_position` 会把 5 只示例股 + 3 只示例自选落进实盘；`_push_oplog` 的 undo 快照同病。写路径双守卫（示例回退 + 目标缺失 → 空仓起步），6 个不变量测试锁定
- **refresh_pool.py 自 v1.22.1 起任何调用崩溃**：6e399c3 换 `create_parser` 时误删 `main()` 仍消费的 6 个参数注册（`--top/--sort/--dry-run/--diff/--default/--full-market`），实测 `AttributeError: full_market`；恢复注册 + 再生脚本目录/命令契约 + CLI 回归测试
- **保护机制硬阻止接线**：`is_trading_allowed()` 自 v1.25 面世即孤儿（熔断状态落盘但拦不住任何加仓），现接入 `crud.add_position`（`force=True` 知情越过、guardrails 故障 fail-open 不阻塞业务）；同步补 conftest 对 trade_log/oplog 数据目录的隔离（接线暴露的旧隔离缺口）
- **market_anchor 流动性估算 100 倍**：数据层契约 `KlineBar.volume` 已按源归一化为"股"（腾讯手×100/新浪原值），代码却按"手"口径 ×100——sina 主路径成交额放大 100 倍（100 万股×10 元被算成 10 亿，真实 0.1 亿）；删除 ×100 因子，4 个 mock 测试锁口径
- **research 排雷无数据源 → 三接口实测**：商誉/净资产（akshare 东财年报表，报告期回退 3 年）、大股东质押（最新交易日快照，无记录=0 的正确排雷语义）、应收账款同比（资产负债表 8 期回溯）；`--revenue-yoy` 传入才套"应收增速 > 2×营收增速"规则（不编造 flag）；排雷 6 信号至此全部有数据支撑
- **DCF 两缺陷**：`discount_rate==0.10` 当"未指定"哨兵吞掉用户显式 10%（改为 None 哨兵）；Gordon 永续 `r==g` 除零崩溃（钳制到 r-1pt）
- **quality 缺数据反而满分**：`debt_ratio=None` 得 88.5 分 vs 健康公司 81.7（to_float(None)=0 被当最优）；缺失子维度改计中性分 + 逐键探测 None 不回退缺陷
- **stock.py --with-backtest 回测失败伪装成胜率 0%**：`run_backtest` 文档化失败路径 `{"error":...}` 走进 `or 0` 渲染链、`backtest_error` 分支不可达；提取 `_attach_backtest` 路由到降级展示
- **K 线过滤口径错位**：`business/stock_analysis` 用 close/volume 两字段、`technical.pipeline` 用五字段 OHLCV——存在零 open/high/low 时 RSI/MACD 与 MA/KDJ/BOLL 错位一根（v1.28 M3 注释自称同口径实则不同）；统一 `_valid_kline_bars`
- **portfolio-web Origin 白名单硬编码 8765**：`--port 9000` 下页面可开但一切写操作 403；`make_server` 按实际绑定端口重建白名单，公网绑定退位给 Bearer；补 web 层首批 pytest 级 HTTP 测试
- **brinson 归因 cost=0 除零**：零价值持仓形成 0 权重桶，加权平均收益 0/0 → ZeroDivisionError；跳过非正权重
- **sector_summary --sector 静默空结果**：先 Top-N 截断后过滤，目标板块跌出前 30 即空；改为放大窗口（500）再过滤 + filter 元信息 + 该脚本首批单测
- **quality 非经常性损益语义取反**：读不存在的 `non_recurring_gain` 且把扣非当非经常损益（扣非越高扣分越重）；改为 `归母净利润 - 扣非净利润` 从既有字段推导

### Changed（契约/口径/审计）

- **stock/technical schema 向现实收**：删除生产端从未输出的理想化 required（fundamental.rating/valuation.view/position_plan），按 `stock.py -j`（{code,name,price,score,technical,finance}）与 `technical.py -j`（{meta,score,features}）真实输出重写并互相解耦；五层语义改由消费方从现有字段推导（five-layer.md 映射表）；真实 CLI fixture 锁"契约=现实"
- **OOS 宇宙指纹**：每池记录写入 `universe_fingerprint`（排序代码 SHA1[:8]），联合判定可审计"双池是否同一宇宙"；balanced 双池重跑（default 210 只 / large 55 只，均 in_sample 如实保持）
- **sector_summary fltt=2 对齐**：仓库唯一无 fltt 的 clist 调用，按全仓库约定加 `fltt=2&invt=2` 删 `/100`（口径由代码审查验证，不再等接口实测）
- **自审计检查器假阳性根因**：`check_allowed_tools.py` 旧正则不允许反引号内空格 → 带参命令全部漏检（对 market SKILL.md 提取 0 条仍报全通过）；支持带参命令 + `python3 -c` + frontmatter 自洽校验；配套补齐 settings（sector_summary/python3 -c）与 stock/portfolio/market frontmatter 授权；该脚本首个单测
- **multi_stock_backtest 口径披露**：报告头显式写明持有窗口（默认 5 日/期 × 12 期，与 /backtest 的 12 日/期 × 5 期不可直接对照）；alpha 优先 metrics 口径
- **文本模式 OOS 警告可见**：`_validation_status` 此前仅 -j 模式存在，screener/backtest 默认输出补 in_sample 警告行
- **docs 对齐批**：portfolio 契约表（add_watch 无 note 参数、is_virtual 是 property、reduce 超量自动清仓）、portfolio-web（DELETE 405/token 鉴权/quiet_hours/webhook 不存在）、stock-help 9vs12 数量矛盾、code-prefix 920 号段 + `.SH` 后缀容错接入行情链路（`plain_code` 修复，600989.SH 实测）、workflow.md 双表头、learn 自测答案与参考表矛盾、research KDJ J 值改 K 值权威口径

### Added

- `scripts/business/mine_risk.py`：排雷数据源 CLI（商誉/质押/应收，research financial 模式 Step 1 接线）
- `tests/fixtures/stock_cli_output.json` + `technical_cli_output.json`：schema 现实契约 fixture
- `test_schema_matches_reality.py` / `test_mine_risk.py` / `test_dcf_edge_guards.py` / `test_quality_missing_semantics.py` / `test_dupont_analysis.py` / `test_portfolio_example_fallback.py` / `test_portfolio_hard_block.py` / `test_portfolio_web_origin.py` / `test_check_allowed_tools.py` / `test_stock_backtest_attach.py` / `test_stock_analysis_kline_caliber.py` / `test_refresh_pool_cli.py` / `test_sector_summary_cli.py` / `test_market_anchor_liquidity.py` / `test_validation_warning_line.py` / `test_oos_validation.py`（指纹用例）等 16 个新测试文件

全量 2768 passed（基线 2648 + 新增 120）。

## [1.31.0] - 2026-11-02（市场宽度降级语义修复：整体失败不再以 0 兜底误判"市场普跌" + 两种降级区分 + regime 退化判定接线）

### Fixed

**P0**

- **宽度整体失败误判"市场普跌"**（`market full` 实测发现）：`market_breadth._default_result()` 在指数 API 异常时把 `up_count/down_count/up_ratio` 以 0 兜底，`get_market_state` 降级分支把"涨跌比 0"当真实数据定性为"市场普跌，宽度偏弱"——实测当日沪深300 **上涨 +0.79%**。修复：整体失败时宽度字段置 `None`（语义=不可用而非零），`get_market_state` 返回 `state="宽度不可用"` + 明确信号"涨跌家数不可用，情绪无法定量"，禁止任何方向性定性。与 experts 模块 819ebbe（degraded as unavailable, not zero）同类问题。
- **anchor regime 恒判"震荡"且 confidence 冒充"高"**：`market_anchor._fetch_breadth` 把整体失败的全零宽度转换为 `advance_ratio=0.5`（默认值恰好卡在所有牛/熊/冰点/亢奋阈值之外）喂给 `detect_market_state`，结果恒为"震荡"；且降级 dict 为 truthy，`degraded` 列表为空，`confidence = "high" if not degraded else "low"` 强制输出"高"置信。修复：`_fetch_breadth` 整体失败返回 `None`，让 detector 走 v1.26 已有的 MA20+量比退化判定（实测 below_ma20+缩量→熊市，不再恒震荡），同时 `degraded.append("breadth")` 使 confidence 如实降为"低"。

**P1**

- **`technical/signals.py` 消费端 None 崩溃**：`up_ratio = market_breadth.get("up_ratio", 0)` 的默认值在键存在且值为 `None` 时不生效，`up_ratio > 2` 会 `TypeError`。修复：显式判 `None` 跳过涨跌比信号（宽度不可用时无方向信号）。
- **极端普涨日涨跌比算 0**：主路径 `up_count / down_count if down_count > 0 else 0` 在 `down=0 且 up>0`（涨停潮极端普涨）时返回 0，会被下游判为"普跌"。修复：哨兵值 99.0。
- **`format_breadth` 渲染 None**：整体失败时 markdown 输出"上涨家数 None 家"。修复：渲染为"不可用"。

### Changed

- `skills/market/SKILL.md` 数据降级硬约束重写：区分**整体失败**（`up_count==null`，禁用涨跌比定性，regime 注明退化判定依据，改用 `sector_summary` 板块涨跌家数作替代证据）与**仅涨跌停降级**（token 缺失，涨跌比定性仍有效）两种情形；`emotion_phase` 两种降级下均不可信。
- `skills/market/SKILL.md` full 模式流程优化（实测驱动）：Step 1 改为四步推荐拉取顺序（明确 `market_anchor` 内部已含宽度/market_state，不再重复跑 `market_breadth.py`）；美股 `[]` 补充 Yahoo 429 限流根因（与未安装同处理，不重试）；`fixture(stale)` 宏观字段从"标注展示"升级为**不展示数值**（stale 值可能严重偏离现值）；`leverage`/`valuation_bridge` null 为设计常态（fixture-only）写入约束，禁止虚构。

### Validation

- 新增 `tests/unit/test_market_breadth_degraded.py` 13 项不变量：整体失败无方向性定性 / 半降级涨跌比定性锁定 / 主路径回归锚点 / anchor 返回 None / emotion_phase 不可得 / signals 消费端容错；相关回归（market_detector、sentiment_panel）全绿。

## [1.30.0] - 2026-11-01（技术指标模块审查修复：前低坐标错位 + aligned_macd 契约 + 连板阈值二次打折 + 止跌买点恒真 + KDJ 超买口径 + ATR 口径不一致）

### Fixed

**P0**

- **前低支撑坐标系错位**：`technical/trend.py` 的 `support_resistance` 只对 highs 数组调用一次 `_find_swing_points`，把返回的 `pl`（**highs 序列**的局部极小值索引）直接拿去索引 `recent_lows` —— 两个坐标系无关，取到的是随机位（实测输出"前低 18.0"而真实摆动低点 10.0）。前低支撑标 strength="强"，并直接进入报告的"关键支撑"与止损百分比。修复：摆动低点改为**对 lows 单独调用**。
- **`aligned_macd` 索引契约错误**：26≤n<34 时 DEA 不足以起算，原实现 `dif_series[-len(dea_series):]` = `dif_series[-0:]` = `dif_series[0:]` —— 不截断，而 `dea_offset = len(closes) - 0 = n` 声称的 closes 索引越界（与 dif_series[0] 实际对应的 closes[25] 差 n-25 根）。修复：DEA 为空则两条序列都返回空（没有 DEA 就没有可比的 MACD），并明确 dif/dea 起点对齐到同一根 K 线的契约。

**P1**

- **连板阈值二次打折**：`technical/astock.py` 的阈值表已是打折值（主板 9.5），判定处又乘一次 `*0.95` → 实际阈值 9.025%（创业板 18.525%），**+9.1% 的非涨停被计为涨停板**，连续 12 天 +9.1% 会被报成"妖股(11 连板)"并触发 +12 分连板加分。修复：改为单一阈值口径（涨停比例留 0.2pp 舍入余量，通达信/同花顺惯例），并补 ST 股识别（主板 ST ±5%，此前无识别 → ST 主板 +5% 连板永远计 0 板）。
- **封板状态用 0.5% 比例容差**：高价位误差巨大（茅台级涨停价 1639，容差 8 元钱 —— close=1631 未触板却判"封涨停"）。修复：改用 1 分钱（0.01 元）的绝对容差。
- **封板状态与 K 线日期错配**：`quote.limit_up` 是**今天**的涨跌停价，而 `records[-1]` 可能是历史 K 线（数据源不更新/stale）—— 昨日的板被判成今日的板，直接影响 `_score_limit` 的 ±3 分与 T+1 风险提示。修复：校验两者日期一致，不一致则不判定封板状态。
- **ma_stop「不再新低」判定方向反转**：原实现要求最低点在回看期"左半段"（即 5 根之前）—— 上涨趋势中 `recent_lows` 的最小值**永远**在最老端，条件 A 几乎恒真（实测 109 根里 101 根触发买点，**93%**），而真正的 V 型反转（低点刚出现 2~4 根）反而被漏掉（要等 7 根才触发）。修复：改为"最低点落在窗口**内部**"（既非最老端"一路走高无下探"，也非最新端"今日仍在跌"）。
- **KDJ 超买超卖阈值施加在 J 值上**：阈值本就按 K 值口径设定（主板 80/20、20cm 85/15、30cm 88/12），但代码比较的是 J 值（=3K−2D，波动远大于 K 且可为负）—— 实测随机游走下"超买/超卖区"命中率高达 **53.7%**，指标几乎恒在极值区。修复：改按 K 值判定。
- **KDJ 交叉时超买超卖标记被丢弃**：原实现三个分支（`金叉+超卖` / `死叉+超买` / `正常→zone`）都判不中时标记完全丢失 —— "金叉且 K>80"（高位金叉）三分支全不命中，信号文本只剩"金叉"，评分侧按正面信号给 `*0.8`（带超买的只给 `*0.3`）。修复：保留全部信号组合，超买信息不再丢失。
- **ATR 数据不足返回部分窗口**：与 `backtest/engine._calc_atr` 的"不足则返回 0"口径不一致，且使 `atr_tolerance` 文档写的"ATR 不可用时回退到收盘价 2%"**永不触发**（短历史股票的回踩容忍度被放大 2.5 倍）。修复：TR 数量不足 period 时返回 0，两处口径一致，2% 回退分支恢复可达。
- **MACD n=34 时金叉死叉坐标错位**：DEA 序列只有 1 个元素时 `prev_dea` 回退到**当前** DEA，而 `prev_dif` 取前一根 —— 判定变成"前一根 DIF vs 当前 DEA"。实测 n=34 时随机序列有 **33/400** 报出无意义的金叉/死叉，而 34 恰好是该错位唯一会触发的长度。修复：DEA 不足 2 个元素则不判定交叉。

**P2**

- **前高阻力取最远 2 个**：原实现 `swing_highs[-2:]`（升序取末尾 = 最高）把真正的最近阻力丢掉（实测 nearest_resistance=28 而真实最近前高 23.0），与前低支撑取"最近 2 个"不对称。修复：改取最近 2 个。
- **整数关口锚点与步长不一致**：锚点取十位而 10≤last<50 时步长取 1 →"最近的整数关口"被整体跳过（last=15 → 只给 20/21/22，跳过 16），且 `round()` 是银行家舍入（round(25,-1)=20、round(35,-1)=40）行为不连续。修复：锚点按步长向下对齐。
- **支撑阻力同价位重复列出**：前低 50.0 与整数关口 50.0 是同一价格点，报告里出现两行。修复：按价位去重（保留强度更高者），返回条数 3 → 4。
- **`support_resistance` 早退分支缺键**：只返回 supports/resistances，而 `report.py` 用 `sr["nearest_support"]` 直接下标 → KeyError 风险。修复：补齐全部键。

### Changed

- RSI docstring 更正口径说明：本实现是 Wilder 平滑（分母用平均跌幅），与通达信/同花顺的 SMA(ABS(C-LC),N,1)（分母用绝对涨跌）不同 —— 实测两者在 30/70 阈值上约 0.44% 样本判定相反，属已知口径差异而非缺陷，此前 docstring 误称"与通达信一致"。

### Validation

- 新增回归测试 17 项（`tests/unit/test_technical_indicator_fixes.py`）：前低坐标 2 + aligned_macd 契约 3 + 连板阈值 3 + ma_stop 2 + KDJ 2 + ATR 2 + MACD 1；
- 更新 `tests/unit/test_technical_supplement.py` 4 处：ATR 语义（补 period 根 TR）、`support_resistance` 早退键集、前低支撑真实摆动低点、整数关口改由独立用例验证；
- 全量测试 2532 passed / 13 skipped（修复前 2499）。

## [1.29.0] - 2026-11-01（情绪因子与筹码分布审查修复：IC 空转告警 + 筹码档位顺序 + 快照回填污染 + 降级数据计分）

### Fixed

- **情绪因子 IC 链路空转被伪装成"因子无效"**：情绪因子只在涨停/炸板池内有值（覆盖率约 1.3%），而 IC 计算要求单日截面 ≥5 只才纳入 → 回测池与情绪池交集常为 0~4 只 → samples=0、IC=0。此前零样本因子**不产生任何告警**（`--min-samples` 默认 0，`samples < 0` 为 False），输出"无明显预测力"——与"真实测得 IC=0"完全无法区分，把"链路空转"伪装成"因子无效"，阶段 2 的启用条件（IC > 0.05 才加权）永远无法判定。修复：零样本单独显式告警（"无有效样本（IC 未计算，非因子无效）"），文本与 JSON 两条输出路径同步。
- **筹码分布档位判定顺序与文档矛盾**：文档（`skills/portfolio/SKILL.md`、`skills/_shared/references/five-layer.md`）规定优先级"深度套牢 > 上方有墙 > 筹码在脚下"，代码把"筹码在脚下"放最前 → 93.5% 套牢的股票被判为"筹码在脚下"（实测端到端复现），与实际风险状态相反。修复：按文档优先级重排判定顺序。
- **快照回填历史日期时写入"今天"的跌停家数**：`refresh_panel(date)` 内的 `get_limit_data()` 内部用 `datetime.now()` 取当天跌停池 → 回填历史日期时把今天的跌停家数写进历史快照（存档污染；该文件是回测/IC 的数据源，接上赚钱效应因子即成真前视）。修复：只有采集当日才取该字段，历史回填留 None（诚实缺失）。
- **情绪降级数据被当作真实情绪计分**：`SentimentCalculator.calculate()` 不检查 `_degraded` 标记 → 降级输入（全 0）中 `broken_rate=0` 走 `_calc_broken_score` 末档拿到**最高分 80**（"没有炸板=情绪稳定"），把总分从真实极冷市场的 34 拉到 42，且 `format_sentiment` 不渲染降级标记，输出看起来与正常行情无异。修复：降级时 level 标记为"数据缺失"、解读明确说明不可用于决策、输出加 ⚠️ 标注。
- **北交所 920 号段未归一化**：`data/sentiment_panel._normalize_code` 只认 8/4 前缀 → `920001` 原样返回，与项目其他位置（`bj920001`）口径不一致，北交所新号段标的的情绪因子恒为 None（静默缺失）。修复：补 92 前缀。

### Changed

- `factor_ic.py` 文本输出的判读分支：零样本优先于"有效/反向/无明显预测力"判断，避免用因子有效性话术描述"根本没算"。

### Validation

- 新增回归测试 14 项（`tests/unit/test_sentiment_chip_p0_fixes.py`）：IC 零样本告警 2 + 筹码档位优先级 4 + 情绪降级 3 + 代码归一化 5；
- 更新 `tests/unit/test_sentiment_panel_p2.py`：原测试锁定"回填历史日能取到跌停家数"（该行为本身是污染源），改为锁定新语义——历史回填不调用只返回今天数据的通道，当日采集仍取到值；
- 全量测试 2499 passed / 13 skipped。

## [1.28.0] - 2026-11-01（技术模块审查修复：2 个 P0 + 6 个 P1——背驰方向丢失 / 报告崩溃 / 市场态被覆盖 / 换手率未接线 / 评分倒挂 / 形态评分顺序依赖 / 回测执行失真）

### Fixed

**P0**

- **技术报告在次新股/数据截断场景必崩**：`analyzer` 把 `rsi_features(closes)`（<15 根返回 None）与 `support_resistance(...)`（数据不足返回 None）原样写入 features，`report` 用 `features.get("rsi", {})` 取值——键存在但值为 None 时 `get` 返回 None（默认值只在键缺失时生效），随后 `.get()` 抛 AttributeError。10~14 根 K 线的场景 `technical.py <code>` 完整报告路径直接异常退出（`--quick` 不碰这些字段反而正常）。修复：report 层统一改 `features.get(k) or {}`（7 处），analyzer 写入前 `or {}` 兜底。
- **看跌的盘整背驰被当成看涨，顶背驰卖出信号被吞掉**：`chan/beichi.py` 的 summary 只写"N个中枢盘整背驰"（方向信息全丢），`scoring.py`/`signals.py` 只对 summary 做字符串匹配 → `"盘整背驰" in summary` 无条件加 8 分看涨分并输出买入信号"缠论底背驰(盘整)"，而 `elif "顶背驰"` 分支**永远不可达**。修复：summary 带上方向（"N个中枢盘整背驰(1个看涨,2个看跌)"），scoring/signals 改用结构化字段 `trend_beichi` / `range_beichi[].type` 判定方向。

**P1**

- **多日窗口覆盖 market_detector 的权威判定**：指数在 MA20 下方且量能萎缩（权威判定=熊市）时，仅因近 5 日均涨 0.6% 就被翻成"强势"，权重随之从弱势调到强势（与判定完全相反），且 signals 里两条矛盾结论并存、报告只渲染最终 state。修复：多日窗口只在**单日涨跌幅 fallback**（无 K 线数据）这一最弱路径下用于修正状态；有 K 线时保持权威判定，多日均值仅作为信号记录。
- **换手率信号在 CLI 路径永久失效（未接线的修复）**：`analyzer._index_market_features` 构造的 `recent_quotes` 只有 `change_pct` 没有 `turnover` → scoring 的 `avg_turnover` 恒为 0 → "高换手率/极度缩量"及其派生的"亢奋/冰点"状态在 `technical.py` 路径永不触发。修复：analyzer 从指数行情接口补 turnover（只挂末项当日，历史各日无数据源不得伪造），scoring 侧改为"有值样本才计入均值"（原实现对含 0 的全样本求均值会把 0.57% 稀释到 0.114% 而漏触发）。
- **评分归一化倒挂：真实利好低于完全无信号**：`raw==0` 走"无信号=中性 50"特例、`raw>0` 走连续映射，两套口径中性点不一致——limit 量程 [-3,15] 下 raw=5（首板）→ 44.4 < 50，chip 量程 [-5,10] 下 raw=2（融资净买入）→ 46.7 < 50。修复：可正可负子项改用以 raw=0 为中性锚点的分段线性映射（负半区 → [0,50]，正半区 → [50,100]），raw=0 恒为 50 且整条曲线单调。
- **K 线形态评分依赖列表顺序**：`detect_candle_patterns` 的输出顺序是"单根(T-2,T-1,T-0) → A股(T-0) → 双根(T-1~0) → 三根(T-2~0)"，而评分用 max/min 遍历 → "最后一条胜出"既不等价于"最新信号胜出"，换个顺序结果就变（[早晨之星,黄昏之星] 与反序相差 3.3 综合分）。修复：改按 (结束日期, 形态跨度) 显式排序取最新形态，同日同跨度取看跌（保守）。
- **本土战法评分与信号层口径相反**：signals 按 name 去重只报最近一次，`_score_local` 却把同名形态历次触发全部累加（老鸭头×3 → 8+8+8）；且 signals 输出的"海龟突破"等形态 `_score_local` 完全认不出（恒 0 分）。修复：scoring 侧同名只取最近一次（与 signals 对齐），补齐海龟突破/回踩年线/海龟通道跌破的评分分支。
- **回测执行失真（收益被系统性美化）**：
  - 跳空低开时止损按止损价成交：A 股跌停/隔夜利空最常见的场景下，实际只能以开盘价附近成交，原实现恒返回 -8%（实测跳空 -9% 时高估 1pp，跳空超跌停时更多）。修复：取 min(止损价, 开盘价) 作为成交价；止盈侧对称处理（跳空高开按开盘价成交）。
  - 基准切块 off-by-one：策略在选股日**收盘**入场，基准却从选股日当天的收益开始算（该日收益发生在入场之前）→ 基准期整体前移一天，实测单期偏差最大 3.3pp 且方向可翻转，污染 IR/alpha/beta/超额夏普。修复：基准期改从选股日**次日**起算。
  - walk-forward 的 IS/OOS 口径不对称：IS 是"各窗口夏普的算术平均"（mean of Sharpes），OOS 是"全窗口期收益拼接后算一次" → IS/OOS 对比无意义。修复：IS 改与 OOS 同口径汇总。
  - 回撤图与标题口径不一致：标题"最大回撤"用日收益序列（32.17%），回撤图用期收益序列（28.72%），同一份报告两个数。修复：图改用日收益口径并标注。

### Changed

- 缠论背驰 summary 带上方向信息（"N个中枢盘整背驰(1个看涨,2个看跌)"），供人读与字符串消费方使用。
- 形态评分新增"更完整/更新的形态优先"规则（技术分析惯例）。

### Validation

- 新增回归测试 2 个文件 22 项（`test_technical_p0_fixes.py` 36 项 + `test_backtest_execution_realism.py` 7 项 + 基准对齐 off-by-one 3 项）：报告 None 安全（8 个可选字段参数化）、背驰方向 5 场景、市场态权威性 5 场景、评分单调性 8 场景、形态顺序无关 3 场景、本土战法去重 2 场景、跳空成交 4 场景、基准 off-by-one 3 场景；
- 全量测试 2492 passed / 13 skipped（修复前 2449，无回归）；
- 宝丰能源 600989 实测：缠论输出从"三买(高)+二卖并存"（基于覆盖全年区间的伪中枢）变为"中枢下方、无明确买卖点"；
- 回测修复前后对比（balanced 策略 / 10 只白马 / 240 日 / 持有 10 日）：**总收益 -24.81% → -25.86%**，卡玛 -0.80 → -0.84，盈亏比 1.10 → 1.07（胜率 32%、夏普 -1.25 不变——跳空止损只影响少数期）。修复前的高估来自跳空成交价假设。

## [1.27.0] - 2026-11-01（缠论模块审查修复：坐标错位 + 线段特征序列重构 + 笔中枢 + 背驰假阳性）

### Fixed

- **缠论一买/一卖时效窗口坐标错位（生产环境恒失效）**：`chan/maidian.py` 原用 `merged_bars[-1]["idx"]`（merge 后 bar 携带的**原始 records 索引**）与 `bi["end_idx"]`（分型在 merged 列表中的**位置**）比较——两个坐标系不同，只要发生包含合并（生产数据必然发生）判断恒为 False，一买/一卖永不触发。实测宝丰能源 600989 偏移量达 65 根。改为同一坐标系（`len(merged_bars) - 1`）。
- **缠论线段划分失真导致中枢/背驰连锁失效**：`chan/xianduan.py` 原用"新笔突破特征序列**全局**极值"判定破坏，只要回调不破前低线段就无限延续——宝丰 250 根日 K 只划出 3 个线段（其中一段覆盖 40 笔），中枢退化为"全年区间"（ZG=20.04 而 GG=36.49），背驰检测因中枢起点在笔 0 而结构性空转。重写为**特征序列分型判定**（包含处理 → 分型 → 跌破分型区间确认）。
- **缠论中枢改用笔中枢口径**：`chan/zhongshu.py` 原按线段重叠构建中枢，日线上识别率极低（250 根 K 线仅 3 线段 → 1 个覆盖全部 46 笔的伪中枢），且与下游 `beichi`/`maidian` 以 `bi_list` 定位进入/离开笔的操作层级不一致。改为连续 3 笔重叠构成中枢、后续笔重叠则延伸，与 beichi/maidian 层级对齐。
- **缠论背驰力度比较的方向与时点错误**：`chan/beichi.py` 盘整背驰原用**当前价**对比每个（可能是很久以前的）中枢 ZG/ZD 判定多空方向，对老中枢无时点意义；改为按**离开段方向**判定（向下离开=看涨、向上离开=看跌）。趋势背驰同样按离开段方向绑定同色柱。
- **缠论背驰假阳性（面积比 0.00）**：进入段或离开段无同色 MACD 柱（面积 0）表示动能未展开/已耗尽，不是"力度衰减"，原逻辑会把几乎任意中枢判成盘整背驰（宝丰实测出现"面积比0.00"的假背驰并连锁触发一买）。现在要求两侧面积均 > 0 才做力度比较。
- **缠论 MACD 面积不分色混淆多空动能**：`chan/area.py` 原 Σ|DIF-DEA| 把区间内翻色的柱体一并计入，下跌笔尾端的反弹红柱会虚增"下跌力度"导致漏判底背驰。新增 `side` 参数按同色柱累计（上涨笔比红柱、下跌笔比绿柱）。
- **缠论背驰端点映射失败时的错位回退**：`_mapped_idx` 原在 date 缺失时回退到"把 merged 列表位置当 closes 索引"的错位坐标继续计算；改为诚实降级——映射失败即跳过该段背驰判断。
- **缠论 ATR 动态回踩容差未接线**：`chan_full_analysis` 调用 `chan_maidian` 时未传 `highs`/`lows`，I9 的 ATR 动态容差在生产中永远走 2% 百分比回退（修复未落地）。本次接线。
- **缠论三买/三卖回踩判定改笔口径**：原用 `closes[-5:]` 的 min/max（收盘价口径），盘中破位收盘拉回会被误判为"不落入中枢"。改为缠论笔口径——回踩低点 = 离开中枢后最近向下笔的 low，反弹高点对称。
- **缠论买卖点并存无冲突提示**：`technical/report.py` 缠论段落新增冲突标注（同一位置同时满足买点与卖点时提示多空信号冲突）。

### Changed

- **缠论一买/一卖描述标注背驰来源**：区分"趋势底背驰"与"盘整底背驰"（一卖对称），此前盘整背驰触发时描述统一写"底背驰"，与实际触发源不符。
- **缠论分型去重死代码注记**：`chan/fenxing.py` docstring 补注——相邻同类型分型必等高，"保留更强"分支不可达，实际行为是保留先出现的那个（与 `chan_bi` 预合并语义一致）。
- **模块非标准实现声明更新**（`scripts/chan/__init__.py`）：同步线段/中枢/背驰的新口径与已知简化（不区分特征序列第一/第二种情况）。
- **缠论算法口径文档化**（`docs/developer-guide.md`）：补充线段/中枢/背驰/买卖点四条链路的实现口径与简化点。

### Validation

- 缠论专项单测 49 → 59（新增 10 项：坐标错位回归锚点、回踩笔口径正反例、零动能不判背驰、背驰来源标注、笔中枢延伸/离开/分离、特征序列分型破坏、MACD 分色面积）；
- 全量测试 2449 passed / 13 skipped，无回归；
- 宝丰能源（600989）实测定向验证：修复前输出"三买(高)+二卖并存"（基于覆盖全年区间的伪中枢），修复后输出"一买（盘整底背驰）"、中枢数收敛到合理区间。

## [1.26.0] - 2026-10-30（情绪因子三阶段落地：个股级因子 + 历史面板 + 回测 IC 链路接通 + 市场级 overlay 第5层 + 快照定时化）

### Added

- **情绪因子（三阶段落地，设计文档 `docs/design/sentiment-factor-design.md`，股票池端点经 5 股实证校准）**：
  - **个股级情绪因子**：`scripts/strategies/factors/sentiment.py`（连板高度/封板质量/封单强度/板块热度/换手率等情绪度量，数据源为东财涨停池+炸板池）+ 历史面板 `scripts/data/sentiment_panel.py`（385 行快照级存储，增量累积）；screener 输出新增情绪因子参考列；
  - **回测 factor IC 链路接通**：`scripts/factor_ic.py` 与 backtest engine 打通——v3.0 的 IC 管线段此前从未真正执行（整条空转），本次实现面板读取 → 因子生成 → IC 计算的完整数据流；backtest 新增时点情绪评分（point-in-time：只用截至决策日的快照，防前视偏差）；
  - **市场级情绪 overlay 层**：`scripts/strategies/regime/sentiment_overlay.py`（regime 策略第 5 层），用市场情绪/赚钱效应等时序指标生成 overlay 信号，指标按日逐点计算（不依赖截面快照）；
  - **快照定时采集**：工作日 15:30 定时任务自动采集情绪面板。
- **情绪面板 CLI**：`scripts/sentiment_panel.py` 新增 CLI 入口（查询单股情绪面板与历史），进入 `commands.json` 命令契约 + script-catalog + strategies 文档。

### Fixed

- **finance `deducted_np_yoy` 口径修正**：扣非净利润同比改为**累计口径**（与净利润口径统一），修正财报数据映射与报表口径不一致（`scripts/data/mappers.py` + `types.py` 同步）。

### Validation

- 新增 ~860 行可证伪测试（5 个文件：sentiment 因子 272 / screener 情绪列 103 / IC 链路 152 / overlay 161 / 扣非口径 172）；
- 发布门禁全绿：smoke 80 + contracts 168 + black/ruff + 6 个 dev 门禁脚本。

## [1.25.0] - 2026-10-29（v1.24.0 发版后独立复审：33 项 P1 全部闭环——半落地修复 + 数据血缘可信化 + 保护机制持久化 + 反思记忆回流）

### Fixed

- **screener（最严重，生产不可达缺陷）**: v1.24.0 的"缺值填中性 50"修复在生产路径上从未生效——`build_result_row` 只输出 7 个硬编码因子（缺失伪装成 50 原始值），`screening_pipeline` 用 `r.get(k, 0)` 预填，`normalize_factors_batch` 的缺失分支不可达；有权重的 `event`（0.05）被填 0 排最低分位，区分度归零。修复：缺失保留 None、parts 全因子带出、None 按中性 50 分位，展示层 N/A。
- **backtest**:
  - 跌停出场未拒单（买入侧拒单、卖出侧不拒——跌停日按收盘价全额平仓，收益系统性高估）→ 出场顺延到下一个可交易日；
  - 涨停跳过用 `i += 1` 逐日推进 → 持有期网格与基准切块永久错位（实测错位约 2 周）→ 整段跳过；
  - `_limit_ratio` 收到未归一化裸代码（"300750"）→ 创业板/科创板按 10% 判 → 内部归一化；
  - `round()` 银行家舍入 ≠ 交易所 ROUND_HALF_UP（涨停多判 1.5%/跌停漏判 4%）→ `_limit_price` 用 Decimal ROUND_HALF_UP；
  - ST ±5% 涨跌停（新增实时 ST 名单识别，静态股票池只存代码不存名）；
  - deflated Sharpe 分母符号错（`1−0.5·SR²` 应为 `1+0.5·SR²`，高 SR 时分母被钳到 ~0 → DSR 假通过）；
  - `excess_sharpe` 与 `information_ratio` 公式完全相同恒等（零信息量）→ 超额夏普改为策略夏普−基准夏普；alpha 补 CAPM 无风险利率项（与 Sharpe 的 rf 口径一致）且不再代入已舍入的 beta；
  - 基准期按**日期对齐**（原按固定 holding_days 切连续日线，网格一变即错位）；
  - 网格寻优重复试验（step=0/no-op 行）虚增 DSR 试验数 → 按权重向量去重；失败回测不再按 0 计入试验分布；
  - `beta`/`alpha`/`excess_sharpe`/`information_ratio` 样本不足时输出 None（原输出 0，会被误读成"真实的零值"）；
  - DSR 未计算时 CLI 不再显示"✅ 敏感性检查通过"。
- **experts**:
  - 整组弃权被误判"两极分化"（`bull >= long_n-1` 在 n=0 恒真，一致看多被翻成中性观望）→ 极值判定加 n>0 前置；
  - 看空专家 slugging 赔率为负（用带符号收益）→ 按专家方向折算（`_directional_return`）；
  - 仓位钳制后分步建仓指令仍按钳制前仓位生成（卡片自相矛盾："推荐仓位 20%"+"分步合计 50%"）→ 钳制后重建 steps；
  - 单组模式（debate 长线/短线）完全绕过钳制与弃权过滤（5 人 95 分可产出 84% 仓位、全弃权判"强烈看空"）→ 补齐；
  - 多轮 horizon 结算时预测级 actual_return/correct 永久为 None、`updated_experts` 归零 → 主窗口回退到本轮可用窗口；
  - 单窗口取价失败样本静默丢失（标记 settled 但不计 events）→ 仅取价成功才结算；
  - 胜率卡片赔率列绕过样本数下限（同一行"样本不足 | 1.50"）→ 赔率列同样受 `MIN_CALIBRATION_SAMPLES` 约束并展示赢/输双侧样本数；
  - **反思记忆回流打分环节**（v1.24.0 教训只进报告不进打分）：新增 `get_lessons()` + `calibration.py lessons` 子命令，SKILL.md Step 4 / decide.md §8.0 注入纪律（教训必须影响 reason 与分数，注入前后不变视为未注入）。
- **fetchers**:
  - cb/ipo `truncated` off-by-one 恒 False → **静默截断且不告警**（cb 天天触发）→ 改 `total_pages > MAX_PAGES`；
  - block_trade `PREMIUM_RATIO` 遇 "-" 占位 TypeError → 整次查询失败伪装成"无数据"→ `to_float` 防御；
  - limit_up `bool("0")` 回封全误标 → int 比较；双低排序 `or 9999` 把 0.0 当缺失；
  - 四个新域 provider 推断与 yaml 键不匹配 → timeout/retry/enabled 全部失效 → 显式传 provider；
  - "今天是哪天"取 runner 本地时区（与 aa1d43e 同根因，UTC 主机北京 00:00-08:00 错日）→ 新增 `dev.clock.market_now()` 统一收口；
  - ipo 日历倒序 + 截断 → 近期申购事件最先被丢 → 改升序；
  - pytdx quote 失败吞成 None → 熔断器永不开启而连接池每次重复 8×5s 阻塞 → 两域统一异常上抛 + TCP 探活（`pytdx_probe.py`，服务不可用直接跳过不进降级链）；
  - **数据血缘按 code 隔离**（原挂 manager 单例：并发时指数降级事件贴到个股行、缓存命中残留旧链）→ `dict[code] → list` + thread-local 隔离 + `fallback_chain(code)`；渲染改 provider+detail。
- **portfolio**:
  - 逆波动率 cap 钳制不收敛（实测 40% 上限产出 40.75%）且全部超限时权重和丢失 → 水填充算法（按剩余容量分配）+ 舍入残差补回，权重和精确 100；
  - guardrails 交易顺序假设与 `TradeLog.query()` 相反（同一批交易连亏计数 2 vs 0）→ 内部统一按 sell_date 排序；
  - 回撤熔断用累计利润当权益 → 亏损账户回撤恒 0（越亏越不熔断）→ 权益口径（初始资金+累计利润+持仓浮动盈亏）+ 负权益绝对值分母；
  - 保护机制状态持久化（`guardrails_state.json`）：熔断在冷却期内持续生效、跨重启保留、不因后续盈利自动解除；新增 `is_trading_allowed()` 硬阻止接口；写入点在清仓落账（检查/报告函数零写副作用）；
  - 接入 health_report（protections 段 + Markdown 渲染）——v1.24.0 只落了库从未接线；
  - 波动率估算要求 ≥20 样本（原 2 个样本即可算 σ）。
- **patterns**:
  - 经典形态无趋势前提 → 同一根 K 同时产出"锤子线(看涨)+吊颈线(看跌)"矛盾信号 → 反转形态加趋势前提（锤子/倒锤头须下跌趋势、吊颈/射击之星须上涨趋势）；
  - 孕线方向布尔颠倒 → 真正的前阴后阳 harami 被漏判；
  - truncated 阈值 5 与展示位 10 不同步 → 抽 `PATTERN_DISPLAY_LIMIT` 常量；
  - 海龟补 10 日唐奇安下轨出场信号（连续跌破只发一次）；回踩年线对称容差把"高于年线 11.35%"判成回踩 → 非对称容差（破 12%/上 3%）；
  - 中性形态（十字星）挤占展示位（10 位占 7）→ 方向性形态优先占位。
- **文档口径**：fetcher 计数 35→37（11 数据域矩阵补 4 新域）、pytdx 优先级、形态 12→13、SKILL 展示位数同步。

### Added

- 回测成本模型参数暴露为 CLI：`--capital` / `--commission` / `--stamp-tax` / `--slippage` / `--min-commission`（小资金账户的最低佣金占比此前无法建模）；`portfolio_correlation.py --risk-weights-cap`。
- `calibration.py lessons` 子命令（反思教训取数入口，debate 打分注入用）。
- `commands.json` 参数契约完整化：AST 静态解析 argparse（screener 5→36 个 flag、backtest 0→21，thin-wrapper 跟随子包 parser，含 type/default/choices/help，库模块标注 `cli:false`）+ `--check-json` CI/pre-commit 守卫（防契约腐化）。
- 熔断状态持久化 API：`record_breaker` / `clear_breakers` / `sync_breakers` / `is_trading_allowed` / `load_state`。
- pytdx 探活模块 `scripts/fetchers/_common/pytdx_probe.py`（TCP 探测 + 5 分钟 TTL 缓存）。

### Validation

- 全量 **2318 passed / 13 skipped**（v1.24.0 基线 2210 → +约 90 项可证伪回归测试：数学锚点/边界值/排序无关性/端到端）；
- 复审方法与全部证据见 `docs/archive/reviews/v1.24.0-post-release-review-2026-10-29.md`（4 轮修复，10 commit）；
- ⚠️ 回测语义变更：跌停出场顺延、持有期网格整段跳过、基准按日期对齐——历史回测数字与 v1.24.0 前不再可比，正在使用的回测基线需重跑。

## [1.24.0] - 2026-10-29（开源对标校准 P0+P1+P2 共 21 项落地：专家校准体系升级 + 4 个新数据域 + 回测严谨性增强 + LLM 协作机制）

### Added

- **experts 校准体系（对标 ai-hedge-fund scorecard / TradingAgents）**：
  - 按专家 horizon 分桶结算（长线 180 日/行业·风控 90 日/短线 14 日自然日），替换统一 30 天窗；旧记录完全兼容；
  - 胜率卡片强制样本数（events < 10 显示"样本不足"），未结算预测与胜率分离显示；
  - slugging 赔率列（赢时均收益/|输时均收益|，双侧样本数）；
  - 弃权第四态：数据不足的专家输出 `abstain` 不进入投票基数（`abstained=N` 单独展示），decide.md 增补冲突消解纪律（冲突≠观望理由、不为果断而造方向）；
  - 反思记忆：错误结算生成结构化 lesson（按长短线分组措辞），滚动保留 5 条，debate 注入"上轮教训"段；
  - 确定性仓位钳制：单股建议仓位硬上限 20% + ClampEvent 审计（conviction requests, risk disposes）。
- **新数据域（4 个 fetcher 域，全部真实接口实测）**：
  - `block_trade` 大宗交易（东财 RPT_DATA_BLOCKTRADE：价量/金额/溢价率/买卖营业部）；
  - `limit_up` 涨停原因归因（同花顺涨停揭秘：原因/板型/开板次数/回封/封板成功率）；
  - `ipo` 打新日历（RPT_IPO_CALENDAR：申购/中签号/缴款日/上市，股票+转债）；
  - `cb` 可转债行情（push2 b:MK0354：现价/溢价率/双低值，276 只活跃实测）；
  - 配套 CLI：`block_trade.py` / `limit_up.py` / `ipo_calendar.py` / `cb.py`。
- **回测严谨性**：最低佣金 5 元/笔（小额单边成本低估修复）；per-benchmark alpha/beta/excess_sharpe（每期收益对齐口径）；deflated Sharpe + 敏感性曲线/尖峰离群警示（寻优过拟合诊断）；涨跌停精确价判断替换 ±9.5% 近似（补北交所 30cm）。
- **形态库**：本土战法新增海龟突破（唐奇安 20 日+放量）、回踩年线（MA250 向上+回踩企稳）；经典 K 线形态库 12 个（吞没/锤子/吊颈/射击之星/倒锤/十字星/曙光初现/乌云盖顶/孕线/晨暮星/三只乌鸦），展示位 5→10。
- **组合层**：逆波动率加权建议（`portfolio_correlation.py --risk-weights`，40% 单票上限）；保护机制三件套（利润曲线回撤 15% 熔断/连亏 3 笔熔断/同票清仓 10 日冷却，`portfolio/guardrails.py`）。
- **LLM 协作/可观测性**：机器可读命令契约 `commands.json`（gen_script_catalog --emit-json，40 命令）；数据血缘降级链（`行情[tencent]（降级链: sina 429 → …）`，仅降级域附加）；`_SAFE_CODE_PATTERN` 允许空 code（龙虎榜/大宗/涨停域"全市场查询"此前被静默拦截）。
- 补充 coverage：新数据域/guardrails/pattern/契约/超额的单元测试，全量 **2210 passed / 13 skipped**。

### Fixed

- **deps**: `pyproject.toml` 运行时依赖收紧为 stdlib + PyYAML（移除 httpx/urllib3/typing-extensions；`requests` 转 `http` 可选增强，缺失时降级 stdlib `http.client`），与 README/CLAUDE.md "零 Python 外部依赖" 口径对齐；`requirements.lock` 同步。测试组补 `requests` + `jsonschema`（解除 test_contracts_path 跳过）。
- **validation**: `evaluate_multi_pool` 收紧为 **≥2 个池且全部达标**才升级 `oos_verified`（单池一律 in_sample）——此前单池达标即可升级，可"选一个对自己有利的池"刷出验证；`multi_stock_backtest --update-validation` 默认走多池联合判定，`--require-all-pools` 仅保留 CLI 兼容。
- **experts**: 校准库 `_ensure_active_experts` 为缺失的 active 专家（sector_specialist/risk_manager/momentum_trader）补齐 events=0/correct=0 占位并清除 legacy 残留——此前 `verify_predictions` 的 `expert_name in data["experts"]` 过滤导致这 3 位专家校准数据**永远不更新**（闭环失效）；debate 胜率卡片现渲染全部 8 位 active 专家（无历史显示"样本不足"）。
- **screener**: `normalize_factors_batch` 缺值填 0 缺陷——缺 key/None 因子被排到最低分位（且 None 直接进 `sorted` 会崩），改为不参与分布统计、归一化后填中性 50（与打分层兜底口径一致）。
- **scripts**: screener watchdog 超时告警改走 **stderr**（此前打 stdout，与文档声称的"往 stderr 打一行"不一致，告警采集会漏接）。
- **release**: `sync_version.py --check` 新增 CHANGELOG 最新版本段门禁（发版只 bump 版本号而漏写 CHANGELOG 段会被阻断）。

### Changed

- **data-source**: pytdx 优先级下调（quote 9→4 / kline 9→5）——通达信公开服务器行情命令 2026-09 已失效（a-stock-data #52 实测），未配局域网时默认超时；局域网用户可在 `data_source.yaml` 调回。README/market SKILL.md 数字同步。
- **scripts**: `install.sh` 新增 [3/6] 项目级链接完整性自检（12 个 skill 链接有效、无悬空、清理残留如 monitor 旧链接），重跑即修复。
- **docs**: 开源对标校准报告（30+ 项目四类调研）落 `docs/archive/reviews/opensource-benchmark-calibration-2026-10-29.md`，含 P0/P1/P2 实施记录；数字与表述对齐——CLAUDE.md（silent_fallback 无装饰器、版本同步 8 目标、OOS ≥2 池语义、install.sh 权威）、README（http.client 兜底、11 处 HIGH/MEDIUM 已治理、debate 示例改 8 位活跃专家圆桌）、docs/strategy-validation.md（JSON git-tracked、复盘日期、472/470 实情、71.4% 归因修正）、docs/product-architecture.md 日期。

## [1.23.1] - 2026-10-19（修复专家校准落盘路径 + 记录双池 OOS 结果保持 in_sample + release 版本同步修复）

### Fixed

- **experts**: 修正校准数据落盘路径越界一层（`experts/calibration.py` 用 `parent.parent.parent` 定位仓库根，但该文件仅 2 层深 → 校准数据写到仓库外的同级目录，沙箱内报 PermissionError，debate 校准闭环无法落库预测）。改为 `parent.parent` 后落点回到仓库内 `data/expert_calibration.json`；同时 `.gitignore` 补 `data/*.json.lock`（flock 锁文件不自动清理）。
- **release**: 同步 package.json 版本至 1.23.1（bump 时 `sync_version` 遗漏 package.json 单一版本源，事后补同步；版本门禁后续覆盖，见 `docs/strategy-validation.md` 与仓库 CI 说明）。

### Data

- **chore(data)**: 记录双池外样本回测结果并保持 `in_sample`——balanced（large 池 -1.68% / 42.9% 胜率 / 50 只；default 池 -4.64% / 35.7% / 55 只）与 ma_volume_momentum（large -6.38% / 21.4%；default -16.06% / 21.4%）均未达升级阈值（n≥30 ∧ 胜率≥50% ∧ 收益>0），如实归档为 in_sample，不做虚假升级。

### Changed

- **experts**: 校准数据触发 legacy 专家名向 active 合并名迁移（buffett/duan_yongping → value_institution、chaogu_yangjia/zuoshou_xinyi → emotion_tech、xu_xiang/zhao_laoge → topic_leader），历史 events/correct 合并保留。

## [1.23.0] - 2026-10-13（成本分布（筹码）分析维度：chip_dist CLI + 技术包算法 + technical --chip + 技能接入）

### Added

- **scripts**: 新增 `scripts/chip_dist.py` CLI——成本分布（筹码分布）分析，支持单股 / `--codes` 批量 / `--pool` 板块池 / `--tier`·`--min-profit`·`--max-rebound` 筛选 / `--sort`·`--limit` 排序截断，输出获利盘/套牢盘比例、平均成本、主密集区、收复密集区所需反弹幅度、上方抛压厚度与档位（筹码在脚下/上方有墙/深度套牢）。
- **scripts**: 新增 `scripts/technical/chip_distribution.py` 纯算法模块（三角分布 + 换手衰减；流通筹码固定 100%，按日换手率衰减旧筹码、新增筹码按当日 [low, high] 三角分布铺开，峰值取当日均价）。
- **scripts**: 新增 `scripts/data/chip_dist.py` 取数层——**不复权优先**（sina 直连，筹码成本=实际成交价），失败降级默认前复权链路并标记 `meta.adjust=qfq`；流通股本由 `quote.circulating_cap ÷ price` 反算，缺失时降级总股本（`finance.net_assets ÷ bps`）并标记 degraded。
- **scripts**: `scripts/technical.py` 新增 **`--chip`** 开关（opt-in，避免给所有现有调用增加一次 K 线请求）→ 输出 `features.chip_distribution`；`technical/report.py` 新增"成本分布（筹码）"文本段落。
- **tests**: `tests/unit/test_chip_distribution.py`（17 项：守恒/密集区/分档边界/衰减方向/无上方密集区/数值快照）+ `tests/unit/test_chip_dist_render.py`（8 项：None 占位符格式化 + 单股/批量渲染 + 失败项筛选保留）+ `tests/integration/test_chip_dist_cli.py`（7 项网络回归：中际旭创"上方密集区"、宝丰"筹码在脚下"、250 日新高标的文本渲染）。
- **skills**: `stock`（Step 1 取数 + 护栏 + allowed-tools）、`stock-technical`（输出维度 + `--chip`）、`portfolio`（health 模式"筹码/套牢排序"段）、`_shared/references/five-layer.md`（技术面子维度：筹码）、`stock/reports/full-template.md`（新增 §3.3.1 成本分布与套牢盘）、`_shared/references/script-catalog.md`（新增 chip_dist.py 行）。

### Fixed

- **scripts**: 修复成本分布文本渲染在"现价上方无筹码密集区"时崩溃——`main_cluster` 为 None 时需反弹/墙厚随之缺失，f-string 直接对 None 做 `:+.1f`/`:>7` 格式化抛 `TypeError`。影响 `scripts/chip_dist.py` 单股/批量文本输出与 `technical.py --chip` 报告渲染；250 日新高标的中招（板块池抽样 214 只命中 8 只，含四大行/长江电力/中国神华）。现以「主密集区 无（反弹第一压力=均线）」显式表达该状态，数值列用对齐占位符 `-`。
- **scripts**: 修复批量模式静默丢弃取数失败标的——`_apply_filters` 原先剔除 error 项，导致失败持仓从表格与 JSON 中无声消失（`render_batch` 的失败分支成为死代码）。现失败项始终保留为行并在表尾汇总，JSON 增加 `failed` 计数。
- **docs**: 档位阈值与代码对齐——「上方有墙」由 `套牢盘 90–97% 且需反弹 10–15%` 更正为 `套牢盘 85–97% 且需反弹 <15%`（与 `_TIER_FOOT_PROFIT=15` / `_TIER_DEEP_REBOUND=15` 一致）。
- **repo**: `.gitignore` 补 `scripts/data/*.bak-*`——既有规则只覆盖 `.bak.<ts>`（点号），横线命名的持仓备份（`portfolio.json.bak-<ts>`）不被忽略，`git add -A` 会提交含成本/资产的真实持仓快照。
- **repo**: `.claude/settings.json` 补 `Bash(python3 scripts/chip_dist.py *)` 授权——`stock`/`portfolio` 的 SKILL.md 已声明该工具，settings.json 未同步会使 `check_allowed_tools.py --ci` 门禁失败。
- **scripts**: 修复 `technical.py --classify` 抛 `ModuleNotFoundError: No module named 'experts'`——`technical/scoring.py` 的市场环境判定会导入仓库根的 `experts` 包，而 `technical.py` 缺少项目根 sys.path 入口（`market_breadth.py` 此前已按同一口径修过）。已在 CI 冒烟测试中失败。
- **scripts**: 恢复 6 个核心 CLI 脚本的可执行位（`quote.py`/`finance.py`/`kline.py`/`screener.py`/`technical.py`/`stock.py`）——同为冒烟测试清单内的 `announcements.py`/`classifier.py`/`chan.py`/`chip.py` 保持 755，这 6 个退化为 644，导致 `tests/smoke_test.sh` 第 1 节 6 项失败。
- **scripts**: 修复批量表列错位——表头是 CJK（每字占 2 列）而数据行是 ASCII，原用 `f"{'代码':<10}"` 按字符数补齐，导致每个 CJK 表头列比数据行宽 2 列、分隔线也短 2 字符。改为按终端显示宽度补齐（`unicodedata.east_asian_width`），表头/分隔线/数据行的档位列现落在同一显示列。
- **tests**: 修正 `tests/smoke_test.sh` 中过期的 screener 断言——原 `grep "策略:"` 只匹配 `render()` 路径的输出，而 `--sector/--top` 走三段式漏斗路径输出「策略 <label> | 📦 候选池 …」，断言改为 `策略[: ]` 同时覆盖两条路径。
- **docs**: `script-catalog.md` 脚本清单改为**受管区域**（BEGIN/END marker 之间的表由 `gen_script_catalog.py` 独占，手写的批量调用约定/JSON 输出/开发辅助脚本章节原样保留）。修正清单漏登记的 3 个脚本（`concept.py`/`monitor.py`/`sector_momentum.py`）与失真的数量（32 → 35），参数列改由 argparse 声明自动提取（此前手工列在 `technical.py` 等处为空）。`--check` 由"整文件字节比对"（因手写章节恒失败）改为"仅比对受管区域"，并接入 CI 与 pre-commit——此前该检查未被任何入口调用。

### Changed

- **repo**: 统一 black 格式到 120 列（`pyproject.toml` 声明的口径），重排 165 个历史遗留的 88 列文件——此前 CI 的 `black --check` 步骤在 main 上持续失败（CI 报告同为 165 文件），其后 ruff/mypy 等步骤被跳过。纯格式变更，无逻辑改动。
- **repo**: black 版本对齐并固定——CI 原先 `pip install black`（latest 浮动）与 `.pre-commit-config.yaml` pin 的 `24.10.0` 不一致，两者对 `scripts/common/parsers.py`（含组合附加符号的超长正则）换行判定不同。现 pre-commit rev 与 CI 均固定为 `26.10.1`，本地/CI/钩子三处口径一致。
- **repo**: ruff 规则集显式声明并固定版本——`pyproject.toml` 的 `[tool.ruff.lint]` 原先只写 `extend-ignore` 而无 `select`，吃的是**各版本不同的默认规则集**：ruff 0.17 扩容默认集后，同一份代码从 0 报错变成 1326 条（I001/UP*/BLE001/RUF*/SIM* 等）。该步骤此前一直因 black 先失败而被跳过，故未暴露。现显式声明 `select = ["E4","E7","E9","F"]`（等价于历史默认集），规则集不再随版本漂移；同时 CI 与 pre-commit 均固定 ruff `0.17.0`（原 pin `v0.8.0`）。已验证 0.15.21/0.17.0 两个版本结论一致。
- **repo**: 删除 `.github/workflows/docs.yml`——该工作流把 mdBook 部署到 GitHub Pages，但仓库未启用 Pages，`deploy` 步骤自 2026-09 起每次推送都报 `Failed to create deployment (status: 404)`（`build` 步骤本身正常）。README 中"GitHub Pages 自动部署"的描述同步改为本地 `mdbook build docs`（`docs/book.toml` 与 `docs/src/` 保留，本地构建不受影响）。

### 说明

- 结果为**模型推算值**（非交易所观测数据），不同软件衰减参数不同；档位阈值以 7 只持仓 + 中际旭创为初始样本标定，**未经校准**，仅作相对比较，不构成独立买卖依据。
- **无指数成分股数据源**，市场/指数层面请用 `--pool` 或显式 `--codes`；全市场逐只取 250 日 K 线成本过高，不建议。
- 底层 K 线走 `common.cache` 缓存，重复运行很快，未引入额外缓存层。

## [1.20.2] - 2026-08-13（mypy 白名单扩至 203 文件 + experts/config/dev 类型清零 + screener 主线偏离警告静默失效 bug 修复 + dcf/cyclical 双命名回归）









### Added
- **docs**: 复盘元复盘问题清单 — [2026-08-12 复盘问题清单](docs/archive/reviews/2026-08-12-replay-meta-review.md)（11 项 P0-P2，含 P0-01 screener 全市场超时、P0-02 sh/sz 前缀误判、P0-03 macro fixture 标注不全）
- **screener**: `--exclude-sector-momentum` 自动剔除退潮板块标的 + `sector_momentum_warning` ⚠️ 标记（P1-02，`scripts/sector_momentum.py`）
- **sector**: 行业 ETF 覆盖扩展 10→17（智能汽车/通信/人工智能/机器人/电力/家电/游戏）+ 盲区映射清零（P1-01a）
- **sector**: 新增 `scripts/data/stock_sector_map.json` 股票→细分行业映射（219 只 + 30 条行业→ETF 代理），板块归属来源链 stock_sector_map → sector_stocks → 代码段推断（P1-01b）
- **market**: industry_beta 新增 `interpretation_confidence`（R² 分级，低 R² 报独立行情）（P1-01c）
- **market**: 组合相关性窗口声明 + 双半窗口稳定性 + 负相关显著性/R² 感知 + `corr_confidence`（P1-04）
- **market**: 剧烈轮动期（rotation_strength>3）附加保守操作建议（P2-02）
- **portfolio**: 候选股与持仓行业重叠率 `compute_industry_overlap` + 30% 集中度预警（P2-04）
- **skills**: 报告长度硬约束——`guardrails.md` 新增表格上限（单报告 ≤3 张，quick ≤1 张）+ `output-template.md` 新增折叠披露机制（默认只渲染结论层，详细论证按需展开）（P2-03）
- **screener**: 数据预取阶段进度输出（`data_prefetch` 事件：行情/预筛/财务/完成）；JSON 模式进度走 stderr 不污染 stdout（P0-01 后续）
- **portfolio**: 实际组合总仓位 `compute_total_position_ratio`——`portfolio.json` 顶层可选 `total_assets`，成本/市值口径占比 + >90% 仓位过重警告，接入 `health_report`（P2-04 第 1 条）
- **strategies**: `valuation_score` 语义修复（P2-H6）——revenue/net_profit 仅用标准化字段（移除 TOTALOPERATEREVETZ 等原始键死回退）+ PEG 3 年 CAGR 优先（孤儿 TODO）+ PS 优先真实值（市值/营收）近似兜底
- **experts**: `_calibration_factor_from_rates` 新公式——(mean_rate-0.5)×2×(1-min(cv,0.5))，mean_rate=0.5（无信息）恒归零（P0-08）
- **portfolio**: `portfolio/crud.py` 新模块——全部 10 个 CRUD 写操作方法（add/reduce/remove/update/tag/untag + add/remove_watch）及 `_record_trade_log`/`_position_cost` 从 manager 整体搬移，manager 变一行委托 thin wrapper（-297 行），P2-P1 god-class 拆分 4/4 完成
- **test(circuit-breaker)**: 新增 `tests/unit/test_circuit_breaker.py` 14 项确定性测试——状态机全路径 + strict 恢复守卫 + 半开窗口期节流（配额耗尽拒绝/过期自动续期/`recovery_timeout=0` 拒绝续期）+ 并发下窗口内放行数严格 == half_open_max（v2.7 #2 窗口期逻辑固化）
- **common**: mypy 21 错误清零（v2.7 #1）——`_connection_pool` 实际存 `tuple[HTTPConnection, float]` 但标注 `list[HTTPConnection]`、`_parse_url` 返回顺序标错、`BaseFetcher.fetch` 返回类型补 `_NotHandled` 哨兵 + 4 处 identity check 改 `isinstance` 窄化、requests 响应 None 守卫、`key: str=None` 补 union、`value: Any`、unused `type: ignore` 与 atexit None 防御清理；**common/ 已纳入 CI + pre-commit mypy 白名单**（26 文件校验通过）
- **all**: mypy 白名单扩至 78 文件（v2.7 #1 扩展）——fetchers/ 43 + business/ 34 文件 50 错误清零：`from common import` 异常改从 `common.exceptions` 正确源导入、混合 dict 字面量显式 `dict[str, Any]`（stock_analysis/flow/_base_bulk 等）、`_NotHandled` 返回类型补全、`risk_warning` mapping 同名遮蔽拆 `mapping_int/mapping_str`、`is_st` 遮蔽改 `is_st_flag`、`kline_bars: list=None` 补 union、`benchmark_weights: dict|None` + assert 窄化；mypy.ini 为 strategies/refresh_pool 门面模块开 `implicit_reexport`，删除失效 experts section
- **portfolio/skills/tests**: Review 全量推进——review-issues 主表 44 项全部收敛（P0-01~15 权限/配置/CI/校准公式 + P1-01~30 fetcher 精确匹配与 is_minimal/净吞错/定时自动校准验证/龙虎榜与龙头横截面接入/缠论与 swing points/结构化 signals/市场环境指数行情/时间超时分层/hard filter 分离/historical VaR/ST 单轨/脚本-catalog 等；P2-P1 portfolio 4 模块拆分已 3/4）
- **all**: mypy 白名单扩至 212 文件（v2.7 #1 收尾 2026-08-13）——`chan/` 包清零纳入白名单（beichi.py result dict 显式 `dict[str, Any]` 标注，原 `list[Never]` + `zs.get` 类型污染 5 错误）；白名单 11 目录 + 5 顶层脚本

### Fixed
- **screener**: 修复主线偏离警告静默失效 bug——`_print_mainline_deviation_warning` 引用的 `SECTOR_ETFS`（sector_etf_strength **从未导出**，早已改名 SECTOR_ETF_CSV）被 `except Exception: return` 吞掉导致警告永久不生效，改用 `_load_sector_etfs()`
- **experts/config/dev**: 类型清零——`scoring/_utils` score float 标注、`vote_engine` 查找字典键 str 窄化、`momentum_trader` `module_from_spec` None 守卫、`calibration` `data.get_kline` 依赖路径、config `loader` value Any、dev `cross_validate_sources` `_NotHandled`/set 类型、`experts_cli` float 防御
- **screener**: watchdog 默认超时 600→1800s（P0-01a）
- **screener**: full_market 强制走两阶段管线（Phase1 无 K 线粗筛 + Phase2 TopN 精排），解决全市场超时（P0-01b）
- **data**: K 线本地磁盘缓存验证（P0-01c）——`get_kline`/`prefetch_kline_all` 已接 common.cache（key 含 code+scale+datalen，日 K 1h TTL），新增 `test_kline_cache_p001c` 3 项验证缓存命中与参数隔离
- **data**: `infer_exchange` 002/003 段强制判 sz，修复 sh002920 等误冠前缀导致整链路静默空输出（P0-02）
- **market**: macro 字段全部追加 `_source` + 渲染 `[fixture]` 标注 + fixture 时结论置信度降级（P0-03 a/b/c）
- **portfolio**: 成本来源 `cost_source`（screenshot/user_input/calculated）+ oplog 记录 `cost_before/cost_after`（P1-03）
- **skills**: screener SKILL 增加"用 screener 前先跑 /market、/sector 确认板块状态"提示（P1-02b）
- **skills**: sector SKILL 回避名单分类——"业绩反转陷阱"标记观察而非回避 + 反转触发条件（P2-01）
- **market**: 修复 black 26.5.1 在 py3.14 下将 `except (ValueError, TypeError)` 破坏为 py2 语法的回归（`market_anchor.py`）

### Maintenance
- **release**: v1.20.1 版本号同步 + CI 黑块修复 + 板块授权 + changelog 整理

### Added
- **portfolio**: 实际组合总仓位 compute_total_position_ratio + health_report 接入（P2-04 第 1 条）
- **screener**: 数据预取阶段进度输出——JSON 模式走 stderr 不污染 stdout，K 线精排慢/卡可见（P0-01 后续）

### Fixed
- **types**: chan/ 模块 mypy 清零（beichi result dict 显式标注）并纳入白名单，白名单扩至 212 文件（v2.7 #1）
- **types**: mypy 白名单扩至 203 文件（10 目录 + 5 顶层）+ experts/config/dev 清零 + 修复 screener SECTOR_ETFS 静默失效与 dcf 双命名回归（v2.7 #1 收尾）
- **types**: fetchers/business mypy 50 错误清零 + strategies/refresh_pool reexport 配置 + 纳入 CI 白名单（v2.7 #1 扩展）
- **common**: mypy 21 错误清零（连接池/parse_url 标注、哨兵 isinstance、响应 None 守卫、atexit 防御）+ 纳入 CI/pre-commit 白名单（v2.7 #1）
- **technical**: P1-14 swing points 加 past-only confirm 模式 + P1-13/16 状态补记
- **experts**: P1-08 4:1 边界矩阵 + P1-10 verify --quiet + P1-11 zhao_laoge 龙虎榜/龙头排名接入 + 状态补记(P1-06/07/09)
- **fetchers**: P1-02 ths quote 加 is_minimal 标记 + P1-01/03/04/05 状态补记
- P0 组推进——校准公式无信息归零(P0-08)、CI 测试单一来源(P0-13)、sync boundary(P0-15)、权限收紧(P0-01)+状态补记(P0-02/12/14)
- **strategies**: valuation_score——PEG 3 年 CAGR 优先 + PS 真实市值/营收优先，保持双格式兼容（P2-H6）
- **data**: K 线本地缓存验证——get_kline/prefetch_kline_all 已接 common.cache，新增缓存命中测试（P0-01c）
- **portfolio**: cost_source 追溯 + 相关性窗口/显著性 + 行业重叠率（P1-03/P1-04/P2-04）
- **market**: 代码前缀 002/003→sz + macro 来源标注 + beta 置信度 + ETF 覆盖扩展 + 板块归属映射 + 轮动保守建议（P0-02/P0-03/P1-01/P2-02）
- **screener**: watchdog 超时 1800s + full_market 强制两阶段 + 退潮板块过滤（P0-01/P1-02）

### Changed
- **portfolio**: PortfolioManager CRUD 方法拆至 portfolio/crud 模块，manager 变 thin wrapper（P2-P1）

### Documentation
- **changelog**: 记录 chan/ 包纳入 mypy 白名单（212 文件）
- **changelog**: v2.7 #1 收尾记录——mypy 白名单扩至 203 文件 + screener 主线警告静默失效 bug 修复 + dcf/cyclical 双命名回归
- **review-issues**: v2.7 #4 coverage 评估记录——低 ROI 维持现状
- **review-issues**: v2.7 #1 白名单扩展至 78 文件记录 + CHANGELOG 补录
- **review-issues**: v2.7 #1 标记完成（common/ mypy 21 错误清零 + CI 白名单）+ CHANGELOG 补录
- **review-issues**: P2-P1 标记完成（crud 拆分 4/4）+ CHANGELOG 补 v2.7 #2 与 crud 条目
- **review-issues**: 主表全量状态收敛——批量补记 12 项修复标记（6 列行修复脚本 bug）+ CHANGELOG 汇总
- **review-issues**: P1-24/25/28/29 skills/CI 组状态补记
- **review-issues**: P1-17/18/19/20/21/22 business 组状态补记（均已验证已修）
- **review-issues**: 补记 P0-05/06/03/04/07/09 已修复状态（基于代码+gittest 验证）
- **review**: 补齐修复 commit hash + full_market 端到端验证观察记录
- **skills**: 报告长度硬约束——表格上限 + 折叠披露（P2-03）
- **review**: 元复盘问题清单 + CHANGELOG 汇总 + screener/sector SKILL 指引（P1-02b/P2-01）

### Testing
- **circuit-breaker**: 新增 14 项确定性测试固化半开窗口期节流语义（v2.7 #2）
- **portfolio**: 健康检查测试注入临时持仓，隔离真实用户 portfolio.json 数据耦合

### Fixed
- **types**: chan.py 兼容层加 mypy attr-defined 禁用注释，实现 standalone 零错误（白名单命令保持 chan/ 目录覆盖其逻辑）
- **types**: chan/ 模块 mypy 清零（beichi result dict 显式标注）并纳入白名单，白名单扩至 212 文件（v2.7 #1）
- **types**: mypy 白名单扩至 203 文件（10 目录 + 5 顶层）+ experts/config/dev 清零 + 修复 screener SECTOR_ETFS 静默失效与 dcf 双命名回归（v2.7 #1 收尾）
- **types**: fetchers/business mypy 50 错误清零 + strategies/refresh_pool reexport 配置 + 纳入 CI 白名单（v2.7 #1 扩展）
- **common**: mypy 21 错误清零（连接池/parse_url 标注、哨兵 isinstance、响应 None 守卫、atexit 防御）+ 纳入 CI/pre-commit 白名单（v2.7 #1）
- **technical**: P1-14 swing points 加 past-only confirm 模式 + P1-13/16 状态补记
- **experts**: P1-08 4:1 边界矩阵 + P1-10 verify --quiet + P1-11 zhao_laoge 龙虎榜/龙头排名接入 + 状态补记(P1-06/07/09)
- **fetchers**: P1-02 ths quote 加 is_minimal 标记 + P1-01/03/04/05 状态补记
- P0 组推进——校准公式无信息归零(P0-08)、CI 测试单一来源(P0-13)、sync boundary(P0-15)、权限收紧(P0-01)+状态补记(P0-02/12/14)
- **strategies**: valuation_score——PEG 3 年 CAGR 优先 + PS 真实市值/营收优先，保持双格式兼容（P2-H6）
- **data**: K 线本地缓存验证——get_kline/prefetch_kline_all 已接 common.cache，新增缓存命中测试（P0-01c）
- **portfolio**: cost_source 追溯 + 相关性窗口/显著性 + 行业重叠率（P1-03/P1-04/P2-04）
- **market**: 代码前缀 002/003→sz + macro 来源标注 + beta 置信度 + ETF 覆盖扩展 + 板块归属映射 + 轮动保守建议（P0-02/P0-03/P1-01/P2-02）
- **screener**: watchdog 超时 1800s + full_market 强制两阶段 + 退潮板块过滤（P0-01/P1-02）

### Documentation
- **review-issues**: v2.7 #1 边界既有结论 + P2-P5 env 补齐闭环 + P0-01 阶段进度闭环记录
- **changelog**: 记录 chan/ 包纳入 mypy 白名单（212 文件）
- **changelog**: v2.7 #1 收尾记录——mypy 白名单扩至 203 文件 + screener 主线警告静默失效 bug 修复 + dcf/cyclical 双命名回归
- **review-issues**: v2.7 #4 coverage 评估记录——低 ROI 维持现状
- **review-issues**: v2.7 #1 白名单扩展至 78 文件记录 + CHANGELOG 补录
- **review-issues**: v2.7 #1 标记完成（common/ mypy 21 错误清零 + CI 白名单）+ CHANGELOG 补录
- **review-issues**: P2-P1 标记完成（crud 拆分 4/4）+ CHANGELOG 补 v2.7 #2 与 crud 条目
- **review-issues**: 主表全量状态收敛——批量补记 12 项修复标记（6 列行修复脚本 bug）+ CHANGELOG 汇总
- **review-issues**: P1-24/25/28/29 skills/CI 组状态补记
- **review-issues**: P1-17/18/19/20/21/22 business 组状态补记（均已验证已修）
- **review-issues**: 补记 P0-05/06/03/04/07/09 已修复状态（基于代码+gittest 验证）
- **review**: 补齐修复 commit hash + full_market 端到端验证观察记录
- **skills**: 报告长度硬约束——表格上限 + 折叠披露（P2-03）
- **review**: 元复盘问题清单 + CHANGELOG 汇总 + screener/sector SKILL 指引（P1-02b/P2-01）

### Fixed
- **types**: 新增 CI/pre-commit mypy CLI 层检查（22 个顶层脚本）+ strategy_performance/perf_bench 改从 backtest 子模块精确导入（v2.7 #1 全仓覆盖）
- **types**: chan.py 兼容层加 mypy attr-defined 禁用注释，实现 standalone 零错误（白名单命令保持 chan/ 目录覆盖其逻辑）
- **types**: chan/ 模块 mypy 清零（beichi result dict 显式标注）并纳入白名单，白名单扩至 212 文件（v2.7 #1）
- **types**: mypy 白名单扩至 203 文件（10 目录 + 5 顶层）+ experts/config/dev 清零 + 修复 screener SECTOR_ETFS 静默失效与 dcf 双命名回归（v2.7 #1 收尾）
- **types**: fetchers/business mypy 50 错误清零 + strategies/refresh_pool reexport 配置 + 纳入 CI 白名单（v2.7 #1 扩展）
- **common**: mypy 21 错误清零（连接池/parse_url 标注、哨兵 isinstance、响应 None 守卫、atexit 防御）+ 纳入 CI/pre-commit 白名单（v2.7 #1）
- **technical**: P1-14 swing points 加 past-only confirm 模式 + P1-13/16 状态补记
- **experts**: P1-08 4:1 边界矩阵 + P1-10 verify --quiet + P1-11 zhao_laoge 龙虎榜/龙头排名接入 + 状态补记(P1-06/07/09)
- **fetchers**: P1-02 ths quote 加 is_minimal 标记 + P1-01/03/04/05 状态补记
- P0 组推进——校准公式无信息归零(P0-08)、CI 测试单一来源(P0-13)、sync boundary(P0-15)、权限收紧(P0-01)+状态补记(P0-02/12/14)
- **strategies**: valuation_score——PEG 3 年 CAGR 优先 + PS 真实市值/营收优先，保持双格式兼容（P2-H6）
- **data**: K 线本地缓存验证——get_kline/prefetch_kline_all 已接 common.cache，新增缓存命中测试（P0-01c）
- **portfolio**: cost_source 追溯 + 相关性窗口/显著性 + 行业重叠率（P1-03/P1-04/P2-04）
- **market**: 代码前缀 002/003→sz + macro 来源标注 + beta 置信度 + ETF 覆盖扩展 + 板块归属映射 + 轮动保守建议（P0-02/P0-03/P1-01/P2-02）
- **screener**: watchdog 超时 1800s + full_market 强制两阶段 + 退潮板块过滤（P0-01/P1-02）

### Documentation
- **review-issues**: v2.7 #1 记录 CLI 层 mypy 命令（22 脚本）+ P2-P5 .env.example 入库闭环
- **config**: .env.example 入库（.gitignore 加例外保留真实 .env 忽略）——补全 STOCK_DEBUG/STOCK_SCREENER_DEADLINE，16 个消费 env 变量全部声明，新用户可感知（P2-P5）
- **review-issues**: v2.7 #1 边界既有结论 + P2-P5 env 补齐闭环 + P0-01 阶段进度闭环记录
- **changelog**: 记录 chan/ 包纳入 mypy 白名单（212 文件）
- **changelog**: v2.7 #1 收尾记录——mypy 白名单扩至 203 文件 + screener 主线警告静默失效 bug 修复 + dcf/cyclical 双命名回归
- **review-issues**: v2.7 #4 coverage 评估记录——低 ROI 维持现状
- **review-issues**: v2.7 #1 白名单扩展至 78 文件记录 + CHANGELOG 补录
- **review-issues**: v2.7 #1 标记完成（common/ mypy 21 错误清零 + CI 白名单）+ CHANGELOG 补录
- **review-issues**: P2-P1 标记完成（crud 拆分 4/4）+ CHANGELOG 补 v2.7 #2 与 crud 条目
- **review-issues**: 主表全量状态收敛——批量补记 12 项修复标记（6 列行修复脚本 bug）+ CHANGELOG 汇总
- **review-issues**: P1-24/25/28/29 skills/CI 组状态补记
- **review-issues**: P1-17/18/19/20/21/22 business 组状态补记（均已验证已修）
- **review-issues**: 补记 P0-05/06/03/04/07/09 已修复状态（基于代码+gittest 验证）
- **review**: 补齐修复 commit hash + full_market 端到端验证观察记录
- **skills**: 报告长度硬约束——表格上限 + 折叠披露（P2-03）
- **review**: 元复盘问题清单 + CHANGELOG 汇总 + screener/sector SKILL 指引（P1-02b/P2-01）

### Documentation
- **tasks**: 新增 docs/next-tasks.md——后续任务详细描述与适配场景（P0 experts/ mypy 入库·0.5h 零改动，基于 2026-08-13 实测 MYPYPATH 根因）
- **review-issues**: v2.7 #1 记录 CLI 层 mypy 命令（22 脚本）+ P2-P5 .env.example 入库闭环
- **config**: .env.example 入库（.gitignore 加例外保留真实 .env 忽略）——补全 STOCK_DEBUG/STOCK_SCREENER_DEADLINE，16 个消费 env 变量全部声明，新用户可感知（P2-P5）
- **review-issues**: v2.7 #1 边界既有结论 + P2-P5 env 补齐闭环 + P0-01 阶段进度闭环记录
- **changelog**: 记录 chan/ 包纳入 mypy 白名单（212 文件）
- **changelog**: v2.7 #1 收尾记录——mypy 白名单扩至 203 文件 + screener 主线警告静默失效 bug 修复 + dcf/cyclical 双命名回归
- **review-issues**: v2.7 #4 coverage 评估记录——低 ROI 维持现状
- **review-issues**: v2.7 #1 白名单扩展至 78 文件记录 + CHANGELOG 补录
- **review-issues**: v2.7 #1 标记完成（common/ mypy 21 错误清零 + CI 白名单）+ CHANGELOG 补录
- **review-issues**: P2-P1 标记完成（crud 拆分 4/4）+ CHANGELOG 补 v2.7 #2 与 crud 条目
- **review-issues**: 主表全量状态收敛——批量补记 12 项修复标记（6 列行修复脚本 bug）+ CHANGELOG 汇总
- **review-issues**: P1-24/25/28/29 skills/CI 组状态补记
- **review-issues**: P1-17/18/19/20/21/22 business 组状态补记（均已验证已修）
- **review-issues**: 补记 P0-05/06/03/04/07/09 已修复状态（基于代码+gittest 验证）
- **review**: 补齐修复 commit hash + full_market 端到端验证观察记录
- **skills**: 报告长度硬约束——表格上限 + 折叠披露（P2-03）
- **review**: 元复盘问题清单 + CHANGELOG 汇总 + screener/sector SKILL 指引（P1-02b/P2-01）

### CI/CD
- **types**: 新增 mypy experts 层检查（MYPYPATH=scripts 29 文件全绿，规避根目录 data/ namespace 遮蔽 scripts/data/）——P0-A

### Maintenance
- **ignore**: 忽略运行时缓存 macro_snapshot.json（测试后 git status 不再脏）

### Documentation
- **tasks**: 标记任务 A/D 完成，P0 与 P1-D 收口
- **tasks**: 新增 docs/next-tasks.md——后续任务详细描述与适配场景（P0 experts/ mypy 入库·0.5h 零改动，基于 2026-08-13 实测 MYPYPATH 根因）
- **review-issues**: v2.7 #1 记录 CLI 层 mypy 命令（22 脚本）+ P2-P5 .env.example 入库闭环
- **config**: .env.example 入库（.gitignore 加例外保留真实 .env 忽略）——补全 STOCK_DEBUG/STOCK_SCREENER_DEADLINE，16 个消费 env 变量全部声明，新用户可感知（P2-P5）
- **review-issues**: v2.7 #1 边界既有结论 + P2-P5 env 补齐闭环 + P0-01 阶段进度闭环记录
- **changelog**: 记录 chan/ 包纳入 mypy 白名单（212 文件）
- **changelog**: v2.7 #1 收尾记录——mypy 白名单扩至 203 文件 + screener 主线警告静默失效 bug 修复 + dcf/cyclical 双命名回归
- **review-issues**: v2.7 #4 coverage 评估记录——低 ROI 维持现状
- **review-issues**: v2.7 #1 白名单扩展至 78 文件记录 + CHANGELOG 补录
- **review-issues**: v2.7 #1 标记完成（common/ mypy 21 错误清零 + CI 白名单）+ CHANGELOG 补录
- **review-issues**: P2-P1 标记完成（crud 拆分 4/4）+ CHANGELOG 补 v2.7 #2 与 crud 条目
- **review-issues**: 主表全量状态收敛——批量补记 12 项修复标记（6 列行修复脚本 bug）+ CHANGELOG 汇总
- **review-issues**: P1-24/25/28/29 skills/CI 组状态补记
- **review-issues**: P1-17/18/19/20/21/22 business 组状态补记（均已验证已修）
- **review-issues**: 补记 P0-05/06/03/04/07/09 已修复状态（基于代码+gittest 验证）
- **review**: 补齐修复 commit hash + full_market 端到端验证观察记录
- **skills**: 报告长度硬约束——表格上限 + 折叠披露（P2-03）
- **review**: 元复盘问题清单 + CHANGELOG 汇总 + screener/sector SKILL 指引（P1-02b/P2-01）

### CI/CD
- **types**: 新增 sync_ci_precommit.py——CI↔pre-commit mypy 白名单同步自校验（任务 D，缺失/漂移 exit 1 阻断）
- **types**: 新增 mypy experts 层检查（MYPYPATH=scripts 29 文件全绿，规避根目录 data/ namespace 遮蔽 scripts/data/）——P0-A

### Documentation
- **tasks**: 任务 B 进展标记——CI coverage 双 step + technical 89.9% 达标
- **tasks**: 标记任务 A/D 完成，P0 与 P1-D 收口
- **tasks**: 新增 docs/next-tasks.md——后续任务详细描述与适配场景（P0 experts/ mypy 入库·0.5h 零改动，基于 2026-08-13 实测 MYPYPATH 根因）
- **review-issues**: v2.7 #1 记录 CLI 层 mypy 命令（22 脚本）+ P2-P5 .env.example 入库闭环
- **config**: .env.example 入库（.gitignore 加例外保留真实 .env 忽略）——补全 STOCK_DEBUG/STOCK_SCREENER_DEADLINE，16 个消费 env 变量全部声明，新用户可感知（P2-P5）
- **review-issues**: v2.7 #1 边界既有结论 + P2-P5 env 补齐闭环 + P0-01 阶段进度闭环记录
- **changelog**: 记录 chan/ 包纳入 mypy 白名单（212 文件）
- **changelog**: v2.7 #1 收尾记录——mypy 白名单扩至 203 文件 + screener 主线警告静默失效 bug 修复 + dcf/cyclical 双命名回归
- **review-issues**: v2.7 #4 coverage 评估记录——低 ROI 维持现状
- **review-issues**: v2.7 #1 白名单扩展至 78 文件记录 + CHANGELOG 补录
- **review-issues**: v2.7 #1 标记完成（common/ mypy 21 错误清零 + CI 白名单）+ CHANGELOG 补录
- **review-issues**: P2-P1 标记完成（crud 拆分 4/4）+ CHANGELOG 补 v2.7 #2 与 crud 条目
- **review-issues**: 主表全量状态收敛——批量补记 12 项修复标记（6 列行修复脚本 bug）+ CHANGELOG 汇总
- **review-issues**: P1-24/25/28/29 skills/CI 组状态补记
- **review-issues**: P1-17/18/19/20/21/22 business 组状态补记（均已验证已修）
- **review-issues**: 补记 P0-05/06/03/04/07/09 已修复状态（基于代码+gittest 验证）
- **review**: 补齐修复 commit hash + full_market 端到端验证观察记录
- **skills**: 报告长度硬约束——表格上限 + 折叠披露（P2-03）
- **review**: 元复盘问题清单 + CHANGELOG 汇总 + screener/sector SKILL 指引（P1-02b/P2-01）

### Testing
- **technical**: 补 62 条评分/信号/涨跌停分支测试（technical 覆盖率 75.1%→89.9%）+ CI 核心目录覆盖率报告（任务 B，缓冲期仅报告）+ 清理 .coveragerc 过期 omit
- **circuit-breaker**: 新增 14 项确定性测试固化半开窗口期节流语义（v2.7 #2）
- **portfolio**: 健康检查测试注入临时持仓，隔离真实用户 portfolio.json 数据耦合

### Testing
- **data**: 补 chip/event/flow/zt/market_snapshot/pool 子域测试
- **data**: 补 data 域转换函数与 helpers 包装测试
- **coverage**: 补 common/config/monitor/circuit_breaker/fetcher/validators 边界测试
- **technical**: 补 technical 剩余模块分支测试并修复 wave_state 下跌浪不可达 bug
- **technical**: 补 62 条评分/信号/涨跌停分支测试（technical 覆盖率 75.1%→89.9%）+ CI 核心目录覆盖率报告（任务 B，缓冲期仅报告）+ 清理 .coveragerc 过期 omit
- **circuit-breaker**: 新增 14 项确定性测试固化半开窗口期节流语义（v2.7 #2）
- **portfolio**: 健康检查测试注入临时持仓，隔离真实用户 portfolio.json 数据耦合

### Maintenance
- **ignore**: 移除对运行时缓存 macro_snapshot.json 的 git 追踪
- **ignore**: 忽略运行时缓存 macro_snapshot.json（测试后 git status 不再脏）

## [1.22.0] - 2026-08-28（工程化重构：死代码清理 + technical 冲突解决 + manager 拆分 + CLI 统一 + 市场状态统一 + CI 纳入 e2e/dispatch）

> 依据 2026-08-28 全项目审查（代码架构 / 测试 CI / 文档一致性三维度），
> 修复优化方案列出的 P0/P1/P2 全部问题，全量测试 2271 passed。

### Changed
- **portfolio**: 删除死代码 `daily_report.py`（423 行）+ `performance.py`（348 行）；
  `manager.py` 拆分 `health_report` 系到 `portfolio/health_report.py`（1391→680 行），
  manager 保留同名方法 thin wrapper，方法签名不变
- **technical**: 解决 `technical.py` vs `technical/` 同名包冲突——`TechnicalInput`/`_compute_all`
  下沉到 `technical/analyzer.py`，`portfolio/manager.py` 删除 importlib hack
- **cli**: 29 个顶层脚本 CLI 统一到 `common/cli_base.create_parser`（统一
  `-j/--json/--sources/--no-cache/--debug`）；monitor/market_breadth 因特殊 `--json` 保留原 argparse
- **market**: 统一市场状态检测——新增 `experts/market_detector.classify_market_state()`
  唯一权威，`technical/scoring.detect_market_environment` 与 `market_breadth.get_market_state`
  均委托它（词汇各自映射：牛→强势/主升、熊→弱势/退潮）
- **ci**: test-suite.yml 纳入 e2e(62)+test_dispatch(21) 测试（88 个测试点 CI 不再跳过）、
  `-x`→`--maxfail=10`、去重重复 contracts、覆盖率门槛 21→30
- **docs**: 数据源数量统一（27/28→35 个 fetcher 类）、因子维度统一（6/五因子→9）、
  skill 数量 13→12、debate 人数 4→5；README 专家表重写为 active 8 人；CLAUDE.md 版本同步

### Added
- **tests/unit/test_core_scripts.py**: 核心脚本单测 11 个（quote/events/chip/market_anchor 纯函数）
- **ci**: e2e 与 dispatch 测试纳入全量测试（此前 CI 永不运行）

### Removed
- `portfolio/daily_report.py`（423 行，全仓零引用）
- `portfolio/performance.py`（348 行，功能已被 health_report + analytics 取代）
- `screening_service.merge_phase_parts`（未使用函数）
- `tests/conftest.py mock_http_get`（死 fixture）

## [1.21.1] - 2026-08-27（策略复盘落地：双池 OOS 验证 + ATR 止损/移动止盈 + 自校准最小池 + 权重优化跨窗口验证 + 技术模块审查修复）

> 依据 2026-08-26 深度复盘（`docs/archive/reviews/backtest-philosophy-review-2026-08-26.md`）：
> 210 池凯利 f 全负 vs 55 池 OOS 全正，单池验证无统计意义；盈亏比 <1 是负期望根源；
> 442 条自校准记录 441 条在小池上无区分度；60 日单窗口权重优化过拟合。
>
> 依据 2026-08-27 技术模块审查（`docs/archive/reviews/technical-module-review-2026-08-27.md`）：
> SKILL.md 声明与实现 3 处硬冲突（缠论默认/RSI 三周期/guardrail）、突破检测集成
> 死代码、KDJ 钝化降权未落地、市场环境单日标签过强。

### Added
- **strategies/oos_validation**: `evaluate_multi_pool()` 双池联合判定——每个池都满足
  `evaluate_oos` 阈值才升级 `oos_verified`，任一池不达标保持 `in_sample` 并点名未达标池；
  `save_oos_result` 增加 `pool_type` 参数，结果按池累积到 JSON 的 `pools` 嵌套结构
- **multi_stock_backtest**: 新增 `--pool-type`（default/large）与 `--require-all-pools`
  参数——双池分别跑后联合判定，防止"选一个对自己有利的池"刷验证
- **backtest/engine**: `_calc_atr()`（真实波幅均值）+ `_calc_return_with_stop_loss`
  可选 `atr_multiplier`（ATR 自适应止损，波动率归一）与 `trailing_pct`（移动止盈，
  收盘确认触发）；`SimContext`/`run_backtest`/`WalkForwardConfig` 全链路透传，
  **默认 None 保持固定 -8%/+20% 行为不变**
- **strategy_performance**: `MIN_POOL_SIZE = 30` 最小池强制——小池记录直接拒绝
  （ValueError），record 增加 `window_start` 字段
- **backtest/cli**: `optimize_weights` 跨窗口验证（默认开）——best_weights 过
  60/120/240 三窗口，全正收益才 `robust=True`；CLI 新增 `--validate` / `--no-validate`
- **technical/rsi**: `rsi_features` 增加 `rsi6`/`rsi12`/`rsi24` 三档参考（主键 rsi/
  signal/zone_desc 行为不变），report 层渲染多周期——SKILL.md "6/12/24 三周期"声明落地

### Fixed
- **technical/trend**: 突破检测集成死代码修复——`support_resistance` 新增
  `recent_swing_highs`/`breakout_target`（现价下方摆动高点），`technical.py` 改传
  `breakout_target`，"突破确认(放量)"分支经真实调用链可达（原实现传恒在现价上方的
  `nearest_resistance`，该分支不可达且单测硬编码函数掩盖）
- **technical/signals + scoring**: KDJ 钝化降权落地——钝化时超买/超卖信号不入
  buy/sell 列表（报告层"暂停参考"声明对齐），`_score_kdj` 超买/超卖档位乘 0.5
  降权；金叉/死叉纯趋势信号不受影响
- **technical/scoring**: `detect_market_environment` 单日涨跌不再直接定性
  "牛市/熊市"——降级为"强势/弱势"（权重值与默认一致，语义更准确），新增
  `_MARKET_WEIGHT_ADJUSTMENTS_DEFAULT["强势"/"弱势"]`
- **technical/pipeline**: `compute_indicators` 过滤口径对齐 `core.filter_records`
  五字段（open/high/low/close/volume 全 > 0），消除两条消费路径 K 线条数不一致
- **screener**: 新增 `--analyze` / `--analyze-top` 一键深度分析——筛选完成后对
  Top N 候选逐一执行五层分析（调 scripts/stock.py，单只失败不中断），SKILL 声明恢复
- **sector_etf_strength + market_anchor**: 轮动位次上升/下降名单方向完全颠倒
  （rank_delta 正=上升却取负值入 risers）+ 渲染二次取反 → 修正排序与渲染符号；
  轮动阈值统一 ≥2.5（原 2.5/3/3 三处不一致）
- **market_anchor**: `new_high_low_ratio` 硬编码 1.0 致牛市/熊市/冰点 regime 分支
  不可达 → 用涨跌家数比近似；`to_markdown` 的 `vs_portfolio=None` 崩溃 → 守卫
- **sentiment + market_breadth**: 非交易日 akshare 空涨停池返回全 0 无降级标记 →
  周末/节假日误报"退潮" → akshare 空池走东财兜底 + breadth 全零视为降级
- **sector_summary**: 东财 `data=null` 时 AttributeError 击穿降级路径（CLI 崩溃）
  → 空 dict 守卫 + except 扩展；ths `int(nan)` ValueError → `_finite` 防护
- **sector**: 代码前缀推断 "300" 遮蔽 "300750"（宁德时代误判科技）→ 按前缀长度
  降序匹配；支持 bj 前缀（北交所）
- **sector_momentum**: `ret_5d` 标签在 days≠5 时值与标签错位 → 动态 `ret_{days}d`
  + days 字段（days=5 时键名不变，下游兼容）
- **portfolio/manager**: quotes_missing 判定过宽（dict 非空即视为有行情）→ 任一
  持仓缺报价即缺失；cost=0（未知成本价）行级 pnl/pnl_pct 置 None；停牌（price=0）
  pnl_pct 置 None（原 0.0 与 pnl=None 矛盾）；watchlist 5 档分级改用原始值比较
  （5.004% 舍入 5.0 误判边界）；check_concentration 补 top5_limit（前5大≤70%）
- **portfolio/crud**: add_position 拒绝 cost<0/quantity<=0（cost=0 保留），
  update_position 同（quantity 仅显式传入时校验）；tag/untag 补 oplog
- **portfolio/analytics**: risk_summary 改用真实 `position_var_summary`（原 import
  不存在的函数恒降级）
- **portfolio/brinson**: BrinsonResult 加 note 字段，占位归因如实标注（组合收益
  按 0 计原因）
- **regime/overlay**: blend_rule 键是策略 ID 而 weights 只带中文 label → BEAR/PANIC
  混合规则恒不触发（死代码）→ ID↔label 映射匹配（实测混合生效）
- **backtest/cli**: `optimize_weights` 全因子网格（原只取 4 因子，volatility/chip/
  dividend/event 合计 34% 权重被置零）
- **backtest/engine**: ① 指数级 regime 判定接线（v2.8 的 `_fetch_index_bars_for_backtest`
  /`_classify_regime_from_index` 此前无调用方，主路径用个股 bars 误判 regime）——
  指数 bars + current_day 截断（严格无前瞻）；② P1-2 评分同源化——momentum 改用
  `factors.momentum.momentum_score`（features 从 technical.pipeline 构造）、删 quality
  ×0.85 系数、删除自研 `_compute_momentum_from_bars`，回测 6 因子与 screener 同源
- **factors/quality**: 财务数据缺失（fin={}）时返回中性 50（原负债率 0 被当最优
  产出误导低分 12）
- **portfolio**: update_watch 目标价 0 = 清空（原拒绝导致无法清除）+ oplog 记
  update_watch；classifier 死赋值清理
- **backtest/metrics + cli**: 年化收益率与卡玛比率补全输出——`annualized_return` 此前
  计算但不进返回 dict、`calmar_ratio` 文本模式不渲染（SKILL 声称 11 项指标缺 2 项）；
  现 metrics 加 `annualized_return_pct` 键，cli 文本输出加年化收益率 + 卡玛比率
- **data/lhb**: 新增 CLI 入口（`python3 scripts/data/lhb.py <code> [--days N] [-j]`）——
  SKILL.md 声明的龙虎榜查询命令此前不存在（纯库模块无 main）

### Tests
- **unit**: 新增 24 项测试——`test_atr_stop.py`（13：ATR 计算/止损触发/移动止盈收盘确认/
  默认行为回归）、`test_strategy_performance_minpool.py`（4）、`test_optimize_cross_window.py`（3）、
  `test_oos_validation.py` 追加 `TestEvaluateMultiPool`（4）
- **unit**: 技术模块审查修复 10 项——`TestRsiMultiPeriod`（4）、`TestBreakoutCheck`
  集成用例（2：全链路突破确认 + 无摆动高点跳过）、`TestKdjDunhuaDowngrade`（4：
  钝化抑制卖出/结构化信号同步/非钝化保留/钝化降权）；市场环境断言更新为强势/弱势

### Documentation
- **strategy-validation**: 升级条件改为双池一致（55 大池池 + 210 sector 池），
  记录 2026-08-26 实测证据与自校准最小池规则
- **analysis**: 复盘报告追加"实施记录"章节（建议 → 落地文件 → 测试数）
- **stock-technical SKILL**: 声明对齐实现——缠论改为 `--classify` 启用（删除不存在的
  `--chan`）、RSI 三周期口径、本土战法 7 种（补断板反包）、`--quick` 描述范围、
  guardrail 改为"不输出买卖建议（仅信号）"、版本号 1.21.0 → 1.21.1
- **archive/reviews**: 新增技术模块审查报告 `technical-module-review-2026-08-27.md`
- **skills 横切对齐（12 个 skill）**: stock 缠论 gating 说明/短线投票均分驱动/字段数
  16/ETF 22/龙虎榜 7 日与东财源；portfolio 与 portfolio-web 的 `--no-open` 方向修正 +
  删除不存在的 `--stop/--status`；screener 硬过滤阈值对齐 limits.yaml（3000/1000 万、
  20/10 亿）、删除不存在的 `--analyze`、主题池 ~280、分数表 16 列、策略标签统一
  "量价动量"；sector ETF 22
- **CHANGELOG**: 本版本段
- **archive**: 归档 superpowers/specs 两个 2026-06 设计文档到 `archive/designs`（improvement-roadmap + skill-workflow-optimization），INDEX.md §7 归档段补 2 行
- **refactor**: 清理审查编号引用（P#-#/WP# 约 430 处）——scripts/tests/docs/skills/experts 注释与 docstring 中的会话追溯编号，保留事实描述；保留代码标识符与 CHANGELOG 历史快照
- **cleanup**: 清理 AI 会话痕迹——本机路径引用（SKILL.md 工作目录提示）、过程叙事（test_skill_index_code）、断链软链（docs/src/implementation-plan.md 删除 + methodology.md 修复）、空目录

## [1.21.0] - 2026-08-20（OOS 验证状态机 + sync_skill_count 接入 pre-commit + multi_stock_backtest --update-validation + strategy-validation.md + experts-ARCHITECTURE.md）

### Added
- **strategies**: OOS 验证状态机（双层架构——registry 默认 in_sample + `data/strategy_oos_validation.json` 运行时覆盖层），新文件 `scripts/strategies/oos_validation.py`，registry 内 6 策略的 `STRATEGY_VALIDATION` 映射（commit 28af39e）
- **strategies**: registry `_attach_validation` 透传验证状态到 screener JSON（commit e2547d7）
- **backtest/cli**: `_attach_validation` 统一透传 `_validation_status` / `_validation_note` / `win_rate_pct` / `n_stocks`（commit 45e05df）
- **multi_stock_backtest**: 新增 `--update-validation` 参数——跑完自动写 `data/strategy_oos_validation.json`，升级 STRATEGY_VALIDATION 默认 in_sample → oos_verified（commit 5111ef5）
- **dev/sync**: `scripts/dev/sync_skill_count.py` 新增——校验 skill 数量在 CLAUDE.md / README.md / docs/product-architecture.md 三处一致（commit f373f68）
- **expert**: `xu_xiang` PE 占位注释修正为设计选择（commit 1abdcec）

### Tests
- **strategies**: 加 20 项 OOS 状态机单元测试——`tests/unit/test_oos_validation.py`（commit 29913cf）

### Documentation
- **methodology**: 新增 `docs/strategy-validation.md`——状态机使用文档（升级阈值 n_stocks ≥ 30 + win_rate ≥ 50 + total_return > 0）（commit 364c66c）
- **experts**: 新增 `experts/ARCHITECTURE.md`——确立独立子系统边界（commit fd2f7fb）
- **contributing**: CHANGELOG 粒度规则写入 §4.1（commit 45a6c19）
- **portfolio**: SKILL.md 顶部加 API 契约段（commit 7e02d20）
- **CLAUDE**: 同步 OOS 状态机到 CLAUDE.md + `__init__.py` + 运行入口（commit 4e491cf）
- **CLAUDE**: watchdog deadline 600→1800 与实际默认同步（commit 92b47c6）
- **README**: 脱营销措辞，事实化重述（commit 7fa0fc1）
- **dev-guide**: 移除 Round 11 T3/T19 内部 session 编号（commit bebe1c9）

### CI/CD
- **sync**: `sync_skill_count.py` 接入 pre-commit + GitHub Actions 镜像（commit 2da36a4）

### Maintenance
- **scripts**: 精确化 `calibration_sync.py` 临时文件注释（commit cac7b15）
- **cleanup**: 删除运行时产物 + 收紧 .gitignore（commit b42df25）
- **cleanup**: 修剪 4 处代码层 author-side 泄漏（commit 9b3d9b5）
- **cleanup**: 重写 10 处 grill-me 报告内联引用为设计意图（commit b787756）
- **archive**: 分层归档 22 份历史文档 + 清理 docs/methodology.md 重复（commit 454a3f9）
- **archive**: 归档 review-issues/review-verification/implementation-plan-2026-q3-q4 三份设计文档（commit 3aa4986）
- **archive**: 归档 grill-me-positioning-2026-08-20 项目定位压力测试报告（commit e40fb06）
- **skills**: 修剪 14 处 auditor session voice 泄漏（commit 84e1ada）
- **skills**: 重写 14 处 docstring/skills 中的"第 N 轮审查"措辞为版本锚定（commit 84e1ada）
- **skills**: portfolio/portfolio-web/portfolio-natural 三 SKILL.md 互链注释（commit 88b7414）
- **sync**: 统一 CLAUDE.md/README/产品架构 三处数字不一致（commit bb1bdba）
- **trim**: CHANGELOG.md 5 处「session voice」元描述重写为字面陈述（commit 4e86f93）
- **trim**: baofeng 报告 5 处「本轮」重写为日期锚定（commit 509644e）
- **trim**: experts/scripts 13 处「第六轮审查」重写为版本锚定（commit 988fe96）

## [1.20.1] - 2026-08-12（screener 整体任务 watchdog + sector_summary CLI + CI 黑块修复 + 板块授权 + 数据快照）

### Added
- **screener**: 整体任务超时 watchdog + 新增 sector_summary CLI（akshare 同花顺 + 东财 push2 + sector_etf 拼接三级降级）
- **sector**: 板块涨跌幅排行榜 v1.20.1（`python3 scripts/sector_summary.py -j --top 30`），覆盖度高于 sector_etf.csv 的 15 个 ETF

### Fixed
- **ci**: black 19 个文件格式修复（CI 镜像 Python 3.12 下 AST 解析更严）
- **ci**: ruff F601 重复 dict key 修复（`portfolio/manager.py` 稀土条目去重）
- **ci**: ruff F821 未定义名称修复（`test_notification_manager.py` 顶部提前 import）
- **skills**: sector 授权 sector_summary（CI allowed-tools 收紧回归）
- **docs**: 指数代码映射修复 + monitor scanner 缺失回填

### Maintenance
- **data**: 刷新 macro_snapshot.json 数据快照（2026-08-11/12）
- **release**: v1.20.0 → v1.20.1 同步（package.json + plugin.json + marketplace.json + 12 个 SKILL.md + methodology.md + pyproject.toml + README + product-architecture + tests）

### Changed
- **cleanup**: 修剪 4 处代码层 author-side 泄漏

### Documentation
- **skills**: 重写 14 处 docstring/skills 中的"第 N 轮审查"措辞为版本锚定

### Maintenance
- **cleanup**: 删除运行时产物 + 收紧 .gitignore

### Documentation
- **archive**: 分层归档 22 份历史文档 + 清理 docs/methodology.md 重复
- **skills**: 重写 14 处 docstring/skills 中的"第 N 轮审查"措辞为版本锚定

### Documentation
- **archive**: 归档 review-issues/review-verification/implementation-plan-2026-q3-q4 三份设计文档
- **sync**: 同步 OOS 状态机到 CLAUDE.md + __init__.py + 运行入口
- **cleanup**: 重写 10 处 grill-me 报告内联引用为设计意图
- **methodology**: 新增 strategy-validation.md + 修 README bad link
- **CLAUDE**: 补充 multi_stock_backtest --update-validation 用法
- **experts**: 新增 ARCHITECTURE.md 确立独立子系统边界
- **contributing**: CHANGELOG 粒度规则写入 §4.1
- **portfolio**: SKILL.md 顶部加 API 契约段
- **README**: 脱营销措辞，事实化重述
- **CLAUDE**: watchdog deadline 600→1800 与实际默认同步
- 重写 4 处"本轮审查"/"reviewer narration"措辞为版本锚定
- **dev-guide**: 移除 Round 11 T3/T19 内部 session 编号
- **archive**: 分层归档 22 份历史文档 + 清理 docs/methodology.md 重复
- **skills**: 重写 14 处 docstring/skills 中的"第 N 轮审查"措辞为版本锚定

### Testing
- **strategies**: 加 20 项 OOS 状态机单元测试

### CI/CD
- **sync**: sync_skill_count.py 接入 pre-commit + GitHub Actions 镜像

### Maintenance
- **scripts**: 精确化 calibration_sync.py 临时文件注释
- **cleanup**: 删除运行时产物 + 收紧 .gitignore

### Other
- **strategies**: 加 OOS 验证状态机（默认值 + JSON 覆盖层）
- **sync**: 加 sync_skill_count.py 校验 skill 数量三处一致
- **backtest/cli**: 加 _attach_validation 统一透传验证状态
- **strategies/registry**: 加 STRATEGY_VALIDATION + screener 透传
- **xu_xiang**: 修正 PE 占位注释为设计选择

### Documentation
- **archive**: 归档 grill-me-positioning-2026-08-20 项目定位压力测试报告
- **skills**: portfolio/portfolio-web/portfolio-natural 三 SKILL.md 互链注释
- **sync**: 统一 CLAUDE.md/README/产品架构 三处数字不一致
- **archive**: 归档 review-issues/review-verification/implementation-plan-2026-q3-q4 三份设计文档
- **sync**: 同步 OOS 状态机到 CLAUDE.md + __init__.py + 运行入口
- **cleanup**: 重写 10 处 grill-me 报告内联引用为设计意图
- **methodology**: 新增 strategy-validation.md + 修 README bad link
- **CLAUDE**: 补充 multi_stock_backtest --update-validation 用法
- **experts**: 新增 ARCHITECTURE.md 确立独立子系统边界
- **contributing**: CHANGELOG 粒度规则写入 §4.1
- **portfolio**: SKILL.md 顶部加 API 契约段
- **README**: 脱营销措辞，事实化重述
- **CLAUDE**: watchdog deadline 600→1800 与实际默认同步
- 重述 4 处 session voice 与 reviewer narration
- **dev-guide**: 移除 Round 11 T3/T19 内部 session 编号
- **archive**: 分层归档 22 份历史文档 + 清理 docs/methodology.md 重复
- **skills**: 修剪 14 处 auditor session voice 泄漏

### Documentation
- **trim**: CHANGELOG.md 5 处「session voice」元描述重写为字面陈述
- **trim**: baofeng 报告 5 处「本轮」重写为日期锚定
- **trim**: experts/scripts 13 处「第六轮审查」重写为版本锚定
- **archive**: 归档 grill-me-positioning-2026-08-20 项目定位压力测试报告
- **skills**: portfolio/portfolio-web/portfolio-natural 三 SKILL.md 互链注释
- **sync**: 统一 CLAUDE.md/README/产品架构 三处数字不一致
- **archive**: 归档 review-issues/review-verification/implementation-plan-2026-q3-q4 三份设计文档
- **sync**: 同步 OOS 状态机到 CLAUDE.md + __init__.py + 运行入口
- **cleanup**: 重写 10 处 grill-me 报告内联引用为设计意图
- **methodology**: 新增 strategy-validation.md + 修 README bad link
- **CLAUDE**: 补充 multi_stock_backtest --update-validation 用法
- **experts**: 新增 ARCHITECTURE.md 确立独立子系统边界
- **contributing**: CHANGELOG 粒度规则写入 §4.1
- **portfolio**: SKILL.md 顶部加 API 契约段
- **README**: 脱营销措辞，事实化重述
- **CLAUDE**: watchdog deadline 600→1800 与实际默认同步
- 重述 4 处 session voice 与 reviewer narration
- **dev-guide**: 移除 Round 11 T3/T19 内部 session 编号
- **archive**: 分层归档 22 份历史文档 + 清理 docs/methodology.md 重复
- **skills**: 修剪 14 处 auditor session voice 泄漏

### Fixed
- **ci**: setup-test action.yml 补装运行时依赖,修复 v1.21.0 release workflow 失败

### Added
- **backtest**: v1.21.1 双池OOS门槛 + ATR止损/移动止盈 + 自校准最小池 + 权重跨窗口验证

### Documentation
- **archive**: 归档 backtest-philosophy-review 到 archive/reviews + 清理会话引用
- **archive**: grill-me-positioning-2026-08-20.md 路径调整到 docs/archive/reviews/
- **trim**: grill-me 报告 1 处「本次重构」重写为 v1.16.0 版本锚定

### Added
- **screener**: --analyze 一键深度分析（筛选后对 Top N 逐一执行五层分析）
- **backtest+lhb**: 年化收益率/卡玛比率输出 + 龙虎榜 CLI 查询入口
- **technical**: v1.21.1 技术模块审查修复 — RSI 三周期 + 突破检测修复 + KDJ 钝化降权 + 市场强势/弱势标签 + pipeline 过滤口径
- **backtest**: v1.21.1 双池OOS门槛 + ATR止损/移动止盈 + 自校准最小池 + 权重跨窗口验证

### Fixed
- **portfolio**: health_report_markdown totals 字段为 None 时格式化崩溃（CI 真实数据暴露）
- **scripts**: release.sh 测试文件路径过时——test_skill_metadata.py 改为 tests/contracts/test_skill_metadata_sync.py
- **backtest**: P1-2 回测与筛选评分同源化——momentum 改用 factors + 删 0.85 系数
- **backtest+screener+portfolio**: 剩余缺口推进——regime 混合/权重优化/指数级接线/质量缺失中性/watchdog 文档/watch 目标价清空
- **backtest**: walk-forward 假外样本修复——窗口边界传给回测引擎
- **stock+experts+chan**: 逻辑层审查修复——空输入满仓/技术降级掩盖/盘整背驰/短线单组投票
- **portfolio**: update_position quantity 校验只在显式传入时生效（未传不拦截）
- **portfolio+market+sector**: P2 遗留修复——CRUD 校验/停牌 pnl/tag oplog/轮动阈值统一/死声明清理
- **portfolio**: 深度审查修复——quotes_missing 失真/cost=0 虚假盈利/risk_summary 死集成/top5 死参数/归因占位标注/自选舍入
- **market+sector**: 深度审查修复——轮动方向颠倒/regime 硬编码/非交易日误报退潮/降级崩溃/渲染守卫
- **test**: portfolio_health 3 个测试 fixture 化——不再依赖真实用户持仓文件
- **technical**: structured KDJ 信号同步钝化抑制（与字符串信号一致）

### Changed
- **scripts**: 清理审查编号引用（P#-#/WP# 约 430 处）

### Documentation
- 记录 v1.21.1 清理工作（归档/编号清理/会话痕迹）+ gitignore securities_codes
- **archive**: 归档 superpowers/specs 设计文档 + 清理会话痕迹
- CHANGELOG v1.21.1 段补剩余缺口修复记录（regime 混合/全因子优化/指数级接线/评分同源/watch 清空）
- 归档第三轮逻辑层审查报告（screener/backtest/stock/chan/experts + walk-forward 假外样本已知缺口）
- CHANGELOG v1.21.1 段补深度审查修复记录（--analyze/轮动/regime/非交易日/portfolio 4 项）
- CHANGELOG v1.21.1 段补横跨审查修复记录（backtest 指标/lhb CLI/12 skill 声明对齐）
- **skills**: 横切声明对齐——12 个 skill 的 SKILL.md 与代码实现一致性修复
- **technical**: 技术模块审查报告归档 + CHANGELOG v1.21.1 段补充
- **archive**: 归档 backtest-philosophy-review 到 archive/reviews + 清理会话引用
- **archive**: grill-me-positioning-2026-08-20.md 路径调整到 docs/archive/reviews/
- **trim**: grill-me 报告 1 处「本次重构」重写为 v1.16.0 版本锚定

### Testing
- **backtest+portfolio**: 补修复测试锁定（7 项）+ add_watch 双通道透传

### Maintenance
- **config**: scoring.yaml market_weights 键对齐代码状态机（牛市/熊市 → 强势/弱势）
- **release**: v1.21.0 → v1.21.1 版本号同步（22 处 manifest）+ stock-technical SKILL 声明对齐

### Other
- Merge remote-tracking branch 'origin/main'

### Changed
- **scripts**: 死代码清理 + technical/manager 拆分 + CLI 统一 + 市场状态统一

### Documentation
- CHANGELOG v1.22.0 段——工程化重构记录
- docs/src 文档拆分——skill 文档独立 + 用户指南/README 更新
- 精简 9 个 SKILL.md 指令——瘦身降 token + 日内T过滤器外移

### Maintenance
- bump version to 1.22.0

### Fixed
- **scripts**: market_breadth 补项目根到 sys.path

### Documentation
- **stock**: 修复日内T过滤器字段路径与阈值对齐
- CHANGELOG 补 v1.22.1 发布条目

### Testing
- **coverage**: 删除 v2.7 凑覆盖率测试文件，校准 FRAMEWORK 门禁说明

### CI/CD
- 清理陈旧 docs/next-tasks.md 引用与任务 B/D 代号

### Maintenance
- **scripts**: 清除注释中的 Sprint/Phase/P0 内部排期标记
- 删除一次性 AI 生成报告产物（baofeng 完整分析 + 202506 汇总）

### Added
- **chip**: add cost-distribution (chip) analysis dimension

### Fixed
- **chip**: align the batch table by terminal display width
- **docs**: make the script catalog a managed region and gate it in CI
- **scripts**: repair the 8 CI smoke-test failures
- **scripts**: market_breadth 补项目根到 sys.path

### Maintenance
- **repo**: unify black formatting to 120 columns and pin the version
- **scripts**: 清除注释中的 Sprint/Phase/P0 内部排期标记
- 删除一次性 AI 生成报告产物（baofeng 完整分析 + 202506 汇总）

### Fixed
- **lint**: declare the ruff rule set explicitly and pin the version
- **chip**: align the batch table by terminal display width
- **docs**: make the script catalog a managed region and gate it in CI
- **scripts**: repair the 8 CI smoke-test failures
- **scripts**: market_breadth 补项目根到 sys.path

### Maintenance
- **ci**: remove the failing GitHub Pages docs workflow
- **repo**: unify black formatting to 120 columns and pin the version
- **scripts**: 清除注释中的 Sprint/Phase/P0 内部排期标记
- 删除一次性 AI 生成报告产物（baofeng 完整分析 + 202506 汇总）

### Fixed
- **technical**: pattern signal dedup, truncation disclosure, BOLL open state, stale-data warning
- **portfolio**: remove 4 dead module-level functions left by the v1.21.2 split
- **strategy**: return a copy from get_strategy to protect the global registry

### Documentation
- **archive**: add the 2026-10-19 technical indicator and module retest reviews
- **sync**: fix cross-document number drift from the 2026-10-19 retest review

### Maintenance
- **release**: bump version to 1.23.1 (sync_version)

### Other
- merge: integrate CI CHANGELOG auto-update

### Fixed
- **fetchers**: ths limit-up timestamps forced to Asia/Shanghai

### Other
- merge: timezone fix for release v1.24.0
- merge: integrate CI CHANGELOG auto-update

### Fixed
- **technical-indicators**: swing-low coords, macd contract, streak threshold
- **sentiment,chip**: IC zero-sample warning, tier priority, snapshot pollution
- **technical**: beichi direction, report None-crash, market state authority
- **backtest**: realistic fill prices, benchmark off-by-one, IS/OOS symmetry
- **chan**: coordinate-system, feature-sequence segments, bi-level zhongshu
- **ux**: verdict-aligned emoji, pattern repr, star ratings, misc P2
- **sentiment**: unify panel cache semantics, add limit_down_count, honest labels
- **ux**: PyYAML install guard, sandwich errors, uninstall.sh, disclaimer footers
- **finance**: report-period scaling, precise disclosure deadlines, wire IC consumer
- **factor-ic**: cross-sectional daily IC instead of pooled correlation
- **screener**: sentiment reference column now carries real values
- **regime**: eliminate sentiment look-ahead and make sentiment observable in backtest

### Documentation
- **chan**: v1.27.0 release notes, algorithm spec, version sync
- **experts**: quarterly review of user/visual expert archives
- **user-p1**: reconcile drift, broken links, banned phrasings, v1.26 discoverability

### Changed
- **chip**: memoize holder data; unblock CI backtest timeout

### Added
- **oos**: universe fingerprint per pool record, audit line in joint verdict
- **research**: receivables YoY completes the mine-risk signal set
- **research**: mine-risk data source for goodwill and pledge ratios
- **experts**: wire run_debate into a production CLI, closing the calibration loop
- **experts**: add abstain path and distinguish missing data from bad data

### Fixed
- **sector**: align em clist call with fltt=2, drop x100 rescale
- **quality**: derive non-recurring gain from existing fields; test+wire dupont
- **backtest**: disclose holding-window caliber in multi_stock report
- **market**: liquidity estimate uses share-unit volume, clarify em f3 caliber
- **market**: treat failed market breadth as unavailable, not zero (1.31.0)
- **screener,backtest**: align skill docs with CLI, surface OOS status in text mode
- **portfolio**: valid screener strategy hints, drop dead tag tables, honest web flags
- **research,learn**: DCF edge guards, neutral scoring for missing data, caliber doc sync
- **portfolio**: wire guardrails hard-block into add_position
- **sector**: apply --sector filter before Top-N truncation
- **portfolio-web**: rebuild CORS origin allowlist from the actual bound port
- **portfolio**: skip zero-weight buckets in brinson attribution
- **cli**: restore 6 argparse flags dropped from refresh_pool main in 6e399c3
- **stock**: separate backtest failure from zero stats, align kline filter caliber
- **portfolio**: never persist example-fallback data into real portfolio files
- **experts**: exempt financial industry from generic leverage/ROE thresholds
- **experts**: treat degraded market breadth as unavailable, not as zero
- **experts**: separate synthetic samples, prevent sample loss, wire reasoning chain
- **experts**: harden public APIs, untrack runtime calibration file, sync docs
- **experts**: guard None market fields in scoring, lock debate loop invariants
- **experts**: restore sub-score paths and industry-aware PE percentile
- **experts**: unify calibration formulas, guard file integrity, fix market fail-safe
- **experts**: align abstain handling, risk channels and fallback weighting
- **experts**: escape table cells and apply compliance rewrites in formatter
- **experts**: cover long-horizon calibration window, judge cautious directions
- **experts**: stop dropping experts when group field is partially missing
- **experts**: correct dimension normalization direction, merge YAML weights

### Changed
- **contracts**: converge stock/technical schemas onto real CLI output

### Documentation
- **market**: full-mode fetch order dedup, 429 semantics, stale-fixture policy
- **skills**: align contracts and catalogs with actual CLI behavior
- **experts**: correct documentation drift across README/decide/ARCHITECTURE

### Testing
- **experts**: lock v1.26.0 P1 audit fixes as invariants
- **experts**: lock v1.26.0 audit fixes as invariants

### Maintenance
- bump version to 1.32.0

### Other
- Merge CI auto CHANGELOG update (d12f65b)
- **oos**: re-run balanced dual-pool with universe fingerprints

### Fixed
- **experts**: guard breadth None in build_stock_data

### Other
- Merge CI auto CHANGELOG update (d12f65b)

### Added
- **data**: tag sector confidence and PE percentile caliber
- **experts**: attach an evidence chain to every debate vote
- **portfolio**: make health default output a one-screen summary

### Documentation
- **readme**: lead with the daily portfolio and market entries
- **stock**: add a dedicated quick-mode report template
- **positioning**: establish single source of truth and drop unverified claims

### Testing
- use relative dates and deterministic portfolio fixtures

### CI/CD
- **install**: add offline install smoke gate

### Other
- v1.33.0 — positioning convergence and reviewable evidence
- Merge CI auto CHANGELOG update (d12f65b)

### CI/CD
- **install**: provision deps before the install smoke gate
- **install**: add offline install smoke gate

### Testing
- **screener**: stub the event factor so unit tests stay offline
- use relative dates and deterministic portfolio fixtures

### Testing
- block outbound network in unit tests
- **screener**: stub the event factor so unit tests stay offline
- use relative dates and deterministic portfolio fixtures

### Fixed
- **market**: treat zero-zero breadth as a total failure
- **experts**: guard breadth None in build_stock_data

### Fixed
- **portfolio**: 回撤熔断改用权益口径消除假熔断
- **market**: treat zero-zero breadth as a total failure
- **experts**: guard breadth None in build_stock_data

### Added
- **sched**: 注册 08:45 取数探针并补槽位归属表
- **data**: get_kline 支持 require_date，区分「数据没到」与「没有数据」
- **quote**: 美股指数接到腾讯源，us:^gspc 不再依赖 yfinance/雪球
- **sched**: 新增调度基础设施 is_trading_day 与心跳 runner（P0）
- **research**: announcements/events 接入数据完整性信封
- **scripts**: 数据完整性降级改行级计数
- **scripts**: 记录胜出数据源，首行显示真实 provider
- **backtest**: 回测结果接入数据完整性信封
- **ci**: 静默吞错 lint 全仓清零，CI 改为一律阻断
- **sector**: sector/technical 接入数据完整性信封
- **ci**: 静默吞错 lint 支持分批目录阻断并清零第一批
- **market**: quote/kline 接入数据完整性信封
- **data**: 新增板块语义扫描工具并修正 12 处归类错配
- **scripts**: 加数据完整性信封，降级时禁止仓位建议
- **data**: tag sector confidence and PE percentile caliber
- **experts**: attach an evidence chain to every debate vote
- **portfolio**: make health default output a one-screen summary

### Fixed
- **data**: DataNotReadyError 补 details.attempts 字段对齐规格
- **portfolio**: 单只缺报价也标注"当日可能无法成交"
- **portfolio**: 自选股按目标区间判定状态，未持仓不再报"已破止损"
- **sched**: 节假日表整年缺失告警，--no-cache 真正生效
- **scripts**: 静默降级日志按同因去重，可选依赖缺失降为 debug
- **market**: 美债10Y 与 VIX 接入东财/CBOE 官方源
- **market**: 美元指数与 VIX 补可用兜底源
- **market**: 宏观指标加新浪外盘兜底，覆盖黄金/原油/离岸人民币
- **scripts**: 显式降级域与整域缺失冲突时只算 missing
- **scripts**: 信封支持显式降级域，screener 按报价缺失判级
- **data**: 未知板块名报错退出，删除四条无池子的死规则
- **data**: 按研判抽查结论修正 7 处语义错配并补 7 条近似归属
- **data**: is_st 补退市判定并剔除池内 ST/退市标的
- **data**: 语义工具补双口径计数、豁免理由字段与审计复现入口
- **data**: 重建板块池电力/光伏/新能源三块并补齐映射表
- **data**: 修复全市场池主板股被静默丢弃
- **portfolio**: 单只缺报价也标注"当日可能无法成交"
- **data**: lhb 直接运行时 scripts/data 遮蔽 stdlib types
- **portfolio**: 自选股按目标区间判定状态，未持仓不再报"已破止损"
- **portfolio**: 回撤熔断改用权益口径消除假熔断
- **market**: treat zero-zero breadth as a total failure
- **experts**: guard breadth None in build_stock_data

### Changed
- **data**: 全市场行情改腾讯批量预取，5382 只 10.2s

### Documentation
- **skills**: 写清 data_quality 与 degraded_fields 的关系
- **readme**: lead with the daily portfolio and market entries
- **stock**: add a dedicated quick-mode report template
- **positioning**: establish single source of truth and drop unverified claims

### Testing
- **portfolio**: 健康报告用例隔离 scripts/data，删除空断言分支
- **data**: 全市场池主板归属用例改为纯打桩并锁定主板合计
- **portfolio**: 健康报告用例隔离 scripts/data，删除空断言分支
- block outbound network in unit tests
- **screener**: stub the event factor so unit tests stay offline
- use relative dates and deterministic portfolio fixtures

### CI/CD
- 覆盖率门禁收敛到单一真相并启用夜间网络冒烟
- **install**: provision deps before the install smoke gate
- **install**: add offline install smoke gate

### Maintenance
- **data**: 因子 IC 移出 tracked 并加不可用守卫

### Other
- merge: 合并 origin/feat/sched-runner
- merge: 合并 origin/feat/kline-require-date
- merge: 合并 origin/feat/us-index-tencent
- merge: 合并 origin/fix/health-tests（内容已随 release 集成）
- Merge remote-tracking branch 'gh/fix/log-dedupe' into rel2
- Merge remote-tracking branch 'gh/chore/factor-ic-untracked' into rel2
- Merge remote-tracking branch 'gh/fix/sector-semantics' into rel2
- Merge remote-tracking branch 'gh/fix/macro-extra-sources' into rel2
- Merge remote-tracking branch 'gh/fix/macro-sina-fallback' into rel2
- Merge remote-tracking branch 'gh/ci/coverage-gates' into rel2
- Merge remote-tracking branch 'gh/feat/p0-4c-strict-batching' into rel2
- Merge remote-tracking branch 'gh/feat/p0-4a-data-quality' into rel2
- Merge branch 'feat/p0-4a-data-quality' into feat/p0-4c-strict-batching
- Merge branch 'feat/p0-4a-data-quality' into feat/p0-4c-strict-batching
- Merge branch 'feat/p0-4a-data-quality' into feat/p0-4c-strict-batching
- v1.33.0 — positioning convergence and reviewable evidence
- Merge CI auto CHANGELOG update (d12f65b)

### Fixed
- **scripts**: 修复CLI契约与技术分析误报
- **portfolio**: 修复风控接线与输入校验
- **backtest**: 修正回测口径与样本外验证
- **data**: 修复复权口径与数据层静默错误
- **ci**: 修复覆盖率与发布门禁假绿
- **data**: DataNotReadyError 补 details.attempts 字段对齐规格
- **portfolio**: 单只缺报价也标注"当日可能无法成交"
- **portfolio**: 自选股按目标区间判定状态，未持仓不再报"已破止损"
- **sched**: 节假日表整年缺失告警，--no-cache 真正生效
- **scripts**: 静默降级日志按同因去重，可选依赖缺失降为 debug
- **market**: 美债10Y 与 VIX 接入东财/CBOE 官方源
- **market**: 美元指数与 VIX 补可用兜底源
- **market**: 宏观指标加新浪外盘兜底，覆盖黄金/原油/离岸人民币
- **scripts**: 显式降级域与整域缺失冲突时只算 missing
- **scripts**: 信封支持显式降级域，screener 按报价缺失判级
- **data**: 未知板块名报错退出，删除四条无池子的死规则
- **data**: 按研判抽查结论修正 7 处语义错配并补 7 条近似归属
- **data**: is_st 补退市判定并剔除池内 ST/退市标的
- **data**: 语义工具补双口径计数、豁免理由字段与审计复现入口
- **data**: 重建板块池电力/光伏/新能源三块并补齐映射表
- **data**: 修复全市场池主板股被静默丢弃
- **portfolio**: 单只缺报价也标注"当日可能无法成交"
- **data**: lhb 直接运行时 scripts/data 遮蔽 stdlib types
- **portfolio**: 自选股按目标区间判定状态，未持仓不再报"已破止损"
- **portfolio**: 回撤熔断改用权益口径消除假熔断
- **market**: treat zero-zero breadth as a total failure
- **experts**: guard breadth None in build_stock_data

### Documentation
- 记录整体代码审查与修复
- **skills**: 写清 data_quality 与 degraded_fields 的关系
- **readme**: lead with the daily portfolio and market entries
- **stock**: add a dedicated quick-mode report template
- **positioning**: establish single source of truth and drop unverified claims

### Added
- **scripts**: 添加 DeepSeek Harness 技能支持
- **sched**: 注册 08:45 取数探针并补槽位归属表
- **data**: get_kline 支持 require_date，区分「数据没到」与「没有数据」
- **quote**: 美股指数接到腾讯源，us:^gspc 不再依赖 yfinance/雪球
- **sched**: 新增调度基础设施 is_trading_day 与心跳 runner（P0）
- **research**: announcements/events 接入数据完整性信封
- **scripts**: 数据完整性降级改行级计数
- **scripts**: 记录胜出数据源，首行显示真实 provider
- **backtest**: 回测结果接入数据完整性信封
- **ci**: 静默吞错 lint 全仓清零，CI 改为一律阻断
- **sector**: sector/technical 接入数据完整性信封
- **ci**: 静默吞错 lint 支持分批目录阻断并清零第一批
- **market**: quote/kline 接入数据完整性信封
- **data**: 新增板块语义扫描工具并修正 12 处归类错配
- **scripts**: 加数据完整性信封，降级时禁止仓位建议
- **data**: tag sector confidence and PE percentile caliber
- **experts**: attach an evidence chain to every debate vote
- **portfolio**: make health default output a one-screen summary

### Documentation
- 深度优化投资用户产品三专家视角项目文档
- 记录整体代码审查与修复
- **skills**: 写清 data_quality 与 degraded_fields 的关系
- **readme**: lead with the daily portfolio and market entries
- **stock**: add a dedicated quick-mode report template
- **positioning**: establish single source of truth and drop unverified claims

### Other
- merge: 合并远程 CHANGELOG 自动更新
- merge: 合并 origin/feat/sched-runner
- merge: 合并 origin/feat/kline-require-date
- merge: 合并 origin/feat/us-index-tencent
- merge: 合并 origin/fix/health-tests（内容已随 release 集成）
- Merge remote-tracking branch 'gh/fix/log-dedupe' into rel2
- Merge remote-tracking branch 'gh/chore/factor-ic-untracked' into rel2
- Merge remote-tracking branch 'gh/fix/sector-semantics' into rel2
- Merge remote-tracking branch 'gh/fix/macro-extra-sources' into rel2
- Merge remote-tracking branch 'gh/fix/macro-sina-fallback' into rel2
- Merge remote-tracking branch 'gh/ci/coverage-gates' into rel2
- Merge remote-tracking branch 'gh/feat/p0-4c-strict-batching' into rel2
- Merge remote-tracking branch 'gh/feat/p0-4a-data-quality' into rel2
- Merge branch 'feat/p0-4a-data-quality' into feat/p0-4c-strict-batching
- Merge branch 'feat/p0-4a-data-quality' into feat/p0-4c-strict-batching
- Merge branch 'feat/p0-4a-data-quality' into feat/p0-4c-strict-batching
- v1.33.0 — positioning convergence and reviewable evidence
- Merge CI auto CHANGELOG update (d12f65b)

### Added
- **scripts**: E₀ 敞口闸计算固化为带口径函数
- **scripts**: 事件研究统计工具落地仓库权威实现
- **scripts**: 添加 DeepSeek Harness 技能支持
- **sched**: 注册 08:45 取数探针并补槽位归属表
- **data**: get_kline 支持 require_date，区分「数据没到」与「没有数据」
- **quote**: 美股指数接到腾讯源，us:^gspc 不再依赖 yfinance/雪球
- **sched**: 新增调度基础设施 is_trading_day 与心跳 runner（P0）
- **research**: announcements/events 接入数据完整性信封
- **scripts**: 数据完整性降级改行级计数
- **scripts**: 记录胜出数据源，首行显示真实 provider
- **backtest**: 回测结果接入数据完整性信封
- **ci**: 静默吞错 lint 全仓清零，CI 改为一律阻断
- **sector**: sector/technical 接入数据完整性信封
- **ci**: 静默吞错 lint 支持分批目录阻断并清零第一批
- **market**: quote/kline 接入数据完整性信封
- **data**: 新增板块语义扫描工具并修正 12 处归类错配
- **scripts**: 加数据完整性信封，降级时禁止仓位建议
- **data**: tag sector confidence and PE percentile caliber
- **experts**: attach an evidence chain to every debate vote
- **portfolio**: make health default output a one-screen summary

### Fixed
- **scripts**: β 输出强制带算法与数据源标识
- **market**: 宽度降级时涨跌停字段改 null 不填 0
- **macro**: CBOE VIX 脏报文整字段丢弃并标 dirty
- **macro**: VIX 改用真实报价时间并加数据新鲜度断言
- **scripts**: 修复CLI契约与技术分析误报
- **portfolio**: 修复风控接线与输入校验
- **backtest**: 修正回测口径与样本外验证
- **data**: 修复复权口径与数据层静默错误
- **ci**: 修复覆盖率与发布门禁假绿
- **data**: DataNotReadyError 补 details.attempts 字段对齐规格
- **portfolio**: 单只缺报价也标注"当日可能无法成交"
- **portfolio**: 自选股按目标区间判定状态，未持仓不再报"已破止损"
- **sched**: 节假日表整年缺失告警，--no-cache 真正生效
- **scripts**: 静默降级日志按同因去重，可选依赖缺失降为 debug
- **market**: 美债10Y 与 VIX 接入东财/CBOE 官方源
- **market**: 美元指数与 VIX 补可用兜底源
- **market**: 宏观指标加新浪外盘兜底，覆盖黄金/原油/离岸人民币
- **scripts**: 显式降级域与整域缺失冲突时只算 missing
- **scripts**: 信封支持显式降级域，screener 按报价缺失判级
- **data**: 未知板块名报错退出，删除四条无池子的死规则
- **data**: 按研判抽查结论修正 7 处语义错配并补 7 条近似归属
- **data**: is_st 补退市判定并剔除池内 ST/退市标的
- **data**: 语义工具补双口径计数、豁免理由字段与审计复现入口
- **data**: 重建板块池电力/光伏/新能源三块并补齐映射表
- **data**: 修复全市场池主板股被静默丢弃
- **portfolio**: 单只缺报价也标注"当日可能无法成交"
- **data**: lhb 直接运行时 scripts/data 遮蔽 stdlib types
- **portfolio**: 自选股按目标区间判定状态，未持仓不再报"已破止损"
- **portfolio**: 回撤熔断改用权益口径消除假熔断
- **market**: treat zero-zero breadth as a total failure
- **experts**: guard breadth None in build_stock_data

### Testing
- **monitor**: 持仓闸门账户级恒等校验回归测试
- **monitor**: 盘前价格基准日假红回归测试
- **portfolio**: 健康报告用例隔离 scripts/data，删除空断言分支
- **data**: 全市场池主板归属用例改为纯打桩并锁定主板合计
- **portfolio**: 健康报告用例隔离 scripts/data，删除空断言分支
- block outbound network in unit tests
- **screener**: stub the event factor so unit tests stay offline
- use relative dates and deterministic portfolio fixtures

### Other
- merge: 同步主干 CHANGELOG 自动更新
- merge: 合入 β 算法数据源标识守卫
- merge: 合并远程 CHANGELOG 自动更新
- merge: 合并 origin/feat/sched-runner
- merge: 合并 origin/feat/kline-require-date
- merge: 合并 origin/feat/us-index-tencent
- merge: 合并 origin/fix/health-tests（内容已随 release 集成）
- Merge remote-tracking branch 'gh/fix/log-dedupe' into rel2
- Merge remote-tracking branch 'gh/chore/factor-ic-untracked' into rel2
- Merge remote-tracking branch 'gh/fix/sector-semantics' into rel2
- Merge remote-tracking branch 'gh/fix/macro-extra-sources' into rel2
- Merge remote-tracking branch 'gh/fix/macro-sina-fallback' into rel2
- Merge remote-tracking branch 'gh/ci/coverage-gates' into rel2
- Merge remote-tracking branch 'gh/feat/p0-4c-strict-batching' into rel2
- Merge remote-tracking branch 'gh/feat/p0-4a-data-quality' into rel2
- Merge branch 'feat/p0-4a-data-quality' into feat/p0-4c-strict-batching
- Merge branch 'feat/p0-4a-data-quality' into feat/p0-4c-strict-batching
- Merge branch 'feat/p0-4a-data-quality' into feat/p0-4c-strict-batching
- v1.33.0 — positioning convergence and reviewable evidence
- Merge CI auto CHANGELOG update (d12f65b)

### Testing
- **monitor**: back_to_80字段用null不用0，对齐权威账本
- **monitor**: 账本重建流程封装回归测试
- **monitor**: 持仓闸门账户级恒等校验回归测试
- **monitor**: 盘前价格基准日假红回归测试
- **portfolio**: 健康报告用例隔离 scripts/data，删除空断言分支
- **data**: 全市场池主板归属用例改为纯打桩并锁定主板合计
- **portfolio**: 健康报告用例隔离 scripts/data，删除空断言分支
- block outbound network in unit tests
- **screener**: stub the event factor so unit tests stay offline
- use relative dates and deterministic portfolio fixtures

### Maintenance
- **test**: 修正歧义变量名l以满足ruff E741
- **data**: 因子 IC 移出 tracked 并加不可用守卫

### Added
- **data**: 新增铝价氧化铝价差数据并接入周期分析
- **scripts**: E₀ 敞口闸计算固化为带口径函数
- **scripts**: 事件研究统计工具落地仓库权威实现
- **scripts**: 添加 DeepSeek Harness 技能支持
- **sched**: 注册 08:45 取数探针并补槽位归属表
- **data**: get_kline 支持 require_date，区分「数据没到」与「没有数据」
- **quote**: 美股指数接到腾讯源，us:^gspc 不再依赖 yfinance/雪球
- **sched**: 新增调度基础设施 is_trading_day 与心跳 runner（P0）
- **research**: announcements/events 接入数据完整性信封
- **scripts**: 数据完整性降级改行级计数
- **scripts**: 记录胜出数据源，首行显示真实 provider
- **backtest**: 回测结果接入数据完整性信封
- **ci**: 静默吞错 lint 全仓清零，CI 改为一律阻断
- **sector**: sector/technical 接入数据完整性信封
- **ci**: 静默吞错 lint 支持分批目录阻断并清零第一批
- **market**: quote/kline 接入数据完整性信封
- **data**: 新增板块语义扫描工具并修正 12 处归类错配
- **scripts**: 加数据完整性信封，降级时禁止仓位建议
- **data**: tag sector confidence and PE percentile caliber
- **experts**: attach an evidence chain to every debate vote
- **portfolio**: make health default output a one-screen summary

### Fixed
- **ci**: 修复外部 monitor 测试缺依赖导致的 CI 失败
- **scripts**: β 输出强制带算法与数据源标识
- **market**: 宽度降级时涨跌停字段改 null 不填 0
- **macro**: CBOE VIX 脏报文整字段丢弃并标 dirty
- **macro**: VIX 改用真实报价时间并加数据新鲜度断言
- **scripts**: 修复CLI契约与技术分析误报
- **portfolio**: 修复风控接线与输入校验
- **backtest**: 修正回测口径与样本外验证
- **data**: 修复复权口径与数据层静默错误
- **ci**: 修复覆盖率与发布门禁假绿
- **data**: DataNotReadyError 补 details.attempts 字段对齐规格
- **portfolio**: 单只缺报价也标注"当日可能无法成交"
- **portfolio**: 自选股按目标区间判定状态，未持仓不再报"已破止损"
- **sched**: 节假日表整年缺失告警，--no-cache 真正生效
- **scripts**: 静默降级日志按同因去重，可选依赖缺失降为 debug
- **market**: 美债10Y 与 VIX 接入东财/CBOE 官方源
- **market**: 美元指数与 VIX 补可用兜底源
- **market**: 宏观指标加新浪外盘兜底，覆盖黄金/原油/离岸人民币
- **scripts**: 显式降级域与整域缺失冲突时只算 missing
- **scripts**: 信封支持显式降级域，screener 按报价缺失判级
- **data**: 未知板块名报错退出，删除四条无池子的死规则
- **data**: 按研判抽查结论修正 7 处语义错配并补 7 条近似归属
- **data**: is_st 补退市判定并剔除池内 ST/退市标的
- **data**: 语义工具补双口径计数、豁免理由字段与审计复现入口
- **data**: 重建板块池电力/光伏/新能源三块并补齐映射表
- **data**: 修复全市场池主板股被静默丢弃
- **portfolio**: 单只缺报价也标注"当日可能无法成交"
- **data**: lhb 直接运行时 scripts/data 遮蔽 stdlib types
- **portfolio**: 自选股按目标区间判定状态，未持仓不再报"已破止损"
- **portfolio**: 回撤熔断改用权益口径消除假熔断
- **market**: treat zero-zero breadth as a total failure
- **experts**: guard breadth None in build_stock_data

### Maintenance
- **ci**: 忽略分析 skill 生成的 reports 报告产物
- **test**: 修正歧义变量名l以满足ruff E741
- **data**: 因子 IC 移出 tracked 并加不可用守卫

### Fixed
- **ci**: 执行口径测试改 fixture 注入消除账本漂移
- **sleeve**: E₀ 回归基准三腿 0.7621 → 两腿 0.4379
- **ci**: 修复外部 monitor 测试缺依赖导致的 CI 失败
- **scripts**: β 输出强制带算法与数据源标识
- **market**: 宽度降级时涨跌停字段改 null 不填 0
- **macro**: CBOE VIX 脏报文整字段丢弃并标 dirty
- **macro**: VIX 改用真实报价时间并加数据新鲜度断言
- **scripts**: 修复CLI契约与技术分析误报
- **portfolio**: 修复风控接线与输入校验
- **backtest**: 修正回测口径与样本外验证
- **data**: 修复复权口径与数据层静默错误
- **ci**: 修复覆盖率与发布门禁假绿
- **data**: DataNotReadyError 补 details.attempts 字段对齐规格
- **portfolio**: 单只缺报价也标注"当日可能无法成交"
- **portfolio**: 自选股按目标区间判定状态，未持仓不再报"已破止损"
- **sched**: 节假日表整年缺失告警，--no-cache 真正生效
- **scripts**: 静默降级日志按同因去重，可选依赖缺失降为 debug
- **market**: 美债10Y 与 VIX 接入东财/CBOE 官方源
- **market**: 美元指数与 VIX 补可用兜底源
- **market**: 宏观指标加新浪外盘兜底，覆盖黄金/原油/离岸人民币
- **scripts**: 显式降级域与整域缺失冲突时只算 missing
- **scripts**: 信封支持显式降级域，screener 按报价缺失判级
- **data**: 未知板块名报错退出，删除四条无池子的死规则
- **data**: 按研判抽查结论修正 7 处语义错配并补 7 条近似归属
- **data**: is_st 补退市判定并剔除池内 ST/退市标的
- **data**: 语义工具补双口径计数、豁免理由字段与审计复现入口
- **data**: 重建板块池电力/光伏/新能源三块并补齐映射表
- **data**: 修复全市场池主板股被静默丢弃
- **portfolio**: 单只缺报价也标注"当日可能无法成交"
- **data**: lhb 直接运行时 scripts/data 遮蔽 stdlib types
- **portfolio**: 自选股按目标区间判定状态，未持仓不再报"已破止损"
- **portfolio**: 回撤熔断改用权益口径消除假熔断
- **market**: treat zero-zero breadth as a total failure
- **experts**: guard breadth None in build_stock_data

### Other
- merge: fixture 化执行口径测试 + E0 两腿基准
- merge: 同步主干 CHANGELOG 自动更新
- merge: 合入 β 算法数据源标识守卫
- merge: 合并远程 CHANGELOG 自动更新
- merge: 合并 origin/feat/sched-runner
- merge: 合并 origin/feat/kline-require-date
- merge: 合并 origin/feat/us-index-tencent
- merge: 合并 origin/fix/health-tests（内容已随 release 集成）
- Merge remote-tracking branch 'gh/fix/log-dedupe' into rel2
- Merge remote-tracking branch 'gh/chore/factor-ic-untracked' into rel2
- Merge remote-tracking branch 'gh/fix/sector-semantics' into rel2
- Merge remote-tracking branch 'gh/fix/macro-extra-sources' into rel2
- Merge remote-tracking branch 'gh/fix/macro-sina-fallback' into rel2
- Merge remote-tracking branch 'gh/ci/coverage-gates' into rel2
- Merge remote-tracking branch 'gh/feat/p0-4c-strict-batching' into rel2
- Merge remote-tracking branch 'gh/feat/p0-4a-data-quality' into rel2
- Merge branch 'feat/p0-4a-data-quality' into feat/p0-4c-strict-batching
- Merge branch 'feat/p0-4a-data-quality' into feat/p0-4c-strict-batching
- Merge branch 'feat/p0-4a-data-quality' into feat/p0-4c-strict-batching
- v1.33.0 — positioning convergence and reviewable evidence
- Merge CI auto CHANGELOG update (d12f65b)

### Fixed
- **scripts**: 修复个股分析 K 线域误判缺失清空评分
- **ci**: 执行口径测试改 fixture 注入消除账本漂移
- **sleeve**: E₀ 回归基准三腿 0.7621 → 两腿 0.4379
- **ci**: 修复外部 monitor 测试缺依赖导致的 CI 失败
- **scripts**: β 输出强制带算法与数据源标识
- **market**: 宽度降级时涨跌停字段改 null 不填 0
- **macro**: CBOE VIX 脏报文整字段丢弃并标 dirty
- **macro**: VIX 改用真实报价时间并加数据新鲜度断言
- **scripts**: 修复CLI契约与技术分析误报
- **portfolio**: 修复风控接线与输入校验
- **backtest**: 修正回测口径与样本外验证
- **data**: 修复复权口径与数据层静默错误
- **ci**: 修复覆盖率与发布门禁假绿
- **data**: DataNotReadyError 补 details.attempts 字段对齐规格
- **portfolio**: 单只缺报价也标注"当日可能无法成交"
- **portfolio**: 自选股按目标区间判定状态，未持仓不再报"已破止损"
- **sched**: 节假日表整年缺失告警，--no-cache 真正生效
- **scripts**: 静默降级日志按同因去重，可选依赖缺失降为 debug
- **market**: 美债10Y 与 VIX 接入东财/CBOE 官方源
- **market**: 美元指数与 VIX 补可用兜底源
- **market**: 宏观指标加新浪外盘兜底，覆盖黄金/原油/离岸人民币
- **scripts**: 显式降级域与整域缺失冲突时只算 missing
- **scripts**: 信封支持显式降级域，screener 按报价缺失判级
- **data**: 未知板块名报错退出，删除四条无池子的死规则
- **data**: 按研判抽查结论修正 7 处语义错配并补 7 条近似归属
- **data**: is_st 补退市判定并剔除池内 ST/退市标的
- **data**: 语义工具补双口径计数、豁免理由字段与审计复现入口
- **data**: 重建板块池电力/光伏/新能源三块并补齐映射表
- **data**: 修复全市场池主板股被静默丢弃
- **portfolio**: 单只缺报价也标注"当日可能无法成交"
- **data**: lhb 直接运行时 scripts/data 遮蔽 stdlib types
- **portfolio**: 自选股按目标区间判定状态，未持仓不再报"已破止损"
- **portfolio**: 回撤熔断改用权益口径消除假熔断
- **market**: treat zero-zero breadth as a total failure
- **experts**: guard breadth None in build_stock_data

### Added
- **data**: 数据获取风控分级与数据源五维评分
- **data**: 新增铝价氧化铝价差数据并接入周期分析
- **scripts**: E₀ 敞口闸计算固化为带口径函数
- **scripts**: 事件研究统计工具落地仓库权威实现
- **scripts**: 添加 DeepSeek Harness 技能支持
- **sched**: 注册 08:45 取数探针并补槽位归属表
- **data**: get_kline 支持 require_date，区分「数据没到」与「没有数据」
- **quote**: 美股指数接到腾讯源，us:^gspc 不再依赖 yfinance/雪球
- **sched**: 新增调度基础设施 is_trading_day 与心跳 runner（P0）
- **research**: announcements/events 接入数据完整性信封
- **scripts**: 数据完整性降级改行级计数
- **scripts**: 记录胜出数据源，首行显示真实 provider
- **backtest**: 回测结果接入数据完整性信封
- **ci**: 静默吞错 lint 全仓清零，CI 改为一律阻断
- **sector**: sector/technical 接入数据完整性信封
- **ci**: 静默吞错 lint 支持分批目录阻断并清零第一批
- **market**: quote/kline 接入数据完整性信封
- **data**: 新增板块语义扫描工具并修正 12 处归类错配
- **scripts**: 加数据完整性信封，降级时禁止仓位建议
- **data**: tag sector confidence and PE percentile caliber
- **experts**: attach an evidence chain to every debate vote
- **portfolio**: make health default output a one-screen summary

### Documentation
- 新增免费数据工具调研与落地方案
- 深度优化投资用户产品三专家视角项目文档
- 记录整体代码审查与修复
- **skills**: 写清 data_quality 与 degraded_fields 的关系
- **readme**: lead with the daily portfolio and market entries
- **stock**: add a dedicated quick-mode report template
- **positioning**: establish single source of truth and drop unverified claims

### Fixed
- **scripts**: 清理 dev 脚本裸 except 使 strict lint 归零
- **scripts**: 修复个股分析 K 线域误判缺失清空评分
- **ci**: 执行口径测试改 fixture 注入消除账本漂移
- **sleeve**: E₀ 回归基准三腿 0.7621 → 两腿 0.4379
- **ci**: 修复外部 monitor 测试缺依赖导致的 CI 失败
- **scripts**: β 输出强制带算法与数据源标识
- **market**: 宽度降级时涨跌停字段改 null 不填 0
- **macro**: CBOE VIX 脏报文整字段丢弃并标 dirty
- **macro**: VIX 改用真实报价时间并加数据新鲜度断言
- **scripts**: 修复CLI契约与技术分析误报
- **portfolio**: 修复风控接线与输入校验
- **backtest**: 修正回测口径与样本外验证
- **data**: 修复复权口径与数据层静默错误
- **ci**: 修复覆盖率与发布门禁假绿
- **data**: DataNotReadyError 补 details.attempts 字段对齐规格
- **portfolio**: 单只缺报价也标注"当日可能无法成交"
- **portfolio**: 自选股按目标区间判定状态，未持仓不再报"已破止损"
- **sched**: 节假日表整年缺失告警，--no-cache 真正生效
- **scripts**: 静默降级日志按同因去重，可选依赖缺失降为 debug
- **market**: 美债10Y 与 VIX 接入东财/CBOE 官方源
- **market**: 美元指数与 VIX 补可用兜底源
- **market**: 宏观指标加新浪外盘兜底，覆盖黄金/原油/离岸人民币
- **scripts**: 显式降级域与整域缺失冲突时只算 missing
- **scripts**: 信封支持显式降级域，screener 按报价缺失判级
- **data**: 未知板块名报错退出，删除四条无池子的死规则
- **data**: 按研判抽查结论修正 7 处语义错配并补 7 条近似归属
- **data**: is_st 补退市判定并剔除池内 ST/退市标的
- **data**: 语义工具补双口径计数、豁免理由字段与审计复现入口
- **data**: 重建板块池电力/光伏/新能源三块并补齐映射表
- **data**: 修复全市场池主板股被静默丢弃
- **portfolio**: 单只缺报价也标注"当日可能无法成交"
- **data**: lhb 直接运行时 scripts/data 遮蔽 stdlib types
- **portfolio**: 自选股按目标区间判定状态，未持仓不再报"已破止损"
- **portfolio**: 回撤熔断改用权益口径消除假熔断
- **market**: treat zero-zero breadth as a total failure
- **experts**: guard breadth None in build_stock_data

### Added
- **technical**: RSI P0-P3 口径收敛与事件闭环
- **data**: 数据获取风控分级与数据源五维评分
- **data**: 新增铝价氧化铝价差数据并接入周期分析
- **scripts**: E₀ 敞口闸计算固化为带口径函数
- **scripts**: 事件研究统计工具落地仓库权威实现
- **scripts**: 添加 DeepSeek Harness 技能支持
- **sched**: 注册 08:45 取数探针并补槽位归属表
- **data**: get_kline 支持 require_date，区分「数据没到」与「没有数据」
- **quote**: 美股指数接到腾讯源，us:^gspc 不再依赖 yfinance/雪球
- **sched**: 新增调度基础设施 is_trading_day 与心跳 runner（P0）
- **research**: announcements/events 接入数据完整性信封
- **scripts**: 数据完整性降级改行级计数
- **scripts**: 记录胜出数据源，首行显示真实 provider
- **backtest**: 回测结果接入数据完整性信封
- **ci**: 静默吞错 lint 全仓清零，CI 改为一律阻断
- **sector**: sector/technical 接入数据完整性信封
- **ci**: 静默吞错 lint 支持分批目录阻断并清零第一批
- **market**: quote/kline 接入数据完整性信封
- **data**: 新增板块语义扫描工具并修正 12 处归类错配
- **scripts**: 加数据完整性信封，降级时禁止仓位建议
- **data**: tag sector confidence and PE percentile caliber
- **experts**: attach an evidence chain to every debate vote
- **portfolio**: make health default output a one-screen summary

### Added
- **technical**: RSI P2 验证与背离合计封顶
- **technical**: RSI P0-P3 口径收敛与事件闭环
- **data**: 数据获取风控分级与数据源五维评分
- **data**: 新增铝价氧化铝价差数据并接入周期分析
- **scripts**: E₀ 敞口闸计算固化为带口径函数
- **scripts**: 事件研究统计工具落地仓库权威实现
- **scripts**: 添加 DeepSeek Harness 技能支持
- **sched**: 注册 08:45 取数探针并补槽位归属表
- **data**: get_kline 支持 require_date，区分「数据没到」与「没有数据」
- **quote**: 美股指数接到腾讯源，us:^gspc 不再依赖 yfinance/雪球
- **sched**: 新增调度基础设施 is_trading_day 与心跳 runner（P0）
- **research**: announcements/events 接入数据完整性信封
- **scripts**: 数据完整性降级改行级计数
- **scripts**: 记录胜出数据源，首行显示真实 provider
- **backtest**: 回测结果接入数据完整性信封
- **ci**: 静默吞错 lint 全仓清零，CI 改为一律阻断
- **sector**: sector/technical 接入数据完整性信封
- **ci**: 静默吞错 lint 支持分批目录阻断并清零第一批
- **market**: quote/kline 接入数据完整性信封
- **data**: 新增板块语义扫描工具并修正 12 处归类错配
- **scripts**: 加数据完整性信封，降级时禁止仓位建议
- **data**: tag sector confidence and PE percentile caliber
- **experts**: attach an evidence chain to every debate vote
- **portfolio**: make health default output a one-screen summary

### Added
- **technical**: RSI 评分门槛经 T+1 回测默认开启
- **technical**: RSI P2 验证与背离合计封顶
- **technical**: RSI P0-P3 口径收敛与事件闭环
- **data**: 数据获取风控分级与数据源五维评分
- **data**: 新增铝价氧化铝价差数据并接入周期分析
- **scripts**: E₀ 敞口闸计算固化为带口径函数
- **scripts**: 事件研究统计工具落地仓库权威实现
- **scripts**: 添加 DeepSeek Harness 技能支持
- **sched**: 注册 08:45 取数探针并补槽位归属表
- **data**: get_kline 支持 require_date，区分「数据没到」与「没有数据」
- **quote**: 美股指数接到腾讯源，us:^gspc 不再依赖 yfinance/雪球
- **sched**: 新增调度基础设施 is_trading_day 与心跳 runner（P0）
- **research**: announcements/events 接入数据完整性信封
- **scripts**: 数据完整性降级改行级计数
- **scripts**: 记录胜出数据源，首行显示真实 provider
- **backtest**: 回测结果接入数据完整性信封
- **ci**: 静默吞错 lint 全仓清零，CI 改为一律阻断
- **sector**: sector/technical 接入数据完整性信封
- **ci**: 静默吞错 lint 支持分批目录阻断并清零第一批
- **market**: quote/kline 接入数据完整性信封
- **data**: 新增板块语义扫描工具并修正 12 处归类错配
- **scripts**: 加数据完整性信封，降级时禁止仓位建议
- **data**: tag sector confidence and PE percentile caliber
- **experts**: attach an evidence chain to every debate vote
- **portfolio**: make health default output a one-screen summary

## [1.20.0] - 2026-08-08（screener 三段式漏斗 + regime RANGE_CHOPPY + akshare 行业补全 + market 时效/涨跌停软校验 + research 信号冲突检测强化 + stock 宝丰 v2 报告）

### Added
- **screener**: 三段式漏斗输出（候选池 → 硬过滤 → 显示 Top），让"总输入"反映真实漏斗
- **screener**: 剔除原因 TOP3 列表（无符合条件时输出诊断方向）
- **screener**: 板块模式 `--no-board-strict` 放宽容差 0.7×（解决主题池 20 只被砍剩 2 只问题）
- **regime**: 新增 `RANGE_CHOPPY` 状态（高波震荡）+ `regime_weight_map.yaml` 配置（quality/valuation 1.1，momentum 0.85，volatility 1.1）
- **data**: 新增 akshare 行业补全 fetcher `scripts/fetchers/industry/akshare_industry.py`（60 天长缓存，失败静默回退空串）
- **data**: `Quote` 接入 `industry` 字段（异步 akshare 补全 + classifier keyword 兜底）
- **market**: 市场环境锚定新增数据时效三档（实时 <15min / 延迟 15-60min / 过期 >60min）
- **market**: 市场宽度新增涨跌停数据合理性软校验（总股票数 / 涨跌停与总数 / 涨跌家数覆盖 / 极端 0 信号 4 维度）
- **research**: 综合评分融合规则（系统评级+买卖信号+5维度）+ signal_conflict 章节模板
- **research**: 规则 3.5 信号冲突检测（v1.20.0 新增，防止机械上跳评级）
- **stock**: 宝丰能源 v2 修复报告 — 板块代理（化工ETF/煤炭ETF）+ DCF + 员工持股解锁量化（25% / 0.067% 总股本 / 不构成显著抛压）
- **stock**: sector_etf.csv +2 行（化工ETF BK0693 / 煤炭ETF BK0437）解决板块 ETF 覆盖盲区
- **stock**: sector_etf_strength.py 增加 4 个板块 ETF 代理映射（周期/煤化工/化工/煤炭）
- **guardrails**: 评分统一脚注（A+/A/B+/B/C 五档制与 A/B/C/D 单字母制关系，6 行映射表 + 两套不可混用）
- **scripts**: `data/macro_snapshot.json` 更新到 2026-08-08（treasury 4.66 / vix 14.9 / 锂 140000）

### Fixed
- **stock**: 评级统一为单字母制（B+ → B，3 处；B- → B，4 处）+ 风控评分映射说明
- **stock**: 报告 [1/7 市场环境锚定] 三段式对比完整化（个股 vs 板块 vs 大盘，RPS 双指标）
- **stock**: 报告 baofeng-energy-20260808.md 附录 A.3 RPS 数据去重（[1/7] 已呈现的不再重复，节省 9 行）
- **stock**: 报告行数 625 → 639（+14，三段式对比新增）

### Other
- 版本号同步：18 处文件更新到 1.20.0（plugin.json + marketplace.json + 13 个 SKILL.md + methodology.md + pyproject.toml + README + docs + tests）
- research/SKILL.md 版本号字段对齐 1.20.0（frontmatter + 7 处文档引用）














### Added
- **backtest**: 索提诺落地+多基准对比+报告尾行，akshare防挂死

### Fixed
- 修复指数代码映射错误 + monitor scanner 缺失导致监控/简报不可用
- 业绩预告API+财务yoy/roe+板块覆盖+CLI调试 5项修复
- **screener**: 全市场并发抓取 akshare/urllib 代理挂死导致永久卡死
- **quote**: CLI JSON 输出 Quote 对象未序列化导致崩溃

### Other
- Merge fix: 指数代码映射 + monitor scanner 缺失（复盘发现）

### Maintenance
- 彻底移除监控模块（保留持仓 CRUD 推送）

### Maintenance
- 清理监控模块残留引用 + 补推送链路测试
- 彻底移除监控模块（保留持仓 CRUD 推送）

### Maintenance
- 复盘审查修复（13 项）
- 清理监控模块残留引用 + 补推送链路测试
- 彻底移除监控模块（保留持仓 CRUD 推送）

### Added
- **portfolio**: health_report() 结构化报告 + 板块分类修复
- **backtest**: 索提诺落地+多基准对比+报告尾行，akshare防挂死

### Added
- **portfolio**: health_report 7 项增强（5 行业 + 5 档 status + 真实 regime + 破位 OR）
- **portfolio**: health_report() 结构化报告 + 板块分类修复
- **backtest**: 索提诺落地+多基准对比+报告尾行，akshare防挂死

### Maintenance
- **portfolio**: 后续推进 L10/L12/L14/L16（as_of 兜底 + 双时间戳文档化）
- 复盘审查修复（13 项）
- 清理监控模块残留引用 + 补推送链路测试
- 彻底移除监控模块（保留持仓 CRUD 推送）

### Added
- **portfolio**: health_report 集成 technical.py（端到端破位判定）
- **portfolio**: health_report 7 项增强（5 行业 + 5 档 status + 真实 regime + 破位 OR）
- **portfolio**: health_report() 结构化报告 + 板块分类修复
- **backtest**: 索提诺落地+多基准对比+报告尾行，akshare防挂死

### Added
- **portfolio**: health_report_markdown 渲染层（SKILL 模板标准化）
- **portfolio**: health_report 集成 technical.py（端到端破位判定）
- **portfolio**: health_report 7 项增强（5 行业 + 5 档 status + 真实 regime + 破位 OR）
- **portfolio**: health_report() 结构化报告 + 板块分类修复
- **backtest**: 索提诺落地+多基准对比+报告尾行，akshare防挂死

### Maintenance
- **skills**: 4 skill 复盘 3 项修复
- **portfolio**: 后续推进 L10/L12/L14/L16（as_of 兜底 + 双时间戳文档化）
- 复盘审查修复（13 项）
- 清理监控模块残留引用 + 补推送链路测试
- 彻底移除监控模块（保留持仓 CRUD 推送）

### Fixed
- **skills**: 3 项中优先级修复（M5+M6+M7）
- 修复指数代码映射错误 + monitor scanner 缺失导致监控/简报不可用
- 业绩预告API+财务yoy/roe+板块覆盖+CLI调试 5项修复
- **screener**: 全市场并发抓取 akshare/urllib 代理挂死导致永久卡死
- **quote**: CLI JSON 输出 Quote 对象未序列化导致崩溃

### Fixed
- **skills**: 3 项低优先级修复（L1+L2+L3）
- **skills**: 3 项中优先级修复（M5+M6+M7）
- 修复指数代码映射错误 + monitor scanner 缺失导致监控/简报不可用
- 业绩预告API+财务yoy/roe+板块覆盖+CLI调试 5项修复
- **screener**: 全市场并发抓取 akshare/urllib 代理挂死导致永久卡死
- **quote**: CLI JSON 输出 Quote 对象未序列化导致崩溃

### Added
- **skills**: 量化基线 CLI + 报告模板占位修复
- **portfolio**: health_report_markdown 渲染层（SKILL 模板标准化）
- **portfolio**: health_report 集成 technical.py（端到端破位判定）
- **portfolio**: health_report 7 项增强（5 行业 + 5 档 status + 真实 regime + 破位 OR）
- **portfolio**: health_report() 结构化报告 + 板块分类修复
- **backtest**: 索提诺落地+多基准对比+报告尾行，akshare防挂死

### Fixed
- **skills**: P0 修复 — 工作目录与多代码调用陷阱
- **skills**: 3 项低优先级修复（L1+L2+L3）
- **skills**: 3 项中优先级修复（M5+M6+M7）
- 修复指数代码映射错误 + monitor scanner 缺失导致监控/简报不可用
- 业绩预告API+财务yoy/roe+板块覆盖+CLI调试 5项修复
- **screener**: 全市场并发抓取 akshare/urllib 代理挂死导致永久卡死
- **quote**: CLI JSON 输出 Quote 对象未序列化导致崩溃

### Fixed
- **skills**: P2 修复 — 编码兜底+枚举集中+logger统一+emoji库
- **skills**: P0 修复 — 工作目录与多代码调用陷阱
- **skills**: 3 项低优先级修复（L1+L2+L3）
- **skills**: 3 项中优先级修复（M5+M6+M7）
- 修复指数代码映射错误 + monitor scanner 缺失导致监控/简报不可用
- 业绩预告API+财务yoy/roe+板块覆盖+CLI调试 5项修复
- **screener**: 全市场并发抓取 akshare/urllib 代理挂死导致永久卡死
- **quote**: CLI JSON 输出 Quote 对象未序列化导致崩溃

## [1.19.0] - 2026-08-05（数据源降级可观测性 + P1 健康度 + 五层 data_sources 透传 + 缓存命中 bug 修复 + 18 项 bug 修复）

### Added
- **business**: 五层分析 data_sources 透传真实数据源名
- **monitor**: p1 健康度集成（akshare 探活 + baostock IP 风险 + 跨源校验脚本）

### Fixed
- 修复 18 项数据源/导入/API/格式 Bug
- **kline**: akshare 列名容错 + baostock BSE 路由 + IP 退避 + tencent https/640 钳位
- **cache**: 修复 get_quote/get_kline 缓存命中时双重归一化 bug

### Maintenance
- **data**: 刷新宏观快照 + 新增数据源商用协议标注文档
- bump version to 1.19.0

## [1.17.0] - 2026-08-05（移除 `/monitor` skill + 数据层/战法因子扩容 + VWAP 监控 + 周期股期货修复）

### Added

- **scripts**: 新增题材概念板块数据层 `scripts/concept.py`（`ce331f9`）
- **data**: `FinanceRecord` 新增存货字段（周转率/天数/绝对额）`bcd00c0`
- **monitor**: 新增 VWAP 分时均价线、涨幅减仓与均线止损预警 `1a19e34`
- **strategies**: 新增容量票与庄股识别因子 `730f13c`
- **strategies**: 新增断板反包战法与打分加权 `e55a42d`
- **technical**: 新增竹节法卖点、均线止跌买点与影线占比统计 `2c88f61`

### Changed

- **monitor**: 移除 `/monitor` CLI skill，监控能力下放 `/portfolio-web`（`/api/monitor` HTTP 端点 + 后台守护线程）。保留的内部模块（`scripts/monitor/channels/`、`manager.py`、`levels.py`、`notifier.py`、`rules.py`）继续供 portfolio-web 复用，外部行为完全兼容。数据源健康检查保留为 `python3 scripts/monitor.py --cache/--sources/--cleanup`（顶层工具，不属于 skill）。SKILL.md 数量 13 → 12。`758b1c2`
- **tests**: `tests/contracts/test_skill_metadata_sync.py::EXPECTED_SKILLS` 移除 `monitor`，`tests/smoke_test.sh` 与 `tests/integration/test_install.sh` 的 skill 列表同步从 13 → 12。
- **docs**: `CLAUDE.md`、`README.md`、`skills/_shared/references/{script-catalog,alert-thresholds}.md`、`skills/_shared/contracts/README.md`、`skills/{market,stock-help}/SKILL.md`、`skills/stock-help/references/skill-catalog.md`、`skills/portfolio/SKILL.md` 移除 `/monitor` 引用并改写相关文案，指向 `/portfolio-web`。
- **package.json**: skill 描述从"13 个 skill（9 核心 + 4 变体）"更新为"12 个 skill（8 核心 + 4 变体）"。
- **.claude/settings.json**: 移除 `Bash(python3 scripts/monitor/alert_engine.py *)` 与 `Bash(python3 scripts/monitor.py *)` 权限规则（顶层 monitor.py 健康检查不需要 Claude 工具调用）。

### Fixed

- **factors**: 修复周期股期货数据前置获取 + TTL 全局短路 `b49b2cc`

### Testing

- **e2e**: skill 数量断言 13 → 12，补 `758b1c2` 移除 `/monitor` 的遗漏 `237bad7`

### Maintenance

- **data**: 刷新宏观快照（10Y 国债 2.45% → 4.69%）`4767f7a`

## [1.16.1] - 2026-08-03（fetchers 深度审查 P0–P2 + 技术审查回归 + skill schema 清洗 + 测试/文档对齐）

### Fixed
- **fetchers**: 深度审查修复 27 项问题（5 P0 + 7 P1 + 8 P2）— 基类缺失、超时/重试策略、错误处理静默吞错、缓存键碰撞、字段映射、URL 拼接、单位口径、404 误判等 (`cac611b`)
- **fetchers**: 修复剩余 3 项 P1（PE 口径统一为 TTM + 单位统一为元/股 + fetcher 单元测试覆盖）(`35e5633`)
- **technical**: 技术模块审查修复 H1–H3 / M1–M5 / L1–L4 + 28 用例单元测试回归（PE 分位双实现统一 / 评分归一化中性 50 / macd bar_trend 透传 / 缩量窗口 off-by-one / breakout_check 重构 / 涨跌停 adj 仅一次 / 本土战法 local 权重 / sentiment 错误处理改 logger）(`703c799`)
- **skills**: 清理 skill schema 配置 + git 跟踪遗留 + 路径修正 (`f35dc93`)

### Changed
- **fetchers**: 修复剩余 4 项 P2（基类抽取 + URL 去重 + cb_cache + 装饰器清理）(`7c3626c`)

### Documentation
- 同步 v1.16.0 新模块到 CLAUDE/README/developer-guide/api-reference (`0075ade`)
- 同步 skill schema 单源化改造到技术全景与架构文档 (`550d02e`)
- 优化 CLAUDE.md 修复过时路径 + 提升信息密度 (`bcc029d`)
- 篡减 methodology.md 聚焦投资方法论（876 → 364 行，-58%）(`4f83bc7`)

### Maintenance
- **ci**: release.yml 测试步骤对齐 v1.16.0 测试框架重构（统一 `tests/integration/ tests/unit/ tests/contracts/` + `--timeout=60 -n auto --cov-fail-under=21`）(`b011762`)

### Other
- Merge `fix/skill-schema-cleanup` into main (`501e321`)

## [1.16.0] - 2026-07-28（finance 域 WP1-WP6 重构 + tests 框架重构 + 止损破位检测）

### Added
- **finance**: WP1-WP6 重构（删除 7 个 FinanceRecord 死字段 + 全量 Optional[float]=None + 多字段零值检测 + get_finance() 返 (records, FinanceMeta) 元组 + 全局 RateLimiter 与 429 指数退避 + 主板/科创板/北交所披露 board_overrides）
- **technical**: 止损位破位检测（breakdown 信号 + 报告层警示）
- **tools**: 新增 scripts/common/rate_limiter.py 全局限流器；scripts/dev/gen_changelog.py 改写为合并模式；scripts/common/exceptions/silent_fallback.py；scripts/dev/lint_silent_excepts.py
- **portfolio**: PortfolioManager god class 拆分为 crud/oplog/analytics/rebalance 4 模块 + facade
- **tests**: 新增 tests/unit/test_portfolio_manager.py（≥20 方法覆盖）+ tests/unit/test_vote_engine.py（aggregate_votes 8 场景）+ tests/unit/test_rate_limiter.py 增 6 个失败模式用例

### Changed
- **build**: 版本号统一升到 1.16.0（含 pyproject.toml/package.json/.claude-plugin/*/skills/*.md/methodology.md/README.md）
- **ci**: 覆盖率阈值统一为 .coveragerc=21 / ci.yml=21 / release.yml=21（消除三处不一致，原 60% 作为路线图长期目标 P2-X）
- **ci**: 新增 GitHub Actions checks：sync_agents_skill_versions + lint_silent_excepts
- **pre-commit**: 新增 4 个 local hook（mypy-allowlist / sync_version --check / check_allowed_tools --ci / validate_contracts）
- **deps**: pyproject.toml 新增 [project.dependencies] 段（声明运行时 12 个依赖）；新增 requirements.lock

### Fixed
- **P1-1**: RateLimiter acquire() 信号量泄漏（改为 @contextmanager 强制 try/finally）+ 与 circuit breaker 状态同步
- **P1-2**: 11 处 HIGH/MEDIUM 静默吞错改为专用 SilentFallbackError 或显式 logger.warning（universe_loader/dcf/backtest/metrics/helpers/rules 等）
- **N/A**: CHANGELOG.md 折叠 40 个堆叠的 [Unreleased] 区块为单个；gen_changelog.py 改为合并模式防止复发

### Docs
- **audit**: docs/audit-2026-07-28.md（19 项深度审查报告，含 9 问题 + 5 维度补充 + 11 维度附录）
- **regression**: docs/regression-2026-07-28.md（10 类回归 + 完整 pytest + 静态检查；1005/1005 测试通过）
- **env**: .env.example 补齐 13 个环境变量声明（Tushare / Eastmoney API / cache / TTL）

### Security
- **web**: scripts/portfolio/web/templates.py:671 innerHTML+TOKEN XSS sink 改为 DOM 节点 + textContent（防御性）
- **network**: scripts/fetchers/kline/eastmoney_kline.py + scripts/data/pool.py 把 ut token 改 urlencode 注入（防泄漏到 referer/proxy 日志）

## [1.15.0] - 2026-07-09（多轮审查修复 + 文档同步 + 数据域补齐）

### Added

- **phase4**: 港股跨市场支持 + 盘前简报增强 + 北向资金 Guardrail 修正
- **scripts**: add markdown_table and numbered_table formatters
- **portfolio**: add attribution_report() with Brinson integration
- **portfolio**: add risk_summary() with VaR/CVaR integration
- **screener**: apply user black list in pre_screen_quotes
- **monitor**: implement 6 notification rules from yaml config
- **phase4**: Brinson attribution + chan feature sequence + NB multi-source
- **profile,skills,install**: user profile + lhb skill doc + 3-step quick start
- **risk,quality**: VaR/CVaR metrics + A-share red flag indicators
- **dcf,cache,screener**: sector discount rates, TTL jitter, one-click analysis
- **portfolio**: add oplog + undo for all CRUD operations
- **validators**: expand NAME_TO_CODE to 50+ stocks across 5 sectors
- **experts,chan**: position floor, analyze_code delegation, dead code removal
- **screener,market**: brief as default, --full for detail; market default quick
- **experts**: merge value_anchor+institution → value_institution, buffett veto → warning
- **experts**: C1 维度名别名归一化 + B3 yaml schema 校验基础
- **docs**: 新增用户专家与视觉专家审查视角档案（user_expert.md / visual_expert.md）
- **backtest**: 50+ 只外样本回测 + 沪深 300/中证 500 基准
- **scripts**: CB 加 half_open_success_threshold 可选守卫
- **portfolio-web**: Origin 白名单 + IP 限流（127.0.0.1 防 CSRF）
- 用户保护三重防线（AI 免责 + 中文名解析 + 边界声明）

### Fixed

- 文件 IO 原子性加固 + calibration_sync 空数据防护 (P1)
- 统一 ST 检测逻辑为子串匹配 (P1)
- 修复中枢合并用并集（扩大范围）+ 双针探底死代码 (P0-5, P0-6)
- 修复回测 20cm 涨跌停检测 (P0-4)
- 校准数据 legacy->active 名迁移，修复静默数据丢失 (P0-3)
- 修复 tushare K 线北交所代码映射 + 日期格式 (P0-2)
- 修复 quote 行情 volume/amount 双重归一化 (P0-1)
- **experts**: C2 P2-11 未注册 profile 回退 proxy + P2-12 else 分支注释
- **experts**: B5 简化 _find_expert 为两级查找 + 修 value_institution 降权 bug
- **experts**: B4 短线组方向改均分驱动（P2-10）
- **experts**: P0 一致性修复——fallback 切分+投票阈值动态化+文档校正
- 修复架构审查剩余 9 项技术债+投资逻辑问题
- 修复第五轮剩余 4 个 P1 问题
- 修复第五轮回归审查发现的 9 个 P0 问题
- 修复第四轮审查 4 个剩余 P1 问题
- 修复第三轮深度审查发现的 7 个 P0+5 个 P1 问题
- 修复第三轮审查发现的 P0+P1 问题
- 修复第二轮审查发现的安全+准确性问题
- 修复全模块审查 24 项阻塞+重要问题
- **scripts**: factor normalization, rate-limit failover, chan params, sample warning
- **experts**: dimension key mismatch — align score() return keys with registry weights
- **experts**: linter fixes — amount unit, dead expr, buffett threshold
- **experts**: deep audit — 3 bugs + 8 logic fixes + 6 quality improvements
- **technical**: 审查优化技术分析模块 — 修死代码/除零/重复定义/冗余导入
- **monitor**: correct target_sell alert direction — price <= ts means stop-loss triggered
- **release**: 补全 .npmignore + package.json ! 反白名单排除敏感数据
- **scripts**: alert_engine.py 直接运行报 ModuleNotFoundError + 清理 patterns_local 残留引用
- **data**: sector fetch_sector_finance 解包 None 崩溃
- **p3**: 技术债修复（SSRF/scheme 白名单/CSV 路径注入/version 动态读取）
- **p1**: 修复 20 项高价值问题（字段契约/并发/指标/安全）
- **p0**: 修复 12 项数据正确性 hotfix 阻塞实盘使用
- **experts**: 产品/用户专家审查后修复 11 项 Critical/High 问题
- **experts**: 修复投票引擎 5 项严重/中等问题 + 估值纳入综合评分
- 深度审查后修复 7 个 Critical + 10 个 High 级别问题
- **ci**: CHANGELOG 过滤 auto-update 自引用与持仓流水
- **fetchers**: 删除 K 线伪装财务的 efinance_finance.py
- **scripts**: registry 加 RLock + sync_version 顶层锚定 + CB 文档一致
- **data**: 71.4 胜率 CLAIM 加样本内披露（5 处文档同步）
- **audit**: P0 健康度修复（数字漂移 / 并发数据竞争 / 文档同步）

### Changed

- **technical**: fix review findings -- dedup API call, config-externalize thresholds, restructure modules
- 全面深度优化——安全修复+消除重复+文档同步
- **chan**: unified aligned_macd() interface for DIF/DEA offset
- **arch**: 第 5 轮修复——参数对象化+测试补齐+异常收窄+CHANGELOG 合并
- **arch**: LazyFetcherRegistry 抽取 + 高复杂度拆分 + PEP562 修正 + 4 域工厂缓存
- **arch**: 深度审查后修复 90+ 项技术债
- **arch**: fetchers 子目录化 + 测试修复 + 兼容性记录
- **arch**: 胖入口下沉 + 补齐数据域 data 层

### Documentation

- 同步至 v1.15.0 并清理 CHANGELOG 重复段
- 更新第四轮审查计划文件
- 更新第三轮审查计划文件（标记完成）
- 记录本轮审查未处理项到 improvement-roadmap [skip ci]
- **experts**: A3 扩展——全仓库校正 9人/6长线/15份 残留引用
- **portfolio**: document risk_summary() and attribution_report() methods
- mark all 24 improvement items complete in architecture review
- update architecture review with execution status tracker
- **changelog**: 合并 2026-07-03 双 Unreleased 段并更新日期
- **docs**: 文档双视角审查后批量修正事实性错误
- 同步 6 种策略 9 因子（漏列 ma_volume_momentum）
- **experts**: 同步 9 人活跃圆桌替换过时 8 人表述

### Testing

- **experts**: B3 新增 test_yaml_consistency 锁死 yaml/硬编码漂移
- **experts**: B2 新增 TestActiveSetSemantics 锁定 active 集语义
- **chan**: add 3 tests for aligned_macd unified interface
- add unit tests for v2.4.0 new modules
- adapt assertions for v2.4.0 expert merge + sector thresholds + screener brief

### Maintenance

- **release**: 同步至 v1.14.3
- black 折行（backtest cli/metrics 无逻辑变化）
- **settings**: 合并 IDE 自动学习的权限 allowlist

### Other

- Merge remote-tracking branch 'origin/main'

## [1.14.2] - 2026-06-29（异常分类 + 输出模板统一 + backtest 解耦 + 文档对齐）

### Fixed

- 异常提示对内置异常做精细化分类（`JSONDecodeError` / `KeyError` / `TimeoutError` / `ConnectionError`）
- `stock.py` 接入统一输出模板（`render_text` 加 footer / `render_brief` 改用 `format_output`）
- `screener.py` ROE 列格式化：`str(x)[:6]` 截断改为 `:.1f` 控制小数位
- `backtest/engine.py` 不再依赖顶级 `screener.py`（解耦到 `strategies.factors.*`）

### Testing

- 补齐 6 类核心 fetcher 单元测试（15 个 case）

### Documentation

- 修复专家人设数字矛盾：8 人/4+4 统一为 9 active/6 长线+3 短线（15 份人设 = 9 active + 6 legacy 框架）
- CLAUDE.md 补齐 5 个未列出的辅助脚本（`calibration_sync` / `hot_rank` / `market_breadth` / `perf_bench` / `snapshots`）
- `scoring.yaml` 未被读取字段加 DEPRECATED 警告（`industry_defaults` / `experts.soros.market_liquidity_floor_yi`）
- 修复 CHANGELOG.md markdown lint 警告

## [1.14.0] - 2026-06-24（回测增强 + 估值模型 + 事件驱动 + 架构重构）

### 🌟 用户亮点

- **回测 ASCII 可视化**：`/backtest` 结果以终端图表展示，无需额外依赖
- **DCF 简易估值模型**：新增贴现现金流估值，辅助判断内在价值
- **EV/EBITDA 估值指标**：补充企业价值/息税折旧前利润估值维度
- **回测止损止盈**：支持设置止损/止盈比例，更贴近实盘交易
- **涨跌停过滤**：回测中可排除涨跌停无法买入的场景，结果更真实
- **事件驱动因子**：大股东增减持 + 监管处罚因子纳入回测引擎
- **盘前简报**：`/monitor briefing` 一键查看市场状态 + 持仓概要 + 关键价位
- **行业归因分析**：持仓收益按行业拆解归因，定位收益来源
- **筹码因子**：选股新增筹码集中度 + 宏观门控过滤

### Added

- **backtest**: 新增 ASCII 可视化模块 + CLI 集成
- **backtest**: 新增止损止盈逻辑 + 涨跌停过滤 + 筹码/分析师/事件因子集成
- **估值**: 新增 DCF 简易估值模型 + EV/EBITDA 估值指标
- **events**: 新增大股东增减持 + 监管处罚事件因子
- **screener**: 新增筹码因子 + 宏观门控模块
- **monitor**: 新增 `/monitor briefing` 盘前简报（市场状态+持仓概要+关键价位）
- **portfolio/performance**: 新增行业归因分析（SectorAttribution）
- **strategies/factors**: Phase 2 架构重构 + 因子增强
- **common**: 新增 CLI 基座模块 + FIELD_MAP 提升为模块级常量

### Fixed

- **scripts**: 修复静默异常捕获 + 清理未使用导入 + 补充测试覆盖
- **data/config**: 修复 `get_source_timeout()` NameError（缺少 ConfigLoader 导入）
- **experts/registry**: 补充 `from typing import Dict`（Python 3.11/3.12 兼容）
- **common**: CircuitBreaker 误触修复（None 返回不触发熔断，仅异常触发）
- **README**: 修复虚假安装命令（plugins marketplace → ./install.sh）
- **CLI**: quote/kline/finance/stock/screener 错误提示接入 format_error()
- **business/stock_analysis**: 数据缺失时显式提示（data_warnings）
- **screener**: 结果为空时提示 /screener init 引导
- **strategies/factors/dividend**: 分红率按行业差异化（银行30%、科技15%等）
- **experts/vote_engine**: 投票边界测试 + TradeLog 集成 + 注册表日志修复

### Changed

- **stock.py**: render_text 可视化增强（emoji+分隔线+颜色图标）
- **common/cache**: 缓存惰性清理（每 50 次写入检查，超 500MB 自动清理）
- **common**: 拆分 `__init__.py` 上帝模块为子模块
- **fetcher**: 工厂函数缓存单例化（性能优化）
- **methodology**: 策略权重文档对齐代码（五因子→七因子模型）
- **stock-help**: SKILL.md 分层展示（核心/进阶/辅助 13 个 skill）
- **learn**: SKILL.md 补全 `model: haiku`

### Documentation

- **skills/experts**: SKILL.md ↔ 脚本现状对齐 + 7 份辅助专家对 agent 可见
- **methodology**: 与 experts/ 单点权威对齐 + 新增 §一.4/§二.6 + 调和打板哲学
- **docs**: 修正 README/CLAUDE.md 元数据漂移（13 skills / 28 fetchers / 15 experts / python 3.11+ / pyyaml 依赖）

### Testing

- **backtest**: 补充策略表现校准模块测试（10 个用例）+ 性能压测（5 个用例）
- **screener**: 补充股票池刷新模块测试（25 个用例）
- **research**: 补充公告/研报模块测试（17 个用例）
- **strategies**: 补充分析师预期因子测试（19 个用例）
- **common**: 补充 metrics 模块测试（8 个用例）
- **data/strategies/fetchers**: 补充 data 层、regime detector、筹码 fetcher 测试
- 新增 13 个测试文件覆盖未测试模块 + 修复 cache DeprecationWarning
- **test_data_fetcher_manager_e2e**: 新增 `test_none_return_does_not_trigger_circuit_breaker`

### Maintenance

- **tests**: 更新 SKILL.md 版本一致性检查至 v1.13.1
- **version**: bump version to v1.14.0
- **ci**: 防止 SKILL.md 版本与测试常量不一致阻塞 release（新增 `scripts/dev/sync_skill_test_versions.py` + pre-commit hook + setup-test action step）
- **ci**: PR 触发集成测试和冒烟测试

## [1.13.0] - 2026-06-18（动量派专家 + 用户体验优化 + 10 模块深度审查）

### ⚠️ 升级须知

- **建议立即升级**：持仓管理存在死锁 bug（`atomic_update` 卡死 10 秒）、技术分析情绪指标无法使用（`sentiment.py` 双致命错误），本次修复后恢复正常
- 无需清理缓存，向后兼容
- 1733 项测试 100% 通过

### 🌟 用户亮点

- **新增第 15 位投资专家「动量派」**：基于利弗莫尔+海龟交易法则，专注价格行为 + 系统化止损纪律。通过 `/stock <代码> debate` 调用
- **新手引导优化**：`/help` 重写为"按目标选入口"表，`/learn` 补充更多概念触发词（PE/ROE/MACD/K线等）
- **持仓管理修复**：不再出现卡死，日报推送恢复正常
- **监控推送修复**：关键点位推送内容完整（之前会缺失持仓/自选信息）
- **回测修复**：`/stock --with-backtest` 胜率等指标正确显示
- **选股优化**：分红率按行业差异化（银行 30%、科技 15% 等），结果为空时自动引导 `/screener init`

### Changed · 用户体验优化

- 新增 `_shared/references/welcome.md` 统一欢迎卡，可被 `/help` 和 `/learn` 复用
- README.md 副标题改写为"把专业 A 股分析变成 9 条对话命令"
- `install.sh` 末尾新增"新手起步"提示

### Fixed · 10 模块深度审查

本次对 10 个核心模块进行深度代码审查，共修复 46+ 项问题。

<details>
<summary>🔴 8 项致命修复（点击展开）</summary>

| 模块     | 问题                                                           | 修复                                     |
| -------- | -------------------------------------------------------------- | ---------------------------------------- |
| 数据获取 | 同花顺 fetcher 返回 K 线收盘价而非实时行情                     | 优先级下调 + 注释说明                    |
| 数据获取 | 雪球行情字段映射错误                                           | 对齐 `prev_close`/`turnover`/`total_cap` |
| 技术分析 | `sentiment.py` 双致命错误（`HttpClient` 不存在 + `NameError`） | 改用 `http_get` + `urlencode`            |
| 技术分析 | `pipeline.py` 数组错位（closes/volumes 长度不一致）            | 统一过滤 `valid_bars`                    |
| 持仓管理 | `atomic_update()` 文件锁死锁                                   | 抽取 `_raw_write()` 避免重入             |
| 持仓管理 | `daily_report.py` 导入错误                                     | 改用 `http_get` + `parse_tencent_line`   |
| 监控     | `compute_key_levels` 返回值缺失                                | 增加 `position`/`watch` 键               |
| 回测     | `stock.py --with-backtest` 字段名映射错误                      | 4 个字段名对齐                           |

</details>

<details>
<summary>🟠 28 项重要修复（点击展开）</summary>

- **数据获取**：Baostock 模块级一次性 login、熔断器配置接入、连接池列表化、HTTP 客户端去重
- **技术分析**：量价评分方向性修复、背离检测容差优化、量价分析窗口优化、亏损公司 OCF 信号修复
- **持仓管理**：日报数据模型对齐 v2、`max_drawdown` 日期对齐、通知状态管理修复
- **监控**：支撑位强度分级、单例缓存、批量行情预取
- **缠论**：`closes` 索引对齐、三买回踩检测逻辑修复
- **筛选策略**：`_stdev` 一致化、分红年数回退逻辑修复、RSI 精度修复、归一化精确总和
- **业务层**：涨跌停判断修复、数组错位消除、PE 分位逻辑复用
- **分类器**：板块类型对齐、重试逻辑、diff guard
- **回测**：死分支删除、循环内导入提升
- **专家系统**：4:4 两极分化分支可达性修复

</details>

<details>
<summary>🟡 10 项轻微修复（点击展开）</summary>

- 清理 21 个 fetcher 文件的 `sys.path.insert` 样板代码
- 光头光脚阳线/阴线检测改用 0.1% 浮点容差
- `report.py` 安全访问 `meta.get('price_num', 0)`
- log 轮转检查频率优化（每次 → 每 10 次）
- `dingtalk.py` 动态导入改为顶层导入
- `merge` 合并后保留 `open`/`close` 字段
- `thresholds.py` 配置缺失时增加 warning 日志
- `classifier.py` 顶部统一导入
- 场景标签从年份改为时间窗口（近1月/近3月/近6月）
- `get_position`/`get_watch` 返回深拷贝副本

</details>

### 测试结果

```text
1733 passed, 45 skipped, 0 failed in ~35s
```

### 累计统计

| 维度           | 数值                                         |
| -------------- | -------------------------------------------- |
| 审查模块数     | 10                                           |
| 提交 commit 数 | 10                                           |
| 修复问题数     | 46+                                          |
| 代码变更       | 1277 insertions, 420 deletions（净 +857 行） |
| 测试通过率     | 100%                                         |

> **emoji 分级说明**：🔴 致命（功能不可用）🟠 重要（结果不准确）🟡 轻微（代码质量）

## [1.12.0] - 2026-06-17（统一版本：V2 量化策略平台 + V2.1 维护）

> 本版本将所有 Sprint 1-26 的 V2 改造合并发布为统一版本 v1.12.0
> 历史 tag（v1.1.0 - v1.11.0、v2.0.0、v2.1.0）已合并到此版本。

### 🌟 用户亮点

- **选股策略全面升级**：5 策略（均衡/质量价值/成长动量/防守低波/拐点修复）权重优化，选股更精准
- **市场状态自适应**：自动识别牛市/熊市/震荡/恐慌 4 种状态，动态调节策略权重
- **选股快照**：保存/对比/列出历史选股结果，方便回溯验证
- **跨策略对比**：`strategy_performance compare` 一键对比 5 策略的夏普/胜率/回撤
- **专家配置 YAML 化**：13 位专家配置从硬编码迁移到 YAML，便于自定义调参
- **选股性能提升**：K 线批量预拉 + 行情财务并行拉取，大幅减少等待时间

<details>
<summary>🔧 技术详情（点击展开）</summary>

### Added

- **Screener V2 量化策略平台**（Sprint 1-26 综合）：
  - 6 因子 z-score 标准化消除跨因子尺度差异
  - 4 状态市场状态机（bull/bear/range/panic）自动调节策略权重
  - 两阶段管线（Phase 1 无 K 线初筛 → Phase 2 仅对 Top N×3 拉 K 线精排）
  - 因子级精修：波动率窗口 20→60 / ROE 趋势下降占比 60% / 动量阈值 p75 / PEG 用 3y CAGR
  - turning_point 两阶段模型：超跌+量能+基本面三重过滤
  - ESG/分红 fetcher 字段映射
- **experts/yaml 机器可读版**：13 个 expert yaml 配置 + 加载器
- **screener.py main() 重构**：提取 `_build_parser()` 和 `_run_main(args)` 助手
- **统一版本号**：`scripts/common/version.py` 暴露 `__version__ = "1.12.0"`
- **C7 README 30s demo**：`scripts/demo.sh` 可重放脚本 + README demo 段

### Changed

- `compute_weighted_score` 支持 market regime overlay
- 策略权重从 V1 经验值升级到 V2
- `_dict_to_finance` 支持 5 个新字段

### Engineering

- 覆盖率 55% → 62.1%（fail-under 60% 达标）
- 168 测试 → 1780 测试（+1612 测试，0 失败）
- 5 个新模块（regime / filters / snapshots / strategy_performance / perf_bench）

</details>

## [1.11.0] - 2026-06-16（反追涨杀跌 + screener 重构 + yaml 迁移）

### Added

- **反追涨杀跌机制**：4 层估值约束嵌入决策引擎
  - `signals.py` 新增估值买卖信号（PE 行业分位底/顶、PEG 偏高）
  - `momentum.py` 新增估值衰减（PE>80%分位 → 动量×0.45，PE>65% → ×0.70）
  - `decide.py` 新增估值硬约束（长线组估值分<20 → 仓位×0.5，<30 → ×0.7）
- **短线专家估值权重提升**：徐翔/赵老哥/养家/作手新一估值权重从 5-8% 统一提升至 12%
- **估值数据注入**：`technical.py` 和 `stock_analysis.py` 自动计算 PE 行业分位并注入 features

### Changed

- **screener.py main() 重构**：提取 `_build_parser()` 和 `_run_main(args)` 助手，便于单测覆盖
- **统一版本号**：`scripts/common/version.py` 暴露 `__version__ = "2.1.0"`
- **性能基准持久化**：`perf_bench.py save` 子命令保存到 `data/perf_benchmarks.json`
- **v2.1.0 扩展视角 yaml 完整迁移**（Sprint 21）：5 个 expert yaml
- 短线组专家情绪/技术面权重相应下调（总权重保持 100%）
- 专家 md 文件权重表同步更新

### Documentation

- 全量更新文档同步至 v1.10.0 / 9 skill 结构

### Engineering

- 覆盖率 61.8% → 62.1%（+0.3%，新增 7 个 \_run_main 测试）
- 测试 1773 → 1780（+7）
- 20 → 21 个独立 commit

## [1.10.0] - 2026-06-15

### Added

- **Skill 整合 13→9**：`/technical` 合并至 `/stock technical`、`/stock-init` 合并至 `/screener init`、`/financial-analyst` + `/investment-researcher` 合并至 `/research`（旧命令保留为 redirect stub，自动跳转）
- **估值增强**：估值因子评分逻辑优化，PE/PB 缺失时对称处理
- **置信度调整**：`compute_confidence_index()` 公式优化，校准贡献上限 ±10 分
- **dev**: 版本自动同步机制

### Changed

- 全量文档同步至 9 skill 结构（README / workflow / user-guide / developer-guide / product-architecture / skill-catalog / SUMMARY.md）
- CHANGELOG 清理重复 [Unreleased] 段，合并为正式 release

### CI/CD

- 优化所有 GitHub Actions 工作流
- 添加 CHANGELOG 自动更新工作流

### Maintenance

- 更新测试版本号和 skill 列表到 1.10.0
- 同步所有版本号到 1.10.0

## [1.9.0] - 2026-06-15

### Added

- **新手引导流程**：帮助用户快速上手
- **专家意见卡片化**：简洁展示投票结果
- **持仓日报推送**：自动生成日报并通知（`scripts/portfolio/daily_report.py`）
- **监控分级推送**：支持 urgent/important/normal 三级（`scripts/monitor/alert_engine.py`）
- **术语解释**：自动检测并解释专业术语
- **风险提示增强**：在输出末尾添加风险提示
- **数据导出 CSV**：支持导出分析结果
- **学习路径**：系统化投资学习教程（`skills/learn/SKILL.md`）
- **情绪温度计**：计算市场情绪指数（`scripts/technical/sentiment.py`）
- **专家逻辑透明**：展示评分推理链
- **长期持有评估**：评估股票是否适合长期持有（`scripts/technical/long_term.py`）
- **portfolio_web.py 拆分**：1289 行拆分为 5 个模块（`scripts/portfolio/web/`）
- **GitHub Release 自动化**：优化 release workflow，新增一键发布脚本

### Fixed

- **新浪 volume 归一化**：修正成交量计算并优化涨跌停检测
- **refresh_pool 全市场获取**：修复从 260 只恢复到 5296 只股票

## [1.8.0] - 2026-06-15

### Added

- **模拟盘（虚拟持仓）**：
  - `PortfolioManager(path, virtual=True)`：虚拟持仓模式，数据存储在 `portfolio_virtual.json`（与实盘隔离）
  - `portfolio_web.py --virtual`：Web 服务支持虚拟/实盘切换
  - `PortfolioManager.is_virtual` / `portfolio_type` / `data_path` 属性
  - `skills/portfolio/SKILL.md`：虚拟持仓文档和使用说明

- **事件日历模块**：
  - `scripts/events.py`：个股事件查询（财报披露、限售解禁、分红）
  - `fetchers/eastmoney_event.py`：东方财富事件日历数据源（已有，新增 CLI 入口）
  - `skills/stock/SKILL.md`：事件日历文档

- **统一输出模板**：
  - `scripts/common/formatters.py`：统一格式化工具（首行结论 + 尾行数据源 + 时间戳）
  - `skills/_shared/references/output-template.md`：12 skill 共用模板规范
  - 12 个 SKILL.md 全部更新：Instructions 段加入模板引用

- **专家合规隔离**：
  - `experts/registry.py`：`LEGACY_ALIAS` 表 + `get_display_name()` 函数
  - 支持未来"虚构化"专家名称，不影响评分函数和 decide.py

- **校准数据同步**：
  - `scripts/calibration_sync.py`：GitHub Gist 双向同步（`--pull` / `--push` / `--auto` / `--status`）
  - 依赖 gh CLI，零 Python 三方依赖

- **专家圆桌胜率卡片**：
  - `experts/decide.py`：`format_debate_output()` 尾部自动附加校准胜率表
  - 样本不足时显示"样本不足，参考价值有限"

- **数据源证据链**：
  - `scripts/common/formatters.py`：`collect_source_evidence()` 工具函数
  - 自动从 fetcher 结果中收集成功/失败源列表

- **回测胜率附加**：
  - `scripts/stock.py --with-backtest`：附加近 60 日回测胜率（win_rate / total_return / sharpe / max_drawdown）
  - `skills/stock/SKILL.md`：--with-backtest 文档

- **结构化 JSON 日志**：
  - `scripts/monitor.py --log-json`：输出完整 JSON（timestamp / cache / sources / summary）
  - `scripts/monitor.py --sources`：升级为表格化健康度矩阵（名称/优先级/状态/失败次数/熔断状态）

- **自审计脚本**：
  - `scripts/dev/check_allowed_tools.py`：SKILL.md vs settings.json 一致性检查
  - `.github/workflows/ci.yml`：接 CI 自动阻断 PR

- **场景化帮助**：
  - `skills/help/SKILL.md`：5 个场景入口（找机会/看大盘/看持仓/深度研究/看板块）

- **property-based 测试**：
  - `tests/test_scoring_properties.py`：13 个 hypothesis 测试（direction_from_score / compute_confidence_index / score_from_dimensions / detect_market_state）

- **mdBook 文档站**：
  - `docs/book.toml` + `docs/src/`：mdBook 配置和页面
  - `.github/workflows/docs.yml`：GitHub Pages 自动部署
  - `docs/tutorials/walkthrough-600519.md`：12 skill 完整演练教程

- **用户画像**：
  - `docs/persona.md`：3 类核心用户画像（散户/学习者/量化爱好者）

- **CHANGELOG 生成器**：
  - `scripts/dev/gen_changelog.py`：Conventional Commits → CHANGELOG 自动生成

- **mypy strict 增量**：
  - `mypy.ini`：common/ 子包 strict 模式
  - `scripts/common/` 全模块类型注解修复（cache / http / utils / parsers / metrics / exceptions / `__init__.py`）

### Changed

- `skills/screener/SKILL.md`：5 个策略名加小白注释（"啥都来点"/"找便宜的好公司"等）
- `skills/portfolio/SKILL.md`：`rebalance` 加别名"调仓建议"
- `scripts/portfolio_web.py`：`--open` 改为默认行为（`--no-open` 可禁用）
- `.github/workflows/ci.yml`：覆盖率门槛 60% → 70%、增加 ruff 静态检查、增加自审计步骤
- `scripts/monitor.py`：重构为结构化输出（check_cache_status / check_sources 返回 dict）

### Fixed

- `skills/screener/SKILL.md`：路径 `data/sector_stocks.json` → `scripts/data/sector_stocks.json`
- `.claude/settings.json`：补齐 `init_pool.py` / `refresh_pool.py` / `patterns_local.py` / `classifier.py` / `events.py` / `calibration_sync.py` 权限
- `tests/test_skill_consistency.py`：`portfolio_virtual.json` 加入 RUNTIME_DATA_FILES 白名单
- `docs/implementation-plan-2026-q3-q4.md`：fenced code block 加 language 标识

## [1.7.0] - 2026-06-12

### 🌟 用户亮点

- **专家圆桌决策引擎**：`/stock <代码> debate` 时，8 位专家自动投票 + 冲突解决 + 仓位建议，输出结构化辩论报告
- **市场状态自动识别**：牛市/熊市/震荡/冰点/亢奋 5 种状态，自动调节专家权重（如冰点时防守专家加权）
- **文档全面修复**：12 个 SKILL.md 深度审查，修复数据路径错误、默认行为歧义等用户会踩的坑
- **新增用户指南**：`docs/user-guide.md`，按场景引导上手

<details>
<summary>🔧 技术详情（点击展开）</summary>

- 专家圆桌决策引擎 `experts/decide.py`（decide.md 代码化）：
  - `detect_market_state()` / `aggregate_votes()` / `format_debate_output()`
  - 双权重矩阵（市场状态 × 投资期限），支持短线/中线/长线
  - 冲突解决：巴菲特否决权、养家情绪周期降权、冰点特殊处理
- 数据层动态线程数与分类型缓存（按数据类型差异化 TTL）
- 文档一致性修复（P0-P3 全部）

### Fixed

- `skills/stock/SKILL.md`：移除 `debate` 双重"默认"声明
- `skills/portfolio/SKILL.md`（4 处）+ `skills/monitor/SKILL.md`（2 处）：数据路径修正
- `skills/stock/SKILL.md`：短线团专家首次出现补全全名

</details>

## [1.6.0] - 2026-06-12

### 🌟 用户亮点

- **美股数据接入**：`/market` 大盘分析新增美股参考（标普500/纳指/道指/VIX/SPY/QQQ），需安装 `yfinance` 包
- **全市场选股**：`/screener --full-market` 覆盖 ~5000 只 A 股，支持按板块筛选（主板/创业板/科创板/北交所）
- **专家量化评分**：`/stock debate` 新增量化基线参考，8 位专家各有专属评分函数，与 LLM 推理分差 >15 时自动提示
- **校准数据回写**：debate 后自动记录预测，下次分析时显示校准因子（如 `校准因子: +0.15`）
- **npm 自动发布**：`git tag v1.6.0 → git push --tags` 自动测试 → npm publish → GitHub Release

<details>
<summary>🔧 技术详情（点击展开）</summary>

- 专家评分硬编码体系：`experts/scoring.py` 8 位专家专属评分函数 + 信心指数计算
- 校准数据自动回写：`experts/calibration.py` 6 个 API，原子写入并发安全
- 全市场股票池：`refresh_pool.py --full-market` 按板块归档，`screener.py` 高效预筛
- 美股数据源：`yfinance_quote.py` / `yfinance_kline.py`，`NOT_HANDLED` 哨兵值隔离 A 股/美股
- 单元测试新增 ~126 个（calibration / scoring / yfinance / screener）

### Changed

- `skills/stock/SKILL.md` debate 流程新增「量化基线参考」和「记录校准数据」步骤
- `skills/market/SKILL.md` 新增「美股参考」段（VIX 避险阈值、美股板块映射 A 股）

</details>

## [1.5.0] - 2026-06-11

### Added

- 回测模块新增 3 个核心指标：
  - `calmar_ratio`：卡玛比率（年化收益/最大回撤），衡量风险调整收益
  - `profit_loss_ratio`：盈亏比（平均盈利/平均亏损），衡量盈亏不对称性
  - `total_trades`：总交易次数，方便统计样本量
- 回测输出 JSON 格式已包含全部 11 个指标（策略/轮次/总收益/平均收益/最大收益/最小收益/胜率/夏普比率/最大回撤/卡玛比率/盈亏比/交易次数）

### Changed

- `scripts/backtest.py`：`run_backtest()` 函数新增指标计算逻辑

## [1.4.1] - 2026-06-11

### Added

- `portfolio_web.py` 启动时自动启用后台监控：每 300 秒扫描持仓+自选股关键点位，交易时段触发预警自动推送
- 新增 `/api/monitor` 端点：查询监控状态和最近预警结果
- Web 页面新增「📡 策略监控」面板：实时显示预警列表和推送状态
- 新增 `--no-monitor` / `--monitor-interval` 参数控制监控开关和频率
- 新增 `scripts/monitor/alert_engine.py`：策略信号引擎，计算持仓+自选股的关键点位（支撑/压力/MACD/均线/目标价），盘中触及即推送
- 新增 `/monitor scan` 命令：扫描全部持仓+自选股，输出关键点位集合
- 新增 `/monitor levels <code>` 命令：查看单股关键点位详情
- 新增 `/monitor check` 命令：盘中检查+推送（支持 `--dry-run` 预览模式）
- `scripts/config/notification.yaml` 新增 `strategy_alert` 配置块：支撑/压力位、目标买入/卖出价、MACD 金叉死叉、均线突破、涨跌停附近、止损止盈线

### Changed

- `skills/monitor/SKILL.md`：version 1.3.1 → 1.4.0，新增 scan/levels/check 命令说明和策略关键点位监控段落
- description 新增"策略关键点位扫描"能力描述

## [1.4.0] - 2026-06-11

### Added

- 新增 `scripts/portfolio_web.py`：零依赖 stdlib HTTP server（`ThreadingHTTPServer`），监听 `127.0.0.1:8765`，提供持仓/自选的 HTML 表单录入 + JSON Webhook API
- 新增 6 个路由：`GET /`、`GET /api/health`、`GET /api/positions`、`GET /api/positions/{code}`、`POST /api/positions`（`action` 分发）、`GET /favicon.ico`
- 新增 8 个 webhook action：`add_position` / `reduce_position` / `remove_position` / `update_position` / `tag_position` / `untag_position` / `add_watch` / `remove_watch`
- 业务坑点显式防护：`add_watch` 的 0 值陷阱 → 400；`update_position` tags 整列表覆盖 → 警告；`reduce_position(quantity<=0)` → 400
- HTML 表单内置本地股票名补全（扫 `data/portfolio.json` / `portfolio_example.json` / `sector_stocks.json`），不联网
- 新增 `tests/test_portfolio_web.py`：49 用例覆盖路由、action 校验、并发安全、端到端
- `tests/smoke_test.sh` 末尾追加段 7 冒烟用例（5 个断言：health / HTML 表单 / POST 落库 / GET 读出 / 405 校验）

### Changed

- `skills/portfolio/SKILL.md`：version 1.3.1 → 1.4.0，allowed-tools 新增 web 启动命令，正文加「Web 录入（可选）」段，Guardrails 增补并发写警告
- `README.md`：5 分钟上手段补充"本地 Web 录入"小节
- `.claude/settings.json`：`permissions.allow` 追加 `Bash(python3 scripts/portfolio_web.py *)`

## [1.3.3] - 2026-06-11

### Changed

- README 全面重构：PM / 用户专家 / 产品专家三维优化，体积从 20638 bytes 降至 ~8700 bytes（−58%）
- README 新增 Hero 段 + 4 个 status badge + 5 分钟上手最短路径 + 4 个典型场景（自上而下选股 / 诊断持仓 / 板块挖掘 / 深度研究）
- README 新增"12 个 skill 速查表"，按"决策/专家/环境/选股/组合/技术/验证/数据/研究/辅助"七大类分组，`stock-debate` 独立成行 + 🌟 视觉强调
- 4 个典型场景后追加特色功能 callout，点名 8 位投资专家为独特卖点
- GitHub 仓库地址统一为 `https://github.com/CurtisTong/stock-analyzer-skill`（README / CHANGELOG / package.json / plugin.json 全部对齐）

## [1.3.2] - 2026-06-10

### Added

- 新增 `skills/_shared/references/`：集中管理代码前缀、脚本目录、五层分析框架三份共享文档
- 新增 `skills/stock/reports/full-template.md`：stock 深度报告完整模板外移
- 新增 `tests/test_skill_metadata.py`：100 个 SKILL.md 元数据校验测试（frontmatter、description、章节、过期路径等）
- 新增 `scripts/stock.py` 五层分析 CLI（薄 CLI，路由到 `business.StockAnalysisService`）
- 新增 `experts/__init__.py` + `experts/registry.py`：8 位专家人设沉淀为 Python `ExpertProfile` 数据类 + `EXPERT_REGISTRY` 字典 + `direction_from_score()` / `apply_veto()` 等可调用 API
- 新增 `experts/scoring.py`：`score_from_dimensions()` 按权重加总 + `score_expert()` 启发式端到端打分
- 新增 `tests/test_business.py` (25)、`tests/test_monitor.py` (21)、`tests/test_portfolio.py` (34)、`tests/test_channels.py` (24)、`tests/test_experts.py` (40) 五份缺失层测试
- fetchers 新增 `get_fetchers_by_domain()` + `list_data_domains()` 查询 API（按 quote/kline/finance/flow/lhb/event/chip 数据域组织）

### Changed

- 12 个 SKILL.md 全面升级 frontmatter：新增 `version: 1.3.1` / `model` (haiku/sonnet/opus 按场景分配) / `allowed-tools` / 3 个命令式 skill 加 `disable-model-invocation: true`
- description 全面改写：从"硬编码 `/X` 触发句"升级为"能力 + 触发场景"（平均长度 110 → 116 字符）
- 删除 5 处过期路径表述 "当前 skill 目录到包根目录为 `../../..`"，统一为"Claude Code 工作目录即为项目根目录"
- 抽取 stock/market/sector/portfolio/financial-analyst/investment-researcher 的"数据获取"段为共享引用，消除 ~50 行重复
- `install.sh` 全局同步从 `cp -r` 改为 `ln -s`，单源真相
- `backtest` description 从 42 字符扩到 94，加入策略对比/胜率验证场景说明
- `screener.py::hard_filter` 改为 7 行适配器，业务逻辑全部下沉到 `business.ScreeningService._hard_filter`（包含完整 ST/退市/EPS/商誉/质押/涨跌停/板块差异化规则集）
- `screener.py::daily_features` 和 `business._compute_features` 中的量价信号统一复用 `technical.volume.volume_analysis`（消除三处重复实现）
- `technical/scoring.py` 改为从 `config/scoring.yaml` 读取 `_STOCK_TYPE_WEIGHTS` / `_MARKET_WEIGHT_ADJUSTMENTS` / `alignment_scores`（YAML 缺失时回退到代码内硬编码默认）
- `data/cache.py` 迁移到 `common/cache.py`，消除 common ↔ data 循环依赖（删除 30+ 行 `__getattr__` 魔术和延迟加载）
- `chan/macd.py` 重命名为 `chan/area.py`（消除与 `technical/macd.py` 的命名空间冲突）
- fetchers/`__init__.py` 按 7 个数据域分块注释 + `_DOMAIN_FACTORIES` 注册表

### Removed

- 删除 `scripts/api/`（quote_cli.py + screener_cli.py）：0 调用方，与顶层 `scripts/quote.py` / `scripts/screener.py` 重复
- 删除 6 个空目录遗存：`scripts/infrastructure/{data,http}/`、`tests/{fixtures,integration,mocks}/`、`tests/unit/{test_strategies,test_technical}/`
- 删除 `config/industry_thresholds.yaml`（4 行业 sample 死代码）+ `config.get_industry_threshold()`（0 调用方），单一数据源回退到 `data/industry_thresholds.json`
- 删除 `common/__init__.py` 中 30+ 行循环依赖处理代码（`__getattr__`、`_get_cache_module`、`_get_cache_items`）
- 删除 `screener.py` 中重复的 `_get_min_survival_cap` / `_get_goodwill_warning_threshold` / `_get_pledge_warning_threshold` / `_get_board_limit` 4 个辅助函数

### Fixed

- README/CLAUDE.md/plugin.json/marketplace.json 中 skill 数量从 8/11 混用统一为 12
- `plugin.json` / `marketplace.json` version 从 1.0.0/1.1.0 升到 1.3.1，与 package.json 对齐
- 旧 `init-pool` skill 不再在源目录存在（install.sh 重跑后自动清理残留）
- `business.StockAnalysisService._analyze_technical` 中 `kdj_full(closes)` 缺参数 bug（实际签名要求 `(closes, highs, lows)`）— 此前因 0 调用方未被暴露
- `chan/beichi.py` 中 `_ema_series(dif_series, 9)` 比 `dif_series` 短 8 元素导致 `list index out of range` — 此前因 0 调用方未被暴露
- `ScreeningService.screen()` 中 `quote_map` key 与 normalized_codes 不匹配的潜在 bug（用纯数字 code 作 key，但查找用 `sh/sz` 前缀，永远查不到）— 此前因 0 调用方未被暴露
- `experts/scoring.py` 评分模块 4 项修复：
  - `_score_fundamentals` 注释与实际权重不符（"加权"改为"均分"）
  - `_score_valuation` 在 pe/pb 都缺失时返回 0 而非 50（修复不对称边界）
  - `dimension_breakdown` 增加 0-100 clamp，与 `score_from_dimensions` 一致
  - "风险"维度评分逻辑反直觉，改为正面评分（基本面 40% + 估值安全 30% + 低负债 30%）

## [1.3.1] - 2026-06-10

### Added

- 新增雪球（`xueqiu_quote.py`）和同花顺（`ths_quote.py`）两个行情 Fetcher，行情源从 7 个扩展到 9 个
- 新增企业微信（`wechat.py`）和钉钉（`dingtalk.py`）webhook 告警通道，支持 markdown 与加签安全设置
- 新增资金面（筹码）数据模块：`scripts/data/chip.py` + `scripts/chip.py` CLI，集成融资融券/股东户数/十大流通股东三个数据源
- 评分引擎新增资金面因子（上限 +10 分，下限 -5 分），支持利空信号正确扣分

### Changed

- `chan.py`（591 行）重构为 `chan/` 包下的 9 个独立模块（merge/fenxing/bi/xianduan/zhongshu/macd/beichi/maidian/**init**），保持原有 API 向后兼容
- `backtest.py` 数据获取改为 8 线程并发，批量回测性能显著提升
- `monitor/health.py` 新增缓存清理（`--cleanup`）、最大文件数告警（默认 2000）和大小阈值告警（默认 500MB，可通过 `STOCK_CACHE_MAX_SIZE_MB` 环境变量调整）
- `FinanceRecord` 数据类型新增 `goodwill`（商誉，亿元）和 `pledge_ratio`（质押比例，%）字段

### Documentation

- 更新 `docs/optimization-report.md`：v1.3.1 技术架构优化实施报告
- 同步 `docs/product-architecture.md`、`docs/developer-guide.md` 数据源矩阵与技能清单

## [1.3.0] - 2026-06-10

### Added

- 新增预置默认股票池数据（`sector_stocks.default.json`），内置 14 个板块核心标的
- `init_pool.py` 新增 `--default` 参数，支持离线模式直接使用预置数据
- `refresh_pool.py` 新增 `--default` 参数，支持离线模式初始化
- API 失败时自动 fallback 到预置默认数据，确保零配置即可使用

### Changed

- `init_pool.py` 移除 token 硬性检查，无 token 时自动尝试免费访问或使用预置数据
- `refresh_pool.py` 移除 token 硬性检查，无 token 时也能正常工作
- 更新 `stock-init` skill 文档，说明免费数据源特性

### Documentation

- 更新 SKILL.md：新增 `--default` 参数说明和离线使用方式
- 更新 README.md：突出"零配置即可使用"特性
- 更新 CHANGELOG.md：记录本次变更

## [1.2.3] - 2026-06-09

### Changed

- 更新 `methodology.md`：策略权重更新为五因子模型，新增波动率因子权重配置
- 更新 `docs/product-architecture.md`：添加五因子详解表格，更新策略权重与代码一致

### Documentation

- 明确五因子模型：质量、估值、动量、流动性、波动率
- 添加各因子评分逻辑说明

## [1.2.2] - 2026-06-09

### Changed

- 更新 `workflow.md`：新增 monitor、stock-init、backtest、help 等 4 个 skill，扩展工作流至 12 个技能
- 更新技能速查表：添加决策门槛量化标准（监控告警、回测验证）

### Documentation

- 更新投资专家工作流：持仓实时监控链路、策略回测验证
- 完善交接字段与决策门槛

## [1.2.1] - 2026-06-09

### Changed

- 更新 `docs/product-architecture.md`：新增技术架构章节，添加三层架构设计、核心技术组件、数据源矩阵、行业差异化阈值表格
- 更新 `docs/developer-guide.md`：更新项目结构，添加 BaseFetcher/CircuitBreaker/DataFetcherManager 核心技术说明，扩展数据源架构文档

### Documentation

- 完善开发者指南中的扩展开发说明
- 添加健康检查和回测验证命令说明

## [1.1.0] - 2026-06-08

### Added

- 新增 `/help` skill，显示所有可用 skills 和使用说明
- 支持 `/stocks` 和 `/skills` 作为 `/help` 的别名
- 在 help 中包含工作流建议和使用示例

### Changed

- 将项目重构为 Claude Code plugin 格式
- 创建 `.claude-plugin/plugin.json` 和 `marketplace.json`
- 将 `.claude/skills/` 移动到 `skills/` 目录
- 更新 README.md 安装说明，支持 plugin 方式安装

### Fixed

- 优化 skill description 提高触发准确率

## [1.0.0] - 2026-06-05

### Added

- 初始版本发布
- 8 个股票分析 skills：
  - `/stock` - 单股分析（quick/full/debate 模式）
  - `/market` - 大盘复盘（full/quick/intraday 模式）
  - `/sector` - 板块分析（overview/compare/stock 模式）
  - `/portfolio` - 持仓健康检查（health/rebalance/compare 模式）
  - `/screener` - 多因子选股策略系统
  - `/technical` - 纯技术分析（quick/full 模式）
  - `/financial-analyst` - 财务分析 agent
  - `/investment-researcher` - 投资研究 agent
- 完整投资方法论（methodology.md）
- 8 人专家圆桌系统（巴菲特/林奇/索罗斯/段永平 + 徐翔/赵老哥/炒股养家/作手新一）
- 5 种选股策略（均衡精选/质量价值/成长动量/防守低波/拐点修复）
- 行业差异化阈值（金融/消费/科技/周期/医药/制造/能源/地产）
- 工具脚本（Python stdlib only）：
  - quote.py - 腾讯实时行情
  - finance.py - 东财财务数据
  - kline.py - 新浪 K 线
  - announcements.py - 东财公告/研报
  - screener.py - A 股多因子选股器
  - technical.py - 纯技术分析
  - classifier.py - 个股类型分类
  - chan.py - 缠论结构
  - patterns_local.py - A 股本土战法形态
- 静态参考数据：
  - sector_etf.csv - 板块 ETF 清单
  - sector_stocks.json - 板块核心标的库
  - portfolio_example.json - 持仓配置示例
- 端到端冒烟测试（tests/smoke_test.sh）
- 贡献指南（CONTRIBUTING.md）
- 工作流编排（workflow.md）

### Technical Details

- 零项目依赖：不引用任何业务项目内文件
- 零外部 Python 库：只用 stdlib（urllib + json + pathlib）
- 支持 Codex（.agents/skills/）和 Claude Code（.claude/skills/）两套入口
- 所有数据 API 在国内直连，无须代理

---

## 版本说明

- **主版本号**：不兼容的 API 变更
- **次版本号**：向下兼容的功能性新增
- **修订号**：向下兼容的问题修正

## 链接

- [GitHub 仓库](https://github.com/CurtisTong/stock-analyzer-skill)
- [问题反馈](https://github.com/CurtisTong/stock-analyzer-skill/issues)
- [发布页面](https://github.com/CurtisTong/stock-analyzer-skill/releases)
