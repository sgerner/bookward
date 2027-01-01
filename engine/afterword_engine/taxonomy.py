"""Centralized metadata taxonomy summary and atomic rename/merge operations."""

from __future__ import annotations

from collections.abc import Mapping
from datetime import UTC, datetime
import json
import re
import sqlite3
from typing import Any
import unicodedata

from .book_quotes import MAX_ENTITY_NOTE_LENGTH
from .database import (
    MAX_CONTRIBUTOR_CREDIT_LENGTH,
    MUTED_SERIES_SETTING_KEY,
    _normalize_muted_series_author_keys,
    _table_exists,
    connect,
    held_series_list,
    muted_series_list,
    normalize_contributor_credit,
    normalize_muted_author_entry,
    normalize_muted_series_entry,
    save_saved_filter_presets,
    saved_filter_presets_list,
    transaction,
    upsert_setting,
)
from .identity import (
    _folded_author_match_key,
    book_canonical_author_key,
    canonical_series_key,
    extract_series_info,
    format_series_name,
)
from .publisher_metadata import (
    MAX_IMPRINT_LENGTH,
    MAX_PUBLISHER_LENGTH,
    normalize_imprint,
    normalize_publisher,
    validate_imprint_input,
    validate_publisher_input,
)
from .shelf_acquisition import (
    MAX_ACQUISITION_SOURCE_LENGTH,
    normalize_acquisition_source,
    validate_acquisition_source_input,
)

MAX_SERIES_NAME_LENGTH = 120

TAXONOMY_FIELDS: tuple[str, ...] = (
    "publisher",
    "imprint",
    "series",
    "narrator",
    "translator",
    "acquisition_source",
)
_TAXONOMY_FIELD_SET = frozenset(TAXONOMY_FIELDS)

TAXONOMY_MAX_LENGTHS: dict[str, int] = {
    "publisher": MAX_PUBLISHER_LENGTH,
    "imprint": MAX_IMPRINT_LENGTH,
    "series": MAX_SERIES_NAME_LENGTH,
    "narrator": MAX_CONTRIBUTOR_CREDIT_LENGTH,
    "translator": MAX_CONTRIBUTOR_CREDIT_LENGTH,
    "acquisition_source": MAX_ACQUISITION_SOURCE_LENGTH,
}

_CONTROL_CHAR_RE = re.compile(r"[\x00-\x08\x0b\x0c\x0e-\x1f\x7f]")
_SERIES_PREFIX_RE = re.compile(r"^series\s*:\s*", re.IGNORECASE)
_WHITESPACE_RE = re.compile(r"\s+")


def validate_taxonomy_field(value: object) -> str:
    """Validate and return a supported metadata taxonomy category."""
    if not isinstance(value, str):
        raise ValueError(
            "field must be one of: publisher, imprint, series, narrator, translator, acquisition_source."
        )
    cleaned = value.strip().lower()
    if cleaned not in _TAXONOMY_FIELD_SET:
        raise ValueError(
            "field must be one of: publisher, imprint, series, narrator, translator, acquisition_source."
        )
    return cleaned


def _clean_single_line(value: str) -> str:
    stripped = _CONTROL_CHAR_RE.sub("", value)
    return _WHITESPACE_RE.sub(" ", stripped).strip()


def _normalize_stored_series_name(value: object) -> str | None:
    if value is None or isinstance(value, bool) or not isinstance(value, str):
        return None
    cleaned = _clean_single_line(_SERIES_PREFIX_RE.sub("", value))
    if not cleaned:
        return None
    if len(cleaned) > MAX_SERIES_NAME_LENGTH:
        cleaned = cleaned[:MAX_SERIES_NAME_LENGTH].rstrip()
    return cleaned or None


def normalize_taxonomy_stored_value(field: str, value: object) -> str | None:
    """Leniently normalize an already-stored metadata value for aggregation."""
    if field == "publisher":
        return normalize_publisher(value)
    if field == "imprint":
        return normalize_imprint(value)
    if field == "acquisition_source":
        return normalize_acquisition_source(value)
    if field in ("narrator", "translator"):
        return normalize_contributor_credit(value)
    if field == "series":
        return _normalize_stored_series_name(value)
    raise ValueError(f"Unsupported taxonomy field: {field}")


def validate_taxonomy_value_input(
    field: str,
    value: object,
    *,
    empty_message: str,
) -> str:
    """Strictly validate a taxonomy source or replacement value using category rules."""
    resolved_field = validate_taxonomy_field(field)
    if value is None or isinstance(value, bool) or not isinstance(value, str):
        raise ValueError(empty_message)

    if resolved_field == "publisher":
        parsed = validate_publisher_input(value)
        if not parsed:
            raise ValueError(empty_message)
        return parsed

    if resolved_field == "imprint":
        parsed = validate_imprint_input(value)
        if not parsed:
            raise ValueError(empty_message)
        return parsed

    if resolved_field == "acquisition_source":
        parsed = validate_acquisition_source_input(value)
        if not parsed:
            raise ValueError(empty_message)
        return parsed

    if resolved_field in ("narrator", "translator"):
        cleaned = _clean_single_line(value)
        if not cleaned:
            raise ValueError(empty_message)
        if len(cleaned) > MAX_CONTRIBUTOR_CREDIT_LENGTH:
            raise ValueError(
                f"{resolved_field} must be {MAX_CONTRIBUTOR_CREDIT_LENGTH} characters or fewer."
            )
        return cleaned

    # series
    cleaned = _clean_single_line(_SERIES_PREFIX_RE.sub("", value))
    if not cleaned:
        raise ValueError(empty_message)
    if len(cleaned) > MAX_SERIES_NAME_LENGTH:
        raise ValueError(
            f"series must be {MAX_SERIES_NAME_LENGTH} characters or fewer."
        )
    if not canonical_series_key(cleaned):
        raise ValueError("Series name must include a valid series title.")
    return cleaned


