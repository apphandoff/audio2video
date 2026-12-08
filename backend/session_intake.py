"""Recover interrupted channel intake without overwriting unrelated artifacts."""

from .artifact_store import ArtifactError


def prepare_session_directory(artifacts, session_id, *, reserved_source_sha256=None):
    if reserved_source_sha256 is None:
        artifacts.create_session(session_id)
        return
    directory = artifacts.session_dir(session_id)
    expected = {"version": 1, "session_id": session_id, "source_sha256": reserved_source_sha256}
    if directory.exists():
        if artifacts.exists(session_id, "intake-reservation.json"):
            if artifacts.read_json(session_id, "intake-reservation.json") != expected:
                raise ArtifactError("Existing intake reservation belongs to different source audio.")
        else:
            # A crash between mkdir and its first atomic marker leaves no source artifacts.
            entries = list(directory.iterdir())
            if any(item.name != "images" or not item.is_dir() or list(item.iterdir()) for item in entries):
                raise ArtifactError("Unreserved existing session artifacts were preserved, not overwritten.")
    else:
        artifacts.create_session(session_id)
    (directory / "images").mkdir(exist_ok=True)
    artifacts.write_json(session_id, "intake-reservation.json", expected)
