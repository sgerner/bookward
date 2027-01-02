"""Lossless, additive, idempotent importer for Bookward JSON library exports."""

from __future__ import annotations

import json
import math
import re
import sqlite3
from collections.abc import Callable, Mapping, Sequence
from datetime import UTC, datetime
from typing import Any

from .book_awards import (
    create_book_award,
    normalize_award_category,
    normalize_award_name,
    normalize_award_year,
    normalize_honor_level,
)
from .book_companion_links import (
    create_book_companion_link,
    normalize_companion_link_note,
    normalize_companion_link_title,
    normalize_companion_link_url,
)
from .book_components import (
    component_dedupe_key,
    fetch_components_by_candidate_ids,
    fetch_components_by_read_ids,
    merge_component_metadata_if_compatible,
    normalize_component_completed_at,
    normalize_component_note,
    normalize_component_rating,
    normalize_component_title,
    normalize_component_type,
)
from .book_copies import (
    book_copies_table_exists,
    ensure_primary_copy_materialized,
)
from .book_format import normalize_book_format
from .book_loans import (
    fetch_active_loans_by_candidate_ids,
    fetch_active_loans_by_read_ids,
    upsert_active_loan,
)
from .book_quotes import (
    normalize_quote_text,
    validate_quote_location,
    validate_quote_note,
    validate_quote_review_state,
    validate_quote_text,
)
from .book_relationships import (
    _find_existing_relationship,
    create_book_relationship_in_connection,
    validate_relationship_note,
    validate_relationship_type,
)
from .call_numbers import normalize_call_number, normalize_ddc, normalize_lcc
from .custom_fields import (
    MAX_CUSTOM_FIELD_DEFINITIONS,
    MAX_CUSTOM_FIELD_SLUG_LENGTH,
    get_book_custom_field_values,
    list_custom_field_definitions,
    normalize_field_label,
    normalize_field_type,
    normalize_select_options,
    set_book_custom_field_values,
)
from .custom_lists import (
    add_custom_list_item_in_connection,
    create_custom_list_in_connection,
    update_custom_list_in_connection,
    validate_item_note,
    validate_list_description,
    validate_list_kind,
    validate_list_name,
    validate_smart_list_rules,
)
from .dnf_reasons import normalize_dnf_reason, normalize_stored_affects_taste
from .identity import book_identity, normalize_key
from .isbn import canonical_isbn, isbn_parts
from .library_export import LIBRARY_EXPORT_SCHEMA_VERSION, normalize_contributor_credit
from .mood_pace import (
    merge_moods,
    normalize_pace,
    parse_stored_moods,
    serialize_moods_for_storage,
)
from .personal_tags import normalize_personal_tags, parse_stored_personal_tags
from .reading_challenges import (
    _validate_challenge_description,
    _validate_challenge_title,
    _validate_challenge_year,
    _validate_free_center,
    _validate_grid_size,
    _validate_layout_mode,
    _validate_optional_target_author,
    _validate_optional_target_isbn,
    _validate_optional_target_title,
    _validate_optional_target_work_id,
    _validate_prompt_title,
)
from .review_dimensions import (
    merge_review_dimensions,
    normalize_review_dimensions,
    parse_stored_review_dimensions,
    serialize_review_dimensions_for_storage,
)
from .shelf_acquisition import (
    normalize_acquired_at,
    normalize_acquisition_source,
    normalize_copy_condition,
    normalize_deaccessioned_at,
    normalize_disposal_proceeds,
    normalize_disposition_status,
    normalize_inventory_status,
    normalize_last_verified_at,
    normalize_purchase_price,
    normalize_recommended_by,
    normalize_replacement_value,
    normalize_shelf_location,
)
from .world_coverage import normalize_country, normalize_original_language

BOOKWARD_JSON_SOURCE = "bookward_json"
BOOKWARD_JSON_COLLECTION_KEYS: tuple[str, ...] = (
    "reads",
    "shortlist",
    "decisions",
    "challenges",
    "lists",
    "book_relationships",
    "book_components",
    "custom_field_definitions",
)
BOOKWARD_JSON_COLLECTION_KEY_SET = frozenset(BOOKWARD_JSON_COLLECTION_KEYS)
MAX_BOOKWARD_JSON_BOOKS = 20_000
MAX_BOOKWARD_JSON_DIAGNOSTICS = 50

_BOOKWARD_READ_ID_RE = re.compile(r"^read:(\d+)$", re.IGNORECASE)
_BOOKWARD_CANDIDATE_ID_RE = re.compile(r"^(?:shortlist|decision):(\d+)$", re.IGNORECASE)
_SLUG_RE = re.compile(r"^[a-z0-9][a-z0-9_-]{0,63}$")
_SLUG_NON_ALNUM_RE = re.compile(r"[^a-z0-9]+")


def _slugify_label(label: str) -> str:
    base = _SLUG_NON_ALNUM_RE.sub("_", label.casefold()).strip("_") or "field"
    return base[:MAX_CUSTOM_FIELD_SLUG_LENGTH].rstrip("_") or "field"


def _utc_now_iso() -> str:
    return (
        datetime.now(UTC)
        .replace(microsecond=0)
        .isoformat()
        .replace("+00:00", "Z")
    )


def _clean_optional_str(value: object) -> str | None:
    if value is None:
        return None
    text = str(value).strip()
    return text or None


def _normalize_positive_int(value: object) -> int | None:
    if value is None or isinstance(value, bool):
        return None
    try:
        parsed = int(value) if isinstance(value, int) else int(str(value).strip())
    except (TypeError, ValueError):
        return None
    return parsed if parsed > 0 else None


def _normalize_non_negative_int(value: object) -> int | None:
    if value is None or isinstance(value, bool):
        return None
    try:
        parsed = int(value) if isinstance(value, int) else int(str(value).strip())
    except (TypeError, ValueError):
        return None
    return parsed if parsed >= 0 else None


def _normalize_rating(value: object) -> float | None:
    if value is None or isinstance(value, bool):
        return None
    if isinstance(value, (int, float)):
        parsed = float(value)
    else:
        raw = str(value).strip()
        if not raw:
            return None
        try:
            parsed = float(raw)
        except ValueError:
            return None
    if not math.isfinite(parsed) or parsed < 0.25 or parsed > 5.0:
        return None
    steps = round(parsed * 4)
    if steps < 1 or steps > 20 or abs(parsed * 4 - steps) > 1e-6:
        return None
    return steps / 4.0


def _parse_bookward_read_id(value: object) -> int | None:
    if isinstance(value, int) and not isinstance(value, bool):
        return value if value > 0 else None
    raw = str(value or "").strip()
    if not raw:
        return None
    match = _BOOKWARD_READ_ID_RE.match(raw)
    if not match:
        return None
    parsed = int(match.group(1))
    return parsed if parsed > 0 else None


def _table_exists(con: sqlite3.Connection, table_name: str) -> bool:
    return (
        con.execute(
            "SELECT 1 FROM sqlite_master WHERE type='table' AND name=?",
            (table_name,),
        ).fetchone()
        is not None
    )


def _normalize_export_awards(raw_awards: object) -> list[dict[str, Any]]:
    if not isinstance(raw_awards, list):
        return []
    awards: list[dict[str, Any]] = []
    seen: set[tuple[str, int | None, str, str]] = set()
    for item in raw_awards:
        if not isinstance(item, Mapping):
            continue
        try:
            name = normalize_award_name(item.get("award_name"))
            year = normalize_award_year(item.get("award_year"))
            honor = normalize_honor_level(item.get("honor_level"))
            category = normalize_award_category(item.get("category"))
        except ValueError:
            continue
        key = (name.casefold(), year, honor, category.casefold())
        if key in seen:
            continue
        seen.add(key)
        awards.append(
            {
                "award_name": name,
                "award_year": year,
                "honor_level": honor,
                "category": category,
            }
        )
    return awards


def _normalize_export_companion_links(raw_links: object) -> list[dict[str, Any]]:
    if not isinstance(raw_links, list):
        return []
    links: list[dict[str, Any]] = []
    seen_urls: set[str] = set()
    for item in raw_links:
        if not isinstance(item, Mapping):
            continue
        try:
            title = normalize_companion_link_title(item.get("title"))
            url = normalize_companion_link_url(item.get("url"))
            note = normalize_companion_link_note(item.get("note"))
        except ValueError:
            continue
        url_key = url.casefold()
        if url_key in seen_urls:
            continue
        seen_urls.add(url_key)
        links.append({"title": title, "url": url, "note": note})
    return links


def _normalize_export_components(raw_components: object) -> list[dict[str, Any]]:
    if not isinstance(raw_components, list):
        return []
    components: list[dict[str, Any]] = []
    seen: set[tuple[str, str]] = set()
    for idx, item in enumerate(raw_components, start=1):
        if not isinstance(item, Mapping):
            continue
        try:
            title = normalize_component_title(item.get("title"))
            component_type = normalize_component_type(item.get("component_type"))
            completed_at = normalize_component_completed_at(item.get("completed_at"))
            rating = normalize_component_rating(item.get("rating"))
            note = normalize_component_note(item.get("note"))
        except ValueError:
            continue
        is_read = bool(item.get("is_read")) or bool(completed_at) or (rating is not None)
        position = _normalize_positive_int(item.get("position")) or idx
        comp = {
            "position": position,
            "title": title,
            "component_type": component_type,
            "is_read": is_read,
            "completed_at": completed_at,
            "rating": rating,
            "note": note,
        }
        key = component_dedupe_key(comp)
        if key in seen:
            continue
        seen.add(key)
        components.append(comp)
    return components


def _normalize_export_quotes(raw_quotes: object) -> list[dict[str, Any]]:
    if not isinstance(raw_quotes, list):
        return []
    quotes: list[dict[str, Any]] = []
    seen: set[tuple[str, str, str]] = set()
    for item in raw_quotes:
        if not isinstance(item, Mapping):
            continue
        try:
            quote_text = validate_quote_text(item.get("quote_text"))
            location_type, location_value = validate_quote_location(
                item.get("location_type"), item.get("location_value")
            )
            note = validate_quote_note(item.get("note"))
        except ValueError:
            continue
        try:
            review_state = validate_quote_review_state(item.get("review_state") or "active")
        except ValueError:
            review_state = "active"
        dedupe_key = (
            normalize_quote_text(quote_text),
            str(location_type or ""),
            str(location_value or "").casefold(),
        )
        if dedupe_key in seen:
            continue
        seen.add(dedupe_key)
        quotes.append(
            {
                "quote_text": quote_text,
                "location_type": location_type,
                "location_value": location_value,
                "note": note,
                "created_at": _clean_optional_str(item.get("created_at")),
                "updated_at": _clean_optional_str(item.get("updated_at")),
                "review_state": review_state,
                "review_interval_days": _normalize_non_negative_int(
                    item.get("review_interval_days")
                ),
                "review_count": _normalize_non_negative_int(item.get("review_count")) or 0,
                "next_review_at": _clean_optional_str(item.get("next_review_at")),
                "last_reviewed_at": _clean_optional_str(item.get("last_reviewed_at")),
            }
        )
    return quotes