def _parse_series_tag(raw_tag: str) -> tuple[str, str | None] | None:
    """Extract (series_name, optional_volume) from a `series:` subject tag."""
    if not _SERIES_PREFIX_RE.match(raw_tag):
        return None
    tag_body = _SERIES_PREFIX_RE.sub("", raw_tag).strip(" \t\r\n,;|_/-")
    tag_body = _WHITESPACE_RE.sub(" ", tag_body.replace("_", " ")).strip()
    if not tag_body:
        return None
    tag_info = extract_series_info(tag_body, ranges=True)
    if tag_info.volume and (tag_info.series_name or tag_info.base_title):
        name = format_series_name(tag_info.series_name or tag_info.base_title)
        if name:
            return name, tag_info.volume
    formatted = format_series_name(tag_body)
    if formatted:
        return formatted, None
    return None


def _parse_json_string_list(raw: object) -> list[str]:
    if isinstance(raw, list):
        return [str(item) for item in raw if isinstance(item, str)]
    if isinstance(raw, str) and raw.strip():
        try:
            loaded = json.loads(raw)
        except (TypeError, json.JSONDecodeError):
            return []
        if isinstance(loaded, list):
            return [str(item) for item in loaded if isinstance(item, str)]
    return []


def _resolve_entity_key_for_field(field: str, value: str) -> str:
    if field == "series":
        return canonical_series_key(value) or ""
    normalized = normalize_muted_author_entry(value)
    if normalized and normalized.get("key"):
        return str(normalized["key"])
    canon_raw = book_canonical_author_key(value)
    return _folded_author_match_key(canon_raw) or canon_raw


def _merge_entity_note_text(target_note: str, source_note: str) -> str:
    """Preserve target note text and append non-empty distinct source note text.

    Raises ValueError if the merged note would exceed MAX_ENTITY_NOTE_LENGTH so
    the caller rolls back the rename instead of silently truncating text.
    """
    clean_target = target_note.strip()
    clean_source = source_note.strip()
    if not clean_source:
        return clean_target
    if not clean_target:
        if len(clean_source) > MAX_ENTITY_NOTE_LENGTH:
            raise ValueError(
                f"Cannot merge notes because the note exceeds the "
                f"{MAX_ENTITY_NOTE_LENGTH}-character limit ({len(clean_source)} characters). "
                "Shorten the note before merging."
            )
        return clean_source
    if clean_source == clean_target or clean_source in clean_target:
        return clean_target
    combined = f"{clean_target}\n\n{clean_source}"
    if len(combined) > MAX_ENTITY_NOTE_LENGTH:
        raise ValueError(
            f"Cannot merge notes because the combined note would exceed the "
            f"{MAX_ENTITY_NOTE_LENGTH}-character limit ({len(combined)} characters). "
            "Shorten one of the notes before merging."
        )
    return combined


