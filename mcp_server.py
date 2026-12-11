"""Local memory hub over MCP stdio. The application database stays on this machine."""

import argparse
from collections import deque
from contextlib import closing, redirect_stdout
import json
import logging
import os
from pathlib import Path
import sqlite3
import sys
from time import monotonic


PROTOCOLS = ("2025-11-25", "2025-06-18", "2025-03-26", "2024-11-05")
REVIEW_URL = "http://127.0.0.1:8765"
TEST_REVIEW_PORT = 8767
SYNC_INTERVAL = 10
MAX_FRAME_BYTES = 4 * 1024 * 1024
LOGGER = logging.getLogger("local-memory-hub")

PROJECT = {"type": "string", "minLength": 1, "maxLength": 120, "default": "全部"}
PROPOSAL_KINDS = ("auto", "decision", "preference", "project_state", "todo", "proposal",
                  "assumption", "correction", "withdrawn", "conflict")
NON_MEMORY_HINTS = frozenset(("project_state", "todo", "proposal", "assumption",
                              "correction", "withdrawn", "conflict"))
TASK_STATUSES = ("open", "doing", "done", "dropped", "all")


def tool(description, required, *, read_only, **properties):
    return {
        "description": description,
        "inputSchema": {"type": "object", "properties": properties, "required": required,
                        "additionalProperties": False},
        "annotations": {"readOnlyHint": read_only, "openWorldHint": False,
                        "destructiveHint": False, "idempotentHint": read_only},
    }


TOOLS = {
    "memory_search": tool(
        "检索本地资料与已确认记忆，返回已脱敏的证据摘录与行号。",
        ["query"], read_only=True, project=PROJECT,
        query={"type": "string", "minLength": 1, "maxLength": 4000},
        top_k={"type": "integer", "minimum": 1, "maximum": 30, "default": 5},
        include_history={"type": "boolean", "default": False},
    ),
    "memory_compile_pack": tool(
        "生成脱敏的任务包草稿并保存本地审计记录。默认使用快路径。",
        ["task"], read_only=False, project=PROJECT,
        task={"type": "string", "minLength": 1, "maxLength": 4000},
        token_budget={"type": "integer", "minimum": 1, "maximum": 2**63 - 1, "default": 1500},
        use_local_model={"type": "boolean", "default": False},
    ),
    "memory_propose_write": tool(
        "将原文拆成待审核候选，返回新建条目 ID。source_ref 是来源标识，kind 是保守分类提示。",
        ["project", "content", "source_ref"], read_only=False,
        project={key: value for key, value in PROJECT.items() if key != "default"},
        content={"type": "string", "minLength": 1, "maxLength": 200000},
        source_ref={"type": "string", "minLength": 1, "maxLength": 2048},
        kind={"type": "string", "enum": PROPOSAL_KINDS, "default": "auto"},
    ),
    "task_list": tool(
        "按项目与状态列出审核后转正或手动创建的正式任务。",
        [], read_only=True, project=PROJECT,
        status={"type": "string", "enum": TASK_STATUSES, "default": "open"},
        limit={"type": "integer", "minimum": 1, "maximum": 100, "default": 20},
    ),
    "memory_review_summary": tool(
        "统计待审核条目及其中可申请写入长期记忆的候选，并提供本机审核台地址。",
        [], read_only=True, project=PROJECT,
    ),
}


def validated_args(name, arguments):
    schema = TOOLS[name]["inputSchema"]
    properties = schema["properties"]
    if arguments.keys() - properties.keys():
        raise ValueError("工具参数含未定义字段，请检查 inputSchema。")
    if missing := set(schema["required"]) - arguments.keys():
        raise ValueError("缺少必填参数：" + ", ".join(sorted(missing)))
    types = {"string": str, "integer": int, "boolean": bool}
    result = {}
    for key, rules in properties.items():
        value = arguments[key] if key in arguments else rules["default"]
        if type(value) is not types[rules["type"]]:
            raise ValueError(f"{key} 参数类型无效。")
        if isinstance(value, str):
            if not value.strip() or len(value) > rules.get("maxLength", len(value)):
                raise ValueError(f"{key} 不能为空或超长。")
            if key != "content":
                value = value.strip()
        if type(value) is int and not rules["minimum"] <= value <= rules["maximum"]:
            raise ValueError(f"{key} 必须在 {rules['minimum']} 至 {rules['maximum']} 之间。")
        if "enum" in rules and value not in rules["enum"]:
            raise ValueError(f"{key} 应为：" + ", ".join(rules["enum"]))
        result[key] = value
    return result


