#!/usr/bin/env python3
"""Report Russian translation coverage for Ostranauts data.

The precise mode compares the translation tree with the current English game
data. Without ``--game-dir`` the script falls back to a conservative heuristic
mode and cannot see files that are absent from the translation tree.
"""

from __future__ import annotations

import argparse
import hashlib
import json
import os
import re
import sys
import unicodedata
from collections import Counter, defaultdict
from dataclasses import dataclass
from pathlib import Path
from typing import Any, Iterable, Mapping
from urllib.parse import quote


CYRILLIC_RE = re.compile(r"[А-Яа-яЁё]")
LATIN_RE = re.compile(r"[A-Za-z]")
WORD_RE = re.compile(r"[A-Za-zА-Яа-яЁё]+(?:[’'\-][A-Za-zА-Яа-яЁё]+)*")
COMMENT_LINE_RE = re.compile(r"^\s*//.*$", re.MULTILINE)
BRACKET_TOKEN_RE = re.compile(r"\[([^\[\]\r\n]+)\]")
MARKUP_RE = re.compile(
    r"</?(?:b|i|s|color|size|align|sprite|mark|alpha)"
    r"(?:\s+[^<>]*|=[^<>]*)?>",
    re.I,
)
KEY_MARKER_RE = re.compile(r"␞[^␞]+␞")
FILE_NAME_RE = re.compile(r"[A-Za-z0-9_.+\-]+\.(?:BIN|IMG|SND|TXT|VID)", re.I)
LANGUAGE_NEUTRAL_CODE_RE = re.compile(
    r"(?=[A-Z0-9._/+\-]*[A-Z])(?=[A-Z0-9._/+\-]*\d)"
    r"(?=[A-Z0-9._/+\-]*[-./])"
    r"[A-Z0-9][A-Z0-9._/+\-]*"
)
LATIN_ALPHANUMERIC_RE = re.compile(
    r"(?<![A-Za-z0-9])(?=[A-Za-z0-9’'\-]*[A-Za-z])"
    r"[A-Za-z0-9]+(?:[’'\-][A-Za-z0-9]+)*"
    r"(?![A-Za-z0-9])"
)

STANDARD_FIELDS = frozenset(
    {"strNameFriendly", "strNameShort", "strDesc", "strTitle"}
)
OSTRAKA_FIELDS = frozenset(
    {"strNodeLabel", "strArticleTitle", "strArticleBody"}
)
GENERAL_UI_FIELDS: Mapping[str, str] = {
    "strTooltip": "tooltips",
    "strFriendlyName": "friendly_names",
    "strLabelNameOptional": "labels",
    "strColonyName": "labels",
    "strRegion": "labels",
}
PATH_UI_FIELDS: Mapping[str, Mapping[str, str]] = {
    "context/context.json": {"strMainText": "context_text"},
    "market/Production/production_maps.json": {
        "strFriendlyDescription": "production"
    },
    "cooverlays/cooverlays_floors.json": {"strNameDesc": "standard_fields"},
    "racing/tracks/racetracks.json": {
        "strDescription": "racing",
        "strRequirementDescription": "racing",
    },
    "racing/leagues/leagues.json": {
        "strDescription": "racing",
        "strRequirementDescription": "racing",
    },
    "star_systems/star_system.json": {"strPublicName": "world_names"},
}
SHIP_METADATA_FIELDS = frozenset({"description", "designation", "publicName"})
SPECIAL_STRINGS = "strings/strings.json"
SPECIAL_CONDITIONS = "conditions_simple/conditions_simple.json"
SPECIAL_INFO = "info/infoNodes.json"
SPECIAL_PDA = "pda_apps/pda_apps.json"
SPECIAL_TIPS = "tips/tips.json"
SPECIAL_HEADLINES = "headlines/headlines.json"
SKIPPED_PREFIXES = ("schemas/", "archived_content/", "ships/_")
SKIPPED_FILES = frozenset({"star_systems/test_environments.json"})
CATALOG_SENTINELS = (
    SPECIAL_STRINGS,
    SPECIAL_CONDITIONS,
    SPECIAL_INFO,
)

