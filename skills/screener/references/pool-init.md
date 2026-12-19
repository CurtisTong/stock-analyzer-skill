# 股票池自动初始化

> 从 `SKILL.md` 拆分，按需加载。初始化/刷新股票池或 `/screener init` 前读取。

**每次运行 screener 前自动执行**，无需用户手动 init。检测股票池是否已初始化，未初始化时自动使用预置数据（离线可用，30 秒内完成）。

**自动检测逻辑（Claude 执行）**：检查 `scripts/data/sector_stocks.json` 是否就绪（存在且 ≥10 个板块、≥100 只股票）。

1. 已就绪 → 直接进入 Step 0（跳过初始化）。
2. 未就绪 → 输出 `⏳ 正在加载 A 股数据（离线预置，约 10 秒）...`，运行 `python3 scripts/init_pool.py --default`，完成后继续 Step 0。
3. 初始化失败 → 提示用户手动运行 `/screener init` 并终止。

**用户显式调用 `init` 子命令时：**

```bash
python3 scripts/init_pool.py                # 检测并初始化（已有数据则跳过）
python3 scripts/init_pool.py --force        # 强制重新初始化
python3 scripts/init_pool.py --default      # 使用预置默认数据（离线可用）
python3 scripts/init_pool.py --full-market  # 初始化全市场 A 股池（约 5000 只）
python3 scripts/init_pool.py --top 30       # 每板块取 Top 30
```

初始化成功后展示摘要：每板块股票数量和总计。无需配置即可使用（内置预置数据），API 失败自动 fallback。
