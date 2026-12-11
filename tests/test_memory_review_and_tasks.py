"""Enforce the synthetic long-document gate and the independent task lifecycle."""

from collections import Counter
from concurrent.futures import ThreadPoolExecutor
from functools import partial
import json
from pathlib import Path
from tempfile import TemporaryDirectory
from urllib.parse import urlencode

from support import ROOT, isolated_app, request, server
from memory_review import extract_review_items

SCENARIOS = {"cross_paragraph", "withdrawal_correction", "dated_authority", "conditional", "mixed_projects"}
PROJECTS = {"星海助手", "青松笔记"}


def check_corpus():
    path = ROOT / "tests" / "fixtures" / "synthetic_review_cases.jsonl"
    cases = [json.loads(line) for line in path.read_text(encoding="utf-8").splitlines()]
    assert len(cases) == len({case["id"] for case in cases}) == 20
    assert Counter(case["scenario"] for case in cases) == {scene: 4 for scene in SCENARIOS}
    rejected = positive = count = false_positives = 0
    for case in cases:
        source, scope = case["content"], case["project"]
        lines = source.splitlines()
        assert len(lines) >= 12 and scope in PROJECTS and case["checks"]
        items = extract_review_items(scope, case["id"] + ".md", source, known_projects=PROJECTS)
        assert items
        count += len(items)
        for item in items:
            start, end = item["line_start"], item["line_end"]
            assert 1 <= start <= end <= len(lines)
            assert item["evidence_quote"] == item["content"]
            assert item["content"] in "\n".join(lines[start - 1:end])
            assert item["project"] == scope and item["review_status"] == "pending_review"
        known_good = set()
        for check in case["checks"]:
            matches = [i for i, item in enumerate(items)
                       if item["line_start"] == check["line"] and check["contains"] in item["content"]]
            assert len(matches) == 1, (case["id"], check, matches)
            index = matches[0]
            item = items[index]
            if check["eligible"]:
                known_good.add(index)
                positive += 1
            else:
                rejected += 1
                false_positives += int(item["memory_eligible"])
            assert (item["kind"], item["memory_eligible"]) == (check["kind"], check["eligible"]), (case["id"], check, item)
            if "statement_date" in check:
                assert item["statement_date"] == check["statement_date"]
            if item["kind"] in {"correction", "withdrawn", "conflict"}:
                assert "memory_id" in item["action_hint"]
        assert {i for i, item in enumerate(items) if item["memory_eligible"]} == known_good, case["id"]
    assert false_positives == 0 and positive > 0 and rejected >= 20
    print(f"SYNTHETIC_CASES=20 FRAGMENTS={count} FALSE_POSITIVES=0/{rejected} "
          f"POSITIVE_CONTROLS={positive} VERBATIM_PROVENANCE=PASS")


def check_tasks():
    scope = "瓷片钟"
    with TemporaryDirectory(prefix="memory-review-") as name:
        with isolated_app(Path(name)) as archive, server() as base:
            http = partial(request, base)
            code, result = http("/api/result", {
                "project": scope, "title": "值班工作台", "task": "核对分类",
                "content": "\n\n更正：样品记录需重看。\n下一步核对玻璃房标签。\n建议换用蓝色索引夹。\n"
                           "\n## 正式决定\n用户明确确认：玻璃房目录以手写编号为准。\n",
            })
            assert code == 200 and result["review_items_created"] == 4, result
            _, items = http("/api/review-items")
            correction = next(row for row in items if row["kind"] == "correction")
            todo = next(row for row in items if row["kind"] == "todo")
            proposal = next(row for row in items if row["kind"] == "proposal")
            decision = next(row for row in items if row["memory_eligible"])
            assert "memory_id" in correction["action_hint"]
            assert "转任务" in http("/")[1]
            assert http(f"/api/review-item/{proposal['id']}/approve", {})[0] == 400
            assert http(f"/api/review-item/{proposal['id']}/promote-task", {})[0] == 400
            assert http("/api/tasks") == (200, [])
            with ThreadPoolExecutor(max_workers=2) as pool:
                promote = f"/api/review-item/{todo['id']}/promote-task"
                first, second = list(pool.map(lambda _: http(promote, {"priority": "high"}), range(2)))
            assert first == second and first[0] == 200
            task = first[1]["task"]
            lines = (archive / task["source_path"]).read_text(encoding="utf-8").splitlines()
            assert task["source_path"] == result["path"]
            assert task["title"] == todo["evidence_quote"] == lines[task["source_line_start"] - 1]
            assert task["review_item_id"] == todo["id"] and task["status"] == "open"
            assert task["source_line_end"] == task["source_line_start"]
            assert http("/api/memories") == (200, [])
            assert http(f"/api/review-item/{todo['id']}/reject", {})[0] == 400

            status_url = f"/api/task/{task['id']}/status"
            assert http(status_url, {"status": "done"})[0] == 400
            assert http(status_url, {"status": "doing"})[1]["task"]["status"] == "doing"
            progress = "/api/tasks?" + urlencode({"project": scope, "status": "doing"})
            assert [row["id"] for row in http(progress)[1]] == [task["id"]]
            assert http(status_url, {"status": "done"})[1]["task"]["status"] == "done"
            assert http(status_url, {"status": "open"})[0] == 400
            _, created = http("/api/tasks", {"project": scope, "title": "复查后取消"})
            cancel = f"/api/task/{created['id']}/status"
            assert http(cancel, {"status": "doing"})[0] == 200
            assert http(cancel, {"status": "dropped"})[1]["task"]["status"] == "dropped"
            assert http("/api/tasks", {"project": "全部", "title": "错误范围"})[0] == 400
            assert http("/api/memories") == (200, [])
            assert http(f"/api/review-item/{decision['id']}/approve", {})[0] == 200
            _, memories = http("/api/memories")
            assert len(memories) == 1 and memories[0]["evidence_quote"] == decision["evidence_quote"]
    print("HTTP_TASK_LIFECYCLE_ATOMIC_PROMOTION_AND_HUMAN_MEMORY_APPROVAL=PASS")


if __name__ == "__main__":
    check_corpus()
    check_tasks()