def _normalize_export_completions(raw_completions: object) -> list[dict[str, Any]]:
    if not isinstance(raw_completions, list):
        return []
    completions: list[dict[str, Any]] = []
    seen: set[tuple[str, float | None, str, str, str]] = set()
    for item in raw_completions:
        if not isinstance(item, Mapping):
            continue
        read_at = _clean_optional_str(item.get("read_at"))
        rating = _normalize_rating(item.get("rating"))
        review = str(item.get("review") or "").strip()
        source = _clean_optional_str(item.get("source")) or BOOKWARD_JSON_SOURCE
        created_at = _clean_optional_str(item.get("created_at"))
        book_format = normalize_book_format(item.get("book_format"))
        narrator = normalize_contributor_credit(item.get("narrator"))
        audio_minutes = _normalize_positive_int(item.get("audio_minutes"))
        review_dimensions = normalize_review_dimensions(item.get("review_dimensions"))
        if (
            read_at is None
            and rating is None
            and not review
            and book_format is None
            and narrator is None
            and audio_minutes is None
            and not review_dimensions
        ):
            continue
        dedupe_key = (
            read_at or "",
            rating,
            review,
            book_format or "",
            narrator or "",
        )
        if dedupe_key in seen:
            continue
        seen.add(dedupe_key)
        completions.append(
            {
                "read_at": read_at,
                "rating": rating,
                "review": review,
                "source": source,
                "created_at": created_at,
                "book_format": book_format,
                "narrator": narrator,
                "audio_minutes": audio_minutes,
                "review_dimensions": review_dimensions,
            }
        )
    return completions


def _normalize_export_active_loan(raw_loan: object) -> dict[str, Any] | None:
    if not isinstance(raw_loan, Mapping):
        return None
    direction = _clean_optional_str(raw_loan.get("direction"))
    counterparty = _clean_optional_str(raw_loan.get("counterparty"))
    if not direction or not counterparty:
        return None
    return {
        "direction": direction.lower(),
        "counterparty": counterparty,
        "loaned_at": _clean_optional_str(raw_loan.get("loaned_at")),
        "due_at": _clean_optional_str(raw_loan.get("due_at")),
        "note": str(raw_loan.get("note") or "").strip(),
        "hold_status": _clean_optional_str(raw_loan.get("hold_status")),
        "queue_position": _normalize_positive_int(raw_loan.get("queue_position")),
        "estimated_wait_days": _normalize_non_negative_int(
            raw_loan.get("estimated_wait_days")
        ),
        "pickup_expires_at": _clean_optional_str(raw_loan.get("pickup_expires_at")),
    }


def _normalize_export_custom_fields(raw_cf: object) -> dict[str, Any]:
    if not isinstance(raw_cf, Mapping):
        return {}
    cleaned: dict[str, Any] = {}
    for raw_k, raw_v in raw_cf.items():
        slug = str(raw_k or "").strip()
        if slug and raw_v is not None and raw_v != "":
            cleaned[slug] = raw_v
    return cleaned


def _book_ref_identity_key(ref: Mapping[str, Any]) -> tuple[str, str, str]:
    book_type = str(ref.get("book_type") or "").strip().lower()
    isbn = canonical_isbn(ref.get("isbn"))
    title = str(ref.get("title") or "").strip()
    author = str(ref.get("author") or "").strip()
    ident = book_identity(title, author) if title else ""
    return (book_type, isbn, ident)


def _normalize_shelf_fields(item: Mapping[str, Any]) -> dict[str, Any]:
    return {
        "owned": bool(item.get("owned")),
        "book_format": normalize_book_format(item.get("book_format")),
        "narrator": normalize_contributor_credit(item.get("narrator")),
        "translator": normalize_contributor_credit(item.get("translator")),
        "original_language": normalize_original_language(item.get("original_language")),
        "country": normalize_country(item.get("country")),
        "moods": parse_stored_moods(item.get("moods")),
        "pace": normalize_pace(item.get("pace")),
        "shelf_location": normalize_shelf_location(item.get("shelf_location")),
        "acquisition_source": normalize_acquisition_source(
            item.get("acquisition_source")
        ),
        "acquired_at": normalize_acquired_at(item.get("acquired_at")),
        "purchase_price": normalize_purchase_price(item.get("purchase_price")),
        "replacement_value": normalize_replacement_value(item.get("replacement_value")),
        "recommended_by": normalize_recommended_by(item.get("recommended_by")),
        "copy_condition": normalize_copy_condition(item.get("copy_condition")),
        "inventory_status": normalize_inventory_status(item.get("inventory_status")),
        "last_verified_at": normalize_last_verified_at(item.get("last_verified_at")),
        "disposition_status": normalize_disposition_status(
            item.get("disposition_status")
        ),
        "deaccessioned_at": normalize_deaccessioned_at(item.get("deaccessioned_at")),
        "disposal_proceeds": normalize_disposal_proceeds(item.get("disposal_proceeds")),
        "ddc": normalize_ddc(item.get("ddc")),
        "lcc": normalize_lcc(item.get("lcc")),
        "call_number": normalize_call_number(item.get("call_number")),
    }


