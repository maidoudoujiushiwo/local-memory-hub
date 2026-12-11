"""Incrementally index Markdown under configured source roots."""

import hashlib
import os
import stat
from contextlib import closing
from fnmatch import fnmatchcase
from pathlib import Path

from hybrid_search import add_fts_rows, archived_frontmatter


def _matches(parts, pattern):
    if not pattern:
        return not parts
    if pattern[0] == "**":
        return any(_matches(parts[i:], pattern[1:]) for i in range(len(parts) + 1))
    return bool(parts) and fnmatchcase(parts[0], pattern[0]) and _matches(parts[1:], pattern[1:])


def should_ignore(rel_posix: str, patterns: list[str]) -> bool:
    parts = rel_posix.casefold().split("/")
    for pattern in patterns:
        directory = pattern.endswith("/")
        pattern_parts = pattern.strip("/").casefold().split("/")
        if directory:
            pattern_parts.append("**")
        if len(pattern_parts) == 1 or (len(pattern_parts) == 2 and pattern_parts[1] == "**"):
            # A single name (including a directory name) can occur at any depth.
            pattern_parts.insert(0, "**")
        if _matches(parts, pattern_parts):
            return True
    return False


def infer_project(root_alias: str, rel_posix: str, default_project: str | None, rules: list[dict]) -> str:
    parts = rel_posix.split("/")
    if len(parts) >= 3 and parts[0] == "50-云端结果":
        return parts[1]
    for rule in rules:
        if rule["match"] in rel_posix:
            return rule["project"]
    return default_project or (parts[0] if len(parts) > 1 else "其他")


def _is_link(path):
    try:
        info = path.lstat()
    except OSError:
        return True
    attributes = getattr(info, "st_file_attributes", 0)
    return stat.S_ISLNK(info.st_mode) or bool(attributes & stat.FILE_ATTRIBUTE_REPARSE_POINT)


def _update_file(c, file, row, path, alias, project, split_chunks, now):
    try:
        before = file.stat()
        mtime, size = before.st_mtime, before.st_size
        if (row and not row["is_deleted"] and row["abs_path"] == str(file)
                and row["mtime"] == mtime and row["file_size"] == size):
            if row["project"] != project:
                c.execute("UPDATE sources SET project=? WHERE id=?", (project, row["id"]))
            return False
        raw = file.read_bytes()
        after = file.stat()
        if (before.st_mtime_ns, size) != (after.st_mtime_ns, after.st_size):
            return False
        content = raw.decode("utf-8-sig")
    except (OSError, UnicodeError):
        return False

    digest = hashlib.sha256(raw).hexdigest()
    if row and not row["is_deleted"] and row["sha256"] == digest:
        c.execute("UPDATE sources SET project=?,abs_path=?,mtime=?,file_size=? WHERE id=?",
                  (project, str(file), mtime, size, row["id"]))
        return False

    c.execute("""
        INSERT INTO sources(path,title,project,sha256,imported_at,root_alias,abs_path,mtime,file_size,is_archived)
        VALUES(?,?,?,?,?,?,?,?,?,?)
        ON CONFLICT(path) DO UPDATE SET
          title=excluded.title, project=excluded.project, sha256=excluded.sha256,
          imported_at=excluded.imported_at, abs_path=excluded.abs_path,
          mtime=excluded.mtime, file_size=excluded.file_size, is_deleted=0, is_archived=excluded.is_archived
    """, (path, file.stem, project, digest, now(), alias, str(file), mtime, size, archived_frontmatter(content)))
    source_id = c.execute("SELECT id FROM sources WHERE path=?", (path,)).fetchone()["id"]
    c.execute("DELETE FROM chunks WHERE source_id=?", (source_id,))
    c.executemany(
        "INSERT INTO chunks(source_id,chunk_no,line_start,line_end,content) VALUES(?,?,?,?,?)",
        ((source_id, i, a, b, text) for i, (a, b, text) in enumerate(split_chunks(content))),
    )
    add_fts_rows(c, c.execute("SELECT id,?,?,content FROM chunks WHERE source_id=?",
                              (project, file.stem, source_id)))
    return True


def index_all_roots(connect, roots, ignore_patterns, project_rules, split_chunks, now) -> dict:
    counts = {"updated_sources": 0, "deleted_sources": 0}
    with closing(connect()) as c, c:
        c.execute("BEGIN IMMEDIATE")
        existing = {row["path"]: row for row in c.execute("SELECT * FROM sources")}
        for root in roots:
            alias, base = root["alias"], Path(root["path"]).resolve()
            if not base.is_dir():
                continue
            seen = set()
            errors = []
            for directory, dirs, files in os.walk(base, onerror=errors.append):
                folder = Path(directory)
                dirs[:] = sorted(
                    name for name in dirs
                    if not _is_link(folder / name)
                    and not should_ignore((folder / name).relative_to(base).as_posix(), ignore_patterns)
                )
                for name in sorted(files):
                    file = folder / name
                    if file.suffix.lower() != ".md" or _is_link(file):
                        continue
                    relative = file.relative_to(base).as_posix()
                    if should_ignore(relative, ignore_patterns):
                        continue
                    path = relative if alias == "local_archive" else f"{alias}/{relative}"
                    seen.add(path)
                    row = existing.get(path)
                    if row and row["root_alias"] != alias:
                        raise ValueError(f"索引路径 {path} 与来源 {row['root_alias']} 冲突")
                    project = infer_project(alias, relative, root.get("default_project"), project_rules)
                    if _update_file(c, file, row, path, alias, project, split_chunks, now):
                        counts["updated_sources"] += 1
                    if not row:
                        # Detect collisions with sources inserted by an earlier root in this scan.
                        existing[path] = c.execute("SELECT * FROM sources WHERE path=?", (path,)).fetchone()

            if errors:
                # An incomplete walk cannot distinguish an unreadable subtree from deleted files.
                continue
            deleted = [(row["id"],) for path, row in existing.items()
                       if row and row["root_alias"] == alias and not row["is_deleted"] and path not in seen]
            c.executemany("UPDATE sources SET is_deleted=1 WHERE id=?", deleted)
            c.executemany("DELETE FROM chunks WHERE source_id=?", deleted)
            counts["deleted_sources"] += len(deleted)
    return counts
