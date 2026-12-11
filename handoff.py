"""Compile a local handoff with a hard estimated-token budget."""

from contextlib import closing
import json
import re

from task_store import ACTIVE, list_tasks


CHINESE_CHARS = re.compile(r"[\u3400-\u9fff]")
FAST_SUMMARY = "快路径已跳过本地模型摘要；请直接依据下方结构化记忆与原文证据。"
NO_MEMORY = "- 未检索到与本任务直接相关的有效长期记忆。"
NO_EVIDENCE = "- 未检索到相关本地证据。请明确说明资料缺口。"
REDACTION_FLAG = "已自动脱敏明显的手机号、身份证号、邮箱或常见密钥；仍需人工检查其他敏感信息。"
OMITTED_MEMORY = "- 其余已确认记忆超出记忆预算，可在本地按项目查看。"
OMITTED_CITATIONS = "- 其余来源的路径和行号见任务包的结构化 sources。"


def estimate_tokens(text: str) -> int:
    chinese = len(CHINESE_CHARS.findall(text))
    return (chinese * 75 + (len(text) - chinese) * 30) // 100 + 1


def redact_handoff_text(text):
    original = text or ""
    value = re.sub(r"(?<!\d)1[3-9]\d{9}(?!\d)", "[手机号已脱敏]", original)
    value = re.sub(r"(?<!\d)\d{17}[\dXx](?!\d)", "[身份证号已脱敏]", value)
    value = re.sub(r"[A-Za-z0-9._%+-]+@[A-Za-z0-9.-]+\.[A-Za-z]{2,}", "[邮箱已脱敏]", value)
    value = re.sub(r"(?i)\b(sk-[A-Za-z0-9_-]{12,}|gh[pousr]_[A-Za-z0-9_]{20,})\b", "[密钥已脱敏]", value)
    return value, value != original


def _render(task, project, summary, status, memory, tasks, evidence, flags, created):
    return (
        f"# 大模型任务交接包\n\n"
        f"> 本地生成草稿，尚未发送。生成时间：{created}\n\n"
        f"## 1. 任务目标\n{task}\n\n"
        f"## 2. 项目范围\n{project}\n\n"
        f"## 3. 本地小模型整理摘要（草稿）\n{summary}\n\n"
        f"> 摘要状态：{status}。若与下方原文证据冲突，以原文为准。\n\n"
        f"## 4. 当前有效的本地记忆\n{memory}\n\n"
        f"{tasks}"
        f"## 5. 本地检索证据\n{evidence}\n\n"
        f"## 6. 既定约束与事实边界\n"
        f"- 区分已确认事实、建议、推断和待确认事项。引用来源路径及行号。\n"
        f"- 资料缺失时明确说明。证据冲突时列出冲突，不自行覆盖旧版本。\n\n"
        f"## 7. 本次交付要求\n"
        f"- 先给结论，再给依据、交付物、验收标准及未解决问题。\n\n"
        f"## 8. 外发前隐私检查\n{flags}\n"
        f"- 本地助手没有自动发送此任务包；发送前检查完整内容。\n"
    )


def _fit_text(value, fits, note):
    """Fit task text, which unlike source excerpts has no citation line boundaries."""
    if fits(value):
        return value
    if not fits(note):
        raise ValueError("Token 预算不足以容纳任务包的必要内容")
    lo, hi = 0, len(value)
    while lo < hi:
        mid = (lo + hi + 1) // 2
        if fits(value[:mid] + note):
            lo = mid
        else:
            hi = mid - 1
    prefix = value[:lo].rstrip()
    # The input was redacted first; do not leave a partial replacement marker.
    if prefix.rfind("[") > prefix.rfind("]"):
        prefix = prefix[:prefix.rfind("[")].rstrip()
    return prefix + note


