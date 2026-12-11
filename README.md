# 给 AI 装一个本地大脑

换个 AI 对话接手项目，你可以先问：「上次定了什么？哪一行写的？我接下来做哪件事？」

**Local Memory Hub** 用 MCP 让 AI 查你本机的 Markdown 或 Obsidian 笔记，把决定和待办连同出处带回对话。一个窗口聊过的事，只要相关记录在本地知识库里，另一个窗口就能接着做。

## 接上 MCP，就在对话里试

你需要 Python 3.11+ 且 SQLite 支持 FTS5。把仓库克隆到运行 AI 客户端的电脑。以 Codex CLI 为例，把 `<REPO_DIR>` 换成仓库的绝对路径：

~~~sh
codex mcp add local-memory-hub -- python -B "<REPO_DIR>/mcp_server.py"
codex mcp list
~~~

[其他 MCP 客户端的接法](docs/mcp_setup.md) · [JSON 配置模板](docs/mcp_client_config.example.json)

客户端会启动 MCP 服务。下面的「星海助手」是仓库自带的虚构项目，可以直接拿它提问。

## 用三句话把一个项目接起来

### 1. 新对话不知道做到哪儿，先把上次决定找回来

> 用 local-memory-hub 查「星海助手」目前确认的离线索引更新方式。给我原文、文件名和行号。

