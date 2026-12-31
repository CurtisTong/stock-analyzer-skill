# RSI 自我迭代合成 fixture

## 这是什么

`synthetic_bars.json.gz` 是 **确定性合成行情**（17 个标的 × 800 根日线，固定种子），
用于在干净克隆/CI 中验证 RSI 自我迭代闭环：

```bash
python3 scripts/rsi_iteration.py --fixture \
  --out-md /tmp/rsi.md --out-json /tmp/rsi.json
python3 scripts/rsi_iteration.py --check --fixture --strict \
  --record tests/fixtures/rsi/synthetic_record.json
```

`--fixture` 的完整输出见 `synthetic_record.json`（记录 schema v4，含聚类 q_cluster 与 T+1 可成交过滤后的数值）；`synthetic_decision.json`
只保留 CI 需要断言的稳定字段（hash/状态/模式）。任何代码改到「同一输入产生不同决策」
都会让 CI 失败。

记录 schema v2 起，`--check --strict` 会从 `evidence.params` 恢复参数重跑并逐字段对账；schema v4 起记录 hypothesis 的 `p_cluster/q_cluster`（主假设验收门禁）
（数值/参数/建议/待办/分池评分/配置指纹）；重复快照或股票 Jaccard ≥ 0.8 的多池会直接
exit 2。重新生成合成记录：

```bash
python3 scripts/rsi_iteration.py --fixture --update-record \
  --record tests/fixtures/rsi/synthetic_record.json \
  --out-md /tmp/rsi.md --out-json /tmp/rsi.json
```

## 为什么不用真实行情

真实 A 股日线来自腾讯/东财/新浪，协议不允许随仓库或 npm 包分发
（见 `docs/data-source-license.md`）。真实证据请用：

```bash
python3 scripts/rsi_event_study.py --datalen 800 --dump-bars reports/rsi-bars-YYYY-MM-DD.json
python3 scripts/rsi_evidence.py manifest --snapshot reports/rsi-bars-YYYY-MM-DD.json --out reports/....manifest.json
python3 scripts/rsi_evidence.py pack --snapshot reports/rsi-bars-YYYY-MM-DD.json --out-dir reports/evidence
```

真实快照 + manifest + 报告可以作为一个外部 evidence pack 交付；仓库只保留
`docs/design/rsi-decision.json` 的结论与 sha256，不在 git 中存原始行情。

## 重新生成

```bash
python3 scripts/dev/gen_rsi_synthetic_fixture.py
```

生成器固定种子、固定起点、`gzip mtime=0`，重复生成应得到同一文件。

## Baostock 双池（canonical OOS）

`baostock_core.json.gz` / `baostock_extended.json.gz` 由
`scripts/dev/fetch_rsi_baostock.py` 生成：

- 数据源 Baostock（BSD-3，允许随仓库分发），`adjustflag=2`（前复权）；
- 两池各 31 只、互不重叠，2023-08-14→2026-12-01，799 根/股；
- 每只标的元数据带 `"source": "baostock"`、`"adjust": "qfq"`。

```bash
python3 scripts/rsi_iteration.py \
  --bars-json tests/fixtures/rsi/baostock_core.json.gz \
  --bars-json tests/fixtures/rsi/baostock_extended.json.gz \
  --check --strict
```

这两份快照是 `docs/design/rsi-decision.json` 的 canonical 证据；腾讯/东财快照受协议
限制，只能外置为 evidence pack 做交叉复核。

### 扩展池（更长窗口 · 含退市股）

`baostock_expanded.json.gz` 是第三个独立池（`scripts/config/rsi_pools.json::pools.expanded`）：
32 只标的（24 只多行业现役股 + 8 只退市股），窗口 2016-01-04→2026-12-02（最长 2651 根），
其中退市股数据截止于退市日，用于缓解幸存者偏差与单 regime 依赖。生成方式：

```bash
# 默认起止取 rsi_pools.json 的 window.start / window.end（可用 --start/--end 覆盖）
python3 scripts/dev/fetch_rsi_baostock.py --pool expanded \
  --out tests/fixtures/rsi/baostock_expanded.json.gz
```

扩展池不改变 canonical 双池记录（`docs/design/rsi-decision.json`），但可直接作为第三池
参与验证：

```bash
python3 scripts/rsi_walk_forward.py \
  --bars-json tests/fixtures/rsi/baostock_core.json.gz \
  --bars-json tests/fixtures/rsi/baostock_extended.json.gz \
  --bars-json tests/fixtures/rsi/baostock_expanded.json.gz

python3 scripts/rsi_iteration.py \
  --bars-json tests/fixtures/rsi/baostock_core.json.gz \
  --bars-json tests/fixtures/rsi/baostock_extended.json.gz \
  --bars-json tests/fixtures/rsi/baostock_expanded.json.gz \
  --out-md /tmp/rsi-3pool.md --out-json /tmp/rsi-3pool.json
```

> 退市股标记：快照元数据 `delisted: true`；`rsi_walk_forward._pool_meta` 会统计
> `delisted_count` 并写入报告（含退市股 N 只）。

### 定时自动刷新

`.github/workflows/rsi-refresh.yml` 每周五收盘后（北京时间 18:30，另支持手动 `workflow_dispatch`）调用
`scripts/dev/rsi_refresh.py --commit --push --auto-apply-config`，自动抓取
core/extended/expanded 快照、重跑 `rsi_iteration --update-record --require-clean`、
严格复核，并在满足门禁时自动应用 `rsi.yaml` 开关（规则见
`docs/design/rsi-evidence-loop.md` §10）。本地调度槽位 `rsi_refresh`（工作日 18:35）
以 `--pull --commit --push --auto-apply-config` 运行同一脚本作为本地兜底。本地可先预览：

```bash
python3 scripts/dev/rsi_refresh.py --dry-run
```

测试见 `tests/unit/test_rsi_automation.py`。

多池必须独立：各池 sha256 / 股票宇宙指纹互异、任两池 Jaccard < 0.8，否则 `run_pools`
在跑池前直接拒绝（exit 2）。记录 schema v3 起含 H2 时间分段（`scoring_gate.time_split`），schema v4 起含主假设聚类 q_cluster；
发布前用 `--require-clean` 生成记录（dirty 工作区 exit 2）。canonical 记录可用下面的命令重新生成
（`history` 会追加一条）：

```bash
python3 scripts/rsi_iteration.py \
  --bars-json tests/fixtures/rsi/baostock_core.json.gz \
  --bars-json tests/fixtures/rsi/baostock_extended.json.gz \
  --update-record docs/design/rsi-decision.json \
  --out-md reports/rsi-iteration-YYYY-MM-DD.md \
  --out-json reports/rsi-iteration-YYYY-MM-DD.json
```
