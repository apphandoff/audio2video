"""Runtime-loaded genre modules for the Audio2Video planning pipeline.

Each installed module is a project-local folder:

    modules/<module-id>/MODULE.md
    modules/<module-id>/<any companion files>

MODULE.md owns the YAML display metadata and the reusable policy. Every file
in the same folder is hashed into the module provenance and every UTF-8 text
file is carried into the run-scoped Luna/render context.
"""

from __future__ import annotations

from dataclasses import dataclass
import hashlib
import math
from pathlib import Path
import re
from typing import Iterable


DEFAULT_GENRE = "education"
MODULE_DIRECTORY_NAME = "modules"
MODULE_FILE_NAME = "MODULE.md"
MODULE_FORMAT_VERSION = 2
MAX_MODULE_CONTEXT_CHARS = 64_000
GENRE_ID_RE = re.compile(r"^[a-z0-9]+(?:-[a-z0-9]+)*$")
_HEADING_RE = re.compile(r"^##\s+(.+?)\s*$")
_FRONTMATTER_KEY_RE = re.compile(r"^([A-Za-z][A-Za-z0-9_-]*):(?:[ \t]*(.*))?$")
_BLOCK_SCALARS = {"|", "|-", "|+", ">", ">-", ">+"}


class GenreModuleError(ValueError):
    """Raised when a requested local genre module is missing or malformed."""


@dataclass(frozen=True)
class PacingPolicy:
    """The host-owned frame cadence for one module and audio duration.

    The module still owns the creative meaning of a frame.  This policy only
    decides how much narrated time one frame may cover, and requires every cut
    to stay bound to the transcript window it claims.  Keeping this separate
    from the Markdown module prevents an old module paragraph from weakening a
    production invariant.
    """

    genre: str
    duration_band: str
    enabled: bool
    target_seconds: float | None
    minimum_seconds: float | None
    maximum_seconds: float | None
    context_bound: bool
    rule_text: str


def pacing_policy_for(value: "GenreModule | str | None", duration_seconds: float) -> PacingPolicy:
    """Return the deterministic cadence contract for a selected genre.

    The final, shorter tail of an audio file is intentionally allowed by the
    validators.  All non-final windows must remain inside the returned range.
    """

    genre = genre_id_from_context(value)
    try:
        duration = float(duration_seconds)
    except (TypeError, ValueError, OverflowError):
        duration = 0.0
    if not math.isfinite(duration) or duration < 0:
        duration = 0.0

    if genre == "stick-figure":
        target = 10.0 if duration > 5 * 60 else 5.0
        band = "over-five-minutes" if duration > 5 * 60 else "under-or-equal-five-minutes"
        minimum = target - (2.0 if target >= 10.0 else 1.0) if duration > target else 0.0
        return PacingPolicy(
            genre=genre,
            duration_band=band,
            enabled=True,
            target_seconds=target,
            minimum_seconds=minimum,
            maximum_seconds=target,
            context_bound=True,
            rule_text=(
                f"Use one frame about every {target:.0f} seconds. Every non-final frame must cover "
                f"{minimum:.0f}–{target:.0f} seconds, and every cut "
                "must occur at a source-backed narration/context boundary; never create extra cuts by "
                "merely speeding up a still image."
            ),
        )

    if genre == "cinematic-storyboard":
        minimum = 4.0 if duration > 5.0 else 0.0
        return PacingPolicy(
            genre=genre,
            duration_band="all-durations",
            enabled=True,
            target_seconds=5.0,
            minimum_seconds=minimum,
            maximum_seconds=5.0,
            context_bound=True,
            rule_text=(
                f"Use one cinematic frame about every 5 seconds. Every non-final frame must cover {minimum:.0f}–5 seconds "
                "and every cut must follow the narrated visual beat/context; do not "
                "speed up image switching without changing the represented source event."
            ),
        )

    if genre == "education":
        if duration <= 13 * 60:
            band, target = "up-to-about-thirteen-minutes", 10.0
        elif duration <= 25 * 60:
            band, target = "over-thirteen-to-twenty-five-minutes", 15.0
        else:
            band, target = "over-twenty-five-minutes", 20.0
        minimum = target - 2.0 if duration > target else 0.0
        return PacingPolicy(
            genre=genre,
            duration_band=band,
            enabled=True,
            target_seconds=target,
            minimum_seconds=minimum,
            maximum_seconds=target,
            context_bound=True,
            rule_text=(
                f"Change the educational frame about every {target:.0f} seconds. Every non-final "
                f"slide must cover {minimum:.0f}–{target:.0f} seconds; the final tail may be shorter. "
                "Split only at a real transcript fact/idea boundary so the speaker's context stays "
                "with the frame; never meet the count by replaying the same context faster."
            ),
        )

    return PacingPolicy(
        genre=genre,
        duration_band="module-defined",
        enabled=False,
        target_seconds=None,
        minimum_seconds=None,
        maximum_seconds=None,
        context_bound=True,
        rule_text=(
            "The selected module did not declare a host cadence. Preserve transcript-bound frame "
            "windows and do not invent a timing rule."
        ),
    )


