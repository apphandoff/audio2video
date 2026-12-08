"""Validation and projections for transcript, plan, and compiler contracts."""

from __future__ import annotations

import math
import json
import re
import unicodedata
from bisect import bisect_left, bisect_right
from dataclasses import dataclass
from typing import Any, Iterable

from .cinematic_storyboard import CINEMATIC_LOCK_MANIFEST_PATH, cinematic_manifest_reference_matches
from .genre_modules import (
    DEFAULT_GENRE,
    GENRE_ID_RE,
    MAX_MODULE_CONTEXT_CHARS,
    pacing_policy_for,
    runtime_policy_for,
)
from .render_contract import (
    CANVAS,
    CONSTRUCTION_TYPES,
    FIXED_VISUAL_LANGUAGE,
    IMAGE_GENERATION_SIZE,
    RENDER_CONTEXT_REFERENCE,
    TEMPLATE_IDS,
    TEMPLATE_CAMERA_INSTRUCTIONS,
    classify_full_scene_construction,
    negative_prompt_for_template,
    quality_for_template,
    select_camera_treatment,
    select_concept_palette,
    split_teach_visual_direction,
    template_for_slide,
    visual_language_for_genre,
    visual_type_for_template,
)

TIMELINE_TOLERANCE_SECONDS = 0.08
MAX_SLIDES = 200
MAX_LEAF_SECONDS = 75.0
MIN_STATIC_IMAGE_SECONDS = 10.0
MAX_STATIC_IMAGE_SECONDS = 45.0
# Whisper/provider boundaries can land a frame a few tenths of a second below
# the nominal floor after a repair. Treat that as timestamp rounding jitter,
# but keep genuinely short static frames blocked.
PACING_ROUNDING_TOLERANCE_SECONDS = 0.25
# A very short clip cannot meaningfully satisfy a 10-second static-frame
# heuristic. Keep small fixtures and short recordings valid; the planning
# gate applies to a real deck with enough runtime for pacing to matter.
MIN_DURATION_FOR_STATIC_PACING = 30.0
MIN_PLANNER_POINTS = 2
MAX_PLANNER_POINTS = 4
KEY_POINT_MAX_CHARS = 240
FIXED_PROMPT_MARKERS = (
    "LAYOUT", "ILLUSTRATION SUBJECT", "TEXT SCOPE", "SLIDE FACTS",
    "CONCEPT PALETTE", "METAPHOR DECISION", "DIEGETIC ANNOTATIONS",
    "QUANTITY-KIND DEVICE LOCK", "CAMERA TREATMENT", "AVOID",
)
QUESTION_LIKE_RE = re.compile(
    # English relative/indirect clauses such as ``when the machine stopped``
    # and ``where no path exists`` are declarative source facts, not questions.
    # For English, detect an unpunctuated question only at the beginning; the
    # Hindi branch below intentionally retains its stricter mid-sentence guard.
    r"(?:[?؟]|^\s*(?:why|what|how|when|where|who|which|whose|whom|kyun|kyon|kya|kaise|kab|kahan|kahaan|kaun)\b|"
    r"(?:^|\s)(?:क्यों|क्या|कैसे|कब|कहाँ|कहां|कौन|किसे|किस|किसका)(?=[\s?।,!]|$))",
    re.IGNORECASE,
)
INTERROGATIVE_ICON_RE = re.compile(
    r"(?:[?؟]|question\s*mark|interrogat|प्रश्नचिह्न|प्रश्न)", re.IGNORECASE,
)
OVERABSOLUTE_CLAIM_RE = re.compile(
    r"(?:पूरी\s+तरह\s+नष्ट|सर्वथा\s+नष्ट|नष्ट\s+कर|कोई\s+(?:भी\s+)?चीज़\s+नहीं|कुछ\s+भी\s+नहीं|जम\s+जाए(?:गा|गी|ंगे)|पूरे\s+ग्रह(?:\s+के)?\s+जीवन\s*[-‑–—]?\s*चक्र\s+को|हमेशा|कभी\s+नहीं|सब\s+कुछ|completely\s+destroy|entirely\s+destroy|destroy(?:s|ed|ing)?|nothing|everything|freeze(?:s|d|ing)?|entire\s+planet|always|never)",
    re.IGNORECASE,
)
HERO_ANNOTATION_CUE_RE = re.compile(
    r"(?:\b\d+(?:[.,]\d+)?\b|किलोमीटर|ऊंचाई|ऊँचाई|परत|तापमान|सीमा|जलते|उड़ान|चक्र|height|layer|temperature|boundary|process|range)",
    re.IGNORECASE,
)
GAS_CUE_RE = re.compile(
    r"(?:गैस|गैसीय|वायुमंडल|नाइट्रोजन|ऑक्सीजन|ओज़ोन|कार्बन\s+डाइऑक्साइड|gas|gaseous|atmosphere|nitrogen|oxygen|ozone|carbon\s+dioxide)",
    re.IGNORECASE,
)
GAS_LITERAL_METAPHOR_RE = re.compile(
    r"(?:द्रव|तरल|गिलास|पेय|फल|ठोस|liquid|glass|drink|fruit|solid)", re.IGNORECASE,
)
SOURCE_ANALOGY_RE = re.compile(
    r"(?:\banalog(?:y|ies|ical)?\b|\bmetaphor(?:ical)?\b|\bcompare(?:d|s|ing)?\b|\blike\b|\bas\s+if\b|"
    r"(?:जैसे|मानो|रूपक|उपमा|तुलना|तुलनात्मक|के समान|उदाहरण))",
    re.IGNORECASE,
)
UNREAL_VISUAL_CUE_RE = re.compile(
    r"(?:invented\s+energy\s+beam|energy\s+beam|light\s+beam|laser\s+beam|"
    r"glowing\s+portal|energy\s+portal|portal|light\s+pillar|energy\s+pillar|"
    r"sci[- ]?fi|science[- ]fiction|fantasy|surreal|magical|unidentifiable|"
    r"impossible\s+(?:pose|object|perspective)|rocket\s+trail|vertical\s+launch|"
    r"ऊर्जा\s+किरण|प्रकाश\s+स्तंभ|ऊर्जा\s+स्तंभ|पोर्टल|विज्ञान[- ]?कथा|"
    r"काल्पनिक|अवास्तविक|असंभव\s+(?:मुद्रा|वस्तु|दृश्य)|रॉकेट\s+की\s+लकीर|"
    r"ऊर्ध्वाधर\s+प्रक्षेपण)",
    re.IGNORECASE,
)
SPLIT_COMPANION_CUE_RE = re.compile(
    r"(?:large\s+(?:right[- ]side|companion|full[- ]bleed|full[- ]page)\s+"
    r"(?:illustration|scene|image)|right[- ]side\s+(?:illustration|scene|image)|"
    r"बड़ा\s+(?:सहायक|दायां|दाहिना)\s+(?:चित्र|दृश्य)|पूर्ण[- ]?पृष्ठ\s+(?:दृश्य|चित्र))",
    re.IGNORECASE,
)
SPLIT_SCENIC_COMPANION_CUE_RE = re.compile(
    r"(?:\b(?:life[- ]size|full[- ]height|scenic|tabletop|mountain|park|room|house|garden|"
    r"tree|person|human|man|woman|bottle|glass|container|canister)\b|"
    r"(?:जीवन[- ]?आकार|पूर्ण[- ]?कद|पर्वत|पहाड़|पार्क|कमरा|घर|बगीचा|"
    r"पेड़|वृक्ष|व्यक्ति|मनुष्य|मानव|बोतल|गिलास|पात्र|नमूना[- ]?पात्र|कैनिस्टर|"
    r"मानव\s+उड़ान|उड़ान[- ]?पथ))",
    re.IGNORECASE,
)
_NUMBER_WORD = (
    r"(?:शून्य|एक|दो|तीन|चार|पाँच|पांच|छः|छह|सात|आठ|नौ|दस|ग्यारह|बारह|तेरह|"
    r"चौदह|पंद्रह|सोलह|सत्रह|अठारह|उन्नीस|बीस|इक्कीस|बाईस|तेईस|चौबीस|पच्चीस|"
    r"छब्बीस|सत्ताईस|अट्ठाईस|अट्ठाइस|उनतीस|तीस|इकतीस|बत्तीस|तैंतीस|चौंतीस|"
    r"पैंतीस|छत्तीस|सैंतीस|अड़तीस|उनतालीस|चालीस|इकतालीस|बयालीस|तैंतालीस|"
    r"चवालीस|चौवालीस|पैंतालीस|छियालीस|सैंतालीस|अड़तालीस|उनचास|पचास|इक्यावन|"
    r"बावन|तिरपन|चौवन|पचपन|छप्पन|सत्तावन|अट्ठावन|उनसठ|साठ|इकसठ|बासठ|"
    r"तिरसठ|चौंसठ|पैंसठ|छियासठ|सड़सठ|अड़सठ|उनहत्तर|सत्तर|इकहत्तर|बहत्तर|"
    r"तिहत्तर|चौहत्तर|पचहत्तर|छिहत्तर|सतहत्तर|अठहत्तर|उन्नासी|अस्सी|इक्यासी|"
    r"बयासी|तिरासी|चौरासी|पचासी|छियासी|सतासी|अट्ठासी|नवासी|नब्बे|इक्यानबे|"
    r"बानबे|तिरानबे|चौरानबे|पचानबे|छियानबे|सत्तानबे|अट्ठानबे|निन्यानबे|"
    r"सत्तर|"
    r"अस्सी|नब्बे|सौ|हजार|लाख|करोड़|साढ़े|साड़े|डेढ़|ढाई|छे|माइनस|minus|negative|zero|one|two|three|four|five|six|seven|eight|nine|"
    r"ten|eleven|twelve|thirteen|fourteen|fifteen|sixteen|seventeen|eighteen|"
    r"nineteen|twenty|thirty|forty|fifty|sixty|seventy|eighty|ninety|hundred|thousand)"
)
_MEASUREMENT_UNIT = (
    r"(?:किलोमीटर(?:ों)?|किमी|मीटर(?:ों)?|प्रतिशत|डिग्री|सेकंड|सेकेण्ड|मिनट|घंट(?:ा|े|ों)?|घण्ट(?:ा|े|ों)?|"
    r"दिन|वर्ष|साल|परतें?|स्तर|चरण|सेल्सियस|"
    r"kilometers?|kilometres?|km|meters?|metres?|percent|degrees?|seconds?|minutes?|hours?|days?|years?|layers?|levels?|°\s*[CFK]|°|%)"
)
MEASUREMENT_VALUE_RE = re.compile(
    rf"(?<!\w)(?:(?:[-+]?[0-9०-९]+(?:[.,][0-9०-९]+)?)|(?:{_NUMBER_WORD})(?:\s+(?:{_NUMBER_WORD})){{0,2}})\s*{_MEASUREMENT_UNIT}(?!\w)",
    re.IGNORECASE,
)
LATIN_RE = re.compile(r"[A-Za-z]")
DEVANAGARI_RE = re.compile(r"[\u0900-\u097f]")
SHA256_RE = re.compile(r"^[0-9a-f]{64}$")
_HINDI_VISIBLE_TECHNICAL_REPLACEMENTS = (
    (r"\bUV\b", "पराबैंगनी"),
    (r"\bGI\b", "जीआई"),
    (r"\bGPS\b", "जीपीएस"),
    (r"\bMPPSC\b", "एमपीपीएससी"),
    (r"\bMPSI\b", "एमपीएसआई"),
    (r"\bMPGK\b", "एमपीजीके"),
    (r"\bMPPE\b", "एमपीपीई"),
    (r"\bMCQs?\b", "एमसीक्यू"),
)

# Hindi visible copy remains Devanagari-first. Scientific notation is the
# small, explicit exception for diegetic labels/details: a measurement token
# or a chemical/technical symbol is data, not Roman/Hinglish prose. The
# caller still applies the normal strict language gate to headings, claims,
# descriptions, and bullets.
_TECHNICAL_ANNOTATION_LATIN_TOKENS = {
    "c", "f", "k", "co", "o", "n", "h", "uv", "ir", "x", "xray", "x-ray",
    "dna", "rna", "ph", "so", "no", "nh", "km", "m", "cm", "mm", "s", "ms", "min", "h", "hr", "hrs",
    "day", "days", "year", "years", "layer", "layers", "level", "levels", "percent",
}
_TECHNICAL_SUBSCRIPT_RE = re.compile(r"[₀₁₂₃₄₅₆₇₈₉]")
_TECHNICAL_LATIN_TOKEN_RE = re.compile(r"[A-Za-z]+(?:[-'][A-Za-z]+)?")

# This is the shared Type 1 scaffold, not slide-specific creative guidance.
# Keeping the invariant in one block prevents a future prompt edit from
# quietly restoring the old illustration gutter or flattening the copy
# hierarchy on only some split_teach frames.
SPLIT_TEACH_LAYOUT_SCAFFOLD = (
    "SPLIT_TEACH SCAFFOLD (fixed for every Type 1 frame):\n"
    "ONE CONTINUOUS SCENE: use one left-aligned copy stack in this exact order: heading, then one description sentence, then the factual bullet list. All copy shares one same-scene scrim or natural shadow; never use a separate card, panel, or detached caption surface.\n"
    "TEXT-FIRST COMPOSITION — COPY STACK ORDER: text leads in the same continuous scene; use one left-aligned copy stack in this exact order: heading, then one description sentence, then the factual bullet list.\n"
    "EMPTY ICON COLUMN / NO PER-BULLET ICONS: the entire per-bullet illustration/icon column is absent. Do not reserve an icon gutter. Every bullet starts at exactly the copy stack text edge. Put no picture, object, globe, molecule, image, or decorative mark before, beside, or after an individual bullet. A single small plain typographic bullet glyph is the only allowed bullet marker; it is not an illustration.\n"
    "THREE-TIER TYPE HIERARCHY — SPLIT TEACH TYPE SCALE LOCK: exactly three type levels exist: (1) heading 64-72px, bold, with the established gold-and-white split treatment; (2) description 22-26px, plain regular weight, one sentence; (3) bullet body 30-36px, regular off-white, with exactly one matching keyword in that line bold and warm gold. The heading must be at least 1.8x the bullet-body size. The description must be visibly smaller than both the heading and the bullet keyword. Do not add a subtitle, eyebrow, caption, footer, label, or fourth text tier.\n"
    "HEADING LOCK: render the exact supplied heading as the largest text in the frame. Keep the bold gold-and-white split treatment; do not let bullets approach the heading's visual weight.\n"
    "DESCRIPTION LOCK: render exactly one supplied plain-weight sentence directly beneath the heading, smaller than the bullet keyword, as the only bridge between heading and bullets. Do not omit it, merge it into a bullet, or create a second description.\n"
    "SMALL BULLET MARKERS / ONE BOLD GOLD KEYWORD PER BULLET / BULLET LOCK: render every exact supplied factual line below the description. Use one small typographic bullet glyph per line, exactly one matching bold-gold keyword per line, and regular off-white weight for the remaining words. Keep all bullet lines in one left-aligned text column with no accompanying image.\n"
    "SEQUENCE CHAIN BELOW BULLETS / SEQUENCE LEFT EDGE LOCK: if and only if kind=sequence, render the supplied small text-and-arrow chain directly below the final factual bullet. Its first label begins at exactly the copy stack's left edge; use the bullet-body text tier; make it the final content in the text region, with nothing below it. Do not add icons, object illustrations, nodes, captions, or extra labels to the chain. If kind=none, render no chain and no text-panel illustration.\n"
    "TYPE 1 COMPOSITION LOCK: keep the copy stack readable inside one continuous full-bleed scene. The scene may provide relevant texture and light around it, but it may not create a second visual column for bullets or any unrelated filler."
)

PROMPT_REQUIREMENTS = {
    "split_teach": (
        ("bold_keyword", "ONE BOLD GOLD KEYWORD PER BULLET"),
        ("bullet_markers", "SMALL BULLET MARKERS"),
        ("no_bullet_icons", "NO PER-BULLET ICONS"),
        ("type_hierarchy", "THREE-TIER TYPE HIERARCHY"),
        ("sequence_chain", "SEQUENCE CHAIN BELOW BULLETS"),
        ("copy_stack", "COPY STACK ORDER"),
        ("empty_icon_column", "EMPTY ICON COLUMN"),
        ("type_scale_lock", "SPLIT TEACH TYPE SCALE LOCK"),
        ("sequence_left_edge", "SEQUENCE LEFT EDGE LOCK"),
        ("background_texture", "BACKGROUND TEXTURE LAYER"),
        ("continuous_scene", "ONE CONTINUOUS SCENE"),
        ("text_first", "TEXT-FIRST COMPOSITION"),
        ("camera", "LITERAL CAMERA POSITION"),
        ("camera_treatment", "CAMERA TREATMENT"),
    ),
    "full_scene": (
        ("construction_classification", "MANDATORY CONSTRUCTION CLASSIFICATION"),
        ("build_order", "COMPOSITION BUILD ORDER — SKELETON FIRST"),
        ("deck_memory", "DECK CONSTRUCTION MEMORY"),
        ("metaphor", "METAPHOR DECISION"),
        ("diegetic_annotations", "DIEGETIC ANNOTATIONS"),
        ("bullet_markers", "SMALL BULLET MARKERS"),
        ("empty_region", "EMPTY-REGION TEXT BOX"),
        ("continuous_scene", "ONE CONTINUOUS SCENE"),
        ("camera", "LITERAL CAMERA POSITION"),
        ("camera_treatment", "CAMERA TREATMENT"),
    ),
    "hero": (
        ("metaphor", "METAPHOR DECISION"),
        ("diegetic_annotations", "DIEGETIC ANNOTATIONS"),
        ("hero_structure", "HERO STRUCTURE"),
        ("camera", "LITERAL CAMERA POSITION"),
        ("camera_treatment", "CAMERA TREATMENT"),
    ),
}


@dataclass(frozen=True)
class ValidationIssue:
    """A machine-readable validator failure that a repair call can target."""

    node_id: str | None
    field: str
    rule: str
    offending_text: Any
    path: str | None = None
    claim_index: int | None = None
    attempt: int | None = None

    def as_dict(self) -> dict[str, Any]:
        result = {
            "node_id": self.node_id,
            "field": self.field,
            "rule": self.rule,
            "offending_text": self.offending_text,
        }
        if self.path is not None:
            result["path"] = self.path
        if self.claim_index is not None:
            result["claim_index"] = self.claim_index
        if self.attempt is not None:
            result["attempt"] = self.attempt
        return result


class SchemaValidationError(ValueError):
    code = "schema_invalid"

    def __init__(self, message: str, *, issues: Iterable[ValidationIssue] | None = None):
        super().__init__(message)
        self.issues = tuple(issues) if issues is not None else (
            ValidationIssue(node_id=None, field="document", rule=message, offending_text=None),
        )


class TranscriptValidationError(SchemaValidationError):
    code = "transcript_invalid"


class PlanValidationError(SchemaValidationError):
    code = "plan_invalid"


class OutlineValidationError(SchemaValidationError):
    code = "outline_invalid"


class ImageMapValidationError(SchemaValidationError):
    code = "image_map_invalid"


class ClaimExtractionValidationError(SchemaValidationError):
    code = "claim_extraction_invalid"


def _text(value: Any, field: str, *, required: bool = True, minimum: int | None = None, maximum: int = 2000) -> str:
    if not isinstance(value, str):
        if required:
            raise SchemaValidationError(
                f"{field} must be text.",
                issues=(ValidationIssue(None, field, "must be a string", value),),
            )
        return ""
    result = value.strip()
    if required and not result:
        raise SchemaValidationError(
            f"{field} is required.",
            issues=(ValidationIssue(None, field, "must contain at least one non-whitespace character", value),),
        )
    if minimum is not None and len(result) < minimum:
        raise SchemaValidationError(
            f"{field} must be at least {minimum} characters.",
            issues=(ValidationIssue(None, field, f"minimum length is {minimum} characters", value),),
        )
    if len(result) > maximum:
        raise SchemaValidationError(
            f"{field} is too long.",
            issues=(ValidationIssue(None, field, f"maximum length is {maximum} characters", value),),
        )
    return result


def _finite(value: Any, field: str) -> float:
    try:
        number = float(value)
    except (TypeError, ValueError, OverflowError) as exc:
        raise SchemaValidationError(
            f"{field} must be a finite number.",
            issues=(ValidationIssue(None, field, "must be a finite number", value),),
        ) from exc
    if not math.isfinite(number):
        raise SchemaValidationError(
            f"{field} must be a finite number.",
            issues=(ValidationIssue(None, field, "must be a finite number", value),),
        )
    return number


def _transcript_provenance(raw: dict[str, Any], *, expected: str | None, field: str) -> str | None:
    """Require planning artifacts to identify the transcript they consumed."""

    value = raw.get("transcript_sha256")
    if value is None:
        if expected:
            raise SchemaValidationError(
                f"{field} must identify the committed transcript before it can be reused.",
                issues=(ValidationIssue(None, "transcript_sha256", "must match the committed transcript hash", value),),
            )
        return None
    if not isinstance(value, str) or not SHA256_RE.fullmatch(value):
        raise SchemaValidationError(
            f"{field} transcript_sha256 must be a lowercase SHA-256 digest.",
            issues=(ValidationIssue(None, "transcript_sha256", "must be a 64-character lowercase SHA-256 digest", value),),
        )
    if expected and value != expected:
        raise SchemaValidationError(
            f"{field} was produced from a different transcript and is stale.",
            issues=(ValidationIssue(None, "transcript_sha256", "must match the committed transcript hash", value),),
        )
    return value


def canonical_transcript(raw: dict[str, Any], *, duration_seconds: float) -> dict[str, Any]:
    if not isinstance(raw, dict) or raw.get("version") != 1:
        raise TranscriptValidationError("Transcript version 1 is required.")
    language = _text(raw.get("language") or "und", "language", maximum=32)
    duration = _finite(raw.get("duration_seconds", duration_seconds), "duration_seconds")
    if duration <= 0:
        duration = duration_seconds
    segments_raw = raw.get("segments")
    if not isinstance(segments_raw, list):
        raise TranscriptValidationError("Transcript segments must be a list.")
    segments: list[dict[str, Any]] = []
    previous_end = 0.0
    for expected_id, item in enumerate(segments_raw):
        if not isinstance(item, dict):
            raise TranscriptValidationError("Transcript segment must be an object.")
        try:
            segment_id = int(item.get("id", expected_id))
        except (TypeError, ValueError, OverflowError) as exc:
            raise TranscriptValidationError("Transcript segment IDs must be integers.") from exc
        start = _finite(item.get("start_seconds"), "segment start")
        end = _finite(item.get("end_seconds"), "segment end")
        if segment_id != expected_id or start < 0 or end <= start or end > duration_seconds + TIMELINE_TOLERANCE_SECONDS:
            raise TranscriptValidationError("Transcript segment timestamps are not ordered or within the audio duration.")
        if start + TIMELINE_TOLERANCE_SECONDS < previous_end:
            raise TranscriptValidationError("Transcript segments overlap.")
        words: list[dict[str, Any]] = []
        for word in item.get("words") or []:
            if not isinstance(word, dict):
                continue
            word_text = _text(word.get("word") or "", "word", required=False, maximum=300)
            if not word_text:
                continue
            word_start = _finite(word.get("start"), "word start")
            word_end = _finite(word.get("end"), "word end")
            if word_start < start - TIMELINE_TOLERANCE_SECONDS or word_end < word_start or word_end > end + TIMELINE_TOLERANCE_SECONDS:
                continue
            words.append({"word": word_text, "start": max(start, word_start), "end": min(end, word_end)})
        segment = {"id": segment_id, "start_seconds": max(0.0, start), "end_seconds": min(duration_seconds, end), "text": _text(item.get("text"), "segment text", maximum=10000), "words": words}
        if item.get("timing_granularity") == "segment":
            if words:
                raise TranscriptValidationError("Segment-timed transcription cannot contain word timestamps.")
            segment["timing_granularity"] = "segment"
            if isinstance(item.get("timing_provenance"), dict):
                segment["timing_provenance"] = dict(item["timing_provenance"])
        segments.append(segment)
        previous_end = end
    result = {"version": 1, "language": language, "duration_seconds": round(duration_seconds, 6), "segments": segments}
    if raw.get("timing_granularity") == "segment":
        if any(segment.get("timing_granularity") != "segment" for segment in segments):
            raise TranscriptValidationError("Segment timing provenance is missing from a transcript segment.")
        result["timing_granularity"] = "segment"
    return result


def _plan_language(value: Any, field: str = "transcript_language") -> str:
    language = _text(value, field, maximum=32).lower()
    aliases = {"hi": "hindi", "en": "english"}
    language = aliases.get(language, language)
    if language not in {"hindi", "english"}:
        raise SchemaValidationError(
            f"{field} must be hindi or english.",
            issues=(ValidationIssue(None, field, "must be hindi or english; Hinglish is not supported", value),),
        )
    return language


def _plan_genre(value: Any, field: str = "genre") -> str:
    genre = _text(value or DEFAULT_GENRE, field, maximum=80).casefold()
    if not GENRE_ID_RE.fullmatch(genre):
        raise SchemaValidationError(
            f"{field} must be a safe lowercase genre ID.",
            issues=(ValidationIssue(None, field, "must match the local genre-module ID format", value),),
        )
    return genre


def _normalise_genre_module_metadata(value: Any, *, genre: str, field: str = "genre_module") -> dict[str, Any]:
    if not isinstance(value, dict):
        raise SchemaValidationError(
            f"{field} must be an object.",
            issues=(ValidationIssue(None, field, "must carry the selected module provenance", value),),
        )
    module_id = _plan_genre(value.get("id"), f"{field}.id")
    if module_id != genre:
        raise SchemaValidationError(f"{field}.id does not match the selected genre.")
    path = _text(value.get("path"), f"{field}.path", maximum=240).replace("\\", "/")
    if path != f"modules/{genre}/MODULE.md" or ".." in path.split("/"):
        raise SchemaValidationError(
            f"{field}.path must point to modules/{genre}/MODULE.md."
        )
    digest = value.get("sha256")
    if not isinstance(digest, str) or not SHA256_RE.fullmatch(digest):
        raise SchemaValidationError(f"{field}.sha256 must be a lowercase SHA-256 digest.")
    try:
        format_version = int(value.get("format_version"))
    except (TypeError, ValueError, OverflowError) as exc:
        raise SchemaValidationError(f"{field}.format_version must be an integer.") from exc
    if format_version < 1:
        raise SchemaValidationError(f"{field}.format_version must be positive.")
    name = _text(value.get("name"), f"{field}.name", maximum=240)
    description = _text(value.get("description"), f"{field}.description", maximum=4000)
    module_digest = value.get("module_sha256")
    if not isinstance(module_digest, str) or not SHA256_RE.fullmatch(module_digest):
        raise SchemaValidationError(f"{field}.module_sha256 must be a lowercase SHA-256 digest.")
    raw_files = value.get("files")
    if not isinstance(raw_files, list) or not raw_files:
        raise SchemaValidationError(f"{field}.files must contain the selected module file manifest.")
    files: list[dict[str, Any]] = []
    expected_prefix = f"modules/{genre}/"
    seen_paths: set[str] = set()
    for index, raw_file in enumerate(raw_files):
        file_field = f"{field}.files[{index}]"
        if not isinstance(raw_file, dict):
            raise SchemaValidationError(f"{file_field} must be an object.")
        file_path = _text(raw_file.get("path"), f"{file_field}.path", maximum=320).replace("\\", "/")
        if (
            not file_path.startswith(expected_prefix)
            or ".." in file_path.split("/")
            or file_path in seen_paths
        ):
            raise SchemaValidationError(f"{file_field}.path must stay inside the selected module folder.")
        file_digest = raw_file.get("sha256")
        if not isinstance(file_digest, str) or not SHA256_RE.fullmatch(file_digest):
            raise SchemaValidationError(f"{file_field}.sha256 must be a lowercase SHA-256 digest.")
        try:
            file_bytes = int(raw_file.get("bytes"))
        except (TypeError, ValueError, OverflowError) as exc:
            raise SchemaValidationError(f"{file_field}.bytes must be a non-negative integer.") from exc
        if file_bytes < 0:
            raise SchemaValidationError(f"{file_field}.bytes must be a non-negative integer.")
        seen_paths.add(file_path)
        files.append({"path": file_path, "sha256": file_digest, "bytes": file_bytes})
    return {
        "id": module_id,
        "name": name,
        "description": description,
        "path": path,
        "sha256": digest,
        "module_sha256": module_digest,
        "format_version": format_version,
        "files": files,
    }


def _is_question_like(value: str) -> bool:
    text = str(value or "").strip()
    # Leading adverbial clauses are declarative when their clauses use normal
    # subject/verb order. Punctuation can also delimit an aside, so inspect
    # every clause instead of requiring one comma or hiding a later question.
    # Explicit question punctuation always remains authoritative.
    if not re.search(r"[?؟]", text):
        adverbial = re.match(r"^(?:when|where)\s+(.+)$", text, re.IGNORECASE)
        if adverbial:
            clauses = [part.strip() for part in re.split(
                r"[,;:—–]|\s+-\s+", adverbial.group(1)
            ) if part.strip()]
            question_start = (
                r"^(?:(?:and|but|then|so)\s+)*"
                r"(?:do|does|did|am|is|are|was|were|has|have|had|can|could|"
                r"will|would|should|must|may|might|why|what|how|when|where|"
                r"who|which|whose|whom)\b"
            )
            if len(clauses) >= 2 and not any(
                re.match(question_start, clause, re.IGNORECASE)
                for clause in clauses
            ):
                text = " ".join(clauses[1:])
    # In an education claim, ``क्या ... क्यों और कैसे पर`` can be the
    # subject of a factual contrast (for example, an exam moving from what
    # to why/how), not an unanswered question. The transcript/provider uses
    # several equivalent contrast shapes, so remove only those complete
    # constructions before applying the normal question detector. Do not
    # broadly remove every ``क्या``: a real unanswered question must still
    # fail validation.
    text = re.sub(
        r"(?:केवल\s+)?क्या(?:\s+से)?\s+(?:(?:हटकर|आगे(?:\s+बढ़कर)?|तक\s+सीमित\s+न\s+रहकर)\s+क्यों\s+और\s+कैसे(?:\s+पर)?|नहीं\s*,?\s*बल्कि\s+क्यों\s+और\s+कैसे(?:\s+पर)?|पर\s+नहीं\s*,?\s*बल्कि\s+क्यों\s+और\s+कैसे(?:\s+पर)?)",
        " ",
        text,
        flags=re.IGNORECASE,
    )
    # Providers also compress the same contrast into a single declarative
    # clause, without spelling out the destination: ``क्या तक सीमित नहीं
    # रहा`` or ``क्या से आगे बढ़ गया``. These are noun-like contrast terms,
    # not unanswered questions. Keep the exception structural and bounded so
    # an actual ``क्या ...?`` or an unpunctuated interrogative still reaches
    # the strict detector below.
    text = re.sub(
        r"(?:केवल\s+|सिर्फ\s+|अब\s+केवल\s+|अब\s+सिर्फ\s+)?क्या\s+(?:(?:से\s+(?:हटकर|आगे\s+(?:बढ़कर|बढ़\s+(?:गया|गई|गए)(?:\s+(?:है|हैं))?)))|(?:तक\s+सीमित\s+(?:नहीं\s+रहा(?:\s+(?:है|हैं))?|न\s+रहकर)))",
        " ",
        text,
        flags=re.IGNORECASE,
    )
    # Another declarative form keeps the same contrast as ``क्या पर
    # आधारित नहीं रह गया है``.  It describes a changing exam pattern; it is
    # not asking what the pattern is based on.  Keep this exception bounded
    # to the completed negative-progressive construction so a direct
    # ``क्या पर आधारित है?`` remains a real question.
    text = re.sub(
        r"(?:केवल\s+|सिर्फ\s+|अब\s+केवल\s+|अब\s+सिर्फ\s+)?क्या\s+पर\s+आधारित\s+नहीं\s+रह(?:\s+(?:गया|गई|गए))?(?:\s+(?:है|हैं))?",
        " ",
        text,
        flags=re.IGNORECASE,
    )
    # The same contrast can use ``क्या पर केंद्रित नहीं रहा`` or the
    # conjunctive ``क्या पर केंद्रित न रहकर ...``.  These are completed
    # declarative predicates, not direct questions; keep the exception
    # limited to those negative-progressive forms.
    text = re.sub(
        r"(?:केवल\s+|सिर्फ\s+|अब\s+केवल\s+|अब\s+सिर्फ\s+)?क्या\s+पर\s+केंद्रित\s+(?:नहीं\s+रहा(?:\s+(?:है|हैं))?|न\s+रहकर)",
        " ",
        text,
        flags=re.IGNORECASE,
    )
    # ``क्यों और कैसे पर ध्यान/जोर/केंद्रित`` is the named subject of an
    # exam-analysis contrast. Only remove it when the postposition and a
    # declarative predicate make that noun-like use explicit; a direct
    # question with a question mark remains rejected.
    text = re.sub(
        r"क्यों\s+और\s+कैसे\s+पर(?:\s+भी)?(?=\s+(?:ध्यान|जोर|केंद्रित|आ|निर्भर)\b)",
        " ",
        text,
        flags=re.IGNORECASE,
    )
    # A declarative sentence can contain an indirect interrogative as its
    # object (for example, ``विश्लेषण बताता है कि कौन...``). Treat only these
    # explicit reporting constructions as factual; a direct ``कौन...`` or
    # ``कैसे...`` question must still fail the contract.
    text = re.sub(
        r"(?:^|\s)(?:बताता|बताती|बताते|दिखाता|दिखाती|दिखाते|समझाता|समझाती|समझाते|"
        r"पता\s+चलता|पहचानता|पहचानती|पहचानते|मदद\s+करता|मदद\s+करती|मदद\s+करते|"
        r"सहायता\s+करता|सहायता\s+करती|सहायता\s+करते)(?=\s)[^?।!?]{0,100}?\sकि"
        r"(?:\s+[^\s?।!?]+){0,8}\s+"
        r"(?:क्या|कैसे|क्यों|कौन|किसे|किस|किसका)(?=\s|$)",
        " ",
        text,
        flags=re.IGNORECASE,
    )
    # Modal reporting uses a bare verb plus ``सकता/सकती/सकते`` (for example,
    # ``दिखा सकता है कि ... किस ...``), which is still an indirect clause,
    # not a question. Keep this limited to reporting verbs followed by ``कि``.
    text = re.sub(
        r"(?:^|\s)(?:बता|दिखा|समझा|पहचान|मदद\s+कर|सहायता\s+कर)\s+"
        r"सक(?:ता|ती|ते)(?:\s+(?:है|हैं))?(?=\s)[^?।!?]{0,100}?\sकि"
        r"(?:\s+[^\s?।!?]+){0,8}\s+"
        r"(?:क्या|कैसे|क्यों|कौन|किसे|किस|किसका)(?=\s|$)",
        " ",
        text,
        flags=re.IGNORECASE,
    )
    text = re.sub(
        r"\b(?:shows|show|indicates|reveals|identifies|explains)\b[^?!.]{0,100}?\b"
        r"(?:that\s+)?(?:what|how|why|which|who)\b",
        " ",
        text,
        flags=re.IGNORECASE,
    )
    return bool(QUESTION_LIKE_RE.search(text))


_HINDI_WHY_HEADING_RE = re.compile(
    r"^(?P<subject>.+?)\s+क्यों\s+(?:(?P<negative>नहीं)\s+)?"
    r"(?P<stem>.+?)(?:ता|ती|ते)(?:\s+(?:है|हैं))?\s*[?؟]?$"
)
_HINDI_HOW_CAUSE_HEADING_RE = re.compile(
    r"^(?P<subject>.+?)\s+(?:(?:अब)\s+)?(?:क्या|के)\s+और\s+कैसे\s+पूछने\s+का\s+कारण\s*[।.]?$"
)
_HINDI_WHAT_WHY_HOW_HEADING_RE = re.compile(
    r"^(?:(?P<subject>.+?)\s+)?क्या\s+से\s+क्यों\s+और\s+कैसे(?:\s+तक)?\s*[।.]?$"
)
_HINDI_WHAT_SHIFT_HEADING_RE = re.compile(
    r"^(?P<subject>.+?)\s+(?:(?:अब|केवल|सिर्फ)\s+)?क्या\s+से\s+आगे\s+"
    r"बढ़(?:ा|ी|े)(?:\s+(?:गया|गई|गए|है|हैं))?\s*[?؟।.]?$"
)
_HINDI_WHY_HOW_FOCUS_HEADING_RE = re.compile(
    r"^(?P<subject>.+?)\s+क्यों\s+और\s+कैसे\s+पर\s+"
    r"(?:केंद्रित|आधारित|निर्भर)(?:\s+(?:है|हैं))?\s*[।.]?$"
)


