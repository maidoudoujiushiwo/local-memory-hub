"""Persistence and transitions for the project task queue."""
from __future__ import annotations

STATUSES = ("open", "doing", "done", "dropped")
ACTIVE = ("open", "doing")
PRIORITIES = ("high", "normal", "low")
TRANSITIONS = {
    "open": {"doing", "dropped"},
    "doing": {"done", "dropped"},
    "done": set(),
    "dropped": set(),
}


def init_tasks(conn):
    conn.execute("""
        CREATE TABLE IF NOT EXISTS tasks(
          id INTEGER PRIMARY KEY, project TEXT NOT NULL, title TEXT NOT NULL,
          status TEXT NOT NULL DEFAULT 'open' CHECK(status IN ('open','doing','done','dropped')),
          priority TEXT NOT NULL DEFAULT 'normal' CHECK(priority IN ('high','normal','low')),
          source_path TEXT, source_line_start INTEGER, source_line_end INTEGER,
          review_item_id INTEGER REFERENCES review_items(id),
          created_at TEXT NOT NULL, updated_at TEXT NOT NULL
        )
    """)
    conn.execute("CREATE INDEX IF NOT EXISTS idx_tasks_project_status ON tasks(project,status)")
    conn.execute("CREATE UNIQUE INDEX IF NOT EXISTS idx_tasks_review_item ON tasks(review_item_id)")


def list_tasks(conn, project="全部", statuses=(), limit=100, *, priority_order=False):
    query = "SELECT * FROM tasks WHERE 1=1"
    params = []
    if project != "全部":
        query += " AND project=?"
        params.append(project)
    if statuses:
        query += " AND status IN (" + ",".join("?" for _ in statuses) + ")"
        params.extend(statuses)
    if priority_order:
        query += " ORDER BY CASE priority WHEN 'high' THEN 0 WHEN 'normal' THEN 1 ELSE 2 END, id DESC"
    else:
        query += " ORDER BY id DESC"
    return [dict(row) for row in conn.execute(query + " LIMIT ?", (*params, limit))]


def _required_text(value, label):
    if not isinstance(value, str) or not value.strip():
        raise ValueError(f"{label}不能为空")
    return value.strip()


def create_task(conn, stamp, *, project, title, priority="normal", source_path=None,
                source_line_start=None, source_line_end=None, review_item_id=None):
    project = _required_text(project, "项目")
    title = _required_text(title, "任务标题")
    if project == "全部":
        raise ValueError("请选择任务所属项目或全局")
    if priority not in PRIORITIES:
        raise ValueError("priority 必须是 high、normal 或 low")
    if source_path is not None:
        source_path = _required_text(source_path, "来源路径")
    if source_line_start is not None or source_line_end is not None:
        if (not source_path or type(source_line_start) is not int or type(source_line_end) is not int
                or not 1 <= source_line_start <= source_line_end):
            raise ValueError("来源行号必须为有来源路径的有效正整数区间")

    task_id = conn.execute("""
        INSERT INTO tasks(project,title,priority,source_path,source_line_start,source_line_end,
                          review_item_id,created_at,updated_at)
        VALUES(?,?,?,?,?,?,?,?,?)
    """, (project, title, priority, source_path, source_line_start, source_line_end,
          review_item_id, stamp, stamp)).lastrowid
    return dict(conn.execute("SELECT * FROM tasks WHERE id=?", (task_id,)).fetchone())


def update_status(conn, task_id, status, stamp):
    if status not in STATUSES:
        raise ValueError("status 必须是 open、doing、done 或 dropped")
    conn.execute("BEGIN IMMEDIATE")
    row = conn.execute("SELECT * FROM tasks WHERE id=?", (task_id,)).fetchone()
    if row is None:
        raise ValueError("找不到该任务")
    current = row["status"]
    if current == status:
        return dict(row)
    if status not in TRANSITIONS[current]:
        raise ValueError(f"任务不能从 {current} 转为 {status}")
    conn.execute("UPDATE tasks SET status=?,updated_at=? WHERE id=?", (status, stamp, task_id))
    return dict(conn.execute("SELECT * FROM tasks WHERE id=?", (task_id,)).fetchone())


def promote_review_item(conn, review_id, priority, stamp):
    conn.execute("BEGIN IMMEDIATE")
    item = conn.execute("SELECT * FROM review_items WHERE id=?", (review_id,)).fetchone()
    if item is None:
        raise ValueError("找不到该审核条目")
    if item["review_status"] == "promoted_task":
        return dict(conn.execute("SELECT * FROM tasks WHERE review_item_id=?", (review_id,)).fetchone())
    if item["kind"] != "todo" or item["review_status"] != "pending_review":
        raise ValueError("只有待审核的待办可以转为任务")
    task = create_task(conn, stamp, project=item["project"], title=item["content"], priority=priority,
                       source_path=item["source_path"], source_line_start=item["source_line_start"],
                       source_line_end=item["source_line_end"], review_item_id=review_id)
    conn.execute("UPDATE review_items SET review_status='promoted_task',reviewed_at=? WHERE id=?",
                 (stamp, review_id))
    return task
