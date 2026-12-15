# 深度审查与项目定位核验报告（2026-11-30）

> **对象**：stock-analyzer-skill v1.33.1（A 股投研 Agent-native skill 包，12 skill / 47 顶层 CLI / 563 py 文件 / 12.1 万行）。
> **审查基线**：git `f58b1e1`（2026-11-30 定稿时 HEAD）。会话开始时的基线为 `a1bb749`，审查期间并行开发提交了 `7d3140b`（akshare 改名兼容）/ `df95bbd`（RSI 失真与背离收口）/ `f58b1e1`（筹码测试与冒烟环境探测）——期间发生过 rebase，同一批改动的哈希曾为 `07a9c84`/`6243467`/`a10f87c`，**引用哈希会随并行 rebase 漂移，以提交信息为准**。静态审查在 `a1bb749` 完成，**全部 P0 与关键 P1 已在 `f58b1e1` 快照上复核**，被并行提交修复的项已单列说明。
> **基线测试**：`pytest tests/ -q` → **3857 passed / 16 skipped / 247s**（`f58b1e1` 干净快照；`--collect-only` 3869 项）。
> **方式**：9 个独立工作流（数据层 / 技术分析层 / 策略·回测·业务·专家层 3 个静态审查 + 新用户 / 持仓投资者 / 量化工程师 / LLM 编排者 / 开发者-风控合规 / 用户-视觉专家 6 个角色实测），lead 独立复核全部 P0 与 12 个关键 P1；每条结论带 `file:line` 与可复现证据。子报告清单见 §12。

---

## 1. 一句话结论

**工程底座继续变硬（门禁全绿、3857 项测试、Web 安全与注入面优于同类个人工具），但"失败必须显性"这条主线在用户主路径上仍有四处假绿**：`/stock` 综合评分因缺 `sys.path` 静默丢失市场环境层、`/stock debate` 在子进程全失败后仍用空数据给 6/8 专家打分、缠论笔序列本身非法却标记 `valid:true`、显式 `adjust="qfq"` 的 K 线请求会静默返回不复权数据。**"分析能跑通"与"分析结论可采信"之间，仍差一次系统性显性化改造。**

---

## 2. 结论摘要

| 项目 | 结论 |
| :-- | :-- |
| 总体评价 | 工程骨架与数学内核质量高于同类仓库；缺陷集中在**契约层与接线层**（降级不可见、口径不闭环、入口不一致），而非算法层 |
| 严重度分布 | **P0 × 4**、**P1 × 24**、P2/P3 共 50+（去重后；分域明细见 §12.1 子报告） |
| 与上轮（2026-11-27）对比 | 上轮 **P0 × 5 全部真实修复**（本机复核）；本轮 4 个 P0 中 3 个是**上轮未覆盖的主路径入口**，1 个是上轮 P0-2 第二半（复权口径）未收口的延续；无回退 |
| 最需优先处理 | ① `/stock` 评分静默失真；② `/stock debate` 空数据评分；③ 缠论笔序列非法；④ 复权口径契约失守；⑤ CLI 失败契约仍 5 种口径 |
| 定位核验 | `docs/positioning.md` 的**战略结论成立**（不做选股赚钱工具、门槛非零、反定位合规），但**事实数字有 3 处未收敛**（37/39 fetcher、3384/3869 测试、"199 个测试文件"不存在），成功指标"文档自相矛盾数 0"覆盖不足 |
| 一句话 | **绿灯不再等于可信：先把 4 个 P0 的"假绿"改成"红灯或黄灯"，再谈体验与新功能。** |

### 2.1 四个 P0（均已独立复现，见 §5）

| # | 问题 | 影响面 |
| :-- | :-- | :-- |
| P0-1 | 文档命令 `python3 scripts/stock.py` 下 `experts` 包不可导入，市场环境判定恒回退"震荡"，评分静默偏移且 `data_quality=ok` | `/stock` 旗舰 skill 的评分与档位、`/research`、`/portfolio` 的仓位推导 |
| P0-2 | `/stock debate` 的 `experts_cli.py` 子进程硬编码 `python3`；失败后 6/8 专家仍在空数据上打分、exit 0、stderr 为空 | 8 人圆桌（招牌功能）的结论可信度 |
| P0-3 | 缠论 `chan_bi` 生成同向连续、首尾不相接的笔，`valid:true` 进入评分与买卖信号 | 缠论中枢/背驰/一买二卖/线段全链、`/stock-technical` |
| P0-4 | 显式 `adjust="qfq"` 请求可静默返回 `adjust="none"`（sina 不复权）；43 个 `get_kline` 调用点仅 4 个传口径 | 技术指标、回测、筛选、RSI 的复权口径 |

---

## 3. 审查范围与方法

### 3.1 范围

| 面 | 规模 |
| :-- | --: |
| Python（`scripts/` + `experts/` + `tests/`） | 563 文件 / 121,438 行 |
| 顶层 CLI | 47 个 |
| Skill | 12 个（`skills/*/SKILL.md`） |
| 专家人设 | 16 份（8 active / 8 legacy） |
| 测试 | 247 个测试文件 / 3,869 项（a10f87c） |
| 文档 | `docs/` 85 份（活跃 49 + 归档 36）+ 根目录 12 份 |

### 3.2 方法

1. **静态深审**（3 工作流）：逐文件读码 + 定向单测 + 手算对齐（技术指标 6 组数值逐位核对）+ 局部复现。
2. **角色实测**（6 工作流）：以 6 类真实用户/消费者身份，只按文档操作，记录旅程与可用性。
3. **工程/合规专项**：CI 门禁逐条实跑、文档口径对账、许可/隐私/Web 安全走查、可维护性量化。
4. **Lead 复核**：P0 全部、P1 中 12 项由 lead 在独立快照上重跑或读码确认；与子报告结论不一致处已修正（例：`akshare` 改名问题在 a10f87c 已被并行提交修复，**不计入本轮缺陷**；`monitor --sources` 假绿在 a1bb749/a10f87c 均复现，保留）。

### 3.3 证据分级

- **实测**：有复现命令与原始输出（本轮 P0/P1 主体）；
- **代码级确认**：读码路径唯一可判定；
- **推断**：环境限制下的合理推断，报告内显式标注。

### 3.4 基线与环境边界（读结论前必读）

1. **并行开发**：审查期间另一个开发会话在同一工作区提交了 3 个 commit（§0）。工作区在审查结束时为 clean；本报告不把并行改动算作产品缺陷，但会把"审查期间被并行提交修掉"的项标注清楚。
2. **东财 push2 本机不可达**：`push2his.eastmoney.com` 在本机 TCP 不通（`curl` http=000），东财源的失败**不计产品缺陷**；但因此本机复现时 K 线更容易落到不复权兜底源，这恰好暴露了 P0-4。
3. **腾讯 K 线 host 501**：`web.ifzq.gtimg.cn` 返回 WAF 501 页，而同参数换 `ifzq.gtimg.cn` / `proxy.finance.qq.com` 即 200 且返回 `qfqday` → **属产品侧硬编码 host 失效，不是本机断网**。
4. **未覆盖**：全市场 screener（`--full-market` 可能 30 分钟）、完整 `--run-network` 矩阵、真实 UI 截图/对比度仪器测量、真实停牌标的（用合成 price=0 验证）。

---

## 4. 分模块评分与定位

| 模块 | 规模（行） | 评分 | 本轮定位 |
| :-- | --: | :-- | :-- |
| `common`（基础设施） | 6,141 / 24 文件 | **B** | 熔断/限流/缓存/原子写/静默降级框架质量高；缺陷在下游接线（429 非 manager 路径不入退避、`is_available` 不探活） |
| `fetchers`（数据源） | 4,913 / 52 | **C+** | 39 个具体 fetcher / 11 域；**P0-4 所在**；腾讯 K 线 host 已失效、字段缺失当 0（amount/PE/市值） |
| `data`（数据层） | 3,903 / 15 | **C+** | `fetch_time`/TTL 语义修复真实；**复权口径契约仍失守**；指数代码归一化错误、多标的血缘错配 |
| `technical` + `chan` | 5,359 + 910 | **B−（70/100）** | **数学内核 A 级**（RSI/MACD/KDJ/BOLL/ATR/量比与手算逐位一致、无前视偏差）；**P0-3 所在**；接线 C 级 |
| `strategies` | 8,938 / 53 | **B** | 注册表/因子/OOS 读侧收紧质量高；回测 PE 未知当亏损、OOS 写侧 TTL 未接管 |
| `backtest` | 2,981 / 6 | **B** | 净收益/成本口径修复真实且指标自洽；PE 口径与成本双轨（0.03pp 级微差）为遗留 |
| `business` | 3,759 / 10 | **B−** | 五层分析编排可用；**P0-1 的静默降级发生在此**（`stock_analysis` 吞掉 experts 导入失败） |
| `portfolio` + `monitor` | 6,158 + 912 | **C** | Web 安全硬化好；**主路径误报集中**（假回撤/假破位/集中度噪音/自选无行情/停牌显示健康）；`monitor` 假绿 |
| `experts` | 7,293 / 30 | **B** | 投票/弃权/校准/证据链成熟；**P0-2 所在**（CLI 子进程环境） |
| 顶层 CLI | 47 脚本 / 38 个 `-j` | **C−（60/100）** | `emit_error` 只覆盖 12/47；38 个 `-j` 脚本中 **≥12 个**仍违反"失败 rc≠0 + JSON+error"或"成功 stdout 纯 JSON"（见 P1-1/21/22）；`screener/announcements/events/chip/chip_dist/industry_beta` 无数据仍 rc0 |
| `skills`（12 个） | 12 SKILL.md | **B（80/100）** | 57 条文档命令/flag/frontmatter 逐条可对上；DSH 集成 7/7 契约测试通过；但 2 处输出形状写错（`backtest --all -j` 对象写成裸数组等）、3 个脚本无真 `--help`、中文名/quick-template 等 6 处漂移 |
| `tests` + CI | 247 文件 / 3,869 项 | **A（CI 95）/ B+（测试）** | checks job 16/16 全绿（含上轮从未执行的两档覆盖率：全仓 59.46%≥48、核心目录 71.29%≥57）；3,857 项本地复现；覆盖率缺趋势基线、4 个测试依赖仓库外目录、`test_fix_cli_contract` 覆盖缺口大 |
| 文档/定位 | docs 85 + 根目录 12 份 md | **B−（75/100）** | 战略口径收敛、INDEX 133 条相对链接实测全可达；但测试数/文档数/测试文件数 3 组数字漂移、README 的 "2800+ passed" 与 `scripts/demo.sh` 不可重放 |
| 安装链路（npm/install.sh/.dsh） | — | **C+（68/100）** | git/install.sh/DSH 链接链路健全且 CI 有门禁（95:16/16 门禁含安装冒烟 0.3s）；**npm tarball 缺 `.dsh/skills` 与 `scripts/dev/`**（`.dsh/skills` 是相对软链 + `.npmignore` 排除 `scripts/dev/`）→ npm 用户的 `/stock debate` 不可用，契约测试只查 `package.json.files` 文本（假绿） |
| 可维护性 | — | **7.5/10** | 死代码 686 行、6 个函数 >300 行、覆盖率无趋势基线、CHANGELOG 单行 7,393 字符 |
| 风控/合规/安全 | — | **7.0/10** | Web 鉴权/CSRF/注入面好；token 进日志、许可漏 CBOE、JSON 无免责、外发无隐私说明 |

---

## 5. 四个 P0 详述（含复现证据）

### P0-1 文档命令下 `/stock` 评分静默失真（`experts` 包不可导入）

**位置**：`scripts/stock.py:19`（只把 `scripts/` 加入 `sys.path`，未注入项目根；`screener.py:16`、`backtest.py:10-12`、`market_anchor.py:30-33` 都注入了项目根，**仅 stock 入口缺这一步**）→ `scripts/technical/scoring.py:818` 的 `from experts.market_detector import detect_market_state` 抛 `ModuleNotFoundError` → `scripts/business/stock_analysis.py:544-557` 用 `log_silent_fallback` 吞掉 → 市场环境回落 `"震荡"`。

**证据**（a10f87c 快照，同参数仅差 `PYTHONPATH`）：

