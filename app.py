from __future__ import annotations
from contextlib import closing
from functools import partial
import argparse
import json
import os
import re
import sqlite3
import time
import urllib.request
from pathlib import Path
from datetime import datetime
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from urllib.parse import parse_qs, urlparse

import hybrid_search
import task_store

ROOT = Path(__file__).resolve().parent
CONFIG = {}
CONFIG_DIR = ROOT
DATA = ROOT / "data"
DB = DATA / "memory_hub.sqlite3"


def configure(path=None):
    global CONFIG, CONFIG_DIR, DATA, DB
    path = path or os.environ.get("LOCAL_MEMORY_HUB_CONFIG")
    if path is None:
        local = ROOT / "config.json"
        path = local if local.is_file() else ROOT / "config.example.json"
    path = Path(path).expanduser().resolve()
    config = json.loads(path.read_text(encoding="utf-8-sig"))
    if not isinstance(config, dict):
        raise ValueError("配置必须是 JSON 对象")
    database = (path.parent / config.get("db_path", "data/memory_hub.sqlite3")).resolve()
    port = config.get("http_port", 8765)
    if type(port) is not int or not 1 <= port <= 65535:
        raise ValueError("http_port 必须在 1 至 65535 之间")
    model_base = config.get("model_base_url")
    if model_base:
        parsed = urlparse(model_base)
        if (parsed.scheme != "http" or parsed.hostname not in {"127.0.0.1", "localhost", "::1"}
                or parsed.username or parsed.password or parsed.query or parsed.fragment):
            raise ValueError("model_base_url 必须是本机 HTTP 服务地址")
    roots = config.get("source_roots", [])
    if not isinstance(roots, list) or not all(isinstance(root, dict) for root in roots):
        raise ValueError("source_roots 必须是来源对象列表")
    aliases = [root.get("alias") for root in roots]
    if (any(not isinstance(alias, str) or not re.fullmatch(r"[A-Za-z0-9_-]+", alias) for alias in aliases)
            or len(aliases) != len(set(aliases))):
        raise ValueError("来源别名必须唯一且只含英文字母、数字、横线或下划线")
    CONFIG, CONFIG_DIR, DATA, DB = config, path.parent, database.parent, database


def http_port():
    return CONFIG.get("http_port", 8765)


def model_base_url():
    return (CONFIG.get("model_base_url") or "").rstrip("/")


class NoRedirect(urllib.request.HTTPRedirectHandler):
    def redirect_request(self, req, fp, code, msg, headers, newurl):
        return None


def local_model_opener():
    return urllib.request.build_opener(urllib.request.ProxyHandler({}), NoRedirect())


def now():
    return datetime.now().astimezone().isoformat(timespec="seconds")

def connect(db_path=None):
    c = sqlite3.connect(db_path if db_path is not None else DB, timeout=20)
    c.row_factory = sqlite3.Row
    c.execute("PRAGMA journal_mode=WAL")
    c.execute("PRAGMA foreign_keys=ON")
    return c

def init_db():
    DATA.mkdir(parents=True, exist_ok=True)
    with closing(connect()) as c, c:
        c.executescript("""
        CREATE TABLE IF NOT EXISTS sources(
          id INTEGER PRIMARY KEY, path TEXT UNIQUE NOT NULL, title TEXT NOT NULL,
          project TEXT NOT NULL, sha256 TEXT NOT NULL, imported_at TEXT NOT NULL
        );
        CREATE TABLE IF NOT EXISTS chunks(
          id INTEGER PRIMARY KEY, source_id INTEGER NOT NULL REFERENCES sources(id) ON DELETE CASCADE,
          chunk_no INTEGER NOT NULL, line_start INTEGER NOT NULL, line_end INTEGER NOT NULL,
          content TEXT NOT NULL
        );
        CREATE INDEX IF NOT EXISTS idx_chunks_source ON chunks(source_id);
        CREATE TABLE IF NOT EXISTS memories(
          id INTEGER PRIMARY KEY, project TEXT NOT NULL, kind TEXT NOT NULL DEFAULT 'preference',
          content TEXT NOT NULL, status TEXT NOT NULL DEFAULT 'active',
          created_at TEXT NOT NULL, effective_at TEXT NOT NULL, supersedes_id INTEGER,
          correction_note TEXT, source_path TEXT, source_line_start INTEGER,
          source_line_end INTEGER, evidence_quote TEXT
        );
        CREATE INDEX IF NOT EXISTS idx_memories_project_status ON memories(project,status);
        CREATE TABLE IF NOT EXISTS review_items(
          id INTEGER PRIMARY KEY, project TEXT NOT NULL, source_path TEXT NOT NULL,
          source_sha256 TEXT NOT NULL, source_line_start INTEGER NOT NULL,
          source_line_end INTEGER NOT NULL, kind TEXT NOT NULL, content TEXT NOT NULL,
          evidence_quote TEXT NOT NULL, memory_eligible INTEGER NOT NULL DEFAULT 0,
          review_status TEXT NOT NULL DEFAULT 'pending_review', created_at TEXT NOT NULL,
          reviewed_at TEXT, reviewer_note TEXT, approved_memory_id INTEGER
        );
        CREATE INDEX IF NOT EXISTS idx_review_items_status ON review_items(review_status,created_at);
        CREATE TABLE IF NOT EXISTS handoffs(
          id INTEGER PRIMARY KEY, created_at TEXT NOT NULL, project TEXT NOT NULL,
          task TEXT NOT NULL, markdown TEXT NOT NULL, source_refs_json TEXT NOT NULL,
          privacy_flags_json TEXT NOT NULL, status TEXT NOT NULL DEFAULT 'draft'
        );
        CREATE INDEX IF NOT EXISTS idx_handoffs_created ON handoffs(created_at);
        CREATE TABLE IF NOT EXISTS interactions(
          id INTEGER PRIMARY KEY, created_at TEXT NOT NULL, project TEXT NOT NULL,
          question TEXT NOT NULL, answer TEXT NOT NULL, route TEXT NOT NULL,
          latency_ms INTEGER NOT NULL, sources_json TEXT NOT NULL
        );
        """)
        c.execute("BEGIN IMMEDIATE")
        source_columns = {row["name"] for row in c.execute("PRAGMA table_info(sources)")}
        for column, ddl in [
            ("root_alias", "TEXT NOT NULL DEFAULT 'local_archive'"),
            ("abs_path", "TEXT"),
            ("mtime", "REAL"),
            ("file_size", "INTEGER"),
            ("is_deleted", "INTEGER NOT NULL DEFAULT 0"),
            ("is_archived", "INTEGER NOT NULL DEFAULT 0"),
        ]:
            if column not in source_columns:
                c.execute(f"ALTER TABLE sources ADD COLUMN {column} {ddl}")

        if "is_archived" not in source_columns:
            c.executemany("UPDATE sources SET is_archived=1 WHERE id=?", (
                (row["source_id"],) for row in c.execute("SELECT source_id,content FROM chunks WHERE chunk_no=0")
                if hybrid_search.archived_frontmatter(row["content"])
            ))

        handoff_columns = {row["name"] for row in c.execute("PRAGMA table_info(handoffs)")}
        for column in ("estimated_tokens", "token_budget", "truncated_evidence_count"):
            if column not in handoff_columns:
                c.execute(f"ALTER TABLE handoffs ADD COLUMN {column} INTEGER")

        task_store.init_tasks(c)
        review_columns = {row["name"] for row in c.execute("PRAGMA table_info(review_items)")}
        for column in ("statement_date", "action_hint"):
            if column not in review_columns:
                c.execute(f"ALTER TABLE review_items ADD COLUMN {column} TEXT")

        hybrid_search.init_indexes(c)

        # Backward-compatible migration for databases created before source provenance fields.
        memory_columns = {row["name"] for row in c.execute("PRAGMA table_info(memories)")}
        for column, ddl in [
            ("source_path", "TEXT"),
            ("source_line_start", "INTEGER"),
            ("source_line_end", "INTEGER"),
            ("evidence_quote", "TEXT")
        ]:
            if column not in memory_columns:
                c.execute(f"ALTER TABLE memories ADD COLUMN {column} {ddl}")

