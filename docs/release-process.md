# 发布流程（npm + GitHub Actions）

> 🟢 **一句话**：发版 = 本地一条命令（`scripts/dev/release.py X.Y.Z`）产生版本提交与 tag，GitHub Actions 在 tag push 后自动完成「门禁 → npm 发布 → GitHub Release」；npm 认证优先走 **OIDC Trusted Publishing（无需长期 token）**，仓库 Secret `NPM_TOKEN` 只作为过渡期兜底。
>
> 适用版本：v1.35.0+（发布链路改造见 `.github/workflows/release.yml`）｜最后核对：2026-12-09

---

## 1. 发布物是什么

一次发版会产生/更新 4 件东西，缺一不可：

| 发布物 | 位置 | 由谁产生 | 缺失后果 |
| :-- | :-- | :-- | :-- |
| git tag `vX.Y.Z` | GitHub 仓库 | `scripts/dev/release.py`（本地） | 不触发发布，什么都没发生 |
| npm 包 `stock-analyzer-skill@X.Y.Z` | https://registry.npmjs.org | Actions `publish` job | `npm install -g stock-analyzer-skill` 用户拿不到新版 |
| GitHub Release `vX.Y.Z` | 仓库 Releases 页 | Actions `github-release` job | 用户看不到发版说明 / 下载不到 `.tgz` 附件 |
| CHANGELOG 段 `## [X.Y.Z]` | `CHANGELOG.md`（git tracked） | 发版人整理 + `release.py` 校验 | release validate 门禁拦截（历史事故见 §5） |

GitHub Release 会附上 `npm pack` 产物 `stock-analyzer-skill-X.Y.Z.tgz`：npm 不可用 / 公司内网无法直连 registry 时，可以 `npm install -g ./stock-analyzer-skill-X.Y.Z.tgz` 离线安装。

---

## 2. 一次性前置配置

### 2.1 推荐：npm OIDC Trusted Publishing（无 token）

**为什么**：npm 已停用经典 publish token 并批量撤销（长期 token 是「发版突然 401/404」的头号原因）；OIDC 用 GitHub Actions 的短期身份凭证换 npm 发布权限，不需要在仓库里存任何密钥，并自动生成 provenance（供应链签名）。

配置步骤（包 owner 账号，一次性）：

1. 登录 https://www.npmjs.com → `Packages` → `stock-analyzer-skill` → `Settings` → `Trusted publishing`；
2. 选 `GitHub Actions`，填三件事：

   | 字段 | 值 |
   | :-- | :-- |
   | Organization or user | `CurtisTong` |
   | Repository | `stock-analyzer-skill` |
   | Workflow filename | `release.yml`（**只填文件名**，必须与 `.github/workflows/release.yml` 一致） |
   | Environment | 留空（工作流没有声明 environment） |
   | Allowed actions | **必须勾选 `npm publish`**（`npm stage publish` 恒允许）。2026-09-03 之后新建的配置默认只允许 `npm stage publish`，不勾选的话本工作流直连 `npm publish` 会被拒 |

3. 保存。配置生效后，可以把仓库 Secret `NPM_TOKEN` 删除——工作流会先走 OIDC，成功即结束。
4. ⏰ **2 天首次发布期限**：新建的 trusted publisher 配置必须在 **2 天内完成首次成功发布**，否则配置过期（只能删除重建）。配好后请立刻用 §4 的 `Run workflow` 补发 v1.35.0，不要隔几天再试。

