"""Exercise hybrid ranking with synthetic vectors and the hard handoff budget."""

from contextlib import closing
from pathlib import Path
from tempfile import TemporaryDirectory
from unittest.mock import patch

from support import app, isolated_app, write_doc
from handoff import create_handoff, estimate_tokens
import hybrid_search
import task_store


class SyntheticVectors:
    model = "fixture-vectors"
    dim = 2

    def available(self):
        return True

    def encode(self, texts, query=False):
        return [(1.0, 0.0) if query or "夕光图解" in text else (0.0, 1.0) for text in texts]


def main():
    with TemporaryDirectory(prefix="memory-hybrid-") as name:
        directory = Path(name)
        scope = "纸风筝"
        with isolated_app(directory) as archive:
            write_doc(archive, f"{scope}/字面记录.md", "铜铃时刻用于标记回收顺序。\n" + "\n".join(
                f"虚构条目{i}保存铜铃时刻与彩纸编号。" for i in range(80)))
            write_doc(archive, f"{scope}/夕光图解.md", "以斜光留下颜色密度和阴影间距。")
            write_doc(archive, "别的项目/夕光图解.md", "铜铃时刻只用于别的项目。")
            assert app.index_sources() == 3
            lexical = app.retrieve("铜铃时刻", scope)
            assert all(row["retrieval_mode"] == "fts_only" for row in lexical)
            assert not any("夕光图解" in row["path"] for row in lexical)
            provider = SyntheticVectors()
            indexed = hybrid_search.refresh_embeddings(app.connect, provider, app.now)
            assert indexed >= 3 and hybrid_search.refresh_embeddings(app.connect, provider, app.now) == 0
            with patch.object(app, "get_embedding_provider", return_value=provider):
                combined = app.retrieve("铜铃时刻", scope, top_k=8)
                assert {row["project"] for row in combined} == {scope}, combined
                assert all(row["rrf_score"] > 0 and row["retrieval_mode"] == "hybrid" for row in combined)
                semantic = next(row for row in combined if "夕光图解" in row["path"])
                assert semantic["fts_rank"] is None and semantic["vec_score"] == 1.0
                assert any(row["fts_rank"] is not None for row in combined)
            with closing(app.connect()) as conn, conn:
                for i in range(13):
                    task_store.create_task(conn, app.now(), project=scope, title=f"短待办{i}")
                task_store.create_task(conn, app.now(), project="别的项目", title="其他范围的任务")
                task_store.create_task(conn, app.now(), project=scope, title="联系 qa@example.invalid", priority="high")
            memory = "铜铃时刻以展厅正式公告为准。"
            app.save_memory(scope, memory)
            pack = create_handoff("整理铜铃时刻与彩纸编号", scope, app.retrieve,
                                  app.retrieve_memories, app.connect, app.now, token_budget=900)
            markdown = pack["markdown"]
            assert pack["estimated_tokens"] == estimate_tokens(markdown) <= 900
            assert memory in markdown and "行 " in markdown
            assert "联系 qa" not in markdown and "[邮箱已脱敏]" in markdown
            tasks = markdown[markdown.index("### 未完成待办"):markdown.index("## 5. 本地检索证据")]
            assert 1 <= sum(line.startswith("- ") for line in tasks.splitlines()) <= 10
            assert estimate_tokens(tasks) <= 135 and "其他范围的任务" not in tasks
            assert all(f"## {i}." in markdown for i in range(1, 9))
            assert pack["truncated_evidence_count"] > 0
            for row in pack["sources"]:
                source_lines = (archive / row["path"]).read_text(encoding="utf-8").splitlines()
                assert 1 <= row["line_start"] <= row["line_end"] <= len(source_lines)
            with closing(app.connect()) as conn:
                saved = conn.execute("SELECT markdown, estimated_tokens FROM handoffs WHERE id=?", (pack["id"],)).fetchone()
                assert tuple(saved) == (markdown, pack["estimated_tokens"])
            print(f"LEXICAL_FALLBACK_SYNTHETIC_HYBRID_RRF_AND_TOKEN_CAP=PASS TOKENS={pack['estimated_tokens']}")


if __name__ == "__main__":
    main()
