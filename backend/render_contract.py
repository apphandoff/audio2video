"""Shared contracts for generated slide images.

The planner can choose a teaching template, but it cannot change the canvas,
the visual language, or the provider quality policy.  Keeping those values in
one module prevents the prompt compiler, image adapter, and FFmpeg gate from
quietly disagreeing about what a frame is.
"""

from __future__ import annotations

import hashlib
import json
import math
import re
from collections import Counter
from typing import Any

from .genre_modules import DEFAULT_GENRE, pacing_policy_for, runtime_policy_for


CANVAS = {"width": 1536, "height": 864, "fps": 30}
IMAGE_GENERATION_SIZE = "1536x864"
IMAGE_GENERATION_QUALITY = "high"
RENDER_CONTEXT_VERSION = 2
RENDER_CONTEXT_REFERENCE = "render-context.json"

TEMPLATE_IDS = ("split_teach", "full_scene", "hero")
TEMPLATE_TO_VISUAL_TYPE = {
    "split_teach": "educational_infographic",
    "full_scene": "full_page_illustration",
}
TEMPLATE_QUALITY = {
    "split_teach": "high",
    "full_scene": "high",
    "hero": "high",
}

BASE_NAVY = "deep navy #0a1a33"
BASE_NAVY_RGB = (10, 26, 51)
KEY_TERM_GOLD = "warm gold #ffcf4d"

# The anchors are fixed so a deck still feels like one product. The secondary
# colors are selected from the actual concept instead of applying one
# space/fire preset to every topic.
CONCEPT_PALETTES = (
    {
        "id": "atmosphere-cyan",
        "secondary_colors": "cyan, atmospheric blue, mist white",
        "diagram_color": "clear cyan",
        "mood": "cool, airy, layered, scientific",
        "cues": (
            "stratosphere", "troposphere", "mesosphere", "thermosphere", "exosphere", "ozone", "shield", "protection",
            "boundary", "aurora", "magnetic", "cloud", "weather", "stratosphere", "समतापमंडल", "समतापमण्डल",
            "layer", "layers", "strata", "band", "परत", "परतें", "स्तर", "पट्टी",
            "क्षोभमंडल", "क्षोभमण्डल", "ओज़ोन", "ओजोन", "कवच", "सुरक्षा", "सीमा", "ऑरोरा", "चुंबकीय", "बादल", "मौसम",
        ),
    },
    {
        "id": "geography-emerald",
        "secondary_colors": "teal, emerald, moss green, stone",
        "diagram_color": "bright teal",
        "mood": "grounded, geographic, exploratory",
        "cues": (
            "map", "mountain", "range", "river", "border", "place", "region", "geography", "landscape", "terrain",
            "मानचित्र", "नक्शा", "पर्वत", "पहाड़", "श्रेणी", "नदी", "सीमा", "स्थान", "क्षेत्र", "भूगोल", "भूदृश्य", "भूभाग",
        ),
    },
    {
        "id": "thermal-amber",
        "secondary_colors": "amber, ember orange, coral, charcoal",
        "diagram_color": "hot amber",
        "mood": "energetic, physical, heat-driven",
        "cues": (
            "ablation", "meteor", "heat", "fire", "melt", "vapor", "pressure", "friction", "burn", "temperature", "thermal", "inversion",
            "अपक्षय", "उल्का", "गर्मी", "आग", "पिघल", "दाब", "घर्षण", "जलना", "ऊष्मा", "तापमान", "उलटाव",
        ),
    },
    {
        "id": "water-azure",
        "secondary_colors": "azure, turquoise, rain white, deep blue",
        "diagram_color": "clean turquoise",
        "mood": "fluid, connected, refreshing",
        "cues": (
            "water", "rain", "ocean", "sea", "cycle", "droplet", "condensation", "evaporation", "precipitation",
            "जल", "पानी", "बारिश", "वर्षा", "समुद्र", "सागर", "चक्र", "बूंद", "बूँद", "संघनन", "वाष्पीकरण",
        ),
    },
    {
        "id": "life-verdant",
        "secondary_colors": "leaf green, jade, warm ivory",
        "diagram_color": "fresh green",
        "mood": "living, organic, evidence-led",
        "cues": (
            "plant", "leaf", "cell", "body", "organ", "species", "evolution", "life", "biology", "ecosystem",
            "पौधा", "पत्ता", "कोशिका", "शरीर", "अंग", "प्रजाति", "विकास", "जीवन", "जीवविज्ञान", "पारिस्थितिकी",
        ),
    },
    {
        "id": "earth-terracotta",
        "secondary_colors": "terracotta, ochre, sandstone, slate",
        "diagram_color": "earth ochre",
        "mood": "material, geological, tactile",
        "cues": (
            "rock", "soil", "tectonic", "volcano", "mineral", "stone", "ground", "geology", "crust",
            "चट्टान", "मिट्टी", "भूगर्भ", "ज्वालामुखी", "खनिज", "पत्थर", "जमीन", "ज़मीन", "भूविज्ञान", "भूपर्पटी",
        ),
    },
    {
        "id": "cosmic-violet",
        "secondary_colors": "indigo, violet, icy blue, silver",
        "diagram_color": "electric violet",
        "mood": "vast, orbital, mysterious",
        "cues": (
            "space", "planet", "star", "galaxy", "orbit", "cosmic", "universe", "moon", "solar", "escape", "gravity",
            "अंतरिक्ष", "ग्रह", "तारा", "आकाशगंगा", "कक्षा", "ब्रह्मांड", "चंद्रमा", "सौर", "पलायन", "गुरुत्वाकर्षण",
        ),
    },
)

FIXED_VISUAL_LANGUAGE = {
    "base_color": BASE_NAVY,
    "key_term_accent": KEY_TERM_GOLD,
    "palette_policy": "Choose one secondary palette per concept; never replace the base navy or key-term gold anchors.",
    "lighting": "soft gradient shading with a light source from the top-right",
    "continuity": "one continuous educational scene with physically plausible objects, realistic spatial relationships, and a concept-specific visual metaphor",
}

VISUAL_LANGUAGE_BLOCK = (
    "polished educational slide with one continuous visual world, physically plausible "
    "objects, realistic scale and lighting, and a concept-specific visual metaphor; "
    "use a realistic photographic or physically plausible rendered treatment when the "
    "subject is real. Keep the deep-navy (#0a1a33) base and warm-gold (#ffcf4d) "
    "keyword accent, use one selected secondary palette, keep the light source from "
    "the top-right, and never mix art styles, mismatched perspectives, or unanchored "
    "objects."
)