def review_write_authorizer(action, table, _column, database, origin):
    if action in (sqlite3.SQLITE_INSERT, sqlite3.SQLITE_UPDATE, sqlite3.SQLITE_DELETE):
        if (action, table, database, origin) != (sqlite3.SQLITE_INSERT, "review_items", "main", None):
            return sqlite3.SQLITE_DENY
    return sqlite3.SQLITE_OK


class MemoryHub:
    def __init__(self, app, review_url=REVIEW_URL):
        self.app = app
        self.review_url = review_url
        self.last_scan = None
        self.handlers = {
            "memory_search": self.search,
            "memory_compile_pack": self.compile_pack,
            "memory_propose_write": self.propose_write,
            "task_list": self.task_list,
            "memory_review_summary": self.review_summary,
        }

    def sync_sources(self):
        if self.last_scan is None or monotonic() - self.last_scan >= SYNC_INTERVAL:
            self.app.index_sources()
            self.last_scan = monotonic()

    def search(self, query, project, top_k, include_history):
        from handoff import redact_handoff_text

        self.sync_sources()
        sources = []
        for doc in self.app.retrieve(query, project, top_k, include_history=include_history):
            snippet, _ = redact_handoff_text(doc["content"])
            sources.append({
                "path": redact_handoff_text(doc["path"])[0],
                "line_start": doc["line_start"],
                "line_end": doc["line_end"],
                "project": redact_handoff_text(doc["project"])[0],
                "score": doc["score"],
                "retrieval_mode": doc["retrieval_mode"],
                "snippet": snippet[:500],
            })
        memories = [
            {"id": row["id"], **{key: redact_handoff_text(row[key])[0]
                               for key in ("kind", "content", "effective_at")}}
            for row in self.app.retrieve_memories(query, project, top_k)
        ]
        return {"sources": sources, "memories": memories}

    def compile_pack(self, task, project, token_budget, use_local_model):
        from handoff import create_handoff

        self.sync_sources()
        pack = create_handoff(
            task, project, self.app.retrieve, self.app.retrieve_memories,
            self.app.connect, self.app.now,
            model_answer=self.app.model_answer if use_local_model else None,
            use_local_model=use_local_model, token_budget=token_budget,
        )
        return {
            "handoff_id": pack["id"],
            **{key: pack[key] for key in (
                "markdown", "estimated_tokens", "token_budget", "truncated_evidence_count", "privacy_flags",
            )},
        }

    def propose_write(self, project, content, source_ref, kind):
        from memory_review import extract_review_items

        if project == "全部":
            raise ValueError("请为记忆候选选择具体项目或全局。")
        # The supplied reference is a label; line numbers and the hash come from the supplied text.
        with closing(self.app.connect()) as conn:
            projects = self.app.review_projects(conn)
        items = extract_review_items(project, source_ref, content, known_projects=projects)
        if not items:
            raise ValueError("内容未提取出可审核条目。")
        for item in items:
            if kind in NON_MEMORY_HINTS and item["kind"] == "source_assertion_unverified":
                item["kind"] = kind
            if kind in NON_MEMORY_HINTS or (kind in ("preference", "decision")
                                           and item["kind"] != f"explicitly_confirmed_{kind}"):
                item["memory_eligible"] = False

        created = []
        with closing(self.app.connect()) as conn, conn:
            conn.set_authorizer(review_write_authorizer)
            conn.execute("BEGIN IMMEDIATE")
            existing = conn.execute("""
                SELECT id FROM review_items WHERE project=? AND source_path=? AND source_sha256=? ORDER BY id
            """, (project, source_ref, items[0]["source_sha256"])).fetchall()
            if existing:
                return {"review_item_ids": [], "existing_review_item_ids": [row["id"] for row in existing],
                        "message": "同一来源与原文已有审核记录，请在本机审核台查看。"}
            stamp = self.app.now()
            for item in items:
                cursor = conn.execute("""
                    INSERT INTO review_items(
                        project,source_path,source_sha256,source_line_start,source_line_end,
                        kind,content,evidence_quote,memory_eligible,review_status,created_at,statement_date,action_hint
                    ) VALUES(?,?,?,?,?,?,?,?,?,'pending_review',?,?,?)
                """, (item["project"], item["source_path"], item["source_sha256"], item["line_start"],
                      item["line_end"], item["kind"], item["content"], item["evidence_quote"],
                      int(item["memory_eligible"]), stamp, item["statement_date"], item["action_hint"]))
                created.append(cursor.lastrowid)
        return {"review_item_ids": created, "review_status": "pending_review",
                "message": "候选已进入本机审核队列，请由用户在审核台处理。"}

    def task_list(self, project, status, limit):
        from handoff import redact_handoff_text
        from task_store import list_tasks

        with closing(self.app.connect()) as conn:
            has_tasks = conn.execute(
                "SELECT 1 FROM sqlite_master WHERE type='table' AND name='tasks'"
            ).fetchone()
            if has_tasks:
                rows = list_tasks(conn, project, (status,) if status != "all" else (), limit)
                source = "tasks"
            else:
                query = """SELECT id,project,content AS title,
                                  CASE review_status WHEN 'rejected' THEN 'dropped' ELSE 'open' END AS status,
                                  'normal' AS priority,source_path,source_line_start,source_line_end,created_at,
                                  id AS review_item_id
                           FROM review_items WHERE kind='todo'
                             AND review_status IN ('pending_review','rejected')"""
                state_field = "review_status"
                state = {"open": "pending_review", "dropped": "rejected"}.get(status, status)
                source = "review_items"

                params = []
                if project != "全部":
                    query += " AND project=?"
                    params.append(project)
                if status != "all":
                    query += f" AND {state_field}=?"
                    params.append(state)
                rows = conn.execute(query + " ORDER BY id DESC LIMIT ?", (*params, limit)).fetchall()
        tasks = [{key: redact_handoff_text(value)[0] if isinstance(value, str) else value
                  for key, value in dict(row).items()} for row in rows]
        return {"tasks": tasks, "source": source}

    def review_summary(self, project):
        from handoff import redact_handoff_text

        query = """SELECT project, COUNT(*) AS pending, SUM(memory_eligible=1) AS eligible
                   FROM review_items WHERE review_status='pending_review'"""
        params = ()
        if project != "全部":
            query += " AND project=?"
            params = (project,)
        with closing(self.app.connect()) as conn:
            rows = conn.execute(query + " GROUP BY project ORDER BY project", params).fetchall()
        by_project = {}
        for row in rows:
            name, _ = redact_handoff_text(row["project"])
            by_project[name] = by_project.get(name, 0) + row["pending"]
        return {"pending_count": sum(row["pending"] for row in rows), "by_project": by_project,
                "memory_eligible": sum(row["eligible"] for row in rows), "review_url": self.review_url}