def _normalise_declarative_heading(raw: Any, *, language: str, field: str) -> str:
    """Turn one known provider question-title shape into a factual title.

    The visible-copy contract still rejects questions. This is a narrow repair
    at the provider boundary for the recurring Hindi ``subject क्यों verbता
    है?`` shape; it preserves the subject and verb while changing only the
    grammatical framing. Unknown question forms continue through the strict
    validator and fail with the exact offending value.
    """

    candidate = _text(raw or "", field, maximum=160)
    if language == "hindi":
        match = _HINDI_WHY_HEADING_RE.fullmatch(candidate)
        if match:
            negative = "न " if match.group("negative") else ""
            candidate = (
                f"{match.group('subject').strip()} के "
                f"{negative}{match.group('stem').strip()}ने का कारण"
            )
        else:
            # Luna sometimes nominalises the source contrast as
            # ``... क्या/के और कैसे पूछने का कारण``.  This is a factual title,
            # but the embedded ``कैसे`` trips the generic question detector.
            # Repair only this known shape into a clean declarative heading;
            # unknown interrogatives remain strict validation errors.
            match = _HINDI_HOW_CAUSE_HEADING_RE.fullmatch(candidate)
            if match:
                candidate = f"{match.group('subject').strip()} में प्रश्न पूछने का तरीका और कारण"
            else:
                # A compact provider title can omit the subject entirely and
                # return only the exam-contrast phrase ``क्या से क्यों और
                # कैसे``. Keep the source meaning while removing the
                # interrogative words from visible copy; this is a title
                # repair, not permission to weaken the general question gate.
                match = _HINDI_WHAT_WHY_HOW_HEADING_RE.fullmatch(candidate)
                if match:
                    subject = (match.group("subject") or "").strip()
                    candidate = (
                        f"{subject} का बदलता प्रश्न-पैटर्न"
                        if subject
                        else "बदलता परीक्षा-पैटर्न"
                    )
                else:
                    # A shorter provider title can collapse the same exam
                    # contrast to ``परीक्षा अब क्या से आगे बढ़ी``. It is still
                    # a question-shaped title even without a question mark,
                    # so convert this bounded construction at the provider
                    # boundary instead of allowing the repair loop to return
                    # the same invalid heading repeatedly.
                    match = _HINDI_WHAT_SHIFT_HEADING_RE.fullmatch(candidate)
                    if match:
                        subject = (match.group("subject") or "").strip()
                        candidate = (
                            f"{subject} का बदलता प्रश्न-पैटर्न"
                            if subject
                            else "बदलता परीक्षा-पैटर्न"
                        )
                    else:
                    # Another compact variant keeps only the destination of
                    # that contrast (``... क्यों और कैसे पर केंद्रित``).
                    # Preserve its subject and convert it to a factual title.
                        match = _HINDI_WHY_HOW_FOCUS_HEADING_RE.fullmatch(candidate)
                        if match:
                            candidate = (
                                f"{match.group('subject').strip()} में प्रश्नों का बदलता स्वरूप"
                            )
    return candidate


def _is_technical_annotation_text(value: str) -> bool:
    """Allow compact scientific notation without opening a Hinglish loophole."""

    text = str(value or "").strip()
    if not text:
        return False
    latin_tokens = _TECHNICAL_LATIN_TOKEN_RE.findall(text)
    for token in latin_tokens:
        normalized = token.casefold()
        if normalized in _TECHNICAL_ANNOTATION_LATIN_TOKENS:
            continue
        return False
    return bool(
        re.search(r"[0-9०-९%°]", text)
        or _TECHNICAL_SUBSCRIPT_RE.search(text)
        or any(token.casefold() in _TECHNICAL_ANNOTATION_LATIN_TOKENS for token in latin_tokens)
    )


def _validate_visible_language(value: str, language: str, field: str, *,
                               allow_technical_annotation: bool = False,
                               require_declarative: bool = True) -> str:
    text = ascii_digits(_text(value, field, maximum=KEY_POINT_MAX_CHARS))
    # The caller supplies the slide address, so preserve it in the structured
    # diagnostic. A null node with a display-only field made scoped repairs
    # retain the rejected value instead of merging the provider's correction.
    slide_context = re.fullmatch(r"slide\s+(\d+(?:\.\d+)?)\s+(.+)", field, re.IGNORECASE)
    issue_node = slide_context.group(1) if slide_context else None
    issue_field = slide_context.group(2) if slide_context else field
    issue_field = {
        "on_image_text.key_point": "key_points",
        "keyword": "keywords",
    }.get(issue_field, issue_field)

    def issue(rule: str) -> tuple[ValidationIssue, ...]:
        return (ValidationIssue(issue_node, issue_field, rule, text),)

    if language == "hindi" and not allow_technical_annotation:
        # These are source-faithful technical shorthands, but visible Hindi
        # headings, descriptions, bullets, and keywords must remain
        # Devanagari. Keep compact Latin notation scoped to annotations.
        for pattern, replacement in _HINDI_VISIBLE_TECHNICAL_REPLACEMENTS:
            text = re.sub(pattern, replacement, text, flags=re.IGNORECASE)
    if require_declarative and _is_question_like(text):
        raise PlanValidationError(
            f"{field} must be a distilled factual statement, not a question.",
            issues=issue("must be a declarative claim; question phrasing is banned"),
        )
    if language == "hindi":
        technical = allow_technical_annotation and _is_technical_annotation_text(text)
        if not DEVANAGARI_RE.search(text) and not technical:
            raise PlanValidationError(
                f"{field} must use Devanagari for a Hindi video.",
                issues=issue("Hindi visible text must contain Devanagari"),
            )
        if LATIN_RE.search(text) and not technical:
            raise PlanValidationError(
                f"{field} must not use Roman/Hinglish text for a Hindi video.",
                issues=issue("Hindi visible text must not contain Latin-script words"),
            )
    elif DEVANAGARI_RE.search(text):
        raise PlanValidationError(
            f"{field} must use English for an English video.",
            issues=issue("English visible text must not contain Devanagari"),
        )
    return text


def _claim_issue(node_id: str, field: str, rule: str, offending: Any) -> ClaimExtractionValidationError:
    return ClaimExtractionValidationError(
        f"Claim extraction failed for outline node {node_id}: {rule}.",
        issues=(ValidationIssue(node_id, field, rule, offending),),
    )


def _qualify_common_absolute_claim(value: str) -> str:
    """Make a few known provider absolutes explicitly qualified.

    This is intentionally conservative. It only rewrites recurring sentence
    shapes where source attribution can be preserved without inventing a
    mechanism or a new fact. Any absolute wording left after these rewrites
    is still rejected by ``validate_claim_extraction``.
    """

    result = value.strip()
    punctuation = r"(?P<punct>[।.!?]?)"

    # Hindi: "... पृथ्वी जम जाएगी" -> "... पृथ्वी के जमने की संभावना बताई गई है".
    result = re.sub(
        rf"^(?P<prefix>.+?)\s+(?P<object>[\u0900-\u097f][\u0900-\u097f\s]*?)\s+जम\s+जाए(?:गा|गी|ंगे|ंगी)" + punctuation + r"$",
        r"\g<prefix> \g<object> के जमने की संभावना बताई गई है\g<punct>",
        result,
        flags=re.IGNORECASE,
    )

    # Hindi: "... हमारे ग्रह को पूरी तरह नष्ट कर देंगी" -> qualified source wording.
    result = re.sub(
        rf"^(?P<prefix>.+?)\s+(?P<object>[\u0900-\u097f][\u0900-\u097f\s]*?)\s+को\s+(?:पूरी\s+तरह\s+)?नष्ट\s+कर(?:\s+देंगी|\s+देगी|\s+देगा|\s+देंगे|\s+देते\s+हैं|\s+देता\s+है)" + punctuation + r"$",
        r"\g<prefix> \g<object> के नष्ट होने की संभावना बताई गई है\g<punct>",
        result,
        flags=re.IGNORECASE,
    )

    result = re.sub(
        r"पूरे\s+ग्रह(?:\s+के)?\s+जीवन\s*[-‑–—]?\s*चक्र\s+को\s+चलाती\s+हैं",
        "ग्रह के जीवन-चक्र में महत्वपूर्ण भूमिका निभाती हैं",
        result,
        flags=re.IGNORECASE,
    )
    result = re.sub(
        r"कोई\s+(?:भी\s+)?चीज़\s+नहीं\s+जलती",
        "चीज़ों के न जलने की संभावना बताई गई",
        result,
        flags=re.IGNORECASE,
    )
    result = re.sub(
        r"कुछ\s+भी\s+नहीं\s+जलता",
        "चीज़ों के न जलने की संभावना बताई गई",
        result,
        flags=re.IGNORECASE,
    )

    # English: use neutral qualifications while keeping the subject and
    # object intact. Remaining absolute triggers are still rejected below.
    result = re.sub(r"\bcompletely\s+destroy(?:s|ed|ing)?\b", "may seriously affect", result, flags=re.IGNORECASE)
    result = re.sub(r"\bentirely\s+destroy(?:s|ed|ing)?\b", "may seriously affect", result, flags=re.IGNORECASE)
    result = re.sub(r"\bdestroy(?:s|ed|ing)?\b", "may seriously affect", result, flags=re.IGNORECASE)
    result = re.sub(r"\bfreeze(?:s|d|ing)?\b", "may freeze", result, flags=re.IGNORECASE)
    result = re.sub(r"\bnothing\b", "little", result, flags=re.IGNORECASE)
    result = re.sub(r"\beverything\b", "many things", result, flags=re.IGNORECASE)
    result = re.sub(r"\balways\b", "often", result, flags=re.IGNORECASE)
    result = re.sub(r"\bnever\b", "rarely", result, flags=re.IGNORECASE)
    return result


_ABSOLUTE_CLAIM_FAMILIES: tuple[tuple[str, tuple[str, ...]], ...] = (
    (
        "destruction",
        (r"पूरी\s+तरह\s+नष्ट", r"सर्वथा\s+नष्ट", r"नष्ट\s+कर", r"destroy", r"बर्बाद", r"ruin"),
    ),
    (
        "totality",
        (r"पूरी\s+तरह", r"पूरे\s+ग्रह", r"सब\s*कुछ", r"सभी", r"entire", r"completely", r"everything", r"nothing"),
    ),
    (
        "permanence",
        (r"हमेशा", r"सदैव", r"कभी\s+नहीं", r"always", r"never", r"forever", r"for\s+ever"),
    ),
    (
        "freezing",
        (r"जम\s+जाए", r"freeze",),
    ),
    (
        "universal_negation",
        (r"कोई\s+(?:भी\s+)?चीज़\s+नहीं", r"कुछ\s+भी\s+नहीं", r"कभी\s+नहीं", r"nothing", r"never"),
    ),
)

_UNIVERSAL_SUBJECT_RE = re.compile(
    r"(?:\beverything\b|\bevery\b|\beach\b|\ball\b|\bany\b|"
    r"(?<![\u0900-\u097f])हर(?![\u0900-\u097f])|"
    r"(?<![\u0900-\u097f])प्रत्येक(?![\u0900-\u097f])|"
    r"(?<![\u0900-\u097f])सभी(?![\u0900-\u097f])|"
    r"(?<![\u0900-\u097f])सब(?:\s*कुछ)?(?![\u0900-\u097f]))",
    re.IGNORECASE,
)
_PARTIAL_SUBJECT_RE = re.compile(
    r"(?:\bsome\b|\bcertain\b|\ba\s+few\b|कुछ|कई|कुछ\s+गैस)",
    re.IGNORECASE,
)


def _absolute_claim_families(value: Any) -> set[str]:
    text = str(value or "")
    return {
        family
        for family, patterns in _ABSOLUTE_CLAIM_FAMILIES
        if any(re.search(pattern, text, flags=re.IGNORECASE) for pattern in patterns)
    }


def _source_supports_absolute_claim(value: str, source_text: str) -> bool:
    """Check absolute wording against attached source cues, across languages."""

    statement_families = _absolute_claim_families(value)
    source_families = _absolute_claim_families(source_text)

    # A construction such as ``हमेशा ... नहीं`` means "not always", not an
    # unsupported permanence claim.  The transcript can express the same
    # qualified idea in Hinglish (for example, "एक line नहीं खींच सकते"), so
    # match that source-backed boundary meaning explicitly instead of treating
    # the isolated word ``हमेशा`` as a universal assertion.  Hindi combining
    # marks do not form a Python ``\\b`` boundary after words such as ``नहीं``,
    # so the Hindi alternatives intentionally use plain substring matching.
    qualified_permanence = bool(
        re.search(r"(?:हमेशा|always\b)[^।.!?\n]{0,120}(?:नहीं|not\b)", value, flags=re.IGNORECASE)
    )
    source_has_no_boundary = bool(
        re.search(
            r"(?:line\b|रेखा|सीमा|boundary\b)[^।.!?\n]{0,80}(?:नहीं|not\b|cannot\b|can't\b)",
            source_text,
            flags=re.IGNORECASE,
        )
    )
    if qualified_permanence and source_has_no_boundary:
        return True
    if not statement_families or not statement_families.intersection(source_families):
        return False

    # Family overlap alone is not enough.  In particular, a source saying
    # "some particles ... forever" must not license Luna to rewrite it as
    # "every particle always ...".  Preserve the source's population scope
    # before accepting a dramatic/absolute rendering.
    statement_is_universal = bool(_UNIVERSAL_SUBJECT_RE.search(value))
    source_is_universal = bool(_UNIVERSAL_SUBJECT_RE.search(source_text))
    # Classify complete quantifier phrases, not their nested tokens: ``कुछ``
    # in ``सब कुछ``/``सबकुछ`` does not limit the source population to "some".
    source_is_partial = bool(_PARTIAL_SUBJECT_RE.search(
        _UNIVERSAL_SUBJECT_RE.sub(" ", source_text)
    ))
    if statement_is_universal and not source_is_universal:
        return False
    if statement_is_universal and source_is_partial:
        return False

    return True


def has_spoken_text(text: Any) -> bool:
    """Punctuation/notation alone is not a narrated claim or timing boundary."""
    return isinstance(text, str) and any(character.isalnum() for character in text)


def _source_text_map(transcript_segments: Iterable[dict[str, Any]] | None) -> dict[int, str]:
    if transcript_segments is None:
        return {}
    result: dict[int, str] = {}
    for segment in transcript_segments:
        if not isinstance(segment, dict):
            continue
        try:
            segment_id = int(segment.get("id"))
        except (TypeError, ValueError, OverflowError):
            continue
        text = segment.get("text")
        if has_spoken_text(text):
            result[segment_id] = text.strip()
    return result


def _claim_issue_with_context(error: BaseException, *, claim_index: int) -> ValidationIssue:
    raw = getattr(error, "issues", ())
    issue = raw[0] if raw else ValidationIssue(None, "document", str(error), None)
    if not isinstance(issue, ValidationIssue):
        issue = ValidationIssue(
            node_id=str(issue.get("node_id")) if isinstance(issue, dict) and issue.get("node_id") is not None else None,
            field=str(issue.get("field") or "document") if isinstance(issue, dict) else "document",
            rule=str(issue.get("rule") or str(error)) if isinstance(issue, dict) else str(error),
            offending_text=issue.get("offending_text") if isinstance(issue, dict) else None,
        )
    return ValidationIssue(
        node_id=issue.node_id,
        field=issue.field,
        rule=issue.rule,
        offending_text=issue.offending_text,
        path=f"claims[{claim_index}].{issue.field}" if issue.node_id is not None else f"claims[{claim_index}]",
        claim_index=claim_index,
        attempt=issue.attempt,
    )


def _validate_claim_item(item: Any, *, outline_nodes: dict[str, dict[str, Any]],
                         known_segments: set[int], expected_language: str,
                         source_texts: dict[int, str]) -> dict[str, Any]:
    if not isinstance(item, dict):
        raise ClaimExtractionValidationError("Every extracted claim set must be an object.")
    node_id = str(item.get("outline_node_id") or "").strip()
    if node_id not in outline_nodes:
        raise ClaimExtractionValidationError(
            f"Claim extraction returned an unknown outline node: {node_id or '[missing]'}.",
            issues=(ValidationIssue(node_id or None, "outline_node_id", "must match exactly one validated outline node", node_id),),
        )
    node = outline_nodes[node_id]
    template = str(node.get("template") or "split_teach")
    source_ids = item.get("source_segment_ids")
    if not isinstance(source_ids, list) or not source_ids:
        raise _claim_issue(node_id, "source_segment_ids", "must identify the transcript sentences used for these claims", source_ids)
    if any(not isinstance(value, int) or value not in known_segments for value in source_ids):
        raise _claim_issue(node_id, "source_segment_ids", "must contain only known transcript segment IDs", source_ids)
    outline_source_ids = {int(value) for value in (node.get("source_segment_ids") or [])}
    if outline_source_ids and not set(source_ids).issubset(outline_source_ids):
        raise _claim_issue(node_id, "source_segment_ids", "must stay inside the node's source segment IDs", source_ids)
    statements_raw = item.get("statements")
    if not isinstance(statements_raw, list):
        raise _claim_issue(node_id, "statements", "must be a list of distilled factual statements", statements_raw)
    minimum = 2 if template == "split_teach" else 1 if template == "full_scene" else 0
    maximum = 4
    if not minimum <= len(statements_raw) <= maximum:
        raise _claim_issue(
            node_id, "statements",
            f"must contain {minimum} to {maximum} factual statements for {template}",
            statements_raw,
        )
    source_text = " ".join(source_texts.get(int(value), "") for value in source_ids)
    statements: list[str] = []
    for statement in statements_raw:
        try:
            value = _validate_visible_language(statement, expected_language, f"claim {node_id} statement")
        except SchemaValidationError as exc:
            raise _claim_issue(node_id, "statements", str(exc), statement) from exc
        if OVERABSOLUTE_CLAIM_RE.search(value):
            if source_text:
                if not _source_supports_absolute_claim(value, source_text):
                    raise _claim_issue(
                        node_id, "statements",
                        "must preserve the source meaning without an unsupported absolute or sensational claim",
                        statement,
                    )
            else:
                qualified = _qualify_common_absolute_claim(value)
                if qualified != value:
                    try:
                        value = _validate_visible_language(qualified, expected_language, f"claim {node_id} statement")
                    except PlanValidationError as exc:
                        raise _claim_issue(node_id, "statements", str(exc), statement) from exc
        if OVERABSOLUTE_CLAIM_RE.search(value) and not source_text:
            raise _claim_issue(
                node_id, "statements",
                "must preserve the source meaning without an unsupported absolute or sensational claim",
                statement,
            )
        if value.casefold() in {existing.casefold() for existing in statements}:
            raise _claim_issue(node_id, "statements", "must not repeat the same fact", statement)
        statements.append(value)
    return {
        "outline_node_id": node_id,
        "source_segment_ids": sorted(set(int(value) for value in source_ids)),
        "statements": statements,
    }


def _validate_claim_extraction_document(raw: dict[str, Any], *, outline_nodes: dict[str, dict[str, Any]],
                                        segment_ids: Iterable[int], expected_language: str,
                                        expected_transcript_sha256: str | None = None,
                                        transcript_segments: Iterable[dict[str, Any]] | None = None) -> dict[str, Any]:
    """Validate Luna's factual-claim pass before any slide copy is accepted."""
    if not isinstance(raw, dict) or raw.get("version") != 1:
        raise ClaimExtractionValidationError("Claim extraction must return version 1 JSON.")
    language = _plan_language(raw.get("transcript_language"), "claim transcript_language")
    expected = _plan_language(expected_language, "expected transcript language")
    if language != expected:
        raise ClaimExtractionValidationError("Claim extraction language does not match the selected video language.")
    transcript_sha256 = _transcript_provenance(
        raw, expected=expected_transcript_sha256, field="Claim extraction",
    )
    raw_claims = raw.get("claims")
    if not isinstance(raw_claims, list):
        raise ClaimExtractionValidationError("Claim extraction must return a claims list.")
    known_segments = {int(value) for value in segment_ids}
    source_texts = _source_text_map(transcript_segments)
    expected_ids = set(outline_nodes)
    seen: set[str] = set()
    normalized: dict[str, dict[str, Any]] = {}
    for item in raw_claims:
        if not isinstance(item, dict):
            raise ClaimExtractionValidationError("Every extracted claim set must be an object.")
        node_id = str(item.get("outline_node_id") or "").strip()
        if node_id not in expected_ids:
            raise ClaimExtractionValidationError(
                f"Claim extraction returned an unknown outline node: {node_id or '[missing]'}.",
                issues=(ValidationIssue(node_id or None, "outline_node_id", "must match exactly one validated outline node", node_id),),
            )
        if node_id in seen:
            raise _claim_issue(node_id, "outline_node_id", "must appear exactly once", node_id)
        seen.add(node_id)
        node = outline_nodes[node_id]
        template = str(node.get("template") or "split_teach")
        source_ids = item.get("source_segment_ids")
        if not isinstance(source_ids, list) or not source_ids:
            raise _claim_issue(node_id, "source_segment_ids", "must identify the transcript sentences used for these claims", source_ids)
        if any(not isinstance(value, int) or value not in known_segments for value in source_ids):
            raise _claim_issue(node_id, "source_segment_ids", "must contain only known transcript segment IDs", source_ids)
        outline_source_ids = {int(value) for value in (node.get("source_segment_ids") or [])}
        if outline_source_ids and not set(source_ids).issubset(outline_source_ids):
            raise _claim_issue(node_id, "source_segment_ids", "must stay inside the node's source segment IDs", source_ids)
        statements_raw = item.get("statements")
        if not isinstance(statements_raw, list):
            raise _claim_issue(node_id, "statements", "must be a list of distilled factual statements", statements_raw)
        minimum = 2 if template == "split_teach" else 1 if template == "full_scene" else 0
        maximum = 4
        if not minimum <= len(statements_raw) <= maximum:
            raise _claim_issue(
                node_id, "statements",
                f"must contain {minimum} to {maximum} factual statements for {template}",
                statements_raw,
            )
        statements: list[str] = []
        for statement in statements_raw:
            try:
                value = _validate_visible_language(statement, language, f"claim {node_id} statement")
            except SchemaValidationError as exc:
                raise _claim_issue(node_id, "statements", str(exc), statement) from exc
            source_text = " ".join(source_texts.get(int(source_id), "") for source_id in source_ids)
            if OVERABSOLUTE_CLAIM_RE.search(value):
                if source_text:
                    if not _source_supports_absolute_claim(value, source_text):
                        raise _claim_issue(
                            node_id, "statements",
                            "must preserve the source meaning without an unsupported absolute or sensational claim",
                            statement,
                        )
                else:
                    qualified = _qualify_common_absolute_claim(value)
                    if qualified != value:
                        try:
                            value = _validate_visible_language(qualified, language, f"claim {node_id} statement")
                        except PlanValidationError as exc:
                            raise _claim_issue(node_id, "statements", str(exc), statement) from exc
            if OVERABSOLUTE_CLAIM_RE.search(value) and not source_text:
                raise _claim_issue(
                    node_id, "statements",
                    "must preserve the source meaning without an unsupported absolute or sensational claim",
                    statement,
                )
            if value.casefold() in {existing.casefold() for existing in statements}:
                raise _claim_issue(node_id, "statements", "must not repeat the same fact", statement)
            statements.append(value)
        normalized[node_id] = {
            "outline_node_id": node_id,
            "source_segment_ids": sorted(set(int(value) for value in source_ids)),
            "statements": statements,
        }
    if seen != expected_ids:
        missing = sorted(expected_ids - seen)
        raise ClaimExtractionValidationError(
            "Claim extraction must cover every outline node before Stage 2.",
            issues=(ValidationIssue(None, "claims", "every outline node needs one claim set", missing),),
        )
    normalized_result = {
        "version": 1,
        "transcript_language": language,
        "claims": [normalized[node_id] for node_id in sorted(normalized, key=lambda value: tuple(int(part) for part in value.split(".")))],
    }
    if transcript_sha256:
        normalized_result["transcript_sha256"] = transcript_sha256
    return normalized_result


def validate_claim_extraction_partial(
    raw: dict[str, Any], *, outline_nodes: dict[str, dict[str, Any]],
    segment_ids: Iterable[int], expected_language: str,
    expected_transcript_sha256: str | None = None,
    transcript_segments: Iterable[dict[str, Any]] | None = None,
    excluded_node_ids: Iterable[str] | None = None,
) -> tuple[dict[str, Any], tuple[ValidationIssue, ...]]:
    """Return valid node claims and targeted issues without discarding either."""
    if not isinstance(raw, dict) or raw.get("version") != 1:
        raise ClaimExtractionValidationError("Claim extraction must return version 1 JSON.")
    # Validate document-level fields once before isolating leaf-level issues.
    language = _plan_language(raw.get("transcript_language"), "claim transcript_language")
    expected = _plan_language(expected_language, "expected transcript language")
    if language != expected:
        raise ClaimExtractionValidationError("Claim extraction language does not match the selected video language.")
    transcript_sha256 = _transcript_provenance(
        raw, expected=expected_transcript_sha256, field="Claim extraction",
    )
    raw_claims = raw.get("claims")
    if not isinstance(raw_claims, list):
        raise ClaimExtractionValidationError("Claim extraction must return a claims list.")
    expected_ids = set(outline_nodes)
    raw_excluded = excluded_node_ids
    if raw_excluded is None:
        raw_excluded = raw.get("quarantined_node_ids") or []
        raw_excluded = list(raw_excluded) + [
            item.get("outline_node_id")
            for item in raw.get("quarantined_nodes") or []
            if isinstance(item, dict)
        ]
    excluded = {str(value) for value in (raw_excluded or ()) if str(value)}
    unknown_excluded = excluded - expected_ids
    if unknown_excluded:
        raise ClaimExtractionValidationError(
            "Claim extraction quarantine references an unknown outline node.",
            issues=(ValidationIssue(None, "quarantined_nodes", "must reference known outline nodes", sorted(unknown_excluded)),),
        )
    expected_ids -= excluded
    normalized: dict[str, dict[str, Any]] = {}
    seen: set[str] = set()
    issues: list[ValidationIssue] = []
    for claim_index, item in enumerate(raw_claims):
        node_id = str(item.get("outline_node_id") or "").strip() if isinstance(item, dict) else ""
        if node_id in excluded:
            continue
        if node_id not in expected_ids:
            issues.append(ValidationIssue(
                node_id or None, "outline_node_id", "must match exactly one validated outline node", node_id,
                path=f"claims[{claim_index}].outline_node_id", claim_index=claim_index,
            ))
            continue
        if node_id in seen:
            issues.append(ValidationIssue(
                node_id, "outline_node_id", "must appear exactly once", node_id,
                path=f"claims[{claim_index}].outline_node_id", claim_index=claim_index,
            ))
            continue
        seen.add(node_id)
        try:
            one = _validate_claim_extraction_document(
                {
                    "version": 1,
                    "transcript_language": language,
                    "claims": [item],
                    **({"transcript_sha256": raw.get("transcript_sha256")} if "transcript_sha256" in raw else {}),
                },
                outline_nodes={node_id: outline_nodes[node_id]},
                segment_ids=segment_ids,
                expected_language=language,
                expected_transcript_sha256=expected_transcript_sha256,
                transcript_segments=transcript_segments,
            )
            normalized[node_id] = one["claims"][0]
        except (ClaimExtractionValidationError, SchemaValidationError) as exc:
            issues.append(_claim_issue_with_context(exc, claim_index=claim_index))
    issues.extend(
        ValidationIssue(
            node_id, "claims", "every outline node needs one claim set", None,
            path=f"claims[missing:{node_id}]",
        )
        for node_id in sorted(expected_ids - seen)
    )
    result: dict[str, Any] = {
        "version": 1,
        "transcript_language": language,
        "claims": [
            normalized[node_id]
            for node_id in sorted(normalized, key=lambda value: tuple(int(part) for part in value.split(".")))
        ],
    }
    if transcript_sha256:
        result["transcript_sha256"] = transcript_sha256
    return result, tuple(issues)


def validate_claim_extraction(raw: dict[str, Any], *, outline_nodes: dict[str, dict[str, Any]],
                              segment_ids: Iterable[int], expected_language: str,
                              expected_transcript_sha256: str | None = None,
                              transcript_segments: Iterable[dict[str, Any]] | None = None,
                              excluded_node_ids: Iterable[str] | None = None) -> dict[str, Any]:
    """Validate Luna's factual-claim pass before any slide copy is accepted."""
    normalized, issues = validate_claim_extraction_partial(
        raw, outline_nodes=outline_nodes, segment_ids=segment_ids,
        expected_language=expected_language, expected_transcript_sha256=expected_transcript_sha256,
        transcript_segments=transcript_segments, excluded_node_ids=excluded_node_ids,
    )
    if issues:
        first = issues[0]
        message = (
            f"Claim extraction failed for outline node {first.node_id}: {first.rule}."
            if first.node_id else f"Claim extraction failed: {first.rule}."
        )
        raise ClaimExtractionValidationError(message, issues=issues)
    excluded = sorted({str(value) for value in (excluded_node_ids or ()) if str(value)})
    if excluded:
        normalized["quarantined_node_ids"] = excluded
    return normalized


def _section_outline_node_floor(
    *,
    policy: Any,
    pacing_policy: Any,
    section_duration: float,
    is_final_section: bool,
    legacy_pacing: bool,
) -> int:
    """Return the smallest feasible preflight count for one section.

    Education keeps its normal three-beat floor whenever the section can hold
    it.  A short section cannot satisfy both that floor and the host's hard
    eight-second minimum, however.  In that case the cadence contract owns
    the lower bound; asking the provider for three nodes would make the
    preflight mathematically impossible before outline expansion begins.
    """

    base_floor = int(policy.min_outline_nodes)
    if (
        legacy_pacing
        or not getattr(pacing_policy, "enabled", False)
        or pacing_policy.minimum_seconds is None
        or pacing_policy.minimum_seconds <= 0
    ):
        return base_floor
    maximum_feasible = math.floor(
        (section_duration + PACING_ROUNDING_TOLERANCE_SECONDS)
        / float(pacing_policy.minimum_seconds)
    )
    if is_final_section:
        maximum_feasible += 1
    return min(base_floor, max(1, maximum_feasible))


def outline_preflight_node_count_bounds(
    *,
    policy: Any,
    pacing_policy: Any,
    section_duration: float,
    is_final_section: bool,
    legacy_pacing: bool,
    section_start: float = 0.0,
    transcript_segments: Iterable[dict[str, Any]] | None = None,
) -> tuple[int, int | None]:
    """Return the validator's inclusive count range for one outline section."""

    minimum_nodes = _section_outline_node_floor(
        policy=policy,
        pacing_policy=pacing_policy,
        section_duration=section_duration,
        is_final_section=is_final_section,
        legacy_pacing=legacy_pacing,
    )
    content_span = section_duration
    if transcript_segments is not None:
        section_end = section_start + section_duration
        intervals = _transcript_interval_map(transcript_segments)
        overlapping = _transcript_overlap_index(intervals.values())(section_start, section_end)
        if overlapping:
            # A suffix with no speech is held by the preceding frame, not a
            # new claim. This is the same clock used by the pacing validator.
            spoken_end = max(min(section_end, float(row["end_seconds"])) for row in overlapping)
            content_span = spoken_end - section_start
    if pacing_policy.enabled and pacing_policy.maximum_seconds and not legacy_pacing:
        minimum_nodes = max(
            minimum_nodes,
            math.ceil(
                content_span
                / (float(pacing_policy.maximum_seconds) + PACING_ROUNDING_TOLERANCE_SECONDS)
            ),
        )
    elif legacy_pacing:
        minimum_nodes = max(minimum_nodes, math.ceil(section_duration / 45.0))

    maximum_nodes: int | None = None
    if (
        pacing_policy.enabled
        and pacing_policy.minimum_seconds is not None
        and pacing_policy.minimum_seconds > 0
        and not legacy_pacing
    ):
        maximum_nodes = math.floor(
            (section_duration + PACING_ROUNDING_TOLERANCE_SECONDS)
            / float(pacing_policy.minimum_seconds)
        )
        if is_final_section:
            maximum_nodes += 1
    return minimum_nodes, maximum_nodes


def validate_outline_preflight(raw: dict[str, Any], *, duration_seconds: float,
                               expected_language: str,
                               expected_transcript_sha256: str | None = None,
                               genre: str | None = None,
                               transcript_segments: Iterable[dict[str, Any]] | None = None) -> dict[str, Any]:
    """Validate the provider's committed section and node-count pass."""
    if not isinstance(raw, dict) or raw.get("version") != 1:
        raise OutlineValidationError("Outline preflight must return version 1 JSON.")
    title = _text(raw.get("title"), "outline preflight title", maximum=300)
    language = _plan_language(raw.get("transcript_language"), "outline preflight transcript_language")
    policy = runtime_policy_for(genre or DEFAULT_GENRE)
    pacing_policy = pacing_policy_for(genre or DEFAULT_GENRE, duration_seconds)
    legacy_pacing = transcript_segments is None and policy.enforces_static_pacing
    if language != _plan_language(expected_language, "expected transcript language"):
        raise OutlineValidationError("Outline preflight language does not match the transcript language.")
    transcript_sha256 = _transcript_provenance(
        raw, expected=expected_transcript_sha256, field="Outline preflight",
    )
    raw_sections = raw.get("sections")
    if not isinstance(raw_sections, list) or not raw_sections or len(raw_sections) > 60:
        raise OutlineValidationError("Outline preflight must contain between 1 and 60 planned sections.")
    sections: list[dict[str, Any]] = []
    count_issues: list[ValidationIssue] = []
    count_messages: list[str] = []
    previous_end = 0.0
    for expected_section, item in enumerate(raw_sections, 1):
        if not isinstance(item, dict) or item.get("number") != expected_section:
            raise OutlineValidationError("Outline preflight section numbers must be sequential from 1.")
        planned_nodes_raw = item.get("planned_nodes")
        if not isinstance(planned_nodes_raw, list) or not planned_nodes_raw or len(planned_nodes_raw) > 40:
            raise OutlineValidationError(
                f"Outline preflight section {expected_section} must contain between 1 and 40 planned node(s)."
            )
        start = _finite(item.get("start_seconds"), f"outline preflight section {expected_section} start")
        end = _finite(item.get("end_seconds"), f"outline preflight section {expected_section} end")
        if start < 0 or end <= start or end > duration_seconds + TIMELINE_TOLERANCE_SECONDS:
            raise OutlineValidationError(f"Outline preflight section {expected_section} has invalid timestamps.")
        if expected_section == 1 and start > TIMELINE_TOLERANCE_SECONDS:
            raise OutlineValidationError("Outline preflight must begin at the start of the audio.")
        if expected_section > 1 and abs(start - previous_end) > TIMELINE_TOLERANCE_SECONDS:
            raise OutlineValidationError("Outline preflight sections must cover the audio continuously.")
        section_duration = end - start
        minimum_nodes = _section_outline_node_floor(
            policy=policy,
            pacing_policy=pacing_policy,
            section_duration=section_duration,
            is_final_section=expected_section == len(raw_sections),
            legacy_pacing=legacy_pacing,
        )
        minimum_count, maximum_count = outline_preflight_node_count_bounds(
            policy=policy,
            pacing_policy=pacing_policy,
            section_duration=section_duration,
            is_final_section=expected_section == len(raw_sections),
            legacy_pacing=legacy_pacing,
            section_start=start,
            transcript_segments=transcript_segments,
        )
        planned_count = len(planned_nodes_raw)
        count_context = {
            "section": expected_section,
            "section_duration_seconds": round(section_duration, 6),
            "planned_node_count": planned_count,
            "minimum_feasible_node_count": minimum_count,
            "maximum_feasible_node_count": maximum_count,
            "target_seconds": pacing_policy.target_seconds,
            "minimum_non_final_seconds": pacing_policy.minimum_seconds,
            "final_section_extra_tail_allowed": expected_section == len(raw_sections),
        }
        if planned_count < minimum_count:
            if minimum_count > minimum_nodes:
                message = (
                    f"Outline preflight section {expected_section} needs at least {minimum_count} nodes for its content span; "
                    f"the selected genre cadence is {pacing_policy.target_seconds:.0f}s per frame, not a reason to invent unsupported beats."
                )
            else:
                message = (
                    f"Outline preflight section {expected_section} needs at least {minimum_count} planned node(s)."
                )
            count_issues.append(ValidationIssue(
                node_id=None,
                field="planned_nodes",
                rule=message,
                offending_text=count_context,
            ))
            count_messages.append(message)
        elif maximum_count is not None and planned_count > maximum_count:
            rule = (
                f"section {expected_section} cannot commit more than {maximum_count} nodes for its "
                f"{section_duration:.3f}s interval under the {float(pacing_policy.minimum_seconds):.0f}s "
                "non-final minimum"
            )
            message = (
                f"Outline preflight section {expected_section} commits {planned_count} nodes, "
                f"but its {section_duration:.3f}s interval can contain at most {maximum_count} "
                f"nodes under the {float(pacing_policy.minimum_seconds):.0f}s non-final minimum. "
                "Reduce the count to genuine source-backed beats before expanding the outline."
            )
            count_issues.append(ValidationIssue(
                node_id=None,
                field="planned_nodes",
                rule=rule,
                offending_text=count_context,
            ))
            count_messages.append(message)
        sections.append({
            "number": expected_section,
            "title": _text(item.get("title"), f"outline preflight section {expected_section} title", maximum=160),
            "start_seconds": start,
            "end_seconds": end,
            "planned_nodes": [_text(value, f"outline preflight section {expected_section} node", maximum=120) for value in planned_nodes_raw],
        })
        previous_end = end
    if abs(previous_end - duration_seconds) > TIMELINE_TOLERANCE_SECONDS:
        raise OutlineValidationError("Outline preflight must cover the end of the audio.")
    if count_issues:
        message = (
            count_messages[0]
            if len(count_messages) == 1
            else "Outline preflight has node-count violations across sections: " + " | ".join(count_messages)
        )
        raise OutlineValidationError(message, issues=count_issues)
    if transcript_segments is not None and pacing_policy.enabled and pacing_policy.minimum_seconds and pacing_policy.maximum_seconds:
        source_segments = list(transcript_segments)
        for section in sections:
            final_tail = section["number"] == len(sections)
            span = section["end_seconds"] - section["start_seconds"]
            lower, upper_bound = outline_preflight_node_count_bounds(
                policy=policy, pacing_policy=pacing_policy, section_duration=span,
                is_final_section=final_tail, legacy_pacing=legacy_pacing,
                section_start=section["start_seconds"], transcript_segments=source_segments,
            )
            upper = min(40, upper_bound) if upper_bound is not None else 40
            feasible = _first_feasible_cadence_node_count(
                section_start=section["start_seconds"], section_end=section["end_seconds"],
                minimum_count=lower, maximum_count=upper,
                transcript_segments=source_segments, duration_seconds=duration_seconds,
                minimum_seconds=pacing_policy.minimum_seconds, maximum_seconds=pacing_policy.maximum_seconds,
                allow_short_final_tail=final_tail,
            )
            if feasible is None and lower > 1:
                raise OutlineValidationError(
                    "Preflight section boundaries admit no legal source-word-boundary frame schedule; rebuild the affected section and neighboring boundaries before committing the outline.",
                    issues=(ValidationIssue(str(section["number"]), "sections",
                        "change section boundaries: no frame count can satisfy the exact cadence at transcript word boundaries",
                        {"start_seconds": section["start_seconds"], "end_seconds": section["end_seconds"],
                         "minimum_count": lower, "maximum_count": upper}),),
                )
    result = {"version": 1, "title": title, "transcript_language": language, "sections": sections}
    if transcript_sha256:
        result["transcript_sha256"] = transcript_sha256
    return result


