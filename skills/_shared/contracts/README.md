# Skill Output Contracts

跨 Skill 输出的 JSON Schema 与交接 envelope。本目录是机器可读契约的单一事实源：CLI schema 描述脚本真实输出，`handoff.schema.json` 描述 skill 之间传递的派生摘要。SKILL.md 的“输出格式”段应引用对应 schema，不再各自发明字段。

## 文件清单

| Schema | 用途 | 输出方 | 消费方 |
| --- | --- | --- | --- |
| `stock.schema.json` | `stock.py -j` 真实输出 | `/stock` | `/portfolio` / `/research` |
| `technical.schema.json` | `technical.py -j` 真实输出 | `/stock-technical` / `/stock` | `/stock` / `/research` |
| `market.schema.json` | `market_anchor.py -j` 输出与 `/market` 交接字段 | `/market` | `/portfolio` / `/research` / `/screener` |
| `sector.schema.json` | 板块配置视图（`view` 为配置评级，非交易强弱） | `/sector` | `/portfolio` / `/research` |
| `portfolio.schema.json` | `health_report()` 真实输出（含 data_quality） | `/portfolio` | `/portfolio-web` |
| `debate.schema.json` | 8 人专家圆桌输出（5 长线 + 3 短线） | `/stock debate` | `/portfolio` |
| `handoff.schema.json` | **跨 skill 交接 envelope（派生视图）** | 所有分析 skill | 所有下游 skill |

## 交接字段与现有输出的映射

`handoff.schema.json` 不要求脚本改变输出，只规定 skill 之间传递时使用统一字段名并保留证据。禁止把派生字段伪造成脚本原始字段。

| handoff 字段 | 真实来源 / 推导方式 |
| --- | --- |
| `data_quality` | 上游脚本 `data_quality`；缺失时按对应 SKILL 的数据护栏核实并标注 |
| `market_regime` / `market_regime_label_zh` / `market_regime_confidence` | `market_anchor.py -j` 的 `regime` / `regime_label_zh` / `regime_confidence`；不得用 `quote.py` 涨跌替代 |
| `sector_view` | `/sector` 的交易视角结论（强势/弱势/轮动启动/主升/退潮）；`sector.schema.json` 的 `view` 是配置评级（强配/标配/低配/规避），两者分别标注 |
| `strategy` | `screener` / `scripts/strategies/registry.py` 的 6 策略 ID |
| `candidates` | `screener.py` 排名、入选理由与剔除原因，按“观察/可跟踪/暂不参与”分层 |
| `fundamental_rating` | 按 `references/five-layer.md` 从 `stock.py` 的 `finance` / `score` 推导，注明 A/B/C/D 口径 |
| `technical_trigger` | `technical.py -j` 的 `features.support_resistance` / `stop_loss_pct` / `breakdown` 推导，或 `stock` 技术摘要；缺失写 null |
| `position_plan` | `portfolio` 按仓位约束与 `risk_manager.md` 给出的参考计划，非交易指令 |
| `confidence` / `investment_horizon` / `catalyst` / `thesis_breaker` | 上游报告中的主观研判和可核验条件；`confidence` 用高/中/低，`investment_horizon` 用 short/medium/long |
| `validation` | `backtest.py` 的验证状态、收益回撤指标与样本内外标识；未验证写 `not_run` |
| `evidence_refs` / `next_skills` | 实际执行过的工具/脚本、时点与建议下一步 skill |

## 使用方式

### SKILL.md 引用

```markdown
## 输出格式

脚本 JSON 按 [stock 契约](../_shared/contracts/stock.schema.json) 返回；跨 skill 交接摘要按 [handoff 契约](../_shared/contracts/handoff.schema.json) 组织，不加入展示文字。
分析报告保留数据完整性首行，在正文开头回答问题，页脚注明来源、时间和风险。见 [统一输出规范](../_shared/references/output-template.md)。
```

### Python 校验

```python
import json
import jsonschema

with open("skills/_shared/contracts/handoff.schema.json") as f:
    schema = json.load(f)

with open("output.json") as f:
    data = json.load(f)

jsonschema.validate(data, schema)
```

### CLI 校验

```bash
python3 scripts/dev/validate_contracts.py
```

## 维护规则

- 新增/修改字段必须先改 schema，再改 SKILL.md 描述
- 所有 `$ref` 必须闭合（`validate_contracts.py` 会校验）
- `enum` 值的变更必须在 CHANGELOG 记录
- 跨 skill 只传递 `handoff.schema.json` 定义的字段；CLI 真实字段仍按各自 schema
- `market.schema.json` / `portfolio.schema.json` 必须与真实脚本输出保持同形，大小写和枚举不得凭印象收紧
