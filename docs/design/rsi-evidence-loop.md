# RSI 自我迭代闭环（可复现 · 可交付）

> 状态：2026-12-02 落地；**2026-12-03 对账加固（记录 schema v2）**——参数从记录恢复、
> 数值逐字段对账、多池独立性校验、零效果不放行、双向待办动作。
> **2026-12-03 第二轮（schema v3）**——H2 时间分段验证、验收规则接入 BH-FDR q≤0.1、
> 干净树门禁（`--require-clean`）、买入端不可成交过滤、回测不再污染输入。
> **2026-12-03 独立任务**——新增真正的 walk-forward（`scripts/rsi_walk_forward.py`，
> 滚动训练选臂 + 验证段执行 + 静态基线对照，见 §8）。
> 关联：[RSI 全链路设计方案](rsi-scheme-design.md) · [数据源协议](../data-source-license.md) ·
> [策略 OOS 验证](../strategy-validation.md)

## 1. 为什么要单独做闭环

RSI 的 P0–P3 代码并不缺，缺的是**同一份输入能否重跑出同一个结论**。此前的实际问题是：

- 真实行情快照放在 `reports/`（gitignore），一次清理就丢失；文档里的 sha256 无法验证；
- 4 个研究脚本各自拼默认路径，快照缺失时直接 traceback；
- `rsi_event_study` 的「关键结论」是写死的：q=0.12 也输出 `q<0.1`，n=54 也输出 `n=75`；
- 验收表说 ❌，开头结论说「仍成立」；
- 没有一条命令能回答「当前 `rsi.scoring.enabled` 是否仍被证据支持」。

闭环要解决的就是这四件事：**输入可校验、结论由数据生成、决策可对账、缺证据能说清楚**。

**2026-12-03 审查后的加固**：旧版 `--check` 只比 `applied` 的 2 个布尔 + 6 个假设的
`status`/`mode`，数值、参数、建议、分池明细、配置阈值改动都不可见；多池可被「同一份快照
传两次」绕过；评分门槛两臂完全相同（门槛没生效）反而判 `pass`。现已修复为：

- **参数唯一来源**：`evidence.params` 记录 warmup/hold/split_day/score_*/n_pools/require_oos/skip_score，
  `--check` 从记录恢复参数重跑，CLI 显式参数只能「断言一致」，不再用默认值顶替；
- **全字段对账**：除 `generated_at`/`git`/`history` 外逐字段比较（浮点容差 1e-6），
  数值/参数/建议/待办/分池评分/证据样本量漂移一律 exit 1；
- **配置指纹**：`config.rsi`（`rsi.yaml` 语义配置）+ `config.rsi_pools`（池定义），
  即使不提供快照也能发现阈值被改；
- **多池独立性**：各池 sha256 / 股票宇宙指纹必须互异，任两池股票 Jaccard ≥ 0.8 拒绝运行；
- **零效果不放行**：`arms_identical=True` 判 `insufficient`，不得作为默认开启依据；
- **待办双向**：既标「建议开启但未开启」，也标「建议关闭但仍开启」。

**第二轮（2026-12-03）**：

- **时间分段验证**：评分门槛除全窗口外，单独比较 H2（`split_day` 之后）关/开两臂；H2 也通过
  才 `pass`，H2 轮次 <10 判 `insufficient`，H2 劣化判 `fail`——双池只是横截面独立，H2 补上
  同一窗口内的时间稳定性检查（记录 `scoring_gate.time_split`）；
- **验收显著性**：主假设（底背离/趋势回调/超卖/超买）追加 **BH-FDR q≤0.1** 门槛，并统一
  最小样本量（默认 30；底背离/超卖/超买沿用 60）；n 不足判 `insufficient` 而非 `fail`；
- **不可成交过滤**：评分回测买入端跳过 t+1 停牌（volume≤0）与一字板（high==low，开盘无法
  成交）样本，picks 仍保留全部 top-N 以保证两臂评分对齐；
