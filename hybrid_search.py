"""SQLite lexical and CPU vector retrieval. The two indexes are derived from chunks."""

from bisect import bisect_right
from contextlib import closing
from functools import lru_cache
import logging
from pathlib import Path
import re
from struct import pack, unpack
import threading


MODEL_ID = "BAAI/bge-small-zh-v1.5"
MODEL_DIM = 512
CANDIDATE_LIMIT = 30
HISTORICAL_PATHS = ("原文摘录", "20-实验原文", "30-原始资料", "旧ppt", "archive")
HISTORY_QUERY = re.compile(r"历史版本|历史ppt|旧版|旧ppt|原ppt|原始资料|原文摘录|实验原文|回看|旧稿", re.I)
CURRENT_QUERY = re.compile(r"当前|最新|现行|现在|能否沿用|还能")
PARTS = re.compile(r"[a-z0-9_]+|[\u3400-\u9fff]+")
CHINESE = re.compile(r"[\u3400-\u9fff]")
STOP_TERMS = frozenset("这个 那个 一下 怎么 如何 什么 哪些 是否 可以 一个 目前 已经 我们 他们 以及 还有 是不是 项目 分别".split())
ARCHIVED_STATUS = re.compile(r"^status:\s*['\"]?(?:archived|已归档)['\"]?\s*$", re.I | re.M)
LOGGER = logging.getLogger(__name__)
_BACKGROUND_LOCK = threading.Lock()
_BACKGROUND = {}


def search_tokens(text):
    terms = []
    for part in PARTS.findall(text.lower()):
        if CHINESE.match(part):
            if len(part) == 1:
                terms.append(part)
            else:
                for size in (2, 3):
                    terms.extend(part[i:i + size] for i in range(len(part) - size + 1))
        else:
            terms.append(part)
    return terms


def archived_frontmatter(text):
    frontmatter = re.match(r"\A---\r?\n(.*?)\r?\n---[ \t]*(?:\r?\n|\Z)", text[:8192], flags=re.S)
    return bool(frontmatter and ARCHIVED_STATUS.search(frontmatter[1]))


def init_indexes(c):
    c.execute("""
        CREATE VIRTUAL TABLE IF NOT EXISTS chunks_fts USING fts5(
          chunk_id UNINDEXED, project UNINDEXED, title, search_terms, tokenize='unicode61'
        )
    """)
    c.execute("""
        CREATE TABLE IF NOT EXISTS chunk_embeddings(
          chunk_id INTEGER PRIMARY KEY REFERENCES chunks(id) ON DELETE CASCADE,
          model TEXT NOT NULL, dim INTEGER NOT NULL, vec BLOB NOT NULL, updated_at TEXT NOT NULL
        )
    """)
    c.execute("""CREATE TRIGGER IF NOT EXISTS chunks_fts_delete AFTER DELETE ON chunks
        BEGIN DELETE FROM chunks_fts WHERE rowid=old.id; END""")
    c.execute("""CREATE TRIGGER IF NOT EXISTS chunks_fts_project AFTER UPDATE OF project ON sources
        WHEN old.project <> new.project BEGIN
          UPDATE chunks_fts SET project=new.project
          WHERE rowid IN (SELECT id FROM chunks WHERE source_id=new.id);
        END""")
    c.execute("CREATE INDEX IF NOT EXISTS idx_sources_project_state ON sources(project,is_deleted,is_archived)")
    c.execute("CREATE INDEX IF NOT EXISTS idx_sources_sha256 ON sources(sha256)")
    add_fts_rows(c, c.execute("""
        SELECT ch.id,s.project,s.title,ch.content
        FROM chunks ch JOIN sources s ON s.id=ch.source_id
        LEFT JOIN chunks_fts f ON f.rowid=ch.id
        WHERE f.rowid IS NULL AND s.is_deleted=0
    """))


def add_fts_rows(c, rows):
    c.executemany("""
        INSERT INTO chunks_fts(rowid,chunk_id,project,title,search_terms) VALUES(?,?,?,?,?)
    """, ((row_id, row_id, project, " ".join(search_tokens(title)), " ".join(search_tokens(content)))
           for row_id, project, title, content in rows))


