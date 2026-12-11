from __future__ import annotations

from dataclasses import dataclass
from datetime import date
from pathlib import Path
import hashlib
import re

NEGATIVE_MARKERS = (
    "不代表", "不涉及项目立项", "尚未确认", "待客户确认", "仍待客户确认",
    "没有正式批准", "未批准", "尚未提交", "不能判断", "仍属", "不得将",
    "待审批", "待客户审批", "待确认", "未获批准", "尚未批准", "暂不能开展",
    "没有结论", "尚未形成决议", "待核实", "尚待", "未确认", "有待"
)
PROPOSAL = re.compile(r"建议(?!书)|讨论|(?<![模虚仿])拟(?=采|定|议|以|由|于|将|先|启|开|建|投|招|推|设|增|用|按)|争取|试点路径|(?:^|[:：，,；; ])计划(?=[下于在将先])|备选|草案")
ASSUMPTION = re.compile(r"如果|假设|预计|可能会|有望|以.{1,60}为前提|前提(?:是|条件)|在.{1,32}前提下|假定|假如|若(?=获|被|客|用|只|有|能|不|未|达|按|要|采|需|无|其|对|已|验|目)|[如若].{1,35}(?:则|再|方可|才可)")
SCOPE_CUE = re.compile(r"建议(?!书)|讨论稿|待确认|待审批|待审阅|待用户审阅|待对齐|未确认|假设|草案|草稿|备选|拟议|示例|演算|尚未启动")
LEAD = re.compile(r"以下|下列|本[段章节稿]|均为|如下|下面|这些|仅供|供讨论|[:：]\s*(?:\*{1,2})?$")
TASK_MARKERS = ("下一步", "待办", "核对", "明确", "补充", "先出", "批改后", "完成后")
EXPLICIT_CONFIRM_MARKERS = ("用户明确确认", "用户确认", "用户已确认", "用户明确要求", "用户明确决定")
REPORTED_APPROVAL_MARKERS = ("经客户书面批准", "客户已书面批准", "会议决议", "会议决定", "已批准")
PREFERENCE_MARKERS = ("以后", "今后", "长期", "默认", "偏好")
OLD_VERSION_MARKERS = ("较早", "旧版", "旧稿", "旧草稿", "历史草稿", "原版本", "原口径")
LATEST_MARKERS = ("最新", "更新记录", "当前版本", "现行", "取代", "替代")
ACTION_HINTS = {
    "withdrawn": "请人工关联原 memory_id，核对范围后作废旧记忆。",
    "correction": "请人工关联原 memory_id，并核对更正后的有效口径。",
    "conflict": "请人工关联冲突涉及的 memory_id，对照原始证据后决定保留或作废。",
    "project_mixed": "请人工按项目拆分证据并核对归属。",
}
DATE_PATTERN = r"(?<!\d)(\d{4})(?:-(\d{2})-(\d{2})|年\s*(\d{1,2})\s*月\s*(\d{1,2})\s*日)(?!\d)"
DATE = re.compile(DATE_PATTERN)
RECORD_DATE = re.compile(r"^\s*(?:[-*+]\s+)?[\[>\s\x60*]*" + DATE_PATTERN)
HEADING = re.compile(r"^\s{0,3}(#{1,6})\s+(.+?)\s*#*\s*$")
BULLET = re.compile(r"^\s*(?:[-+*]|\d+[.)、])\s+")
FENCE = re.compile(r"^\s{0,3}(\x60{3,}|~{3,})")
PROJECT_ALIAS = re.compile(r"项目[Ａ-ＺA-Z](?![A-Za-z])")
WITHDRAW = re.compile(r"撤回(?:之前|此前|原|该|上次)|(?:作废|取消|推翻)(?:此前|之前|原)(?:的)?(?:决策|决定|口径|记录)|(?:决定|决议|口径).{0,20}(?:已撤回|作废)|已撤回|予以作废")
CORRECT = re.compile(r"更正[：:]|更正为|口径更正|用户(?:明确)?纠正[：:]|此前记录有误|改为最新版本|勘误|原.{0,30}(?:表述|记录|说法)(?:错误|有误)|(?:原|旧)(?:口径|角色|版本).{0,35}(?:改为|调整为)")