# Pronouns, cases and data placeholders remain dynamic in Russian. ``starts``
# is translated by the runtime patch in Main.cs. Other English word tokens are
# visible residue and make a string partial rather than complete.
SAFE_DYNAMIC_TOKENS = frozenset(
    {
        "3rd",
        "3rd-pos",
        "data",
        "itm",
        "object",
        "starts",
        "them",
        "them-contractIs",
        "them-obj",
        "them-pos",
        "them-reflexive",
        "them-shipfriendly",
        "them-subj",
        "txt1",
        "us",
        "us-contractHas",
        "us-obj",
        "us-pos",
        "us-reflexive",
        "us-subj",
        "x",
        "Закрепить",
        "Открепить",
    }
)
REQUIRED_DATA_TOKENS = frozenset(
    {"DOCKID", "data", "itm", "object", "racing_icon", "txt1", "x"}
)
REQUIRED_ACTOR_DATA_TOKEN_RE = re.compile(
    r"^(?:us|them|3rd|racing_icon)-(?:shipfriendly|shipname|firstname|surname|"
    r"fullname|regID|captain|age|homeworld|friendly)$"
)
SAFE_ACTOR_TOKEN_RE = re.compile(
    r"^(?:us|them|3rd|racing_icon)(?:-(?:subj|pos|obj|reflexive|contractIs|"
    r"contractHas|contractWill))?$"
)
SAFE_GENDER_TOKEN_RE = re.compile(
    r"^(?:us|them|3rd)-custom-characterGenderCond\|.+$"
)
ENGLISH_FUNCTION_WORDS = frozenset(
    """
    a an and are as at be been being but by can could did do does for from had
    has have he her hers him his i if in into is it its may might my no not of
    on or our ours she should so than that the their theirs them then there
    these they this those to was we were what when where which who will with
    would you your yours
    """.split()
)
ELIGIBLE_STATUSES = frozenset(
    {"translated", "approved_unchanged", "partial", "untranslated", "missing"}
)
COMPLETE_STATUSES = frozenset({"translated", "approved_unchanged"})


@dataclass(frozen=True)
class TextTarget:
    category: str
    context: str
    value: str


@dataclass(frozen=True)
class ApprovalPolicy:
    values: frozenset[str] = frozenset()
    contexts: Mapping[str, str] | None = None
    inline_terms: frozenset[str] = frozenset()

    def approves_unchanged(self, context: str, value: str) -> bool:
        """Approve only an unchanged source value, never an arbitrary replacement."""

        normalized_value = normalize(value)
        if normalized_value in self.values:
            return True
        expected = (self.contexts or {}).get(context)
        return expected is not None and normalize(expected) == normalized_value


@dataclass(frozen=True)
class Evaluation:
    category: str
    context: str
    status: str
    source: str | None
    translation: str | None
    reasons: tuple[str, ...] = ()


@dataclass(frozen=True)
class GUIOccurrence:
    context: str
    prefab: str
    label: str


def load_json(path: Path) -> Any:
    text = path.read_text(encoding="utf-8-sig")
    try:
        return json.loads(text)
    except json.JSONDecodeError:
        # Official tables sometimes contain comments and literal control chars.
        return json.loads(COMMENT_LINE_RE.sub("", text), strict=False)


def normalize(value: str) -> str:
    return unicodedata.normalize(
        "NFC", value.replace("\r\n", "\n").replace("\r", "\n")
    ).strip()


def normalize_preserving_whitespace(value: str) -> str:
    return unicodedata.normalize(
        "NFC", value.replace("\r\n", "\n").replace("\r", "\n")
    )


def meaningful(value: Any) -> bool:
    if not isinstance(value, str):
        return False
    stripped = normalize(value)
    return bool(stripped) and not all(character in "=-_" for character in stripped)


def translated(value: str) -> bool:
    """Legacy helper: whether the value contains at least one Cyrillic letter."""

    return bool(CYRILLIC_RE.search(value))


def strip_formatting(value: str) -> str:
    value = BRACKET_TOKEN_RE.sub(" ", value)
    value = MARKUP_RE.sub(" ", value)
    return KEY_MARKER_RE.sub(" ", value)


def auto_approved_unchanged(value: str) -> bool:
    """Recognize only unambiguously language-neutral punctuation and filenames."""

    if BRACKET_TOKEN_RE.search(value):
        return False
    cleaned = normalize(MARKUP_RE.sub("", KEY_MARKER_RE.sub("", value)))
    if not any(character.isalpha() for character in cleaned):
        return True
    if FILE_NAME_RE.fullmatch(cleaned):
        return True
    if LANGUAGE_NEUTRAL_CODE_RE.fullmatch(cleaned):
        return True
    return False


def remove_approved_terms(value: str, terms: Iterable[str]) -> str:
    result = value
    for term in sorted((normalize(item) for item in terms), key=len, reverse=True):
        if not term:
            continue
        result = re.sub(
            rf"(?<![A-Za-z0-9]){re.escape(term)}(?![A-Za-z0-9])",
            " ",
            result,
            flags=re.I,
        )
    return result


def strip_language_neutral_spans(value: str) -> str:
    """Remove filenames and strict serial codes before prose detection."""

    value = FILE_NAME_RE.sub(" ", value)
    return LANGUAGE_NEUTRAL_CODE_RE.sub(" ", value)


def safe_dynamic_token(token: str) -> bool:
    return (
        token in REQUIRED_DATA_TOKENS
        or token in SAFE_DYNAMIC_TOKENS
        or bool(REQUIRED_ACTOR_DATA_TOKEN_RE.fullmatch(token))
        or bool(SAFE_ACTOR_TOKEN_RE.fullmatch(token))
        or bool(SAFE_GENDER_TOKEN_RE.fullmatch(token))
    )


def required_dynamic_tokens(value: str) -> Counter[str]:
    return Counter(
        token
        for token in BRACKET_TOKEN_RE.findall(value)
        if token in REQUIRED_DATA_TOKENS
        or bool(REQUIRED_ACTOR_DATA_TOKEN_RE.fullmatch(token))
    )