def _canonicalize_education_outline_template_mix(body_nodes: list[dict[str, Any]]) -> None:
    """Repair educational template counts without changing source facts.

    Luna proposes each node's layout, but the education module's deck-level
    ratio is a deterministic contract. Preserve its choices where possible;
    only promote/demote the smallest number needed, preferring mechanisms,
    analogies, and examples for full-scene treatment.
    """
    if not body_nodes:
        return
    minimum_full_scene = int(math.ceil(len(body_nodes) * 0.10 - 1e-9))
    maximum_full_scene = int(math.floor(len(body_nodes) * 0.22 + 1e-9))
    current = sum(node.get("template") == "full_scene" for node in body_nodes)
    role_rank = {
        "mechanism": 0,
        "analogy": 1,
        "example": 2,
        "question": 3,
        "explanation": 4,
        "implication": 5,
        "setup": 6,
        "recap": 7,
        "transition": 8,
        "closing": 9,
    }

    def preference(item: tuple[int, dict[str, Any]]) -> tuple[int, int, int, int]:
        index, node = item
        points = node.get("key_points")
        point_count = len(points) if isinstance(points, list) else 99
        point_chars = sum(len(point) for point in points if isinstance(point, str)) if isinstance(points, list) else 0
        return (
            role_rank.get(str(node.get("narrative_role") or ""), 10),
            0 if point_count <= 2 else 1,
            point_chars,
            index,
        )

    if current < minimum_full_scene:
        candidates = sorted(
            ((index, node) for index, node in enumerate(body_nodes) if node.get("template") == "split_teach"),
            key=preference,
        )
        for _index, node in candidates[:minimum_full_scene - current]:
            node["template"] = "full_scene"
    elif current > maximum_full_scene:
        candidates = sorted(
            ((index, node) for index, node in enumerate(body_nodes) if node.get("template") == "full_scene"),
            key=preference,
            reverse=True,
        )
        for _index, node in candidates[:current - maximum_full_scene]:
            node["template"] = "split_teach"


def validate_outline(raw: dict[str, Any], *, duration_seconds: float,
                     segment_ids: Iterable[int], expected_language: str,
                     expected_transcript_sha256: str | None = None,
                     enforce_pacing: bool = False,
                     genre: str | None = None,
                     transcript_segments: Iterable[dict[str, Any]] | None = None) -> dict[str, Any]:
    """Validate the chronological idea tree produced before slide planning."""
    if not isinstance(raw, dict) or raw.get("version") != 1:
        raise OutlineValidationError("Outline must return version 1 JSON.")
    title = _text(raw.get("title"), "outline title", maximum=300)
    language = _plan_language(raw.get("transcript_language"), "outline transcript_language")
    policy = runtime_policy_for(genre or DEFAULT_GENRE)
    pacing_policy = pacing_policy_for(policy.id, duration_seconds)
    if transcript_segments is not None:
        transcript_segments = list(transcript_segments)
    if language != _plan_language(expected_language, "expected transcript language"):
        raise OutlineValidationError("Outline language does not match the selected transcript language.")
    transcript_sha256 = _transcript_provenance(
        raw, expected=expected_transcript_sha256, field="Outline",
    )
    preflight = validate_outline_preflight({
        "version": 1,
        "title": title,
        "transcript_language": language,
        "sections": raw.get("preflight"),
    }, duration_seconds=duration_seconds, expected_language=language, genre=policy.id,
       transcript_segments=transcript_segments)["sections"]
    raw_sections = raw.get("sections")
    if not isinstance(raw_sections, list) or not raw_sections or len(raw_sections) > 60:
        raise OutlineValidationError("Outline must contain between 1 and 60 major sections.")
    persisted_canonicalization = raw.get("canonicalization")
    persisted_removed_silence: list[int] = [0] * len(raw_sections)
    persisted_collapsed_timeline: list[int] = [0] * len(raw_sections)
    if persisted_canonicalization is not None:
        if not isinstance(persisted_canonicalization, dict) or persisted_canonicalization.get("version") != 1:
            raise OutlineValidationError("Outline canonicalization provenance must use version 1.")
        for field, target in (
            ("removed_silence_nodes_by_section", persisted_removed_silence),
            ("collapsed_timeline_nodes_by_section", persisted_collapsed_timeline),
        ):
            values = persisted_canonicalization.get(field)
            if (
                not isinstance(values, list)
                or len(values) != len(raw_sections)
                or any(not isinstance(value, int) or isinstance(value, bool) or value < 0 for value in values)
            ):
                raise OutlineValidationError(
                    f"Outline canonicalization provenance field {field} must contain one non-negative count per section."
                )
            target[:] = [int(value) for value in values]
    known_ids = {int(value) for value in segment_ids}
    sections: list[dict[str, Any]] = []
    removed_silence_nodes_by_section: list[int] = []
    collapsed_timeline_nodes_by_section: list[int] = []
    flat_nodes: list[dict[str, Any]] = []
    oversized_nodes: list[ValidationIssue] = []
    pacing_nodes: list[ValidationIssue] = []
    key_point_count_issues: list[ValidationIssue] = []
    pacing_enabled = bool(
        enforce_pacing
        and (
            pacing_policy.enabled
            if transcript_segments is not None
            else policy.enforces_static_pacing
            and duration_seconds >= MIN_DURATION_FOR_STATIC_PACING
        )
    )
    for expected_section, section in enumerate(raw_sections, 1):
        if not isinstance(section, dict) or section.get("number") != expected_section:
            raise OutlineValidationError("Outline section numbers must be sequential from 1.")
        raw_nodes = section.get("nodes")
        if not isinstance(raw_nodes, list) or not raw_nodes or len(raw_nodes) > 40:
            raise OutlineValidationError(
                f"Outline section {expected_section} must contain between 1 and 40 slide-level node(s)."
            )
        section_start_value = section.get("start_seconds")
        section_end_value = section.get("end_seconds")
        # Older isolated callers supplied only node bounds.  Preserve that
        # narrow compatibility while production responses continue to carry
        # the committed section envelope explicitly.
        if section_start_value is None:
            section_start_value = raw_nodes[0].get("start_seconds") if isinstance(raw_nodes[0], dict) else None
        if section_end_value is None:
            section_end_value = raw_nodes[-1].get("end_seconds") if isinstance(raw_nodes[-1], dict) else None
        section_start = _finite(section_start_value, f"outline section {expected_section} start")
        section_end = _finite(section_end_value, f"outline section {expected_section} end")
        if section_start < 0 or section_end <= section_start or section_end > duration_seconds + TIMELINE_TOLERANCE_SECONDS:
            raise OutlineValidationError(f"Outline section {expected_section} has invalid timestamps.")
        minimum_nodes = _section_outline_node_floor(
            policy=policy,
            pacing_policy=pacing_policy,
            section_duration=section_end - section_start,
            is_final_section=expected_section == len(raw_sections),
            legacy_pacing=transcript_segments is None and policy.enforces_static_pacing,
        )
        persisted_removed_for_section = (
            persisted_removed_silence[expected_section - 1]
            + persisted_collapsed_timeline[expected_section - 1]
        )
        if len(raw_nodes) + persisted_removed_for_section < minimum_nodes:
            raise OutlineValidationError(
                f"Outline section {expected_section} must contain at least {minimum_nodes} slide-level node(s)."
            )
        canonical_nodes, silence_only_nodes_removed, collapsed_timeline_nodes = _canonicalize_outline_section_nodes(
            raw_nodes,
            section_number=expected_section,
            section_start=section_start,
            section_end=section_end,
            duration_seconds=duration_seconds,
            transcript_segments=transcript_segments,
            merge_silent_gaps=pacing_enabled,
            preserve_silence_only_nodes=pacing_enabled,
        )
        if (
            pacing_enabled
            and transcript_segments is not None
            and pacing_policy.minimum_seconds is not None
            and pacing_policy.maximum_seconds is not None
        ):
            canonical_nodes = _retime_outline_nodes_to_cadence(
                canonical_nodes,
                transcript_segments=transcript_segments,
                duration_seconds=duration_seconds,
                minimum_seconds=pacing_policy.minimum_seconds,
                maximum_seconds=pacing_policy.maximum_seconds,
                allow_short_final_tail=(
                    expected_section == len(raw_sections)
                    and abs(section_end - duration_seconds) <= TIMELINE_TOLERANCE_SECONDS
                ),
                minimum_node_count=minimum_nodes,
                maximum_key_points=policy.max_outline_points,
                preserve_bookends=policy.requires_hero_bookends,
                maximum_feasible_node_count=len(preflight[expected_section - 1]["planned_nodes"]),
                section_number=expected_section,
            )
        if not canonical_nodes:
            raise OutlineValidationError(f"Outline section {expected_section} has no source-backed nodes after timeline normalization.")
        nodes: list[dict[str, Any]] = []
        for node_index, (provider_node_id, node, start, end) in enumerate(canonical_nodes, 1):
            # IDs are internal join keys, so derive them from the validated
            # tree position instead of trusting harmless provider formatting
            # differences such as "S1-N1" or a skipped display number.
            node_id = f"{expected_section}.{node_index}"
            _text(node.get("id"), f"outline node {provider_node_id} id", minimum=3, maximum=20)
            ids = node.get("source_segment_ids")
            if transcript_segments is None:
                if not isinstance(ids, list) or not ids or len(ids) > 1000 or any(not isinstance(value, int) or value not in known_ids for value in ids):
                    raise OutlineValidationError(f"Outline node {node_id} has invalid source_segment_ids.")
                normalized_source_ids = sorted(set(int(value) for value in ids))
            else:
                # IDs are a derived projection of the transcript clock. Keep
                # the field in the provider schema for compatibility, but do
                # not let Luna's redundant list become an authority of its
                # own; the final interval is canonicalized below.
                if not isinstance(ids, list) or len(ids) > 1000:
                    raise OutlineValidationError(f"Outline node {node_id} has invalid source_segment_ids.")
                normalized_source_ids = []
            node_duration = end - start
            if node_duration > MAX_LEAF_SECONDS + TIMELINE_TOLERANCE_SECONDS:
                oversized_nodes.append(ValidationIssue(
                    node_id=node_id,
                    field="document",
                    rule=f"this outline leaf is {node_duration:.1f}s long; split it at the clearest idea boundary before 75s",
                    offending_text=node,
                ))
            key_points_raw = node.get("key_points")
            if not isinstance(key_points_raw, list) or len(key_points_raw) < policy.min_outline_points or len(key_points_raw) > policy.max_outline_points:
                key_point_count_issues.append(ValidationIssue(
                    node_id=node_id,
                    field="key_points",
                    rule=f"must contain {policy.min_outline_points} to {policy.max_outline_points} key point(s); preserve distinct source facts",
                    offending_text=key_points_raw,
                ))
                if not isinstance(key_points_raw, list):
                    key_points_raw = []
            key_points: list[str] = []
            for value in key_points_raw:
                try:
                    key_points.append(_text(value, f"outline node {node_id} key point", maximum=KEY_POINT_MAX_CHARS))
                except SchemaValidationError as exc:
                    issue = ValidationIssue(
                        node_id=node_id,
                        field="key_points",
                        rule=f"each item must be at most {KEY_POINT_MAX_CHARS} characters",
                        offending_text=value,
                    )
                    raise OutlineValidationError(
                        f"Outline node {node_id} key points must be non-empty strings of {KEY_POINT_MAX_CHARS} characters or fewer.",
                        issues=(issue,),
                    ) from exc
            narrative_role = _text(node.get("narrative_role"), f"outline node {node_id} narrative_role", maximum=40)
            if narrative_role not in {"hook", "setup", "question", "explanation", "analogy", "mechanism", "example", "implication", "recap", "transition", "closing"}:
                raise OutlineValidationError(f"Outline node {node_id} has an invalid narrative role.")
            template = _text(node.get("template"), f"outline node {node_id} template", maximum=20)
            if template not in policy.allowed_templates:
                raise OutlineValidationError(f"Outline node {node_id} has an invalid template.")
            normalized = {
                "id": node_id,
                "title": _text(node.get("title"), f"outline node {node_id} title", maximum=120),
                "start_seconds": start,
                "end_seconds": end,
                "narrative_role": narrative_role,
                "key_points": key_points,
                "speaker_note": _text(node.get("speaker_note") or "", f"outline node {node_id} speaker_note", required=False, maximum=500),
                "template": template,
                "source_segment_ids": normalized_source_ids,
            }
            nodes.append(normalized)
            flat_nodes.append(normalized)
        sections.append({
            "number": expected_section,
            "title": _text(section.get("title"), f"outline section {expected_section} title", maximum=160),
            # Keep the committed section envelope when a real silent gap
            # appears before the first spoken node or after the last one.
            "start_seconds": section_start,
            "end_seconds": section_end,
            "nodes": nodes,
        })
        removed_silence_nodes_by_section.append(silence_only_nodes_removed)
        collapsed_timeline_nodes_by_section.append(collapsed_timeline_nodes)
    if key_point_count_issues:
        if len(key_point_count_issues) == 1:
            message = f"Outline node {key_point_count_issues[0].node_id} {key_point_count_issues[0].rule}."
        else:
            message = (
                f"{len(key_point_count_issues)} outline nodes must contain {policy.min_outline_points} to "
                f"{policy.max_outline_points} key point(s); repair every listed node while preserving distinct source facts."
            )
        raise OutlineValidationError(message, issues=tuple(key_point_count_issues))
    if oversized_nodes:
        raise OutlineValidationError(
            f"{len(oversized_nodes)} outline leaves exceed the {MAX_LEAF_SECONDS:.0f}s maximum; split all oversized leaves before continuing.",
            issues=tuple(oversized_nodes),
        )
    if pacing_nodes:
        raise OutlineValidationError(
            f"{len(pacing_nodes)} outline leaves fall outside the static-image pacing window "
            f"({MIN_STATIC_IMAGE_SECONDS:.0f}-{MAX_STATIC_IMAGE_SECONDS:.0f}s).",
            issues=tuple(pacing_nodes),
        )
    if len(preflight) != len(sections):
        raise OutlineValidationError("Outline preflight and final tree must contain the same major sections.")
    for planned, section in zip(preflight, sections):
        # Preflight node counts guide the initial partition; they are not a
        # floor. The cadence-feasible minimum was checked above. A short beat
        # may be merged with an adjacent source-related beat, provided the
        # expanded node retains both facts and the resulting timeline passes
        # the transcript-bound cadence validators below.
        if (
            abs(float(planned["start_seconds"]) - float(section["start_seconds"])) > TIMELINE_TOLERANCE_SECONDS
            or abs(float(planned["end_seconds"]) - float(section["end_seconds"])) > TIMELINE_TOLERANCE_SECONDS
        ):
            raise OutlineValidationError("Outline preflight intervals must match the final tree.")
    previous_end = 0.0
    silent_gap_intervals: list[dict[str, float]] = []
    for index, node in enumerate(flat_nodes):
        start = float(node["start_seconds"])
        end = float(node["end_seconds"])
        if index == 0:
            if start > TIMELINE_TOLERANCE_SECONDS:
                if not _transcript_gap_is_silent(0.0, start, transcript_segments=transcript_segments):
                    raise OutlineValidationError("The outline must begin at the first spoken transcript segment.")
                silent_gap_intervals.append({"start_seconds": 0.0, "end_seconds": round(start, 6)})
            else:
                start = 0.0
        elif abs(start - previous_end) <= TIMELINE_TOLERANCE_SECONDS:
            start = previous_end
        elif start < previous_end:
            raise OutlineValidationError("Outline nodes may not overlap.")
        else:
            if not _transcript_gap_is_silent(previous_end, start, transcript_segments=transcript_segments):
                raise OutlineValidationError("Outline nodes may not leave a gap over spoken transcript content.")
            silent_gap_intervals.append({
                "start_seconds": round(previous_end, 6),
                "end_seconds": round(start, 6),
            })
        if index == len(flat_nodes) - 1:
            if abs(end - duration_seconds) <= TIMELINE_TOLERANCE_SECONDS:
                end = duration_seconds
            elif end < duration_seconds:
                if not _transcript_gap_is_silent(end, duration_seconds, transcript_segments=transcript_segments):
                    raise OutlineValidationError("The outline must cover the final spoken transcript segment.")
                silent_gap_intervals.append({
                    "start_seconds": round(end, 6),
                    "end_seconds": round(duration_seconds, 6),
                })
            else:
                raise OutlineValidationError("The outline ends after the audio duration.")
        node["start_seconds"] = round(start, 6)
        node["end_seconds"] = round(end, 6)
        previous_end = end
    if pacing_enabled:
        pacing_nodes.extend(
            _pacing_window_issues(
                flat_nodes,
                duration_seconds=duration_seconds,
                genre=policy.id,
                enforce_pacing=True,
                legacy_without_context=transcript_segments is None,
                transcript_segments=transcript_segments,
            )
        )
    if transcript_segments is not None:
        pacing_nodes.extend(
            _canonicalize_transcript_window_ids(
                flat_nodes,
                transcript_segments=transcript_segments,
                duration_seconds=duration_seconds,
            )
        )
        pacing_nodes.extend(
            _transcript_window_issues(
                flat_nodes,
                transcript_segments=transcript_segments,
                duration_seconds=duration_seconds,
            )
        )
    if pacing_nodes:
        raise OutlineValidationError(
            "Outline timing/context windows do not satisfy the selected frame-pacing contract.",
            issues=tuple(pacing_nodes),
        )
    for planned, section in zip(preflight, sections):
        planned["start_seconds"] = section["start_seconds"]
        planned["end_seconds"] = section["end_seconds"]
    if policy.requires_hero_bookends and len(flat_nodes) < 2:
        raise OutlineValidationError("The outline must contain a first and final bookend leaf.")
    if policy.requires_hero_bookends:
        # Hero placement is a structural contract, not an image-content fact.
        # Canonicalize it locally instead of spending another model repair on
        # a layout label; preserve every node's source facts and ordering.
        flat_nodes[0]["template"] = "hero"
        flat_nodes[-1]["template"] = "hero"
        for node in flat_nodes[1:-1]:
            if node["template"] == "hero":
                node["template"] = "split_teach"
    body_nodes = flat_nodes[1:-1] if policy.requires_hero_bookends else flat_nodes
    if policy.enforces_template_mix and len(flat_nodes) >= 10:
        _canonicalize_education_outline_template_mix(body_nodes)
        full_scene_share = sum(node["template"] == "full_scene" for node in body_nodes) / len(body_nodes)
        if not 0.10 <= full_scene_share <= 0.22:
            raise OutlineValidationError("Full-scene outline leaves must occupy 10% to 22% of a deck of ten or more leaves.")
        split_share = sum(node["template"] == "split_teach" for node in body_nodes) / len(body_nodes)
        if split_share < 0.75:
            raise OutlineValidationError("At least 75% of body outline leaves must use split_teach.")
    result = {
        "version": 1,
        "title": title,
        "transcript_language": language,
        "preflight": preflight,
        "sections": sections,
        "canonicalization": {
            "version": 1,
            "removed_silence_nodes_by_section": [
                current + previous
                for current, previous in zip(removed_silence_nodes_by_section, persisted_removed_silence)
            ],
            "collapsed_timeline_nodes_by_section": [
                current + previous
                for current, previous in zip(collapsed_timeline_nodes_by_section, persisted_collapsed_timeline)
            ],
        },
    }
    if silent_gap_intervals:
        result["silent_gap_intervals"] = silent_gap_intervals
    removed_silence_total = sum(removed_silence_nodes_by_section)
    if removed_silence_total:
        result["silence_only_nodes_removed"] = removed_silence_total
    collapsed_timeline_total = sum(collapsed_timeline_nodes_by_section)
    if collapsed_timeline_total:
        result["duplicate_timeline_nodes_collapsed"] = collapsed_timeline_total
    if transcript_sha256:
        result["transcript_sha256"] = transcript_sha256
    return result


_ARTIFACT_CUE_RE = re.compile(
    r"(?:\b(?:first|second|third|step|steps|sequence|order|hierarchy|then|next)\b|"
    r"\b(?:two|three|four|five|six|seven|eight|nine|ten|\d+)\s+(?:named\s+)?(?:stages|layers|steps|items|parts)\b|"
    r"(?:पहला|दूसरा|तीसरा|चरण|चरणों|क्रम|फिर|अगला|पहले|बाद|पदानुक्रम))",
    re.IGNORECASE,
)
_SPLIT_SEQUENCE_CUE_RE = re.compile(
    r"(?:\b(?:first|second|third|step|steps|sequence|order|then|next)\b|"
    r"\b(?:two|three|four|five|six|seven|eight|nine|ten|\d+)\s+(?:named\s+)?(?:stages|layers|steps|items|parts)\b|"
    r"(?:पहला|दूसरा|तीसरा|चरण|चरणों|क्रम|फिर|अगला|पहले|बाद))",
    re.IGNORECASE,
)
_PLACEHOLDER_RE = re.compile(r"^(?:none|n/?a|tbd|todo|placeholder|generic|text|default|same)$", re.IGNORECASE)
_CORNER_REGION_RE = re.compile(r"(?:top[- ]left|top[- ]right|bottom[- ]left|bottom[- ]right|upper[- ]left|upper[- ]right|corner|default)", re.IGNORECASE)
QUANTITY_KIND_DEVICE_RULES: dict[str, dict[str, str]] = {
    "identity": {
        "device": "identity_label",
        "instruction": "a direct scene-native label or callout naming the real subject",
    },
    "spatial_position": {
        "device": "spatial_scale",
        "instruction": "a ruler, axis, boundary, or anchored spatial scale showing position",
    },
    "duration": {
        "device": "timekeeper",
        "instruction": "a clock, timer, stopwatch, or posted cycle-time marker showing elapsed time; never a ruler",
    },
    "proportion": {
        "device": "relative_amount",
        "instruction": "a proportional band, fill level, or visibly counted relative share; show parts or ratio, not a bare label",
    },
    "rate": {
        "device": "rate_trace",
        "instruction": "a slope, gradient, or rate trace carrying both compared units",
    },
    "count": {
        "device": "count_marker",
        "instruction": "counted real objects, grouped marks, or a scene-native tally",
    },
    "temperature": {
        "device": "thermal_scale",
        "instruction": "a thermometer, thermal scale, or heat-state gauge",
    },
    "angle": {
        "device": "angle_arc",
        "instruction": "an anchored angle arc, protractor, or geometric intersection marker",
    },
    "time_point": {
        "device": "date_marker",
        "instruction": "a timeline position or date plaque anchored to the event",
    },
    "sequence": {
        "device": "ordered_chain",
        "instruction": "an ordered chain with connected stages in source order",
    },
}
QUANTITY_KINDS = tuple(QUANTITY_KIND_DEVICE_RULES)
_ARTIFACT_KINDS = {"none", "sequence", "hierarchy", "named_items"}


def _plan_issue(node_id: str, field: str, rule: str, offending: Any) -> PlanValidationError:
    return PlanValidationError(
        f"Slide {node_id} {field} failed the visual contract: {rule}.",
        issues=(ValidationIssue(node_id, field, rule, offending),),
    )


def _canonical_phrase(value: Any) -> str:
    return re.sub(r"\s+", " ", str(value or "").strip()).casefold()


def _default_description(heading: str, language: str) -> str:
    clean_heading = re.sub(r"[.!?।]+$", "", str(heading or "").strip())
    if language == "hindi":
        return f"यह स्लाइड {clean_heading} की मुख्य बात समझाती है।"
    return f"This slide explains {clean_heading}."


def _normalise_description(raw: Any, *, heading: str, language: str, node_id: str,
                           require_declarative: bool = True) -> str:
    """Guarantee one readable bridge line between the heading and bullets."""

    candidate = re.sub(r"\s+", " ", str(raw or "").strip())
    if language == "hindi":
        # Hindi display text uses Devanagari. ``UV`` is a common
        # source-faithful technical abbreviation, but it is not allowed in a
        # description (the explicit-notation exception belongs to diegetic
        # annotations), so translate this known token at the display boundary.
        candidate = re.sub(r"\bUV\b", "पराबैंगनी", candidate, flags=re.IGNORECASE)
    if not candidate:
        candidate = _default_description(heading, language)
    # A provider may omit terminal punctuation, but it may not turn the
    # bridge into a second paragraph or a second sentence.
    # Common person/title abbreviations are not sentence boundaries.  The
    # provider is allowed to preserve a source-backed name such as ``Dr.
    # Harwell`` while the description remains one sentence.
    sentence_probe = re.sub(
        r"\b(?:Dr|Mr|Mrs|Ms|Prof|Sr|Jr)\.(?=\s|$)",
        "",
        candidate,
        flags=re.IGNORECASE,
    )
    # Hindi source copy often preserves initials as dotted Devanagari tokens,
    # for example ``एम. एम. हिदायतुल्लाह``.  Those dots are name-internal
    # punctuation, not sentence boundaries.  Protect a short dotted
    # Devanagari initial sequence before applying the generic boundary check;
    # the returned candidate remains unchanged.
    sentence_probe = re.sub(
        r"(?<!\S)(?:[\u0900-\u097F]{1,3}\.\s*)+(?=[\u0900-\u097F])",
        lambda match: match.group(0).replace(".", "\uFFF0"),
        sentence_probe,
    )
    sentence_breaks = re.search(r"[.!?।](?:\s+|$)", sentence_probe)
    if sentence_breaks and sentence_breaks.end() < len(sentence_probe):
        raise _plan_issue(
            node_id,
            "on_image_text.description",
            "must be one single-sentence bridge line directly below the heading",
            candidate,
        )
    if not re.search(r"[.!?।]$", candidate):
        candidate += "।" if language == "hindi" else "."
    try:
        return _validate_visible_language(
            candidate,
            language,
            f"slide {node_id} on_image_text.description",
            require_declarative=require_declarative,
        )
    except (PlanValidationError, SchemaValidationError) as exc:
        if isinstance(exc, PlanValidationError):
            raise
        raise _plan_issue(node_id, "on_image_text.description", str(exc), candidate) from exc


_HINDI_NUMBER_VALUES = {
    "शून्य": 0, "एक": 1, "दो": 2, "तीन": 3, "चार": 4,
    "पाँच": 5, "पांच": 5, "छः": 6, "छह": 6, "छे": 6, "सात": 7,
    "आठ": 8, "नौ": 9, "दस": 10, "ग्यारह": 11, "बारह": 12,
    "तेरह": 13, "चौदह": 14, "पंद्रह": 15, "सोलह": 16, "सत्रह": 17,
    "अठारह": 18, "उन्नीस": 19, "बीस": 20, "इक्कीस": 21, "बाईस": 22,
    "तेईस": 23, "चौबीस": 24, "पच्चीस": 25, "छब्बीस": 26, "सत्ताईस": 27,
    "अट्ठाईस": 28, "अट्ठाइस": 28, "उनतीस": 29, "तीस": 30, "इकतीस": 31,
    "बत्तीस": 32, "तैंतीस": 33, "चौंतीस": 34, "पैंतीस": 35, "छत्तीस": 36,
    "सैंतीस": 37, "अड़तीस": 38, "उनतालीस": 39, "चालीस": 40, "इकतालीस": 41,
    "बयालीस": 42, "तैंतालीस": 43, "चवालीस": 44, "चौवालीस": 44, "पैंतालीस": 45,
    "छियालीस": 46, "सैंतालीस": 47, "अड़तालीस": 48, "उनचास": 49, "पचास": 50,
    "इक्यावन": 51, "बावन": 52, "तिरपन": 53, "चौवन": 54, "पचपन": 55,
    "छप्पन": 56, "सत्तावन": 57, "अट्ठावन": 58, "उनसठ": 59, "साठ": 60,
    "इकसठ": 61, "बासठ": 62, "तिरसठ": 63, "चौंसठ": 64, "पैंसठ": 65,
    "छियासठ": 66, "सड़सठ": 67, "अड़सठ": 68, "उनहत्तर": 69, "सत्तर": 70,
    "इकहत्तर": 71, "बहत्तर": 72, "तिहत्तर": 73, "चौहत्तर": 74, "पचहत्तर": 75,
    "छिहत्तर": 76, "सतहत्तर": 77, "अठहत्तर": 78, "उन्नासी": 79, "अस्सी": 80,
    "इक्यासी": 81, "बयासी": 82, "तिरासी": 83, "चौरासी": 84, "पचासी": 85,
    "छियासी": 86, "सतासी": 87, "अट्ठासी": 88, "नवासी": 89, "नब्बे": 90,
    "इक्यानबे": 91, "बानबे": 92, "तिरानबे": 93, "चौरानबे": 94, "पचानबे": 95,
    "छियानबे": 96, "सत्तानबे": 97, "निन्यानबे": 98, "सौ": 100, "हजार": 1000,
    "लाख": 100000, "करोड़": 10000000,
}
_ENGLISH_NUMBER_VALUES = {
    "zero": 0, "one": 1, "two": 2, "three": 3, "four": 4, "five": 5,
    "six": 6, "seven": 7, "eight": 8, "nine": 9, "ten": 10, "eleven": 11,
    "twelve": 12, "thirteen": 13, "fourteen": 14, "fifteen": 15, "sixteen": 16,
    "seventeen": 17, "eighteen": 18, "nineteen": 19, "twenty": 20,
    "thirty": 30, "forty": 40, "fifty": 50, "sixty": 60, "seventy": 70,
    "eighty": 80, "ninety": 90, "hundred": 100, "thousand": 1000,
}
_MEASUREMENT_UNIT_ALIASES = (
    (re.compile(r"^(?:किलोमीटर(?:ों)?|किमी|kilometers?|kilometres?|km)$", re.IGNORECASE), "kilometer"),
    (re.compile(r"^(?:मीटर(?:ों)?|meters?|metres?|m)$", re.IGNORECASE), "meter"),
    (re.compile(r"^(?:प्रतिशत|percent|%)$", re.IGNORECASE), "percent"),
    (re.compile(r"^(?:डिग्री|degrees?|सेल्सियस|°\s*[CFK])$", re.IGNORECASE), "degree"),
    (re.compile(r"^(?:सेकंड|सेकेण्ड|seconds?|s)$", re.IGNORECASE), "second"),
    (re.compile(r"^(?:मिनट|minutes?|min)$", re.IGNORECASE), "minute"),
    (re.compile(r"^(?:घंट(?:ा|े|ों)?|घण्ट(?:ा|े|ों)?|hours?|h|hr|hrs)$", re.IGNORECASE), "hour"),
    (re.compile(r"^(?:दिन|days?)$", re.IGNORECASE), "day"),
    (re.compile(r"^(?:वर्ष|साल|years?)$", re.IGNORECASE), "year"),
    (re.compile(r"^(?:परतें?|layers?)$", re.IGNORECASE), "layer"),
    (re.compile(r"^(?:स्तर|levels?)$", re.IGNORECASE), "level"),
    (re.compile(r"^(?:चरण|steps?)$", re.IGNORECASE), "step"),
    (re.compile(r"^°$", re.IGNORECASE), "degree"),
)
_DEVANAGARI_DIGIT_TRANSLATION = str.maketrans("०१२३४५६७८९", "0123456789")


def ascii_digits(value: Any) -> str:
    """Return visible text with all numeric glyphs in ASCII digits."""

    return str(value or "").translate(_DEVANAGARI_DIGIT_TRANSLATION)


def _parse_number_words(value: str) -> float | None:
    text = ascii_digits(value).strip()
    if re.fullmatch(r"[-+]?[0-9]+(?:[.,][0-9]+)?", text):
        try:
            return float(text.replace(",", ""))
        except ValueError:
            return None
    tokens = [token for token in re.split(r"[\s-]+", text.casefold()) if token and token != "and"]
    if not tokens:
        return None
    if tokens[0] in {"डेढ़", "dedh"} and len(tokens) == 1:
        return 1.5
    if tokens[0] in {"ढाई", "अढ़ाई", "adhai"} and len(tokens) == 1:
        return 2.5
    if tokens[0] in {"साढ़े", "साड़े", "saadhe", "sadhe"} and len(tokens) > 1:
        base = _parse_number_words(" ".join(tokens[1:]))
        return base + 0.5 if base is not None else None
    if tokens[0] in {"माइनस", "minus", "negative"} and len(tokens) > 1:
        base = _parse_number_words(" ".join(tokens[1:]))
        return -base if base is not None else None
    values = {**_ENGLISH_NUMBER_VALUES, **_HINDI_NUMBER_VALUES}
    if any(token not in values for token in tokens):
        return None
    total = 0.0
    current = 0.0
    for token in tokens:
        number = float(values[token])
        if number in {100.0, 1000.0, 100000.0, 10000000.0}:
            current = max(current, 1.0) * number
            total += current if number >= 1000 else 0.0
            if number >= 1000:
                current = 0.0
        else:
            current += number
    return total + current


def _measurement_signature(value: Any) -> tuple[float, str] | None:
    match = next(iter(_quantity_matches(MEASUREMENT_VALUE_RE, str(value or ""))), None)
    if match is None:
        return None
    phrase = match.group(0).strip()
    unit_match = re.search(_MEASUREMENT_UNIT, phrase, flags=re.IGNORECASE)
    if unit_match is None:
        return None
    number = _parse_number_words(phrase[:unit_match.start()])
    if number is None:
        return None
    unit_text = unit_match.group(0).strip()
    unit = next(
        (canonical for pattern, canonical in _MEASUREMENT_UNIT_ALIASES if pattern.fullmatch(unit_text)),
        unit_text.casefold(),
    )
    return (round(number, 6), unit)


def _quantity_matches(pattern: re.Pattern[str], source: str) -> Iterable[re.Match[str]]:
    """Match whole source terms, including scripts with combining marks."""

    def continues_word(char: str) -> bool:
        return char.isalnum() or char == "_" or unicodedata.category(char).startswith("M")

    for match in pattern.finditer(source):
        if match.start() and continues_word(source[match.start() - 1]):
            continue
        if match.end() < len(source) and continues_word(source[match.end()]):
            continue
        yield match


def _measurement_values(text: Any) -> list[str]:
    """Return unique number+unit values, collapsing equivalent spellings."""

    values: list[str] = []
    seen: set[tuple[str, Any]] = set()
    for match in _quantity_matches(MEASUREMENT_VALUE_RE, str(text or "")):
        value = _canonical_phrase(match.group(0))
        if not value:
            continue
        signature = _measurement_signature(value)
        key = ("signature", signature) if signature is not None else ("text", value)
        if key not in seen:
            seen.add(key)
            values.append(value)
    return values