@dataclass(frozen=True)
class GenreRuntimePolicy:
    """Host-side switches that keep a selected module from inheriting another genre.

    The Markdown module remains the source of creative direction. These fields
    are only the structural behavior that the local validator/compiler must
    know before it can safely hand the request to a provider.
    """

    id: str
    allowed_templates: tuple[str, ...]
    default_template: str
    requires_hero_bookends: bool
    enforces_template_mix: bool
    structured_facts: bool
    requires_full_scene_annotation: bool
    uses_full_scene_construction: bool
    enforces_static_pacing: bool
    min_outline_nodes: int
    min_outline_points: int
    max_outline_points: int
    planning_instruction: str


_EDUCATION_RUNTIME_POLICY = GenreRuntimePolicy(
    id="education",
    allowed_templates=("split_teach", "full_scene", "hero"),
    default_template="split_teach",
    requires_hero_bookends=True,
    enforces_template_mix=True,
    structured_facts=True,
    requires_full_scene_annotation=True,
    uses_full_scene_construction=True,
    enforces_static_pacing=True,
    min_outline_nodes=3,
    min_outline_points=2,
    max_outline_points=4,
    planning_instruction=(
        "Use the existing educational slide contract: preserve declarative visible copy, "
        "the established template mix, and source-backed annotation/construction rules."
    ),
)


_CINEMATIC_STORYBOARD_RUNTIME_POLICY = GenreRuntimePolicy(
    id="cinematic-storyboard",
    allowed_templates=("full_scene",),
    default_template="full_scene",
    requires_hero_bookends=False,
    enforces_template_mix=False,
    structured_facts=False,
    requires_full_scene_annotation=False,
    uses_full_scene_construction=False,
    enforces_static_pacing=False,
    min_outline_nodes=1,
    min_outline_points=1,
    max_outline_points=4,
    planning_instruction=(
        "Use full_scene as the internal schema name for every frame, but treat it as a "
        "cinematic graphic-novel storyboard frame: one full-bleed world, source-faithful "
        "scene action, no presentation bullets/cards/title cards/gold keyword hierarchy, "
        "and no invented annotation or construction device."
    ),
)


_GENERIC_RUNTIME_POLICY = GenreRuntimePolicy(
    id="generic",
    allowed_templates=("split_teach", "full_scene", "hero"),
    default_template="full_scene",
    requires_hero_bookends=False,
    enforces_template_mix=False,
    structured_facts=False,
    requires_full_scene_annotation=False,
    uses_full_scene_construction=False,
    enforces_static_pacing=False,
    min_outline_nodes=1,
    min_outline_points=1,
    max_outline_points=4,
    planning_instruction=(
        "Apply the selected module's own policy without importing educational, cinematic, "
        "template-ratio, annotation, or title-card requirements."
    ),
)


def genre_id_from_context(value: "GenreModule | str | None") -> str:
    """Extract a safe module ID from an ID, module, or serialized context."""

    if isinstance(value, GenreModule):
        return value.id
    text = str(value or "").strip().casefold()
    if not text:
        return DEFAULT_GENRE
    match = re.search(r"<genre_module\s+id=['\"]([^'\"]+)['\"]", text)
    candidate = match.group(1) if match else text
    return candidate if GENRE_ID_RE.fullmatch(candidate) else DEFAULT_GENRE


