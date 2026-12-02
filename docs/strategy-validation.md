# 策略验证方法论

本文档定义 stock-analyzer-skill 项目策略胜率与回测结果的**验证等级**、**升级条件**与**重新校准时机**。CLAIM 与证据分离是项目长期未明示的承诺问题（ma_volume_momentum 71.4% 胜率一度被当作对外 CLAIM，但实际上是 5 只股票样本内拟合；CLAUDE.md 与 `scripts/strategies/registry.py:STRATEGY_VALIDATION` 均已标注警告），本文确立分层验证体系。

> 数据字段映射类（旧 `docs/archive/designs/methodology.md`）已归档——v2.0.0 重构后字段定义不再适用，本文件专注验证逻辑。

## 验证等级（status 状态机）

`scripts/strategies/registry.py` 的 `STRATEGY_VALIDATION` 定义三类状态：

| 状态 | 含义 | 适用场景 |
| --- | --- | --- |
| `in_sample` | 仅在样本内拟合过，未做外样本验证 | 默认状态——立场默认怀疑 |
| `oos_verified` | 已通过 `multi_stock_backtest.py` 外样本验证 | 满足升级阈值（见下） |
| `unknown` | 未在 registry 注册的策略 | `get_validation()` 返回占位 |

### 升级阈值（`scripts/strategies/oos_validation.py:evaluate_oos`）

```python
n_stocks >= 30            # 股票池至少 30 只
win_rate_pct >= 50.0      # 胜率至少 ≥ 50%
total_return_pct > 0      # 累计收益为正
```

三条**同时满足**才能从 `in_sample` 升级到 `oos_verified`。任一条不满足即保持 `in_sample`，note 点名未达标池并保留"保持 in_sample"提示。

> **阈值只解决统计门槛，不解决独立性**。`evaluate_multi_pool()` 在 v1.31 起还会校验各池的 `universe_fingerprint`：两池若完全同码或高度重合（Jaccard ≥ 0.8 / 短哈希近似相同），即使各自指标达标也强制 `in_sample`——防止"同一批股票换 `pool_type` 跑两次"冒充双池验证。

### 双池联合判定（v1.21.1）

> ⚠️ **单池 OOS 结论受池构成影响极大，禁止单池升级**。实测（2026-08-26 复盘）：
> 同一批策略在 55 只跨板块大票池 walk-forward OOS 全部为正（+25.7%~+29.2%），
> 在 210 只 sector 池上全部为负（-31.7%~-44.5%）。选一个"对自己有利的池"
> 即可刷出 oos_verified，单池验证无统计意义。
>
> 最新实测（`data/strategy_oos_validation.json`；两策略均于 **2026-12-02 16:39 收盘后**经 `scripts/dev/oos_refresh.py --official` 完整校验（K 线预热 + 财务预热 + 串行两池 + 写后校验 + 末根抽样 + 严格复跑）重跑，两池末根统一为 2026-12-02 收盘 bar，复跑指标 delta 全 0，快照指纹 `3e01e55a1196765e`；`require_date` 披露见引擎 `survivorship_bias_disclosure.after_close_require_date`）：
>
> | 策略 | large 池 | default 池 | 状态 |
> | --- | --- | --- | --- |
> | balanced | -11.68% / 胜率 42.9% / 54 只 | -11.83% / 胜率 42.9% / 224 只 | in_sample |
> | ma_volume_momentum | -14.37% / 胜率 28.6% / 54 只 | -22.59% / 胜率 35.7% / 224 只 | in_sample |
>
> 其余 4 个策略（quality_value / growth_momentum / defensive / turning_point）在 JSON 中
> 无 OOS 记录，回落到 registry 默认 `in_sample`。
> **结论：6 个策略当前全部保持 `in_sample`，且已有外样本结果均为负**——与"立场默认
> 怀疑"一致。这些数字是历史回测的样本统计量，不是收益承诺，也不构成买卖依据。

`scripts/strategies/oos_validation.py:evaluate_multi_pool` 要求**至少 2 个池**
且**每个池**都满足 `evaluate_oos` 阈值才返回 `oos_verified`（v1.23.1 起：单池
一律 in_sample，杜绝"只跑一个对自己有利的池"刷验证），任一池不达标即整体
`in_sample`，note 点名未达标池。