def try_parse_bookward_json(
    content: bytes,
    *,
    filename: str | None = None,
    batch_yield: Callable[[], None] | None = None,
) -> dict[str, Any] | None:
    """Detect and parse a Bookward JSON library export, or return None if not Bookward JSON.

    Raises ValueError for malformed JSON, invalid UTF-8, unsupported schema_version,
    or structurally invalid Bookward JSON payloads.
    """
    stripped = content.lstrip()
    is_json_filename = bool(filename and filename.strip().lower().endswith(".json"))
    looks_like_json_bytes = bool(stripped and stripped[:1] in (b"{", b"["))
    if not looks_like_json_bytes and not is_json_filename:
        return None
    if not stripped:
        raise ValueError(
            f"Bookward JSON import file is empty or malformed (supported schema_version is {LIBRARY_EXPORT_SCHEMA_VERSION})."
        )
    try:
        text = content.decode("utf-8-sig")
    except UnicodeDecodeError as exc:
        raise ValueError("JSON import file must be valid UTF-8") from exc
    try:
        payload = json.loads(text)
    except (json.JSONDecodeError, RecursionError) as exc:
        raise ValueError("Bookward JSON import file is malformed") from exc

    if not isinstance(payload, Mapping):
        return None

    if payload.get("format") == "bookward_epub_metadata_v1":
        return None

    has_schema_version = "schema_version" in payload
    present_collections = [
        key for key in BOOKWARD_JSON_COLLECTION_KEYS if key in payload
    ]
    if not has_schema_version and not present_collections:
        return None

    raw_version = payload.get("schema_version")
    if (
        isinstance(raw_version, bool)
        or not isinstance(raw_version, int)
        or raw_version != LIBRARY_EXPORT_SCHEMA_VERSION
    ):
        raise ValueError(
            f"Unsupported Bookward JSON schema_version: {raw_version!r}. "
            f"Supported schema_version is {LIBRARY_EXPORT_SCHEMA_VERSION}."
        )

    if not present_collections:
        raise ValueError(
            "Invalid Bookward JSON export: missing library collections "
            f"(supported schema_version is {LIBRARY_EXPORT_SCHEMA_VERSION})."
        )

    for key in BOOKWARD_JSON_COLLECTION_KEYS:
        if key in payload and payload[key] is not None and not isinstance(payload[key], list):
            raise ValueError(f"Invalid Bookward JSON export: '{key}' must be a list.")

    raw_reads: list[Any] = list(payload.get("reads") or [])
    raw_shortlist: list[Any] = list(payload.get("shortlist") or [])
    raw_decisions: list[Any] = list(payload.get("decisions") or [])
    raw_challenges: list[Any] = list(payload.get("challenges") or [])
    raw_lists: list[Any] = list(payload.get("lists") or [])
    raw_relationships: list[Any] = list(payload.get("book_relationships") or [])
    raw_top_components: list[Any] = list(payload.get("book_components") or [])
    raw_custom_field_defs: list[Any] = list(payload.get("custom_field_definitions") or [])

    total_book_records = len(raw_reads) + len(raw_shortlist) + len(raw_decisions)
    if total_book_records > MAX_BOOKWARD_JSON_BOOKS:
        raise ValueError(f"Import exceeds the {MAX_BOOKWARD_JSON_BOOKS:,}-book limit")

    parsed_reads: dict[tuple[str, ...], dict[str, Any]] = {}
    raw_read_keys: list[tuple[str, str]] = []
    read_extras: list[dict[str, Any]] = []
    skip_reasons: list[dict[str, Any]] = []
    skipped = 0
    duplicates_merged = 0
    duplicate_rows: list[dict[str, Any]] = []

    quotes_count = 0
    completions_count = 0
    awards_count = 0
    companion_links_count = 0
    active_loans_count = 0
    active_holds_count = 0

    # Track unique components across nested per-book arrays and top-level book_components
    component_keys_seen: set[tuple[tuple[str, str, str], tuple[str, str]]] = set()
    unified_components: list[dict[str, Any]] = []

    def _register_components(
        book_ref: dict[str, Any],
        raw_comps: object,
    ) -> None:
        normalized = _normalize_export_components(raw_comps)
        ref_key = _book_ref_identity_key(book_ref)
        for comp in normalized:
            ckey = (ref_key, component_dedupe_key(comp))
            if ckey in component_keys_seen:
                continue
            component_keys_seen.add(ckey)
            unified_components.append({"book": book_ref, **comp})

    for idx, item in enumerate(raw_reads, start=1):
        if batch_yield is not None and idx % 25 == 0:
            batch_yield()
        if not isinstance(item, Mapping):
            skipped += 1
            continue
        title = str(item.get("title") or "").strip()
        author = str(item.get("author") or "").strip()
        if not title:
            skipped += 1
            if len(skip_reasons) < MAX_BOOKWARD_JSON_DIAGNOSTICS:
                skip_reasons.append(
                    {
                        "row": idx,
                        "title": "",
                        "reason": "Missing title",
                        "raw_value": "",
                    }
                )
            continue

        bookward_id = _clean_optional_str(item.get("bookward_id"))
        bookward_read_id = _parse_bookward_read_id(bookward_id)
        isbn = canonical_isbn(item.get("isbn"))
        rating = _normalize_rating(item.get("rating"))
        read_at = _clean_optional_str(item.get("read_at"))
        review = str(item.get("review") or "")
        review_dimensions = normalize_review_dimensions(item.get("review_dimensions"))
        content_warnings = _clean_optional_str(item.get("content_warnings"))
        tags = normalize_personal_tags(item.get("tags") or [])
        page_count = _normalize_positive_int(item.get("page_count"))
        audio_minutes = _normalize_positive_int(item.get("audio_minutes"))
        source = _clean_optional_str(item.get("source")) or BOOKWARD_JSON_SOURCE
        if source == "demo":
            source = BOOKWARD_JSON_SOURCE
        exclude_from_recommendations = bool(item.get("exclude_from_recommendations"))
        shelf_fields = _normalize_shelf_fields(item)
        completions = _normalize_export_completions(item.get("completions"))
        quotes = _normalize_export_quotes(item.get("quotes"))
        awards = _normalize_export_awards(item.get("awards"))
        companion_links = _normalize_export_companion_links(item.get("companion_links"))
        active_loan = _normalize_export_active_loan(item.get("active_loan"))
        custom_fields = _normalize_export_custom_fields(item.get("custom_fields"))

        work_key = (
            ("id", str(bookward_read_id))
            if bookward_read_id is not None
            else (
                ("isbn", isbn)
                if isbn
                else ("ident", book_identity(title, author) or title.casefold())
            )
        )

        entry: dict[str, Any] = {
            "title": title,
            "author": author,
            "additional_authors": "",
            "rating": rating,
            "read_at": read_at,
            "isbn": isbn,
            "source": source,
            "allow_isbn_update": True,
            "openlibrary_work_id": "",
            "review": review,
            "page_count": page_count,
            "tags": tags,
            "completions": tuple(completions),
            "owned": shelf_fields["owned"],
            "book_format": shelf_fields["book_format"],
            "narrator": shelf_fields["narrator"],
            "translator": shelf_fields["translator"],
            "original_language": shelf_fields["original_language"],
            "country": shelf_fields["country"],
            "shelf_location": shelf_fields["shelf_location"],
            "acquisition_source": shelf_fields["acquisition_source"],
            "acquired_at": shelf_fields["acquired_at"],
            "purchase_price": shelf_fields["purchase_price"],
            "recommended_by": shelf_fields["recommended_by"],
            "moods": shelf_fields["moods"],
            "pace": shelf_fields["pace"],
            "copy_condition": shelf_fields["copy_condition"],
            "inventory_status": shelf_fields["inventory_status"],
            "last_verified_at": shelf_fields["last_verified_at"],
            "awards": (),
            "copies": (),
            "publisher": None,
            "imprint": None,
            "bookward_id": bookward_id,
            "bookward_read_id": bookward_read_id,
            "require_bookward_id_identity_check": True,
        }

        if work_key in parsed_reads:
            duplicates_merged += 1
            if len(duplicate_rows) < MAX_BOOKWARD_JSON_DIAGNOSTICS:
                duplicate_rows.append(
                    {
                        "row": idx,
                        "title": title,
                        "reason": "Merged duplicate read in export",
                        "raw_value": author,
                    }
                )
        else:
            parsed_reads[work_key] = entry
            raw_read_keys.append((title, author))

        completions_count += len(completions)
        quotes_count += len(quotes)
        awards_count += len(awards)
        companion_links_count += len(companion_links)
        if active_loan is not None:
            if active_loan["direction"] == "hold":
                active_holds_count += 1
            else:
                active_loans_count += 1

        read_ref = {
            "book_type": "read",
            "bookward_id": bookward_id,
            "title": title,
            "author": author,
            "status": "read",
            "isbn": isbn or None,
        }
        _register_components(read_ref, item.get("components"))

        read_extras.append(
            {
                "bookward_id": bookward_id,
                "bookward_read_id": bookward_read_id,
                "title": title,
                "author": author,
                "isbn": isbn,
                "review_dimensions": review_dimensions,
                "content_warnings": content_warnings,
                "audio_minutes": audio_minutes,
                "exclude_from_recommendations": exclude_from_recommendations,
                "replacement_value": shelf_fields["replacement_value"],
                "disposition_status": shelf_fields["disposition_status"],
                "deaccessioned_at": shelf_fields["deaccessioned_at"],
                "disposal_proceeds": shelf_fields["disposal_proceeds"],
                "ddc": shelf_fields["ddc"],
                "lcc": shelf_fields["lcc"],
                "call_number": shelf_fields["call_number"],
                "completions": completions,
                "quotes": quotes,
                "awards": awards,
                "companion_links": companion_links,
                "active_loan": active_loan,
                "custom_fields": custom_fields,
            }
        )

    shortlist_items: list[dict[str, Any]] = []
    for idx, item in enumerate(raw_shortlist, start=1):
        if batch_yield is not None and idx % 25 == 0:
            batch_yield()
        if not isinstance(item, Mapping):
            continue
        title = str(item.get("title") or "").strip()
        author = str(item.get("author") or "").strip()
        if not title:
            continue
        bookward_id = _clean_optional_str(item.get("bookward_id"))
        isbn = canonical_isbn(item.get("isbn"))
        status = _clean_optional_str(item.get("status")) or "saved"
        if status not in ("saved", "imported", "maybe_later"):
            status = "saved"
        shelf_fields = _normalize_shelf_fields(item)
        awards = _normalize_export_awards(item.get("awards"))
        companion_links = _normalize_export_companion_links(item.get("companion_links"))
        active_loan = _normalize_export_active_loan(item.get("active_loan"))
        custom_fields = _normalize_export_custom_fields(item.get("custom_fields"))
        awards_count += len(awards)
        companion_links_count += len(companion_links)
        if active_loan is not None:
            if active_loan["direction"] == "hold":
                active_holds_count += 1
            else:
                active_loans_count += 1
        cand_ref = {
            "book_type": "candidate",
            "bookward_id": bookward_id,
            "title": title,
            "author": author,
            "status": status,
            "isbn": isbn or None,
        }
        _register_components(cand_ref, item.get("components"))
        shortlist_items.append(
            {
                "bookward_id": bookward_id,
                "title": title,
                "author": author,
                "status": status,
                "defer_until": _clean_optional_str(item.get("defer_until")),
                "defer_return_status": "saved" if status == "maybe_later" else None,
                "note": str(item.get("note") or ""),
                "content_warnings": _clean_optional_str(item.get("content_warnings")),
                "tags": normalize_personal_tags(item.get("tags") or []),
                "page_count": _normalize_positive_int(item.get("page_count")),
                "audio_minutes": _normalize_positive_int(item.get("audio_minutes")),
                "release_date": _clean_optional_str(item.get("release_date")),
                "source_url": str(item.get("source_url") or ""),
                "shortlist_position": _normalize_positive_int(
                    item.get("shortlist_position")
                ),
                "isbn": isbn,
                **shelf_fields,
                "active_loan": active_loan,
                "awards": awards,
                "companion_links": companion_links,
                "custom_fields": custom_fields,
            }
        )

    decision_items: list[dict[str, Any]] = []
    for idx, item in enumerate(raw_decisions, start=1):
        if batch_yield is not None and idx % 25 == 0:
            batch_yield()
        if not isinstance(item, Mapping):
            continue
        title = str(item.get("title") or "").strip()
        author = str(item.get("author") or "").strip()
        if not title:
            continue
        bookward_id = _clean_optional_str(item.get("bookward_id"))
        isbn = canonical_isbn(item.get("isbn"))
        status = _clean_optional_str(item.get("status")) or "rejected"
        if status not in ("rejected", "dnf", "maybe_later"):
            status = "rejected"
        shelf_fields = _normalize_shelf_fields(item)
        awards = _normalize_export_awards(item.get("awards"))
        companion_links = _normalize_export_companion_links(item.get("companion_links"))
        custom_fields = _normalize_export_custom_fields(item.get("custom_fields"))
        awards_count += len(awards)
        companion_links_count += len(companion_links)
        cand_ref = {
            "book_type": "candidate",
            "bookward_id": bookward_id,
            "title": title,
            "author": author,
            "status": status,
            "isbn": isbn or None,
        }
        _register_components(cand_ref, item.get("components"))
        decision_items.append(
            {
                "bookward_id": bookward_id,
                "title": title,
                "author": author,
                "status": status,
                "note": str(item.get("note") or ""),
                "content_warnings": _clean_optional_str(item.get("content_warnings")),
                "tags": normalize_personal_tags(item.get("tags") or []),
                "page_count": _normalize_positive_int(item.get("page_count")),
                "audio_minutes": _normalize_positive_int(item.get("audio_minutes")),
                "isbn": isbn,
                "decision_at": _clean_optional_str(item.get("decision_at")),
                "dnf_reason": (
                    normalize_dnf_reason(item.get("dnf_reason"))
                    if status == "dnf"
                    else None
                ),
                "affects_taste": (
                    normalize_stored_affects_taste(item.get("affects_taste"))
                    if status == "dnf"
                    else None
                ),
                **shelf_fields,
                "awards": awards,
                "companion_links": companion_links,
                "custom_fields": custom_fields,
            }
        )

    # Register top-level book_components (deduplicated with per-book components)
    for item in raw_top_components:
        if not isinstance(item, Mapping):
            continue
        book_ref = item.get("book")
        if not isinstance(book_ref, Mapping):
            continue
        if not str(book_ref.get("title") or "").strip():
            continue
        _register_components(dict(book_ref), [item])

    normalized_custom_field_defs: list[dict[str, Any]] = []
    for item in raw_custom_field_defs:
        if not isinstance(item, Mapping):
            continue
        try:
            label = normalize_field_label(item.get("label"))
            field_type = normalize_field_type(item.get("field_type"))
            options = normalize_select_options(item.get("options"), field_type)
        except ValueError:
            continue
        raw_slug = _clean_optional_str(item.get("slug")) or _slugify_label(label)
        if not _SLUG_RE.match(raw_slug):
            raw_slug = _slugify_label(label)
        normalized_custom_field_defs.append(
            {
                "slug": raw_slug,
                "label": label,
                "field_type": field_type,
                "options": options,
                "sort_order": _normalize_non_negative_int(item.get("sort_order")),
            }
        )

    normalized_lists: list[dict[str, Any]] = []
    for item in raw_lists:
        if not isinstance(item, Mapping):
            continue
        try:
            name = validate_list_name(item.get("name"))
            description = validate_list_description(item.get("description") or "")
            list_kind = validate_list_kind(item.get("list_kind") or "manual")
            rules = (
                validate_smart_list_rules(item.get("rules"))
                if list_kind == "smart"
                else None
            )
        except ValueError:
            continue
        raw_items_val = item.get("items")
        raw_items: list[Any] = raw_items_val if isinstance(raw_items_val, list) else []
        cleaned_items: list[dict[str, Any]] = []
        if list_kind == "manual":
            for lidx, litem in enumerate(raw_items, start=1):
                if not isinstance(litem, Mapping):
                    continue
                ltitle = str(litem.get("title") or "").strip()
                if not ltitle:
                    continue
                try:
                    lnote = validate_item_note(litem.get("note") or "")
                except ValueError:
                    lnote = ""
                cleaned_items.append(
                    {
                        "position": _normalize_positive_int(litem.get("position")) or lidx,
                        "book_type": str(litem.get("book_type") or "").strip().lower(),
                        "bookward_id": _clean_optional_str(litem.get("bookward_id")),
                        "title": ltitle,
                        "author": str(litem.get("author") or "").strip(),
                        "status": str(litem.get("status") or "").strip(),
                        "isbn": canonical_isbn(litem.get("isbn")) or None,
                        "note": lnote,
                    }
                )
        normalized_lists.append(
            {
                "name": name,
                "description": description,
                "list_kind": list_kind,
                "rules": rules,
                "items": cleaned_items,
            }
        )

    normalized_relationships: list[dict[str, Any]] = []
    for item in raw_relationships:
        if not isinstance(item, Mapping):
            continue
        src = item.get("source")
        tgt = item.get("target")
        if not isinstance(src, Mapping) or not isinstance(tgt, Mapping):
            continue
        if not str(src.get("title") or "").strip() or not str(tgt.get("title") or "").strip():
            continue
        try:
            rel_type = validate_relationship_type(item.get("relationship_type"))
            note = validate_relationship_note(item.get("note") or "")
        except ValueError:
            continue
        normalized_relationships.append(
            {
                "source": {
                    "book_type": str(src.get("book_type") or "").strip().lower(),
                    "bookward_id": _clean_optional_str(src.get("bookward_id")),
                    "title": str(src.get("title") or "").strip(),
                    "author": str(src.get("author") or "").strip(),
                    "status": str(src.get("status") or "").strip(),
                    "isbn": canonical_isbn(src.get("isbn")) or None,
                },
                "target": {
                    "book_type": str(tgt.get("book_type") or "").strip().lower(),
                    "bookward_id": _clean_optional_str(tgt.get("bookward_id")),
                    "title": str(tgt.get("title") or "").strip(),
                    "author": str(tgt.get("author") or "").strip(),
                    "status": str(tgt.get("status") or "").strip(),
                    "isbn": canonical_isbn(tgt.get("isbn")) or None,
                },
                "relationship_type": rel_type,
                "note": note,
            }
        )

    normalized_challenges: list[dict[str, Any]] = []
    for item in raw_challenges:
        if not isinstance(item, Mapping):
            continue
        try:
            title = _validate_challenge_title(item.get("title"))
            year = _validate_challenge_year(item.get("year"))
            description = _validate_challenge_description(item.get("description") or "")
            layout_mode = _validate_layout_mode(item.get("layout_mode") or "list")
            grid_size = _validate_grid_size(
                item.get("grid_size"), layout_mode=layout_mode
            )
            free_center = _validate_free_center(
                bool(item.get("free_center")),
                layout_mode=layout_mode,
                grid_size=grid_size,
            )
        except ValueError:
            continue
        raw_prompts_val = item.get("prompts")
        raw_prompts: list[Any] = raw_prompts_val if isinstance(raw_prompts_val, list) else []
        cleaned_prompts: list[dict[str, Any]] = []
        for pidx, pitem in enumerate(raw_prompts, start=1):
            if not isinstance(pitem, Mapping):
                continue
            try:
                ptitle = _validate_prompt_title(pitem.get("title"))
                target_title = _validate_optional_target_title(pitem.get("target_title"))
                target_author = _validate_optional_target_author(
                    pitem.get("target_author")
                )
                target_isbn = _validate_optional_target_isbn(pitem.get("target_isbn"))
                target_work_id = _validate_optional_target_work_id(
                    pitem.get("target_work_id")
                )
            except ValueError:
                continue
            planned = pitem.get("planned_book")
            completed = pitem.get("completed_book")
            cleaned_prompts.append(
                {
                    "title": ptitle,
                    "position": _normalize_positive_int(pitem.get("position")) or pidx,
                    "is_free_space": bool(pitem.get("is_free_space")),
                    "target_title": target_title,
                    "target_author": target_author,
                    "target_isbn": target_isbn,
                    "target_work_id": target_work_id,
                    "planned_book": (
                        {
                            "book_type": "candidate",
                            "title": str(planned.get("title") or "").strip(),
                            "author": str(planned.get("author") or "").strip(),
                            "isbn": canonical_isbn(planned.get("isbn")) or None,
                        }
                        if isinstance(planned, Mapping)
                        and str(planned.get("title") or "").strip()
                        else None
                    ),
                    "completed_book": (
                        {
                            "book_type": "read",
                            "title": str(completed.get("title") or "").strip(),
                            "author": str(completed.get("author") or "").strip(),
                            "isbn": canonical_isbn(completed.get("isbn")) or None,
                        }
                        if isinstance(completed, Mapping)
                        and str(completed.get("title") or "").strip()
                        else None
                    ),
                }
            )
        normalized_challenges.append(
            {
                "title": title,
                "year": year,
                "description": description,
                "archived": bool(item.get("archived")),
                "layout_mode": layout_mode,
                "grid_size": grid_size,
                "free_center": free_center,
                "prompts": cleaned_prompts,
            }
        )

    collections = {
        "shortlist": len(shortlist_items),
        "decisions": len(decision_items),
        "challenges": len(normalized_challenges),
        "lists": len(normalized_lists),
        "book_relationships": len(normalized_relationships),
        "book_components": len(unified_components),
        "custom_field_definitions": len(normalized_custom_field_defs),
        "quotes": quotes_count,
        "completions": completions_count,
        "awards": awards_count,
        "companion_links": companion_links_count,
    }

    tagged_books = sum(1 for entry in parsed_reads.values() if entry.get("tags"))
    unique_tags = len(
        {
            tag.casefold()
            for entry in parsed_reads.values()
            for tag in (entry.get("tags") or ())
        }
    )

    return {
        "source": BOOKWARD_JSON_SOURCE,
        "needs_column_mapping": False,
        "has_shelf_column": False,
        "shelf_rows": [],
        "shelf_counts": {
            "to-read": 0,
            "currently-reading": 0,
            "did-not-finish": 0,
        },
        "parsed_reads": parsed_reads,
        "raw_read_keys": raw_read_keys,
        "loan_operations": (),
        "total_rows": len(raw_reads),
        "ready_to_import": len(parsed_reads),
        "active_loans": active_loans_count,
        "active_holds": active_holds_count,
        "duplicates_merged": duplicates_merged,
        "skipped": skipped,
        "invalid_ratings": 0,
        "importable_invalid_ratings": 0,
        "unique_tags": unique_tags,
        "tagged_books": tagged_books,
        "skip_reasons": skip_reasons,
        "truncated_skips": skipped > len(skip_reasons),
        "invalid_rating_rows": [],
        "truncated_invalid_ratings": False,
        "duplicate_rows": duplicate_rows,
        "truncated_duplicates": duplicates_merged > len(duplicate_rows),
        "collections": collections,
        "bookward_json_data": {
            "reads": read_extras,
            "shortlist": shortlist_items,
            "decisions": decision_items,
            "challenges": normalized_challenges,
            "lists": normalized_lists,
            "book_relationships": normalized_relationships,
            "book_components": unified_components,
            "custom_field_definitions": normalized_custom_field_defs,
        },
    }