- **输入不污染**：`_round_returns` 改用局部 series，不再往调用方 bars 写 `_closes` 等私有字段；
- **干净树门禁**：记录写入 `git.patch_sha256`；`--require-clean` 在运行/写入时要求工作区干净
  （否则 exit 2），`--check --require-clean` 要求记录 `git.dirty=false`；默认只给 warning。

## 2. 三条证据通道（按数据协议分层）

| 通道 | 用途 | 是否入 git | 命令 |
| --- | --- | --- | --- |
| 合成 fixture | CI 验证「同一输入→同一决策」的引擎 | ✅ `tests/fixtures/rsi/synthetic_*` | `rsi_iteration.py --fixture` |
| Baostock 双池（canonical OOS） | 真实市场结论、干净克隆可 `--strict` 复核 | ✅（BSD-3，允许分发） | `rsi_iteration.py --bars-json tests/fixtures/rsi/baostock_core.json.gz --bars-json .../baostock_extended.json.gz` |
| 腾讯/东财 evidence pack | 交叉复核/审计（受协议限制，不入 git） | ❌ | `rsi_evidence.py pack` |

池定义在 `scripts/config/rsi_pools.json`（core / extended，二者无交集；扩展池可按
`--pool-file` 覆盖）。**canonical OOS 用 Baostock 快照**（BSD-3，允许分发），已随仓库提交；
腾讯/东财快照受协议限制，只能打成 external pack 做交叉复核。两类快照都通过
`rsi_evidence.py verify` 校验 sha256，`rsi_iteration.py` 用同一套决策逻辑。

## 3. 命令

### 3.1 生成 Baostock canonical 快照（推荐）

```bash
pip install baostock
python3 scripts/dev/fetch_rsi_baostock.py --pool core \
  --out tests/fixtures/rsi/baostock_core.json.gz
python3 scripts/dev/fetch_rsi_baostock.py --pool extended \
  --out tests/fixtures/rsi/baostock_extended.json.gz
```

### 3.2 生成腾讯/东财证据包（交叉复核，不入 git）

```bash
# 1) 固化快照（联网；会同时写 .sha256；默认跳过复权口径未知的标的）
PYTHONPATH=scripts:. python3 scripts/rsi_event_study.py \
  --pool core --datalen 800 \
  --dump-bars reports/rsi-bars-core-YYYY-MM-DD.json
PYTHONPATH=scripts:. python3 scripts/rsi_event_study.py \
  --pool extended --datalen 800 \
  --dump-bars reports/rsi-bars-extended-YYYY-MM-DD.json

# 2) 生成清单（可选，pack 会自动生成）
python3 scripts/rsi_evidence.py manifest \
  --snapshot reports/rsi-bars-YYYY-MM-DD.json \
  --out reports/rsi-bars-YYYY-MM-DD.manifest.json

# 3) 打包（快照 + 清单 + 可选报告）
python3 scripts/rsi_evidence.py pack \
  --snapshot reports/rsi-bars-YYYY-MM-DD.json \
  --out-dir reports/evidence \
  --report reports/rsi-iteration-YYYY-MM-DD.md
```

`pack` 的清单时间优先取 `SOURCE_DATE_EPOCH`（可复现构建标准），未设置时回退快照文件
mtime——**归档比对请显式设置该变量**，否则复制文件后 mtime 变化会导致 pack 字节不同。

### 3.3 重跑并更新决策记录

```bash
python3 scripts/rsi_iteration.py \
  --bars-json tests/fixtures/rsi/baostock_core.json.gz \
  --bars-json tests/fixtures/rsi/baostock_extended.json.gz \
  --update-record docs/design/rsi-decision.json \
  --out-md reports/rsi-iteration-YYYY-MM-DD.md \
  --out-json reports/rsi-iteration-YYYY-MM-DD.json
```

