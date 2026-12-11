"""Cold-start the MCP stdio executable with no third-party packages or model files."""

from collections import Counter
from contextlib import closing
import json
import os
from pathlib import Path
import shutil
import sqlite3
import subprocess
import sys
from tempfile import TemporaryDirectory

from support import ROOT

TOOLS = {"memory_search", "memory_compile_pack", "memory_propose_write",
         "task_list", "memory_review_summary"}
MODULES = ("app.py", "source_indexer.py", "hybrid_search.py", "handoff.py", "memory_review.py",
           "task_store.py", "result_archive.py", "mcp_server.py", "config.example.json")
SCOPE = "星海助手"


def call(identifier, name, **arguments):
    return {"jsonrpc": "2.0", "id": identifier, "method": "tools/call",
            "params": {"name": name, "arguments": arguments}}


def query(identifier, method, params=None):
    return {"jsonrpc": "2.0", "id": identifier, "method": method, "params": params or {}}


def exchange(checkout, state, requests, cli=(), environment=None, native=False):
    env = dict(os.environ, PYTHONDONTWRITEBYTECODE="1", PYTHONUTF8="1")
    env.pop("LOCAL_MEMORY_HUB_CONFIG", None)
    if environment:
        env.update(environment)
    if native:
        command = [
            "-c",
            "import os, runpy, sys; sys.path.insert(0, sys.argv.pop(1)); import app; "
            "original = app.init_db; "
            "app.init_db = lambda: (os.write(1, b'native output canary\\n'), original()); "
            "runpy.run_path('mcp_server.py', run_name='__main__')",
            str(checkout),
        ]
    else:
        command = [str(checkout / "mcp_server.py")]
    initialize = query(1, "initialize", {"protocolVersion": "2025-11-25", "capabilities": {},
                                      "clientInfo": {"name": "fixture", "version": "1.0"}})
    initialized = {"jsonrpc": "2.0", "method": "notifications/initialized"}
    frames = [b"{malformed\n"]
    frames.extend(json.dumps(item, ensure_ascii=False).encode("utf-8") + b"\n"
                  for item in [initialize, initialized, *requests])
    result = subprocess.run(
        [sys.executable, "-S", "-B", *command, "--test-root", str(state), *cli],
        cwd=checkout, input=b"".join(frames), capture_output=True, env=env, timeout=25, check=True,
    )
    if native:
        assert b"native output canary" in result.stderr and b"native output canary" not in result.stdout
    lines = result.stdout.decode("utf-8").splitlines()
    responses = [json.loads(line) for line in lines]
    assert all(line["jsonrpc"] == "2.0" for line in responses)
    assert Counter(row["id"] for row in responses) == Counter([None, 1, *(r["id"] for r in requests)])
    by_id = {row["id"]: row for row in responses}
    assert by_id[None]["error"]["code"] == -32700
    assert by_id[1]["result"]["protocolVersion"] == "2025-11-25"
    return by_id


def payload(response):
    result = response["result"]
    assert not result.get("isError"), result
    value = json.loads(result["content"][0]["text"])
    assert value == result["structuredContent"]
    return value