> 也可用 npm CLI 配置（npm ≥ 11.15、本机已 `npm login` 且账号开启 2FA）：
> `npm trust github stock-analyzer-skill --repo CurtisTong/stock-analyzer-skill --file release.yml`
> CLI 同样需要显式允许直接 `npm publish`（参数以 `npm trust --help` / [npm trust 文档](https://docs.npmjs.com/cli/v12/commands/npm-trust) 为准）。

工作流里的约束（改 workflow 时不要破坏，`tests/contracts/test_release_workflow.py` 已锁定）：

- `publish` job 必须有 `permissions: id-token: write`（OIDC 换凭证 + `--provenance` 都依赖它）；
- `actions/setup-node` **不能**配 `registry-url`——它生成的 `.npmrc` 含 `//registry.npmjs.org/:_authToken=${NODE_AUTH_TOKEN}`，token 为空时 npm 会先报 `Failed to replace env in config`，反而挡掉 OIDC 路径；
- 发布前把 npm 升到 `>= 11.5.1`（Node 22 自带 npm 10，OIDC 不识别）；工作流已含升级步骤。

### 2.2 兜底：Granular Access Token

过渡期 / OIDC 尚不可用时的工作流兜底路径：

1. https://www.npmjs.com → `Access Tokens` → `Generate New Token` → `Granular Access Token`；
2. 勾选目标包 `stock-analyzer-skill` 与 `Read and write` 权限（若账号强制 2FA，按 npm 页面提示处理，部分账号需允许该 token 绕过 2FA）；
3. 复制 token，到 GitHub 仓库 → `Settings` → `Secrets and variables` → `Actions` → 新建 `NPM_TOKEN`。

工作流行为：**先试 OIDC，失败才回退 token**。所以「OIDC 配好了但忘了删旧 token」不会挡住发布；「token 过期」也只影响兜底路径。

---

## 3. 常规发版（推荐路径）

### 3.1 准备 CHANGELOG

CHANGELOG bot 会把用户可感知的提交自动汇总到 `[Unreleased]` 段。发版前人工整理：

```markdown
## [Unreleased]

### Added
- ...

### Fixed
- ...
```

改成目标版本段（日期用发版当天）：

```markdown
## [1.36.0] - 2026-12-10

### Added
- ...
```

然后提交这次 CHANGELOG 修改。**为什么先提交**：`sync_version.py --check` 要求「CHANGELOG 最新数字版本段 == package.json 版本」，`release.py` 会在动任何文件前预检，缺段直接退出。

> 也可以先让 bot 汇总：`python3 scripts/dev/gen_changelog.py --append`，再手工把 `[Unreleased]` 改成版本段。

### 3.2 一条命令发版

```bash
# 1) 先演练：只打印计划 + 版本同步预览，不写文件、不 commit、不 push
python3 scripts/dev/release.py 1.36.0 --dry-run

# 2) 正式发版（交互确认后执行）
python3 scripts/dev/release.py 1.36.0

# 兼容旧入口：
./scripts/dev/release.sh 1.36.0
```

`release.py` 固定顺序（任一步失败都会给出明确报错，门禁失败会自动 `git checkout -- .` 回滚版本文件）：

| 步骤 | 实际动作 | 失败行为 |
| :-- | :-- | :-- |
| 0 前置检查 | 工作区干净（只查已跟踪文件）/ 在 `main` / 目标版本 > 当前 / tag 未被占用 / CHANGELOG 段匹配 / 本地 main 不落后 origin | 退出码 2，不动任何文件 |
| 1 bump | `package.json` 版本 | — |
| 2 同步版本 | `scripts/dev/sync_version.py --version X.Y.Z`（pyproject / plugin / marketplace / 12 个 SKILL.md / methodology / README badge+footer / product-architecture / CLAUDE.md / docs/INDEX / 测试常量） | 报错 |
| 3 同步测试常量 | `scripts/dev/sync_skill_test_versions.py`（写模式） | 报错 |
| 4 同步发版日期 | README footer / CLAUDE.md / product-architecture / docs/INDEX 的日期 | 缺文件只跳过，不报错 |
| 5 门禁 | 15 条发版门禁（与 release.yml `validate` 同源，清单见 §5） | 回滚 + 退出码 1 |
| 6 commit | `chore(release): 发布 vX.Y.Z`（只 `git add -u`，不带未跟踪文件） | 报错 |
| 7 tag | annotated tag `vX.Y.Z` | 报错 |
| 8 push | `git push origin main && git push origin vX.Y.Z` → 触发 Release workflow | 报错 |

常用参数：`--dry-run` 演练 / `--yes` 非交互确认 / `--no-push` 只本地准备 / `--skip-gates` 应急跳过门禁 / `--allow-branch` 允许非 main 分支 / `--date YYYY-MM-DD` 覆盖发版日期。

### 3.3 观察发布

- Actions：https://github.com/CurtisTong/stock-analyzer-skill/actions/workflows/release.yml
- 5 个 job：`验证发布条件`（门禁）→ `测试验证`（Py3.11/3.12/3.13 全量）→ `发布到 npm` → `发布后校验`（registry 可见性/provenance，独立于 Release）→ `创建 GitHub Release`；
- 成功后校验：

```bash
npm view stock-analyzer-skill@1.36.0 version
npm audit signatures          # 有 OIDC provenance 时可通过
```

### 3.4 不用脚本的手动流程

```bash
python3 scripts/dev/sync_version.py --version 1.36.0   # 注意：不会改 package.json，需先手动改
python3 scripts/dev/sync_skill_test_versions.py
python3 scripts/dev/sync_version.py --check            # 必须通过
git add -u && git commit -m "chore(release): 发布 v1.36.0"   # 不要 git add -A：工作区常有未跟踪的数据文件
git tag -a v1.36.0 -m "Release v1.36.0"
git push origin main --tags                            # 触发 Release workflow
```

> 不推荐手动流程：v1.34.0 的发布失败就是漏同步测试常量导致的（tag 已推、validate 红、npm 未发布）。`release.py` 的价值就是把这些顺序和门禁固化。

---

## 4. 补发 / 重跑（workflow_dispatch）

**任何「tag 已存在但发布不完整」的场景都不要再打新 tag**，用 Actions 手动触发同一个工作流：

> GitHub → Actions → `Release` → `Run workflow` →
> - `tag`：输入已存在的 tag（如 `v1.35.0`；也可省略 `v` 写 `1.35.0`，工作流会自动补全）
> - `dry_run`：可选，勾选后只跑门禁 + `npm pack` + `npm publish --dry-run`
>
> ⚠️ `dry_run` 只能验证**包内容与版本顺序**，验证不了 OIDC/Trusted Publishing 是否配对：
> npm 对「未认证的 dry-run 发布」返回成功（只打一行 `This command requires you to be logged in ... (dry-run)` 警告），
> 真正的 OIDC 校验只有首次真实 publish 才会发生。首次配置请按 §2.1 核对字段后直接补发。

行为矩阵（validate 会先查 npm 上是否已有该版本）：

| npm 上的版本 | GitHub Release | 重跑结果 |
| :-- | :-- | :-- |
| 不存在 | 不存在 | 正常发布：publish + 创建 Release |
| 已存在 | 缺失 | 跳过 publish（`should_publish=false`），**只补建 Release** |
| 已存在 | 已存在 | publish / release 均合法跳过，流水线绿（幂等，可随时重跑） |
| 不存在，publish 失败 | — | 修认证配置（§2）后重跑同一入口 |
| 不存在，但 npm `latest` 已更高 | 缺失 | 跳过 publish（**不让 latest 回退**），只补 Release；要发新版本走常规发版 |
| — | — | `dry_run=true`：只演练，不发 npm、不建 Release |

补发的典型场景：

1. **npm 发布成功但 GitHub Release 创建失败**（历史上 `publish success / release 失败` 会卡住）→ 重跑只补 Release；
2. **NPM_TOKEN 失效导致 publish 红、Release 未创建**（v1.35.0 的实际情况）→ 配好 OIDC 后重跑，先发 npm 再补 Release；
3. **补发旧版本**（npm `latest` 已是更高版本时）→ 工作流跳过 publish（避免 `latest` dist-tag 回退）、
   只补 GitHub Release；不要在旧 tag 上强行 `npm publish`，需要发布新内容请按常规流程 bump 新版本。
4. **适用范围**：补发只对 **v1.35.0 及之后**的 tag 有效——dispatch 会用该 tag 的内容跑新工作流的
   15 条门禁，而 v1.34.0 及更早的 tag 缺少/late 修正门禁脚本（v1.34.0 的 validate 当时就红过，
   v1.30.0/v1.32.0 甚至没有 `check_docs_links.py`），会在 validate 阶段失败。更早版本缺 npm 包
   只能发新版本覆盖，不要试图补发。

---

## 5. 发布门禁清单

`release.yml` 的 `validate` job 与 CI / pre-commit 对齐的是**漂移门禁**（`scripts/dev/sync_ci_precommit.py --check` 会校验没有漏项），`release.py` 跑同一套命令。black / ruff / mypy / 安装冒烟只在 CI `checks` 跑，不在发版前复刻——打 tag 前请确认 main 的 CI 是绿的：

| # | 门禁 | 脚本 |
| :-- | :-- | :-- |
| 1 | 版本文件一致性 | `sync_version.py --check` |
| 2 | contracts schema | `validate_contracts.py` |
| 3 | SKILL.md 版本与测试常量 | `sync_skill_test_versions.py --check` |
| 4 | skill 数量三处一致 | `sync_skill_count.py --check` |
| 5 | CHANGELOG `[Unreleased]` 唯一 | `gen_changelog.py --check` |
| 6 | allowed-tools 自审计 | `check_allowed_tools.py --ci` |
| 7 | Skill 调度契约自审计 | `check_skill_orchestration.py --ci` |
| 8 | 触发评估数据集校验 | `eval_skill_triggers.py --check-dataset` |
| 9 | 定时调度槽位文档校验 | `gen_scheduling_docs.py --check` |
| 10 | 脚本目录受管区域 | `gen_script_catalog.py --check` |
| 11 | 命令契约 `commands.json` | `gen_script_catalog.py --check-json` |
| 12 | 静默吞错 lint | `lint_silent_excepts.py --strict` |
| 13 | 文档索引相对链接 | `check_docs_links.py --check` |
| 14 | 文档声明数字单源 | `check_doc_numbers.py --check` |
| 15 | CI ↔ pre-commit ↔ release 门禁同步 | `sync_ci_precommit.py --check` |

此外：`测试验证` 跑 Py3.11/3.12/3.13 全量 pytest（覆盖率下限 48）；`publish` 前跑 `npm pack --dry-run` 检查包内容白名单。

> 覆盖率趋势门禁是 CI-only（依赖同 job 的 coverage XML），故意不在发版前复刻，见 `sync_ci_precommit.py` 的 `CI_ONLY_GATES`。

---

## 6. 故障排查与恢复

### 6.1 认证类错误对照

| 症状 | 原因 | 修复 |
| :-- | :-- | :-- |
| `npm error code E401` / `whoami` 401 | `NPM_TOKEN` 已失效/被撤销 | 改用 OIDC（§2.1）或重建 Granular Access Token 并更新 Secret |
| `npm error code E404` + `PUT https://registry.npmjs.org/...` | 未认证的发布请求（空/失效 token 时 registry 用 404 回应） | 同上；OIDC 未配置时优先检查 trusted publisher 绑定 |
| `npm error code ENEEDAUTH` | 没有任何可用凭证 | 检查 `id-token: write` 权限 / OIDC 配置 / `NPM_TOKEN` Secret |
| `Failed to replace env in config: ${NODE_AUTH_TOKEN}` | setup-node 配了 `registry-url` 但没设 token（OIDC 路径被挡） | 删掉 `registry-url`（工作流已如此） |
| `npm error code EOTP` | 账号强制 2FA，token 不能绕过 | 用 OIDC；或建允许绕过 2FA 的 Granular token |
| `403 cannot publish over previously published version` | 该版本已存在 | 正常保护；补发走 §4（会跳过 publish） |
| `provenance attestation` 缺失 | `id-token: write` 缺失 / 仓库私有 | 补权限；私有仓库无法生成 provenance |
| npm 有包、但 GitHub Release 缺失 | 旧版工作流里后置校验因 registry 传播延迟假红，Release job 被跳过（2026-12-09 实际发生） | 在失败 run 点 **Re-run failed jobs**（会重跑 publish + 被跳过的 Release）；或重新 dispatch（npm 已有版本会自动只补 Release） |
| 发布后校验 `发布后校验失败：registry 上找不到` 但 npm 页面已有包 | registry 边缘传播慢于 2 分钟（v1.39.0 实测；publish 与 GitHub Release 已成功） | 工作流等待窗口已放宽到约 5 分钟；历史失败 run 可 Re-run failed jobs，或忽略该后置校验红点并核对 npm/GitHub Release 实际产物 |
| OIDC 已配置但仍 403/404 | Trusted publisher 的 **Allowed actions** 未勾选 `npm publish`（2026-09-03 后新建默认只允许 stage publish） | 到包 Settings → Trusted publishing 编辑，勾选直接发布 |
| 刚配好 trusted publisher 却一直失败 | 超过 **2 天**首次发布期限，配置已过期 | 删除重建，并在 2 天内完成首次发布 |

### 6.2 发布状态恢复矩阵

| tag | npm | Release | 处理 |
| :--: | :--: | :--: | :-- |
| ✅ | ❌ | ❌ | Actions → Run workflow，输入该 tag（自动发 npm + 建 Release） |
| ✅ | ✅ | ❌ | Actions → Run workflow，输入该 tag（自动只补 Release） |
| ✅ | ❌ | ✅ | 少见（Release 先建成功）；重跑补 npm，Release 会按当前 tag 说明更新（幂等） |
| ❌ | ✅ | ✅ | 不可能由本工作流产生（publish 先于 Release）；若人为造成，禁止重复发版，发 patch |
| ❌ | ❌ | ❌ | 正常发版入口：`release.py X.Y.Z` |

### 6.3 回滚 / 撤回

- **npm 版本不可修改**：只能 `npm unpublish stock-analyzer-skill@X.Y.Z`（npm 策略：发布 72 小时内可 unpublish，超时通常只能 `npm deprecate`）；**优先策略是发一个 patch 修正**，不要删历史版本（下游 lockfile 会断）。
- **tag 打错**（还没触发发布前）：本地 `git tag -d vX.Y.Z` 重打；远端 tag 删除需谨慎（`git push origin :refs/tags/vX.Y.Z`），已触发过发布则按 §4 处理。
- **坏包已发布**：`npm deprecate stock-analyzer-skill@X.Y.Z "原因"` + 立刻发 patch；不要尝试覆盖同版本。
- **发布卡住**：`concurrency` 保证同一 tag 串行；若上一次 run 卡在审批/超时，取消后重跑即可（幂等）。

### 6.4 半成品状态的已知限制

- **dispatch 补发的 provenance 记录的是 main，不是 tag**：OIDC/provenance 由触发运行的分支（默认分支 main）
  上下文生成，tarball 内容来自 checkout 的 tag；test job 跑的也是 main 的测试代码。补发能发成功，
  但 attestation 的 `gitCommit` 指向 main HEAD 而非 tag 提交。要求严格一致时，只能基于该版本重新
  bump 发布新版本（tag push 路径）。
- **commit 已落、tag/push 失败**：`release.py` 在 commit 后若 tag 或 push 失败会报错退出。此时不要再次
  跑 `release.py`（目标版本已等于当前版本会被拦）。手工补齐即可：
  ```bash
  git tag -a vX.Y.Z -m "Release vX.Y.Z"      # 若 tag 未创建
  git push origin main && git push origin vX.Y.Z
  ```
  若 tag 已推送但 Actions 失败，走 §4 workflow_dispatch 补发。

### 6.5 本地自查（不发布）

```bash
python3 -m pytest tests/contracts/test_release_workflow.py -q   # 工作流不变量
python3 scripts/dev/release.py 1.36.0 --dry-run                  # 发版预检 + 版本同步预览
npm pack --dry-run                                               # 包内容白名单
```

---

## 7. 版本与 CHANGELOG 规则

- **版本源单一**：`package.json` 的 `version` 是唯一版本源，`scripts/dev/sync_version.py` 同步到 pyproject / plugin.json / marketplace.json / 12 个 SKILL.md / methodology / README / product-architecture / CLAUDE.md / docs/INDEX / 测试常量；`--check` 是发版门禁。
- **SemVer**：用户可见功能 `MINOR`、修复 `PATCH`、破坏性 `MAJOR`；预发布用 `X.Y.Z-rc.N`（当前发布工作流只接受 `vX.Y.Z`，预发布走 npm dist-tag 需另行扩展）。
- **CHANGELOG**：Keep a Changelog 风格；`[Unreleased]` 段最多一个（`gen_changelog.py --check` 拦截重复段），发版时改为 `## [X.Y.Z] - YYYY-MM-DD`。

---

## 8. 变更记录

- **2026-12-09（复核加固）**：独立复核后修正——Trusted publisher 补 `Allowed actions` 与 2 天首次发布期限；`dry_run` 能力边界如实标注；补发范围收敛到 v1.35.0+；发布后校验步骤改为「版本查不到即红」；`--skip-gates` 不再跳过交互确认；`release.py` 修 mypy 返回类型、npm latest 非 semver 降级、单 tag 失败不误报成功；`action-gh-release` 升 v3（v2 已停止维护）。
- **2026-12-09**：发布链路改造——npm 认证改为 OIDC Trusted Publishing 优先 + NPM_TOKEN 兜底；新增 `workflow_dispatch` 补发/重跑与 `dry_run` 演练；GitHub Release 附 `npm pack` tarball；Node 20 → 22（npm ≥ 11.5.1）；`validate`/`publish`/`github-release` 最小权限化；新增一键发版脚本 `scripts/dev/release.py` 与 `tests/contracts/test_release_workflow.py`。背景：npm 侧长期 token 失效，2026-11 起的发布尝试全部失败（v1.32.0 publish 失败、v1.34.0 validate 失败、v1.35.0 publish 失败），registry 上停留在 1.30.0。