[更新记录第 10 行](examples/demo_kb/星海助手/2026-11-16-版本更新与待确认.md#L10)写的是「用户明确确认：离线索引采用文件变更后局部更新。」同一份记录[第 5 行](examples/demo_kb/星海助手/2026-11-16-版本更新与待确认.md#L5)还有旧讨论稿的建议。顺着原文看一遍，就能核对 AI 用的是哪一条。

### 2. 在同一对话继续问下一步

> 沿着刚才那份更新记录，下一步要核对什么？把行号也给我。

[同一份记录第 14 行](examples/demo_kb/星海助手/2026-11-16-版本更新与待确认.md#L14)写的是「下一步核对回放演练中标记的两个缺页。」现在你知道当前决定，也知道该做哪件事。

### 3. 要换窗口做验收，把相关背景装成一包

> 用 local-memory-hub 给下一个对话做一份「星海助手」离线索引验收交接包。带上当前决定、两个缺页的核对事项和出处，上限 1,500 Token。

拿到 Markdown 后，可以核对出处再复制到新对话。交接包包含相关摘录、已确认记忆，以及最多 10 条未完成的项目任务（有任务时）。默认硬上限为 **1,500 个估算 Token**，长摘录按原文行边界裁剪，保留路径和行号。

## 这次谈妥的新决定，下次还想用

> 把我这条决定提为「星海助手」的记忆候选：以后交接说明先列原文出处。

提议先进入待审核队列。你批准后，它才会成为可检索的长期记忆。上面三步都在 AI 对话里完成。要亲自批准候选时，再用同一配置运行 `python -B app.py` 打开本机审核台。

## 用在自己的项目里

把 [示例配置](config.example.json) 复制为 `config.json`，把演示路径换成你的 Markdown 或 Obsidian 目录，并设置 `readonly: true`。保留 `local_archive` 可写，用于归档手动带回的结果。可用 `--config <path>` 或 `LOCAL_MEMORY_HUB_CONFIG` 选择配置，相对路径以配置文件所在目录为准。

如果希望新 Codex 对话先查一次，可以在自己的全局 `AGENTS.md` 加这样一句：

> 每个新对话处理第一项项目任务前，先用 local-memory-hub 查询该项目，并保留来源行号。项目不明确时只查全局。后续追问沿用已经查到的资料。

## 实现和验证

- SQLite FTS5 默认可用。安装 [可选的 CPU BGE 模型](https://huggingface.co/BAAI/bge-small-zh-v1.5)后，词法和语义检索通过 RRF 合并。
- SQLite authorizer 将 Agent 的记忆提议限制在待审核队列。交接包可选用本机模型生成摘要。见 [架构与信任边界](docs/architecture.md)。
- 早期 CPU 盲测中，强制生成答案覆盖 41/79 个关键点，混合检索找到了 62/79 个证据关键点。两项衡量的是不同环节。见 [匿名实验复盘](docs/why-not-lora.md)。

~~~sh
# 可选的向量检索
python -m pip install -r requirements-vector.txt
python -B scripts/download_bge_model.py

# 在干净的检出目录验收
python -B scripts/audit_privacy.py
python -B tests/run_all.py
~~~

演示和测试资料均为虚构。使用 [MIT 许可证](LICENSE)。

---

# Local Memory for Your AI

Open a new AI chat to continue a project and ask: “What did we decide last time? Which line says so? What should I check next?”

**Local Memory Hub** gives your AI client MCP access to local Markdown or Obsidian notes. It brings decisions and next actions into the chat with their sources. If the relevant records are in your vault, a new chat can pick up the work.

## Connect MCP and try it in chat

Use Python 3.11+ with SQLite FTS5. Clone the repository onto the machine running the AI client. In Codex CLI, replace `<REPO_DIR>` with the absolute path to your checkout:

~~~sh
codex mcp add local-memory-hub -- python -B "<REPO_DIR>/mcp_server.py"
codex mcp list
~~~

[Setup for other MCP clients](docs/mcp_setup.md) · [JSON config template](docs/mcp_client_config.example.json)

The client starts the MCP server. Try the prompts below with `星海助手` (Star Atlas Assistant), the fictional project bundled with the repository.

## Pick up one project in three prompts

### 1. Recover the last decision in a new chat

> Use local-memory-hub to find the current approved offline index update policy for 星海助手. Give me the original wording, filename, and line number.

[Line 10 of the update log](examples/demo_kb/星海助手/2026-11-16-版本更新与待确认.md#L10) records the decision to update only the files that changed. [Line 5](examples/demo_kb/星海助手/2026-11-16-版本更新与待确认.md#L5) records an older proposal. Open the cited lines to see which one the agent used.

### 2. Ask what to check next in the same chat

> In that update log, what should I check next? Include the line number.

[Line 14](examples/demo_kb/星海助手/2026-11-16-版本更新与待确认.md#L14) says to check the two missing pages flagged in the replay exercise. You now have both the decision and a concrete next action.

### 3. Carry the relevant notes into another chat

> Use local-memory-hub to prepare an offline-index acceptance handoff for 星海助手. Include the current decision, the two pages to check, and the sources. Limit it to 1,500 tokens.

Review the Markdown and copy it into the next chat. A pack includes relevant excerpts, approved memories, and up to 10 open or in-progress tasks when available. The default hard cap is **1,500 estimated tokens**. Long excerpts are trimmed at line boundaries and keep their source references.

## Keep a decision you made today for the next chat

> Queue this decision for 星海助手 as a memory proposal: put source references first in future handoff notes.

The proposal goes into the review queue. It becomes searchable long-term memory after you approve it. All three steps above work in your AI chat. Run `python -B app.py` with the same config when you need the local review UI to approve a proposal yourself.

## Use it with your own project

Copy the [example configuration](config.example.json) to `config.json`. Replace the demo path with your Markdown or Obsidian folder and set `readonly: true`. Keep `local_archive` writable for results you bring back manually. Select a config with `--config <path>` or `LOCAL_MEMORY_HUB_CONFIG`. Relative paths resolve from the configuration file’s directory.

To make a new Codex chat look up previous decisions first, add a rule like this to your global `AGENTS.md`:

> Before working on the first project request in a new chat, search that project once with local-memory-hub and keep the source line numbers. If the project is unclear, search global memory only. Reuse the results for follow-up questions.

## Implementation and checks

- SQLite FTS5 works by default. With the [optional CPU BGE model](https://huggingface.co/BAAI/bge-small-zh-v1.5), reciprocal rank fusion combines lexical and semantic retrieval.
- A SQLite authorizer restricts agent proposals to the review queue. Handoffs can use an optional local model summary. See [architecture and trust boundaries](docs/architecture.md).
- In an earlier CPU-only blind evaluation, forced generation covered 41/79 answer points and hybrid retrieval surfaced 62/79 evidence points. These figures measure different stages. See the [anonymized experiment notes](docs/why-not-lora.md).

~~~sh
# Optional vector search
python -m pip install -r requirements-vector.txt
python -B scripts/download_bge_model.py

# Verify a clean checkout
python -B scripts/audit_privacy.py
python -B tests/run_all.py
~~~

All demo notes and test fixtures are fictional. Released under the [MIT License](LICENSE).