def formatting_differences(source: str, translation: str) -> tuple[str, ...]:
    differences: list[str] = []
    if required_dynamic_tokens(source) != required_dynamic_tokens(translation):
        differences.append("bracket_tokens")
    if MARKUP_RE.findall(source) != MARKUP_RE.findall(translation):
        differences.append("markup")
    if Counter(KEY_MARKER_RE.findall(source)) != Counter(
        KEY_MARKER_RE.findall(translation)
    ):
        differences.append("key_markers")
    return tuple(differences)


def review_reasons(
    value: str,
    source: str | None = None,
    approved_terms: Iterable[str] = (),
) -> tuple[str, ...]:
    reasons: list[str] = []
    tokens = BRACKET_TOKEN_RE.findall(value)
    unsafe_tokens = {token for token in tokens if not safe_dynamic_token(token)}
    if unsafe_tokens:
        reasons.append("unknown_dynamic_tokens")
    if any(LATIN_RE.search(token) for token in unsafe_tokens):
        reasons.append("english_grammar_tokens")

    visible = strip_language_neutral_spans(
        remove_approved_terms(strip_formatting(value), approved_terms)
    )
    latin_words = LATIN_ALPHANUMERIC_RE.findall(visible)
    if any(
        word.casefold() in ENGLISH_FUNCTION_WORDS
        and not (len(word) == 1 and word.isupper())
        for word in latin_words
    ):
        reasons.append("english_prose")

    if source is not None:
        source_visible = remove_approved_terms(
            strip_formatting(source), approved_terms
        )
        source_words = {
            word.casefold()
            for word in LATIN_ALPHANUMERIC_RE.findall(source_visible)
        }
        residue = {
            word.casefold()
            for word in latin_words
            if word.casefold() in source_words
        }
        if residue:
            reasons.append("english_source_residue")

    if latin_words:
        reasons.append("unapproved_latin_text")

    latin_count = len(LATIN_RE.findall(visible))
    cyrillic_count = len(CYRILLIC_RE.findall(visible))
    if cyrillic_count and latin_count / (latin_count + cyrillic_count) >= 0.8:
        reasons.append("mostly_latin")
    return tuple(reasons)


def json_pointer(parts: tuple[str | int, ...]) -> str:
    return "/".join(
        str(part).replace("~", "~0").replace("/", "~1") for part in parts
    )


def target_context(
    relative: str, path: tuple[str | int, ...], field: str
) -> str:
    return f"{relative}#/{json_pointer(path + (field,))}"


def field_category(relative: str, field: str) -> str | None:
    if field in STANDARD_FIELDS:
        return "standard_fields"
    if relative == SPECIAL_INFO and field in OSTRAKA_FIELDS:
        return "ostraka"
    if relative == SPECIAL_PDA and field == "strFriendlyName":
        return "pda_apps"
    if relative == SPECIAL_TIPS and field == "strBody":
        return "tips"
    if relative == SPECIAL_HEADLINES and field == "strName":
        return "headlines"
    if field in GENERAL_UI_FIELDS:
        return GENERAL_UI_FIELDS[field]
    if relative.startswith("ships/") and field in SHIP_METADATA_FIELDS:
        return "ship_metadata"
    path_fields = PATH_UI_FIELDS.get(relative)
    if path_fields and field in path_fields:
        return path_fields[field]
    return None


def add_target(
    targets: dict[str, TextTarget],
    category: str,
    context: str,
    value: Any,
) -> None:
    if value is None or (isinstance(value, str) and not meaningful(value)):
        return
    if not isinstance(value, str):
        raise ValueError(
            f"recognized text field {context} must be a string or null"
        )
    if not meaningful(value):
        return
    if context in targets:
        raise ValueError(f"duplicate target identity: {context}")
    targets[context] = TextTarget(category, context, value)


def record_identifier(value: Any, relative: str) -> tuple[str, str] | None:
    if not isinstance(value, dict) or relative == SPECIAL_HEADLINES:
        return None
    for candidate in ("strID", "strName", "strTargetRegID"):
        identifier = value.get(candidate)
        if isinstance(identifier, str) and identifier:
            return candidate, identifier
    return None


def record_signature(value: Mapping[str, Any], relative: str) -> str:
    payload = {
        key: child
        for key, child in value.items()
        if field_category(relative, key) is None
        and key != "dictGUIPropMap"
        and not isinstance(child, (dict, list))
    }
    encoded = json.dumps(
        payload, ensure_ascii=False, sort_keys=True, separators=(",", ":")
    ).encode("utf-8")
    return hashlib.sha256(encoded).hexdigest()[:12]