def runtime_policy_for(value: "GenreModule | str | None") -> GenreRuntimePolicy:
    """Return structural host policy for one selected module."""

    module_id = genre_id_from_context(value)
    if module_id == "education":
        return _EDUCATION_RUNTIME_POLICY
    if module_id == "cinematic-storyboard":
        return _CINEMATIC_STORYBOARD_RUNTIME_POLICY
    return GenreRuntimePolicy(**{**_GENERIC_RUNTIME_POLICY.__dict__, "id": module_id})


@dataclass(frozen=True)
class GenreModuleFile:
    """One direct file in a module folder."""

    path: Path
    relative_path: str
    sha256: str
    size: int
    text: str | None

    @property
    def is_text(self) -> bool:
        return self.text is not None


@dataclass(frozen=True)
class GenreModule:
    """One immutable, hashed module loaded from the project workspace."""

    id: str
    path: Path
    text: str
    sha256: str
    module_sha256: str
    name: str
    description: str
    objective: str
    visual_content_philosophy: str
    general_rules: tuple[str, ...]
    files: tuple[GenreModuleFile, ...]

    @property
    def directory(self) -> Path:
        return self.path.parent

    @property
    def relative_path(self) -> str:
        return f"{MODULE_DIRECTORY_NAME}/{self.id}/{MODULE_FILE_NAME}"

    @property
    def label(self) -> str:
        # The display label is deliberately the YAML value, not a title-cased
        # transformation of the folder ID.
        return self.name

    def prompt_context(self) -> str:
        """Return all module-folder text as provenance-bound run context."""

        rules = "\n".join(
            f"{index}. {rule}" for index, rule in enumerate(self.general_rules, 1)
        )
        file_blocks: list[str] = []
        for item in self.files:
            if item.text is None:
                content = (
                    f"[binary companion file; bytes={item.size}; sha256={item.sha256}; "
                    "attach through the provider's real reference-input path when supported]"
                )
            else:
                content = item.text
            file_blocks.append(
                f"FILE: {item.relative_path}\n"
                f"FILE_SHA256: {item.sha256}\n"
                f"FILE_BYTES: {item.size}\n"
                "FILE_CONTENT:\n"
                f"{content}"
            )
        file_context = "\n\n".join(file_blocks)

        context = (
            f"<genre_module id={self.id!r} name={self.name!r} "
            f"format_version={MODULE_FORMAT_VERSION} sha256={self.sha256!r}>\n"
            "MODULE_METADATA:\n"
            f"DISPLAY_NAME: {self.name}\n"
            f"DESCRIPTION: {self.description}\n"
            f"MODULE_FILE_SHA256: {self.module_sha256}\n"
            f"COMPANION_FILE_COUNT: {len(self.files) - 1}\n"
            "OBJECTIVE:\n"
            f"{self.objective}\n"
            "VISUAL_AND_CONTENT_PHILOSOPHY:\n"
            f"{self.visual_content_philosophy}\n"
            "GENERAL_RULES:\n"
            f"{rules}\n"
            "MODULE_FILES — every direct file in the selected module folder is "
            "authoritative context; apply MODULE.md policy and read companion "
            "reference files verbatim:\n"
            f"{file_context}\n"
            "</genre_module>"
        )
        if len(context) > MAX_MODULE_CONTEXT_CHARS:
            raise GenreModuleError(
                f"Genre module {self.id!r} context is {len(context)} characters; "
                f"the maximum is {MAX_MODULE_CONTEXT_CHARS}. Split or shorten "
                "companion files instead of silently dropping context."
            )
        return context

    def public_dict(self) -> dict[str, object]:
        """Return safe metadata for the browser-facing genre picker."""

        return {
            "id": self.id,
            "label": self.label,
            "name": self.name,
            "description": self.description,
            "objective": self.objective,
            "visualContentPhilosophy": self.visual_content_philosophy,
            "path": self.relative_path,
            "sha256": self.sha256,
            "format_version": MODULE_FORMAT_VERSION,
            "fileCount": len(self.files),
        }


def _module_root(project_root: Path) -> Path:
    root = project_root.resolve()
    modules = (root / MODULE_DIRECTORY_NAME).resolve()
    if modules.parent != root:
        raise GenreModuleError("The genre module directory must stay inside the project root.")
    return modules


def _single_section(sections: dict[str, str], names: tuple[str, ...], *, path: Path) -> str:
    for name in names:
        value = str(sections.get(name) or "").strip()
        if value:
            return value
    raise GenreModuleError(
        f"Genre module {path.parent.name!r} is missing one of the sections: {', '.join(names)}."
    )


