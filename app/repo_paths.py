"""Shared repository path helpers for development worktrees."""
from __future__ import annotations

import subprocess
from pathlib import Path


def shared_repository_root(start_dir: Path) -> Path | None:
    """Return the main repository root for a worktree, or None outside git."""
    try:
        completed = subprocess.run(
            ["git", "rev-parse", "--path-format=absolute", "--git-common-dir"],
            cwd=start_dir,
            capture_output=True,
            text=True,
            encoding="utf-8",
            timeout=5,
            check=False,
        )
    except (OSError, subprocess.TimeoutExpired):
        return None
    if completed.returncode != 0:
        return None
    common_text = completed.stdout.strip()
    if not common_text:
        return None
    common_dir = Path(common_text)
    if not common_dir.is_absolute():
        common_dir = (start_dir / common_dir).resolve()
    return common_dir.parent
