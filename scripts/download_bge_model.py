"""Explicitly download the optional BGE weights into a local model directory."""

import argparse
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
REPO_ID = "BAAI/bge-small-zh-v1.5"


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--output", type=Path, default=ROOT / "models/embeddings/bge-small-zh-v1.5")
    opts = parser.parse_args()
    try:
        from huggingface_hub import snapshot_download
    except ImportError:
        parser.exit(2, "Install requirements-vector.txt to enable model downloading.\n")
    path = snapshot_download(repo_id=REPO_ID, local_dir=opts.output,
                             allow_patterns=["*.json", "*.txt", "model.safetensors"])
    print(path)


if __name__ == "__main__":
    main()
