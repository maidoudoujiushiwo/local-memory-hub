# 给 AI 装一个本地大脑

你让 Agent 接手一个项目，它能找回上次的决定，还是只会给出一段像是记得的回答？Local Memory Hub 从本机 Markdown 或 Obsidian 笔记里找出处，并把**搜索得到的证据、经你批准的记忆、仍在进行的待办**交给 Agent。

> 试着问：「离线索引怎么处理变更？给我原文和行号。」

## 给 Agent 的三样东西

**查得到原文。** 每条检索结果附文件路径和行号。SQLite FTS5 用中文二元组和三元组匹配原词。可选的 CPU BGE 模型补充语义检索，两路结果通过倒数排名融合（RRF）合并。

**带得走的交接包。** 给出当前任务和项目范围，系统就把相关记忆、最多 10 条未完成待办和证据摘录装进 Markdown。默认硬上限为 **1,500 个估算 Token**，记忆最多占 30%，待办最多占 15%。证据摘录沿原文行边界裁剪。

**需要你确认的记忆。** Agent 可以提出候选，SQLite authorizer 会把该连接的写操作限制在待审核队列，连触发器对长期记忆表的写入也会被拦截。审核规则标出讨论稿、条件句、旧版本和撤回记录。你可以在本机审核台批准符合条件的条目，或把待办转为独立任务。

## 两分钟跑通一个例子

需要 **Python 3.11+**，且 Python 自带的 SQLite 支持 FTS5。在仓库根目录运行以下命令。默认模式使用 Python 标准库，随附四份只读的虚构 Markdown，初次运行无需联网或下载权重。

~~~sh
python -B app.py
~~~

打开 [本机审核台](http://127.0.0.1:8765)，选择「星海助手」，输入「离线索引 蓝灯校准」。先核对原文和行号，再点击「整理背景并生成任务包」。本地状态保存在 `data/memory_hub.sqlite3`，任务包由你检查并手动复制。

## 接到你常用的 Agent

Antigravity、Codex、Claude Code、Cursor 和 WorkBuddy 的配置见 [MCP 接入指南](docs/mcp_setup.md) 和 [JSON 模板](docs/mcp_client_config.example.json)。MCP 与网页审核台可以独立运行，指向同一配置时共享索引、任务和审核状态。MCP 使用 UTF-8 stdio，标准输出只传 JSON-RPC。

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

## Try it in two minutes

Use **Python 3.11+** with SQLite FTS5 enabled. Run the command below from the repository root. The default setup uses only the Python standard library and ships four fictional, read-only Markdown notes. The first run works offline without model weights.

~~~sh
python -B app.py
~~~

Open [the local review UI](http://127.0.0.1:8765), select `星海助手` (Star Atlas Assistant), and search for `离线索引 蓝灯校准`. Check the excerpts and line numbers, then click the handoff button. Local state is stored in `data/memory_hub.sqlite3`. You review and copy the pack yourself.

## Connect your agent

See the [MCP setup guide](docs/mcp_setup.md) and [JSON template](docs/mcp_client_config.example.json) for Antigravity, Codex, Claude Code, Cursor, and WorkBuddy. MCP and the review UI run independently and share the index, tasks, and review state when they use the same configuration. MCP uses UTF-8 stdio and reserves stdout for JSON-RPC.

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