def _missing_measurement_values(required: Iterable[str], annotation_text: str) -> list[str]:
    available_text = _canonical_phrase(annotation_text)
    available_signatures = {
        signature for signature in (_measurement_signature(value) for value in _measurement_values(annotation_text))
        if signature is not None
    }
    missing: list[str] = []
    for value in required:
        canonical = _canonical_phrase(value)
        signature = _measurement_signature(canonical)
        present = (
            canonical in available_text
            if signature is None
            else signature in available_signatures
        )
        if not present:
            missing.append(value)
    return missing


_QUANTITY_NUMBER_TOKEN = rf"(?:[-+]?[0-9०-९]+(?:[.,][0-9०-९]+)?|{_NUMBER_WORD})"
_RATE_VALUE_RE = re.compile(
    rf"(?P<left>{_QUANTITY_NUMBER_TOKEN}\s*{_MEASUREMENT_UNIT})\s*"
    rf"(?:per|प्रति|हर)\s*(?P<right>(?:{_QUANTITY_NUMBER_TOKEN}\s*)?{_MEASUREMENT_UNIT})",
    re.IGNORECASE,
)
_DATE_POINT_RE = re.compile(
    r"(?<!\w)(?:(?:सन\s*)?[0-9०-९]{3,4}\s*(?:बीसीई|ईसा\s+पूर्व|ईस्वी|BCE|BC|CE|AD)|"
    r"(?:in|सन)\s*[0-9०-९]{3,4})(?!\w)",
    re.IGNORECASE,
)
_CLOCK_TIME_RE = re.compile(
    r"(?<!\w)[0-9०-९]{1,2}:[0-9०-९]{2}\s*(?:a\.m\.|p\.m\.|am|pm)(?!\w)",
    re.IGNORECASE,
)
_QUALITATIVE_PROPORTION_RE = re.compile(
    r"(?<!\w)(?:most|mostly|majority|minority|half|halves|many|few|"
    r"ज्यादातर|अधिकांश|बहुसंख्यक|अल्पसंख्यक|आधे|आधा|कई|कम)(?!\w)",
    re.IGNORECASE,
)
_COUNT_NUMBER_TOKEN = (
    r"(?:[-+]?[0-9०-९]+(?:[.,][0-9०-९]+)?|two|three|four|five|six|seven|eight|nine|ten|"
    r"twelve|twenty|thirty|forty|fifty|ninety|hundred|thousand|दो|तीन|चार|पाँच|पांच|"
    r"छः|छह|सात|आठ|नौ|दस|बारह|बीस|तीस|चालीस|पचास|सौ|हजार|हज़ार|कई|अनेक|कई)")
_COUNT_NOUN_RE = re.compile(
    rf"(?<!\w){_COUNT_NUMBER_TOKEN}\s+(?:[A-Za-z\u0900-\u097f-]+\s+){{0,2}}"
    r"(?:cities?|towns?|settlements?|objects?|items?|stages?|steps?|groups?|parts?|"
    r"people|reasons?|factors?|samples?|molecules?|paths?|streams?|layers?|levels?|"
    r"spears?|knives?|hunters?|warriors?|stones?|children?|tools?|eyes?|"
    r"नगरों?|शहरों?|बस्तियों?|वस्तुओं?|चीजों?|चीज़ों?|चरणों?|कदमों?|समूहों?|"
    r"हिस्सों?|लोगों?|कारणों?|कारकों?|नमूनों?|अणुओं?|पथों?|धाराओं?|परतों?|स्तरों?)(?!\w)",
    re.IGNORECASE,
)
_DURATION_UNITS = {"second", "minute", "hour", "day", "year"}
_SPATIAL_UNITS = {"kilometer", "meter"}
_STRUCTURAL_COUNT_UNITS = {"layer", "level", "step"}
_TEMPERATURE_CUES = (
    "temperature", "thermal", "heat", "hot", "cold", "degree c", "celsius",
    "तापमान", "गर्मी", "ठंड", "ऊष्मा", "सेल्सियस", "गिरावट",
)
_ANGLE_CUES = (
    "angle", "degree angle", "intersection", "grid", "geometry", "arc", "कोण",
    "ग्रिड", "डिग्री", "चौराहा", "प्रतिच्छेद", "ज्यामिति", "काटते", "काटना",
)


@dataclass(frozen=True)
class QuantityRequirement:
    """One source quantity and the device family that can honestly show it."""

    value: str
    kind: str
    device: str
    signature: tuple[float, str] | None = None


def _quantity_kind_for_measurement(phrase: str, source_text: str) -> str:
    """Classify a quantity from its unit and nearby source meaning."""

    signature = _measurement_signature(phrase)
    unit = signature[1] if signature is not None else ""
    lowered = source_text.casefold()
    if unit in _DURATION_UNITS:
        return "duration"
    if unit == "percent":
        return "proportion"
    if unit in _SPATIAL_UNITS:
        return "spatial_position"
    if unit in _STRUCTURAL_COUNT_UNITS:
        return "count"
    if unit == "degree":
        phrase_lowered = str(phrase or "").casefold()
        phrase_start = lowered.find(phrase_lowered)
        if phrase_start < 0:
            local_context = lowered
        else:
            local_context = lowered[max(0, phrase_start - 48):min(len(lowered), phrase_start + len(phrase_lowered) + 48)]
        explicit_temperature_unit = bool(re.search(r"°\s*[cfk]\b", phrase_lowered))
        has_temperature_context = explicit_temperature_unit or any(cue in local_context for cue in _TEMPERATURE_CUES)
        if any(cue in local_context for cue in _ANGLE_CUES) and not has_temperature_context:
            return "angle"
        return "temperature"
    return "identity"


def _quantity_requirement_device(kind: str) -> str:
    try:
        return QUANTITY_KIND_DEVICE_RULES[kind]["device"]
    except KeyError as exc:
        raise ValueError(f"unknown quantity kind: {kind}") from exc


def _quantity_requirements(text: Any) -> list[QuantityRequirement]:
    """Extract the real quantity kinds present in source-facing slide text.

    Detection is unit/meaning based. The annotation's declared kind is never
    used to manufacture a requirement, which prevents the planner from
    escaping a wrong device by naming it differently.
    """

    source = ascii_digits(str(text or ""))
    requirements: list[QuantityRequirement] = []
    occupied: list[tuple[int, int]] = []

    def overlaps(start: int, end: int) -> bool:
        return any(start < prior_end and end > prior_start for prior_start, prior_end in occupied)

    def append(value: str, kind: str, signature: tuple[float, str] | None = None) -> None:
        canonical = _canonical_phrase(value)
        key = (kind, signature, canonical if signature is None else "")
        if any((item.kind, item.signature, _canonical_phrase(item.value) if item.signature is None else "") == key for item in requirements):
            return
        requirements.append(QuantityRequirement(
            value=ascii_digits(value).strip(), kind=kind,
            device=_quantity_requirement_device(kind), signature=signature,
        ))

    for match in _quantity_matches(_RATE_VALUE_RE, source):
        left = match.group("left")
        signature = _measurement_signature(left)
        if signature is not None:
            append(match.group(0), "rate", signature)
            occupied.append(match.span())

    for match in _quantity_matches(MEASUREMENT_VALUE_RE, source):
        if overlaps(*match.span()):
            continue
        phrase = match.group(0).strip()
        signature = _measurement_signature(phrase)
        if signature is None:
            continue
        append(phrase, _quantity_kind_for_measurement(phrase, source), signature)
        occupied.append(match.span())

    for match in _quantity_matches(_DATE_POINT_RE, source):
        if overlaps(*match.span()):
            continue
        append(match.group(0), "time_point")
        occupied.append(match.span())

    for match in _quantity_matches(_CLOCK_TIME_RE, source):
        if overlaps(*match.span()):
            continue
        append(match.group(0), "time_point")
        occupied.append(match.span())

    for match in _quantity_matches(_COUNT_NOUN_RE, source):
        if overlaps(*match.span()):
            continue
        append(match.group(0), "count")
        occupied.append(match.span())

    for match in _quantity_matches(_QUALITATIVE_PROPORTION_RE, source):
        if overlaps(*match.span()):
            continue
        append(match.group(0), "proportion")
        occupied.append(match.span())

    return requirements


def _quantity_source_text(slide: dict[str, Any]) -> str:
    """Return only source-facing fields used to derive quantity obligations."""

    continuity = slide.get("cinematic_continuity")
    if isinstance(continuity, dict) and "source_window_text" in continuity:
        return str(continuity["source_window_text"])

    on_image = slide.get("on_image_text") if isinstance(slide.get("on_image_text"), dict) else {}
    claim_statements = slide.get("claim_statements") if isinstance(slide.get("claim_statements"), list) else []
    return " ".join(
        str(value or "")
        for value in (
            slide.get("topic"), on_image.get("heading"), on_image.get("description"),
            *(on_image.get("key_points") or []), *claim_statements,
        )
    )


def _annotation_matches_quantity(annotation: dict[str, Any], requirement: QuantityRequirement) -> bool:
    text = ascii_digits(" ".join((str(annotation.get("label") or ""), str(annotation.get("detail") or ""))))
    if requirement.signature is not None:
        return requirement.signature in {
            signature for signature in (_measurement_signature(value) for value in _measurement_values(text))
            if signature is not None
        }
    pattern = re.compile(re.escape(_canonical_phrase(requirement.value)), re.IGNORECASE)
    return any(_quantity_matches(pattern, _canonical_phrase(text)))


def _quantity_contract_issues(slide: dict[str, Any], annotations: list[dict[str, Any]]) -> list[ValidationIssue]:
    """Check source quantities, annotation kinds, and required device families."""

    node_id = str(slide.get("outline_node_id") or slide.get("number") or "unknown")
    requirements = _quantity_requirements(_quantity_source_text(slide))
    issues: list[ValidationIssue] = []
    matched_annotation_indexes: set[int] = set()
    for requirement in requirements:
        candidates = [
            (index, annotation)
            for index, annotation in enumerate(annotations)
            if _annotation_matches_quantity(annotation, requirement)
        ]
        if not candidates:
            issues.append(ValidationIssue(
                node_id, "diegetic_annotations",
                f"source quantity {requirement.value!r} requires quantity_kind={requirement.kind} with device={requirement.device}",
                {"quantity": requirement.value, "kind": requirement.kind, "device": requirement.device, "annotations": annotations},
            ))
            continue
        valid = [
            (index, annotation) for index, annotation in candidates
            if annotation.get("quantity_kind") == requirement.kind and annotation.get("device") == requirement.device
        ]
        if not valid:
            issues.append(ValidationIssue(
                node_id, "diegetic_annotations",
                f"source quantity {requirement.value!r} requires quantity_kind={requirement.kind} with device={requirement.device}; a drawing shape is not a substitute",
                {"quantity": requirement.value, "required_kind": requirement.kind, "required_device": requirement.device, "candidates": [item for _index, item in candidates]},
            ))
        else:
            matched_annotation_indexes.add(valid[0][0])

    for index, annotation in enumerate(annotations):
        kind = str(annotation.get("quantity_kind") or "")
        if kind == "identity":
            continue
        if index not in matched_annotation_indexes and not any(_annotation_matches_quantity(annotation, requirement) for requirement in requirements):
            issues.append(ValidationIssue(
                node_id, f"diegetic_annotations[{index + 1}]",
                "a non-identity quantity annotation must correspond to a source quantity",
                annotation,
            ))
    return issues


_HINDI_QUANTITY_DETAIL_LABELS = {
    "spatial_position": "स्थान माप",
    "duration": "समय माप",
    "proportion": "अनुपात",
    "rate": "परिवर्तन दर",
    "count": "गिनती संकेत",
    "temperature": "तापमान माप",
    "angle": "कोण माप",
    "time_point": "समय-बिंदु",
    "sequence": "क्रम संकेत",
    "identity": "पहचान लेबल",
}


def _derived_annotation_label(*, slide: dict[str, Any], node_id: str,
                              language: str, preferred: Any = None) -> str:
    """Choose a validated source-facing label for a deterministic annotation."""

    on_image = slide.get("on_image_text") if isinstance(slide.get("on_image_text"), dict) else {}
    candidates = [
        preferred,
        on_image.get("heading"),
        slide.get("topic"),
        *(on_image.get("key_points") or []),
    ]
    for candidate in candidates:
        label = ascii_digits(str(candidate or "").strip())[:120].rstrip()
        if not label or _PLACEHOLDER_RE.fullmatch(label):
            continue
        try:
            normalized = _validate_visible_language(
                label,
                language,
                f"slide {node_id} derived annotation label",
                allow_technical_annotation=True,
            )
        except PlanValidationError:
            continue
        if normalized and not _PLACEHOLDER_RE.fullmatch(normalized):
            return normalized
    return "विषय" if language == "hindi" else "Source subject"


def _derived_identity_annotation(*, slide: dict[str, Any], node_id: str,
                                  language: str, preferred_label: Any = None) -> dict[str, str]:
    """Build the minimum source-backed annotation required by full_scene."""

    label = _derived_annotation_label(
        slide=slide, node_id=node_id, language=language, preferred=preferred_label,
    )
    if language == "hindi":
        detail = f"स्रोत-आधारित पहचान लेबल: {label}"
    else:
        detail = f"Source-backed identity label: {label}"
    # Validate the generated display strings here so this fallback cannot
    # replace one provider error with a second language-contract error.
    label = _validate_visible_language(
        label, language, f"slide {node_id} derived annotation label",
        allow_technical_annotation=True,
    )
    detail = _validate_visible_language(
        detail, language, f"slide {node_id} derived annotation detail",
        allow_technical_annotation=True,
    )
    return {
        "quantity_kind": "identity",
        "device": "identity_label",
        "label": label,
        "detail": detail,
    }


def _derived_quantity_annotation(*, requirement: QuantityRequirement,
                                 node_id: str, language: str) -> dict[str, str]:
    """Build an exact-value annotation when Luna omits one from full_scene."""

    value = ascii_digits(requirement.value).strip()
    if language == "hindi":
        detail_label = _HINDI_QUANTITY_DETAIL_LABELS.get(requirement.kind, "माप")
        detail = f"{value} का स्रोत-आधारित {detail_label}"
    else:
        detail = f"Source-backed {requirement.kind.replace('_', ' ')}: {value}"
    label = _validate_visible_language(
        value, language, f"slide {node_id} derived quantity label",
        allow_technical_annotation=True,
    )
    detail = _validate_visible_language(
        detail, language, f"slide {node_id} derived quantity detail",
        allow_technical_annotation=True,
    )
    return {
        "quantity_kind": requirement.kind,
        "device": requirement.device,
        "label": label,
        "detail": detail,
    }


def _repair_required_annotation_input(*, raw: Any, slide: dict[str, Any],
                                      node_id: str, template: str,
                                      language: str,
                                      require_annotation: bool = True) -> Any:
    """Repair only provider omissions that are deterministically source-backed.

    The provider schema cannot express "minItems for full_scene only" without
    forcing optional hero/split metadata to be non-empty.  Keep that schema
    flexible, but make the shared validator boundary total: a full_scene can
    never enter the contract with an empty annotation list.  Quantity entries
    are derived only from values already present in source-facing fields.
    Other malformed/non-identity entries still go through the normal strict
    validator and remain visible as actionable errors.
    """

    if template not in {"full_scene", "hero"}:
        return raw
    if raw is None:
        raw = []
    if not require_annotation and not isinstance(raw, list):
        return raw
    requirements = _quantity_requirements(_quantity_source_text(slide))
    if isinstance(raw, list) and not raw:
        if requirements:
            try:
                return [
                    _derived_quantity_annotation(
                        requirement=requirement, node_id=node_id, language=language,
                    )
                    for requirement in requirements
                ]
            except PlanValidationError:
                # A source quantity written in an unsupported mixed form must
                # still be diagnosed by the quantity contract below; ensure it
                # cannot re-surface as the old empty-list error.
                return [_derived_identity_annotation(slide=slide, node_id=node_id, language=language)]
        if template == "full_scene" and require_annotation:
            return [_derived_identity_annotation(slide=slide, node_id=node_id, language=language)]
        # A qualitative hero is allowed to have no annotation. Only a hero
        # carrying a source quantity is required to receive the derived
        # quantity entry above.
        return raw
    if not isinstance(raw, list):
        return raw

    repaired = []
    for item in raw:
        if not isinstance(item, dict):
            repaired.append(item)
            continue
        kind = str(item.get("quantity_kind") or "").strip().casefold()
        if kind == "identity":
            try:
                _validate_visible_language(
                    str(item.get("label") or ""), language,
                    f"slide {node_id} annotation label",
                    allow_technical_annotation=True,
                )
                _validate_visible_language(
                    str(item.get("detail") or ""), language,
                    f"slide {node_id} annotation detail",
                    allow_technical_annotation=True,
                )
                if _PLACEHOLDER_RE.fullmatch(str(item.get("label") or "").strip()) or _PLACEHOLDER_RE.fullmatch(str(item.get("detail") or "").strip()):
                    raise PlanValidationError("identity annotation contains a placeholder")
            except PlanValidationError:
                repaired.append(_derived_identity_annotation(
                    slide=slide, node_id=node_id, language=language,
                    preferred_label=item.get("label"),
                ))
                continue
        repaired.append(item)

    # Remove unsupported non-identity marks before filling any omissions. A
    # provider may invent a second measurement (for example, ``400 km`` when
    # the visible claim only says ``100 km``); that mark has no source-backed
    # meaning and must never survive into either plan.md or images.json.
    # Identity labels remain allowed on qualitative slides.
    source_backed: list[Any] = []
    for item in repaired:
        if not isinstance(item, dict):
            source_backed.append(item)
            continue
        kind = str(item.get("quantity_kind") or "").strip().casefold()
        if kind == "identity":
            source_backed.append(item)
            continue
        matching_requirements = [
            requirement for requirement in requirements
            if _annotation_matches_quantity(item, requirement)
        ]
        if not matching_requirements:
            continue
        requirement = matching_requirements[0]
        if (
            item.get("quantity_kind") == requirement.kind
            and item.get("device") == requirement.device
        ):
            source_backed.append(item)
        else:
            try:
                source_backed.append(_derived_quantity_annotation(
                    requirement=requirement, node_id=node_id, language=language,
                ))
            except PlanValidationError:
                source_backed.append(item)
    repaired = source_backed

    # If Luna supplied an otherwise valid list but omitted a source quantity,
    # append only the exact missing requirement. An identity annotation is a
    # fallback for qualitative slides; when its text is the only place a
    # source quantity appears, replace that fallback with the exact required
    # device.
    for requirement in requirements:
        matching_indexes = [
            index for index, item in enumerate(repaired)
            if isinstance(item, dict) and _annotation_matches_quantity(item, requirement)
        ]
        if not matching_indexes:
            try:
                repaired.append(_derived_quantity_annotation(
                    requirement=requirement, node_id=node_id, language=language,
                ))
            except PlanValidationError:
                # Preserve the original list so the subsequent validator emits
                # its precise source-quantity issue.
                pass
            continue
        if any(
            isinstance(repaired[index], dict)
            and repaired[index].get("quantity_kind") == requirement.kind
            and repaired[index].get("device") == requirement.device
            for index in matching_indexes
        ):
            continue
        identity_index = next(
            (
                index for index in matching_indexes
                if isinstance(repaired[index], dict)
                and str(repaired[index].get("quantity_kind") or "") == "identity"
            ),
            None,
        )
        if identity_index is not None:
            try:
                repaired[identity_index] = _derived_quantity_annotation(
                    requirement=requirement, node_id=node_id, language=language,
                )
            except PlanValidationError:
                # Preserve the original list so the subsequent validator emits
                # its precise source-quantity issue.
                pass
    if template == "full_scene" and require_annotation and not repaired:
        repaired.append(_derived_identity_annotation(
            slide=slide, node_id=node_id, language=language,
        ))
    return repaired


_KEYWORD_STOPWORDS = {
    "a", "an", "and", "are", "as", "at", "by", "for", "from", "in", "is", "it", "of", "on", "or", "the", "this", "to", "with",
    "एक", "और", "का", "के", "की", "को", "में", "पर", "से", "यह", "वह", "वे", "इस", "आज", "है", "हैं", "होने", "न", "नहीं",
    "क्या", "क्यों", "कैसे", "कब", "कहाँ", "कहां", "कौन", "किस", "किसे", "किसका", "किसकी", "किसके",
}
_KEYWORD_TOKEN_RE = re.compile(r"[\u0900-\u097f]+(?:[-‑–—][\u0900-\u097f]+)*|[A-Za-z0-9]+(?:[-‑–—][A-Za-z0-9]+)*")
_KEYWORD_NUMBER_ONLY_RE = re.compile(r"^[-+0-9.,%°\s]+$")


def _keyword_is_numeric_only(value: Any) -> bool:
    return bool(_KEYWORD_NUMBER_ONLY_RE.fullmatch(ascii_digits(str(value or "")).strip()))


def _derive_keyword_from_claim(value: str) -> str:
    """Select one short, contiguous keyword when Luna's metadata drifts."""

    tokens = _KEYWORD_TOKEN_RE.findall(value)
    for token in tokens:
        if token.casefold() not in _KEYWORD_STOPWORDS and len(token) >= 2 and not _keyword_is_numeric_only(token):
            return token
    return tokens[0] if tokens else value[:80]


def _derive_distinct_keywords(values: list[str]) -> list[str]:
    """Select distinct contiguous keywords for a locked claim projection."""

    selected: list[str] = []
    used: set[str] = set()
    for value in values:
        tokens = _KEYWORD_TOKEN_RE.findall(value)
        candidates = [
            token for token in tokens
            if token.casefold() not in _KEYWORD_STOPWORDS and len(token) >= 2 and not _keyword_is_numeric_only(token)
        ]
        candidates.extend(
            " ".join(tokens[index:index + 2])
            for index in range(max(0, len(tokens) - 1))
        )
        candidates.append(value[:80].strip())
        keyword = next(
            (candidate for candidate in candidates if candidate and _canonical_phrase(candidate) not in used),
            _derive_keyword_from_claim(value),
        )
        selected.append(keyword[:80])
        used.add(_canonical_phrase(keyword))
    return selected


def _requires_embedded_artifact(slide: dict[str, Any]) -> bool:
    on_image = slide.get("on_image_text") if isinstance(slide.get("on_image_text"), dict) else {}
    context = " ".join(
        str(value or "")
        for value in (
            slide.get("topic"), slide.get("narrative_purpose"), slide.get("scene_subject"),
            on_image.get("heading"), *(on_image.get("key_points") or []),
        )
    )
    return bool(_ARTIFACT_CUE_RE.search(context) or "→" in context or "->" in context)


def _requires_split_sequence_artifact(slide: dict[str, Any]) -> bool:
    """Only require a chain when the split slide actually teaches an order."""

    on_image = slide.get("on_image_text") if isinstance(slide.get("on_image_text"), dict) else {}
    context = " ".join(
        str(value or "")
        for value in (
            slide.get("topic"), slide.get("narrative_purpose"), slide.get("scene_subject"),
            on_image.get("heading"), *(on_image.get("key_points") or []),
        )
    )
    return bool(_SPLIT_SEQUENCE_CUE_RE.search(context) or "→" in context or "->" in context)


def _requires_hero_annotation(slide: dict[str, Any]) -> bool:
    """Require a factual scene mark only when a hero claim names a quantity.

    ``hero`` is the opening/closing frame and may legitimately summarize a
    process without carrying a diagram.  The hard annotation contract belongs
    to ``full_scene``; for hero, only an explicit number+unit warrants a
    content mark.  Broad cues such as ``process`` or ``layer`` made valid
    closing frames fail even when no measured value was present.
    """

    on_image = slide.get("on_image_text") if isinstance(slide.get("on_image_text"), dict) else {}
    return bool(_quantity_requirements(_quantity_source_text(slide)))


def _source_explicitly_frames_analogy(slide: dict[str, Any]) -> bool:
    """Return whether source-facing slide facts explicitly permit a comparison vehicle."""

    on_image = slide.get("on_image_text") if isinstance(slide.get("on_image_text"), dict) else {}
    source_text = " ".join(
        str(value or "")
        for value in (
            slide.get("topic"), slide.get("narrative_purpose"),
            on_image.get("heading"), *(on_image.get("key_points") or []),
        )
    )
    return bool(SOURCE_ANALOGY_RE.search(source_text))


def _has_misleading_literal_metaphor(slide: dict[str, Any]) -> bool:
    """Reject an entity rendered as another state unless the source says analogy."""

    metaphor = slide.get("metaphor") if isinstance(slide.get("metaphor"), dict) else {}
    gas_context = " ".join(
        str(value or "")
        for value in (
            slide.get("topic"), slide.get("scene_subject"),
            metaphor.get("name"), metaphor.get("visual_logic"),
        )
    )
    visual_context = " ".join(
        str(value or "")
        for value in (
            slide.get("scene_subject"), metaphor.get("name"), metaphor.get("visual_logic"),
        )
    )
    # A comparison vehicle is valid only when the source-facing facts frame it
    # as a comparison. A planner-written metaphor field alone cannot create
    # that permission; otherwise it would be an escape hatch from physical
    # fidelity.
    return bool(
        GAS_CUE_RE.search(gas_context)
        and GAS_LITERAL_METAPHOR_RE.search(visual_context)
        and not _source_explicitly_frames_analogy(slide)
    )


def _has_misleading_gas_metaphor(slide: dict[str, Any]) -> bool:
    """Compatibility alias for the generalized entity-state validator."""

    return _has_misleading_literal_metaphor(slide)


def _affirmative_visual_cue(value: str, pattern: re.Pattern[str]) -> re.Match[str] | None:
    """Find requested content, not a cue inside a local exclusion directive."""
    commands = r"add|show|include|place|draw|render|depict|create|use|introduce|put"
    exclusion = re.compile(
        rf"\b(?:do\s+not|never|not(?!\s+only\b))(?:\s+(?:{commands}))?\b|"
        r"\b(?:without|no|avoid|exclude|omit)\b|बिना|मत", re.IGNORECASE,
    )
    affirmative = re.compile(rf"\b(?:{commands})\b|जोड़ें|दिखाएँ|बनाएँ|रखें", re.IGNORECASE)
    for clause in re.split(r"[,;:.!?।\n]|\b(?:but|however|yet|instead)\b|लेकिन|परंतु|मगर|बल्कि", value, flags=re.IGNORECASE):
        for match in pattern.finditer(clause):
            prefix, suffix = clause[:match.start()], clause[match.end():]
            exclusions = list(exclusion.finditer(prefix))
            if exclusions and not affirmative.search(prefix[exclusions[-1].end():]):
                continue
            # Hindi commonly puts the exclusion after the named object.
            if re.match(r"^(?:\s+\S+){0,3}?\s+(?:नहीं|मत)\s+(?:दिखा|बना|जोड़|रख|कर)", suffix):
                continue
            return match
    return None


def _validate_physical_visual_brief(slide: dict[str, Any], *, node_id: str, template: str) -> None:
    """Reject affirmative invalid requests and identify their exact repair field."""
    metaphor = slide.get("metaphor") if isinstance(slide.get("metaphor"), dict) else {}
    fields = {
        "scene_subject": str(slide.get("scene_subject") or ""),
        "metaphor.name": str(metaphor.get("name") or ""),
        "metaphor.visual_logic": str(metaphor.get("visual_logic") or ""),
    }
    checks = [(UNREAL_VISUAL_CUE_RE, "the visual brief must use identifiable, physically plausible objects; invented beams, portals, pillars, fantasy filler, impossible poses, and launch framing are prohibited")]
    if template == "split_teach":
        checks.extend([
            (SPLIT_COMPANION_CUE_RE, "split_teach is text-first and may not request a large disconnected companion illustration"),
            (SPLIT_SCENIC_COMPANION_CUE_RE, "split_teach may not name a life-size scenic object or setting; keep one continuous scene and use only an optional sequence chain below the bullets"),
        ])
    for pattern, rule in checks:
        for field, value in fields.items():
            match = _affirmative_visual_cue(value, pattern)
            if match:
                raise _plan_issue(node_id, field, rule, match.group(0))


def _normalise_split_scene_subject(value: str) -> str:
    """Keep a split_teach brief text-first when Luna names a scenic companion.

    This is a scoped repair of the rejected visual field only. It does not
    change the topic, claims, timestamps, or any other slide metadata.
    """

    result = str(value or "").strip()
    replacements = (
        (r"मानव\s+उड़ान[- ]?पथ|मानव\s+उड़ान|उड़ान[- ]?पथ", "विषय की गतिशीलता"),
        (r"नमूना[- ]?पात्र|जीवन[- ]?आकार|पूर्ण[- ]?कद|पर्वत|पहाड़|पार्क|कमरा|घर|बगीचा|पेड़|वृक्ष|व्यक्ति|मनुष्य|मानव|बोतल|गिलास|पात्र|कैनिस्टर", "विषय-संदर्भ"),
        (r"\blife[- ]size\b|\bfull[- ]height\b|\bscenic\b|\btabletop\b|\bmountain\b|\bpark\b|\broom\b|\bhouse\b|\bgarden\b|\btree\b|\bperson\b|\bhuman\b|\bman\b|\bwoman\b|\bbottle\b|\bglass\b|\bcontainer\b|\bcanister\b", "subject context"),
    )
    for pattern, replacement in replacements:
        result = re.sub(pattern, replacement, result, flags=re.IGNORECASE)
    if SPLIT_SCENIC_COMPANION_CUE_RE.search(result):
        if DEVANAGARI_RE.search(result):
            return "एक सतत टेक्स्ट-प्रथम दृश्य क्षेत्र, जिसमें पाठ के विषय का शांत संदर्भ हो"
        return "one continuous text-first subject context with a calm educational setting"
    return result


def _neutralise_gas_literal_language(value: str) -> str:
    """Convert a provider's literal gas-object shorthand to physical language."""

    result = str(value or "").strip()
    replacements = (
        (r"गैसीय\s+पेय", "गैसीय प्रवाह"),
        (r"गैस\s+का\s+पेय", "गैस का प्रवाह"),
        (r"द्रव|तरल", "कण-प्रवाह"),
        (r"गिलास", "वायुमंडलीय क्षेत्र"),
        (r"पेय", "प्रवाह"),
        (r"फल", "कणों का समूह"),
        (r"ठोस", "कण-क्षेत्र"),
        (r"\bliquid\b", "particle flow"),
        (r"\bglass\b", "atmospheric field"),
        (r"\bdrink\b", "flow"),
        (r"\bfruit\b", "particle cluster"),
        (r"\bsolid\b", "particle field"),
    )
    for pattern, replacement in replacements:
        result = re.sub(pattern, replacement, result, flags=re.IGNORECASE)
    return result


def _normalise_metaphor(raw: Any, *, node_id: str) -> dict[str, str]:
    if not isinstance(raw, dict):
        raise _plan_issue(node_id, "metaphor", "must be a deliberate spatial or physical metaphor object", raw)
    try:
        name = _text(raw.get("name"), f"slide {node_id} metaphor name", minimum=3, maximum=120)
        visual_logic = _text(raw.get("visual_logic"), f"slide {node_id} metaphor visual_logic", minimum=10, maximum=500)
    except SchemaValidationError as exc:
        raise _plan_issue(node_id, "metaphor", str(exc), raw) from exc
    if _PLACEHOLDER_RE.fullmatch(name) or _PLACEHOLDER_RE.fullmatch(visual_logic):
        raise _plan_issue(node_id, "metaphor", "must be specific to the slide concept, not a placeholder", raw)
    return {"name": name, "visual_logic": visual_logic}


def _normalise_annotations(raw: Any, *, node_id: str, template: str, language: str,
                           require_annotation: bool = True, detail_is_visible: bool = True) -> list[dict[str, str]]:
    if not isinstance(raw, list) or len(raw) > 6:
        raise _plan_issue(node_id, "diegetic_annotations", "must be a list of at most six content-tied annotations", raw)
    if template == "full_scene" and require_annotation and not raw:
        raise _plan_issue(node_id, "diegetic_annotations", "full_scene requires at least one diegetic annotation", raw)
    normalized: list[dict[str, str]] = []
    for index, item in enumerate(raw, 1):
        if not isinstance(item, dict):
            raise _plan_issue(node_id, f"diegetic_annotations[{index}]", "must be an object", item)
        if "type" in item:
            raise _plan_issue(
                node_id,
                f"diegetic_annotations[{index}].type",
                "drawing shape is not the quantity taxonomy; provide quantity_kind and device",
                item.get("type"),
            )
        quantity_kind = str(item.get("quantity_kind") or "").strip().casefold()
        if quantity_kind not in QUANTITY_KIND_DEVICE_RULES:
            raise _plan_issue(
                node_id,
                f"diegetic_annotations[{index}].quantity_kind",
                f"must be one of: {', '.join(QUANTITY_KINDS)}",
                item.get("quantity_kind"),
            )
        device = str(item.get("device") or "").strip().casefold()
        expected_device = _quantity_requirement_device(quantity_kind)
        if device != expected_device:
            raise _plan_issue(
                node_id,
                f"diegetic_annotations[{index}].device",
                f"quantity_kind={quantity_kind} requires device={expected_device}; choose the real device family from the quantity kind",
                item.get("device"),
            )
        try:
            label = _validate_visible_language(
                str(item.get("label") or ""), language, f"slide {node_id} annotation label",
                allow_technical_annotation=True,
            )
            detail_value = str(item.get("detail") or "")
            detail = (
                _validate_visible_language(detail_value, language, f"slide {node_id} annotation detail", allow_technical_annotation=True)
                if detail_is_visible else
                ascii_digits(_text(detail_value, f"slide {node_id} annotation placement instruction", maximum=300))
            )
        except SchemaValidationError as exc:
            raise _plan_issue(node_id, f"diegetic_annotations[{index}]", str(exc), item) from exc
        if _PLACEHOLDER_RE.fullmatch(label) or _PLACEHOLDER_RE.fullmatch(detail):
            raise _plan_issue(node_id, f"diegetic_annotations[{index}]", "must be tied to the actual concept, not a placeholder", item)
        normalized.append({"quantity_kind": quantity_kind, "device": device, "label": label, "detail": detail})
    return normalized


def _normalise_bullet_icon_concepts(raw: Any, *, node_id: str, template: str,
                                    point_count: int, keywords: list[str] | None = None,
                                    points: list[str] | None = None) -> list[str]:
    """Keep the split text column free of per-bullet illustration metadata."""
    if raw is None:
        raw = []
    if not isinstance(raw, list) or len(raw) > 4:
        raise _plan_issue(node_id, "on_image_text.bullet_icon_concepts", "must be a list of at most four icon concepts", raw)
    if template == "split_teach":
        if raw:
            raise _plan_issue(
                node_id,
                "on_image_text.bullet_icon_concepts",
                "split_teach must permanently omit every per-bullet illustration or icon",
                raw,
            )
        return []
    if raw:
        raise _plan_issue(
            node_id,
            "on_image_text.bullet_icon_concepts",
            "only split_teach could declare this field and split_teach now requires it to be empty",
            raw,
        )
    return []


def _normalise_embedded_artifact(raw: Any, *, node_id: str, language: str, required: bool,
                                 template: str | None = None) -> dict[str, Any]:
    if not isinstance(raw, dict):
        raise _plan_issue(node_id, "embedded_artifact", "must declare a kind and its actual items", raw)
    kind = str(raw.get("kind") or "").strip().casefold()
    if kind not in _ARTIFACT_KINDS:
        raise _plan_issue(node_id, "embedded_artifact.kind", "must be none, sequence, hierarchy, or named_items", raw.get("kind"))
    if template == "split_teach" and kind not in {"none", "sequence"}:
        raise _plan_issue(
            node_id,
            "embedded_artifact.kind",
            "split_teach may use only an optional sequence chain; named_items and hierarchy illustrations are prohibited",
            kind,
        )
    items_raw = raw.get("items")
    if not isinstance(items_raw, list) or len(items_raw) > 8:
        raise _plan_issue(node_id, "embedded_artifact.items", "must be a list of at most eight items", items_raw)
    if kind == "none":
        if items_raw:
            raise _plan_issue(node_id, "embedded_artifact.items", "must be empty when kind is none", items_raw)
        if required:
            raise _plan_issue(node_id, "embedded_artifact", "the content contains a sequence, hierarchy, or named subitems and needs a real mini-diagram", raw)
        return {"kind": "none", "items": []}
    if len(items_raw) < 2:
        raise _plan_issue(node_id, "embedded_artifact.items", "a non-empty artifact needs at least two real items", items_raw)
    normalized: list[dict[str, Any]] = []
    for index, item in enumerate(items_raw, 1):
        if not isinstance(item, dict):
            raise _plan_issue(node_id, f"embedded_artifact.items[{index}]", "must be an object", item)
        try:
            label = _validate_visible_language(str(item.get("label") or ""), language, f"slide {node_id} artifact label")
            icon_concept = _text(item.get("icon_concept"), f"slide {node_id} artifact icon_concept", minimum=2, maximum=120)
        except (PlanValidationError, SchemaValidationError) as exc:
            raise _plan_issue(node_id, f"embedded_artifact.items[{index}]", str(exc), item) from exc
        try:
            order = int(item.get("order"))
        except (TypeError, ValueError, OverflowError) as exc:
            raise _plan_issue(node_id, f"embedded_artifact.items[{index}].order", "must be a positive integer", item.get("order")) from exc
        if order < 1:
            raise _plan_issue(node_id, f"embedded_artifact.items[{index}].order", "must be positive", order)
        if _PLACEHOLDER_RE.fullmatch(label) or _PLACEHOLDER_RE.fullmatch(icon_concept):
            raise _plan_issue(node_id, f"embedded_artifact.items[{index}]", "must contain real concept-tied content", item)
        normalized.append({"label": label, "icon_concept": icon_concept, "order": order})
    normalized.sort(key=lambda item: int(item["order"]))
    if [int(item["order"]) for item in normalized] != list(range(1, len(normalized) + 1)):
        raise _plan_issue(node_id, "embedded_artifact.items", "orders must be unique and sequential from one", normalized)
    return {"kind": kind, "items": normalized}


