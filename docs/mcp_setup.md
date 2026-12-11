# 接入 MCP 客户端
# Connect an MCP client

Local Memory Hub 通过 UTF-8 stdio 提供 MCP，客户端负责启动进程。日常搜索、生成交接包和提交审核候选都从客户端对话里做。

将 [JSON 模板](mcp_client_config.example.json) 的 `<REPO_DIR>` 替换为仓库的绝对路径。找不到 `python` 时，使用 Python 3.11+ 可执行文件的绝对路径。Windows 的 JSON 路径可用正斜杠，含空格的路径仍是一个参数。

Local Memory Hub uses UTF-8 stdio, and the client starts the process. Search, compile handoffs, and queue proposals directly from your client’s chat.

Replace `<REPO_DIR>` in the [JSON template](mcp_client_config.example.json) with the checkout’s absolute path. If the client cannot find `python`, use the absolute path to a Python 3.11+ executable. Forward slashes work in Windows JSON paths, and a path containing spaces belongs in a single argument.

| 客户端 / Client | 设置 / Setup |
| --- | --- |
| Antigravity | 在 MCP Servers → Manage MCP Servers → View raw config 合并模板的 `mcpServers`。CLI 也支持工作区 `.agents/mcp_config.json`。<br>Merge the template’s `mcpServers` entry in the raw MCP config. The CLI also supports a workspace config at `.agents/mcp_config.json`. [Antigravity docs](https://antigravity.google/docs/mcp/) |
| Codex | 运行 `codex mcp add local-memory-hub -- python -B "<REPO_DIR>/mcp_server.py"`，用 `codex mcp list` 核对。<br>Run the add command, then verify with `codex mcp list`. [Codex docs](https://developers.openai.com/codex/mcp) |
| Claude Code | 运行 `claude mcp add --transport stdio local-memory-hub -- python -B "<REPO_DIR>/mcp_server.py"`，用 `claude mcp list` 核对。<br>Run the add command, then verify with `claude mcp list`. [Claude Code docs](https://code.claude.com/docs/en/mcp) |
| Cursor | 将条目合并到项目 `.cursor/mcp.json` 或用户级 `~/.cursor/mcp.json`，再检查 MCP 状态。<br>Merge the entry into the project or user MCP file, then check its status. [Cursor guide](https://cursor.com/guides/coding-agent-mcp) |
| WorkBuddy | 使用支持本地 stdio 的版本。WorkBuddy Code IDE 可在用户级 `~/.codebuddy/mcp.json` 中配置 `type`、`command` 和 `args`。<br>Use an edition that supports local stdio. WorkBuddy Code IDE accepts `type`, `command`, and `args` in the user-level config. [WorkBuddy Code IDE docs](https://www.workbuddy.ai/docs/zh/ide/User-guide/MCP) |

Codex 也可使用 `~/.codex/config.toml`。

Codex also accepts the following entry in `~/.codex/config.toml`.

~~~toml
[mcp_servers.local-memory-hub]
command = "python"
args = ["-B", "<REPO_DIR>/mcp_server.py"]
~~~

默认查找仓库根目录下的 `config.json`，否则使用 `config.example.json`。要换资料库，把 `"--config", "<REPO_DIR>/config.json"` 加到 MCP 启动参数。只在需要人工批准记忆时，用同一配置运行 `python -B app.py --config config.json`。可调用 `memory_review_summary` 查看审核台地址。

The server looks for `config.json` in the checkout and falls back to `config.example.json`. To switch vaults, append `"--config", "<REPO_DIR>/config.json"` to the MCP arguments. To approve a memory yourself, launch the review UI with the same config, for example `python -B app.py --config config.json`. Call `memory_review_summary` for the review URL.

## 五个工具如何串起来
## How the five tools work together

| 工具 / Tool | 示例参数 / Example arguments | 返回或操作 / Result |
| --- | --- | --- |
| `memory_search` | `{"query":"蓝灯校准","project":"星海助手"}` | 找资料和有效记忆 / Find sources and active memories |
| `memory_compile_pack` | `{"task":"整理离线索引验收范围","project":"星海助手","token_budget":1500}` | 生成带来源和待办的交接草稿 / Build a draft handoff with citations and active tasks |
| `memory_propose_write` | `{"project":"星海助手","source_ref":"虚构小队记录","content":"下一步核对第二号观测台的校准页。"}` | 将原句放入待审核队列 / Queue the original text for review |
| `memory_review_summary` | `{"project":"星海助手"}` | 查待审数量和审核台地址 / Read the pending count and the review URL |
| `task_list` | `{"project":"星海助手","status":"all"}` | 在审核台转任务后查看其状态 / Find tasks after promoting a review item in the UI |

直接启动 stdio 服务时，进程会等待 JSON-RPC 输入。运行 `python -B tests/test_mcp_server.py` 可检查握手、工具和示例检索。需要手动调试时，`--test-root` 可将写入隔离到仓库外的目录，保留配置里的只读挂载，并停用模型。

When launched directly, the stdio process waits for JSON-RPC input. Run `python -B tests/test_mcp_server.py` to check the handshake, tools, and demo retrieval. For manual debugging, `--test-root` isolates writes outside the checkout, preserves configured read-only mounts, and disables models.

## 连接排查
## Connection checks

- **客户端里看不到五个工具。** 检查 MCP 服务器是否已启用，启动命令里的 Python 和 `mcp_server.py` 是否是该环境中可用的路径。使用 Codex CLI 时可先用 `codex mcp list` 查看注册项。客户端须支持本地 stdio。
- **MCP 有响应，但查不到「星海助手」。** 先核对客户端实际启动的 `mcp_server.py` 和传入的 `--config`。示例名称只在包含 `examples/demo_kb` 挂载的配置里可查。若连的是自己的库，改问库里已有的项目。
- **审核台链接打不开。** 这不影响 MCP 搜索、交接包或排队审核。要亲自批准候选时，再用同一配置启动审核台。

- **The five tools are missing.** Check that the server is enabled, and that the Python executable and `mcp_server.py` both exist in the client’s execution environment. In Codex CLI, check the registered entry with `codex mcp list`. The client must support local stdio.
- **MCP responds, but Star Atlas Assistant is missing.** Check which `mcp_server.py` the client launches and what `--config` it passes. That demo project is only available when the config mounts `examples/demo_kb`. When using your own vault, ask for a project that exists in it.
- **The review URL does not open.** MCP search, handoffs, and the review queue still work. Start the UI with the same config when you need to approve an entry yourself.
