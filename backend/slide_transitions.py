"""Session-owned slide transition policy and FFmpeg render graph."""

from __future__ import annotations

from typing import Any


TRANSITIONS: tuple[dict[str, str], ...] = (
    {"id": "dissolve", "label": "Dissolve", "description": "A quiet overlap between two slides.", "ffmpeg": "fade"},
    {"id": "dark_dip", "label": "Dark dip", "description": "The scene briefly darkens between slides.", "ffmpeg": "custom"},
    {"id": "feathered_reveal", "label": "Feathered reveal", "description": "A soft left-to-right reveal.", "ffmpeg": "smoothleft"},
    {"id": "camera_push", "label": "Camera push", "description": "A gentle forward move into the next slide.", "ffmpeg": "zoomin"},
    {"id": "focus_shift", "label": "Focus shift", "description": "A brief blur and refocus between slides.", "ffmpeg": "hblur"},
)
EDUCATION_TRANSITION = "dark_dip"
DEFAULT_TRANSITION = "dissolve"
TRANSITION_BY_ID = {item["id"]: item for item in TRANSITIONS}
FPS = 30
TRANSITION_SECONDS = 0.5


def resolve_transition(genre: str, requested: str | None = None) -> str:
    """Education is locked; every other installed module uses a chosen style."""
    value = str(requested or "").strip()
    if genre == "education":
        if value and value != EDUCATION_TRANSITION:
            raise ValueError("Educational videos use dark dip between slides.")
        return EDUCATION_TRANSITION
    if not value:
        return DEFAULT_TRANSITION
    if value not in TRANSITION_BY_ID:
        raise ValueError(f"Unknown slide transition: {value}.")
    return value


def ffmpeg_transition_graph(slides: list[dict[str, Any]], style: str) -> tuple[list[float], str, str]:
    """Return image-input durations, a constant-frame-rate xfade graph, and its output pad."""
    if style not in TRANSITION_BY_ID:
        raise ValueError(f"Unknown slide transition: {style}.")
    if len(slides) < 2:
        raise ValueError("A transition requires at least two slides.")
    lengths = [float(slide["end_seconds"]) - float(slide["start_seconds"]) for slide in slides]
    if any(length <= 0 for length in lengths):
        raise ValueError("Every slide must have a positive duration.")
    # Keep the effect centered on each original audio-aligned slide boundary.
    window = min(TRANSITION_SECONDS, min(lengths) / 2.0)
    half = window / 2.0
    input_durations = [length + (half if index in {0, len(slides) - 1} else window)
                       for index, length in enumerate(lengths)]
    # The custom exposure expression must operate on RGB planes. Applying it
    # to YUV chroma would shift neutral 128 toward zero and tint the dip green.
    pixel_format = "gbrp" if style == "dark_dip" else "yuv420p"
    filters = [f"[{index}:v]fps={FPS},format={pixel_format},setsar=1[v{index}]"
               for index in range(len(slides))]
    elapsed = 0.0
    for index, length in enumerate(lengths[:-1], 1):
        elapsed += length
        previous = f"v0" if index == 1 else f"x{index - 1}"
        # Match the approved standalone preview: blend throughout the dip and
        # lower exposure by 72% at its midpoint, never fade to solid black.
        effect = ("transition=custom:expr=(A*(1-P)+B*P)*(1-0.72*sin(PI*P))"
                  if style == "dark_dip" else f"transition={TRANSITION_BY_ID[style]['ffmpeg']}")
        filters.append(
            f"[{previous}][v{index}]xfade={effect}:"
            f"duration={window:.6f}:offset={elapsed - half:.6f}[x{index}]"
        )
    return input_durations, ";".join(filters), f"[x{len(slides) - 1}]"