def record_text_signature(value: Any, relative: str) -> str:
    collected: list[tuple[str, str]] = []

    def collect(child: Any, child_path: tuple[str | int, ...] = ()) -> None:
        if isinstance(child, dict):
            for key, nested in child.items():
                if field_category(relative, key) is not None and isinstance(nested, str):
                    collected.append((json_pointer(child_path + (key,)), normalize(nested)))
                elif key == "dictGUIPropMap" and isinstance(nested, list):
                    occurrence = gui_map_occurrence(nested, "identity")
                    if occurrence is not None:
                        collected.append(
                            (json_pointer(child_path + (key,)), normalize(occurrence.label))
                        )
                elif isinstance(nested, (dict, list)):
                    collect(nested, child_path + (key,))
        elif isinstance(child, list):
            for index, nested in enumerate(child):
                collect(nested, child_path + (index,))

    collect(value)
    encoded = json.dumps(
        collected, ensure_ascii=False, separators=(",", ":")
    ).encode("utf-8")
    return hashlib.sha256(encoded).hexdigest()[:12]


def gui_map_occurrence(
    value: list[Any], context: str
) -> GUIOccurrence | None:
    if len(value) % 2:
        raise ValueError(f"{context}: dictGUIPropMap must contain key/value pairs")
    pairs: dict[str, Any] = {}
    for index in range(0, len(value), 2):
        key = value[index]
        if not isinstance(key, str):
            raise ValueError(f"{context}: GUI property key must be a string")
        if key in pairs:
            raise ValueError(f"{context}: duplicate GUI property key {key!r}")
        pairs[key] = value[index + 1]
    label = pairs.get("strFriendlyName")
    if label is None or (isinstance(label, str) and not meaningful(label)):
        return None
    if not isinstance(label, str):
        raise ValueError(f"{context}: strFriendlyName must be a string or null")
    prefab = pairs.get("strGUIPrefab")
    if not isinstance(prefab, str) or not prefab:
        prefab = "<no-prefab>"
    return GUIOccurrence(context, prefab, label)


def walk_targets(
    value: Any,
    relative: str,
    targets: dict[str, TextTarget],
    gui_occurrences: list[GUIOccurrence],
    errors: list[str],
    path: tuple[str | int, ...] = (),
) -> None:
    if isinstance(value, dict):
        for key, child in value.items():
            category = field_category(relative, key)
            if category is not None:
                context = target_context(relative, path, key)
                add_target(targets, category, context, child)

            if key == "dictGUIPropMap":
                if not isinstance(child, list):
                    raise ValueError(
                        f"{target_context(relative, path, key)} must be an array"
                    )
                context = target_context(relative, path, key)
                occurrence = gui_map_occurrence(child, context)
                if occurrence is not None:
                    gui_occurrences.append(occurrence)
                continue

            if isinstance(child, (dict, list)):
                walk_targets(
                    child,
                    relative,
                    targets,
                    gui_occurrences,
                    errors,
                    path + (key,),
                )
    elif isinstance(value, list):
        identifiers = [record_identifier(child, relative) for child in value]
        groups = Counter(item for item in identifiers if item is not None)
        anonymous_signatures = Counter(
            record_signature(child, relative)
            for child, identifier in zip(value, identifiers)
            if identifier is None and isinstance(child, dict)
        )
        duplicate_signatures: dict[tuple[str, str], Counter[str]] = defaultdict(Counter)
        duplicate_texts: dict[tuple[tuple[str, str], str], set[str]] = defaultdict(set)
        duplicate_has_cyrillic: dict[tuple[tuple[str, str], str], bool] = defaultdict(bool)
        for child, identifier in zip(value, identifiers):
            if identifier is not None and groups[identifier] > 1:
                signature = record_signature(child, relative)
                text_signature = record_text_signature(child, relative)
                duplicate_signatures[identifier][signature] += 1
                duplicate_texts[(identifier, signature)].add(
                    text_signature
                )
                duplicate_has_cyrillic[(identifier, signature)] |= bool(
                    CYRILLIC_RE.search(
                        json.dumps(child, ensure_ascii=False, separators=(",", ":"))
                    )
                )
        occurrences: Counter[tuple[Any, ...]] = Counter()
        reported_ambiguous: set[tuple[tuple[str, str], str]] = set()
        for index, child in enumerate(value):
            identifier = identifiers[index]
            if identifier is None:
                if isinstance(child, dict):
                    signature = record_signature(child, relative)
                    segment = (
                        f"@anonymous={signature}"
                        if anonymous_signatures[signature] == 1
                        else index
                    )
                else:
                    segment = index
            else:
                kind, identifier_value = identifier
                encoded = quote(identifier_value, safe="")
                segment = f"@{kind}={encoded}"
                if groups[identifier] > 1:
                    signature = record_signature(child, relative)
                    segment += f";sig={signature}"
                    if duplicate_signatures[identifier][signature] > 1:
                        occurrence_key = (identifier, signature)
                        occurrence = occurrences[occurrence_key]
                        occurrences[occurrence_key] += 1
                        segment += f"[{occurrence}]"
                        if (
                            len(duplicate_texts[occurrence_key]) > 1
                            and duplicate_has_cyrillic[occurrence_key]
                            and occurrence_key not in reported_ambiguous
                        ):
                            errors.append(
                                f"{relative}#/{json_pointer(path)}: ambiguous localized "
                                f"duplicate {kind}={identifier_value!r} "
                                f"signature={signature}"
                            )
                            reported_ambiguous.add(occurrence_key)
            walk_targets(
                child,
                relative,
                targets,
                gui_occurrences,
                errors,
                path + (segment,),
            )


