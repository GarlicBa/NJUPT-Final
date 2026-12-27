"""Opt-in Git handoff after the local publication transaction has committed."""

import os
import subprocess
from pathlib import Path

from ..models import NAMES


def push_public(root: Path, batch_id: str):
    paths = [
        "README.md",
        "CHANGELOG.md",
        *(f"{folder}/{name}.json" for folder in ("data/public", "web/src/data") for name in NAMES),
    ]
    if any((root / p).resolve() != root / p or not (root / p).is_file() for p in paths):
        raise ValueError("缺少公开产物或包含符号链接")

    def git(*args):
        return subprocess.run(
            ["git", *args],
            cwd=root,
            env={**os.environ, "GIT_TERMINAL_PROMPT": "0"},
            stdin=subprocess.DEVNULL,
            capture_output=True,
            check=True,
            timeout=90,
        ).stdout.strip()

    # Do not publish a feature branch, earlier local commits, or unrelated
    # staged work. A failed push requires manual review before the next one.
    if (
        git("branch", "--show-current") != b"main"
        or git("rev-parse", "HEAD") != git("rev-parse", "refs/remotes/origin/main")
        or git("diff", "--cached", "--name-only", "--", *paths)
    ):
        raise ValueError("请先核对 main 分支、远程跟踪状态与暂存区")
    git("add", "--", *paths)
    git("commit", "--only", "-m", f"发布审核资料 {batch_id}", "--", *paths)
    git("push", "origin", "main")