def split_chunks(text, max_chars=1100, overlap_lines=2):
    lines = text.splitlines()
    out, buf, start = [], [], 1
    for n, line in enumerate(lines, 1):
        if not buf:
            start = n
        if sum(len(x) for x in buf) + len(line) > max_chars and buf:
            out.append((start, n-1, "\n".join(buf)))
            buf = buf[-overlap_lines:] if overlap_lines else []
            start = n - len(buf)
        buf.append(line)
    if buf:
        out.append((start, len(lines), "\n".join(buf)))
    return out

DEFAULT_PROJECT_RULES = []


def source_roots():
    roots = CONFIG.get("source_roots", [{"alias": "local_archive", "path": "data/source", "readonly": False}])
    return [dict(root, path=(CONFIG_DIR / root["path"]).resolve()) for root in roots]


def index_sources():
    from source_indexer import index_all_roots
    counts = index_all_roots(connect, source_roots(), CONFIG.get("ignore_patterns", []),
                             CONFIG.get("project_rules", DEFAULT_PROJECT_RULES), split_chunks, now)
    hybrid_search.schedule_embeddings(Path(DB).resolve(), partial(connect, DB), get_embedding_provider(), now)
    return counts["updated_sources"]


def get_embedding_provider():
    path = CONFIG_DIR / CONFIG.get("embedding_model_dir", "models/embeddings/bge-small-zh-v1.5")
    return hybrid_search.embedding_provider(path.resolve())


def archive_root():
    for root in source_roots():
        if root["alias"] == "local_archive" and not root.get("readonly"):
            return Path(root["path"])
    raise ValueError("未配置可写的本地归档目录")


def tokens(s):
    out = []
    for part in re.findall(r"[a-z0-9_]+|[\u4e00-\u9fff]+", s.lower()):
        if re.fullmatch(r"[\u4e00-\u9fff]+", part):
            if len(part) == 1:
                out.append(part)
            else:
                out.extend(part[i:i+2] for i in range(len(part)-1))
                if len(part) >= 3:
                    out.extend(part[i:i+3] for i in range(len(part)-2))
        else:
            out.append(part)
    stop = {"这个","那个","一下","怎么","如何","什么","哪些","是否","可以","一个","目前","已经","我们","他们","以及","还有","是不是","项目"}
    return [x for x in out if x not in stop and len(x) > 1]

def retrieve(query, project="全部", top_k=3, *, include_global=False, include_history=None):
    readonly = {root["alias"] for root in source_roots() if root.get("readonly")}
    return hybrid_search.retrieve(connect, get_embedding_provider(), readonly, query, project, top_k,
                                  include_global=include_global, include_history=include_history)

def retrieve_memories(query, project="全部", top_k=5):
    q = set(tokens(query))
    with closing(connect()) as c, c:
        if project == "全部":
            rows = c.execute("SELECT * FROM memories WHERE status='active'").fetchall()
        else:
            rows = c.execute("SELECT * FROM memories WHERE status='active' AND project IN (?, '全局')",
                             (project,)).fetchall()
    scored = [(sum(r["content"].lower().count(t) for t in q), r) for r in rows]
    scored = [(s,r) for s,r in scored if s > 0]
    scored.sort(key=lambda x:x[0], reverse=True)
    return [dict(r) for _,r in scored[:top_k]]

