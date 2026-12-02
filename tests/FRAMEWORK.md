# 测试框架规范（新规范）

本规范定义 stock-analyzer-skill 测试代码的全部约定，自 v1.16.0 起生效。
**所有新增测试必须遵守本规范**；历史测试正在按本规范迁移。

## 目录结构

```
tests/
├── FRAMEWORK.md                   # 本文档（规范）
├── README_TEST_NAMING.md          # 历史规范归档（不再适用，保留仅供查证）
├── conftest.py                    # 顶层 fixtures（跨所有层共享）
├── helpers/                       # 测试辅助代码（不参与 pytest 收集）
│   ├── __init__.py
│   ├── assertions.py              # 领域断言（assert_valid_quote / assert_kline_shape）
│   ├── http_fixtures.py           # respx 路由 + 真实字节样本
│   ├── cli_runner.py              # CLI 进程封装
│   ├── cli_retry.py               # 网络型 CLI 契约用例的环境容错（受限重试 + 审计记录）
│   ├── market_data.py             # K 线/行情合成（替代 conftest 内 _generate_*）
│   └── domain_types.py            # 测试侧 dataclass
├── unit/                          # 纯函数无 IO 测试
│   ├── conftest.py                # 自动给本目录测试打 `unit` marker
│   └── test_<module>.py
├── integration/                   # 跨模块/跨进程测试
│   ├── conftest.py
│   ├── test_<module>.py
│   └── test_install.sh            # install.sh 集成测试
├── e2e/                           # 端到端（CLI 进程边界）
│   ├── conftest.py
│   └── test_<flow>.py
└── contracts/                     # schema/yaml 合约（独立 CI job）
    ├── conftest.py
    └── test_<aspect>.py
```

### 为什么这样分层

| 层 | 触发 marker | 依赖 | 用途 | 示例 |
|---|---|---|---|---|
| `unit/` | `unit` | 无（仅被测模块） | 纯函数、算法、数据结构 | `validators`、`board_type`、`sort_stocks` |
| `integration/` | `integration` | 多模块协作、可 mock IO | 跨模块流程 | `ScreeningService` 跨 fetchers+strategies |
| `e2e/` | `e2e` | 真实子进程 | CLI 端到端 | `python3 scripts/stock.py sh600519` |
| `contracts/` | `contracts` | 文件系统（schema/yaml） | 数据契约 | `skills/_shared/contracts/*.schema.json` |

## 命名规范

### 文件

- `test_<被测模块>.py` -- 每个被测模块**唯一**对应一个测试文件
- **禁止** `_final / _extra / _coverage` 等覆盖补充后缀（互补测试应合并进主文件）
- **禁止** 文件名含版本号（`v2` / `final2` / `final3` 等）

### 测试类

格式：`Test<被测对象><场景>`（语义唯一，无撞名）

- ✅ `TestScreeningServiceHardFilter`、`TestChanFenxingDetection`
- ❌ `TestMain`、`TestMainCLI`、`TestMore`、`TestExtra`（撞名通用名禁用）
- ❌ 同一文件内多个 `TestMain`（按场景拆分）

### 测试方法

格式：`test_<行为>_<期望>`（短动词+结果）

- ✅ `test_invalid_code_raises`、`test_st_returns_false`
- ❌ `test_xxx_yyy_with_some_complex_scenario_that_is_too_long`

### 模块与函数

- 测试模块/函数禁止散落 `sys.path.insert`：统一依赖 `pyproject.toml::pythonpath`
- 测试模块顶部可以导入 `tests.helpers.*` 作为辅助

## pytest 配置（pyproject.toml）

```toml
[tool.pytest.ini_options]
testpaths = ["tests"]
pythonpath = ["scripts"]
addopts = "-ra --strict-markers --strict-config"
markers = [
    "unit: 纯函数/单类单元测试",
    "integration: 跨模块集成测试",
    "e2e: 端到端 CLI 测试",
    "contracts: schema/yaml 合约测试",
    "slow: 慢速测试",
    "network: 需要真实网络访问（默认 skip）",
]
```

- `--strict-markers`：未声明 marker 即报错，避免真空 marker
- `--strict-config`：pyproject.toml 配置冲突即报错

## fixtures（tests/conftest.py）

### 保留的旧 fixtures（按域重命名，原名作为别名）

K 线域：
- `kline_uptrend` / `kline_downtrend` / `kline_sideways`
- `kline_with_top_fenxing` / `kline_with_bottom_fenxing`
- `kline_macd_golden_cross` / `kline_macd_death_cross`
- `kline_limit_up`

