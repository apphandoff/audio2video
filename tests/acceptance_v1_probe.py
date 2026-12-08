"""Bounded Stage 2 acceptance probe.

This deliberately avoids transcription, planning-provider calls, video
rendering, and a full production run. It exercises the real local Stage 2
normalizer/compiler and, with ``--generate-images``, makes exactly three real
full_scene image-provider requests for direct visual inspection.
"""

from __future__ import annotations

import argparse
import hashlib
import json
from pathlib import Path
import sys
from typing import Any

ROOT = Path(__file__).resolve().parents[1]
if str(ROOT) not in sys.path:
    sys.path.insert(0, str(ROOT))

from backend.artifact_store import ArtifactStore
from backend.config import Settings
from backend.genre_modules import load_genre_module, module_metadata
from backend.image_generation_service import ImageGenerationService
from backend.render_contract import build_session_render_context
from backend.schemas import compiler_image_map, validate_image_map, validate_plan
from backend.stage2_acceptance import assert_stage2_acceptance, stage2_acceptance_report


OUTPUT = ROOT / "output" / "acceptance-v1-test"
SESSION_ID = "ACPTV1001"


def _write_json(path: Path, value: Any) -> None:
    path.parent.mkdir(parents=True, exist_ok=True)
    # Match ArtifactStore.write_json byte-for-byte. Path.write_text performs
    # Windows newline translation, which would make a valid content hash look
    # stale during an independent on-disk audit.
    path.write_bytes(json.dumps(value, ensure_ascii=False, indent=2, sort_keys=True).encode("utf-8"))


def _slide(number: int, template: str, topic: str, heading: str, description: str,
           points: list[str], keywords: list[str], subject: str, metaphor_name: str,
           metaphor_logic: str, annotations: list[dict[str, str]]) -> dict[str, Any]:
    start = (number - 1) * 20.0
    return {
        "number": number,
        "outline_node_id": f"1.{number}",
        "start_seconds": start,
        "end_seconds": start + 20.0,
        "topic": topic,
        "narrative_purpose": "Open the lesson" if template == "hero" else "Explain one deliberate sub-topic",
        "template": template,
        "on_image_text": {
            "heading": heading,
            "description": description,
            "key_points": points,
            "keywords": keywords,
            "bullet_icon_concepts": [],
            "speaker_note": "",
        },
        "scene_subject": subject,
        "metaphor": {"name": metaphor_name, "visual_logic": metaphor_logic},
        "diegetic_annotations": annotations,
        "embedded_artifact": {"kind": "none", "items": []},
        "text_box_region": "quiet region beside the explanatory structure",
        "source_segment_ids": [number - 1],
    }