```bash
cd /tmp/sa-head2
.venv/bin/python scripts/stock.py sh600519 -j
# score=37.2  grade=中性(偏空)   data_quality.status=ok
# stderr: 静默降级 @ stock_analysis._calculate_composite_score | exc=ModuleNotFoundError: No module named 'experts'

PYTHONPATH=. .venv/bin/python scripts/stock.py sh600519 -j
# score=41.4  grade=中性
```

`--brief` 首屏同样会打印该内部日志行，并给出 `综合评分 37.2（中性(偏空)）｜谨慎回避`。另一独立工作流（audit-strat）在 a1bb749 上用 `34.6 vs 38.9` 复现了同一现象，**说明这不是采样偶然，而是入口缺省路径的稳定行为**。

**影响**：`/stock` 是最核心 skill。市场环境层缺失意味着强势/弱势市中评分系统性偏移、档位可翻转（"偏空"→"中性"），而 `data_quality`/`data_warnings` 均不披露，LLM 与用户都无法察觉。

**建议**：`stock.py` 补 `sys.path.insert(0, str(Path(__file__).resolve().parent.parent))`（与 screener/backtest 同款）；`scoring` 的 experts 延迟导入失败必须回传 `market_state_degraded=True` 并写入 `data_quality`；增加一个**子进程级 e2e 测试**（`subprocess.run([sys.executable, "scripts/stock.py", ...])`，不设 `PYTHONPATH`），当前 pytest 因 rootdir 在 path 中而永远测不到。

### P0-2 `/stock debate` 在空数据上仍给专家打分

**位置**：`scripts/dev/experts_cli.py:75/84/94/137` 硬编码子进程解释器 `"python3"`（本机干净 shell 的 `python3` = `/usr/bin/python3` 3.9.6，项目要求 ≥3.11）；子进程崩溃后 `fetch_json` 返回错误 dict，`stock_data` 的 quote/finance/kline 特征全为 null，但**专家打分链路继续运行**。

**证据**（a10f87c 快照）：

```bash
cd /tmp/sa-head2 && .venv/bin/python scripts/dev/experts_cli.py sh600519 -j
# exit=0，stderr 为空
# stock_data.quote = {pe:null, price:null, name:null, ...}
# raw_meta.quote.error = "Traceback ... from common import ... TypeError: unsupported operand ..."
# expert_results: emotion_tech score=14.8 强烈看空；lynch score=50 中性；composite_score=43.9；abstained=2
```

把 PATH 中的 `python3` 指向 3.15 后同一命令返回真实 quote（`price=1466.2, pe=22.31`）——即**打分结果完全由"子进程解释器是否可用"决定**，而失败信息只藏在 `raw_meta` 的 traceback 里。

**影响**：`/stock debate` 是招牌功能。空数据下 6/8 专家照常给出分数，违反 `skills/stock/SKILL.md` 的"信号不可得必须弃权"约定；`/research`、`/portfolio` 复用同一专家链。

**建议**：子进程一律用 `sys.executable`（或 `os.environ["PYTHON"]` 显式配置）；`fetch_json` 失败即整链降级——`stock_data` 任一核心域为 null 时全部专家弃权并在输出注明原因；`abstained` 计数与 `raw_meta` 错误必须进 `data_quality`。

### P0-3 缠论笔序列非法，且以 `valid:true` 进入评分与信号

**位置**：`scripts/chan/bi.py:33-54`：`chan_bi` 用相邻分型滑窗，遇到"间距 < 2"时 `i += 1` 跳过该对，下一轮从**该对的第二个分型**继续配对 → 上一笔终点与下一笔起点错位、方向可能连续相同，且没有任何"笔必须交替且首尾相接"的性质校验；`scripts/chan/__init__.py:91` 只以 `len(bi_list) >= 3` 判 `valid`。

**证据**（a1bb749 快照，sh600519 250 根日 K，内部 API 实跑）：

```
非法序列：41 笔，同向相邻 14/40，首尾不相接 21/40
前 6 笔：[('down',6,9),('down',10,12),('up',12,15),('down',21,24),('up',24,26),('up',27,29)]
标准链式重建：34 笔，严格交替连续
下游：41 笔 → 中枢 9 个、线段 2 个、"缠论二卖"信号；34 笔 → 中枢/线段结果不同
```

**影响**：中枢（连续 3 笔重叠）、背驰（entry/exit 笔 MACD 面积）、一买二卖（`down_bis[-2]/[-1]`）、线段全部建立在非法序列上；这些结果经 `_score_chan`（`scoring.py:436-471`）加分、经 `signals.py:168-190` 变成买卖信号，`/stock-technical` 与 `/stock` 直接展示。`/stock-technical/SKILL.md` 仅称"非标准简化实现"，未披露"笔不交替/不连续"这一**内部不合法**问题。

**建议**：重写为链式构建（维护 anchor：同型更极端则延伸，异型且间隔 ≥2 才收盘）；补"笔必须交替且首尾相接"的性质测试（现有 `test_chan_theory.py:221` 只断言前 2 笔方向）；修复前把 SKILL 措辞升级为"缠论买卖点当前不可作为交易依据"。

### P0-4 复权口径契约失守：显式 `qfq` 请求静默返回不复权数据

**位置**：`scripts/data/__init__.py:301-367`（`requested_adjust` 只影响缓存键与"是否写缓存"，**不影响返回值**：`actual_adjust != requested_adjust` 时仅 `logger.debug` 后照常 `return bars`）；`:656-670`（`_infer_kline_adjust`：只有 sina/pytdx→`none`、eastmoney/tencent→`qfq`，其余源返回空串）；`scripts/fetchers/kline/tencent_kline.py:13`（硬编码 `https://web.ifzq.gtimg.cn/...`，该 host 现返回 501）。

**证据**（a1bb749 快照，东财当时不可达）：

```bash
cd /tmp/sa-head && PYTHONPATH=scripts .venv/bin/python -c "
from data import get_kline; b=get_kline('sh600519',scale=240,datalen=5,adjust='qfq')
print({x.adjust for x in b}, {x.source for x in b})"
# {'none'} {'sina'}      ← 请求 qfq、拿到不复权，无异常、无 degraded 标记

curl -s -o /dev/null -w '%{http_code}\n' 'https://web.ifzq.gtimg.cn/appstock/app/fqkline/get?param=sh600519,day,,,5,qfq'  # 501（WAF）
curl -s 'https://ifzq.gtimg.cn/appstock/app/fqkline/get?param=sh600519,day,,,5,qfq'                                          # 200 且返回 qfqday
```

**现状（f58b1e1 复核）**：东财恢复后 `get_kline(adjust="qfq")` 可返回 `source=eastmoney, adjust=qfq`；但 (a) 腾讯 K 线 host 仍是死的（每次调用先失败再转移，白付延迟）；(b) **契约缺陷与代码路径未变**——只要 qfq 源集体不可用（东财限流在项目自己的文档里是常态），显式 qfq 请求仍会静默拿到不复权数据。全仓 `get_kline(` 调用 43 处，仅 4 处传 `adjust`（全部是新的 RSI 脚本），`technical/backtest/screener/business` 的 39 处**完全不校验口径**；只有 `technical/rsi.py:145-148` 检测 `raw_adjust` 并标降级。

**影响**：MA/MACD/BOLL/缠论/回测在除权日前后口径失真；`technical.py` 的 `data_quality` 甚至用实时行情伪造 K 线域（见 P1-17），同一输出里 `status=ok` 与 `degraded=[raw_adjust]` 并存。

**建议**：(1) `get_kline` 在"请求口径 ≠ 实际口径"时返回 `None` 或抛 `DataQualityError`，由调用方显式接管；(2) 给 akshare/baostock/efinance/tushare 的 records 显式写 `adjust`；(3) 缓存命中语义改为"口径必须相等"（当前空串被当任意口径兼容）；(4) 生产消费点统一传口径并在信封透出；(5) 腾讯 K 线改 `ifzq.gtimg.cn` 或加 host 兜底列表。

---

## 6. P1 清单（24 项，按主题分组）

### 6.1 契约层（6）

| # | 问题 | 位置 | 证据/影响 |
| :-- | :-- | :-- | :-- |
| P1-1 | `-j` 失败契约仍有 **5 种口径**：JSON+exit1（quote/kline/finance/backtest）、空 stdout+exit1（`technical.py:105/110/115`、`sector.py`、`snapshots.py`、`hot_rank.py`）、文本进 stdout（`lhb.py:107`）、JSON 错误但 exit0（`chan.py:44-64`、`classifier.py`）、空数组+exit0（`screener.py:132`） | 各 CLI | `technical.py sh999999 -j` → exit=1、stdout 0 字节；LLM/脚本无法用统一规则重试。`cli_base.emit_error` 仅 12/47 脚本采用；audit-eng 逐脚本扫描：38 个 `-j` 脚本中 **≥12 个**至少违反一条契约 |
| P1-2 | `monitor.py --sources` **假绿**：`check_sources()` 只读 `enabled + 熔断器状态`（新进程恒 CLOSED），不做任何探活；且显示的是未应用 YAML 的工厂实例，优先级与运行时不符 | `scripts/monitor.py:53-80`、`common/fetcher_base.py:171-179` | 实测腾讯 K 线恒 501、akshare 恒 AttributeError 时仍显示"21/21 可用"；而 `skills/_shared/references/guardrails.md:143/159` 明确指示 LLM "调用 monitor.py --sources 查看健康度/探活"→ 故障排查路径被误导 |
| P1-3 | 指数代码归一化丢前缀：`quote.py sh000001 -j` → `{"code":"sz000001","name":"上证指数"}`；`sz399001` → `399001` | `scripts/data/__init__.py:541-560`、`common/utils.py:52-84` | 与平安银行同键风险；`/market` JSON 里的错误身份会被 LLM 直接引用（role-holder F16 同源） |
| P1-4 | 多标的行情血缘错配：`quote.py sh600519,sh999999 --json-envelope` 把失败标的的降级链贴到成功行，`row_counts.missing_rows=0` | `scripts/quote.py:81-89`、`common/data_quality.py:418-449` | 批量查询/监控的"这批行情可信吗"判断失真 |
| P1-21 | **聚合型 CLI 无数据仍 rc0**：`screener -j --codes sh999999`→`[]`+rc0；`announcements/events/chip/chip_dist`→空结构+rc0；`industry_beta -j sh999999`→`{"beta":null,...}`+rc0（`emit_error` 判空分支因返回 truthy dict 不可达）；`backtest --all/--walk-forward/--optimize` 全失败仍 rc0（optimize 还输出 `best_sharpe=-999` 且被判 degraded 而非 failed） | `screener.py:132-134/666-715`、`announcements.py:220-226`、`events.py:136-142`、`chip.py:170-178`、`chip_dist.py:237-249`、`industry_beta.py:263-317/343-350`、`backtest/cli.py:575/608/667` | lead 实测 `screener.py -j --codes sh999999` → exit=0/stdout=`[]`；`industry_beta.py -j sh999999` → exit=0/`beta:null`。调度/LLM 会把"完全没跑成"当"跑完了没结果" |
| P1-22 | **`-j` 成功 stdout 仍被污染**：`factor_ic -j`（2 行中文进度）、`multi_stock_backtest -j`（6 行 emoji+markdown 正文，甚至无 JSON）、`backtest -j --benchmark sh000300`（首行 `   基准: sh000300`） | `scripts/factor_ic.py`、`scripts/multi_stock_backtest.py`、`scripts/backtest/cli.py` | lead 实测 `factor_ic.py -j --codes sh600519` 前两行为中文提示；`json.loads(stdout)` 必炸 |

### 6.2 数据正确性与验证机制（5）