`--update-record` 只写决策记录，**默认不会自动改 `rsi.yaml`**。记录里的
`recommendations` 与 `applied` 分开：`applied` 是当前配置，`recommendations`
是证据建议；两者不一致时由人工决定是否改默认，`pending_actions` 会把不一致动作
双向列出。每次 `--update-record` 都会在 `history` 追加一条摘要（append-only 迭代轨迹）。
自动化场景可显式传 `--auto-apply-config`（必须与 `--update-record` 同用）：只应用确定性
建议（`enable_candidate` / `keep_disabled`），规则与安全门禁见 §10。

参数（`--hold/--warmup/--split-day/--score-hold/--score-top/--skip-score`）会写入
`evidence.params`；**后续 `--check` 一律从记录恢复这些参数**，不需要也不接受用 CLI
默认值复跑。若显式再传这些参数，只作为「必须与记录一致」的断言。

发布门禁建议加 `--require-clean`：工作区 dirty 时拒绝生成记录（exit 2），因为
`git.dirty=true` 的记录无法用 commit 复现。不加时记录仍会写入 `git.dirty` 与
`git.patch_sha256` 并打印 `[warn]`。

### 3.4 提交前 / CI 对账

```bash
# 校验 record 自身：schema/applied/配置指纹/pending 自洽（不需要真实快照；干净克隆可跑）
python3 scripts/rsi_iteration.py --check

# 有快照时连同证据一起复核（CI/release 用）：从记录恢复参数重跑并逐字段对账
python3 scripts/rsi_iteration.py --check \
  --bars-json tests/fixtures/rsi/baostock_core.json.gz \
  --bars-json tests/fixtures/rsi/baostock_extended.json.gz --strict
```

`--check` 的覆盖范围：

| 模式 | 校验内容 |
| --- | --- |
| `--check`（无快照） | schema、`applied`、`config` 指纹、`pending_action(s)` 与建议/applied 自洽 |
| `--check --strict` | 上述 + 从记录恢复参数重跑；证据 sha256/样本量/宇宙指纹/数值/参数/建议/分池评分逐字段对账 |

退出码：`0` 通过；`1` 记录/配置/证据漂移（含参数覆盖与记录不一致、多池数量不匹配）；
`2` 缺快照/证据文件不存在/记录文件不存在/`--strict` 未提供证据/`--require-clean` 下工作区
dirty 或记录 dirty。

`--check` 的 dirty 语义：默认把「记录生成于 dirty 工作区」作为 warning 输出；
显式 `--require-clean` 时作为 error（exit 1），用于发布前确认记录锚定在干净 commit。

**多池独立性**：`--bars-json` 重复同一份快照、或任两池股票 Jaccard ≥ 0.8，直接 exit 2
（不会先跑完再拒绝）。

### 3.5 CI 自检（合成 fixture）

```bash
python3 scripts/rsi_iteration.py --fixture \
  --out-md /tmp/rsi.md --out-json /tmp/rsi.json
python3 scripts/rsi_iteration.py --check --fixture --strict \
  --record tests/fixtures/rsi/synthetic_record.json
```

CI 通过 `tests/contracts/test_rsi_decision_contract.py` 对 canonical 记录 + 双池快照做
`--check --strict`（约 12 秒，pytest 单测 60 秒超时内）。

### 3.6 Walk-forward 独立验证（2026-12-03）

`rsi_iteration` 的 H2 分段只是同一窗口内的时间稳定性；真正的滚动时间外验证由独立脚本完成：

```bash
# canonical 双池（默认，离线，约 8 秒）
python3 scripts/rsi_walk_forward.py
# CI 自检（合成 fixture，不联网）
python3 scripts/rsi_walk_forward.py --fixture --out-md /tmp/wf.md --out-json /tmp/wf.json
```

详见 §8。walk-forward 是**独立证据通道**：不写 `rsi-decision.json`、不自动改配置。

### 3.7 提醒去重（已移除）

原 `rsi_alert.py --send` 的提醒去重机制已于 2026-12-19 随消息推送模块整体移除。

## 4. 决策记录字段（schema v4）