class RpcError(Exception):
    def __init__(self, code, message):
        super().__init__(message)
        self.code = code


def error_response(request_id, code, message):
    return {"jsonrpc": "2.0", "id": request_id, "error": {"code": code, "message": message}}


class McpSession:
    def __init__(self, hub):
        self.hub = hub
        self.version = None
        self.ready = False
        self.recent_calls = deque()

    def request(self, method, params):
        if not isinstance(params, dict):
            raise RpcError(-32602, "params 必须是对象。")
        if method == "ping":
            return {}
        if method == "initialize":
            version, client = params.get("protocolVersion"), params.get("clientInfo")
            if (not isinstance(version, str) or not version or not isinstance(params.get("capabilities"), dict)
                    or not isinstance(client, dict)
                    or not all(isinstance(client.get(key), str) and client[key] for key in ("name", "version"))):
                raise RpcError(-32602, "initialize 需要协议版本、客户端信息和能力声明。")
            if self.version is not None:
                raise RpcError(-32600, "会话已初始化。")
            self.version = version if version in PROTOCOLS else PROTOCOLS[0]
            return {"protocolVersion": self.version, "capabilities": {"tools": {"listChanged": False}},
                    "serverInfo": {"name": "local-memory-hub", "version": "1.0.0"}}
        if method not in ("tools/list", "tools/call"):
            raise RpcError(-32601, "方法不存在。")
        if not self.ready:
            raise RpcError(-32002, "请先完成 initialize 和 notifications/initialized。")
        if method == "tools/list":
            if "cursor" in params:
                raise RpcError(-32602, "工具清单只有一页。")
            return {"tools": [{"name": name, **definition} for name, definition in TOOLS.items()]}
        name, arguments = params.get("name"), params.get("arguments", {})
        if not isinstance(name, str) or not isinstance(arguments, dict):
            raise RpcError(-32602, "tools/call 需要工具名称及对象型 arguments。")
        if name not in TOOLS:
            raise RpcError(-32602, "工具不存在。")
        try:
            arguments = validated_args(name, arguments)
            now = monotonic()
            while self.recent_calls and now - self.recent_calls[0] >= 60:
                self.recent_calls.popleft()
            if len(self.recent_calls) >= 120:
                raise ValueError("工具请求过多，请一分钟后重试。")
            self.recent_calls.append(now)
            data = self.hub.handlers[name](**arguments)
        except ValueError as error:
            return {"isError": True, "content": [{"type": "text", "text": str(error)}]}
        result = {"content": [{"type": "text", "text": json.dumps(data, ensure_ascii=False, allow_nan=False)}]}
        if self.version >= "2025-06-18":
            result["structuredContent"] = data
        return result

    def receive(self, message):
        if (not isinstance(message, dict) or message.get("jsonrpc") != "2.0"
                or not isinstance(message.get("method"), str)):
            return error_response(None, -32600, "无效的 JSON-RPC 请求。")
        method = message["method"]
        if "id" not in message:
            if method == "notifications/initialized" and self.version is not None:
                self.ready = True
            return None
        request_id = message["id"]
        if type(request_id) not in (int, str):
            return error_response(None, -32600, "请求 ID 必须是整数或字符串。")
        try:
            result = self.request(method, message.get("params", {}))
            return {"jsonrpc": "2.0", "id": request_id, "result": result}
        except RpcError as error:
            return error_response(request_id, error.code, str(error))
        except Exception:
            LOGGER.exception("处理 MCP 请求失败")
            return error_response(request_id, -32603, "本机服务内部错误，详见 stderr。")


