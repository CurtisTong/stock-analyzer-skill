---
name: research
description: 深度研究、财报变化对比、财务排雷、杜邦分解、DCF 估值与敏感性分析。用户问新财报/单季变化、财务质量、长期投资价值、跨公司对比、模型假设或要完整研究报告时使用；日常单股快评和专家圆桌用 stock。
version: 1.40.0
allowed-tools: Bash(python3 scripts/quote.py *) Bash(python3 scripts/kline.py *) Bash(python3 scripts/finance.py *) Bash(python3 scripts/technical.py *) Bash(python3 scripts/announcements.py *) Bash(python3 scripts/events.py *) Bash(python3 scripts/market_anchor.py *) Bash(python3 scripts/sector.py *) Bash(python3 scripts/concept.py *) Bash(python3 scripts/industry_beta.py *) Bash(python3 scripts/portfolio_correlation.py *) Bash(python3 scripts/stock.py *) Bash(python3 scripts/valuation.py *) Bash(python3 scripts/run_record.py *) Bash(python3 scripts/business/mine_risk.py *) Read(./methodology.md) Read(./workflow.md) Read(./experts/*.md) Read(./skills/_shared/references/*.md) Read(./skills/_shared/contracts/*.json) Bash(stock-analyzer scripts/quote.py *) Bash(stock-analyzer scripts/kline.py *) Bash(stock-analyzer scripts/finance.py *) Bash(stock-analyzer scripts/technical.py *) Bash(stock-analyzer scripts/announcements.py *) Bash(stock-analyzer scripts/events.py *) Bash(stock-analyzer scripts/market_anchor.py *) Bash(stock-analyzer scripts/sector.py *) Bash(stock-analyzer scripts/concept.py *) Bash(stock-analyzer scripts/industry_beta.py *) Bash(stock-analyzer scripts/portfolio_correlation.py *) Bash(stock-analyzer scripts/stock.py *) Bash(stock-analyzer scripts/valuation.py *) Bash(stock-analyzer scripts/run_record.py *) Bash(stock-analyzer scripts/business/mine_risk.py *)
---

# 深度研究

> 运行目录：脚本默认在包根目录（含 `scripts/` 与 `skills/`）执行；若 cwd 不在包根目录（Claude Code 插件/全局安装），改用 `stock-analyzer scripts/<name>.py ...`（launcher 会解析真实包根目录），或在确认包根目录后再运行脚本。完整约定见 [脚本目录](../_shared/references/script-catalog.md)。

本技能通过现有脚本组合研究证据，无独立的 `scripts/research.py` 入口。聚焦财务质量、排雷或估值时用 `financial`；要求综合研究或跨标的尽调时用 `report`。

## Usage

```text
/research earnings <股票名称或代码>  # 比较新旧财报和可比单季变化
/research financial <任务描述>       # 财务建模：排雷/杜邦/DCF/敏感性
/research report <任务描述>          # 全维度研究报告：整合多模块证据
/research report <代码> --brief      # 简版报告（仅核心结论+风险）
```

典型任务：

- "排雷 sh600989"、"DCF 估值 sz300750"
- "研究宁德时代，给一份完整投资报告"
- "对比比亚迪和宁德时代的投资价值"

## Instructions

使用中文。明确研究对象、期限和要检验的假设。完整报告当次给出核心判断、支持与反对证据、敏感性和失效条件；简报压缩展示，不跳过核验。

按 [统一输出规范](../_shared/references/output-template.md) 保留脚本的数据完整性首行，随后回答问题；页脚列出时间、来源、降级项和免责声明。脚本 JSON 按对应 [契约目录](../_shared/contracts/README.md) 读取，跨 skill 交接按 [handoff 契约](../_shared/contracts/handoff.schema.json) 组织。

### 可重放运行记录

`financial` / `report` 等多步研究用 `scripts/run_record.py` 记录取证过程（单次查询可省略），便于复核与回放：

1. 初始化并记住返回的 `run_id`（记录在本地 `.local-research/runs/`，不改持仓、校准库或配置）：
   ```bash
   python3 scripts/run_record.py init --skill research --topic "<主题>" --code <代码> -j
   ```
2. 需要复现的证据步骤用 `run` 包装（只允许 `scripts/` 下的 Python 脚本；stdout/stderr/退出码原样透传）：
   ```bash
   python3 scripts/run_record.py run --run-id <id> --name finance -- python3 scripts/finance.py <代码> --periods 8 -j --json-envelope
   python3 scripts/run_record.py run --run-id <id> --name valuation -- python3 scripts/valuation.py <代码> -j
   ```
3. 完成全部步骤后结束并校验；`data_quality` / `validation` 异常时按对应护栏降级：
   ```bash
   python3 scripts/run_record.py finish --run-id <id> -j
   python3 scripts/run_record.py verify --run-id <id> -j
   ```
4. 报告页脚标注 `run_id` 与 `verify` 结果；引用脚本数值时仍需同时列来源、时点与假设。需要复现时用 `replay --run-id <id> -j` 查看计划，或 `replay --run-id <id> --execute -j` 新建 `replayed_from` 记录并比对输出哈希。

记录只保存命令与输出快照，不构成写入持仓/预测/配置的授权；`run` 的 `--` 后只放 `scripts/` 下的脚本路径及参数，不要传 shell 管道、重定向或 `-c`。

### 新旧财报对比

`earnings` 或“新财报改变了什么”使用 `python3 scripts/finance.py <代码> --changes -j`，批量用 `-c`。默认取 8 期。先核对 `finance_meta` 的来源、时效和缺口，再看 `changes` 中的单季推算依据、环比、同比和累计同比。金额用亿元，利润率变化用百分点。基数非正或跨零时报告差额与方向。结合扣非和现金流复核变化能否持续。`conclusions_allowed=false` 时保留可比事实和待核项，不推断经营反转。

## 共享约定

- 代码前缀：`../_shared/references/code-prefix.md`
- 脚本目录：`../_shared/references/script-catalog.md`
- 五层框架：`../_shared/references/five-layer.md`

## Workflow Coordination

本 skill 是深度研究的**总控编排**，整合其他 skill 的产出：

```
用户需求 → research (编排器)
  ├─ market: 市场状态、风格、风险偏好 → market_regime
  ├─ sector: 行业景气、竞争格局、轮动位置 → sector_view
  ├─ stock: 五层分析 → score/finance（fundamental 评级按 five-layer 推导）
  ├─ technical: 交易窗口、支撑阻力、失效条件 → technical_trigger
  └─ portfolio: 组合适配、仓位上限 → 仓位计划（position_plan 语义）
```

**编排纪律**：优先消费上游 skill 的 handoff 摘要（`market_regime`、`sector_view`、`candidates`、`fundamental_rating`、`technical_trigger`、`data_quality` 等），同一标的、时点、周期和口径一致时不重复取数；字段缺失或过期才补查并在 `evidence_refs` 记录。`research report` 不重写子 skill 的完整规则，只负责选择证据、合并冲突和输出研究报告；`research financial` 不输出交易买点，结论回到 `stock` 或由用户单独确认。

---

## 子命令 1: /research financial — 财务建模

财务深挖（排雷→指标→建模→验证，不做交易买点）：按 [财务建模参考](references/financial.md) 执行范围确认、排雷阈值、杜邦对账、DCF 与敏感性校验。`validation.ok=false` 或关键数据缺失时只报告可核实项与缺口，不把估值作为结论依据。

## 子命令 2: `/research report` — 全维度研究报告

综合多模块证据，输出存档级研究报告。

### Step 1: 明确研究范围

个股/行业/市场？时间维度？投资风格（价值/成长/趋势/逆向）？分析深度（快速扫描 / 标准报告 / 深度尽调）？

### Step 2: 核对证据覆盖

按研究对象选择证据，记录来源、时点和缺口。复用同一标的、期间、复权口径与时点下可核验的结果。`stock.py` 已汇总行情、财务摘要、技术信号和评分，不能替代完整财报或原始 K 线。缺失、过期、粒度不够或信号冲突时补查。无依赖的查询可并行。

| 研究内容 | 证据入口与边界 |
| --- | --- |
| 完整个股研究 | `python3 scripts/stock.py <代码> -j` 取得画像、综合评分和完整性；明确所用行情、财务、K 线及技术信号。 |
| 估值、盈利质量 | 需多期财报时用 `python3 scripts/finance.py <代码> --periods 8 -j`；对比同业、核对行情用 `python3 scripts/quote.py <代码> -j --json-envelope`。 |
| 图形、技术争议 | 按需查 `python3 scripts/kline.py <代码> 240 60 -j --json-envelope` 和 `python3 scripts/technical.py <代码> --classify -j`。 |
| 个股事件和公告 | `python3 scripts/events.py <代码> --days 60 -j --json-envelope` 及 `python3 scripts/announcements.py <数字代码> -j --json-envelope`；卖方预期另查 `reports`。区分没有记录与请求失败。 |
| 市场与板块 | `python3 scripts/market_anchor.py --no-portfolio -j` 提供大盘环境。个股相对强度需附股票代码；行业研究与多股比较核对 `python3 scripts/sector.py <板块> -j`。 |

**事件日历规则**：`forecast_type=increase` 且 `change_midpoint > 50%` → 评级上跳候选（**需经信号冲突检测后生效**）；`decrease` 且 `< -30%` → 下调候选；公告日期 < 7 天 → 强催化，需在"核心观点"显著标注。

**市场环境规则**：必须用 `market_anchor.py` 的 `regime` + `breadth.advance_ratio` 联合判断，不可用 `quote.py sh000001` 涨跌替代；`regime=sideways` 时禁止"大盘强势"等乐观定性；查个股 RPS 用 `market_anchor.py <code> --no-portfolio -j`。

**综合评分规则**：`stock.py` 综合评分是**多维度融合的最终结论**，与单维数据可能冲突；单维信号（业绩/事件/技术）与综合评分矛盾时**必须触发信号冲突检测**（见 [研究报告规则](references/report.md) 规则 3.5）；综合评分 < 50 → **禁止评级上跳到 BUY**（除非 3 个以上独立维度强支撑）。

### Step 3: 融合分析

个股报告复用 [五层框架](../_shared/references/five-layer.md) 与 `skills/_shared/contracts/stock.schema.json` 字段映射。已有 `/stock full` 结果时补足缺口，避免重跑或拼接两份报告。行业和市场研究按研究范围验证，不借单只股票的评分代替整体结论。用户要求组合配置时才引入持仓约束与 `python3 scripts/portfolio_correlation.py -j`。

### Step 4: 输出格式

按 [研究报告格式与信号冲突规则](references/report.md) 输出 `event_catalysts`、`signal_conflict`、`risk_map` 与 `tracking_plan`；完整模板、冲突矩阵和声明示例在该参考中。

## Guardrails

- DCF 模型必须列出所有关键假设，不给出"黑箱"估值。
- 不要把脚本未返回的数据包装成事实；缺失项标注为"未覆盖"。
- 标的有效但确无数据（如无公告/研报/资金面记录）时脚本 exit 0 + `empty_reason`/`data_quality.status=degraded`，按"确无数据"如实说明，不得当成取数失败。
- 非经常性损益占比 > 30% 时必须有排雷标注。
- 财务分析不给出交易买点，只出具财务健康判断。
- 每个模块证据必须标注数据来源和时间戳。
- 综合建议需要体现分歧（看多 vs 看空），不做单一叙事。
- 所有投资建议需附带"不构成投资建议"声明。

### 证据与结论边界

- **按覆盖度判断**：缺少适用的关键证据时标明缺口、影响与低置信度，不以执行脚本的数量评分。`conclusions_allowed=false` 时只列事实与待确认项，不给评级、方向或仓位。成功查询但无相关事件不算取数失败。
- **业绩预告必看（带冲突检测）**：`forecast_type=increase` 且 `change_midpoint > 50%` 时**触发评级上跳候选**，但**必须经规则 3.5 信号冲突检测后**才生效。预减规则对称。
- **市场环境必查**：禁止用 `quote.py sh000001` 涨跌判断大盘强弱，必须用 `market_anchor.py` 的 `regime` 字段。`regime=sideways` 时定性必须为"震荡"而非"强势"。
- **板块强度必查**：多股对比必须用 `sector.py` 查询板块强度，不能凭印象给"产业链联动"结论。
- **同业基准必引**：估值对比至少引用 1 个行业龙头（如锂电→宁德时代 PE 锚），否则 PE/PB 数字无解读意义。
- **事件催化**：个股报告必须包含 `event_catalysts` 章节，列出 30/60 天内的业绩预告、解禁、股东变动等关键事件。
- **配置权重必量化**：组合配置权重需基于 `portfolio_correlation.py` 相关性矩阵或显式给出量化依据，禁止"3:2:5"等直觉数字。
- **个股综合评分**：完整个股报告使用 `stock.py` 的实际返回；评分为空时说明原因，不另造评分或绕过数据完整性限制。


完整信号冲突检测（规则 3.5）与输出模板见 [研究报告规则](references/report.md)。