`docs/design/rsi-decision.json` 的关键字段：

| 字段 | 含义 |
| --- | --- |
| `schema_version` | 记录结构版本，当前 `4`；结构变更必须升版本并重新生成 |
| `config.rsi` / `config.rsi_pools` | 语义配置指纹（SHA256 前 12 位）；阈值/池定义改动即视为漂移 |
| `decision_rule_version` | 决策规则版本（当前 `2`：主假设验收同时要求 q≤0.1 与聚类 q_cluster≤0.1），便于区分「证据变了」与「判定规则变了」 |
| `evidence.sha256` | 快照文件哈希（压缩文件按压缩后字节；多池为各池 sha 拼接后的哈希） |
| `evidence.universe_fingerprint` | 股票宇宙指纹（排序代码 SHA1 前 8 位）；多池为各池指纹合成 |
| `evidence.codes` | 宇宙代码列表（可复算指纹、审计池构成） |
| `evidence.params` | warmup/hold/split_day/score_hold/score_top/n_pools/require_oos/skip_score，缺少任一即不可复现 |
| `evidence.artifact_status` | `bundled` / `external-not-bundled` |
| `hypotheses.*.status` | `pass` / `fail` / `insufficient` / `no_data` |
| `hypotheses.*.mode` | `auxiliary` / `display_only` / `entry_filter_candidate` / `risk_hint_only` 等 |
| `hypotheses.*.q` / `p_cluster` / `q_cluster` / `h1_pp` / `h2_pp` | FDR q 值、按信号日聚类 bootstrap p/q、H1/H2 分段超额；多池 q/q_cluster 见各池明细，h1/h2 为 n 加权 |
| `scoring_gate.status` / `reason` | 评分门槛关/开对照是否满足 §7.3；`reason=arms_identical` 表示两臂未真正生效 |
| `scoring_gate.arms_identical` | 两臂是否完全相同；`True` 判 `insufficient`，禁止作为开启依据 |
| `scoring_gate.time_split` | H2 时间分段验证：`split_day` / `h2_rounds` / `h2_off` / `h2_on` / `h2_status`；H2 未通过则整体 fail |
| `scoring_gate.recommendation` | `keep_disabled` / `hold_for_oos` / `enable_candidate` / `not_evaluated` |
| `applied` | 生成记录时 `rsi.yaml` 的实际值（当前仅两个开关） |
| `recommendations` | 证据建议（含 trend_pullback / bottom_divergence 的决策模式） |
| `pending_action` / `pending_actions` | 建议与 applied 不一致时的待办（双向：enable/disable） |
| `git.patch_sha256` | 生成时工作区未提交改动的指纹（dirty 时非空），用于追溯 dirty 记录的代码状态 |
| `history` | append-only 迭代轨迹：每次 `--update-record` 追加时间/git/证据 sha/参数/结论 |

**单池不升级默认**：`--require-oos` 默认开启；即使单池过线，评分门槛也只给
`hold_for_oos`，趋势回调只给 `entry_filter_candidate`，必须按
[策略 OOS 验证](../strategy-validation.md) 跑 ≥2 个独立股票池后才允许改默认。

## 5. 当前记录（2026-12-19 重生成，schema v4）

- **canonical 证据**：两个 Baostock（BSD-3）799 根快照，31 股/池、互不重叠（Jaccard=0）、
  同一窗口 `2023-08-14→2026-12-01`：
  `tests/fixtures/rsi/baostock_core.json.gz`（sha256 `e63a9eb8…`，指纹 `2bf6608f`）与
  `tests/fixtures/rsi/baostock_extended.json.gz`（sha256 `2687cdec…`，指纹 `8fe851d3`）。
