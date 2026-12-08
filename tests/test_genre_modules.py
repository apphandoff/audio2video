from __future__ import annotations

from pathlib import Path
import hashlib
import json
import tempfile
import threading
import unittest

from backend.artifact_store import ArtifactStore
from backend.audio_store import AudioStore
from backend.genre_modules import (
    DEFAULT_GENRE,
    GenreModuleError,
    list_genre_modules,
    load_genre_module,
    module_metadata,
    module_ids,
    runtime_policy_for,
)
from backend.planning_service import (
    PLANNER_SYSTEM_PROMPT,
    PLANNER_SCHEMA,
    build_claim_extraction_prompt,
    build_outline_prompt,
    build_plan_repair_prompt,
    build_preflight_prompt,
    build_planner_prompt,
)
from backend.schemas import (
    PlanValidationError,
    ValidationIssue,
    _derived_required_artifact,
    _is_question_like,
    _normalise_description,
    compose_image_prompt,
    compiler_image_map,
    validate_image_map,
    validate_outline_preflight,
    validate_plan,
)
from backend.render_contract import build_session_render_context, classify_full_scene_construction
from backend.stage2_acceptance import stage2_acceptance_report


class GenreModuleContractTest(unittest.TestCase):
    def test_temporal_claim_uses_clause_grammar_not_comma_formatting(self):
        statements = (
            "When a reward was a maybe—roughly a coin flip—the response was strongest.",
            "When a reward was a maybe, roughly a coin flip, the response was strongest.",
            "When a reward was uncertain; the response was strongest.",
            "When a reward was uncertain – the response was strongest.",
            "Where access shrinks, desire grows.",
        )
        for statement in statements:
            with self.subTest(statement=statement):
                self.assertFalse(_is_question_like(statement))
        questions = (
            "When a reward was a maybe—roughly a coin flip—was the response strongest",
            "When a reward was a maybe—roughly a coin flip—what changed",
            "When a reward was a maybe—roughly a coin flip—the response was strongest?",
            "When did the response peak",
            "Where did desire grow",
        )
        for question in questions:
            with self.subTest(question=question):
                self.assertTrue(_is_question_like(question))

    def test_temporal_claim_is_not_an_interrogative(self):
        self.assertFalse(_is_question_like(
            "When someone pulls away, the brain sees a shrinking option and panics."
        ))
        self.assertFalse(_is_question_like("When water cools, ice forms."))
        self.assertTrue(_is_question_like("When someone pulls away, does the brain panic"))
        self.assertTrue(_is_question_like("When did someone pull away"))
        self.assertTrue(_is_question_like("When someone pulls away, the brain panics?"))

    def test_preflight_rejects_impossible_word_boundary_partition_before_outline(self) -> None:
        from backend.schemas import OutlineValidationError

        preflight = {"version": 1, "title": "Source beats", "transcript_language": "english", "sections": [
            {"number": 1, "title": "First topic", "start_seconds": 0, "end_seconds": 19.86,
             "planned_nodes": ["First", "Second", "Third", "Fourth"]},
            {"number": 2, "title": "Closing", "start_seconds": 19.86, "end_seconds": 24,
             "planned_nodes": ["Closing fact"]},
        ]}
        for boundaries, legal in (([0, 4, 9, 14, 19.86, 24], False),
                                  ([0, 4.96, 9.94, 14.92, 19.86, 24], True)):
            segments = [{"id": 0, "start_seconds": 0, "end_seconds": 24, "text": "Source narration",
                         "words": [{"word": "source", "start": start, "end": end}
                                   for start, end in zip(boundaries, boundaries[1:])]}]
            with self.subTest(legal=legal):
                if legal:
                    result = validate_outline_preflight(preflight, duration_seconds=24, expected_language="english",
                                                        genre="stick-figure", transcript_segments=segments)
                    self.assertEqual(result["sections"], preflight["sections"])
                else:
                    with self.assertRaises(OutlineValidationError) as raised:
                        validate_outline_preflight(preflight, duration_seconds=24, expected_language="english",
                                                   genre="stick-figure", transcript_segments=segments)
                    self.assertEqual(raised.exception.issues[0].field, "sections")
                    self.assertEqual(raised.exception.issues[0].node_id, "1")

    def test_outline_speaker_note_is_bound_from_source_not_recopied_by_model(self) -> None:
        from copy import deepcopy

        slide = self._cinematic_slide()
        plan = {
            "version": 2, "title": "Source narration", "transcript_language": "english",
            "genre": "stick-figure",
            "coverage_policy": {"mode": "continuous", "description": "The scene covers the source."},
            "slides": [slide],
        }
        for note in ("“of your brain refusing to let things go… Next video! Why”", "Source note. " * 35):
            nodes = {"1.1": {**slide, "id": "1.1", "speaker_note": note.strip()}}
            for rewritten in ("“Speaking of your brain refusing to let things go… Next video! Why”", "", None):
                with self.subTest(note=note, rewritten=rewritten):
                    candidate = deepcopy(plan)
                    on_image = candidate["slides"][0]["on_image_text"]
                    if rewritten is None:
                        del on_image["speaker_note"]
                    else:
                        on_image["speaker_note"] = rewritten
                    original = deepcopy(candidate)
                    result = validate_plan(candidate, duration_seconds=12, segment_ids=[0], outline_nodes=nodes)
                    self.assertEqual(result["slides"][0]["on_image_text"]["speaker_note"], note.strip())
                    self.assertEqual(candidate, original)
        provider_text_schema = PLANNER_SCHEMA["properties"]["slides"]["items"]["properties"]["on_image_text"]
        self.assertNotIn("speaker_note", provider_text_schema["properties"])
        self.assertNotIn("speaker_note", provider_text_schema["required"])

    def _cinematic_slide(self) -> dict:
        return {
            "number": 1,
            "outline_node_id": "1.1",
            "start_seconds": 0,
            "end_seconds": 12,
            "topic": "A miner crosses a flooded tunnel",
            "narrative_purpose": "establish the physical danger before the crossing",
            "template": "full_scene",
            "on_image_text": {
                "heading": "The tunnel is still passable",
                "description": "A miner tests the water before moving through the damaged passage.",
                "key_points": ["The miner tests the water with a wooden pole."],
                "keywords": ["miner"],
                "bullet_icon_concepts": [],
                "speaker_note": "",
            },
            "scene_subject": (
                "A lone miner waist-deep at the mouth of a flooded stone tunnel, testing the current with a wooden pole"
            ),
            "metaphor": {
                "name": "careful crossing",
                "visual_logic": "The pole, waterline, and blocked tunnel make the physical risk readable.",
            },
            "diegetic_annotations": [],
            "embedded_artifact": {"kind": "none", "items": []},
            "text_box_region": "none",
            "source_segment_ids": [0],
        }

    def test_cinematic_module_is_installed_with_exact_provenance(self) -> None:
        root = Path(__file__).resolve().parents[1]
        module_dir = root / "modules" / "cinematic-storyboard"
        target = module_dir / "MODULE.md"
        reference = module_dir / "reference.md"
        self.assertTrue(target.is_file())
        self.assertTrue(reference.is_file())
        module = load_genre_module("cinematic-storyboard", root)
        self.assertEqual(module.path, target.resolve())
        self.assertEqual(module.relative_path, "modules/cinematic-storyboard/MODULE.md")
        self.assertEqual(module.name, "cinematic-storyboard")
        self.assertEqual(module.label, module.name)
        self.assertEqual(module.module_sha256, hashlib.sha256(target.read_bytes()).hexdigest())
        self.assertEqual(len(module.files), 2)
        self.assertEqual(module.sha256, module_metadata(module)["sha256"])
        self.assertIn("cinematic graphic-novel", module.prompt_context().casefold())
        self.assertIn("cinematic-storyboard/reference.md", module.prompt_context())

    def test_module_metadata_preserves_source_questions_through_plan_and_image_map(self) -> None:
        root = Path(__file__).resolve().parents[1]
        for genre in ("stick-figure", "cinematic-storyboard"):
            module = load_genre_module(genre, root)
            metadata = module_metadata(module)
            for heading in ("What changed?", "Withdrawal or love?", "Would you still want them?"):
                with self.subTest(genre=genre, heading=heading):
                    slide = self._cinematic_slide()
                    slide["on_image_text"]["heading"] = heading
                    slide["on_image_text"]["description"] = heading
                    slide["on_image_text"]["keywords"] = []
                    plan = validate_plan(
                        {
                            "version": 2, "title": "Source narration", "transcript_language": "english",
                            "genre": genre, "genre_module": metadata,
                            "genre_module_context": module.prompt_context(),
                            "coverage_policy": {"mode": "continuous", "description": "The scene covers the source."},
                            "slides": [slide],
                        },
                        duration_seconds=12, segment_ids=[0], expected_language="english",
                        claim_map={"1.1": slide["on_image_text"]["key_points"]},
                        genre=genre, genre_module_metadata=metadata,
                        genre_module_context=module.prompt_context(),
                    )
                    self.assertEqual(plan["slides"][0]["on_image_text"]["heading"], heading)
                    self.assertNotIn("ONE BOLD GOLD KEYWORD PER BULLET", plan["slides"][0]["image_prompt"])
                    if genre == "cinematic-storyboard":
                        # Cinematic image maps additionally require generated reference-sheet locks.
                        # This regression exercises its metadata compiler, not that separate pipeline.
                        continue
                    plan["claim_extraction_sha256"] = "a" * 64
                    image_map = compiler_image_map(
                        plan, session_id="TEST0001", duration_seconds=12,
                        render_context_sha256="b" * 64,
                    )
                    validated = validate_image_map(image_map, session_id="TEST0001", duration_seconds=12)
                    self.assertEqual(validated["slides"][0]["on_image_text"]["heading"], heading)
                    self.assertNotIn("ONE BOLD GOLD KEYWORD PER BULLET", validated["slides"][0]["image_prompt"])

    def test_cinematic_policy_reaches_persisted_render_context_and_removes_education_layout(self) -> None:
        root = Path(__file__).resolve().parents[1]
        module = load_genre_module("cinematic-storyboard", root)
        metadata = module_metadata(module)
        context = build_session_render_context(
            genre=module.id,
            genre_module_context=module.prompt_context(),
            genre_module_metadata=metadata,
            transcript_language="english",
        )
        with tempfile.TemporaryDirectory(prefix="a2v-render-context-") as name:
            path = Path(name) / "render-context.json"
            path.write_text(json.dumps(context, ensure_ascii=False, sort_keys=True), encoding="utf-8")
            persisted = json.loads(path.read_text(encoding="utf-8"))
        self.assertEqual(persisted["genre_module"]["sha256"], module.sha256)
        self.assertEqual(persisted["genre_module"]["path"], "modules/cinematic-storyboard/MODULE.md")
        self.assertEqual(persisted["genre_module"]["name"], "cinematic-storyboard")
        self.assertEqual(len(persisted["genre_module"]["files"]), 2)
        self.assertEqual(persisted["fixed_visual_language"]["base_color"], "content-derived")
        self.assertIn("cinematic graphic-novel", persisted["text"].casefold())
        self.assertIn("cinematic-storyboard/reference.md", persisted["text"])
        self.assertNotIn("fixed base=deep navy", persisted["text"].casefold())

        slide = self._cinematic_slide()
        normalized = validate_plan(
            {
                "version": 2,
                "title": "A tunnel crossing",
                "transcript_language": "english",
                "genre": module.id,
                "genre_module": metadata,
                "genre_module_context": module.prompt_context(),
                "coverage_policy": {"mode": "continuous", "description": "The frame covers the short source."},
                "slides": [slide],
            },
            duration_seconds=12,
            segment_ids=[0],
            expected_language="english",
            genre=module.id,
            genre_module_metadata=metadata,
            genre_module_context=module.prompt_context(),
        )
        result_slide = normalized["slides"][0]
        prompt = result_slide["image_prompt"]
        self.assertEqual(result_slide["template"], "full_scene")
        self.assertEqual(result_slide["diegetic_annotations"], [])
        self.assertNotIn("MANDATORY CONSTRUCTION CLASSIFICATION", prompt)
        self.assertNotIn("SMALL BULLET MARKERS", prompt)
        self.assertNotIn("ONE BOLD GOLD KEYWORD PER BULLET", prompt)
        self.assertNotIn("HERO STRUCTURE", prompt)
        self.assertIn("cinematic graphic-novel storyboard frame", prompt)
        self.assertIn("full bleed edge to edge", prompt)
        self.assertEqual(runtime_policy_for(module.id).allowed_templates, ("full_scene",))

    def test_cinematic_policy_does_not_inherit_education_static_pacing_gate(self) -> None:
        root = Path(__file__).resolve().parents[1]
        module = load_genre_module("cinematic-storyboard", root)
        preflight = validate_outline_preflight(
            {
                "version": 1,
                "title": "A short scene",
                "transcript_language": "english",
                "sections": [{
                    "number": 1,
                    "title": "Scene",
                    "start_seconds": 0,
                    "end_seconds": 5.1,
                    "planned_nodes": ["A short scene"],
                }],
            },
            duration_seconds=5.1,
            expected_language="english",
            genre=module.id,
        )
        slide = self._cinematic_slide()
        slide["end_seconds"] = 5.1
        normalized = validate_plan(
            {
                "version": 2,
                "title": "A short scene",
                "transcript_language": "english",
                "genre": module.id,
                "genre_module": module_metadata(module),
                "genre_module_context": module.prompt_context(),
                "coverage_policy": {"mode": "continuous", "description": "The scene covers the source."},
                "slides": [slide],
            },
            duration_seconds=5.1,
            segment_ids=[0],
            expected_language="english",
            genre=module.id,
            genre_module_metadata=module_metadata(module),
            genre_module_context=module.prompt_context(),
            enforce_pacing=True,
        )
        self.assertEqual(preflight["sections"][0]["planned_nodes"], ["A short scene"])
        self.assertEqual(normalized["slides"][0]["end_seconds"], 5.1)
        self.assertFalse(runtime_policy_for(module.id).enforces_static_pacing)

    def test_question_detector_allows_declarative_when_clause_but_rejects_direct_question(self) -> None:
        self.assertFalse(
            _is_question_like(
                "Kenji is almost finished with the calibration when an abrupt luminous disturbance fills the laboratory."
            )
        )
        self.assertFalse(_is_question_like("Kenji walks through dense vegetation where no structures reveal any civilization."))
        self.assertFalse(_is_question_like("The encounter leaves Kenji processing what he sees."))
        self.assertTrue(_is_question_like("When did the machine stop?"))
        self.assertTrue(_is_question_like("When did the machine stop"))

    def test_cinematic_acceptance_gate_does_not_reenable_education_pacing(self) -> None:
        image_map = {
            "version": 2,
            "genre": "cinematic-storyboard",
            "audio_duration_seconds": 150,
            "slides": [
                {
                    "number": 1,
                    "start_seconds": 0,
                    "end_seconds": 5.1,
                    "image_prompt": "A coherent cinematic frame",
                    "palette": {"id": "cinematic-storyboard-content-derived"},
                    "template": "full_scene",
                    "diegetic_annotations": [],
                    "camera_treatment": "establishing",
                    "camera_history": [],
                },
            ],
        }
        report = stage2_acceptance_report(image_map, require_render_context=False)
        self.assertEqual(report["status"], "pass")
        self.assertFalse(report["duration_policy"]["enabled"])
        self.assertEqual(report["duration_policy"]["outlier_count"], 0)

    def test_description_sentence_gate_ignores_person_title_abbreviation(self) -> None:
        description = _normalise_description(
            "Kenji makes a precise adjustment while Dr. Harwell is absent.",
            heading="Calibration",
            language="english",
            node_id="1.4",
        )
        self.assertEqual(description, "Kenji makes a precise adjustment while Dr. Harwell is absent.")

    def test_description_sentence_gate_ignores_hindi_dotted_name_initials(self) -> None:
        description = _normalise_description(
            "एम. एम. हिदायतुल्लाह और शिवराज सिंह चौहान प्रशासनिक संदर्भ में दिए गए नाम हैं।",
            heading="प्रशासनिक संदर्भ",
            language="hindi",
            node_id="4.5",
        )
        self.assertEqual(
            description,
            "एम. एम. हिदायतुल्लाह और शिवराज सिंह चौहान प्रशासनिक संदर्भ में दिए गए नाम हैं।",
        )

    def test_cinematic_request_key_keeps_module_hash_bound_to_session_context(self) -> None:
        from backend.config import Settings
        from backend.planning_service import PlanningService

        root = Path(__file__).resolve().parents[1]
        module = load_genre_module("cinematic-storyboard", root)
        with tempfile.TemporaryDirectory(prefix="a2v-request-key-") as name:
            temp = Path(name)
            store = AudioStore(temp / "state.sqlite3")
            artifacts = ArtifactStore(temp / "output")
            session_id = "CINE1234"
            store.create_session(
                session_id=session_id, source_filename="source.wav", source_path="source.wav",
                source_sha256="a" * 64, custom_prompt="", model="gpt-6-luna",
                reasoning_effort="low", genre=module.id,
            )
            artifacts.create_session(session_id)
            settings = Settings.from_environment(root)
            service = PlanningService(
                settings=settings,
                store=store,
                artifacts=artifacts,
            )
            cancel_event = threading.Event()
            cancel_event.set()
            with self.assertRaises(RuntimeError):
                service.run(
                    session={
                        "id": session_id, "model": "gpt-6-luna", "reasoning_effort": "low",
                        "genre": module.id, "transcription_language": "english", "transcript_sha256": "b" * 64,
                        "custom_prompt": "", "source_path": "source.wav",
                    },
                    transcript={
                        "version": 1, "language": "english", "duration_seconds": 3,
                        "segments": [{"id": 0, "start": 0, "end": 3, "text": "A miner enters a tunnel."}],
                    },
                    attempt=1,
                    emit=lambda *_args, **_kwargs: None,
                    cancel_event=cancel_event,
                )
            context = artifacts.read_json(session_id, "analysis_context.json")
            actions = context.get("actions") or []
            request = next(item for item in actions if item.get("type") == "planning_request")
            self.assertIn(f":{module.sha256}:v", request["request_key"])
            self.assertEqual(context["session"]["genre_module"]["sha256"], module.sha256)
    def test_education_is_discovered_and_contains_general_rules(self) -> None:
        root = Path(__file__).resolve().parents[1]
        modules = list_genre_modules(root)
        self.assertIn(DEFAULT_GENRE, module_ids(modules))
        education = load_genre_module(DEFAULT_GENRE, root)
        self.assertEqual(education.id, DEFAULT_GENRE)
        self.assertEqual(education.path.name, "MODULE.md")
        self.assertEqual(education.path.parent.name, "education")
        self.assertGreaterEqual(len(education.general_rules), 10)
        rules = " ".join(education.general_rules).casefold()
        for phrase in (
            "real axis",
            "proportional size",
            "explanatory apparatus",
            "per-bullet illustration",
            "full_scene as one continuous world",
        ):
            self.assertIn(phrase, rules)

    def test_new_module_folder_is_discovered_by_yaml_name_and_all_companion_text_is_context(self) -> None:
        with tempfile.TemporaryDirectory(prefix="a2v-module-folder-") as name:
            root = Path(name)
            module_dir = root / "modules" / "paper-cut"
            module_dir.mkdir(parents=True)
            (module_dir / "MODULE.md").write_text(
                "---\n"
                "name: Paper Cut\n"
                "description: A paper-cut visual system for source-backed frames.\n"
                "---\n\n"
                "# Genre module: paper-cut\n\n"
                "## 0. What this module is for\n\n"
                "A paper-cut frame turns one source beat into a flat layered scene.\n\n"
                "## 1. Genre grammar (module policy)\n\n"
                "- Use flat layered paper shapes.\n"
                "- Keep one source-backed visual beat per frame.\n\n"
                "## 2. Negative rules\n\n"
                "- Do not invent source facts.\n\n"
                "## 3. Style bible\n\n"
                "Read reference.md verbatim.\n\n"
                "## 4. Pacing logic\n\n"
                "Cut at concept boundaries.\n\n"
                "## 5. Text policy\n\n"
                "Use only authorized text.\n\n"
                "## 6. Branding — explicit exception\n\n"
                "Branding is composited later.\n\n"
                "## 7. Validators this module needs\n\n"
                "- Segment fidelity.\n\n"
                "## 8. What remains to wire in\n\n"
                "The host consumes these files.\n",
                encoding="utf-8",
            )
            (module_dir / "reference.md").write_text(
                "# paper-cut style reference sheet\n\n"
                "Read this companion file verbatim: layered paper, flat shadows, and source-backed color.\n",
                encoding="utf-8",
            )
            modules = list_genre_modules(root)
            self.assertEqual(module_ids(modules), ("paper-cut",))
            module = modules[0]
            self.assertEqual(module.label, "Paper Cut")
            self.assertEqual(module.public_dict()["label"], "Paper Cut")
            context = module.prompt_context()
            self.assertIn("DISPLAY_NAME: Paper Cut", context)
            self.assertIn("paper-cut/reference.md", context)
            self.assertIn("layered paper, flat shadows, and source-backed color", context)
            self.assertEqual(module_metadata(module)["path"], "modules/paper-cut/MODULE.md")
            digest_before = module.sha256
            (module_dir / "reference.md").write_text(
                "# paper-cut style reference sheet\n\n"
                "Read this companion file verbatim: a changed but still source-backed reference.\n",
                encoding="utf-8",
            )
            self.assertNotEqual(load_genre_module("paper-cut", root).sha256, digest_before)

    def test_generic_module_does_not_inherit_cinematic_render_defaults(self) -> None:
        root = Path(__file__).resolve().parents[1]
        module = load_genre_module("stick-figure", root)
        context = build_session_render_context(
            genre=module.id,
            genre_module_context=module.prompt_context(),
            genre_module_metadata=module_metadata(module),
            transcript_language="english",
        )
        self.assertEqual(context["fixed_visual_language"]["base_color"], "module-defined")
        self.assertNotIn("cinematic graphic-novel storyboard frame", context["text"].casefold())
        prompt = compose_image_prompt(
            {
                "template": "full_scene",
                "on_image_text": {
                    "heading": "A figure",
                    "description": "A figure stands.",
                    "key_points": ["The figure stands."],
                    "keywords": ["figure"],
                },
                "scene_subject": "A generic stick figure standing on paper",
                "metaphor": {"name": "standing", "visual_logic": "The pose shows the state."},
                "diegetic_annotations": [],
                "embedded_artifact": {"kind": "none", "items": []},
            },
            transcript_language="english",
            genre=module.id,
            genre_module_context=module.prompt_context(),
        )
        self.assertIn("selected genre module", prompt.casefold())
        self.assertNotIn("Create one cinematic graphic-novel", prompt)
        self.assertIn("LAYOUT:", prompt)
        self.assertIn("CONCEPT PALETTE:", prompt)
        for education_marker in (
            "bold-gold",
            "BOLD GOLD",
            "SMALL BULLET MARKERS",
            "split_teach",
            "HERO STRUCTURE",
            "MANDATORY CONSTRUCTION CLASSIFICATION",
        ):
            self.assertNotIn(education_marker.casefold(), prompt.casefold())

    def test_loader_rejects_unsafe_or_missing_genres(self) -> None:
        root = Path(__file__).resolve().parents[1]
        with self.assertRaises(GenreModuleError):
            load_genre_module("../education", root)
        with self.assertRaises(GenreModuleError):
            load_genre_module("not-installed", root)

    def test_module_is_run_scoped_context_not_permanent_luna_policy(self) -> None:
        root = Path(__file__).resolve().parents[1]
        module = load_genre_module(DEFAULT_GENRE, root)
        transcript = {"version": 1, "language": "english", "duration_seconds": 3, "segments": []}
        outline = {"version": 1, "title": "Test", "sections": []}
        prompt = build_planner_prompt(
            transcript, outline, "", duration_seconds=3, transcript_language="english",
            genre_module=module,
        )
        self.assertIn("<genre_module", prompt)
        self.assertIn("real axis", prompt)
        self.assertIn("modules/education/reference.md", prompt)
        self.assertIn("Educational canvas", prompt)
        self.assertNotIn("real axis", PLANNER_SYSTEM_PROMPT.casefold())
        self.assertNotIn("FULL-SCENE CONSTRUCTION", PLANNER_SYSTEM_PROMPT)
        self.assertNotIn("bold gold", PLANNER_SYSTEM_PROMPT.casefold())
        self.assertNotIn("Earth from orbit", PLANNER_SYSTEM_PROMPT)

    def test_hindi_stage2_and_repair_prompts_define_acronym_script_and_digit_rules(self) -> None:
        transcript = {
            "version": 1, "language": "hindi", "duration_seconds": 3,
            "segments": [],
        }
        outline = {
            "version": 1, "title": "Test", "transcript_language": "hindi",
            "sections": [],
        }
        planner_prompt = build_planner_prompt(
            transcript, outline, "", duration_seconds=3,
            transcript_language="hindi", genre_module="education",
        )
        self.assertIn("GI -> जीआई", planner_prompt)
        self.assertIn("ASCII digits 0-9", planner_prompt)

        issue = PlanValidationError(
            "Hindi visible text must not contain Latin-script words.",
            issues=(ValidationIssue(
                None, "slide 5.4 on_image_text.description",
                "Hindi visible text must not contain Latin-script words",
                "चावल GI टैग",
            ),),
        )
        repair_prompt = build_plan_repair_prompt(
            transcript, outline, "", {"slides": []}, issue,
            duration_seconds=3, transcript_language="hindi",
            genre_module="education",
        )
        self.assertIn("GI -> जीआई", repair_prompt)
        self.assertIn("ASCII digits 0-9", repair_prompt)

    def test_selected_module_is_bound_to_planning_passes_not_each_image_prompt(self) -> None:
        root = Path(__file__).resolve().parents[1]
        module = load_genre_module(DEFAULT_GENRE, root)
        transcript = {"version": 1, "language": "english", "duration_seconds": 3, "segments": []}
        preflight = {"version": 1, "title": "Test", "transcript_language": "english", "sections": []}
        outline = {"version": 1, "title": "Test", "transcript_language": "english", "sections": []}
        prompts = (
            build_preflight_prompt(transcript, duration_seconds=3, transcript_language="english", genre_module=module),
            build_outline_prompt(transcript, preflight, duration_seconds=3, transcript_language="english", genre_module=module),
            build_claim_extraction_prompt(transcript, outline, duration_seconds=3, transcript_language="english", genre_module=module),
            build_planner_prompt(transcript, outline, "", duration_seconds=3, transcript_language="english", genre_module=module),
        )
        for prompt in prompts:
            self.assertIn(f"sha256={module.sha256!r}", prompt)

        preflight_source = {
            "language": "english", "duration_seconds": 3,
            "segments": [{
                "id": 7, "start_seconds": 0, "end_seconds": 3,
                "text": "A complete source-backed beat.",
                "words": [{"word": "A", "start": 0, "end": 0.2}] * 200,
            }],
        }
        compact_preflight = build_preflight_prompt(
            preflight_source, duration_seconds=3, transcript_language="english", genre_module=module,
        )
        self.assertIn("A complete source-backed beat.", compact_preflight)
        self.assertIn('"id":7', compact_preflight)
        self.assertNotIn('"words":', compact_preflight)
        self.assertNotIn(module.prompt_context(), compact_preflight)

        slide = {
            "number": 2,
            "outline_node_id": "1.2",
            "template": "full_scene",
            "on_image_text": {
                "heading": "Water treatment",
                "description": "Connected stages remove unwanted material.",
                "key_points": ["Settling takes two hours."],
                "keywords": ["two hours"],
                "bullet_icon_concepts": [],
                "speaker_note": "",
            },
            "scene_subject": "A real treatment line showing a settling tank and its measured duration.",
            "metaphor": {"name": "connected treatment line", "visual_logic": "Pipes connect the stages in order."},
            "diegetic_annotations": [{"type": "measurement", "label": "two hours", "detail": "settling duration"}],
            "embedded_artifact": {"kind": "none", "items": []},
            "text_box_region": "left of the treatment line",
        }
        image_prompt = compose_image_prompt(
            slide, transcript_language="english", genre_module_context=module.prompt_context(),
        )
        self.assertIn("SESSION RENDER CONTEXT: render-context.json", image_prompt)
        self.assertNotIn(f"sha256={module.sha256!r}", image_prompt)

    def test_store_persists_selected_genre(self) -> None:
        with tempfile.TemporaryDirectory(prefix="a2v-genre-test-") as name:
            store = AudioStore(Path(name) / "state.sqlite3")
            session = store.create_session(
                session_id="ABCD1234", source_filename="voice.wav", source_path="input.wav",
                source_sha256="a" * 64, custom_prompt="", model="gpt-6-luna",
                reasoning_effort="low", genre="education",
            )
            self.assertEqual(session["genre"], "education")
            with store._connect() as conn:
                version = int(conn.execute("PRAGMA user_version").fetchone()[0])
            self.assertEqual(version, 10)

    def test_construction_classifier_does_not_turn_causal_language_into_a_diptych(self) -> None:
        base = {
            "number": 2,
            "outline_node_id": "1.2",
            "template": "full_scene",
            "topic": "Measured treatment",
            "narrative_purpose": "mechanism",
            "scene_subject": "A treatment tank with a measured residence time.",
            "on_image_text": {
                "heading": "Measured treatment",
                "key_points": [
                    "A mixer receives water with a measured dose.",
                    "The water remains in the tank for about 10 minutes after screening.",
                ],
            },
            "metaphor": {
                "name": "controlled mixing",
                "visual_logic": "The dose and tank show the process with a visible time mark.",
            },
        }
        construction = classify_full_scene_construction(base)
        self.assertNotEqual(construction["type"], "comparison_diptych")

        comparison = dict(base)
        comparison["on_image_text"] = {
            "heading": "With and without treatment",
            "key_points": [
                "With treatment, the water is clearer.",
                "Without treatment, the water keeps more suspended material.",
            ],
        }
        self.assertEqual(
            classify_full_scene_construction(comparison)["type"],
            "comparison_diptych",
        )

    def test_derived_process_artifact_preserves_explicit_direction(self) -> None:
        artifact = _derived_required_artifact(
            slide={
                "topic": "First treatment stage",
                "narrative_purpose": "mechanism",
                "scene_subject": "An intake channel leading into a screen",
                "on_image_text": {"heading": "Screening"},
            },
            node_id="1.1",
            template="split_teach",
            language="english",
            points=[
                "Screening is the first treatment stage.",
                "The intake channel leads into screening.",
            ],
            keywords=["Screening", "intake"],
        )
        self.assertEqual([item["label"] for item in artifact["items"]], ["intake", "Screening"])


if __name__ == "__main__":
    unittest.main()
