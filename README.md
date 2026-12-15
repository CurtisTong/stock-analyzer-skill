# stock-analyzer-skill

<div align="center">

```text
  📈 stock-analyzer-skill · A 股投资研究工作台
  安装 → /portfolio health → /market quick
```

## 装进 Claude Code，用 `/portfolio` 等 12 个斜杠命令，每天 10 分钟做完 A 股持仓体检与复盘

**面向 A 股个人投资者的 AI 投资研究与组合风控工作台。** 10 分钟是日常复盘的设计目标。

**每日持仓体检** · **盘前盘后复盘** · **8 位活跃专家圆桌** · **39 个 fetcher 类（核心链 37）故障转移**

> 已有持仓，先用 `/portfolio health` 排查账户风险。没有持仓，从 `/market quick` 看市场和行业变化。需要核实某家公司时用 `/stock`，验证筛选逻辑时用 `/backtest`。

> 研究结果应说明数据覆盖、判断依据和失效条件。历史回测只供研究，不荐股、不承诺收益。详见[项目定位](docs/positioning.md)。

> "16 份人设"是历史合并底料（8 legacy + 8 active），`/stock debate` 实际跑 8 位 active 专家各 1 票（5 长线 + 3 短线）。详见 `experts/registry.py`。
> 核心 8 命令（quote/kline/finance/technical/stock/portfolio/screener/backtest）只需 stdlib + PyYAML；扩展功能（`/research` DCF、`/screener init full-market`、美股 yfinance、`/market full` 美股参考）按需 `pip install yfinance akshare efinance pytdx`。