行情域：
- `sample_quote` / `sample_finance` / `sample_finance_akshare` / `sample_finance_efinance`

Mock 域：
- `mock_http_get` / `mock_fetch_kline` / `mock_fetch_batch`

autouse：
- `_reload_config_loader`：每个测试前重置 ConfigLoader 缓存
- `_reset_expert_registry`：每个测试前重置专家注册表（修复顺序污染）

### 新增 fixtures

- `mock_external_network(respx_mock)`：对所有 fetchers 调用的统一 respx 路由
- `cli_runner`：CLI 子进程封装（替代散落的 `subprocess.run`）
- `freeze_time`：注入 `scripts.dev.clock` 的固定时间

## 网络替身（respx）

所有 fetchers 测试**必须**使用 respx 拦截网络请求，禁止依赖真实网络：

```python
def test_tencent_quote_returns_normalized(respx_mock):
    respx_mock.get("qt.gtimg.cn").respond(
        200, content=b'v_sh600519="1~贵州茅台~600519~1800.00~..."'
    )
    quote = quote.fetch("sh600519")
    assert_valid_quote(quote)
```

respx 真实字节样本维护在 `tests/helpers/http_fixtures.py`。

## CLI 测试

CLI 测试在 `tests/e2e/` 下，使用 `cli_runner` fixture 封装：

```python
def test_stock_cli_runs(cli_runner):
    result = cli_runner.run("stock.py", "sh600519")
    assert result.exit_code == 0
    assert "贵州茅台" in result.stdout
```

`cli_runner` 内部用 `subprocess.run`，捕获 stdout/stderr/exit_code/execution_time。

## 网络型 CLI 契约用例的环境容错策略

有些 CLI 契约用例必须用**真实子进程**驱动真实脚本，而脚本的输入侧依赖外部
数据源状态（限流 429 / 连接重置 / 超时 / 宏观 RED / 数据空窗）。这些状态会让
CLI 走 `common/cli_base.py::handle_errors()` 兜底分支（stdout 为空 / 非 JSON），
表现为"全量测试单点失败、单跑通过"，让全量门禁被外部数据状态绑架。
2026-12-02 第九轮起统一策略如下（实现：`tests/helpers/cli_retry.py`）。

### 分层：哪些允许重试，哪些绝不

| 类别 | 判定 | 处理 |
|---|---|---|
| 结构性契约 | 断言的是输出形状/字段/`error_code` 集合/退出码，且判据不依赖"外部今天有没有数据" | **一次性调用**，不重试 |
| 数据源依赖 | 输入侧需要真实取数（K 线/基准/可转债/大宗交易/回测池），环境抖动会让"应成功的跑成失败"或"应失败的分支崩成空 stdout" | 允许**有限**重试（默认 2 次、间隔 1s） |
| 合法替代输出 | 契约内已定义的替代结论（如 screener 宏观 RED → `halted_by_risk` JSON + exit 2） | 严格断言替代输出，**不重试**（不需要） |

当前接入（仅这两个文件里的数据源依赖用例；其余结构契约保持一次性）：

- `tests/unit/test_cli_contract_aggregators.py`
  - 重试：`backtest-all/walk-forward/optimize-no-result`、`factor_ic-no-result`、
    `multi_stock_backtest-no-result`、三个 `*-valid-code` 成功路径。
  - 不重试：`screener-empty-result`（宏观 RED 走 `halted_by_risk` 合法替代）、
    `announcements/events/chip/chip_dist/industry_beta-invalid-code`（结构契约）、
    全部离线 monkeypatch 用例。
- `tests/unit/test_fix_cli_contract_p2026.py`
  - 重试：`quote/kline/finance` 失败分支（取数链可能异常冒泡）、
    `block_trade/cb` 无数据分支、`backtest` 双模式失败契约、
    `backtest` 成功路径 stdout 纯 JSON。
  - 不重试：`TestGlobalJsonFlag`（argparse 层 `-j` 开关，与数据无关）。

### predicate 规则（保守，见 `is_environmental_failure`）

**只有同时满足**才重试：

1. 本次不是成功（`returncode != 0` **或** stdout 为空）；且
2. stderr 命中环境关键词（`429` / `rate limit` / `限流` / `timeout` / `超时` /
   `Connection` / `Remote end closed` / `断开连接` / `no_data` / `no data` /
   `空数据` 等，见 `ENVIRONMENT_KEYWORDS`）；且