```bash
# 每个池分别跑一次，结果按 pool_type 累积到 JSON 的 pools 嵌套结构
python3 scripts/multi_stock_backtest.py --update-validation --pool-type default   # 全量 sector 池
python3 scripts/multi_stock_backtest.py --update-validation --pool-type large     # 跨板块大票池
# 多池联合判定为默认行为（v1.23.1 起，无需 --require-all-pools）：
# JSON 中已记录的全部池达标才升级 oos_verified，任一池未达标保持 in_sample
```

JSON 结构（以下为 `balanced` 当前真实记录的节选，**不是"已验证"示例**）：

```json
{"balanced": {
    "validation_status": "in_sample",
    "validation_note": "双池 OOS 验证未全部达标（未达标池：default, large），保持 in_sample",
    "pools": {
        "default": {"win_rate_pct": 42.9, "n_stocks": 224, "total_return_pct": -11.83, "universe_fingerprint": "83e73ccb"},
        "large":   {"win_rate_pct": 42.9, "n_stocks": 54,  "total_return_pct": -11.68, "universe_fingerprint": "600558a3"}
    }
}}
```

### 默认值与运行时覆盖

```
registry.STRATEGY_VALIDATION（git tracked）
    ↓ get_validation() 函数内合并
data/strategy_oos_validation.json（git tracked；2026-12-01 按当前回测口径重跑，此前文档误称 git ignored）
```

- 删 JSON 文件 → 所有策略回落到 `in_sample`（因文件被 git 跟踪，正确做法是 `git rm data/strategy_oos_validation.json`，提交后即回落）
- 不写 JSON → `get_validation()` 永远返回 registry 默认值
- 升级 = 多池联合判定默认路径（v1.23.1 起）：`multi_stock_backtest.py --update-validation` 单池只记录，**≥2 个池、宇宙指纹独立且全部达标**才升级 oos_verified

> **证据口径（投资专家视角）**：`in_sample` 不是"暂时没跑"的同义词，而是"仅在样本内拟合、
> 未能证明可外推"的结论。回测胜率与收益受池构成、区间选择、幸存者偏差和参数过拟合影响；
> 本项目用双池联合判定、宇宙指纹、最小样本数把闸门写进代码，但代码闸门只能降低自欺风险，
> 不能把历史回测变成未来收益承诺。消费方看到 `_validation_status != "oos_verified"` 时，
> 必须把数字当**诊断信息**而非**选股依据**。

## 重新校准时机

策略权重与因子阈值会随市场环境漂移。下列情况**必须**重跑 `--update-validation`：

| 触发 | 必要性 | 操作 |
| --- | --- | --- |
| 新策略注册到 registry | 必须 | 首次跑 `multi_stock_backtest --update-validation --pool-type default` + `--pool-type large` 建立双池基线 |
| 市场环境切换（牛市→熊市 / 震荡→趋势） | 建议 | 每季度跑一次，看 OOS 胜率是否跌破阈值 |
| 因子权重调整（改 scoring.yaml） | 必须 | 权重变了，验证结果必变 |
| 单一 fetcher 数据源失效但未触发全局回退 | 建议 | 数据质量变化可能让历史 OOS 数字失真 |
| 距上次校准 ≥ 90 日 | 建议 | 季度复盘节奏 |

## 自校准链最小池（v1.21.1）

`scripts/strategy_performance.py record` 强制 **MIN_POOL_SIZE = 30**：股票池小于
30 只直接拒绝记录（CLI 报错），不再产生小池记录。

> 背景：472 条自校准记录中 470 条是 ≤3 只小池的**失败记录**（`strategies.*.error = "回测失败，无有效数据"`，无任何指标），仅 2 条有效基线（2026-06-27 pool_size=126、2026-08-27 pool_size=30）。小池回测无区分度，自校准链从未真正工作。

## CLAIM 与证据分离

**规则**：README / CHANGELOG / SKILL.md 顶部 banner 等"对外宣传位置"只能写以下三类内容：