[![Version](https://img.shields.io/badge/version-1.35.0-2563eb?style=flat-square)](CHANGELOG.md)
[![Python](https://img.shields.io/badge/python-3.11+-3776ab?style=flat-square&logo=python&logoColor=white)](pyproject.toml)
[![License](https://img.shields.io/badge/license-MIT-f59e0b?style=flat-square)](#-许可)
[![Deps](https://img.shields.io/badge/python_deps-stdlib_%2B_pyyaml-10b981?style=flat-square)](pyproject.toml)
[![Skills](https://img.shields.io/badge/skills-12-8b5cf6?style=flat-square)](#-12-个-skill-速查)

[🚀 快速开始](#-30-秒上手) · [🎬 看效果](#-效果一览) · [📖 文档导航](#-文档导航) · [💬 常见问题](#-常见问题)

</div>

---

## 📑 目录

- [✨ 这是什么？](#-这是什么)
- [🎯 两个日常入口](#-两个日常入口)
- [🎯 核心能力](#-核心能力)
- [🚀 30 秒上手](#-30-秒上手)
- [❓ 4 个常见问题 → 4 条命令](#-4-个常见问题--4-条命令)
- [🎬 效果一览](#-效果一览)
- [👥 16 份专家人设（招牌功能）](#-16-份专家人设招牌功能)
- [🗺️ 5 个典型场景](#-5-个典型场景)
- [📋 12 个 Skill 速查](#-12-个-skill-速查)
- [📦 安装方式](#-安装方式)
- [🏗️ 项目架构](#-项目架构)
- [📖 文档导航](#-文档导航)
- [💬 常见问题](#-常见问题)
- [⚠️ 已知限制](#-已知限制)
- [🤝 贡献与反馈](#贡献与反馈)
- [📜 许可](#许可)

---

## ✨ 这是什么？

> 装进 Claude Code 后用 12 条 `/xxx` 斜杠命令做 A 股投资研究——**先看持仓体检与复盘，再按需做单股深度研究、选股、回测**。

一个把 A 股分析能力封装成 12 条 `/xxx` 斜杠命令的插件包，支持 **Claude Code / Codex / DeepSeek Harness**。日常只用两条命令：`/portfolio health` 体检、`/market quick` 复盘。

> 12 个技能沿用当前会话模型，支持直接描述需求或使用命令。比如“回测均衡策略近 60 天，对比沪深 300”，或“请长短线专家讨论 sh600519 的多空分歧”。DeepSeek Harness 可从仓库内的 `.dsh/skills/` 发现全部技能，无需额外安装。

> `/stock <代码>` 默认给快评；要看五层证据可以直接要求完整分析。数据不全时会提示缺口。选股脚本 `screener.py` 的整体超时默认 1800 秒，触发后不会返回部分名单。

<table>
<tr>
<th width="50%">✅ 适合你，如果你是……</th>
<th width="50%">❌ 不适合你，如果你想要……</th>
</tr>
<tr>
<td valign="top">

📈 **散户 / 个人投资者**
日常看行情、复盘、盯持仓

🎓 **投资学习者**
跟 8 位投资专家的人设理解多空博弈

🛠 **量化爱好者 / 工程师**
二次开发、组合到自己的工作流

</td>
<td valign="top">

🤖 **代码选股圣杯**
本包不保证收益，不替你下单

⚡ **HFT / Tick 级行情**
数据源最小粒度为分钟级

💰 **付费订阅推票**
本包是研究框架，非荐股服务

</td>
</tr>
</table>

---

## 🎯 两个日常入口

> 每天真正会用的只有两条命令。其余命令是深度研究时的进阶工具。

| 入口 | 什么时候用 | 输出 |
| --- | --- | --- |
| `/portfolio health` | 每天开盘前 / 收盘后，看持仓有没有事 | 单屏摘要：结论 + 需要处理（≤3）+ 下一步 |
| `/market quick` | 盘前定情绪、盘后做复盘 | 指数 / 板块 / 宽度 / 资金偏好 |

收盘后想同时看持仓风险、近期收益贡献和压力情景，可以用 `/portfolio daily`。加 `--virtual` 查看模拟盘。日报会列出数据缺口，按当前持仓权重回看收益，不还原历史交易。

想看某只股票为什么涨跌：`/stock <代码> quick`（单屏研判）→ 需要论证再加 `full` 或 `debate`。

## 🎯 核心能力

<table>
<tr>
<td width="33%" align="center" valign="top">

### 🔍 五层分析框架

**基本面** · **估值**
**技术面** · **板块**
**风险收益比**

每层都有量化打分<br>
默认输出可解释结论

</td>
<td width="33%" align="center" valign="top">

### 👥 16 份专家人设

**一句话看懂**：专家圆桌 = 8 位不同流派的"虚拟投资人"各自独立打分投票，把一句模糊的"我觉得还行"变成可复核的多空对照；8 份 legacy 档案是他们的历史合体素材，不参与投票。

**长线 5 人（active）**<br>
林奇 · 索罗斯 · 价值机构锚<br>
行业专家 · 风控

**短线 3 人（active）**<br>
题材龙头 · 情绪技术复合 · 动量派

**8 人（legacy，已合并入 active）**<br>
巴菲特 · 段永平 · 价值锚 · 机构派<br>
徐翔 · 赵老哥 · 养家 · 作手新一

</td>
<td width="33%" align="center" valign="top">

### 🔁 多源故障转移

**39 个 fetcher 类（11 数据域，核心故障转移链 37 个）**<br>
腾讯 · 东财 · 新浪<br>
雪球 · 同花顺 · 通达信<br>
AkShare · efinance · yfinance<br>

集成熔断器，单源故障<br>自动切换下家

</td>
</tr>
</table>

---

## 🚀 30 秒上手

> ⚠️ **风险提示**：所有分析仅供参考，不构成投资建议。投资有风险，决策需谨慎。

> ⚠️ **运行前置（易踩）**：脚本需要 **Python 3.11+**。macOS 自带的 `python3` 常是 3.9，直接跑会报 `TypeError: unsupported operand type(s) for |`；请用 `python3.12`（Homebrew）或项目 `.venv` 的解释器，或先建虚拟环境 `python3.12 -m venv .venv && .venv/bin/pip install pyyaml`。

**先决条件**：Claude Code 用户先装 [Claude Code](https://claude.com/download)（约 2 分钟），终端输入 `claude --version` 看到版本号就 OK；DeepSeek Harness 用户直接在 DSH 中打开本仓库即可（技能入口已随仓库提供，无需 `install.sh`）。

```bash
# 1️⃣ 克隆项目并安装（约 30 秒）
git clone https://github.com/CurtisTong/stock-analyzer-skill.git && cd stock-analyzer-skill && ./install.sh

# 2️⃣ 体检持仓（首次运行先用 /portfolio add 录入，或用示例持仓体验）
/portfolio health

# 3️⃣ 盘前 / 盘后复盘
/market quick
```

> 内置预置默认股票池，无 token 即可启动（`install.sh` 已自动初始化；需要全市场池再跑 `/screener init full-market`）。联网时自动获取最新数据，失败自动 fallback。watchdog 默认 1800s；真超时直接退出（stderr 一行告警，无部分结果）。

> 想看单股：`/stock sh600519 quick`（单屏研判，约 1 分钟）→ 需要完整论证用 `/stock sh600519 full`。

<details>
<summary>其他安装方式（npm）</summary>

```bash
# npm 全局（postinstall 走 plugin marketplace 注册，不创建 ~/.claude/skills 软链）
npm install -g stock-analyzer-skill
```

</details>

### 🎬 30 秒命令演示（C7）

不想安装？直接看 10 条命令走完核心流程：

```bash
# 完整可重放脚本：bash scripts/demo.sh
$ python3 scripts/init_pool.py --default                       # 1. 初始化股票池
$ python3 scripts/screener.py --strategy balanced --top 5    # 2. 选股
$ python3 scripts/stock.py sh600519 --brief                  # 3. 单股快评
$ python3 scripts/backtest.py --all --benchmark sh000300     # 4. 6 策略回测对比
$ python3 scripts/backtest.py --optimize --strategy growth_momentum  # 5. 权重优化
$ python3 scripts/strategy_performance.py record --days 30   # 6. 月度校准
$ python3 scripts/strategy_performance.py compare            # 7. 跨策略对比
$ python3 scripts/screener.py --snapshot --two-stage         # 8. 两阶段管线 + 快照
$ python3 scripts/snapshots.py list                          # 9. 列出快照
$ python3 scripts/strategy_performance.py report              # 10. 月度报告
```

> 完整脚本：[`scripts/demo.sh`](scripts/demo.sh) · 9 个 GIF 演示：[docs/assets/](docs/assets/)

> 📌 以下按**引入版本**列出能力；当前版本为 **v1.35.0**，标题里的版本号不是当前版本。

## 🆕 情绪与快照（v1.26.0 引入）

| 新能力                              | 怎么用                                                                                       | 价值                                   |
| ----------------------------------- | -------------------------------------------------------------------------------------------- | -------------------------------------- |
| 📈 **情绪因子（三阶段）**           | `/screener --show-sentiment`；`python3 scripts/sentiment_panel.py`                           | 涨停/炸板生态（连板高度/封板质量/板块热度）逐日快照 + 回测 IC 链路 + 市场级 overlay 第 5 层 |
| 🧊 **情绪面板 CLI**                 | `python3 scripts/sentiment_panel.py <代码>`                                                  | 查询单股情绪面板与历史快照             |
| ⏰ **快照定时采集**                 | 工作日 15:30 自动执行（无需手动）                                                            | 情绪历史逐日积累，供前瞻 IC 评估       |

> 📖 看不懂 **PE / PB / ROE / 夏普** 等术语？[`methodology.md`](methodology.md) 附录有术语速查表，或在 Claude Code 里用 `/learn` 随时提问。

## 🆕 模拟盘与统一输出模板（v1.8.0 引入）

| 新能力                    | 怎么用                                                                         | 价值                                                 |
| ------------------------- | ------------------------------------------------------------------------------ | ---------------------------------------------------- |
| 🎮 **模拟盘（虚拟持仓）** | `/portfolio add sh600989 1000 18.50 --virtual` 或 `portfolio_web.py --virtual` | 零风险练习交易策略，虚拟/实盘数据完全隔离            |
| 📅 **事件日历**           | `python3 scripts/events.py sh600519`                                           | 财报披露、限售解禁、分红一目了然，避免踩雷           |
| 📋 **统一输出模板**       | 12 个 skill 自动生效——首行结论 + 尾行数据源 + 时间戳                           | 格式一致可复盘，每次输出都带数据来源和时间           |
| 🔄 **校准数据同步**       | `python3 scripts/calibration_sync.py --auto`（依赖 gh CLI）                    | 跨设备同步专家校准数据，GitHub Gist 双向同步         |
| 🏆 **专家胜率卡片**       | `/stock sh600519 debate` 自动附加                                              | 辩论报告尾部显示 8 位 active 专家的历史胜率（无历史显示"样本不足"），可信度透明 |
| 📊 **回测胜率附加**       | `/stock sh600519 --with-backtest`                                              | 分析报告附加近 60 日回测（胜率/收益/夏普/回撤）      |
| 📚 **mdBook 文档站**      | 本地 `mdbook build docs`，含 [完整演练教程](docs/tutorials/walkthrough-600519.md) | 新人友好：搜索 + 章节导航 + 12 skill 串联实战        |
| 🛡️ **自审计 CI**          | 提交 PR 自动运行                                                               | SKILL.md 与 settings.json 一致性自动检查，阻断不一致 |
| 🎯 **场景化帮助**         | `/stock-help`                                                                  | 5 个场景入口（找机会/看大盘/看持仓/深度研究/看板块） |

<details>
<summary>📦 <b>v1.7.0 能力（折叠）</b></summary>

| 新能力                              | 怎么用                                                                                               | 价值                                             |
| ----------------------------------- | ---------------------------------------------------------------------------------------------------- | ------------------------------------------------ |
| 🎯 **专家圆桌决策引擎**             | `/stock sh600989 debate` 自动跑 8 位专家 → 加权投票 → 方向 + 信心 + 仓位                             | 把"LLM 推理的模糊判断"转成"可解释、可复盘的决策" |
| 🧠 **专家自校准**                   | 正式圆桌可写入预测供后续校准，自然语言试算默认不记录                             | 用历史准确率反推"该不该信这一次"                 |
| 🌎 **美股参考板块**                 | `/market full` 自动拉 `us:^gspc` / `us:^ixic` / `us:spy` 等收盘数据（**需 `pip install yfinance`**） | 隔夜美股 + VIX 提前一天判断 A 股开盘情绪         |
| 📈 **全市场股票池（~5000 只）**     | `/screener init full-market` 一次性拉全 A 股，按板块预筛后进 screener                                | 真正"全市场扫描"，不再被默认 20 只限死           |
| 🛰️ **通达信局域网数据源（v1.7.1）** | `pip install pytdx` + 本地通达信客户端开启 7709 端口后，行情/K 线自动走 pytdx（v1.24.0 起优先级降至 quote=4/kline=5，公开服务器行情命令 2026-09 已失效；局域网用户可手动调回） | 局域网直连，速度快、无限频，适合盘中频繁查询     |

</details>

> 📖 详细使用方法见 [docs/user-guide.md](docs/user-guide.md) 与 [CHANGELOG.md](CHANGELOG.md)。

<details>
<summary>📱 <b>嫌 CLI 麻烦？打开本地 Web 录入</b></summary>

```bash
python3 scripts/portfolio_web.py
# 浏览器打开 http://127.0.0.1:8765/
```

手机/电脑都能用，支持 IFTTT 等 Webhook 推送持仓变更。详见 `/portfolio` skill 的「Web 录入（可选）」段。

</details>

---

## 🎬 效果一览

<details open>
<summary><b>📊 单股五层分析示例</b> — <code>/stock 贵州茅台 quick</code></summary>

![单股快评 demo](docs/assets/stock-quick.gif)

> 💡 以下为 LLM 合成演示输出（含估值/板块/风险收益比分层与目标价/止损）。
> `scripts/stock.py` 实际渲染为 行业画像/技术面/财务/近 60 日回测/综合评分 结构；
> 分层结论由模型按 [output-template](skills/_shared/references/output-template.md) 合成。

```text
🎯 🟢 贵州茅台（sh600519）现价 1392.05（+2.81%）｜综合评分 42.1（中性）｜谨慎回避
─────────────────────────────────────
【基本面】ROE 24.5%（行业Top）│ 毛利率 91.5% │ 净利YoY -0%（EPS口径:累计 2026-09-30）
【估值】PE 22.1 │ 近5年估值分位 23%
【技术面】MA 多头排列 │ MACD 0 │ RSI 70 │ KDJ超买区(J=98)
【风险收益】观察上沿 ~1480 ｜ 观察下沿 ~1320（非目标价/止损位）
─────────────────────────────────────
📊 数据时间戳: 2026-10-31T12:27 | 数据源: 行情[tencent], K线[sina], 财务[eastmoney] | 数据 TTL: 900s
📜 本输出为量化研判参考，不构成投资建议，据此操作风险自负
```

> 📖 看不懂 **PE / PB / ROE / 夏普** 等术语？[`methodology.md`](methodology.md) 附录有术语速查表，或在 Claude Code 里用 `/learn` 随时提问。

</details>

<details>
<summary><b>👥 8 位活跃专家圆桌示例</b> — <code>/stock 贵州茅台 debate</code></summary>

![8 位活跃专家圆桌 demo](docs/assets/stock-debate.gif)

> 动图为早期 16 份人设版本；v2.4.0 起 debate 仅 8 位 active 专家参与（legacy 已合并入 active）。

```text
🎤 8 位活跃专家圆桌 · 贵州茅台 (sh600519)
═══════════════════════════════════════

【长线阵营】
🟢 林奇      7.5/10  "PEG 0.8，增长消化估值，buy"
🟡 索罗斯    6.0/10  "趋势中性，等待量能确认"
🟢 价值机构  8.5/10  "31% ROE + 永续护城河，长期可持有"
🟢 行业专家  7.0/10  "白酒景气企稳，量价齐升"
🟡 风控官    5.5/10  "仓位集中度偏高，建议分散"

【短线阵营】
🟡 题材龙头  5.0/10  "无明显涨停基因，非首选"
🟢 情绪技术  7.5/10  "回踩 1620 是教科书低吸点"
🔴 动量派    4.0/10  "趋势钝化，不在我射程"

─────────────────────────────────────
🗳️ 最终投票：4 买入 · 3 观望 · 1 回避
🎯 综合建议：长线优配 / 短线观望 → 见 decide.md 详解
📜 本输出为量化研判参考，不构成投资建议，据此操作风险自负
```

</details>

<details>
<summary><b>📈 大盘复盘示例</b> — <code>/market</code></summary>

![大盘复盘 demo](docs/assets/market-quick.gif)

```text
📅 2026-06-11 收盘复盘
─────────────────────────────────────
上证 3,142 (+0.32%)  深成 10,856 (+0.58%)  创业 2,234 (+1.12%)

【风格】成长 > 价值 │ 小盘 > 大盘 │ 进攻信号 🟢
【板块 Top3】AI 算力 +3.8% / 半导体 +2.4% / 新能源车 +1.9%
【板块 Bot3】白酒 -1.2% / 银行 -0.8% / 地产 -0.6%

【主力资金】净流入 87 亿（连续 3 日）
【北向资金】净买入 23 亿
【两融余额】1.62 万亿（环比 +1.2%）

🎯 策略：进攻型仓位可提升至 70%，重点关注算力/半导体补涨
📜 本输出为量化研判参考，不构成投资建议，据此操作风险自负
```

</details>

---

## 👥 16 份专家人设（招牌功能）

> 🌟 **本包最独特的卖点**。16 份投资专家人设（8 active + 8 legacy）从各自框架独立打分，由 [`decide.md`](experts/decide.md) 汇总投票。8 位 legacy 专家已合并入 active 专家视角（value_institution/topic_leader/emotion_tech），active 8 人 = 5 长 + 3 短。

<table>
<tr>
<th colspan="3" align="center">🟢 长线 5 人（价值发现）</th>
<th colspan="3" align="center">🔴 短线 3 人（时机把握）</th>
</tr>
<tr>
<td align="center">

**[林奇](experts/lynch.md)**
成长投资<br>
PEG &lt; 1

</td>
<td align="center">

**[索罗斯](experts/soros.md)**
宏观趋势<br>
反身性 + 技术

</td>
<td align="center">

**[价值机构锚](experts/value_institution.md)**
价值 + 机构合并<br>
ROE + 安全边际

</td>
<td align="center">

**[题材龙头](experts/topic_leader.md)**
涨停龙头战法<br>
二板定龙头

</td>
<td align="center">

**[情绪技术](experts/emotion_tech.md)**
情绪周期<br>
涨停家数 + K线反转

</td>
<td align="center">

**[动量派](experts/momentum_trader.md)**
利弗莫尔 + 海龟<br>
趋势跟踪

</td>
</tr>
<tr>
<td align="center">

**[行业专家](experts/sector_specialist.md)**
5 大类行业<br>
差异化阈值

</td>
<td align="center">

**[风控官](experts/risk_manager.md)**
二阶思维<br>
风险预算 + 集中度

</td>
<td colspan="4" align="center">

> 另有 **8 份 legacy 档案**（巴菲特 / 段永平 / 徐翔 / 赵老哥 / 炒股养家 / 作手新一 / value_anchor / institution）已合并入 active 视角，保留为研究档案不参与新框架投票。完整对照见 [experts/README.md](experts/README.md)。

</td>
</tr>
</table>

📖 每位专家含 1200+ 字深度档：核心哲学 / 量化选股标准 / 买卖规则 / 仓位止损 / A 股适用边界 / 代表案例 — 详见 [experts/README.md](experts/README.md)。

---

## ❓ 4 个常见问题 → 4 条命令

不知道从哪开始？挑一个最贴近你的问题：

| 你的问题            | 一句话命令        | 你会得到什么                                         |
| ------------------- | ----------------- | ---------------------------------------------------- |
| 🔍 帮我分析一只股票 | `/stock sh600519` | 5 层分析（基本面 / 估值 / 技术 / 板块 / 风险收益比） |
| 📊 今天大盘怎么样   | `/market quick`   | 三大指数 + 板块 Top3 + 一句话策略                    |
| 💼 我的持仓怎么样   | `/portfolio`      | 涨跌 + 板块集中度 + 风险预警 + 调仓建议              |
| 🤔 不知道买什么     | `/screener`       | 6 种策略 × 9 因子筛选 → 10 只候选 + 跟踪清单         |

> 核心 8 命令不写代码也能用。`/screener init` 初始化股票池，`/stock sh600519 quick` 跑单股 5 层分析。耗时取决于数据源响应。

**口语怎么转成命令**（拿不准时随时输入 `/stock-help`）：

| 你心里想说的 | 直接输入 |
| --- | --- |
| "看看我的持仓 / 我的持仓怎么样" | `/portfolio health` |
| "帮我调仓 / 给点调仓建议" | `/portfolio rebalance` |
| "推荐几只股票 / 帮我选股" | `/screener` |
| "今天大盘怎么样" | `/market quick` |
| "这只股票能买吗" | `/stock sh600519 full` |

---

## 🗺️ 5 个典型场景

不知道从哪个命令开始？**日常只需要 0️⃣**，其余按当前问题挑。

### 0️⃣ 每日例行（最常用）

```mermaid
flowchart LR
  A["盘前 /market quick"] --> B["/portfolio health"]
  B --> C["有问题 → /stock 该股 quick"]
```

**适合**：所有每天要看一眼持仓的人
**产出**：市场情绪 + 持仓单屏结论 + 需要处理的 1-3 件事

### 1️⃣ 自上而下选股（进阶）

```mermaid
flowchart LR
  A["/market"] --> B["/sector 资源"]
  B --> C["/screener --strategy quality_value"]
  C --> D["/stock 候选"]
```

**适合**：节奏感强、想从市场状态推导出具体标的的投资者
**产出**：从大盘风格 → 板块强弱 → 5 因子筛选 → 个股决策的完整链条

### 2️⃣ 诊断现有持仓

```mermaid
flowchart LR
  A["/portfolio"] --> B["/stock 持仓股 debate"]
```

**适合**：持仓 3-10 只、想确认风险敞口与调仓方向
**产出**：仓位健康度 + 板块集中度 + 风险预警 + 多空辩论结论

### 3️⃣ 挖掘板块机会

```mermaid
flowchart LR
  A["/market"] --> B["/sector 医药 compare"]
```

**适合**：行业研究员、主题轮动交易者
**产出**：板块轮动位置 + 核心标的横向对比 + 资金偏好

### 4️⃣ 深度研究单股

```mermaid
flowchart LR
  A["/stock 贵州茅台 debate"] --> B["/research financial"]
  B --> C["/stock technical"]
```

**适合**：单笔仓位重、需要决策依据存档的投资者
**产出**：8 方观点 + 财务建模 + 技术买卖点的完整研究包

### 5️⃣ 🌎 隔夜美股 → A 股开盘情绪（v1.7.0）

```mermaid
flowchart LR
  A["/market full"] --> B["看美股参考段"]
  B --> C{VIX / 标普方向}
  C -->|VIX>25 或 标普<-2%| D["降仓 / 防御"]
  C -->|平稳| E["按常规赛道推进"]
```

**适合**：每日开盘前 30 分钟做情绪判断的投资者
**产出**：美股收盘 + VIX + 对 A 股传导路径的预判，避免隔夜黑天鹅被闷杀

> 💡 12 个 skill 完整衔接流程见 [`workflow.md`](workflow.md)。

---

## 📋 12 个 Skill 速查

> 🎯 **一句话**：⭐ 日常 = portfolio 组合 + market 环境；深度 = stock 决策 / sector 板块 / screener 选股 / backtest 验证 / research 研究；辅助 = stock-help + 4 个变体（stock-technical / portfolio-web / portfolio-natural / learn）。**先把 ⭐ 两条用成习惯，再展开其余。**

| 类别        | Skill                                                  | 命令                                             | 一句话价值                                   |
| :---------- | :----------------------------------------------------- | :----------------------------------------------- | :------------------------------------------- |
| 🎯 **决策** | [stock](skills/stock/SKILL.md)                         | `/stock <代码> [quick\|full\|debate\|technical]` | 单股五层分析 · 8 位活跃专家圆桌辩论 · 纯技术面 |
| 🎯 **决策** | [stock-technical](skills/stock-technical/SKILL.md)     | `/stock-technical <代码>`                        | 纯技术面（均线/MACD/KDJ/BOLL/RSI/缠论/战法） |
| ⭐ **日常** | [market](skills/market/SKILL.md)                       | `/market [full\|quick\|intraday]`                | 大盘快评 / 完整复盘 / 盘中分时               |
| 🌐 **环境** | [sector](skills/sector/SKILL.md)                       | `/sector <板块> [overview\|compare\|stock]`      | 板块全景 / 标的对比 / 板块内筛选             |
| 🔎 **选股** | [screener](skills/screener/SKILL.md)                   | `/screener [--strategy 策略] [init]`             | 6 种策略 × 9 因子维度批量选股 + 股票池初始化 |
| ⭐ **日常** | [portfolio](skills/portfolio/SKILL.md)                 | `/portfolio [health\|rebalance]`        | 持仓健康 / 调仓再平衡 / 模拟盘（compare 由 /stock 承接）    |
| 💼 **组合** | [portfolio-web](skills/portfolio-web/SKILL.md)         | `/portfolio web [--port 8765]`                   | Web 录入服务（HTTP API :8765）               |
| 💼 **组合** | [portfolio-natural](skills/portfolio-natural/SKILL.md) | 自然语言持仓操作                                 | NL → 命令映射（我买了/减仓/破位止损）        |
| 🧪 **验证** | [backtest](skills/backtest/SKILL.md)                   | `/backtest [--strategy 策略] [--all]`            | 策略历史回测，含卡玛比率/盈亏比/夏普         |
| 🔬 **研究** | [research](skills/research/SKILL.md)                   | `/research [financial\|report] <任务>`           | 深度研究：财务建模 / 排雷 / DCF / 估值       |
| 📚 **学习** | [learn](skills/learn/SKILL.md)                         | `/learn <概念>`                                  | 学习助手：PE/ROE/MACD/K 线/缠论/新手入门     |
| ❓ **辅助** | [stock-help](skills/stock-help/SKILL.md)               | `/stock-help`                                    | 显示所有 skills 和使用说明                   |

> 📌 **已合并命令**：`/help` → `/stock-help`、`/technical` → `/stock technical`、`/stock-init` → `/screener init`、`/financial-analyst` → `/research financial`、`/investment-researcher` → `/research report`（旧命令名已并入新命令，不再单独可用）

> 📌 **股票代码格式**：`sh600519`（沪） / `sz000858`（深） / `600519`（自动推断） / `贵州茅台`（按名称模糊匹配）— **用代码最稳**，名称匹配在多个相似名时可能错配。

---

## 📦 安装方式

<table>
<tr>
<th width="33%">⭐ 推荐方式</th>
<th width="33%">📦 npm 全局</th>
</tr>
<tr>
<td valign="top">

**git clone + install.sh**

```bash
git clone https://github.com/CurtisTong/stock-analyzer-skill.git && cd stock-analyzer-skill
./install.sh
```

✅ 自动软链到 ~/.claude/skills/<br>
✅ 支持 Claude Code + Codex + DeepSeek Harness（`.dsh/skills/`）

</td>
<td valign="top">

**npm**

```bash
npm install -g \
  stock-analyzer-skill
```

✅ 跨项目复用<br>
✅ 升级方便

</td>
<td valign="top">

**Symlink（传统）**

```bash
git clone https://github.com/CurtisTong/stock-analyzer-skill.git
cd stock-analyzer-skill
./install.sh
```

⚠️ 需重启 Claude Code

</td>
</tr>
</table>

> 💡 也可以作为 **Claude Code Plugin** 安装（等价）：`claude plugins marketplace add . && claude plugins install stock-analyzer`。详见 [快速入门](docs/quick-start.md)。

### ✅ 验证安装

```bash
claude skills list | grep stock     # 看到 12 个 skill 即成功
/stock-help                          # 在 Claude Code 内查看命令清单
python3 -m unittest tests.contracts.test_dsh_skill_support -v  # DSH: 12 条入口 + frontmatter 契约
```

DeepSeek Harness 可在 `/` 菜单检查 `stock`、`market`、`portfolio`、`backtest` 等入口。自然语言触发需要客户端已加载相应技能。

---

## 🏗️ 项目架构

```text
scripts/
├── business/      # 业务逻辑层（stock_analysis / screening_service）
├── common/        # 基础设施（HTTP、缓存、熔断器、异常体系）
├── config/        # 外部化配置（YAML：评分 / 数据源 / 行业阈值）
├── data/          # 数据类型 + 磁盘缓存 + 股票池
├── fetchers/      # 39 个 fetcher 类（腾讯/东财/新浪/雪球/同花顺/AkShare/efinance/pytdx/...）
├── strategies/    # 6 种选股策略 + 因子库
├── technical/     # 技术指标（MACD/KDJ/BOLL/RSI/均线/缠论/本土战法）
├── monitor/       # 消息推送（NotificationManager + 多通道适配器）
├── portfolio/     # 持仓管理
└── *.py           # 顶层 CLI 入口（SKILL.md 直接调用）

> 完整脚本列表见 [`scripts/`](scripts/) 顶层 30+ 个 CLI 入口（含 chan / chip / events / concept / hot_rank / market_anchor / sector_summary 等未在主架构图展开的辅助脚本）。
```

### 💎 核心特性

| 特性                      | 说明                                      |
| :------------------------ | :---------------------------------------- |
| 🪶 **零 Python 外部依赖** | 仅 stdlib + `yaml`（PyYAML 配置加载；HTTP 走 stdlib `http.client`，requests 可选增强） |
| 🔁 **多数据源故障转移**   | 单 API 挂掉自动切下家（集成熔断器 + RateLimiter）|
| 🛡️ **429 限流防护**     | v1.16.0 全局 RateLimiter（per-provider 信号量 + 指数退避；contextmanager 强制 try/finally 防泄漏）|
| 🏛️ **三层架构**           | API 层 → 业务层 → 数据层，职责清晰易扩展  |
| 📊 **finance 域 ** | v1.16.0 重构：财报表 `Optional[float]=None` 化、`get_finance` 返 `(records, FinanceMeta)` tuple、主板/科创板/北交所差异化披露 |
| ⚙️ **配置外部化**         | 行业阈值 / 评分权重 / 数据端点全部 YAML   |
| 🔍 **可观测性提升**      | v1.16.0 silent_fallback：11 处 HIGH/MEDIUM 静默吞错加显式 WARNING 日志（共 18 处调用；另有 ~105 处 advisory 低危） |
| 🧪 **测试覆盖**           | 单元测试 + 元数据测试 + 端到端冒烟测试（全量 5034 passed / 17 skipped，2026-12-15，含两项文档规则修复后复测）|

📖 详见 [开发者指南](docs/developer-guide.md) 和 [产品架构](docs/product-architecture.md)。

---

## 📖 文档导航

<table>
<tr>
<th>你的角色</th>
<th>推荐先读</th>
<th>之后</th>
</tr>
<tr>
<td>🆕 <b>新用户</b></td>
<td><a href="docs/quick-start.md">快速入门</a></td>
<td><a href="docs/user-guide.md">使用者指南</a></td>
</tr>
<tr>
<td>📈 <b>投资者</b></td>
<td><a href="docs/strategy-validation.md">策略验证方法论</a></td>
<td><a href="experts/README.md">16 份专家档案库（8 active + 8 legacy）</a></td>
</tr>
<tr>
<td>🛠️ <b>二次开发者</b></td>
<td><a href="docs/developer-guide.md">开发者指南</a></td>
<td><a href="docs/api-reference.md">API 参考</a></td>
</tr>
<tr>
<td>🤝 <b>贡献者</b></td>
<td><a href="CONTRIBUTING.md">贡献指南</a></td>
<td><a href="CHANGELOG.md">变更日志</a></td>
</tr>
<tr>
<td>📐 <b>审查视角</b></td>
<td><a href="docs/persona.md">用户画像</a></td>
<td><a href="docs/user_expert.md">用户专家</a> · <a href="docs/visual_expert.md">视觉专家</a></td>
</tr>
<tr>
<td>🔍 <b>项目审计</b>（v1.16.0+）</td>
<td><a href="docs/archive/reviews/audit-2026-07-28.md">19 项问题审计报告</a></td>
<td><a href="docs/archive/reviews/regression-2026-07-28.md">v1.16.0 回归测试报告</a></td>
</tr>
</table>

---

## 💬 常见问题

<details>
<summary><b>Q：股票池没初始化会怎样？</b></summary>

使用 `/stock`、`/screener`、`/sector` 时如果股票池未初始化，系统会自动触发或提示先跑 `/screener init`。

</details>

<details>
<summary><b>Q：可以离线使用吗？</b></summary>

可以。`/screener init default` 走预置数据，零网络请求。联网后再 `/screener init force` 刷新。

</details>

<details>
<summary><b>Q：数据源挂了怎么办？</b></summary>

```text
【症状】某个 /stock 或 /market 命令长时间无输出；或某些字段显示 N/A、提示"数据缺失"。
【根因】多为某个上游 API 临时限频或故障（约 30% 交易所限频，70% 本地网络/DNS）——这是工具侧的数据源问题，不是你操作错了。
【下一步】
 ① 等 60 秒再跑一次，熔断器会在这段时间恢复；
 ② 仍缺数据时切到预置快照：python3 scripts/init_pool.py --default；
 ③ 查看各数据源当前状态：python3 scripts/monitor.py --sources；
 ④ 持续失败请带「命令 + 报错原文」到 GitHub issue 上报。
```

内置 fetcher 会按优先级自动故障转移（行情域实测顺序：腾讯 → 东财 → 新浪 → 雪球 → 同花顺 → efinance → AkShare → tushare → pytdx → yfinance），单源失败一般不影响整体。

</details>

<details>
<summary><b>Q：分析结果能直接拿去交易吗？</b></summary>

❌ **不能**。所有输出仅供研究框架参考，**不构成投资建议**。投资有风险，决策需谨慎。

</details>

<details>
<summary><b>Q：如何自定义持仓？</b></summary>

```bash
cp scripts/data/portfolio_example.json scripts/data/portfolio.json
# 编辑 portfolio.json 的 codes 字段
/portfolio    # 自动读取 portfolio.json
```

或使用零依赖 Web 录入：`python3 scripts/portfolio_web.py`，浏览器打开 `127.0.0.1:8765`。

</details>

<details>
<summary><b>Q：16 份专家投票冲突时怎么办？</b></summary>

由 [`experts/decide.md`](experts/decide.md) 定义的整合规则裁决——加权投票 + 长短线分仓建议。例如长线偏多、短线偏空，结论会是「核心仓持有、卫星仓减仓」。

</details>

<details>
<summary><b>Q：缓存越来越大怎么办？</b></summary>

运行缓存清理命令可删除过期缓存（默认 6 小时 TTL）：

```bash
python3 scripts/monitor.py --cleanup
```

建议配合 cron 每日自动清理（以 macOS/Linux 为例）：

```bash
# 每天凌晨 3 点清理过期缓存
0 3 * * * cd /path/to/stock-analyzer-skill && python3 scripts/monitor.py --cleanup
```

查看缓存状态：`python3 scripts/monitor.py --cache`

</details>

<details>
<summary><b>Q：想卸载怎么办？</b></summary>

一条命令卸载全部（`~/.claude/skills` + `~/.codex/skills` + 项目级软链 + plugin 注册）。`.dsh/skills/` 随仓库追踪，不会删除：

```bash
./uninstall.sh          # 普通模式：清空全部 skill 软链
./uninstall.sh --all    # 完整模式：额外卸载 npm 全局包 + 运行缓存（逐项确认）
```

> 之后删除项目目录即 100% 移除：`rm -rf <你的克隆路径>`。

</details>

---

## ⚠️ 已知限制

- 实时数据依赖外部 API 稳定性，端点变更时改 `scripts/fetchers/` 即可
- 预置股票池为静态快照，全市场最新数据需联网刷新
- 多因子权重基于经验设定，回测模块（v1.5.0+）支持卡玛/盈亏比/夏普等 11 项指标验证，但未做大规模参数寻优
- 回测质量因子按法定披露截止日筛选多期财报，非标准报告期回退到 90 天延迟。缺失或无法解析报告期仍可能引入前瞻偏差。
- 资金面数据（融资融券 / 股东户数）每日更新，受交易所披露节奏限制
- 美股数据依赖 `yfinance` 包（可选），未安装时自动跳过
- 校准数据同步依赖 `gh` CLI，未配置 GitHub 认证时 `--auto` 模式不可用

---

## 🤝 贡献与反馈

提交规范详见 [CONTRIBUTING.md](CONTRIBUTING.md)。
Issue / PR / 建议 → [GitHub Repo](https://github.com/CurtisTong/stock-analyzer-skill)。

### 发版流程

```bash
# 1. 整理 CHANGELOG：把 [Unreleased] 段改成 `## [X.Y.Z] - YYYY-MM-DD` 并提交
# 2. 一键发版（bump → 版本/日期同步 → 12 条门禁 → commit → tag → push）
python3 scripts/dev/release.py 1.36.0 --dry-run   # 先演练
python3 scripts/dev/release.py 1.36.0             # 正式发版
```

push tag 后 GitHub Actions 自动执行：门禁 → Py3.11/3.12/3.13 全量测试 → npm 发布（OIDC Trusted Publishing，无需长期 token）→ 创建 GitHub Release（附 `.tgz` 离线安装包）。

补发/重跑**不要重新打 tag**：Actions → `Release` → `Run workflow`，输入已存在的 tag 即可（npm 已有同版本时自动跳过 publish、只补 Release）。

> 完整手册（OIDC 一次性配置 / NPM_TOKEN 兜底 / 故障恢复矩阵 / 回滚策略）：[docs/release-process.md](docs/release-process.md)。
>
> ⚠️ 首次配置 npm OIDC 时：必须勾选 `Allowed actions → npm publish`（2026-09 后新建配置默认只允许 staged publish），并在 **2 天内**完成首次发布（超时配置过期）；`dry_run` 验证不了 OIDC 配置，只能验证包内容。

---

## 📜 许可

本项目以 [MIT License](LICENSE) 开源，© 2026 curtis。

> 运行时访问的第三方数据源（腾讯证券 / 东方财富 / 新浪财经 / 同花顺 / 雪球 / AKShare / Tushare 等）各自受其自身协议约束，与本项目的 MIT 授权相互独立；商用或再分发前请逐源核对，详见 [docs/data-source-license.md](docs/data-source-license.md)。

<div align="center">

---

**v1.35.0** · 2026-12-03 · 最后更新见 [CHANGELOG.md](CHANGELOG.md)

⭐ 觉得有用？Star 一下 [GitHub Repo](https://github.com/CurtisTong/stock-analyzer-skill) 是最好的支持！

</div>