| # | 问题 | 位置 | 证据/影响 |
| :-- | :-- | :-- | :-- |
| P1-5 | 回测 PE 未知被置 0 → `valuation_score` 走**亏损股分支**（上轮 P1-13 未真修） | `backtest/engine.py:66-67`、`strategies/factors/valuation.py:42-59` | 实测 sh600519 累计期 `pe=0 → valuation_score=5`，同期年报口径 `pe=14.91 → 38`，**单因子差 33 分**；balanced 估值权重 0.19 → 综合分系统性压低 |
| P1-6 | OOS 90 天池 TTL **只在读侧**生效：`multi_stock_backtest --update-validation` 写侧不传池时间戳 | `scripts/multi_stock_backtest.py`（写侧）、`strategies/oos_validation.py` | 122 天旧池仍可写出 `oos_verified`，与读侧重算口径冲突（上轮 §9.3 已列为遗留） |
| P1-7 | 429 抑制链断裂：非 manager 路径 `fetch_with_breaker/fetch_with_fallback` 不调 `mark_429`；3 个 fetcher 用 `except Exception: return None` 吞掉 `RateLimitError` | `common/fetcher_base.py:188-350`、`quote/xueqiu_quote.py:95`、`flow/sina_flow.py:31`、`event/performance_forecast.py:117` | 实测连续 3 次 `RateLimitError` 后 `backoff_state=None`；被限流源在 screener 并发下持续重试，可能把临时限流升级为封禁 |
| P1-8 | "缺失当 0"复发：`KlineBar.amount=0`（sina/akshare 无 amount）→ Amihud 返回 0、regime 20 日均额=0、`hot_rank` 排序失效；sina 行情 PE/PB/市值/换手率空串被当 0 且不标 `is_minimal` | `data/types.py:59`、`fetchers/kline/sina_kline.py`、`common/parsers.py:190-196` | 实测 `kline.py -j` 30 根全 `amount=0.0`；`_calc_amihud([...],[0]*5)=0.0`（=流动性最好） |
| P1-9 | 行情 TTL 在"读取时刻"切换 + 10% 抖动：14:50 缓存的盘中价在 15:00 收盘后仍可当收盘价（status=ok）；stale 判级只落在抖动带；`require_date` 生产调用方为 0（半根 bar 未收口） | `data/__init__.py:169`、`data/config.py:254-259`、`common/cache.py:117-119` | 收盘后 `/market`、`/stock` 可能把 14:50 价渲染成"收盘价"，`data_time` 显示 14:50 但 status=ok |

### 6.3 业务/组合主路径（6）

| # | 问题 | 位置 | 证据/影响 |
| :-- | :-- | :-- | :-- |
| P1-10 | "成本 -5%"被显示成"技术破位"：`health_report` 用 `price < cost*0.95` 判 `breakdown=True`，但对用户只说"破位"；而同仓 `technical.py` 的 `features.breakdown=false` 才是 `skills/portfolio/SKILL.md:260` 声明的**权威信号**；且与同屏"止损参考线 -8%"矛盾 | `portfolio/health_report.py:371-381`、`skills/portfolio/SKILL.md:257-260` | 实测宁德时代 -6.9% 显示"1 只标的破位"，technical 判不破位（支撑 210 < 现价 214）→ 散户会按"技术破位"卖出 |
| P1-11 | 缺 `total_assets` 时出现**假回撤**：报告侧权益曲线 = [累计清仓利润, +浮亏]，一笔 +1960 清仓 + 当前浮亏 -5115 → 回撤 260.97% ≥15% → "建议暂停加仓"；同屏又标注"回撤口径降级"；写侧 `sync_breakers` 不含浮亏 → 报告与持久化状态仍分叉 | `portfolio/guardrails.py:35-75/221-310/405-440`、`portfolio/health_report.py:533-552` | 用户看到"保护触发"但实际未熔断（或反之）；口径自相矛盾直接改变操作 |
| P1-12 | 集中度阈值不随持仓数自适应：N≤3 时前 3 大恒 100%>50%，N≤5 时前 5 大恒 100%>70% → 目标用户（3–10 只）每天必被"需要处理"刷屏 | `portfolio/health_report.py:check_concentration` | 5 只组合实测 6 条"需要处理"，其中 5 条是结构性噪音；README 承诺"需要处理（≤3）"不成立 |
| P1-13 | 自选股永不拉行情：`_fetch_live_quotes_or_none` 的 codes 只取 positions | `portfolio/manager.py` | 实测自选表长江电力/五粮液恒 `0.0 元 / 距买点 -100% / "可能停牌"`；手工补行情后恢复正常 |
| P1-14 | 停牌/无报价持仓显示 `🟢 健康 / +0.00% / N/A`，无 `is_suspended` 字段 | `portfolio/health_report.py` position_rows | 注入 price=0 的平安银行行即复现；停牌股被当健康股 |
| P1-15 | `events.py` 假绿：取数失败 → exit 0 + `summary:"近 30 日无重大事件"`，无 error/data_quality | `scripts/data/event.py:114` | `events.py sh999999 -j` 实测；`/research` 强制事件章节会把"取数失败"写成"无重大事件" |

### 6.4 技术面/策略（3）

| # | 问题 | 位置 | 证据/影响 |
| :-- | :-- | :-- | :-- |
| P1-16 | classifier 连板阈值二次打折：`limit_ratio=9.5` 再乘 `0.95` → 主板阈值 9.03%，与 astock/rsi 已统一的 9.8% 冲突 | `scripts/classifier.py:98-112` | 实测 +9.1% 普通阳线被判"近期有连板"→ 小盘股归"题材股"→ `type_w` 整套权重切换、评分档位漂移 |
| P1-17 | `technical.py` 的 JSON `data_quality` 用实时行情价伪造 K 线域（上轮 §4.7 P2 未修）：status=ok/conclusions_allowed=true，而同次运行 RSI 已判 `adjust=none / degraded=[raw_adjust]` | `scripts/technical.py:213-226` | 降级信息在 JSON 层蒸发；`/stock` 与 LLM 消费方看到的是"数据质量 ok" |
| P1-18 | PEG 恒 0 / "估值偏高"卖出分支不可达：`analyzer.py:250` 读 Quote 不存在的 `net_profit_yoy` | `technical/analyzer.py:250`、`technical/signals.py:221` | 实测 PEG=0；JSON 白名单又丢弃 `valuation/valuation_score`，无法审计 |

### 6.5 入口/文档/合规（4）

| # | 问题 | 位置 | 证据/影响 |
| :-- | :-- | :-- | :-- |
| P1-19 | 默认 `python3`（macOS 3.9.6）首条命令直接 `TypeError`，README「30 秒上手」无 Python 3.11+ 前置、`install.sh` 只查 PyYAML 不校验版本 | `README.md:161-183`、`docs/quick-start.md:9`、`install.sh:124-140`、`common/exceptions/__init__.py:24` | 实测 `/usr/bin/python3 scripts/quote.py sh600989` → `TypeError: unsupported operand type(s) for \|`；新用户会以为包坏了 |
| P1-20 | 风险提示缺位 + CLI/文档漂移：`stock.py --brief` 全文无"不构成投资建议"（`render_brief` 未走 `format_footer`）；所有 JSON 输出无 disclaimer 字段；`reports/quick-template.md` 根路径 404（真实在 `skills/stock/reports/`）；`stock.py 贵州茅台` 不支持但文案称支持中文名；`portfolio-web` 文档 curl 缺必填 `action`；`commands.json` 把 calibration 子命令拍平 | 见 role-agent / role-ux / role-maint 子报告 | 合规面：文本层覆盖好但机器可读层与 brief 面缺位；2/12 SKILL（portfolio-web、portfolio-natural）无免责。文档漂移会让 LLM 按文档执行即失败 |
| P1-23 | **npm 分发包与 skill 文档冲突**：`npm pack --dry-run` 实测 420 条 notice 中**无 `.dsh/skills`、无 `scripts/dev/`**（`.dsh/skills` 为相对软链，npm 不打软链；`.npmignore:15` 排除 `scripts/dev/`）；而 `skills/stock/SKILL.md:95/222/225/231` 依赖 `scripts/dev/experts_cli.py --debate` 与 `multi_fetch.py` → **npm 安装用户的 `/stock debate` 不可用**。契约测试 `test_dsh_skill_support.py` 只断言 `package.json.files` 文本含 `.dsh/`，未检查 tarball → 假绿 | `package.json:32-54`、`.npmignore:15`、`skills/stock/SKILL.md` | lead 实测 tarball 列表 grep 无 `dsh`/`scripts/dev`；npm 是 README 列出的正式安装方式之一 |
| P1-24 | **README 宣传的 demo 不可重放 + 数字过期**：`bash scripts/demo.sh` 第 3 步 `stock.py sh600519 quick` → argparse rc=2（`set -e` 中止），第 8 步引用的 `scripts/market.py` 不存在；README:649 写"2800+ passed"（实际 3,857） | `scripts/demo.sh`、`README.md:197/649` | 新用户按 README 自证会失败；数字与测试现状差 1,000+ |

> **P2/P3 摘要**（完整见子报告）：`data-supply` 时区口径不统一（`is_trading_day` 用本机时钟，冻结 UTC 主机可判错交易日）；`fetch_time` 在 `FinanceMeta` 层仍是读取时刻；死代码 `business/long_term.py` 510 行 + `strategies/factors/valuation_ext.py` 176 行；6 个函数 >300 行（最长 546 行）；覆盖率门禁 48/57 无基线制品（门禁本身真实阻断）；4 个测试模块依赖仓库外目录（默认 skip）；CHANGELOG 单行 7,393 字符；`install.sh` 受限 HOME 下全局同步失败 exit 1；Web token 进 stderr 日志与 stdout URL、缺 CSP 等 4 个安全头；数据许可矩阵漏 CBOE、无 robots/频控/UA 声明；持仓通知与校准 gist 属外发通道但无隐私说明。

---

## 7. 上轮（2026-11-27）P0×5 / P1×30 修复验证

| 上轮编号 | 内容 | 本轮结论 | 证据 |
| :-- | :-- | :-- | :-- |
| P0-1 | CI `checks` job 恒红、门禁从未执行 | **已修复（16/16 真绿）** | `f58b1e1` 干净快照逐条实跑 checks job 全部 16 条命令：版本/skill 版本/skill 数量/CHANGELOG/`check_allowed_tools --ci`/catalog 两条/静默吞错/`sync_ci_precommit`/black（563 文件 unchanged）/ruff/三层 mypy（246+23+30 文件）全部 rc=0；**上轮从未执行的两档覆盖率首次真实可达**：全仓 59.46%≥48（3141 passed/179.8s）、核心 10 目录 71.29%≥57（135.5s）。残留：16 条仍串行（单点红会吞后续）、mypy 未 pin |
| P0-2 | 腾讯行情总市值/流通市值字段互换 | **已修复** | 实测 4 只标的：中国移动 `total_cap 22431 亿 / circ 933 亿`、中国石油 `22566/19965`、平安银行 `2375/2375`、工业富联 `9023/9023`；总市值与"价格×总股本"一致，方向正确 |
| P0-3 | 回撤熔断权益曲线缺 t0 初始权益 | **已修复（代码+回归测试）** | `portfolio/guardrails.py:181-218 build_equity_curve` 首元素恒为 `initial_capital`；`tests/unit/test_fix_portfolio_risk_p2026.py` 10 项通过。**但"缺 total_assets"退化路径仍会产生假回撤（P1-11）** |
| P0-4 | 回测日收益序列不扣成本、风险指标为毛口径 | **已修复** | `backtest/engine.py:656-690` 按几何方式摊入往返成本，`Π(1+net)=Π(1+gross)×(1−cost)`；回归 7 项通过；实测 5 笔样本 total_return 6.49% vs 日序列复利 6.4564%（差 0.034pp，来自线性/几何双轨） |
| P0-5 | CLI 机器契约双向失效 | **部分修复（约 60–70%）** | 面一（失败 JSON+非 0）：quote/kline/finance/block_trade/cb/limit_up/ipo_calendar/backtest 默认分支已修（实测）；**industry_beta 判空分支不可达、screener/announcements/events/chip/chip_dist/backtest 聚合分支仍 rc0**（P1-21）。面二（成功 stdout 纯 JSON）：backtest 默认分支已修；**`--benchmark`/`factor_ic`/`multi_stock_backtest` 仍污染**（P1-22）。回归测试 9 用例通过，但覆盖缺口恰好绕开上述路径 |
| P1-2/5/6/7/8/10/12/24 等数据层 | — | **已修复**（抽查） | 缓存口径键、空降级链血缘、YAML 8 域生效、THS 最小源、东财 `"-"`、baostock 节流、增减持四分支、market_breadth 逐字段判空均实测成立 |
| P1-13/14 | 回测 PE period_type / 市值换手 | **未真正收口** | 见 P1-5；市值回推 + 换手近似仍在 |
| P1-16 | OOS 池指纹 | **读侧已修、写侧未修** | 见 P1-6 |
| P1-25 | partial_reduce 误判清仓 / 回撤侧 | **主链路已修** | 但 P1-11 的退化路径仍是新发现 |
| P1-28/29/30/31 + §9.3 遗留 | CI/Release/版本 | **已修复** | Release skipped 分支可建 Release、`sync_version --check` 判 missing 等均在代码中确认 |