def _summarize_in_connection(
    con: sqlite3.Connection,
    field: str,
) -> list[dict[str, object]]:
    stats: dict[str, dict[str, Any]] = {}

    def _ensure_entry(raw_display: str) -> dict[str, Any]:
        key = raw_display.casefold()
        entry = stats.get(key)
        if entry is None:
            entry = {
                "read_count": 0,
                "shortlist_count": 0,
                "candidate_count": 0,
                "copy_count": 0,
                "completion_count": 0,
                "entity_note_count": 0,
                "held_series_count": 0,
                "muted_series_count": 0,
                "preset_count": 0,
                "variants": {},
            }
            stats[key] = entry
        variants: dict[str, int] = entry["variants"]
        variants[raw_display] = variants.get(raw_display, 0) + 1
        return entry

    if field in ("publisher", "imprint", "narrator", "translator", "acquisition_source"):
        col = field
        read_rows = con.execute(
            f"SELECT {col} FROM reads WHERE {col} IS NOT NULL AND TRIM({col}) != ''"
        ).fetchall()
        for row in read_rows:
            val = normalize_taxonomy_stored_value(
                field, row[col] if isinstance(row, Mapping) else row[0]
            )
            if val:
                _ensure_entry(val)["read_count"] += 1

        cand_rows = con.execute(
            f"SELECT status, {col} FROM candidates WHERE {col} IS NOT NULL AND TRIM({col}) != ''"
        ).fetchall()
        for row in cand_rows:
            status = str((row["status"] if isinstance(row, Mapping) else row[0]) or "")
            raw_val = row[col] if isinstance(row, Mapping) else row[1]
            val = normalize_taxonomy_stored_value(field, raw_val)
            if val:
                entry = _ensure_entry(val)
                entry["candidate_count"] += 1
                if status in ("saved", "imported"):
                    entry["shortlist_count"] += 1

    if field == "acquisition_source":
        if _table_exists(con, "book_copies"):
            copy_rows = con.execute(
                "SELECT acquisition_source FROM book_copies "
                "WHERE acquisition_source IS NOT NULL AND TRIM(acquisition_source) != ''"
            ).fetchall()
            for row in copy_rows:
                raw_val = (
                    row["acquisition_source"] if isinstance(row, Mapping) else row[0]
                )
                val = normalize_taxonomy_stored_value(field, raw_val)
                if val:
                    _ensure_entry(val)["copy_count"] += 1

        for preset in saved_filter_presets_list(connection=con):
            filters = preset.get("filters")
            if not isinstance(filters, Mapping):
                continue
            val = normalize_taxonomy_stored_value(
                field, filters.get("acquisition_source")
            )
            if val:
                _ensure_entry(val)["preset_count"] += 1

    if field == "narrator" and _table_exists(con, "read_completions"):
        comp_rows = con.execute(
            "SELECT narrator FROM read_completions "
            "WHERE narrator IS NOT NULL AND TRIM(narrator) != ''"
        ).fetchall()
        for row in comp_rows:
            raw_val = row["narrator"] if isinstance(row, Mapping) else row[0]
            val = normalize_taxonomy_stored_value(field, raw_val)
            if val:
                _ensure_entry(val)["completion_count"] += 1

    if field == "series":
        cand_rows = con.execute(
            "SELECT status, genres FROM candidates "
            "WHERE genres IS NOT NULL AND genres != '' AND genres != '[]'"
        ).fetchall()
        for row in cand_rows:
            status = str((row["status"] if isinstance(row, Mapping) else row[0]) or "")
            raw_genres = row["genres"] if isinstance(row, Mapping) else row[1]
            seen_in_row: set[str] = set()
            for tag in _parse_json_string_list(raw_genres):
                parsed = _parse_series_tag(tag)
                if parsed is None:
                    continue
                series_name, _volume = parsed
                cleaned = normalize_taxonomy_stored_value("series", series_name)
                if not cleaned:
                    continue
                series_fold = cleaned.casefold()
                if series_fold in seen_in_row:
                    continue
                seen_in_row.add(series_fold)
                entry = _ensure_entry(cleaned)
                entry["candidate_count"] += 1
                if status in ("saved", "imported"):
                    entry["shortlist_count"] += 1

        if _table_exists(con, "held_series"):
            for held in held_series_list(connection=con):
                val = normalize_taxonomy_stored_value(
                    "series", held.get("name") or held.get("key")
                )
                if val:
                    _ensure_entry(val)["held_series_count"] += 1

        for muted in muted_series_list(connection=con):
            val = normalize_taxonomy_stored_value(
                "series", muted.get("name") or muted.get("key")
            )
            if val:
                _ensure_entry(val)["muted_series_count"] += 1

        for preset in saved_filter_presets_list(connection=con):
            filters = preset.get("filters")
            if not isinstance(filters, Mapping):
                continue
            val = normalize_taxonomy_stored_value("series", filters.get("series_key"))
            if val:
                _ensure_entry(val)["preset_count"] += 1

    if field in ("series", "narrator", "translator") and _table_exists(
        con, "entity_notes"
    ):
        note_rows = con.execute(
            "SELECT entity_key, display_name FROM entity_notes WHERE entity_type = ?",
            (field,),
        ).fetchall()
        for row in note_rows:
            display = str(
                (row["display_name"] if isinstance(row, Mapping) else row[1]) or ""
            ).strip()
            key_fallback = str(
                (row["entity_key"] if isinstance(row, Mapping) else row[0]) or ""
            ).strip()
            val = normalize_taxonomy_stored_value(field, display or key_fallback)
            if val:
                _ensure_entry(val)["entity_note_count"] += 1

    results: list[dict[str, object]] = []
    for entry in stats.values():
        variants = entry["variants"]
        canonical = min(variants.items(), key=lambda pair: (-pair[1], pair[0]))[0]
        read_count = int(entry["read_count"])
        shortlist_count = int(entry["shortlist_count"])
        candidate_count = int(entry["candidate_count"])
        copy_count = int(entry["copy_count"])
        completion_count = int(entry["completion_count"])
        entity_note_count = int(entry["entity_note_count"])
        held_series_count = int(entry["held_series_count"])
        muted_series_count = int(entry["muted_series_count"])
        preset_count = int(entry["preset_count"])
        book_count = read_count + candidate_count
        total_count = (
            read_count
            + candidate_count
            + copy_count
            + completion_count
            + entity_note_count
            + held_series_count
            + muted_series_count
            + preset_count
        )
        results.append(
            {
                "value": canonical,
                "read_count": read_count,
                "shortlist_count": shortlist_count,
                "candidate_count": candidate_count,
                "copy_count": copy_count,
                "completion_count": completion_count,
                "entity_note_count": entity_note_count,
                "held_series_count": held_series_count,
                "muted_series_count": muted_series_count,
                "preset_count": preset_count,
                "book_count": book_count,
                "total_count": total_count,
            }
        )

    results.sort(
        key=lambda item: (
            -int(str(item["book_count"])),
            -int(str(item["total_count"])),
            str(item["value"]).casefold(),
        )
    )
    return results


