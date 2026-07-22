#!/usr/bin/env python3
"""Safely move existing Russian translations onto current Ostranauts data."""

from __future__ import annotations

import argparse
import copy
import json
import re
import shutil
import sys
import tempfile
from collections import Counter, defaultdict
from pathlib import Path
from typing import Any


CYRILLIC_RE = re.compile(r"[А-Яа-яЁё]")
COMMENT_LINE_RE = re.compile(r"^\s*//.*$", re.MULTILINE)
BRACKET_TOKEN_RE = re.compile(r"\[[^\[\]\r\n]+\]")
MARKUP_RE = re.compile(r"<[^<>]+>")
KEY_MARKER_RE = re.compile(r"␞[^␞]+␞")
SKIPPED_FILES = {"tokens/verbs.json"}
SPECIAL_STRINGS = "strings/strings.json"
SPECIAL_CONDITIONS = "conditions_simple/conditions_simple.json"


def contains_russian(value: Any) -> bool:
    return isinstance(value, str) and bool(CYRILLIC_RE.search(value))


def contains_translation(value: Any) -> bool:
    if contains_russian(value):
        return True
    if isinstance(value, dict):
        return any(contains_translation(child) for child in value.values())
    if isinstance(value, list):
        return any(contains_translation(child) for child in value)
    return False


def load_json(path: Path) -> Any:
    text = path.read_text(encoding="utf-8-sig")
    try:
        return json.loads(text)
    except json.JSONDecodeError:
        return json.loads(COMMENT_LINE_RE.sub("", text))


def write_json_atomic(path: Path, data: Any) -> None:
    path.parent.mkdir(parents=True, exist_ok=True)
    temporary: Path | None = None
    try:
        with tempfile.NamedTemporaryFile(
            mode="w",
            encoding="utf-8",
            newline="\n",
            dir=path.parent,
            prefix=f".{path.name}.",
            suffix=".tmp",
            delete=False,
        ) as handle:
            json.dump(data, handle, ensure_ascii=False, indent=2)
            handle.write("\n")
            temporary = Path(handle.name)
        temporary.replace(path)
    finally:
        if temporary is not None and temporary.exists():
            temporary.unlink()


def json_files(root: Path) -> dict[str, Path]:
    return {
        path.relative_to(root).as_posix(): path
        for path in root.rglob("*.json")
        if path.is_file()
    }


def validate_special(relative: str, data: Any) -> None:
    if relative not in {SPECIAL_STRINGS, SPECIAL_CONDITIONS}:
        return
    if not isinstance(data, list) or len(data) != 1 or not isinstance(data[0], dict):
        raise ValueError(f"{relative}: expected one object in the top-level list")
    values = data[0].get("aValues")
    width = 2 if relative == SPECIAL_STRINGS else 7
    if not isinstance(values, list) or len(values) % width:
        raise ValueError(f"{relative}: aValues length must be divisible by {width}")
    keys = values[::width]
    if not all(isinstance(key, str) and key for key in keys):
        raise ValueError(f"{relative}: every record must have a non-empty string key")


def duplicate_special_keys(relative: str, data: Any) -> dict[str, int]:
    if relative not in {SPECIAL_STRINGS, SPECIAL_CONDITIONS}:
        return {}
    width = 2 if relative == SPECIAL_STRINGS else 7
    counts = Counter(data[0]["aValues"][::width])
    return {key: count for key, count in counts.items() if count > 1}


def validate_tree(root: Path) -> dict[str, Any]:
    result: dict[str, Any] = {}
    errors: list[str] = []
    for relative, path in sorted(json_files(root).items()):
        try:
            data = load_json(path)
            validate_special(relative, data)
            result[relative] = data
        except Exception as exc:
            errors.append(f"{relative}: {exc}")
    if errors:
        raise ValueError("Invalid JSON data:\n- " + "\n- ".join(errors))
    return result


def record_index(data: Any) -> dict[str, list[dict[str, Any]]] | None:
    if not isinstance(data, list):
        return None
    result: dict[str, list[dict[str, Any]]] = defaultdict(list)
    for item in data:
        if not isinstance(item, dict):
            return None
        name = item.get("strName")
        if not isinstance(name, str) or not name:
            return None
        result[name].append(item)
    return dict(result)


def formatting_differences(base: str, translation: str) -> list[str]:
    differences: list[str] = []
    for label, pattern in (
        ("bracket_tokens", BRACKET_TOKEN_RE),
        ("markup", MARKUP_RE),
        ("key_markers", KEY_MARKER_RE),
    ):
        if Counter(pattern.findall(base)) != Counter(pattern.findall(translation)):
            differences.append(label)
    return differences


def record_formatting_issues(
    base: str, translation: str, context: str, report: dict[str, Any]
) -> None:
    for kind in formatting_differences(base, translation):
        report["formatting_issue_counts"][kind] += 1
        examples_for_kind = sum(
            example["kind"] == kind
            for example in report["formatting_issue_examples"]
        )
        if examples_for_kind < 20:
            report["formatting_issue_examples"].append(
                {
                    "kind": kind,
                    "context": context,
                    "game": base[:300],
                    "translation": translation[:300],
                }
            )