**统计**：上轮 5 个 P0 **全部真实修复、无回退**；30 个 P1 抽查 12 项，9 项真实收口、3 项未完全收口（PE 口径、OOS 写侧、CLI 契约第二半）。整体修复质量仍高于同类项目，但"修主路径、漏旁路"的模式在本轮继续复现（P0-1 就是 screener/backtest 修了、stock 没修）。

---

## 8. 项目定位核验（`docs/positioning.md` 对账）

> 定位文档是"对外唯一事实源"。本节逐条核对**它的主张是否被仓库事实支持**。结论：**战略判断成立，事实数字与成功指标需收口。**

| # | 定位主张 | 仓库事实（a10f87c） | 判定 |
| :-- | :-- | :-- | :-- |
| 1 | 一句话：装进 Claude Code，每天 10 分钟做完 A 股持仓体检与复盘 | 主路径可跑：health 默认 18 行（≤40 承诺 ✅）、冷启动 24s、阅读 2–3 分钟；但结论可信度被假警报污染（P1-10/11/12/14） | ⚠️ 形式成立、效果打折 |
| 2 | 品类：Agent-native 投资研究 harness，不卖"更准的推荐" | 12 skill + JSON 契约 + 数据源/时间戳透传；但 LLM 编排存在 P0-1/P0-2 断点，`/stock` 分数会因环境静默变化 | ⚠️ 方向成立、可信度未闭环 |
| 3 | ICP：门槛不是零（终端 + Python 3.11 + install.sh） | 门槛描述正确；但 README「30 秒上手」未写 Python 前置、install.sh 不校验版本，默认 macOS 直接崩（P1-19） | ⚠️ 口径对、落地未强制 |
| 4 | 楔子：`/portfolio health` 主入口 + `/market quick` 次入口 | 两者都真实存在且可跑；但 health 误报集中、quick 的"最弱板块"默认取值错误（P1-12/10 + role-holder F12） | ⚠️ 入口对、结论需修 |
| 5 | 护城河①：37 个 fetcher × 11 数据域 | 实测 39 个具体类（`product-architecture.md §2.1` 已注"实测 39/对外 37"），但 positioning 短句仍是 37 | ❌ 未收敛（P2，已文档化但未统一） |
| 6 | 护城河②：五层分析 + 专家投票的可复核输出 | 专家票带维度分/依据；但 debate 空数据打分（P0-2）、health 页脚硬编码"tencent"数据源、K 线口径不展示 | ⚠️ 部分成立 |
| 7 | 护城河③：3300+ 测试（`pytest --collect-only` 实测 3384 项） | 实测 collect **3869** 项（a10f87c）/ 3857 passed；"3300+"成立，括号内数字过期 | ⚠️ 数字过期 |
| 8 | 护城河④：核心命令零重依赖（stdlib + PyYAML） | 顶层第三方 import 仅 `config/loader.py:20 import yaml`；可选依赖缺失时降级不崩（8 个核心 CLI import 级验证通过） | ✅ 成立 |
| 9 | 依据表：6 策略全部未通过 OOS（数字 -6.67/-18.32、-6.38/-16.06） | `data/strategy_oos_validation.json` 与四个数字逐位一致；其余 4 策略回落 `in_sample` | ✅ 成立 |
| 10 | 依据表："199 个测试文件（`tests/test_*.py`）" | 实测 `tests/test_*.py` **仅 1 个**；`tests/` 下 `test_*.py` 232 个、全部 `.py` 245 个 | ❌ 表述与 glob 均错（P2） |
| 10b | README:649 "2800+ passed" | 实测 3,857 passed（f58b1e1） | ❌ 数字滞后 1,000+（P2） |
| 10c | README:197 宣称 `scripts/demo.sh` "完整可重放" | 第 3 步 `stock.py sh600519 quick` → argparse rc=2（`set -e` 中止）；第 8 步 `scripts/market.py` 不存在 | ❌ 不可重放（P2） |
| 10d | README:726 fetcher 转移顺序"腾讯→东财→新浪→雪球→同花顺→AkShare→efinance" | 实测 `get_quote_fetchers()`：tencent→eastmoney→sina→xueqiu→ths→efinance→akshare→tushare→pytdx→yfinance（efinance 在 akshare 前） | ❌ 顺序文案错误（P3） |
| 11 | 成功指标：文档自相矛盾数 0（`test_positioning_consistency.py`） | 测试只覆盖禁用词、章节存在性、README 首屏与专家数 8；**不核对数字口径**（37/39、3384/3869、199 文件、INDEX 计数），所以指标绿而文档仍有矛盾 | ⚠️ 指标覆盖不足 |
| 12 | 成功指标：health 默认 ≤40 行单屏 | 实测 18 行；`tests/unit/test_portfolio_health.py:999` 断言 ≤40 通过 | ✅ 成立 |
| 13 | 成功指标：零安装到首个有意义输出 ≤5 分钟（`check_install_smoke.py` CI） | 冒烟脚本实测 0.3s / 24 条软链（隔离 HOME）；但"可运行"依赖 Python 3.11+，默认 macOS python3 失败（P1-19） | ⚠️ 脚本成立、前置未强制 |
| 14 | 反定位：不荐股、不承诺收益、不做实时行情终端 | 未发现目标价/收益承诺/买卖点指令；risk_disclaimer 覆盖文本层 20 处；但 `--brief` 与 JSON 无免责（P1-20） | ✅ 战略合规、机器面待补 |

**定位核验结论**：

1. **战略层成立**：不把选股/收益当卖点、明确门槛、反定位克制，与证据（OOS 全未通过、数据为公开免费源）一致，且比多数同类项目诚实。
2. **事实层需收口**：3 处硬数字错误（37/39、3384/3869、199 测试文件），2 处成功指标覆盖不足（文档矛盾数、零安装）。
3. **建议**（不改战略，只改事实与验证方式）：
   - 把 fetcher 口径统一为"39 个实测/37 个核心链（口径见架构文档）"并同步 positioning/README/CLAUDE.md/visual_expert；
   - 测试数字与"测试文件数"改为**由脚本生成**（`pytest --collect-only` + 文件计数），并挂 `--check` 门禁，禁止手写；
   - `test_positioning_consistency.py` 增加"数字口径"断言（fetcher 数 / collect 数 / 文档计数与 INDEX 一致）；
   - 把"零安装到首输出"的验证补上"Python 版本前置"用例（当前用 venv 解释器跑，掩盖了 P1-19）。

---

## 9. 横切根因（四个主题）

1. **降级不可见（本轮最大主题）**：`log_silent_fallback` 把关键异常降成日志（experts 包、429、K 线口径），但降级信息没有进入 `data_quality`/`data_warnings` 的统一出口 → 用户与 LLM 看到"ok"。4 个 P0 中 3 个属此类。**建议把"降级必须出现在信封"做成契约测试**，而不是靠逐个调用点自觉。
2. **入口不一致**：同样的 import/参数解析，在 screener/backtest/market_anchor 做了 `sys.path` 注入，stock 没做；`experts_cli` 用 `"python3"` 而不是 `sys.executable`；CLI 失败出口 12/47 统一、其余 35 个各写各的。**根因是"约定没有单点实现"**。
3. **口径不闭环**：复权口径"请求≠实际"仍返回、PE period_type、连板阈值 9.03% vs 9.8%、成本-5% vs 技术破位、OOS TTL 读写两侧——都是"两边各改一半"。
4. **文档/数字无单源**：fetcher 数、测试数、文档数均手写，随版本漂移（本轮确认 3 组：测试数、测试文件数、文档数）。INDEX 的"链接可达性脚本检查 133 条"——链接本身实测 133/133 可达（audit-eng 解析验证），**但仓库内不存在该检查脚本**，声明不可复现/无回归门禁。**建议所有对外数字由 `scripts/dev/` 生成并 `--check`。**

---

## 10. 修复路线图

### 阶段 A：恢复可信度（1–3 天，4 个 P0）

1. `stock.py` 补项目根 `sys.path` + `scoring` 降级必须进 `data_quality` + **子进程 e2e 测试**（P0-1）。
2. `experts_cli` 全部改 `sys.executable`；`stock_data` 核心域为空 → 专家全部弃权并显性报错（P0-2）。
3. `chan_bi` 改链式构建 + 交替/首尾相接性质测试；修复前 SKILL 降级措辞（P0-3）。
4. `get_kline` 口径不符显式失败 + 消费点传口径 + 腾讯 K 线 host 兜底（P0-4）。

### 阶段 B：统一契约（1 周）

5. CLI JSON 契约 v1（成功/失败/降级三态）落到 `cli_base`，47 脚本 + 契约测试逐脚本断言（P1-1）。
6. `monitor.py` 改为真实探活（或明确改名"配置状态"并修正 guardrails 文案）（P1-2）。
7. 降级信封统一：`data_quality.degraded_domains/fields/sources` 覆盖 experts/429/复权/事件（P0-1/P1-7/P1-15/P1-17）；聚合型 CLI 的"无数据"统一 `emit_error` + 非 0（P1-21/22）。
8. npm 分发：把 `.dsh/skills` 由软链改为 npm `files` 可打包形式（或安装期生成），`scripts/dev/` 收进包或把 `/stock debate` 依赖降到运行时可缺省；契约测试改为解包检查 tarball（P1-23）。
8. 组合主路径：破位语义拆分、缺 total_assets 禁用回撤熔断、集中度按持仓数自适应、自选并入行情、停牌状态（P1-10/11/12/13/14）。

### 阶段 C：口径与体验（2 周）

9. 回测 PE 未知中性化、OOS 写侧 TTL、指数代码、多标的血缘、amount/PE 缺失语义（P1-3/4/5/6/8/9）。
10. `/market quick` 最弱板块（`--bottom` 或 SKILL 指定 `--top 100`）、regime_state 死链清理（role-holder F10/F12）。
11. 默认 Python 版本与 node 前置的显式校验（install.sh + README 首屏）（P1-19）。
12. 合规面：JSON disclaimer、brief 免责、token 掩码、安全响应头、许可补 CBOE/抓取声明（P1-20）。
13. 修复 `scripts/demo.sh` 与 README 的测试数/安装声明，使其可重放（P1-24）。

### 阶段 D：工程卫生（季度）

13. 定位数字单源化 + `test_positioning_consistency` 扩展；文档计数/链接检查脚本入库。
14. 覆盖率基线制品、死代码清理、>300 行函数拆分、CHANGELOG 行宽门禁、仓库外测试资产迁移。

---

## 11. 本次审查的局限

1. **基线漂移**：审查期间并行开发提交 3 个 commit。静态审查基于 a1bb749，P0/关键 P1 已在 a10f87c 复核；但若并行开发继续提交，个别行号可能已变化。
2. **环境限制**：东财 push2 本机不可达，K 线复权类结论在"东财恢复后"需按条件解读（P0-4 已按此措辞）；未跑全市场 screener、完整 network 矩阵。
3. **采样**：技术指标手算核对 6 组、组合主路径 1 个 5 只组合、角色实测单机单日；极端市场（跌停/停牌/退市）部分用合成数据。
4. **未覆盖**：真实 UI 视觉仪器测量（对比度按规范值判断）、`/research` 全链路、跨市场（港美股）、`--optimize` 大样本。
5. **并行改动**：工作区审查期间出现的 19 项未提交改动已明确排除；`a1bb749` 上的 akshare 改名缺陷已由 `07a9c84` 修复，本报告不计为缺陷。

---

## 12. 附录

### 12.1 子报告清单（`reports/`，gitignored，评审过程产物）