def add_packed_targets(
    relative: str,
    data: Any,
    targets: dict[str, TextTarget],
) -> None:
    if relative == SPECIAL_STRINGS:
        width = 2
        offsets = ((1, "system_strings", "value"),)
    elif relative == SPECIAL_CONDITIONS:
        width = 7
        offsets = (
            (1, "conditions_simple", "friendly"),
            (2, "conditions_simple", "description"),
        )
    else:
        return

    if not isinstance(data, list) or len(data) != 1 or not isinstance(data[0], dict):
        raise ValueError("expected one object in the top-level list")
    values = data[0].get("aValues")
    if not isinstance(values, list) or len(values) % width:
        raise ValueError(f"aValues length must be divisible by {width}")

    records = [values[index : index + width] for index in range(0, len(values), width)]
    key_counts = Counter(
        record[0] for record in records if isinstance(record[0], str)
    )
    if relative == SPECIAL_CONDITIONS:
        duplicates = sorted(key for key, count in key_counts.items() if count > 1)
        if duplicates:
            raise ValueError(
                f"ambiguous duplicate packed key: {duplicates[:3]}"
            )
    else:
        grouped_values: dict[str, set[str]] = defaultdict(set)
        for record in records:
            key, packed_value = record[0], record[1]
            if isinstance(key, str) and isinstance(packed_value, str):
                grouped_values[key].add(
                    normalize_preserving_whitespace(packed_value)
                )
        ambiguous = sorted(
            key
            for key, count in key_counts.items()
            if count > 1 and len(grouped_values[key]) > 1
        )
        if ambiguous:
            raise ValueError(
                f"ambiguous duplicate packed key: {ambiguous[:3]}"
            )

    occurrences: Counter[str] = Counter()
    for record in records:
        key = record[0]
        if not isinstance(key, str) or not key:
            raise ValueError("every packed record must have a non-empty string key")
        occurrence = occurrences[key]
        occurrences[key] += 1
        encoded = quote(key, safe="")
        for offset, category, field in offsets:
            context = f"{relative}#@key={encoded}[{occurrence}]/{field}"
            add_target(targets, category, context, record[offset])


def iter_json_paths(root: Path) -> Iterable[Path]:
    for path in sorted(root.rglob("*.json")):
        relative = path.relative_to(root).as_posix()
        if relative.startswith(SKIPPED_PREFIXES) or relative in SKIPPED_FILES:
            continue
        yield path


def validate_catalog_layout(root: Path) -> None:
    root = root.resolve()
    if not root.is_dir():
        raise FileNotFoundError(f"data directory not found: {root}")
    missing = [relative for relative in CATALOG_SENTINELS if not (root / relative).is_file()]
    if missing:
        raise ValueError(
            f"incomplete game data directory {root}; missing: {', '.join(missing)}"
        )


def collect_catalog(
    root: Path,
) -> tuple[dict[str, TextTarget], list[GUIOccurrence], list[str]]:
    root = root.resolve()
    if not root.is_dir():
        raise FileNotFoundError(f"data directory not found: {root}")
    targets: dict[str, TextTarget] = {}
    gui_occurrences: list[GUIOccurrence] = []
    errors: list[str] = []
    paths = list(iter_json_paths(root))
    if not paths:
        raise ValueError(f"no game JSON files found in {root}")
    for path in paths:
        relative = path.relative_to(root).as_posix()
        try:
            data = load_json(path)
            file_targets: dict[str, TextTarget] = {}
            file_gui: list[GUIOccurrence] = []
            file_errors: list[str] = []
            walk_targets(
                data,
                relative,
                file_targets,
                file_gui,
                file_errors,
            )
            add_packed_targets(relative, data, file_targets)
            if file_errors:
                raise ValueError("; ".join(sorted(set(file_errors))))
            overlap = set(targets) & set(file_targets)
            if overlap:
                raise ValueError(
                    f"duplicate target identities: {sorted(overlap)[:3]}"
                )
            targets.update(file_targets)
            gui_occurrences.extend(file_gui)
        except Exception as exc:
            errors.append(f"{relative}: {exc}")
    return targets, gui_occurrences, errors


def heuristic_gui_targets(
    occurrences: Iterable[GUIOccurrence],
) -> dict[str, TextTarget]:
    targets: dict[str, TextTarget] = {}
    for prefab, label in sorted(
        {(item.prefab, normalize(item.label)) for item in occurrences}
    ):
        digest = hashlib.sha256(f"{prefab}\0{label}".encode("utf-8")).hexdigest()[:16]
        context = f"gui_labels#@logical={digest}/strFriendlyName"
        targets[context] = TextTarget("gui_labels", context, label)
    return targets