def _normalise_text_box_region(raw: Any, *, node_id: str, template: str) -> str:
    try:
        region = _text(raw, f"slide {node_id} text_box_region", minimum=3, maximum=180)
    except SchemaValidationError as exc:
        raise _plan_issue(node_id, "text_box_region", str(exc), raw) from exc
    if template == "full_scene" and _CORNER_REGION_RE.search(region):
        # The text region is a compiler-owned placement hint. A provider may
        # answer with a generic corner even after the repair prompt; replace
        # that unsafe default with a deterministic region tied to the actual
        # explanatory apparatus instead of spending the whole repair budget.
        return "quiet region adjacent to the main subject and explanatory apparatus"
    if template == "split_teach":
        return "naturally darker left-side quiet region within the same continuous scene; one left-aligned copy stack with no reserved icon gutter"
    if template == "hero":
        return "bottom 22% gradient scrim"
    return region


_ORDINAL_WORDS = {
    "first": 1, "second": 2, "third": 3, "fourth": 4, "fifth": 5,
    "sixth": 6, "seventh": 7, "eighth": 8, "ninth": 9, "tenth": 10,
    "पहला": 1, "दूसरा": 2, "तीसरा": 3, "चौथा": 4, "पाँचवाँ": 5,
}
_ARTIFACT_FORWARD_RELATION_RE = re.compile(
    r"\b(?:leads?|flows?|moves?|travels?|passes?|goes?)\b"
    r"(?:\s+\w+){0,3}\s+\b(?:into|to|toward|through)\b",
    re.IGNORECASE,
)
_ARTIFACT_REVERSE_RELATION_RE = re.compile(
    r"\b(?:comes?|occurs?|appears?|is)\b(?:\s+\w+){0,2}\s+\bafter\b|"
    r"\bfollow(?:s|ed\s+by)?\b",
    re.IGNORECASE,
)
_ARTIFACT_FORWARD_ORDER_RE = re.compile(
    r"\b(?:comes?|occurs?|appears?|is)\b(?:\s+\w+){0,2}\s+\b(?:before|first|next)\b|"
    r"\bthen\b|\bbefore\b",
    re.IGNORECASE,
)


def _order_artifact_labels(labels: list[str], points: list[str]) -> list[str]:
    """Order derived nodes using only explicit source relations.

    The planner's keyword order is an emphasis decision, not necessarily a
    process order. A small relation pass keeps a fallback artifact faithful
    without inventing a new fact; when no relation is explicit, the original
    order is retained.
    """

    if len(labels) < 2:
        return labels
    base_index = {label: index for index, label in enumerate(labels)}
    outgoing = {label: set() for label in labels}
    incoming = {label: set() for label in labels}
    ranks: dict[str, int] = {}

    def occurrences(point: str) -> list[tuple[int, str]]:
        lowered = point.casefold()
        found: list[tuple[int, str]] = []
        for label in labels:
            start = lowered.find(label.casefold())
            if start >= 0:
                found.append((start, label))
        return sorted(found)

    for point in points:
        matches = occurrences(str(point))
        lowered = str(point).casefold()
        for _index, label in matches:
            for word, rank in _ORDINAL_WORDS.items():
                if re.search(rf"\b{re.escape(word.casefold())}\b", lowered):
                    ranks[label] = min(rank, ranks.get(label, rank))
                    break
        if len(matches) < 2:
            continue
        first, second = matches[0][1], matches[1][1]
        between = str(point)[matches[0][0] + len(first):matches[1][0]]
        relation_source = between + " " + lowered
        if _ARTIFACT_FORWARD_RELATION_RE.search(relation_source):
            outgoing[first].add(second)
            incoming[second].add(first)
        elif _ARTIFACT_REVERSE_RELATION_RE.search(relation_source):
            outgoing[second].add(first)
            incoming[first].add(second)
        elif _ARTIFACT_FORWARD_ORDER_RE.search(relation_source):
            outgoing[first].add(second)
            incoming[second].add(first)

    ordered: list[str] = []
    remaining = set(labels)
    while remaining:
        available = [label for label in remaining if not (incoming[label] & remaining)]
        if not available:
            return labels
        available.sort(key=lambda label: (ranks.get(label, 10_000), base_index[label]))
        chosen = available[0]
        ordered.append(chosen)
        remaining.remove(chosen)
    return ordered


def _derived_required_artifact(*, slide: dict[str, Any], node_id: str,
                               template: str, language: str,
                               points: list[str], keywords: list[str]) -> dict[str, Any] | None:
    """Build a minimal artifact from already-validated slide facts.

    Luna can omit this redundant metadata even after a repair request. When
    the deterministic cue says an artifact is required, deriving labels from
    the exact bullet keywords/facts preserves the source contract and avoids
    a retry loop. No new factual wording is introduced here.
    """

    if len(points) < 2:
        return None
    labels: list[str] = []
    for index, point in enumerate(points):
        candidate = keywords[index] if index < len(keywords) else ""
        if not candidate or _is_question_like(candidate):
            candidate = " ".join(re.findall(r"[^\s,;:!?।]+", str(point))[:8]).strip()
        # A keyword can be valid for emphasis while still being useless as a
        # diagram node ("each", "the", or "water", for example). Keep the
        # fallback source-derived and compact rather than creating a visual
        # chain from grammar words.
        if _canonical_phrase(candidate) in {
            "a", "an", "all", "each", "every", "it", "one", "some", "that", "the", "this", "those", "water",
            "क्या", "क्यों", "कैसे", "कब", "कहाँ", "कहां", "कौन", "किस", "किसे", "किसका",
        }:
            source_words = re.findall(r"[^\s,;:!?।]+", str(point))
            meaningful = [
                word for word in source_words
                if _canonical_phrase(word) not in {
                    "a", "an", "all", "each", "every", "from", "into", "is", "it", "of", "on", "one", "some",
                    "that", "the", "this", "those", "to", "and", "as", "by", "for", "in", "are", "was", "were",
                }
            ]
            candidate = " ".join(meaningful[:2]).strip() or candidate
        if candidate and candidate.casefold() not in {item.casefold() for item in labels}:
            labels.append(candidate)
    if len(labels) < 2:
        return None
    context = " ".join(
        str(value or "")
        for value in (
            slide.get("topic"), slide.get("narrative_purpose"),
            slide.get("scene_subject"), (slide.get("on_image_text") or {}).get("heading"),
            *points,
        )
    )
    if template == "split_teach" or _requires_split_sequence_artifact(slide):
        kind = "sequence"
    elif re.search(r"\b(?:hierarchy|layer|layers|level|levels|rank|ranking|परत|स्तर|पदानुक्रम)\b", context, re.IGNORECASE):
        kind = "hierarchy"
    else:
        kind = "named_items"
    # Use explicit source relations to keep a derived chain directional. This
    # avoids reversing "intake leads into screening" merely because the
    # planner's keyword list happened to be ordered as [screening, intake].
    labels = _order_artifact_labels(labels, points)
    subject = str(slide.get("scene_subject") or slide.get("topic") or "the source subject").strip()
    items = [
        {
            "label": label,
            "icon_concept": f"the real source element {label} in {subject}"[:120],
            "order": index,
        }
        for index, label in enumerate(labels, 1)
    ]
    return {"kind": kind, "items": items}


def _repair_required_artifact_input(*, raw: Any, slide: dict[str, Any],
                                    node_id: str, template: str,
                                    language: str, points: list[str],
                                    keywords: list[str], required: bool) -> Any:
    """Return provider metadata unless a required artifact is omitted/illegal."""

    if template == "split_teach" and isinstance(raw, dict):
        kind = str(raw.get("kind") or "").strip().casefold()
        if kind not in {"none", "sequence"}:
            # split_teach is text-first. Repair only this illegal field:
            # derive a source-backed sequence when the facts teach an order;
            # otherwise keep the optional artifact empty.
            derived = _derived_required_artifact(
                slide=slide, node_id=node_id, template=template,
                language=language, points=points, keywords=keywords,
            ) if _requires_split_sequence_artifact(slide) else None
            return derived if derived is not None else {"kind": "none", "items": []}
    if not required:
        if not isinstance(raw, dict):
            return {"kind": "none", "items": []}
        kind = str(raw.get("kind") or "").strip().casefold()
        items = raw.get("items")
        if kind not in _ARTIFACT_KINDS or not isinstance(items, list):
            return {"kind": "none", "items": []}
        try:
            return _normalise_embedded_artifact(
                raw, node_id=node_id, language=language,
                required=False, template=template,
            )
        except (PlanValidationError, SchemaValidationError):
            # Optional provider metadata is never allowed to block a plan or
            # leak a question/placeholder label into the rendered image.
            return {"kind": "none", "items": []}
    if isinstance(raw, dict):
        kind = str(raw.get("kind") or "").strip().casefold()
        items = raw.get("items")
        split_ok = template != "split_teach" or kind == "sequence"
        if kind in _ARTIFACT_KINDS and kind != "none" and isinstance(items, list) and split_ok:
            try:
                # Validate required provider artifacts before accepting them.
                # A semantically valid artifact can still contain a grammar
                # token such as ``क्या`` as a label; in that case derive the
                # labels from the already-validated source bullets below.
                return _normalise_embedded_artifact(
                    raw, node_id=node_id, language=language,
                    required=required, template=template,
                )
            except (PlanValidationError, SchemaValidationError):
                pass
    derived = _derived_required_artifact(
        slide=slide, node_id=node_id, template=template,
        language=language, points=points, keywords=keywords,
    )
    return derived if derived is not None else raw


def _compiled_prompt_issues(slide: dict[str, Any], *, genre: str | None = None) -> list[ValidationIssue]:
    prompt = str(slide.get("image_prompt") or "")
    template = str(slide.get("template") or "")
    node_id = str(slide.get("outline_node_id") or slide.get("number") or "unknown")
    policy = runtime_policy_for(genre or slide.get("genre") or DEFAULT_GENRE)
    issues: list[ValidationIssue] = []
    required_template_markers = PROMPT_REQUIREMENTS.get(template, ()) if policy.id == "education" else ()
    for _name, marker in required_template_markers:
        if marker not in prompt:
            issues.append(ValidationIssue(node_id, "image_prompt", f"compiled prompt must contain {marker}", prompt))
    if not all(marker in prompt for marker in FIXED_PROMPT_MARKERS):
        issues.append(ValidationIssue(node_id, "image_prompt", "compiled prompt must contain every locked prompt section", prompt))
    metaphor = slide.get("metaphor") if isinstance(slide.get("metaphor"), dict) else {}
    continuity = slide.get("cinematic_continuity") if policy.id == "cinematic-storyboard" else None
    if isinstance(continuity, dict):
        for field in ("visual_beat", "source_window_text"):
            # Source facts are compiled as JSON strings, unlike the raw beat.
            # Compare the exact transport representation, including escaped
            # newlines/quotes, rather than falsely rejecting multi-segment copy.
            value = ascii_digits(str(continuity.get(field) or ""))
            compiled_value = json.dumps(value, ensure_ascii=False) if field == "source_window_text" else value
            if not value or compiled_value not in prompt:
                issues.append(ValidationIssue(node_id, "image_prompt", f"compiled prompt must carry the locked {field}", continuity.get(field)))
    elif str(metaphor.get("name") or "") and str(metaphor.get("name")) not in prompt:
        issues.append(ValidationIssue(node_id, "image_prompt", "compiled prompt must include the selected metaphor name", metaphor))
    annotations = slide.get("diegetic_annotations") or []
    if template in {"full_scene", "hero"} and (
        (template == "full_scene" and policy.requires_full_scene_annotation) or annotations
    ) and not any(
        f"QUANTITY KIND: {annotation.get('quantity_kind')}" in prompt
        and f"DEVICE FAMILY: {annotation.get('device')}" in prompt
        for annotation in annotations
        if isinstance(annotation, dict)
    ):
        if (template == "full_scene" and policy.requires_full_scene_annotation) or _requires_hero_annotation(slide):
            issues.append(ValidationIssue(node_id, "image_prompt", f"compiled {template} prompt must list quantity kinds and device families for its diegetic annotations", slide.get("diegetic_annotations")))
    for annotation in annotations:
        if not isinstance(annotation, dict):
            continue
        kind = str(annotation.get("quantity_kind") or "")
        device = str(annotation.get("device") or "")
        if kind and f"QUANTITY KIND: {kind}" not in prompt:
            issues.append(ValidationIssue(node_id, "image_prompt", "compiled prompt must carry every annotation quantity kind", annotation))
        if device and f"DEVICE FAMILY: {device}" not in prompt:
            issues.append(ValidationIssue(node_id, "image_prompt", "compiled prompt must carry every required annotation device family", annotation))
    if template in {"full_scene", "hero"}:
        for requirement in _quantity_requirements(_quantity_source_text(slide)):
            if ascii_digits(requirement.value) not in ascii_digits(prompt):
                issues.append(ValidationIssue(node_id, "image_prompt", "compiled prompt must carry every source quantity value", requirement.value))
            if f"DEVICE FAMILY: {requirement.device}" not in prompt:
                issues.append(ValidationIssue(node_id, "image_prompt", "compiled prompt must carry the device family required by each source quantity", requirement.device))
    if template == "full_scene" and policy.uses_full_scene_construction:
        construction_type = str(slide.get("construction_type") or "").strip()
        if construction_type not in CONSTRUCTION_TYPES:
            issues.append(ValidationIssue(
                node_id,
                "construction_type",
                "every full_scene slide must carry a deterministic construction classification before prompt compilation",
                construction_type,
            ))
        elif f"type={construction_type}" not in prompt:
            issues.append(ValidationIssue(
                node_id,
                "image_prompt",
                "compiled full_scene prompt must carry the assigned construction type",
                construction_type,
            ))
    camera_is_contract_bound = bool(
        str(slide.get("camera_treatment") or "").strip()
        or isinstance(slide.get("camera_history"), list)
    )
    if camera_is_contract_bound:
        if not str(slide.get("camera_treatment") or "").strip() or "CAMERA TREATMENT:" not in prompt:
            issues.append(ValidationIssue(
                node_id, "camera_treatment",
                "every slide must carry a tracked camera treatment before prompt compilation",
                slide.get("camera_treatment"),
            ))
        elif str(slide.get("camera_treatment")) not in prompt:
            issues.append(ValidationIssue(
                node_id, "image_prompt",
                "compiled prompt must carry the assigned camera treatment",
                slide.get("camera_treatment"),
            ))
    if template == "split_teach" and policy.id == "education":
        icon_concepts = (slide.get("on_image_text") or {}).get("bullet_icon_concepts") or []
        if icon_concepts:
            issues.append(ValidationIssue(
                node_id,
                "on_image_text.bullet_icon_concepts",
                "split_teach prompts must contain no per-bullet illustration or icon metadata",
                icon_concepts,
            ))
        if "ICON MAPPING" in prompt:
            issues.append(ValidationIssue(
                node_id,
                "image_prompt",
                "compiled split_teach prompt must not request per-bullet icons",
                prompt,
            ))
    if policy.id != "education":
        for marker in (
            "Create one educational slide",
            "bold-gold",
            "BOLD GOLD",
            "SMALL BULLET MARKERS",
            "split_teach",
            "HERO STRUCTURE",
            "MANDATORY CONSTRUCTION CLASSIFICATION",
            "id=orbital_system",
            "curved planetary horizon",
        ):
            if marker.casefold() in prompt.casefold():
                issues.append(ValidationIssue(
                    node_id, "image_prompt",
                    f"{policy.id} prompt must not inherit education-only marker {marker}", marker,
                ))
    return issues


def _excluded_intervals(outline_nodes: dict[str, dict[str, Any]] | None,
                        excluded_node_ids: Iterable[str]) -> list[dict[str, Any]]:
    if not outline_nodes:
        return []
    result: list[dict[str, Any]] = []
    for node_id in excluded_node_ids:
        node = outline_nodes.get(str(node_id))
        if not isinstance(node, dict):
            continue
        try:
            start = float(node.get("start_seconds"))
            end = float(node.get("end_seconds"))
        except (TypeError, ValueError, OverflowError):
            continue
        if math.isfinite(start) and math.isfinite(end) and end > start:
            result.append({"outline_node_id": str(node_id), "start_seconds": start, "end_seconds": end})
    return sorted(result, key=lambda item: (item["start_seconds"], item["end_seconds"], item["outline_node_id"]))


def _ordered_outline_node_ids(outline_nodes: dict[str, dict[str, Any]] | None) -> list[str]:
    if not outline_nodes:
        return []
    return sorted(
        (str(value) for value in outline_nodes),
        key=lambda value: tuple(int(part) for part in value.split(".")),
    )


_PROVIDER_NODE_ID_RE = re.compile(r"^node(?:[_\-\s]+)\d+", flags=re.IGNORECASE)


def _canonicalise_provider_outline_node_ids(
    raw_slides: list[Any], *, outline_nodes: dict[str, dict[str, Any]] | None,
    excluded_node_ids: Iterable[str],
) -> list[Any]:
    """Repair a provider placeholder ID using the validated slide sequence.

    The planner schema cannot enumerate the outline IDs dynamically, so a
    provider can occasionally emit a display-only value such as
    ``node_01_<title>``.  That value is not a new outline node: the slide
    number is the provider's own canonical ordering key.  Canonicalise only
    this explicit placeholder family and leave every other unknown ID strict;
    timestamp, source-segment, coverage, and claim checks still validate the
    resulting mapping before anything is committed.
    """
    if not outline_nodes or not isinstance(raw_slides, list):
        return raw_slides
    excluded = {str(value) for value in excluded_node_ids if str(value)}
    eligible_ids = [
        value for value in _ordered_outline_node_ids(outline_nodes)
        if value not in excluded
    ]
    if not eligible_ids:
        return raw_slides

    normalized: list[Any] = []
    for slide in raw_slides:
        if not isinstance(slide, dict):
            normalized.append(slide)
            continue
        raw_id = str(slide.get("outline_node_id") or "").strip()
        if raw_id in outline_nodes or not _PROVIDER_NODE_ID_RE.match(raw_id):
            normalized.append(slide)
            continue
        try:
            number = int(slide.get("number"))
        except (TypeError, ValueError, OverflowError):
            normalized.append(slide)
            continue
        if 1 <= number <= len(eligible_ids):
            normalized.append({**slide, "outline_node_id": eligible_ids[number - 1]})
        else:
            normalized.append(slide)
    return normalized


def _interval_is_excluded(start: float, end: float, intervals: list[dict[str, Any]]) -> bool:
    if end <= start + TIMELINE_TOLERANCE_SECONDS:
        return True
    cursor = start
    for interval in intervals:
        interval_start = float(interval["start_seconds"])
        interval_end = float(interval["end_seconds"])
        if interval_end <= cursor + TIMELINE_TOLERANCE_SECONDS:
            continue
        if interval_start > cursor + TIMELINE_TOLERANCE_SECONDS:
            return False
        cursor = max(cursor, interval_end)
        if cursor >= end - TIMELINE_TOLERANCE_SECONDS:
            return True
    return False


def _transcript_interval_map(
    transcript_segments: Iterable[dict[str, Any]] | None,
) -> dict[int, dict[str, Any]]:
    """Return only usable transcript timing rows for pacing/context checks."""

    result: dict[int, dict[str, Any]] = {}
    for raw in transcript_segments or ():
        if not isinstance(raw, dict):
            continue
        if "text" in raw and not has_spoken_text(raw["text"]):
            continue
        try:
            segment_id = int(raw.get("id"))
            start = float(raw.get("start_seconds"))
            end = float(raw.get("end_seconds"))
        except (TypeError, ValueError, OverflowError):
            continue
        if not math.isfinite(start) or not math.isfinite(end) or end <= start:
            continue
        result[segment_id] = {
            "id": segment_id,
            "start_seconds": start,
            "end_seconds": end,
            "words": raw.get("words") if isinstance(raw.get("words"), list) else [],
            "timing_granularity": raw.get("timing_granularity"),
        }
    return result


def _normalise_excluded_transcript_intervals(
    excluded_intervals: list[dict[str, Any]] | None,
) -> list[tuple[float, float]]:
    return [
        (float(item["start_seconds"]), float(item["end_seconds"]))
        for item in (excluded_intervals or [])
        if isinstance(item, dict)
        and isinstance(item.get("start_seconds"), (int, float))
        and isinstance(item.get("end_seconds"), (int, float))
        and float(item["end_seconds"]) > float(item["start_seconds"])
    ]


def _overlapping_transcript_segment_ids(
    *,
    start: float,
    end: float,
    ordered_intervals: list[dict[str, Any]],
    excluded: list[tuple[float, float]],
) -> list[int]:
    """Derive the source window from the committed transcript clock.

    Timestamps are the only authoritative representation of a frame's source
    window.  Segment IDs are redundant metadata and must be projected from
    the same interval everywhere they are persisted.
    """

    def is_fully_excluded(segment_start: float, segment_end: float) -> bool:
        return any(
            segment_start >= left - TIMELINE_TOLERANCE_SECONDS
            and segment_end <= right + TIMELINE_TOLERANCE_SECONDS
            for left, right in excluded
        )

    return [
        int(segment["id"])
        for segment in ordered_intervals
        if float(segment["end_seconds"]) > start + TIMELINE_TOLERANCE_SECONDS
        and float(segment["start_seconds"]) < end - TIMELINE_TOLERANCE_SECONDS
        and not is_fully_excluded(float(segment["start_seconds"]), float(segment["end_seconds"]))
    ]


def _transcript_segment_ids_for_window(
    *,
    start: float,
    end: float,
    transcript_segments: Iterable[dict[str, Any]] | None,
    excluded_intervals: list[dict[str, Any]] | None = None,
) -> list[int]:
    intervals = _transcript_interval_map(transcript_segments)
    if not intervals:
        return []
    ordered = sorted(
        intervals.values(),
        key=lambda item: (item["start_seconds"], item["end_seconds"], item["id"]),
    )
    return _overlapping_transcript_segment_ids(
        start=start,
        end=end,
        ordered_intervals=ordered,
        excluded=_normalise_excluded_transcript_intervals(excluded_intervals),
    )


def _transcript_gap_is_silent(
    start: float,
    end: float,
    *,
    transcript_segments: Iterable[dict[str, Any]] | None,
) -> bool:
    """Return whether an interval contains no spoken transcript segment.

    A transcription is allowed to contain real silence between adjacent
    segments.  That silence is not a visual beat and must never be handed to
    the image model as one.  The caller still owns the policy decision (hold
    the previous frame); this helper only identifies the source-backed fact.
    """
    if end <= start + TIMELINE_TOLERANCE_SECONDS:
        return False
    intervals = _transcript_interval_map(transcript_segments)
    if not intervals:
        return False
    ordered = sorted(
        intervals.values(),
        key=lambda item: (item["start_seconds"], item["end_seconds"], item["id"]),
    )
    return not _overlapping_transcript_segment_ids(
        start=start,
        end=end,
        ordered_intervals=ordered,
        excluded=[],
    )


def _frame_has_short_spoken_span_and_silent_tail(
    start: float,
    end: float,
    *,
    maximum_seconds: float,
    transcript_segments: Iterable[dict[str, Any]] | None,
) -> bool:
    """Whether a long held frame has a cadence-sized spoken span and silent tail."""
    intervals = _transcript_interval_map(transcript_segments)
    overlapping = [
        segment for segment in intervals.values()
        if float(segment["end_seconds"]) > start + TIMELINE_TOLERANCE_SECONDS
        and float(segment["start_seconds"]) < end - TIMELINE_TOLERANCE_SECONDS
    ]
    if not overlapping:
        return False
    latest_spoken_end = max(
        min(end, float(segment["end_seconds"]))
        for segment in overlapping
    )
    return (
        latest_spoken_end - start <= maximum_seconds + PACING_ROUNDING_TOLERANCE_SECONDS
        and _transcript_gap_is_silent(
            latest_spoken_end,
            end,
            transcript_segments=transcript_segments,
        )
    )


def _canonicalize_outline_section_nodes(
    raw_nodes: Iterable[dict[str, Any]],
    *,
    section_number: int,
    section_start: float,
    section_end: float,
    duration_seconds: float,
    transcript_segments: Iterable[dict[str, Any]] | None,
    merge_silent_gaps: bool = False,
    preserve_silence_only_nodes: bool = False,
) -> tuple[list[tuple[str, dict[str, Any], float, float]], int, int]:
    """Build one monotonic outline timeline from provider node starts.

    Luna chooses the visual beats; it does not own the final clock. Provider
    end times can overlap the next beat, spill across a committed section, or
    leave a gap over spoken words. The host therefore uses the ordered starts
    as boundaries, clips them to the committed section envelope, and derives
    each end from the next start. This preserves the provider's beat order
    while making the timeline a single deterministic partition.

    A candidate is removed only when its canonical interval contains no
    transcript segment at all. Such an interval is a real pause, not a slide.
    All spoken intervals remain represented by a neighboring node.
    """

    candidates: list[tuple[str, dict[str, Any], float, float, int]] = []
    silence_only_nodes_removed = 0
    for provider_index, node in enumerate(raw_nodes, 1):
        if not isinstance(node, dict):
            raise OutlineValidationError("Every outline node must be an object.")
        provider_node_id = f"{section_number}.{provider_index}"
        start = _finite(node.get("start_seconds"), f"outline node {provider_node_id} start")
        end = _finite(node.get("end_seconds"), f"outline node {provider_node_id} end")
        if start < 0 or end <= start or end > duration_seconds + TIMELINE_TOLERANCE_SECONDS:
            rule = "start_seconds must be non-negative; end_seconds must be greater than start_seconds and within the audio duration"
            raise OutlineValidationError(
                f"Outline node {provider_node_id} has invalid timestamps.",
                issues=(ValidationIssue(
                    provider_node_id,
                    "timestamps",
                    rule,
                    {
                        "provider_start_seconds": start,
                        "provider_end_seconds": end,
                        "audio_duration_seconds": duration_seconds,
                    },
                ),),
            )
        clipped_start = max(section_start, start)
        clipped_end = min(section_end, end)
        if clipped_end <= clipped_start + TIMELINE_TOLERANCE_SECONDS:
            if transcript_segments is not None and _transcript_gap_is_silent(
                start, end, transcript_segments=transcript_segments,
            ):
                silence_only_nodes_removed += 1
                continue
            rule = (
                f"outline node {provider_node_id} must overlap its committed section interval "
                f"[{section_start:.6f}, {section_end:.6f}]"
            )
            raise OutlineValidationError(
                f"Outline node {provider_node_id} falls outside its committed section interval "
                f"[{section_start:.6f}, {section_end:.6f}]; provider window was [{start:.6f}, {end:.6f}].",
                issues=(ValidationIssue(
                    node_id=provider_node_id,
                    field="timestamps",
                    rule=rule,
                    offending_text={
                        "provider_start_seconds": start,
                        "provider_end_seconds": end,
                        "section_start_seconds": section_start,
                        "section_end_seconds": section_end,
                    },
                ),),
            )
        candidates.append((provider_node_id, node, clipped_start, clipped_end, provider_index))

    candidates.sort(key=lambda item: (item[2], item[3], item[4]))
    deduplicated_candidates: list[tuple[str, dict[str, Any], float, float, int]] = []
    collapsed_timeline_nodes = 0
    for candidate in candidates:
        if deduplicated_candidates and abs(candidate[2] - deduplicated_candidates[-1][2]) <= TIMELINE_TOLERANCE_SECONDS:
            # Two beats cannot both own the same instant. Keep the candidate
            # with the broader provider window so its source-backed content is
            # not truncated, and account for the duplicate in the preflight
            # count instead of creating a zero-time node.
            collapsed_timeline_nodes += 1
            if candidate[3] > deduplicated_candidates[-1][3]:
                deduplicated_candidates[-1] = candidate
            continue
        deduplicated_candidates.append(candidate)
    candidates = deduplicated_candidates
    normalized: list[tuple[str, dict[str, Any], float, float]] = []
    for index, (provider_node_id, node, raw_start, _raw_end, _provider_index) in enumerate(candidates):
        start = raw_start
        if index == 0 and start > section_start + TIMELINE_TOLERANCE_SECONDS:
            if not _transcript_gap_is_silent(section_start, start, transcript_segments=transcript_segments):
                start = section_start
        next_start = candidates[index + 1][2] if index + 1 < len(candidates) else section_end
        end = min(section_end, next_start)
        if end <= start + TIMELINE_TOLERANCE_SECONDS:
            if transcript_segments is not None and _transcript_gap_is_silent(
                start, max(end, start), transcript_segments=transcript_segments,
            ):
                silence_only_nodes_removed += 1
                continue
            raise OutlineValidationError(f"Outline node {provider_node_id} has no positive timeline interval.")
        if (
            transcript_segments is not None
            and not preserve_silence_only_nodes
            and _transcript_gap_is_silent(
                start, end, transcript_segments=transcript_segments,
            )
        ):
            silence_only_nodes_removed += 1
            continue
        normalized.append((provider_node_id, node, round(start, 6), round(end, 6)))
    if merge_silent_gaps and transcript_segments is not None and len(normalized) > 1:
        for index in range(1, len(normalized)):
            previous_id, previous_node, previous_start, previous_end = normalized[index - 1]
            _current_id, _current_node, current_start, _current_end = normalized[index]
            if (
                current_start > previous_end + TIMELINE_TOLERANCE_SECONDS
                and _transcript_gap_is_silent(
                    previous_end, current_start, transcript_segments=transcript_segments,
                )
            ):
                # A beat containing no speech is removed above. The preceding
                # frame is what the renderer holds during that silence, so its
                # authoritative wall-clock interval ends when the next spoken
                # beat starts—not when the discarded node would have started.
                normalized[index - 1] = (
                    previous_id, previous_node, previous_start, round(current_start, 6),
                )
    return normalized, silence_only_nodes_removed, collapsed_timeline_nodes


def _retime_outline_nodes_to_cadence(
    nodes: list[tuple[str, dict[str, Any], float, float]],
    *,
    transcript_segments: Iterable[dict[str, Any]],
    duration_seconds: float,
    minimum_seconds: float,
    maximum_seconds: float,
    allow_short_final_tail: bool,
    minimum_node_count: int = 0,
    maximum_key_points: int = 4,
    preserve_bookends: bool = False,
    maximum_feasible_node_count: int | None = None,
    section_number: int | None = None,
) -> list[tuple[str, dict[str, Any], float, float]]:
    """Retiming first; if needed, merge adjacent beats without losing facts."""
    if len(nodes) < 2 or maximum_seconds <= 0:
        return nodes
    section_start = float(nodes[0][2])
    section_end = float(nodes[-1][3])
    if (
        section_end <= section_start
        or any(
            abs(float(previous[3]) - float(current[2])) > TIMELINE_TOLERANCE_SECONDS
            for previous, current in zip(nodes, nodes[1:])
        )
        or (allow_short_final_tail and abs(section_end - duration_seconds) > TIMELINE_TOLERANCE_SECONDS)
    ):
        return nodes

    minimum_count = max(
        int(minimum_node_count),
        int(math.ceil((section_end - section_start) / maximum_seconds - 1e-9)),
    )
    working = nodes
    while len(working) >= minimum_count:
        retimed = _try_retime_outline_nodes_to_cadence(
            working,
            transcript_segments=transcript_segments,
            duration_seconds=duration_seconds,
            minimum_seconds=minimum_seconds,
            maximum_seconds=maximum_seconds,
            allow_short_final_tail=allow_short_final_tail,
        )
        if retimed is not None:
            return retimed
        if len(working) <= minimum_count:
            break

        merge_candidates: list[tuple[float, int, tuple[str, dict[str, Any], float, float]]] = []
        target_span = (section_end - section_start) / max(1, len(working) - 1)
        for index, (left, right) in enumerate(zip(working, working[1:])):
            left_data, right_data = left[1], right[1]
            left_points = left_data.get("key_points")
            right_points = right_data.get("key_points")
            if not isinstance(left_points, list) or not isinstance(right_points, list):
                continue
            combined_points: list[str] = []
            for point in [*left_points, *right_points]:
                if isinstance(point, str) and point not in combined_points:
                    combined_points.append(point)
            if not combined_points or len(combined_points) > maximum_key_points:
                continue
            left_note = str(left_data.get("speaker_note") or "").strip()
            right_note = str(right_data.get("speaker_note") or "").strip()
            combined_note = " ".join(value for value in (left_note, right_note) if value)
            if len(combined_note) > 300:
                continue

            is_first_pair = index == 0
            is_final_pair = index == len(working) - 2
            left_template = left_data.get("template")
            right_template = right_data.get("template")
            if preserve_bookends and not is_first_pair and not is_final_pair and (
                left_template == "hero" or right_template == "hero"
            ):
                continue
            if is_first_pair:
                template = left_template
                narrative_role = left_data.get("narrative_role")
            elif is_final_pair:
                template = right_template
                narrative_role = right_data.get("narrative_role")
            else:
                template = left_template
                narrative_role = left_data.get("narrative_role")

            merged_data = dict(left_data)
            left_title = str(left_data.get("title") or "").strip()
            right_title = str(right_data.get("title") or "").strip()
            combined_title = " / ".join(value for value in (left_title, right_title) if value)
            merged_data.update({
                "title": combined_title if len(combined_title) <= 120 else left_title,
                "key_points": combined_points,
                "speaker_note": combined_note,
                "narrative_role": narrative_role,
                "template": template,
                "source_segment_ids": sorted({
                    value
                    for value in [*(left_data.get("source_segment_ids") or []), *(right_data.get("source_segment_ids") or [])]
                    if isinstance(value, int) and not isinstance(value, bool)
                }),
            })
            merged_node = (left[0], merged_data, left[2], right[3])
            span_cost = abs((right[3] - left[2]) - target_span)
            merge_candidates.append((span_cost, index, merged_node))

        if not merge_candidates:
            break
        _score, merge_index, merged_node = min(merge_candidates, key=lambda value: (value[0], value[1]))
        working = [*working[:merge_index], merged_node, *working[merge_index + 2:]]

    if (
        section_number is not None
        and maximum_feasible_node_count is not None
        and maximum_feasible_node_count > len(nodes)
    ):
        required_count = _first_feasible_cadence_node_count(
            section_start=section_start,
            section_end=section_end,
            minimum_count=len(nodes) + 1,
            maximum_count=maximum_feasible_node_count,
            transcript_segments=transcript_segments,
            duration_seconds=duration_seconds,
            minimum_seconds=minimum_seconds,
            maximum_seconds=maximum_seconds,
            allow_short_final_tail=allow_short_final_tail,
        )
        if required_count is not None:
            raise OutlineValidationError(
                f"Outline section {section_number} has {len(nodes)} beats but no legal word-boundary cadence schedule; split a genuine source-backed beat to at least {required_count} beats.",
                issues=(ValidationIssue(
                    None,
                    "cadence_node_count",
                    f"section {section_number} needs at least {required_count} ordered beats for a legal transcript-word-boundary schedule; current count {len(nodes)} is infeasible",
                    {
                        "section_number": section_number,
                        "provided_node_count": len(nodes),
                        "required_node_count": required_count,
                        "preflight_target_node_count": maximum_feasible_node_count,
                    },
                ),),
            )

    return nodes


def _first_feasible_cadence_node_count(
    *,
    section_start: float,
    section_end: float,
    minimum_count: int,
    maximum_count: int,
    transcript_segments: Iterable[dict[str, Any]],
    duration_seconds: float,
    minimum_seconds: float,
    maximum_seconds: float,
    allow_short_final_tail: bool,
) -> int | None:
    """Find the first timing-feasible count; probe frames carry no content.

    This only checks whether the transcript clock can support a number of
    ordered frames. Probe nodes are never returned or persisted; the provider
    must supply genuine source-backed beats if a larger count is required.
    """
    if section_end <= section_start or maximum_count < minimum_count:
        return None
    transcript = list(transcript_segments)
    for count in range(max(1, minimum_count), maximum_count + 1):
        probes = [
            (
                f"cadence-probe-{index + 1}",
                {},
                round(section_start + (section_end - section_start) * index / count, 6),
                round(section_start + (section_end - section_start) * (index + 1) / count, 6),
            )
            for index in range(count)
        ]
        if _try_retime_outline_nodes_to_cadence(
            probes,
            transcript_segments=transcript,
            duration_seconds=duration_seconds,
            minimum_seconds=minimum_seconds,
            maximum_seconds=maximum_seconds,
            allow_short_final_tail=allow_short_final_tail,
        ) is not None:
            return count
    return None


