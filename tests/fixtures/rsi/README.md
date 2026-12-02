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

`--fixture` 的完整输出见 `synthetic_record.json`；`synthetic_decision.json`
只保留 CI 需要断言的稳定字段（hash/状态/模式）。任何代码改到「同一输入产生不同决策」
都会让 CI 失败。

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
