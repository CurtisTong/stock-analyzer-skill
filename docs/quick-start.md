# 快速入门

本指南带你完成安装、检查行情连接，并在对话中查看第一份市场快评。全程无需录入持仓。已经安装好客户端技能的用户可以直接跳到[验证安装](#验证安装)。

## 前置条件

- 准备 **Python 3.11 或更高版本**和 **PyYAML 6.0 或更高版本**。查询最新行情需要联网。
- 选择 Claude Code、Codex 或 DeepSeek Harness 作为对话客户端。
- 以下终端示例适用于 macOS 和 Linux，使用 Git 下载项目。

**命令在哪里输入？** `python3`、`git` 和 `./install.sh` 在终端执行。以 `/` 开头的技能命令在客户端对话框中输入。

## 安装

### 下载项目并准备 Python 环境

在终端检查 Python 版本。版本低于 3.11 时，请先安装新版 Python，再用新版解释器创建虚拟环境。

```bash
python3 --version
```

首次下载项目时执行以下命令。已有仓库的用户直接进入项目根目录即可。

```bash
git clone https://github.com/CurtisTong/stock-analyzer-skill.git
cd stock-analyzer-skill
```

建议用虚拟环境安装依赖，避免影响其他项目。已有可用环境时可以直接激活。

```bash
python3 -m venv .venv
source .venv/bin/activate
python3 -m pip install 'PyYAML>=6.0'
```

后续终端命令都在项目根目录执行。新开终端后，请重新运行 `source .venv/bin/activate`。如果客户端从终端启动，也请在激活环境后启动客户端。

### 在客户端加载技能

按所用客户端选择一种方式。

**Claude Code 或 Codex** 用户可以在终端运行安装脚本。

```bash
./install.sh
```

脚本为 Claude Code 和 Codex 创建项目级和用户级技能链接，检查 DeepSeek Harness 的项目入口，并尝试初始化股票池。安装后重启客户端。如果脚本提示同名文件冲突，请先核对提示中的路径，保留自己的文件。

**Claude Code 插件**用户也可以通过本地插件市场安装。已使用安装脚本的用户无需重复操作。

```bash
claude plugin marketplace add .
claude plugin install stock-analyzer@stock-analyzer-marketplace
```

**DeepSeek Harness** 用户直接打开仓库根目录即可。仓库中的 `.dsh/skills/` 已包含指向 `skills/` 的 12 个入口，无需执行安装脚本。

## 验证安装

### 1. 检查客户端是否识别技能

在对话框输入 `/stock-help`，查看可用命令。通过插件安装时，客户端可能会在命令前加上插件名，请从 `/` 菜单选择对应入口。

### 2. 检查行情连接

在终端查询一只股票。这一步独立于对话客户端，便于区分技能加载问题和行情问题。

```bash
python3 scripts/quote.py sh600989
```

下面节选自一次历史查询，仅用于说明输出格式。

```text
> 数据完整性：ok 1/1 只报价 · 数据源 未记录 · 2026-11-22T08:47
代码         名称               现价     涨跌%      PE    换手%      市值亿
------------------------------------------------------------
sh600989   宝丰能源          20.29     0.0     8.9   0.53  1487.94
```

先看首行。`1/1` 表示请求了 1 只股票，收到了 1 只的报价。再核对代码、名称和时间。即使报价齐全，个别指标仍可能缺失。`N/A` 表示数据不可用，不能按 0 计算。

## 第一个命令

在客户端对话框中输入以下命令。

```text
/market quick
```

先看主要指数涨跌，再看上涨和下跌的股票各有多少，最后查看哪些板块领涨或领跌。例如，指数上涨但下跌的股票更多，说明涨势集中在部分股票。若报告缺少涨跌家数，就无法据此判断涨势是否普遍。

接下来按问题选择一条命令即可。

| 想了解什么 | 在对话框输入 | 阅读重点 |
| --- | --- | --- |
| 已有持仓有哪些风险 | `/portfolio health` | 核对账户类型、报价覆盖和持仓集中度。示例持仓不能代表个人账户 |
| 某只股票有哪些值得关注的变化 | `/stock sh600519 quick` | 查看关键依据、主要风险和后续观察条件 |
| 哪些证据支持或反驳当前判断 | `/stock sh600519 full` | 逐项查看基本面、估值、技术面、板块和风险收益比 |
| 如何理解市盈率 | `/learn 什么是 PE` | 了解计算方法、适用范围和常见误读 |

也可以直接说“请比较贵州茅台和五粮液的估值，说明两家公司的数据是否可比”。技能沿用当前会话模型。更多示例见[使用者指南](user-guide.md)。

## 初始化股票池

股票池是筛选时使用的证券清单。只查单股行情时可以跳过这一步。安装脚本会尝试初始化，首次筛选时也会检查股票池是否就绪。

| 需要做什么 | 在对话框输入 | 说明 |
| --- | --- | --- |
| 检查并初始化板块股票池 | `/screener init` | 已有可用数据时跳过 |
| 离线初始化 | `/screener init default` | 使用内置清单，无需 API 密钥 |
| 更新板块清单 | `/screener init force` | 尝试联网刷新，若改用预置数据，请核对输出中的来源 |
| 准备全市场筛选 | `/screener init full-market` | 另建全市场股票池，筛选时还需指定 `--full-market` |

离线清单只提供股票代码和板块范围。最新报价、财报和市场涨跌仍需通过相应数据源获取。

## 常见问题

### 终端提示 Python 版本过低或找不到 yaml

在运行脚本的同一终端检查解释器路径、版本和依赖。

```bash
python3 -c 'import sys; print(sys.executable, sys.version)'
python3 -m pip show PyYAML
```

如果解释器路径与预期不符，先激活项目虚拟环境。缺少 PyYAML 时，执行 `python3 -m pip install 'PyYAML>=6.0'`。如果安装脚本之前跳过了股票池初始化，补装依赖后可运行 `/screener init`。

### 安装脚本提示权限不足

确认当前目录中有 `install.sh`。若文件缺少执行权限，可用 `bash install.sh` 运行。

### 客户端找不到命令

- **Claude Code 或 Codex** 用户先重启客户端。若通过脚本安装，检查 `~/.claude/skills/` 或 `~/.codex/skills/` 中的链接是否指向当前仓库。若通过插件安装，用 `claude plugin list` 检查插件状态。
- **DeepSeek Harness** 用户确认打开的是仓库根目录。运行 `ls -l .dsh/skills/`，检查 `stock` 等链接是否指向 `../../skills/stock` 等对应目录。

### 行情为空或提示数据缺失

1. 核对交易所和证券代码。例如，贵州茅台为 `sh600519`，五粮液为 `sz000858`。
2. 在终端执行 `python3 scripts/monitor.py --sources`，检查数据源配置和暂停请求的状态。此命令不联网。
3. 执行 `python3 scripts/monitor.py --probe --code 600519 --domain quote`，实际请求报价。检查日线或财报时，将 `quote` 换成 `kline` 或 `finance`。
4. 如果请求仍失败，保留命令、报错和查询时间，隐去账户信息和密钥后再[提交问题](https://github.com/CurtisTong/stock-analyzer-skill/issues)。

### 如何进一步检查安装环境

开发者可以运行 `python3 -m unittest tests.contracts.test_dsh_skill_support -v` 检查 DeepSeek Harness 的技能入口。需要同时检查外部接口和本地 Web 服务时，在项目根目录执行 `./tests/smoke_test.sh`。这项测试需要网络连接。

## 免责声明

本工具仅供学习和研究参考，不构成投资建议。公开数据可能缺失或延迟，模型判断也可能出现偏差。投资有风险，决策需谨慎。