COMMON_AVOID = (
    "unsupported text or labels, disconnected composition, generic symbols used in place of an identifiable subject, "
    "invented objects, physically impossible state/scale/causality, mismatched quantity devices, bare measured values, "
    "mixed perspectives or art styles, and unrelated decoration"
)

TEMPLATE_NEGATIVE_PROMPTS = {
    "split_teach": (
        "disconnected panels, an independent companion illustration, per-bullet illustration or icon, icon column, "
        "icon beside bullet text, molecule/globe bullet art, illustrated sequence nodes, or an unsupported diagram"
    ),
    "full_scene": (
        "generic substitute scene, missing or unlabeled diegetic structure, detached caption panels, or an unsupported visual metaphor"
    ),
    "hero": (
        "generic spectacle, competing subjects, unsupported diagram marks, or a missing title/measurement relationship"
    ),
}

TEMPLATE_CAMERA_INSTRUCTIONS = {
    "split_teach": (
        "LITERAL CAMERA POSITION: use the assigned treatment in one calm, stationary view at real subject scale "
        "with coherent horizon and perspective. Choose the vantage from the visual anchor, not the template name. "
        "Allow Earth-from-orbit only for an explicit whole-planet/system concept. No dramatic movement, launch "
        "trajectory, or object flying toward the camera."
    ),
    "full_scene": (
        "LITERAL CAMERA POSITION: use the assigned treatment inside the mandatory construction in one calm, "
        "stationary view at real scale with the main relationship visible. Never replace it with a generic globe. "
        "Low-orbit Earth is allowed only for construction type=system_orbit; keep each subject in its real medium "
        "and state. No theatrical movement, launch trajectory, or object flying toward the camera."
    ),
    "hero": (
        "LITERAL CAMERA POSITION: follow the assigned treatment in one calm, stationary hero view. Allow low-orbit "
        "Earth for a whole planetary-system concept; otherwise use the named subject's real observer height and "
        "distance. Keep horizon and perspective coherent; no dramatic tilt, repeated meteors, launch trajectory, "
        "or object flying toward the camera."
    ),
}

# Camera is a real deck-level design dimension. The treatment is deliberately
# independent from construction and palette: one construction can be filmed
# from more than one physically valid vantage point, and the planner must carry
# the chosen treatment plus its prior history into the compiled prompt.
CAMERA_TREATMENTS = (
    {
        "id": "level_section",
        "label": "level side-on section",
        "angle": "true side-on, level horizon",
        "distance": "medium explanatory distance",
        "direction": "left-to-right across the measured relationship",
        "framing": "the complete section spans the frame with the explanatory apparatus attached",
        "valid_templates": ("split_teach", "full_scene"),
        "valid_constructions": ("cross_section_axis", "boundary_line", "process_chain", "comparison_diptych"),
        "cues": ("layer", "layers", "boundary", "axis", "height", "depth", "altitude", "परत", "सीमा", "ऊंचाई", "गहराई"),
        "instruction": "Use a true side-on section with a level horizon and medium explanatory distance; keep the complete measured or bounded relationship visible from left to right.",
    },
    {
        "id": "oblique_three_quarter",
        "label": "calm three-quarter oblique",
        "angle": "calm 30-degree three-quarter view",
        "distance": "medium-wide observational distance",
        "direction": "from the unobstructed front-left side of the subject",
        "framing": "foreground, subject, and connected background share one depth field",
        "valid_templates": ("split_teach", "full_scene", "hero"),
        "valid_constructions": ("cross_section_axis", "boundary_line", "process_chain", "comparison_diptych", "focused_scene"),
        "cues": ("scene", "object", "field", "terrain", "landscape", "city", "urban", "town", "street", "citadel", "नगर", "शहर", "सड़क", "दृश्य", "वस्तु", "भूभाग"),
        "instruction": "Use a calm 30-degree three-quarter view from the unobstructed front-left side; keep foreground, subject, and connected background in one depth field.",
    },
    {
        "id": "elevated_process",
        "label": "elevated process view",
        "angle": "calm elevated 30-degree process view",
        "distance": "medium-wide process distance",
        "direction": "along the real flow from input toward output",
        "framing": "all connected stages remain visible in one continuous field",
        "valid_templates": ("split_teach", "full_scene"),
        "valid_constructions": ("process_chain", "comparison_diptych", "focused_scene", "cross_section_axis"),
        "cues": ("process", "flow", "cycle", "tank", "path", "steps", "stage", "grid", "intersection", "angle", "प्रक्रिया", "प्रवाह", "चक्र", "चरण", "ग्रिड", "प्रतिच्छेद", "कोण", "टैंक"),
        "instruction": "Use a calm elevated 30-degree process view aligned with the real flow from input toward output; keep every connected stage in one continuous field.",
    },
    {
        "id": "close_mechanism",
        "label": "close mechanism view",
        "angle": "calm eye-level three-quarter close view",
        "distance": "close-to-medium mechanism distance",
        "direction": "from the side that leaves the causal interaction unobstructed",
        "framing": "the named mechanism and its attached device occupy the useful center of the frame",
        "valid_templates": ("split_teach", "full_scene"),
        "valid_constructions": ("focused_scene", "boundary_line", "cross_section_axis", "process_chain"),
        "cues": ("mechanism", "interaction", "particle", "molecule", "membrane", "device", "well", "कुआं", "कुएं", "तंत्र", "अंतःक्रिया", "कण", "अणु", "झिल्ली"),
        "instruction": "Use a calm eye-level three-quarter close view from the side that leaves the causal interaction unobstructed; keep the named mechanism and its attached device readable.",
    },
    {
        "id": "low_observer",
        "label": "low observer atmosphere view",
        "angle": "calm low observer angle with a level horizon",
        "distance": "wide observational distance",
        "direction": "across the real horizon from the observer's position",
        "framing": "foreground texture, atmospheric depth, and the subject fill the frame without a detached globe",
        "valid_templates": ("split_teach", "full_scene", "hero"),
        "valid_constructions": ("boundary_line", "focused_scene", "cross_section_axis"),
        "cues": ("cloud", "weather", "sky", "atmosphere", "air", "storm", "home", "house", "well", "residential", "बादल", "मौसम", "आकाश", "वायुमंडल", "हवा", "घर", "कुआं", "कुएं"),
        "instruction": "Use a calm low observer view across the real horizon; let foreground texture, atmospheric depth, and the named subject fill the frame without a detached globe.",
    },
    {
        "id": "orbital_system",
        "label": "wide orbital system view",
        "angle": "level low-orbit three-quarter view",
        "distance": "wide low-orbit distance",
        "direction": "looking down and across the curved planetary horizon",
        "framing": "the whole named planetary system and its boundary occupy one coherent frame",
        "valid_templates": ("full_scene", "hero"),
        "valid_constructions": ("system_orbit",),
        "cues": ("whole system", "planetary system", "global system", "orbit", "पूरी प्रणाली", "समग्र प्रणाली", "ग्रह प्रणाली", "कक्षा"),
        "instruction": "Use a level low-orbit three-quarter view looking down and across the curved planetary horizon; the whole named system and its boundary must occupy one coherent frame.",
    },
)


