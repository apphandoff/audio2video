"""Atomic, path-safe artifact storage for Audio2Video sessions."""

from __future__ import annotations

from contextlib import contextmanager
import hashlib
import json
import os
from pathlib import Path, PurePosixPath
import re
import tempfile
import threading
import time
import uuid
from typing import Callable, Iterable, Iterator

from .artifact_layout import structured_name


SESSION_ID_RE = r"^[A-Z]{4}[0-9]{4}$"


class ArtifactError(RuntimeError):
    code = "artifact_error"


class ArtifactPathError(ArtifactError):
    code = "unsafe_artifact_path"


class ArtifactValidationError(ArtifactError):
    code = "invalid_artifact"


def sha256_bytes(value: bytes) -> str:
    return hashlib.sha256(value).hexdigest()


def sha256_file(path: str | Path, *, chunk_size: int = 1024 * 1024) -> str:
    digest = hashlib.sha256()
    with Path(path).open("rb") as handle:
        while True:
            chunk = handle.read(chunk_size)
            if not chunk:
                return digest.hexdigest()
            digest.update(chunk)


class _InterProcessLock:
    """Small advisory lock; ownership is released by the operating system."""

    def __init__(self, path: Path, timeout_seconds: float = 30.0):
        self.path = path
        self.timeout_seconds = max(0.1, float(timeout_seconds))
        self.handle = None
        self._locked = False

    def __enter__(self):
        self.path.parent.mkdir(parents=True, exist_ok=True)
        self.handle = self.path.open("a+b")
        if self.handle.seek(0, os.SEEK_END) == 0:
            self.handle.write(b"0")
            self.handle.flush()
        deadline = time.monotonic() + self.timeout_seconds
        while True:
            try:
                self.handle.seek(0)
                if os.name == "nt":
                    import msvcrt
                    msvcrt.locking(self.handle.fileno(), msvcrt.LK_NBLCK, 1)
                else:
                    import fcntl
                    fcntl.flock(self.handle.fileno(), fcntl.LOCK_EX | fcntl.LOCK_NB)
                self._locked = True
                return self
            except (OSError, BlockingIOError):
                if time.monotonic() >= deadline:
                    self.handle.close()
                    self.handle = None
                    raise ArtifactError(f"Timed out waiting for artifact lock: {self.path.name}")
                threading.Event().wait(0.05)

    def __exit__(self, exc_type, exc_value, traceback):
        if self.handle is None:
            return False
        try:
            if self._locked:
                self.handle.seek(0)
                if os.name == "nt":
                    import msvcrt
                    msvcrt.locking(self.handle.fileno(), msvcrt.LK_UNLCK, 1)
                else:
                    import fcntl
                    fcntl.flock(self.handle.fileno(), fcntl.LOCK_UN)
        except OSError:
            pass
        finally:
            self.handle.close()
            self.handle = None
        return False


