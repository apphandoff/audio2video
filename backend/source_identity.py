"""Reproducible source identity for generated Audio2Video artifacts.

The manifest must say which implementation produced a session.  A Git commit
alone is not enough while the worktree is dirty, so this module records both
the current revision and a digest of the production source tree.  Secret
files, generated output, and dependency directories are deliberately excluded
from the digest.
"""

from __future__ import annotations

import hashlib
from pathlib import Path
import subprocess
from typing import Any, Iterable


SOURCE_IDENTITY_VERSION = 1
_SOURCE_ROOTS = ("backend", "dashboard/src")
_SOURCE_FILES = (
    ".gitignore",
    ".env.example",
    "README.md",
    "dashboard/package.json",
    "dashboard/package-lock.json",
    "dashboard/vite.config.js",
)
_EXCLUDED_PARTS = frozenset({
    ".git", ".env", "output", "node_modules", ".venv", "venv",
    "__pycache__", "dist", "build",
})


def _git(repo_root: Path, *args: str) -> str | None:
    try:
        completed = subprocess.run(
            ["git", *args],
            cwd=repo_root,
            check=True,
            capture_output=True,
            text=True,
            timeout=10,
        )
    except (OSError, subprocess.SubprocessError):
        return None
    return completed.stdout.strip()


def _iter_source_files(repo_root: Path) -> Iterable[Path]:
    seen: set[Path] = set()
    for relative in _SOURCE_FILES:
        path = repo_root / relative
        if path.is_file() and path not in seen:
            seen.add(path)
            yield path
    for relative_root in _SOURCE_ROOTS:
        root = repo_root / relative_root
        if not root.is_dir():
            continue
        for path in sorted(root.rglob("*")):
            if not path.is_file() or path in seen:
                continue
            try:
                relative_parts = path.relative_to(repo_root).parts
            except ValueError:
                continue
            if any(part in _EXCLUDED_PARTS for part in relative_parts):
                continue
            seen.add(path)
            yield path


def source_tree_sha256(repo_root: str | Path) -> str:
    """Hash production source paths and bytes in stable relative-path order."""

    root = Path(repo_root).resolve()
    rows: list[bytes] = []
    for path in sorted(_iter_source_files(root), key=lambda item: item.relative_to(root).as_posix()):
        relative = path.relative_to(root).as_posix().encode("utf-8")
        rows.append(relative + b"\0" + path.read_bytes() + b"\0")
    digest = hashlib.sha256()
    for row in rows:
        digest.update(row)
    return digest.hexdigest()


def get_source_identity(repo_root: str | Path | None = None) -> dict[str, Any]:
    """Return non-secret revision, tree, and cleanliness evidence."""

    root = Path(repo_root or Path(__file__).resolve().parents[1]).resolve()
    revision = _git(root, "rev-parse", "--verify", "HEAD")
    status_output = _git(root, "status", "--porcelain", "--untracked-files=all")
    git_available = revision is not None and status_output is not None
    status = "clean" if git_available and not status_output else "dirty" if git_available else "unavailable"
    try:
        tree_digest = source_tree_sha256(root)
    except (OSError, ValueError):
        tree_digest = None
    return {
        "version": SOURCE_IDENTITY_VERSION,
        "revision": revision,
        "tree_sha256": tree_digest,
        "status": status,
        "release_eligible": bool(revision and tree_digest and status == "clean"),
    }