def save_memory(project, content, kind="preference", memory_id=None,
                source_path=None, source_line_start=None, source_line_end=None, evidence_quote=None):
    if not content.strip():
        raise ValueError("记忆内容不能为空")
    with closing(connect()) as c, c:
        old_id = None
        if memory_id:
            old = c.execute("SELECT id,project FROM memories WHERE id=?", (int(memory_id),)).fetchone()
            if not old:
                raise ValueError("找不到要更正的记忆")
            if old["project"] != project:
                raise ValueError("项目范围不一致，不能跨项目更正")
            old_id = old["id"]
            c.execute("UPDATE memories SET status='corrected' WHERE id=?", (old_id,))
        cur = c.execute("""INSERT INTO memories(
                           project,kind,content,status,created_at,effective_at,supersedes_id,correction_note,
                           source_path,source_line_start,source_line_end,evidence_quote
                           ) VALUES(?,?,?,'active',?,?,?,?,?,?,?,?)""",
                        (project,kind,content,now(),now(),old_id,"用户更正" if old_id else None,
                         source_path,source_line_start,source_line_end,evidence_quote))
        return cur.lastrowid

def review_projects(c):
    rows = c.execute("""
        SELECT project FROM sources WHERE is_deleted=0
        UNION SELECT project FROM memories
        UNION SELECT project FROM tasks
    """)
    return {row["project"] for row in rows if row["project"].strip()}


def create_review_items(project, source_path, content, source_root=None, *, line_offset=0):
    from memory_review import extract_review_items
    with closing(connect()) as c, c:
        items = extract_review_items(project, source_path, content, source_root,
                                     known_projects=review_projects(c))
        if not items:
            return 0
        c.execute("BEGIN IMMEDIATE")
        existing = c.execute(
            "SELECT COUNT(*) n FROM review_items WHERE project=? AND source_path=? AND source_sha256=?",
            (project, source_path, items[0]["source_sha256"])
        ).fetchone()["n"]
        if existing:
            return int(existing)
        for item in items:
            c.execute("""INSERT INTO review_items(
                project,source_path,source_sha256,source_line_start,source_line_end,
                kind,content,evidence_quote,memory_eligible,review_status,created_at,statement_date,action_hint
                ) VALUES(?,?,?,?,?,?,?,?,?,'pending_review',?,?,?)""",
                (item["project"],item["source_path"],item["source_sha256"],
                 item["line_start"]+line_offset,item["line_end"]+line_offset,item["kind"],item["content"],
                 item["evidence_quote"],int(item["memory_eligible"]),now(),
                 item["statement_date"],item["action_hint"]))
    return len(items)

def approve_review_item(review_id):
    with closing(connect()) as c, c:
        c.execute("BEGIN IMMEDIATE")
        item = c.execute("SELECT * FROM review_items WHERE id=?", (int(review_id),)).fetchone()
        if not item:
            raise ValueError("找不到该审核条目")
        if item["review_status"] != "pending_review":
            raise ValueError("该条目已经处理，不能重复审核")
        allowed_kinds = {"explicitly_confirmed_decision", "explicitly_confirmed_preference"}
        if not item["memory_eligible"] or item["kind"] not in allowed_kinds:
            raise ValueError("该条目不是明确确认的决策或偏好候选，禁止写入长期记忆")
        memory_kind = "preference" if item["kind"] == "explicitly_confirmed_preference" else "decision"
        stamp = now()
        cur = c.execute("""INSERT INTO memories(
            project,kind,content,status,created_at,effective_at,source_path,
            source_line_start,source_line_end,evidence_quote
            ) VALUES(?, ?, ?, 'active', ?, ?, ?, ?, ?, ?)""",
            (item["project"],memory_kind,item["content"],stamp,stamp,item["source_path"],
             item["source_line_start"],item["source_line_end"],item["evidence_quote"]))
        memory_id = cur.lastrowid
        c.execute("""UPDATE review_items SET review_status='approved',reviewed_at=?,
                     approved_memory_id=? WHERE id=?""",(stamp,memory_id,int(review_id)))
        return memory_id

def reject_review_item(review_id, note="用户驳回"):
    with closing(connect()) as c, c:
        c.execute("BEGIN IMMEDIATE")
        item = c.execute("SELECT review_status FROM review_items WHERE id=?", (int(review_id),)).fetchone()
        if not item:
            raise ValueError("找不到该审核条目")
        if item["review_status"] != "pending_review":
            raise ValueError("该条目已经处理，不能重复审核")
        c.execute("UPDATE review_items SET review_status='rejected',reviewed_at=?,reviewer_note=? WHERE id=?",
                  (now(),str(note)[:500],int(review_id)))
    return True

def classify_route(question, evidence_count):
    q = question.lower()
    cloud_terms = ["深度研究","实时","最新政策","估值","法律","合规判断","预测未来","复杂分析","多目标优化","宏观判断","跨行业研究","roi","建议领导选","云端交接","上云"]
    if any(x in q for x in cloud_terms):
        return "建议升级云端：任务需要更强推理或外部信息"
    if len(question) > 260 and evidence_count < 3:
        return "建议升级云端：问题复杂且本地证据不足"
    return "本地处理"

def model_answer(question, project, docs, memories):
    context = []
    for doc in docs:
        d = hybrid_search.focused_passage(doc, question)
        context.append(f"[来源文件: {d['path']}；行 {d['line_start']}-{d['line_end']}]\n{d['content']}")
    for m in memories:
        context.append(f"[本地记忆 #{m['id']}；项目: {m['project']}；生效: {m['effective_at']}]\n{m['content']}")
    base = model_base_url()
    if not base:
        raise ValueError("未配置本地模型")
    system = (
        "只依据提供的项目证据与其适用范围回答，信息不足时直说。"
        "区分已确认事项、假设、讨论稿与待确认事项。出现多个口径时优先使用日期最新且有证据支持的版本，"
        "注明冲突与时间边界。每项事实引用来源路径和行号，不跨项目使用证据。"
    )
    user = f"项目范围：{project}\n问题：{question}\n\n可用证据：\n" + ("\n\n".join(context) or "无")
    payload = {"model": CONFIG.get("model_name", "local-model"),
               "messages": [{"role": "system", "content": system}, {"role": "user", "content": user}],
               "temperature": 0.1, "max_tokens": 400, "stream": False}
    req = urllib.request.Request(base + "/v1/chat/completions", data=json.dumps(payload).encode("utf-8"),
                                 headers={"Content-Type": "application/json"}, method="POST")
    opener = local_model_opener()
    with opener.open(req, timeout=120) as resp:
        data = json.loads(resp.read().decode("utf-8"))
    return data["choices"][0]["message"]["content"]