def _unquote_yaml_scalar(value: str) -> str:
    scalar = str(value or "").strip()
    if len(scalar) >= 2 and scalar[0] == scalar[-1] and scalar[0] in {"'", '"'}:
        if scalar[0] == '"':
            return scalar[1:-1].replace("\\\\", "\\").replace('\\"', '"')
        return scalar[1:-1].replace("''", "'")
    return scalar


def _parse_frontmatter(text: str, *, path: Path) -> tuple[str, str]:
    lines = text.splitlines()
    if not lines or lines[0].lstrip("\ufeff").strip() != "---":
        raise GenreModuleError(
            f"Genre module {path.parent.name!r} must start with YAML frontmatter."
        )
    closing = next((index for index in range(1, len(lines)) if lines[index].strip() == "---"), None)
    if closing is None:
        raise GenreModuleError(
            f"Genre module {path.parent.name!r} has unterminated YAML frontmatter."
        )

    fields: dict[str, str] = {}
    index = 1
    while index < closing:
        line = lines[index]
        if not line.strip():
            index += 1
            continue
        match = _FRONTMATTER_KEY_RE.match(line)
        if not match:
            raise GenreModuleError(
                f"Genre module {path.parent.name!r} has invalid YAML frontmatter at line {index + 1}."
            )
        key = match.group(1).casefold()
        raw_value = str(match.group(2) or "").strip()
        if raw_value in _BLOCK_SCALARS:
            block: list[str] = []
            index += 1
            while index < closing:
                continuation = lines[index]
                if continuation.strip() and not continuation.startswith((" ", "\t")):
                    break
                block.append(continuation.lstrip())
                index += 1
            if raw_value.startswith(">"):
                value = " ".join(part.strip() for part in block if part.strip()).strip()
            else:
                value = "\n".join(block).strip()
            fields[key] = value
            continue
        fields[key] = _unquote_yaml_scalar(raw_value)
        index += 1

    name = str(fields.get("name") or "").strip()
    description = str(fields.get("description") or "").strip()
    if not name or not description:
        raise GenreModuleError(
            f"Genre module {path.parent.name!r} frontmatter must contain non-empty name and description."
        )
    return name, description


def _read_module_files(directory: Path) -> tuple[GenreModuleFile, ...]:
    resolved_directory = directory.resolve()
    entries = sorted(
        (item for item in directory.iterdir() if item.is_file()),
        key=lambda item: item.name.casefold(),
    )
    if not entries:
        raise GenreModuleError(f"Genre module folder {directory.name!r} is empty.")
    result: list[GenreModuleFile] = []
    for path in entries:
        resolved_path = path.resolve()
        if resolved_path.parent != resolved_directory:
            raise GenreModuleError(
                f"Genre module file {path.name!r} must remain directly inside {directory.name!r}."
            )
        try:
            raw = path.read_bytes()
        except OSError as exc:
            raise GenreModuleError(f"Genre module file {path.name!r} could not be read.") from exc
        try:
            text = raw.decode("utf-8")
        except UnicodeDecodeError:
            text = None
        result.append(
            GenreModuleFile(
                path=resolved_path,
                relative_path=f"{MODULE_DIRECTORY_NAME}/{directory.name}/{path.name}",
                sha256=hashlib.sha256(raw).hexdigest(),
                size=len(raw),
                text=text,
            )
        )
    return tuple(result)


def _bundle_sha256(files: tuple[GenreModuleFile, ...]) -> str:
    manifest = "\n".join(
        f"{item.relative_path}\t{item.sha256}\t{item.size}" for item in files
    )
    return hashlib.sha256(manifest.encode("utf-8")).hexdigest()