def select_camera_treatment(
    slide: dict[str, Any], *, construction_type: str | None = None,
    prior_camera_ids: tuple[str, ...] | list[str] = (),
    genre: str | None = None,
) -> dict[str, Any]:
    """Select a content-valid camera scenario and remember deck history.

    The selector first limits the candidates to treatments physically valid for
    the construction/template, then scores actual sub-topic cues. Among
    similarly valid candidates it prefers the least-used treatment and avoids
    the most recent treatment, so variation is earned by the content rather
    than forced by a random angle.
    """
    prior = tuple(str(value) for value in prior_camera_ids if value)
    policy = runtime_policy_for(genre or slide.get("genre") or DEFAULT_GENRE)
    if policy.id != "education":
        return {
            "id": "module_derived",
            "label": "module-derived camera",
            "angle": "determined by the selected module and source beat",
            "distance": "determined by the selected module and source beat",
            "direction": "determined by the selected module and source beat",
            "framing": "one coherent world following the selected module policy",
            "instruction": "Follow the selected genre module's camera grammar and the assigned source beat.",
            "reason": f"camera governed by {policy.id} module policy",
            "prior_camera_ids": list(prior),
        }
    template = str(slide.get("template") or "full_scene")
    context = _camera_context(slide)
    eligible = [
        treatment for treatment in CAMERA_TREATMENTS
        if template in treatment["valid_templates"]
        and (construction_type is None or construction_type in treatment["valid_constructions"])
    ]
    if not eligible:
        eligible = [treatment for treatment in CAMERA_TREATMENTS if template in treatment["valid_templates"]]
    counts = Counter(prior)
    recent = set(prior[-2:])
    scored = []
    for index, treatment in enumerate(eligible):
        score = 10
        matched_cues = []
        for cue in treatment["cues"]:
            if _camera_contains_cue(context, str(cue)):
                score += 8
                matched_cues.append(str(cue))
        if construction_type and construction_type in treatment["valid_constructions"]:
            score += 2
        scored.append((score, counts.get(treatment["id"], 0), treatment["id"] in recent, index, treatment, matched_cues))
    best_score = max(item[0] for item in scored)
    comparable = [item for item in scored if item[0] >= best_score - 8]
    non_recent = [item for item in comparable if not item[2]]
    pool = non_recent or comparable
    chosen = min(pool, key=lambda item: (item[1], item[0] * -1, item[3]))
    treatment = chosen[4]
    reason = "content cues: " + ", ".join(chosen[5]) if chosen[5] else "content-valid treatment with the least recent deck use"
    if chosen[2] and len(comparable) > 1:
        reason += "; recent treatment retained only because alternatives were less content-valid"
    return {
        "id": treatment["id"],
        "label": treatment["label"],
        "angle": treatment["angle"],
        "distance": treatment["distance"],
        "direction": treatment["direction"],
        "framing": treatment["framing"],
        "instruction": treatment["instruction"],
        "reason": reason,
        "prior_camera_ids": list(prior),
    }


def _camera_context(slide: dict[str, Any]) -> str:
    on_image = slide.get("on_image_text") if isinstance(slide.get("on_image_text"), dict) else {}
    metaphor = slide.get("metaphor") if isinstance(slide.get("metaphor"), dict) else {}
    return " ".join(
        str(value or "")
        for value in (
            slide.get("topic"), slide.get("narrative_purpose"), slide.get("scene_subject"),
            on_image.get("heading"), *(on_image.get("key_points") or []),
            metaphor.get("name"), metaphor.get("visual_logic"),
        )
    ).casefold()


def _camera_contains_cue(context: str, cue: str) -> bool:
    target = cue.casefold()
    if not target:
        return False
    start = context.find(target)
    while start >= 0:
        end = start + len(target)
        left = context[start - 1] if start else ""
        right = context[end] if end < len(context) else ""
        if not (left.isalnum() or left == "_") and not (right.isalnum() or right == "_"):
            return True
        start = context.find(target, start + 1)
    return False


# A full_scene slide is not allowed to inherit one generic atmospheric
# composition. The local compiler classifies the shape of the facts first and
# then gives the image provider a mandatory construction skeleton.
CONSTRUCTION_TYPES = (
    "cross_section_axis",
    "comparison_diptych",
    "boundary_line",
    "process_chain",
    "focused_scene",
    "system_orbit",
)

CONSTRUCTION_DEFINITIONS = {
    "cross_section_axis": {
        "label": "cross-section with axis",
        "apparatus": "a visible scale or axis is the primary geometry, with the measured strata or depth bands attached to it",
        "environment": "use sky, clouds, atmosphere, or Earth texture behind and around the cross-section as supporting context",
        "camera": "use a diagrammatic cross-section view with visible depth; do not use a wide orbital Earth shot as the composition",
    },
    "comparison_diptych": {
        "label": "in-scene labeled comparison",
        "apparatus": "one continuous physical field contains two spatially distinct, clearly labeled states or conditions of the exact comparison; attach the labels to the real objects or regions, with no divider, seam, boxed panels, or paired posters",
        "environment": "render one shared relevant physical environment across the whole frame and show the before/after or with/without difference through real state changes, not by duplicating the scene into separate cards",
        "camera": "use one calm oblique educational view that keeps both states in the same perspective and connected environment; never use a hard vertical split, central seam, or two-camera diptych",
    },
    "boundary_line": {
        "label": "labeled boundary line",
        "apparatus": "one unmistakable boundary or threshold line is the primary geometry, with labels attached to the real upper/lower regions and any supplied values",
        "environment": "use the relevant material, sky, cloud, or atmospheric texture behind the boundary so the line belongs to the physical scene",
        "camera": "use a stable cross-sectional or side-on view that makes the boundary readable; do not default to a wide orbital globe",
    },
    "process_chain": {
        "label": "physical process chain",
        "apparatus": "the primary geometry is a readable left-to-right or top-to-bottom chain of real stages connected by arrows, with each stage tied to the supplied claims",
        "environment": "render the relevant objects, particles, heat, pressure, or material texture around and behind the chain as secondary context",
        "camera": "use a stable explanatory process view that keeps every stage in one coherent field, not a generic Earth-from-orbit scene",
    },
    "focused_scene": {
        "label": "focused concept scene",
        "apparatus": "the primary geometry is one close, identifiable physical interaction or object that directly embodies the named concept, with one restrained attached annotation if needed",
        "environment": "use only the relevant local environment around the focused subject; background texture supports the subject instead of becoming a generic space backdrop",
        "camera": "use a calm close or medium three-quarter view at the subject's real scale, not a wide orbital Earth shot",
    },
    "system_orbit": {
        "label": "whole-system orbital view",
        "apparatus": "the primary geometry is the complete labeled system boundary and its whole-system relationship, not an unmarked scenic globe",
        "environment": "a wide Earth-from-orbit atmosphere can be the supporting environment because this concept is genuinely about the whole planetary system",
        "camera": "use a calm wide low-orbit three-quarter view with a level curved horizon; this is the only construction that permits a wide orbital Earth shot",
    },
}