def main():
    with TemporaryDirectory(prefix="memory-mcp-") as name:
        directory = Path(name)
        checkout = directory / "release"
        checkout.mkdir()
        for module in MODULES:
            shutil.copy2(ROOT / module, checkout)
        shutil.copytree(ROOT / "examples", checkout / "examples")
        state = directory / "test-state"
        state.mkdir()
        proposal = "用户明确确认：蓝灯校准由虚构站点的记录员在离线状态完成。建议借用橙色封套。下一步核对星图页。"
        replies = exchange(checkout, state, [
            query(2, "tools/list"),
            call(3, "memory_search", query="离线索引 蓝灯校准", project=SCOPE),
            call(4, "memory_propose_write", project=SCOPE, content=proposal, source_ref="fixture-note.md"),
            call(5, "memory_review_summary", project=SCOPE),
            call(6, "memory_compile_pack", task="蓝灯校准", project=SCOPE),
            call(7, "task_list", project=SCOPE, status="all"),
            call(8, "memory_search", query="蓝灯校准", top_k=True),
        ])
        assert {tool["name"] for tool in replies[2]["result"]["tools"]} == TOOLS
        docs = payload(replies[3])["sources"]
        assert docs and all(doc["project"] == SCOPE and doc["retrieval_mode"] == "fts_only" for doc in docs)
        for doc in docs:
            path = checkout / "examples/demo_kb" / doc["path"].removeprefix("demo/")
            lines = path.read_text(encoding="utf-8").splitlines()
            assert 1 <= doc["line_start"] <= doc["line_end"] <= len(lines)
        assert any("蓝灯校准" in doc["snippet"] for doc in docs)
        assert len(payload(replies[4])["review_item_ids"]) == 3
        summary = payload(replies[5])
        assert summary["pending_count"] == 3 and summary["memory_eligible"] == 1
        pack = payload(replies[6])
        assert "fast_path_skipped" in pack["markdown"] and pack["estimated_tokens"] <= 1500
        assert payload(replies[7]) == {"source": "tasks", "tasks": []}
        assert replies[8]["result"]["isError"] is True
        assert not (checkout / "config.json").exists() and not (checkout / "data").exists()

        database = state / "_test_mcp.sqlite3"
        with closing(sqlite3.connect(database)) as conn, conn:
            demo_paths = {row[0] for row in conn.execute(
                "SELECT path FROM sources WHERE is_deleted=0 AND root_alias='demo'")}
            demo = checkout / "examples/demo_kb"
            assert len(demo_paths) == 4 and demo_paths == {
                "demo/" + doc.relative_to(demo).as_posix() for doc in demo.rglob("*.md")
            }
            assert conn.execute("SELECT COUNT(*) FROM memories").fetchone()[0] == 0
            assert conn.execute("SELECT DISTINCT review_status FROM review_items").fetchall() == [("pending_review",)]
            conn.execute("""INSERT INTO tasks(project,title,status,created_at,updated_at)
                            VALUES(?, '核对蓝灯校准记录', 'doing', 'fixture', 'fixture')""", (SCOPE,))
            conn.execute("""
                CREATE TRIGGER deny_unapproved_write AFTER INSERT ON review_items
                BEGIN
                    INSERT INTO memories(project,content,created_at,effective_at)
                    VALUES(NEW.project,'unexpected','fixture','fixture');
                END
            """)
        selected = directory / "selected.json"
        settings = json.loads((checkout / "config.example.json").read_text(encoding="utf-8"))
        settings["db_path"] = "unopened.sqlite3"
        selected.write_text(json.dumps(settings, ensure_ascii=False), encoding="utf-8")
        replies = exchange(checkout, state, [
            call(2, "memory_propose_write", project=SCOPE, source_ref="trigger-check",
                 content="用户明确确认：离线演练表已归档。"),
            call(3, "task_list", project=SCOPE, status="doing"),
            call(4, "memory_compile_pack", task="整理星图访问记录", project=SCOPE, token_budget=900),
        ], cli=("--config", str(selected)), environment={"LOCAL_MEMORY_HUB_CONFIG": str(directory / "missing.json")},
           native=True)
        assert replies[2]["error"]["code"] == -32603
        listing = payload(replies[3])
        assert listing["source"] == "tasks" and listing["tasks"][0]["status"] == "doing"
        assert "核对蓝灯校准记录" in payload(replies[4])["markdown"]
        assert not (directory / "unopened.sqlite3").exists()
        with closing(sqlite3.connect(database)) as conn:
            assert conn.execute("SELECT COUNT(*) FROM memories").fetchone()[0] == 0
            assert conn.execute("SELECT COUNT(*) FROM review_items").fetchone()[0] == 3

    print("COLD_START_DEFAULT_CONFIG_FOUR_DEMOS_STDIO_AND_FIVE_TOOLS=PASS")
    print("MCP_CONFIG_OVERRIDE_NATIVE_STDOUT_AND_SQLITE_TRIGGER_WRITE_BLOCKED=PASS")


if __name__ == "__main__":
    main()
