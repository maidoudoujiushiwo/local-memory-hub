# 给 AI 装一个本地大脑

你让 Agent 接手一个项目，它能找回上次的决定，还是只会给出一段像是记得的回答？Local Memory Hub 从本机 Markdown 或 Obsidian 笔记里找出处，并把**搜索得到的证据、经你批准的记忆、仍在进行的待办**交给 Agent。

> 试着问：「离线索引怎么处理变更？给我原文和行号。」

## 给 Agent 的三样东西

**查得到原文。** 每条检索结果附文件路径和行号。SQLite FTS5 用中文二元组和三元组匹配原词。可选的 CPU BGE 模型补充语义检索，两路结果通过倒数排名融合（RRF）合并。

**带得走的交接包。** 给出当前任务和项目范围，系统就把相关记忆、最多 10 条未完成待办和证据摘录装进 Markdown。默认硬上限为 **1,500 个估算 Token**，记忆最多占 30%，待办最多占 15%。证据摘录沿原文行边界裁剪。

**需要你确认的记忆。** Agent 可以提出候选，SQLite authorizer 会把该连接的写操作限制在待审核队列，连触发器对长期记忆表的写入也会被拦截。审核规则标出讨论稿、条件句、旧版本和撤回记录。你可以在本机审核台批准符合条件的条目，或把待办转为独立任务。

## 直接在 AI 对话里用 MCP

准备支持 SQLite FTS5 的 Python 3.11+，把仓库下载到运行客户端的电脑。**由 MCP 客户端启动本地进程。** 查原文、生成交接包、提交审核候选都可以在对话里完成。默认配置挂载四份虚构 Markdown，试用无需下载模型。

以 Codex CLI 为例，把 `<REPO_DIR>` 换成仓库的绝对路径：

~~~sh
codex mcp add local-memory-hub -- python -B "<REPO_DIR>/mcp_server.py"
codex mcp list
~~~

Codex 桌面、Antigravity、Claude Code、Cursor 和 WorkBuddy 可参考 [MCP 接入指南](docs/mcp_setup.md) 和 [JSON 配置模板](docs/mcp_client_config.example.json)。客户端要能在挂载资料的环境运行本地 stdio 进程。配置好后，开一个对话试这两句：

> 用 local-memory-hub 查星海助手的离线索引怎么更新，给我原文和行号。
>
> 用 local-memory-hub 把查到的决定整理成星海助手的交接包，上限 1,500 Token。

要写入长期记忆，先让 Agent 提交候选。只有到人工批准这一步，才打开本机审核台。在仓库根目录运行 `python -B app.py`，并使用与 MCP 相同的配置。

## 换成自己的笔记

将 [示例配置](config.example.json) 复制为 `config.json`，把演示挂载替换成自己的 Markdown 目录，并设置 `readonly: true`。保留可写的 `local_archive`（默认 `data/source`），用于归档手动带回的结果。项目由目录名或 `project_rules` 推断。也可用 `--config <path>` 或环境变量 `LOCAL_MEMORY_HUB_CONFIG` 选择配置。相对路径以配置文件所在目录为准。