def handle_memory_command(question, project="全部"):
    q = question.strip()
    if any(x in q for x in ["不要保存", "临时要求", "本次临时"]):
        return None
    is_correction = q.startswith(("更正", "修改记忆", "更新记忆"))
    is_remember = q.startswith(("记住", "请记住", "只记住"))
    if not (is_correction or is_remember):
        return None
    scope = "全局" if "全局" in q else project
    if scope in ("全部", "", None):
        scope = "全局"
    content = q.split("：", 1)[1] if "：" in q else (q.split(":", 1)[1] if ":" in q else q)
    content = content.strip().strip("。；; ")
    if is_correction:
        topic = q.split("：", 1)[0] if "：" in q else q.split(":", 1)[0]
        topic = re.sub(r"^(更正|修改记忆|更新记忆)(刚才的|之前的)?", "", topic).strip(" 的")
        m = re.search(r"改为[“\"](.+?)[”\"]", content)
        if m:
            content = (topic + "：" if topic else "") + m.group(1).strip()
        with closing(connect()) as c, c:
            old = c.execute("SELECT id FROM memories WHERE project=? AND status='active' ORDER BY id DESC LIMIT 1", (scope,)).fetchone()
        if not old:
            return "没有找到该项目可更正的有效记忆；没有写入任何内容。"
        new_id = save_memory(scope, content, memory_id=old["id"])
        return f"已更正本地记忆：旧记录 #{old['id']} 已保留并标记为 corrected，新记录 #{new_id} 已生效。"
    if not content:
        return "记忆内容为空，没有保存。"
    topic = q.split("：", 1)[0] if "：" in q else q.split(":", 1)[0]
    topic = re.sub(r"^(请记住|只记住|记住)(一条)?", "", topic).strip(" 的")
    if topic:
        content = topic + "：" + content
    new_id = save_memory(scope, content)
    return f"已保存本地记忆 #{new_id}（范围：{scope}）。可以在记忆列表中查看或更正。"

def handle_chat(question, project="全部"):
    t0 = time.perf_counter()
    memory_ack = handle_memory_command(question, project)
    if memory_ack is not None:
        latency = int((time.perf_counter()-t0)*1000)
        with closing(connect()) as c, c:
            c.execute("INSERT INTO interactions(created_at,project,question,answer,route,latency_ms,sources_json) VALUES(?,?,?,?,?,?,?)",
                      (now(),project,question,memory_ack,"本地记忆操作",latency,"[]"))
        return {"answer":memory_ack,"route":"本地记忆操作","handoff":"","sources":[],
                "latency_ms":latency,"evidence_count":0,"memory_count":1}
    docs = retrieve(question, project)
    memories = retrieve_memories(question, project)
    route = classify_route(question, len(docs))
    handoff = ""
    evidence = []
    for doc in docs:
        excerpt = hybrid_search.focused_passage(doc, question, max_chars=680)
        evidence.append(f"[{excerpt['path']}，行 {excerpt['line_start']}-{excerpt['line_end']}]\n{excerpt['content']}")
    for memory in memories:
        citation = (f"；{memory['source_path']} 行 {memory['source_line_start']}-{memory['source_line_end']}"
                    if memory["source_path"] else "")
        evidence.append(f"[本地记忆 #{memory['id']}｜{memory['project']}{citation}]\n{memory['content']}")
    answer = ("检索到的本地证据：\n\n" + "\n\n".join(evidence)) if evidence else "当前项目缺少相关证据。"
    if route != "本地处理":
        from handoff import create_handoff
        handoff = create_handoff(question, project, retrieve, retrieve_memories, connect, now)["markdown"]
    elif model_base_url() and evidence:
        try:
            answer = model_answer(question, project, docs, memories)
        except (OSError, ValueError, KeyError, IndexError, TypeError):
            answer = "本地模型未返回有效回答。\n\n" + answer
    latency = int((time.perf_counter()-t0)*1000)
    sources = [{key: d[key] for key in ("path", "line_start", "line_end", "score",
                 "retrieval_mode", "fts_rank", "vec_score", "rrf_score")} for d in docs]
    with closing(connect()) as c, c:
        c.execute("INSERT INTO interactions(created_at,project,question,answer,route,latency_ms,sources_json) VALUES(?,?,?,?,?,?,?)",
                  (now(),project,question,answer,route,latency,json.dumps(sources,ensure_ascii=False)))
    return {"answer":answer,"route":route,"handoff":handoff,"sources":sources,"latency_ms":latency,
            "evidence_count":len(docs),"memory_count":len(memories)}