class _BookReferenceResolver:
    """Deterministically resolves exported book references to target read/candidate IDs."""

    def __init__(self, con: sqlite3.Connection) -> None:
        self.read_by_source_bwid: dict[str, int] = {}
        self.read_by_isbn: dict[str, int] = {}
        self.read_by_identity: dict[str, int] = {}
        self.candidate_by_source_bwid: dict[str, int] = {}
        self.candidate_by_isbn: dict[str, int] = {}
        self.candidate_by_identity: dict[str, int] = {}

        for row in con.execute(
            "SELECT id, title, author, isbn FROM reads WHERE source != 'demo' ORDER BY id ASC"
        ).fetchall():
            rid = int(row["id"])
            self._index_read(
                rid,
                title=str(row["title"] or ""),
                author=str(row["author"] or ""),
                isbn=canonical_isbn(row["isbn"]),
            )
        for row in con.execute(
            "SELECT id, title, author, isbn13, isbn10 FROM candidates ORDER BY id ASC"
        ).fetchall():
            cid = int(row["id"])
            self._index_candidate(
                cid,
                title=str(row["title"] or ""),
                author=str(row["author"] or ""),
                isbn13=canonical_isbn(row["isbn13"]),
                isbn10=canonical_isbn(row["isbn10"]),
            )

    def _index_read(
        self,
        read_id: int,
        *,
        title: str,
        author: str,
        isbn: str = "",
        source_bookward_id: str | None = None,
    ) -> None:
        if source_bookward_id:
            self.read_by_source_bwid[source_bookward_id.lower()] = read_id
        if isbn:
            self.read_by_isbn[isbn] = read_id
        ident = book_identity(title, author)
        if ident:
            self.read_by_identity[ident] = read_id

    def _index_candidate(
        self,
        candidate_id: int,
        *,
        title: str,
        author: str,
        isbn13: str = "",
        isbn10: str = "",
        source_bookward_id: str | None = None,
    ) -> None:
        if source_bookward_id:
            self.candidate_by_source_bwid[source_bookward_id.lower()] = candidate_id
        if isbn13:
            self.candidate_by_isbn[isbn13] = candidate_id
        if isbn10:
            self.candidate_by_isbn[isbn10] = candidate_id
        ident = book_identity(title, author)
        if ident:
            self.candidate_by_identity[ident] = candidate_id

    def register_imported_read(
        self,
        read_id: int,
        *,
        title: str,
        author: str,
        isbn: str = "",
        source_bookward_id: str | None = None,
    ) -> None:
        self._index_read(
            read_id,
            title=title,
            author=author,
            isbn=isbn,
            source_bookward_id=source_bookward_id,
        )

    def register_imported_candidate(
        self,
        candidate_id: int,
        *,
        title: str,
        author: str,
        isbn: str = "",
        source_bookward_id: str | None = None,
    ) -> None:
        isbn13, isbn10 = isbn_parts(isbn) if isbn else ("", "")
        self._index_candidate(
            candidate_id,
            title=title,
            author=author,
            isbn13=isbn13,
            isbn10=isbn10,
            source_bookward_id=source_bookward_id,
        )

    def resolve_read_id(self, ref: Mapping[str, Any]) -> int | None:
        bwid = _clean_optional_str(ref.get("bookward_id"))
        if bwid and bwid.lower() in self.read_by_source_bwid:
            return self.read_by_source_bwid[bwid.lower()]
        isbn = canonical_isbn(ref.get("isbn"))
        if isbn and isbn in self.read_by_isbn:
            return self.read_by_isbn[isbn]
        title = str(ref.get("title") or "").strip()
        author = str(ref.get("author") or "").strip()
        ident = book_identity(title, author)
        if ident and ident in self.read_by_identity:
            return self.read_by_identity[ident]
        return None

    def resolve_candidate_id(self, ref: Mapping[str, Any]) -> int | None:
        bwid = _clean_optional_str(ref.get("bookward_id"))
        if bwid and bwid.lower() in self.candidate_by_source_bwid:
            return self.candidate_by_source_bwid[bwid.lower()]
        isbn = canonical_isbn(ref.get("isbn"))
        if isbn and isbn in self.candidate_by_isbn:
            return self.candidate_by_isbn[isbn]
        title = str(ref.get("title") or "").strip()
        author = str(ref.get("author") or "").strip()
        ident = book_identity(title, author)
        if ident and ident in self.candidate_by_identity:
            return self.candidate_by_identity[ident]
        return None

    def resolve(self, ref: Mapping[str, Any]) -> tuple[int | None, int | None]:
        """Return (candidate_id, read_id) with at most one non-None."""
        book_type = str(ref.get("book_type") or "").strip().lower()
        if book_type == "read":
            rid = self.resolve_read_id(ref)
            if rid is not None:
                return (None, rid)
            cid = self.resolve_candidate_id(ref)
            return (cid, None) if cid is not None else (None, None)
        if book_type == "candidate":
            cid = self.resolve_candidate_id(ref)
            if cid is not None:
                return (cid, None)
            rid = self.resolve_read_id(ref)
            return (None, rid) if rid is not None else (None, None)
        rid = self.resolve_read_id(ref)
        if rid is not None:
            return (None, rid)
        cid = self.resolve_candidate_id(ref)
        return (cid, None) if cid is not None else (None, None)