_CONSTRUCTION_MEASUREMENT_RE = re.compile(
    r"(?:\b\d+(?:[.,]\d+)?\s*(?:km|kilometers?|kilometres?|m|meters?|metres?|percent|degrees?|seconds?|minutes?|hours?|days?|years?|layers?|levels?)\b|"
    r"(?:altitude|height|depth|distance|temperature|range|measurement|scale|ऊंचाई|ऊँचाई|गहराई|दूरी|तापमान|सीमा|माप|पैमाना|किलोमीटर|किमी|मीटर|प्रतिशत|डिग्री|सेकंड|मिनट|घंटा|दिन|वर्ष))",
    re.IGNORECASE,
)
_CONSTRUCTION_COMPARISON_RE = re.compile(
    # Match an actual two-state comparison, not ordinary causal language such
    # as "with a measured dose" or "after screening".  The broad version of
    # this expression turned nearly every measured process into a diptych and
    # invited the image model to draw a hard vertical split even when the
    # source described one continuous physical scene.
    r"(?:\bwithout\b|\bwith\s*(?:versus|vs\.?|and\s+without)\b|"
    r"\bbefore\s*(?:/|and)\s*after\b|\bafter\s*(?:/|and)\s*before\b|"
    r"\b(?:versus|vs\.?|contrast|difference|compared\s+to|compare\s+with|if\s+not|otherwise)\b|"
    r"(?:बिना|पहले|बाद|तुलना|तुलनात्मक|विपरीत|अंतर|यदि|अगर|न होने पर|के बावजूद))",
    re.IGNORECASE,
)
_CONSTRUCTION_BOUNDARY_RE = re.compile(
    r"(?:\b(?:boundary|threshold|limit|interface|edge|border|layer|layers|stratopause|mesopause|starts|ends)\b|"
    r"(?:सीमा|सीमारेखा|सीमांत|परत|परतें|ऊपरी सीमा|निचली सीमा|शुरू|समाप्त|पार करने|बाउंड्री|स्ट्रैटोपॉज़|मेसोपॉज़))",
    re.IGNORECASE,
)
_CONSTRUCTION_PROCESS_RE = re.compile(
    r"(?:\b(?:process|mechanism|sequence|step|stage|cause|because|pressure|compress|absorb|convert|melt|vapor|burn|flow|cycle|reaction)\b|"
    r"(?:प्रक्रिया|तंत्र|क्रम|चरण|कारण|दबाव|संपीड़|अवशोषण|बदल|पिघल|वाष्प|जलना|प्रवाह|चक्र|अभिक्रिया|गति))",
    re.IGNORECASE,
)
_CONSTRUCTION_SYSTEM_RE = re.compile(
    r"(?:\b(?:whole system|global system|earth system|protective system|atmosphere as a whole)\b|"
    r"(?:समग्र प्रणाली|पूरी प्रणाली|रक्षा प्रणाली|सुरक्षा प्रणाली|वायुमंडल की प्रणाली|वायुमंडल का पूरा तंत्र|पूरे वायुमंडल))",
    re.IGNORECASE,
)


def _construction_context(slide: dict[str, Any]) -> str:
    on_image = slide.get("on_image_text") if isinstance(slide.get("on_image_text"), dict) else {}
    metaphor = slide.get("metaphor") if isinstance(slide.get("metaphor"), dict) else {}
    return " ".join(
        str(value or "")
        for value in (
            slide.get("topic"), slide.get("narrative_purpose"), slide.get("scene_subject"),
            on_image.get("heading"), *(on_image.get("key_points") or []),
            metaphor.get("name"), metaphor.get("visual_logic"),
        )
    )