def build_case() -> tuple[dict[str, Any], dict[str, Any], dict[str, Any], str]:
    full_scene_numbers = {2, 7, 12}
    topics = {
        1: ("Atmosphere overview", "Atmosphere overview", "A calm title frame introduces the connected lesson.", [], [], "A calm wide educational view of the connected lesson subject", "connected horizon", "The horizon introduces one coherent system.", []),
        2: ("Temperature inversion at 12 km", "Temperature inversion", "A measured boundary separates warm and cool air.", ["Warm air sits above cooler air.", "The boundary occurs at 12 km."], ["Warm", "12 km"], "A calm side-on atmospheric cross-section with warm air above cool air and a visible 12 km boundary", "layered thermal boundary", "A bounded warm layer above a cool layer makes the inversion visible.", [{"quantity_kind": "spatial_position", "device": "spatial_scale", "label": "12 km", "detail": "inversion boundary"}]),
        3: ("Ozone absorption", "Ozone absorption", "The layer changes incoming ultraviolet energy.", ["The ozone layer absorbs incoming energy.", "The absorbed energy becomes heat in the layer."], ["ozone", "heat"], "A calm side-on ozone layer with sunlight entering one continuous atmospheric field", "ozone filter layer", "The visible layer changes incoming energy in the same field.", []),
        4: ("Mountain terrain", "Mountain terrain", "Terrain shape controls the reading of the landscape.", ["A ridge forms the high part of the terrain.", "A valley carries the lower landscape."], ["ridge", "valley"], "A calm oblique landscape cross-section showing one connected ridge and valley", "connected terrain profile", "The terrain profile joins the ridge and valley in one field.", []),
        5: ("Carbon warming", "Carbon warming", "A small atmospheric change affects surface heat.", ["Carbon dioxide absorbs outgoing heat.", "The surface retains more warmth."], ["Carbon dioxide", "warmth"], "A calm physical atmosphere above a sunlit surface with heat retained by carbon dioxide", "heat retention layer", "A visible heat path returns toward the surface through the real atmosphere.", []),
        6: ("Rainfall cycle", "Rainfall cycle", "Water changes state as it moves through the sky.", ["Water vapor rises from the surface.", "Cooling forms droplets in the cloud layer."], ["Water vapor", "droplets"], "A calm side-on cloud field showing water vapor rising and droplets forming in one weather system", "cloud condensation field", "The rising flow and forming droplets share one continuous weather field.", []),
        7: ("Settling duration in 3 hours", "Settling duration", "A treatment line makes a measured waiting period visible.", ["Particles settle in the tank.", "The settling period lasts 3 hours."], ["Particles", "3 hours"], "A real water treatment settling tank and connected flow line with a visible 3 hours measurement", "measured settling tank", "A scene-native time gauge is attached to the real settling tank.", [{"quantity_kind": "duration", "device": "timekeeper", "label": "3 hours", "detail": "settling duration at the tank"}]),
        8: ("Forest ecosystem", "Forest ecosystem", "Living parts exchange matter in a shared habitat.", ["Plants capture energy from light.", "Animals depend on the shared habitat."], ["Plants", "habitat"], "A calm, realistic forest edge showing plants and animals in one connected habitat", "shared ecosystem", "The living relationships share one identifiable forest environment.", []),
        9: ("Rock layers", "Rock layers", "Material layers record changes below the ground.", ["Sediment builds one visible layer.", "Pressure changes the material below."], ["Sediment", "Pressure"], "A calm geological cutaway with connected rock layers and visible material texture", "stacked strata", "The stacked strata make the material change visible in one cross-section.", []),
        10: ("Orbital gravity", "Orbital gravity", "Motion follows a curved path around a body.", ["Gravity bends the moving path.", "The orbit stays around the central body."], ["Gravity", "orbit"], "A calm low-orbit view with one body and a clear curved path showing the gravitational relationship", "curved orbital path", "The path curves around the real central body rather than floating as a symbol.", []),
        11: ("River basin", "River basin", "Water and terrain connect across a basin.", ["Streams join the main river.", "The basin follows the surrounding terrain."], ["Streams", "basin"], "A calm geographic view showing connected streams and the surrounding basin terrain", "connected watershed", "The streams and basin belong to the same mapped terrain.", []),
        12: ("Magnetic shield at 90 percent", "Magnetic shield", "A boundary redirects part of the incoming flow.", ["The magnetic field redirects charged particles.", "The boundary blocks about 90 percent of the incoming flow."], ["magnetic", "90 percent"], "A calm polar upper-atmosphere view with a visible curved magnetic boundary redirecting incoming particles", "magnetic shield boundary", "The curved field boundary visibly deflects the incoming particle flow.", [{"quantity_kind": "proportion", "device": "relative_amount", "label": "90 percent", "detail": "incoming flow redirected at the magnetic boundary"}]),
        13: ("Meteoroid ablation", "Meteoroid ablation", "A small body loses material as it passes through air.", ["Friction heats the meteoroid.", "Surface material ablates into the air."], ["Friction", "ablates"], "A calm upper-atmosphere side view of one meteoroid with a coherent heating and ablation trail", "surface ablation", "The heated surface visibly loses material along one physical path.", []),
        14: ("Cloud condensation", "Cloud condensation", "Cooling turns vapor into visible droplets.", ["Rising air expands and cools.", "Droplets gather into a cloud."], ["Rising", "Droplets"], "A calm close weather scene showing rising air and droplets gathering inside one cloud layer", "cooling cloud field", "The expanding air and droplets share the same cloud structure.", []),
        15: ("Cell membrane", "Cell membrane", "A boundary controls exchange with the surrounding fluid.", ["The membrane separates the cell interior.", "Selected molecules cross the boundary."], ["membrane", "molecules"], "A calm microscopic cell scene with a real membrane boundary and selected molecular exchange", "selective membrane boundary", "The membrane and crossing molecules make selective exchange visible.", []),
        16: ("Volcanic minerals", "Volcanic minerals", "Heat and pressure change material below ground.", ["Minerals crystallize from cooling rock.", "Pressure shapes the surrounding material."], ["Minerals", "Pressure"], "A calm geological cross-section showing cooling volcanic rock and mineral texture below ground", "cooling mineral field", "The cooling rock and crystallized minerals share one material scene.", []),
        17: ("Planetary system conclusion", "Planetary system", "The lesson closes on one connected planetary view.", [], [], "A calm wide view of one connected planetary system", "connected planetary system", "The whole system is shown as one coherent relationship.", []),
    }
    slides = []
    claim_map: dict[str, list[str]] = {}
    for number in range(1, 18):
        template = "hero" if number in {1, 17} else "full_scene" if number in full_scene_numbers else "split_teach"
        topic, heading, description, points, keywords, subject, metaphor_name, metaphor_logic, annotations = topics[number]
        item = _slide(number, template, topic, heading, description, points, keywords, subject, metaphor_name, metaphor_logic, annotations)
        slides.append(item)
        claim_map[item["outline_node_id"]] = list(points)
    module = load_genre_module("education", ROOT)
    raw_plan = {
        "version": 2,
        "title": "Bounded acceptance deck",
        "transcript_language": "english",
        "genre": "education",
        "coverage_policy": {"mode": "continuous", "description": "Every deliberate test interval is covered."},
        "claim_extraction_sha256": "c" * 64,
        "slides": slides,
    }
    plan = validate_plan(
        raw_plan, duration_seconds=340.0, segment_ids=range(17), expected_language="english",
        claim_map=claim_map, genre="education", genre_module_metadata=module_metadata(module),
        genre_module_context=module.prompt_context(), enforce_pacing=True,
    )
    context = build_session_render_context(
        genre_module_context=module.prompt_context(), genre_module_metadata=module_metadata(module),
        transcript_language="english",
    )
    context_hash = hashlib.sha256(json.dumps(context, ensure_ascii=False, indent=2, sort_keys=True).encode("utf-8")).hexdigest()
    image_map = compiler_image_map(
        plan, session_id=SESSION_ID, duration_seconds=340.0,
        plan_sha256=hashlib.sha256(json.dumps(plan, ensure_ascii=False, sort_keys=True).encode("utf-8")).hexdigest(),
        render_context_ref="render-context.json", render_context_sha256=context_hash,
    )
    validate_image_map(image_map, session_id=SESSION_ID, duration_seconds=340.0, require_render_context=True, enforce_pacing=True)
    transcript = {
        "version": 1, "language": "en", "duration_seconds": 340.0,
        "segments": [
            {"id": index, "start_seconds": index * 20.0, "end_seconds": (index + 1) * 20.0, "text": topics[index + 1][0], "words": []}
            for index in range(17)
        ],
    }
    return transcript, context, plan, image_map