def summarize_metadata_taxonomy(
    field: str,
    *,
    connection: sqlite3.Connection | None = None,
) -> dict[str, object]:
    """Return unique values and usage counts for the chosen metadata taxonomy category."""
    resolved_field = validate_taxonomy_field(field)
    if connection is not None:
        values = _summarize_in_connection(connection, resolved_field)
    else:
        with connect() as con:
            values = _summarize_in_connection(con, resolved_field)
    return {
        "field": resolved_field,
        "max_length": TAXONOMY_MAX_LENGTHS[resolved_field],
        "values": values,
    }


def _rename_entity_notes_in_connection(
    con: sqlite3.Connection,
    entity_type: str,
    from_value: str,
    to_value: str,
) -> int:
    if not _table_exists(con, "entity_notes"):
        return 0
    from_fold = from_value.casefold()
    from_key = _resolve_entity_key_for_field(entity_type, from_value)
    to_key = _resolve_entity_key_for_field(entity_type, to_value)
    if not to_key:
        return 0

    rows = con.execute(
        "SELECT id, entity_key, display_name, note FROM entity_notes WHERE entity_type = ?",
        (entity_type,),
    ).fetchall()

    now_ts = datetime.now(UTC).strftime("%Y-%m-%d %H:%M:%S.%f")
    matching_sources: list[dict[str, Any]] = []
    target_row: dict[str, Any] | None = None

    for row in rows:
        item = {
            "id": int(row["id"]),
            "entity_key": str(row["entity_key"] or ""),
            "display_name": str(row["display_name"] or ""),
            "note": str(row["note"] or ""),
        }
        if item["entity_key"] == to_key:
            target_row = item
        display_norm = normalize_taxonomy_stored_value(
            entity_type, item["display_name"] or item["entity_key"]
        )
        display_matches = bool(display_norm and display_norm.casefold() == from_fold)
        key_matches = bool(from_key and item["entity_key"] == from_key)
        if from_key == to_key:
            if key_matches or display_matches:
                matching_sources.append(item)
        else:
            if key_matches or display_matches:
                matching_sources.append(item)

    if not matching_sources:
        return 0

    updated = 0
    if from_key == to_key:
        for src in matching_sources:
            if src["display_name"] != to_value:
                con.execute(
                    "UPDATE entity_notes SET display_name = ?, updated_at = ? WHERE id = ?",
                    (to_value, now_ts, src["id"]),
                )
                updated += 1
        return updated

    for src in matching_sources:
        if target_row is not None and src["id"] == target_row["id"]:
            if target_row["display_name"] != to_value:
                con.execute(
                    "UPDATE entity_notes SET display_name = ?, updated_at = ? WHERE id = ?",
                    (to_value, now_ts, target_row["id"]),
                )
                target_row["display_name"] = to_value
                updated += 1
            continue

        if target_row is not None:
            merged_note = _merge_entity_note_text(target_row["note"], src["note"])
            next_display = to_value or target_row["display_name"]
            con.execute(
                "UPDATE entity_notes SET display_name = ?, note = ?, updated_at = ? WHERE id = ?",
                (next_display, merged_note, now_ts, target_row["id"]),
            )
            con.execute("DELETE FROM entity_notes WHERE id = ?", (src["id"],))
            target_row["note"] = merged_note
            target_row["display_name"] = next_display
            updated += 1
        else:
            con.execute(
                "UPDATE entity_notes SET entity_key = ?, display_name = ?, updated_at = ? WHERE id = ?",
                (to_key, to_value, now_ts, src["id"]),
            )
            target_row = {
                "id": src["id"],
                "entity_key": to_key,
                "display_name": to_value,
                "note": src["note"],
            }
            updated += 1

    return updated


