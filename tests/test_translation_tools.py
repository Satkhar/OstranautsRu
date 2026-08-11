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
