"""Fail closed on private paths, known restricted names, credentials and release artifacts."""

from __future__ import annotations

import argparse
from collections import defaultdict
from hashlib import blake2s
import os
from pathlib import Path
import re
import stat

ROOT = Path(__file__).resolve().parents[1]
FORBIDDEN = re.compile(r"\.(?:sqlite3?|db|gguf|safetensors|onnx|bin|bak|log|zip|7z|rar)(?:$|[-_.])", re.I)
LOCAL_TREE = {"data", "logs", "benchmarks", "training", "models", "runtime", ".venv", "__pycache__"}
HOME_PATH = re.compile(r"[a-z]:[\\/]+users\b|(?<![a-z0-9])/(?:home|Users)/[A-Za-z0-9_.-]+", re.I)
KEY = re.compile(r"\b(?:sk-[A-Za-z0-9_-]{12,}|gh[pousr]_[A-Za-z0-9_]{20,})\b", re.I)
EMAIL = re.compile(r"(?<![A-Za-z0-9._%+-])[A-Za-z0-9._%+-]+@([A-Za-z0-9.-]+\.[A-Za-z]{2,})", re.I)
CONTROL = re.compile(r"[\x00-\x08\x0b\x0e-\x1f\x7f]")
TEST_DOMAINS = {"example.invalid", "example.com"}

# Store fingerprints of case-folded terms so the audit never distributes the restricted vocabulary.
NAME_FINGERPRINTS = (
    (2, "cfddd08c9aa75ebac5da519a21787658"),
    (2, "d16abb21f4214f8aba1278351834deac"),
    (3, "3a75d494f92ce5ca12df97ef4d64329e"),
    (3, "41df7373f5c55ddac7fdcb0e6080a7bf"),
    (4, "0f138dcc4f44a80a84cbe28c4b5173d9"),
    (4, "3dc1db4198e10f169928b2874758e7c9"),
    (4, "4e2a9a938494a569f7c1f825fa74f9b5"),
    (4, "6d435bec1497f3b496fac771fe10cfef"),
    (4, "a8aac13b5ae02d462e5c1eeabe46fe15"),
    (5, "3c6a1095aa131dbc511d2d0aee8288aa"),
    (5, "ec5942286ac5fa00630886c3529739b9"),
    (6, "f11da6401907aae80aa4e1db6f672551"),
    (8, "938edcd72f69066ccb26b827c512149c"),
    (8, "bc33d8aba9e95b2ec39fae066e37bbc4"),
    (8, "dc7154a7bc66dd699ef68cf9cadef437"),
    (9, "d8dcd31b52e988d8af7abb6b0ccbdf50"),
    (12, "4551cbc329af9fd8aa413459275f60bc"),
    (15, "37d182742a08caf73e44f22a9456e45c"),
    (16, "87b94a5d6d6db762203e69e065d67c43"),
)
FINGERPRINTS_BY_LENGTH = defaultdict(set)
for size, fingerprint in NAME_FINGERPRINTS:
    FINGERPRINTS_BY_LENGTH[size].add(bytes.fromhex(fingerprint))


def restricted_name(line):
    folded = line.casefold()
    for width, fingerprints in FINGERPRINTS_BY_LENGTH.items():
        for index in range(len(folded) - width + 1):
            candidate = folded[index:index + width].encode("utf-8")
            if blake2s(candidate, digest_size=16).digest() in fingerprints:
                return True
    return False


def findings(text, relative):
    for line_number, line in enumerate(text.splitlines(), 1):
        if restricted_name(line):
            yield line_number, "restricted vocabulary"
        if HOME_PATH.search(line):
            yield line_number, "local home directory"
        for secret in KEY.finditer(line):
            explicitly_fake = (
                relative.parts[0] == "tests" and "audit: test-secret" in line
                and secret.group().startswith("sk-" + "test_fixture_")
            )
            if not explicitly_fake:
                yield line_number, "credential-like token"
        if any(match.group(1).lower() not in TEST_DOMAINS for match in EMAIL.finditer(line)):
            yield line_number, "non-placeholder email"


def linked(path):
    info = path.lstat()
    attributes = getattr(info, "st_file_attributes", 0)
    return stat.S_ISLNK(info.st_mode) or bool(attributes & stat.FILE_ATTRIBUTE_REPARSE_POINT)


def run_audit(root):
    files = 0
    violations = []

    def walk_error(error):
        violations.append((str(error.filename), 0, "unreadable directory"))

    for directory, subdirs, names in os.walk(root, onerror=walk_error):
        base = Path(directory)
        if base == root and ".git" in subdirs:
            subdirs.remove(".git")
        for name in list(subdirs):
            path = base / name
            relative = path.relative_to(root)
            try:
                if linked(path):
                    violations.append((relative.as_posix(), 0, "symlink or junction"))
                    subdirs.remove(name)
                if name.casefold() in LOCAL_TREE or name.casefold() == ".git":
                    violations.append((relative.as_posix(), 0, "local-only directory"))
            except OSError:
                violations.append((relative.as_posix(), 0, "unreadable directory"))
                subdirs.remove(name)
        for name in sorted(names):
            path = base / name
            relative = path.relative_to(root)
            if base == root and name == ".git" and path.is_file() and not path.is_symlink():
                continue  # Git worktree metadata pointer, if present.
            files += 1
            label = relative.as_posix()
            violations.extend((label, 0, reason) for _, reason in findings(label, relative))
            if FORBIDDEN.search(name) or name.casefold() in {"config.json", ".env"}:
                violations.append((label, 0, "local-only file"))
            try:
                if linked(path) or not path.is_file():
                    violations.append((label, 0, "non-regular file"))
                    continue
                raw = path.read_bytes()
                encoding = "utf-16" if raw.startswith((b"\xFF\xFE", b"\xFE\xFF")) else "utf-8-sig"
                content = raw.decode(encoding)
                if CONTROL.search(content):
                    violations.append((label, 0, "binary control characters"))
                    continue
            except (UnicodeError, OSError):
                violations.append((label, 0, "binary or unreadable file"))
                continue
            violations.extend((label, line, reason) for line, reason in findings(content, relative))
    return files, violations


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--root", type=Path, default=ROOT, help="directory to audit")
    opts = parser.parse_args()
    root = opts.root.resolve(strict=True)
    if not root.is_dir():
        parser.error("--root must point to a directory")
    count, violations = run_audit(root)
    for path, line, reason in violations:
        print(f"{path}:{line}: {reason}")
    print(f"PRIVACY_AUDIT_FILES={count} VIOLATIONS={len(violations)} STATUS={'FAIL' if violations else 'PASS'}")
    return int(bool(violations))


if __name__ == "__main__":
    raise SystemExit(main())
