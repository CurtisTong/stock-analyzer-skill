# CLAUDE.md

This file provides guidance to Claude Code (claude.ai/code) when working with code in this repository.

> 版本：v1.35.0 | 更新日期：2026-12-03

## 项目概述

A-share 股票分析 Claude Code 插件，提供 12 个 skill（8 核心 + 4 变体）：`/stock`、`/market`、`/sector`、`/portfolio`、`/screener`、`/backtest`、`/research`、`/stock-help` 以及变体 `/stock-technical`、`/portfolio-web`、`/portfolio-natural`、`/learn`。运行时零外部依赖（仅 stdlib + PyYAML 配置加载），数据源为国内 API（腾讯、东方财富、新浪）+ 37 个 fetcher 类（对外口径，实测 39；11 数据域）跨 11 数据域故障转移（数量口径见 docs/product-architecture.md §2.1）。

**板块数据优先级（v1.20.1 新增）**：`akshare 同花顺(stock_board_industry_summary_ths)` → `东方财富 push2 clist` → 降级为 `sector_etf.csv + quote.py` 拼接。推荐入口 `python3 scripts/sector_summary.py -j --top 30`（含净流入/领涨股/上涨家数等字段）。

**整体任务超时（v1.20.1 新增；v1.21.0 调整为 1800s）**：screener 已接入 watchdog 线程，默认 1800s deadline（从 600s 升级以覆盖全市场 3323 只 K 线；可通过 `--deadline SEC` 或环境变量 `STOCK_SCREENER_DEADLINE` 自定义）。akshare 永久挂起时,watchdog 触发 `os._exit(2)` 并往 stderr 打一行 `⚠️ Watchdog timeout (Ns), exiting...`,stdout 不会有部分结果——这是真终止路径,不是软降级。`scripts/screener.py` 的 `sys.exit(2)` + JSON 分支需业务主动抛 `ScreenerTimeoutError` 才会命中（当前无调用方）,实际极少触发。

**已合并命令**（排查"为什么没有这个命令"时参考）：`/technical` -> `/stock technical`；`/stock-init` -> `/screener init`；`/financial-analyst` + `/investment-researcher` -> `/research`。

## 常用命令

```bash
# 单元测试
python3 -m pytest tests/ -x -q

# 包含网络请求的测试
python3 -m pytest tests/ -x -q --run-network

# 端到端冒烟测试
./tests/smoke_test.sh
# 或
npm test

# 运行单个脚本（从项目根目录）
python3 scripts/quote.py sh600989
python3 scripts/finance.py sh600989
python3 scripts/kline.py sh600989
python3 scripts/technical.py sh600989
python3 scripts/screener.py --strategy balanced
python3 scripts/chan.py sh600989
python3 scripts/classifier.py sh600989
python3 scripts/backtest.py --codes sh600989
python3 scripts/strategies/patterns/ma_volume_strategy.py sh600989  # MA+成交量组合策略
python3 scripts/monitor.py                                         # 数据源健康检查 + 缓存管理
python3 scripts/init_pool.py
python3 scripts/init_pool.py --default  # 离线模式
python3 scripts/refresh_pool.py
python3 scripts/calibration.py record/verify/report/factor/pending
python3 scripts/calibration_backfill.py status/verify/import  # 校准回填与管理（v2.4.3）
python3 scripts/portfolio_web.py --port 8765
python3 scripts/stock.py sh600989          # 五层分析业务层入口（JSON 友好）
python3 scripts/chip.py sh600989           # 资金面：融资融券 / 股东户数 / 十大流通

# 辅助脚本（变更详见 CHANGELOG）
python3 scripts/calibration_sync.py        # 校准数据同步（远程→本地）
python3 scripts/hot_rank.py --top 20      # 热度榜（活跃 Top N；仅支持 --top/--days，不支持单股查询）
python3 scripts/market_breadth.py          # 市场宽度分析（涨跌家数/涨停统计）
python3 scripts/perf_bench.py              # 性能基准测试（fetcher/scoring 耗时）
python3 scripts/snapshots.py list          # 分析快照管理（缓存历史分析结果）
python3 scripts/multi_stock_backtest.py    # 多股票批量回测（遍历股票池对比策略）
python3 scripts/multi_stock_backtest.py --update-validation    # 跑完自动写 data/strategy_oos_validation.json，升级 STRATEGY_VALIDATION 默认 in_sample → oos_verified
python3 scripts/strategy_performance.py    # 策略表现跟踪（记录/查询历史信号）
python3 scripts/rsi_iteration.py --fixture    # RSI 自我迭代闭环自检（合成证据）
python3 scripts/rsi_iteration.py --bars-json <snapshot> --update-record docs/design/rsi-decision.json
python3 scripts/rsi_walk_forward.py          # RSI walk-forward（滚动训练选臂 + 验证段，默认 canonical 双池）
python3 scripts/rsi_evidence.py pack --snapshot <snapshot> --out-dir reports/evidence
```