def split_teach_visual_direction(slide: dict[str, Any]) -> str:
    """Return a concept-driven Type 1 visual anchor.

    Type 1 is text-first, but its shared background still has to teach the
    slide.  A single atmosphere camera rule made an entire deck look like the
    same Earth-from-orbit image, so this direction is selected from the
    committed subject and claims before the provider sees the prompt.
    """

    context = _construction_context(slide).casefold()

    def has(*cues: str) -> bool:
        return any(str(cue).casefold() in context for cue in cues)

    if has("कवच", "सुरक्षा", "shield", "protective", "boundary", "सीमा"):
        return (
            "PRIMARY VISUAL ANCHOR: show one continuous side-on planetary atmospheric boundary with a real "
            "shielding cue tied to the supplied concept: a thin refractive shell, subtle deflection of incoming "
            "energy, or a bounded layered edge around the atmosphere. Keep the physical boundary and its interaction "
            "visible across the shared background; do not substitute a generic globe or a decorative orbit glyph."
        )
    if has("ओजोन", "ozone", "पराबैंगनी", "यूवी", "ultraviolet", "uv", "absorb", "अवशोष"):
        return (
            "PRIMARY VISUAL ANCHOR: show one calm side-on atmospheric slice with a distinct ozone layer and "
            "sunlight entering it, where the ultraviolet portion is visibly absorbed or converted into heat. The "
            "layer, rays, and energy change must belong to one continuous physical scene; do not use a generic "
            "Earth-only view."
        )
    if has("बादल", "बारिश", "तूफान", "चक्रवात", "weather", "cloud", "rain", "storm", "cyclone"):
        return (
            "PRIMARY VISUAL ANCHOR: use a low, calm observer view through a real cloud and weather layer, with "
            "the relevant bounded atmospheric band visible as shared depth and texture. Make the named weather "
            "process the focal background subject, not a decorative space scene or a generic orbital globe."
        )
    if has("तापमान", "ऊष्मा", "गर्मी", "temperature", "heat", "thermal", "inversion", "उलटाव"):
        return (
            "PRIMARY VISUAL ANCHOR: use one side-on atmospheric cross-section with physically separated warm and "
            "cool regions, a restrained temperature gradient or heat-flow texture, and any supplied layer/value "
            "visible in the same field. Do not replace the temperature relationship with a generic Earth-from-orbit "
            "background."
        )
    if has("उल्का", "उल्कापिंड", "meteor", "meteoroid", "ablation", "एब्लेशन", "जलने", "burn"):
        return (
            "PRIMARY VISUAL ANCHOR: use one stationary upper-atmosphere view of a real small meteoroid entering "
            "the named layer, with a coherent heating, ablation, or luminous trail process attached to the object. "
            "Keep the atmosphere and meteoroid in one perspective; no repeated meteors or launch-like framing."
        )
    if has("चुंबकीय", "magnetic", "ऑरोरा", "aurora", "ध्रुव", "polar"):
        return (
            "PRIMARY VISUAL ANCHOR: use one calm polar upper-atmosphere view with a real auroral arc and restrained "
            "curved magnetic-field paths guiding the supplied particles. The field, particles, and glow must share "
            "one physical environment; do not use generic science icons or an unmarked globe."
        )
    if has("पलायन", "गुरुत्वाकर्षण", "escape", "gravity", "हाइड्रोजन", "हीलियम"):
        return (
            "PRIMARY VISUAL ANCHOR: use one side-on atmospheric-edge view in which sparse real gas particles move "
            "away from the outer atmosphere while a restrained gravitational field curves around the planet. Show "
            "the transition and escape direction as one continuous physical relationship, not a generic starfield."
        )
    if has("नाइट्रोजन", "ऑक्सीजन", "गैस", "हवा", "वायुमंडल", "atmosphere", "gas", "air", "nitrogen", "oxygen", "molecule"):
        return (
            "PRIMARY VISUAL ANCHOR: show one transparent atmospheric volume at a meaningful real scale, with sparse "
            "physically plausible gas particles or a restrained flat molecular notation embedded in the air field. "
            "Tie the density, mixture, layer, or movement to the supplied facts; never use a bottle, glass, beverage, "
            "large floating ball cluster, or generic Earth-only background."
        )
    if has("परत", "परतें", "स्तर", "layer", "layers", "altitude", "ऊंचाई", "ऊँचाई", "kilometer", "किलोमीटर"):
        return (
            "PRIMARY VISUAL ANCHOR: use one side-on atmospheric cross-section with bounded horizontal strata and "
            "the named layer relationship visibly attached to the shared sky or Earth texture. Show the real vertical "
            "structure without defaulting to an unmarked orbital globe."
        )
    if has("समग्र", "पूरी प्रणाली", "whole system", "global system", "earth system"):
        return (
            "PRIMARY VISUAL ANCHOR: use one calm low-orbit Earth view only because the supplied concept is a whole "
            "planetary system. Make the named system boundary or interaction visible in the atmosphere, rather than "
            "showing an unmarked scenic globe."
        )
    return (
        "PRIMARY VISUAL ANCHOR: depict the supplied scene_subject as one identifiable real-scale physical subject "
        "with a restrained concept-specific background texture. Choose the observer height and perspective from "
        "that subject; do not default to an orbital Earth shot, generic science glyphs, or unrelated decoration."
    )


def classify_full_scene_construction(
    slide: dict[str, Any], prior_types: tuple[str, ...] | list[str] = (),
    prior_camera_ids: tuple[str, ...] | list[str] = (),
) -> dict[str, Any]:
    """Choose and record a non-optional full-scene construction.

    The classification is deterministic and runs before prompt compilation.
    ``prior_types`` is the committed construction history for earlier
    full_scene slides in the same deck; a currently dominant type is skipped
    when another content-supported construction is available.
    """
    context = _construction_context(slide)
    scores = {construction_type: 0 for construction_type in CONSTRUCTION_TYPES}
    reasons: dict[str, str] = {}
    if _CONSTRUCTION_COMPARISON_RE.search(context):
        scores["comparison_diptych"] = 100
        reasons["comparison_diptych"] = "the facts express a with/without, before/after, or explicit contrast"
    if _CONSTRUCTION_MEASUREMENT_RE.search(context):
        scores["cross_section_axis"] = 90
        reasons["cross_section_axis"] = "the facts contain a measurable height, depth, temperature, distance, range, or scale"
    if _CONSTRUCTION_BOUNDARY_RE.search(context):
        scores["boundary_line"] = 80
        reasons["boundary_line"] = "the facts name a layer, edge, threshold, or physical boundary"
    if _CONSTRUCTION_PROCESS_RE.search(context):
        scores["process_chain"] = 70
        reasons["process_chain"] = "the facts describe a mechanism, transformation, sequence, or causal process"
    if _CONSTRUCTION_SYSTEM_RE.search(context):
        scores["system_orbit"] = 60
        reasons["system_orbit"] = "the facts describe the whole planetary or atmospheric system"
    scores["focused_scene"] = 10
    reasons["focused_scene"] = "the facts require one identifiable concept-specific physical interaction"

    ranked = sorted(CONSTRUCTION_TYPES, key=lambda item: (-scores[item], CONSTRUCTION_TYPES.index(item)))
    prior = tuple(str(value) for value in prior_types if str(value) in CONSTRUCTION_TYPES)
    chosen = ranked[0]
    variety_note = ""
    if prior:
        counts = Counter(prior)
        total = len(prior)
        dominant = {key for key, count in counts.items() if count * 2 > total}
        if chosen in dominant:
            for candidate in ranked[1:]:
                if candidate not in dominant and scores[candidate] > 0:
                    chosen = candidate
                    variety_note = f"the preferred {ranked[0]} construction already dominates earlier full-scene slides"
                    break
            # Variety never overrides source evidence. If every alternative
            # has a zero score, retain the best-supported construction instead
            # of selecting an unsupported one with no corresponding reason.
    definition = CONSTRUCTION_DEFINITIONS[chosen]
    reason = reasons[chosen]
    if variety_note:
        reason = f"{reason}; {variety_note}"
    camera = select_camera_treatment(
        {**slide, "template": "full_scene"},
        construction_type=chosen,
        prior_camera_ids=prior_camera_ids,
    )
    return {
        "type": chosen,
        "label": definition["label"],
        "reason": reason,
        "apparatus": definition["apparatus"],
        "environment": definition["environment"],
        "camera": camera["instruction"],
        "camera_treatment": camera,
        "prior_types": list(prior),
    }


