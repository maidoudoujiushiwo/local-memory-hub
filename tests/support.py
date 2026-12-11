"""Shared test helpers for disposable SQLite and loopback HTTP."""

from contextlib import contextmanager
from http.server import ThreadingHTTPServer
import json
from pathlib import Path
import sys
from threading import Thread
from unittest.mock import patch
from urllib.error import HTTPError
from urllib.request import ProxyHandler, Request, build_opener

sys.dont_write_bytecode = True
ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT))

import app


@contextmanager
def isolated_app(directory, roots=(), **settings):
    archive = directory / "source"
    archive.mkdir(exist_ok=True)
    path = directory / "test-config.json"
    configuration = dict(
        db_path="isolated.sqlite3", embedding_model_dir="absent-model",
        source_roots=[{"alias": "local_archive", "path": str(archive), "readonly": False}, *roots],
        ignore_patterns=[".obsidian/**", "**/images/**"],
    )
    configuration.update(settings)
    path.write_text(json.dumps(configuration, ensure_ascii=False), encoding="utf-8")
    with patch.multiple(app, CONFIG={}, CONFIG_DIR=directory, DATA=directory, DB=directory / "unused.sqlite3"):
        app.configure(path)
        app.init_db()
        yield archive


def write_doc(root, path, text):
    target = root / path
    target.parent.mkdir(parents=True, exist_ok=True)
    target.write_text(text, encoding="utf-8")
    return target


@contextmanager
def server():
    with ThreadingHTTPServer(("127.0.0.1", 0), app.Handler) as httpd:
        worker = Thread(target=httpd.serve_forever, daemon=True)
        worker.start()
        try:
            yield f"http://127.0.0.1:{httpd.server_port}"
        finally:
            httpd.shutdown()
            worker.join()


def request(base, path, data=None, headers=None):
    headers = dict(headers or {})
    body = None
    if data is not None:
        headers.setdefault("Content-Type", "application/json")
        body = json.dumps(data, ensure_ascii=False).encode("utf-8")
    req = Request(base + path, headers=headers, data=body)
    opener = build_opener(ProxyHandler({}))
    try:
        response = opener.open(req, timeout=10)
    except HTTPError as error:
        response = error
    with response:
        contents = response.read().decode("utf-8")
        if response.headers.get_content_type() == "application/json":
            contents = json.loads(contents)
        return response.code, contents
