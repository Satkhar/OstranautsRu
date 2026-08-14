import json
import tempfile
import unittest
from collections import Counter
from pathlib import Path

import PercantageTracker
import version_upgrade


def merge_report():
    return {
        "stats": Counter(),
        "preserved_fields": Counter(),
        "removed_translations": [],
        "formatting_issue_counts": Counter(),
        "formatting_issue_examples": [],
    }


class VersionUpgradeTests(unittest.TestCase):
    def write_json(self, root: Path, relative: str, data):
        path = root / relative
        path.parent.mkdir(parents=True, exist_ok=True)
        path.write_text(json.dumps(data, ensure_ascii=False), encoding="utf-8")

    def test_load_json_accepts_literal_control_characters(self):
        with tempfile.TemporaryDirectory() as temporary:
            path = Path(temporary) / "game.json"
            path.write_text('[{"strDesc":"Line one\nLine two"}]', encoding="utf-8")

            loaded = version_upgrade.load_json(path)

        self.assertEqual(loaded[0]["strDesc"], "Line one\nLine two")

    def test_strings_preserve_duplicate_occurrences(self):
        source = [{"aValues": ["KEY", "Первый", "KEY", "Второй"]}]
        game = [{"aValues": ["KEY", "First", "KEY", "Second"]}]

        merged = version_upgrade.merge_strings(source, game, merge_report())

        self.assertEqual(merged[0]["aValues"], source[0]["aValues"])

    def test_strings_propagate_translation_to_identical_new_duplicates(self):
        source = [{"aValues": ["KEY", "Перевод"]}]
        game = [{"aValues": ["KEY", "Text", "KEY", "Text"]}]

        merged = version_upgrade.merge_strings(source, game, merge_report())

        self.assertEqual(
            merged[0]["aValues"], ["KEY", "Перевод", "KEY", "Перевод"]
        )

    def test_changed_list_preserves_translations_by_stable_id(self):
        source = [
            {"strID": "kept", "strLabel": "Перевод"},
            {"strID": "removed", "strLabel": "Удалённый перевод"},
        ]
        game = [
            {"strID": "new", "strLabel": "New"},
            {"strID": "kept", "strLabel": "Current"},
        ]
        report = merge_report()

        merged = version_upgrade.overlay_translations(
            source, game, report, "items"
        )

        self.assertEqual(merged[1]["strLabel"], "Перевод")
        self.assertIn("items[1]", report["removed_translations"])

    def test_regular_merge_matches_translated_name_by_position(self):
        source = [
            {
                "strName": "Переведённый заголовок",
                "strDesc": "Переведённое описание",
            }
        ]
        game = [{"strName": "Current headline", "strDesc": "Current body"}]
        report = merge_report()

        merged = version_upgrade.merge_regular(
            source, game, "headlines/headlines.json", report
        )

        self.assertEqual(merged, source)
        self.assertFalse(report["removed_translations"])

    def test_regular_merge_preserves_any_translated_text_field(self):
        source = [
            {
                "strName": "Entry",
                "strArticleBody": "Русская статья",
                "strFriendlyName": "Русское приложение",
                "strDesc": "Old untranslated text",
            }
        ]
        game = [
            {
                "strName": "Entry",
                "strArticleBody": "Current article",
                "strFriendlyName": "Current app",
                "strDesc": "Current untranslated text",
            }
        ]

        merged = version_upgrade.merge_regular(
            source, game, "example.json", merge_report()
        )

        self.assertEqual(merged[0]["strArticleBody"], "Русская статья")
        self.assertEqual(merged[0]["strFriendlyName"], "Русское приложение")
        self.assertEqual(merged[0]["strDesc"], "Current untranslated text")

    def test_update_moves_jobs_and_removes_obsolete_stations(self):
        with tempfile.TemporaryDirectory() as temporary:
            root = Path(temporary)
            source = root / "source"
            game = root / "game"
            output = root / "output"
            self.write_json(
                source,
                "jobs/jobs.json",
                [{"strName": "Job", "strDesc": "Перевод"}],
            )
            self.write_json(
                source,
                "ships/Station_BCER.json",
                [{"strName": "Station", "strDesc": "Old"}],
            )
            self.write_json(
                game,
                "jobs/jobs/jobs.json",
                [{"strName": "Job", "strDesc": "Current", "newField": 1}],
            )

            report = version_upgrade.update_data(source, game, output, False)

            moved = version_upgrade.load_json(output / "jobs/jobs/jobs.json")
            self.assertEqual(moved[0]["strDesc"], "Перевод")
            self.assertEqual(moved[0]["newField"], 1)
            self.assertFalse((output / "jobs/jobs.json").exists())
            self.assertFalse((output / "ships/Station_BCER.json").exists())
            self.assertEqual(report["stats"]["files_moved"], 1)
            self.assertEqual(report["stats"]["files_removed"], 1)

    def test_special_structure_rejects_partial_records(self):
        with self.assertRaises(ValueError):
            version_upgrade.validate_special(
                version_upgrade.SPECIAL_CONDITIONS, [{"aValues": ["broken"]}]
            )

    def test_formatting_check_detects_tokens_markup_and_keys(self):
        differences = version_upgrade.formatting_differences(
            "[us] <b>Press</b> ␞Pause␞", "Текст"
        )

        self.assertEqual(
            differences, ["bracket_tokens", "markup", "key_markers"]
        )