def _concept_text(slide: dict[str, Any]) -> str:
    on_image = slide.get("on_image_text") if isinstance(slide.get("on_image_text"), dict) else {}
    values = [
        slide.get("topic"), slide.get("narrative_purpose"), slide.get("scene_subject"),
        slide.get("metaphor"), on_image.get("heading"), *(on_image.get("key_points") or []),
    ]
    return " ".join(str(value or "") for value in values).casefold()


def _contains_concept_cue(text: str, cue: str) -> bool:
    """Match a cue as a word/phrase, not as an arbitrary substring."""

    lowered = text.casefold()
    target = str(cue).casefold()
    if not target:
        return False
    start = lowered.find(target)
    while start >= 0:
        end = start + len(target)
        left = lowered[start - 1] if start else ""
        right = lowered[end] if end < len(lowered) else ""
        if not (left.isalnum() or left == "_") and not (right.isalnum() or right == "_"):
            return True
        start = lowered.find(target, start + 1)
    return False


def _concept_fields(slide: dict[str, Any]) -> tuple[tuple[str, str, int], ...]:
    on_image = slide.get("on_image_text") if isinstance(slide.get("on_image_text"), dict) else {}
    return (
        # Topic/heading and the deliberate metaphor describe the sub-topic.
        # Facts are supporting evidence only. This ordering prevents a common
        # domain noun such as "atmosphere" from overpowering the actual idea.
        ("topic", str(slide.get("topic") or ""), 12),
        ("heading", str(on_image.get("heading") or ""), 10),
        ("metaphor", str(slide.get("metaphor") or ""), 8),
        ("scene", str(slide.get("scene_subject") or ""), 5),
        ("facts", " ".join(str(value or "") for value in (on_image.get("key_points") or [])), 3),
    )


def select_concept_palette(
    slide: dict[str, Any], *, prior_palette_ids: tuple[str, ...] | list[str] = (),
    genre: str | None = None,
) -> dict[str, str]:
    """Choose a secondary palette from the slide's sub-topic, with deck balance.

    Broad domain vocabulary is intentionally not a cue. When this function is
    called in slide order, ``prior_palette_ids`` is a small piece of committed
    deck state: it prevents a recurring word from consuming the deck while
    preserving the strongest content-supported match whenever one exists.
    """
    policy = runtime_policy_for(genre or slide.get("genre") or DEFAULT_GENRE)
    if policy.id != "education":
        # Cinematic modules derive color from the actual scene rather than
        # inheriting the education deck's fixed palette IDs.  The module and
        # provider decide the concrete hue from setting/material/time/light;
        # the host only prevents the old domain-word palette bias.
        concept = _concept_text(slide)
        digest = hashlib.sha256(concept.encode("utf-8")).hexdigest()[:8]
        return {
            "id": f"{policy.id}-content-derived",
            "secondary_colors": "derive from the setting, material, time, weather, practical light, and narrative beat",
            "diagram_color": "none unless a source-native mark requires one",
            "mood": "scene-derived; let the narrated beat control contrast and temperature",
            "base_color": "content-derived",
            "key_term_accent": "none",
            "matched_cues": f"{policy.id}:content-derived:{digest}",
        }
    fields = _concept_fields(slide)
    concept = _concept_text(slide)
    scored = [
        (
            sum(
                field_weight
                for cue in palette["cues"]
                for _field_name, field_text, field_weight in fields
                if _contains_concept_cue(field_text, str(cue))
            ),
            index,
            palette,
        )
        for index, palette in enumerate(CONCEPT_PALETTES)
    ]
    counts = Counter(str(value) for value in prior_palette_ids)
    history_length = len(tuple(prior_palette_ids))
    # A palette may reach at most roughly one third of a growing deck while
    # another content-supported option exists. The cap is applied to the
    # selection decision, never by rewriting a committed palette later.
    next_deck_size = history_length + 1
    share_cap = max(1, math.ceil(next_deck_size / 3))
    ranked = sorted(scored, key=lambda item: (-item[0], counts.get(item[2]["id"], 0), item[1]))
    matched = next((item for item in ranked if item[0] > 0 and counts.get(item[2]["id"], 0) < share_cap), None)
    if matched is None:
        # A domain-heavy deck can exhaust the cap for its strongest palette
        # while weaker palettes still have no direct cue. Do not fall back to
        # the over-cap palette: that is exactly how one concept color used to
        # consume most of an atmosphere deck. Choose among the least-used
        # still-eligible palettes, preferring any available secondary cue.
        eligible = [
            item for item in ranked
            if counts.get(item[2]["id"], 0) < share_cap
        ]
        if eligible:
            least_used = min(counts.get(item[2]["id"], 0) for item in eligible)
            balanced = [
                item for item in eligible
                if counts.get(item[2]["id"], 0) == least_used
            ]
            best_score = max(item[0] for item in balanced)
            matched_candidates = [item for item in balanced if item[0] == best_score]
            digest = int(hashlib.sha256(concept.encode("utf-8")).hexdigest()[:8], 16)
            matched = matched_candidates[digest % len(matched_candidates)]
    if matched is not None:
        palette = matched[2]
        return {
            "id": palette["id"],
            "secondary_colors": palette["secondary_colors"],
            "diagram_color": palette["diagram_color"],
            "mood": palette["mood"],
            "base_color": BASE_NAVY,
            "key_term_accent": KEY_TERM_GOLD,
            "matched_cues": ", ".join(
                f"{field_name}:{cue}"
                for field_name, field_text, _field_weight in fields
                for cue in palette["cues"]
                if _contains_concept_cue(field_text, str(cue))
            ),
        }
    # Unknown subjects still get deterministic variety across a deck. With a
    # history, use the least-used palette first; without one, use a stable
    # digest so repeated compilation of one slide remains identical.
    digest = int(hashlib.sha256(concept.encode("utf-8")).hexdigest()[:8], 16)
    if history_length:
        least_used = min(counts.get(item["id"], 0) for item in CONCEPT_PALETTES)
        candidates = [item for item in CONCEPT_PALETTES if counts.get(item["id"], 0) == least_used]
        palette = candidates[digest % len(candidates)]
    else:
        palette = CONCEPT_PALETTES[digest % len(CONCEPT_PALETTES)]
    return {
        "id": palette["id"],
        "secondary_colors": palette["secondary_colors"],
        "diagram_color": palette["diagram_color"],
        "mood": palette["mood"],
        "base_color": BASE_NAVY,
        "key_term_accent": KEY_TERM_GOLD,
        "matched_cues": "fallback:deterministic_digest",
    }