def split_atomic(text: str) -> list[str]:
    """Split source text into verbatim atomic statements."""
    parts = re.split(r"(?<=[。！？!?])|(?<=[；;])|\n+", text or "")
    return [part.strip() for part in parts if part.strip()]


def _scope_kind(context):
    if ASSUMPTION.search(context):
        return "assumption"
    if any(marker in context for marker in NEGATIVE_MARKERS):
        return "pending_or_constraint"
    if SCOPE_CUE.search(context):
        return "proposal"
    return None


def classify_statement(statement: str, full_source: str = "", prev_heading: str = "",
                       prev_paragraph: str = "") -> tuple[str, bool]:
    """Return (classification, memory_eligible). All items still require review."""
    q = statement.strip()

    if any(x in q for x in ("存在冲突", "版本冲突", "口径冲突", "相互矛盾")):
        return "conflict", False
    if WITHDRAW.search(q):
        return "withdrawn", False
    if CORRECT.search(q):
        return "correction", False
    if any(x in q for x in ("不要保存", "不需要记住", "只按本次执行", "仅本次有效")):
        return "temporary_instruction", False
    if any(x in q for x in OLD_VERSION_MARKERS) and any(x in full_source for x in LATEST_MARKERS):
        return "superseded", False
    if any(x in q for x in NEGATIVE_MARKERS):
        if any(x in q for x in ("确认只针对", "不代表", "不涉及项目立项")):
            return "scope_boundary", False
        return "pending_or_constraint", False
    if ASSUMPTION.search(q):
        return "assumption", False
    inherited = _scope_kind(f"{prev_heading}\n{prev_paragraph}")
    if inherited:
        return inherited, False
    if PROPOSAL.search(q):
        return "proposal", False
    if any(x in q for x in EXPLICIT_CONFIRM_MARKERS):
        if any(x in q for x in PREFERENCE_MARKERS):
            return "explicitly_confirmed_preference", True
        return "explicitly_confirmed_decision", True
    if any(x in q for x in REPORTED_APPROVAL_MARKERS):
        return "reported_approval_unverified", False
    if any(x in q for x in ("已完成", "已经完成", "已办结", "已交付")):
        return "completed", False
    if any(x in q for x in TASK_MARKERS):
        return "todo", False
    return "source_assertion_unverified", False


def _date(match):
    if match:
        year, month, day, cn_month, cn_day = match.groups()
        try:
            return date(int(year), int(month or cn_month), int(day or cn_day)).isoformat()
        except ValueError:
            pass
    return None


def _first_date(text):
    return next((value for match in DATE.finditer(text) if (value := _date(match))), None)


@dataclass
class Statement:
    quote: str
    line: int
    heading: str
    lead: str
    record_date: str | None
    scope: frozenset[str]


def _source_lines(content):
    headings = []
    paragraph = []
    scope_leads = []
    previous = ""
    record = None
    fence = None
    in_frontmatter = False
    frontmatter_scope = ""

    lines = content.splitlines()
    has_frontmatter = any(line.strip() in ("---", "...") for line in lines[1:])
    for number, line in enumerate(lines, 1):
        if number == 1 and has_frontmatter and line.strip().lstrip("\ufeff") == "---":
            in_frontmatter = True
            continue
        if in_frontmatter:
            if line.strip() in ("---", "..."):
                in_frontmatter = False
            elif re.match(r"\s*(?:status|状态)\s*[:：]", line, re.I) and _scope_kind(line):
                frontmatter_scope = line
            continue
        if match := FENCE.match(line):
            delimiter = match.group(1)
            if fence is None:
                fence = delimiter
            elif delimiter[0] == fence[0] and len(delimiter) >= len(fence) and not line[match.end():].strip():
                fence = None
            continue
        if fence:
            continue
        if match := HEADING.match(line):
            level, title = len(match.group(1)), match.group(2)
            while headings and headings[-1][0] >= level:
                headings.pop()
            headings.append((level, title, _first_date(title)))
            paragraph.clear()
            scope_leads = [(depth, cue) for depth, cue in scope_leads if depth < level]
            previous = ""
            record = next((when for _, _, when in reversed(headings) if when), None if level == 1 else record)
            continue
        if not line.strip():
            if paragraph:
                previous = paragraph[-1]
                paragraph.clear()
            continue
        dated = _date(RECORD_DATE.match(line))
        if dated:
            record = dated
            paragraph.clear()
            scope_leads.clear()
            previous = ""
        if paragraph:
            previous = paragraph[-1]
            if BULLET.match(line):
                paragraph.clear()
        paragraph.append(line)
        lead = "\n".join(cue for _, cue in scope_leads) or previous
        yield number, line, headings, frontmatter_scope, lead, record, len(paragraph) == 1
        if _scope_kind(line) and LEAD.search(line):
            depth = headings[-1][0] if headings else 1
            if scope_leads and scope_leads[-1][0] == depth:
                scope_leads.pop()
            scope_leads.append((depth, line))