def collect_targets(root: Path) -> tuple[dict[str, TextTarget], list[str]]:
    targets, gui_occurrences, errors = collect_catalog(root)
    targets.update(heuristic_gui_targets(gui_occurrences))
    return targets, errors


def json_file_names(root: Path) -> set[str]:
    root = root.resolve()
    return {
        path.relative_to(root).as_posix()
        for path in iter_json_paths(root)
        if path.is_file()
    }


def classify_source_target(
    source: TextTarget,
    translation: TextTarget | None,
    approvals: ApprovalPolicy,
) -> Evaluation:
    if translation is None:
        return Evaluation(
            source.category, source.context, "missing", source.value, None
        )

    source_value = normalize(source.value)
    translation_value = normalize(translation.value)
    if source_value == translation_value:
        status = (
            "approved_unchanged"
            if auto_approved_unchanged(source_value)
            or approvals.approves_unchanged(source.context, source_value)
            else "untranslated"
        )
        return Evaluation(
            source.category,
            source.context,
            status,
            source.value,
            translation.value,
        )

    if not translated(translation_value):
        return Evaluation(
            source.category,
            source.context,
            "partial",
            source.value,
            translation.value,
            ("latin_only_change",),
        )

    reasons = tuple(
        dict.fromkeys(
            formatting_differences(source_value, translation_value)
            + review_reasons(
                translation_value,
                source_value,
                approvals.inline_terms,
            )
        )
    )
    return Evaluation(
        source.category,
        source.context,
        "partial" if reasons else "translated",
        source.value,
        translation.value,
        reasons,
    )


def classify_heuristic_target(
    target: TextTarget, approvals: ApprovalPolicy
) -> Evaluation:
    value = normalize(target.value)
    if auto_approved_unchanged(value) or approvals.approves_unchanged(
        target.context, value
    ):
        status = "approved_unchanged"
        reasons: tuple[str, ...] = ()
    elif translated(value):
        reasons = review_reasons(value, approved_terms=approvals.inline_terms)
        status = "partial" if reasons else "translated"
    else:
        status = "untranslated"
        reasons = ()
    return Evaluation(
        target.category, target.context, status, None, target.value, reasons
    )


def logical_gui_evaluations(
    source_occurrences: Iterable[GUIOccurrence],
    translation_occurrences: Iterable[GUIOccurrence],
    approvals: ApprovalPolicy,
) -> tuple[list[Evaluation], list[str]]:
    translation_by_context = {
        occurrence.context: occurrence for occurrence in translation_occurrences
    }
    source_contexts: set[str] = set()
    groups: dict[tuple[str, str], list[GUIOccurrence]] = defaultdict(list)
    for occurrence in source_occurrences:
        source_contexts.add(occurrence.context)
        groups[(occurrence.prefab, normalize(occurrence.label))].append(occurrence)

    evaluations: list[Evaluation] = []
    errors: list[str] = []
    for (prefab, source_label), occurrences in sorted(groups.items()):
        digest = hashlib.sha256(
            f"{prefab}\0{source_label}".encode("utf-8")
        ).hexdigest()[:16]
        context = f"gui_labels#@logical={digest}/strFriendlyName"
        translations = [
            translation_by_context.get(occurrence.context)
            for occurrence in occurrences
        ]
        prefab_mismatches = [
            item
            for item in translations
            if item is not None and item.prefab != prefab
        ]
        values = {
            normalize(item.label) for item in translations if item is not None
        }
        missing_copies = sum(item is None for item in translations)
        if not values:
            evaluations.append(
                Evaluation(
                    "gui_labels", context, "missing", source_label, None
                )
            )
            continue
        incomplete_localization = missing_copies and values != {source_label}
        if len(values) > 1 or incomplete_localization or prefab_mismatches:
            localized_values = sorted(value for value in values if translated(value))
            if len(set(localized_values)) > 1:
                errors.append(
                    f"gui:{prefab}: inconsistent translations for {source_label!r}: "
                    f"{localized_values}"
                )
            if prefab_mismatches:
                actual_prefabs = sorted({item.prefab for item in prefab_mismatches})
                errors.append(
                    f"gui:{prefab}: prefab mismatch for {source_label!r}: "
                    f"{actual_prefabs}"
                )
            reasons = ["inconsistent_gui_copies"]
            if prefab_mismatches:
                reasons.append("gui_prefab_mismatch")
            evaluations.append(
                Evaluation(
                    "gui_labels",
                    context,
                    "partial",
                    source_label,
                    " | ".join(sorted(values)),
                    tuple(reasons),
                )
            )
            continue
        translation_value = next(iter(values))
        evaluations.append(
            classify_source_target(
                TextTarget("gui_labels", context, source_label),
                TextTarget("gui_labels", context, translation_value),
                approvals,
            )
        )

    extras = {
        (item.prefab, normalize(item.label))
        for item in translation_occurrences
        if item.context not in source_contexts
    }
    for prefab, label in sorted(extras):
        digest = hashlib.sha256(f"{prefab}\0{label}".encode("utf-8")).hexdigest()[:16]
        context = f"gui_labels#@extra={digest}/strFriendlyName"
        evaluations.append(
            Evaluation(
                "gui_labels",
                context,
                "extra_translation",
                None,
                label,
            )
        )
    return evaluations, errors