- `rsi.scoring.enabled=false`：记录为 `keep_disabled`。**core pass、extended fail**
  （core 14.99%→22.40%、回撤 −22.02%→−17.15%、相关 0.9870、H2 pass；extended 19.26%→7.58%、
  回撤 −19.33%→−16.29%、相关 0.9834、H2 fail）→ 多池未全部通过（`reason=some_pool_failed`），
  不升级；两臂均未出现 `arms_identical`（门槛确实生效，只是不达标）。extended 收益较
  2026-12-02 记录略降，来自买入端新增的停牌/一字板不可成交过滤（更保守、更接近真实成交）。
- 趋势回调：`display_only`（core 20 日 +9.04pp、extended +0.07pp，均未达 +10pp）。
- 底背离：`display_only`（core +9.81pp、extended +0.06pp，均未达阈值）。
- 自适应：`keep_disabled`（需要独立 OOS；当前事件层仍固定 30/70）。
- 记录 `history` 已有 3 条（2026-12-03 生成；同日追加两条对账记录，最终一条 `git.dirty=false` 锚定 `423e73b`）；后续每次 `--update-record` 追加。

> 这组快照已随仓库提交，clean clone 可直接跑
> `rsi_iteration --check --bars-json tests/fixtures/rsi/baostock_core.json.gz --bars-json tests/fixtures/rsi/baostock_extended.json.gz --strict`。
> Baostock 快照不依赖腾讯/东财，复权口径为 qfq；真实行情外部 pack 仅用于交叉复核。

## 6. 验证清单

- [x] 快照缺失：`rsi_event_study`/`rsi_score_backtest`/`rsi_p2_validation`/
      `rsi_gate_ablation` 均为 `[error]` + rc=2，不再 traceback；
- [x] 快照 / `.json.gz` 均可读；`--sha256` 不匹配拒绝运行（rc=3）；
- [x] `--dump-bars` 写 `.sha256` sidecar；
- [x] manifest / pack / verify 纯函数 + 回归测试；`SOURCE_DATE_EPOCH` 下 pack 字节可复现；
- [x] `rsi_event_study` 关键结论由 acceptance 生成，q/n/H1/H2/环境分层不再写死；
- [x] `rsi_iteration --fixture` 与 `--check --fixture --strict` 在 CI 可跑；
- [x] 记录 schema v3 必填字段（config/params/universe_fingerprint/codes/pending_actions/history）；
- [x] **数值/参数/建议/待办/分池评分/配置指纹篡改 → `--check --strict` exit 1**；
- [x] **参数从记录恢复**：非默认参数生成的记录可严格复核；CLI 参数不一致报错；
- [x] **多池独立**：同一快照重复 / 股票 Jaccard ≥ 0.8 → exit 2；
- [x] **零效果不放行**：`arms_identical=True` → `insufficient`；
- [x] **时间分段验证**：H2 关/开对照未通过 → 整体 fail；H2 轮次不足 → insufficient；
- [x] **验收显著性**：主假设 q≤0.1 + 最小样本量，n 不足判 insufficient；
- [x] **不可成交过滤**：t+1 停牌/一字板不计入组合收益；回测不污染输入 bars；
- [x] **干净树门禁**：`--require-clean` 拒绝 dirty 记录（运行/写入 exit 2，check exit 1）；
- [x] **待办双向**：建议关但实际开 → `pending_actions` 标 `disable`；
- [x] `docs/design/rsi-decision.json` 与 `rsi.yaml` 的 applied/配置指纹对账；
- [x] Baostock 双池 799 根 OOS（31+31 股，已入 git），clean clone 可 `--strict` 复核；
- [x] 腾讯/东财 external pack 作为交叉复核通道（受协议限制，不入 git）。

## 7. 已知边界

- 合成 fixture 只能证明**工程可复现**，不能证明任何真实市场结论；
- 真实快照受数据协议限制，仓库不保存腾讯/东财原始行情；clean clone 的 `--check` 只能校验
  record↔配置，`--strict` 必须显式提供 evidence pack；
- **双池是横截面独立，不是跨池时间外 OOS**：core/extended 共享同一时间窗口与市场 regime，
  只能排除「同一批股票换名字」；单池内的时间外验证由 §8 的 walk-forward 独立完成
  （滚动训练/验证），但两池仍是同窗口，不能排除跨池的共同 regime 依赖；