def _rename_held_series_in_connection(
    con: sqlite3.Connection,
    from_value: str,
    to_value: str,
) -> int:
    if not _table_exists(con, "held_series"):
        return 0
    from_fold = from_value.casefold()
    from_key = canonical_series_key(from_value)
    to_key = canonical_series_key(to_value)
    if not to_key:
        return 0

    rows = con.execute(
        "SELECT series_key, display_name, author_keys FROM held_series"
    ).fetchall()

    def _parse_authors(raw: object) -> set[str]:
        if not isinstance(raw, str) or not raw.strip():
            return set()
        try:
            loaded = json.loads(raw)
        except (TypeError, json.JSONDecodeError):
            return set()
        if not isinstance(loaded, list):
            return set()
        return set(
            _normalize_muted_series_author_keys(
                author_keys=[str(v) for v in loaded if isinstance(v, str)]
            )
        )

    matching_sources: list[dict[str, Any]] = []
    target_row: dict[str, Any] | None = None
    for row in rows:
        item = {
            "series_key": str(row["series_key"] or ""),
            "display_name": str(row["display_name"] or ""),
            "author_keys": _parse_authors(row["author_keys"]),
        }
        if item["series_key"] == to_key:
            target_row = item
        display_norm = normalize_taxonomy_stored_value(
            "series", item["display_name"] or item["series_key"]
        )
        if (from_key and item["series_key"] == from_key) or (
            display_norm and display_norm.casefold() == from_fold
        ):
            matching_sources.append(item)

    if not matching_sources:
        return 0

    updated = 0
    if from_key == to_key:
        for src in matching_sources:
            if src["display_name"] != to_value:
                con.execute(
                    "UPDATE held_series SET display_name = ? WHERE series_key = ?",
                    (to_value, src["series_key"]),
                )
                updated += 1
        return updated

    for src in matching_sources:
        if target_row is not None and src["series_key"] == target_row["series_key"]:
            if target_row["display_name"] != to_value:
                con.execute(
                    "UPDATE held_series SET display_name = ? WHERE series_key = ?",
                    (to_value, target_row["series_key"]),
                )
                target_row["display_name"] = to_value
                updated += 1
            continue

        if target_row is not None:
            merged_authors = sorted(target_row["author_keys"] | src["author_keys"])
            con.execute(
                "UPDATE held_series SET display_name = ?, author_keys = ? WHERE series_key = ?",
                (
                    to_value or target_row["display_name"],
                    json.dumps(merged_authors, separators=(",", ":")),
                    target_row["series_key"],
                ),
            )
            con.execute(
                "DELETE FROM held_series WHERE series_key = ?",
                (src["series_key"],),
            )
            target_row["author_keys"] = set(merged_authors)
            target_row["display_name"] = to_value or target_row["display_name"]
            updated += 1
        else:
            con.execute(
                "UPDATE held_series SET series_key = ?, display_name = ? WHERE series_key = ?",
                (to_key, to_value, src["series_key"]),
            )
            target_row = {
                "series_key": to_key,
                "display_name": to_value,
                "author_keys": set(src["author_keys"]),
            }
            updated += 1

    return updated


_DEFAULT_MUTE_RULE_MODE = "hide"
_MAX_MUTE_RULE_LABEL_TEXT_LENGTH = 80
_KNOWN_MUTE_SERIES_KEYS = frozenset(
    {"key", "name", "author", "author_keys", "mode", "label_text"}
)


def _mute_rule_mode(entry: Mapping[str, Any]) -> str:
    cleaned = str(entry.get("mode") or "").strip().casefold()
    return cleaned or _DEFAULT_MUTE_RULE_MODE


def _normalize_mute_rule_label_text(raw: object) -> str:
    if raw is None:
        return ""
    cleaned = " ".join(unicodedata.normalize("NFKC", str(raw)).split()).strip()
    if len(cleaned) > _MAX_MUTE_RULE_LABEL_TEXT_LENGTH:
        cleaned = cleaned[:_MAX_MUTE_RULE_LABEL_TEXT_LENGTH].strip()
    return cleaned


def _load_muted_series_entries(con: sqlite3.Connection) -> list[dict[str, Any]]:
    """Load muted_series entries from settings while preserving mute rule metadata."""
    try:
        found = con.execute(
            "SELECT value FROM settings WHERE key = ?",
            (MUTED_SERIES_SETTING_KEY,),
        ).fetchone()
    except sqlite3.OperationalError:
        return []
    if not found:
        return []
    raw = found["value"] if isinstance(found, Mapping) else found[0]
    if not raw:
        return []
    try:
        parsed = json.loads(raw) if isinstance(raw, str) else raw
    except (TypeError, json.JSONDecodeError):
        return []
    if not isinstance(parsed, list):
        return []

    result: list[dict[str, Any]] = []
    by_key: dict[str, dict[str, Any]] = {}
    for item in parsed:
        if isinstance(item, Mapping):
            entry = normalize_muted_series_entry(
                item.get("name"),
                item.get("key"),
                author=item.get("author"),
                author_keys=item.get("author_keys"),
            )
            if not entry:
                continue
            mode = _mute_rule_mode(item)
            if mode != _DEFAULT_MUTE_RULE_MODE:
                entry["mode"] = mode
            label_text = _normalize_mute_rule_label_text(item.get("label_text"))
            if label_text:
                entry["label_text"] = label_text
            for extra_key, extra_val in item.items():
                if (
                    isinstance(extra_key, str)
                    and extra_key not in _KNOWN_MUTE_SERIES_KEYS
                    and extra_val is not None
                ):
                    entry[extra_key] = extra_val
        elif isinstance(item, str):
            entry = normalize_muted_series_entry(item)
            if not entry:
                continue
        else:
            continue

        existing = by_key.get(entry["key"])
        if existing is not None:
            merged_authors = sorted(
                set(existing.get("author_keys") or ())
                | set(entry.get("author_keys") or ())
            )
            if merged_authors:
                existing["author_keys"] = merged_authors
            continue
        by_key[entry["key"]] = entry
        result.append(entry)
    return result