1. **机制类声明**："支持 6 策略 × 9 因子 × 37 个 fetcher 类（11 数据域）"——可观察可验证，与 `docs/product-architecture.md` 口径一致
2. **OOS 数字**：当且仅当 `validation_status == oos_verified` 时才允许写胜率/收益数字；当前 6 个策略全部 `in_sample`，故对外不得引用任何策略胜率/收益
3. **结构类声明**："8 位活跃专家圆桌（5 长 + 3 短）"——结构性事实；说"16 份专家人设"时必须同时注明"8 active + 8 legacy 合并底料"，**不得**说成"16 人圆桌/16 位活跃专家投票"（已合并底料来源链路见 [experts/ARCHITECTURE.md](../experts/ARCHITECTURE.md)）

**禁止**：

- ❌ 写"71.4% 胜率"等 in_sample 数字（71.4%/+6.39% 是 5 只股票样本内拟合，仅允许带 ⚠️ 样本内披露出现；README 从未写过此数字，相关去营销见 commit `57844b2`）
- ❌ 写"3 分钟拿到 5 层分析"等 SLA 时长（CLAIM 已修复，见 commit `57844b2`；该 commit 仅移除 README "3 分钟"/"16 专家"营销文案，与 71.4% 无直接关系）
- ❌ 写"16 人专家圆桌"/"16 位活跃专家投票"——16 是含 8 legacy 的**人设总数**，不是参与投票的人数（投票基数恒为 8）。允许的表述是"16 份人设（8 active + 8 legacy 合并底料）"，这也是 README 现行口径；`tests/unit/test_positioning_consistency.py::test_architecture_does_not_claim_sixteen_active` 锁住该约束。

## 校验链路

```
scripts/multi_stock_backtest.py --update-validation
    ↓ 写
data/strategy_oos_validation.json
    ↓ 读
scripts/strategies/registry.py:get_validation()
    ↓ 透传
screener / backtest JSON 输出 _validation_status / _validation_note
    ↓ 消费方
LLM caller / 用户 → 看到 in_sample 警告
```

消费方只需读 JSON 输出的 `_validation_status` 字段，**不要**只看顶部数字就下结论。

## 运行入口

### 第一次跑：建立 OOS 基线

```bash
# 1. 分别跑两个独立股票池（单池只记录、一律保持 in_sample；≥2 池且全部达标才可能升级）
#    首次需联网拉 K 线；缓存后离线可用
python3 scripts/multi_stock_backtest.py --update-validation --pool-type default
python3 scripts/multi_stock_backtest.py --update-validation --pool-type large

# 2. 查看各策略当前的验证状态（按仓库现状应全部为 in_sample）
python3 -c "
import sys; sys.path.insert(0, 'scripts')
from strategies import get_validation
for s in ['balanced', 'quality_value', 'growth_momentum', 'defensive', 'turning_point', 'ma_volume_momentum']:
    v = get_validation(s)
    print(f'  {s}: {v[\"validation_status\"]} ({v[\"validation_note\"][:50]})')"
```

### 季度复盘：重新跑升级

```bash
python3 scripts/multi_stock_backtest.py --update-validation --pool-type default  # 覆盖 default 池记录
python3 scripts/multi_stock_backtest.py --update-validation --pool-type large    # 覆盖 large 池记录
git diff data/strategy_oos_validation.json                    # 复盘胜率漂移
```

### 单策略查验证状态

```python
from strategies import get_validation
print(get_validation("balanced"))
# {'validation_status': 'in_sample',
#  'validation_note': '双池 OOS 验证未全部达标（未达标池：default, large），保持 in_sample',
#  'win_rate_pct': 42.9, 'n_stocks': 54, 'validated_at': '2026-12-02T16:39:17', ...}
```

### 回滚：清除 OOS 覆盖

```bash
# JSON 是 git tracked 文件；用 git rm 让删除本身可审计，单纯 rm 会在工作区留下未跟踪删除
git rm data/strategy_oos_validation.json && git commit -m "docs: 清除策略 OOS 覆盖，回落 in_sample"
```

### 一键重跑（脚本化，2026-12-01 第七轮新增；2026-12-02 第九轮补稳定性证据）

