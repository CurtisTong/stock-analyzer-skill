# 历史估值、专家校准与研究复盘

> 从 `SKILL.md` Usage 拆分，按需加载。适用于 valuation / calibration / history / thesis 与决策记录场景。

### 历史估值与专家校准

- 历史分位使用 `python3 scripts/stock.py <代码> --valuation-history --as-of YYYY-MM-DD -j`。未指定截止日且只问当前估值时取北京时间当天，标明实际观察日。有本地 CSV 或 JSON 时使用 `--history-file`。检查每个指标各自的有效样本和缺口。低分位只表示历史位置，禁止将行业相对估值或当前财报推算成多年历史。
- 查询专家表现用 `python3 scripts/calibration.py adaptive -j`，按需加 `--market-state`、`--horizon`、`--window-days`、`--as-of`。区分投资期限与专家验证窗口，未标记的历史记录不得套用当前环境；命中率须连同样本数、Wilson 95% 区间与基准（`calibration.py scorecard -j` 或 `report -j`）解读。
- 系统级概率记分用 `python3 scripts/calibration.py scorecard -j`：查看 Brier/LogLoss/可靠性分桶及恒多、恒空、恒横盘、多数类基线；样本不足或 Brier Skill Score ≤ 0 时不得宣称系统已校准。
- 只有用户明确要试算动态权重时才执行 `python3 scripts/dev/experts_cli.py <代码> --debate --adaptive --no-record -j`。可加 `--horizon` 指定期限。按 `_adaptive_calibration` 说明各专家样本与权重。仅调整组内均分，票数和否决规则不变，不写预测。普通圆桌沿用原规则。

### 研究复盘与决策记录

- 查看投资假设用 `python3 scripts/calibration.py hypotheses --stock <代码> -j`。用户要求查看全部标的时省略 `--stock`。`--status due` 按最新复核日筛选，`--as-of` 按证据实际录入日期回看。核对原理由、失效条件和最新证据。用户想核实经营变化时，用 `python3 scripts/finance.py <代码> --changes -j` 取证。
- 仅当用户明确要求记录复核时，先核对同股决策 ID、证据、结论和日期，再执行 `python3 scripts/calibration.py review --stock <代码> --decision-id <ID> --verdict <结论> --evidence <证据>`。`active`（仍有效）和 `pending`（待核）须加 `--next-review-date YYYY-MM-DD`。`invalidated`（已证伪）为终态，不带下一日期。不得仅凭到期、价格涨跌或一次经营变化自动写入。

- `/stock <代码> history` 或“上次为什么看好、现在验证到哪一步了”使用 `python3 scripts/calibration.py history --stock <代码> -j`。只读本地历史，可加 `--limit 5` 或 `--due-only`。先展示原判断、失效条件和到期复核项，再按 `pred_id` 对应正式预测，分窗口说明实际收益和专家对错。缺少关联时分别列出，不按相近日期猜测。
- 仅在用户明确要求保存研究判断时执行 `python3 scripts/calibration.py decision --stock <代码> --reason <依据> --invalidation <可核验的失效条件> --review-date <YYYY-MM-DD>`。逐项使用用户确认的内容并安全引用参数。只有明确关联已核验的同股正式预测时才加 `--pred-id`。缺少必要信息先补齐，不用试算结果创建正式预测。
- 历史查询不触发 `verify`、行情请求、记账或写入。到达复核日只提示人工核对，不能据此认定逻辑失效。若用户还要求验证当前基本面，另取现时证据，与当时依据分开。收益与当时判断是否成立分别说明，旧记录缺少的期限明细写“未记录”。