def _pick_value(existing: Any, incoming: Any, conflict_mode: str) -> Any:
    if conflict_mode == "replace":
        return incoming
    if conflict_mode == "fill_missing":
        if existing is not None and str(existing).strip() != "":
            return existing
        return incoming
    # merge
    if incoming is not None and str(incoming).strip() != "":
        return incoming
    return existing


def _persist_classification(
    con: sqlite3.Connection,
    *,
    read_id: int | None = None,
    candidate_id: int | None = None,
    ddc: str | None,
    lcc: str | None,
    call_number: str | None,
    conflict_mode: str,
) -> None:
    if not (ddc or lcc or call_number):
        return
    if not book_copies_table_exists(con):
        return
    primary = ensure_primary_copy_materialized(
        con, read_id=read_id, candidate_id=candidate_id
    )
    if primary is None:
        return
    next_ddc = _pick_value(primary.get("ddc"), ddc, conflict_mode)
    next_lcc = _pick_value(primary.get("lcc"), lcc, conflict_mode)
    next_call = _pick_value(primary.get("call_number"), call_number, conflict_mode)
    con.execute(
        "UPDATE book_copies SET ddc=?, lcc=?, call_number=?, updated_at=CURRENT_TIMESTAMP "
        "WHERE id=?",
        (next_ddc, next_lcc, next_call, int(primary["id"])),
    )


def _persist_read_extras(
    con: sqlite3.Connection,
    read_id: int,
    item: Mapping[str, Any],
    *,
    conflict_mode: str,
) -> None:
    row = con.execute(
        "SELECT review_dimensions, content_warnings, audio_minutes, "
        "exclude_from_recommendations, replacement_value, disposition_status, "
        "deaccessioned_at, disposal_proceeds "
        "FROM reads WHERE id=?",
        (read_id,),
    ).fetchone()
    if row is None:
        return

    existing_dims = parse_stored_review_dimensions(row["review_dimensions"])
    incoming_dims = item.get("review_dimensions") or {}
    if conflict_mode == "replace":
        next_dims = incoming_dims
    elif conflict_mode == "fill_missing":
        next_dims = existing_dims if existing_dims else incoming_dims
    else:
        next_dims = merge_review_dimensions(existing_dims, incoming_dims)
    serialized_dims = serialize_review_dimensions_for_storage(next_dims)

    next_cw = _pick_value(row["content_warnings"], item.get("content_warnings"), conflict_mode)
    existing_audio = row["audio_minutes"]
    incoming_audio = item.get("audio_minutes")
    if conflict_mode == "replace":
        next_audio = incoming_audio
    elif conflict_mode == "fill_missing":
        next_audio = existing_audio if existing_audio is not None else incoming_audio
    else:
        next_audio = incoming_audio if incoming_audio is not None else existing_audio

    existing_excl = bool(row["exclude_from_recommendations"])
    incoming_excl = bool(item.get("exclude_from_recommendations"))
    if conflict_mode == "replace":
        next_excl = 1 if incoming_excl else 0
    else:
        next_excl = 1 if (existing_excl or incoming_excl) else 0

    next_repl = _pick_value(row["replacement_value"], item.get("replacement_value"), conflict_mode)
    next_disp = _pick_value(
        row["disposition_status"], item.get("disposition_status"), conflict_mode
    )
    next_deacc = _pick_value(
        row["deaccessioned_at"], item.get("deaccessioned_at"), conflict_mode
    )
    next_proc = _pick_value(
        row["disposal_proceeds"], item.get("disposal_proceeds"), conflict_mode
    )

    con.execute(
        "UPDATE reads SET review_dimensions=?, content_warnings=?, audio_minutes=?, "
        "exclude_from_recommendations=?, replacement_value=?, disposition_status=?, "
        "deaccessioned_at=?, disposal_proceeds=? WHERE id=?",
        (
            serialized_dims,
            next_cw,
            next_audio,
            next_excl,
            next_repl,
            next_disp,
            next_deacc,
            next_proc,
            read_id,
        ),
    )

    _persist_classification(
        con,
        read_id=read_id,
        ddc=item.get("ddc"),
        lcc=item.get("lcc"),
        call_number=item.get("call_number"),
        conflict_mode=conflict_mode,
    )

    # Restore completions idempotently (and enrich format/narrator/audio/dimensions
    # on rows just created via upsert_import_batch)
    if _table_exists(con, "read_completions") and item.get("completions"):
        existing_comps = con.execute(
            "SELECT id, read_at, rating, review, book_format, narrator, "
            "audio_minutes, review_dimensions "
            "FROM read_completions WHERE read_id=?",
            (read_id,),
        ).fetchall()
        existing_comp_keys: set[tuple[Any, ...]] = set()
        existing_by_core: dict[tuple[Any, ...], list[sqlite3.Row]] = {}
        for r in existing_comps:
            full_key = (
                str(r["read_at"] or "").strip(),
                float(r["rating"]) if r["rating"] is not None else None,
                str(r["review"] or "").strip(),
                str(r["book_format"] or "").strip().lower(),
                str(r["narrator"] or "").strip(),
            )
            existing_comp_keys.add(full_key)
            core_key = (
                str(r["read_at"] or "").strip(),
                float(r["rating"]) if r["rating"] is not None else None,
                str(r["review"] or "").strip(),
            )
            existing_by_core.setdefault(core_key, []).append(r)

        for comp in item["completions"]:
            ckey = (
                str(comp.get("read_at") or "").strip(),
                float(comp["rating"]) if comp.get("rating") is not None else None,
                str(comp.get("review") or "").strip(),
                str(comp.get("book_format") or "").strip().lower(),
                str(comp.get("narrator") or "").strip(),
            )
            serialized_dims = serialize_review_dimensions_for_storage(
                comp.get("review_dimensions")
            )
            if ckey in existing_comp_keys:
                # Enrich audio_minutes / review_dimensions if missing on matching row
                core_key = ckey[:3]
                for existing_row in existing_by_core.get(core_key, ()):
                    if (
                        str(existing_row["book_format"] or "").strip().lower() == ckey[3]
                        and str(existing_row["narrator"] or "").strip() == ckey[4]
                    ):
                        updates: list[str] = []
                        params: list[Any] = []
                        if comp.get("audio_minutes") is not None and (
                            conflict_mode == "replace"
                            or existing_row["audio_minutes"] is None
                        ):
                            updates.append("audio_minutes=?")
                            params.append(comp.get("audio_minutes"))
                        if serialized_dims is not None and (
                            conflict_mode == "replace"
                            or not existing_row["review_dimensions"]
                        ):
                            updates.append("review_dimensions=?")
                            params.append(serialized_dims)
                        if updates:
                            params.append(int(existing_row["id"]))
                            con.execute(
                                f"UPDATE read_completions SET {', '.join(updates)} WHERE id=?",
                                params,
                            )
                        break
                continue

            # Check if upsert_import_batch created a bare completion with the same
            # (read_at, rating, review) but missing book_format/narrator
            core_key = ckey[:3]
            bare_match = next(
                (
                    r
                    for r in existing_by_core.get(core_key, ())
                    if not str(r["book_format"] or "").strip()
                    and not str(r["narrator"] or "").strip()
                ),
                None,
            )
            if bare_match is not None:
                con.execute(
                    "UPDATE read_completions "
                    "SET book_format=?, narrator=?, audio_minutes=?, review_dimensions=? "
                    "WHERE id=?",
                    (
                        comp.get("book_format"),
                        comp.get("narrator"),
                        comp.get("audio_minutes"),
                        serialized_dims,
                        int(bare_match["id"]),
                    ),
                )
                existing_comp_keys.add(ckey)
                continue

            existing_comp_keys.add(ckey)
            con.execute(
                "INSERT INTO read_completions "
                "(read_id, read_at, rating, review, source, created_at, "
                "book_format, narrator, audio_minutes, review_dimensions) "
                "VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?)",
                (
                    read_id,
                    comp.get("read_at"),
                    comp.get("rating"),
                    comp.get("review") or "",
                    comp.get("source") or BOOKWARD_JSON_SOURCE,
                    comp.get("created_at") or _utc_now_iso(),
                    comp.get("book_format"),
                    comp.get("narrator"),
                    comp.get("audio_minutes"),
                    serialized_dims,
                ),
            )

    # Restore quotes idempotently
    if _table_exists(con, "book_quotes") and item.get("quotes"):
        existing_quotes = con.execute(
            "SELECT quote_text, location_type, location_value "
            "FROM book_quotes WHERE read_id=?",
            (read_id,),
        ).fetchall()
        existing_quote_keys = {
            (
                normalize_quote_text(str(r["quote_text"] or "")),
                str(r["location_type"] or ""),
                str(r["location_value"] or "").casefold(),
            )
            for r in existing_quotes
        }
        now_iso = _utc_now_iso()
        for quote in item["quotes"]:
            qkey = (
                normalize_quote_text(quote["quote_text"]),
                str(quote.get("location_type") or ""),
                str(quote.get("location_value") or "").casefold(),
            )
            if qkey in existing_quote_keys:
                continue
            existing_quote_keys.add(qkey)
            con.execute(
                "INSERT INTO book_quotes "
                "(read_id, quote_text, location_type, location_value, note, "
                "created_at, updated_at, review_state, review_interval_days, "
                "review_count, next_review_at, last_reviewed_at) "
                "VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)",
                (
                    read_id,
                    quote["quote_text"],
                    quote.get("location_type"),
                    quote.get("location_value"),
                    quote.get("note") or "",
                    quote.get("created_at") or now_iso,
                    quote.get("updated_at") or now_iso,
                    quote.get("review_state") or "active",
                    max(0, int(quote.get("review_interval_days") or 0)),
                    max(0, int(quote.get("review_count") or 0)),
                    quote.get("next_review_at"),
                    quote.get("last_reviewed_at"),
                ),
            )

    # Restore awards idempotently
    if _table_exists(con, "book_awards") and item.get("awards"):
        for award in item["awards"]:
            try:
                create_book_award(
                    con,
                    read_id=read_id,
                    award_name=award["award_name"],
                    award_year=award.get("award_year"),
                    honor_level=award.get("honor_level"),
                    category=award.get("category") or "",
                )
            except ValueError:
                continue

    # Restore companion links idempotently
    if _table_exists(con, "book_companion_links") and item.get("companion_links"):
        for link in item["companion_links"]:
            try:
                create_book_companion_link(
                    con,
                    read_id=read_id,
                    title=link["title"],
                    url=link["url"],
                    note=link.get("note") or "",
                )
            except ValueError:
                continue

    # Restore active loan idempotently
    loan = item.get("active_loan")
    if loan and _table_exists(con, "book_loans"):
        existing_loans = fetch_active_loans_by_read_ids(con, [read_id])
        if not existing_loans.get(read_id) or conflict_mode != "fill_missing":
            try:
                upsert_active_loan(
                    con,
                    read_id=read_id,
                    direction=loan["direction"],
                    counterparty=loan["counterparty"],
                    loaned_at=loan.get("loaned_at"),
                    due_at=loan.get("due_at"),
                    note=loan.get("note") or "",
                    hold_status=loan.get("hold_status"),
                    queue_position=loan.get("queue_position"),
                    estimated_wait_days=loan.get("estimated_wait_days"),
                    pickup_expires_at=loan.get("pickup_expires_at"),
                )
            except ValueError:
                pass