手工命令（上节）容易踩三个坑：收盘后立即跑拿到上游修订中的半根 bar、两个池被并行任务抢缓存、写完 JSON 没人校验池级时间戳/指纹是否真刷新。`scripts/dev/oos_refresh.py` 把「门禁 → 预热 → 串行两池 → 写后校验 → 末根抽样 → 复跑一致性 → 快照指纹」做成一条可复核命令（dev 工具，不进 `commands.json`）。

**适用时段**：北京时间**交易日 ≥ 15:00，建议 16:00 后**（等上游收盘 bar 修订稳定；15:00–16:00 之间跑仍可能拿到修订前数据）。**盘中（如 09:33）不可用**：默认门禁直接 exit 2，且盘中 bar 未收线、预热/快照会取到半根数据；**历史窗口不适用**：本脚本只认「最新一日」口径（`--eval-end-date` 等历史截止回放见下节，不得用于刷新 OOS JSON）。盘中只允许 `--dry-run` 预览计划；确需演练时 `--official --dry-run --force` 仅用于预览（不会真实跑池）。

```bash
python3 scripts/dev/oos_refresh.py --official --dry-run -j   # 收盘前预览 official 计划（含预热/复跑/快照）
python3 scripts/dev/oos_refresh.py --official                # 推荐正式刷新（收盘后 16:00+，串行，无并行重网络任务）
python3 scripts/dev/oos_refresh.py -j                        # 手工等价：串行两池 + 写后校验 + 末根抽样 + 快照指纹
python3 scripts/dev/oos_refresh.py --warmup --reproduce      # 只加预热 + 复跑（非严格）
python3 scripts/dev/oos_refresh.py --reproduce --strict-reproduce  # 复跑超容差即失败
python3 scripts/dev/oos_refresh.py --force                   # 应急绕过门禁（摘要标注风险）
```

**`--official` 预设与其覆盖规则（第九轮，第十轮补财务预热）**：`--official` 等价于 `--warmup --warmup-finance --reproduce --strict-reproduce --verify-last-bar 5`，其余参数仍可覆盖（如 `--snapshot-sample 20`、`--reproduce-pool large`）。与显式关闭参数 `--no-warmup` / `--no-warmup-finance` / `--no-reproduce` / `--no-strict-reproduce` 冲突时 argparse 明确报错（不静默覆盖）；`--force` 仅允许与 `--official --dry-run` 同用——正式刷新必须过收盘后门禁。

**门禁与校验语义**：

- 门禁**单源复用** `business.screening_service.after_close_require_date(240)`（与 screener / backtest 引擎同一口径）：只有交易日且 ≥15:00 才放行；`--force` 放行但在摘要标注"可能受盘中半根 bar / 上游 bar 修订影响"。
- 串行执行 `multi_stock_backtest.py --strategies ... --update-validation --pool-type <p> -j`；stdout 必须能 `json.loads`，任一池失败（exit code 非 0 / 非纯 JSON / 策略指标缺失）**立即停止**，不继续写第二个池。
- 写后校验读 `data/strategy_oos_validation.json`：每个策略×池的 `validated_at` 必须落在本次运行窗口内（±`--window-epsilon-sec`，默认 300s）、`universe_fingerprint` 非空、`validation_status` 仅 `in_sample`/`oos_verified`，并用读侧同一状态机 `evaluate_multi_pool` 复核"`oos_verified` 必须由两池明细支撑"。违规 exit 1 并逐条列出。
- 末根抽样 `--verify-last-bar N`（默认 5，0 关闭）：两池各抽 N 只代码，`get_kline(code, 240, 5, require_date=当日)` 校验末根 = 当日；不匹配默认只报告，`--strict` 才 exit 1。取不到池代码时跳过并在摘要说明。
- 复跑一致性 `--reproduce`：对 `--reproduce-pool`（默认 default）再跑一次**不带 `--update-validation`** 的回测（不写 JSON，因而无需备份/恢复），对比每策略收益/胜率；差异超过 `--tolerance-pp`（默认 0.5pp）**只警告**。复跑前后对 JSON 做 SHA256 对比，若被意外改写则判失败。
- 严格复跑 `--strict-reproduce`：在 `--reproduce` 基础上把"超容差"升级为失败（exit 1）；报告 `reproduce.ok` 收紧为"结构成功且（非严格模式或全部在容差内）"，并用 `structural_ok`（结构是否成功）与 `within_tolerance`（数值是否在容差内）区分两种语义——单用 `--reproduce` 时超差 `ok` 仍为 true，只有 `--strict-reproduce` 才 `ok=false`。
- 输出：默认 Markdown 摘要；`-j` 时 stdout 只有纯 JSON；报告始终落盘 `reports/oos_refresh_<timestamp>.json`（`reports/` gitignored）。`--report-dir` / `--timeout-sec` 可按需覆盖。

