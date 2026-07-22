#!/usr/bin/env python3
"""Report translation coverage, including Ostranauts' special JSON formats."""

from __future__ import annotations

import argparse
import json
import re
import sys
from pathlib import Path
from typing import Any, Iterable


CYRILLIC_RE = re.compile(r"[А-Яа-яЁё]")
COMMENT_LINE_RE = re.compile(r"^\s*//.*$", re.MULTILINE)
STANDARD_FIELDS = frozenset(
    {"strNameFriendly", "strNameShort", "strDesc", "strTitle"}
)
OSTRAKA_FIELDS = ("strNodeLabel", "strArticleTitle", "strArticleBody")


def load_json(path: Path) -> Any:
    text = path.read_text(encoding="utf-8-sig")
    try:
        return json.loads(text)
    except json.JSONDecodeError:
        return json.loads(COMMENT_LINE_RE.sub("", text))


def meaningful(value: Any) -> bool:
    if not isinstance(value, str):
        return False
    stripped = value.strip()
    return bool(stripped) and not all(character in "=-_" for character in stripped)


def translated(value: str) -> bool:
    return bool(CYRILLIC_RE.search(value))


def walk_fields(value: Any, fields: frozenset[str]) -> Iterable[str]:
    if isinstance(value, dict):
        for key, child in value.items():
            if key in fields and meaningful(child):
                yield child
            elif isinstance(child, (dict, list)):
                yield from walk_fields(child, fields)
    elif isinstance(value, list):
        for child in value:
            yield from walk_fields(child, fields)


def metric(values: Iterable[str]) -> dict[str, int | float]:
    texts = list(values)
    translated_count = sum(translated(value) for value in texts)
    total = len(texts)
    return {
        "translated": translated_count,
        "total": total,
        "remaining": total - translated_count,
        "percent": round(translated_count / total * 100, 2) if total else 0,
    }


def special_values(data: Any, width: int, offsets: tuple[int, ...]) -> list[str]:
    if not isinstance(data, list) or len(data) != 1 or not isinstance(data[0], dict):
        raise ValueError("expected one object in the top-level list")
    values = data[0].get("aValues")
    if not isinstance(values, list) or len(values) % width:
        raise ValueError(f"aValues length must be divisible by {width}")
    return [
        values[index + offset]
        for index in range(0, len(values), width)
        for offset in offsets
        if meaningful(values[index + offset])
    ]


def selected_fields(path: Path, fields: tuple[str, ...]) -> list[str]:
    data = load_json(path)
    if not isinstance(data, list):
        raise ValueError("expected a top-level list")
    return [
        item[field]
        for item in data
        if isinstance(item, dict)
        for field in fields
        if field in item and meaningful(item[field])
    ]


def build_report(root: Path) -> dict[str, Any]:
    root = root.resolve()
    categories: dict[str, dict[str, int | float]] = {}
    parse_errors: list[str] = []
    standard_texts: list[str] = []

    for path in sorted(root.rglob("*.json")):
        try:
            standard_texts.extend(walk_fields(load_json(path), STANDARD_FIELDS))
        except Exception as exc:
            parse_errors.append(f"{path.relative_to(root).as_posix()}: {exc}")
    categories["standard_fields"] = metric(standard_texts)

    special_specs = {
        "system_strings": (
            root / "strings/strings.json",
            lambda path: special_values(load_json(path), 2, (1,)),
        ),
        "conditions_simple": (
            root / "conditions_simple/conditions_simple.json",
            lambda path: special_values(load_json(path), 7, (1, 2)),
        ),
        "ostraka": (
            root / "info/infoNodes.json",
            lambda path: selected_fields(path, OSTRAKA_FIELDS),
        ),
        "pda_apps": (
            root / "pda_apps/pda_apps.json",
            lambda path: selected_fields(path, ("strFriendlyName",)),
        ),
        "tips": (
            root / "tips/tips.json",
            lambda path: selected_fields(path, ("strBody",)),
        ),
    }
    for name, (path, reader) in special_specs.items():
        try:
            categories[name] = metric(reader(path))
        except Exception as exc:
            parse_errors.append(f"{path.relative_to(root).as_posix()}: {exc}")
            categories[name] = metric([])

    overall_translated = sum(
        int(category["translated"]) for category in categories.values()
    )
    overall_total = sum(int(category["total"]) for category in categories.values())
    return {
        "root": str(root),
        "categories": categories,
        "overall": {
            "translated": overall_translated,
            "total": overall_total,
            "remaining": overall_total - overall_translated,
            "percent": round(overall_translated / overall_total * 100, 2)
            if overall_total
            else 0,
        },
        "parse_errors": parse_errors,
    }


def update_readme(readme: Path, report: dict[str, Any]) -> None:
    overall = report["overall"]
    badge = (
        "![Progress](https://img.shields.io/badge/Прогресс-"
        f"{overall['translated']}%2F{overall['total']}"
        f"({overall['percent']}%25)-green)"
    )
    lines = readme.read_text(encoding="utf-8").splitlines()
    for index, line in enumerate(lines):
        if "https://img.shields.io/badge/Прогресс" in line:
            lines[index] = badge
            readme.write_text("\n".join(lines) + "\n", encoding="utf-8")
            return
    raise ValueError(f"progress badge not found in {readme}")


def main() -> int:
    parser = argparse.ArgumentParser()
    parser.add_argument("--root", type=Path, default=Path("src/ostranautsRu/data"))
    parser.add_argument("--update-readme", action="store_true")
    parser.add_argument("--readme", type=Path, default=Path("README.MD"))
    args = parser.parse_args()
    report = build_report(args.root)
    if args.update_readme:
        update_readme(args.readme, report)
    if hasattr(sys.stdout, "reconfigure"):
        sys.stdout.reconfigure(encoding="utf-8")
    print(json.dumps(report, ensure_ascii=False, indent=2))
    return 1 if report["parse_errors"] else 0


if __name__ == "__main__":
    raise SystemExit(main())