def _transcript_overlap_index(intervals: Iterable[dict[str, Any]]):
    """Index starts and prefix-max ends; retain exact overlap semantics."""
    ordered = sorted(intervals, key=lambda segment: float(segment["start_seconds"]))
    starts = [float(segment["start_seconds"]) for segment in ordered]
    prefix_ends: list[float] = []
    latest = -math.inf
    for segment in ordered:
        latest = max(latest, float(segment["end_seconds"]))
        prefix_ends.append(latest)

    def overlapping(start: float, end: float) -> list[dict[str, Any]]:
        lower = bisect_right(prefix_ends, start + TIMELINE_TOLERANCE_SECONDS)
        upper = bisect_left(starts, end - TIMELINE_TOLERANCE_SECONDS)
        return [segment for segment in ordered[lower:upper]
                if float(segment["end_seconds"]) > start + TIMELINE_TOLERANCE_SECONDS]

    return overlapping


def _try_retime_outline_nodes_to_cadence(
    nodes: list[tuple[str, dict[str, Any], float, float]],
    *,
    transcript_segments: Iterable[dict[str, Any]],
    duration_seconds: float,
    minimum_seconds: float,
    maximum_seconds: float,
    allow_short_final_tail: bool,
) -> list[tuple[str, dict[str, Any], float, float]] | None:
    """Snap one continuous section to legal transcript cuts and valid pacing.

    The model supplies the ordered visual beats and approximate cut locations.
    This host-owned pass resolves the clock with a dynamic program: cuts must
    be transcript/word boundaries, every non-final frame must satisfy the
    exact cadence, and total movement from the model's proposed cuts is
    minimized. A provider timestamp error is not a reason to spend another
    full model request when a legal source boundary can preserve beat order.
    """
    if not nodes:
        return None
    section_start = float(nodes[0][2])
    section_end = float(nodes[-1][3])
    if (
        section_end <= section_start
        or any(
            abs(float(previous[3]) - float(current[2])) > TIMELINE_TOLERANCE_SECONDS
            for previous, current in zip(nodes, nodes[1:])
        )
    ):
        return None
    if allow_short_final_tail and abs(section_end - duration_seconds) > TIMELINE_TOLERANCE_SECONDS:
        return None

    source_intervals = _transcript_interval_map(transcript_segments)
    overlapping_intervals = _transcript_overlap_index(source_intervals.values())

    def cadence_allows_interval(start: float, end: float, *, is_final_tail: bool = False) -> bool:
        span = end - start
        if span <= 0:
            return False
        overlapping = overlapping_intervals(start, end)
        if not overlapping:
            return False
        if minimum_seconds <= span <= maximum_seconds:
            return True
        if is_final_tail and allow_short_final_tail and span < minimum_seconds:
            return span > 0
        if span <= maximum_seconds:
            return False
        # A real pause is not another visual beat. Let the current frame hold
        # through an internal silent tail when its spoken portion fits cadence;
        # the next cut must still land on the next legal speech boundary.
        latest_spoken_end = max(
            min(end, float(segment["end_seconds"])) for segment in overlapping
        )
        return (
            latest_spoken_end - start <= maximum_seconds + PACING_ROUNDING_TOLERANCE_SECONDS
            and _transcript_gap_is_silent(
                latest_spoken_end, end, transcript_segments=transcript_segments,
            )
        )

    if len(nodes) == 1:
        return nodes if cadence_allows_interval(section_start, section_end, is_final_tail=allow_short_final_tail) else None

    word_boundaries = {round(section_start, 6), round(section_end, 6)}
    for segment in transcript_segments:
        if not isinstance(segment, dict):
            continue
        if "text" in segment and not has_spoken_text(segment["text"]):
            continue
        for key in ("start_seconds", "end_seconds"):
            try:
                marker = float(segment.get(key))
            except (TypeError, ValueError, OverflowError):
                continue
            if math.isfinite(marker) and section_start < marker < section_end:
                word_boundaries.add(round(marker, 6))
        for word in segment.get("words") or []:
            if not isinstance(word, dict):
                continue
            for key in ("start", "end"):
                try:
                    marker = float(word.get(key))
                except (TypeError, ValueError, OverflowError):
                    continue
                if math.isfinite(marker) and section_start < marker < section_end:
                    word_boundaries.add(round(marker, 6))

    choices = sorted(word_boundaries)
    targets = [float(node[2]) for node in nodes[1:]]
    states: dict[float, tuple[float, tuple[float, ...]]] = {}
    for cut_index, target in enumerate(targets):
        cuts_before = cut_index + 1
        frames_after = len(nodes) - cuts_before
        earliest = section_start + cuts_before * minimum_seconds
        if allow_short_final_tail and frames_after:
            latest_tail_floor = (frames_after - 1) * minimum_seconds + 1e-6
            latest = section_end - latest_tail_floor
        else:
            latest = section_end - frames_after * minimum_seconds
        feasible_boundaries = [
            boundary for boundary in choices[1:-1]
            if earliest - 1e-7 <= boundary <= latest + 1e-7
        ]
        next_states: dict[float, tuple[float, tuple[float, ...]]] = {}
        for boundary in feasible_boundaries:
            if cut_index == 0:
                if cadence_allows_interval(section_start, boundary):
                    next_states[boundary] = (abs(boundary - target), (boundary,))
                continue
            for previous_boundary, (prior_cost, prior_path) in states.items():
                if cadence_allows_interval(previous_boundary, boundary):
                    candidate = (prior_cost + abs(boundary - target), prior_path + (boundary,))
                    current = next_states.get(boundary)
                    if current is None or candidate[0] < current[0]:
                        next_states[boundary] = candidate
        if not next_states:
            return None
        states = next_states

    best: tuple[float, tuple[float, ...]] | None = None
    for last_boundary, (cost, path) in states.items():
        tail_valid = cadence_allows_interval(
            last_boundary, section_end, is_final_tail=allow_short_final_tail,
        )
        if tail_valid and (best is None or cost < best[0]):
            best = (cost, path)
    if best is None:
        return None

    cut_points = (section_start, *best[1], section_end)
    return [
        (provider_node_id, node, round(cut_points[index], 6), round(cut_points[index + 1], 6))
        for index, (provider_node_id, node, _start, _end) in enumerate(nodes)
    ]


def _silent_gap_intervals_for_items(
    items: Iterable[dict[str, Any]],
    *,
    duration_seconds: float,
    transcript_segments: Iterable[dict[str, Any]] | None,
) -> list[dict[str, float]]:
    """Project provider timeline gaps that are entirely transcription silence."""
    windows: list[tuple[float, float]] = []
    for item in items:
        if not isinstance(item, dict):
            continue
        try:
            start = float(item.get("start_seconds"))
            end = float(item.get("end_seconds"))
        except (TypeError, ValueError, OverflowError):
            continue
        if math.isfinite(start) and math.isfinite(end) and end > start:
            windows.append((start, end))
    windows.sort(key=lambda value: (value[0], value[1]))
    gaps: list[dict[str, float]] = []
    previous_end = 0.0
    for start, end in windows:
        if start > previous_end + TIMELINE_TOLERANCE_SECONDS and _transcript_gap_is_silent(
            previous_end, start, transcript_segments=transcript_segments,
        ):
            gaps.append({"start_seconds": round(previous_end, 6), "end_seconds": round(start, 6)})
        previous_end = max(previous_end, end)
    if previous_end < duration_seconds - TIMELINE_TOLERANCE_SECONDS and _transcript_gap_is_silent(
        previous_end, duration_seconds, transcript_segments=transcript_segments,
    ):
        gaps.append({"start_seconds": round(previous_end, 6), "end_seconds": round(duration_seconds, 6)})
    return gaps


def _interval_within_any_interval(
    start: float,
    end: float,
    intervals: Iterable[dict[str, Any]] | None,
) -> bool:
    return any(
        start >= float(item.get("start_seconds")) - TIMELINE_TOLERANCE_SECONDS
        and end <= float(item.get("end_seconds")) + TIMELINE_TOLERANCE_SECONDS
        for item in (intervals or [])
        if isinstance(item, dict)
        and isinstance(item.get("start_seconds"), (int, float))
        and isinstance(item.get("end_seconds"), (int, float))
        and float(item["end_seconds"]) > float(item["start_seconds"])
    )


def _canonicalize_transcript_window_ids(
    items: Iterable[dict[str, Any]],
    *,
    transcript_segments: Iterable[dict[str, Any]] | None,
    duration_seconds: float,
    id_field: str = "source_segment_ids",
    label_field: str = "timestamps",
    excluded_intervals: list[dict[str, Any]] | None = None,
) -> list[ValidationIssue]:
    """Make timestamp-derived IDs the only persisted source-window metadata.

    This is intentionally a canonicalization step, not a relaxed validator:
    the model's redundant ID list is discarded and replaced with the exact
    overlap calculated from the validated timestamps.  A window with no
    source segment remains an error; it is never filled with a guessed ID.
    """

    intervals = _transcript_interval_map(transcript_segments)
    if not intervals:
        return []
    ordered = sorted(
        intervals.values(),
        key=lambda item: (item["start_seconds"], item["end_seconds"], item["id"]),
    )
    excluded = _normalise_excluded_transcript_intervals(excluded_intervals)
    issues: list[ValidationIssue] = []
    for item in items:
        if not isinstance(item, dict):
            continue
        node_id = str(item.get("outline_node_id") or item.get("id") or item.get("number") or "")
        try:
            start = float(item.get("start_seconds"))
            end = float(item.get("end_seconds"))
        except (TypeError, ValueError, OverflowError):
            continue
        expected = _overlapping_transcript_segment_ids(
            start=start, end=end, ordered_intervals=ordered, excluded=excluded,
        )
        item[id_field] = sorted(set(expected))
        if not expected:
            issues.append(ValidationIssue(
                node_id or None,
                label_field,
                "the timestamp window must overlap at least one transcript segment",
                {"start_seconds": start, "end_seconds": end},
            ))
    return issues


def _transcript_window_issues(
    items: Iterable[dict[str, Any]],
    *,
    transcript_segments: Iterable[dict[str, Any]] | None,
    duration_seconds: float,
    id_field: str = "source_segment_ids",
    label_field: str = "timestamps",
    excluded_intervals: list[dict[str, Any]] | None = None,
) -> list[ValidationIssue]:
    """Bind each declared frame window to the source context it claims.

    This is deliberately structural rather than an LLM judgment: a frame may
    span a sentence boundary, but it may not claim a segment that does not
    overlap its interval, omit an overlapping segment, or cut through a word
    when word timing is available. The planner remains responsible for choosing
    a meaningful idea boundary; this gate prevents it from silently drifting to
    a different speaker context.
    """

    intervals = _transcript_interval_map(transcript_segments)
    if not intervals:
        return []
    ordered = sorted(intervals.values(), key=lambda item: (item["start_seconds"], item["end_seconds"], item["id"]))
    excluded = _normalise_excluded_transcript_intervals(excluded_intervals)

    issues: list[ValidationIssue] = []
    for item in items:
        if not isinstance(item, dict):
            continue
        node_id = str(item.get("outline_node_id") or item.get("id") or item.get("number") or "")
        try:
            start = float(item.get("start_seconds"))
            end = float(item.get("end_seconds"))
        except (TypeError, ValueError, OverflowError):
            continue
        try:
            declared = sorted({int(value) for value in (item.get(id_field) or [])})
        except (TypeError, ValueError, OverflowError):
            declared = []
        expected = _overlapping_transcript_segment_ids(
            start=start, end=end, ordered_intervals=ordered, excluded=excluded,
        )
        if declared != expected:
            issues.append(ValidationIssue(
                node_id or None,
                label_field,
                "the frame must declare exactly the transcript segments overlapping its timestamp window",
                {"declared_source_segment_ids": declared, "overlapping_source_segment_ids": expected},
            ))

        # A cut in the middle of a transcribed word is not a context boundary.
        # If a provider did not return word timings, segment-level binding above
        # remains the strongest evidence available and this sub-check is skipped.
        for boundary in (start, end):
            if boundary <= TIMELINE_TOLERANCE_SECONDS or boundary >= duration_seconds - TIMELINE_TOLERANCE_SECONDS:
                continue
            for segment in ordered:
                if not (
                    float(segment["start_seconds"]) + TIMELINE_TOLERANCE_SECONDS < boundary <
                    float(segment["end_seconds"]) - TIMELINE_TOLERANCE_SECONDS
                ):
                    continue
                words = segment.get("words") or []
                if not words:
                    if segment.get("timing_granularity") == "segment":
                        issues.append(ValidationIssue(
                            node_id or None, label_field,
                            "the frame cut falls inside a provider-timed segment; use a genuine segment boundary",
                            {"boundary_seconds": boundary, "segment_id": segment["id"],
                             "nearest_legal_transcript_boundaries_seconds": [float(segment["start_seconds"]), float(segment["end_seconds"])]},
                        ))
                    continue
                markers = [float(segment["start_seconds"]), float(segment["end_seconds"])]
                for word in words:
                    if not isinstance(word, dict):
                        continue
                    for key in ("start", "end"):
                        try:
                            marker = float(word.get(key))
                        except (TypeError, ValueError, OverflowError):
                            continue
                        if math.isfinite(marker):
                            markers.append(marker)
                if markers and min(abs(boundary - marker) for marker in markers) > PACING_ROUNDING_TOLERANCE_SECONDS:
                    nearest_legal_boundaries = sorted({
                        round(marker, 6)
                        for marker in markers
                        if abs(boundary - marker) > PACING_ROUNDING_TOLERANCE_SECONDS
                    }, key=lambda marker: (abs(boundary - marker), marker))[:8]
                    issues.append(ValidationIssue(
                        node_id or None,
                        label_field,
                        "the frame cut falls inside a spoken word; move it to a transcript/word boundary so speaker context stays intact",
                        {
                            "boundary_seconds": boundary,
                            "segment_id": segment["id"],
                            "nearest_legal_transcript_boundaries_seconds": sorted(nearest_legal_boundaries),
                        },
                    ))
                break
    return issues


def _pacing_window_issues(
    items: Iterable[dict[str, Any]],
    *,
    duration_seconds: float,
    genre: str | None,
    enforce_pacing: bool,
    label_field: str = "timestamps",
    legacy_without_context: bool = False,
    transcript_segments: Iterable[dict[str, Any]] | None = None,
) -> list[ValidationIssue]:
    """Return host-cadence violations without changing provider timestamps."""

    policy = pacing_policy_for(genre or DEFAULT_GENRE, duration_seconds)
    if legacy_without_context:
        legacy_runtime = runtime_policy_for(genre or DEFAULT_GENRE)
        if not legacy_runtime.enforces_static_pacing or duration_seconds < MIN_DURATION_FOR_STATIC_PACING:
            return []
        minimum_seconds = MIN_STATIC_IMAGE_SECONDS
        maximum_seconds = MAX_STATIC_IMAGE_SECONDS
        rule_text = (
            f"static-image span must stay between {minimum_seconds:.0f} and {maximum_seconds:.0f} seconds"
        )
    else:
        if not enforce_pacing or not policy.enabled or policy.maximum_seconds is None:
            return []
        minimum_seconds = policy.minimum_seconds
        maximum_seconds = policy.maximum_seconds
        rule_text = policy.rule_text
    if not enforce_pacing and not legacy_without_context:
        return []
    ordered = [item for item in items if isinstance(item, dict)]
    issues: list[ValidationIssue] = []
    for index, item in enumerate(ordered):
        try:
            start = float(item.get("start_seconds"))
            end = float(item.get("end_seconds"))
        except (TypeError, ValueError, OverflowError):
            continue
        # This is a visual cadence contract.  A frame legitimately remains on
        # screen while the source is silent, so its full wall-clock interval is
        # the duration the viewer actually experiences.
        span = end - start
        is_final = index == len(ordered) - 1
        too_long = span > maximum_seconds + (
            TIMELINE_TOLERANCE_SECONDS if legacy_without_context else PACING_ROUNDING_TOLERANCE_SECONDS
        )
        if too_long and transcript_segments is not None:
            # A frame may legitimately remain visible after its last spoken
            # word while the source is silent.  That tail is held by the
            # coverage policy; it is not another visual beat and cannot be
            # repaired by inventing a slide in the pause.  Keep the hard
            # cadence for the source-backed portion of the frame and exempt
            # only a provably silent tail beyond that portion.
            if _frame_has_short_spoken_span_and_silent_tail(
                start,
                end,
                maximum_seconds=maximum_seconds,
                transcript_segments=transcript_segments,
            ):
                too_long = False
        too_short = (
            not is_final
            and minimum_seconds is not None
            and span < minimum_seconds - (
                PACING_ROUNDING_TOLERANCE_SECONDS if not legacy_without_context else TIMELINE_TOLERANCE_SECONDS
            )
        )
        if too_long or too_short:
            node_id = str(item.get("outline_node_id") or item.get("id") or item.get("number") or "")
            offending = {"start_seconds": start, "end_seconds": end, "span_seconds": span, "final_tail": is_final}
            if transcript_segments is not None:
                overlapping_ids = _transcript_segment_ids_for_window(
                    start=start,
                    end=end,
                    transcript_segments=transcript_segments,
                )
                nearby_boundaries: set[float] = set()
                source_intervals = _transcript_interval_map(transcript_segments)
                for segment in source_intervals.values():
                    segment_start = float(segment["start_seconds"])
                    segment_end = float(segment["end_seconds"])
                    if segment_end <= start - maximum_seconds or segment_start >= end + maximum_seconds:
                        continue
                    nearby_boundaries.add(round(segment_start, 6))
                    nearby_boundaries.add(round(segment_end, 6))
                    for word in segment.get("words") or []:
                        if not isinstance(word, dict):
                            continue
                        for key in ("start", "end"):
                            try:
                                marker = float(word.get(key))
                            except (TypeError, ValueError, OverflowError):
                                continue
                            if math.isfinite(marker) and start - maximum_seconds <= marker <= end + maximum_seconds:
                                nearby_boundaries.add(round(marker, 6))
                offending.update({
                    "overlapping_source_segment_ids": overlapping_ids,
                    "nearby_transcript_boundaries_seconds": sorted(nearby_boundaries),
                })
            issues.append(ValidationIssue(
                node_id or None,
                label_field,
                rule_text,
                offending,
            ))
    return issues


def validate_plan(raw: dict[str, Any], *, duration_seconds: float, segment_ids: Iterable[int],
                  expected_language: str | None = None,
                  outline_nodes: dict[str, dict[str, Any]] | None = None,
                  claim_map: dict[str, list[str]] | None = None,
                  genre: str | None = None,
                  genre_module_metadata: dict[str, Any] | None = None,
                  genre_module_context: str | None = None,
                  excluded_node_ids: Iterable[str] | None = None,
                  enforce_pacing: bool = False,
                  transcript_segments: Iterable[dict[str, Any]] | None = None,
                  compile_image_prompts: bool = True) -> dict[str, Any]:
    """Validate Stage 2 metadata and compile every image prompt locally.

    Luna chooses the lesson wording and the concrete scene subject.  It does
    not get to choose the image layout or write free-form prompt prose; those
    are deterministic render-contract concerns below.
    """
    if not isinstance(raw, dict) or raw.get("version") != 2:
        raise PlanValidationError("Planner must return version 2 JSON.")
    title = _text(raw.get("title"), "title", maximum=300)
    language = _plan_language(raw.get("transcript_language"))
    selected_genre = _plan_genre(genre or raw.get("genre") or DEFAULT_GENRE)
    runtime_policy = runtime_policy_for(selected_genre)
    if transcript_segments is not None:
        transcript_segments = list(transcript_segments)
    if raw.get("genre") is not None and _plan_genre(raw.get("genre")) != selected_genre:
        raise PlanValidationError("Plan genre does not match the selected genre module.")
    module_value = genre_module_metadata if genre_module_metadata is not None else raw.get("genre_module")
    normalized_module = (
        _normalise_genre_module_metadata(module_value, genre=selected_genre)
        if module_value is not None else None
    )
    module_context_value = genre_module_context if genre_module_context is not None else raw.get("genre_module_context")
    if module_context_value is not None:
        module_context_value = _text(
            module_context_value,
            "genre_module_context",
            maximum=MAX_MODULE_CONTEXT_CHARS,
        )
    if expected_language is not None and language != _plan_language(expected_language, "expected transcript language"):
        raise PlanValidationError("Plan language does not match the selected transcript language.")
    coverage = raw.get("coverage_policy")
    if not isinstance(coverage, dict):
        raise PlanValidationError("coverage_policy is required.")
    coverage_mode = _text(coverage.get("mode"), "coverage_policy.mode", maximum=40)
    if coverage_mode not in {"continuous", "hold_last"}:
        raise PlanValidationError("coverage_policy.mode must be continuous or hold_last.")
    coverage_note = _text(coverage.get("description"), "coverage_policy.description", maximum=800)
    excluded = (
        {str(value) for value in (excluded_node_ids or ()) if str(value)}
        if excluded_node_ids is not None
        else {str(value) for value in (raw.get("excluded_node_ids") or ()) if str(value)}
    )
    if outline_nodes is not None:
        unknown_excluded = excluded - set(outline_nodes)
        if unknown_excluded:
            raise PlanValidationError(
                "Plan excluded_node_ids must reference known outline nodes.",
                issues=(ValidationIssue(None, "excluded_node_ids", "must reference known outline nodes", sorted(unknown_excluded)),),
            )
    excluded_intervals = _excluded_intervals(outline_nodes, excluded)
    ordered_outline_ids = _ordered_outline_node_ids(outline_nodes)
    first_outline_id = ordered_outline_ids[0] if ordered_outline_ids else None
    last_outline_id = ordered_outline_ids[-1] if ordered_outline_ids else None
    first_bookend_excluded = bool(first_outline_id and first_outline_id in excluded)
    last_bookend_excluded = bool(last_outline_id and last_outline_id in excluded)
    raw_slides = raw.get("slides")
    maximum_slides = len(outline_nodes) - len(excluded) if outline_nodes is not None else MAX_SLIDES
    if not isinstance(raw_slides, list) or not raw_slides or len(raw_slides) > maximum_slides:
        raise PlanValidationError(f"Planner must return between 1 and {maximum_slides} slides.")
    raw_slides = _canonicalise_provider_outline_node_ids(
        raw_slides, outline_nodes=outline_nodes, excluded_node_ids=excluded,
    )
    pacing_enabled = bool(
        enforce_pacing
        and (
            pacing_policy_for(selected_genre, duration_seconds).enabled
            if transcript_segments is not None
            else runtime_policy.enforces_static_pacing
            and duration_seconds >= MIN_DURATION_FOR_STATIC_PACING
        )
    )
    known_ids = {int(value) for value in segment_ids}
    slides: list[dict[str, Any]] = []
    ordered_items: list[tuple[int, dict[str, Any]]] = []
    for candidate in raw_slides:
        if not isinstance(candidate, dict):
            raise PlanValidationError("Every slide must be an object.")
        try:
            candidate_number = int(candidate.get("number"))
        except (TypeError, ValueError, OverflowError) as exc:
            raise PlanValidationError("Slide numbers must be integers.") from exc
        ordered_items.append((candidate_number, candidate))
    silent_gap_intervals = _silent_gap_intervals_for_items(
        [item for _, item in sorted(ordered_items, key=lambda pair: pair[0])],
        duration_seconds=duration_seconds,
        transcript_segments=transcript_segments,
    )
    if silent_gap_intervals and coverage_mode == "continuous":
        # The provider may not know that a transcription contains a real
        # pause.  Derive the execution policy from the source timeline so the
        # previous valid frame is held over that pause rather than forcing a
        # fabricated slide into it.
        coverage_mode = "hold_last"
        coverage_note = (
            f"{coverage_note} Natural transcript silence is held on the previous available frame."
        )
    allow_hold_last = coverage_mode == "hold_last" and bool(excluded or silent_gap_intervals)

    def gap_is_holdable(start: float, end: float) -> bool:
        return (
            _interval_is_excluded(start, end, excluded_intervals)
            or _interval_within_any_interval(start, end, silent_gap_intervals)
        )
    construction_history: list[str] = []
    palette_history: list[str] = []
    camera_history: list[str] = []
    for number, item in sorted(ordered_items, key=lambda pair: pair[0]):
        start = _finite(item.get("start_seconds"), f"slide {number} start")
        end = _finite(item.get("end_seconds"), f"slide {number} end")
        if start < 0 or end <= start or end > duration_seconds + TIMELINE_TOLERANCE_SECONDS:
            raise PlanValidationError(f"Slide {number} has invalid timestamps.")
        if end - start > MAX_LEAF_SECONDS + TIMELINE_TOLERANCE_SECONDS:
            raise PlanValidationError(f"Slide {number} exceeds the 75-second leaf limit; split it at an idea boundary.")
        ids = item.get("source_segment_ids")
        if transcript_segments is None:
            if not isinstance(ids, list) or not ids or len(ids) > 1000 or any(not isinstance(value, int) or value not in known_ids for value in ids):
                raise PlanValidationError(f"Slide {number} has invalid source_segment_ids.")
        else:
            if not isinstance(ids, list) or len(ids) > 1000:
                raise PlanValidationError(f"Slide {number} has invalid source_segment_ids.")
            ids = _transcript_segment_ids_for_window(
                start=start,
                end=end,
                transcript_segments=transcript_segments,
                excluded_intervals=excluded_intervals,
            )
            if not ids:
                raise PlanValidationError(
                    f"Slide {number} timestamp window does not overlap a transcript segment.",
                    issues=(ValidationIssue(
                        str(item.get("outline_node_id") or number),
                        "timestamps",
                        "the timestamp window must overlap at least one transcript segment",
                        {"start_seconds": start, "end_seconds": end},
                    ),),
                )
        template = _text(item.get("template"), f"slide {number} template", maximum=20)
        if template not in runtime_policy.allowed_templates:
            raise PlanValidationError(f"Slide {number} has an invalid template.")
        outline_node_id = _text(item.get("outline_node_id"), f"slide {number} outline_node_id", minimum=3, maximum=20)
        on_image = item.get("on_image_text")
        if not isinstance(on_image, dict):
            raise PlanValidationError(f"Slide {number} on_image_text is required.")
        if outline_nodes is not None:
            # A committed source note is immutable provenance, not generated copy.
            # Bind it by canonical node ID; never ask the image planner to echo it.
            if outline_node_id not in outline_nodes:
                raise _plan_issue(outline_node_id, "outline_node_id",
                                  "must reference a committed outline node", outline_node_id)
            on_image = {
                **on_image,
                "speaker_note": str(outline_nodes[outline_node_id].get("speaker_note") or "").strip(),
            }
        missing_on_image = [key for key in ("heading", "key_points", "keywords", "speaker_note") if key not in on_image]
        if missing_on_image:
            raise PlanValidationError(
                f"Slide {number} on_image_text is missing required fields: {', '.join(missing_on_image)}.",
                issues=(ValidationIssue(
                    node_id=outline_node_id,
                    field="on_image_text",
                    rule="heading, key_points, keywords, and speaker_note are required",
                    offending_text=missing_on_image,
                ),),
            )
        points_raw = on_image.get("key_points")
        expected_claims_for_slide: list[str] | None = None
        if claim_map is not None:
            expected_claims_for_slide = claim_map.get(outline_node_id)
            if expected_claims_for_slide is None:
                raise _plan_issue(
                    outline_node_id,
                    "outline_node_id",
                    "must match exactly one outline node with committed distilled claims",
                    outline_node_id,
                )
            # The claim artifact is the source of truth. Replace provider
            # paraphrases, omissions, and extra bullets before validating the
            # visual metadata so every downstream artifact stays identical.
            claim_limit = (
                (1 if template == "hero" else 2 if template == "full_scene" else len(expected_claims_for_slide))
                if runtime_policy.structured_facts
                else len(expected_claims_for_slide)
            )
            points_raw = list(expected_claims_for_slide[:claim_limit])
        if not isinstance(points_raw, list):
            raise PlanValidationError(f"Slide {number} on_image_text.key_points must be a list.")
        if runtime_policy.structured_facts:
            point_limit = 4 if template == "split_teach" else 2 if template == "full_scene" else 1
            point_floor = 2 if template == "split_teach" else 1 if template == "full_scene" else 0
        else:
            point_limit = runtime_policy.max_outline_points
            point_floor = runtime_policy.min_outline_points
        if len(points_raw) < point_floor or len(points_raw) > point_limit:
            raise PlanValidationError(
                f"Slide {number} {template} requires {point_floor} to {point_limit} concise key points."
            )
        keywords_raw = on_image.get("keywords")
        if expected_claims_for_slide is not None and runtime_policy.structured_facts and template in {"split_teach", "full_scene"}:
            candidate_is_usable = isinstance(keywords_raw, list) and len(keywords_raw) == len(points_raw)
            if candidate_is_usable:
                for candidate, point in zip(keywords_raw, points_raw):
                    if (
                        not isinstance(candidate, str)
                        or not _canonical_phrase(candidate)
                        or _keyword_is_numeric_only(candidate)
                        or _is_question_like(candidate)
                        or _canonical_phrase(candidate) not in _canonical_phrase(point)
                    ):
                        candidate_is_usable = False
                        break
                    try:
                        _validate_visible_language(candidate, language, f"slide {number} keyword")
                    except (PlanValidationError, SchemaValidationError):
                        candidate_is_usable = False
                        break
            if candidate_is_usable and len({_canonical_phrase(value) for value in keywords_raw}) != len(keywords_raw):
                candidate_is_usable = False
            if not candidate_is_usable:
                keywords_raw = _derive_distinct_keywords([str(point) for point in points_raw])
        if not isinstance(keywords_raw, list) or len(keywords_raw) > MAX_PLANNER_POINTS:
            raise PlanValidationError(f"Slide {number} keywords must contain at most {MAX_PLANNER_POINTS} items.")
        try:
            heading = (
                _normalise_declarative_heading(
                    on_image.get("heading") or "", language=language,
                    field=f"slide {number} on_image_text.heading",
                )
                if runtime_policy.structured_facts else
                _text(on_image.get("heading") or "", f"slide {number} on_image_text.heading", maximum=160)
            )
            heading = _validate_visible_language(
                heading, language, f"slide {number} on_image_text.heading",
                require_declarative=runtime_policy.structured_facts,
            )
            description = _normalise_description(
                on_image.get("description"),
                heading=heading,
                language=language,
                node_id=outline_node_id,
                require_declarative=runtime_policy.structured_facts,
            )
            points = [
                _validate_visible_language(value, language, f"slide {number} on_image_text.key_point")
                for value in points_raw
            ]
            keywords = [
                _validate_visible_language(
                    _text(value, f"slide {number} keyword", maximum=80), language, f"slide {number} keyword",
                    require_declarative=runtime_policy.structured_facts,
                )
                for value in keywords_raw
            ]
        except (PlanValidationError, SchemaValidationError) as exc:
            if isinstance(exc, PlanValidationError):
                raise
            raise PlanValidationError(str(exc), issues=getattr(exc, "issues", ())) from exc
        bullet_icon_concepts = _normalise_bullet_icon_concepts(
            on_image.get("bullet_icon_concepts"), node_id=outline_node_id,
            template=template, point_count=len(points), keywords=keywords, points=points,
        )
        if runtime_policy.structured_facts and template in {"split_teach", "full_scene"}:
            if len(keywords) != len(points):
                raise PlanValidationError(
                    f"Slide {number} {template} requires exactly one keyword for every key point.",
                    issues=(ValidationIssue(
                        outline_node_id, "keywords", "one bold keyword must map to each factual bullet",
                        {"keywords": keywords, "key_points": points},
                    ),),
                )
            if len({_canonical_phrase(keyword) for keyword in keywords}) != len(keywords):
                raise PlanValidationError(f"Slide {number} keywords must be distinct across its bullets.")
            for point_index, (point, keyword) in enumerate(zip(points, keywords), 1):
                if _canonical_phrase(keyword) not in _canonical_phrase(point):
                    raise PlanValidationError(
                        f"Slide {number} keyword {point_index} must be an exact contiguous part of its matching bullet.",
                        issues=(ValidationIssue(
                            outline_node_id, "keywords", "keyword must be selected from the matching key point", keyword,
                        ),),
                    )
        elif keywords:
            # Hero has one title/description line, not bullet keyword metadata.
            # Discard this redundant provider field deterministically; the
            # visible title and description remain source-controlled.
            keywords = []
        on_image_text = {
            "heading": heading,
            "description": description,
            "key_points": points,
            "keywords": keywords,
            "bullet_icon_concepts": bullet_icon_concepts,
            "speaker_note": _text(on_image.get("speaker_note") or "", f"slide {number} on_image_text.speaker_note", required=False, maximum=500),
        }
        scene_subject = _text(item.get("scene_subject"), f"slide {number} scene_subject", minimum=20, maximum=1200)
        if template == "split_teach":
            scene_subject = _normalise_split_scene_subject(scene_subject)
        metadata_context = {
            "topic": _text(item.get("topic"), f"slide {number} topic", maximum=300),
            "narrative_purpose": _text(item.get("narrative_purpose"), f"slide {number} narrative_purpose", maximum=1000),
            "scene_subject": scene_subject,
            "on_image_text": on_image_text,
        }
        metaphor_raw = item.get("metaphor")
        if template == "split_teach" and isinstance(metaphor_raw, dict):
            # Luna can place the same scenic companion in the metaphor name
            # or visual_logic instead of scene_subject.  Keep the repair
            # boundary local to those rejected visual fields; topic, claims,
            # timing, and the rest of the slide remain untouched.
            metaphor_raw = dict(metaphor_raw)
            for key in ("name", "visual_logic"):
                value = metaphor_raw.get(key)
                if isinstance(value, str):
                    metaphor_raw[key] = _normalise_split_scene_subject(value)
        metaphor = _normalise_metaphor(metaphor_raw, node_id=outline_node_id)
        _validate_physical_visual_brief(
            {
                "scene_subject": scene_subject,
                "metaphor": metaphor,
            },
            node_id=outline_node_id,
            template=template,
        )
        if template == "full_scene" and _has_misleading_gas_metaphor({
            "topic": metadata_context["topic"],
            "scene_subject": scene_subject,
            "metaphor": metaphor,
        }):
            scene_subject = _neutralise_gas_literal_language(scene_subject)
            metaphor = {
                key: _neutralise_gas_literal_language(value)
                for key, value in metaphor.items()
            }
            metadata_context["scene_subject"] = scene_subject
            if _has_misleading_gas_metaphor({
                "topic": metadata_context["topic"],
                "scene_subject": scene_subject,
                "metaphor": metaphor,
            }):
                raise _plan_issue(
                    outline_node_id,
                    "scene_subject",
                    "a gas or gas mixture must be illustrated as particles, atmosphere, or molecular flow rather than a literal liquid, drink, fruit, or solid object",
                    scene_subject,
                )
        annotation_context = {
            **metadata_context,
            **({"cinematic_continuity": item["cinematic_continuity"]} if runtime_policy.id == "cinematic-storyboard" and isinstance(item.get("cinematic_continuity"), dict) else {}),
            "outline_node_id": outline_node_id,
            # Annotation obligations must use the same visible claim
            # projection that is persisted in plan.md/images.json. The full
            # claim artifact remains available upstream, but hidden hero
            # claims cannot justify a diegetic mark on the rendered frame.
            "claim_statements": list(points),
        }
        annotation_input = _repair_required_annotation_input(
            raw=item.get("diegetic_annotations"), slide=annotation_context,
            node_id=outline_node_id, template=template, language=language,
            require_annotation=runtime_policy.requires_full_scene_annotation,
        )
        annotations = _normalise_annotations(
            annotation_input, node_id=outline_node_id,
            template=template, language=language,
            require_annotation=runtime_policy.requires_full_scene_annotation,
            detail_is_visible=runtime_policy.id != "cinematic-storyboard",
        )
        if template in {"full_scene", "hero"}:
            quantity_issues = _quantity_contract_issues(
                annotation_context,
                annotations,
            )
            if quantity_issues:
                raise PlanValidationError(
                    f"Slide {number} quantity annotations failed the quantity-kind device contract.",
                    issues=tuple(quantity_issues),
                )
        if runtime_policy.requires_hero_bookends and template == "hero" and _requires_hero_annotation(metadata_context) and not annotations:
            raise _plan_issue(
                outline_node_id,
                "diegetic_annotations",
                "hero slides with a source quantity require one content-tied annotation using the quantity's required device family",
                item.get("diegetic_annotations"),
            )
        embedded_artifact_raw = item.get("embedded_artifact")
        requires_embedded_artifact = (
            template == "split_teach"
            and _requires_split_sequence_artifact(metadata_context)
        ) or (
            template == "full_scene"
            and len(points) >= 2
            and _requires_embedded_artifact(metadata_context)
        )
        embedded_artifact_raw = _repair_required_artifact_input(
            raw=embedded_artifact_raw, slide=metadata_context,
            node_id=outline_node_id, template=template, language=language,
            points=points, keywords=keywords, required=requires_embedded_artifact,
        )
        embedded_artifact = _normalise_embedded_artifact(
            embedded_artifact_raw, node_id=outline_node_id,
            language=language, required=requires_embedded_artifact, template=template,
        )
        text_box_region = _normalise_text_box_region(
            item.get("text_box_region"), node_id=outline_node_id, template=template,
        )
        if not runtime_policy.structured_facts:
            text_box_region = "no fixed text region; place only source-native marks where the scene requires them"
        construction = None
        if template == "full_scene" and runtime_policy.uses_full_scene_construction:
            construction = classify_full_scene_construction(
                {**metadata_context, "metaphor": metaphor},
                prior_types=tuple(construction_history),
                prior_camera_ids=tuple(camera_history),
            )
        if claim_map is not None:
            expected_claims = expected_claims_for_slide or []
            # Hero art has room for at most one description line. Keep every
            # extracted fact in claim-extraction.json, but make the Stage 2
            # projection use the first committed fact deterministically.
            claim_limit = (
                (1 if template == "hero" else 2 if template == "full_scene" else len(expected_claims))
                if runtime_policy.structured_facts
                else len(expected_claims)
            )
            slide_claims = list(expected_claims[:claim_limit])
            if [_canonical_phrase(value) for value in points] != [_canonical_phrase(value) for value in slide_claims]:
                raise PlanValidationError(
                    f"Slide {number} bullets must copy the committed distilled claims exactly.",
                    issues=(ValidationIssue(
                        outline_node_id, "key_points", "Stage 2 bullets must equal the claim-extraction statements in order",
                        {"claims": slide_claims, "key_points": points},
                    ),),
                )
        camera = select_camera_treatment(
            {**metadata_context, "metaphor": metaphor, "template": template},
            construction_type=construction["type"] if construction is not None else None,
            prior_camera_ids=tuple(camera_history),
            genre=selected_genre,
        )
        slide = {
            "number": number,
            "outline_node_id": outline_node_id,
            "start_seconds": start,
            "end_seconds": end,
            "topic": metadata_context["topic"],
            "narrative_purpose": metadata_context["narrative_purpose"],
            "template": template,
            "visual_type": visual_type_for_template(template, number=number),
            "on_image_text": on_image_text,
            "scene_subject": scene_subject,
            "metaphor": metaphor,
            "diegetic_annotations": annotations,
            "embedded_artifact": embedded_artifact,
            "text_box_region": text_box_region,
            "source_segment_ids": sorted(set(int(value) for value in ids)),
            "camera_treatment": camera["id"],
            "camera_label": camera["label"],
            "camera_angle": camera["angle"],
            "camera_distance": camera["distance"],
            "camera_direction": camera["direction"],
            "camera_framing": camera["framing"],
            "camera_reason": camera["reason"],
            "camera_history": list(camera["prior_camera_ids"]),
        }
        if construction is not None:
            slide.update({
                "construction_type": construction["type"],
                "construction_label": construction["label"],
                "construction_reason": construction["reason"],
                "construction_apparatus": construction["apparatus"],
                "construction_environment": construction["environment"],
                "construction_camera": construction["camera"],
                "construction_history": list(construction["prior_types"]),
                "construction_camera_treatment": construction["camera_treatment"],
            })
        cinematic_continuity = item.get("cinematic_continuity")
        if selected_genre == "cinematic-storyboard" and cinematic_continuity is not None:
            if not isinstance(cinematic_continuity, dict):
                raise PlanValidationError(
                    f"Slide {number} cinematic_continuity must be an object when supplied."
                )
            try:
                continuity_segment_ids = sorted({int(value) for value in cinematic_continuity.get("source_segment_ids") or []})
            except (TypeError, ValueError, OverflowError):
                raise PlanValidationError(f"Slide {number} cinematic_continuity has invalid source segment IDs.") from None
            if transcript_segments is not None:
                # The continuity lock carries the same redundant window
                # metadata as the slide. Keep its shape, but make its IDs
                # follow the timestamp-derived slide projection.
                continuity_segment_ids = sorted(set(int(value) for value in ids))
                cinematic_continuity = dict(cinematic_continuity)
                cinematic_continuity["source_segment_ids"] = continuity_segment_ids
            if continuity_segment_ids != sorted(set(int(value) for value in ids)):
                raise PlanValidationError(
                    f"Slide {number} cinematic_continuity must preserve the exact assigned transcript segment window."
                )
            timestamp_window = cinematic_continuity.get("timestamp_window")
            if not isinstance(timestamp_window, dict):
                raise PlanValidationError(f"Slide {number} cinematic_continuity has no exact timestamp window.")
            try:
                window_start = float(timestamp_window.get("start_seconds"))
                window_end = float(timestamp_window.get("end_seconds"))
            except (TypeError, ValueError, OverflowError):
                raise PlanValidationError(f"Slide {number} cinematic_continuity timestamp window is invalid.") from None
            if abs(window_start - start) > TIMELINE_TOLERANCE_SECONDS or abs(window_end - end) > TIMELINE_TOLERANCE_SECONDS:
                raise PlanValidationError(f"Slide {number} cinematic_continuity timestamp window does not match the plan.")
            slide["cinematic_continuity"] = cinematic_continuity
        if claim_map is not None:
            slide["claim_statements"] = list(
                claim_map[outline_node_id][:(
                    (1 if template == "hero" else 2 if template == "full_scene" else len(claim_map[outline_node_id]))
                    if runtime_policy.structured_facts
                    else len(claim_map[outline_node_id])
                )]
            )
        slide["palette"] = select_concept_palette(
            slide, prior_palette_ids=tuple(palette_history), genre=selected_genre,
        )
        if compile_image_prompts:
            slide["image_prompt"] = compose_image_prompt(
                slide,
                transcript_language=language,
                genre_module_context=module_context_value,
                genre=selected_genre,
            )
            prompt_issues = _compiled_prompt_issues(slide, genre=selected_genre)
            if prompt_issues:
                raise PlanValidationError(
                    f"Slide {number} image_prompt failed the locked visual contract.",
                    issues=tuple(prompt_issues),
                )
        else:
            slide["image_prompt"] = ""
        slide["negative_prompt"] = negative_prompt_for_template(template, genre=selected_genre)
        slide["size"] = IMAGE_GENERATION_SIZE
        slide["quality"] = quality_for_template(template)
        palette_history.append(str(slide["palette"]["id"]))
        if construction is not None:
            construction_history.append(construction["type"])
        camera_history.append(str(camera["id"]))
        slides.append(slide)
    slides.sort(key=lambda slide: slide["number"])
    if [slide["number"] for slide in slides] != list(range(1, len(slides) + 1)):
        raise PlanValidationError("Slide numbers must be sequential from 1.")
    normalized: list[dict[str, Any]] = []
    previous_end = 0.0
    for index, slide in enumerate(slides):
        start = float(slide["start_seconds"])
        end = float(slide["end_seconds"])
        if index == 0:
            if start > TIMELINE_TOLERANCE_SECONDS:
                if not allow_hold_last or not gap_is_holdable(0.0, start):
                    raise PlanValidationError("The first slide must begin at the start of the audio.")
            start = 0.0
        elif abs(start - previous_end) <= TIMELINE_TOLERANCE_SECONDS:
            start = previous_end
        elif start < previous_end:
            raise PlanValidationError("Slides may not overlap.")
        else:
            if not allow_hold_last or not gap_is_holdable(previous_end, start):
                raise PlanValidationError("Slides must cover the audio continuously; planner returned a gap.")
            if normalized:
                normalized[-1] = {
                    **normalized[-1],
                    "end_seconds": round(start, 6),
                }
        if index == len(slides) - 1:
            if abs(end - duration_seconds) <= TIMELINE_TOLERANCE_SECONDS:
                end = duration_seconds
            elif end < duration_seconds:
                if not allow_hold_last or not gap_is_holdable(end, duration_seconds):
                    raise PlanValidationError("The final slide must cover the end of the audio.")
                end = duration_seconds
            else:
                raise PlanValidationError("The final slide ends after the audio duration.")
        previous_end = end
        normalized.append({**slide, "start_seconds": round(start, 6), "end_seconds": round(end, 6)})
    if not normalized:
        raise PlanValidationError("At least one eligible slide is required after claim quarantine.")
    pacing_issues = _pacing_window_issues(
        normalized,
        duration_seconds=duration_seconds,
        genre=selected_genre,
        enforce_pacing=pacing_enabled,
        legacy_without_context=transcript_segments is None,
        transcript_segments=transcript_segments,
    )
    if transcript_segments is not None:
        pacing_issues.extend(
            _canonicalize_transcript_window_ids(
                normalized,
                transcript_segments=transcript_segments,
                duration_seconds=duration_seconds,
                excluded_intervals=excluded_intervals,
            )
        )
        for slide in normalized:
            continuity = slide.get("cinematic_continuity")
            if isinstance(continuity, dict):
                continuity = dict(continuity)
                continuity["source_segment_ids"] = list(slide.get("source_segment_ids") or [])
                slide["cinematic_continuity"] = continuity
            if compile_image_prompts:
                slide["image_prompt"] = compose_image_prompt(
                    slide,
                    transcript_language=language,
                    genre_module_context=module_context_value,
                    genre=selected_genre,
                )
                prompt_issues = _compiled_prompt_issues(slide, genre=selected_genre)
                if prompt_issues:
                    raise PlanValidationError(
                        f"Slide {slide['number']} image_prompt failed the locked visual contract.",
                        issues=tuple(prompt_issues),
                    )
        pacing_issues.extend(
            _transcript_window_issues(
                normalized,
                transcript_segments=transcript_segments,
                duration_seconds=duration_seconds,
                excluded_intervals=excluded_intervals,
            )
        )
    if pacing_issues:
        raise PlanValidationError(
            "Slide timing/context windows do not satisfy the selected frame-pacing contract.",
            issues=tuple(pacing_issues),
        )
    if runtime_policy.requires_hero_bookends and not first_bookend_excluded and normalized[0]["template"] != "hero":
        raise PlanValidationError("The first slide must use the hero template unless the first outline node was quarantined.")
    if runtime_policy.requires_hero_bookends and not last_bookend_excluded and normalized[-1]["template"] != "hero":
        raise PlanValidationError("The final slide must use the hero template unless the final outline node was quarantined.")
    interior_slides = (
        [
            slide for slide in normalized
            if slide.get("outline_node_id") not in {first_outline_id, last_outline_id}
        ]
        if outline_nodes is not None
        else normalized[1:-1]
    )
    if runtime_policy.requires_hero_bookends and any(slide["template"] == "hero" for slide in interior_slides):
        raise PlanValidationError("Hero is reserved for exactly the first and final slides.")
    body = interior_slides if runtime_policy.requires_hero_bookends else normalized
    if runtime_policy.enforces_template_mix and len(normalized) >= 10:
        body_slide_count = len(body)
        full_scene_body_count = sum(slide["template"] == "full_scene" for slide in body)
        full_scene_share = full_scene_body_count / body_slide_count
        if not 0.10 <= full_scene_share <= 0.22:
            raise PlanValidationError("Full-scene slides must occupy 10% to 22% of the body slides in a deck of ten or more slides.")
        split_teach_body_count = sum(slide["template"] == "split_teach" for slide in body)
        split_share = split_teach_body_count / body_slide_count
        if split_share < 0.75:
            raise PlanValidationError("At least 75% of body slides must use split_teach; hero bookends are excluded.")
    if outline_nodes is not None:
        expected_node_ids = set(outline_nodes) - excluded
        actual_node_ids = [slide["outline_node_id"] for slide in normalized]
        if len(actual_node_ids) != len(set(actual_node_ids)) or set(actual_node_ids) != expected_node_ids:
            raise PlanValidationError("Every outline node must map to exactly one slide.")
        for slide in normalized:
            node = outline_nodes[slide["outline_node_id"]]
            if slide["template"] != node.get("template"):
                raise _plan_issue(slide["outline_node_id"], "template",
                                  "must preserve its outline template assignment", slide["template"])
            node_start = float(node["start_seconds"])
            node_end = float(node["end_seconds"])
            slide_start = float(slide["start_seconds"])
            slide_end = float(slide["end_seconds"])
            start_extension_is_excluded = (
                slide_start <= node_start + TIMELINE_TOLERANCE_SECONDS
                and _interval_is_excluded(slide_start, node_start, excluded_intervals)
            )
            end_extension_is_excluded = (
                slide_end >= node_end - TIMELINE_TOLERANCE_SECONDS
                and _interval_is_excluded(node_end, slide_end, excluded_intervals)
            )
            start_extension_is_silent = (
                slide_start <= node_start + TIMELINE_TOLERANCE_SECONDS
                and slide_start < node_start - TIMELINE_TOLERANCE_SECONDS
                and _transcript_gap_is_silent(
                    slide_start, node_start, transcript_segments=transcript_segments,
                )
            )
            end_extension_is_silent = (
                slide_end >= node_end - TIMELINE_TOLERANCE_SECONDS
                and slide_end > node_end + TIMELINE_TOLERANCE_SECONDS
                and _transcript_gap_is_silent(
                    node_end, slide_end, transcript_segments=transcript_segments,
                )
            )
            if (
                (
                    abs(slide_start - node_start) > TIMELINE_TOLERANCE_SECONDS
                    and not start_extension_is_excluded
                    and not start_extension_is_silent
                )
                or (
                    abs(slide_end - node_end) > TIMELINE_TOLERANCE_SECONDS
                    and not end_extension_is_excluded
                    and not end_extension_is_silent
                )
            ):
                raise _plan_issue(slide["outline_node_id"], "timestamps",
                                  "timestamps must match its outline node",
                                  {"start_seconds": slide_start, "end_seconds": slide_end})
            if slide["source_segment_ids"] != list(node.get("source_segment_ids") or []):
                raise _plan_issue(slide["outline_node_id"], "source_segment_ids",
                                  "source_segment_ids must exactly match its outline node", slide["source_segment_ids"])
            if slide["on_image_text"]["speaker_note"] != str(node.get("speaker_note") or "").strip():
                raise _plan_issue(slide["outline_node_id"], "on_image_text.speaker_note",
                                  "must preserve its speaker note exactly", slide["on_image_text"]["speaker_note"])
    if language == "hindi" and not any(
        DEVANAGARI_RE.search(slide["on_image_text"]["heading"])
        for slide in normalized
    ):
        raise PlanValidationError("Hindi plans must render their educational text in Devanagari.")
    normalized_result = {
        "version": 2,
        "title": title,
        "transcript_language": language,
        "genre": selected_genre,
        "visual_language": visual_language_for_genre(selected_genre),
        "coverage_policy": {"mode": coverage_mode, "description": coverage_note},
        "excluded_node_ids": sorted(excluded, key=lambda value: tuple(int(part) for part in value.split("."))),
        "excluded_intervals": excluded_intervals,
        "slides": normalized,
    }
    if normalized_module is not None:
        normalized_result["genre_module"] = normalized_module
    if module_context_value is not None:
        normalized_result["genre_module_context"] = module_context_value
    # These fields are added by the local Stage 2 owner after Luna's response
    # is validated. Preserve and validate them when a committed plan is read
    # back so a plan file cannot silently lose its attempt identity during a
    # reuse check.
    if "session_id" in raw:
        normalized_result["session_id"] = _text(raw.get("session_id"), "plan session_id", minimum=1, maximum=120)
    if "attempt" in raw:
        try:
            attempt = int(raw.get("attempt"))
        except (TypeError, ValueError, OverflowError) as exc:
            raise PlanValidationError("plan attempt must be a positive integer.") from exc
        if attempt < 1:
            raise PlanValidationError("plan attempt must be a positive integer.")
        normalized_result["attempt"] = attempt
    if "request_key" in raw:
        normalized_result["request_key"] = _text(raw.get("request_key"), "plan request_key", minimum=1, maximum=1000)
    if "transcript_sha256" in raw:
        transcript_hash = raw.get("transcript_sha256")
        if not isinstance(transcript_hash, str) or not SHA256_RE.fullmatch(transcript_hash):
            raise PlanValidationError("plan transcript_sha256 must be a lowercase SHA-256 digest.")
        normalized_result["transcript_sha256"] = transcript_hash
    claim_hash = raw.get("claim_extraction_sha256")
    if claim_hash is not None:
        if not isinstance(claim_hash, str) or not SHA256_RE.fullmatch(claim_hash):
            raise PlanValidationError(
                "claim_extraction_sha256 must be a lowercase SHA-256 digest.",
                issues=(ValidationIssue(
                    None, "claim_extraction_sha256",
                    "must match the committed claim-extraction.json artifact", claim_hash,
                ),),
            )
        normalized_result["claim_extraction_sha256"] = claim_hash
    cinematic_lock = raw.get("cinematic_lock")
    if cinematic_lock is not None:
        if selected_genre != "cinematic-storyboard" or not isinstance(cinematic_lock, dict):
            raise PlanValidationError("cinematic_lock is only valid for a cinematic-storyboard plan.")
        if cinematic_lock.get("path") != CINEMATIC_LOCK_MANIFEST_PATH:
            raise PlanValidationError("plan cinematic_lock must point to cinematic-lock-manifest.json.")
        for field in ("sha256", "artifact_sha256"):
            if not isinstance(cinematic_lock.get(field), str) or not SHA256_RE.fullmatch(str(cinematic_lock.get(field))):
                raise PlanValidationError(f"plan cinematic_lock.{field} must be a lowercase SHA-256 digest.")
        normalized_result["cinematic_lock"] = {
            "path": CINEMATIC_LOCK_MANIFEST_PATH,
            "sha256": str(cinematic_lock["sha256"]),
            "artifact_sha256": str(cinematic_lock["artifact_sha256"]),
            "reference_conditioning": dict(cinematic_lock.get("reference_conditioning") or {})
            if isinstance(cinematic_lock.get("reference_conditioning"), dict) else {},
        }
    return normalized_result