HTML = r"""<!doctype html><html lang="zh-CN"><meta charset="utf-8"><meta name="viewport" content="width=device-width,initial-scale=1">
<title>Local Memory Hub</title><style>
body{font-family:Segoe UI,Microsoft YaHei,sans-serif;background:#f4f6f8;margin:0;color:#182230}
main{max-width:980px;margin:28px auto;padding:0 18px}.card{background:white;border:1px solid #e2e7ee;border-radius:14px;padding:18px;margin:14px 0}
h1{font-size:25px;margin:0 0 6px}.muted{color:#64748b;font-size:13px}label{display:block;font-weight:600;margin:12px 0 6px}
select,input,textarea{box-sizing:border-box;width:100%;padding:11px;border:1px solid #cbd5e1;border-radius:8px;font:inherit}
textarea{min-height:90px;resize:vertical}button{background:#1d4ed8;color:white;border:0;border-radius:8px;padding:10px 16px;font:inherit;cursor:pointer;margin-top:10px}
button.secondary{background:#475569}.answer{white-space:pre-wrap;line-height:1.65}.row{display:flex;gap:12px;flex-wrap:wrap}.row>*{flex:1;min-width:200px}
pre{white-space:pre-wrap;overflow-wrap:anywhere;background:#f8fafc;padding:12px;border-radius:8px}.hidden{display:none}
</style><main><h1>Local Memory Hub</h1><div class="muted">在本机检索 Markdown、审核记忆与生成带引用的交接包。</div>
<div class="card"><div id="status" class="muted">正在检查本地模型与资料库…</div>
<label>项目范围</label><select id="project"><option>全部</option><option>全局</option></select>
<label>输入问题</label><textarea id="question" placeholder="例如：星海助手的离线索引方案是什么？"></textarea>
<div class="row"><button id="askBtn" onclick="ask()">本地提问</button><button id="handoffBtn" class="secondary" onclick="makeHandoff()">整理背景并生成任务包</button></div><div id="result" class="hidden"><hr><div id="route" class="muted"></div><h3>回答</h3><div id="answer" class="answer"></div><h3>检索依据</h3><pre id="sources"></pre><div id="handoffbox" class="hidden"><h3>云端交接草稿（未发送）</h3><textarea id="handoff" readonly></textarea><button class="secondary" onclick="navigator.clipboard.writeText(document.getElementById('handoff').value)">复制交接文本</button></div></div></div>
<div id="taskpack" class="card hidden">
<h3>大模型任务上下文包</h3>
<div id="handoffmeta" class="muted">本地整理，尚未发送。</div>
<div id="privacyFlags" class="muted"></div>
<label>任务包预览</label><textarea id="taskpackText" readonly style="min-height:360px;font-family:Consolas,Microsoft YaHei,monospace"></textarea>
<div class="row"><button onclick="copyTaskpack()">复制任务包</button><button class="secondary" onclick="openChatGPT()">打开新的 ChatGPT 窗口</button></div>
<label>历史任务包</label><select id="handoffHistory" onchange="loadHandoff(this.value)"><option value="">选择历史任务包</option></select>
</div>
<div class="card">
<h3>云端结果回流</h3>
<div class="muted">把新 ChatGPT 窗口完成的回答粘贴回来。归档后作为“待审核”资料参与本地检索，不会自动变成已批准决策。</div>
<label>所属项目</label><select id="resultProject"><option>全局</option><option>其他</option></select>
<label>结果标题</label><input id="resultTitle" placeholder="例如：星海助手的离线索引方案"/>
<label>对应任务（可选）</label><input id="resultTask" placeholder="简要说明这份结果对应哪个任务"/>
<label>粘贴大模型返回内容</label><textarea id="resultContent" style="min-height:220px" placeholder="将新窗口的完整回答粘贴到这里…"></textarea>
<button class="secondary" onclick="archiveCloudResult()">确认归档到本地知识库</button>
<div id="resultStatus" class="muted"></div>
</div>
<div class="card">
<h3>待审核的记忆与任务</h3>
<div class="muted">所有新条目默认待审核。只有原文明确记载“用户确认”的决策或长期偏好才允许写入长期记忆；建议、待办、历史冲突和待确认事项不会自动转为记忆。</div>
<div id="reviewList" class="answer">正在读取审核队列…</div>
</div>
<div class="card"><h3>可更正的本地记忆</h3><div class="muted">记忆按项目隔离；更正会保留旧记录并标记为已更正。</div>
<label>项目</label><select id="mproject"><option>全局</option></select>
<label>记忆内容</label><textarea id="mcontent" placeholder="例如：交接材料优先采用结论先行。"></textarea>
<div class="row"><div><label>更正已有记忆编号（可留空）</label><input id="mid" placeholder="留空表示新增"></div><div><label>类型</label><select id="mkind"><option value="preference">偏好</option><option value="project_state">项目状态</option><option value="decision">决策</option></select></div></div>
<button onclick="saveMemory()">保存 / 更正记忆</button><div id="mstatus" class="muted"></div></div>
</main><script>
async function refresh(){try{let r=await fetch('/api/health');let j=await r.json();document.getElementById('status').textContent='模型：'+(j.model?'在线':'未就绪')+'；资料：'+j.sources+' 份；记忆：'+j.memories+' 条；数据库：'+(j.db?'正常':'异常')}catch(e){document.getElementById('status').textContent='本地服务未响应：'+e}}
async function loadProjects(){
  try{
    const response=await fetch("/api/projects");
    if(!response.ok)return;
    const projects=await response.json();
    for(const id of ["project","resultProject","mproject"]){
      const select=document.getElementById(id);
      const existing=new Set(Array.from(select.options,option=>option.value));
      for(const project of projects){
        if(!existing.has(project))select.add(new Option(project,project));
      }
    }
  }catch(e){/* Keep the built-in choices if the request fails. */}
}
async function ask(){let q=document.getElementById('question').value.trim();if(!q)return;let b=document.getElementById('askBtn');b.disabled=true;b.textContent='处理中…';try{let r=await fetch('/api/chat',{method:'POST',headers:{'Content-Type':'application/json'},body:JSON.stringify({message:q,project:document.getElementById('project').value})});let j=await r.json();document.getElementById('result').classList.remove('hidden');document.getElementById('route').textContent='处理方式：'+j.route+'｜用时：'+j.latency_ms+' ms｜证据片段：'+j.evidence_count;document.getElementById('answer').textContent=j.answer;document.getElementById('sources').textContent=j.sources.map(x=>x.path+'（行 '+x.line_start+'-'+x.line_end+'）').join('\n')||'无';let hb=document.getElementById('handoffbox');if(j.handoff){hb.classList.remove('hidden');document.getElementById('handoff').value=j.handoff}else{hb.classList.add('hidden')}}catch(e){alert('请求失败：'+e)}finally{b.disabled=false;b.textContent='本地提问'}}
let currentTaskpack = "";
async function makeHandoff(){
  const task=document.getElementById("question").value.trim();
  const project=document.getElementById("project").value;
  if(!task){alert("请先写明要交给大模型完成的任务。");return;}
  const b=document.getElementById("handoffBtn");
  b.disabled=true;b.textContent="正在检索并整理…";
  try{
    const r=await fetch("/api/handoff",{method:"POST",headers:{"Content-Type":"application/json"},body:JSON.stringify({task,project})});
    const j=await r.json();
    if(!r.ok)throw new Error(j.error||"生成任务包失败");
    currentTaskpack=j.markdown;
    document.getElementById("taskpack").classList.remove("hidden");
    document.getElementById("handoffmeta").textContent="任务包 #"+j.id+"｜项目："+j.project+"｜证据："+j.sources.length+" 条｜状态：草稿，未发送";
    document.getElementById("privacyFlags").textContent="外发前检查："+(j.privacy_flags.length?j.privacy_flags.join("；"):"未发现明显风险");
    document.getElementById("taskpackText").value=currentTaskpack;
    await loadHandoffs(String(j.id));
    document.getElementById("taskpack").scrollIntoView({behavior:"smooth",block:"start"});
  }catch(e){alert("任务包生成失败："+e.message);}
  finally{b.disabled=false;b.textContent="整理背景并生成任务包";}
}
async function copyTaskpack(){
  if(!currentTaskpack)return;
  const box=document.getElementById("taskpackText");
  try{await navigator.clipboard.writeText(currentTaskpack);document.getElementById("handoffmeta").textContent+="｜已复制到剪贴板";}
  catch(e){box.focus();box.select();document.execCommand("copy");document.getElementById("handoffmeta").textContent+="｜已尝试复制，请检查剪贴板";}
}
function openChatGPT(){
  window.open("https://chatgpt.com/","_blank","noopener,noreferrer");
}
async function loadHandoffs(selectedId){
  try{
    const r=await fetch("/api/handoffs");const items=await r.json();
    const sel=document.getElementById("handoffHistory");sel.replaceChildren();
    const first=document.createElement("option");first.value="";first.textContent="选择历史任务包";sel.appendChild(first);
    for(const item of items){
      const opt=document.createElement("option");opt.value=String(item.id);
      opt.textContent="#"+item.id+"｜"+item.project+"｜"+item.task.slice(0,48);
      sel.appendChild(opt);
    }
    if(selectedId){sel.value=selectedId;}
  }catch(e){/* history is optional; current task package remains available */}
}
async function loadHandoff(id){
  if(!id)return;
  try{
    const r=await fetch("/api/handoff/"+encodeURIComponent(id));const j=await r.json();
    if(!r.ok)throw new Error(j.error||"读取失败");
    currentTaskpack=j.markdown;
    document.getElementById("taskpack").classList.remove("hidden");
    document.getElementById("handoffmeta").textContent="任务包 #"+j.id+"｜项目："+j.project+"｜证据："+j.sources.length+" 条｜状态："+j.status;
    document.getElementById("privacyFlags").textContent="外发前检查："+(j.privacy_flags.length?j.privacy_flags.join("；"):"未发现明显风险");
    document.getElementById("taskpackText").value=currentTaskpack;
  }catch(e){alert("读取历史任务包失败："+e.message);}
}

async function archiveCloudResult(){
  const project=document.getElementById("resultProject").value;
  const title=document.getElementById("resultTitle").value.trim()||"大模型返回结果";
  const task=document.getElementById("resultTask").value.trim();
  const content=document.getElementById("resultContent").value.trim();
  const status=document.getElementById("resultStatus");
  if(!content){alert("请先粘贴大模型返回内容。");return;}
  if(!confirm("确认将这份云端返回原文保存在本地知识库，并参与后续检索？归档后仍标记为待审核，不会自动写成已批准决策。"))return;
  status.textContent="正在归档并更新本地索引…";
  try{
    const r=await fetch("/api/result",{method:"POST",headers:{"Content-Type":"application/json"},body:JSON.stringify({project,title,task,content})});
    const j=await r.json();
    if(!r.ok)throw new Error(j.error||"归档失败");
    status.textContent="已归档："+j.path+"｜"+j.characters+" 字｜新增索引来源："+j.updated_sources+"｜生成待审核条目："+j.review_items_created+"。";
    document.getElementById("resultContent").value="";
    await refresh();
    await loadProjects();
    await loadReviewItems();
  }catch(e){status.textContent="归档失败："+e.message;}
}

async function loadReviewItems(){
  const root=document.getElementById("reviewList");
  if(!root)return;
  try{
    const r=await fetch("/api/review-items");
    const items=await r.json();
    const pending=items.filter(x=>x.review_status==="pending_review");
    const kindLabels={
      proposal:"建议",explicitly_confirmed_decision:"用户已确认的决策",
      explicitly_confirmed_preference:"用户已确认的长期偏好",
      reported_approval_unverified:"第三方批准陈述（未核实）",
      pending_or_constraint:"待确认/约束",scope_boundary:"适用范围边界",
      superseded:"已被新版本替代",conflict:"版本冲突",withdrawn:"已撤回",
      correction:"更正",temporary_instruction:"临时指令",assumption:"假设/推断",
      completed:"已完成",todo:"待办",project_mixed:"需核对项目归属",source_assertion_unverified:"来源陈述（未核实）"
    };
    root.replaceChildren();
    if(!pending.length){root.textContent="目前没有待审核条目。";return;}
    for(const item of pending.slice(0,40)){
      const card=document.createElement("div");
      card.style.borderTop="1px solid #e2e7ee";
      card.style.padding="12px 0";
      const title=document.createElement("strong");
      title.textContent="#"+item.id+"｜"+item.project+"｜"+(kindLabels[item.kind]||item.kind)+(item.memory_eligible?"｜可申请写入记忆":"｜仅归档待核对");
      const body=document.createElement("div");
      body.textContent=item.content;
      body.style.margin="7px 0";
      const source=document.createElement("div");
      source.className="muted";
      source.textContent=item.source_path+"（行 "+item.source_line_start+"-"+item.source_line_end+"）";
      if(item.statement_date)source.textContent+="｜日期 "+item.statement_date;
      card.append(title,body,source);
      if(item.action_hint){
        const hint=document.createElement("div");
        hint.className="muted";
        hint.textContent=item.action_hint;
        card.appendChild(hint);
      }
      if(item.kind==="todo"){
        const promote=document.createElement("button");
        promote.textContent="转任务";
        promote.onclick=()=>promoteTask(item.id,promote);
        card.appendChild(promote);
      }
      if(item.memory_eligible){
        const approve=document.createElement("button");
        approve.textContent="确认写入长期记忆";
        approve.onclick=()=>approveReviewItem(item.id);
        card.appendChild(approve);
      }
      const reject=document.createElement("button");
      reject.className="secondary";
      reject.textContent="关闭此条目";
      reject.onclick=()=>rejectReviewItem(item.id);
      card.appendChild(reject);
      root.appendChild(card);
    }
  }catch(e){root.textContent="审核队列读取失败："+e.message;}
}

async function approveReviewItem(id){
  if(!confirm("确认将这条明确确认的决策或长期偏好写入长期记忆？系统会保留来源文件和行号。"))return;
  try{
    const r=await fetch("/api/review-item/"+id+"/approve",{method:"POST",headers:{"Content-Type":"application/json"},body:"{}"});
    const j=await r.json();
    if(!r.ok)throw new Error(j.error||"写入失败");
    await loadReviewItems();await refresh();
  }catch(e){alert("记忆写入失败："+e.message);}
}

async function promoteTask(id,button){
  button.disabled=true;
  try{
    const r=await fetch("/api/review-item/"+id+"/promote-task",{method:"POST",headers:{"Content-Type":"application/json"},body:"{}"});
    const j=await r.json();
    if(!r.ok)throw new Error(j.error||"转任务失败");
    await loadReviewItems();await loadProjects();
  }catch(e){alert("转任务失败："+e.message);}
  finally{button.disabled=false;}
}

async function rejectReviewItem(id){
  try{
    const r=await fetch("/api/review-item/"+id+"/reject",{method:"POST",headers:{"Content-Type":"application/json"},body:JSON.stringify({note:"用户关闭"})});
    const j=await r.json();
    if(!r.ok)throw new Error(j.error||"操作失败");
    await loadReviewItems();
  }catch(e){alert("关闭条目失败："+e.message);}
}

async function saveMemory(){let p=document.getElementById('mproject').value,c=document.getElementById('mcontent').value.trim();if(!c)return;let body={project:p,content:c,kind:document.getElementById('mkind').value,memory_id:document.getElementById('mid').value||null};try{let r=await fetch('/api/memory',{method:'POST',headers:{'Content-Type':'application/json'},body:JSON.stringify(body)});let j=await r.json();document.getElementById('mstatus').textContent=j.ok?'已保存记忆 #'+j.id:j.error;document.getElementById('mcontent').value='';document.getElementById('mid').value='';refresh()}catch(e){document.getElementById('mstatus').textContent='失败：'+e}}
async function loadMemories(){let r=await fetch('/api/memories');let a=await r.json();document.getElementById('memlist').textContent=a.map(x=>'#'+x.id+' ['+x.project+'] '+x.status+' '+x.content).join('\n')||'暂无记忆'}
refresh();
loadProjects();
loadHandoffs();
loadReviewItems();
</script></html>"""





