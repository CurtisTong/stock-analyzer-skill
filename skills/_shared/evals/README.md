# Skill 触发评估集（Description Eval）

`trigger_queries.json` 用于评估 description 的触发准确性，按 agentskills 社区做法：

- 每个 split 20 条（10 条正例 + 10 条近义负例或越界例），覆盖 12 个 skill 的典型口语与边界请求；
- 每条查询运行 `runs_per_query=3` 次，正例触发率 ≥ `pass_threshold=0.5` 才算通过，负例要求目标 skill 触发率 < 0.5；
- **train** 用于修改 description 时定位误触发/漏触发，**validation** 仅用于最终验收，避免对 validation 过拟合；
- 修改任一 skill 的 description 后，至少运行 `--check-dataset` 并在可用环境执行真实 runner（需要本机 `claude` CLI）。

## 用法

```bash
# 仅校验数据集结构与覆盖（离线，CI 可跑）
python3 scripts/dev/eval_skill_triggers.py --check-dataset

# 用真实 Claude Code 会话评估 train / validation（每条跑 3 次）
python3 scripts/dev/eval_skill_triggers.py --run --split train
python3 scripts/dev/eval_skill_triggers.py --run --split validation --out /tmp/trigger-report.json
```

## Claude Code 插件 eval（可选 nightly）

- 仓库提供 `.github/workflows/skill-eval-nightly.yml`（每周一北京时间 03:00 / `workflow_dispatch`）：仅在配置 `ANTHROPIC_API_KEY` secret 时安装 Claude CLI 并跑 `--run --split validation --out trigger-eval-report.json`，缺 secret 自动跳过，不阻塞 PR，结果作为 artifact 保留。
- 具备 Claude Code 环境的维护任务也可使用官方 `claude plugin eval` 写 `tool_used: Skill` grader 做同类回归；本项目离线 CI 只跑 `--check-dataset`，真实模型评估结果不在本地写入持仓/校准数据。