class ProgressTrackerTests(unittest.TestCase):
    def write_json(self, root: Path, relative: str, data):
        path = root / relative
        path.parent.mkdir(parents=True, exist_ok=True)
        path.write_text(json.dumps(data, ensure_ascii=False), encoding="utf-8")

    def test_report_includes_special_formats(self):
        with tempfile.TemporaryDirectory() as temporary:
            root = Path(temporary)
            self.write_json(
                root,
                "items/items.json",
                [{"strName": "Item", "strDesc": "Описание"}],
            )
            self.write_json(
                root,
                "strings/strings.json",
                [{"aValues": ["ONE", "Один", "TWO", "Two"]}],
            )
            self.write_json(
                root,
                "conditions_simple/conditions_simple.json",
                [{"aValues": ["Cond", "Условие", "Description", 0, 0, "N", False]}],
            )
            self.write_json(
                root,
                "info/infoNodes.json",
                [{"strName": "Info", "strArticleBody": "Статья"}],
            )
            self.write_json(
                root,
                "pda_apps/pda_apps.json",
                [{"strName": "app", "strFriendlyName": "Приложение"}],
            )
            self.write_json(
                root,
                "tips/tips.json",
                [{"strName": "Tip", "strBody": "Подсказка"}],
            )

            report = PercantageTracker.build_report(root)

        self.assertEqual(report["overall"]["translated"], 6)
        self.assertEqual(report["overall"]["total"], 8)
        self.assertFalse(report["parse_errors"])

    def test_source_aware_report_uses_game_universe_and_quality_states(self):
        with tempfile.TemporaryDirectory() as temporary:
            root = Path(temporary)
            game = root / "game"
            translation = root / "translation"
            self.write_json(
                game,
                "items/items.json",
                [
                    {"strName": "Open", "strTitle": "Open"},
                    {"strName": "Missing", "strTitle": "Needs text"},
                    {
                        "strName": "CyrSource",
                        "strTitle": "Soyuzneft 'Панцирь-Х' PDC (Firing)",
                    },
                    {"strName": "Partial", "strTitle": "Open the door"},
                    {"strName": "Good", "strTitle": "Open PDA"},
                    {"strName": "Brand", "strTitle": "K-Leg"},
                    {"strName": "Extra", "strTitle": ""},
                ],
            )
            # Reordering must not break matching by stable record ID.
            self.write_json(
                translation,
                "items/items.json",
                [
                    {"strName": "Brand", "strTitle": "K-Leg"},
                    {"strName": "Good", "strTitle": "Открыть PDA"},
                    {"strName": "Partial", "strTitle": "Открыть the door"},
                    {
                        "strName": "CyrSource",
                        "strTitle": "Soyuzneft 'Панцирь-Х' PDC (Firing)",
                    },
                    {"strName": "Missing", "strTitle": ""},
                    {"strName": "Open", "strTitle": "Open"},
                    {"strName": "Extra", "strTitle": "Дополнительное"},
                ],
            )

            report = PercantageTracker.build_report(
                translation,
                game,
                PercantageTracker.ApprovalPolicy(
                    frozenset({"K-Leg"}), {}, frozenset({"PDA"})
                ),
                validate_layout=False,
            )

        overall = report["overall"]
        self.assertTrue(report["valid"])
        self.assertEqual(report["mode"], "source-aware")
        self.assertEqual(overall["translated"], 1)
        self.assertEqual(overall["approved_unchanged"], 1)
        self.assertEqual(overall["partial"], 1)
        self.assertEqual(overall["untranslated"], 2)
        self.assertEqual(overall["missing"], 1)
        self.assertEqual(overall["extra_ru"], 1)
        self.assertEqual(overall["completed"], 2)
        self.assertEqual(overall["total"], 6)
        self.assertEqual(overall["remaining"], 4)

    def test_global_unchanged_approval_cannot_approve_changed_source(self):
        source = PercantageTracker.TextTarget(
            "standard_fields", "items/items.json#/title", "Open"
        )
        translation = PercantageTracker.TextTarget(
            source.category, source.context, "K-Leg"
        )

        evaluation = PercantageTracker.classify_source_target(
            source,
            translation,
            PercantageTracker.ApprovalPolicy(frozenset({"K-Leg"}), {}),
        )

        self.assertEqual(evaluation.status, "partial")

    def test_nested_duplicate_identity_survives_parent_and_sibling_reorder(self):
        with tempfile.TemporaryDirectory() as temporary:
            root = Path(temporary)
            game = root / "game"
            translation = root / "translation"
            parent_a = {
                "strName": "ParentA",
                "children": [
                    {"strName": "Dup", "nCode": 1, "strTitle": "One"},
                    {"strName": "Dup", "nCode": 2, "strTitle": "Two"},
                ],
            }
            parent_b = {
                "strName": "ParentB",
                "children": [
                    {"strName": "Dup", "nCode": 1, "strTitle": "Three"}
                ],
            }
            self.write_json(game, "items/items.json", [parent_a, parent_b])
            self.write_json(
                translation,
                "items/items.json",
                [
                    {
                        **parent_b,
                        "children": [
                            {
                                "strName": "Dup",
                                "nCode": 1,
                                "strTitle": "Три",
                            }
                        ],
                    },
                    {
                        **parent_a,
                        "children": [
                            {
                                "strName": "Dup",
                                "nCode": 2,
                                "strTitle": "Два",
                            },
                            {
                                "strName": "Dup",
                                "nCode": 1,
                                "strTitle": "Один",
                            },
                        ],
                    },
                ],
            )

            report = PercantageTracker.build_report(
                translation, game, validate_layout=False
            )

        self.assertTrue(report["valid"])
        self.assertEqual(report["overall"]["translated"], 3)
        self.assertEqual(report["overall"]["missing"], 0)
        self.assertEqual(report["overall"]["extra_translation"], 0)

    def test_transit_connections_match_by_target_id_after_reordering(self):
        with tempfile.TemporaryDirectory() as temporary:
            root = Path(temporary)
            game = root / "game"
            translation = root / "translation"
            self.write_json(
                game,
                "transit/transit.json",
                [{
                    "strName": "Station",
                    "aConnections": [
                        {"strTargetRegID": "A", "strLabelNameOptional": "Alpha"},
                        {"strTargetRegID": "B", "strLabelNameOptional": "Beta"},
                    ],
                }],
            )
            self.write_json(
                translation,
                "transit/transit.json",
                [{
                    "strName": "Station",
                    "aConnections": [
                        {"strTargetRegID": "B", "strLabelNameOptional": "Бета"},
                        {"strTargetRegID": "A", "strLabelNameOptional": "Альфа"},
                    ],
                }],
            )

            report = PercantageTracker.build_report(
                translation, game, validate_layout=False
            )

        self.assertTrue(report["valid"])
        self.assertEqual(report["overall"]["translated"], 2)
        self.assertEqual(report["overall"]["missing"], 0)

    def test_unique_anonymous_transit_label_survives_reordering(self):
        with tempfile.TemporaryDirectory() as temporary:
            root = Path(temporary)
            game = root / "game"
            translation = root / "translation"
            target = {"strTargetRegID": "A"}
            source_label = {"strLabelNameOptional": "Laboratory"}
            translated_label = {"strLabelNameOptional": "Лаборатория"}
            self.write_json(
                game,
                "transit/transit.json",
                [{"strName": "Station", "aConnections": [source_label, target]}],
            )
            self.write_json(
                translation,
                "transit/transit.json",
                [{"strName": "Station", "aConnections": [target, translated_label]}],
            )

            report = PercantageTracker.build_report(
                translation, game, validate_layout=False
            )

        self.assertTrue(report["valid"])
        self.assertEqual(report["overall"]["translated"], 1)

    def test_indistinguishable_localized_transit_duplicates_fail_closed(self):
        with tempfile.TemporaryDirectory() as temporary:
            root = Path(temporary)
            game = root / "game"
            translation = root / "translation"
            source_connections = [
                {"strTargetRegID": "A", "strLabelNameOptional": "First"},
                {"strTargetRegID": "A", "strLabelNameOptional": "Second"},
            ]
            translated_connections = [
                {"strTargetRegID": "A", "strLabelNameOptional": "Второй"},
                {"strTargetRegID": "A", "strLabelNameOptional": "Первый"},
            ]
            self.write_json(
                game,
                "transit/transit.json",
                [{"strName": "Station", "aConnections": source_connections}],
            )
            self.write_json(
                translation,
                "transit/transit.json",
                [{"strName": "Station", "aConnections": translated_connections}],
            )

            report = PercantageTracker.build_report(
                translation, game, validate_layout=False
            )

        self.assertFalse(report["valid"])
        self.assertTrue(
            any("ambiguous localized duplicate" in item for item in report["parse_errors"])
        )

    def test_source_residue_detects_uppercase_launch_commands(self):
        source = PercantageTracker.TextTarget(
            "system_strings",
            "strings/strings.json#/@key=GUI_LAUNCH_CONFIRM/value",
            "WARNING: Press LAUNCH or CANCEL",
        )
        translation = PercantageTracker.TextTarget(
            source.category,
            source.context,
            "ВНИМАНИЕ: нажмите LAUNCH или CANCEL",
        )

        evaluation = PercantageTracker.classify_source_target(
            source, translation, PercantageTracker.ApprovalPolicy()
        )

        self.assertEqual(evaluation.status, "partial")
        self.assertIn("english_source_residue", evaluation.reasons)

    def test_any_unapproved_latin_text_requires_review(self):
        for source_value, translation_value in (
            ("Open the pod", "Открыть pod"),
            ("Open door", "Открыть gate"),
            ("Press OPEN DOOR", "Нажать OPEN DOOR"),
            ("Condition1", "Состояние Condition1"),
            ("9mm Ammo", "Патроны 9mm"),
        ):
            with self.subTest(translation=translation_value):
                source = PercantageTracker.TextTarget(
                    "standard_fields", "items/items.json#/strTitle", source_value
                )
                translation = PercantageTracker.TextTarget(
                    source.category, source.context, translation_value
                )

                evaluation = PercantageTracker.classify_source_target(
                    source, translation, PercantageTracker.ApprovalPolicy()
                )

                self.assertEqual(evaluation.status, "partial")
                self.assertIn("unapproved_latin_text", evaluation.reasons)

    def test_registry_includes_auxiliary_ui_and_embedded_gui_labels(self):
        with tempfile.TemporaryDirectory() as temporary:
            root = Path(temporary)
            self.write_json(
                root,
                "interactions/interactions.json",
                [{"strName": "Action", "strTooltip": "Unjams this weapon"}],
            )
            self.write_json(
                root,
                "ships/Test.json",
                [
                    {
                        "strName": "Ship",
                        "description": "Small ship",
                        "designation": "Passenger Shuttle",
                        "publicName": "Dream",
                        "dictGUIPropMap": ["strFriendlyName", "Embedded Copy"],
                    }
                ],
            )
            self.write_json(
                root,
                "headlines/headlines.json",
                [{"strName": "Headline", "strRegion": "Inner System"}],
            )
            self.write_json(
                root,
                "guipropmaps/guipropmaps.json",
                [
                    {
                        "strName": "Panel",
                        "dictGUIPropMap": ["strFriendlyName", "Panel A"],
                    }
                ],
            )

            targets, errors = PercantageTracker.collect_targets(root)

        categories = Counter(target.category for target in targets.values())
        self.assertFalse(errors)
        self.assertEqual(categories["tooltips"], 1)
        self.assertEqual(categories["ship_metadata"], 3)
        self.assertEqual(categories["headlines"], 1)
        self.assertEqual(categories["labels"], 1)
        self.assertEqual(categories["gui_labels"], 2)

    def test_registry_includes_path_specific_visible_fields(self):
        with tempfile.TemporaryDirectory() as temporary:
            root = Path(temporary)
            fixtures = {
                "context/context.json": [{"strMainText": "Context"}],
                "market/Production/production_maps.json": [
                    {"strFriendlyDescription": "Production"}
                ],
                "cooverlays/cooverlays_floors.json": [
                    {"strNameDesc": "Floor"}
                ],
                "racing/tracks/racetracks.json": [
                    {
                        "strDescription": "Track",
                        "strRequirementDescription": "Requirement",
                    }
                ],
                "star_systems/star_system.json": [
                    {"strPublicName": "Station"}
                ],
            }
            for relative, data in fixtures.items():
                self.write_json(root, relative, data)

            targets, errors = PercantageTracker.collect_targets(root)

        self.assertFalse(errors)
        self.assertEqual(len(targets), 6)

    def test_schema_files_are_excluded_from_catalog(self):
        with tempfile.TemporaryDirectory() as temporary:
            root = Path(temporary)
            self.write_json(
                root,
                "items/items.json",
                [{"strName": "Item", "strTitle": "Item"}],
            )
            self.write_json(
                root,
                "schemas/schema.json",
                [{"strName": "Schema", "strTitle": "Schema title"}],
            )
            self.write_json(
                root,
                "archived_content/old.json",
                [{"strName": "Old", "strTitle": "Archived title"}],
            )
            self.write_json(
                root,
                "ships/_test.json",
                [{"strName": "Debug", "strTitle": "Debug ship"}],
            )

            targets, errors = PercantageTracker.collect_targets(root)

        self.assertFalse(errors)
        self.assertEqual(len(targets), 1)

    def test_known_unity_markup_is_not_confused_with_angle_bracket_prose(self):
        for markup in (
            "</align>",
            '<align="center"><s>-</s></align>',
            "<color=#FFAA00></color>",
        ):
            with self.subTest(markup=markup):
                self.assertTrue(
                    PercantageTracker.auto_approved_unchanged(markup)
                )

        for visible_text in (
            "<Configuring Docking Procedure>",
            "<Handshake received>",
        ):
            with self.subTest(visible_text=visible_text):
                self.assertFalse(
                    PercantageTracker.auto_approved_unchanged(visible_text)
                )

    def test_developer_identifier_is_not_automatically_a_model_code(self):
        self.assertFalse(
            PercantageTracker.auto_approved_unchanged("Condition1")
        )
        self.assertTrue(
            PercantageTracker.auto_approved_unchanged("CO-J-G44")
        )

    def test_english_function_words_are_checked_case_insensitively(self):
        reasons = PercantageTracker.review_reasons(
            "Смартфон The Renbao Portal 3"
        )

        self.assertIn("english_prose", reasons)

    def test_source_aware_formatting_loss_is_partial(self):
        source = PercantageTracker.TextTarget(
            "standard_fields",
            "items/items.json#@strName=Action[0]/strTitle",
            "[data] <b>Press</b> ␞Pause␞",
        )
        translation = PercantageTracker.TextTarget(
            source.category,
            source.context,
            "Нажать",
        )

        evaluation = PercantageTracker.classify_source_target(
            source,
            translation,
            PercantageTracker.ApprovalPolicy(),
        )

        self.assertEqual(evaluation.status, "partial")
        self.assertTrue(
            {"bracket_tokens", "markup", "key_markers"}
            <= set(evaluation.reasons)
        )

    def test_semantic_actor_slots_are_required(self):
        suffixes = (
            "firstname",
            "surname",
            "fullname",
            "regID",
            "captain",
            "age",
            "homeworld",
            "shipfriendly",
            "shipname",
            "friendly",
        )
        for suffix in suffixes:
            with self.subTest(suffix=suffix):
                source = PercantageTracker.TextTarget(
                    "standard_fields",
                    "items/items.json#/strDesc",
                    f"[us-{suffix}], hello",
                )
                translation = PercantageTracker.TextTarget(
                    source.category, source.context, "Привет"
                )

                evaluation = PercantageTracker.classify_source_target(
                    source, translation, PercantageTracker.ApprovalPolicy()
                )

                self.assertEqual(evaluation.status, "partial")
                self.assertIn("bracket_tokens", evaluation.reasons)

        for token in ("DOCKID", "racing_icon"):
            with self.subTest(token=token):
                source = PercantageTracker.TextTarget(
                    "standard_fields",
                    "items/items.json#/strDesc",
                    f"[{token}] hello",
                )
                translation = PercantageTracker.TextTarget(
                    source.category, source.context, "Привет"
                )

                evaluation = PercantageTracker.classify_source_target(
                    source, translation, PercantageTracker.ApprovalPolicy()
                )

                self.assertEqual(evaluation.status, "partial")
                self.assertIn("bracket_tokens", evaluation.reasons)

    def test_unknown_cyrillic_dynamic_token_is_partial(self):
        source = PercantageTracker.TextTarget(
            "standard_fields", "items/items.json#/strDesc", "[us] opens"
        )
        translation = PercantageTracker.TextTarget(
            source.category, source.context, "[пользователь] открывает"
        )

        evaluation = PercantageTracker.classify_source_target(
            source, translation, PercantageTracker.ApprovalPolicy()
        )

        self.assertEqual(evaluation.status, "partial")
        self.assertIn("unknown_dynamic_tokens", evaluation.reasons)

    def test_english_verb_token_is_not_a_required_data_slot(self):
        source = PercantageTracker.TextTarget(
            "standard_fields", "items/items.json#/strDesc", "[us] [levels] up"
        )
        translation = PercantageTracker.TextTarget(
            source.category, source.context, "[us] повысил [levels]"
        )

        evaluation = PercantageTracker.classify_source_target(
            source, translation, PercantageTracker.ApprovalPolicy()
        )

        self.assertFalse(PercantageTracker.safe_dynamic_token("levels"))
        self.assertEqual(evaluation.status, "partial")
        self.assertIn("unknown_dynamic_tokens", evaluation.reasons)

    def test_markup_order_and_nesting_must_match(self):
        source = PercantageTracker.TextTarget(
            "standard_fields",
            "items/items.json#/strDesc",
            "<b><i>Hello</i></b>",
        )
        translation = PercantageTracker.TextTarget(
            source.category,
            source.context,
            "<b><i>Привет</b></i>",
        )

        evaluation = PercantageTracker.classify_source_target(
            source, translation, PercantageTracker.ApprovalPolicy()
        )

        self.assertEqual(evaluation.status, "partial")
        self.assertIn("markup", evaluation.reasons)

    def test_missing_translation_or_game_root_never_produces_valid_report(self):
        with tempfile.TemporaryDirectory() as temporary:
            root = Path(temporary)
            game = root / "game"
            translation = root / "translation"
            self.write_json(
                game,
                "items/items.json",
                [{"strName": "Item", "strTitle": "Item"}],
            )
            self.write_json(
                translation,
                "items/items.json",
                [{"strName": "Item", "strTitle": "Предмет"}],
            )

            cases = (
                (root / "missing-translation", game),
                (translation, root / "missing-game"),
            )
            for translation_root, game_root in cases:
                with self.subTest(
                    translation_root=translation_root,
                    game_root=game_root,
                ):
                    try:
                        report = PercantageTracker.build_report(
                            translation_root, game_root
                        )
                    except (FileNotFoundError, ValueError):
                        continue
                    self.assertFalse(report["valid"])

    def test_incomplete_nonempty_catalog_is_rejected(self):
        with tempfile.TemporaryDirectory() as temporary:
            root = Path(temporary)
            self.write_json(
                root,
                "items/items.json",
                [{"strName": "Item", "strTitle": "Item"}],
            )

            with self.assertRaises(ValueError):
                PercantageTracker.build_report(root)

    def test_missing_approval_manifest_is_rejected(self):
        with tempfile.TemporaryDirectory() as temporary:
            missing = Path(temporary) / "missing.json"

            with self.assertRaises(FileNotFoundError):
                PercantageTracker.load_approval_policy(missing)

    def test_heuristic_report_cannot_update_badge(self):
        with tempfile.TemporaryDirectory() as temporary:
            root = Path(temporary)
            self.write_json(
                root,
                "items/items.json",
                [{"strName": "Item", "strTitle": "Предмет"}],
            )
            readme = root / "README.MD"
            original = "![Progress](https://img.shields.io/badge/Прогресс-old)\n"
            readme.write_text(original, encoding="utf-8")
            report = PercantageTracker.build_report(root, validate_layout=False)

            self.assertEqual(report["mode"], "heuristic")
            with self.assertRaises(ValueError):
                PercantageTracker.update_readme(readme, report)
            self.assertEqual(readme.read_text(encoding="utf-8"), original)

    def test_latin_only_translation_target_absent_from_source_is_extra(self):
        with tempfile.TemporaryDirectory() as temporary:
            root = Path(temporary)
            game = root / "game"
            translation = root / "translation"
            self.write_json(
                game,
                "items/items.json",
                [{"strName": "Extra", "strTitle": ""}],
            )
            self.write_json(
                translation,
                "items/items.json",
                [{"strName": "Extra", "strTitle": "LatinOnlyExtra"}],
            )

            report = PercantageTracker.build_report(
                translation, game, validate_layout=False
            )

        self.assertEqual(report["overall"]["extra_translation"], 1)
        self.assertEqual(report["overall"]["extra_ru"], 0)

    def test_gui_property_identity_survives_packed_pair_reordering(self):
        with tempfile.TemporaryDirectory() as temporary:
            root = Path(temporary)
            game = root / "game"
            translation = root / "translation"
            self.write_json(
                game,
                "guipropmaps/guipropmaps.json",
                [
                    {
                        "strName": "Panel",
                        "dictGUIPropMap": [
                            "strGUIPrefab",
                            "GUIPanel",
                            "strFriendlyName",
                            "Control Panel",
                            "nPriority",
                            1,
                        ],
                    }
                ],
            )
            self.write_json(
                translation,
                "guipropmaps/guipropmaps.json",
                [
                    {
                        "strName": "Panel",
                        "dictGUIPropMap": [
                            "strFriendlyName",
                            "Панель управления",
                            "nPriority",
                            1,
                            "strGUIPrefab",
                            "GUIPanel",
                        ],
                    }
                ],
            )

            report = PercantageTracker.build_report(
                translation, game, validate_layout=False
            )

        gui_labels = report["categories"]["gui_labels"]
        self.assertTrue(report["valid"])
        self.assertEqual(gui_labels["total"], 1)
        self.assertEqual(gui_labels["translated"], 1)
        self.assertEqual(gui_labels["missing"], 0)
        self.assertEqual(gui_labels["extra_ru"], 0)

    def test_embedded_only_gui_label_is_counted_once_and_checked_for_consistency(self):
        with tempfile.TemporaryDirectory() as temporary:
            root = Path(temporary)
            game = root / "game"
            translation = root / "translation"
            source_ship = {
                "strName": "Ship",
                "dictGUIPropMap": [
                    "strGUIPrefab",
                    "GUIEmbeddedOnly",
                    "strFriendlyName",
                    "Embedded Only",
                ],
            }
            translated_ship = {
                "strName": "Ship",
                "dictGUIPropMap": [
                    "strGUIPrefab",
                    "GUIEmbeddedOnly",
                    "strFriendlyName",
                    "Встроенная подпись",
                ],
            }
            for name in ("A", "B"):
                self.write_json(
                    game,
                    f"ships/{name}.json",
                    [source_ship | {"strName": f"Ship{name}"}],
                )
                self.write_json(
                    translation,
                    f"ships/{name}.json",
                    [translated_ship | {"strName": f"Ship{name}"}],
                )

            report = PercantageTracker.build_report(
                translation, game, validate_layout=False
            )

            self.assertTrue(report["valid"])
            gui_labels = report["categories"]["gui_labels"]
            self.assertEqual(gui_labels["total"], 1)
            self.assertEqual(gui_labels["translated"], 1)

            self.write_json(
                translation,
                "ships/B.json",
                [
                    translated_ship
                    | {
                        "strName": "ShipB",
                        "dictGUIPropMap": [
                            "strGUIPrefab",
                            "GUIEmbeddedOnly",
                            "strFriendlyName",
                            "Другая подпись",
                        ],
                    }
                ],
            )
            inconsistent = PercantageTracker.build_report(
                translation, game, validate_layout=False
            )

        self.assertFalse(inconsistent["valid"])
        self.assertTrue(
            any(
                "GUIEmbeddedOnly" in error
                and "inconsistent" in error.casefold()
                for error in inconsistent["parse_errors"]
            )
        )

    def test_same_gui_prefab_may_have_two_distinct_source_labels(self):
        with tempfile.TemporaryDirectory() as temporary:
            root = Path(temporary)
            game = root / "game"
            translation = root / "translation"
            for name, source_label, translated_label in (
                ("A", "Air Pump", "Воздушный насос"),
                ("B", "Heater", "Нагреватель"),
            ):
                source = [{
                    "strName": name,
                    "dictGUIPropMap": [
                        "strGUIPrefab", "GUIAirPump",
                        "strFriendlyName", source_label,
                    ],
                }]
                localized = [{
                    "strName": name,
                    "dictGUIPropMap": [
                        "strGUIPrefab", "GUIAirPump",
                        "strFriendlyName", translated_label,
                    ],
                }]
                self.write_json(game, f"ships/{name}.json", source)
                self.write_json(translation, f"ships/{name}.json", localized)

            report = PercantageTracker.build_report(
                translation, game, validate_layout=False
            )

        self.assertTrue(report["valid"])
        self.assertEqual(report["categories"]["gui_labels"]["total"], 2)
        self.assertEqual(report["categories"]["gui_labels"]["translated"], 2)

    def test_duplicate_gui_property_key_is_invalid(self):
        with self.assertRaisesRegex(ValueError, "duplicate GUI property key"):
            PercantageTracker.gui_map_occurrence(
                [
                    "strGUIPrefab",
                    "GUIA",
                    "strFriendlyName",
                    "First",
                    "strFriendlyName",
                    "Second",
                ],
                "fixture",
            )

    def test_gui_prefab_mismatch_is_invalid(self):
        with tempfile.TemporaryDirectory() as temporary:
            root = Path(temporary)
            game = root / "game"
            translation = root / "translation"
            self.write_json(
                game,
                "ships/A.json",
                [{
                    "strName": "Ship",
                    "dictGUIPropMap": [
                        "strGUIPrefab", "GUIA",
                        "strFriendlyName", "Panel",
                    ],
                }],
            )
            self.write_json(
                translation,
                "ships/A.json",
                [{
                    "strName": "Ship",
                    "dictGUIPropMap": [
                        "strGUIPrefab", "GUIB",
                        "strFriendlyName", "Панель",
                    ],
                }],
            )

            report = PercantageTracker.build_report(
                translation, game, validate_layout=False
            )

        self.assertFalse(report["valid"])
        self.assertIn("gui_prefab_mismatch", report["review_reason_counts"])

    def test_unchanged_gui_copy_with_missing_sibling_is_untranslated(self):
        with tempfile.TemporaryDirectory() as temporary:
            root = Path(temporary)
            game = root / "game"
            translation = root / "translation"
            record = [{
                "strName": "Ship",
                "dictGUIPropMap": [
                    "strGUIPrefab", "GUIA",
                    "strFriendlyName", "Panel",
                ],
            }]
            for name in ("A", "B"):
                self.write_json(game, f"ships/{name}.json", record)
            self.write_json(translation, "ships/A.json", record)

            report = PercantageTracker.build_report(
                translation, game, validate_layout=False
            )

        gui = report["categories"]["gui_labels"]
        self.assertTrue(report["valid"])
        self.assertEqual(gui["untranslated"], 1)
        self.assertEqual(gui["partial"], 0)

    def test_identical_duplicate_packed_strings_survive_reordering(self):
        with tempfile.TemporaryDirectory() as temporary:
            root = Path(temporary)
            game = root / "game"
            translation = root / "translation"
            self.write_json(
                game,
                "strings/strings.json",
                [{"aValues": ["DUP", "Same", "OTHER", "Other", "DUP", "Same"]}],
            )
            self.write_json(
                translation,
                "strings/strings.json",
                [{"aValues": [
                    "DUP", "Одинаково", "DUP", "Одинаково", "OTHER", "Другое"
                ]}],
            )

            report = PercantageTracker.build_report(
                translation, game, validate_layout=False
            )

        self.assertTrue(report["valid"])
        self.assertEqual(report["overall"]["translated"], 3)

    def test_distinct_duplicate_packed_strings_are_ambiguous(self):
        with tempfile.TemporaryDirectory() as temporary:
            root = Path(temporary)
            game = root / "game"
            translation = root / "translation"
            self.write_json(
                game,
                "strings/strings.json",
                [{"aValues": ["DUP", "First", "DUP", "Second"]}],
            )
            self.write_json(
                translation,
                "strings/strings.json",
                [{"aValues": ["DUP", "Второй", "DUP", "Первый"]}],
            )

            report = PercantageTracker.build_report(
                translation, game, validate_layout=False
            )

        self.assertFalse(report["valid"])
        self.assertIsNone(report["overall"]["percent"])
        self.assertTrue(
            any("ambiguous duplicate packed key" in item for item in report["parse_errors"])
        )

    def test_tracker_load_json_accepts_literal_control_characters(self):
        with tempfile.TemporaryDirectory() as temporary:
            path = Path(temporary) / "game.json"
            path.write_text('[{"strDesc":"Line one\nLine two"}]', encoding="utf-8")

            loaded = PercantageTracker.load_json(path)

        self.assertEqual(loaded[0]["strDesc"], "Line one\nLine two")

    def test_invalid_report_cannot_update_badge(self):
        with tempfile.TemporaryDirectory() as temporary:
            readme = Path(temporary) / "README.MD"
            original = "![Progress](https://img.shields.io/badge/Прогресс-old)\n"
            readme.write_text(original, encoding="utf-8")

            with self.assertRaises(ValueError):
                PercantageTracker.update_readme(readme, {"valid": False})

            self.assertEqual(readme.read_text(encoding="utf-8"), original)


class CareerTranslationTests(unittest.TestCase):
    def test_career_descriptions_do_not_use_english_auxiliary_tokens(self):
        root = Path(__file__).resolve().parents[1]
        path = (
            root
            / "src"
            / "ostranautsRu"
            / "data"
            / "conditions_simple"
            / "conditions_simple.json"
        )
        values = json.loads(path.read_text(encoding="utf-8"))[0]["aValues"]

        career_descriptions = {
            values[index]: values[index + 2]
            for index in range(0, len(values), 7)
            if str(values[index]).startswith("Career")
        }

        self.assertTrue(career_descriptions)
        for key, description in career_descriptions.items():
            with self.subTest(key=key):
                self.assertNotIn("[is]", description)
                self.assertNotIn("[has]", description)


if __name__ == "__main__":
    unittest.main()