class Handler(BaseHTTPRequestHandler):
    def log_message(self, fmt, *args):
        return
    def send_json(self, obj, status=200):
        raw = json.dumps(obj, ensure_ascii=False).encode("utf-8")
        self.send_response(status); self.send_header("Content-Type","application/json; charset=utf-8")
        self.send_header("Content-Length",str(len(raw))); self.end_headers(); self.wfile.write(raw)
    def local_request(self):
        port = self.server.server_port
        allowed = {f"127.0.0.1:{port}", f"localhost:{port}"}
        if port == 80:
            allowed.update(("127.0.0.1", "localhost"))
        host = self.headers.get("Host")
        origin = self.headers.get("Origin")
        return host in allowed and (origin is None or origin == "http://" + host)

    def do_GET(self):
        if not self.local_request():
            return self.send_json({"error": "只接受本机审核台请求"}, 403)
        url = urlparse(self.path)
        path = url.path
        if path == "/":
            raw = HTML.encode("utf-8"); self.send_response(200)
            self.send_header("Content-Type","text/html; charset=utf-8"); self.send_header("Content-Length",str(len(raw)))
            self.end_headers(); self.wfile.write(raw); return
        if path == "/api/health":
            with closing(connect()) as c, c:
                s = c.execute("SELECT COUNT(*) n FROM sources WHERE is_deleted=0").fetchone()["n"]
                m = c.execute("SELECT COUNT(*) n FROM memories WHERE status='active'").fetchone()["n"]
            ready = False
            if base := model_base_url():
                try:
                    with local_model_opener().open(base + "/health", timeout=1):
                        ready = True
                except OSError:
                    pass
            return self.send_json({"model": ready, "sources": s, "memories": m, "db": DB.exists()})
        if path == "/api/projects":
            with closing(connect()) as c:
                projects = review_projects(c)
            return self.send_json(["全局", *sorted(projects - {"全局", "全部"})])
        if path == "/api/memories":
            with closing(connect()) as c, c:
                rows = [dict(x) for x in c.execute("SELECT * FROM memories ORDER BY id DESC LIMIT 100")]
            self.send_json(rows); return
        if path == "/api/tasks":
            params = parse_qs(url.query, keep_blank_values=True)
            project = params.get("project", ["全部"])[0].strip()
            status = params.get("status", ["all"])[0]
            try:
                limit = int(params.get("limit", ["100"])[0])
                if not project or status not in ("all", *task_store.STATUSES) or not 1 <= limit <= 1000:
                    raise ValueError
            except ValueError:
                return self.send_json({"error":"无效的项目、状态或列表条数"},400)
            with closing(connect()) as c:
                rows = task_store.list_tasks(c, project, (status,) if status != "all" else (), limit)
            return self.send_json(rows)
        if path == "/api/review-items":
            with closing(connect()) as c, c:
                rows = [dict(x) for x in c.execute(
                    "SELECT * FROM review_items ORDER BY CASE review_status WHEN 'pending_review' THEN 0 ELSE 1 END, id DESC LIMIT 100"
                )]
            self.send_json(rows); return
        if path == "/api/handoffs":
            with closing(connect()) as c, c:
                rows = [dict(x) for x in c.execute(
                    "SELECT id,created_at,project,task,status FROM handoffs ORDER BY id DESC LIMIT 30"
                )]
            self.send_json(rows); return
        if path.startswith("/api/handoff/"):
            try:
                handoff_id = int(path.rsplit("/", 1)[1])
            except Exception:
                return self.send_json({"error":"交接包编号无效"},400)
            with closing(connect()) as c, c:
                row = c.execute("SELECT * FROM handoffs WHERE id=?", (handoff_id,)).fetchone()
            if not row:
                return self.send_json({"error":"找不到该交接包"},404)
            item = dict(row)
            item["sources"] = json.loads(item.pop("source_refs_json"))
            item["privacy_flags"] = json.loads(item.pop("privacy_flags_json"))
            self.send_json(item); return
        self.send_json({"error":"not found"},404)
    def do_POST(self):
        if not self.local_request():
            return self.send_json({"error": "只接受本机审核台请求"}, 403)
        if self.headers.get_content_type() != "application/json":
            return self.send_json({"error": "请求须使用 application/json"}, 415)
        try:
            n = int(self.headers.get("Content-Length", "0"))
            if not 0 < n <= 4 * 1024 * 1024:
                return self.send_json({"error": "请求正文大小无效"}, 400)
            data = json.loads(self.rfile.read(n).decode("utf-8"))
            if not isinstance(data, dict):
                raise ValueError("请求正文必须是 JSON 对象")
            path = urlparse(self.path).path
            if path == "/api/tasks":
                with closing(connect()) as c, c:
                    task = task_store.create_task(
                        c, now(), project=data.get("project"), title=data.get("title"),
                        priority=data.get("priority", "normal"), source_path=data.get("source_path"),
                        source_line_start=data.get("source_line_start"), source_line_end=data.get("source_line_end")
                    )
                return self.send_json({"ok":True,"id":task["id"],"task":task})
            if match := re.fullmatch(r"/api/task/([0-9]+)/status", path):
                with closing(connect()) as c, c:
                    task = task_store.update_status(c, int(match.group(1)), data.get("status"), now())
                return self.send_json({"ok":True,"task":task})
            if path == "/api/chat":
                q = str(data.get("message","")).strip()
                if not q: return self.send_json({"error":"问题不能为空"},400)
                self.send_json(handle_chat(q,str(data.get("project","全部")))); return
            if path == "/api/memory":
                new_id = save_memory(str(data.get("project","全局")),str(data.get("content","")),
                                     str(data.get("kind","preference")),data.get("memory_id"))
                self.send_json({"ok":True,"id":new_id}); return
            if path.startswith("/api/review-item/"):
                parts = path.strip("/").split("/")
                if len(parts) != 4:
                    return self.send_json({"error":"审核条目路径无效"},400)
                review_id = int(parts[2])
                action = parts[3]
                if action == "approve":
                    memory_id = approve_review_item(review_id)
                    self.send_json({"ok":True,"memory_id":memory_id}); return
                if action == "promote-task":
                    with closing(connect()) as c, c:
                        task = task_store.promote_review_item(c, review_id, data.get("priority", "normal"), now())
                    return self.send_json({"ok":True,"task_id":task["id"],"task":task})
                if action == "reject":
                    reject_review_item(review_id,str(data.get("note","用户驳回")))
                    self.send_json({"ok":True}); return
                return self.send_json({"error":"不支持的审核操作"},400)
            if path == "/api/handoff":
                from handoff import create_handoff as build_handoff
                use_local_model = data.get("use_local_model", CONFIG.get("handoff_default_use_model", False))
                if not isinstance(use_local_model, bool):
                    raise ValueError("use_local_model 必须是布尔值")
                item = build_handoff(
                    str(data.get("task","")),
                    str(data.get("project","全部")),
                    retrieve, retrieve_memories, connect, now,
                    model_answer=model_answer if use_local_model else None,
                    use_local_model=use_local_model,
                    token_budget=data.get("token_budget", 1500),
                )
                self.send_json(item); return
            if path == "/api/result":
                from result_archive import archive_cloud_result
                source_root = archive_root()
                item = archive_cloud_result(
                    data.get("project","其他"), data.get("task",""),
                    data.get("title","大模型返回结果"), data.get("content",""),
                    source_root, index_sources, now
                )
                item["review_items_created"] = create_review_items(
                    item["project"], item["path"], str(data.get("content") or "").strip(), source_root,
                    line_offset=item.pop("content_line_start") - 1,
                )
                self.send_json(item); return
            if path == "/api/reindex":
                self.send_json({"ok":True,"updated_sources":index_sources()}); return
            self.send_json({"error":"not found"},404)
        except ValueError as e:
            self.send_json({"error":str(e)},400)
        except Exception as e:
            self.send_json({"error":str(e)},500)

def serve(port=None):
    port = http_port() if port is None else port
    with ThreadingHTTPServer(("127.0.0.1", port), Handler) as server:
        print(f"Local Memory Hub · http://127.0.0.1:{server.server_port}", flush=True)
        server.serve_forever()


def main():
    parser = argparse.ArgumentParser(description="运行本机检索与审核台")
    parser.add_argument("--config", type=Path)
    opts = parser.parse_args()
    configure(opts.config)
    init_db()
    index_sources()
    serve()


if __name__ == "__main__":
    main()