def _merge_muted_series_entry(
    target_entry: dict[str, Any],
    source_entry: Mapping[str, Any],
    to_value: str,
) -> None:
    """Merge a compatible source muted_series entry into target_entry or raise ValueError."""
    source_name = str(source_entry.get("name") or source_entry.get("key") or "")
    target_name = str(target_entry.get("name") or target_entry.get("key") or to_value)

    source_mode = _mute_rule_mode(source_entry)
    target_mode = _mute_rule_mode(target_entry)
    if source_mode != target_mode:
        raise ValueError(
            f"Cannot merge series rules for '{source_name}' ({source_mode}) and "
            f"'{target_name}' ({target_mode}) because they have incompatible mute rule modes. "
            "Update or remove one of the series rules in Settings before merging."
        )

    source_label = _normalize_mute_rule_label_text(source_entry.get("label_text"))
    target_label = _normalize_mute_rule_label_text(target_entry.get("label_text"))
    if source_label != target_label:
        raise ValueError(
            f"Cannot merge series rules for '{source_name}' and '{target_name}' "
            "because they have different custom label text. "
            "Align or clear one of the series rule labels in Settings before merging."
        )

    extra_keys = (
        set(source_entry.keys()) | set(target_entry.keys())
    ) - _KNOWN_MUTE_SERIES_KEYS
    for extra_key in sorted(extra_keys):
        src_val = source_entry.get(extra_key)
        dst_val = target_entry.get(extra_key)
        if src_val is not None and dst_val is not None and src_val != dst_val:
            raise ValueError(
                f"Cannot merge series rules for '{source_name}' and '{target_name}' "
                f"because they have conflicting '{extra_key}' metadata. "
                "Update or remove one of the series rules in Settings before merging."
            )
        if dst_val is None and src_val is not None:
            target_entry[extra_key] = src_val

    src_authors = _normalize_muted_series_author_keys(
        author_keys=source_entry.get("author_keys")
    )
    dst_authors = _normalize_muted_series_author_keys(
        author_keys=target_entry.get("author_keys")
    )
    merged_authors = sorted(set(dst_authors) | set(src_authors))
    target_entry["name"] = to_value or str(
        target_entry.get("name") or target_entry.get("key") or ""
    )
    if merged_authors:
        target_entry["author_keys"] = merged_authors
    else:
        target_entry.pop("author_keys", None)
    if target_mode != _DEFAULT_MUTE_RULE_MODE:
        target_entry["mode"] = target_mode
    else:
        target_entry.pop("mode", None)
    if target_label:
        target_entry["label_text"] = target_label
    else:
        target_entry.pop("label_text", None)


def _rename_muted_series_in_connection(
    con: sqlite3.Connection,
    from_value: str,
    to_value: str,
) -> tuple[int, list[dict[str, Any]]]:
    current = _load_muted_series_entries(con)
    if not current:
        return 0, current
    from_fold = from_value.casefold()
    from_key = canonical_series_key(from_value)
    to_key = canonical_series_key(to_value)
    if not to_key:
        return 0, current

    def _matches_source(entry: Mapping[str, Any]) -> bool:
        entry_key = str(entry.get("key") or "")
        display_norm = normalize_taxonomy_stored_value(
            "series", entry.get("name") or entry_key
        )
        return bool(
            (from_key and entry_key == from_key)
            or (display_norm and display_norm.casefold() == from_fold)
        )

    updated = 0
    if from_key == to_key:
        next_muted: list[dict[str, Any]] = []
        for entry in current:
            copied = dict(entry)
            if _matches_source(copied) and copied.get("name") != to_value:
                copied["name"] = to_value
                updated += 1
            next_muted.append(copied)
        if updated > 0:
            upsert_setting(
                MUTED_SERIES_SETTING_KEY,
                json.dumps(next_muted, separators=(",", ":")),
                connection=con,
            )
            return updated, next_muted
        return 0, current

    existing_target: dict[str, Any] | None = None
    for entry in current:
        if str(entry.get("key") or "") == to_key:
            existing_target = dict(entry)
            break

    next_muted = []
    target_entry: dict[str, Any] | None = existing_target
    for entry in current:
        entry_key = str(entry.get("key") or "")
        if existing_target is not None and entry_key == to_key:
            next_muted.append(target_entry if target_entry is not None else dict(entry))
            continue

        if not _matches_source(entry):
            next_muted.append(dict(entry))
            continue

        src_authors = _normalize_muted_series_author_keys(
            author_keys=entry.get("author_keys")
        )
        if target_entry is not None:
            _merge_muted_series_entry(target_entry, entry, to_value)
            updated += 1
        else:
            renamed = dict(entry)
            renamed["key"] = to_key
            renamed["name"] = to_value
            if src_authors:
                renamed["author_keys"] = src_authors
            else:
                renamed.pop("author_keys", None)
            target_entry = renamed
            next_muted.append(renamed)
            updated += 1

    if updated > 0:
        upsert_setting(
            MUTED_SERIES_SETTING_KEY,
            json.dumps(next_muted, separators=(",", ":")),
            connection=con,
        )
        return updated, next_muted
    return 0, current


