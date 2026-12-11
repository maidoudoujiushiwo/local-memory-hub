"""Run every open-source acceptance suite with only standard-library imports."""

import os
from pathlib import Path
import subprocess
import sys

ROOT = Path(__file__).resolve().parents[1]
SUITES = (
    "test_indexer_and_fastpath.py",
    "test_hybrid_search_and_budget.py",
    "test_mcp_server.py",
    "test_memory_review_and_tasks.py",
)


def main():
    failures = 0
    env = dict(os.environ, PYTHONUTF8="1", PYTHONDONTWRITEBYTECODE="1")
    env.pop("PYTHONOPTIMIZE", None)
    for test in SUITES:
        print("RUN", test, flush=True)
        result = subprocess.run([sys.executable, "-S", "-B", str(ROOT / "tests" / test)],
                                cwd=ROOT, env=env, timeout=75)
        failures += bool(result.returncode)
        print("PASS" if not result.returncode else "FAIL", test, flush=True)
    print(f"OPEN_SOURCE_TESTS={len(SUITES) - failures}/{len(SUITES)} STATUS={'FAIL' if failures else 'PASS'}",
          flush=True)
    return int(bool(failures))


if __name__ == "__main__":
    raise SystemExit(main())