| 工作流 | 文件 | 覆盖 |
| :-- | :-- | :-- |
| 数据层深审 | `reports/audit-data.md` | fetchers/data/common/monitor |
| 技术分析层深审 | `reports/audit-tech.md` | technical/chan/classifier/rsi |
| 策略·回测·业务·专家深审 | `reports/audit-strat.md` | strategies/backtest/business/experts |
| 工程契约/CI/文档定位 | `reports/audit-eng.md` | 47 CLI/12 SKILL/CI/install/定位对账 |
| 新用户/学习者 | `reports/role-newbie2.md` | 安装→首跑→错误路径 |
| 持仓投资者 | `reports/role-holder.md` | health/quick/异常路径/数字抽查 |
| 量化工程师 | `reports/role-quant2.md` | JSON 契约矩阵/API/回测自洽 |
| LLM/Agent 编排者 | `reports/role-agent.md` | 12 SKILL 契约/跨 skill 链路 |
| 开发者+风控合规 | `reports/role-maint.md` | 可维护性/许可/隐私/Web 安全 |
| 用户+视觉专家 | `reports/role-ux.md` | user_expert 12 项/visual_expert 14 项 |

### 12.2 并行提交（审查期间产生，已纳入基线）

| commit | 内容 | 对本报告的影响 |
| :-- | :-- | :-- |
| `7d3140b`（曾为 `07a9c84`） | akshare 接口改名兼容层 | 修复了 a1bb749 上"akshare K 线恒 AttributeError"，不计入缺陷 |
| `df95bbd`（曾为 `6243467`） | RSI 失真抑制与背离证据链 | 部分 RSI 边界问题修复；P0-3/P0-4 不受影响 |
| `f58b1e1`（曾为 `a10f87c`） | 筹码网络测试与冒烟脚本环境探测 | smoke 的 node 依赖问题已改为显式告警（role-newbie2 的 P1 降级为观察项） |

> 注：并行开发会话在审查期间执行过 rebase，同一批改动的哈希发生过变化；本报告以**提交信息**而非哈希作为对应依据。

### 12.3 关键复现命令

```bash
# P0-1 /stock 评分静默失真
cd /tmp/sa-head2 && .venv/bin/python scripts/stock.py sh600519 -j          # 37.2/中性(偏空)
cd /tmp/sa-head2 && PYTHONPATH=. .venv/bin/python scripts/stock.py sh600519 -j  # 41.4/中性

# P0-2 debate 空数据打分
cd /tmp/sa-head2 && .venv/bin/python scripts/dev/experts_cli.py sh600519 -j | python3 -m json.tool | head

# P0-3 缠论笔序列
cd /tmp/sa-head2 && .venv/bin/python -c "
from chan import chan_bi; from chan.include import chan_merge_inclusions; ..."   # 见 reports/audit-tech.md §P1-1

# P0-4 复权口径
cd /tmp/sa-head2 && PYTHONPATH=scripts .venv/bin/python -c "
from data import get_kline; b=get_kline('sh600519',scale=240,datalen=5,adjust='qfq'); print({x.adjust for x in b})"

# 门禁与测试
cd /tmp/sa-head2 && .venv/bin/python -m pytest tests/ -q            # 3857 passed / 16 skipped
python3 scripts/dev/sync_version.py --check && python3 scripts/dev/gen_script_catalog.py --check
```

---

> **风险提示**：本报告描述工程与产品事实；文中所有"评分/筛选/回测"数字均为仓库内统计量，不构成任何投资建议。

---

## 13. 修复记录（2026-11-30 实施）

用户确认"推进修复"后，本轮按"先 P0、再用户主路径 P1、最后口径/文档"的顺序实施；**修复仅改动源码与测试，未改变定位战略**。基线仍为定稿 HEAD `f58b1e1`（修复在 `1baa3b1` 之后的工作区完成）。

### 13.1 P0 修复与验证

| 编号 | 修复摘要 | 验证 |
| :-- | :-- | :-- |
| P0-1 | `common/__init__.py` 集中注入项目根 sys.path；`stock.py` 显式补充；`scoring.detect_market_environment` 导入失败返回 `degraded=["market_detector_import"]`；`stock_analysis` 写入 `data_warnings`；新增子进程级回归 | `env -u PYTHONPATH scripts/stock.py sh600519 -j` → **score=41.4 中性**、stderr `ModuleNotFoundError` 计数 0，与 `PYTHONPATH=.` 完全一致（修复前 37.2/中性(偏空)）；7 项新测试通过 |
| P0-2 | `experts_cli` 4 处 `"python3"` → `sys.executable`；新增核心域守卫（全失败 8/8 弃权、composite=None、stderr 报错；partial 标 `data_quality.status=partial`） | `PATH=/usr/bin:$PATH`（python3=3.9.6）下 `experts_cli sh600519 -j` → quote price=1465.5、8 位专家真实评分为 50.9，与正常 PATH 完全一致；全失败模拟 → `abstained=8/8`、`composite_score=None`；6 项新测试通过 |
| P0-3 | `chan_bi` 重写为标准链式构建（同型更极端延伸并同步上一笔端点；异型且 idx 差≥2 才收盘） | sh600519 250 根：**34 笔、同向相邻 0、首尾不相接 0**（修复前 41 笔/14/21）；12 项不变量测试 + 既有 chan 180 项全绿 |
| P0-4 | `get_kline` 口径不一致 WARNING + 禁止错口径缓存 + `strict_adjust` 抛 `KlineAdjustMismatchError`；缓存命中要求口径相等；腾讯 K 线 host 兜底；akshare/baostock 口径自证 | 新建 `test_kline_adjust_contract.py`（6 项）与 `test_technical_kline_quality.py`（4 项）通过；腾讯 K 线实测 200（`ifzq.gtimg.cn`），`kline.py` 输出 `source=tencent, adjust=qfq` |

### 13.2 持仓主路径 P1（5 项）

破位语义拆分（成本线 ≠ 技术破位）、缺 `total_assets` 禁用回撤熔断（报告+写侧）、集中度阈值按持仓数自适应 + 结论计数/摘要排序、自选股并入行情、停牌/无报价显示"⏸"——新增 20 项回归（`test_portfolio_alarm_semantics.py`），portfolio/guardrails 相关 206 项全绿；实跑 5 只组合：集中度告警 1 条、无假回撤、自选显示真实价格。

### 13.3 CLI 契约与监控（P1-1/2/21/22、P1-15）

- `monitor.py --probe` 真实探活（实测 quote/kline/finance 3/3 可用、耗时 0.37–2.4s）；`--sources` 改为"配置状态"并显式提示不探活；guardrails 指引同步。
- 聚合型 CLI：`screener/announcements/chip/chip_dist/industry_beta/backtest` 无数据 → JSON error + exit 1（实测 `events sh999999 -j` exit 1、`industry_beta sh999999 -j` exit 1）；`factor_ic/multi_stock_backtest/backtest --benchmark` 的 `-j` stdout 改为纯 JSON（实测 `factor_ic -j` 可 `json.loads`）；28 项契约测试通过。
- `technical.py` K 线质量按事实判级（`source/adjust/stale`），`meta` 透出 `kline_*` 字段，文本报告在 `raw_adjust` 时警告。

### 13.4 文档口径整改

`positioning.md`（39 fetcher/核心链 37、3869 测试、247 测试文件）、`product-architecture.md`（37/39 归因修正）、`README.md`（fetcher 顺序、3857 passed、Python 3.11 前置）、`demo.sh`（版本守卫 + 可重放步骤）均已同步。文档计数与 INDEX 保持 87/51/36（本轮未新增文档）。

### 13.5 本轮未处理（保持 open，按 §10 阶段 C/D 跟踪）

1. **CLI 契约第二半仍未全覆盖**：`technical.py`/`sector.py` 失败仍为空 stdout + 文本（未统一 `emit_error`）；`stock.py` 坏代码仍 exit 0 降级信封（设计取舍，需统一契约后才好改）。
2. **data 层 P2**：指数代码归一化（`sh000001 → sz000001`）、多标的血缘错配、amount/PE 缺失当 0、行情 TTL 读取时刻切换/半根 bar、时区口径（`is_trading_day`）。
3. **策略/回测 P1**：回测 PE 未知当亏损（`valuation_score 5 vs 38`）、OOS 写侧 90 天 TTL、walk-forward 绝对下标、多票尾根不一致整批失败。
4. **合规/工程**：JSON 无 disclaimer、`--brief` 无免责、token 进日志/URL、安全响应头、npm 分发包缺 `.dsh/skills` + `scripts/dev/`、死代码 `long_term.py`/`valuation_ext.py`、覆盖率无基线制品、`demo.sh` 与 README 数字已修但 `docs/INDEX` 链接检查仍无脚本门禁。
5. **定位数字单源化**：本轮手工修正了 3 组漂移，尚未做成 `scripts/dev/` 生成 + `--check` 门禁（§10 阶段 D）。

> 修复实施基线：工作区基于 `1baa3b1`（审查报告提交）继续。**最终验证**：`pytest tests/ -q` → **3949 passed / 17 skipped**（修复前 3857 passed，新增 92 项回归）；`black --check`（574 文件）、`ruff`、`lint_silent_excepts --strict`、三层 `mypy`（247+23+30 文件）、`sync_version` / `sync_skill_test_versions` / `sync_skill_count` / `gen_changelog` / `check_allowed_tools` / `gen_script_catalog`（含 `--check-json`）/ `validate_contracts` / `sync_ci_precommit` 全部通过；详见 CHANGELOG 对应条目。

---

## 14. 第二轮修复记录（2026-11-30 夜，对应 §13.5 遗留）

用户要求"进行下一轮"后，按 §13.5 的五组遗留实施；本轮**未改定位战略**，只收口数据/契约/回测/工程债。

### 14.1 data 层 P2（4 项）

| 项 | 修复 | 验证 |
| :-- | :-- | :-- |
| 指数代码身份 | `Quote.code` 改为请求侧身份（`_dict_to_quote(requested_code=...)`；腾讯批量按"裸码→请求码"回填） | `quote.py sh000001,sz399001,sh000300,sh600519 -j` → 4 个 code 与请求完全一致（修复前 sh000001→sz000001、sz399001 缺前缀） |
| 多标的血缘 | `envelope_rows(codes=..., requested_count=...)` 按标的取链；新增 `missing_codes/sources_by_code/winners_by_code` | `quote.py sh600519,sh999999 -j --json-envelope` → 成功行无降级链、`missing_rows=1/2`、`missing_codes=['sh999999']` |
| 时区 | `is_trading_day`/`sentiment_panel`/`zt_pool`/`market_snapshot`/`_now_iso`/`checked_at` 统一 `market_now()` 北京时间 | 冻结 UTC 周五 16:30（北京周六）→ `is_trading_day=False`；北京周一 09:00 → True |
| 收盘后盘中价 | `intraday_after_close`：收盘后仍读到当日 <15:00 缓存价 → quote degraded + `conclusions_allowed=False`；缓存 `data_time=fetch_time` | 冻结时钟 + 构造缓存测试 27 项全绿 |
| （未做）amount/PE 缺失当 0 | 明确留到后续轮次（跨 types/因子/筛选，改动面大） | — |

### 14.2 CLI 契约第二半与免责

- `technical/sector/snapshots/hot_rank/chan/classifier` 失败 `-j` 统一 `{"error","error_code"}` + exit 1（文本模式维持）；`hot_rank` 缺池不再裸抛。
- `stock.py` 核心域全失败 → JSON error + exit 1（坏代码不再 exit 0）；`partial` 保持 exit 0。
- `cli_base.attach_disclaimer` 接入 stock/technical/sector/screener/chan/classifier 的 `-j`；`--brief` 与 `portfolio-web`/`portfolio-natural` SKILL 补免责。
- 新增 18 项契约测试。
- 未做：`backtest` 的 JSON disclaimer（`backtest/cli.py` 与回测修复同轮，避免冲突）、`screener` 默认裸数组无顶层 disclaimer（改形状属破坏性）。
- 未做：`lhb` 无 CLI（仅 `data/lhb.py` 数据模块），其失败语义归 data 层。

### 14.3 回测/策略（4 项）

