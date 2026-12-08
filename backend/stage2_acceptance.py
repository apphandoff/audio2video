"""Standing Stage 2 acceptance gate.

This module measures the artifact that is about to reach image generation. It
does not infer quality from intended code paths: it counts the committed
prompt bytes, checks the actual session-context reference, and reports the
palette and pacing present in the deck.
"""

from __future__ import annotations

import math
from collections import Counter
from typing import Any, Iterable

from .genre_modules import pacing_policy_for, runtime_policy_for
from .render_contract import CAMERA_TREATMENTS, RENDER_CONTEXT_REFERENCE
from .schemas import (
    PACING_ROUNDING_TOLERANCE_SECONDS,
    _frame_has_short_spoken_span_and_silent_tail,
    _quantity_contract_issues,
)


ACCEPTANCE_GATE_VERSION = 2
DEFAULT_PROMPT_CHAR_LIMIT = 7000


def _round(value: float) -> float:
    return round(float(value), 2)


def _prompt_metrics(prompts: Iterable[Any]) -> dict[str, Any]:
    lengths = [len(str(prompt or "")) for prompt in prompts]
    if not lengths:
        return {
            "slide_count": 0,
            "average_chars": 0.0,
            "max_chars": 0,
            "min_chars": 0,
            "lengths": [],
        }
    return {
        "slide_count": len(lengths),
        "average_chars": _round(sum(lengths) / len(lengths)),
        "max_chars": max(lengths),
        "min_chars": min(lengths),
        "lengths": lengths,
    }


def _baseline_metrics(baseline_prompts: Iterable[Any] | None) -> dict[str, Any] | None:
    if baseline_prompts is None:
        return None
    return _prompt_metrics(baseline_prompts)


def _duration_flags(
    slides: list[dict[str, Any]], *, minimum: float, maximum: float,
    allow_final_tail: bool = False,
    transcript_segments: Iterable[dict[str, Any]] | None = None,
) -> list[dict[str, Any]]:
    flags: list[dict[str, Any]] = []
    for index, slide in enumerate(slides):
        try:
            seconds = float(slide.get("end_seconds")) - float(slide.get("start_seconds"))
        except (TypeError, ValueError, OverflowError):
            seconds = math.nan
        too_short = (
            index < len(slides) - 1 or not allow_final_tail
        ) and seconds < minimum - PACING_ROUNDING_TOLERANCE_SECONDS
        too_long = seconds > maximum + PACING_ROUNDING_TOLERANCE_SECONDS
        if (
            too_long
            and transcript_segments is not None
            and math.isfinite(seconds)
            and _frame_has_short_spoken_span_and_silent_tail(
                float(slide["start_seconds"]),
                float(slide["end_seconds"]),
                maximum_seconds=maximum,
                transcript_segments=transcript_segments,
            )
        ):
            too_long = False
        if not math.isfinite(seconds) or too_short or too_long:
            flags.append({
                "number": slide.get("number"),
                "seconds": _round(seconds) if math.isfinite(seconds) else None,
            })
    return flags