def reject_non_json(_value):
    raise ValueError("JSON 常量无效。")


def serve(stdin, wire, session):
    while frame := stdin.readline(MAX_FRAME_BYTES + 1):
        if len(frame) > MAX_FRAME_BYTES:
            while frame and not frame.endswith(b"\n"):
                frame = stdin.readline(MAX_FRAME_BYTES + 1)
            reply = error_response(None, -32700, "JSON-RPC 消息超长。")
        else:
            try:
                message = json.loads(frame.decode("utf-8"), parse_constant=reject_non_json)
            except (ValueError, RecursionError):
                reply = error_response(None, -32700, "无法解析 JSON-RPC 消息。")
            else:
                reply = session.receive(message)
        if reply is not None:
            wire.write((json.dumps(reply, separators=(",", ":"), allow_nan=False) + "\n").encode("utf-8"))
            wire.flush()


def use_test_root(app, root):
    root = root.resolve(strict=True)
    production = app.DB.resolve()
    database = root / "_test_mcp.sqlite3"
    source = root / "source"
    if (not root.is_dir() or root.is_relative_to(app.ROOT) or root == app.DATA.resolve()
            or source.resolve() != source or database.resolve() != database
            or (database.exists() and production.exists() and database.samefile(production))):
        raise ValueError("--test-root 必须是仓库外的独立测试目录。")
    source.mkdir(exist_ok=True)
    readonly = [item for item in app.source_roots() if item.get("readonly")]
    app.DB, app.DATA = database, root
    app.CONFIG = dict(app.CONFIG, source_roots=[
        {"alias": "local_archive", "path": str(source), "readonly": False},
        *readonly,
    ], embedding_model_dir=str(root / "model-disabled"), model_base_url=None)


def main():
    # Keep the wire on its own descriptor. Python and native-library stdout both go to stderr.
    with os.fdopen(os.dup(sys.stdout.fileno()), "wb") as wire:
        os.dup2(sys.stderr.fileno(), sys.stdout.fileno())
        with redirect_stdout(sys.stderr):
            logging.basicConfig(stream=sys.stderr, level=logging.WARNING)
            try:
                import app

                parser = argparse.ArgumentParser(description=__doc__)
                parser.add_argument("--test-root", type=Path, help="隔离验收目录，使用 _test_mcp.sqlite3")
                parser.add_argument("--config", type=Path, help="指定本地配置文件")
                opts = parser.parse_args()
                app.configure(opts.config)
                review_url = f"http://127.0.0.1:{app.http_port()}"
                if opts.test_root is not None:
                    use_test_root(app, opts.test_root)
                    review_url = f"http://127.0.0.1:{TEST_REVIEW_PORT}"
                app.init_db()
                serve(sys.stdin.buffer, wire, McpSession(MemoryHub(app, review_url)))
            except BrokenPipeError:
                return 0
            except Exception:
                LOGGER.exception("MCP 服务启动或传输失败")
                return 1
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