def overlay_translations(
    source: Any,
    target: Any,
    report: dict[str, Any],
    context: str,
    field_name: str = "",
) -> Any:
    if contains_russian(source):
        if not isinstance(target, str):
            report["stats"]["translations_skipped_type_change"] += 1
            return target
        record_formatting_issues(target, source, context, report)
        report["stats"]["translations_preserved"] += 1
        report["preserved_fields"][field_name or "<list value>"] += 1
        return source

    if isinstance(source, dict) and isinstance(target, dict):
        result = copy.deepcopy(target)
        for key, source_value in source.items():
            child_context = f"{context}.{key}"
            if key not in target:
                if contains_translation(source_value):
                    report["stats"]["translations_skipped_missing_field"] += 1
                    report["removed_translations"].append(child_context)
                continue
            result[key] = overlay_translations(
                source_value, target[key], report, child_context, key
            )
        return result

    if isinstance(source, list) and isinstance(target, list):
        if len(source) != len(target):
            if contains_translation(source):
                report["stats"]["translated_lists_skipped_shape_change"] += 1
                report["removed_translations"].append(context)
            return target
        return [
            overlay_translations(src, dst, report, f"{context}[{index}]", field_name)
            for index, (src, dst) in enumerate(zip(source, target))
        ]

    return target


def merge_strings(source: Any, target: Any, report: dict[str, Any]) -> Any:
    source_values = source[0]["aValues"]
    target_values = target[0]["aValues"]
    translations: dict[str, list[str]] = defaultdict(list)
    for index in range(0, len(source_values), 2):
        translations[source_values[index]].append(source_values[index + 1])
    result = copy.deepcopy(target)
    values = result[0]["aValues"]
    occurrences: Counter[str] = Counter()
    for index in range(0, len(values), 2):
        key = values[index]
        occurrence = occurrences[key]
        occurrences[key] += 1
        if key not in translations or occurrence >= len(translations[key]):
            continue
        translation = translations[key][occurrence]
        if not contains_russian(translation):
            continue
        record_formatting_issues(values[index + 1], translation, f"{SPECIAL_STRINGS}:{key}", report)
        values[index + 1] = translation
        report["stats"]["translations_preserved"] += 1
        report["preserved_fields"]["strings.aValues"] += 1
    for key, values_for_key in translations.items():
        for occurrence, translation in enumerate(
            values_for_key[occurrences[key] :], start=occurrences[key] + 1
        ):
            if contains_russian(translation):
                report["removed_translations"].append(
                    f"{SPECIAL_STRINGS}:{key}#{occurrence}"
                )
    return result


def merge_conditions(source: Any, target: Any, report: dict[str, Any]) -> Any:
    source_values = source[0]["aValues"]
    target_values = target[0]["aValues"]
    translations: dict[str, list[tuple[str, str]]] = defaultdict(list)
    for index in range(0, len(source_values), 7):
        translations[source_values[index]].append(
            (source_values[index + 1], source_values[index + 2])
        )
    result = copy.deepcopy(target)
    values = result[0]["aValues"]
    occurrences: Counter[str] = Counter()
    for index in range(0, len(values), 7):
        key = values[index]
        occurrence = occurrences[key]
        occurrences[key] += 1
        if key not in translations or occurrence >= len(translations[key]):
            continue
        for offset, field_name in ((1, "friendly"), (2, "description")):
            translation = translations[key][occurrence][offset - 1]
            if not contains_russian(translation):
                continue
            record_formatting_issues(
                values[index + offset],
                translation,
                f"{SPECIAL_CONDITIONS}:{key}.{field_name}",
                report,
            )
            values[index + offset] = translation
            report["stats"]["translations_preserved"] += 1
            report["preserved_fields"][f"conditions_simple.{field_name}"] += 1
    for key, pairs in translations.items():
        for occurrence, pair in enumerate(
            pairs[occurrences[key] :], start=occurrences[key] + 1
        ):
            if any(contains_russian(value) for value in pair):
                report["removed_translations"].append(
                    f"{SPECIAL_CONDITIONS}:{key}#{occurrence}"
                )
    return result


def merge_regular(source: Any, target: Any, relative: str, report: dict[str, Any]) -> Any:
    source_records = record_index(source)
    target_records = record_index(target)
    if source_records is None or target_records is None:
        if contains_translation(source):
            raise ValueError(
                f"{relative}: translated data has no stable top-level strName records"
            )
        return target

    result = copy.deepcopy(target)
    occurrences: Counter[str] = Counter()
    for index, target_record in enumerate(result):
        name = target_record["strName"]
        occurrence = occurrences[name]
        occurrences[name] += 1
        if name in source_records and occurrence < len(source_records[name]):
            result[index] = overlay_translations(
                source_records[name][occurrence],
                target_record,
                report,
                f"{relative}:{name}#{occurrence + 1}",
            )
    for name, records in source_records.items():
        target_count = len(target_records.get(name, []))
        for occurrence, record in enumerate(records[target_count:], start=target_count + 1):
            if contains_translation(record):
                report["removed_translations"].append(
                    f"{relative}:{name}#{occurrence}"
                )
    return result


