"""Source-scoped continuity requests with one immutable global entity registry."""

from copy import deepcopy
import json
from typing import Any

from .cinematic_storyboard import (
    CINEMATIC_LOCK_SCHEMA, CINEMATIC_LOCK_VERSION,
    build_cinematic_lock_prompt, validate_cinematic_lock_analysis,
)


def build_slide_lock_request(*, transcript: dict, slides: list[dict], registry: dict,
                             prior_state: str | None, module_context: str) -> tuple[str, dict]:
    from .planning_service import PLANNER_SCHEMA
    from .schemas import _quantity_requirements

    segments = {int(s["id"]): s for s in transcript["segments"]}
    variants, windows = [], []
    for slide in slides:
        ids = list(slide["source_segment_ids"])
        texts = [str(segments[i]["text"]) for i in ids]
        variant = deepcopy(CINEMATIC_LOCK_SCHEMA["properties"]["slides"]["items"])
        fields = variant["properties"]
        variant["required"].append("diegetic_annotations")
        fields["diegetic_annotations"] = deepcopy(PLANNER_SCHEMA["properties"]["slides"]["items"]["properties"]["diegetic_annotations"])
        fields["diegetic_annotations"]["description"] = "Only exact quantities from this narration window, attached to real matching devices; empty when none exists."
        fields["number"]["const"] = slide["number"]
        fields["source_segment_ids"]["items"]["enum"] = ids
        fields["evidence_quotes"]["items"].update(enum=texts, maxLength=max(300, *(len(t) for t in texts)))
        for field, key in (("active_character_ids", "characters"), ("active_location_ids", "locations")):
            allowed = [e["id"] for e in registry[key]]
            if allowed:
                fields[field]["items"]["enum"] = allowed
            else:
                fields[field]["maxItems"] = 0
        variants.append(variant)
        windows.append({
            "number": slide["number"], "start_seconds": slide["start_seconds"], "end_seconds": slide["end_seconds"],
            "source_segments": [{"id": i, "text": segments[i]["text"]} for i in ids],
            "quantity_register": [{"value": r.value, "quantity_kind": r.kind, "device": r.device}
                                  for r in _quantity_requirements(" ".join(texts))],
        })
    # The registry carries design, not the full story's narration or future
    # event quotes. Re-derive the held instant only from its assigned window.
    identities = {
        key: [{field: e[field] for field in ("id", "name", lock)} for e in registry[key]]
        for key, lock in (("characters", "identity_lock"), ("locations", "environment_lock"))
    }
    prompt = (
        "Create continuity locks ONLY for the numbered source windows below. Return the supplied JSON schema. "
        "For each number, derive one held visual instant and state changes from THAT window's words, not another "
        "window, a future event, a candidate scene description, or the registry's design details. "
        "The registry is immutable identity/environment design, not permission to invent story facts. "
        "Do not introduce a future actor, relationship, event or quantity before its narration. "
        "Evidence quotes must be exact whole source-segment texts from that number's enum. "
        "Keep state sentences compact. Carry the supplied prior ending state into the first starting state, "
        "then thread ending state to next starting state. Preserve literal quantities and physical causality.\n"
        "Return diegetic_annotations for every exact quantity in that window's quantity_register using the listed "
        "quantity_kind and device, with a source-language label and detail, ASCII 0-9 numerals, attached to a real "
        "source-relevant subject/device. No invented quantities, identity captions or educational overlays. "
        "If the register is empty, return an empty annotation list.\n"
        f"SELECTED MODULE POLICY:\n{module_context}\n"
        f"READ-ONLY REGISTRY:\n{json.dumps(identities, ensure_ascii=False)}\n"
        f"PRIOR ENDING STATE:\n{json.dumps(prior_state, ensure_ascii=False)}\n"
        f"ONLY NARRATION WINDOWS:\n{json.dumps(windows, ensure_ascii=False)}"
    )
    schema = {
        "$id": "audio2video_cinematic_window_locks", "type": "object", "additionalProperties": False,
        "required": ["version", "slides"], "properties": {
            "version": {"type": "integer", "const": CINEMATIC_LOCK_VERSION},
            "slides": {"type": "array", "minItems": len(slides), "maxItems": len(slides),
                       "items": {"anyOf": variants}},
        },
    }
    return prompt, schema


def build_cinematic_analysis(service: Any, *, session_id: str, transcript: dict, plan: dict,
                             module_context: str, model: str, reasoning_effort: str,
                             cancel_event: Any, emit: Any) -> tuple[dict, list[dict]]:
    registry_schema = deepcopy(CINEMATIC_LOCK_SCHEMA)
    registry_schema["$id"] = "audio2video_cinematic_entity_registry"
    registry_schema["required"].remove("slides")
    registry_schema["properties"].pop("slides")
    registry_prompt = build_cinematic_lock_prompt(
        transcript=transcript, plan={"title": plan.get("title"), "slides": []}, module_context=module_context,
    ) + "\nThis request discovers only the global entity registry. No slide locks or image requests yet."
    result, request_key = service._request_candidate(
        session_id=session_id, prompt=registry_prompt, schema=registry_schema, model=model,
        reasoning_effort=reasoning_effort, cancel_event=cancel_event, emit=emit,
    )
    registry = validate_cinematic_lock_analysis(
        payload={**result.payload, "slides": []}, transcript=transcript, plan={"slides": []},
    )
    requests = [{"phase": "registry", "request_key": request_key, "provider_request_id": result.request_id}]
    service.artifacts.write_json(session_id, "cinematic/entity-registry.json", registry)
    assembled = {**registry, "slides": []}
    prior_state = None
    for offset in range(0, len(plan["slides"]), 8):
        slides = plan["slides"][offset:offset + 8]
        prompt, schema = build_slide_lock_request(
            transcript=transcript, slides=slides, registry=registry,
            prior_state=prior_state, module_context=module_context,
        )
        result, request_key = service._request_candidate(
            session_id=session_id, prompt=prompt, schema=schema, model=model,
            reasoning_effort=reasoning_effort, cancel_event=cancel_event, emit=emit,
        )
        batch = validate_cinematic_lock_analysis(
            payload={**registry, "slides": result.payload.get("slides")}, transcript=transcript, plan={"slides": slides},
        )
        # Cross-batch edges have the same host-owned state threading as edges
        # inside a batch. Preserve provider wording, never freeze end states.
        first = batch["slides"][0]
        if prior_state is not None and first["starting_state"] != prior_state:
            first["state_alignment"] = {"mode": "host_threaded", "provider_starting_state": first["starting_state"]}
            first["starting_state"] = prior_state
        assembled["slides"].extend(batch["slides"])
        prior_state = batch["slides"][-1]["ending_state"]
        requests.append({"phase": "slides", "request_key": request_key, "provider_request_id": result.request_id,
                         "numbers": [s["number"] for s in slides]})
        service.artifacts.write_json(session_id, f"cinematic/lock-batches/{request_key}.json", batch)
        if emit:
            emit("planning", "cinematic_lock_batch_validated", completed_slides=len(assembled["slides"]),
                 total_slides=len(plan["slides"]), batch_number=offset // 8 + 1)
    return validate_cinematic_lock_analysis(payload=assembled, transcript=transcript, plan=plan), requests
