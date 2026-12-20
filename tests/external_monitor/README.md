# 外部 monitor 集成测试（默认不收集）

这 4 个测试模块验证仓库外的个人共享脚本 `stock-team/monitor/`
（`monitor_holdings.py`、`daily_card.py`、`check_holdings.py`、`rebuild_check.py`），
与本仓库运行时不耦合。默认 `pytest tests/` 通过 `norecursedirs` 跳过该目录，
避免干净 checkout 长期出现 4 项模块级 skip。

需要复核外部脚本时可显式指定环境变量与文件运行：

```bash
STOCK_TEAM_MONITOR_DIR=/path/to/stock-team/monitor \
python3 -m pytest tests/external_monitor/test_premarket_price_date.py
```