## 三层架构

```
scripts/
├── business/     # 业务逻辑层（stock_analysis.py, screening_service.py）
├── common/       # 基础设施层（HTTP、编码、字段映射、BaseFetcher、CircuitBreaker）
├── config/       # 外部化配置（YAML）— scoring/data_source/limits/industry_thresholds
├── data/         # 数据类型（Quote, KlineBar, FinanceRecord）+ 磁盘缓存
├── fetchers/     # 多数据源 Fetcher（37 个 fetcher 类 × 11 数据域，优先级故障转移）
├── strategies/   # 筛选策略系统（6 策略 × 9 因子维度 + 模式策略）
├── technical/    # 技术分析（MACD/KDJ/BOLL/RSI/均线/量能/缠论）
├── monitor/      # 消息推送（NotificationManager + 多通道适配器）
├── portfolio/    # 持仓管理（v1.16.0 部分拆分：analytics + rebalance 是 manager 的子模块入口）
└── *.py          # 顶层 CLI 脚本（SKILL.md 直接调用的入口）
```

**数据流**: SKILL.md → Claude Code 调用 `scripts/*.py` → `fetchers/` 多源获取（自动故障转移）→ `business/` 业务逻辑 → 输出分析结果

## 关键抽象

- **BaseFetcher / DataFetcherManager** (`scripts/common/fetcher_base.py`): 数据源抽象基类 + 优先级故障转移管理器，集成 CircuitBreaker + RateLimiter（`common/__init__.py` 仅 re-export）
- **CircuitBreaker** (`scripts/common/circuit_breaker.py`): 线程安全熔断器（closed/open/half-open）
- **RateLimiter** (`scripts/common/rate_limiter.py`, 2026-07-21, v1.16.0 hardening): per-provider 并发信号量 + 429 指数退避；新增 `slot()` contextmanager 强制 try/finally 释放信号量（防 泄漏），新增 `is_provider_disabled()` 与 `CircuitBreaker` 编排（正交抑制）；模块级 helpers：`rate_limiter_slot()` / `is_provider_disabled()`
- **silent_fallback** (`scripts/common/exceptions/silent_fallback.py`, v1.16.0): `log_silent_fallback()` 统一吞错日志出口，对 HIGH/MEDIUM `except Exception:` 加显式 WARNING（`extra={silent: True}` 便于 grep）；规模已远超初版——**生产代码 195 处调用 / 96 文件，含测试 223 处 / 101 文件**（2026-12-03 实测，旧文档写的「18 处 / 12 文件」是 v1.16.0 快照，已失真 10 倍）。@silent_fallback 装饰器与 SilentFallbackError 未实现，不要引用
- **fallback_telemetry** (`scripts/common/fallback_telemetry.py`, 2026-12-03 拆分): 降级遥测——跑批计数器 `record()`/`counters()`、跨进程 wire（`FALLBACK_WIRE_ENV` + `emit_wire`/`parse_wire`）、汇总渲染 `format_summary`、`merge`。只持计数不持去重状态；组合快照由 `silent_fallback.silent_fallback_stats()` 合成后传入。`silent_fallback` 保留日志+去重+限速热路径并对上述 API 做薄封装，既有调用方与测试无需改动
- **lint_silent_excepts** (`scripts/dev/lint_silent_excepts.py`, v1.16.0): CI 阻断 lint（默认 advisory，CI 用 `--strict` 启用 exit 1）
- **异常体系** (`scripts/common/exceptions/__init__.py`): `StockAnalyzerError` → `DataError` / `BusinessError`
- **ConfigLoader** (`scripts/config/loader.py`): YAML 配置加载器，支持点分路径访问和缓存
- **board_overrides** (`scripts/config/disclosure.yaml`, 2026-07-21): 按股票代码前缀差异化财报披露 deadline（主板/科创板/北交所）
- **数据类型** (`scripts/data/types.py`): `Quote`、`KlineBar`、`FinanceRecord`、`FinanceMeta` dataclass
  - FinanceRecord 数值字段 `Optional[float]=None`（2026-07-21），区分"未披露"与"真为 0"
  - FinanceMeta 携带元信息：source/fallback_source/periods/is_degraded/cache_hit