def _document_statements(content, projects):
    """Share paragraph project attribution across wrapped source lines."""
    def names(text):
        return frozenset(name for name in projects if name in text) | frozenset(PROJECT_ALIAS.findall(text))

    block = []
    for number, line, headings, metadata, lead, record, new_paragraph in _source_lines(content):
        if new_paragraph and block:
            yield from _block_statements(block, names)
            block.clear()
        heading = "\n".join([metadata, *(title for _, title, _ in headings)])
        inherited = next((scope for _, title, _ in reversed(headings) if (scope := names(title))), frozenset())
        block.append((number, line, heading, lead, record, inherited))
    if block:
        yield from _block_statements(block, names)


def _block_statements(block, names):
    text = "\n".join(row[1] for row in block)
    scope = names(text)
    for number, line, heading, lead, record, inherited in block:
        context = lead
        for quote in split_atomic(line):
            yield Statement(quote, number, heading, context, record, scope | inherited)
            if (LEAD.search(quote) and _scope_kind(quote)) or (ASSUMPTION.search(quote) and quote.endswith((";", "；"))):
                context = quote


def extract_review_items(project: str, source_path: str, content: str,
                         source_root: str | Path | None = None, *, known_projects=()) -> list[dict]:
    """Create review-only records with verbatim quotes and their original line numbers."""
    full_path = Path(source_root) / Path(source_path) if source_root and source_path else None
    source = full_path.read_bytes() if full_path and full_path.is_file() else (content or "").encode("utf-8")
    source_sha256 = hashlib.sha256(source).hexdigest()

    projects = {project, *known_projects} - {"全部", "全局", "其他", ""}
    statements = list(_document_statements(content or "", projects))
    latest = max((item.record_date for item in statements if item.record_date and not (item.scope - {project})),
                 default=None)
    revisions = [item for item in statements if WITHDRAW.search(item.quote) or CORRECT.search(item.quote)]
    out = []
    for item in statements:
        quote = item.quote
        kind, eligible = classify_statement(quote, content, item.heading, item.lead)
        historical = any(x in item.heading for x in OLD_VERSION_MARKERS) and any(x in content for x in LATEST_MARKERS)
        dated_old = latest and item.record_date and item.record_date < latest
        # A later revision with an explicit reference to the old claim invalidates that claim.
        subject = re.sub(r"^.*?用户(?:明确|已)?(?:确认|决定|要求)[：:，, ]*", "", quote).strip("。！？!?；; ")
        referenced = eligible and len(subject) >= 4 and any(
            later.line >= item.line and later.quote != quote and later.scope == item.scope
            and subject in later.quote for later in revisions
        )
        if item.scope - {project} and kind not in ACTION_HINTS:
            kind, eligible = "project_mixed", False
        elif (historical or dated_old or referenced) and kind in (
            "explicitly_confirmed_decision", "explicitly_confirmed_preference",
            "reported_approval_unverified", "source_assertion_unverified", "todo"
        ):
            kind, eligible = "superseded", False
        out.append({
            "project": project, "source_path": source_path, "source_sha256": source_sha256,
            "line_start": item.line, "line_end": item.line, "kind": kind,
            "content": quote, "evidence_quote": quote, "memory_eligible": eligible,
            "review_status": "pending_review", "statement_date": _first_date(quote) or item.record_date,
            "action_hint": ACTION_HINTS.get(kind),
        })
    return out
