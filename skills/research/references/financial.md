# /research financial — 财务建模

> 从 `SKILL.md` 拆分，按需加载。仅 financial 子命令或需要排雷/杜邦/DCF 细节时读取。

财务深挖——排雷→指标→建模→验证，不做交易买点。

### Step 1: 确定分析范围

- 排雷模式：检查财务造假信号（营收/利润/现金流匹配度、非经常性损益占比、关联交易）
- 质量评估模式：杜邦分解、ROE 驱动力拆解、毛利率趋势
- 估值分歧模式：DCF 建模、情景分析、同业对比
- 增长预测模式：历史增速拆分、驱动因子、天花板判断

### Step 2: 收集财务数据

```bash
python3 scripts/finance.py SH600989 --periods 8 -j  # 请求最近 8 期，以实际返回为准
python3 scripts/quote.py sh600989 -j          # 实时行情（PE/PB/市值）
python3 scripts/announcements.py 600989       # 最新公告
python3 scripts/announcements.py 600989 reports  # 券商研报
```

### Step 3: 分析框架

#### 财务排雷

| 信号 | 危险阈值 | 含义 |
| --- | --- | --- |
| 经营现金流/净利润 < 0.5 | ⚠️ | 利润无现金支撑 |
| 非经常性损益占比 > 30% | 🔴 | 主业利润被夸大 |
| 应收/营收增速 > 2×营收增速 | 🔴 | 收入质量下降 |
| 毛利率突变 > ±10pct/年 | ⚠️ | 需确认原因（产品结构/价格/成本） |
| 商誉/净资产 > 30% | ⚠️ | 减值风险 |
| 大股东质押 > 60% | 🔴 | 流动性风险 |

**排雷数据源（v1.31 新增，此前商誉/质押/应收无任何数据来源）**：

```bash
python3 scripts/business/mine_risk.py sh600989 -j --revenue-yoy <finance.py 的 revenue_yoy>
```

输出 `{goodwill, pledge, receivables, flags, degraded}`：
- 商誉/净资产比例（akshare 东财年报，报告期自动回退最近可用年）
- 大股东质押比例（全市场最新交易日快照，无记录=0）
- 应收账款同比增速（东财资产负债表本期 vs 去年同期；传 `--revenue-yoy`
  时自动应用"应收增速 > 2×营收增速"排雷规则，未传则由调用方自行对照）
- 超阈值 flags；`degraded` 非空时如实标注"数据不可用"，不得编造排雷结论

注意：本表阈值为 research 口径；screener 流水线用 limits.yaml 的
goodwill_ratio（商誉/总资产 30/50）与 pledge_ratio（70/85），分母与阈值均不同。

#### 杜邦分解（ROE 驱动力）

```
ROE = 净利率 × 资产周转率 × 权益乘数
```

高净利率 → 护城河/品牌溢价 | 高周转率 → 运营效率型 | 高杠杆 → 风险驱动型（需警惕去杠杆）。

**对账要求**：手工重建的 ROE 与 `finance.py` 输出的原始 ROEJQ 偏差超过 2pp 时必须标注"对账偏差"并核查口径（东财净利率基于营业收入、ROE 基于
平均净资产，口径差本身约 1-2pp；年报期偏差最大——重建用期末/时点数，
ROEJQ 是加权平均口径）。编程入口：`strategies/factors/dupont.py:dupont_analysis(fin)`
（含 total_assets/net_assets 回推与 2pp 对账，单测锁定）。优先用年报期数据。

#### DCF 估值与敏感性（必须脚本计算）

DCF、三情景、WACC × 永续增长率敏感性、杜邦分解必须由 `scripts/valuation.py` 计算并校验，不得在回答中手算或编造结果：

```bash
python3 scripts/valuation.py <代码> -j
python3 scripts/valuation.py <代码> --discount-rate-pct 9 --terminal-growth-pct 2.5 --cycle-position mid -j
```

返回 `base`（内在价值/安全边际/采用的增速与折现率来源）、`scenarios`（悲观/中性/乐观加权）、`sensitivity`（敏感性矩阵，行列与单元格均以 `_pct` 后缀标注百分数）、`dupont`（杜邦与 ROE 对账）、`source_data`（来源/时点/降级）与 `validation`（公式/情景加权/中心格/单调性/杜邦对账/输入 data_quality 门禁）。

- 引用 `base` / `scenarios` / `sensitivity` 的数值时必须同时列出关键假设（增速、折现率及来源、永续增长率、周期位置）；`source_data` 标明行情/财务来源与时间。
- `validation.ok=false` 时**不得把估值作为结论依据**，只报告可核实项与 `validation.issues`（如缺现金流、对账偏差、永续增长率不低于折现率、杜邦异常）。
- 缺少可靠现金流时明确说明无法估值；三情景权重按周期位置自动应用，不要另造手工假设表。

---