- **策略注册表** (`scripts/strategies/registry.py`): 6 种内置策略（balanced/quality_value/growth_momentum/defensive/turning_point/ma_volume_momentum）
- **RSI 全链路** (`scripts/technical/rsi.py` + `scripts/config/rsi.yaml`): 唯一计算实现（`backtest._calc_rsi` 为薄封装）+ 唯一阈值源（`get_rsi_config()`），状态（`rsi_features`）与事件（`rsi_events`，边沿触发 + cooldown）分离；背离检测唯一入口 `detect_divergence()`（研究脚本也必须调用，禁止本地副本）。设计/证据分级/验收口径见 [docs/design/rsi-scheme-design.md](docs/design/rsi-scheme-design.md)；`scripts/rsi_alert.py` 是 P3 提醒的生产入口。自我迭代闭环见 [docs/design/rsi-evidence-loop.md](docs/design/rsi-evidence-loop.md)：`scripts/rsi_iteration.py` 一条命令重跑事件研究+评分门槛、写 `docs/design/rsi-decision.json`；`--check` 从记录恢复参数严格对账（schema v3：数值/参数/配置指纹/pending 双向/多池指纹去重，`arms_identical` 判 insufficient；第二轮补 H2 时间分段验证、主假设 BH-FDR q≤0.1、`--require-clean`；评分回测过滤停牌/一字板）；真正的 walk-forward 由独立脚本 `scripts/rsi_walk_forward.py` 完成（滚动训练选臂→验证段执行→静态基线对照，不写决策记录）；`scripts/rsi_evidence.py` 负责快照 sha256/清单/pack；canonical 双池 OOS 快照为 `tests/fixtures/rsi/baostock_core.json.gz` 与 `baostock_extended.json.gz`（Baostock BSD-3，31 股/池，已入 git）。
- **OOS 验证状态机** (`scripts/strategies/oos_validation.py` + `registry.py:STRATEGY_VALIDATION`): 双层架构——registry 默认值（git tracked，立场默认怀疑 in_sample）+ `data/strategy_oos_validation.json` 运行时覆盖。`get_validation(name)` 合并两层；升级阈值 n_stocks ≥ 30 + win_rate ≥ 50 + total_return > 0 → oos_verified。多池联合判定为默认路径（v1.23.1 起）：`--update-validation` 单池只记录该池，**≥2 个池且全部达标**才升级（`evaluate_multi_pool` 强制，单池一律 in_sample）。`scripts/screener.py:_emit_json_with_validation` 与 `scripts/backtest/cli.py:_attach_validation` 透传 `_validation_status / _validation_note / win_rate_pct / n_stocks` 到 JSON 输出。35 项单元测试覆盖于 `tests/unit/test_oos_validation.py`（2026-12-03 实测 35；旧文档写 27 已漂移）。详见 [docs/strategy-validation.md](docs/strategy-validation.md)。
- **模式策略** (`scripts/strategies/patterns/`): MA10/MA21 金叉 + 放量 2.5x 组合策略（⚠️ 71.4% 胜率、+6.39% 平均收益为**样本内拟合**，5 只股票平均 59.7%，未经外样本验证）+ 三阴一阳战法
- **专家系统** (`experts/`): 16 份投资专家人设（8 legacy active=False + 8 active=True；含合并型 `value_anchor` / `topic_leader` / `emotion_tech` / `value_institution`，补盲区 `sector_specialist` / `risk_manager`，v2.2.0 新增 `momentum_trader`）；人设配置在 `experts/yaml/*.yaml`，由 `registry.py` 注册；`decide.md` 决策整合规则 + `vote_engine.py` 投票整合