- PE 未知中性化（`valuation_score` 未知→50，真实亏损仍走亏损分支），累计期 `parts.valuation` 5→50。
- OOS 写侧 90 天 TTL（旧池/缺时间戳池不再落 `oos_verified`，旧格式时间戳迁移）。
- walk-forward 日期轴（异构历史长度池 IS/OOS 日期一致、不重叠；边界不再泄漏 1 根 bar）。
- 多票尾根对齐（公共末日截断/剔除离群并 `date_alignment` 披露；池级日期网格，`effective_universe_size` 用可评估数，不再整批失败）。
- 新增 14 项回归；3 处编码旧 bug 的测试按新语义精确化。**指标口径变化**：估值权重 0.19 × 45 分差使含"累计期占多数"的窗口综合分约 +8.5，历史回测数值会变化，属修正。

### 14.4 工程/分发/门禁

- 删除死代码 686 行（`business/long_term.py` + `strategies/factors/valuation_ext.py`）及专属测试。
- npm 分发：postinstall 生成 `.dsh/skills`；`package.json` 白名单 debate 依赖的两个 dev 脚本；契约测试改为真实 tarball + 生成逻辑校验（负向可复现）。
- `.gitignore` 补 `macro_history.csv`（两处路径）。
- 门禁：pre-commit 新增 4 个 hook；`sync_ci_precommit.py` 升级为三入口（ci/pre-commit/release）一致性校验；release validate 补齐 11 条漂移门禁；新增 `check_docs_links.py`（INDEX 136 链接）与 `check_doc_numbers.py`（29 条数字声明）。
- `portfolio_web`：token 日志/URL 脱敏 + 4 个安全响应头。
- `docs/INDEX.md` 计数说明更新（136 链接、由脚本常态校验）。

### 14.5 仍未处理（建议第三轮）

1. **data 层**：amount/PE 缺失当 0（KlineBar.amount/Quote PE 语义 + Amihud/regime/hot_rank 消费）；半根 bar 接线 `require_date` 到 screener/backtest 收盘后跑批；`fetch_time` 北京墙上钟与旧 UTC 缓存混用的 8h 偏差（本机无影响，跨主机需迁移/版本号）。
2. **CLI 契约**：`backtest` JSON disclaimer；`screener` 默认输出形状；`announcements/chip/chip_dist` 的"空结果=失败"产品口径需产品确认。
3. **回测**：`_align_pool_dates` 取最早末根的保守策略（可改"多数末根+剔除离群"）；walk-forward 日期轴取最长序列导致数据不足时窗口跳过（需产品确认真实窗口数）；`data/strategy_oos_validation.json` 需重跑以反映新口径。
4. **工程**：覆盖率基线制品；`scripts/config/scoring.yaml` 的 `long_term_weights` 死配置、`data/helpers.py` 中 `long_term.py` 死注释；pre-commit 新 hook 依赖 system `python3`（与既有 pytest-quick 约定一致，DSH/CI 环境需保证 3.11+）；npm 全局安装全链路未在本机验证（postinstall 会调 claude CLI + 联网）。
5. **定位数字单源**：`check_doc_numbers.py` 已把 29 条声明纳入 exact/floor/drift 校验，但 positioning/README 的"实测 3869/3857/247"仍是手写值（drift 内），待下一轮改为由脚本生成或自动回写。

> 第二轮最终验证：`pytest tests/` → **4047 passed / 19 skipped**（第一轮 3949 → +98 项）；12 项门禁（含新增文档链接/数字校验）+ 三层 mypy + black/ruff 全绿；`tests/contracts` 在 node/npm 可用环境 277 + 8 项通过。

---

## 15. 第三轮修复记录（2026-12-01，对应 §14.5 遗留）

用户要求"push 后继续后续任务"：先 rebase 远端 8 个 RSI 提交并 push 前两轮成果（`1fe3ad5`），随后按 §14.5 推进第三轮。

### 15.1 data 缺失语义与收盘穿透

| 项 | 修复 | 取舍/验证 |
| :-- | :-- | :-- |
| K 线 amount 缺失 | `KlineBar.amount_missing` 标记 + 缺失源写 None（序列化 null）；Amihud 缺失返回 None；regime 缺失不出 `turnover`；hot_rank 缺失用 `volume×均价` 估算并披露 | 不用 `Optional[float]`：全仓仍有多处 `bar.amount > 0` 比较且不在本轮范围，None 会 TypeError；保留 0 占位 + 显式标记最稳 |
| 新浪行情估值字段 | PE/PB/市值/换手率空串→None + `is_minimal/is_realtime`，信封置 None 判 degraded | 沿用项目"最小源"既有语义 |
| 收盘后旧盘中日K | ≥15:00 + 交易日 + 缓存 fetch_time<15:00 → 强制重拉一次（120s 原子防抖；失败回退缓存+warning） | 14:30 缓存→15:05 重拉→再读不重拉；盘中/非交易日不触发 |
| 未做 | screener 动量因子未接 `amihud_missing`（`momentum.py` 不在本轮允许清单）；`Quote` 对象内字段仍 0.0（仅信封层置 None） | 列入遗留 |

### 15.2 回测与 CLI

- 尾根对齐改"多数末根 + 剔除离群 + 截断半根"，`_align_pool_dates` 增量披露 `main_end_basis/last_day_distribution/dropped_details`；同质池指标与第二轮逐值一致（测试用基线锁定），异构池窗口不再被停牌票缩短。
- `walk_forward._pool_date_axis` 与引擎主末根对齐，数据不足窗口补 `reason`；边界窗口（axis 恰长 160/161）测试覆盖。
- `backtest -j` 全分支接 `attach_disclaimer`；engine 兼容 amount 缺失（透传 None）。
- **未做**：`data/strategy_oos_validation.json` 未重跑（属产品决策 + 联网长任务；且本轮对齐/amount 口径已变，历史数字需刷新）。建议命令：
  ```bash
  python3 scripts/multi_stock_backtest.py --strategies balanced,ma_volume_momentum --update-validation --pool-type default
  python3 scripts/multi_stock_backtest.py --strategies balanced,ma_volume_momentum --update-validation --pool-type large
  ```

### 15.3 工程/门禁

- CI 两档覆盖率输出 XML 并 `upload-artifact@v4`（`coverage-full` / `coverage-core`，14 天）；`.gitignore` 补 `coverage*.xml`。本机用 `--cov-report=xml` 真实生成并解析验证，GH Actions 上传未真实触发（YAML 结构 + 本地生成替代）。
- `check_doc_numbers.py --fix`：仅回写 drift 类历史实测值（floor/exact 保持人工、幂等）；本轮自动刷新 README 的 passed 数与 positioning 的 collect/测试文件数。
- 删除 `scoring.yaml::long_term_weights` 死配置（对应已删 `business/long_term.py`），helpers docstring 同步。

### 15.4 最终验证（第三轮）

- `pytest tests/` → **4109 passed / 19 skipped**（第二轮 4047 → +62 项；含远端 RSI 新测试）
- 12 项门禁 exit 0（含 `check_docs_links` / `check_doc_numbers --check` / `sync_ci_precommit` 三入口）；三层 mypy（247+23+30 文件）；black（585 文件）/ruff 全绿。
- rebase 远端 `453eb98`（CHANGELOG 自动格式化）后重跑门禁与全量测试通过，再 push。

### 15.5 仍未处理（建议第四轮）

1. `strategies/factors/momentum.py` 接 `amihud_missing`（缺失→不惩罚升级为"显式中性/降级"）；`Quote` 对象内缺失字段语义统一。
2. `require_date` 接线到 screener/backtest 收盘后跑批（本轮只做数据层穿透）。
3. `data/strategy_oos_validation.json` 按新口径重跑（两池）。
4. `screener` 默认裸数组是否改信封（破坏性，需产品决策）；`announcements/chip/chip_dist` "空结果=失败"口径确认。
5. GitHub Actions 覆盖率制品真实上传验证（本机无 Actions）；npm 全局安装全链路验证。
6. 定位数字的日期字段仍手工维护（`--fix` 不写日期）。

---

## 16. 第四轮修复记录（2026-12-01，对应 §15.5 遗留）

### 16.1 因子/对象缺失语义

- `momentum` 因子接 `amihud_missing`：缺失→显式中性并写 `momentum_missing` 标记；真实值才按 1e-7 阈值惩罚，残留占位值在 missing 标记下不误罚（实测中性 32.58 vs 真实低流动性 26.06）。
- `Quote.missing_fields` + `is_missing()`：保留 float 0.0 兼容（全仓仍有大量 `quote.pe > 0` 直接比较，改 Optional 会 TypeError），`to_dict()` 对缺失估值字段输出 None；`_dict_to_quote` 单点判定（键缺席/None/空串/`-`/最小源 0 占位=缺失；非最小源显式 0=真实值）。
- `stock_analysis` 估值/PEG 缺失时省略键、按中性 50，并输出 `data_warnings` + `data_degraded`。新增 22 项测试。
- **遗留**：`screening_service._hard_filter` 对 `total_cap` 缺失仍经 `to_float→0` 走"市值过小"文案；`sector.py`/`hot_rank.py`/`sector_etf_strength.py` 等直接读 `Quote` 属性仍拿 0.0（可用 `is_missing()` 改造，属清单外）。

### 16.2 收盘后跑批 require_date

- 单源判定 `after_close_require_date(scale=240)`：北京时间交易日且 ≥15:00 且日 K → 返回当日；与数据层收盘穿透同口径（`dev.clock.market_now` + `is_trading_day`）。
- 接线：screener 生产 pipeline（`screening_pipeline.py` 两阶段/单阶段）、`ScreeningService.compute_features` 单票、兼容 `_prefetch_kline`、backtest 池化取数（仅 `eval_end_date` 为空的最新一日）；历史回测窗口不传。
- 失败处理：`DataNotReadyError` 重试 1 次（`STOCK_KLINE_REQUIRE_DATE_RETRY_DELAY` 可配）→ 剔除该票 + `data_warnings`/`survivorship_bias_disclosure.after_close_require_date`（enabled/require_date/not_ready_count/not_ready_codes），不用旧 bar 顶替、不崩溃。
- CLI：screener 告警 stderr + `--json-envelope` 顶层 `data_warnings`（空时形状不变）；backtest 告警从 `round_details` 提升到输出顶层，`-j` stdout 仍纯 JSON。新增 21 项时钟/重试/剔除/透传测试。
- **遗留**：重试窗口（1 次/0.5s）对慢源可能偏短；`ScreeningService.screen()` 旧 API 仍返回裸 list（信封化需产品决策）；walk-forward 日期轴 `_pool_date_axis` 未接 `require_date`（窗口轴已按主末根截断，影响可忽略）。

### 16.3 工程/验证

- `check_doc_numbers --fix` 自动维护日期：仅在声明正则命中行、且日期位于最后声明数字之后改写为北京时间当天；exact/floor 与"声明前日期"不动；`--check` 不校验日期（避免跨日误红）。新增 11 项日期测试（模板识别/回写/幂等/跨日注入）。
- npm 安装链路隔离验证：pack→install `--ignore-scripts`→手动 postinstall；无 `claude` 时 `⚠️` 告警 + exit 0 + 12 链接 + dev 入口可执行；tarball 409 文件（无 `.dsh/`、dev 恰好 2 个）。未发现缺陷，补离线契约测试（PATH 仅 node 场景断言降级）。

### 16.4 最终验证（第四轮）

- `pytest tests/` → **4163 passed / 20 skipped**（第三轮 4109 → +54）；12 项门禁 exit 0；三层 mypy（247+23+30）；black（587 文件）/ruff。
- 期间出现 2 处网络型 flake（`chan insufficient-kline` 契约、`screening` 收尾用例），单跑均通过；全量复跑 0 failed。
- 已 rebase 远端 `d4a886f`（CHANGELOG auto）后提交。

### 16.5 仍未处理（建议第五轮）

