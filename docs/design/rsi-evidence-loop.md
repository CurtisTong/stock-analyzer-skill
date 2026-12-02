# RSI 自我迭代闭环（可复现 · 可交付）

> 状态：2026-12-02 落地。取代「reports/ 里放快照 + 人工抄数字」的旧做法。
> 关联：[RSI 全链路设计方案](rsi-scheme-design.md) · [数据源协议](../data-source-license.md)

## 1. 为什么要单独做闭环

RSI 的 P0–P3 代码并不缺，缺的是**同一份输入能否重跑出同一个结论**。此前的实际问题是：

- 真实行情快照放在 `reports/`（gitignore），一次清理就丢失；文档里的 sha256 无法验证；
- 4 个研究脚本各自拼默认路径，快照缺失时直接 traceback；
- `rsi_event_study` 的「关键结论」是写死的：q=0.12 也输出 `q<0.1`，n=54 也输出 `n=75`；
- 验收表说 ❌，开头结论说「仍成立」；
- 没有一条命令能回答「当前 `rsi.scoring.enabled` 是否仍被证据支持」。

闭环要解决的就是这四件事：**输入可校验、结论由数据生成、决策可对账、缺证据能说清楚**。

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

### 3.3 重跑并更新决策记录

```bash
python3 scripts/rsi_iteration.py \
  --bars-json tests/fixtures/rsi/baostock_core.json.gz \
  --bars-json tests/fixtures/rsi/baostock_extended.json.gz \
  --update-record docs/design/rsi-decision.json \
  --out-md reports/rsi-iteration-YYYY-MM-DD.md \
  --out-json reports/rsi-iteration-YYYY-MM-DD.json
```

`--update-record` 只写决策记录，**不会自动改 `rsi.yaml`**。记录里的
`recommendations` 与 `applied` 分开：`applied` 是当前配置，`recommendations`
是证据建议；两者不一致时由人工决定是否改默认。

### 3.4 提交前 / CI 对账

```bash
# 只校验 record ↔ rsi.yaml（不需要真实快照；干净克隆可跑）
python3 scripts/rsi_iteration.py --check

# 有快照时连同证据一起复核（CI/release 用）
python3 scripts/rsi_iteration.py --check \
  --bars-json reports/rsi-bars-YYYY-MM-DD.json --strict
```

退出码：`0` 通过；`1` 记录/配置/证据漂移；`2` 缺快照/非法证据。

### 3.6 提醒去重（P3）

`rsi_alert.py --send` 默认只发水位线之后的新事件，水位线在
`scripts/data/rsi_alert_state.json`（gitignore）；首次运行会发全部历史事件，
之后不会重复轰炸。需要重发/清空时显式使用：

```bash
python3 scripts/rsi_alert.py sh600989 --send --all      # 重发全部
python3 scripts/rsi_alert.py sh600989 --reset-state     # 清空该代码水位线
```

dry-run 默认仍展示全部历史；`--only-new` 可只看水位线之后的新事件。

### 3.5 CI 自检（合成 fixture）

```bash
python3 scripts/rsi_iteration.py --fixture \
  --out-md /tmp/rsi.md --out-json /tmp/rsi.json
python3 scripts/rsi_iteration.py --check --fixture --strict \
  --record tests/fixtures/rsi/synthetic_record.json
```

## 4. 决策记录字段

`docs/design/rsi-decision.json` 的关键字段：

| 字段 | 含义 |
| --- | --- |
| `evidence.sha256` | 快照文件哈希（压缩文件按压缩后字节） |
| `evidence.artifact_status` | `bundled` / `external-not-bundled` |
| `evidence.params` | warmup/hold/split-day/score 参数，缺少任一即不可复现 |
| `hypotheses.*.status` | `pass` / `fail` / `insufficient` / `no_data` |
| `hypotheses.*.mode` | `auxiliary` / `display_only` / `entry_filter_candidate` / `risk_hint_only` 等 |
| `scoring_gate.status` | 评分门槛关/开对照是否满足 §7.3 |
| `scoring_gate.recommendation` | `keep_disabled` / `hold_for_oos` / `enable_candidate` |
| `applied` | 生成记录时 `rsi.yaml` 的实际值 |
| `pending_action` | 建议与 applied 不一致且需要人工处理的标记 |

**单池不升级默认**：`--require-oos` 默认开启；即使单池过线，评分门槛也只给
`hold_for_oos`，趋势回调只给 `entry_filter_candidate`，必须按
[策略 OOS 验证](../strategy-validation.md) 跑 ≥2 个独立股票池后才允许改默认。

## 5. 当前记录（2026-12-02）

- **canonical 证据**：两个 Baostock（BSD-3）799 根快照，31 股/池、互不重叠、同一窗口
  `2023-08-14→2026-12-01`：
  `tests/fixtures/rsi/baostock_core.json.gz`（sha256 `e63a9eb8…`）与
  `tests/fixtures/rsi/baostock_extended.json.gz`（sha256 `2687cdec…`）。
- `rsi.scoring.enabled=false`：记录为 `keep_disabled`。**core pass、extended fail**
  （core 14.99%→22.40%、回撤 −22.02%→−17.15%、相关 0.9870；extended 20.24%→8.46%、
  回撤 −19.33%→−16.29%、相关 0.9834）→ 多池未全部通过，不升级。
- 趋势回调：`display_only`（core 20 日 +9.04pp、extended +0.07pp，均未达 +10pp）。
- 底背离：`display_only`（core +9.81pp、extended +0.06pp，均未达阈值）。
- 自适应：`keep_disabled`（需要独立 OOS；当前事件层仍固定 30/70）。

> 这组快照已随仓库提交，clean clone 可直接跑
> `rsi_iteration --check --bars-json tests/fixtures/rsi/baostock_core.json.gz --bars-json tests/fixtures/rsi/baostock_extended.json.gz --strict`。
> Baostock 快照不依赖腾讯/东财，复权口径为 qfq；真实行情外部 pack 仅用于交叉复核。

## 6. 验证清单

- [x] 快照缺失：`rsi_event_study`/`rsi_score_backtest`/`rsi_p2_validation`/
      `rsi_gate_ablation` 均为 `[error]` + rc=2，不再 traceback；
- [x] 快照 / `.json.gz` 均可读；`--sha256` 不匹配拒绝运行（rc=3）；
- [x] `--dump-bars` 写 `.sha256` sidecar；
- [x] manifest / pack / verify 纯函数 + 回归测试；
- [x] `rsi_event_study` 关键结论由 acceptance 生成，q/n/H1/H2/环境分层不再写死；
- [x] `rsi_iteration --fixture` 与 `--check --fixture --strict` 在 CI 可跑；
- [x] `docs/design/rsi-decision.json` 与 `rsi.yaml` 的 applied 对账；
- [x] Baostock 双池 799 根 OOS（31+31 股，已入 git），clean clone 可 `--strict` 复核；
- [x] 腾讯/东财 external pack 作为交叉复核通道（受协议限制，不入 git）。

## 7. 已知边界

- 合成 fixture 只能证明**工程可复现**，不能证明任何真实市场结论；
- 真实快照受数据协议限制，仓库不保存；clean clone 的 `--check` 只能校验
  record↔config，`--strict` 必须显式提供 evidence pack；
- 单池结论仍可能受样本期影响；升级默认必须走 ≥2 池 OOS，不能拿本闭环的
  `hold_for_oos` 当「已通过」。
