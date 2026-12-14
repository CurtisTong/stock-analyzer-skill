# graphify 上游 issue 草稿：`--update` 重抽文档时误触 #479 缩水保护

> 用途：可直接粘贴到 [graphify 仓库](https://github.com/safishamsi/graphify) 的 issue。
> 本文记录本仓（stock-analyzer-skill）2026-12-03 两次实跑证据，供复现对齐。
> 结论状态：**根因已定位到源码行**（`build.py:3462-3469` 写入、`export.py:352` 读取），
> 影响面与修法建议见下文；未验证的是「上游是否已在新版本修复」。

## 环境

| 项 | 值 |
|---|---|
| graphifyy | 0.9.119 |
| 调用方式 | `/graphify --update`（skill 文档中的增量 runbook） |
| 图规模 | 16k 节点 / 29k 边，`directed=False` |
| 语料 | 849 文件（代码 + Markdown 文档） |

## 现象

变更集**只含代码**时，`--update` 正常。变更集**含文档**（`.md`）时，收尾的
`to_json()` 拒绝写盘：

```
[graphify] WARNING: Refusing to overwrite — saved semantic node(s) are missing
from the new graph: claude_rsi_pipeline, claude_oos_validation, ...
```

被点名的节点**其源文件在本轮被完整重抽**，且整图节点数是**净增长**的：

| 实跑 | 变更集 | 被点名节点 | 是否都来自本轮重抽文件 | 节点净变化 |
|---|---|---|---|---|
| 2026-12-03 #1 | 79 文件（45 code + 24 docs） | 150 | 是（0 例外） | +684（15,725 → 16,409） |
| 2026-12-03 #2 | 3 文件（2 code + `CLAUDE.md`） | 11 | 是（0 例外） | +41（16,409 → 16,450） |

差异只在文档：**代码文件的 AST 节点 ID 稳定**，重抽后 ID 不变，保护不触发；
**文档的概念节点 ID 由 LLM 命名**，同一段落重抽常得到不同 ID（旧 `claude_rsi_pipeline`
→ 新 `claude_rsi_pipeline` 之外的 43 个新节点），于是旧 ID 全部被判为「丢失」。

## 复现

```bash
# 1. 建图（任一含 Markdown 的仓库）
/graphify .

# 2. 只改一个 .md 文档（例如 README 增删一节），然后按 skill 的 --update runbook 执行
/graphify --update
# → to_json() 打印 Refusing to overwrite，graph.json 不更新
```

最小化：不需要 16k 节点；任何「文档重抽后 concept 节点 ID 变化」的仓库都能触发。

## 根因

`build_merge()` 会把本轮被替换的源文件记在图对象上：

```python
# graphify/build.py:3462-3469
_replaced_sources = { ... }
if _replaced_sources:
    G.graph["_replaced_sources"] = sorted(_replaced_sources)
```

`to_json()` 依赖它来豁免这些文件的旧节点：

```python
# graphify/export.py:352
replaced_sources = set(G.graph.pop("_replaced_sources", None) or ())
# graphify/export.py:409
missing = _lost_saved_semantic_nodes(
    existing_nodes, new_node_list, replaced_sources, folded, dedup_remap=dedup_remap,
)
```

但 `--update` 的公开 runbook 在 `build_merge()` 与 `to_json()` 之间做了一次
**JSON 往返**：

```
build_merge() -> .graphify_extract.json {nodes, edges, hyperedges}
              -> build_from_json() -> G' -> to_json()
```

`_replaced_sources` 是 `G.graph` 上的图级元数据，**没有写进 sidecar**，往返后即丢失；
`to_json()` 拿到的是空集合，于是所有被重抽文档的旧节点都被当成真丢失。

顺带一个命名线索：`_lost_saved_semantic_nodes()` 的形参叫 `deleted_sources`
（语义是「用户删掉的文件」），`export.py` 却把 `replaced_sources` 传进去 —— 两个概念
共用一条豁免通道，容易在后续重构中继续丢信号。

## 期望行为

重抽文档导致的 concept ID 变更，应当被识别为「替换」而非「丢失」：图是净增长的，
且每个被点名节点的 `source_file` 都在本轮 `detect_incremental().new_files` 里。
当前的守卫在语义上是对的（防止静默丢数据），只是**信号在管道里掉了**。

## 建议修法（任选其一）

1. **把信号写进 sidecar**（改动最小）：`build_merge()` 的产物额外写
   `"replaced_sources": [...]`，`build_from_json()` 读回后塞进 `G.graph`。
2. **去掉往返**：runbook 直接复用 `build_merge()` 返回的 `G` 进入 Step 4
   （聚类/分析本就只依赖图对象），不再落盘再重建。
3. **换判据**：`_lost_saved_semantic_nodes()` 除 `replaced_sources` 外，再接受本轮的
   `changed_sources`（`detect_incremental` 已经算出来了），二者并集用于豁免。

## 当前 workaround

每次被拒后人工核验，再 `force=True`：

```python
missing = _lost_saved_semantic_nodes(old_nodes, new_nodes, set(), {}, dedup_remap=None)
dispatched = {rel(f) for t, fl in inc["new_files"].items() for f in fl}
assert all(rel(n["source_file"]) in dispatched for n in missing)  # 0 例外才放行
to_json(G, communities, path, force=True)
```

本仓已按此流程执行两次，均有完整核验记录（`force` 的理由写入 commit message）。
代价是：skill 文档明确写「不要强行越过缩水保护」，而这条路径把用户逼到每天做一次
人工裁决 —— 文档更新频繁的仓库尤其难受。