- 单池结论仍可能受样本期影响；升级默认必须走 ≥2 池 OOS，不能拿本闭环的
  `hold_for_oos` 当「已通过」；
- 生成时若 `git.dirty=true`，记录的代码状态无法用 commit 复现，**不能作为 canonical 证据**；
  记录会写 `patch_sha256` 供追溯，默认 `--check` 只 warning；发布门禁应加 `--require-clean`
  （运行/写入 exit 2，check exit 1）并在干净树重跑；
- 多池 `h1_pp`/`h2_pp` 为按总事件数加权，分段 q 值只在各池明细中展示；
- `evidence.source` 是描述性元数据（`synthetic-fixture` / `bundled-market-data` /
  `bundled-multi-pool` / `external-*`），不参与数值对账。

## 8. Walk-forward 独立验证（2026-12-03 独立任务）

`rsi_iteration` 回答的是「这段历史里评分门槛开与关谁更好」，是**全窗口静态度量**；
它不能回答「先看历史再决定开关，拿到未来段会怎样」。`scripts/rsi_walk_forward.py` 补上后者：

### 8.1 方法

- **候选**：评分门槛关 / 开两臂（`scoring.enabled=false/true`）；
- **窗口**：按再平衡轮次滚动，默认训练 20 轮 → 验证 10 轮、步长 10 轮；验证段之间
  不重叠（step==test），训练段允许重叠；
- **选择规则（预注册、只看训练段）**：开启臂在训练段收益更高**且**回撤不更差才选开启，
  否则选关闭（默认怀疑）；训练段任一无轮次 → 回退关闭并标 `insufficient_train`；
- **验证**：所选臂在紧随其后的验证段执行；所有验证段轮次按时间顺序拼接；
- **基线**：在同一验证段集合上分别拼接「始终关」「始终开」，作为静态对照；
- **判据（保守）**：walk-forward 必须在验证段**同时**跑赢两个静态基线（收益更高、回撤
  不更差），且窗口数 ≥3、验证轮次 ≥20；多池要求**每个池**都 pass。

**无前视**：选择函数只接收训练段轮次，验证段轮次只用于事后评估（单元测试用
「训练段关更好、验证段开更好」的数据锁定该性质）。

### 8.2 当前结果（2026-12-03，canonical 双池，默认窗口）

| 池 | walk-forward | 始终关 | 始终开 | 选中开 | 判定 |
| --- | --- | --- | --- | --- | --- |
| core | +5.08% / −17.53% / 50.0% | +3.56% / −22.02% / 48.0% | +7.91% / −17.15% / 50.0% | 3/5 | fail |
| extended | +17.60% / −13.72% / 46.0% | +38.03% / −15.21% / 48.0% | +15.58% / −15.37% / 48.0% | 2/5 | fail |
| 汇总 | — | — | — | — | fail（some_pool_failed） |

（单元格：总收益 / 最大回撤 / 胜率；50 个验证轮次/池。）

解读：core 的 walk-forward 略好于「始终关」但差于「始终开」；extended 明显差于「始终关」
（+17.60% vs +38.03%）——按训练段择时开关评分门槛，在验证段没有稳定价值。这与
`rsi_iteration` 的 `keep_disabled` 结论一致，且证据更强（时间外而非全窗口）。

### 8.3 边界

- walk-forward 只验证「评分门槛开关」这一个决策，不覆盖阈值/背离/自适应参数的搜索；
- 训练/验证窗口按**再平衡轮次**切分，重叠训练段会共享历史；验证段不重叠但相邻，仍可能
  共享同一市场 regime；
- 当前样本仅 2023-08→2026-12 的 72 轮，窗口数 5，结论的统计功效有限；扩样本/延长窗口
  再跑一次是后续动作；
- 结果只产出报告，不写入 `rsi-decision.json`、不自动改配置。