def negative_prompt_for_template(template: str, genre: str | None = None) -> str:
    """Return the shared plus template-specific negative prompt contract."""
    policy = runtime_policy_for(genre or DEFAULT_GENRE)
    if policy.id == "cinematic-storyboard":
        return (
            f"{COMMON_AVOID}; presentation slide layout, title card, bullet list, keyword emphasis, "
            "dashboard, card, panel, split-screen, infographic, decorative icon, unrelated object, "
            "watermark, logo, brand mark, or text not explicitly supplied by the source; "
            "do not invent a diegetic annotation or a measurement device"
        )
    if policy.id != "education":
        return (
            f"{COMMON_AVOID}; any layout, text, annotation, object, or branding not authorized "
            "by the selected module; do not import another module's visual grammar"
        )
    specific = TEMPLATE_NEGATIVE_PROMPTS.get(str(template), TEMPLATE_NEGATIVE_PROMPTS["hero"])
    return f"{COMMON_AVOID}; {specific}"


def visual_language_for_genre(genre: str | None = None) -> dict[str, str]:
    """Return the immutable visual contract for one selected runtime genre."""

    policy = runtime_policy_for(genre or DEFAULT_GENRE)
    if policy.id == "education":
        return dict(FIXED_VISUAL_LANGUAGE)
    if policy.id == "cinematic-storyboard":
        return {
            "base_color": "content-derived",
            "key_term_accent": "none",
            "palette_policy": "derive local color from setting, material, time, weather, practical light, and narrative beat; no fixed deck hue",
            "lighting": "physically motivated light from the narrated setting and time of day",
            "continuity": "one continuous full-bleed cinematic world with coherent objects, spatial relationships, causality, and camera continuity",
        }
    return {
        "base_color": "module-defined",
        "key_term_accent": "module-defined",
        "palette_policy": "the selected module's reference files define the color catalog and variation rules",
        "lighting": "the selected module's reference files define lighting and material treatment",
        "continuity": "the selected module's reference files define continuity, construction, and camera behavior",
    }