class EmbeddingProvider:
    """Local-only BGE with ONNX preferred, then Transformers on CPU."""

    model = MODEL_ID
    dim = MODEL_DIM

    def __init__(self, path):
        self.path = Path(path)
        self._lock = threading.Lock()
        self._backend = None
        self._unavailable = False

    def available(self):
        return not self._unavailable and (
            (self.path / "model.onnx").is_file() or (self.path / "onnx" / "model.onnx").is_file()
            or (self.path / "model.safetensors").is_file()
            or (self.path / "model.safetensors.index.json").is_file()
        )

    def _load(self):
        from transformers import AutoTokenizer

        tokenizer = AutoTokenizer.from_pretrained(str(self.path), local_files_only=True)
        for path in (self.path / "model.onnx", self.path / "onnx" / "model.onnx"):
            if not path.is_file():
                continue
            try:
                import onnxruntime as ort

                options = ort.SessionOptions()
                options.intra_op_num_threads = 4
                session = ort.InferenceSession(str(path), sess_options=options, providers=["CPUExecutionProvider"])
                input_names = {item.name for item in session.get_inputs()}
                output_names = {item.name for item in session.get_outputs()}
                output_name = next((name for name in ("sentence_embedding", "last_hidden_state")
                                    if name in output_names), None)
                if output_name is None:
                    raise ValueError("ONNX graph has no BGE embedding output")

                def predict(texts):
                    batch = tokenizer(texts, padding=True, truncation=True, max_length=256, return_tensors="np")
                    for key in input_names - batch.keys():
                        if key == "token_type_ids":
                            import numpy as np
                            batch[key] = np.zeros_like(batch["input_ids"])
                    return session.run([output_name], {k: batch[k] for k in input_names})[0]

                return predict
            except Exception as error:
                LOGGER.info("BGE ONNX unavailable: %s", type(error).__name__)

        import torch
        from transformers import AutoModel

        torch.set_num_threads(4)
        model = AutoModel.from_pretrained(str(self.path), local_files_only=True, use_safetensors=True).to("cpu").eval()

        def predict(texts):
            batch = tokenizer(texts, padding=True, truncation=True, max_length=256, return_tensors="pt")
            with torch.no_grad():
                return model(**batch).last_hidden_state[:, 0].cpu().numpy()

        return predict

    def warm(self):
        if self._backend is None:
            self.encode(["本地检索"])

    def encode(self, texts, query=False):
        if not self.available() or (query and self._backend is None):
            return None
        if query:
            if not self._lock.acquire(timeout=0.1):
                return None
        else:
            self._lock.acquire()
        try:
            if self._unavailable:
                return None
            try:
                import numpy as np

                if self._backend is None:
                    self._backend = self._load()
                if query:
                    texts = ["为这个句子生成表示以用于检索相关文章：" + text for text in texts]
                vectors = np.asarray(self._backend(texts), dtype="<f4")
                if vectors.ndim == 3:
                    vectors = vectors[:, 0, :]
                if vectors.shape != (len(texts), self.dim) or not np.isfinite(vectors).all():
                    raise ValueError("Unexpected BGE embedding output shape or values")
                norms = np.linalg.norm(vectors, axis=1, keepdims=True)
                return vectors / np.maximum(norms, 1e-12)
            except Exception as error:
                self._unavailable = True
                self._backend = None
                LOGGER.warning("BGE unavailable; using FTS5 (%s)", type(error).__name__)
                return None
        finally:
            self._lock.release()


@lru_cache(maxsize=4)
def embedding_provider(path):
    return EmbeddingProvider(path)


