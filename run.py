"""Start the local review UI, optionally with an installed llama-server."""

import argparse
from pathlib import Path
import subprocess
import sys
import time

import app


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--config", type=Path)
    parser.add_argument("--llama-server", type=Path)
    parser.add_argument("--model", type=Path)
    parser.add_argument("--model-port", type=int, default=8080)
    opts = parser.parse_args()
    if opts.llama_server is not None or opts.model is not None:
        if not opts.llama_server or not opts.model or not opts.llama_server.is_file() or not opts.model.is_file():
            parser.error("--llama-server and --model must both identify existing files")
        if not 1 <= opts.model_port <= 65535:
            parser.error("--model-port must be in 1..65535")
    app.configure(opts.config)
    app.init_db()
    app.index_sources()
    process = None
    try:
        if opts.llama_server:
            process = subprocess.Popen([
                str(opts.llama_server.resolve()), "-m", str(opts.model.resolve()),
                "-a", app.CONFIG.get("model_name", "local-model"),
                "--host", "127.0.0.1", "--port", str(opts.model_port),
            ], stdin=subprocess.DEVNULL, stdout=sys.stderr, stderr=sys.stderr)
            base = f"http://127.0.0.1:{opts.model_port}"
            deadline = time.monotonic() + 90
            while time.monotonic() < deadline and process.poll() is None:
                try:
                    with app.local_model_opener().open(base + "/health", timeout=2):
                        app.CONFIG["model_base_url"] = base
                    break
                except OSError:
                    time.sleep(1)
            else:
                print("Optional model did not start. Opening the review UI with evidence retrieval.", file=sys.stderr)
        app.serve()
    except KeyboardInterrupt:
        pass
    finally:
        if process is not None and process.poll() is None:
            process.terminate()
            try:
                process.wait(timeout=10)
            except subprocess.TimeoutExpired:
                process.kill()
                process.wait()


if __name__ == "__main__":
    main()