def _rewrite_candidate_series_genres(
    raw_genres: object,
    from_value: str,
    to_value: str,
) -> tuple[list[str], bool]:
    from_fold = from_value.casefold()
    genres = _parse_json_string_list(raw_genres)
    if not genres:
        return genres, False

    next_genres: list[str] = []
    seen_lower: set[str] = set()
    changed = False

    for entry in genres:
        parsed = _parse_series_tag(entry)
        replacement = entry
        if parsed is not None:
            series_name, volume = parsed
            normalized = normalize_taxonomy_stored_value("series", series_name)
            if normalized and normalized.casefold() == from_fold:
                replacement = (
                    f"series:{to_value} #{volume}" if volume else f"series:{to_value}"
                )
                if replacement != entry:
                    changed = True
        dedupe_key = replacement.strip().casefold()
        if dedupe_key in seen_lower:
            changed = True
            continue
        seen_lower.add(dedupe_key)
        next_genres.append(replacement)

    return next_genres, changed


def rename_metadata_taxonomy(
    field: str,
    from_value: str,
    to_value: str,
    *,
    connection: sqlite3.Connection | None = None,
) -> dict[str, object]:
    """Atomically rename or merge a metadata value across all relevant tables."""
    resolved_field = validate_taxonomy_field(field)
    cleaned_from = validate_taxonomy_value_input(
        resolved_field,
        from_value,
        empty_message="Source value is required.",
    )
    cleaned_to = validate_taxonomy_value_input(
        resolved_field,
        to_value,
        empty_message="New value is required.",
    )
    if cleaned_from == cleaned_to:
        raise ValueError("New value must be different from the current value.")

    from_fold = cleaned_from.casefold()
    to_fold = cleaned_to.casefold()

    def _apply(con: sqlite3.Connection) -> dict[str, object]:
        existing_keys = {
            str(entry["value"]).casefold()
            for entry in _summarize_in_connection(con, resolved_field)
        }
        merged = from_fold != to_fold and to_fold in existing_keys

        updated_reads = 0
        updated_candidates = 0
        updated_shortlist = 0
        updated_copies = 0
        updated_completions = 0
        updated_entity_notes = 0
        updated_held_series = 0
        updated_muted_series = 0
        updated_presets = 0
        saved_presets: list[dict[str, Any]] | None = None
        current_held_series: list[dict[str, Any]] | None = None
        current_muted_series: list[dict[str, Any]] | None = None

        if resolved_field in (
            "publisher",
            "imprint",
            "narrator",
            "translator",
            "acquisition_source",
        ):
            col = resolved_field
            read_rows = con.execute(
                f"SELECT id, {col} FROM reads WHERE {col} IS NOT NULL AND TRIM({col}) != ''"
            ).fetchall()
            read_updates: list[tuple[str, int]] = []
            for row in read_rows:
                raw_val = row[col]
                normalized = normalize_taxonomy_stored_value(resolved_field, raw_val)
                if normalized and normalized.casefold() == from_fold and raw_val != cleaned_to:
                    read_updates.append((cleaned_to, int(row["id"])))
            if read_updates:
                con.executemany(
                    f"UPDATE reads SET {col} = ? WHERE id = ?",
                    read_updates,
                )
                updated_reads = len(read_updates)

            cand_rows = con.execute(
                f"SELECT id, status, {col} FROM candidates WHERE {col} IS NOT NULL AND TRIM({col}) != ''"
            ).fetchall()
            cand_updates: list[tuple[str, int]] = []
            for row in cand_rows:
                raw_val = row[col]
                normalized = normalize_taxonomy_stored_value(resolved_field, raw_val)
                if normalized and normalized.casefold() == from_fold and raw_val != cleaned_to:
                    cand_updates.append((cleaned_to, int(row["id"])))
                    if str(row["status"] or "") in ("saved", "imported"):
                        updated_shortlist += 1
            if cand_updates:
                con.executemany(
                    f"UPDATE candidates SET {col} = ?, updated_at = CURRENT_TIMESTAMP WHERE id = ?",
                    cand_updates,
                )
                updated_candidates = len(cand_updates)

        if resolved_field == "acquisition_source":
            if _table_exists(con, "book_copies"):
                copy_rows = con.execute(
                    "SELECT id, acquisition_source FROM book_copies "
                    "WHERE acquisition_source IS NOT NULL AND TRIM(acquisition_source) != ''"
                ).fetchall()
                copy_updates: list[tuple[str, int]] = []
                for row in copy_rows:
                    raw_val = row["acquisition_source"]
                    normalized = normalize_taxonomy_stored_value(
                        resolved_field, raw_val
                    )
                    if (
                        normalized
                        and normalized.casefold() == from_fold
                        and raw_val != cleaned_to
                    ):
                        copy_updates.append((cleaned_to, int(row["id"])))
                if copy_updates:
                    con.executemany(
                        "UPDATE book_copies SET acquisition_source = ?, updated_at = CURRENT_TIMESTAMP WHERE id = ?",
                        copy_updates,
                    )
                    updated_copies = len(copy_updates)

            presets = saved_filter_presets_list(connection=con)
            for preset in presets:
                filters = preset.get("filters")
                if not isinstance(filters, dict):
                    continue
                raw_val = filters.get("acquisition_source")
                normalized = normalize_taxonomy_stored_value(resolved_field, raw_val)
                if (
                    normalized
                    and normalized.casefold() == from_fold
                    and raw_val != cleaned_to
                ):
                    filters["acquisition_source"] = cleaned_to
                    updated_presets += 1
            if updated_presets > 0:
                presets = save_saved_filter_presets(presets, connection=con)
            saved_presets = presets

        if resolved_field == "narrator" and _table_exists(con, "read_completions"):
            comp_rows = con.execute(
                "SELECT id, narrator FROM read_completions "
                "WHERE narrator IS NOT NULL AND TRIM(narrator) != ''"
            ).fetchall()
            comp_updates: list[tuple[str, int]] = []
            for row in comp_rows:
                raw_val = row["narrator"]
                normalized = normalize_taxonomy_stored_value(resolved_field, raw_val)
                if (
                    normalized
                    and normalized.casefold() == from_fold
                    and raw_val != cleaned_to
                ):
                    comp_updates.append((cleaned_to, int(row["id"])))
            if comp_updates:
                con.executemany(
                    "UPDATE read_completions SET narrator = ? WHERE id = ?",
                    comp_updates,
                )
                updated_completions = len(comp_updates)

        if resolved_field == "series":
            cand_rows = con.execute(
                "SELECT id, status, genres FROM candidates "
                "WHERE genres IS NOT NULL AND genres != '' AND genres != '[]'"
            ).fetchall()
            for row in cand_rows:
                next_genres, changed = _rewrite_candidate_series_genres(
                    row["genres"], cleaned_from, cleaned_to
                )
                if changed:
                    con.execute(
                        "UPDATE candidates SET genres = ?, updated_at = CURRENT_TIMESTAMP WHERE id = ?",
                        (json.dumps(next_genres, ensure_ascii=False), int(row["id"])),
                    )
                    updated_candidates += 1
                    if str(row["status"] or "") in ("saved", "imported"):
                        updated_shortlist += 1

            updated_held_series = _rename_held_series_in_connection(
                con, cleaned_from, cleaned_to
            )
            current_held_series = held_series_list(connection=con)

            updated_muted_series, current_muted_series = (
                _rename_muted_series_in_connection(con, cleaned_from, cleaned_to)
            )

            from_series_key = canonical_series_key(cleaned_from)
            to_series_key = canonical_series_key(cleaned_to)
            presets = saved_filter_presets_list(connection=con)
            if to_series_key:
                for preset in presets:
                    filters = preset.get("filters")
                    if not isinstance(filters, dict):
                        continue
                    raw_series_key = filters.get("series_key")
                    if not isinstance(raw_series_key, str) or not raw_series_key.strip():
                        continue
                    preset_series_key = canonical_series_key(raw_series_key)
                    raw_norm = normalize_taxonomy_stored_value("series", raw_series_key)
                    if (
                        (from_series_key and preset_series_key == from_series_key)
                        or (raw_norm and raw_norm.casefold() == from_fold)
                    ) and raw_series_key != to_series_key:
                        filters["series_key"] = to_series_key
                        updated_presets += 1
                if updated_presets > 0:
                    presets = save_saved_filter_presets(presets, connection=con)
            saved_presets = presets

        if resolved_field in ("series", "narrator", "translator"):
            updated_entity_notes = _rename_entity_notes_in_connection(
                con, resolved_field, cleaned_from, cleaned_to
            )

        values_summary = _summarize_in_connection(con, resolved_field)
        total_updated = (
            updated_reads
            + updated_candidates
            + updated_copies
            + updated_completions
            + updated_entity_notes
            + updated_held_series
            + updated_muted_series
            + updated_presets
        )
        result: dict[str, object] = {
            "field": resolved_field,
            "from_value": cleaned_from,
            "to_value": cleaned_to,
            "merged": merged,
            "updated_reads": updated_reads,
            "updated_candidates": updated_candidates,
            "updated_shortlist": updated_shortlist,
            "updated_copies": updated_copies,
            "updated_completions": updated_completions,
            "updated_entity_notes": updated_entity_notes,
            "updated_held_series": updated_held_series,
            "updated_muted_series": updated_muted_series,
            "updated_presets": updated_presets,
            "total_updated": total_updated,
            "values": values_summary,
        }
        if saved_presets is not None:
            result["saved_filter_presets"] = saved_presets
        if current_held_series is not None:
            result["held_series"] = current_held_series
        if current_muted_series is not None:
            result["muted_series"] = current_muted_series
        return result

    if connection is not None:
        connection.execute("SAVEPOINT taxonomy_rename")
        try:
            res = _apply(connection)
        except Exception:
            connection.execute("ROLLBACK TO SAVEPOINT taxonomy_rename")
            connection.execute("RELEASE SAVEPOINT taxonomy_rename")
            raise
        connection.execute("RELEASE SAVEPOINT taxonomy_rename")
        return res
    with transaction() as con:
        return _apply(con)