def refresh_embeddings(connect, provider, now, batch_size=24):
    if not provider.available():
        return 0
    total = 0
    last_id = 0
    while True:
        with closing(connect()) as c:
            batch = c.execute("""
                SELECT ch.id,ch.content,s.title
                FROM chunks ch JOIN sources s ON s.id=ch.source_id
                LEFT JOIN chunk_embeddings e ON e.chunk_id=ch.id AND e.model=? AND e.dim=?
                WHERE s.is_deleted=0 AND s.is_archived=0 AND e.chunk_id IS NULL AND ch.id>?
                ORDER BY ch.id LIMIT ?
            """, (provider.model, provider.dim, last_id, batch_size)).fetchall()
        if not batch:
            return total
        last_id = batch[-1]["id"]
        vectors = provider.encode([row["title"] + "\n" + row["content"][:1200] for row in batch])
        if vectors is None:
            return total
        stamp = now()
        with closing(connect()) as c, c:
            count = c.executemany("""
                INSERT OR REPLACE INTO chunk_embeddings(chunk_id,model,dim,vec,updated_at)
                SELECT ch.id,?,?,?,? FROM chunks ch JOIN sources s ON s.id=ch.source_id
                WHERE ch.id=? AND ch.content=? AND s.title=? AND s.is_deleted=0 AND s.is_archived=0
            """, ((provider.model, provider.dim, pack(f"<{provider.dim}f", *vector),
                   stamp, row["id"], row["content"], row["title"]) for row, vector in zip(batch, vectors)))
            total += count.rowcount


def schedule_embeddings(key, connect, provider, now):
    if not provider.available():
        return

    def run():
        try:
            provider.warm()
            while True:
                refresh_embeddings(connect, provider, now)
                with _BACKGROUND_LOCK:
                    if not _BACKGROUND[key]:
                        _BACKGROUND.pop(key)
                        return
                    _BACKGROUND[key] = False
        except Exception:
            LOGGER.exception("Embedding refresh failed; lexical index remains available")
            with _BACKGROUND_LOCK:
                _BACKGROUND.pop(key, None)

    with _BACKGROUND_LOCK:
        if key in _BACKGROUND:
            _BACKGROUND[key] = True
            return
        _BACKGROUND[key] = False
        threading.Thread(target=run, name="local-ai-embeddings", daemon=True).start()


def _scope(project, include_global):
    if project in ("全部", "", None):
        return "s.is_deleted=0 AND s.is_archived=0", ()
    if include_global:
        return "s.is_deleted=0 AND s.is_archived=0 AND s.project IN (?, '全局')", (project,)
    return "s.is_deleted=0 AND s.is_archived=0 AND s.project=?", (project,)


def _distinct(rows, limit):
    """The candidate limits count source digests, never repeated chunks or copies."""
    chosen = {}
    for row in rows:
        digest = row["sha256"]
        if digest not in chosen:
            chosen[digest] = row
            if len(chosen) == limit:
                break
    return chosen


def _fts_candidates(c, match, scope, scope_params, history_sql, include_history):
    if not match:
        return {}
    history_weight = "1.0" if include_history else f"CASE WHEN {history_sql} THEN 0.4 ELSE 1.0 END"
    rows = c.execute(f"""
        SELECT ch.id,s.sha256
        FROM chunks_fts JOIN chunks ch ON ch.id=chunks_fts.rowid JOIN sources s ON s.id=ch.source_id
        WHERE chunks_fts MATCH ? AND {scope}
        ORDER BY bm25(chunks_fts,0.0,0.0,4.0,1.0)*({history_weight}),ch.id
    """, (match, *scope_params))
    return _distinct(rows, CANDIDATE_LIMIT)