## Skill 索引表（12 个）

| Skill                | 触发场景                                     | 主入口脚本                                                                            | 备注                                   |
| :------------------- | :------------------------------------------- | :------------------------------------------------------------------------------------ | :------------------------------------- |
| `/stock`             | 单股五层分析 + 8 人圆桌辩论                 | `scripts/stock.py`                                                                    | JSON 入口（5+3 圆桌）                     |
| `/stock-technical`   | 纯技术面（均线/MACD/KDJ/BOLL/RSI/缠论/战法） | `scripts/technical.py`                                                                | stock 子模块                           |
| `/market`            | 大盘快评 / 完整复盘 / 盘中分时               | `scripts/quote.py` + `scripts/kline.py`                                               | 指数/ETF/美股                          |
| `/sector`            | 板块全景 / 标的对比 / 板块内筛选             | `scripts/sector.py` + `scripts/refresh_pool.py`                                       |                                        |
| `/portfolio`         | 持仓 CRUD + 自选 + 健康检查 + 调仓           | `scripts/portfolio_web.py` + `scripts/portfolio/manager.py`（facade） + `analytics.py` + `rebalance.py`（v1.16.0 拆分） | Web 服务 :8765                         |
| `/portfolio-web`     | Web 录入服务（HTTP API）                     | `scripts/portfolio_web.py`                                                            | portfolio 子模块                       |
| `/portfolio-natural` | 自然语言 → 命令映射（NL → API）              | `scripts/portfolio_web.py`                                                            | portfolio 子模块                       |
| `/screener`          | 6 策略 × 9 因子批量选股 + 股票池初始化       | `scripts/screener.py` + `scripts/init_pool.py`                                        |                                        |
| `/backtest`          | 策略历史回测（11 项指标 + 6 策略对比）       | `scripts/backtest.py` + `scripts/strategy_performance.py`                             |                                        |
| `/research`          | 财务建模 / 排雷 / DCF / 全维度研究报告       | `scripts/stock.py --with-backtest` + `scripts/announcements.py` + `scripts/events.py` |                                        |
| `/learn`             | 学习助手（PE/ROE/MACD/K 线/缠论/新手入门）   | 无脚本调用                                                                            | 纯教学                                 |
| `/stock-help`        | 帮助索引（场景入口 + skill 一句话表）        | 无脚本调用                                                                            | meta 索引（f4b3ad7 由 `/help` 重命名） |

## Experts 全表（16 份）

