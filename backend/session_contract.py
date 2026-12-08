"""Classify persisted sessions against the current Audio2Video artifact contract.

The database and output directory intentionally keep historical sessions.  A
historical session must not be mistaken for a session produced by the current
planner/render contract, though.  This module is the single read-only check
used by the API to distinguish a verified current session, a current run that
failed before verification, a still-running session, and a genuinely old or
invalid one.
"""

from __future__ import annotations

import hashlib
import math
from typing import Any

from .artifact_store import ArtifactError, ArtifactStore
from .audio_store import AudioStore, VISUAL_REVIEW_CHECK_KEYS
from .planning_service import PLAN_ARTIFACT_FORMAT, PLANNER_CONTRACT_VERSION
from .render_contract import CANVAS
from .openai_integration import GPT_IMAGE_MODEL, RESPONSES_IMAGE_GENERATION_ROUTE
from .source_identity import get_source_identity
from .visual_review_contract import (
    VisualReviewValidationError,
    validate_frame_evidence,
    validate_review_attestation,
)
from .schemas import (
    ClaimExtractionValidationError,
    ImageMapValidationError,
    OutlineValidationError,
    PlanValidationError,
    TranscriptValidationError,
    canonical_transcript,
    validate_claim_extraction,
    validate_image_map,
    validate_outline_preflight,
    validate_outline,
    validate_plan,
)


CURRENT_CONTRACT_STATUS = "current"
FAILED_CURRENT_CONTRACT_STATUS = "failed_current"
PENDING_CONTRACT_STATUS = "pending"
LEGACY_CONTRACT_STATUS = "legacy"
_TERMINAL_STATES = frozenset({"completed", "partial", "failed", "cancelled"})
LEGACY_MESSAGE = "Legacy contract; regenerate this session before using its plan, frames, or video."
PENDING_MESSAGE = "The current contract is still being prepared for this session."
CURRENT_MESSAGE = "Current planner and render contract verified."
FAILED_CURRENT_MESSAGE = "This current-contract run stopped before its required artifacts were verified."


def _review_score(review: dict[str, Any] | None) -> float:
    try:
        value = float((review or {}).get("score") or 0)
        return value if math.isfinite(value) else 0.0
    except (TypeError, ValueError, OverflowError):
        return 0.0


def _status(session: dict[str, Any], *, reasons: list[str], verified: bool,
            review: dict[str, Any] | None = None, release_ready: bool = False,
            video_ready: bool = False,
            image_set_sha256: str | None = None,
            classification: str | None = None) -> dict[str, Any]:
    state = str(session.get("state") or "")
    if verified:
        return {
            "status": CURRENT_CONTRACT_STATUS,
            "is_current": True,
            "label": "Current contract",
            "message": CURRENT_MESSAGE,
            "planner_contract_version": PLANNER_CONTRACT_VERSION,
            "reasons": [],
            "artifact_fresh": True,
            "release_ready": release_ready,
            "video_ready": video_ready,
            "visual_review": {
                "required": session.get("visual_review_required", True),
                "status": (review or {}).get("status") or ("not_started" if session.get("visual_review_required", True) else "not_requested"),
                "score": (review or {}).get("score"),
                "reviewer": (review or {}).get("reviewer"),
                "notes": (review or {}).get("notes"),
                "checks": (review or {}).get("checks") or {},
                "frame_evidence": (review or {}).get("frame_evidence") or [],
                "attestation": (review or {}).get("attestation"),
                "image_map_sha256": (review or {}).get("image_map_sha256"),
                "image_set_sha256": (review or {}).get("image_set_sha256"),
            },
            "image_set_sha256": image_set_sha256,
        }
    # A queued/running session may simply not have reached its durable planning
    # boundary yet. Completed and partial sessions, however, must never show
    # an invalid or old contract as if it were a current output. A manifest's
    # version marker is only a projection and is not freshness evidence.
    historical = state in _TERMINAL_STATES or bool(session.get("finished_at"))
    status = classification or (LEGACY_CONTRACT_STATUS if historical else PENDING_CONTRACT_STATUS)
    if status == FAILED_CURRENT_CONTRACT_STATUS:
        label = "Current run · investigate"
        message = str(session.get("error_message") or FAILED_CURRENT_MESSAGE)
    elif status == LEGACY_CONTRACT_STATUS:
        label = "Legacy contract · regenerate"
        message = LEGACY_MESSAGE
    else:
        label = "Preparing current contract"
        message = PENDING_MESSAGE
    return {
        "status": status,
        "is_current": False,
        "label": label,
        "message": message,
        "planner_contract_version": PLANNER_CONTRACT_VERSION,
        "reasons": reasons[:6],
        "artifact_fresh": False,
        "release_ready": False,
        "video_ready": False,
        "visual_review": {
            "required": session.get("visual_review_required", True),
            "status": (review or {}).get("status") or ("not_started" if session.get("visual_review_required", True) else "not_requested"),
            "score": (review or {}).get("score"),
            "reviewer": (review or {}).get("reviewer"),
            "notes": (review or {}).get("notes"),
            "checks": (review or {}).get("checks") or {},
            "frame_evidence": (review or {}).get("frame_evidence") or [],
            "attestation": (review or {}).get("attestation"),
            "image_map_sha256": (review or {}).get("image_map_sha256"),
            "image_set_sha256": (review or {}).get("image_set_sha256"),
        },
        "image_set_sha256": image_set_sha256,
    }