如果想按语义查找，下载约 95 MB 的 CPU 权重 [BAAI/bge-small-zh-v1.5](https://huggingface.co/BAAI/bge-small-zh-v1.5)。向量准备期间仍可使用 FTS5。另可通过 `model_base_url` 接入本机兼容 Chat Completions 的服务，按需生成摘要，参数见 `python -B run.py --help`。

~~~sh
python -m pip install -r requirements-vector.txt
python -B scripts/download_bge_model.py
~~~

## 为什么把证据查找和答案生成分开

早期 CPU 实验中，1.7B 小模型强制生成的答案覆盖了 **41/79 个关键点**。38 个漏掉的关键点中，17 个其实已经出现在模型输入里。混合检索在前八条候选中找到了 **62/79 个证据关键点**，扩展挂载时为 **63/79**，并在 20 道指定来源的题目中都找到了有效引用。这些数字衡量检索和生成两个不同环节。实验细节见 [匿名实验复盘](docs/why-not-lora.md)。

## 验证、架构与许可证

演示笔记与测试语料均为虚构。隐私审计面向干净的发布目录，全量测试使用仓库外的临时数据库。查看 [架构与信任边界](docs/architecture.md) 和 [MIT 许可证](LICENSE)。

~~~sh
python -B scripts/audit_privacy.py
python -B tests/run_all.py
~~~

---

# Local Memory for Your AI

When an agent picks up a project, can it show you what was decided and where it came from? Local Memory Hub searches your local Markdown or Obsidian vault and gives the agent **cited evidence, memories you approved, and tasks still in progress**.

> Try asking: “How does the offline index handle changes? Show me the source and line numbers.”

## What your agent gets

**A source you can open.** Every search result includes a file path and line range. SQLite FTS5 matches Chinese bigrams and trigrams. An optional CPU-based BGE model adds semantic retrieval, and reciprocal rank fusion (RRF) combines the two rankings.

**A handoff you can carry to another agent.** Specify a task and project to compile relevant memories, up to 10 open or in-progress tasks, and source excerpts into Markdown. The default cap is **1,500 estimated tokens**, with up to 30% for memories and 15% for tasks. Excerpts are trimmed at source-line boundaries.

**Memory you approve.** An agent can propose an entry. A SQLite authorizer limits that connection to inserting pending review items, blocking even trigger-based writes to long-term memory. Review rules flag drafts, conditions, superseded versions, and withdrawals. From the local review UI, you can approve eligible entries or turn a pending action into a tracked task.

## Use MCP directly in your AI chat

Use Python 3.11+ with SQLite FTS5, and download the repository to the machine that runs your client. **The MCP client starts the local process.** Search sources, generate handoffs, and queue proposals from the chat. The default config mounts four fictional Markdown notes and works without model downloads.

For Codex CLI, replace `<REPO_DIR>` with the absolute path to your checkout:

~~~sh
codex mcp add local-memory-hub -- python -B "<REPO_DIR>/mcp_server.py"
codex mcp list
~~~

See the [MCP setup guide](docs/mcp_setup.md) and [JSON template](docs/mcp_client_config.example.json) for Codex desktop, Antigravity, Claude Code, Cursor, and WorkBuddy. Your client must be able to run a local stdio process in the environment where the notes are mounted. Once configured, open a chat and try:

> Use local-memory-hub to find how 星海助手 updates its offline index. Give me the original excerpt and line numbers.
>
> Use local-memory-hub to turn that decision into a 星海助手 handoff pack with a 1,500-token budget.

To save a long-term memory, ask the agent to queue a proposal. Open the local review UI when you want to approve one. Run `python -B app.py` from the checkout with the same config as your MCP server.

## Use your own vault

Copy the [example configuration](config.example.json) to `config.json`, replace the demo mount with your Markdown folder, and set `readonly: true`. Keep the writable `local_archive` mount (default `data/source`) for results you bring back manually. Directory names or `project_rules` determine project scope. Select a config with `--config <path>` or `LOCAL_MEMORY_HUB_CONFIG`. Relative paths resolve from the configuration file’s directory.

For semantic search, download the optional [BAAI/bge-small-zh-v1.5](https://huggingface.co/BAAI/bge-small-zh-v1.5) CPU weights (about 95 MB). FTS5 is available while embeddings are built. For optional summaries, set `model_base_url` to a local Chat Completions-compatible endpoint. See `python -B run.py --help` for launcher options.

~~~sh
python -m pip install -r requirements-vector.txt
python -B scripts/download_bge_model.py
~~~

## Why retrieve evidence before generating an answer

In an earlier CPU-only experiment, answers generated by a 1.7B model covered **41/79 key points**. Of the 38 misses, 17 were already in the model input. Hybrid retrieval surfaced **62/79 evidence points** in the top eight results, rising to **63/79** with additional sources, and produced valid citations for all 20 questions with a specified source. These figures measure different stages of the workflow. See the [anonymized experiment notes](docs/why-not-lora.md) for details.

## Verification, architecture, and license

All demo notes and test fixtures are fictional. Run the privacy audit on a clean release checkout. The test suite uses disposable databases outside the repository. See the [architecture and trust boundaries](docs/architecture.md) and the [MIT License](LICENSE).

~~~sh
python -B scripts/audit_privacy.py
python -B tests/run_all.py
~~~
