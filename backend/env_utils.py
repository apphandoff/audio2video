"""Safe parsing for optional local environment tuning knobs."""

from __future__ import annotations

import math
import os
from pathlib import Path
import subprocess
import sys


_NATIVE_DLL_HANDLES = []
_NATIVE_DLL_PATHS: set[str] = set()
_FFMPEG_RUNTIME_CACHE: dict[str, bool] = {}


def _ffmpeg_runtime_is_usable(candidate: Path) -> bool:
    """Reject a present-but-unlaunchable FFmpeg extraction.

    A directory containing both executables is not enough on Windows: a
    damaged or incompatible shared build can still satisfy the old file-only
    check and then fail every real audio probe and render. Probe both binaries
    once before putting the directory on PATH.
    """

    key = str(candidate.resolve()).casefold()
    cached = _FFMPEG_RUNTIME_CACHE.get(key)
    if cached is not None:
        return cached
    ok = True
    for executable in (candidate / "ffmpeg.exe", candidate / "ffprobe.exe") if os.name == "nt" else (candidate / "ffmpeg", candidate / "ffprobe"):
        try:
            result = subprocess.run(
                [str(executable), "-version"],
                stdout=subprocess.DEVNULL,
                stderr=subprocess.DEVNULL,
                timeout=10,
                check=False,
            )
        except (OSError, subprocess.SubprocessError, ValueError):
            ok = False
            break
        if result.returncode != 0:
            ok = False
            break
    _FFMPEG_RUNTIME_CACHE[key] = ok
    return ok


def configure_local_ffmpeg(project_dir: str | Path) -> Path | None:
    """Add a bundled FFmpeg directory to PATH when the machine has one.

    Explicit ``FFMPEG_BIN_DIR`` wins. The repository's portable Windows bundle
    is discovered without hard-coding its version, while a system install is
    left untouched when it is already available.
    """
    root = Path(project_dir).resolve()
    explicit = os.environ.get("FFMPEG_BIN_DIR", "").strip()
    candidates = [Path(explicit).expanduser()] if explicit else []
    tools_root = root / ".tools" / "ffmpeg-extract"
    candidates.extend(sorted(tools_root.glob("*/bin")))
    for candidate in candidates:
        candidate = candidate.resolve()
        if not candidate.is_dir():
            continue
        names = ("ffmpeg.exe", "ffprobe.exe") if os.name == "nt" else ("ffmpeg", "ffprobe")
        if not all((candidate / name).is_file() for name in names):
            continue
        if not _ffmpeg_runtime_is_usable(candidate):
            continue
        current_entries = os.environ.get("PATH", "").split(os.pathsep)
        if str(candidate) not in current_entries:
            os.environ["PATH"] = str(candidate) + os.pathsep + os.environ.get("PATH", "")
        return candidate
    return None


def env_int(name: str, default: int, *, minimum: int | None = None,
            maximum: int | None = None) -> int:
    try:
        value = int(os.environ.get(name, str(default)))
    except (TypeError, ValueError, OverflowError):
        value = default
    if minimum is not None:
        value = max(minimum, value)
    if maximum is not None:
        value = min(maximum, value)
    return value


def console_print(*values: object, sep: str = " ", end: str = "\n",
                  flush: bool = False) -> None:
    """Write diagnostics without failing on characters the console cannot encode."""

    stream = sys.stdout
    encoding = getattr(stream, "encoding", None) or "utf-8"
    message = sep.join(str(value) for value in values)
    try:
        message = message.encode(encoding, errors="backslashreplace").decode(encoding)
    except LookupError:
        message = message.encode("ascii", errors="backslashreplace").decode("ascii")
    stream.write(message + end)
    if flush:
        stream.flush()


def env_float(name: str, default: float, *, minimum: float | None = None,
              maximum: float | None = None) -> float:
    try:
        value = float(os.environ.get(name, str(default)))
    except (TypeError, ValueError, OverflowError):
        value = default
    if not math.isfinite(value):
        value = default
    if minimum is not None:
        value = max(minimum, value)
    if maximum is not None:
        value = min(maximum, value)
    return value
