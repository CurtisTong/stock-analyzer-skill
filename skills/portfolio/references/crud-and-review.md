# Portfolio CRUD 契约与组合复盘命令

> 从 `SKILL.md` 拆分，按需加载。包含 API 契约、CRUD 调用示例、撤销/风控接口，以及组合日报/净值/风险预算/归因/压力测试命令。写入前仍须遵守 `SKILL.md` 的两步确认与 `guardrails.md` 的数据完整性约束。

## API 契约（关键不变量）

CRUD 操作在 `scripts/portfolio/crud.py`，`PortfolioManager` 仅作 facade。SKILL 命令与 Web `/api/positions` 共用同一层契约，**避免上层假设返回类型漂移**。

| 操作 | 函数 | 入参关键约束 | 返回类型 |
| --- | --- | --- | --- |
| 买入/加仓 | `add_position(manager, code, name, cost, quantity, buy_date="", tags=None, auto_save=True, cost_source="user_input", force=False)` | `cost >= 0`（0 = 未知成本价）、`quantity > 0`、code 自动 normalize；熔断/冷却期默认**硬阻止**（`force=True` 知情越过） | `dict`（已存在则加权平均成本；截图自动置 `cost_source="screenshot"`，加权平均后自动置 `"calculated"`） |
| 减仓 | `reduce_position(manager, code, quantity, auto_save=True, sell_price=None)` | `quantity > 0`；**超量自动全部清仓**（不报错，走清仓落账） | `dict`（清空则 `None`） |
| 清仓 | `remove_position(manager, code, auto_save=True)` | — | `bool` |
| 更新字段 | `update_position(manager, code, auto_save=True, **fields)` | fields 允许 `cost/name/quantity/buy_date/tags/cost_source` | `dict \| None`（未找到返回 `None`） |
| 加自选 | `add_watch(manager, code, name="", target_buy=0, target_sell=0, auto_save=True)` | code 自动 normalize（无 `note` 参数） | `dict` |

**读取侧契约**：`get_positions() -> list[dict]`；`get_watchlist() -> list[dict]`；`get_position(code) -> dict | None`（未找到返回 `None`，**不是空 dict**）；`is_virtual`（**property**，非方法调用——`pm.is_virtual` 而非 `pm.is_virtual()`）。

> **错配历史（避免回归）**：`add_position` 返回 `dict` 而 `get_positions` 返回 `list` 是符合各操作语义的（CRUD 返回变更后的实体，读取返回集合），**不要统一成同一种类型**。`cost_source` 显式列为入参，加仓产生加权平均成本时自动置 `"calculated"`。详见 `scripts/portfolio/crud.py` 顶部 docstring。

### 持仓操作执行

使用 Python 调用 `crud.py`（或走 `/portfolio-web` HTTP API）：

```bash
python3 -c "
import sys; sys.path.insert(0, 'scripts')
from portfolio import PortfolioManager
pm = PortfolioManager()
pm.add_position('sh600989', '宝丰能源', 18.50, 1000, tags=['能源', '长线'])   # 买入/加仓
pm.reduce_position('sh600989', 500)                                          # 减仓
pm.add_watch('sz000858', '五粮液', target_buy=120.0)                         # 加自选
"
```

加仓时自动计算加权平均成本：原 1000 股 @ 18.50 + 加仓 500 股 @ 19.00 → 新成本 = (18.50×1000 + 19.00×500) / 1500 = 18.67。

撤销与风险报告（高级功能）：

```bash
python3 -c "
import sys; sys.path.insert(0, 'scripts')
from portfolio import PortfolioManager
pm = PortfolioManager()
print(pm.undo())                                            # 撤销最近一次操作（最多保留 50 条）
print(pm.risk_summary(quotes={'sh600519': 1900}))           # 1 日 VaR/CVaR + 风险贡献 Top5
"
```

### 组合日报、绩效归因与压力测试

