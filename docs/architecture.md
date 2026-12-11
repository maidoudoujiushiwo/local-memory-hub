# Local Memory Hub 的数据流与信任边界
# Local Memory Hub data flow and trust boundaries

## 从 Markdown 到交接包
## From Markdown to a handoff pack

1. **索引。** 扫描配置的 Markdown 根目录，用修改时间和大小筛选变化，再用 SHA-256 校验内容。来源被删除时软删除记录并清理检索片段。内容相同的可用副本中，检索优先引用只读来源。
2. **检索。** 用 SQLite FTS5 搜索原词。BGE 向量可用时，用倒数排名融合（RRF）合并词法与语义结果。可在检索时指定项目及是否包含历史资料。
3. **打包。** 将来源摘录、已批准的记忆和当前项目待办写入 Markdown。默认硬上限为 1,500 个估算 Token，记忆最多占 30%，待办最多占 15% 且至多 10 条，可选本地摘要最多占 15%。检索证据沿原文行边界裁剪。

1. **Index.** Scan configured Markdown roots, using modification time and size to detect changes and SHA-256 to check content. Deleting a source soft-deletes its record and removes indexed passages. When identical copies are available, retrieval prefers the read-only source.
2. **Retrieve.** Search with SQLite FTS5. When BGE embeddings are available, reciprocal rank fusion (RRF) combines lexical and semantic results. The caller can specify a project and choose whether to include historical documents.
3. **Compile.** Write source excerpts, approved memories, and active project tasks to Markdown. The default hard cap is 1,500 estimated tokens, with up to 30% for memories, up to 15% for at most 10 tasks, and up to 15% for an optional local summary. Evidence is trimmed at source-line boundaries.

默认快路径无需生成模型。启用摘要后，选中的证据会发给配置中的本机模型服务。配置未提供模型或向量不可用时，词法检索仍可工作。云端交接文本由使用者检查并手动发送。

The default fast path runs without a generative model. Optional summaries send selected evidence to the configured local model endpoint. Lexical retrieval remains available without embeddings or a model endpoint. The user reviews and sends any cloud handoff manually.

## 一条候选如何变成记忆或任务
## How a proposal becomes a memory or a task

`memory_propose_write` 在独立连接上安装 SQLite `set_authorizer`，只允许直接向 `review_items` 插入，SQL 将状态固定为 `pending_review`。该连接上的触发器也不能写入 `memories` 或 `tasks`。审核规则提供准入标记，批准仍由本机审核台完成。待办可转成任务，由事务和唯一索引保证重复点击只返回同一任务。

`memory_propose_write` installs a SQLite authorizer on a dedicated connection. It allows direct inserts only into `review_items`, and the SQL fixes each new item’s status to `pending_review`. Triggers on that connection cannot write to `memories` or `tasks`. Rules flag eligible entries, and approval happens in the local review UI. Pending actions can become tasks, with a transaction and a unique index making repeat clicks return the same task.

| 表 / Tables | 保存内容 / Purpose |
| --- | --- |
| `sources`, `chunks`, `chunks_fts`, `chunk_embeddings` | 来源、项目、内容哈希、行区间、词法索引和可选向量 / Source metadata, projects, hashes, line ranges, lexical index, and optional vectors |
| `review_items` | 逐字证据、分类、日期、准入标记和审核状态 / Verbatim evidence, category, date, eligibility, and review status |
| `memories` | 经确认的记忆和更正历史，旧版本标记为 `corrected` / Approved memories and corrections, with prior versions marked `corrected` |
| `tasks` | 项目待办及来源，`open → doing → done/dropped`，也可直接取消未开始的任务 / Project tasks and provenance, with `open → doing → done/dropped` and cancellation before work starts |
| `handoffs`, `interactions` | 交接记录、来源与预算，以及本机网页问答 / Handoff records with sources and budgets, plus local web interactions |

模型提供的 `source_ref` 是文本标签；使用者带回并归档的结果会获得落盘 Markdown 的路径与实际行号。

A model-provided `source_ref` is a text label. A result archived by the user gets the path and actual line numbers of the saved Markdown file.

## 谁可以访问数据
## Who can access the data

审核台只绑定环回地址，并检查 Host 和浏览器 Origin。本机 HTTP 权限或数据库文件权限与 MCP 审核连接权限不同，应按本机信任范围管理。MCP 搜索和任务包会遮盖常见手机号、邮箱、证件号与密钥。连接云端客户端时，服务返回的文本由该客户端进一步处理，外发前应检查全文。

The review UI binds to loopback and checks the HTTP Host and browser Origin. Direct local HTTP and database access have a different trust boundary from the MCP review connection. MCP search and handoff Markdown mask common phone numbers, email addresses, ID numbers, and keys. A cloud-backed client can process the text it receives, so review the full material before sharing it.

查看 [五个工具的使用示例](mcp_setup.md)。

See [examples for all five tools](mcp_setup.md).