def _persist_custom_field_definitions(
    con: sqlite3.Connection,
    definitions: Sequence[Mapping[str, Any]],
) -> dict[str, str]:
    """Upsert custom field definitions idempotently and return source_slug -> target_slug."""
    slug_map: dict[str, str] = {}
    if not definitions or not _table_exists(con, "custom_field_definitions"):
        return slug_map

    existing_defs = list_custom_field_definitions(con)
    by_slug = {d["slug"].lower(): d for d in existing_defs}
    by_label_type = {
        (d["label"].casefold(), d["field_type"]): d for d in existing_defs
    }
    now_iso = _utc_now_iso()

    for defn in definitions:
        src_slug = str(defn["slug"]).strip().lower()
        label = str(defn["label"])
        field_type = str(defn["field_type"])
        options = list(defn.get("options") or [])

        existing = by_slug.get(src_slug) or by_label_type.get(
            (label.casefold(), field_type)
        )
        if existing is not None:
            slug_map[src_slug] = str(existing["slug"])
            if existing["field_type"] == "select" and options:
                merged_opts = list(existing["options"])
                seen_opts = {o.casefold() for o in merged_opts}
                added = False
                for opt in options:
                    if opt.casefold() not in seen_opts:
                        merged_opts.append(opt)
                        seen_opts.add(opt.casefold())
                        added = True
                if added:
                    con.execute(
                        "UPDATE custom_field_definitions "
                        "SET options_json=?, updated_at=? WHERE id=?",
                        (
                            json.dumps(merged_opts, ensure_ascii=False),
                            now_iso,
                            int(existing["id"]),
                        ),
                    )
                    existing["options"] = merged_opts
            continue

        if len(existing_defs) >= MAX_CUSTOM_FIELD_DEFINITIONS:
            continue

        target_slug = src_slug
        if target_slug in by_slug:
            suffix = 2
            while f"{target_slug}_{suffix}" in by_slug:
                suffix += 1
            target_slug = f"{target_slug}_{suffix}"

        max_order_row = con.execute(
            "SELECT COALESCE(MAX(sort_order), -1) AS max_order FROM custom_field_definitions"
        ).fetchone()
        next_order = (
            int(max_order_row["max_order"]) if max_order_row is not None else -1
        ) + 1
        sort_order = (
            defn["sort_order"] if defn.get("sort_order") is not None else next_order
        )
        cursor = con.execute(
            "INSERT INTO custom_field_definitions "
            "(slug, label, field_type, options_json, sort_order, created_at, updated_at) "
            "VALUES (?, ?, ?, ?, ?, ?, ?)",
            (
                target_slug,
                label,
                field_type,
                json.dumps(options, ensure_ascii=False),
                int(sort_order),
                now_iso,
                now_iso,
            ),
        )
        created = {
            "id": int(cursor.lastrowid or 0),
            "slug": target_slug,
            "label": label,
            "field_type": field_type,
            "options": options,
            "sort_order": int(sort_order),
        }
        existing_defs.append(created)
        by_slug[target_slug.lower()] = created
        by_label_type[(label.casefold(), field_type)] = created
        slug_map[src_slug] = target_slug

    return slug_map


def _apply_custom_field_values(
    con: sqlite3.Connection,
    *,
    read_id: int | None = None,
    candidate_id: int | None = None,
    raw_values: Mapping[str, Any],
    slug_map: Mapping[str, str],
    conflict_mode: str,
) -> None:
    if not raw_values or not _table_exists(con, "book_custom_field_values"):
        return
    remapped: dict[str, Any] = {}
    for raw_slug, val in raw_values.items():
        target_slug = slug_map.get(str(raw_slug).strip().lower(), str(raw_slug).strip())
        remapped[target_slug] = val
    if conflict_mode == "fill_missing":
        existing = get_book_custom_field_values(
            con, read_id=read_id, candidate_id=candidate_id
        )
        remapped = {k: v for k, v in remapped.items() if k not in existing}
    if not remapped:
        return
    for slug, val in remapped.items():
        try:
            set_book_custom_field_values(
                con,
                read_id=read_id,
                candidate_id=candidate_id,
                values={slug: val},
            )
        except ValueError:
            continue