1. `strategies`/`sector`/`hot_rank` 等直接读 `Quote` 属性的路径改用 `is_missing()`；`screening_service._hard_filter` 的 total_cap 缺失去向文案。
2. `data/strategy_oos_validation.json` 按新口径重跑（两池；联网长任务 + 产品决策）。
3. `screener` 默认裸数组信封化 / 空结果口径（破坏性，需产品确认）。
4. GitHub Actions 覆盖率制品真实上传、npm 全局安装 + 真实 claude CLI 分支验证。
5. `walk-forward` 日期轴接管 `require_date`；数据源 15:00–15:30 未刷新时的重试预算调优。

---

## 17. 第五轮修复记录（2026-12-01，对应 §16.5 遗留）

### 17.1 Quote 缺失语义剩余消费端

- `sector.py` / `hot_rank.py` / `sector_etf_strength.py` 改走 `Quote.is_missing()` 与 `to_dict()`：缺失 PE/换手/市值不再以 0 参与排序/筛选/展示（表格 `-`、JSON `null` + `missing_fields`、热点分中性代理并披露）。
- `_hard_filter`（screening_service）：`total_cap` 缺失时跳过市值硬过滤并写 `data_warnings`，真实小市值仍拒——修复"未知被误报市值过小"。
- **遗留**：`ScreeningService.screen()` 旧 API 仍返回裸 list；`announcements/chip/chip_dist` 的"空结果=失败"产品口径未定。

### 17.2 require_date 重试预算与 walk-forward 收口

- 重试预算：默认 2 次重试、×2 指数退避、单票总等待 ≤10s（env 可配）；批量剔除告警按真实 attempts；引擎告警同步真实重试次数。
- walk-forward 日期轴：复用 `after_close_require_date` 单源判定，最新一日才传 `require_date`，历史窗口不传；未就绪票单次剔除并写 `errors`/`date_axis.after_close_require_date` 披露；轴主末根仍按 `_pool_main_end` 截断。
- **遗留**：轴以"最新一日"为锚（轴取数在 15:00 后会传当日 require_date，但各窗口评估段不传，历史口径不变）；全池轴候选未就绪时回退绝对下标并以 fail-loud 收场（无专门降级文案）。

### 17.3 OOS 数据重算（本轮最大数据变更）

| 策略/池 | 旧（2026-10/11 口径） | 新（2026-12-01 新口径） |
| :-- | :-- | :-- |
| balanced / default | n=210，胜率 21.4%，-18.32% | n=224，胜率 23.1%，**-17.69%** |
| balanced / large | n=55，胜率 35.7%，-6.67% | n=54，胜率 28.6%，**-8.32%** |
| ma_volume / default | n=55（旧"假双池"残留），21.4%，-16.06% | n=224，23.1%，**-27.02%** |
| ma_volume / large | n=50，21.4%，-6.38% | n=54，35.7%，**-11.48%** |

- 四池全部 `in_sample`（状态机计算，未手工改）；池级 `validated_at` + `universe_fingerprint` 齐全（写侧 TTL/指纹实测生效），default 池指纹更新为 `83e73ccb`（large 保持 `600558a3`）。
- 修复 `multi_stock_backtest -j --update-validation` 写侧进度污染 stdout（JSON 模式改 stderr）。
- 同步 `positioning.md` 证据行 / `docs/strategy-validation.md` / `methodology.md`，消除新的文档漂移。
- **遗留**：两池末端日期差一天（default 盘中 11:16 半根 vs large 11-30 收盘；已用统一末根缓解）。严格口径建议**收盘后（≥15:00）两池各重跑一次**，届时 `require_date` 接线生效、末根统一为当日收盘。

### 17.4 最终验证（第五轮）

- `pytest tests/` → **4198 passed / 20 skipped**（第四轮 4163 → +35）；12 项门禁 exit 0；三层 mypy（247+23+30）；black（589 文件）/ruff。
- `check_doc_numbers --fix` 刷新：collect 4214、passed 4198、测试文件 256。
- 已 rebase 远端 `4cfa4e4`（CHANGELOG auto）后提交。

### 17.5 仍未处理（建议第六轮）

1. 收盘后重跑两池 OOS（末根统一为当日收盘，消除 default/large 差一天）；`strategy_oos_validation.json` 末尾换行格式统一。
2. `screener` 默认裸数组信封化 / `announcements/chip/chip_dist` 空结果口径（破坏性，需产品确认）。
3. GitHub Actions 覆盖率制品真实上传验证；npm 全局安装 + 真实 `claude` CLI 分支（需联网/账号环境）。
4. `ScreeningService.screen()` 裸 list 信封化；`_pool_date_axis` 增 `eval_end_date` 配置入口。
5. 两池复现提示：避免与其它重网络任务并行跑（缓存竞争会导致末根对齐剔除离群票）。

---

## 18. 第六轮修复记录（2026-12-01 收盘后，对应 §17.5 遗留）

### 18.1 require_date 收盘穿透缺陷（本轮最重要）

- **现象**（收盘后重跑 OOS 时实测）：`get_kline(require_date=当日)` 在"收盘后盘中日 K 缓存穿透"的 120s 防抖窗口内，因缓存末根日期 == require_date 而**静默返回 14:30 取的半根 bar**；首次 OOS 重跑（15:52）的 ma_volume/default 因此失真 4.3pp（-29.56% → 稳定 -25.22%）。
- **修复**：`data/__init__.py` cache 命中分支——显式 `require_date` 调用**绕过防抖强制重拉**；重拉失败不回退盘中缓存，抛 `DataNotReadyError`（`reason` 字段说明"缓存为当日盘中半根且穿透重拉失败"）由上层重试/剔除；`require_date=None` 调用保持防抖期沿用缓存的既有性能语义。
- **回归**：`tests/unit/test_require_date_debounce_round6.py`（4 项：绕过防抖/普通调用沿用/失败抛错/普通调用回退）。

### 18.2 API 入口（非破坏性）

- `ScreeningService.screen(envelope=False)`：默认裸 list 不变；`envelope=True` → `{rows, data_quality, data_warnings}`，空结果/全失败按 CLI `no_data` 语义；`last_data_warnings` 每次调用重置。
- `WalkForwardConfig.eval_end_date` + `backtest/cli.py --eval-end-date`：日期轴先截断到截止日再投票主末根、窗口前移锚定、追加"截止日→今天"取数深度、轴/引擎均不传 require_date；非法日期 exit 2、未配 walk-forward 时 parser.error。默认 None 行为与第五轮一致（既有 44 项通过）。
- **遗留**：`screen()` 默认信封化仍属产品决策（破坏性）；CLI 未暴露 `--oos-end-date` 别名。

### 18.3 收盘后 OOS 重跑（末根统一）

| 策略/池 | 第五轮（盘中/11-30 混合） | 第六轮（收盘后，末根 2026-12-01） |
| :-- | :-- | :-- |
| balanced / default | -17.69% / 23.1% / 224 | **-9.35% / 35.7% / 224** |
| balanced / large | -8.32% / 28.6% / 54 | **-13.3% / 28.6% / 54** |
| ma_volume / default | -27.02% / 23.1% / 224 | **-25.22% / 28.6% / 224** |
| ma_volume / large | -11.48% / 35.7% / 54 | **-19.29% / 35.7% / 54** |

- 命令：`multi_stock_backtest.py --strategies balanced,ma_volume_momentum --update-validation --pool-type default|large -j`（稳定重跑 default 32s / large 24s；两次独立复跑一致）。
- 四池全部 `in_sample`；两池末根独立校验 224/224、54/54 全为 2026-12-01；`after_close_require_date.enabled=true`；池级 `validated_at`+指纹齐全，状态机未手工改。
- 同步 positioning / strategy-validation / methodology；`check_doc_numbers --fix` 刷新 collect 4235 / passed 4219 / 测试文件 258（全量实测 4218 passed，属网络型用例 ±1 波动）。
- **遗留**：停牌/退市票计入 `not_ready_count`（非 stale 口径）属披露语义小瑕疵；收盘后立即（15:52）跑仍受上游 bar 修订影响，建议 16:00 后再跑并串行。

### 18.4 最终验证（第六轮）

- `pytest tests/` → **4218 passed / 20 skipped**（第五轮 4198 → +20）；12 项门禁 exit 0；三层 mypy（247+23+30）；black（591 文件）/ruff。
- 已 rebase 远端 `7ca2b01`（CHANGELOG auto）后提交。

### 18.5 仍未处理（建议第七轮）

1. `screener` 默认裸数组信封化 / `announcements/chip/chip_dist` 空结果口径（破坏性，需产品确认）。
2. GitHub Actions 覆盖率制品真实上传验证；npm 全局安装 + 真实 `claude` CLI 分支。
3. `ScreeningService.screen()` 默认信封化决策；`walk-forward` 日期轴 `eval_end_date` 的 CLI 别名/文档章节。
4. 停牌/退市票在 `not_ready_count` 中的语义分离（stale vs invalid）；OOS 重跑脚本化（避免手工两次复跑）。
5. 覆盖率趋势制品长期化（当前仅上传 XML，无基线对比）。

---

## 19. 第七轮修复记录（2026-12-01，对应 §18.5 遗留）

### 19.1 OOS 刷新脚本化（§18.5-4）

- 新增 `scripts/dev/oos_refresh.py`：
  - **门禁**：复用 `after_close_require_date(240)` 单源，交易日 ≥15:00 才放行；否则 exit 2 并提示 `--force`（放行时写入"可能受盘中半根/上游修订影响"风险告警）。
  - **串行两池**：按 `--pool-types default,large` 顺序调 `multi_stock_backtest.py --update-validation -j`；逐池校验 stdout 纯 JSON；任一池失败立即停止并报告已完成池。
  - **写后校验**：`data/strategy_oos_validation.json` 的 `validated_at` 必须在本次运行窗口内（ε=300s）、指纹非空、状态合法；用读侧 `evaluate_multi_pool` 复核 `oos_verified` 与池明细一致。
  - **末根抽样**：`--verify-last-bar N`（默认 5，0 关闭）从两池确定性抽样，`get_kline(require_date=当日)` 校验；失败默认报告、`--strict` 才 exit 1。
  - **复跑一致性**：`--reproduce` 对 default 池再跑一次**不带 `--update-validation`**（不写 JSON），前后 SHA256 证明 JSON 未被改写，指标差异超容差只告警；结构失败 exit 1。
  - **输出**：`-j` stdout 纯 JSON、进度 stderr；报告落 `reports/oos_refresh_<ts>.json`（gitignored）。
- `docs/strategy-validation.md` 新增"一键重跑（脚本化）"章节（时段建议 16:00 后、门禁/校验语义、与手工命令关系、失败排查）。
- **遗留**：脚本首跑未真实触发两池（仅 mock + dry-run，避免并行污染 OOS JSON）；首次真实运行需观察 `multi_stock_backtest -j` 纯 JSON 与 15:00–16:00 上游 bar 修订导致的复跑漂移。

### 19.2 not_ready stale / invalid 语义分离（§18.5-4）

- 分类：`actual_date` 为空/非法 → `invalid`；末根距要求日期 **>120 个交易日** → `invalid`；其余 → `stale`（120 交易日 ≈6 个月，对齐沪深交易所长期停牌口径；节假日表未覆盖年份退化为只剔周末，方向偏保守）。
- 共用实现放 `business/screening_service.py`（`classify_not_ready` 等 4 个 helper），screener 与 backtest 同源；引擎披露新增 stale/invalid 计数与代码、阈值字段，旧 `not_ready_count/codes` 保留；告警分段"未刷新 N 只 / 无效或长期停牌 M 只"。
- **遗留**：walk-forward 日期轴的 `after_close_require_date` 仍只有聚合字段（`walk_forward.py` 当轮不在清单内）；极端"源故障返回空 bar"会被归 invalid（可后续用 `details.source` 细分）。

### 19.3 覆盖率趋势基线门禁（§18.5-5）

- `scripts/dev/coverage_check.py` 解析两档 coverage XML 的 line-rate，对比 `data/coverage_baseline.json`（full 59.46% / core 71.29%，来源 CI f58b1e1 实测；**不使用本机 3.15 数字**）；`actual < baseline - 1.0pp` 才失败（-1.00pp 边界仍通过），缺 XML 跳过告警，`--update` 回写并刷新 `recorded_at`/`source`，`-j` 纯 JSON。
- `.github/workflows/ci.yml` 在两档覆盖率 step 之后新增 `coverage_check.py --check`（复用同 job 已生成的 XML）；既有阈值（48/57）与 artifact 上传不变。
- **遗留**：新 step 未镜像到 pre-commit/release 的 `sync_ci_precommit` 登记（当轮允许文件不含配置）；首次真实 CI 若因并行改动净降 >1pp 会红，需评审后 `--update`；缺 XML 时静默 skip 属设计（前序 step 会先红）。

