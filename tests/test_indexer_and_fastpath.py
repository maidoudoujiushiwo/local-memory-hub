"""Validate file tracking, scope, source citations and the launcher's lexical fast path."""

from contextlib import closing
from pathlib import Path
from tempfile import TemporaryDirectory
from time import perf_counter
from unittest.mock import patch

from support import ROOT, app, isolated_app, request, server, write_doc
from handoff import estimate_tokens
from scripts.audit_privacy import run_audit


def check_audit():
    with TemporaryDirectory(prefix="memory-audit-canary-") as name:
        location = Path(name)
        fragments = (
            "C:" + "/" + "Us" + "ers" + "/tester",
            "sk-" + "fixture_leak_canary_1234",
            "writer" + "@" + "mail.invalid",
            "sha" + "red-br" + "ain",
        )
        write_doc(location, "findings.txt", "\n".join(fragments))
        write_doc(location, "example.txt", "writer" + "@example.invalid")
        write_doc(location, "sample.sqlite3-wal", "sqlite file marker")
        (location / "blob").write_bytes(b"\0\xff")
        write_doc(location, ".git/ignored.txt", fragments[1])
        count, findings = run_audit(location)
        assert count == 4
        assert {(path, line, reason) for path, line, reason in findings} == {
            ("findings.txt", 1, "local home directory"),
            ("findings.txt", 2, "credential-like token"),
            ("findings.txt", 3, "non-placeholder email"),
            ("findings.txt", 4, "restricted vocabulary"),
            ("sample.sqlite3-wal", 0, "local-only file"),
            ("blob", 0, "binary or unreadable file"),
        }, findings
    print("AUDIT_CANARIES_PATH_VOCABULARY_KEYS_PII_BINARY_AND_GIT=PASS")


def main():
    assert not app.CONFIG and app.DB == ROOT / "data" / "memory_hub.sqlite3"
    with TemporaryDirectory(prefix="memory-indexer-") as name:
        directory = Path(name)
        readonly = directory / "reference"
        project = "玻璃钟"
        doc = write_doc(readonly, f"{project}/记录.md", "# 玻璃钟\n钟面校准从银针标记开始。")
        write_doc(readonly, ".obsidian/ignored.md", "钟面校准的隐藏设置")
        write_doc(readonly, f"{project}/images/ignored.md", "钟面校准的图像备注")
        write_doc(readonly, "陶瓦站/记事.md", "钟面校准在另一个项目进行。")
        roots = [{"alias": "notes", "path": str(readonly), "readonly": True}]
        with isolated_app(directory, roots) as archive:
            write_doc(archive, f"{project}/重复来源.md", doc.read_text(encoding="utf-8"))
            assert app.index_sources() == 3
            assert app.index_sources() == 0
            results = app.retrieve("钟面校准", project=project)
            assert len(results) == 1 and results[0]["path"] == f"notes/{project}/记录.md", results
            assert results[0]["line_end"] == 2 and results[0]["retrieval_mode"] == "fts_only"
            write_doc(readonly, f"{project}/记录.md", "钟面校准已切换到绒线定位记录。")
            start = perf_counter()
            assert app.index_sources() == 1
            assert any("绒线定位" in result["content"] for result in app.retrieve("绒线定位", project))
            assert perf_counter() - start < 2
            doc.unlink()
            app.index_sources()
            with closing(app.connect()) as conn:
                assert conn.execute("SELECT is_deleted FROM sources WHERE path LIKE 'notes/%记录.md'").fetchone()[0] == 1
            write_doc(readonly, f"{project}/记录.md", "银针标记已恢复。")
            assert app.index_sources() == 1
            assert app.retrieve("银针标记已恢复", project)
            assert not list(readonly.rglob("*.sqlite3"))

            with patch.object(app, "model_answer", side_effect=AssertionError("fast path called a model")) as model:
                with server() as base:
                    code, health = request(base, "/api/health")
                    assert code == 200 and health["sources"] == 3 and not health["model"]
                    assert request(base, "/api/projects") == (200, ["全局", *sorted((project, "陶瓦站"))])
                    code, chat = request(base, "/api/chat", {"message": "银针标记", "project": project})
                    assert code == 200 and "行 " in chat["answer"] and chat["sources"]
                    start = perf_counter()
                    code, pack = request(base, "/api/handoff", {"task": "银针标记交接", "project": project})
                    assert code == 200 and "fast_path_skipped" in pack["markdown"]
                    assert pack["estimated_tokens"] == estimate_tokens(pack["markdown"]) <= 1500
                    assert perf_counter() - start < 1
                    assert request(base, "/api/memory", {"content": "应被拒绝"},
                                   {"Origin": "https://example.invalid"})[0] == 403
                    assert request(base, "/api/health", headers={"Host": "example.invalid"})[0] == 403
                model.assert_not_called()
    print("INCREMENTAL_INDEX_DEDUP_PROJECT_SCOPE_LOOPBACK_AND_FAST_PATH=PASS")
    check_audit()


if __name__ == "__main__":
    main()