def main() -> int:
    parser = argparse.ArgumentParser()
    parser.add_argument("--generate-images", action="store_true")
    args = parser.parse_args()
    transcript, context, plan, image_map = build_case()
    OUTPUT.mkdir(parents=True, exist_ok=True)
    _write_json(OUTPUT / "transcript.json", transcript)
    _write_json(OUTPUT / "render-context.json", context)
    _write_json(OUTPUT / "plan.md", plan)
    _write_json(OUTPUT / "images.json", image_map)
    baseline_map = json.loads((ROOT / "output" / "SXQH7618" / "images.json").read_text(encoding="utf-8"))
    report = stage2_acceptance_report(
        image_map, genre_module_context=str(plan.get("genre_module_context") or ""),
        baseline_prompts=[item.get("image_prompt") for item in baseline_map.get("slides") or []],
        require_render_context=True,
    )
    _write_json(OUTPUT / "stage2-acceptance.json", report)
    assert_stage2_acceptance(report)
    if report.get("status") != "pass":
        print(json.dumps(report, ensure_ascii=False, indent=2))
        return 2
    print(json.dumps({
        "output": str(OUTPUT),
        "status": report["status"],
        "prompt_lengths": report["prompt_lengths"],
        "genre_module": report["genre_module"],
        "palette_distribution": report["palette_distribution"],
        "duration_policy": report["duration_policy"],
    }, ensure_ascii=False, indent=2))
    if not args.generate_images:
        return 0
    service = ImageGenerationService(settings=Settings.from_environment(ROOT), artifacts=ArtifactStore(ROOT / "output"))
    plan_hash = hashlib.sha256(json.dumps(plan, ensure_ascii=False, sort_keys=True).encode("utf-8")).hexdigest()
    selected = [item for item in image_map["slides"] if item["number"] in (2, 7, 12)]
    visual_manifest = []
    for slide in selected:
        number = int(slide["number"])
        print(f"generating visual test slide {number}", flush=True)
        response = service.generate(
            session_id=SESSION_ID, slide=slide, plan_hash=plan_hash,
            attempt=1, render_context=str(context["text"]),
        )
        prepared = service.prepare_artifact(response, slide=slide)
        output_path = OUTPUT / f"visual-{number:03d}.png"
        output_path.write_bytes(prepared["bytes"])
        visual_manifest.append({
            "slide": number,
            "path": output_path.name,
            "sha256": hashlib.sha256(prepared["bytes"]).hexdigest(),
            "prompt_chars": len(str(slide["image_prompt"])),
            "source_quantity": next(
                (item["label"] for item in slide["diegetic_annotations"] if item.get("label")),
                None,
            ),
            "claims": list(slide["on_image_text"]["key_points"]),
        })
    _write_json(OUTPUT / "visual-test-manifest.json", visual_manifest)
    print(json.dumps({"visual_tests": visual_manifest}, ensure_ascii=False, indent=2))
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
