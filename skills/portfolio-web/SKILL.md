---
name: portfolio-web
description: 启动或排查本地持仓 Web 录入服务，说明 HTTP API、鉴权与虚拟持仓。普通持仓查询和健康检查用 portfolio，自然语言记账用 portfolio-natural。
version: 1.40.1
allowed-tools: Bash(python3 scripts/portfolio_web.py *) Bash(curl -X POST http://127.0.0.1:8765/api/positions *) Bash(curl -X GET http://127.0.0.1:8765/api/*) Bash(lsof -i:8765 *) Read(./scripts/data/portfolio.json) Read(./workflow.md) Read(./skills/_shared/references/*.md) Bash(stock-analyzer scripts/portfolio_web.py *)
---

# Portfolio Web Service

> 运行目录：脚本默认在包根目录（含 `scripts/` 与 `skills/`）执行；若 cwd 不在包根目录（Claude Code 插件/全局安装），改用 `stock-analyzer scripts/<name>.py ...`（launcher 会解析真实包根目录），或在确认包根目录后再运行脚本。完整约定见 [脚本目录](../_shared/references/script-catalog.md)。

持仓 Web 录入子服务。本文档从 `/portfolio` 拆分，仅覆盖 Web 相关操作。

> 本 skill 是 `/portfolio` 的 **Web HTTP API 子模块**（`scripts/portfolio_web.py` 监听 :8765），非独立 CLI 进程；持仓 CRUD 主流程见 [`/portfolio`](./../portfolio/SKILL.md)，NL → 命令映射见 [`/portfolio-natural`](./../portfolio-natural/SKILL.md)。

## Usage

```text
/portfolio-web                             # 启动 Web 服务（默认 127.0.0.1:8765）
/portfolio-web --port 9000                 # 指定端口
/portfolio-web --no-open                   # 启动后不自动打开浏览器（默认自动打开）
/portfolio-web --virtual                   # 启动虚拟持仓模式（portfolio_virtual.json）
```

## API 端点

所有端点需 Bearer 认证（除 `/api/health`）：

- `POST /api/positions` - 执行持仓与自选变更动作（`add_position`/`update_position`/`reduce_position`/`remove_position`/`add_watch`/`update_watch`/`remove_watch`）
- `GET /api/positions` - 查询当前持仓
- `GET /api/positions/<code>` - 查询单只持仓
- `GET /api/trades` - 查询交易日志
- `GET /api/health` - 健康检查（免认证）
- HTTP `DELETE` 动词一律 405（变更均通过 `POST /api/positions` 携带 `action` 字段或 `/portfolio` CLI 执行）

完整 CRUD 操作见 [`/portfolio`](../portfolio/SKILL.md)。

## 鉴权（Bearer Token）

curl / 脚本调用必须带 `Authorization: Bearer <token>`，token 位于
`~/.config/stock-analyzer/portfolio_web.token`（首启自动生成，0600 权限）：

```bash
TOKEN=$(cat ~/.config/stock-analyzer/portfolio_web.token)
curl -X POST http://127.0.0.1:8765/api/positions \
  -H "Authorization: Bearer $TOKEN" -H "Content-Type: application/json" \
  -d '{"action":"add_position","code":"sh600989","name":"宝丰能源","cost":18.5,"quantity":1000}'
```

页面导航可用 `?token=<token>` query 参数；同源浏览器请求放行 Origin
（跨站 Origin 拒绝 403，公网绑定 `--allow-public-bind` 时 Origin 退位、
全程仍强制 Bearer）。

## Instructions

使用中文输出。Web 服务依赖 `scripts/data/portfolio.json` 中的持仓数据。
同时只允许一个实例占用端口（`lsof -i:8765`）。

输出遵循统一模板：首行为服务状态，尾行为端口 + 数据时间戳。详见 `../_shared/references/output-template.md`。

## Guardrails

- 持仓数据修改须走 `PortfolioManager` API，不要直接编辑 JSON
- 并发写入冲突时使用锁机制（详见 `scripts/portfolio/manager.py`）
- `--virtual` 模式数据存 `portfolio_virtual.json`，不污染主仓
- 仅允许 `GET`/`POST`（HTTP `DELETE`/`PUT` 请求恒 405）；批量或脚本维护持仓推荐用 `/portfolio` CLI

## 免责声明与数据边界

> 📜 **免责声明**：本工具非证券投资咨询业务持牌机构，输出为数据汇总与个人研判参考，**不构成投资建议**。投资有风险，决策需谨慎；任何买卖/止损/仓位结论都需用户自行复核并承担后果。

持仓数据边界（README 口径）：

- 持仓记录为**本地 JSON**（`scripts/data/portfolio.json`；`--virtual` 模式写 `portfolio_virtual.json`，与实盘隔离），不进入任何远端数据库；请勿把它提交到公开仓库或分享给他人。
- Web 服务默认只监听 `127.0.0.1:8765` 并强制 Bearer 认证；`--allow-public-bind` 仅放开 Origin 校验，仍强制 token，公网暴露风险由使用者承担。
- 本服务不向任何第三方外发持仓数据：持仓只写入本地 JSON，无消息推送通道。
- API 返回值是数据汇总，不构成交易指令；本服务不连接券商、不代下单。