**稳定性证据（第九轮新增，针对第八轮"同日两次重跑差数 pp"问题）**：

| 能力 | 参数（默认） | 作用 | 报告字段 |
| --- | --- | --- | --- |
| K 线预热 | `--warmup`（关闭；`--official` 开启） | 正式跑池前对所选池**全部代码**（跨池按代码去重）做与回测同参数日 K 取数（`get_kline(code, 240, datalen)`，`datalen = MIN_HISTORY(60) + total_days(60) + 10 = 130`；收盘后门禁通过时传 `require_date=当日` 强制收线），复用项目 `parallel_fetch_dict` 受限并发。目的：让同一批代码在正式回测前处于同一取数时刻/同一收线状态，降低"缓存混有不同取数时刻 bar"导致的跨运行方差。 | `warmup`：`requested/ok/not_ready/failed`、`duration_sec`、`last_day_distribution`、`problems` |
| 财务预热 | `--warmup-finance`（关闭；`--official` 开启） | 与 K 线预热并列、在其后执行：对同一批池代码调用**与引擎完全同参**的 `get_finance(normalize_finance_code(code))`（periods 默认 4，与 `backtest/engine.py::_fetch_finance` 一致，缓存键含 periods），统计 `ok/degraded/failed`。根因（2026-12-02 实测）：`balanced` 因子含估值/质量，财务数据**冷缓存**时部分取数失败→中性化、热缓存时真实值，导致同一池两次回测排序不同（首跑 -5.32%/50.0% vs 复跑 -12.99%/42.9%）；只预热 K 线不足以消除。 | `warmup.finance`：`requested/ok/degraded/failed`、`duration_sec`、`problems`、`phase=after_kline_before_pools` |
| 严格复跑 | `--strict-reproduce`（关闭；`--official` 开启） | 复跑指标差异 > `--tolerance-pp` 即 exit 1；接受条件 = 结构成功（无 error / JSON 未被改写）**且**全部指标在容差内。 | `reproduce.strict/ok/structural_ok/within_tolerance/diffs` |
| 数据快照指纹 | `--snapshot-sample N`（默认 10；0 关闭） | 成功跑完后每池用 `sample_codes` 等距抽样 N 只（跨池按代码去重，顺序确定、无随机种子），取末根 `(code, last_day, close, source, adjust)` 排序后 SHA1 前 16 位。用于跨运行判断"两次回测看到的数据快照是否同一份"。 | 顶层 `snapshot_fingerprint` + `snapshot`（逐样本明细、`complete`、`previous` 对比） |

预热失败/末根分布不一致/快照抽样失败都**不阻断**（仅写入 `warnings` 与报告字段）；`--official` 下若预热仍有 not_ready/failed，说明数据源尚未稳定，应隔时段重跑而不是直接采用数字。快照指纹与 `--report-dir` 中**上一份报告**对比：不同则 warning「数据快照与上次刷新不同，跨运行数值差异需同时段复跑确认」；比较前提是同一 `--snapshot-sample`/同一池配置，否则样本集合变化本身就会让指纹不同。

**与手工命令的关系**：脚本内部就是上节两条手工命令的串行封装 + 校验层，走同一 `multi_stock_backtest.py` 入口、同一 `--update-validation` 写侧，产出的 JSON 结构与手工跑一致。手工命令仍可用于单池补跑/排查，但**正式升级/复盘请走脚本**，否则又会回到"两次复跑靠人肉对账、写后无人校验"的老路。

**失败排查**：