## 9. 社区实践与稳健性增强（2026-12-19）

对照社区常用的量化研究/验证实践，做了一轮**不改变 canonical 决策记录**的增强：
回归测试见 `tests/unit/test_rsi_robustness.py`。

| 社区实践 | 项目原状态 | 本次增强 |
| --- | --- | --- |
| 事件研究统计量要按事件簇/时间相关做稳健推断（cluster / block bootstrap） | `pval` 为独立二项正态近似，忽略同交易日横截面相关与前瞻窗口重叠，偏乐观 | `rsi_event_study.clustered_bootstrap` 以信号日为簇做 500 次确定性 bootstrap，主假设输出 `n_clusters / cluster_se / win_ci_low / win_ci_high / p_cluster / q_cluster`；**2026-12-19 起 q_cluster≤0.1 正式纳入主假设验收门禁**（`judge_acceptance`） |
| 数据窥探与多重试验校正（White Reality Check / Hansen SPA / Deflated Sharpe） | 只有单个 C(信号, N) 的 BH-FDR，未对「候选策略/窗口选择」做整体校正 | `rsi_walk_forward` 增加 `spa_test()`（候选 always_on / walk_forward vs 基准 always_off 的 RC + 学生化 SPA 块 bootstrap p 值）与 `deflated_sharpe_ratio()`（按 `--n-trials` 校正的 DSR/PSR），写入 `summary.data_snooping` 与报告（仅诊断） |
| PBO / CSCV 过拟合概率 | 无 | `rsi_walk_forward.pbo_cscv()` 把策略/时间轴切成 S 块枚举 C(S,S/2) 个对称划分，输出 `summary.pbo`（PBO 越低越稳健）并写入报告（仅诊断） |
| walk-forward 判据必须严格支配所有静态基线 | 只与「收益最高」的基线比收益和回撤，可能漏掉另一基线的回撤优势 | `_verdict` 要求收益 > 两基线较高者、回撤 ≥ 两基线较优者；并输出块 bootstrap 诊断（`summary.wf_vs_best_static`，逐轮均值差/95% CI/p，仅诊断） |
| 样本外窗口不能重叠 | `step < test` 时 DOC 声称会标注但实际未标注 | `summary.windows_overlap` 显式标记并在报告/notes 给出警告 |
| 成本敏感性矩阵 | 成本与预热硬编码，只能手动 `--cost` 对比 | `rsi_score_backtest` 增加 `--cost-grid`（默认 `0,0.001,0.002,0.003` = 0/0.1/0.2/0.3%）、`--warmup`，输出成本表与 `on_breakeven_cost` / `advantage_lost_cost` 拐点；`rsi_gate_ablation` 同步支持；`rsi_walk_forward` 支持 `--cost`；默认主结果口径保持 0.2% / 70 根 |
| T+1 可成交过滤统一 | 评分回测过滤停牌/一字板，但事件研究 T+1 仍把不可成交样本计入（口径不一致） | `build_study` 与 `rsi_score_backtest._round_returns` 统一：t+1 停牌（volume≤0）或一字板（high==low）不计入 T+1 收益与 T+1 基准，仍保留 t 收盘口径作上界；记录 event `tradable_t1/untradable_reason` 与 `tradability` 统计；canonical 记录与合成 fixture 已重生成（schema v4 / decision_rule v2） |
| 样本池扩容与幸存者偏差 | core/extended 两池同窗口（2023-08→2026-12，799 根），固定现役股 | `rsi_pools.json` 新增第三独立池 `expanded`：32 股（24 只多行业现役股 + 8 只退市股），2016-01-04→2026-12-02（最长 2651 根）；`baostock_expanded.json.gz` 随仓库提交（退市股带 `delisted: true`），`rsi_walk_forward` 输出 `delisted_count`/`delisted_codes` 并在报告披露；可用于三池复核（canonical 双池记录保持不变） |