| Expert              | 类型     | 状态   | 简介                                                |
| :------------------ | :------- | :----- | :-------------------------------------------------- |
| `buffett`           | 价值     | legacy | 高 ROE + 低 PE + 强 FCF + 长期持有                  |
| `lynch`             | 成长     | active | Buy What You Know + PEG < 1 + 6 类股票分类          |
| `soros`             | 宏观     | active | 反身性理论 + 凯利公式 + 趋势跟踪                    |
| `duan_yongping`     | 价值     | legacy | 商业模式 + 本分企业文化 + "PE 就是 PE"              |
| `xu_xiang`          | 短线     | legacy | 涨停板战法 + T+1 次日出 + 5% 硬止损                 |
| `zhao_laoge`        | 短线     | legacy | 二板定龙头 + MA 多头排列 + 强者恒强                 |
| `chaogu_yangjia`    | 短线     | legacy | 情绪周期四阶段 + 涨停家数/炸板率/昨涨停溢价         |
| `zuoshou_xinyi`     | 短线     | legacy | 二波低吸 + K 线反转 + 不加仓纪律                    |
| `value_anchor`      | 价值合并 | legacy | 巴菲特 0.55 + 段永平 0.45 双锚（v2.4.0 合并入 value_institution）|
| `topic_leader`      | 短线合并 | active | 徐翔 0.5 + 赵老哥 0.5 龙头战法                      |
| `emotion_tech`      | 短线合并 | active | 养家 0.5 + 新一 0.5 情绪技术复合                    |
| `sector_specialist` | 行业     | active | 按 5 大行业类差异化阈值（消费/科技/医药/周期/金融） |
| `institution`       | 机构     | legacy | 高瓴/红杉框架 + 5-10 年产业投资 + 14 项阈值（v2.4.0 合并入 value_institution）|
| `risk_manager`      | 风控     | active | Howard Marks 二阶思维 + 风险预算 + 集中度约束       |
| `momentum_trader`   | 动量     | active | 利弗莫尔关键转折 + 海龟交易法则（v2.2.0 新增）      |
| `value_institution` | 价值机构 | active | value_anchor + institution 合并（v2.4.0 新增）     |

> `legacy active=False` 8 人已合并入 active 专家；`active` 8 人由 `experts/registry.py` 注册并被 `experts/vote_engine.py` 在 debate 模式调用。

## CI 防漂移机制

- **SKILL.md 版本同步**：`scripts/dev/sync_skill_test_versions.py` 扫描所有 `skills/*/SKILL.md` 的 `version:` 字段，自动构建 `VERSION_OVERRIDES` 同步到 `tests/contracts/test_skill_metadata_sync.py::EXPECTED_SKILLS`；`--check` 模式作为提交前门禁
- **pre-commit hook**（`.pre-commit-config.yaml`）：`sync-skill-test-versions`（pre-commit stage）自动同步；`check-skill-test-versions`（pre-commit stage）作为提交前验证
- **GitHub Action**（`.github/actions/setup-test/action.yml`）：CI 测试 job 在 `pip install` 之后跑 `sync_skill_test_versions.py`，确保 release workflow 的 test job 不会因版本漂移而阻塞 publish
- **版本号同步（声明式全目标）**：`scripts/dev/sync_version.py` 以 `package.json` 为单一版本源，同步 `pyproject.toml` + `plugin.json` + `marketplace.json` + `skills/*/SKILL.md` + `methodology.md` + README badge/footer + `docs/product-architecture.md` + `CLAUDE.md` + `docs/INDEX.md` + 测试常量，另校验 CHANGELOG 最新段（`--check` 门禁，v1.23.1 起）；避免发版时手动多处修改
- **一键发版**：`python3 scripts/dev/release.py X.Y.Z`（`--dry-run` 可预览）串起 bump → 版本/发版日期同步 → 12 条发版门禁 → commit → tag → push；tag push 触发 `.github/workflows/release.yml`（npm OIDC Trusted Publishing + GitHub Release），补发/重跑用 Actions 手动触发同一工作流。详见 [docs/release-process.md](docs/release-process.md)
- **手动验证**：`python3 scripts/dev/sync_skill_test_versions.py --check`

## 开发约定

### Python

- 运行时零外部依赖（仅 stdlib + PyYAML 配置加载）；测试与 lint 阶段可选依赖（pytest / black / flake8 / hypothesis 等，详见 `[project.optional-dependencies.test]`）
- 避免循环导入：使用函数内延迟导入模式（`_get_common_helpers()`）
- 从项目根目录运行脚本，`pyproject.toml` 已配置 `pythonpath = ["scripts"]`
- 可选第三方库（akshare, efinance, baostock 等）运行时自动检测，缺失时静默跳过
- 可选环境变量 `EASTMONEY_UT_TOKEN`：用于涨跌停统计。缺失时涨跌停数据降级（limit_up=0），情绪温度判不准但不影响主流程。配置方式见 `.env.example`