def compose_image_prompt(slide: dict[str, Any], *, transcript_language: str,
                         genre_module_context: str | None = None,
                         render_context_ref: str = RENDER_CONTEXT_REFERENCE,
                         genre: str | None = None) -> str:
    # ``genre_module_context`` remains an API-compatible argument for old
    # callers, but session policy is transported once in render-context and
    # is never inlined into a per-slide image prompt. Still infer the selected
    # policy from that context when a legacy caller omits the explicit ID;
    # otherwise a cinematic module could silently fall back to education.
    selected_genre = genre or slide.get("genre")
    if not selected_genre and genre_module_context:
        selected_genre = runtime_policy_for(genre_module_context).id
    runtime_policy = runtime_policy_for(selected_genre or DEFAULT_GENRE)
    language = _plan_language(transcript_language)
    language_instruction = {
        "hindi": "Render only exact supplied Hindi text. Devanagari only; no Roman/Hinglish, formulas, abbreviations, or extra text.",
        "english": "Render only the exact supplied English text; do not translate or add text.",
    }[language]
    template = template_for_slide(slide)
    on_image = slide["on_image_text"]
    heading = ascii_digits(str(on_image.get("heading") or "").strip())
    description = _normalise_description(
        on_image.get("description"),
        heading=heading,
        language=language,
        node_id=str(slide.get("outline_node_id") or slide.get("number") or "unknown"),
        require_declarative=runtime_policy.structured_facts,
    )
    points = [ascii_digits(str(value).strip()) for value in on_image.get("key_points") or [] if str(value).strip()]
    keywords = [ascii_digits(str(value).strip()) for value in on_image.get("keywords") or [] if str(value).strip()]
    bullet_lines = []
    for index, point in enumerate(points, 1):
        keyword = keywords[index - 1] if index <= len(keywords) else "(none)"
        bullet_lines.append(
            f"{index}. exact bullet {json.dumps(point, ensure_ascii=False)}; "
            f"bold-gold keyword {json.dumps(keyword, ensure_ascii=False)}"
        )
    bulleted_points = "\n".join(bullet_lines) or "(none)"
    keyword_list = ", ".join(keywords) or "(none)"
    subject = ascii_digits(str(slide.get("scene_subject") or slide.get("topic") or "").strip())
    metaphor = slide.get("metaphor") if isinstance(slide.get("metaphor"), dict) else {
        "name": "subject-specific physical relationship",
        "visual_logic": "Use one spatial relationship that directly explains the supplied subject.",
    }
    metaphor = {
        "name": ascii_digits(metaphor.get("name")),
        "visual_logic": ascii_digits(metaphor.get("visual_logic")),
    }
    annotations = [
        {**item, "label": ascii_digits(item.get("label")), "detail": ascii_digits(item.get("detail"))}
        for item in slide.get("diegetic_annotations") or [] if isinstance(item, dict)
    ]
    artifact = slide.get("embedded_artifact") if isinstance(slide.get("embedded_artifact"), dict) else {"kind": "none", "items": []}
    if template == "split_teach" and str(artifact.get("kind") or "none").strip().casefold() != "sequence":
        artifact = {"kind": "none", "items": []}
    palette = slide.get("palette") if isinstance(slide.get("palette"), dict) else select_concept_palette(slide, genre=runtime_policy.id)
    text_box_region = ascii_digits(str(slide.get("text_box_region") or "fixed left text panel").strip())
    annotation_lines = "\n".join(
        (
            f"- QUANTITY KIND: {kind} | DEVICE FAMILY: {device} | "
            f"DEVICE RULE: {QUANTITY_KIND_DEVICE_RULES.get(kind, {}).get('instruction', 'use the declared device family')} | "
            f"label: {json.dumps(str(item.get('label') or '').strip(), ensure_ascii=False)} | "
            f"{'placement instruction (never render as copy)' if runtime_policy.id == 'cinematic-storyboard' else 'detail'}: {json.dumps(str(item.get('detail') or '').strip(), ensure_ascii=False)}"
        )
        for item in annotations
        for kind in [str(item.get('quantity_kind') or '').strip()]
        for device in [str(item.get('device') or '').strip()]
    ) or "- none"
    artifact_items = artifact.get("items") if isinstance(artifact.get("items"), list) else []
    if template == "split_teach":
        artifact_lines = "\n".join(
            f"- order {int(item.get('order', index))}: label {json.dumps(ascii_digits(str(item.get('label') or '').strip()), ensure_ascii=False)}"
            for index, item in enumerate(artifact_items, 1) if isinstance(item, dict)
        ) or "- none"
    else:
        artifact_lines = "\n".join(
            f"- order {int(item.get('order', index))}: label {json.dumps(ascii_digits(str(item.get('label') or '').strip()), ensure_ascii=False)}; meaning-tied icon concept {json.dumps(ascii_digits(str(item.get('icon_concept') or '').strip()), ensure_ascii=False)}"
            for index, item in enumerate(artifact_items, 1) if isinstance(item, dict)
        ) or "- none"
    exact_text = (
        f'Heading: {json.dumps(heading, ensure_ascii=False)}\n'
        f'Description (one plain sentence): {json.dumps(description, ensure_ascii=False)}\n'
        "Bullets (render only these exact lines):\n"
        f"{bulleted_points}\n"
        f"Bold-gold keywords, in bullet order: {json.dumps(keyword_list, ensure_ascii=False)}"
    )
    prompt_avoid = (
        "per-bullet illustration or icon, icon column, icon beside bullet text, molecule/globe bullet art, "
        "large companion, detached card, hard split, extra text, unrelated decoration, fantasy or sci-fi filler"
        if template == "split_teach" else negative_prompt_for_template(template)
    )
    subject_line = (
        f"ILLUSTRATION SUBJECT — facts only; do not turn this into a layout or large companion: {subject}"
        if template == "split_teach" else
        f"ILLUSTRATION SUBJECT: {subject}"
    )
    construction = None
    if template == "full_scene" and runtime_policy.uses_full_scene_construction:
        existing_type = str(slide.get("construction_type") or "").strip()
        existing_history = slide.get("construction_history")
        if (
            existing_type in CONSTRUCTION_TYPES
            and isinstance(existing_history, list)
            and all(isinstance(value, str) and value in CONSTRUCTION_TYPES for value in existing_history)
            and str(slide.get("construction_apparatus") or "").strip()
            and str(slide.get("construction_environment") or "").strip()
            and str(slide.get("construction_camera") or "").strip()
        ):
            construction = {
                "type": existing_type,
                "label": str(slide.get("construction_label") or existing_type),
                "reason": str(slide.get("construction_reason") or "content-shape classification"),
                "apparatus": str(slide["construction_apparatus"]),
                "environment": str(slide["construction_environment"]),
                "camera": str(slide["construction_camera"]),
                "prior_types": list(existing_history),
            }
        else:
            construction = classify_full_scene_construction(
                slide,
                prior_types=tuple(value for value in (existing_history or []) if isinstance(value, str)),
            )
    camera = None
    existing_camera_id = str(slide.get("camera_treatment") or "").strip()
    existing_camera_history = slide.get("camera_history")
    if (
        existing_camera_id
        and isinstance(existing_camera_history, list)
        and all(isinstance(value, str) for value in existing_camera_history)
        and all(str(slide.get(field) or "").strip() for field in (
            "camera_label", "camera_angle", "camera_distance", "camera_direction", "camera_framing",
        ))
    ):
        camera = {
            "id": existing_camera_id,
            "label": str(slide["camera_label"]),
            "angle": str(slide["camera_angle"]),
            "distance": str(slide["camera_distance"]),
            "direction": str(slide["camera_direction"]),
            "framing": str(slide["camera_framing"]),
            "reason": str(slide.get("camera_reason") or "deck assignment"),
            "instruction": str(slide.get("construction_camera") or "Follow the assigned camera treatment."),
            "prior_camera_ids": list(existing_camera_history),
        }
    elif construction is not None and isinstance(slide.get("construction_camera_treatment"), dict):
        camera = dict(slide["construction_camera_treatment"])
    else:
        camera = select_camera_treatment(
            {**slide, "template": template},
            construction_type=construction["type"] if construction is not None else None,
            prior_camera_ids=tuple(value for value in (existing_camera_history or []) if isinstance(value, str)),
            genre=runtime_policy.id,
        )
    prior_camera_ids = [str(value) for value in camera.get("prior_camera_ids") or []]
    camera_block = (
        f"CAMERA TREATMENT: id={camera['id']}; angle={camera['angle']}; distance={camera['distance']}; "
        f"direction={camera['direction']}; framing={camera['framing']}. Use it; avoid a recent repeat when valid."
    )
    cinematic_continuity = (
        slide.get("cinematic_continuity")
        if runtime_policy.id == "cinematic-storyboard" and isinstance(slide.get("cinematic_continuity"), dict)
        else None
    )
    continuity_block = ""
    if cinematic_continuity is not None:
        reference_lines: list[str] = []
        reference_images: list[str] = []
        for reference in cinematic_continuity.get("active_references") or []:
            if not isinstance(reference, dict):
                continue
            reference_lines.append(
                f"- {reference.get('kind')} {reference.get('name')} | sheet={reference.get('sheet_path')} "
                f"sheet_sha256={reference.get('sheet_sha256')} | panel_ids={','.join(str(value) for value in reference.get('panel_ids') or [])}"
            )
            reference_lines.extend(f"  VERBATIM SHEET LINE: {line}" for line in reference.get("lines") or [])
            if reference.get("sheet_path") and reference.get("sheet_sha256"):
                reference_images.append(
                    f"{reference.get('sheet_path')} ({reference.get('sheet_sha256')})"
                )
        continuity_block = (
            "CINEMATIC STORY CONTINUITY LOCK — mandatory for this slide:\n"
            f"LOCK MANIFEST: {cinematic_continuity.get('manifest_path')} "
            f"semantic_sha256={cinematic_continuity.get('manifest_sha256')}\n"
            f"ASSIGNED TRANSCRIPT WINDOW: segment_ids={json.dumps(list(cinematic_continuity.get('source_segment_ids') or []), ensure_ascii=False)}; "
            f"start_seconds={cinematic_continuity.get('timestamp_window', {}).get('start_seconds') if isinstance(cinematic_continuity.get('timestamp_window'), dict) else ''}; "
            f"end_seconds={cinematic_continuity.get('timestamp_window', {}).get('end_seconds') if isinstance(cinematic_continuity.get('timestamp_window'), dict) else ''}\n"
            f"VISUAL BEAT: {cinematic_continuity.get('visual_beat')}\n"
            f"EXACT TRANSCRIPT EVIDENCE: {json.dumps(list(cinematic_continuity.get('evidence_quotes') or []), ensure_ascii=False)}\n"
            f"STARTING STATE: {cinematic_continuity.get('starting_state')}\n"
            f"STATE CHANGES: {json.dumps(list(cinematic_continuity.get('state_changes') or []), ensure_ascii=False)}\n"
            f"ENDING STATE: {cinematic_continuity.get('ending_state')}\n"
            f"STATE ALIGNMENT AUDIT: {json.dumps(cinematic_continuity.get('state_alignment') or {}, ensure_ascii=False)}\n"
            "ACTIVE REFERENCES — use these exact persisted sheet lines; do not re-describe identity or environment from memory:\n"
            f"{chr(10).join(reference_lines) or '- none'}\n"
            "REFERENCE IMAGE ARTIFACTS ATTACHED BY THE ADAPTER WHEN THE LIVE ROUTE ACCEPTS THEM:\n"
            f"{chr(10).join(reference_images) or '- none'}\n"
            "IDENTITY LOCK: character face, body, hair, age, defining marks, and persistent design remain unchanged. "
            "STATE LOCK: only the declared wardrobe, prop, physical-condition, lighting, time, and environmental changes may differ. "
            "Do not introduce an entity or location absent from these locks."
        )
    construction_block = ""
    if construction is not None:
        prior_memory = ", ".join(construction["prior_types"]) if construction["prior_types"] else "none"
        construction_block = (
            "MANDATORY CONSTRUCTION CLASSIFICATION: "
            f"type={construction['type']}; label={construction['label']}; reason={construction['reason']}. "
            "This local assignment is enforced and may not be replaced by a generic scenic composition.\n"
            f"DECK CONSTRUCTION MEMORY: prior full_scene construction types in slide order={prior_memory}. "
            "Do not reuse a type that dominates this history when a different content-supported construction is assigned.\n"
            "COMPOSITION BUILD ORDER — SKELETON FIRST:\n"
            f"1. Lay down the explanatory apparatus first: {construction['apparatus']}. "
            "Treat this apparatus as the canvas skeleton; it must remain visible and cannot be silently dropped.\n"
            "2. Place the exact heading, description, and factual bullets into the quiet region around that skeleton, "
            "with the required small bullet markers and bold keywords.\n"
            f"3. Generate the environmental illustration second, behind and around the skeleton: {construction['environment']}. "
            "The environment is supporting texture, not a replacement composition.\n"
            "CONSTRUCTION CAMERA: use the assigned camera treatment below inside this construction; do not substitute a generic viewpoint.\n"
            "Only construction type=system_orbit may use a wide orbital Earth shot as its main composition; every other "
            "type must visibly use its assigned diagrammatic construction instead of defaulting to Earth from orbit.\n"
        )
    if runtime_policy.id == "cinematic-storyboard":
        if cinematic_continuity is not None:
            subject = ascii_digits(str(cinematic_continuity["visual_beat"]))
            points = [ascii_digits(str(cinematic_continuity["source_window_text"]))]
            visual_family = subject
            metaphor_decision = "Use the source-scoped visual beat and locked physical state only; no independent metaphor metadata."
        else:
            visual_family = ascii_digits(str(slide.get('narrative_purpose') or 'scene state').strip())
            metaphor_decision = f"name={metaphor.get('name')}; visual logic={metaphor.get('visual_logic')}"
        source_facts = "\n".join(
            f"- SOURCE FACT {index}: {json.dumps(point, ensure_ascii=False)}"
            for index, point in enumerate(points, 1)
        ) or "- none"
        quantity_requirements = _quantity_requirements(_quantity_source_text(slide))
        quantity_lines = "\n".join(
            f"- exact source value: {ascii_digits(requirement.value)} | quantity kind: {requirement.kind} | device family: {requirement.device}"
            for requirement in quantity_requirements
        ) or "- none; do not invent a quantity device"
        artifact_lines = "\n".join(
            f"- order {int(item.get('order', index))}: source-native label {json.dumps(ascii_digits(str(item.get('label') or '').strip()), ensure_ascii=False)}"
            for index, item in enumerate(artifact_items, 1) if isinstance(item, dict)
        ) or "- none"
        return (
            f"Create one cinematic graphic-novel storyboard frame, {IMAGE_GENERATION_SIZE}, full bleed edge to edge.\n\n"
            "TEMPLATE: full_scene (internal schema label only; do not render a template, card, or presentation surface).\n"
            f"LAYOUT: apply the full-bleed composition policy in {render_context_ref}; one continuous world, no presentation chrome.\n"
            f"ILLUSTRATION SUBJECT: {subject}\n"
            "VISUAL FAMILY: the source-scoped subject above, never a generic domain image.\n"
            f"STYLE: apply the selected module and cinematic visual-language/physical-fidelity policies in {render_context_ref}.\n"
            "TEXT SCOPE: facts constrain the scene, not captions. Render only supplied scene-native marks; exact labels once, mandatory quantities on matching devices. ASCII 0-9 only; no branding/watermark.\n"
            f"SLIDE FACTS — preserve every distinct source fact without compression:\n{source_facts}\n"
            f"METAPHOR DECISION: {metaphor_decision}\n"
            f"CONCEPT PALETTE: id={palette.get('id')}; secondary={palette.get('secondary_colors')}; mood={palette.get('mood')}; derive the local palette from the scene rather than a fixed deck hue.\n"
            f"{camera_block}\n"
            f"{continuity_block}\n"
            "DIEGETIC ANNOTATIONS — REQUIRED SCENE-NATIVE MARKS (exact labels on real matching devices; no extras):\n"
            f"{annotation_lines}\n"
            f"QUANTITY-KIND DEVICE LOCK: apply {render_context_ref}; exact supplied quantities are mandatory, never bare/vague pointers.\n"
            f"SOURCE QUANTITY REGISTER:\n{quantity_lines}\n"
            f"SOURCE-NATIVE SEQUENCE/ARTIFACT (only when supplied):\n{artifact_lines}\n"
            f"AVOID: apply the selected module, GENERAL AVOID, and physical-fidelity policies in {render_context_ref}; no presentation layouts or unsupported copy."
        )
    if runtime_policy.id != "education":
        source_facts = "\n".join(
            f"- SOURCE FACT {index}: {json.dumps(point, ensure_ascii=False)}"
            for index, point in enumerate(points, 1)
        ) or "- none"
        module_text_data = "\n".join(
            [
                f"- heading metadata (not an automatic layout instruction): {json.dumps(heading, ensure_ascii=False)}",
                f"- description metadata (not an automatic layout instruction): {json.dumps(description, ensure_ascii=False)}",
                *(
                    f"- source statement {index}: {json.dumps(point, ensure_ascii=False)}"
                    for index, point in enumerate(points, 1)
                ),
            ]
        )
        quantity_requirements = _quantity_requirements(_quantity_source_text(slide))
        quantity_lines = "\n".join(
            f"- exact source value: {ascii_digits(requirement.value)} | quantity kind: {requirement.kind} | device family: {requirement.device}"
            for requirement in quantity_requirements
        ) or "- none; do not invent a quantity device"
        generic_artifact_lines = "\n".join(
            f"- order {int(item.get('order', index))}: source-native label {json.dumps(ascii_digits(str(item.get('label') or '').strip()), ensure_ascii=False)}"
            for index, item in enumerate(artifact_items, 1) if isinstance(item, dict)
        ) or "- none"
        return (
            f"Create one frame governed by the selected genre module, {IMAGE_GENERATION_SIZE}, using the session render context.\n\n"
            f"TEMPLATE: {template} is an internal schema label only; follow the selected module's own construction and text policy.\n"
            f"SESSION RENDER CONTEXT: {render_context_ref}. Apply every module file carried by that context; do not import another genre.\n"
            "LAYOUT: use only the selected module's composition grammar; the internal schema label must not become a presentation layout, card, panel, or generic educational scaffold.\n"
            f"ILLUSTRATION SUBJECT: {subject}\n"
            "SOURCE FIDELITY: show only the assigned source-backed event, state, relationship, or transition. Preserve every distinct supplied fact without inventing a new claim.\n"
            f"SLIDE FACTS:\n{source_facts}\n"
            f"METAPHOR DECISION: name={metaphor.get('name')}; visual logic={metaphor.get('visual_logic')}\n"
            f"CONCEPT PALETTE: the selected module defines the palette, material, and lighting treatment; do not import another genre's fixed colors or hierarchy.\n"
            f"{camera_block}\n"
            "TEXT SCOPE: the selected module is the sole authority for whether any in-frame text is allowed and what form it takes. Render exact supplied text or labels only when that module authorizes them; never add unsupported copy, headings, captions, lists, keyword treatment, or branding.\n"
            "SUPPLIED MODULE-GOVERNED TEXT DATA — these are source constraints, not an automatic presentation layout. If the module authorizes text, quote only the relevant supplied source statement; do not render schema metadata unless the module explicitly requires it:\n"
            f"{module_text_data}\n"
            "DIEGETIC ANNOTATIONS — render only when authorized by the selected module and attach each to the matching real subject or device:\n"
            f"{annotation_lines}\n"
            "QUANTITY-KIND DEVICE LOCK: preserve every supplied source quantity exactly; if the selected module authorizes a device, use the matching device family and value, never a bare value or substitution.\n"
            f"SOURCE QUANTITY REGISTER:\n{quantity_lines}\n"
            f"SOURCE-NATIVE SEQUENCE OR ARTIFACT (only when supplied and module-authorized):\n{generic_artifact_lines}\n"
            "WATERMARK: never add one in the image; post-render compositing owns branding.\n"
            f"AVOID: {negative_prompt_for_template(template, genre=runtime_policy.id)}"
        )
    common = (
        f"SESSION RENDER CONTEXT: {render_context_ref}. Use the cached session policy; do not restate it.\n"
        f"TEXT SCOPE: {language_instruction} Speaker_note is narration metadata.\n"
        f"SLIDE FACTS — exact copy:\n{exact_text}\n\n"
        f"{subject_line}\n"
        f"CONCEPT PALETTE: id={palette.get('id')}; secondary={palette.get('secondary_colors')}; diagram={palette.get('diagram_color')}; mood={palette.get('mood')}\n"
        f"METAPHOR DECISION: name={metaphor.get('name')}; visual logic={metaphor.get('visual_logic')}\n"
        f"{camera_block}\n"
        "DIEGETIC ANNOTATIONS — scene-native marks, labels, and values:\n"
        f"{annotation_lines}\n"
        "QUANTITY-KIND DEVICE LOCK: render each source quantity with its exact device family and value; no bare values or substitutions.\n"
        f"AVOID: {prompt_avoid}"
    )
    if template == "split_teach":
        visual_anchor = split_teach_visual_direction(slide)
        return (
            f"Create one educational slide, {IMAGE_GENERATION_SIZE}, for an educational explainer video. "
            "This is one polished slide image, not a document.\n\n"
            "TEMPLATE: split_teach\n"
            f"{SPLIT_TEACH_LAYOUT_SCAFFOLD}\n"
            f"{TEMPLATE_CAMERA_INSTRUCTIONS['split_teach']}\n"
            f"{visual_anchor}\n"
            "LAYOUT (follow the fixed scaffold above):\n"
            f"- TEXT REGION: {text_box_region}\n"
            f"- SEQUENCE CONTENT: kind={artifact.get('kind')}; if sequence, use only these supplied labels in order below the final bullet:\n{artifact_lines}\n"
            + common
            + "\n\nBACKGROUND TEXTURE LAYER: use only dim, concept-specific map, contour, grain, or flow texture from the same world around the copy stack; never use a second illustration column.\n"
            + "\n\nTYPE 1 FINAL LOCK: text leads inside one full-bleed scene, never a separate picture. Keep the per-bullet icon column empty; only the optional text-and-arrow sequence chain may enter the text panel. Follow PRIMARY VISUAL ANCHOR; no scenic companion, impossible effect, or decorative filler.\n"
            + f"\nThe image must contain no more than {len(points)} bullet points, no extra explanatory copy, and no text except the exact supplied text, supplied annotations, and supplied artifact labels."
        )
    if template == "full_scene":
        return (
            f"Create one educational slide, {IMAGE_GENERATION_SIZE}. Full-bleed illustration filling the frame.\n\n"
            "TEMPLATE: full_scene\n"
            + construction_block
            + "ONE CONTINUOUS SCENE: construct the scene as one physically plausible world captured by one camera. "
            "The quiet copy region, the main subject, and every diagram mark must share lighting, perspective, scale, "
            "and atmosphere. Never place a separate illustration beside a separate card.\n"
            f"{TEMPLATE_CAMERA_INSTRUCTIONS['full_scene']}\n"
            "FULL-SCENE FACT STRUCTURE: render every supplied factual claim as its own scannable bullet; preserve exact wording, never compress claims.\n"
            "SMALL BULLET MARKERS: begin each factual line with one small gold bullet and bold exactly its matching keyword.\n"
            "NUMERIC KEYWORD LOCK: numeric keywords must also be bold gold, never plain.\n"
            f"LAYOUT — EMPTY-REGION TEXT BOX: use the assigned quiet region `{text_box_region}` beside the explanatory structure. Keep copy in a restrained same-scene scrim; no outlined card or floating caption panel.\n"
            "DIEGETIC ANNOTATIONS: make every supplied label and endpoint a scene-native mark that points to, measures, bounds, or names the actual subject; do not add unrelated labels.\n"
            "Use the METAPHOR DECISION as the single organizing idea. A shield must read as shielding, a layer as bounded strata, and a measurement as a visible scale; every supporting mark must depict an identifiable slide-specific thing or be omitted.\n"
            "FULL-CANVAS COVERAGE: distribute relevant subject, texture, light, relationships, and annotations across the whole 1536x864 frame. No unused empty quadrant and no unrelated filler.\n"
            "No other text appears except the exact supplied text, supplied annotations, and supplied artifact labels.\n\n"
            + common
            + "\n\nFINAL FULL-SCENE RELATIONSHIP LOCK: keep one continuous real environment and one coherent camera. Preserve every named entity in its real state and scale; use a comparison vehicle only when the source facts explicitly frame it as an analogy. Follow the assigned construction, keep every supplied value on its scene-native mark, and omit generic supporting glyphs.\n"
        )
    return (
        f"Create one cinematic educational slide, {IMAGE_GENERATION_SIZE}. Full-bleed illustration filling the entire frame edge to edge.\n\n"
        "TEMPLATE: hero\n"
        "HERO STRUCTURE: create one dominant, realistic, physically plausible hero subject that owns the frame. "
        "For an Earth or atmosphere title, use a calm stationary Earth-from-orbit view with the curved horizon and "
        "one coherent atmospheric layer; do not add competing subjects or effects unless the exact supplied facts "
        "require them as literal objects. "
        "If a measurement is supplied, place only one small diegetic gauge, axis, or labeled arrow where it measures "
        "the real subject; do not draw a context-free arrow.\n"
        "TITLE HIERARCHY: place the exact heading as a large bold two-tier title block in a calm empty region, and "
        "place the one exact description line below it in a visibly smaller, lighter weight. Keep the title and "
        "description on separate lines with clear hierarchy. Use the supplied gold keyword accent only when one is "
        "provided. Keep the heading restrained enough to remain a title, use at most two lines, and place the title/subtitle in the lower-left or another genuinely quiet region. Do not put the title in a detached bordered card or add any other copy or decorative text.\n"
        f"{TEMPLATE_CAMERA_INSTRUCTIONS['hero']}\n"
        "LAYOUT (follow exactly): use a dark-to-transparent scrim or natural shadow only where needed to keep the "
        "two-tier title legible while preserving the underlying scene. Build the image around the selected physical metaphor and concept palette.\n"
        "DIEGETIC ANNOTATIONS: when supplied below, draw each label directly into the illustrated scene through the listed device family. The mark must point to, measure, bound, order, or name the actual subject; never render it as a detached caption overlay.\n"
        f"{annotation_lines}\n"
        "Render every supplied annotation label and its named endpoint/detail verbatim; do not shorten, paraphrase, or replace named endpoints with only numbers.\n"
        "No other text appears anywhere except the exact supplied text, supplied diegetic annotations, and supplied artifact labels.\n\n"
        + common
        + "\n\nFINAL HERO RESTRAINT LOCK: one realistic subject must dominate the frame. Use at most one compact, content-tied diegetic device; render its quantity kind honestly and keep the title as a calm two-tier block with one smaller subtitle beneath it. No unrelated competing subject or decorative mark.\n"
    )


