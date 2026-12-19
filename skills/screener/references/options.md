# Screener 高级选项

> 从 `SKILL.md` 拆分，按需加载。仅在用户需要使用高级过滤/归一化/快照/行业中性化选项时读取。

```text
--full            完整模式：17 列因子详情（--no-chip 为 16 列；默认为精简模式）
--show-sentiment  完整模式下附加个股情绪参考列（仅 --full 生效，详见 ../../_shared/references/strategies.md）
--no-regime       禁用市场状态 overlay（保留 V1 固定权重）
--no-normalize    禁用因子 z-score 标准化（保留 V1 原始分数）
--snapshot        保存本次筛选快照到 data/snapshots/<strategy>/<date>/<hash>.json
--full-market     全市场模式（约 5000 只股票）
--exclude-board   排除指定板块（仅 --full-market 生效，默认排除北交所）
--no-constraints  禁用组合约束（板块集中度 + 趋势降权）
--board-strict    板块模式使用完整阈值硬过滤（CLI 默认按 0.7× 放宽；--no-board-strict 等价默认）
--exclude-sector-momentum 剔除近 5 日板块 ETF 跌幅超阈值的退潮板块标的
--industry-neutral 行业中性化：因子按申万一级近似行业做截面分位排名（行业有效样本 <5 回退全样本；需启用归一化）
```

> 因子数据预热：`dividend`（真实分红）与 `chip`（股东户数）在选股阶段只读本地缓存，不逐股触网；运行 `python3 scripts/refresh_pool.py --refresh-factors` 可批量预热（会联网拉取）。

也可直接用自然语言触发，例如"按成长动量筛资源板块前 5 名"。
