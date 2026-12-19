# Market 数据降级、时间戳与风格证据约束

> 从 `SKILL.md` Guardrails 拆分，按需加载。出现数据降级、宽度缺失、跨源时间差或风格/资金流判断争议时读取。

### 数据降级硬约束

当市场宽度不可用时，**先区分两种降级**（v1.31.0 起以 `up_count` 是否为 `null` 判别；v1.33.1 起 `market_anchor.breadth` 整体为 `null` 也是同一信号）：

**a) 整体失败**（`breadth == null` 或 `breadth.up_count == null`，涨跌家数不可用）：

1. 触发场景有两类，**都按整体失败处理**：① 指数 API 异常（rc≠0 / data 缺失）；② **上游涨跌家数字段失效**——东财接口仍返回 `rc=0` 但 `f104/f105` 恒为 0（2026-11 实测），此时 `up_count=down_count=0`，v1.33.1 起不再被当作真实宽度，而是与整体失败同语义（`up_count=down_count=up_ratio=null`，`market_anchor.breadth=null`，`breadth_degraded_reason` 给出原因）。
2. `market_state.state` 为"宽度不可用"、`emotion_phase` 为 null——**禁止**用涨跌比 0 定性"市场普跌"（降级前版本的实际 bug：当日指数上涨却输出普跌结论）；也**禁止**把默认哨兵值 0.5 当"市场分化/震荡"的证据。
3. 此时 `market_anchor.regime` 已自动走 MA20+量比退化判定（`regime_reason` 含"退化判定"字样），且 `regime_confidence` 被强制为 `low`；引用时注明"宽度缺失，基于价格/量能退化判定"；**禁止**将 `emotion_phase` 或涨跌停相关约束（如"退潮期内不加仓涨停股"）写入结论。
4. **替代证据**：用 `sector_summary.py` 输出的板块 `up_count/down_count`（真实可得）聚合定性宽度，配合 `quote.py` 指数涨跌交叉验证，并标注"涨跌停/家数数据不可用，情绪状态待确认"。

**b) 仅涨跌停降级**（token 未配置，`up_count` 仍为真实值）：

1. state 已改为"偏强(宽度)"/"偏弱(宽度)"/"震荡(宽度)"后缀，可按 `up_ratio`（涨跌比）+ `up_count/down_count` 定性，**明确标注**"⚠️ 涨跌停数据降级，情绪状态待确认"。
2. `market_anchor.regime` 基于 `advance_ratio`（真实涨跌家数，不依赖 token）此时仍可信。

**两种降级共同约束**：

1. 置信度均为"低"，不得作为核心结论层层引用；操作建议不得引用基于降级值的约束。
2. VIX 等宏观字段：检查 `macro.<field>_source`，若为 `fixture` 或 `fixture(stale)`，full 模式输出中**不展示该数值**，只说明"宏观参考不可用（数据源限流/快照过期）"——stale fixture 值可能严重偏离现值，标注展示仍有误导风险。`leverage`/`valuation_bridge` 各字段为 null 是**设计常态**（fixture-only，依赖人工快照回填），不得虚构；整体数据质量看 `data_quality.degraded_fields`。market_anchor 的 markdown 渲染已自动追加 `[source]` 标记，JSON 输出中需人工识别。

### 时间戳一致性

full 模式涉及多次数据拉取（`market_anchor.py` + `quote.py` + `market_breadth.py`），各源 `fetch_time` 可能不同：

1. `market_anchor.py` 与 `quote.py` 两次调用间隔应 < 2 分钟；若盘中市场快速变化（如 10 分钟内指数涨跌 >0.5%），须重新拉取 `market_anchor.py` 刷新锚定结论。
2. 报告中所有数据点须标注同一时刻，或显式注明"锚定结论为 HH:MM 快照，行情为 HH:MM，期间市场已走强/走弱"。
3. **禁止**用早期时刻的退潮/冰点标签覆盖晚期时刻的宽度转好事实。

### 持仓影响完整性（full 模式）

full 模式的"持仓影响"段必须覆盖**全部持仓**，不得只分析部分：

1. 读取真实持仓列表：优先复用本次会话 `portfolio` 已取得的结果；否则读取 `scripts/data/portfolio.json`（不存在时读 `portfolio_example.json` 并标注示例持仓）的 `positions`，只读不改写、不创建账户。模拟盘需用户明确指定时先由 `portfolio` 核对账户。
2. 调用 `quote.py` 批量拉取持仓今日涨跌（≤15 只/批）。
3. 输出"持仓影响"表，每行一只：持仓代码 / 今日涨跌 / 所属板块 / 与今日风格的匹配度。
4. 若持仓为空，输出"当前无持仓，本段跳过"。
5. **禁止**用"需 portfolio skill 进一步拉取"等模糊表述带过未分析的部分。若仅分析 N/M 只，须显式标注"本表分析 N/M 只"并说明未分析的原因。

### 风格判断证据约束

"市场风格"判断须区分**价格信号**与**资金流信号**：

- **价格信号**（可观察）：板块 ETF 涨跌、大小盘分化、行业轮动 -> 可作为风格判断依据。
- **资金流信号**（硬数据）：只引用来源、方向和时点可核实的实测值。北向数据不可用或两融仅有总额时标明方向未确认。
- 输出格式：`风格：成长修复（价格信号：半导体+4%、医药+1.6%；资金流数据未确认）`。
- **禁止**从价格涨幅反推资金意图（如"资金从防御切向成长"）而无资金流硬数据支撑。改为"价格信号指向成长占优，资金流数据未确认"。
