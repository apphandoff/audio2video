from __future__ import annotations

import unittest

from backend.render_contract import select_camera_treatment
from backend.planning_service import (
    _claim_node_order,
    build_claim_extraction_prompt,
    build_planner_prompt,
    normalise_outline_pacing_candidate,
)
from backend.schemas import (
    _derive_distinct_keywords,
    _is_question_like,
    _normalise_declarative_heading,
    _normalise_annotations,
    _canonicalise_provider_outline_node_ids,
    _repair_required_annotation_input,
    _repair_required_artifact_input,
    _quantity_contract_issues,
    _quantity_requirements,
    _annotation_matches_quantity,
    _measurement_values,
)


class QuantityAndCameraContractTest(unittest.TestCase):
    def test_quantity_terms_do_not_match_inside_unicode_words(self) -> None:
        source = "और गौल, विज्ञान, नागरेक शास्तर, कम्प्यूटर, तर्क शक्ति यानि रीजिनिंग और"
        self.assertEqual(_quantity_requirements(source), [])
        self.assertEqual(_quantity_requirements("कंप्यूटर कमज़ोर कमी कमरा"), [])
        self.assertEqual(_measurement_values("3 meterspeed दो घंटियों"), [])
        self.assertEqual([r.value for r in _quantity_requirements("कम। आधा, many!")],
                         ["कम", "आधा", "many"])
        requirement = _quantity_requirements("कम")[0]
        self.assertFalse(_annotation_matches_quantity({"label": "कम्प्यूटर", "detail": "विषय"}, requirement))
        self.assertTrue(_annotation_matches_quantity({"label": "कम।", "detail": "मात्रा"}, requirement))

    def test_complete_hindi_unit_forms_retain_real_quantities(self) -> None:
        requirements = _quantity_requirements("आखरी 48 घंटों में तीन किलोमीटरों की यात्रा")
        self.assertEqual([(r.value, r.kind, r.signature) for r in requirements],
                         [("48 घंटों", "duration", (48, "hour")),
                          ("तीन किलोमीटरों", "spatial_position", (3, "kilometer"))])

    def test_quantity_taxonomy_covers_real_kinds_without_shape_names(self) -> None:
        requirements = _quantity_requirements(
            "The city existed in 1920 BCE; 12 km above ground, 3 hours, 90%, "
            "60°C, a 45° angle, 4 layers, and 10 km per hour."
        )
        self.assertEqual(
            {item.kind for item in requirements},
            {"time_point", "spatial_position", "duration", "proportion", "temperature", "angle", "count", "rate"},
        )
        self.assertEqual(
            {item.device for item in requirements},
            {"date_marker", "spatial_scale", "timekeeper", "relative_amount", "thermal_scale", "angle_arc", "count_marker", "rate_trace"},
        )

    def test_duration_rejects_spatial_device(self) -> None:
        slide = {
            "number": 1,
            "outline_node_id": "1.1",
            "topic": "Settling duration",
            "on_image_text": {
                "heading": "Settling duration",
                "description": "This slide explains the settling duration.",
                "key_points": ["The settling period lasts 3 hours."],
            },
        }
        annotations = _normalise_annotations(
            [{"quantity_kind": "spatial_position", "device": "spatial_scale", "label": "3 hours", "detail": "settling period"}],
            node_id="1.1", template="full_scene", language="english",
        )
        issues = _quantity_contract_issues(slide, annotations)
        self.assertTrue(any("quantity_kind=duration" in issue.rule for issue in issues))

    def test_proportion_rejects_boundary_device(self) -> None:
        slide = {
            "number": 1,
            "outline_node_id": "1.1",
            "topic": "Particle shield",
            "on_image_text": {
                "heading": "Particle shield",
                "description": "This slide explains the particle shield.",
                "key_points": ["The boundary blocks 90% of the incoming flow."],
            },
        }
        annotations = _normalise_annotations(
            [{"quantity_kind": "identity", "device": "identity_label", "label": "90%", "detail": "boundary"}],
            node_id="1.1", template="full_scene", language="english",
        )
        issues = _quantity_contract_issues(slide, annotations)
        self.assertTrue(any("quantity_kind=proportion" in issue.rule for issue in issues))

    def test_correct_quantity_device_passes_and_numeric_keyword_gets_semantic_fallback(self) -> None:
        slide = {
            "number": 1,
            "outline_node_id": "1.1",
            "topic": "Grid angle",
            "on_image_text": {
                "heading": "Grid angle",
                "description": "This slide explains the grid angle.",
                "key_points": ["Roads meet at a 90° angle."],
            },
        }
        annotations = _normalise_annotations(
            [{"quantity_kind": "angle", "device": "angle_arc", "label": "90°", "detail": "road intersection"}],
            node_id="1.1", template="full_scene", language="english",
        )
        self.assertEqual(_quantity_contract_issues(slide, annotations), [])
        self.assertEqual(_derive_distinct_keywords(["Roads meet at a 90° angle."]), ["Roads"])

    def test_empty_full_scene_annotations_get_source_backed_identity(self) -> None:
        slide = {
            "outline_node_id": "5.3",
            "topic": "ठंड में जलती आग",
            "on_image_text": {
                "heading": "ठंड में जलती आग",
                "key_points": ["ऊष्मा का प्रभाव ठंडे वातावरण में भी दिखाई देता है।"],
            },
        }
        repaired = _repair_required_annotation_input(
            raw=[], slide=slide, node_id="5.3", template="full_scene", language="hindi",
        )
        self.assertEqual(repaired[0]["quantity_kind"], "identity")
        self.assertEqual(repaired[0]["device"], "identity_label")
        self.assertEqual(repaired[0]["label"], "ठंड में जलती आग")
        self.assertNotIn("token", repaired[0]["detail"])
        self.assertEqual(
            _normalise_annotations(repaired, node_id="5.3", template="full_scene", language="hindi"),
            repaired,
        )

    def test_empty_full_scene_annotations_get_exact_source_quantity_device(self) -> None:
        slide = {
            "outline_node_id": "2.2",
            "topic": "वायुमंडलीय ऊंचाई",
            "on_image_text": {
                "heading": "वायुमंडलीय ऊंचाई",
                "key_points": ["विमान लगभग 400 किलोमीटर ऊपर की सीमा के पास उड़ता है।"],
            },
        }
        repaired = _repair_required_annotation_input(
            raw=[], slide=slide, node_id="2.2", template="full_scene", language="hindi",
        )
        self.assertEqual(len(repaired), 1)
        self.assertEqual(repaired[0]["quantity_kind"], "spatial_position")
        self.assertEqual(repaired[0]["device"], "spatial_scale")
        self.assertIn("400", repaired[0]["label"])
        normalized = _normalise_annotations(
            repaired, node_id="2.2", template="full_scene", language="hindi",
        )
        self.assertEqual(_quantity_contract_issues(slide, normalized), [])

    def test_identity_fallback_matching_a_quantity_is_upgraded_to_required_device(self) -> None:
        slide = {
            "outline_node_id": "2.1",
            "topic": "हवा का मिश्रण",
            "on_image_text": {
                "heading": "हवा का मिश्रण",
                "key_points": ["हवा कई गैसों का मिश्रण है।"],
            },
        }
        repaired = _repair_required_annotation_input(
            raw=[{
                "quantity_kind": "identity", "device": "identity_label",
                "label": "हवा", "detail": "कई गैसों का बारीकी से बना मिश्रण",
            }],
            slide=slide, node_id="2.1", template="full_scene", language="hindi",
        )
        self.assertEqual(repaired[0]["quantity_kind"], "proportion")
        self.assertEqual(repaired[0]["device"], "relative_amount")
        self.assertIn("कई", repaired[0]["label"])
        normalized = _normalise_annotations(
            repaired, node_id="2.1", template="full_scene", language="hindi",
        )
        self.assertEqual(_quantity_contract_issues(slide, normalized), [])

    def test_unsupported_provider_quantity_is_removed_before_artifact_projection(self) -> None:
        slide = {
            "outline_node_id": "1.1",
            "topic": "आकाश का पत्थरीला कब्रिस्तान",
            "on_image_text": {
                "heading": "आकाश का पत्थरीला कब्रिस्तान",
                "key_points": ["धरती की सतह से लगभग सौ किलोमीटर ऊपर पत्थर जलते हैं।"],
            },
        }
        repaired = _repair_required_annotation_input(
            raw=[
                {
                    "quantity_kind": "spatial_position", "device": "spatial_scale",
                    "label": "सौ किलोमीटर", "detail": "स्रोत-आधारित स्थान माप",
                },
                {
                    "quantity_kind": "spatial_position", "device": "spatial_scale",
                    "label": "चार सौ किलोमीटर", "detail": "स्रोत-आधारित स्थान माप",
                },
            ],
            slide=slide, node_id="1.1", template="hero", language="hindi",
        )
        self.assertEqual([item["label"] for item in repaired], ["सौ किलोमीटर"])
        normalized = _normalise_annotations(
            repaired, node_id="1.1", template="hero", language="hindi",
        )
        self.assertEqual(_quantity_contract_issues(slide, normalized), [])

    def test_invalid_identity_detail_is_repaired_without_touching_other_templates(self) -> None:
        slide = {
            "outline_node_id": "4.2",
            "topic": "पराबैंगनी विकिरण",
            "on_image_text": {"heading": "पराबैंगनी विकिरण", "key_points": []},
        }
        invalid_identity = [{
            "quantity_kind": "identity", "device": "identity_label",
            "label": "यूवी", "detail": "पराबैंगनी विकिरण का संक्षिप्त token",
        }]
        repaired = _repair_required_annotation_input(
            raw=invalid_identity, slide=slide, node_id="4.2",
            template="full_scene", language="hindi",
        )
        self.assertEqual(repaired[0]["label"], "यूवी")
        self.assertNotIn("token", repaired[0]["detail"])
        self.assertEqual(
            _repair_required_annotation_input(
                raw=[], slide=slide, node_id="4.2", template="split_teach", language="hindi",
            ),
            [],
        )

    def test_quantity_bearing_hero_gets_a_fallback_but_qualitative_hero_stays_empty(self) -> None:
        quantity_slide = {
            "outline_node_id": "1.1",
            "topic": "ऊंचाई",
            "on_image_text": {
                "heading": "ऊंचाई",
                "key_points": ["सीमा लगभग 100 किलोमीटर ऊपर है।"],
            },
        }
        quantity_repaired = _repair_required_annotation_input(
            raw=[], slide=quantity_slide, node_id="1.1", template="hero", language="hindi",
        )
        self.assertEqual(quantity_repaired[0]["device"], "spatial_scale")
        qualitative_repaired = _repair_required_annotation_input(
            raw=[], slide={"outline_node_id": "1.1", "topic": "समापन", "on_image_text": {"heading": "समापन", "key_points": []}},
            node_id="1.1", template="hero", language="hindi",
        )
        self.assertEqual(qualitative_repaired, [])

    def test_planner_prompt_explicitly_forbids_empty_full_scene_annotations(self) -> None:
        prompt = build_planner_prompt(
            {"segments": []}, {"sections": []}, "",
            duration_seconds=10, transcript_language="hindi",
        )
        self.assertIn("Every full_scene slide must return a non-empty diegetic_annotations list", prompt)
        self.assertIn("Never use an empty list for full_scene", prompt)

    def test_hindi_negative_why_heading_is_repaired_to_a_declarative_title(self) -> None:
        self.assertEqual(
            _normalise_declarative_heading(
                "अंतरिक्षयान क्यों नहीं जलता", language="hindi", field="heading",
            ),
            "अंतरिक्षयान के न जलने का कारण",
        )

    def test_hindi_visible_uv_shorthand_is_normalised_to_devanagari(self) -> None:
        from backend.schemas import _validate_visible_language

        self.assertEqual(
            _validate_visible_language("ओजोन परत UV विकिरण रोकती है", "hindi", "heading"),
            "ओजोन परत पराबैंगनी विकिरण रोकती है",
        )
        self.assertEqual(
            _validate_visible_language("लक्षित MCQ की तैयारी", "hindi", "heading"),
            "लक्षित एमसीक्यू की तैयारी",
        )

        self.assertEqual(
            _validate_visible_language("MPGK को रटने से आगे समझना", "hindi", "heading"),
            "एमपीजीके को रटने से आगे समझना",
        )

    def test_why_how_contrast_is_not_misclassified_as_a_question(self) -> None:
        from backend.schemas import _is_question_like

        self.assertFalse(_is_question_like("परीक्षा का पैटर्न केवल क्या से हटकर क्यों और कैसे पर केंद्रित हो गया है।"))
        self.assertFalse(_is_question_like("परीक्षा में अब केवल क्या नहीं, बल्कि क्यों और कैसे पर भी जोर दिया जा रहा है।"))
        self.assertFalse(_is_question_like("परीक्षा का पैटर्न केवल क्या से आगे बढ़कर क्यों और कैसे पर केंद्रित हो गया है।"))
        self.assertFalse(_is_question_like("परीक्षा का पैटर्न अब केवल क्या से आगे बढ़कर क्यों और कैसे पर केंद्रित हो गया है।"))
        self.assertFalse(_is_question_like("परीक्षा का पैटर्न अब केवल क्या तक सीमित न रहकर क्यों और कैसे पर केंद्रित है।"))
        self.assertFalse(_is_question_like("परीक्षा का पैटर्न केवल क्या तक सीमित नहीं रहा है।"))
        self.assertFalse(_is_question_like("परीक्षा का पैटर्न क्या से आगे बढ़ गया है।"))
        self.assertFalse(_is_question_like("परीक्षा का पैटर्न केवल क्या पर आधारित नहीं रह गया है।"))
        self.assertFalse(_is_question_like("परीक्षा का पैटर्न केवल क्या पर केंद्रित नहीं रहा।"))
        self.assertFalse(_is_question_like("परीक्षा का पैटर्न केवल क्या पर केंद्रित न रहकर क्यों और कैसे पर आ गया है।"))
        self.assertFalse(_is_question_like("परीक्षा में क्यों और कैसे पर भी ध्यान दिया जा रहा है।"))
        self.assertFalse(_is_question_like("प्रदर्शन विश्लेषण बताता है कि कौन से राजा या राजवंश बार-बार भ्रमित हो रहे हैं।"))
        self.assertFalse(_is_question_like("मॉक टेस्ट विश्लेषण विद्यार्थियों को यह पहचानने में मदद करता है कि भ्रम किस राजवंश से जुड़ा है।"))
        self.assertFalse(_is_question_like("त्वरित विश्लेषण दिखा सकता है कि भ्रम किस राजवंश या रियासत में है।"))
        self.assertTrue(_is_question_like("कौन से राजा बार-बार भ्रमित हो रहे हैं?"))
        self.assertTrue(_is_question_like("परीक्षा का पैटर्न केवल क्या से हटकर क्यों और कैसे पर आ गया है?"))
        self.assertTrue(_is_question_like("परीक्षा का पैटर्न क्या पर आधारित है?"))
        self.assertTrue(_is_question_like("परीक्षा का पैटर्न क्या पर केंद्रित है?"))

    def test_question_keyword_is_replaced_by_a_source_fact_keyword(self) -> None:
        self.assertEqual(
            _derive_distinct_keywords(["परीक्षा का पैटर्न केवल क्या पर आधारित नहीं रह गया है।"]),
            ["परीक्षा"],
        )

    def test_compact_what_why_how_heading_is_repaired(self) -> None:
        heading = _normalise_declarative_heading(
            "क्या से क्यों और कैसे",
            language="hindi",
            field="slide heading",
        )
        self.assertEqual(heading, "बदलता परीक्षा-पैटर्न")
        self.assertFalse(_is_question_like(heading))

        focused = _normalise_declarative_heading(
            "परीक्षा पैटर्न क्यों और कैसे पर केंद्रित",
            language="hindi",
            field="slide heading",
        )
        self.assertEqual(focused, "परीक्षा पैटर्न में प्रश्नों का बदलता स्वरूप")
        self.assertFalse(_is_question_like(focused))

        shifted = _normalise_declarative_heading(
            "परीक्षा अब क्या से आगे बढ़ी",
            language="hindi",
            field="slide heading",
        )
        self.assertEqual(shifted, "परीक्षा का बदलता प्रश्न-पैटर्न")
        self.assertFalse(_is_question_like(shifted))

    def test_hindi_nominalised_how_heading_is_repaired(self):
        from backend.schemas import _normalise_declarative_heading

        self.assertEqual(
            _normalise_declarative_heading(
                "परीक्षा अब के और कैसे पूछने का कारण",
                language="hindi",
                field="heading",
            ),
            "परीक्षा में प्रश्न पूछने का तरीका और कारण",
        )

    def test_required_artifact_replaces_question_word_labels_with_source_labels(self):
        slide = {
            "outline_node_id": "1.2",
            "topic": "एमपीजीके का बदलता स्वरूप",
            "scene_subject": "A source-faithful study overview of the changing exam facts",
            "on_image_text": {"heading": "एमपीजीके का बदलता स्वरूप"},
        }
        repaired = _repair_required_artifact_input(
            raw={
                "kind": "sequence",
                "items": [
                    {"label": "क्या", "icon_concept": "तथ्य प्रश्न", "order": 1},
                    {"label": "पिछले प्रश्न", "icon_concept": "प्रश्न संग्रह", "order": 2},
                ],
            },
            slide=slide,
            node_id="1.2",
            template="split_teach",
            language="hindi",
            points=[
                "मध्यप्रदेश सामान्य ज्ञान में तथ्य याद होना अकेले पर्याप्त नहीं है।",
                "वर्ष 2020 से 2025 तक पूछे गए पिछले प्रश्नों का संग्रह उपलब्ध है।",
            ],
            keywords=["क्या", "प्रश्न"],
            required=True,
        )
        self.assertEqual(repaired["kind"], "sequence")
        self.assertNotIn("क्या", [item["label"] for item in repaired["items"]])

    def test_optional_artifact_with_question_word_label_is_dropped(self):
        repaired = _repair_required_artifact_input(
            raw={
                "kind": "sequence",
                "items": [
                    {"label": "क्या", "icon_concept": "तथ्य-पट्टी", "order": 1},
                    {"label": "प्रश्न संग्रह", "icon_concept": "प्रश्न संग्रह", "order": 2},
                ],
            },
            slide={"outline_node_id": "1.2", "topic": "पैटर्न"},
            node_id="1.2",
            template="split_teach",
            language="hindi",
            points=["तथ्य याद रखना पर्याप्त नहीं है।", "पिछले प्रश्नों का संग्रह उपलब्ध है।"],
            keywords=["तथ्य", "प्रश्न"],
            required=False,
        )
        self.assertEqual(repaired, {"kind": "none", "items": []})

    def test_pacing_allows_only_subsecond_floor_rounding(self) -> None:
        from backend.stage2_acceptance import _duration_flags

        self.assertEqual(
            _duration_flags([{"number": 1, "start_seconds": 0, "end_seconds": 9.9}], minimum=10.0, maximum=45.0),
            [],
        )
        self.assertEqual(
            [flag["number"] for flag in _duration_flags([{"number": 1, "start_seconds": 0, "end_seconds": 9.0}], minimum=10.0, maximum=45.0)],
            [1],
        )

    def test_outline_pacing_rebalances_internal_cuts_without_changing_nodes(self) -> None:
        preflight = {
            "sections": [{
                "number": 1,
                "start_seconds": 0.0,
                "end_seconds": 60.0,
                "planned_nodes": ["a", "b", "c"],
            }],
        }
        candidate = {
            "sections": [{
                "number": 1,
                "start_seconds": 0.0,
                "end_seconds": 60.0,
                "nodes": [
                    {"id": "1.1", "start_seconds": 0.0, "end_seconds": 8.0},
                    {"id": "1.2", "start_seconds": 8.0, "end_seconds": 52.0},
                    {"id": "1.3", "start_seconds": 52.0, "end_seconds": 60.0},
                ],
            }],
        }
        normalized, repairs = normalise_outline_pacing_candidate(
            candidate, preflight, duration_seconds=60.0,
        )
        self.assertEqual(len(repairs), 1)
        self.assertEqual(len(normalized["sections"][0]["nodes"]), 3)
        spans = [
            node["end_seconds"] - node["start_seconds"]
            for node in normalized["sections"][0]["nodes"]
        ]
        self.assertTrue(all(10.0 <= span <= 45.0 for span in spans))
        self.assertEqual(normalized["sections"][0]["nodes"][0]["id"], "1.1")

    def test_claim_repair_sorting_does_not_crash_on_invalid_provider_ids(self) -> None:
        self.assertEqual(
            _claim_node_order(["node_38", "2.1", "1.10", "node_01"]),
            ["1.10", "2.1", "node_01", "node_38"],
        )
        prompt = build_claim_extraction_prompt(
            {"segments": []}, {"sections": []},
            duration_seconds=10, transcript_language="hindi",
        )
        self.assertIn("never invent ids such as node_01, node_38", prompt)

    def test_provider_placeholder_slide_id_is_canonicalised_by_slide_number(self) -> None:
        outline_nodes = {
            "1.1": {"id": "1.1"},
            "1.2": {"id": "1.2"},
        }
        slides = [
            {"number": 1, "outline_node_id": "node_01_अंतरिक्षीय_प."},
            {"number": 2, "outline_node_id": "node_02_वायुमंडल"},
        ]
        normalized = _canonicalise_provider_outline_node_ids(
            slides, outline_nodes=outline_nodes, excluded_node_ids=(),
        )
        self.assertEqual([slide["outline_node_id"] for slide in normalized], ["1.1", "1.2"])
        self.assertEqual(slides[0]["outline_node_id"], "node_01_अंतरिक्षीय_प.")

    def test_camera_assignment_is_deterministic_and_avoids_recent_repeat(self) -> None:
        city = {"template": "full_scene", "topic": "city and urban streets", "scene_subject": "a city street"}
        grid = {"template": "full_scene", "topic": "grid intersection angle", "scene_subject": "a street grid"}
        first = select_camera_treatment(city)
        second = select_camera_treatment(grid, prior_camera_ids=[first["id"]])
        self.assertEqual(first, select_camera_treatment(city))
        self.assertNotEqual(first["id"], second["id"])
        self.assertEqual(second["prior_camera_ids"], [first["id"]])

    def test_non_education_genres_never_inherit_education_camera_treatments(self) -> None:
        from backend.stage2_acceptance import stage2_acceptance_report

        for genre in ("cinematic-storyboard", "stick-figure"):
            camera = select_camera_treatment(
                {"template": "full_scene", "topic": "exam prep", "scene_subject": "a student at a desk"},
                genre=genre,
            )
            self.assertEqual(camera["id"], "module_derived")
            self.assertNotIn("orbital", camera["framing"].casefold())
        report = stage2_acceptance_report({
            "genre": "cinematic-storyboard",
            "audio_duration_seconds": 10.0,
            "slides": [{
                "number": 1, "start_seconds": 0.0, "end_seconds": 5.0, "template": "full_scene",
                "image_prompt": "A student at a desk.", "camera_treatment": "orbital_system",
                "camera_history": [], "render_context_ref": "render-context.json",
            }],
            "render_context": {"path": "render-context.json", "sha256": "a" * 64},
        }, require_render_context=True)
        self.assertEqual(report["status"], "fail")
        self.assertTrue(any(item["code"] == "education_camera_leaked" for item in report["blocking_issues"]))


if __name__ == "__main__":
    unittest.main()