| 现象 | 常见原因 | 处理 |
| --- | --- | --- |
| exit 2 + "盘中/非交易日" | 未到 15:00 或非交易日 | 16:00 后再跑；应急可 `--force`（结果会标注风险） |
| exit 1 + 池失败 | 上游取数失败 / K 线不足 / stdout 非纯 JSON | 看报告 `runs[].error`；先手工跑该池命令复现，必要时清缓存重试 |
| exit 1 + 写后校验违规 | JSON 未刷新 / 指纹为空 / 旧池时间戳 | 确认上一轮写侧是否成功；重跑脚本，**不要手改 JSON 凑状态** |
| exit 1 + `--strict-reproduce` 超差 | 上游 bar 修订 / 缓存口径不一致 / 数据未稳定 | 看报告 `reproduce.diffs`；`--official` 重跑（含预热）或隔日再跑，不要放宽 tolerance 凑通过 |
| 末根抽样不匹配 | 收盘 bar 未就绪 / 停牌票 | 16:00 后重试；停牌/退市票不匹配属正常，勿据此改状态 |
| 复跑超容差 | 上游 bar 修订 / 缓存口径不一致 | 看报告 `diffs`；差异大说明数据未稳定，隔日重跑 |
| 预热有 `not_ready/failed` | 数据源未刷新到收盘 / 单票停牌 | 预热失败不阻断但会 warning；看 `warmup.problems`，隔时段重跑 |
| 快照指纹与上次不同 | 跨运行数据快照不同（新收盘/上游修订/取数时刻不同） | 看 `snapshot.previous`；同一时段复跑确认，别把跨时段差异当策略漂移 |
| 池失败 + `stdout 不是纯 JSON（首行 login success!）` | baostock 包在 login/logout 时 print 到 stdout（某次取数回落到 baostock 触发） | 已在 `fetchers/kline/baostock_kline.py` 把 login/logout 打印重定向到 stderr 并加回归测试；重跑即可 |
| 财务预热 `degraded/failed` 较多 | 财务源限流/降级（eastmoney/akshare），不代表数据正确或新鲜 | 看 `warmup.finance.problems`；预热只降低跨运行漂移概率，不替代复跑断言 |


### walk-forward 历史截止（`--eval-end-date` / `--oos-end-date`）

`/backtest --walk-forward` 默认锚定"最新一日"（日期轴主末根=最近可用交易日，收盘后会要求当日收盘 bar）。回放某个**历史时点**的 walk-forward 结论时，用 `--eval-end-date`（同义别名 `--oos-end-date`，同 dest/同校验）：

```bash
# 截止到 2026-11-27 的 walk-forward（日期轴与评估窗口都不越过该日）
python3 scripts/backtest.py --codes sh600519 --walk-forward -j --n-windows 3 --eval-end-date 2026-11-27
```

语义要点：

| 维度 | 默认（None=最新一日） | 显式 `--eval-end-date` |
| :-- | :-- | :-- |
| 日期轴主末根 | 最近可用交易日（收盘后=当日） | **≤ 截止日**（先截断再投票主末根） |
| 窗口布局 | 从历史起点向后锚定 | 从截止日向前锚定，最后一个 OOS 窗口末端=截止日 |
| `require_date` | 交易日 ≥15:00 时要求当日收盘 bar | **不要求**当日 bar（历史截止，`date_axis.after_close_require_date.enabled=false`） |
| 取数深度 | `MIN_HISTORY + max_total_days + 10` | 追加"截止日→今天"的日历日数，保证截止日前历史足够 |

JSON 观测：`config.eval_end_date`、`date_axis.eval_end_date`、`date_axis.main_end`、`date_axis.after_close_require_date`。非法日期 `exit 2`；未配 `--walk-forward` 时传该参数也 `exit 2`（不静默忽略）。

常见用途：复现旧报告/回归某次审查结论时固定历史截止，避免"最新一日变化导致同一命令结论漂移"；但**不要**用历史截止的结果去更新 `data/strategy_oos_validation.json`（OOS 刷新只认最新一日口径，见上节脚本门禁）。

## 关联文档

- `scripts/strategies/registry.py:STRATEGY_VALIDATION` — 默认值（in_sample）
- `scripts/strategies/oos_validation.py` — 状态机 + JSON 读写
- `scripts/multi_stock_backtest.py` — 外样本回测入口
- `experts/ARCHITECTURE.md` — 专家投票的 5 长 + 3 短结构（与策略验证正交）
- `CONTRIBUTING.md §4.1` — CHANGELOG 粒度规则（CLAIM 修订走 CHANGELOG）