def _upsert_candidate_record(
    con: sqlite3.Connection,
    item: Mapping[str, Any],
    *,
    is_decision: bool,
    conflict_mode: str,
) -> int:
    title = str(item["title"])
    author = str(item["author"])
    norm_key = normalize_key(title, author)
    isbn = str(item.get("isbn") or "")
    isbn13, isbn10 = isbn_parts(isbn) if isbn else ("", "")

    existing = con.execute(
        "SELECT * FROM candidates WHERE normalized_key=?",
        (norm_key,),
    ).fetchone()
    if existing is None and isbn13:
        existing = con.execute(
            "SELECT * FROM candidates WHERE isbn13=?",
            (isbn13,),
        ).fetchone()
    if existing is None and isbn10:
        existing = con.execute(
            "SELECT * FROM candidates WHERE isbn10=?",
            (isbn10,),
        ).fetchone()

    tags_list = normalize_personal_tags(item.get("tags") or [])
    moods_list = parse_stored_moods(item.get("moods"))

    if existing is None:
        tags_json = json.dumps(tags_list, ensure_ascii=False)
        moods_json = serialize_moods_for_storage(moods_list)
        cursor = con.execute(
            "INSERT INTO candidates ("
            "title, author, status, normalized_key, source_url, release_date, "
            "isbn13, isbn10, note, content_warnings, tags, page_count, audio_minutes, "
            "shortlist_position, owned, book_format, narrator, translator, "
            "original_language, country, defer_until, defer_return_status, "
            "dnf_reason, affects_taste, moods, pace, shelf_location, "
            "acquisition_source, acquired_at, purchase_price, replacement_value, "
            "recommended_by, copy_condition, inventory_status, last_verified_at, "
            "disposition_status, deaccessioned_at, disposal_proceeds"
            ") VALUES ("
            "?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, "
            "?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?"
            ")",
            (
                title,
                author,
                item["status"],
                norm_key,
                item.get("source_url") or "",
                item.get("release_date"),
                isbn13 or "",
                isbn10 or "",
                item.get("note") or "",
                item.get("content_warnings"),
                tags_json,
                item.get("page_count"),
                item.get("audio_minutes"),
                item.get("shortlist_position"),
                1 if item.get("owned") else 0,
                item.get("book_format"),
                item.get("narrator"),
                item.get("translator"),
                item.get("original_language"),
                item.get("country"),
                item.get("defer_until"),
                item.get("defer_return_status"),
                item.get("dnf_reason"),
                (
                    (1 if item["affects_taste"] else 0)
                    if item.get("affects_taste") is not None
                    else None
                ),
                moods_json,
                item.get("pace"),
                item.get("shelf_location"),
                item.get("acquisition_source"),
                item.get("acquired_at"),
                item.get("purchase_price"),
                item.get("replacement_value"),
                item.get("recommended_by"),
                item.get("copy_condition"),
                item.get("inventory_status"),
                item.get("last_verified_at"),
                item.get("disposition_status"),
                item.get("deaccessioned_at"),
                item.get("disposal_proceeds"),
            ),
        )
        candidate_id = int(cursor.lastrowid or 0)
    else:
        candidate_id = int(existing["id"])
        existing_tags = parse_stored_personal_tags(existing["tags"])
        if conflict_mode == "replace":
            next_tags = tags_list
        elif conflict_mode == "fill_missing":
            next_tags = existing_tags if existing_tags else tags_list
        else:
            seen_t = {t.casefold() for t in existing_tags}
            next_tags = list(existing_tags) + [
                t for t in tags_list if t.casefold() not in seen_t
            ]
        existing_moods = parse_stored_moods(existing["moods"])
        if conflict_mode == "replace":
            next_moods = moods_list
        elif conflict_mode == "fill_missing":
            next_moods = existing_moods if existing_moods else moods_list
        else:
            next_moods = merge_moods(existing_moods, moods_list)

        next_status = (
            item["status"]
            if conflict_mode == "replace"
            or existing["status"] in ("new", "", None)
            or (conflict_mode == "merge" and item["status"])
            else existing["status"]
        )
        next_owned = (
            (1 if item.get("owned") else 0)
            if conflict_mode == "replace"
            else (1 if (bool(existing["owned"]) or bool(item.get("owned"))) else 0)
        )
        con.execute(
            "UPDATE candidates SET "
            "status=?, source_url=?, release_date=?, isbn13=?, isbn10=?, note=?, "
            "content_warnings=?, tags=?, page_count=?, audio_minutes=?, "
            "shortlist_position=?, owned=?, book_format=?, narrator=?, translator=?, "
            "original_language=?, country=?, defer_until=?, defer_return_status=?, "
            "dnf_reason=?, affects_taste=?, moods=?, pace=?, shelf_location=?, "
            "acquisition_source=?, acquired_at=?, purchase_price=?, replacement_value=?, "
            "recommended_by=?, copy_condition=?, inventory_status=?, last_verified_at=?, "
            "disposition_status=?, deaccessioned_at=?, disposal_proceeds=?, "
            "updated_at=CURRENT_TIMESTAMP "
            "WHERE id=?",
            (
                next_status,
                _pick_value(existing["source_url"], item.get("source_url"), conflict_mode)
                or "",
                _pick_value(
                    existing["release_date"], item.get("release_date"), conflict_mode
                ),
                _pick_value(existing["isbn13"], isbn13 or "", conflict_mode) or "",
                _pick_value(existing["isbn10"], isbn10 or "", conflict_mode) or "",
                _pick_value(existing["note"], item.get("note"), conflict_mode) or "",
                _pick_value(
                    existing["content_warnings"],
                    item.get("content_warnings"),
                    conflict_mode,
                ),
                json.dumps(next_tags, ensure_ascii=False),
                _pick_value(existing["page_count"], item.get("page_count"), conflict_mode),
                _pick_value(
                    existing["audio_minutes"], item.get("audio_minutes"), conflict_mode
                ),
                _pick_value(
                    existing["shortlist_position"],
                    item.get("shortlist_position"),
                    conflict_mode,
                ),
                next_owned,
                _pick_value(existing["book_format"], item.get("book_format"), conflict_mode),
                _pick_value(existing["narrator"], item.get("narrator"), conflict_mode),
                _pick_value(existing["translator"], item.get("translator"), conflict_mode),
                _pick_value(
                    existing["original_language"],
                    item.get("original_language"),
                    conflict_mode,
                ),
                _pick_value(existing["country"], item.get("country"), conflict_mode),
                _pick_value(existing["defer_until"], item.get("defer_until"), conflict_mode),
                _pick_value(
                    existing["defer_return_status"],
                    item.get("defer_return_status"),
                    conflict_mode,
                ),
                _pick_value(existing["dnf_reason"], item.get("dnf_reason"), conflict_mode),
                (
                    (1 if item["affects_taste"] else 0)
                    if item.get("affects_taste") is not None
                    and (conflict_mode != "fill_missing" or existing["affects_taste"] is None)
                    else existing["affects_taste"]
                ),
                serialize_moods_for_storage(next_moods),
                _pick_value(existing["pace"], item.get("pace"), conflict_mode),
                _pick_value(
                    existing["shelf_location"], item.get("shelf_location"), conflict_mode
                ),
                _pick_value(
                    existing["acquisition_source"],
                    item.get("acquisition_source"),
                    conflict_mode,
                ),
                _pick_value(existing["acquired_at"], item.get("acquired_at"), conflict_mode),
                _pick_value(
                    existing["purchase_price"], item.get("purchase_price"), conflict_mode
                ),
                _pick_value(
                    existing["replacement_value"],
                    item.get("replacement_value"),
                    conflict_mode,
                ),
                _pick_value(
                    existing["recommended_by"], item.get("recommended_by"), conflict_mode
                ),
                _pick_value(
                    existing["copy_condition"], item.get("copy_condition"), conflict_mode
                ),
                _pick_value(
                    existing["inventory_status"],
                    item.get("inventory_status"),
                    conflict_mode,
                ),
                _pick_value(
                    existing["last_verified_at"],
                    item.get("last_verified_at"),
                    conflict_mode,
                ),
                _pick_value(
                    existing["disposition_status"],
                    item.get("disposition_status"),
                    conflict_mode,
                ),
                _pick_value(
                    existing["deaccessioned_at"],
                    item.get("deaccessioned_at"),
                    conflict_mode,
                ),
                _pick_value(
                    existing["disposal_proceeds"],
                    item.get("disposal_proceeds"),
                    conflict_mode,
                ),
                candidate_id,
            ),
        )

    if is_decision:
        action = {
            "rejected": "reject",
            "dnf": "dnf",
            "maybe_later": "maybe_later",
        }.get(str(item["status"]), "reject")
        existing_fb = con.execute(
            "SELECT id FROM feedback WHERE candidate_id=? AND action=? AND undone_at IS NULL",
            (candidate_id, action),
        ).fetchone()
        if existing_fb is None:
            con.execute(
                "INSERT INTO feedback (candidate_id, action, created_at, dnf_reason, affects_taste) "
                "VALUES (?, ?, ?, ?, ?)",
                (
                    candidate_id,
                    action,
                    item.get("decision_at") or _utc_now_iso(),
                    item.get("dnf_reason"),
                    (
                        (1 if item["affects_taste"] else 0)
                        if item.get("affects_taste") is not None
                        else None
                    ),
                ),
            )

    _persist_classification(
        con,
        candidate_id=candidate_id,
        ddc=item.get("ddc"),
        lcc=item.get("lcc"),
        call_number=item.get("call_number"),
        conflict_mode=conflict_mode,
    )

    if _table_exists(con, "book_awards") and item.get("awards"):
        for award in item["awards"]:
            try:
                create_book_award(
                    con,
                    candidate_id=candidate_id,
                    award_name=award["award_name"],
                    award_year=award.get("award_year"),
                    honor_level=award.get("honor_level"),
                    category=award.get("category") or "",
                )
            except ValueError:
                continue

    if _table_exists(con, "book_companion_links") and item.get("companion_links"):
        for link in item["companion_links"]:
            try:
                create_book_companion_link(
                    con,
                    candidate_id=candidate_id,
                    title=link["title"],
                    url=link["url"],
                    note=link.get("note") or "",
                )
            except ValueError:
                continue

    loan = item.get("active_loan")
    if loan and _table_exists(con, "book_loans"):
        existing_loans = fetch_active_loans_by_candidate_ids(con, [candidate_id])
        if not existing_loans.get(candidate_id) or conflict_mode != "fill_missing":
            try:
                upsert_active_loan(
                    con,
                    candidate_id=candidate_id,
                    direction=loan["direction"],
                    counterparty=loan["counterparty"],
                    loaned_at=loan.get("loaned_at"),
                    due_at=loan.get("due_at"),
                    note=loan.get("note") or "",
                    hold_status=loan.get("hold_status"),
                    queue_position=loan.get("queue_position"),
                    estimated_wait_days=loan.get("estimated_wait_days"),
                    pickup_expires_at=loan.get("pickup_expires_at"),
                )
            except ValueError:
                pass

    return candidate_id