def _vector_candidates(c, query, scope, scope_params, history_sql, include_history, provider):
    if not provider.available():
        return {}, False
    rows = c.execute(f"""
        SELECT ch.id,s.sha256,e.vec,({history_sql}) AS historical
        FROM chunk_embeddings e JOIN chunks ch ON ch.id=e.chunk_id JOIN sources s ON s.id=ch.source_id
        WHERE {scope} AND e.model=? AND e.dim=? AND length(e.vec)=4*e.dim
    """, (*scope_params, provider.model, provider.dim)).fetchall()
    if not rows:
        return {}, False
    encoded = provider.encode([query[:1200]], query=True)
    if encoded is None:
        return {}, False
    try:
        import numpy as np
    except ImportError:
        query_vector = encoded[0]
        scores = [sum(a * b for a, b in zip(unpack(f"<{provider.dim}f", row["vec"]), query_vector))
                  for row in rows]
    else:
        matrix = np.frombuffer(b"".join(row["vec"] for row in rows), dtype="<f4").reshape(-1, provider.dim)
        scores = matrix @ encoded[0]

    def rank(index):
        history_weight = 0.4 if rows[index]["historical"] and not include_history else 1.0
        return -scores[index] * history_weight, rows[index]["id"]

    order = sorted(range(len(rows)), key=rank)
    populated = (dict(rows[i], vec_score=float(scores[i])) for i in order if scores[i] >= 0.35)
    return _distinct(populated, CANDIDATE_LIMIT), True


def _result_rows(c, ids, history_sql):
    if not ids:
        return {}
    placeholders = ",".join("?" for _ in ids)
    rows = c.execute(f"""
        SELECT ch.id,ch.source_id,ch.chunk_no,ch.line_start,ch.line_end,ch.content,s.path,s.title,s.project,s.root_alias,
               ({history_sql}) AS historical
        FROM chunks ch JOIN sources s ON s.id=ch.source_id WHERE ch.id IN ({placeholders})
    """, ids)
    return {row["id"]: dict(row) for row in rows}


def _preferred_copy(c, chosen, digest, scope, params, readonly, history_sql):
    if not readonly or chosen["root_alias"] in readonly:
        return chosen
    placeholders = ",".join("?" for _ in readonly)
    copy = c.execute(f"""
        SELECT ch.id,ch.source_id,ch.chunk_no,ch.line_start,ch.line_end,ch.content,s.path,s.title,s.project,s.root_alias,
               ({history_sql}) AS historical
        FROM sources s JOIN chunks ch ON ch.source_id=s.id
        WHERE s.sha256=? AND ch.chunk_no=? AND {scope}
          AND s.root_alias IN ({placeholders}) AND ({history_sql})=?
        ORDER BY s.root_alias,s.path LIMIT 1
    """, (digest, chosen["chunk_no"], *params, *sorted(readonly), chosen["historical"])).fetchone()
    return dict(copy) if copy else chosen


def _expand_short_source(c, row, limit=2000):
    """Return one continuous, fully cited passage for a short source with multiple chunks."""
    if len(row["content"]) > limit:
        return row
    chunks = c.execute("""SELECT line_start,line_end,content FROM chunks
                          WHERE source_id=? ORDER BY chunk_no LIMIT 5""", (row["source_id"],)).fetchall()
    if not 1 < len(chunks) < 5 or sum(len(part["content"]) for part in chunks) > 2 * limit:
        return row
    lines, end = [], 0
    for part in chunks:
        if part["line_start"] > end + 1:
            return row
        lines.extend(part["content"].split("\n")[max(0, end - part["line_start"] + 1):])
        end = part["line_end"]
    full = "\n".join(lines)
    if len(full) <= limit and len(lines) == end:
        return dict(row, line_start=1, line_end=end, content=full)
    return row


def _metadata_weight(doc, query, terms):
    path = doc["path"].lower()
    title_terms = set(search_tokens(doc["title"]))
    title_overlap = sum(term in title_terms for term in terms)
    weight = 1.0 + min(0.35, title_overlap * 0.035)
    if any(label in path for label in ("项目资料卡", "更新记录", "方案更新")) and CURRENT_QUERY.search(query):
        weight += 0.2
    if "待确认" in path and any(label in query for label in ("批准", "获得", "确认")) and title_overlap:
        weight += 0.35
    return weight



