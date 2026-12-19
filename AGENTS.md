# Stock Analyzer 项目指引

这里是 A 股研究与持仓管理工具。回复用户、文档和代码注释使用简体中文。需要代拟提交信息时用英文 Conventional Commits。

## 选择入口

先区分用户要使用工具还是修改项目。维护代码、解释实现或编辑技能时，查相关源码和测试即可。分析请求按意图读取 `skills/<name>/SKILL.md`，组合任务参考 [workflow.md](workflow.md)。命令、自然语言和上下文都能指定范围。

| 用户需要                                   | 入口                                                                       |
| ------------------------------------------ | -------------------------------------------------------------------------- |
| 单股快评、五层分析、专家圆桌               | `stock`，默认 `quick`，明确要详细分析或多空辩论就直接用 `full` 或 `debate` |
| K 线、指标、战法                           | `stock-technical`，也可用 `stock technical`                                |
| 市场复盘、行业比较、筛选候选、验证历史表现 | 分别用 `market`、`sector`、`screener`、`backtest`                          |
| 排雷、杜邦、DCF 或完整研究报告             | `research financial` 或 `research report`                                  |
| 持仓和自选、口语记账、本地 Web 服务        | `portfolio`、`portfolio-natural`、`portfolio-web`                          |
| 学概念、查命令                             | `learn`、`stock-help`                                                      |

- 用户已给标的、范围或模式时直接使用。名称先核对证券代码和市场，歧义会改变分析对象或写入目标时再追问。批量参数见 [脚本目录](skills/_shared/references/script-catalog.md)。
- 复用同一标的、时点、周期和复权口径的有效结果。独立只读查询可以并行，批量优先用脚本原生接口，遵守数据源限流。跨技能合并证据，交付一份回答。
- 读行情、财务或事件时保留来源、时间和口径。按 [数据护栏](skills/_shared/references/guardrails.md) 处理缺失、降级与分歧。`conclusions_allowed=false` 时仅报告事实、影响和待核项。区分实测、推算与情景假设，标明回测验证状态及风险。
- 快评突出要点。完整报告当次给出证据、反例、风险和推翻结论的条件。模板用于组织内容，详略跟随问题。保留脚本的数据完整性首行、输出契约和免责声明。
- 分析与记账分开。自然语言修改持仓先展示映射并等确认，涉及买卖、止损或清仓时二次确认。用 `PortfolioManager` 或已鉴权的接口写入，区分实盘和模拟盘。自然语言圆桌试算用 `--no-record`，正式记录见 `stock` 技能。

## 维护与验证

- 在包含 `pyproject.toml`、`skills/` 和 `scripts/` 的仓库根目录运行命令。Python 3.11+，基础依赖 PyYAML，可选源见 `pyproject.toml`。优先复用项目环境。
- 修改技能时编辑 `skills/` 下的源文件。各客户端通过链接共享技能，模型由当前会话选择。公共规则在 `skills/_shared/references/`，输出结构在 `skills/_shared/contracts/`，报告示例在 `skills/stock/reports/`。
- 从 `scripts/*.py` 的 CLI 追到 `scripts/business/`、`scripts/fetchers/`、`scripts/strategies/` 或 `experts/`。以实际参数、返回字段和测试核对文档。模块与数据源说明见 [开发者指南](docs/developer-guide.md)。
- 对新鲜度和过期判断做测试时注入或冻结时点，避免用固定历史日期与实际时钟比较。
- 保留用户已有改动。避免用真实持仓、通知或校准历史做试验。不要记录密钥、修改 `.env` 实值或放宽权限来通过测试。

按改动范围选择验证，并说明结果和未覆盖项。修改技能时可先跑以下检查。

```bash
python3 -m pytest -q tests/contracts/test_skill_metadata_sync.py tests/contracts/test_dsh_skill_support.py tests/integration/test_skill_allowed_tools.py
python3 scripts/dev/check_allowed_tools.py --ci
python3 scripts/dev/check_skill_orchestration.py --ci
python3 scripts/dev/eval_skill_triggers.py --check-dataset
python3 scripts/dev/gen_scheduling_docs.py --check
python3 scripts/dev/sync_skill_count.py --check
python3 scripts/dev/sync_skill_test_versions.py --check
```

完整测试用 `python3 -m pytest tests/ -q`，真实网络测试另加 `--run-network`。