def build_session_render_context(*, genre: str | None = None,
                                 genre_module_context: str | None = None,
                                 genre_module_metadata: dict[str, Any] | None = None,
                                 transcript_language: str = "hindi",
                                 cinematic_lock: dict[str, Any] | None = None,
                                 duration_seconds: float | None = None) -> dict[str, Any]:
    """Build the one render policy shared by every image in a session.

    The returned artifact is deliberately separate from each slide prompt.
    The provider adapter places its ``text`` in the cached instruction block,
    while slide prompts carry only local facts and construction decisions.
    """
    language = str(transcript_language or "hindi").strip().casefold()
    if language not in {"hindi", "english"}:
        language = "hindi"
    module_text = str(genre_module_context or "").strip()
    module_metadata = dict(genre_module_metadata or {})
    selected_genre = str(genre or module_metadata.get("id") or "").strip().casefold()
    if not selected_genre and module_text:
        selected_genre = runtime_policy_for(module_text).id
    policy = runtime_policy_for(selected_genre or DEFAULT_GENRE)
    pacing_policy = pacing_policy_for(policy.id, float(duration_seconds or 0.0))
    visual_language = visual_language_for_genre(policy.id)
    if policy.id == "education":
        text_parts = [
            f"SESSION RENDER CONTEXT v{RENDER_CONTEXT_VERSION}; reference={RENDER_CONTEXT_REFERENCE}",
            f"CANVAS: {CANVAS['width']}x{CANVAS['height']} landscape; image quality={IMAGE_GENERATION_QUALITY}; fixed base={BASE_NAVY}; key-term accent={KEY_TERM_GOLD}.",
            f"LANGUAGE: visible copy must use {language}; render only exact slide facts and supplied scene-native annotations.",
            f"VISUAL LANGUAGE: {VISUAL_LANGUAGE_BLOCK}",
            "PHYSICAL FIDELITY: depict each named entity as itself at a plausible scale and preserve real state, perspective, and causality. A literal comparison vehicle is allowed only when the source text explicitly frames it as an analogy, metaphor, or comparison; otherwise do not turn the subject into a different object or state.",
            "QUANTITY-KIND DEVICE POLICY: classify each source quantity by what it measures, then use the matching scene-native device family: spatial_position uses a spatial scale; duration uses a timekeeper; proportion uses a relative-amount encoding; rate uses a rate trace; count uses counted marks or objects; temperature uses a thermal scale; angle uses an angle arc; time_point uses a date marker; sequence uses an ordered chain; identity uses a direct label. Never use a device from another quantity kind and never show a measured value as a bare label.",
            "CAMERA POLICY: camera angle, distance, direction, and framing are tracked deck-level choices. When multiple calm physically valid treatments exist, use the assigned treatment and avoid recent repeats; never sacrifice real scale or causal readability for variety.",
            "COMPOSITION: one coherent world, camera, scale, and light; build relevant explanatory structure before atmosphere; use the complete canvas purposefully with relevant scene texture, light, relationships, or annotations; never add unrelated filler.",
            f"GENERAL AVOID: {COMMON_AVOID}.",
            "WATERMARK: none in image generation. Any requested watermark is a later video-render overlay and must never be invented in the image.",
        ]
    elif policy.id == "cinematic-storyboard":
        text_parts = [
            f"SESSION RENDER CONTEXT v{RENDER_CONTEXT_VERSION}; reference={RENDER_CONTEXT_REFERENCE}",
            f"CANVAS: {CANVAS['width']}x{CANVAS['height']} landscape; image quality={IMAGE_GENERATION_QUALITY}; full-bleed frame.",
            f"LANGUAGE: visible copy must use {language}; preserve exact source facts and supplied scene-native marks; do not add copy.",
            "VISUAL LANGUAGE: cinematic graphic-novel storyboard frame with confident dark contours, painted/cel-like value planes, controlled texture, atmospheric depth, and lighting motivated by the actual setting and time. Keep the frame visually unified; do not turn it into a presentation surface.",
            "PHYSICAL FIDELITY: depict every named entity as itself at a plausible scale and preserve real state, perspective, contact, and causality. A comparison vehicle is allowed only when the source explicitly frames it as an analogy or comparison.",
            "QUANTITY-KIND DEVICE POLICY: when the source or supplied annotation contains a quantity, preserve its exact value and use only its matching scene-native device family: spatial_position uses a spatial scale; duration uses a timekeeper; proportion uses relative amount; rate uses a rate trace; count uses counted real objects or marks; temperature uses a thermal scale; angle uses an angle arc; time_point uses a date marker; sequence uses an ordered chain; identity uses a direct label. Do not invent a device for a qualitative beat.",
            "CAMERA POLICY: use the assigned calm camera angle, distance, direction, and framing; maintain continuity without sacrificing real scale or causal readability.",
            "COMPOSITION: one coherent full-bleed world with foreground, middle distance, and background where the scene supports them; distribute source-relevant subjects, light, texture, and relationships purposefully across the canvas; no cards, panels, split layout, dashboard, or presentation chrome.",
            f"GENERAL AVOID: {COMMON_AVOID}; stock photo, glossy 3D, sterile vector art, fantasy ornament, or generic science glyphs.",
            "WATERMARK: none in image generation. Any requested watermark is a later video-render overlay and must never be invented in the image.",
        ]
    else:
        text_parts = [
            f"SESSION RENDER CONTEXT v{RENDER_CONTEXT_VERSION}; reference={RENDER_CONTEXT_REFERENCE}",
            f"CANVAS: {CANVAS['width']}x{CANVAS['height']} landscape; image quality={IMAGE_GENERATION_QUALITY}; apply the selected module's own canvas and composition rules.",
            f"LANGUAGE: visible copy must use {language}; preserve exact source facts and module-authorized marks; do not add copy.",
            "VISUAL LANGUAGE: the selected module folder is authoritative. Apply its MODULE.md and every companion reference file; do not import education, cinematic-storyboard, or another module's visual grammar.",
            "PHYSICAL FIDELITY: depict named entities as themselves at plausible scale and preserve source-backed state, perspective, contact, and causality.",
            "COMPOSITION: follow the selected module's construction and negative-space policy. Do not invent a presentation surface, generic scene, or filler object outside that policy.",
            f"GENERAL AVOID: {COMMON_AVOID}.",
            "WATERMARK: none in image generation. Any requested watermark is a later video-render overlay and must never be invented in the image.",
        ]
    if module_text:
        text_parts.append(f"GENRE MODULE POLICY (apply once for this session; do not repeat in slide prompts):\n{module_text}")
    text_parts.append(
        "HOST FRAME PACING CONTRACT (the local planner and validators enforce this): "
        + pacing_policy.rule_text
        + " Each frame must stay bound to the speaker context and transcript segments assigned to its exact timestamp window."
    )
    if policy.id == "cinematic-storyboard":
        lock = cinematic_lock if isinstance(cinematic_lock, dict) else {}
        lock_path = str(lock.get("path") or "cinematic-lock-manifest.json")
        lock_sha = str(lock.get("sha256") or "")
        conditioning = lock.get("reference_conditioning") if isinstance(lock.get("reference_conditioning"), dict) else {}
        conditioning_status = str(conditioning.get("status") or "unknown")
        text_parts.append(
            "CINEMATIC CONTINUITY GATE: character and location reference sheets are committed before slide generation. "
            f"Read the persisted lock manifest at {lock_path}; semantic_sha256={lock_sha or 'missing'}. "
            "Each slide prompt supplies exact ACTIVE REFERENCES from that manifest. Identity facts never change. "
            "State facts are threaded from the prior slide's ending state into the next slide's starting state. "
            "Every visual beat must map to exact transcript evidence inside its assigned timestamp window. "
            f"Actual reference-image conditioning route status={conditioning_status}; never claim conditioning when the adapter did not attach bytes."
        )
    text = "\n".join(text_parts)
    result: dict[str, Any] = {
        "version": RENDER_CONTEXT_VERSION,
        "reference": RENDER_CONTEXT_REFERENCE,
        "canvas": dict(CANVAS),
        "image_generation": {"size": IMAGE_GENERATION_SIZE, "quality": IMAGE_GENERATION_QUALITY},
        "transcript_language": language,
        "fixed_visual_language": visual_language,
        "physical_fidelity": "entity-as-itself unless the source explicitly frames a comparison vehicle as an analogy",
        "composition_policy": (
            "one coherent full-bleed world; source-relevant foreground/middle/background coverage; no presentation layout or unrelated filler"
            if policy.id != "education"
            else "one coherent world; explanatory structure first; purposeful whole-canvas coverage; no unrelated filler"
        ),
        "watermark_policy": "not supplied to the image model; applied only by the later video renderer",
        "frame_pacing": {
            "genre": pacing_policy.genre,
            "duration_band": pacing_policy.duration_band,
            "enabled": pacing_policy.enabled,
            "target_seconds": pacing_policy.target_seconds,
            "minimum_seconds": pacing_policy.minimum_seconds,
            "maximum_seconds": pacing_policy.maximum_seconds,
            "context_bound": pacing_policy.context_bound,
            "rule": pacing_policy.rule_text,
        },
        "genre_module": module_metadata or None,
        "cinematic_lock": (
            {
                "path": str((cinematic_lock or {}).get("path") or "cinematic-lock-manifest.json"),
                "sha256": str((cinematic_lock or {}).get("sha256") or ""),
                "artifact_sha256": str((cinematic_lock or {}).get("artifact_sha256") or ""),
                "reference_conditioning": dict((cinematic_lock or {}).get("reference_conditioning") or {})
                if isinstance((cinematic_lock or {}).get("reference_conditioning"), dict) else {},
            }
            if policy.id == "cinematic-storyboard" else None
        ),
        "text": text,
    }
    result["text_sha256"] = hashlib.sha256(text.encode("utf-8")).hexdigest()
    return result


def template_for_slide(slide: dict[str, Any], *, default: str = "split_teach") -> str:
    """Return the canonical template, with a safe legacy fallback for adapters."""
    value = str(slide.get("template") or "").strip()
    if value in TEMPLATE_IDS:
        return value
    legacy = {
        "educational_infographic": "split_teach",
        "full_page_illustration": "full_scene",
        "opening": "hero",
        "closing": "hero",
    }
    return legacy.get(str(slide.get("visual_type") or "").strip(), default)


def visual_type_for_template(template: str, *, number: int | None = None) -> str:
    if template == "hero":
        return "opening" if number == 1 else "closing"
    return TEMPLATE_TO_VISUAL_TYPE[template]


def quality_for_template(template: str) -> str:
    return TEMPLATE_QUALITY.get(template, IMAGE_GENERATION_QUALITY)