3. stdout **不是**带 `error_code` 的合法 JSON。

第 3 条是关键：`{"error": ..., "error_code": "no_data"}` 是 CLI 自己给出的
**确定性业务失败**，属于契约输出，重试它只会掩盖真实契约缺陷。

以下一律**不重试**（重试即掩盖缺陷）：

- stdout 是合法 JSON 但结构错（缺 `error` / `error_code` 不在允许集合）；
- 非 0 退出但 stderr 无任何环境关键词（如 `AssertionError`、traceback）；
- 非 JSON stdout 且无环境关键词（JSON 纯度契约失败）；
- 退出码为 0 但契约要求非 0（且 stdout 非空）的结构性违约，与环境无关；
- `subprocess.TimeoutExpired`：超时可能也是环境波动，但重试会成倍放大 CI 时长，
  保持一次性失败并交由 `timeout=` / pytest-timeout 暴露。

### 重试不改变断言语义

`run_cli_with_retry()` 用尽 attempts 后返回**最后一次**结果，调用方按原断言
正常 fail；失败消息通过 `cp.retry_note` 带上 `已重试 N 次（环境性；命中: ...）`，
`cp.attempts` 记录每次的 exit code/stdout 长度/是否环境性/命中关键词，
`cp.json()` 在解析失败时也自动附带该记录——便于把"环境背锅"与"真契约缺陷"
区分开。不要用 `pytest.skip` 替代重试，也不要用重试替代断言放宽。

### CI 与本地差异

- 本地：数据源通常可用，重试几乎不触发（`retry_note == "未重试"`）。
- CI / 连续跑批：出网受限或 IP 被限流时，数据源依赖用例可能连续两次都失败。
  helper 只做 2 次短重试（1s），**不保证**穿越分钟级限流（如东财 5 分钟退避）；
  此时成功路径用例仍走既有退化路径（断言失败分支是纯 JSON 后 skip），
  失败分支用例则正常 fail 并输出重试记录——这是有意的：不把环境长期不可用
  伪装成契约通过。
- 若某用例在本地也反复触发重试，按以下顺序排查：① 是否真的依赖外部数据
  （能否改为离线 monkeypatch/输出层断言）；② 环境关键词是否被拼写变化漏检；
  ③ 是否其实是 CLI 失败分支不健壮（该修产品代码，不是加 attempts）。

## 断言

简单断言用 `assert` 即可；领域对象（Quote/KLine/FinanceRecord）必须用 `helpers/assertions.py` 提供的断言函数：

```python
from helpers.assertions import assert_valid_quote, assert_kline_shape

def test_quote_normalized(sample_quote):
    assert_valid_quote(sample_quote, code="600519", price_positive=True)
```

禁止散落的 `assert isinstance(q, dict) and q["price"] > 0` 长链断言。

## 覆盖率门禁

CI 命令保持不变：

```
pytest tests/ -q -m "not network" --timeout=60 -n auto --cov=scripts --cov=experts --cov-fail-under=48
```

门禁当前为 `fail_under=48`（见 `.coveragerc`；`.github/workflows/test-suite.yml` 默认值与 ci/release 调用方同值，2026-11-19 统一，此前 ci 21 / coveragerc 30 三重口径不一致）。

## CI 编排

- `test` job：跑 `pytest tests/ -q -m "not network" --timeout=60 -n auto`
- `integration` job：跑 `tests/integration/test_install.sh` + `tests/integration/test_*.py`
- `e2e` job：跑 `pytest tests/e2e/ -q`
- `contracts` job：跑 `pytest tests/contracts/ -q`
- `smoke` job：跑 `tests/smoke_test.sh`（live network）
- `checks` job：black / ruff / mypy / 版本一致性

## 不允许的做法

- ❌ 在 `_final.py` / `_extra.py` / `_coverage.py` 等追加文件加新测试
- ❌ 散落的 `sys.path.insert(0, "scripts")`
- ❌ 测试中 `subprocess.run` 而不通过 `cli_runner`
- ❌ `unittest.mock.patch` 直接打 `common.http_get`，应走 `mock_external_network` + respx
- ❌ 通用类名 `TestMain` / `TestMainCLI` / `TestMore`
- ❌ 测试覆盖率低于产品代码覆盖率当借口不修测试

## 重构路径（已删除文件的处理）

删除的旧测试文件已 git 历史可查；不再放回测试目录。如果发现被删除文件中有价值测试，按本规范重新实现，存放在新结构对应位置。