def persist_bookward_json_collections(
    con: sqlite3.Connection,
    data: Mapping[str, Any],
    *,
    conflict_mode: str = "merge",
    batch_yield: Callable[[], None] | None = None,
) -> None:
    """Persist all Bookward JSON structured collections inside an active SQLite transaction."""
    resolver = _BookReferenceResolver(con)

    # 1. Custom field definitions first so book custom field values can reference them
    slug_map = _persist_custom_field_definitions(
        con, data.get("custom_field_definitions") or ()
    )

    # 2. Enrich already-persisted reads with extra columns, completions, quotes, awards, links, loans, custom fields
    for idx, item in enumerate(data.get("reads") or (), start=1):
        if batch_yield is not None and idx % 25 == 0:
            batch_yield()
        read_id = resolver.resolve_read_id(
            {
                "bookward_id": item.get("bookward_id"),
                "isbn": item.get("isbn"),
                "title": item.get("title"),
                "author": item.get("author"),
            }
        )
        if read_id is None:
            continue
        resolver.register_imported_read(
            read_id,
            title=str(item.get("title") or ""),
            author=str(item.get("author") or ""),
            isbn=str(item.get("isbn") or ""),
            source_bookward_id=item.get("bookward_id"),
        )
        _persist_read_extras(con, read_id, item, conflict_mode=conflict_mode)
        _apply_custom_field_values(
            con,
            read_id=read_id,
            raw_values=item.get("custom_fields") or {},
            slug_map=slug_map,
            conflict_mode=conflict_mode,
        )

    # 3. Shortlist candidates
    for idx, item in enumerate(data.get("shortlist") or (), start=1):
        if batch_yield is not None and idx % 25 == 0:
            batch_yield()
        cid = _upsert_candidate_record(
            con, item, is_decision=False, conflict_mode=conflict_mode
        )
        resolver.register_imported_candidate(
            cid,
            title=str(item["title"]),
            author=str(item["author"]),
            isbn=str(item.get("isbn") or ""),
            source_bookward_id=item.get("bookward_id"),
        )
        _apply_custom_field_values(
            con,
            candidate_id=cid,
            raw_values=item.get("custom_fields") or {},
            slug_map=slug_map,
            conflict_mode=conflict_mode,
        )

    # 4. Decision candidates + active feedback rows
    for idx, item in enumerate(data.get("decisions") or (), start=1):
        if batch_yield is not None and idx % 25 == 0:
            batch_yield()
        cid = _upsert_candidate_record(
            con, item, is_decision=True, conflict_mode=conflict_mode
        )
        resolver.register_imported_candidate(
            cid,
            title=str(item["title"]),
            author=str(item["author"]),
            isbn=str(item.get("isbn") or ""),
            source_bookward_id=item.get("bookward_id"),
        )
        _apply_custom_field_values(
            con,
            candidate_id=cid,
            raw_values=item.get("custom_fields") or {},
            slug_map=slug_map,
            conflict_mode=conflict_mode,
        )

    # 5. Book components (deduplicated across nested and top-level entries)
    if _table_exists(con, "book_components"):
        for idx, comp in enumerate(data.get("book_components") or (), start=1):
            if batch_yield is not None and idx % 25 == 0:
                batch_yield()
            cand_id, read_id = resolver.resolve(comp["book"])
            if cand_id is None and read_id is None:
                continue
            existing_comps = (
                fetch_components_by_read_ids(con, [read_id]).get(read_id, [])
                if read_id is not None
                else fetch_components_by_candidate_ids(con, [cand_id]).get(cand_id, [])
                if cand_id is not None
                else []
            )
            target_key = component_dedupe_key(comp)
            matched_comp = next(
                (ec for ec in existing_comps if component_dedupe_key(ec) == target_key),
                None,
            )
            if matched_comp is not None:
                if conflict_mode == "replace":
                    con.execute(
                        "UPDATE book_components SET position=?, is_read=?, completed_at=?, "
                        "rating=?, note=?, updated_at=CURRENT_TIMESTAMP WHERE id=?",
                        (
                            int(comp["position"]),
                            1 if comp["is_read"] else 0,
                            comp.get("completed_at"),
                            comp.get("rating"),
                            comp.get("note") or "",
                            int(matched_comp["id"]),
                        ),
                    )
                else:
                    merge_component_metadata_if_compatible(
                        con, int(matched_comp["id"]), comp
                    )
                continue

            next_pos = (
                max((int(ec["position"]) for ec in existing_comps), default=0) + 1
            )
            con.execute(
                "INSERT INTO book_components "
                "(candidate_id, read_id, position, title, component_type, is_read, "
                "completed_at, rating, note) "
                "VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?)",
                (
                    cand_id,
                    read_id,
                    next_pos,
                    comp["title"],
                    comp.get("component_type"),
                    1 if comp["is_read"] else 0,
                    comp.get("completed_at"),
                    comp.get("rating"),
                    comp.get("note") or "",
                ),
            )

    # 6. Custom lists (manual + smart)
    if _table_exists(con, "custom_lists"):
        for idx, list_entry in enumerate(data.get("lists") or (), start=1):
            if batch_yield is not None and idx % 25 == 0:
                batch_yield()
            existing_list = con.execute(
                "SELECT id, description, list_kind, rules_json FROM custom_lists "
                "WHERE name = ? COLLATE NOCASE",
                (list_entry["name"],),
            ).fetchone()
            if existing_list is None:
                created = create_custom_list_in_connection(
                    con,
                    list_entry["name"],
                    list_entry["description"],
                    list_kind=list_entry["list_kind"],
                    rules=list_entry["rules"],
                )
                list_id = int(created["id"])
                effective_kind = str(created["list_kind"])
            else:
                list_id = int(existing_list["id"])
                effective_kind = str(existing_list["list_kind"] or "manual")
                if conflict_mode != "fill_missing" or not str(
                    existing_list["description"] or ""
                ).strip():
                    try:
                        update_custom_list_in_connection(
                            con,
                            list_id,
                            description=list_entry["description"],
                            rules=(
                                list_entry["rules"]
                                if effective_kind == "smart"
                                and list_entry["list_kind"] == "smart"
                                else None
                            ),
                        )
                    except ValueError:
                        pass

            if effective_kind == "manual" and list_entry.get("items"):
                for litem in list_entry["items"]:
                    cand_id, read_id = resolver.resolve(litem)
                    if cand_id is None and read_id is None:
                        continue
                    dup = (
                        con.execute(
                            "SELECT id, note FROM custom_list_items "
                            "WHERE list_id=? AND read_id=?",
                            (list_id, read_id),
                        ).fetchone()
                        if read_id is not None
                        else con.execute(
                            "SELECT id, note FROM custom_list_items "
                            "WHERE list_id=? AND candidate_id=?",
                            (list_id, cand_id),
                        ).fetchone()
                    )
                    if dup is not None:
                        if litem.get("note") and (
                            conflict_mode == "replace"
                            or not str(dup["note"] or "").strip()
                        ):
                            con.execute(
                                "UPDATE custom_list_items SET note=?, "
                                "updated_at=CURRENT_TIMESTAMP WHERE id=?",
                                (litem["note"], int(dup["id"])),
                            )
                        continue
                    try:
                        add_custom_list_item_in_connection(
                            con,
                            list_id,
                            candidate_id=cand_id,
                            read_id=read_id,
                            note=litem.get("note") or "",
                        )
                    except ValueError:
                        continue

    # 7. Book relationships
    if _table_exists(con, "book_relationships"):
        for idx, rel in enumerate(data.get("book_relationships") or (), start=1):
            if batch_yield is not None and idx % 25 == 0:
                batch_yield()
            src_cand, src_read = resolver.resolve(rel["source"])
            tgt_cand, tgt_read = resolver.resolve(rel["target"])
            if (src_cand is None and src_read is None) or (
                tgt_cand is None and tgt_read is None
            ):
                continue
            if (src_cand is not None and src_cand == tgt_cand) or (
                src_read is not None and src_read == tgt_read
            ):
                continue
            existing_rel = _find_existing_relationship(
                con,
                exclude_id=0,
                source_candidate_id=src_cand,
                source_read_id=src_read,
                target_candidate_id=tgt_cand,
                target_read_id=tgt_read,
                relationship_type=rel["relationship_type"],
            )
            if existing_rel is not None:
                if rel.get("note") and (
                    conflict_mode == "replace"
                    or not str(existing_rel["note"] or "").strip()
                ):
                    con.execute(
                        "UPDATE book_relationships SET note=?, "
                        "updated_at=CURRENT_TIMESTAMP WHERE id=?",
                        (rel["note"], int(existing_rel["id"])),
                    )
                continue
            try:
                create_book_relationship_in_connection(
                    con,
                    source_candidate_id=src_cand,
                    source_read_id=src_read,
                    target_candidate_id=tgt_cand,
                    target_read_id=tgt_read,
                    relationship_type=rel["relationship_type"],
                    note=rel.get("note") or "",
                )
            except ValueError:
                continue

    # 8. Reading challenges and prompts
    if _table_exists(con, "reading_challenges") and _table_exists(
        con, "reading_challenge_prompts"
    ):
        for idx, challenge in enumerate(data.get("challenges") or (), start=1):
            if batch_yield is not None and idx % 25 == 0:
                batch_yield()
            existing_ch = con.execute(
                "SELECT id, description, archived FROM reading_challenges "
                "WHERE LOWER(title)=LOWER(?) AND COALESCE(year, '')=COALESCE(?, '') "
                "AND layout_mode=?",
                (
                    challenge["title"],
                    challenge.get("year") or "",
                    challenge["layout_mode"],
                ),
            ).fetchone()
            if existing_ch is None:
                cursor = con.execute(
                    "INSERT INTO reading_challenges "
                    "(title, year, description, archived, layout_mode, grid_size, free_center) "
                    "VALUES (?, ?, ?, ?, ?, ?, ?)",
                    (
                        challenge["title"],
                        challenge.get("year"),
                        challenge.get("description") or "",
                        1 if challenge.get("archived") else 0,
                        challenge["layout_mode"],
                        challenge.get("grid_size"),
                        1 if challenge.get("free_center") else 0,
                    ),
                )
                challenge_id = int(cursor.lastrowid or 0)
            else:
                challenge_id = int(existing_ch["id"])
                if conflict_mode == "replace" or (
                    challenge.get("description")
                    and not str(existing_ch["description"] or "").strip()
                ):
                    con.execute(
                        "UPDATE reading_challenges SET description=?, archived=?, "
                        "updated_at=CURRENT_TIMESTAMP WHERE id=?",
                        (
                            challenge.get("description") or "",
                            1 if challenge.get("archived") else 0,
                            challenge_id,
                        ),
                    )

            existing_prompts = con.execute(
                "SELECT id, title, position, candidate_id, read_id "
                "FROM reading_challenge_prompts WHERE challenge_id=?",
                (challenge_id,),
            ).fetchall()
            prompts_by_pos_title = {
                (int(r["position"]), str(r["title"] or "").casefold()): r
                for r in existing_prompts
            }
            prompts_by_pos = {int(r["position"]): r for r in existing_prompts}

            for prompt in challenge.get("prompts") or ():
                planned_cid = (
                    resolver.resolve_candidate_id(prompt["planned_book"])
                    if prompt.get("planned_book")
                    else None
                )
                completed_rid = (
                    resolver.resolve_read_id(prompt["completed_book"])
                    if prompt.get("completed_book")
                    else None
                )
                pos = int(prompt["position"])
                existing_p = prompts_by_pos_title.get(
                    (pos, str(prompt["title"]).casefold())
                )
                if existing_p is None and challenge["layout_mode"] == "bingo":
                    existing_p = prompts_by_pos.get(pos)
                if existing_p is not None:
                    next_cid = (
                        planned_cid
                        if conflict_mode == "replace"
                        or (existing_p["candidate_id"] is None and planned_cid is not None)
                        else existing_p["candidate_id"]
                    )
                    next_rid = (
                        completed_rid
                        if conflict_mode == "replace"
                        or (existing_p["read_id"] is None and completed_rid is not None)
                        else existing_p["read_id"]
                    )
                    con.execute(
                        "UPDATE reading_challenge_prompts "
                        "SET candidate_id=?, read_id=?, updated_at=CURRENT_TIMESTAMP "
                        "WHERE id=?",
                        (next_cid, next_rid, int(existing_p["id"])),
                    )
                    continue

                con.execute(
                    "INSERT INTO reading_challenge_prompts "
                    "(challenge_id, title, position, is_free_space, target_title, "
                    "target_author, target_isbn, target_work_id, candidate_id, read_id) "
                    "VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?)",
                    (
                        challenge_id,
                        prompt["title"],
                        pos,
                        1 if prompt.get("is_free_space") else 0,
                        prompt.get("target_title"),
                        prompt.get("target_author"),
                        prompt.get("target_isbn"),
                        prompt.get("target_work_id"),
                        planned_cid,
                        completed_rid,
                    ),
                )