def _language(session: dict[str, Any], transcript: dict[str, Any]) -> str:
    value = str(session.get("transcription_language") or "").strip().casefold()
    if value in {"hi", "hin", "hindi"}:
        return "hindi"
    if value in {"en", "eng", "english"}:
        return "english"
    raise ValueError("The session has no supported transcript language.")


def image_set_sha256(images: list[dict[str, Any]]) -> str:
    """Fingerprint the exact committed image bytes in numbered order."""

    rows: list[str] = []
    for image in sorted(images, key=lambda value: int(value.get("number") or 0)):
        number = int(image.get("number") or 0)
        path = str(image.get("image_path") or "")
        digest = str(image.get("sha256") or "")
        width = int(image.get("width") or 0)
        height = int(image.get("height") or 0)
        if number <= 0 or not path or len(digest) != 64 or width <= 0 or height <= 0:
            raise ValueError("Cannot fingerprint an incomplete image set.")
        rows.append(f"{number}|{path}|{digest}|{width}x{height}")
    if not rows:
        raise ValueError("Cannot fingerprint an empty image set.")
    return hashlib.sha256("\n".join(rows).encode("utf-8")).hexdigest()


def _validate_manifest_projection(*, manifest: Any, session: dict[str, Any],
                                  session_id: str, plan: dict[str, Any],
                                  transcription: dict[str, Any] | None,
                                  images: list[dict[str, Any]],
                                  compilation: dict[str, Any],
                                  image_set_digest: str | None,
                                  require_images: bool) -> None:
    """Check that the public manifest is a projection of current evidence."""

    if not isinstance(manifest, dict) or str(manifest.get("session_id") or "") != session_id:
        raise ValueError("manifest is missing the current session identity")
    try:
        manifest_attempt = int(manifest.get("attempt") or 0)
        session_attempt = int(session.get("attempt") or 0)
    except (TypeError, ValueError, OverflowError) as exc:
        raise ValueError("manifest has invalid attempt provenance") from exc
    if manifest_attempt != session_attempt or str(manifest.get("state") or "") != str(session.get("state") or ""):
        raise ValueError("manifest state or attempt is stale")
    source = manifest.get("source")
    if not isinstance(source, dict) or str(source.get("path") or "") != str(session.get("source_path") or "") or str(source.get("sha256") or "") != str(session.get("source_sha256") or ""):
        raise ValueError("manifest source provenance is stale")
    if str(manifest.get("genre") or "").strip().casefold() != str(session.get("genre") or "education").strip().casefold():
        raise ValueError("manifest genre provenance is stale")
    plan_value = plan.get("plan") if isinstance(plan.get("plan"), dict) else {}
    if manifest.get("genre_module") != plan_value.get("genre_module"):
        raise ValueError("manifest genre-module provenance is stale")
    manifest_source_identity = manifest.get("source_identity")
    current_source_identity = get_source_identity()
    identity_keys = ("version", "revision", "tree_sha256", "status")
    if (
        not isinstance(manifest_source_identity, dict)
        or any(manifest_source_identity.get(key) != current_source_identity.get(key) for key in identity_keys)
    ):
        raise ValueError("manifest source identity is stale or missing")
    contract = manifest.get("contract")
    if not isinstance(contract, dict):
        raise ValueError("manifest is missing the current contract projection")
    try:
        manifest_version = int(contract.get("planner_contract_version") or 0)
    except (TypeError, ValueError, OverflowError) as exc:
        raise ValueError("manifest has an invalid planner contract version") from exc
    if manifest_version != PLANNER_CONTRACT_VERSION:
        raise ValueError("manifest planner contract version is stale")
    if contract.get("stage2_plan_format") != PLAN_ARTIFACT_FORMAT:
        raise ValueError("manifest plan artifact format is stale or ambiguous")
    if int(contract.get("attempt") or 0) != session_attempt:
        raise ValueError("manifest contract attempt is stale")
    if str(contract.get("plan_sha256") or "") != str(plan.get("artifact_sha256") or ""):
        raise ValueError("manifest plan hash is stale")
    if str(contract.get("image_map_sha256") or "") != str(plan.get("image_map_sha256") or ""):
        raise ValueError("manifest image-map hash is stale")
    if require_images and str(contract.get("image_set_sha256") or "") != str(image_set_digest or ""):
        raise ValueError("manifest image-set fingerprint is stale")
    manifest_plan = manifest.get("plan")
    if not isinstance(manifest_plan, dict) or str(manifest_plan.get("artifact_sha256") or "") != str(plan.get("artifact_sha256") or "") or str(manifest_plan.get("image_map_sha256") or "") != str(plan.get("image_map_sha256") or ""):
        raise ValueError("manifest plan projection is stale")
    if transcription is not None:
        manifest_transcription = manifest.get("transcription")
        if not isinstance(manifest_transcription, dict) or str(manifest_transcription.get("artifact_sha256") or "") != str(transcription.get("artifact_sha256") or ""):
            raise ValueError("manifest transcript projection is stale")
    if require_images:
        manifest_images = manifest.get("images")
        if not isinstance(manifest_images, list) or len(manifest_images) != len(images):
            raise ValueError("manifest image projection is incomplete")
        expected = {int(item.get("number") or 0): item for item in images}
        for item in manifest_images:
            if not isinstance(item, dict):
                raise ValueError("manifest image projection is malformed")
            number = int(item.get("number") or 0)
            row = expected.get(number)
            if row is None or str(item.get("image_path") or "") != str(row.get("image_path") or "") or str(item.get("sha256") or "") != str(row.get("sha256") or "") or str(item.get("status") or "") != "complete":
                raise ValueError("manifest image projection is stale")
    if compilation:
        manifest_compilation = manifest.get("compilation")
        if not isinstance(manifest_compilation, dict) or str(manifest_compilation.get("sha256") or "") != str(compilation.get("sha256") or "") or str(manifest_compilation.get("status") or "") != str(compilation.get("status") or ""):
            raise ValueError("manifest compilation projection is stale")