def source_word_count(value: str | None) -> int:
    if value is None:
        return 0
    return len(WORD_RE.findall(strip_formatting(value)))


def summarize(evaluations: Iterable[Evaluation]) -> dict[str, int | float]:
    items = list(evaluations)
    counts = Counter(item.status for item in items)
    eligible = [item for item in items if item.status in ELIGIBLE_STATUSES]
    completed = sum(item.status in COMPLETE_STATUSES for item in eligible)
    total = len(eligible)
    remaining = total - completed

    unique_states: dict[str, set[str]] = defaultdict(set)
    for item in eligible:
        unique_value = normalize(item.source or item.translation or "")
        unique_states[unique_value].add(item.status)
    unique_completed = sum(
        states <= COMPLETE_STATUSES for states in unique_states.values()
    )

    source_words_total = sum(source_word_count(item.source) for item in eligible)
    source_words_completed = sum(
        source_word_count(item.source)
        for item in eligible
        if item.status in COMPLETE_STATUSES
    )
    result: dict[str, int | float] = {
        "translated": counts["translated"],
        "approved_unchanged": counts["approved_unchanged"],
        "partial": counts["partial"],
        "untranslated": counts["untranslated"],
        "missing": counts["missing"],
        "extra_translation": counts["extra_translation"],
        "extra_ru": sum(
            item.status == "extra_translation"
            and item.translation is not None
            and translated(item.translation)
            for item in items
        ),
        "completed": completed,
        "total": total,
        "remaining": remaining,
        "percent": round(completed / total * 100, 2) if total else 0,
        "unique_total": len(unique_states),
        "unique_completed": unique_completed,
        "unique_remaining": len(unique_states) - unique_completed,
        "source_words_total": source_words_total,
        "source_words_completed": source_words_completed,
        "source_words_remaining": source_words_total - source_words_completed,
        "source_words_percent": round(
            source_words_completed / source_words_total * 100, 2
        )
        if source_words_total
        else 0,
    }
    return result


def build_examples(
    evaluations: Iterable[Evaluation], limit: int = 20
) -> dict[str, list[dict[str, Any]]]:
    examples: dict[str, list[dict[str, Any]]] = defaultdict(list)
    for item in evaluations:
        if item.status not in {
            "partial",
            "untranslated",
            "missing",
            "extra_translation",
        }:
            continue
        if len(examples[item.status]) >= limit:
            continue
        examples[item.status].append(
            {
                "category": item.category,
                "context": item.context,
                "source": item.source[:300] if item.source is not None else None,
                "translation": item.translation[:300]
                if item.translation is not None
                else None,
                "reasons": list(item.reasons),
            }
        )
    return dict(sorted(examples.items()))


def load_approval_policy(path: Path | None) -> ApprovalPolicy:
    if path is None:
        return ApprovalPolicy()
    if not path.is_file():
        raise FileNotFoundError(f"approval file not found: {path}")
    data = load_json(path)
    if not isinstance(data, dict):
        raise ValueError("approval file must contain one JSON object")
    values = data.get("values", [])
    contexts = data.get("contexts", {})
    inline_terms = data.get("inline_terms", [])
    if not isinstance(values, list) or not all(isinstance(item, str) for item in values):
        raise ValueError("approval values must be an array of strings")
    if not isinstance(contexts, dict) or not all(
        isinstance(key, str) and isinstance(value, str)
        for key, value in contexts.items()
    ):
        raise ValueError("approval contexts must map strings to strings")
    if not isinstance(inline_terms, list) or not all(
        isinstance(item, str) for item in inline_terms
    ):
        raise ValueError("approval inline_terms must be an array of strings")
    return ApprovalPolicy(
        frozenset(normalize(value) for value in values),
        dict(contexts),
        frozenset(normalize(value) for value in inline_terms),
    )