def _parse_module(directory: Path, *, expected_id: str | None = None) -> GenreModule:
    module_id = directory.name.casefold()
    if not GENRE_ID_RE.fullmatch(module_id):
        raise GenreModuleError(
            f"Genre module folder name {directory.name!r} is not a safe module ID."
        )
    if expected_id is not None and module_id != expected_id:
        raise GenreModuleError("The requested genre does not match the module folder.")
    module_path = directory / MODULE_FILE_NAME
    if not module_path.is_file():
        raise GenreModuleError(
            f"Genre module folder {directory.name!r} must contain {MODULE_FILE_NAME}."
        )

    files = _read_module_files(directory)
    module_file = next((item for item in files if item.path.name == MODULE_FILE_NAME), None)
    if module_file is None or module_file.text is None:
        raise GenreModuleError(f"Genre module {directory.name!r} has no UTF-8 {MODULE_FILE_NAME}.")
    text = module_file.text
    name, description = _parse_frontmatter(text, path=module_path)

    sections: dict[str, list[str]] = {}
    current: str | None = None
    for line in text.splitlines():
        match = _HEADING_RE.match(line)
        if match:
            current = match.group(1).strip().casefold()
            sections.setdefault(current, [])
        elif current is not None:
            sections[current].append(line)
    section_text = {
        section: "\n".join(lines).strip() for section, lines in sections.items()
    }
    objective = _single_section(
        section_text,
        ("0. what this module is for", "objective"),
        path=module_path,
    )
    philosophy = _single_section(
        section_text,
        ("1. genre grammar (module policy)", "visual and content philosophy"),
        path=module_path,
    )
    parsed_rules: list[str] = []
    for line in philosophy.splitlines():
        marker = re.match(r"^\s*(?:[-*+]\s+|\d+[.)]\s+)(.+?)\s*$", line)
        if marker:
            parsed_rules.append(marker.group(1).strip())
        elif parsed_rules and line.strip():
            parsed_rules[-1] = f"{parsed_rules[-1]} {line.strip()}"
    if not parsed_rules:
        raise GenreModuleError(
            f"Genre module {directory.name!r} must contain bulleted rules in its genre grammar section."
        )

    return GenreModule(
        id=module_id,
        path=module_path.resolve(),
        text=text,
        sha256=_bundle_sha256(files),
        module_sha256=module_file.sha256,
        name=name,
        description=description,
        objective=objective,
        visual_content_philosophy=philosophy,
        general_rules=tuple(parsed_rules),
        files=files,
    )


def list_genre_modules(project_root: Path) -> list[GenreModule]:
    """Discover valid local modules in stable folder-name order."""

    modules = _module_root(project_root)
    if not modules.is_dir():
        raise GenreModuleError("No local genre modules directory exists.")
    legacy_files = sorted(modules.glob("*.md"), key=lambda item: item.name.casefold())
    if legacy_files:
        names = ", ".join(item.name for item in legacy_files)
        raise GenreModuleError(
            f"Legacy root module files are not supported ({names}); move each module into "
            "modules/<module-id>/MODULE.md."
        )
    result: list[GenreModule] = []
    for directory in sorted(
        (item for item in modules.iterdir() if item.is_dir() and not item.name.startswith(".")),
        key=lambda item: item.name.casefold(),
    ):
        result.append(_parse_module(directory))
    if not result:
        raise GenreModuleError("No local genre module folders are installed.")
    return result


def load_genre_module(genre: str | None, project_root: Path) -> GenreModule:
    """Load exactly one selected folder without allowing path traversal."""

    requested = str(genre or DEFAULT_GENRE).strip().casefold()
    if not GENRE_ID_RE.fullmatch(requested):
        raise GenreModuleError("Genre must be a lowercase folder ID such as education.")
    modules = _module_root(project_root)
    directory = (modules / requested).resolve()
    if directory.parent != modules or directory.name != requested:
        raise GenreModuleError("The requested genre module path is unsafe.")
    if not directory.is_dir():
        raise GenreModuleError(f"Genre module folder {requested!r} is not installed.")
    return _parse_module(directory, expected_id=requested)


def module_metadata(module: GenreModule) -> dict[str, object]:
    """Return stable provenance suitable for plans, manifests, and logs."""

    return {
        "id": module.id,
        "name": module.name,
        "description": module.description,
        "path": module.relative_path,
        "sha256": module.sha256,
        "module_sha256": module.module_sha256,
        "format_version": MODULE_FORMAT_VERSION,
        "files": [
            {
                "path": item.relative_path,
                "sha256": item.sha256,
                "bytes": item.size,
            }
            for item in module.files
        ],
    }


def module_ids(modules: Iterable[GenreModule]) -> tuple[str, ...]:
    """Expose deterministic IDs for tests and lightweight callers."""

    return tuple(module.id for module in modules)
