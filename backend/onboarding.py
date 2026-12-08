"""First-run onboarding state for a fresh local Audio2Video workspace."""

from __future__ import annotations

import json
import os
from pathlib import Path
import tempfile


_GENERATED_DIRECTORY_NAMES = {
    ".audio2video", ".git", ".mypy_cache", ".pytest_cache", ".ruff_cache",
    ".venv", "__pycache__", "dist", "node_modules", "output",
}


def _has_entries(directory: Path) -> bool:
    try:
        next(directory.iterdir())
    except (FileNotFoundError, StopIteration):
        return False
    except PermissionError:
        return True
    return True


def _has_project_logs(project_root: Path) -> bool:
    for _current, directory_names, file_names in os.walk(project_root, topdown=True):
        directory_names[:] = [
            name for name in directory_names
            if name.lower() not in _GENERATED_DIRECTORY_NAMES
            and not name.lower().startswith("node_modules")
        ]
        if any(name.lower().endswith(".log") for name in file_names):
            return True
    return False


def is_first_run_workspace(project_root: Path, output_dir: Path) -> bool:
    """Detect a pristine checkout without mistaking runtime files for history."""
    root = Path(project_root)
    return root.is_dir() and not _has_entries(Path(output_dir)) and not _has_project_logs(root)


def read_state(state_file: Path) -> dict:
    try:
        value = json.loads(Path(state_file).read_text(encoding="utf-8"))
    except (OSError, ValueError, TypeError):
        return {}
    return value if isinstance(value, dict) else {}


def write_state(state_file: Path, value: dict) -> None:
    """Atomically persist only onboarding metadata (never credentials)."""
    target = Path(state_file)
    target.parent.mkdir(parents=True, exist_ok=True)
    fd, temporary_name = tempfile.mkstemp(prefix=".onboarding-", suffix=".tmp", dir=target.parent)
    try:
        with os.fdopen(fd, "w", encoding="utf-8", newline="\n") as stream:
            json.dump(value, stream, ensure_ascii=False, indent=2)
            stream.write("\n")
            stream.flush()
            os.fsync(stream.fileno())
        os.replace(temporary_name, target)
    finally:
        try:
            os.unlink(temporary_name)
        except FileNotFoundError:
            pass


def ensure_state(state_file: Path, *, first_run: bool) -> dict:
    state = read_state(state_file)
    if state.get("completed") is True:
        return state
    if state.get("required") is True:
        return state
    if not first_run:
        return {"version": 1, "required": False, "completed": False}
    state = {"version": 1, "required": True, "completed": False}
    write_state(state_file, state)
    return state
