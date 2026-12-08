"""Physical organization, independent of stable artifact IDs and hashes."""

from pathlib import PurePosixPath


def structured_name(name: str) -> str:
    path = PurePosixPath(name.replace("\\", "/"))
    if path.parts[0] in {"metadata", "diagnostics", "logs"}:
        return str(path)
    if path.parts[0] in {"claim-responses", "transcription-responses", "planning-history"}:
        return str(PurePosixPath("diagnostics") / path)
    if len(path.parts) != 1:
        return str(path)
    if path.name == "events.jsonl":
        return "logs/events.jsonl"
    if "response-attempt-" in path.name:
        return f"diagnostics/{path.name}"
    if (path.suffix == ".json" and path.name != "manifest.json") or path.name == "outline.md":
        return f"metadata/{path.name}"
    return str(path)
