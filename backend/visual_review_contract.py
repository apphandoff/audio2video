"""Validation for the human Stage 3 image-by-image release decision."""

from __future__ import annotations

import re
from typing import Any, Iterable


VISUAL_REVIEW_CHECK_KEYS = frozenset({
    "language_and_copy",
    "template_layout",
    "concept_visuals",
    "annotations_and_safe_area",
    "readability_and_watermark",
})

_SHA256_RE = re.compile(r"^[0-9a-f]{64}$")
MAX_FRAME_REVIEW_NOTE_LENGTH = 1200
MAX_REVIEW_ATTESTATION_LENGTH = 500


class VisualReviewValidationError(ValueError):
    """Raised when a visual review cannot be bound to the current image set."""


def validate_review_attestation(value: Any) -> str:
    """Require an explicit, human-readable release attestation."""

    attestation = str(value or "").strip()
    if not 24 <= len(attestation) <= MAX_REVIEW_ATTESTATION_LENGTH:
        raise VisualReviewValidationError(
            "A visual review requires an explicit reviewer attestation "
            f"between 24 and {MAX_REVIEW_ATTESTATION_LENGTH} characters."
        )
    return attestation


def _expected_digest(image: dict[str, Any]) -> str:
    return str(image.get("sha256") or image.get("image_sha256") or "").strip().lower()


def validate_frame_evidence(
    raw: Any,
    images: Iterable[dict[str, Any]] | None = None,
    *,
    require_all_true: bool = False,
) -> list[dict[str, Any]]:
    """Validate an exact, ordered evidence row for every committed frame.

    When ``images`` is supplied, frame numbers and SHA-256 digests must match
    the current database rows exactly.  Without it, the function still checks
    the row shape and uniqueness; the store uses that mode before the current
    image rows are available to its caller.
    """

    if not isinstance(raw, list):
        raise VisualReviewValidationError("Frame evidence must be a JSON array.")

    expected_images = sorted(
        [item for item in (images or []) if isinstance(item, dict)],
        key=lambda item: int(item.get("number") or 0),
    )
    expected_by_number = {
        int(item.get("number") or 0): item
        for item in expected_images
        if int(item.get("number") or 0) > 0
    }
    if images is not None and len(raw) != len(expected_by_number):
        raise VisualReviewValidationError("Frame evidence must contain exactly one row for every committed image.")

    normalized: list[dict[str, Any]] = []
    seen_numbers: set[int] = set()
    for index, item in enumerate(raw):
        if not isinstance(item, dict):
            raise VisualReviewValidationError(f"Frame evidence row {index + 1} is not an object.")
        try:
            number = int(item.get("number"))
        except (TypeError, ValueError, OverflowError) as exc:
            raise VisualReviewValidationError(f"Frame evidence row {index + 1} has no valid frame number.") from exc
        if number <= 0 or number in seen_numbers:
            raise VisualReviewValidationError("Frame evidence frame numbers must be positive and unique.")
        seen_numbers.add(number)

        digest = str(item.get("image_sha256") or "").strip().lower()
        if not _SHA256_RE.fullmatch(digest):
            raise VisualReviewValidationError(f"Frame {number} does not include a lowercase SHA-256 image hash.")
        expected = expected_by_number.get(number)
        if images is not None and expected is None:
            raise VisualReviewValidationError(f"Frame evidence references non-current frame {number}.")
        if expected is not None and digest != _expected_digest(expected):
            raise VisualReviewValidationError(f"Frame {number} evidence is bound to stale image bytes.")

        raw_checks = item.get("checks")
        if not isinstance(raw_checks, dict) or set(raw_checks) != set(VISUAL_REVIEW_CHECK_KEYS):
            raise VisualReviewValidationError(f"Frame {number} must include every visual-review check.")
        if not all(type(value) is bool for value in raw_checks.values()):
            raise VisualReviewValidationError(f"Frame {number} has a non-boolean visual-review check.")
        checks = {key: bool(raw_checks[key]) for key in sorted(VISUAL_REVIEW_CHECK_KEYS)}
        if require_all_true and not all(checks.values()):
            raise VisualReviewValidationError(f"Frame {number} has an unchecked release requirement.")

        notes = str(item.get("notes") or "").strip()
        if not notes or len(notes) > MAX_FRAME_REVIEW_NOTE_LENGTH:
            raise VisualReviewValidationError(
                f"Frame {number} needs a non-empty visual note of at most {MAX_FRAME_REVIEW_NOTE_LENGTH} characters."
            )
        normalized.append({
            "number": number,
            "image_sha256": digest,
            "checks": checks,
            "notes": notes,
        })

    normalized.sort(key=lambda item: int(item["number"]))
    if images is not None:
        expected_numbers = set(expected_by_number)
        if {int(item["number"]) for item in normalized} != expected_numbers:
            raise VisualReviewValidationError("Frame evidence does not cover the current image set exactly.")
    return normalized