def compiler_image_map(plan: dict[str, Any], *, session_id: str, duration_seconds: float,
                       attempt: int | None = None, request_key: str | None = None,
                       plan_sha256: str | None = None,
                       render_context_ref: str = RENDER_CONTEXT_REFERENCE,
                       render_context_sha256: str | None = None) -> dict[str, Any]:
    selected_genre = _plan_genre(plan.get("genre") or DEFAULT_GENRE)
    runtime_policy = runtime_policy_for(selected_genre)
    slides = []
    for slide in plan["slides"]:
        template = str(slide["template"])
        slides.append({
            "number": slide["number"], "start_seconds": slide["start_seconds"], "end_seconds": slide["end_seconds"],
            "image": f"images/{slide['number']:03d}.png", "topic": slide["topic"],
            "transcript_language": plan["transcript_language"],
            "narrative_purpose": slide["narrative_purpose"], "template": template,
            "visual_type": visual_type_for_template(template, number=int(slide["number"])),
            "outline_node_id": slide["outline_node_id"], "on_image_text": slide["on_image_text"],
            "scene_subject": slide["scene_subject"],
            "metaphor": slide["metaphor"],
            "diegetic_annotations": slide["diegetic_annotations"],
            "embedded_artifact": slide["embedded_artifact"],
            "text_box_region": slide["text_box_region"],
            "camera_treatment": slide["camera_treatment"],
            "camera_label": slide["camera_label"],
            "camera_angle": slide["camera_angle"],
            "camera_distance": slide["camera_distance"],
            "camera_direction": slide["camera_direction"],
            "camera_framing": slide["camera_framing"],
            "camera_reason": slide["camera_reason"],
            "camera_history": list(slide["camera_history"]),
            **({
                "construction_type": slide["construction_type"],
                "construction_label": slide["construction_label"],
                "construction_reason": slide["construction_reason"],
                "construction_apparatus": slide["construction_apparatus"],
                "construction_environment": slide["construction_environment"],
                "construction_camera": slide["construction_camera"],
                "construction_history": list(slide["construction_history"]),
                "construction_camera_treatment": slide["construction_camera_treatment"],
            } if template == "full_scene" and runtime_policy.uses_full_scene_construction else {}),
            "palette": slide["palette"],
            **({"cinematic_continuity": slide["cinematic_continuity"]} if isinstance(slide.get("cinematic_continuity"), dict) else {}),
            "render_context_ref": render_context_ref,
            "image_prompt": compose_image_prompt(
                slide,
                transcript_language=plan["transcript_language"],
                render_context_ref=render_context_ref,
                genre=selected_genre,
            ),
            "negative_prompt": negative_prompt_for_template(template, genre=selected_genre), "size": IMAGE_GENERATION_SIZE,
            "quality": quality_for_template(template), "final_file": f"{int(slide['number']):03d}.png",
            "image_sha256": slide.get("image_sha256"),
            "source_segment_ids": slide["source_segment_ids"],
        })
        if "claim_statements" in slide:
            slides[-1]["claim_statements"] = list(slide["claim_statements"])
    image_map = {
        "version": 2,
        "session_id": session_id,
        "transcript_language": plan["transcript_language"],
        "genre": plan.get("genre") or DEFAULT_GENRE,
        "genre_module": plan.get("genre_module"),
        "genre_module_context": plan.get("genre_module_context"),
        "canvas": dict(CANVAS),
        "audio_duration_seconds": round(float(duration_seconds), 6),
        "gap_policy": plan["coverage_policy"],
        "visual_language": plan["visual_language"],
        "render_context": {
            "path": render_context_ref,
            **({"sha256": str(render_context_sha256)} if render_context_sha256 else {}),
        },
        "claim_extraction": "claim-extraction.json",
        "claim_extraction_sha256": plan.get("claim_extraction_sha256"),
        "excluded_node_ids": list(plan.get("excluded_node_ids") or []),
        "excluded_intervals": list(plan.get("excluded_intervals") or []),
        **({"cinematic_lock": dict(plan["cinematic_lock"])} if isinstance(plan.get("cinematic_lock"), dict) else {}),
        "slides": slides,
    }
    if attempt is not None:
        image_map["attempt"] = int(attempt)
    if request_key is not None:
        image_map["request_key"] = str(request_key)
    if plan_sha256 is not None:
        image_map["plan_sha256"] = str(plan_sha256)
    return image_map


def validate_image_map(value: dict[str, Any], *, session_id: str, duration_seconds: float,
                       require_image_hashes: bool = False,
                       require_render_context: bool = False,
                       enforce_pacing: bool = False,
                       transcript_segments: Iterable[dict[str, Any]] | None = None) -> dict[str, Any]:
    if not isinstance(value, dict) or value.get("version") != 2 or value.get("session_id") != session_id:
        raise ImageMapValidationError("images.json has an invalid version or session ID.")
    if value.get("claim_extraction") != "claim-extraction.json":
        raise ImageMapValidationError("images.json must point to the committed claim-extraction.json artifact.")
    claim_hash = value.get("claim_extraction_sha256")
    if not isinstance(claim_hash, str) or not SHA256_RE.fullmatch(claim_hash):
        raise ImageMapValidationError("images.json must carry the hash of claim-extraction.json.")
    try:
        _plan_language(value.get("transcript_language"), "images.json transcript_language")
    except SchemaValidationError as exc:
        raise ImageMapValidationError(str(exc)) from exc
    render_context = value.get("render_context")
    render_context_path = None
    render_context_hash = None
    if render_context is not None:
        if not isinstance(render_context, dict):
            raise ImageMapValidationError("images.json render_context must be an object.")
        render_context_path = str(render_context.get("path") or "").strip()
        render_context_hash = render_context.get("sha256")
        if render_context_path != RENDER_CONTEXT_REFERENCE:
            raise ImageMapValidationError("images.json render_context must point to render-context.json.")
        if render_context_hash is not None and (not isinstance(render_context_hash, str) or not SHA256_RE.fullmatch(render_context_hash)):
            raise ImageMapValidationError("images.json render_context.sha256 must be a lowercase SHA-256 digest.")
    if require_render_context and (
        render_context_path != RENDER_CONTEXT_REFERENCE
        or not isinstance(render_context_hash, str)
        or not SHA256_RE.fullmatch(render_context_hash)
    ):
        raise ImageMapValidationError("images.json must carry the verified render-context.json reference and hash.")
    try:
        map_genre = _plan_genre(
            value.get("genre") or (value.get("genre_module") or {}).get("id") or DEFAULT_GENRE,
            "images.json genre",
        )
        map_module = value.get("genre_module")
        if map_module is not None:
            map_module = _normalise_genre_module_metadata(
                map_module, genre=map_genre, field="images.json genre_module",
            )
        map_module_context = value.get("genre_module_context")
        if map_module_context is not None:
            map_module_context = _text(
                map_module_context,
                "images.json genre_module_context",
                maximum=MAX_MODULE_CONTEXT_CHARS,
            )
    except SchemaValidationError as exc:
        raise ImageMapValidationError(str(exc)) from exc
    runtime_policy = runtime_policy_for(map_genre)
    cinematic_lock = value.get("cinematic_lock")
    if map_genre == "cinematic-storyboard":
        if not isinstance(cinematic_lock, dict):
            raise ImageMapValidationError("Cinematic images.json must carry its committed lock manifest reference.")
        if cinematic_lock.get("path") != CINEMATIC_LOCK_MANIFEST_PATH:
            raise ImageMapValidationError("Cinematic images.json lock path is invalid.")
        if not isinstance(cinematic_lock.get("sha256"), str) or not SHA256_RE.fullmatch(str(cinematic_lock.get("sha256"))):
            raise ImageMapValidationError("Cinematic images.json lock semantic SHA-256 is missing.")
        if not isinstance(cinematic_lock.get("artifact_sha256"), str) or not SHA256_RE.fullmatch(str(cinematic_lock.get("artifact_sha256"))):
            raise ImageMapValidationError("Cinematic images.json lock artifact SHA-256 is missing.")
    canvas = value.get("canvas")
    if canvas != dict(CANVAS):
        raise ImageMapValidationError("images.json must declare the 1536x864 30fps canvas.")
    if abs(_finite(value.get("audio_duration_seconds"), "audio_duration_seconds") - duration_seconds) > TIMELINE_TOLERANCE_SECONDS:
        raise ImageMapValidationError("images.json duration does not match the probed audio.")
    excluded_node_ids = [str(item) for item in (value.get("excluded_node_ids") or []) if str(item)]
    excluded_intervals = value.get("excluded_intervals") or []
    if excluded_node_ids:
        if (value.get("gap_policy") or {}).get("mode") != "hold_last":
            raise ImageMapValidationError("images.json must use hold_last coverage when claim nodes are quarantined.")
        if not isinstance(excluded_intervals, list) or {
            str(item.get("outline_node_id")) for item in excluded_intervals if isinstance(item, dict)
        } != set(excluded_node_ids):
            raise ImageMapValidationError("images.json excluded intervals must match its quarantined node IDs.")
        for item in excluded_intervals:
            if not isinstance(item, dict):
                raise ImageMapValidationError("images.json excluded intervals are malformed.")
            start = _finite(item.get("start_seconds"), "excluded interval start")
            end = _finite(item.get("end_seconds"), "excluded interval end")
            if start < 0 or end <= start:
                raise ImageMapValidationError("images.json excluded intervals must have positive bounds.")
    slides = value.get("slides")
    if not isinstance(slides, list) or not slides:
        raise ImageMapValidationError("images.json has no slides.")
    all_outline_ids = {
        *excluded_node_ids,
        *{
            str(item.get("outline_node_id") or "")
            for item in slides
            if isinstance(item, dict) and str(item.get("outline_node_id") or "")
        },
    }
    try:
        ordered_image_node_ids = sorted(
            all_outline_ids,
            key=lambda value: tuple(int(part) for part in value.split(".")),
        )
    except (TypeError, ValueError):
        ordered_image_node_ids = []
    first_image_node_id = ordered_image_node_ids[0] if ordered_image_node_ids else None
    last_image_node_id = ordered_image_node_ids[-1] if ordered_image_node_ids else None
    first_bookend_excluded = bool(first_image_node_id and first_image_node_id in excluded_node_ids)
    last_bookend_excluded = bool(last_image_node_id and last_image_node_id in excluded_node_ids)
    previous = 0.0
    normalized_slides: list[dict[str, Any]] = []
    cinematic_previous_end: str | None = None
    construction_history: list[str] = []
    palette_history: list[str] = []
    camera_history: list[str] = []
    pacing_enabled = bool(
        enforce_pacing
        and pacing_policy_for(map_genre, duration_seconds).enabled
    )
    for expected, slide in enumerate(slides, 1):
        if not isinstance(slide, dict) or slide.get("number") != expected or slide.get("image") != f"images/{expected:03d}.png":
            raise ImageMapValidationError("images.json slide numbering or paths are invalid.")
        if "overlay" in slide:
            raise ImageMapValidationError("images.json must not contain a post-generation overlay contract.")
        template = slide.get("template")
        if template not in runtime_policy.allowed_templates:
            raise ImageMapValidationError("images.json has an invalid template.")
        if slide.get("visual_type") != visual_type_for_template(str(template), number=expected):
            raise ImageMapValidationError("images.json visual type does not match its template.")
        if slide.get("final_file") != f"{expected:03d}.png":
            raise ImageMapValidationError("images.json final_file values are invalid.")
        if slide.get("size") != IMAGE_GENERATION_SIZE:
            raise ImageMapValidationError("images.json slide size does not match the render canvas.")
        if slide.get("quality") != quality_for_template(str(template)):
            raise ImageMapValidationError("images.json slide quality does not match its template.")
        if render_context_path is not None and slide.get("render_context_ref") != render_context_path:
            raise ImageMapValidationError("images.json slide render_context_ref does not match its session context.")
        image_hash = slide.get("image_sha256")
        if image_hash is None and require_image_hashes:
            raise ImageMapValidationError("images.json must carry every committed image SHA-256 before compilation.")
        if image_hash is not None and (not isinstance(image_hash, str) or not SHA256_RE.fullmatch(image_hash)):
            raise ImageMapValidationError("images.json image_sha256 values must be lowercase SHA-256 digests.")
        if _plan_language(slide.get("transcript_language"), "slide transcript_language") != _plan_language(value.get("transcript_language")):
            raise ImageMapValidationError("images.json slide language does not match its transcript language.")
        on_image = slide.get("on_image_text")
        if not isinstance(on_image, dict):
            raise ImageMapValidationError("images.json is missing its in-image text contract.")
        points = on_image.get("key_points")
        if not isinstance(points, list):
            raise ImageMapValidationError("images.json key points must be a list.")
        if runtime_policy.structured_facts:
            point_floor = 2 if template == "split_teach" else 1 if template == "full_scene" else 0
            point_limit = 4 if template == "split_teach" else 2 if template == "full_scene" else 1
        else:
            point_floor = runtime_policy.min_outline_points
            point_limit = runtime_policy.max_outline_points
        if not point_floor <= len(points) <= point_limit:
            raise ImageMapValidationError("images.json key point density does not match its template.")
        map_language = _plan_language(value.get("transcript_language"), "images.json transcript_language")
        try:
            heading = _validate_visible_language(
                str(on_image.get("heading") or ""), map_language, f"images.json slide {expected} heading",
                require_declarative=runtime_policy.structured_facts,
            )
            description = _normalise_description(
                on_image.get("description"),
                heading=heading,
                language=map_language,
                node_id=str(slide.get("outline_node_id") or expected),
                require_declarative=runtime_policy.structured_facts,
            )
            normalized_points = [
                _validate_visible_language(str(point), map_language, f"images.json slide {expected} key point")
                for point in points
            ]
            keywords_raw = on_image.get("keywords")
            if not isinstance(keywords_raw, list):
                raise ImageMapValidationError("images.json keywords must be a list.")
            keywords = [
                _validate_visible_language(
                    str(keyword), map_language, f"images.json slide {expected} keyword",
                    require_declarative=runtime_policy.structured_facts,
                )
                for keyword in keywords_raw
            ]
        except (PlanValidationError, SchemaValidationError) as exc:
            raise ImageMapValidationError(str(exc)) from exc
        if runtime_policy.structured_facts and template in {"split_teach", "full_scene"}:
            if len(keywords) != len(normalized_points):
                raise ImageMapValidationError("images.json must carry exactly one keyword for every factual bullet.")
            if any(_canonical_phrase(keyword) not in _canonical_phrase(point) for keyword, point in zip(keywords, normalized_points)):
                raise ImageMapValidationError("images.json keywords must match their corresponding factual bullets.")
        elif keywords:
            keywords = []
        subject = slide.get("scene_subject")
        if not isinstance(subject, str) or len(subject.strip()) < 20:
            raise ImageMapValidationError("images.json is missing a concrete scene subject.")
        source_segment_ids = slide.get("source_segment_ids")
        if (
            not isinstance(source_segment_ids, list)
            or not source_segment_ids
            or any(not isinstance(item, int) or item < 0 for item in source_segment_ids)
        ):
            raise ImageMapValidationError("images.json must retain at least one valid source transcript segment ID per slide.")
        candidate_slide = {
            "number": expected,
            "outline_node_id": str(slide.get("outline_node_id") or expected),
            "source_segment_ids": sorted(set(int(item) for item in source_segment_ids)),
            "topic": str(slide.get("topic") or ""),
            "narrative_purpose": str(slide.get("narrative_purpose") or ""),
            "template": template,
            "on_image_text": {
                "heading": heading,
                "description": description,
                "key_points": normalized_points,
                "keywords": keywords,
                "bullet_icon_concepts": on_image.get("bullet_icon_concepts"),
                "speaker_note": str(on_image.get("speaker_note") or ""),
            },
            "scene_subject": subject,
            "metaphor": slide.get("metaphor"),
            "diegetic_annotations": slide.get("diegetic_annotations"),
            "claim_statements": slide.get("claim_statements"),
            "embedded_artifact": slide.get("embedded_artifact"),
            "text_box_region": slide.get("text_box_region"),
            "palette": slide.get("palette"),
            "camera_treatment": slide.get("camera_treatment"),
            "camera_label": slide.get("camera_label"),
            "camera_angle": slide.get("camera_angle"),
            "camera_distance": slide.get("camera_distance"),
            "camera_direction": slide.get("camera_direction"),
            "camera_framing": slide.get("camera_framing"),
            "camera_reason": slide.get("camera_reason"),
            "camera_history": slide.get("camera_history"),
            "cinematic_continuity": slide.get("cinematic_continuity"),
        }
        if template == "full_scene" and runtime_policy.uses_full_scene_construction:
            candidate_slide.update({
                "construction_type": slide.get("construction_type"),
                "construction_label": slide.get("construction_label"),
                "construction_reason": slide.get("construction_reason"),
                "construction_apparatus": slide.get("construction_apparatus"),
                "construction_environment": slide.get("construction_environment"),
                "construction_camera": slide.get("construction_camera"),
                "construction_history": slide.get("construction_history"),
                "construction_camera_treatment": slide.get("construction_camera_treatment"),
            })
            expected_construction = classify_full_scene_construction(
                candidate_slide,
                prior_types=tuple(construction_history),
                prior_camera_ids=tuple(camera_history),
            )
            construction_fields = (
                "type", "label", "reason", "apparatus", "environment", "camera", "camera_treatment", "prior_types",
            )
            actual_construction = {
                "type": slide.get("construction_type"),
                "label": slide.get("construction_label"),
                "reason": slide.get("construction_reason"),
                "apparatus": slide.get("construction_apparatus"),
                "environment": slide.get("construction_environment"),
                "camera": slide.get("construction_camera"),
                "camera_treatment": slide.get("construction_camera_treatment"),
                "prior_types": slide.get("construction_history"),
            }
            if any(actual_construction[field] != expected_construction[field] for field in construction_fields):
                raise ImageMapValidationError(
                    f"images.json slide {expected} construction classification does not match the deterministic deck assignment."
                )
        try:
            if map_genre == "cinematic-storyboard":
                continuity = candidate_slide.get("cinematic_continuity")
                if not isinstance(continuity, dict):
                    raise ImageMapValidationError(f"images.json cinematic slide {expected} has no continuity lock.")
                if not cinematic_manifest_reference_matches(continuity, str(cinematic_lock.get("sha256") or "")):
                    raise ImageMapValidationError(f"images.json cinematic slide {expected} references a stale continuity lock.")
                try:
                    continuity_segment_ids = sorted({int(item) for item in continuity.get("source_segment_ids") or []})
                except (TypeError, ValueError, OverflowError):
                    raise ImageMapValidationError(f"images.json cinematic slide {expected} has invalid continuity segment IDs.") from None
                if continuity_segment_ids != sorted(set(int(item) for item in source_segment_ids)):
                    raise ImageMapValidationError(f"images.json cinematic slide {expected} continuity window does not match its source segments.")
                timestamp_window = continuity.get("timestamp_window")
                if not isinstance(timestamp_window, dict):
                    raise ImageMapValidationError(f"images.json cinematic slide {expected} has no exact timestamp window.")
                try:
                    window_start = float(timestamp_window.get("start_seconds"))
                    window_end = float(timestamp_window.get("end_seconds"))
                    slide_start = float(slide.get("start_seconds"))
                    slide_end = float(slide.get("end_seconds"))
                except (TypeError, ValueError, OverflowError):
                    raise ImageMapValidationError(f"images.json cinematic slide {expected} timestamp window is invalid.") from None
                if abs(window_start - slide_start) > TIMELINE_TOLERANCE_SECONDS or abs(window_end - slide_end) > TIMELINE_TOLERANCE_SECONDS:
                    raise ImageMapValidationError(f"images.json cinematic slide {expected} timestamp window does not match its plan.")
                if not str(continuity.get("visual_beat") or "").strip() or not continuity.get("evidence_quotes"):
                    raise ImageMapValidationError(f"images.json cinematic slide {expected} has no beat evidence.")
                if not str(continuity.get("starting_state") or "").strip() or not str(continuity.get("ending_state") or "").strip():
                    raise ImageMapValidationError(f"images.json cinematic slide {expected} has no state lock.")
                if cinematic_previous_end is not None and continuity.get("starting_state") != cinematic_previous_end:
                    raise ImageMapValidationError(
                        f"images.json cinematic slide {expected} does not start from the prior ending state."
                    )
                cinematic_previous_end = str(continuity.get("ending_state"))
            candidate_slide["metaphor"] = _normalise_metaphor(candidate_slide["metaphor"], node_id=candidate_slide["outline_node_id"])
            if str(template) == "full_scene" and _has_misleading_gas_metaphor(candidate_slide):
                raise _plan_issue(
                    candidate_slide["outline_node_id"],
                    "scene_subject",
                    "a gas or gas mixture must not be represented as a literal liquid, drink, fruit, or solid object",
                    candidate_slide["scene_subject"],
                )
            candidate_slide["diegetic_annotations"] = _repair_required_annotation_input(
                raw=candidate_slide["diegetic_annotations"], slide=candidate_slide,
                node_id=candidate_slide["outline_node_id"], template=str(template),
                language=map_language,
                require_annotation=runtime_policy.requires_full_scene_annotation,
            )
            candidate_slide["diegetic_annotations"] = _normalise_annotations(
                candidate_slide["diegetic_annotations"], node_id=candidate_slide["outline_node_id"],
                template=str(template), language=map_language,
                require_annotation=runtime_policy.requires_full_scene_annotation,
                detail_is_visible=runtime_policy.id != "cinematic-storyboard",
            )
            if str(template) in {"full_scene", "hero"}:
                quantity_issues = _quantity_contract_issues(
                    candidate_slide, candidate_slide["diegetic_annotations"],
                )
                if quantity_issues:
                    raise ImageMapValidationError(
                        f"images.json slide {expected} quantity annotations failed the quantity-kind device contract: "
                        f"{quantity_issues[0].rule}"
                    )
            if runtime_policy.requires_hero_bookends and str(template) == "hero" and _requires_hero_annotation(candidate_slide) and not candidate_slide["diegetic_annotations"]:
                raise _plan_issue(
                    candidate_slide["outline_node_id"],
                    "diegetic_annotations",
                    "hero slides with a measurable or process fact require one content-tied annotation",
                    candidate_slide["diegetic_annotations"],
                )
            requires_embedded_artifact = (
                str(template) == "split_teach"
                and _requires_split_sequence_artifact(candidate_slide)
            ) or (
                str(template) == "full_scene"
                and len(normalized_points) >= 2
                and _requires_embedded_artifact(candidate_slide)
            )
            candidate_slide["embedded_artifact"] = _repair_required_artifact_input(
                raw=candidate_slide["embedded_artifact"], slide=candidate_slide,
                node_id=candidate_slide["outline_node_id"], template=str(template),
                language=map_language, points=normalized_points, keywords=keywords,
                required=requires_embedded_artifact,
            )
            candidate_slide["embedded_artifact"] = _normalise_embedded_artifact(
                candidate_slide["embedded_artifact"], node_id=candidate_slide["outline_node_id"],
                language=map_language, required=requires_embedded_artifact, template=str(template),
            )
            candidate_slide["text_box_region"] = _normalise_text_box_region(
                candidate_slide["text_box_region"], node_id=candidate_slide["outline_node_id"], template=str(template),
            )
            if not runtime_policy.structured_facts:
                candidate_slide["text_box_region"] = "no fixed text region; place only source-native marks where the scene requires them"
            candidate_slide["on_image_text"]["bullet_icon_concepts"] = _normalise_bullet_icon_concepts(
                candidate_slide["on_image_text"].get("bullet_icon_concepts"),
                node_id=candidate_slide["outline_node_id"], template=str(template),
                point_count=len(normalized_points), keywords=keywords, points=normalized_points,
            )
        except (PlanValidationError, SchemaValidationError) as exc:
            raise ImageMapValidationError(str(exc)) from exc
        expected_palette = select_concept_palette(
            candidate_slide,
            prior_palette_ids=tuple(palette_history) if render_context_path else (),
            genre=map_genre,
        )
        if candidate_slide["palette"] != expected_palette:
            raise ImageMapValidationError("images.json concept palette is not the deterministic palette for this slide.")
        if render_context_path:
            expected_camera = select_camera_treatment(
                candidate_slide,
                construction_type=(str(candidate_slide.get("construction_type") or "") or None)
                if runtime_policy.uses_full_scene_construction else None,
                prior_camera_ids=tuple(camera_history),
                genre=map_genre,
            )
            actual_camera = {
                "id": slide.get("camera_treatment"),
                "label": slide.get("camera_label"),
                "angle": slide.get("camera_angle"),
                "distance": slide.get("camera_distance"),
                "direction": slide.get("camera_direction"),
                "framing": slide.get("camera_framing"),
                "prior_camera_ids": slide.get("camera_history"),
            }
            expected_camera_fields = (
                "id", "label", "angle", "distance", "direction", "framing", "prior_camera_ids",
            )
            if any(actual_camera[field] != expected_camera[field] for field in expected_camera_fields):
                raise ImageMapValidationError(
                    f"images.json slide {expected} camera treatment does not match the deterministic deck assignment."
                )
        claim_statements = slide.get("claim_statements")
        if not isinstance(claim_statements, list):
            raise ImageMapValidationError("images.json must retain the distilled claim statements used for its bullets.")
        if [_canonical_phrase(item) for item in claim_statements] != [_canonical_phrase(item) for item in normalized_points]:
            raise ImageMapValidationError("images.json claim_statements must equal the visible factual bullets.")
        expected_prompt = compose_image_prompt(
            candidate_slide,
            transcript_language=value.get("transcript_language"),
            render_context_ref=render_context_path or RENDER_CONTEXT_REFERENCE,
            genre=map_genre,
        )
        if slide.get("image_prompt") != expected_prompt:
            raise ImageMapValidationError("images.json image_prompt must be compiled from the locked template.")
        prompt_issues = _compiled_prompt_issues(
            {**candidate_slide, "image_prompt": slide.get("image_prompt")}, genre=map_genre,
        )
        if prompt_issues:
            raise ImageMapValidationError("images.json image_prompt is missing one or more locked visual requirements.")
        if slide.get("negative_prompt") != negative_prompt_for_template(str(template), genre=map_genre):
            raise ImageMapValidationError("images.json negative_prompt must use the shared and template-specific negative list.")
        start = _finite(slide.get("start_seconds"), "slide start")
        end = _finite(slide.get("end_seconds"), "slide end")
        if start < 0 or end <= start or abs(start - previous) > TIMELINE_TOLERANCE_SECONDS:
            raise ImageMapValidationError("images.json slides overlap or leave a gap.")
        if end - start > MAX_LEAF_SECONDS + TIMELINE_TOLERANCE_SECONDS:
            raise ImageMapValidationError("images.json contains a slide longer than 75 seconds.")
        previous = end
        normalized_slides.append(slide)
        if render_context_path:
            palette_history.append(str(slide["palette"]["id"]))
        if template == "full_scene" and runtime_policy.uses_full_scene_construction:
            construction_history.append(str(slide["construction_type"]))
        if render_context_path:
            camera_history.append(str(slide["camera_treatment"]))
    if abs(previous - duration_seconds) > TIMELINE_TOLERANCE_SECONDS:
        raise ImageMapValidationError("images.json does not cover the full audio duration.")
    pacing_issues = _pacing_window_issues(
        normalized_slides,
        duration_seconds=duration_seconds,
        genre=map_genre,
        enforce_pacing=pacing_enabled,
        legacy_without_context=transcript_segments is None,
        transcript_segments=transcript_segments,
    )
    if transcript_segments is not None:
        pacing_issues.extend(
            _transcript_window_issues(
                normalized_slides,
                transcript_segments=transcript_segments,
                duration_seconds=duration_seconds,
                excluded_intervals=excluded_intervals,
            )
        )
    if pacing_issues:
        issue = pacing_issues[0]
        raise ImageMapValidationError(
            f"images.json timing/context windows failed the selected frame-pacing contract: {issue.rule}"
        )
    if runtime_policy.requires_hero_bookends and not first_bookend_excluded and normalized_slides[0]["template"] != "hero":
        raise ImageMapValidationError("images.json must contain a hero first slide unless the first outline node was quarantined.")
    if runtime_policy.requires_hero_bookends and not last_bookend_excluded and normalized_slides[-1]["template"] != "hero":
        raise ImageMapValidationError("images.json must contain a hero final slide unless the final outline node was quarantined.")
    interior_slides = (
        [
            slide for slide in normalized_slides
            if slide.get("outline_node_id") not in {first_image_node_id, last_image_node_id}
        ]
        if ordered_image_node_ids
        else normalized_slides[1:-1]
    )
    if runtime_policy.requires_hero_bookends and any(slide["template"] == "hero" for slide in interior_slides):
        raise ImageMapValidationError("images.json may contain hero only as the first and final slide.")
    body = interior_slides if runtime_policy.requires_hero_bookends else normalized_slides
    if runtime_policy.enforces_template_mix and len(normalized_slides) >= 10:
        body_slide_count = len(body)
        full_scene_body_count = sum(slide["template"] == "full_scene" for slide in body)
        full_scene_share = full_scene_body_count / body_slide_count
        if not 0.10 <= full_scene_share <= 0.22:
            raise ImageMapValidationError("images.json full-scene share must be between 10% and 22%.")
        split_teach_body_count = sum(slide["template"] == "split_teach" for slide in body)
        if split_teach_body_count / body_slide_count < 0.75:
            raise ImageMapValidationError("images.json must keep at least 75% of body slides as split_teach.")
    return value