def _summary(task, project, docs, memories, model_answer, use_local_model):
    if not use_local_model:
        return FAST_SUMMARY, "fast_path_skipped"
    fallback = "本地模型未生成摘要；请直接依据下方原文证据。"
    if not model_answer or not docs:
        return fallback, "fallback"
    try:
        prompt = (
            "请把证据整理为已确认事实、当前决策与约束、待确认事项及资料缺口。尽量注明来源文件名和行号。"
            "没有依据时说明资料未说明，不得把讨论稿写成已批准。当前任务：" + task
        )
        text = model_answer(prompt, project, [dict(d, content=d["content"][:850]) for d in docs[:2]],
                            [dict(m, content=m["content"][:180]) for m in memories[:2]])
        return text, "local_model_generated"
    except Exception as error:
        return "本地小模型摘要生成失败（" + type(error).__name__ + "）；请直接依据下方原文证据。", "fallback"


def _format_excerpt(doc, line, safe_content, fits):
    lines = safe_content.splitlines()
    if not lines:
        return line, False
    full = line + "\n\n" + safe_content
    if fits(full):
        return full, False
    note = f"\n...（已按 Token 预算截断，完整内容见源文件行 {doc['line_start']}-{doc['line_end']}）"
    lo, hi = 1, len(lines) - 1
    best = line
    while lo <= hi:
        mid = (lo + hi) // 2
        candidate = line + "\n\n" + "\n".join(lines[:mid]) + note
        if fits(candidate):
            best = candidate
            lo = mid + 1
        else:
            hi = mid - 1
    return best, True


