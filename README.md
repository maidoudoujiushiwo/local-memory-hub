# 给 AI 装一个本地大脑

**换一个 AI、开一个新对话，项目都能接着做。** Local Memory Hub 让支持 MCP 的 AI 客户端共用你本机的 Markdown 或 Obsidian 笔记、已确认的决定和未完成的任务。先查到「上次定了什么、原文在哪、现在做什么」，需要交接时，再把相关内容装进一份限长的 Markdown。

[开始使用](#接上-mcp就在对话里用) · [Token 实测](#实测同一个接手问题少用-691-的输入-token) · [English](#local-memory-for-your-ai)

## 一个决定，怎么从上个对话传到下个对话

以仓库自带的「星海助手」为例。你换个窗口接手离线索引验收，可以直接问：

> 用 local-memory-hub 查「星海助手」已确认的离线索引更新方式和下一步。给我原文、文件名和行号。

更新记录的[第 10 行](examples/demo_kb/星海助手/2026-11-16-版本更新与待确认.md#L10)写着「用户明确确认：离线索引采用文件变更后局部更新。」[第 14 行](examples/demo_kb/星海助手/2026-11-16-版本更新与待确认.md#L14)接着写「下一步核对回放演练中标记的两个缺页。」拿着这两行，你就能开始验收，也能回原文复核。

| 你要做什么 | 在 AI 对话里怎么做 |
| --- | --- |
| **接上上次的进度** | 调用 `memory_search` 查当前项目，拿回原文摘录、路径和行号。已经登记为任务的行动项可用 `task_list` 查状态。 |
| **让下个对话记住今天的决定** | 说「把『交接说明先列出处』提为星海助手的记忆候选」。`memory_propose_write` 把原句放进待审队列。你批准后，连着同一库的客户端就能查到。 |
| **把工作交给另一个 AI** | 说「为星海助手做一份离线索引验收交接包，带上决定、缺页核对事项和出处，上限 1,500 个估算 Token」。`memory_compile_pack` 返回一份可以检查和转交的 Markdown。 |

跨窗口靠的是**同一套资料和 SQLite 数据库**。在同一台机器上，把 Codex、Claude Code 或其他支持本地 stdio 的客户端指向同一份配置，它们各自启动 MCP 进程，读的是同一库。查项目时，原文按项目筛选，已经批准的记忆可同时命中该项目和「全局」条目。聊天里的新决定要经过提议和批准，其他窗口才能把它当作长期记忆查到。

## 实测同一个接手问题少用 69.1% 的输入 Token

这次直接用本仓库的三份公开文档做交接。给新对话的任务是：

> 我刚接手 Local Memory Hub。按 MCP 接入说明核对 UTF-8 stdio 由谁启动，按架构说明核对交接包默认的估算 Token 上限。请给出原文和行号。

| 发给新对话的文字 | 输入 Token |
| --- | ---: |
| 同一个问题 + 三份文档全文 | 4,024 |
| 同一个问题 + MCP 实际生成的交接包 Markdown | 1,244 |
| **少用** | **2,780（69.1%）** |

短包保留了两条核对所需的原文。「客户端负责启动进程」在 [MCP 接入说明第 4 行](docs/mcp_setup.md#L4)；「默认硬上限为 1,500 个估算 Token」在[架构说明第 9 行](docs/architecture.md#L9)。省下的是新对话里需要重发的背景。MCP 在本机先按任务找片段，再按预算拼成一包。节省比例随问题和原本要发的资料变化。

<details>
<summary>实测方法</summary>

在 [`9046ba1`](https://github.com/maidoudoujiushiwo/local-memory-hub/tree/9046ba126268574b05a8d6036f20191b81f7c3fb) 上取 `docs/architecture.md`、`docs/mcp_setup.md` 和 `docs/why-not-lora.md`，挂到同一个临时项目。用实际 MCP stdio 调用 `memory_compile_pack`，设 `token_budget=1500`、`use_local_model=false`，以 SQLite FTS5 检索。全文一组带文件名，交接包一组保留包内路径和行号。两组都带同一个问题，用 `tiktoken` 0.12.0 的 `o200k_base` 直接计数。交接包本身的内置估算为 1,207。测量范围是本次转交的输入文字，运行过程中没有调用云端模型。 [分词器计数文档](https://cookbook.openai.com/examples/how_to_count_tokens_with_tiktoken)

</details>

## 技术上怎么做

| 环节 | 实现 |
| --- | --- |
| **把本地文档变成可查的证据** | 索引器按修改时间、大小和 SHA-256 增量更新，把 Markdown 切成带项目、路径和行区间的片段，写入 SQLite。 [索引器](source_indexer.py) |
| **只取跟当前任务相关的片段** | 默认用 FTS5 做词法检索，中文查询生成二字和三字词元。装了可选的本地 BGE 向量模型后，系统用 RRF 合并词法排名和语义排名。 [检索实现](hybrid_search.py) |
| **把长期记忆的写入权交给人** | MCP 提议的独立 SQLite 连接通过 `set_authorizer` 只允许向 `review_items` 插入记录。候选固定为 `pending_review`，由本机审核台批准。 [MCP 服务](mcp_server.py) · [审核实现](memory_review.py) |
| **在输入模型前控制长度** | 打包器按任务取原文、有效记忆和最多 10 条未完成的项目任务。记忆和任务各有预算，原文沿行边界裁剪，整体再检查一次估算上限，默认 1,500。默认快路径直接拼装，无需生成模型。 [交接包实现](handoff.py) |

[架构与信任边界](docs/architecture.md) · [为什么采用检索与人工审核](docs/why-not-lora.md)

## 接上 MCP，就在对话里用

克隆仓库到运行 AI 客户端的电脑。需要 Python 3.11+ 和支持 FTS5 的 SQLite。以 Codex 为例，把 `<REPO_DIR>` 换成仓库的绝对路径，然后在对话里问前面的「星海助手」问题。

~~~sh
codex mcp add local-memory-hub -- python -B "<REPO_DIR>/mcp_server.py"
codex mcp list
~~~

[Antigravity、Claude Code、Cursor 和其他客户端的配置](docs/mcp_setup.md)

用自己的资料时，把[示例配置](config.example.json)复制为 `config.json`，将演示挂载换成你的 Markdown 或 Obsidian 目录并设为只读。需要多个客户端共用时，在各自的 MCP 启动参数中传入 `--config` 和同一个配置文件的绝对路径。搜索、打包和提交候选都在对话里做。要批准候选时，用同一配置运行 `python -B app.py --config config.json` 打开本机审核台。

如果希望每个新 Codex 对话先接上项目背景，可以在自己的全局 `AGENTS.md` 加一句：

> 新对话处理第一项项目任务前，用 local-memory-hub 查一次该项目并保留来源行号。项目不明确时只查「全局」。后续追问沿用已查到的资料。

验证命令为 `python -B scripts/audit_privacy.py` 和 `python -B tests/run_all.py`。演示项目和测试样本均为虚构。[MIT 许可证](LICENSE)

---

# Local Memory for Your AI

**Switch AI clients or start a new chat and pick up where you left off.** Local Memory Hub gives MCP clients access to the same local Markdown or Obsidian notes, approved decisions, and open tasks. Ask what was decided, where it was recorded, and what to do next. When you hand off the work, send a Markdown brief with a token budget and references to the original lines.

[Get started](#connect-mcp-and-use-it-in-chat) · [Token benchmark](#one-handoff-used-691-fewer-input-tokens) · [中文](#给-ai-装一个本地大脑)

## How a decision makes it into the next chat

Suppose you open a new chat to validate the offline index for `星海助手` (Star Atlas Assistant), the demo project included in the repo. Ask:

> Use local-memory-hub to find the approved offline index update policy for 星海助手 and the next action. Quote the source and include the filename and line number.

[Line 10 of the update log](examples/demo_kb/星海助手/2026-11-16-版本更新与待确认.md#L10) says to reindex only the files that changed. [Line 14](examples/demo_kb/星海助手/2026-11-16-版本更新与待确认.md#L14) says to check the two missing pages flagged in the replay exercise. You can start validation and verify both details in the original log.

| What you want to do | How to do it in chat |
| --- | --- |
| **Pick up the previous work** | Call `memory_search` for that project to get excerpts, paths, and line numbers. Use `task_list` to see the status of actions tracked as tasks. |
| **Carry today's decision forward** | Ask it to propose a memory for 星海助手 that puts source references first in future handoffs. `memory_propose_write` queues the original wording. Once you approve it, any client connected to the same store can retrieve it. |
| **Hand the task to another AI** | Ask for a handoff on offline index validation, with the decision, the missing pages to check, and source references, capped at 1,500 estimated tokens. `memory_compile_pack` returns Markdown you can review and pass on. |

Chats share context through **the same source folders and SQLite file**. On one machine, point Codex, Claude Code, or another local stdio client at the same config. Each launches its own MCP process over the same store. A project lookup filters source excerpts to that project and can retrieve approved memories from both that project and the global scope. Decisions made in chat become durable memories through the proposal and approval flow.

## One handoff used 69.1% fewer input tokens

This handoff used three public documents from the repo. Both inputs carried the same Chinese prompt, which asked who launches MCP over UTF-8 stdio and what the default estimated token budget is, with excerpts and line numbers.

| Text for the new chat | Input tokens |
| --- | ---: |
| Same prompt + three full documents | 4,024 |
| Same prompt + Markdown returned by MCP | 1,244 |
| **Saved** | **2,780 (69.1%)** |

The brief retained both facts. The client launches the server ([MCP setup, line 4](docs/mcp_setup.md#L4)), and the default hard cap is 1,500 estimated tokens ([architecture, line 9](docs/architecture.md#L9)). The smaller input comes from searching the local files for the task and passing on the matching excerpts. The reduction depends on the question and what you would otherwise send.

<details>
<summary>Benchmark method</summary>

The test mounted `docs/architecture.md`, `docs/mcp_setup.md`, and `docs/why-not-lora.md` from [`9046ba1`](https://github.com/maidoudoujiushiwo/local-memory-hub/tree/9046ba126268574b05a8d6036f20191b81f7c3fb) as one temporary project. It called `memory_compile_pack` over MCP stdio with `token_budget=1500`, `use_local_model=false`, and SQLite FTS5 retrieval. The full-text input included filenames. The handoff input kept its paths and line ranges. Both used the same prompt and were counted with `o200k_base` in `tiktoken` 0.12.0. The built-in estimate for the pack alone was 1,207. The figures cover text for this handoff, measured locally without calling a hosted model. [Tokenizer counting guide](https://cookbook.openai.com/examples/how_to_count_tokens_with_tiktoken)

</details>

## How it works under the hood

| Stage | Implementation |
| --- | --- |
| **Index evidence** | An incremental indexer checks modification time, size, and SHA-256, then stores Markdown chunks in SQLite with their project, path, and line range. [Indexer](source_indexer.py) |
| **Retrieve for the task** | FTS5 handles lexical search, with bigrams and trigrams for Chinese queries. With the optional local BGE model, reciprocal rank fusion (RRF) combines the lexical and semantic rankings. [Search](hybrid_search.py) |
| **Require approval for durable memory** | The MCP proposal writer uses a dedicated SQLite connection with `set_authorizer` to allow inserts into `review_items`. Proposals start as `pending_review` and can be approved in the local review UI. [MCP server](mcp_server.py) · [Review](memory_review.py) |
| **Enforce a handoff budget** | The compiler takes relevant excerpts, active memories, and up to 10 open or in-progress tasks. Memories and tasks have their own budget allocations. Excerpts are trimmed at source-line boundaries and the final text is checked against the estimated cap, 1,500 by default. The default fast path assembles the brief without a language model. [Handoff compiler](handoff.py) |

[Architecture and trust boundaries](docs/architecture.md) · [Why retrieval and human review](docs/why-not-lora.md)

## Connect MCP and use it in chat

Clone the repo to the machine that runs your AI client. Use Python 3.11+ with SQLite FTS5. In Codex, replace `<REPO_DIR>` with the absolute path to the checkout, then try the Star Atlas Assistant prompt above.

~~~sh
codex mcp add local-memory-hub -- python -B "<REPO_DIR>/mcp_server.py"
codex mcp list
~~~

[Setup for Antigravity, Claude Code, Cursor, and other clients](docs/mcp_setup.md)

To use your own notes, copy the [example config](config.example.json) to `config.json` and replace the demo mount with your read-only Markdown or Obsidian folder. To share the store, pass `--config` with the same absolute config path in each client's MCP command. Search, build handoffs, and queue proposals from chat. When you need to approve a proposal, open the local review UI with the same config using `python -B app.py --config config.json`.

To look up project context at the start of a new Codex chat, add this to your global `AGENTS.md`:

> Before the first project task in a new chat, look up that project with local-memory-hub and keep the source line numbers. If the project is unclear, look up only the global scope (全局). Reuse the results for follow-up questions.

Run `python -B scripts/audit_privacy.py` and `python -B tests/run_all.py` to verify a checkout. Demo and test data are fictional. [MIT license](LICENSE)