### 测试时点（新鲜度 / 过期判定）

凡被测代码内部会读「现在」（`date.today()` / `datetime.now()` / `time.time()`，**含传递调用**：如 `_build_kline_quality` → `stale_trading_days`）的用例，**禁止写死日期后再断言新鲜度**：数据会老化，用例会在某天之后必然失败，且与代码改动无关。本仓 2026-12 已修过一次此类 time bomb —— `test_build_kline_quality_qfq_fresh_is_clean` 把最后一根 K 线写死成 `2026-11-27` 却断言 `degraded == []`，在 11-30 之后稳定失败。

**五种正确姿势**（按优先级）：

1. **显式注入时点**（首选）：生产函数留 `today=None` / `now=None` / `as_of=None` / `checked_at=None`，测试传入固定值。例：`check_finance_freshness(fin, today=date(2025, 4, 15))`、`_compute_staleness_decay(end, as_of="2025-06-30")`、`envelope_rows(..., checked_at=...)`
2. **打桩时钟钩子**：`monkeypatch.setattr(freshness, "_utcnow", lambda: FRESH_UTC)`
3. **冻结时钟辅助**：复用 `tests/unit/test_oos_refresh.py::_freeze(TRADING_DAY)`
4. **桩掉判定谓词**：`monkeypatch.setattr(mi, "_key_is_fresh", lambda s, k: True)`
5. **测试内取当前时间造数据**：`now = datetime.now().isoformat()` 直接写进 fixture

**判据**：时间相关断言要么**注入时点**，要么**断言不依赖绝对日期**（如 `0.5 <= decay <= 1.0`，靠地板值兜住）。反例：`stale_days > 阈值` 配一个很老的固定日期虽然不会炸，但永远为真、等于没有守卫。

**自查方式**：新增用例可用 AST 污点传播（时钟源 → 调用方闭包）交叉「写死日期 + 时效断言」，找出漏注入的用例；参考 commit `ca11e29`。

### Skill 开发

- Skill 定义在 `skills/<name>/SKILL.md`，包含 YAML frontmatter（`name`、`description` 必填；`version`、`model`、`allowed-tools`、`disable-model-invocation` 可选）+ markdown 指令；详细格式见 `docs/developer-guide.md`
- 通过符号链接同步到 `.claude/skills/`、`.codex/skills/` 和 `.dsh/skills/`（均指向 `../../skills/<name>`）。前两者非 git-tracked、由 `install.sh` 生成；**`.dsh/skills/` 随仓库追踪**，是 DeepSeek Harness 的项目级技能入口（`<projectRoot>/.dsh/skills/`，克隆即在 DSH 会话中发现）。发现缺链接/悬空链接时重跑 `install.sh`（含 [4/7] 链接完整性自检与残留清理）
- DSH 只识别 frontmatter 的 `name`（kebab-case）、`description`、`whenToUse`、`metadata`、`disable-model-invocation`、`user-invocable`；`model` / `allowed-tools` 会被忽略（不影响 Claude Code / Codex）。`backtest` 的 `disable-model-invocation: true` 使其在 DSH 模型目录隐藏，但仍可用 `/backtest` 显式调用
- SKILL.md 中的路径不要使用相对 `cd` 命令，Claude Code 从项目根目录运行

### Git

- Commit: Conventional Commits，中文主题（≤50 字），动词开头，无尾句号
- Scope 值: `stock`, `market`, `sector`, `portfolio`, `screener`, `backtest`, `research`, `technical`, `experts`, `scripts`, `data`, `docs`, `ci`, `deps`
- 分支: `<type>/<short-desc>`（小写英文 + 连字符），如 `feat/stock-debate-mode`
- 版本: SemVer

### 权限

- `.claude/settings.json` 使用通配符模式如 `Bash(python3 scripts/quote.py *)`
- 禁止 `sudo`、`rm -rf`、`chmod 777`