def serializable_report(report: dict[str, Any]) -> dict[str, Any]:
    return {
        **report,
        "stats": dict(sorted(report["stats"].items())),
        "preserved_fields": dict(sorted(report["preserved_fields"].items())),
        "formatting_issue_counts": dict(
            sorted(report["formatting_issue_counts"].items())
        ),
    }


def update_data(
    source_root: Path,
    game_root: Path,
    output_root: Path | None,
    in_place: bool,
) -> dict[str, Any]:
    source_root = source_root.resolve()
    game_root = game_root.resolve()
    if not source_root.is_dir() or not game_root.is_dir():
        raise ValueError("translation and game data directories must exist")
    if output_root is not None:
        output_root = output_root.resolve()
        if output_root.exists():
            raise ValueError(f"output directory already exists: {output_root}")
        if output_root == source_root:
            raise ValueError("use --in-place to update the translation directory")

    source_data = validate_tree(source_root)
    game_files = json_files(game_root)
    report: dict[str, Any] = {
        "mode": "in-place" if in_place else "output" if output_root else "dry-run",
        "translation_dir": str(source_root),
        "game_dir": str(game_root),
        "output_dir": str(output_root) if output_root else None,
        "stats": Counter(),
        "preserved_fields": Counter(),
        "changed_files": [],
        "repo_only_files": [],
        "duplicate_special_keys": {},
        "game_only_json_count": len(set(game_files) - set(source_data)),
        "removed_translations": [],
        "formatting_issue_counts": Counter(),
        "formatting_issue_examples": [],
    }

    for relative in (SPECIAL_STRINGS, SPECIAL_CONDITIONS):
        if relative in source_data:
            report["duplicate_special_keys"][f"translation:{relative}"] = (
                duplicate_special_keys(relative, source_data[relative])
            )
        if relative in game_files:
            game_special = load_json(game_files[relative])
            validate_special(relative, game_special)
            report["duplicate_special_keys"][f"game:{relative}"] = (
                duplicate_special_keys(relative, game_special)
            )

    destination_root = source_root if in_place else output_root
    pending_changes: dict[str, Any] = {}
    for relative, old_data in sorted(source_data.items()):
        if relative.startswith("schemas/") or relative in SKIPPED_FILES:
            report["stats"]["files_kept_intentionally"] += 1
            continue
        game_path = game_files.get(relative)
        if game_path is None:
            report["repo_only_files"].append(relative)
            continue
        game_data = load_json(game_path)
        validate_special(relative, game_data)
        if relative == SPECIAL_STRINGS:
            merged = merge_strings(old_data, game_data, report)
        elif relative == SPECIAL_CONDITIONS:
            merged = merge_conditions(old_data, game_data, report)
        else:
            merged = merge_regular(old_data, game_data, relative, report)
        json.loads(json.dumps(merged, ensure_ascii=False))
        report["stats"]["files_compared"] += 1
        if merged == old_data:
            report["stats"]["files_unchanged"] += 1
            continue
        report["changed_files"].append(relative)
        report["stats"]["files_changed"] += 1
        pending_changes[relative] = merged

    if destination_root is not None:
        if output_root is not None:
            shutil.copytree(source_root, output_root)
        for relative, merged in pending_changes.items():
            write_json_atomic(destination_root / Path(relative), merged)
        validate_tree(destination_root)
    report["stats"]["removed_translation_targets"] = len(
        report["removed_translations"]
    )
    return serializable_report(report)


def main() -> int:
    parser = argparse.ArgumentParser(
        description="Update game structures while preserving existing Russian translations."
    )
    parser.add_argument(
        "--translation-dir", type=Path, default=Path("src/ostranautsRu/data")
    )
    parser.add_argument("--game-dir", type=Path, required=True)
    destination = parser.add_mutually_exclusive_group()
    destination.add_argument("--output-dir", type=Path)
    destination.add_argument("--in-place", action="store_true")
    parser.add_argument("--report", type=Path)
    args = parser.parse_args()

    try:
        report = update_data(
            args.translation_dir, args.game_dir, args.output_dir, args.in_place
        )
    except Exception as exc:
        print(f"ERROR: {exc}", file=sys.stderr)
        return 1

    rendered = json.dumps(report, ensure_ascii=False, indent=2)
    if args.report:
        args.report.write_text(rendered + "\n", encoding="utf-8")
    if hasattr(sys.stdout, "reconfigure"):
        sys.stdout.reconfigure(encoding="utf-8")
    print(rendered)
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