def create_handoff(task, project, retrieve, retrieve_memories, connect, now,
                   model_answer=None, use_local_model=False, token_budget: int = 1500):
    task = str(task or "").strip()
    project = str(project or "全部").strip()
    if not task:
        raise ValueError("任务目标不能为空")
    if len(task) > 4000:
        raise ValueError("任务描述过长，请控制在4000字以内")
    if type(token_budget) is not int or token_budget <= 0:
        raise ValueError("token_budget 必须是正整数")

    docs = retrieve(task, project, top_k=8)
    docs = sorted(docs, key=lambda doc: doc["score"], reverse=True)
    memories = retrieve_memories(task, project, top_k=8)
    created = now()

    refs, citations, excerpts = [], [], []
    safe_task, task_redacted = redact_handoff_text(task)
    safe_project, project_redacted = redact_handoff_text(project)
    redacted_any = project_redacted
    for doc in docs:
        safe, changed = redact_handoff_text(doc["content"])
        excerpts.append(safe)
        redacted_any |= changed
        refs.append({key: doc[key] for key in ("path", "line_start", "line_end", "project", "score",
                     "retrieval_mode", "fts_rank", "vec_score", "rrf_score") if key in doc})
        safe_path, changed = redact_handoff_text(doc["path"])
        redacted_any |= changed
        citations.append(f"- {safe_path}（行 {doc['line_start']}-{doc['line_end']}）")

    pending_memory = []
    for memory in memories:
        safe, changed = redact_handoff_text(memory["content"])
        scope, scope_redacted = redact_handoff_text(memory["project"])
        redacted_any |= changed or scope_redacted
        pending_memory.append(
            f"- [{memory['kind']}] {safe}（项目：{scope}；记忆 #{memory['id']}；生效：{memory['effective_at']}）"
        )

    pending_tasks = []
    with closing(connect()) as c:
        tasks = list_tasks(c, project, ACTIVE, 10, priority_order=True)
    for row in tasks:
        title, changed = redact_handoff_text(row["title"])
        scope, scope_redacted = redact_handoff_text(row["project"])
        redacted_any |= changed or scope_redacted
        single_line_title = " ".join(title.split())
        single_line_scope = " ".join(scope.split())
        pending_tasks.append(
            f"- [{row['status']}/{row['priority']}] {single_line_title}（项目：{single_line_scope}；任务 #{row['id']}）"
        )

    flags = []
    if not docs:
        flags.append("未检索到直接支持本任务的本地资料；不要虚构背景。")
    else:
        flags.append("本任务包含本地资料引用；发送前确认公司内部信息可以外发。")
    if project == "全部":
        flags.append("项目范围为全部；交接前请确认没有混入其他项目资料。")
    if any(any(key in doc["path"] for key in ("客户", "合同", "原始资料", "待确认")) for doc in docs):
        flags.append("检索结果涉及客户、合同、原始资料或待确认事项；发送前必须人工检查。")
    if task_redacted:
        flags.append("任务描述中的明显个人标识符已脱敏。")
    if redacted_any or use_local_model:
        flags.append(REDACTION_FLAG)
    flag_text = "\n".join(f"- {flag}" for flag in flags)

    summary_status = "fallback" if use_local_model else "fast_path_skipped"
    summary = "本地模型摘要未纳入本任务包。" if use_local_model else FAST_SUMMARY
    memory_block = OMITTED_MEMORY if pending_memory else NO_MEMORY
    evidence_block = OMITTED_CITATIONS if docs else NO_EVIDENCE

    task_block = ""

    def render(task_text=None, summary_text=None, memory_text=None, tasks_text=None, evidence_text=None, status=None):
        return _render(safe_task if task_text is None else task_text, safe_project,
                       summary if summary_text is None else summary_text,
                       summary_status if status is None else status,
                       memory_block if memory_text is None else memory_text,
                       task_block if tasks_text is None else tasks_text,
                       evidence_block if evidence_text is None else evidence_text, flag_text, created)

    safe_task = _fit_text(safe_task, lambda value: estimate_tokens(render(task_text=value)) <= token_budget,
                          "\n…（任务描述已按 Token 预算截断，完整任务见本地记录。）")

    included_memory = []
    for i, entry in enumerate(pending_memory):
        trial = "\n".join([*included_memory, entry] + ([OMITTED_MEMORY] if i + 1 < len(pending_memory) else []))
        if estimate_tokens(trial) > token_budget * 0.30 or estimate_tokens(render(memory_text=trial)) > token_budget:
            break
        included_memory.append(entry)
        memory_block = trial

    task_lines = ["### 未完成待办"]
    for entry in pending_tasks:
        trial = "\n".join([*task_lines, entry]) + "\n\n"
        if estimate_tokens(trial) <= token_budget * 0.15 and estimate_tokens(render(tasks_text=trial)) <= token_budget:
            task_lines.append(entry)
            task_block = trial

    if use_local_model:
        model_text, model_status = _summary(task, project, docs, memories, model_answer, use_local_model)
        model_text, _ = redact_handoff_text(model_text)
        if (estimate_tokens(model_text) <= token_budget * 0.15
                and estimate_tokens(render(summary_text=model_text, status=model_status)) <= token_budget):
            summary, summary_status = model_text, model_status
        elif model_status == "local_model_generated":
            summary_status = "local_model_generated"
            if estimate_tokens(render()) > token_budget:
                summary_status = "fallback"

    shown = []
    for i, line in enumerate(citations):
        trial = "\n\n".join([*shown, line] + ([OMITTED_CITATIONS] if i + 1 < len(citations) else []))
        if estimate_tokens(render(evidence_text=trial)) > token_budget:
            break
        shown.append(line)
        evidence_block = trial

    truncated = len(docs) - len(shown)
    overflow = [OMITTED_CITATIONS] if len(shown) < len(docs) else []
    for i, line in enumerate(citations[:len(shown)]):
        def fits(candidate):
            evidence = "\n\n".join([*shown[:i], candidate, *shown[i + 1:], *overflow])
            return estimate_tokens(render(evidence_text=evidence)) <= token_budget

        shown[i], shortened = _format_excerpt(docs[i], line, excerpts[i], fits)
        truncated += int(shortened)
    if shown:
        evidence_block = "\n\n".join([*shown, *overflow])
    markdown = render()
    estimated = estimate_tokens(markdown)
    assert estimated <= token_budget
    with closing(connect()) as c, c:
        cur = c.execute("""
            INSERT INTO handoffs(created_at,project,task,markdown,source_refs_json,privacy_flags_json,status,
                                 estimated_tokens,token_budget,truncated_evidence_count)
            VALUES(?,?,?,?,?,?,'draft',?,?,?)
        """, (created, project, task, markdown, json.dumps(refs, ensure_ascii=False),
              json.dumps(flags, ensure_ascii=False), estimated, token_budget, truncated))
        handoff_id = cur.lastrowid
    return {
        "id": handoff_id, "created_at": created, "project": project,
        "task": task, "markdown": markdown, "sources": refs, "privacy_flags": flags, "status": "draft",
        "estimated_tokens": estimated, "token_budget": token_budget, "truncated_evidence_count": truncated,
    }