def focused_passage(doc, query, max_chars=1100):
    """Select a query-relevant, contiguous excerpt for a local model's context window."""
    content = doc["content"]
    if len(content) <= max_chars:
        return doc
    terms = {term for term in search_tokens(query) if len(term) > 1 and term not in STOP_TERMS}
    lines = content.split("\n")
    sizes, scores = [0], [0]
    for line in lines:
        sizes.append(sizes[-1] + len(line) + 1)
        overlap = terms.intersection(search_tokens(line))
        scores.append(scores[-1] + sum(min(4, len(term)) for term in overlap))

    best = None
    for start in range(len(lines)):
        end = bisect_right(sizes, sizes[start] + max_chars + 1) - 1
        if end <= start:
            # Long individual lines in legacy PPT exports can still contain useful evidence.
            if lines[start]:
                folded = lines[start].lower()
                positions = [offset for term in terms if (offset := folded.find(term)) >= 0]
                first_match = min(positions, default=0)
                offset = max(0, first_match - max_chars // 4)
                excerpt = lines[start][offset:offset + max_chars - 2]
                if offset:
                    excerpt = "…" + excerpt
                if offset + max_chars - 2 < len(lines[start]):
                    excerpt += "…"
                score = sum(min(4, len(term)) for term in terms.intersection(search_tokens(excerpt)))
                candidate = (score, len(excerpt), start, start + 1, excerpt)
            else:
                continue
        else:
            excerpt = "\n".join(lines[start:end])
            candidate = (scores[end] - scores[start], len(excerpt), start, end, excerpt)
        if best is None or (candidate[0], candidate[1]) > (best[0], best[1]):
            best = candidate
    if best is None:
        return doc
    _, _, start, end, excerpt = best
    return dict(doc, line_start=doc["line_start"] + start, line_end=doc["line_start"] + end - 1, content=excerpt)


def retrieve(connect, provider, readonly, query, project="全部", top_k=3, *,
             include_global=False, include_history=None):
    if not query.strip() or top_k <= 0:
        return []
    if include_history is None:
        include_history = bool(HISTORY_QUERY.search(query) and not CURRENT_QUERY.search(query))
    terms = list(dict.fromkeys(t for t in search_tokens(query) if t not in STOP_TERMS and len(t) > 1))[:128]
    match = " OR ".join(f'"{term}"' for term in terms)
    scope, params = _scope(project, include_global)
    history_sql = " OR ".join(f"instr(lower(s.path),'{label}')>0" for label in HISTORICAL_PATHS)

    with closing(connect()) as c, c:
        c.execute("BEGIN")
        lexical = _fts_candidates(c, match, scope, params, history_sql, include_history)
        semantic, embedded = _vector_candidates(c, query, scope, params, history_sql, include_history, provider)
        lexical_ranks = {digest: rank for rank, digest in enumerate(lexical, 1)}
        vector_ranks = {digest: rank for rank, digest in enumerate(semantic, 1)}
        rows = _result_rows(c, list({row["id"] for row in [*lexical.values(), *semantic.values()]}), history_sql)
        output = []
        for digest in lexical.keys() | semantic.keys():
            fts_rank, vec_rank = lexical_ranks.get(digest), vector_ranks.get(digest)
            lexical_score = 1.0 / (60 + fts_rank) if fts_rank is not None else 0.0
            vector_score = 1.2 / (60 + vec_rank) if vec_rank is not None else 0.0
            # Prefer the matching lexical passage when both channels find the same source.
            row = rows[(lexical.get(digest) or semantic[digest])["id"]]
            raw_rrf = lexical_score + vector_score
            score = raw_rrf * _metadata_weight(row, query, terms)
            if row["historical"] and not include_history:
                score *= 0.4
            output.append((score, digest, row, fts_rank, semantic.get(digest), raw_rrf))
        output.sort(key=lambda item: (-item[0], item[2]["path"], item[2]["line_start"]))
        results = []
        for score, digest, selected, fts_rank, vector, rrf in output[:top_k]:
            row = _preferred_copy(c, selected, digest, scope, params, readonly, history_sql)
            row = _expand_short_source(c, row)
            doc = {k: row[k] for k in ("path", "title", "project", "line_start", "line_end", "content")}
            doc.update(score=score, retrieval_mode="hybrid" if embedded else "fts_only",
                       fts_rank=fts_rank, vec_score=vector["vec_score"] if vector else None, rrf_score=rrf)
            results.append(doc)
    return results