用户想一次复盘组合时使用 `daily`。按同一批报价和日线核对结果，保留首行数据状态。先列 `checks` 和触发的风险，再说明已覆盖的历史回看和假设情景。日报以顶层 `conclusions_allowed` 为准。自选缺价查 `health.watchlist_quote_quality`，不可用该报价判断目标价触发。用户要求刷新时，`daily`、`attribution`、`stress` 可加 `--no-cache` 同时跳过报价和日线缓存。默认实盘，加 `--virtual` 查看模拟盘。

```bash
python3 scripts/portfolio_review.py nav --input tests/fixtures/portfolio_nav.json --virtual -j
python3 scripts/portfolio_review.py risk-budget --days 120 --stock-limit 35 --sector-limit 60 --vol-limit 25 -j
python3 scripts/portfolio_review.py daily --with-risk-budget -j
python3 scripts/portfolio_review.py ledger --virtual -j             # 只读模拟账户的成交记录
python3 scripts/portfolio_review.py ledger --include-current        # 追加当前持仓估值点
python3 scripts/portfolio_review.py daily                              # 体检、归因、压力测试与待核清单
python3 scripts/portfolio_review.py daily --virtual --days 20 --risk-days 120 -j
python3 scripts/portfolio_review.py attribution --days 20          # 各持仓区间收益、贡献与沪深300对照
python3 scripts/portfolio_review.py attribution --days 60 -j       # 机器可读，含缺口与覆盖率
python3 scripts/portfolio_review.py stress --days 120              # 指数下跌、行业回调、相关性冲击
python3 scripts/portfolio_review.py stress --market-shock -8 --sector 医药 --sector-shock -20 --label 医药回调
python3 scripts/portfolio_review.py profile --min-samples 10       # 专家分期限命中画像
```

- 用户要核对历史净值、交易费用或出入金影响时用 `nav`，先核对文件所属账户。只读取 `--input` 指定的完整台账，不覆盖持仓。提供日初资金流、净损益、时间加权收益和最大回撤，缺收盘价或漏估值日要求先补齐记录。仅有卖出流水时用 `ledger`，不能据此还原逐日净值。
- 用户问波动风险来自哪些持仓时用 `risk-budget`，综合日报可加 `--with-risk-budget`。`--stock-limit` 和 `--sector-limit` 限制风险贡献占比，`--vol-limit` 限制组合年化波动率，单位均为百分数。示例阈值只用于演示，不替用户设定。负贡献表示分散作用。少于 40 个共同收益日不计算，数据降级时不判超限。
- 用户问“实际卖出赚亏多少”时使用 `ledger`，先说明账户、纳入和排除笔数，再列按日期和股票的盈亏。仅纳入用户提供卖价且能对账的记录。盈利贡献以全部盈利成交毛利为分母。缺期初权益时仅列成交，报价不全时不追加估值。权益点按卖出流水采样，不可当作逐日净值或扣费后收益。
- 归因按当前权重回看前复权日线，未还原历史交易和现金流。只比较起止日一致的完整窗口。缺有效报价时成本只用于估计组合基数。被排除的持仓列入 `missing`，覆盖率不足时禁止方向结论。没有真实行业基准时不计算配置/选择效应，不拿常数假设充当结果。
- 压力测试披露 beta、波动、相关性和行业映射假设。缺少基准日收益时跳过指数冲击。基准可用但共同样本不足时，披露 beta=1 的替代假设。波动样本不足则不计算相关性冲击，缺行情持仓不计入损失。损失为线性近似，不是损失预测。
- 历史 VaR 单股相加未计相关性，`口径` 行会说明；缺历史波动的标的按 20% 估算并点名。
- 画像只统计已结算的真实窗口；样本不足不展示命中率。校准库来自回测初始化时明确标注。
- 这些输出都是研究测算，不构成投资建议，也不自动写入持仓、预测或决策日志。
