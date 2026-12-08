"""Project-local configuration and runtime paths for Audio2Video."""

from __future__ import annotations

from dataclasses import dataclass
import os
from pathlib import Path

try:
    from dotenv import load_dotenv
except ImportError:  # pragma: no cover - requirements install supplies this
    load_dotenv = None

from .env_utils import configure_local_ffmpeg, env_float, env_int
from .openai_integration import DEFAULT_REASONING_EFFORT, OPENAI_MODEL


PROJECT_ROOT = Path(__file__).resolve().parent.parent


def _env_path(name: str, default: Path, *, root: Path) -> Path:
    value = os.environ.get(name, "").strip()
    path = Path(value).expanduser() if value else default
    if not path.is_absolute():
        path = root / path
    return path.resolve()


@dataclass(frozen=True)
class Settings:
    project_root: Path
    host: str
    port: int
    frontend_origins: tuple[str, ...]
    state_dir: Path
    output_dir: Path
    database_path: Path
    groq_transcription_model: str
    groq_api_base_url: str
    openai_model: str
    openai_reasoning_effort: str
    openai_auth_file: Path
    codex_command: str | None
    image_workers: int
    job_timeout_seconds: float
    max_audio_bytes: int
    max_audio_duration_seconds: float
    max_prompt_chars: int
    ffmpeg_directory: Path | None

    @classmethod
    def from_environment(cls, project_root: Path = PROJECT_ROOT) -> "Settings":
        root = project_root.resolve()
        env_file = root / ".env"
        if load_dotenv is not None:
            load_dotenv(env_file, override=False)

        state_dir = _env_path("AUDIO2VIDEO_STATE_DIR", root / ".audio2video", root=root)
        output_dir = _env_path("AUDIO2VIDEO_OUTPUT_DIR", root / "output", root=root)
        state_dir.mkdir(parents=True, exist_ok=True)
        output_dir.mkdir(parents=True, exist_ok=True)

        ffmpeg_directory = configure_local_ffmpeg(root)
        explicit_auth = os.environ.get("AUDIO2VIDEO_OPENAI_AUTH_FILE", "").strip()
        if explicit_auth:
            auth_file = _env_path("AUDIO2VIDEO_OPENAI_AUTH_FILE", Path(explicit_auth), root=root)
        elif os.environ.get("CODEX_HOME", "").strip():
            auth_file = Path(os.environ["CODEX_HOME"]).expanduser().resolve() / "auth.json"
        else:
            auth_file = (Path.home() / ".codex" / "auth.json").resolve()

        command = os.environ.get("AUDIO2VIDEO_CODEX_COMMAND", "").strip() or None
        host = os.environ.get("AUDIO2VIDEO_HOST", "127.0.0.1").strip() or "127.0.0.1"
        port = env_int("AUDIO2VIDEO_PORT", 8000, minimum=1, maximum=65535)
        raw_origins = (
            os.environ.get("AUDIO2VIDEO_FRONTEND_ORIGINS", "").strip()
            or os.environ.get("AUDIO2VIDEO_FRONTEND_ORIGIN", "").strip()
            or "http://localhost:5189,http://127.0.0.1:5189"
        )
        frontend_origins = tuple(dict.fromkeys(
            item.strip().rstrip("/")
            for item in raw_origins.split(",")
            if item.strip()
        ))
        if not frontend_origins or "*" in frontend_origins:
            raise ValueError("AUDIO2VIDEO_FRONTEND_ORIGINS must contain explicit browser origins.")
        return cls(
            project_root=root,
            host=host,
            port=port,
            frontend_origins=frontend_origins,
            state_dir=state_dir,
            output_dir=output_dir,
            database_path=state_dir / "audio2video.sqlite3",
            groq_transcription_model=(
                os.environ.get("GROQ_TRANSCRIPTION_MODEL", "").strip()
                or os.environ.get("GROQ_MODEL", "").strip()
                or "whisper-large-v3-turbo"
            ),
            groq_api_base_url=(
                os.environ.get("GROQ_API_BASE_URL", "https://api.groq.com/openai/v1").strip().rstrip("/")
                or "https://api.groq.com/openai/v1"
            ),
            # The product contract is intentionally pinned to the entitled
            # Luna route.  Reasoning remains a per-campaign choice, with low
            # as the safe UI default.
            openai_model=OPENAI_MODEL,
            openai_reasoning_effort=os.environ.get("OPENAI_REASONING_EFFORT", DEFAULT_REASONING_EFFORT).strip() or DEFAULT_REASONING_EFFORT,
            openai_auth_file=auth_file,
            codex_command=command,
            image_workers=env_int("AUDIO2VIDEO_IMAGE_WORKERS", 2, minimum=1, maximum=6),
            job_timeout_seconds=env_float("AUDIO2VIDEO_JOB_TIMEOUT_SECONDS", 7200.0, minimum=60.0, maximum=86400.0),
            max_audio_bytes=env_int("AUDIO2VIDEO_MAX_AUDIO_BYTES", 4 * 1024 * 1024 * 1024, minimum=1 * 1024 * 1024, maximum=8 * 1024 * 1024 * 1024),
            max_audio_duration_seconds=env_float("AUDIO2VIDEO_MAX_AUDIO_DURATION_SECONDS", 6 * 60 * 60, minimum=1.0, maximum=24 * 60 * 60),
            max_prompt_chars=env_int("AUDIO2VIDEO_MAX_PROMPT_CHARS", 4000, minimum=100, maximum=16000),
            ffmpeg_directory=ffmpeg_directory,
        )


_SETTINGS: Settings | None = None


def get_settings() -> Settings:
    global _SETTINGS
    if _SETTINGS is None:
        _SETTINGS = Settings.from_environment()
    return _SETTINGS


def reset_settings_for_tests() -> None:
    global _SETTINGS
    _SETTINGS = None
