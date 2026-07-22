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
    def test_strings_preserve_duplicate_occurrences(self):
        source = [{"aValues": ["KEY", "Первый", "KEY", "Второй"]}]
        game = [{"aValues": ["KEY", "First", "KEY", "Second"]}]

        merged = version_upgrade.merge_strings(source, game, merge_report())

        self.assertEqual(merged[0]["aValues"], source[0]["aValues"])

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


if __name__ == "__main__":
    unittest.main()