未接入判定的部分：SPA/DSR/PBO 与成本拐点仍作为报告/JSON 稳健性诊断（不改变 walk-forward
verdict），待进一步人工评审后再决定是否升级为门禁；聚类 q_cluster 已作为主假设验收门禁
（决定记录 `decision_rule_version=2`），并按新规则重生成两份记录。

## 10. 自动化：定时刷新与配置自动落盘（2026-12-19）

### 10.1 定时刷新入口

新增 `scripts/dev/rsi_refresh.py` 与 GitHub Actions `.github/workflows/rsi-refresh.yml`
（交易日北京时间 18:30 / UTC 10:30，支持 `workflow_dispatch` 手动触发）：

```text
干净工作区检查
  → Baostock 抓取 core / extended / expanded 快照（内容变化才写 tests/fixtures/rsi/*.json.gz）
  → 若 --commit：先提交快照（chore(rsi): refresh evidence snapshots [skip ci]）
  → rsi_iteration.py --bars-json core --bars-json extended \
      --record docs/design/rsi-decision.json --update-record --require-clean \
      [--auto-apply-config]
  → rsi_iteration.py --check --bars-json core --bars-json extended --strict
  → 若 --commit：提交配置/记录（chore(rsi): refresh RSI decision record [skip ci]）
  → 若 --push：push origin HEAD（失败自动 pull --rebase 重试 3 次）
```

- 快照/记录未变化（`--check --strict` 通过、无 pending、未传 `--force-update`）时直接跳过，
  避免每个交易日无意义地扩写 `history`；
- 本地定时槽位 `rsi_refresh`（`scripts/config/scheduling.yaml`，工作日 18:35）以
  `--pull --commit --push --auto-apply-config` 运行同一脚本：先 `git pull --rebase origin main`
  同步 GitHub Actions 可能已推送的结果，再按相同逻辑刷新；干净检查只看 tracked 改动，
  未跟踪文件（本地 plan/、临时报告等）不阻塞。两者同时启用时后运行的一方通常因
  `up_to_date` 直接跳过；
- 默认要求初始工作区干净；`--allow-dirty` 可放宽但记录会标 `git.dirty=true`；
- 抓取失败/严格复核失败返回非零并不提交/推送（`--commit` 的快照提交在严格复核之前，
  CI 的临时 checkout 失败即丢，本地失败可按日志回退）；
- 定时器不会改 `rsi.yaml` 的阈值/模型参数，只通过 `--auto-apply-config` 改已知开关。

### 10.2 配置自动落盘（`scripts/config/rsi_patch.py`）

`rsi_iteration.py --auto-apply-config`（单独使用会报错要求同时 `--update-record`）把
`recommendations` 映射到 `rsi.yaml` 开关：

| recommendation | 配置路径 | 行为 |
| --- | --- | --- |
| `scoring_enabled = enable_candidate` | `rsi.scoring.enabled: true` | 需 `evidence.n_pools >= 2` 且 record `git.dirty=false` |
| `scoring_enabled = keep_disabled` | `rsi.scoring.enabled: false` | 已开启时自动回滚 |
| `adaptive_enabled = enable_candidate / keep_disabled` | `rsi.adaptive.enabled` | 同上（当前证据层只会给 keep_disabled） |
| `hold_for_oos` / `not_evaluated` | — | 不自动改，保留待办 |
| 趋势回调 / 底背离等非开关建议 | — | `skipped=no_config_switch`，只作展示/待人工 |

安全约束：
- 只替换目标 `enabled:` 行，保留 YAML 注释与其余内容；改后用 YAML 解析断言「仅目标键变化」；
- 修改前校验记录 `applied` 与 YAML 当前值一致，修改后 `reload_config("rsi.yaml")` 并刷新
  记录中的 `config` 指纹、`applied`、`pending_action(s)`，保证 `--check --strict` 可复核；
- 默认 CLI 不启用；只有显式 flag 或定时刷新脚本（默认开启，可用
  `--no-auto-apply-config` 关闭）才自动改配置。