## 历史

- 2026-12-02（09:33，盘中）：**本轮不执行真实 OOS 刷新**。第九轮只落地代码/测试/文档与 `--dry-run` 验证：新增 `--warmup`（同参数 K 线预热）、`--strict-reproduce`（超差 exit 1）、`--official`（正式刷新预设）与 `snapshot_fingerprint`（数据快照指纹）。**待办**：收盘后（16:00+、串行、无并行重网络任务）按 `python3 scripts/dev/oos_refresh.py --official` 执行，并将报告的 `warmup` 统计、`reproduce.within_tolerance`、`snapshot_fingerprint` 与上一份报告对比结果作为"本次刷新可复现"的证据；盘中 09:33 的 dry-run 只用于确认计划（`--force` 仅预览，不产生 OOS 数字）
- 2026-12-02（16:39）：财务预热落地后再次 `--official` 全流程验收通过（exit 0）：K 线预热 241/245（4 只为长期停牌/无效票）、财务预热 245/245（0 降级 0 失败，热缓存 0.04s）、两池 131.8s/99.1s、写后校验通过、末根抽样 10/10、严格复跑 delta 全 0、快照指纹 `3e01e55a1196765e` 与此前一致（同数据快照）；四组指标与 16:18 完全一致，`validated_at` 刷新为 16:39:17。另修复期间暴露的 baostock login/logout 打印污染 stdout（导致一次池执行 JSON 解析失败，已重定向到 stderr + 回归测试）
- 2026-12-02（16:18）：`oos_refresh.py --official` 首次真实刷新即触发严格复跑门禁——第一次（16:02，仅 K 线预热）default 池 balanced 首跑 -5.32%/50.0% vs 复跑 -12.99%/42.9%（差 7.67pp）→ exit 1 并回滚；第二次（16:15，同一缓存已热）K 线预热 75.5s、全部策略复跑 delta 0.0pp、末根抽样 10/10、快照指纹 `3e01e55a1196765e`，验收通过。据此确认 `balanced` 不稳定来自财务数据（`get_finance`）冷/热缓存不对称，第十轮已把财务预热纳入官方模式。两池四组：balanced -11.83%/-11.68%（42.9%/42.9%，n=224/54）、ma_volume -22.59%/-14.37%（35.7%/28.6%，n=224/54），仍全部 `in_sample`
- 2026-12-01（18:06）：用 `scripts/dev/oos_refresh.py` 正式重跑双池（串行/写后校验/失败回滚均通过，exit 0，总耗时 213s），两池末根统一为 2026-12-01 收盘 bar，更新 OOS 数字、池级 `validated_at` 与指纹。备注：同日 16:01 手工重跑与 18:06 脚本重跑的数值差异可达数个 pp（如 balanced/default -9.35%→-14.58%），17:30 一次重跑还因数据源瞬时状态导致 balanced 回测失败（脚本已回滚 JSON，未落脏数据）——说明 OOS 指标对数据源/缓存状态敏感，正式刷新应走脚本并在 16:00 后、无并行重网络任务时段执行；跨时段比较需以同一时段重跑为准
- 2026-12-01：首轮收盘后（16:01）手工重跑，两池末根统一为 2026-12-01 收盘 bar（`after_close_require_date.enabled=true`）；更早首跑（15:52）受收盘后盘中缓存复用缺陷影响（`require_date` 调用方在防抖窗口内拿到半根 bar，该缺陷已由并行工作流修复并加回归测试）
- 2026-11-22：按仓库实测校正 OOS 数字（balanced / ma_volume_momentum 双池全负，均保持 `in_sample`），补齐宇宙指纹校验、`git rm` 回滚路径与"16 份人设 ≠ 16 人圆桌"口径
- 2026-08-26：双池联合判定 + 自校准最小池，依据 `docs/archive/reviews/backtest-philosophy-review-2026-08-26.md`
- 2026-08-20：本文初稿
- 之前：`docs/archive/designs/methodology.md`（数据字段映射，已归档）