def inspect_session_contract(*, store: AudioStore, artifacts: ArtifactStore,
                             session_id: str, require_images: bool = False,
                             require_release: bool = False,
                             require_manifest: bool = False) -> dict[str, Any]:
    """Return a truthful current/pending/legacy contract status.

    This function deliberately treats every validation or hash mismatch as a
    non-current session.  It never repairs, deletes, or rewrites persisted
    artifacts; regeneration remains an explicit retry action.
    """

    session = store.get_session(session_id)
    if session is None:
        return {
            "status": LEGACY_CONTRACT_STATUS,
            "is_current": False,
            "label": "Unavailable",
            "message": "The session no longer exists.",
            "planner_contract_version": PLANNER_CONTRACT_VERSION,
            "reasons": ["session_not_found"],
        }

    source_identity = get_source_identity()
    reasons: list[str] = []
    review = store.get_visual_review(session_id)
    plan_row = store.get_plan(session_id)
    if not plan_row or plan_row.get("status") != "complete":
        reasons.append("validated_plan_not_committed")
        current_failure = (
            str(session.get("state") or "") in _TERMINAL_STATES
            and bool(str(session.get("error_code") or "").strip())
        )
        return _status(
            session, reasons=reasons, verified=False, review=review,
            classification=FAILED_CURRENT_CONTRACT_STATUS if current_failure else None,
        )
    try:
        schema_version = int(plan_row.get("schema_version") or 0)
    except (TypeError, ValueError, OverflowError):
        schema_version = 0
    if schema_version != PLANNER_CONTRACT_VERSION:
        reasons.append("planner_contract_version_mismatch")
    if str(plan_row.get("artifact_path") or "") != "plan.md":
        reasons.append("plan_artifact_path_mismatch")
    if str(plan_row.get("image_map_path") or "") != "images.json":
        reasons.append("image_map_artifact_path_mismatch")
    if not plan_row.get("artifact_sha256") or not plan_row.get("image_map_sha256"):
        reasons.append("committed_hash_missing")
    if str(session.get("plan_sha256") or "") != str(plan_row.get("artifact_sha256") or ""):
        reasons.append("session_plan_hash_mismatch")
    if str(session.get("image_map_sha256") or "") != str(plan_row.get("image_map_sha256") or ""):
        reasons.append("session_image_map_hash_mismatch")
    if reasons:
        legacy_reasons = {
            "planner_contract_version_mismatch",
            "plan_artifact_path_mismatch",
            "image_map_artifact_path_mismatch",
        }
        classification = (
            LEGACY_CONTRACT_STATUS if legacy_reasons.intersection(reasons)
            else FAILED_CURRENT_CONTRACT_STATUS
            if str(session.get("state") or "") in _TERMINAL_STATES
            else None
        )
        return _status(
            session, reasons=reasons, verified=False, review=review,
            classification=classification,
        )

    try:
        source_path = str(session.get("source_path") or "")
        source_sha256 = str(session.get("source_sha256") or "")
        if not source_path or not source_sha256:
            raise ValueError("source audio provenance is missing")
        artifacts.verify(session_id, source_path, source_sha256)
        probe = artifacts.read_json(session_id, "audio-probe.json")
        transcription_row = store.get_transcription(session_id)
        duration = float((transcription_row or {}).get("duration_seconds") or probe.get("duration_seconds") or 0.0)
        if duration <= 0:
            raise ValueError("audio duration is missing")

        if not transcription_row or transcription_row.get("status") != "complete":
            raise ValueError("transcription is not committed")
        transcript_path = str(transcription_row.get("artifact_path") or "transcript.json")
        transcript_hash = str(transcription_row.get("artifact_sha256") or "")
        if not transcript_hash:
            raise ValueError("transcript hash is missing")
        artifacts.verify(session_id, transcript_path, transcript_hash)
        transcript_raw = artifacts.read_json(session_id, transcript_path)
        transcript = canonical_transcript(transcript_raw, duration_seconds=duration)
        expected_language = _language(session, transcript)
        raw_language = str(transcript_raw.get("language") or "").strip().casefold()
        transcript_language = {"hi": "hindi", "hindi": "hindi", "en": "english", "english": "english"}.get(raw_language)
        if transcript_language != expected_language:
            raise ValueError("the committed transcript language does not match the selected session language")
        segment_ids = [
            int(item["id"]) for item in transcript.get("segments", [])
            if isinstance(item, dict) and isinstance(item.get("id"), int)
        ]

        if session.get("transcript_sha256") and str(session["transcript_sha256"]) != transcript_hash:
            raise ValueError("session and transcription hashes disagree")
        if str(plan_row.get("transcript_sha256") or "") != transcript_hash:
            raise ValueError("plan was not created from the committed transcript")
        selected_genre = str(session.get("genre") or "education").strip().casefold()
        if not selected_genre:
            raise ValueError("the session has no selected genre")

        preflight_raw = artifacts.read_json(session_id, "outline-preflight.json")
        validate_outline_preflight(
            preflight_raw, duration_seconds=duration, expected_language=expected_language,
            expected_transcript_sha256=transcript_hash, genre=selected_genre,
            transcript_segments=transcript.get("segments") or [],
        )
        outline_raw = artifacts.read_json(session_id, "outline.json")
        outline = validate_outline(
            outline_raw, duration_seconds=duration, segment_ids=segment_ids,
            expected_language=expected_language,
            expected_transcript_sha256=transcript_hash, genre=selected_genre,
            enforce_pacing=True,
            transcript_segments=transcript.get("segments") or [],
        )
        outline_nodes = {
            node["id"]: node
            for section in outline["sections"]
            for node in section["nodes"]
        }
        claim_artifact = artifacts.verify(session_id, "claim-extraction.json")
        claim_artifact_sha256 = str(claim_artifact["sha256"])
        claim_raw = artifacts.read_json(session_id, "claim-extraction.json")
        quarantined_node_ids = {
            str(value) for value in (claim_raw.get("quarantined_node_ids") or [])
            if str(value)
        }
        for item in claim_raw.get("quarantined_nodes") or []:
            if isinstance(item, dict) and item.get("outline_node_id"):
                quarantined_node_ids.add(str(item["outline_node_id"]))
        claims = validate_claim_extraction(
            claim_raw, outline_nodes=outline_nodes,
            segment_ids=segment_ids, expected_language=expected_language,
            expected_transcript_sha256=transcript_hash,
            transcript_segments=transcript.get("segments"),
            excluded_node_ids=quarantined_node_ids,
        )
        claim_map = {
            item["outline_node_id"]: list(item["statements"])
            for item in claims["claims"]
        }

        artifacts.verify(session_id, "plan.md", str(plan_row["artifact_sha256"]))
        plan_document = validate_plan(
            artifacts.read_json(session_id, "plan.md"), duration_seconds=duration,
            segment_ids=segment_ids, expected_language=expected_language,
            outline_nodes=outline_nodes, claim_map=claim_map,
            excluded_node_ids=quarantined_node_ids, genre=selected_genre,
            enforce_pacing=True,
            transcript_segments=transcript.get("segments") or [],
        )
        if plan_row.get("plan") != plan_document:
            raise ValueError("SQLite plan and plan.md disagree")
        if str(plan_document.get("session_id") or "") != session_id:
            raise ValueError("plan.md is not bound to this session")
        try:
            plan_attempt = int(plan_document.get("attempt") or 0)
            session_attempt = int(session.get("attempt") or 0)
        except (TypeError, ValueError, OverflowError) as exc:
            raise ValueError("plan.md has invalid attempt provenance") from exc
        if plan_attempt != session_attempt or str(plan_document.get("request_key") or "") != str(plan_row.get("request_key") or ""):
            raise ValueError("plan.md is bound to a different planning attempt")
        if str(plan_document.get("transcript_sha256") or "") != transcript_hash:
            raise ValueError("plan.md is not bound to the committed transcript")
        if str(plan_document.get("claim_extraction_sha256") or "") != claim_artifact_sha256:
            raise ValueError("plan is not bound to the committed claim extraction")

        artifacts.verify(session_id, "images.json", str(plan_row["image_map_sha256"]))
        image_map = artifacts.read_json(session_id, "images.json")
        validate_image_map(
            image_map, session_id=session_id, duration_seconds=duration,
            require_image_hashes=require_images, enforce_pacing=True,
            transcript_segments=transcript.get("segments") or [],
        )
        if str(image_map.get("genre") or "").strip().casefold() != selected_genre:
            raise ValueError("images.json genre does not match the selected session genre")
        if str(plan_document.get("genre") or "").strip().casefold() != selected_genre:
            raise ValueError("plan.md genre does not match the selected session genre")
        if str(image_map.get("request_key") or "") != str(plan_row.get("request_key") or ""):
            raise ValueError("images.json is bound to a different planning attempt")
        try:
            map_attempt = int(image_map.get("attempt") or 0)
        except (TypeError, ValueError, OverflowError) as exc:
            raise ValueError("images.json has invalid attempt provenance") from exc
        if map_attempt != int(session.get("attempt") or 0):
            raise ValueError("images.json is bound to a different session attempt")
        if str(image_map.get("plan_sha256") or "") != str(plan_row.get("artifact_sha256") or ""):
            raise ValueError("images.json is not bound to the committed plan.md bytes")
        if str(image_map.get("claim_extraction_sha256") or "") != claim_artifact_sha256:
            raise ValueError("images.json is not bound to the committed claim extraction")
        if set(str(item) for item in (image_map.get("excluded_node_ids") or [])) != quarantined_node_ids:
            raise ValueError("images.json quarantine projection is stale")
        if set(str(item) for item in (plan_document.get("excluded_node_ids") or [])) != quarantined_node_ids:
            raise ValueError("plan.md quarantine projection is stale")
        slides = list(image_map.get("slides") or [])
        plan_slides = list(plan_document.get("slides") or [])
        if len(slides) != len(plan_slides):
            raise ValueError("images.json slide count does not match plan.md")
        plan_by_number = {int(item["number"]): item for item in plan_slides}
        for slide in slides:
            number = int(slide["number"])
            plan_slide = plan_by_number.get(number)
            if plan_slide is None or str(slide.get("outline_node_id") or "") != str(plan_slide.get("outline_node_id") or ""):
                raise ValueError(f"images.json slide {number} is not bound to its plan slide")
            if list(slide.get("source_segment_ids") or []) != list(plan_slide.get("source_segment_ids") or []):
                raise ValueError(f"images.json slide {number} source IDs do not match plan.md")
        image_set_digest: str | None = None
        rows: dict[int, dict[str, Any]] = {}
        if require_images:
            rows = {int(item["number"]): item for item in store.list_images(session_id)}
            if set(rows) != {int(item["number"]) for item in slides}:
                raise ValueError("image rows do not match images.json")
            for slide in slides:
                number = int(slide["number"])
                row = rows[number]
                if row.get("status") != "complete" or not row.get("sha256"):
                    raise ValueError(f"image {number} is not complete")
                if str(row.get("image_path") or "") != str(slide.get("image") or ""):
                    raise ValueError(f"image {number} path does not match images.json")
                if str(row.get("sha256") or "") != str(slide.get("image_sha256") or ""):
                    raise ValueError(f"image {number} bytes do not match images.json")
                if str(row.get("provider_model") or "") != GPT_IMAGE_MODEL:
                    raise ValueError(f"image {number} has no current provider model provenance")
                if str(row.get("provider_route") or "") != RESPONSES_IMAGE_GENERATION_ROUTE:
                    raise ValueError(f"image {number} has no current provider route provenance")
                if int(row.get("width") or 0) != int(CANVAS["width"]) or int(row.get("height") or 0) != int(CANVAS["height"]):
                    raise ValueError(f"image {number} dimensions do not match the current canvas")
                artifacts.verify(session_id, str(row["image_path"]), str(row["sha256"]))
            image_set_digest = image_set_sha256([rows[int(slide["number"])] for slide in slides])
    except (ArtifactError, ClaimExtractionValidationError, ImageMapValidationError,
            OutlineValidationError, PlanValidationError, TranscriptValidationError,
            TypeError, ValueError, KeyError, AttributeError, OverflowError) as exc:
        reasons.append(f"artifact_contract_invalid:{type(exc).__name__}")
        return _status(
            session, reasons=reasons, verified=False, review=review,
            classification=(
                LEGACY_CONTRACT_STATUS
                if "planner_contract_version_mismatch" in reasons
                else FAILED_CURRENT_CONTRACT_STATUS
                if str(session.get("state") or "") in _TERMINAL_STATES
                else None
            ),
        )

    compilation = store.get_compilation(session_id) or {}
    current_image_set_sha256 = image_set_digest if require_images else None
    frame_evidence_matches = False
    if require_images and review:
        try:
            validate_frame_evidence(
                review.get("frame_evidence"),
                list(rows.values()),
                require_all_true=review.get("status") == "passed",
            )
            validate_review_attestation(review.get("attestation"))
            frame_evidence_matches = True
        except (VisualReviewValidationError, TypeError, ValueError, KeyError, OverflowError):
            frame_evidence_matches = False
    review_matches = bool(
        review and review.get("status") == "passed"
        and review.get("image_map_sha256") == plan_row.get("image_map_sha256")
        and review.get("image_set_sha256") == current_image_set_sha256
        and set((review.get("checks") or {})) == set(VISUAL_REVIEW_CHECK_KEYS)
        and all(value is True for value in (review.get("checks") or {}).values())
        and frame_evidence_matches
        and _review_score(review) > 80
    )
    review_satisfied = not session.get("visual_review_required", True) or review_matches
    video_ready = bool(
        require_images and review_satisfied and compilation.get("status") == "complete"
        and compilation.get("image_map_sha256") == plan_row.get("image_map_sha256")
        and compilation.get("sha256")
        and str(session.get("video_sha256") or "") == str(compilation.get("sha256") or "")
    )
    if require_release and video_ready:
        try:
            artifacts.verify(session_id, str(compilation.get("output_path") or "video.mp4"), str(compilation.get("sha256") or ""))
        except (ArtifactError, TypeError, ValueError):
            video_ready = False
    release_ready = video_ready and source_identity.get("release_eligible") is True
    result = _status(
        session, reasons=[], verified=True, review=review,
        release_ready=release_ready, image_set_sha256=current_image_set_sha256,
        video_ready=video_ready,
    )
    result["source_identity"] = source_identity
    if not review_satisfied:
        result["reasons"] = ["visual_review_required"]
    if require_release and not release_ready:
        result["reasons"].append("visual_review_or_compilation_not_release_ready")
    if require_manifest:
        try:
            manifest = artifacts.read_json(session_id, "manifest.json")
            _validate_manifest_projection(
                manifest=manifest, session=session, session_id=session_id,
                plan=plan_row, transcription=transcription_row,
                images=([rows[int(slide["number"])] for slide in slides] if require_images else store.list_images(session_id)),
                compilation=compilation, image_set_digest=current_image_set_sha256,
                require_images=require_images,
            )
        except (ArtifactError, TypeError, ValueError, KeyError, AttributeError, OverflowError) as exc:
            result = _status(
                session, reasons=[f"manifest_projection_invalid:{type(exc).__name__}"],
                verified=False, review=review,
                classification=FAILED_CURRENT_CONTRACT_STATUS,
            )
            result["source_identity"] = source_identity
    # Release readiness is intentionally separate from contract freshness.
    # A completed run can have a fully verified current plan, image set, and
    # video while the working tree is dirty (or while the explicit release
    # gate is still pending).  That must remain a current contract with a
    # clear release blocker; relabeling it as failed_current makes a healthy
    # run look like a pipeline failure and collapses the current/legacy
    # distinction in the dashboard.
    if require_release and not release_ready:
        reasons = list(result.get("reasons") or [])
        if "release_not_ready" not in reasons:
            reasons.insert(0, "release_not_ready")
        if "visual_review_or_compilation_not_release_ready" not in reasons:
            reasons.append("visual_review_or_compilation_not_release_ready")
        if source_identity.get("release_eligible") is not True:
            reasons.append("source_revision_not_clean_or_unavailable")
        result["reasons"] = reasons[:6]
    return result


def artifact_requires_current_contract(relative_name: str) -> bool:
    """Whether an artifact must be explicitly current before API serving."""

    normalized = str(relative_name or "").replace("\\", "/").strip("/")
    return normalized in {
        "outline-preflight.json", "outline.json", "outline.md",
        "claim-extraction.json", "plan.md", "images.json", "manifest.json", "video.mp4",
        "analysis_context.json",
    } or normalized.startswith("images/")