def stage2_acceptance_report(
    image_map: dict[str, Any], *,
    genre_module_context: str | None = None,
    baseline_prompts: Iterable[Any] | None = None,
    minimum_static_seconds: float = 10.0,
    maximum_static_seconds: float = 45.0,
    max_prompt_chars: int = DEFAULT_PROMPT_CHAR_LIMIT,
    require_render_context: bool = True,
    transcript_segments: Iterable[dict[str, Any]] | None = None,
) -> dict[str, Any]:
    """Return a blocking/pass report for one compiled Stage 2 image map."""
    slides = [item for item in (image_map.get("slides") or []) if isinstance(item, dict)]
    prompts = [item.get("image_prompt") for item in slides]
    prompt_lengths = _prompt_metrics(prompts)
    baseline = _baseline_metrics(baseline_prompts)
    reduction_percent = None
    if baseline and baseline.get("average_chars"):
        reduction_percent = _round(
            (1.0 - prompt_lengths["average_chars"] / float(baseline["average_chars"])) * 100.0
        )
    module = str(
        genre_module_context
        if genre_module_context is not None
        else image_map.get("genre_module_context") or ""
    ).strip()
    duplicated_slides = [
        item.get("number")
        for item in slides
        if module and module in str(item.get("image_prompt") or "")
    ]
    palettes = Counter(
        str((item.get("palette") or {}).get("id") or "unknown")
        for item in slides
    )
    selected_genre = str(image_map.get("genre") or "education").strip().casefold()
    runtime_policy = runtime_policy_for(selected_genre)
    palette_count = len(slides)
    dominant_limit = max(1, math.ceil(palette_count / 3)) if palette_count else 0
    # The education contract has named palette IDs and a balance cap. Other
    # modules may deliberately use content-derived color, so a repeated
    # runtime label must not be mistaken for repeated visual hue.
    palette_check_enabled = selected_genre == "education" and palette_count >= 6
    total_duration = float(image_map.get("audio_duration_seconds") or 0.0)
    pacing_policy = pacing_policy_for(selected_genre, total_duration)
    # Older standalone acceptance fixtures do not carry a production request
    # binding and retain the former report-only 10–45s compatibility check.
    # Real planning requests carry request_key/transcript provenance and use
    # the same host cadence as the outline/plan/image-map validators.
    production_pacing = bool(image_map.get("request_key") or image_map.get("transcript_sha256"))
    pacing_enabled = pacing_policy.enabled if production_pacing else (
        runtime_policy.enforces_static_pacing and total_duration >= 30.0
    )
    pacing_minimum = (
        float(pacing_policy.minimum_seconds or 0.0)
        if production_pacing and pacing_policy.enabled
        else minimum_static_seconds
    )
    pacing_maximum = (
        float(pacing_policy.maximum_seconds or maximum_static_seconds)
        if production_pacing and pacing_policy.enabled
        else maximum_static_seconds
    )
    duration_flags = (
        _duration_flags(
            slides,
            minimum=pacing_minimum,
            maximum=pacing_maximum,
            allow_final_tail=True,
            transcript_segments=transcript_segments,
        )
        if pacing_enabled else []
    )
    quantity_issues_by_slide: list[dict[str, Any]] = []
    quantity_kinds = Counter()
    quantity_devices = Counter()
    for slide in slides:
        if str(slide.get("template") or "") not in {"full_scene", "hero"}:
            continue
        annotations = slide.get("diegetic_annotations")
        if not isinstance(annotations, list):
            annotations = []
        for annotation in annotations:
            if isinstance(annotation, dict):
                kind = str(annotation.get("quantity_kind") or "")
                device = str(annotation.get("device") or "")
                if kind:
                    quantity_kinds[kind] += 1
                if device:
                    quantity_devices[device] += 1
        issues = _quantity_contract_issues(slide, [item for item in annotations if isinstance(item, dict)])
        if issues:
            quantity_issues_by_slide.append({
                "number": slide.get("number"),
                "issues": [issue.as_dict() for issue in issues],
            })
    full_scene_slides = [slide for slide in slides if str(slide.get("template") or "") == "full_scene"]
    camera_ids = Counter(str(slide.get("camera_treatment") or "unknown") for slide in slides)
    camera_history_issues: list[dict[str, Any]] = []
    prior_camera_ids: list[str] = []
    for slide in slides:
        actual_history = slide.get("camera_history")
        if "camera_treatment" in slide or "camera_history" in slide:
            if actual_history != prior_camera_ids:
                camera_history_issues.append({
                    "number": slide.get("number"),
                    "expected": list(prior_camera_ids),
                    "actual": actual_history,
                })
            prior_camera_ids.append(str(slide.get("camera_treatment") or "unknown"))
    render_context = image_map.get("render_context")
    render_context_ok = (
        isinstance(render_context, dict)
        and str(render_context.get("path") or "").strip() == RENDER_CONTEXT_REFERENCE
        and isinstance(render_context.get("sha256"), str)
        and len(str(render_context.get("sha256"))) == 64
    )
    slide_context_refs = sorted({
        str(item.get("render_context_ref") or "")
        for item in slides
    })
    issues: list[dict[str, Any]] = []
    if not slides:
        issues.append({"code": "no_slides", "message": "Stage 2 produced no slides."})
    if not prompts or any(not str(prompt or "").strip() for prompt in prompts):
        issues.append({"code": "empty_prompt", "message": "Every slide must have a compiled image prompt."})
    if prompt_lengths["max_chars"] > int(max_prompt_chars):
        issues.append({
            "code": "prompt_too_long",
            "message": f"A slide prompt exceeds the {int(max_prompt_chars)} character standing limit.",
            "max_chars": prompt_lengths["max_chars"],
        })
    if duplicated_slides:
        issues.append({
            "code": "genre_module_duplicated",
            "message": "The session genre module is duplicated verbatim inside slide prompts.",
            "slides": duplicated_slides,
        })
    if palette_check_enabled and palette_count and max(palettes.values(), default=0) > dominant_limit:
        issues.append({
            "code": "palette_dominance",
            "message": "One palette exceeds the one-third deck cap.",
            "limit": dominant_limit,
            "counts": dict(palettes),
        })
    if duration_flags:
        issues.append({
            "code": "duration_outliers",
            "message": f"Frame spans must follow the selected host cadence ({pacing_minimum:g}–{pacing_maximum:g}s for non-final frames).",
            "flags": duration_flags,
        })
    if quantity_issues_by_slide:
        issues.append({
            "code": "quantity_device_contract",
            "message": "Every source quantity must use the device family required by its quantity kind.",
            "slides": quantity_issues_by_slide,
        })
    if require_render_context and camera_history_issues:
        issues.append({
            "code": "camera_history_mismatch",
            "message": "Camera treatment history must be persisted in slide order.",
            "slides": camera_history_issues,
        })
    if selected_genre != "education":
        education_cameras = {str(item["id"]) for item in CAMERA_TREATMENTS}
        leaked_cameras = [
            {"number": slide.get("number"), "camera_treatment": slide.get("camera_treatment")}
            for slide in slides
            if str(slide.get("camera_treatment") or "") in education_cameras
        ]
        if leaked_cameras:
            issues.append({
                "code": "education_camera_leaked",
                "message": f"Non-education genre '{selected_genre}' must not inherit education camera treatments.",
                "slides": leaked_cameras[:12],
            })
    if require_render_context and not render_context_ok:
        issues.append({
            "code": "render_context_missing",
            "message": "The image map is not bound to the hashed session render context.",
        })
    if render_context_ok and slide_context_refs != [RENDER_CONTEXT_REFERENCE]:
        issues.append({
            "code": "slide_context_reference_mismatch",
            "message": "Every slide must reference the same session render context.",
            "references": slide_context_refs,
        })
    if baseline and reduction_percent is not None and reduction_percent < 25.0:
        issues.append({
            "code": "prompt_compression_insufficient",
            "message": "The compiled prompt average did not shrink by at least 25% from the recorded baseline.",
            "reduction_percent": reduction_percent,
        })
    return {
        "version": ACCEPTANCE_GATE_VERSION,
        "status": "fail" if issues else "pass",
        "prompt_lengths": {
            **prompt_lengths,
            "before": baseline,
            "reduction_percent": reduction_percent,
            "standing_max_chars": int(max_prompt_chars),
        },
        "genre_module": {
            "chars": len(module),
            "duplicated_verbatim_per_slide": len(duplicated_slides),
            "duplicated_slides": duplicated_slides,
        },
        "palette_distribution": {
            "enabled": palette_check_enabled,
            "counts": dict(sorted(palettes.items())),
            "palette_count": len(palettes),
            "dominant_limit": dominant_limit,
            "max_count": max(palettes.values(), default=0),
            "max_share": _round(max(palettes.values(), default=0) / palette_count) if palette_count else 0.0,
        },
        "duration_policy": {
            "enabled": pacing_enabled,
            "reason": (
                "deck has enough runtime for a static-image pacing check"
                if pacing_enabled
                else "selected genre does not enforce the education static-image pacing check"
                if not runtime_policy.enforces_static_pacing
                else "short fixture; static-image pacing check is not applicable"
            ),
            "minimum_static_seconds": pacing_minimum,
            "maximum_static_seconds": pacing_maximum,
            "target_seconds": pacing_policy.target_seconds if production_pacing else None,
            "duration_band": pacing_policy.duration_band if production_pacing else "legacy-compatibility",
            "outlier_count": len(duration_flags),
            "outliers": duration_flags,
        },
        "quantity_device_policy": {
            "enabled": bool(full_scene_slides),
            "kinds": dict(sorted(quantity_kinds.items())),
            "devices": dict(sorted(quantity_devices.items())),
            "issue_count": len(quantity_issues_by_slide),
            "issues": quantity_issues_by_slide,
        },
        "camera_policy": {
            "enabled": bool(any("camera_treatment" in slide for slide in slides)),
            "counts": dict(sorted(camera_ids.items())),
            "unique_treatments": len(camera_ids),
            "full_scene_treatments": [
                {"number": slide.get("number"), "treatment": slide.get("camera_treatment"), "angle": slide.get("camera_angle"), "distance": slide.get("camera_distance"), "direction": slide.get("camera_direction"), "framing": slide.get("camera_framing")}
                for slide in full_scene_slides
            ],
            "history_issue_count": len(camera_history_issues),
            "history_issues": camera_history_issues,
        },
        "render_context": {
            "required": bool(require_render_context),
            "path": render_context.get("path") if isinstance(render_context, dict) else None,
            "sha256_present": bool(isinstance(render_context, dict) and render_context.get("sha256")),
            "slide_references": slide_context_refs,
        },
        "blocking_issues": issues,
    }


def assert_stage2_acceptance(report: dict[str, Any]) -> None:
    """Raise a normal validation error at the image-generation boundary."""
    if str(report.get("status") or "fail") != "pass":
        from .schemas import PlanValidationError, ValidationIssue

        issues = tuple(
            ValidationIssue(None, "stage2_acceptance", str(item.get("code") or "gate_failed"), item)
            for item in (report.get("blocking_issues") or [])
        )
        raise PlanValidationError(
            "Stage 2 acceptance gate blocked image generation.", issues=issues,
        )
