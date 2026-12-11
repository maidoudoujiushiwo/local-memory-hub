import json
import re
from datetime import datetime
from pathlib import PureWindowsPath

def archive_cloud_result(project, task, title, content, source_root, index_sources, now):
    project = str(project or "其他").strip() or "其他"
    project = re.sub(r'[<>:"/\\|?*\x00-\x1f]', "_", project)[:40].rstrip(" .")
    if not project or PureWindowsPath(project).is_reserved():
        raise ValueError("项目名称无法用作 Windows 文件夹名称")
    task = str(task or "").strip()
    title = str(title or "大模型返回结果").strip()
    content = str(content or "").strip()
    if not content:
        raise ValueError("云端结果内容不能为空")
    if len(content) > 200000:
        raise ValueError("单次归档内容不能超过20万字")
    for ch in (chr(92), "/", ":", "*", "?", '"', "<", ">", "|"):
        title = title.replace(ch, "_")
    safe_title = (title.strip(" ._") or "大模型返回结果")[:60]
    stamp = datetime.now().strftime("%Y%m%d_%H%M%S")
    folder = source_root / "50-云端结果" / project
    if not folder.resolve().is_relative_to(source_root.resolve()):
        raise ValueError("归档目录超出了本地归档范围")
    folder.mkdir(parents=True, exist_ok=True)
    metadata = (
        "---\n"
        "type: cloud-result\n"
        f"project: {json.dumps(project, ensure_ascii=False)}\n"
        f"created_at: {json.dumps(now(), ensure_ascii=False)}\n"
        f"task: {json.dumps(task, ensure_ascii=False)}\n"
        "status: imported_pending_review\n"
        "source: manually_returned_from_cloud_model\n"
        "---\n\n"
        "# 云端大模型返回结果（待审核）\n\n"
        "> 本文件保存的是云端返回原文。未经用户确认，不代表已批准决策或已完成事项。\n\n"
        f"## 对应任务\n{task or '未填写'}\n\n"
        "## 返回内容\n\n"
    )
    suffix = 0
    while True:
        basename = f"{stamp}_{safe_title}" + (f"_{suffix}" if suffix else "")
        target = folder / f"{basename}.md"
        try:
            output = target.open("x", encoding="utf-8", newline="")
        except FileExistsError:
            suffix += 1
            continue
        with output:
            output.write(metadata + content + "\n")
        break
    updated = index_sources()
    return {
        "ok": True,
        "path": target.relative_to(source_root).as_posix(),
        "project": project,
        "title": safe_title,
        "characters": len(content),
        "content_line_start": len(metadata.splitlines()) + 1,
        "updated_sources": updated,
        "note": "原文已保存在本地，状态为待审核；不会自动写入长期记忆或标记为已批准。"
    }