def build_report(
    root: Path,
    game_root: Path | None = None,
    approvals: ApprovalPolicy | None = None,
    validate_layout: bool = True,
) -> dict[str, Any]:
    root = root.resolve()
    if validate_layout:
        validate_catalog_layout(root)
    approvals = approvals or ApprovalPolicy()
    translation_targets, translation_gui, translation_errors = collect_catalog(root)
    translation_files = json_file_names(root)
    translation_gui_targets = heuristic_gui_targets(translation_gui)
    parse_errors = [f"translation:{error}" for error in translation_errors]

    evaluations: list[Evaluation] = []
    source_target_count = 0
    if game_root is not None:
        game_root = game_root.resolve()
        if validate_layout:
            validate_catalog_layout(game_root)
        source_targets, source_gui, source_errors = collect_catalog(game_root)
        source_files = json_file_names(game_root)
        parse_errors.extend(f"game:{error}" for error in source_errors)
        gui_evaluations, gui_errors = logical_gui_evaluations(
            source_gui, translation_gui, approvals
        )
        parse_errors.extend(gui_errors)
        source_target_count = len(source_targets) + sum(
            item.status in ELIGIBLE_STATUSES for item in gui_evaluations
        )
        source_target_files = {
            context.split("#", 1)[0] for context in source_targets
        } | {item.context.split("#", 1)[0] for item in source_gui}
        for context, source in sorted(source_targets.items()):
            evaluations.append(
                classify_source_target(
                    source, translation_targets.get(context), approvals
                )
            )
        for context, translation in sorted(translation_targets.items()):
            if context in source_targets:
                continue
            evaluations.append(
                Evaluation(
                    translation.category,
                    context,
                    "extra_translation",
                    None,
                    translation.value,
                )
            )
        evaluations.extend(gui_evaluations)
        mode = "source-aware"
    else:
        source_files = set()
        source_target_files = set()
        translation_targets.update(translation_gui_targets)
        evaluations.extend(
            classify_heuristic_target(target, approvals)
            for _, target in sorted(translation_targets.items())
        )
        mode = "heuristic"

    categories: dict[str, dict[str, int | float]] = {}
    category_names = sorted({item.category for item in evaluations})
    for category in category_names:
        categories[category] = summarize(
            item for item in evaluations if item.category == category
        )

    valid = not parse_errors
    used_approved_values = {
        normalize(item.source)
        for item in evaluations
        if item.status == "approved_unchanged"
        and item.source is not None
        and normalize(item.source) in approvals.values
    }
    report = {
        "mode": mode,
        "valid": valid,
        "root": str(root),
        "game_root": str(game_root) if game_root is not None else None,
        "catalog": {
            "translation_json_files": len(translation_files),
            "source_json_files": len(source_files) if game_root is not None else None,
            "missing_translation_json_files": len(source_files - translation_files)
            if game_root is not None
            else None,
            "missing_translation_target_files": len(
                source_target_files - translation_files
            )
            if game_root is not None
            else None,
            "translation_targets": len(translation_targets)
            + (len(translation_gui_targets) if game_root is not None else 0),
            "source_targets": source_target_count if game_root is not None else None,
        },
        "categories": categories,
        "overall": summarize(evaluations),
        "approvals": {
            "configured_unchanged_values": len(approvals.values),
            "used_unchanged_values": len(used_approved_values),
            "unused_unchanged_values": sorted(
                approvals.values - used_approved_values
            ),
            "configured_inline_terms": len(approvals.inline_terms),
        },
        "review_reason_counts": dict(
            sorted(
                Counter(
                    reason
                    for item in evaluations
                    if item.status == "partial"
                    for reason in item.reasons
                ).items()
            )
        ),
        "examples": build_examples(evaluations),
        "parse_errors": parse_errors,
    }
    if not valid:
        for summary in [report["overall"], *report["categories"].values()]:
            summary["percent"] = None
            summary["source_words_percent"] = None
    return report


# Compatibility helpers used by third-party scripts and older tests.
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
    targets = [
        TextTarget("legacy", f"legacy:{index}", value)
        for index, value in enumerate(values)
        if meaningful(value)
    ]
    return summarize(classify_heuristic_target(target, ApprovalPolicy()) for target in targets)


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


def update_readme(readme: Path, report: dict[str, Any]) -> None:
    if not report.get("valid"):
        raise ValueError("refusing to update progress badge from an invalid report")
    if report.get("mode") != "source-aware":
        raise ValueError("README badge requires a source-aware report")
    overall = report["overall"]
    percent = float(overall["percent"])
    color = (
        "green"
        if percent >= 75
        else "yellow"
        if percent >= 50
        else "orange"
        if percent >= 25
        else "red"
    )
    badge = (
        "![Progress](https://img.shields.io/badge/Прогресс-"
        f"{overall['completed']}%2F{overall['total']}"
        f"({overall['percent']}%25)-{color})"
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
    parser.add_argument(
        "--game-dir",
        type=Path,
        default=Path(os.environ["OSTRANAUTS_GAME_DATA"])
        if os.environ.get("OSTRANAUTS_GAME_DATA")
        else None,
        help="current English game data; enables precise source-aware coverage",
    )
    parser.add_argument(
        "--approved-keep",
        type=Path,
        default=Path("progress_approved_keep.json"),
        help="reviewed unchanged brands and language-neutral values",
    )
    parser.add_argument("--update-readme", action="store_true")
    parser.add_argument("--readme", type=Path, default=Path("README.MD"))
    args = parser.parse_args()

    try:
        approvals = load_approval_policy(args.approved_keep)
        report = build_report(args.root, args.game_dir, approvals)
        if args.update_readme:
            update_readme(args.readme, report)
    except Exception as exc:
        print(f"progress report failed: {exc}", file=sys.stderr)
        return 1

    if hasattr(sys.stdout, "reconfigure"):
        sys.stdout.reconfigure(encoding="utf-8")
    print(json.dumps(report, ensure_ascii=False, indent=2))
    return 0 if report["valid"] else 1


if __name__ == "__main__":
    raise SystemExit(main())