class ArtifactStore:
    """Own the output tree and never allow a caller to escape its root."""

    def __init__(self, output_root: str | Path):
        self.root = Path(output_root).expanduser().resolve()
        self.root.mkdir(parents=True, exist_ok=True)
        self._thread_locks: dict[str, threading.RLock] = {}
        self._thread_locks_guard = threading.Lock()

    @staticmethod
    def _valid_session_id(session_id: str) -> bool:
        return bool(re.fullmatch(r"[A-Z]{4}[0-9]{4}", str(session_id)))

    def session_dir(self, session_id: str) -> Path:
        value = str(session_id or "")
        if not self._valid_session_id(value):
            raise ArtifactPathError("Invalid session identifier.")
        return self.root / value

    def create_session(self, session_id: str) -> Path:
        directory = self.session_dir(session_id)
        try:
            directory.mkdir(parents=True, exist_ok=False)
            (directory / "images").mkdir()
        except FileExistsError as exc:
            raise ArtifactError("The generated session identifier already exists.") from exc
        return directory

    def staging_dir(self) -> Path:
        path = self.root / ".staging" / uuid.uuid4().hex
        path.mkdir(parents=True, exist_ok=False)
        return path

    def cleanup_staging(self, path: str | Path) -> None:
        candidate = Path(path).resolve()
        staging_root = (self.root / ".staging").resolve()
        if staging_root not in candidate.parents:
            raise ArtifactPathError("Refused to remove a path outside the staging directory.")
        if candidate.is_dir():
            for child in candidate.iterdir():
                if child.is_file() or child.is_symlink():
                    child.unlink(missing_ok=True)
                elif child.is_dir():
                    self.cleanup_staging(child)
            candidate.rmdir()

    def _safe_path(self, session_id: str, relative_name: str) -> Path:
        if not isinstance(relative_name, str) or not relative_name.strip():
            raise ArtifactPathError("Artifact name is required.")
        normalized = relative_name.replace("\\", "/")
        pure = PurePosixPath(normalized)
        if not pure.parts or pure.is_absolute() or normalized.startswith("//") or re.match(r"^[A-Za-z]:", normalized) or ".." in pure.parts or any(part in {"", "."} for part in pure.parts):
            raise ArtifactPathError("Artifact path must stay inside the session directory.")
        target = (self.session_dir(session_id) / Path(*pure.parts)).resolve()
        session_root = self.session_dir(session_id).resolve()
        if target != session_root and session_root not in target.parents:
            raise ArtifactPathError("Artifact path escaped the session directory.")
        return target

    def resolve_path(self, session_id: str, relative_name: str) -> Path:
        """Resolve stable logical IDs; old sessions remain readable in place."""
        legacy = self._safe_path(session_id, relative_name)
        target = self._safe_path(session_id, structured_name(relative_name))
        if target != legacy and legacy.exists():
            if target.exists():
                raise ArtifactValidationError(f"Conflicting artifact locations: {relative_name}")
            return legacy
        return target

    def _relative_path(self, session_id: str, relative_name: str) -> Path:
        return self.resolve_path(session_id, relative_name)

    def reorganize_session(self, session_id: str) -> list[dict[str, object]]:
        """Move existing evidence without changing IDs, bytes or provenance.

        Caller must ensure no session worker is running. The write lock prevents
        readers/writers from seeing a move halfway through an artifact commit.
        """
        with self.session_lock(session_id):
            directory = self.session_dir(session_id)
            moves = []
            for entry in directory.iterdir():
                if entry.is_file():
                    names = [entry.name]
                elif entry.name in {"claim-responses", "transcription-responses", "planning-history"}:
                    names = [file.relative_to(directory).as_posix()
                             for file in entry.rglob("*") if file.is_file()]
                else:
                    continue
                for name in names:
                    if (directory / name).is_symlink():
                        raise ArtifactPathError(f"Refused to relocate a symbolic-link artifact: {name}")
                    source = self._safe_path(session_id, name)
                    target = self._safe_path(session_id, structured_name(name))
                    if target == source:
                        continue
                    if target.exists():
                        raise ArtifactValidationError(f"Conflicting artifact locations: {name}")
                    moves.append((name, source, target, sha256_file(source)))
            result = []
            for name, source, target, digest in moves:
                target.parent.mkdir(parents=True, exist_ok=True)
                source.rename(target)
                verified = self.verify(session_id, name, digest)
                result.append({**verified, "physical_path": target.relative_to(directory).as_posix()})
            for folder in ("claim-responses", "transcription-responses", "planning-history"):
                old = directory / folder
                if old.is_dir():
                    for subdirectory in sorted((p for p in old.rglob("*") if p.is_dir()),
                                               key=lambda p: len(p.parts), reverse=True):
                        if not any(subdirectory.iterdir()):
                            subdirectory.rmdir()
                    if not any(old.iterdir()):
                        old.rmdir()
            return result

    def _lock_for(self, session_id: str) -> threading.RLock:
        with self._thread_locks_guard:
            return self._thread_locks.setdefault(session_id, threading.RLock())

    @contextmanager
    def session_lock(self, session_id: str) -> Iterator[None]:
        lock = self._lock_for(session_id)
        with lock:
            with _InterProcessLock(self.session_dir(session_id) / ".session.lock"):
                yield

    def _atomic_write(self, target: Path, chunks: Iterable[bytes], *, validator: Callable[[bytes], None] | None = None) -> tuple[int, str]:
        target.parent.mkdir(parents=True, exist_ok=True)
        digest = hashlib.sha256()
        size = 0
        temporary: Path | None = None
        try:
            with tempfile.NamedTemporaryFile(
                mode="wb", prefix=f".{target.name}.", suffix=".partial",
                dir=target.parent, delete=False,
            ) as handle:
                temporary = Path(handle.name)
                for chunk in chunks:
                    if not isinstance(chunk, (bytes, bytearray, memoryview)):
                        raise ArtifactValidationError("Artifact writer produced non-byte data.")
                    data = bytes(chunk)
                    handle.write(data)
                    digest.update(data)
                    size += len(data)
                handle.flush()
                os.fsync(handle.fileno())
            if validator is not None:
                try:
                    validator(temporary.read_bytes())
                except ArtifactError:
                    raise
                except Exception as exc:
                    detail = str(exc).strip()
                    message = "The staged artifact failed validation and was not committed."
                    if detail:
                        message = f"{message} Validator: {type(exc).__name__}: {detail}"
                    raise ArtifactValidationError(message) from exc
            self._replace_with_retry(temporary, target)
            return size, digest.hexdigest()
        except (OSError, ValueError) as exc:
            raise ArtifactError(f"Could not atomically write {target.name}.") from exc
        finally:
            if temporary is not None and temporary.exists():
                try:
                    temporary.unlink()
                except OSError:
                    pass

    @staticmethod
    def _is_transient_windows_error(exc: BaseException | None) -> bool:
        return os.name == "nt" and isinstance(exc, OSError) and getattr(exc, "winerror", None) in {5, 32, 33}

    @classmethod
    def _replace_with_retry(cls, source: Path, target: Path) -> None:
        """Commit through transient Windows sharing violations.

        Antivirus/indexing processes can briefly open a newly flushed file
        without delete sharing, which makes an otherwise valid ``os.replace``
        fail with WinError 5, 32, or 33. Keep the same unique temporary file
        and retry only those specific transient Windows errors.
        """
        for attempt in range(5):
            try:
                os.replace(source, target)
                return
            except OSError as exc:
                if not cls._is_transient_windows_error(exc) or attempt == 4:
                    raise
                threading.Event().wait(0.025 * (2 ** attempt))

    def _write_bytes(self, session_id: str, relative_name: str, data: bytes, *,
                     max_bytes: int | None = None,
                     validator: Callable[[bytes], None] | None = None) -> dict[str, object]:
        if max_bytes is not None and len(data) > max_bytes:
            raise ArtifactValidationError(f"Artifact exceeds the {max_bytes} byte limit.")
        target = self._relative_path(session_id, relative_name)
        for attempt in range(5):
            try:
                with self.session_lock(session_id):
                    size, digest = self._atomic_write(target, (data,), validator=validator)
                    verified = self.verify(session_id, relative_name, digest)
                    if int(verified["bytes"]) != size or str(verified["sha256"]) != digest:
                        raise ArtifactValidationError(f"Artifact verification did not match the committed bytes: {relative_name}")
                break
            except ArtifactError as exc:
                if not self._is_transient_windows_error(exc.__cause__) or attempt == 4:
                    raise
                threading.Event().wait(0.025 * (2 ** attempt))
        return verified

    def write_bytes(self, session_id: str, relative_name: str, data: bytes, *, max_bytes: int | None = None) -> dict[str, object]:
        return self._write_bytes(session_id, relative_name, data, max_bytes=max_bytes)

    def write_text(self, session_id: str, relative_name: str, text: str) -> dict[str, object]:
        if not isinstance(text, str):
            raise ArtifactValidationError("Text artifact requires a string.")
        return self.write_bytes(session_id, relative_name, text.encode("utf-8"))

    def write_text_validated(self, session_id: str, relative_name: str, text: str,
                             validator: Callable[[str], None]) -> dict[str, object]:
        if not isinstance(text, str):
            raise ArtifactValidationError("Text artifact requires a string.")

        def validate_bytes(data: bytes) -> None:
            try:
                decoded = data.decode("utf-8")
            except UnicodeError as exc:
                raise ArtifactValidationError("The staged text artifact is not valid UTF-8.") from exc
            validator(decoded)

        return self._write_bytes(
            session_id, relative_name, text.encode("utf-8"), validator=validate_bytes,
        )

    def write_json(self, session_id: str, relative_name: str, value: object) -> dict[str, object]:
        encoded = json.dumps(value, ensure_ascii=False, indent=2, sort_keys=True).encode("utf-8")
        return self._write_bytes(
            session_id, relative_name, encoded,
            validator=lambda data: json.loads(data.decode("utf-8")),
        )

    def write_json_validated(self, session_id: str, relative_name: str, value: object,
                             validator: Callable[[object], None]) -> dict[str, object]:
        encoded = json.dumps(value, ensure_ascii=False, indent=2, sort_keys=True).encode("utf-8")

        def validate_bytes(data: bytes) -> None:
            try:
                parsed = json.loads(data.decode("utf-8"))
            except (UnicodeError, json.JSONDecodeError, TypeError) as exc:
                raise ArtifactValidationError("The staged JSON artifact is not parseable JSON.") from exc
            validator(parsed)

        return self._write_bytes(
            session_id, relative_name, encoded, validator=validate_bytes,
        )

    def append_jsonl(self, session_id: str, relative_name: str, value: object) -> None:
        target = self._relative_path(session_id, relative_name)
        line = (json.dumps(value, ensure_ascii=False, separators=(",", ":")) + "\n").encode("utf-8")
        with self.session_lock(session_id):
            try:
                target.parent.mkdir(parents=True, exist_ok=True)
                with target.open("ab") as handle:
                    handle.write(line)
                    handle.flush()
                    os.fsync(handle.fileno())
                self.verify(session_id, relative_name)
            except OSError as exc:
                raise ArtifactError(f"Could not append {relative_name}.") from exc

    def read_bytes(self, session_id: str, relative_name: str, *, max_bytes: int | None = None) -> bytes:
        target = self._relative_path(session_id, relative_name)
        try:
            if max_bytes is not None and target.stat().st_size > max_bytes:
                raise ArtifactValidationError(f"Artifact exceeds the {max_bytes} byte limit.")
            return target.read_bytes()
        except FileNotFoundError as exc:
            raise ArtifactError(f"Artifact is not available: {relative_name}") from exc
        except OSError as exc:
            raise ArtifactError(f"Artifact could not be read: {relative_name}") from exc

    def read_json(self, session_id: str, relative_name: str) -> object:
        try:
            return json.loads(self.read_bytes(session_id, relative_name).decode("utf-8"))
        except (UnicodeError, json.JSONDecodeError) as exc:
            raise ArtifactValidationError(f"Artifact JSON is invalid: {relative_name}") from exc

    def exists(self, session_id: str, relative_name: str) -> bool:
        return self._relative_path(session_id, relative_name).is_file()

    def remove_if_exists(self, session_id: str, relative_name: str) -> bool:
        """Remove one stale session artifact under the same write lock."""
        target = self._relative_path(session_id, relative_name)
        with self.session_lock(session_id):
            try:
                if not target.is_file():
                    return False
                target.unlink()
                return True
            except OSError as exc:
                raise ArtifactError(f"Could not remove stale artifact: {relative_name}") from exc

    def verify(self, session_id: str, relative_name: str, expected_sha256: str | None = None) -> dict[str, object]:
        target = self._relative_path(session_id, relative_name)
        try:
            size = target.stat().st_size
        except OSError as exc:
            raise ArtifactValidationError(f"Artifact is missing: {relative_name}") from exc
        digest = sha256_file(target)
        if expected_sha256 and digest != expected_sha256:
            raise ArtifactValidationError(f"Artifact hash does not match: {relative_name}")
        return {"path": relative_name.replace("\\", "/"), "bytes": size, "sha256": digest}

    def move_from_staging(self, staging_file: str | Path, session_id: str, relative_name: str) -> dict[str, object]:
        source = Path(staging_file).resolve()
        staging_root = (self.root / ".staging").resolve()
        if staging_root not in source.parents or not source.is_file():
            raise ArtifactPathError("Refused to move a non-staged upload.")
        target = self._relative_path(session_id, relative_name)
        with self.session_lock(session_id):
            try:
                target.parent.mkdir(parents=True, exist_ok=True)
                os.replace(source, target)
            except OSError as exc:
                raise ArtifactError("Could not commit the uploaded audio artifact.") from exc
        return self.verify(session_id, relative_name)