### 19.4 CLI 别名与文档

- `backtest` 增 `--oos-end-date`（与 `--eval-end-date` 同 dest/同校验/同 help），`skills/backtest/SKILL.md` 补历史截止用法；`commands.json` 重生成。

### 19.5 最终验证（第七轮）

- `pytest tests/` → **4297 passed / 20 skipped**（第六轮 4218 → +79）；12 项门禁 exit 0；三层 mypy（249+23+30）；black（597 文件）/ruff。
- `check_doc_numbers --fix` 刷新 collect 4313 / passed 4297 / 测试文件 262。
- 已 rebase 远端 `5d2b086`（CHANGELOG auto）后提交。

### 19.6 仍未处理（建议第八轮）

1. **覆盖率趋势门禁登记到三入口**（pre-commit/release 的 `sync_ci_precommit` 白名单 + hook），否则只有 CI 入口生效。
2. `screener` 默认裸数组信封化 / `announcements/chip/chip_dist` 空结果口径（破坏性，需产品确认）。
3. `ScreeningService.screen()` 默认信封化决策；`walk-forward` 日期轴 `eval_end_date` 在 `strategy-validation.md` 的专门章节（当前仅在 SKILL/帮助中）。
4. **OOS 脚本首跑真实两池**（16:00 后串行）并归档报告；把 `--reproduce` 差异与上游修订窗口写成运维手册。
5. GitHub Actions 真实触发验证（覆盖率制品 + 趋势门禁 step 的真实执行）；npm 全局安装 + 真实 `claude` CLI 分支。
6. `walk-forward` 日期轴 `not_ready` 语义分离；`data/coverage_baseline.json` 随 CI Python 版本升级的刷新流程文档化。

---

## 20. 第八轮修复记录（2026-12-01 夜间执行，2026-12-02 收口）

### 20.1 OOS 刷新脚本真实首跑（§19.6-4）

- **17:30 首跑失败并暴露写侧缺陷**：`multi_stock_backtest --update-validation` 在某策略回测失败（`total_return_pct=None`）时仍按 `float(None or 0)=0` 落盘无效池记录（"胜率 0 / n=227"）。`oos_refresh.py` 检出池失败（exit 1）但子进程已写坏 JSON；当天补齐"运行前快照 + 失败回滚"（SHA256 校验、原子写、文件不存在则删除），并把 rollback 写入 JSON/Markdown 摘要。写侧修复为 `error`/`total_return_pct is None` 跳过落盘。
- **18:06 正式重跑成功**（`oos_refresh.py --verify-last-bar 0 -j`，exit 0，串行两池 123s + 90s，写后校验无违规）：balanced default **-14.58% / 28.6% / n=224**、large **-7.87% / 42.9% / n=52**；ma_volume default **-24.87% / 21.4% / n=224**、large **-18.07% / 42.9% / n=54**；四池 in_sample、池级 `validated_at`+指纹齐全、末根 2026-12-01（`after_close_require_date.enabled=true`）。报告归档 `reports/oos_refresh_20261201_180315.json`。
- **数值稳定性观察（重要）**：同日 16:01 手工重跑与 18:06 脚本重跑差异可达数个 pp（balanced/default -9.35%→-14.58%、large -13.3%→-7.87%），17:30 一次因数据源瞬时状态导致 balanced 回测失败。脚本写后校验能防"半套/过期"落盘，但**不保证跨运行数值一致**；正式刷新应走脚本 + 建议 16:00 后、无并行重网络任务，跨时段比较以同时段重跑为准。已在 `strategy-validation.md` 历史章节记录。
- 同步 `positioning.md` / `strategy-validation.md` / `methodology.md`；`strategy-validation.md` 新增 `--eval-end-date/--oos-end-date`（walk-forward 历史截止）专门章节。

### 20.2 CI-only 门禁登记（§19.6-1）

- `sync_ci_precommit.py` 新增 `CI_ONLY_GATES`（coverage_trend：依赖同 job XML 产物）+ `check_gate_registration()`（CI checks 中带阻断参数的 dev 命令必须登记，否则红）+ 互斥校验（白名单不得同时三入口）。`release.yml` 不补覆盖率趋势 step（无 XML），由白名单豁免；pre-commit 不加 hook（本机 3.15 与 CI 3.11–3.13 line-rate 差可能超 1pp、跑全量覆盖率过慢、无产物时恒 skip）——理由写入配置注释与 developer-guide。
- `developer-guide.md` 增"覆盖率趋势门禁与基线刷新"：两档 XML 链路、artifact、`coverage_check.py --check`、`--update` 刷新流程（必须用 CI artifact 数字，不用本机）、如何新增门禁（三入口默认，CI-only 需白名单+理由）。门禁清单 12 → 13。
- 新增 10 项测试（合法 CI-only/缺失/误入 release/误入 pre-commit/冲突/未登记拦截等）。

### 20.3 walk-forward 日期轴与 CLI 契约（§19.6-6 + 回归）

- `walk_forward._build_pool_date_axis` 的 not_ready 复用 screening 单源分类：披露新增 stale/invalid 计数与代码、告警分段，旧聚合字段保留；新增 2 项测试。
- **screener 宏观 RED 暂停的 JSON 契约**：`-j` 下 halted 输出裸 `[]` + exit 0 属 P1-21 漏网分支（回归测试在宏观 RED 时暴露）；现输出 `halted_by_risk` JSON error + exit 2；文本模式不变。更新聚合契约测试错误码集合并新增 halted 回归。

### 20.4 最终验证（第八轮）

- 全量 `pytest tests/` → **4318 passed / 21 skipped**（第七轮 4297 → +21；期间修复 1 项 screener halted 契约回归）。
- 12 项门禁 exit 0（含 `sync_ci_precommit` 新校验）；三层 mypy（249+23+30）；black（597 文件）/ruff。
- 文档数字刷新：collect 4335、passed 4318、测试文件 263、日期 2026-12-02。
- 已 rebase 远端最新（CHANGELOG auto）后 push。

### 20.5 仍未处理（建议第九轮）

1. **OOS 数值稳定性**：跨运行/跨时段差异需进一步收敛（数据快照固定、缓存预热、`--reproduce` 纳入正式刷新门禁、必要时按"同时段复跑一致"作为接受条件）。
2. `screener` 默认裸数组信封化 / `announcements/chip/chip_dist` 空结果口径（破坏性，需产品确认）。
3. GH Actions 真实触发验证（覆盖率制品 + 趋势门禁 + release validate）；npm 全局安装 + 真实 `claude` CLI 分支。
4. `ScreeningService.screen()` 默认信封化决策；`walk-forward` 日期轴 `eval_end_date` 在文档中的索引入口（已加章节，可补 INDEX 链接）。
5. 网络型 CLI 契约测试的稳定性：本轮多次因数据源限流/宏观 RED 状态出现单点失败（单跑均通过），建议加环境标记或重试策略，避免全量门禁受外部数据状态影响。

---

## 21. 第九轮修复记录（2026-12-02，对应 §20.5 遗留）

### 21.1 OOS 数值稳定性（最高优先）

- **背景**：第八轮发现同日 16:01 手工重跑与 18:06 脚本重跑 OOS 数值差异可达数 pp、17:30 一次因数据源瞬时状态失败；根因怀疑"缓存混有不同取数时刻/不同源的 K 线"。
- **修复**（`scripts/dev/oos_refresh.py`）：
  - `--warmup`：正式跑池前对池内代码（跨池去重，default 227 + large 55 → 245）做同参数预热（`get_kline(240, datalen=130, require_date=当日)`；datalen 与引擎 `MIN_HISTORY+total_days+10` 同口径，有测试锁定），统计末根分布/失败分类，失败只告警。
  - `--strict-reproduce`：复跑指标差 > 容差 → exit 1（fail-closed）；报告 `ok/structural_ok/within_tolerance` 三者语义分离。
  - `--official`：`--warmup --reproduce --strict-reproduce --verify-last-bar 5` 预设；与 `--no-*` 冲突、盘中无 `--force` 均 exit 2（避免误用）。
  - `--snapshot-sample N`（默认 10）：成功跑完后每池抽样计算 `snapshot_fingerprint`（确定性等距 + SHA1），报告与上一份报告对比，快照不同则告警"跨运行数值差异需同时段复跑确认"。
  - 新增 33 项测试（warmup 传参/统计/失败告警；strict 超差；official 冲突与 dry-run；指纹确定性/数据变化/上一份对比；报告字段）。
- **未做**：本轮为盘中（09:33–10:00），**未执行真实 `--official` 刷新**（门禁禁止 + 盘中 bar 未收线）。收盘后（16:00+、串行、无并行重网络任务）执行：`scripts/dev/oos_refresh.py --official -j`，人工核验 `warmup.failed/not_ready=0`、`reproduce.within_tolerance=true`、`snapshot_fingerprint` 与上一次对比，再决定是否更新文档数字。
- 文档：`docs/strategy-validation.md` 更新"一键重跑"章节（official 用法、warmup/strict/指纹语义、失败排查、历史记录 2026-12-02 盘中未刷新）。

### 21.2 网络型 CLI 契约测试环境容错

- 新增 `tests/helpers/cli_retry.py`：保守 predicate（非成功 + stderr 环境关键词 + stdout 非合法 error JSON 才重试），默认 2 次/1s；契约性失败、`TimeoutExpired` 不重试；`CliRetryResult` 带 attempts/retry_note/json()。
- 接入 12 个数据源依赖用例（backtest/factor_ic/multi_stock/quote/kline/finance/block_trade/cb/benchmark 等），结构性用例（screener halted、announcements/chip/industry_beta、argparse、离线断言）保持一次性。
- 新增 27 项 helper 测试；`tests/FRAMEWORK.md` 增环境容错策略章节（分层、predicate 规则、绝不重试项、CI/本地差异、排查顺序）。
- **遗留**：2 次/1s 短重试无法穿越分钟级限流（东财 5 分钟退避）；仍可能退化为"失败分支纯 JSON 断言 + skip"；结构性用例在限流下仍会红（应修 CLI 健壮性而非加重试）。

### 21.3 机器契约决策备忘

- `docs/api-reference.md` 新增"待确认的机器契约决策（2026-12-02）"：
  - D1 `screener -j` 默认形状：A 现状裸数组 / B 默认信封 / **C 契约版本参数（建议）**；
  - D2 `announcements/chip/chip_dist` 空结果语义：A 现状（空=错误）/ **B 按标的有效性区分 + `data_quality`（建议）** / C `--allow-empty`；
  - D3 `ScreeningService.screen()` 默认形状：建议保持裸 list（无生产调用方）。
- 当前**三项均保持现状**，明确"产品确认后再改默认行为"，未在未确认情况下改契约。

### 21.4 最终验证（第九轮）

- `pytest tests/` → **4378 passed / 21 skipped**（第八轮 4318 → +60）。
- 12 项门禁 exit 0；三层 mypy（249+23+30）；black（600 文件）/ruff。
- 文档数字：collect 4395、passed 4378、测试文件 264、日期 2026-12-02。
- 已 rebase 远端最新（CHANGELOG auto）后 push。

### 21.5 仍未处理（建议第十轮）

1. **收盘后执行 `--official` 真实刷新**（本轮盘中未跑）：核验 warmup/复跑/快照指纹，决定是否更新 OOS 数字与文档；
2. 依产品确认实施 D1/D2/D3 契约决策（含 breaking 标注与 SKILL/文档同步）；
3. GH Actions 真实触发验证（覆盖率制品/趋势门禁/release validate）；npm 全局安装 + 真实 `claude` CLI 分支；
4. 网络型用例进一步收敛（限流分钟级退避、结构性用例健壮性）；
5. `walk-forward` 日期轴 `eval_end_date` 在 INDEX/文档中的入口索引（当前仅在 strategy-validation 章节）。
