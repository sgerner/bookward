"""Stdlib CSV, JSON, HTML, and Markdown ZIP library export for the active Bookward profile."""

from __future__ import annotations

import csv
import html
import io
import json
import re
import unicodedata
import zipfile
from collections.abc import Mapping
from datetime import UTC, datetime
from typing import Any

from .book_awards import (
    fetch_awards_by_candidate_ids,
    fetch_awards_by_read_ids,
    format_award_display,
    format_awards_for_csv,
)
from .book_companion_links import (
    fetch_companion_links_by_candidate_ids,
    fetch_companion_links_by_read_ids,
)
from .book_components import (
    fetch_components_by_candidate_ids,
    fetch_components_by_read_ids,
)
from .book_copies import (
    fetch_copies_by_candidate_ids,
    fetch_copies_by_read_ids,
)
from .book_format import normalize_book_format
from .book_quotes import format_quote_location, format_quotes_for_csv
from .call_numbers import (
    normalize_ddc,
    normalize_lcc,
    resolve_effective_classification,
)
from .custom_fields import (
    fetch_custom_field_values_map,
    format_custom_field_export_value,
    list_custom_field_definitions,
)
from .custom_lists import (
    get_custom_list_detail_in_connection,
    parse_stored_smart_list_rules,
)
from .database import (
    connect,
    fetch_book_quotes_map,
    fetch_read_completions_map,
    normalize_contributor_credit,
)
from .dnf_reasons import normalize_dnf_reason, normalize_stored_affects_taste
from .book_loans import (
    fetch_active_loans_by_candidate_ids,
    fetch_active_loans_by_read_ids,
)
from .event_reversals import active_rejected_candidate_sql, feedback_active_sql
from .mood_pace import normalize_pace, parse_stored_moods
from .personal_tags import parse_stored_personal_tags
from .review_dimensions import (
    REVIEW_DIMENSION_LABELS,
    VALID_REVIEW_DIMENSIONS,
    parse_stored_review_dimensions,
)
from .reading_challenges import build_challenges_export_payload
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

LIBRARY_EXPORT_SCHEMA_VERSION = 1

LIBRARY_CSV_HEADERS: tuple[str, ...] = (
    "Title",
    "Author",
    "Narrator",
    "Translator",
    "Original Language",
    "Country",
    "Rating",
    "Status",
    "Date Read",
    "ISBN",
    "Tags",
    "Review",
    "Note",
    "Content Warnings",
    "Page Count",
    "Audio Minutes",
    "Read Count",
    "Shortlist Position",
    "Exclude From Recommendations",
    "Source",
    "Updated At",
    "Bookward ID",
    "Owned",
    "Format",
    "Quote Count",
    "Quotes",
    "DNF Reason",
    "DNF Affects Taste",
    "Lists",
    "List Notes",
    "Loan Direction",
    "Loan Counterparty",
    "Loaned At",
    "Loan Due At",
    "Loan Note",
    "Hold Status",
    "Hold Queue Position",
    "Hold Estimated Wait Days",
    "Hold Pickup Expires At",
    "Shelf Location",
    "Acquisition Source",
    "Acquired At",
    "Purchase Price",
    "Recommended By",
    "Copy Condition",
    "Inventory Status",
    "Last Verified At",
    "DDC",
    "LCC",
    "Call Number",
    "Moods",
    "Pace",
    "Awards",
    "Replacement Value",
    "Disposition Status",
    "Deaccessioned At",
    "Disposal Proceeds",
)

_FORMULA_PREFIXES: tuple[str, ...] = ("=", "+", "-", "@", "\t", "\r")


def neutralize_csv_cell(value: str) -> str:
    """Prefix spreadsheet formula trigger characters with a leading single quote."""
    if value and value.startswith(_FORMULA_PREFIXES):
        return f"'{value}"
    return value


def library_export_filename(fmt: str, *, now: datetime | None = None) -> str:
    """Build a UTC-dated download filename for the requested export format."""
    timestamp = (now or datetime.now(UTC)).astimezone(UTC)
    return f"bookward-library-{timestamp.strftime('%Y-%m-%d')}.{fmt}"


def _normalize_rating(raw: Any) -> int | float | None:
    if raw is None or isinstance(raw, bool):
        return None
    try:
        numeric = float(raw)
    except (TypeError, ValueError):
        return None
    if numeric != numeric or numeric <= 0:
        return None
    return int(numeric) if numeric.is_integer() else numeric


def _normalize_positive_int(raw: Any) -> int | None:
    if raw is None or isinstance(raw, bool):
        return None
    try:
        value = int(raw)
    except (TypeError, ValueError):
        return None
    return value if value > 0 else None


def _clean_optional_str(raw: Any) -> str | None:
    if raw is None:
        return None
    text = str(raw).strip()
    return text or None


def _preferred_isbn(isbn13: Any, isbn10: Any) -> str | None:
    return _clean_optional_str(isbn13) or _clean_optional_str(isbn10)


def _format_number(value: int | float | None) -> str:
    if value is None:
        return ""
    return str(value)


def _format_export_active_loan(loan: Mapping[str, Any] | None) -> dict[str, Any] | None:
    if not loan:
        return None
    direction = str(loan.get("direction") or "")
    exported: dict[str, Any] = {
        "direction": direction,
        "counterparty": str(loan.get("counterparty") or ""),
        "loaned_at": str(loan.get("loaned_at") or ""),
        "due_at": _clean_optional_str(loan.get("due_at")),
        "note": str(loan.get("note") or ""),
    }
    if (
        direction == "hold"
        or loan.get("hold_status") is not None
        or loan.get("queue_position") is not None
        or loan.get("estimated_wait_days") is not None
        or loan.get("pickup_expires_at") is not None
    ):
        exported["hold_status"] = _clean_optional_str(loan.get("hold_status"))
        exported["queue_position"] = _normalize_positive_int(loan.get("queue_position"))
        wait_days = loan.get("estimated_wait_days")
        exported["estimated_wait_days"] = (
            int(wait_days)
            if isinstance(wait_days, int) and not isinstance(wait_days, bool) and wait_days >= 0
            else None
        )
        exported["pickup_expires_at"] = _clean_optional_str(loan.get("pickup_expires_at"))
    return exported


def _format_export_awards(
    awards: list[dict[str, Any]] | tuple[dict[str, Any], ...] | None,
) -> list[dict[str, Any]]:
    if not awards:
        return []
    formatted: list[dict[str, Any]] = []
    for award in awards:
        if not isinstance(award, Mapping):
            continue
        name = _clean_optional_str(award.get("award_name"))
        if not name:
            continue
        raw_year = award.get("award_year")
        year = (
            int(raw_year)
            if isinstance(raw_year, int) and not isinstance(raw_year, bool)
            else None
        )
        formatted.append(
            {
                "award_name": name,
                "award_year": year,
                "honor_level": str(award.get("honor_level") or ""),
                "category": str(award.get("category") or ""),
            }
        )
    return formatted


def _format_export_companion_links(
    links: list[dict[str, Any]] | tuple[dict[str, Any], ...] | None,
) -> list[dict[str, Any]]:
    if not links:
        return []
    formatted: list[dict[str, Any]] = []
    for link in links:
        if not isinstance(link, Mapping):
            continue
        title = _clean_optional_str(link.get("title"))
        url = _clean_optional_str(link.get("url"))
        if not title or not url:
            continue
        formatted.append(
            {
                "title": title,
                "url": url,
                "note": str(link.get("note") or ""),
            }
        )
    return formatted


def _format_export_components(
    components: list[dict[str, Any]] | tuple[dict[str, Any], ...] | None,
) -> list[dict[str, Any]]:
    if not components:
        return []
    formatted: list[dict[str, Any]] = []
    for component in components:
        if not isinstance(component, Mapping):
            continue
        title = _clean_optional_str(component.get("title"))
        if not title:
            continue
        formatted.append(
            {
                "position": _normalize_positive_int(component.get("position")) or 1,
                "title": title,
                "component_type": _clean_optional_str(component.get("component_type")),
                "is_read": bool(component.get("is_read")),
                "completed_at": _clean_optional_str(component.get("completed_at")),
                "rating": _normalize_rating(component.get("rating")),
                "note": str(component.get("note") or ""),
                "created_at": str(component.get("created_at") or ""),
                "updated_at": str(component.get("updated_at") or ""),
            }
        )
    return formatted


def _csv_loan_cells(
    loan: Mapping[str, Any] | None,
) -> tuple[str, str, str, str, str, str, str, str, str]:
    if not loan:
        return ("", "", "", "", "", "", "", "", "")
    return (
        neutralize_csv_cell(str(loan.get("direction") or "")),
        neutralize_csv_cell(str(loan.get("counterparty") or "")),
        neutralize_csv_cell(str(loan.get("loaned_at") or "")),
        neutralize_csv_cell(str(loan.get("due_at") or "")),
        neutralize_csv_cell(str(loan.get("note") or "")),
        neutralize_csv_cell(str(loan.get("hold_status") or "")),
        _format_number(loan.get("queue_position")),
        _format_number(loan.get("estimated_wait_days")),
        neutralize_csv_cell(str(loan.get("pickup_expires_at") or "")),
    )


def build_library_export_payload(*, now: datetime | None = None) -> dict[str, Any]:
    """Serialize reading history, shortlist, and past decisions for the active profile."""
    exported_at = (
        (now or datetime.now(UTC))
        .astimezone(UTC)
        .replace(microsecond=0)
        .isoformat()
        .replace("+00:00", "Z")
    )

    with connect() as con:
        read_rows = con.execute(
            "SELECT id, title, author, rating, read_at, isbn, review, review_dimensions, tags, "
            "content_warnings, page_count, audio_minutes, source, exclude_from_recommendations, is_favorite, created_at, "
            "owned, book_format, narrator, translator, original_language, country, "
            "shelf_location, acquisition_source, acquired_at, purchase_price, replacement_value, recommended_by, "
            "copy_condition, inventory_status, last_verified_at, disposition_status, deaccessioned_at, disposal_proceeds, moods, pace "
            "FROM reads "
            "ORDER BY "
            "CASE WHEN read_at IS NULL OR TRIM(read_at) = '' THEN 1 ELSE 0 END ASC, "
            "read_at DESC, created_at DESC, id DESC"
        ).fetchall()

        read_ids = [int(item["id"]) for item in read_rows]
        completions_map = fetch_read_completions_map(con, read_ids) if read_ids else {}
        quotes_map = fetch_book_quotes_map(con, read_ids) if read_ids else {}

        lists_payload: list[dict[str, Any]] = []
        read_list_memberships: dict[int, list[dict[str, Any]]] = {}
        candidate_list_memberships: dict[int, list[dict[str, Any]]] = {}
        has_custom_lists = (
            con.execute(
                "SELECT 1 FROM sqlite_master WHERE type='table' AND name='custom_lists'"
            ).fetchone()
            is not None
        )
        if has_custom_lists:
            list_rows = con.execute(
                "SELECT id, name, description, list_kind, rules_json, created_at, updated_at "
                "FROM custom_lists ORDER BY LOWER(name) ASC, id ASC"
            ).fetchall()
            list_item_rows = con.execute(
                "SELECT i.list_id, i.candidate_id, i.read_id, i.position, i.note, "
                "i.created_at, i.updated_at, "
                "c.title AS candidate_title, c.author AS candidate_author, "
                "c.status AS candidate_status, c.isbn13 AS candidate_isbn13, "
                "c.isbn10 AS candidate_isbn10, "
                "r.title AS read_title, r.author AS read_author, r.isbn AS read_isbn "
                "FROM custom_list_items i "
                "LEFT JOIN candidates c ON c.id = i.candidate_id "
                "LEFT JOIN reads r ON r.id = i.read_id "
                "ORDER BY i.list_id ASC, i.position ASC, i.id ASC"
            ).fetchall()
            # Smart lists have no stored items: evaluate them as the app does.
            smart_rules: dict[int, dict[str, Any]] = {}
            for lrow in list_rows:
                if lrow["list_kind"] != "smart":
                    continue
                lid = int(lrow["id"])
                smart_rules[lid] = parse_stored_smart_list_rules(lrow["rules_json"])
                list_item_rows.extend(
                    {
                        "list_id": lid,
                        "candidate_id": item["candidate_id"],
                        "read_id": item["read_id"],
                        "position": item["position"],
                        "note": "",
                        "created_at": item["created_at"],
                        "updated_at": item["updated_at"],
                        "candidate_title": item["title"],
                        "candidate_author": item["author"],
                        "candidate_status": item["status"],
                        "candidate_isbn13": item["isbn13"],
                        "candidate_isbn10": item["isbn10"],
                        "read_title": item["title"],
                        "read_author": item["author"],
                        "read_isbn": item["isbn"],
                    }
                    for item in get_custom_list_detail_in_connection(con, lid)["items"]
                )
            list_name_by_id = {
                int(lrow["id"]): str(lrow["name"] or "") for lrow in list_rows
            }
            items_by_list: dict[int, list[dict[str, Any]]] = {}
            for litem in list_item_rows:
                lid = int(litem["list_id"])
                list_name = list_name_by_id.get(lid, "")
                pos = int(litem["position"])
                note_text = str(litem["note"] or "")
                is_read_item = litem["read_id"] is not None
                entry_summary = {
                    "list": list_name,
                    "position": pos,
                    "note": note_text,
                }
                if is_read_item:
                    read_list_memberships.setdefault(
                        int(litem["read_id"]), []
                    ).append(entry_summary)
                elif litem["candidate_id"] is not None:
                    candidate_list_memberships.setdefault(
                        int(litem["candidate_id"]), []
                    ).append(entry_summary)
                items_by_list.setdefault(lid, []).append(
                    {
                        "position": pos,
                        "book_type": "read" if is_read_item else "candidate",
                        "title": str(
                            litem["read_title"]
                            if is_read_item
                            else litem["candidate_title"] or ""
                        ),
                        "author": str(
                            litem["read_author"]
                            if is_read_item
                            else litem["candidate_author"] or ""
                        ),
                        "status": (
                            "read"
                            if is_read_item
                            else str(litem["candidate_status"] or "")
                        ),
                        "isbn": (
                            _clean_optional_str(litem["read_isbn"])
                            if is_read_item
                            else _preferred_isbn(
                                litem["candidate_isbn13"], litem["candidate_isbn10"]
                            )
                        ),
                        "note": note_text,
                        "created_at": str(litem["created_at"] or ""),
                        "updated_at": str(litem["updated_at"] or ""),
                    }
                )
            for lrow in list_rows:
                lid = int(lrow["id"])
                lists_payload.append(
                    {
                        "name": str(lrow["name"] or ""),
                        "description": str(lrow["description"] or ""),
                        "list_kind": str(lrow["list_kind"] or "manual"),
                        "rules": smart_rules.get(lid),
                        "created_at": str(lrow["created_at"] or ""),
                        "updated_at": str(lrow["updated_at"] or ""),
                        "items": items_by_list.get(lid, []),
                    }
                )
        read_loans_map = (
            fetch_active_loans_by_read_ids(con, read_ids) if read_ids else {}
        )
        read_awards_map = (
            fetch_awards_by_read_ids(con, read_ids) if read_ids else {}
        )
        read_companion_links_map = (
            fetch_companion_links_by_read_ids(con, read_ids) if read_ids else {}
        )
        read_components_map = (
            fetch_components_by_read_ids(con, read_ids) if read_ids else {}
        )
        custom_field_definitions = list_custom_field_definitions(con)
        read_custom_fields_map = (
            fetch_custom_field_values_map(con, read_ids=read_ids) if read_ids else {}
        )
        read_copies_map = (
            fetch_copies_by_read_ids(con, read_ids) if read_ids else {}
        )
        read_work_class_map: dict[int, tuple[str | None, str | None]] = {}
        if read_ids:
            rm_cols = {
                str(r[1])
                for r in con.execute("PRAGMA table_info(read_metadata)").fetchall()
            }
            if "ddc" in rm_cols and "lcc" in rm_cols:
                placeholders = ",".join("?" for _ in read_ids)
                for mrow in con.execute(
                    f"SELECT read_id, ddc, lcc FROM read_metadata WHERE read_id IN ({placeholders})",
                    read_ids,
                ).fetchall():
                    read_work_class_map[int(mrow["read_id"])] = (
                        normalize_ddc(mrow["ddc"]),
                        normalize_lcc(mrow["lcc"]),
                    )

        reads_payload: list[dict[str, Any]] = []
        for item in read_rows:
            read_id = int(item["id"])
            raw_completions = completions_map.get(read_id, [])
            completions = [
                {
                    "read_at": comp["read_at"],
                    "rating": comp["rating"],
                    "review": comp["review"],
                    "source": comp["source"],
                    "created_at": comp["created_at"],
                    "book_format": comp["book_format"],
                    "narrator": comp["narrator"],
                    "audio_minutes": comp["audio_minutes"],
                    "review_dimensions": comp["review_dimensions"],
                }
                for comp in raw_completions
            ]
            raw_quotes = quotes_map.get(read_id, [])
            quotes = [
                {
                    "quote_text": quote["quote_text"],
                    "location_type": quote["location_type"],
                    "location_value": quote["location_value"],
                    "note": quote["note"],
                    "created_at": quote["created_at"],
                    "updated_at": quote["updated_at"],
                    "review_state": quote["review_state"],
                    "review_interval_days": quote["review_interval_days"],
                    "review_count": quote["review_count"],
                    "next_review_at": quote["next_review_at"],
                    "last_reviewed_at": quote["last_reviewed_at"],
                }
                for quote in raw_quotes
            ]
            work_ddc, work_lcc = read_work_class_map.get(read_id, (None, None))
            effective_class = resolve_effective_classification(
                read_copies_map.get(read_id),
                work_ddc=work_ddc,
                work_lcc=work_lcc,
            )
            reads_payload.append(
                {
                    "bookward_id": f"read:{read_id}",
                    "title": str(item["title"] or ""),
                    "author": str(item["author"] or ""),
                    "narrator": normalize_contributor_credit(item["narrator"]),
                    "translator": normalize_contributor_credit(item["translator"]),
                    "original_language": normalize_original_language(
                        item["original_language"]
                    ),
                    "country": normalize_country(item["country"]),
                    "rating": _normalize_rating(item["rating"]),
                    "read_at": _clean_optional_str(item["read_at"]),
                    "isbn": _clean_optional_str(item["isbn"]),
                    "review": str(item["review"] or ""),
                    "review_dimensions": parse_stored_review_dimensions(
                        item["review_dimensions"]
                    ),
                    "content_warnings": _clean_optional_str(item["content_warnings"]),
                    "tags": parse_stored_personal_tags(item["tags"]),
                    "page_count": _normalize_positive_int(item["page_count"]),
                    "audio_minutes": _normalize_positive_int(item["audio_minutes"]),
                    "source": str(item["source"] or ""),
                    "exclude_from_recommendations": bool(
                        item["exclude_from_recommendations"]
                    ),
                    "is_favorite": bool(item["is_favorite"]),
                    "owned": bool(item["owned"]),
                    "book_format": normalize_book_format(item["book_format"]),
                    "moods": parse_stored_moods(item["moods"]),
                    "pace": normalize_pace(item["pace"]),
                    "shelf_location": normalize_shelf_location(item["shelf_location"]),
                    "acquisition_source": normalize_acquisition_source(
                        item["acquisition_source"]
                    ),
                    "acquired_at": normalize_acquired_at(item["acquired_at"]),
                    "purchase_price": normalize_purchase_price(item["purchase_price"]),
                    "replacement_value": normalize_replacement_value(
                        item["replacement_value"]
                    ),
                    "recommended_by": normalize_recommended_by(item["recommended_by"]),
                    "copy_condition": normalize_copy_condition(item["copy_condition"]),
                    "inventory_status": normalize_inventory_status(
                        item["inventory_status"]
                    ),
                    "last_verified_at": normalize_last_verified_at(
                        item["last_verified_at"]
                    ),
                    "disposition_status": normalize_disposition_status(
                        item["disposition_status"]
                    ),
                    "deaccessioned_at": normalize_deaccessioned_at(
                        item["deaccessioned_at"]
                    ),
                    "disposal_proceeds": normalize_disposal_proceeds(
                        item["disposal_proceeds"]
                    ),
                    "ddc": effective_class["ddc"],
                    "lcc": effective_class["lcc"],
                    "call_number": effective_class["call_number"],
                    "created_at": str(item["created_at"] or ""),
                    "completions": completions,
                    "quotes": quotes,
                    "lists": read_list_memberships.get(read_id, []),
                    "active_loan": _format_export_active_loan(
                        read_loans_map.get(read_id)
                    ),
                    "awards": _format_export_awards(read_awards_map.get(read_id)),
                    "companion_links": _format_export_companion_links(
                        read_companion_links_map.get(read_id)
                    ),
                    "components": _format_export_components(
                        read_components_map.get(read_id)
                    ),
                    "custom_fields": dict(read_custom_fields_map.get(read_id, {})),
                }
            )

        shortlist_rows = con.execute(
            "SELECT id, title, author, status, note, content_warnings, tags, page_count, audio_minutes, release_date, "
            "source_url, shortlist_position, isbn10, isbn13, updated_at, "
            "owned, book_format, narrator, translator, original_language, country, defer_until, "
            "shelf_location, acquisition_source, acquired_at, purchase_price, replacement_value, recommended_by, "
            "copy_condition, inventory_status, last_verified_at, disposition_status, deaccessioned_at, disposal_proceeds, moods, pace "
            "FROM candidates "
            "WHERE status IN ('saved', 'imported') "
            "OR (status='maybe_later' AND defer_return_status IN ('saved', 'imported')) "
            "ORDER BY "
            "CASE WHEN shortlist_position IS NULL THEN 1 ELSE 0 END ASC, "
            "shortlist_position ASC, "
            "COALESCE(unixepoch(updated_at, 'subsec'), 0) DESC, "
            "updated_at DESC, id DESC"
        ).fetchall()

        shortlist_ids = [int(item["id"]) for item in shortlist_rows]
        shortlist_loans_map = (
            fetch_active_loans_by_candidate_ids(con, shortlist_ids)
            if shortlist_ids
            else {}
        )
        shortlist_awards_map = (
            fetch_awards_by_candidate_ids(con, shortlist_ids)
            if shortlist_ids
            else {}
        )
        shortlist_companion_links_map = (
            fetch_companion_links_by_candidate_ids(con, shortlist_ids)
            if shortlist_ids
            else {}
        )
        shortlist_components_map = (
            fetch_components_by_candidate_ids(con, shortlist_ids)
            if shortlist_ids
            else {}
        )
        shortlist_custom_fields_map = (
            fetch_custom_field_values_map(con, candidate_ids=shortlist_ids)
            if shortlist_ids
            else {}
        )
        shortlist_copies_map = (
            fetch_copies_by_candidate_ids(con, shortlist_ids)
            if shortlist_ids
            else {}
        )
        cq_cols = {
            str(r[1])
            for r in con.execute("PRAGMA table_info(candidate_quality)").fetchall()
        }
        has_cq_class = "ddc" in cq_cols and "lcc" in cq_cols
        shortlist_work_class_map: dict[int, tuple[str | None, str | None]] = {}
        if shortlist_ids and has_cq_class:
            placeholders = ",".join("?" for _ in shortlist_ids)
            for qrow in con.execute(
                f"SELECT candidate_id, ddc, lcc FROM candidate_quality WHERE candidate_id IN ({placeholders})",
                shortlist_ids,
            ).fetchall():
                shortlist_work_class_map[int(qrow["candidate_id"])] = (
                    normalize_ddc(qrow["ddc"]),
                    normalize_lcc(qrow["lcc"]),
                )

        shortlist_payload: list[dict[str, Any]] = []
        for item in shortlist_rows:
            cid = int(item["id"])
            sl_work_ddc, sl_work_lcc = shortlist_work_class_map.get(cid, (None, None))
            sl_class = resolve_effective_classification(
                shortlist_copies_map.get(cid),
                work_ddc=sl_work_ddc,
                work_lcc=sl_work_lcc,
            )
            shortlist_payload.append(
                {
                    "bookward_id": f"shortlist:{cid}",
                    "title": str(item["title"] or ""),
                    "author": str(item["author"] or ""),
                    "narrator": normalize_contributor_credit(item["narrator"]),
                    "translator": normalize_contributor_credit(item["translator"]),
                    "original_language": normalize_original_language(
                        item["original_language"]
                    ),
                    "country": normalize_country(item["country"]),
                    "status": str(item["status"] or ""),
                    **(
                        {"defer_until": str(item["defer_until"])}
                        if item["status"] == "maybe_later"
                        else {}
                    ),
                    "note": str(item["note"] or ""),
                    "content_warnings": _clean_optional_str(item["content_warnings"]),
                    "tags": parse_stored_personal_tags(item["tags"]),
                    "page_count": _normalize_positive_int(item["page_count"]),
                    "audio_minutes": _normalize_positive_int(item["audio_minutes"]),
                    "release_date": _clean_optional_str(item["release_date"]),
                    "source_url": str(item["source_url"] or ""),
                    "shortlist_position": _normalize_positive_int(
                        item["shortlist_position"]
                    ),
                    "isbn": _preferred_isbn(item["isbn13"], item["isbn10"]),
                    "owned": bool(item["owned"]),
                    "book_format": normalize_book_format(item["book_format"]),
                    "moods": parse_stored_moods(item["moods"]),
                    "pace": normalize_pace(item["pace"]),
                    "shelf_location": normalize_shelf_location(item["shelf_location"]),
                    "acquisition_source": normalize_acquisition_source(
                        item["acquisition_source"]
                    ),
                    "acquired_at": normalize_acquired_at(item["acquired_at"]),
                    "purchase_price": normalize_purchase_price(item["purchase_price"]),
                    "replacement_value": normalize_replacement_value(
                        item["replacement_value"]
                    ),
                    "recommended_by": normalize_recommended_by(item["recommended_by"]),
                    "copy_condition": normalize_copy_condition(item["copy_condition"]),
                    "inventory_status": normalize_inventory_status(
                        item["inventory_status"]
                    ),
                    "last_verified_at": normalize_last_verified_at(
                        item["last_verified_at"]
                    ),
                    "disposition_status": normalize_disposition_status(
                        item["disposition_status"]
                    ),
                    "deaccessioned_at": normalize_deaccessioned_at(
                        item["deaccessioned_at"]
                    ),
                    "disposal_proceeds": normalize_disposal_proceeds(
                        item["disposal_proceeds"]
                    ),
                    "ddc": sl_class["ddc"],
                    "lcc": sl_class["lcc"],
                    "call_number": sl_class["call_number"],
                    "updated_at": str(item["updated_at"] or ""),
                    "lists": candidate_list_memberships.get(cid, []),
                    "active_loan": _format_export_active_loan(
                        shortlist_loans_map.get(cid)
                    ),
                    "awards": _format_export_awards(shortlist_awards_map.get(cid)),
                    "companion_links": _format_export_companion_links(
                        shortlist_companion_links_map.get(cid)
                    ),
                    "components": _format_export_components(
                        shortlist_components_map.get(cid)
                    ),
                    "custom_fields": dict(shortlist_custom_fields_map.get(cid, {})),
                }
            )

        decision_query = (
            "SELECT c.id, c.title, c.author, c.status, c.note, c.content_warnings, c.tags, c.page_count, c.audio_minutes, "
            "c.isbn10, c.isbn13, c.owned, c.book_format, c.narrator, c.translator, "
            "c.original_language, c.country, "
            "c.shelf_location, c.acquisition_source, c.acquired_at, c.purchase_price, c.replacement_value, c.recommended_by, "
            "c.copy_condition, c.inventory_status, c.last_verified_at, "
            "c.disposition_status, c.deaccessioned_at, c.disposal_proceeds, "
            "c.moods, c.pace, "
            "c.dnf_reason, c.affects_taste, "
            "COALESCE("
            "  (SELECT f.created_at FROM feedback f "
            f"  WHERE f.candidate_id = c.id AND {feedback_active_sql('f')} "
            "    AND f.action = CASE c.status "
            "      WHEN 'rejected' THEN 'reject' "
            "      WHEN 'dnf' THEN 'dnf' "
            "      ELSE 'maybe_later' END "
            "  ORDER BY f.id DESC LIMIT 1), "
            "  c.updated_at, c.created_at"
            ") AS decision_at, "
            "COALESCE("
            "  (SELECT f.id FROM feedback f "
            f"  WHERE f.candidate_id = c.id AND {feedback_active_sql('f')} "
            "    AND f.action = CASE c.status "
            "      WHEN 'rejected' THEN 'reject' "
            "      WHEN 'dnf' THEN 'dnf' "
            "      ELSE 'maybe_later' END "
            "  ORDER BY f.id DESC LIMIT 1), "
            "  0"
            ") AS active_decision_id "
            "FROM candidates c "
            f"WHERE ({active_rejected_candidate_sql('c', 'f')} "
            "OR c.status = 'dnf' OR (c.status = 'maybe_later' "
            "AND COALESCE(c.defer_return_status, '') NOT IN ('saved', 'imported'))) "
            "ORDER BY "
            "COALESCE(unixepoch(decision_at, 'subsec'), 0) DESC, "
            "decision_at DESC, active_decision_id DESC, c.id DESC"
        )
        decision_rows = con.execute(decision_query).fetchall()
        decision_ids = [int(item["id"]) for item in decision_rows]
        decision_awards_map = (
            fetch_awards_by_candidate_ids(con, decision_ids) if decision_ids else {}
        )
        decision_companion_links_map = (
            fetch_companion_links_by_candidate_ids(con, decision_ids)
            if decision_ids
            else {}
        )
        decision_components_map = (
            fetch_components_by_candidate_ids(con, decision_ids) if decision_ids else {}
        )
        decision_custom_fields_map = (
            fetch_custom_field_values_map(con, candidate_ids=decision_ids)
            if decision_ids
            else {}
        )
        decision_copies_map = (
            fetch_copies_by_candidate_ids(con, decision_ids) if decision_ids else {}
        )
        decision_work_class_map: dict[int, tuple[str | None, str | None]] = {}
        if decision_ids and has_cq_class:
            placeholders = ",".join("?" for _ in decision_ids)
            for qrow in con.execute(
                f"SELECT candidate_id, ddc, lcc FROM candidate_quality WHERE candidate_id IN ({placeholders})",
                decision_ids,
            ).fetchall():
                decision_work_class_map[int(qrow["candidate_id"])] = (
                    normalize_ddc(qrow["ddc"]),
                    normalize_lcc(qrow["lcc"]),
                )

        decisions_payload: list[dict[str, Any]] = []
        for item in decision_rows:
            decision_status = str(item["status"] or "")
            is_dnf = decision_status == "dnf"
            dcid = int(item["id"])
            dec_work_ddc, dec_work_lcc = decision_work_class_map.get(dcid, (None, None))
            dec_class = resolve_effective_classification(
                decision_copies_map.get(dcid),
                work_ddc=dec_work_ddc,
                work_lcc=dec_work_lcc,
            )
            decisions_payload.append(
                {
                    "bookward_id": f"decision:{dcid}",
                    "title": str(item["title"] or ""),
                    "author": str(item["author"] or ""),
                    "narrator": normalize_contributor_credit(item["narrator"]),
                    "translator": normalize_contributor_credit(item["translator"]),
                    "original_language": normalize_original_language(
                        item["original_language"]
                    ),
                    "country": normalize_country(item["country"]),
                    "status": decision_status,
                    "note": str(item["note"] or ""),
                    "content_warnings": _clean_optional_str(item["content_warnings"]),
                    "tags": parse_stored_personal_tags(item["tags"]),
                    "page_count": _normalize_positive_int(item["page_count"]),
                    "audio_minutes": _normalize_positive_int(item["audio_minutes"]),
                    "isbn": _preferred_isbn(item["isbn13"], item["isbn10"]),
                    "owned": bool(item["owned"]),
                    "book_format": normalize_book_format(item["book_format"]),
                    "moods": parse_stored_moods(item["moods"]),
                    "pace": normalize_pace(item["pace"]),
                    "shelf_location": normalize_shelf_location(item["shelf_location"]),
                    "acquisition_source": normalize_acquisition_source(
                        item["acquisition_source"]
                    ),
                    "acquired_at": normalize_acquired_at(item["acquired_at"]),
                    "purchase_price": normalize_purchase_price(item["purchase_price"]),
                    "replacement_value": normalize_replacement_value(
                        item["replacement_value"]
                    ),
                    "recommended_by": normalize_recommended_by(item["recommended_by"]),
                    "copy_condition": normalize_copy_condition(item["copy_condition"]),
                    "inventory_status": normalize_inventory_status(
                        item["inventory_status"]
                    ),
                    "last_verified_at": normalize_last_verified_at(
                        item["last_verified_at"]
                    ),
                    "disposition_status": normalize_disposition_status(
                        item["disposition_status"]
                    ),
                    "deaccessioned_at": normalize_deaccessioned_at(
                        item["deaccessioned_at"]
                    ),
                    "disposal_proceeds": normalize_disposal_proceeds(
                        item["disposal_proceeds"]
                    ),
                    "decision_at": str(item["decision_at"] or ""),
                    "lists": candidate_list_memberships.get(dcid, []),
                    "ddc": dec_class["ddc"],
                    "lcc": dec_class["lcc"],
                    "call_number": dec_class["call_number"],
                    "dnf_reason": (
                        normalize_dnf_reason(item["dnf_reason"]) if is_dnf else None
                    ),
                    "affects_taste": (
                        normalize_stored_affects_taste(item["affects_taste"])
                        if is_dnf
                        else None
                    ),
                    "awards": _format_export_awards(
                        decision_awards_map.get(int(item["id"]))
                    ),
                    "companion_links": _format_export_companion_links(
                        decision_companion_links_map.get(int(item["id"]))
                    ),
                    "components": _format_export_components(
                        decision_components_map.get(int(item["id"]))
                    ),
                    "custom_fields": dict(
                        decision_custom_fields_map.get(int(item["id"]), {})
                    ),
                }
            )

        challenges_payload = build_challenges_export_payload(con)

        book_relationships_payload: list[dict[str, Any]] = []
        has_book_relationships = (
            con.execute(
                "SELECT 1 FROM sqlite_master WHERE type='table' AND name='book_relationships'"
            ).fetchone()
            is not None
        )
        if has_book_relationships:
            rel_rows = con.execute(
                "SELECT br.source_candidate_id, br.source_read_id, "
                "br.target_candidate_id, br.target_read_id, "
                "br.relationship_type, br.note, br.created_at, br.updated_at, "
                "sc.title AS source_candidate_title, sc.author AS source_candidate_author, "
                "sc.status AS source_candidate_status, sc.isbn13 AS source_candidate_isbn13, "
                "sc.isbn10 AS source_candidate_isbn10, "
                "sr.title AS source_read_title, sr.author AS source_read_author, "
                "sr.isbn AS source_read_isbn, "
                "tc.title AS target_candidate_title, tc.author AS target_candidate_author, "
                "tc.status AS target_candidate_status, tc.isbn13 AS target_candidate_isbn13, "
                "tc.isbn10 AS target_candidate_isbn10, "
                "tr.title AS target_read_title, tr.author AS target_read_author, "
                "tr.isbn AS target_read_isbn "
                "FROM book_relationships br "
                "LEFT JOIN candidates sc ON sc.id = br.source_candidate_id "
                "LEFT JOIN reads sr ON sr.id = br.source_read_id "
                "LEFT JOIN candidates tc ON tc.id = br.target_candidate_id "
                "LEFT JOIN reads tr ON tr.id = br.target_read_id "
                "ORDER BY br.created_at ASC, br.id ASC"
            ).fetchall()
            for ritem in rel_rows:
                source_is_read = ritem["source_read_id"] is not None
                target_is_read = ritem["target_read_id"] is not None
                book_relationships_payload.append(
                    {
                        "source": {
                            "book_type": "read" if source_is_read else "candidate",
                            "title": str(
                                ritem["source_read_title"]
                                if source_is_read
                                else ritem["source_candidate_title"] or ""
                            ),
                            "author": str(
                                ritem["source_read_author"]
                                if source_is_read
                                else ritem["source_candidate_author"] or ""
                            ),
                            "status": (
                                "read"
                                if source_is_read
                                else str(ritem["source_candidate_status"] or "")
                            ),
                            "isbn": (
                                _clean_optional_str(ritem["source_read_isbn"])
                                if source_is_read
                                else _preferred_isbn(
                                    ritem["source_candidate_isbn13"],
                                    ritem["source_candidate_isbn10"],
                                )
                            ),
                        },
                        "target": {
                            "book_type": "read" if target_is_read else "candidate",
                            "title": str(
                                ritem["target_read_title"]
                                if target_is_read
                                else ritem["target_candidate_title"] or ""
                            ),
                            "author": str(
                                ritem["target_read_author"]
                                if target_is_read
                                else ritem["target_candidate_author"] or ""
                            ),
                            "status": (
                                "read"
                                if target_is_read
                                else str(ritem["target_candidate_status"] or "")
                            ),
                            "isbn": (
                                _clean_optional_str(ritem["target_read_isbn"])
                                if target_is_read
                                else _preferred_isbn(
                                    ritem["target_candidate_isbn13"],
                                    ritem["target_candidate_isbn10"],
                                )
                            ),
                        },
                        "relationship_type": str(ritem["relationship_type"] or ""),
                        "note": str(ritem["note"] or ""),
                        "created_at": str(ritem["created_at"] or ""),
                        "updated_at": str(ritem["updated_at"] or ""),
                    }
                )

        book_components_payload: list[dict[str, Any]] = []
        has_book_components = (
            con.execute(
                "SELECT 1 FROM sqlite_master WHERE type='table' AND name='book_components'"
            ).fetchone()
            is not None
        )
        if has_book_components:
            comp_rows = con.execute(
                "SELECT bc.candidate_id, bc.read_id, bc.position, bc.title, "
                "bc.component_type, bc.is_read, bc.completed_at, bc.rating, "
                "bc.note, bc.created_at, bc.updated_at, "
                "c.title AS candidate_title, c.author AS candidate_author, "
                "c.status AS candidate_status, c.isbn13 AS candidate_isbn13, "
                "c.isbn10 AS candidate_isbn10, "
                "r.title AS read_title, r.author AS read_author, "
                "r.isbn AS read_isbn "
                "FROM book_components bc "
                "LEFT JOIN candidates c ON c.id = bc.candidate_id "
                "LEFT JOIN reads r ON r.id = bc.read_id "
                "ORDER BY COALESCE(bc.read_id, 0) ASC, COALESCE(bc.candidate_id, 0) ASC, "
                "bc.position ASC, bc.id ASC"
            ).fetchall()
            for citem in comp_rows:
                is_read_parent = citem["read_id"] is not None
                book_components_payload.append(
                    {
                        "book": {
                            "book_type": "read" if is_read_parent else "candidate",
                            "title": str(
                                citem["read_title"]
                                if is_read_parent
                                else citem["candidate_title"] or ""
                            ),
                            "author": str(
                                citem["read_author"]
                                if is_read_parent
                                else citem["candidate_author"] or ""
                            ),
                            "status": (
                                "read"
                                if is_read_parent
                                else str(citem["candidate_status"] or "")
                            ),
                            "isbn": (
                                _clean_optional_str(citem["read_isbn"])
                                if is_read_parent
                                else _preferred_isbn(
                                    citem["candidate_isbn13"],
                                    citem["candidate_isbn10"],
                                )
                            ),
                        },
                        "position": _normalize_positive_int(citem["position"]) or 1,
                        "title": str(citem["title"] or ""),
                        "component_type": _clean_optional_str(citem["component_type"]),
                        "is_read": bool(citem["is_read"]),
                        "completed_at": _clean_optional_str(citem["completed_at"]),
                        "rating": _normalize_rating(citem["rating"]),
                        "note": str(citem["note"] or ""),
                        "created_at": str(citem["created_at"] or ""),
                        "updated_at": str(citem["updated_at"] or ""),
                    }
                )

    return {
        "schema_version": LIBRARY_EXPORT_SCHEMA_VERSION,
        "exported_at": exported_at,
        "reads": reads_payload,
        "shortlist": shortlist_payload,
        "decisions": decisions_payload,
        "challenges": challenges_payload,
        "lists": lists_payload,
        "book_relationships": book_relationships_payload,
        "book_components": book_components_payload,
        "custom_field_definitions": custom_field_definitions,
    }


def _format_list_memberships(memberships: Any) -> tuple[str, str]:
    if not isinstance(memberships, (list, tuple)) or not memberships:
        return "", ""
    list_parts: list[str] = []
    note_parts: list[str] = []
    for entry in memberships:
        if not isinstance(entry, Mapping):
            continue
        name = str(entry.get("list") or "").strip()
        if not name:
            continue
        pos = _normalize_positive_int(entry.get("position"))
        list_parts.append(f"{name} (#{pos})" if pos is not None else name)
        note = str(entry.get("note") or "").strip()
        if note:
            note_parts.append(f"{name}: {note}")
    return (
        neutralize_csv_cell("; ".join(list_parts)),
        neutralize_csv_cell("; ".join(note_parts)),
    )


def _csv_custom_field_cells(
    custom_field_definitions: Any,
    custom_fields: Any,
) -> tuple[str, ...]:
    if not isinstance(custom_field_definitions, (list, tuple)) or not custom_field_definitions:
        return ()
    values = custom_fields if isinstance(custom_fields, Mapping) else {}
    cells: list[str] = []
    for definition in custom_field_definitions:
        if not isinstance(definition, Mapping):
            continue
        slug = str(definition.get("slug") or "")
        formatted = format_custom_field_export_value(definition, values.get(slug))
        cells.append(neutralize_csv_cell(formatted))
    return tuple(cells)


def export_library_csv(payload: Mapping[str, Any] | None = None) -> str:
    """Render the active profile library as a formula-safe UTF-8 CSV string."""
    data = payload if payload is not None else build_library_export_payload()
    custom_field_definitions = [
        definition
        for definition in (data.get("custom_field_definitions") or ())
        if isinstance(definition, Mapping) and str(definition.get("slug") or "").strip()
    ]
    buffer = io.StringIO()
    writer = csv.writer(buffer, lineterminator="\r\n")
    custom_headers = tuple(
        neutralize_csv_cell(f"Custom: {str(definition.get('label') or definition.get('slug') or '')}")
        for definition in custom_field_definitions
    )
    writer.writerow((*LIBRARY_CSV_HEADERS, *custom_headers))

    for item in data.get("reads", ()):
        completions = item.get("completions") or ()
        read_count = len(completions) if completions else 1
        quotes = item.get("quotes") or ()
        lists_cell, list_notes_cell = _format_list_memberships(item.get("lists"))
        bookward_id = item.get("bookward_id")
        if not bookward_id and item.get("id") is not None:
            bookward_id = f"read:{item['id']}"
        writer.writerow(
            (
                neutralize_csv_cell(str(item.get("title") or "")),
                neutralize_csv_cell(str(item.get("author") or "")),
                neutralize_csv_cell(str(item.get("narrator") or "")),
                neutralize_csv_cell(str(item.get("translator") or "")),
                neutralize_csv_cell(str(item.get("original_language") or "")),
                neutralize_csv_cell(str(item.get("country") or "")),
                _format_number(item.get("rating")),
                "read",
                neutralize_csv_cell(str(item.get("read_at") or "")),
                neutralize_csv_cell(str(item.get("isbn") or "")),
                neutralize_csv_cell(", ".join(item.get("tags") or ())),
                neutralize_csv_cell(str(item.get("review") or "")),
                "",
                neutralize_csv_cell(str(item.get("content_warnings") or "")),
                _format_number(item.get("page_count")),
                _format_number(item.get("audio_minutes")),
                str(read_count),
                "",
                "true" if item.get("exclude_from_recommendations") else "false",
                neutralize_csv_cell(str(item.get("source") or "")),
                neutralize_csv_cell(str(item.get("created_at") or "")),
                neutralize_csv_cell(str(bookward_id or "")),
                "true" if item.get("owned") else "false",
                neutralize_csv_cell(str(item.get("book_format") or "")),
                str(len(quotes)),
                neutralize_csv_cell(format_quotes_for_csv(quotes)),
                "",
                "",
                lists_cell,
                list_notes_cell,
                *_csv_loan_cells(item.get("active_loan")),
                neutralize_csv_cell(str(item.get("shelf_location") or "")),
                neutralize_csv_cell(str(item.get("acquisition_source") or "")),
                neutralize_csv_cell(str(item.get("acquired_at") or "")),
                neutralize_csv_cell(str(item.get("purchase_price") or "")),
                neutralize_csv_cell(str(item.get("recommended_by") or "")),
                neutralize_csv_cell(str(item.get("copy_condition") or "")),
                neutralize_csv_cell(str(item.get("inventory_status") or "")),
                neutralize_csv_cell(str(item.get("last_verified_at") or "")),
                neutralize_csv_cell(str(item.get("ddc") or "")),
                neutralize_csv_cell(str(item.get("lcc") or "")),
                neutralize_csv_cell(str(item.get("call_number") or "")),
                neutralize_csv_cell(", ".join(item.get("moods") or ())),
                neutralize_csv_cell(str(item.get("pace") or "")),
                neutralize_csv_cell(format_awards_for_csv(item.get("awards"))),
                neutralize_csv_cell(str(item.get("replacement_value") or "")),
                neutralize_csv_cell(str(item.get("disposition_status") or "")),
                neutralize_csv_cell(str(item.get("deaccessioned_at") or "")),
                neutralize_csv_cell(str(item.get("disposal_proceeds") or "")),
                *_csv_custom_field_cells(
                    custom_field_definitions, item.get("custom_fields")
                ),
            )
        )

    for item in data.get("shortlist", ()):
        lists_cell, list_notes_cell = _format_list_memberships(item.get("lists"))
        bookward_id = item.get("bookward_id")
        if not bookward_id and item.get("id") is not None:
            bookward_id = f"shortlist:{item['id']}"
        writer.writerow(
            (
                neutralize_csv_cell(str(item.get("title") or "")),
                neutralize_csv_cell(str(item.get("author") or "")),
                neutralize_csv_cell(str(item.get("narrator") or "")),
                neutralize_csv_cell(str(item.get("translator") or "")),
                neutralize_csv_cell(str(item.get("original_language") or "")),
                neutralize_csv_cell(str(item.get("country") or "")),
                "",
                neutralize_csv_cell(str(item.get("status") or "")),
                "",
                neutralize_csv_cell(str(item.get("isbn") or "")),
                neutralize_csv_cell(", ".join(item.get("tags") or ())),
                "",
                neutralize_csv_cell(str(item.get("note") or "")),
                neutralize_csv_cell(str(item.get("content_warnings") or "")),
                _format_number(item.get("page_count")),
                _format_number(item.get("audio_minutes")),
                "",
                _format_number(item.get("shortlist_position")),
                "",
                neutralize_csv_cell(str(item.get("source_url") or "")),
                neutralize_csv_cell(str(item.get("updated_at") or "")),
                neutralize_csv_cell(str(bookward_id or "")),
                "true" if item.get("owned") else "false",
                neutralize_csv_cell(str(item.get("book_format") or "")),
                "",
                "",
                "",
                "",
                lists_cell,
                list_notes_cell,
                *_csv_loan_cells(item.get("active_loan")),
                neutralize_csv_cell(str(item.get("shelf_location") or "")),
                neutralize_csv_cell(str(item.get("acquisition_source") or "")),
                neutralize_csv_cell(str(item.get("acquired_at") or "")),
                neutralize_csv_cell(str(item.get("purchase_price") or "")),
                neutralize_csv_cell(str(item.get("recommended_by") or "")),
                neutralize_csv_cell(str(item.get("copy_condition") or "")),
                neutralize_csv_cell(str(item.get("inventory_status") or "")),
                neutralize_csv_cell(str(item.get("last_verified_at") or "")),
                neutralize_csv_cell(str(item.get("ddc") or "")),
                neutralize_csv_cell(str(item.get("lcc") or "")),
                neutralize_csv_cell(str(item.get("call_number") or "")),
                neutralize_csv_cell(", ".join(item.get("moods") or ())),
                neutralize_csv_cell(str(item.get("pace") or "")),
                neutralize_csv_cell(format_awards_for_csv(item.get("awards"))),
                neutralize_csv_cell(str(item.get("replacement_value") or "")),
                neutralize_csv_cell(str(item.get("disposition_status") or "")),
                neutralize_csv_cell(str(item.get("deaccessioned_at") or "")),
                neutralize_csv_cell(str(item.get("disposal_proceeds") or "")),
                *_csv_custom_field_cells(
                    custom_field_definitions, item.get("custom_fields")
                ),
            )
        )

    for item in data.get("decisions", ()):
        is_dnf = str(item.get("status") or "") == "dnf"
        raw_dnf_reason = item.get("dnf_reason") if is_dnf else None
        raw_affects_taste = item.get("affects_taste") if is_dnf else None
        lists_cell, list_notes_cell = _format_list_memberships(item.get("lists"))
        bookward_id = item.get("bookward_id")
        if not bookward_id and item.get("id") is not None:
            bookward_id = f"decision:{item['id']}"
        writer.writerow(
            (
                neutralize_csv_cell(str(item.get("title") or "")),
                neutralize_csv_cell(str(item.get("author") or "")),
                neutralize_csv_cell(str(item.get("narrator") or "")),
                neutralize_csv_cell(str(item.get("translator") or "")),
                neutralize_csv_cell(str(item.get("original_language") or "")),
                neutralize_csv_cell(str(item.get("country") or "")),
                "",
                neutralize_csv_cell(str(item.get("status") or "")),
                "",
                neutralize_csv_cell(str(item.get("isbn") or "")),
                neutralize_csv_cell(", ".join(item.get("tags") or ())),
                "",
                neutralize_csv_cell(str(item.get("note") or "")),
                neutralize_csv_cell(str(item.get("content_warnings") or "")),
                _format_number(item.get("page_count")),
                _format_number(item.get("audio_minutes")),
                "",
                "",
                "",
                "",
                neutralize_csv_cell(str(item.get("decision_at") or "")),
                neutralize_csv_cell(str(bookward_id or "")),
                "true" if item.get("owned") else "false",
                neutralize_csv_cell(str(item.get("book_format") or "")),
                "",
                "",
                neutralize_csv_cell(str(raw_dnf_reason or "")),
                ""
                if raw_affects_taste is None
                else ("true" if raw_affects_taste else "false"),
                lists_cell,
                list_notes_cell,
                *_csv_loan_cells(None),
                neutralize_csv_cell(str(item.get("shelf_location") or "")),
                neutralize_csv_cell(str(item.get("acquisition_source") or "")),
                neutralize_csv_cell(str(item.get("acquired_at") or "")),
                neutralize_csv_cell(str(item.get("purchase_price") or "")),
                neutralize_csv_cell(str(item.get("recommended_by") or "")),
                neutralize_csv_cell(str(item.get("copy_condition") or "")),
                neutralize_csv_cell(str(item.get("inventory_status") or "")),
                neutralize_csv_cell(str(item.get("last_verified_at") or "")),
                neutralize_csv_cell(str(item.get("ddc") or "")),
                neutralize_csv_cell(str(item.get("lcc") or "")),
                neutralize_csv_cell(str(item.get("call_number") or "")),
                neutralize_csv_cell(", ".join(item.get("moods") or ())),
                neutralize_csv_cell(str(item.get("pace") or "")),
                neutralize_csv_cell(format_awards_for_csv(item.get("awards"))),
                neutralize_csv_cell(str(item.get("replacement_value") or "")),
                neutralize_csv_cell(str(item.get("disposition_status") or "")),
                neutralize_csv_cell(str(item.get("deaccessioned_at") or "")),
                neutralize_csv_cell(str(item.get("disposal_proceeds") or "")),
                *_csv_custom_field_cells(
                    custom_field_definitions, item.get("custom_fields")
                ),
            )
        )

    return buffer.getvalue()


def export_library_json(payload: Mapping[str, Any] | None = None) -> str:
    """Render the active profile library as formatted UTF-8 JSON."""
    data = payload if payload is not None else build_library_export_payload()
    return json.dumps(data, ensure_ascii=False, indent=2) + "\n"


_UNSAFE_FILENAME_CHARS_RE = re.compile(r'[<>:"/\\|?*\x00-\x1f\x7f]')
_MULTI_DOT_RE = re.compile(r"\.{2,}")
_WHITESPACE_RE = re.compile(r"\s+")
_WINDOWS_RESERVED_FILENAMES: frozenset[str] = frozenset(
    {
        "CON",
        "PRN",
        "AUX",
        "NUL",
        *(f"COM{i}" for i in range(1, 10)),
        *(f"LPT{i}" for i in range(1, 10)),
    }
)
_MAX_FILENAME_UTF8_BYTES = 100
_DEFAULT_ZIP_TIMESTAMP: tuple[int, int, int, int, int, int] = (1980, 1, 1, 0, 0, 0)
_LEADING_YEAR_RE = re.compile(r"^\s*(\d{4})\b")

MARKDOWN_PKM_PRESETS: tuple[str, ...] = ("obsidian", "logseq", "minimal")
MARKDOWN_FILENAME_PATTERNS: tuple[str, ...] = ("title", "author_title", "year_title")
MARKDOWN_FOLDER_LAYOUTS: tuple[str, ...] = ("status", "flat")


def _truncate_utf8(text: str, max_bytes: int) -> str:
    encoded = text.encode("utf-8")
    if len(encoded) <= max_bytes:
        return text
    truncated = encoded[:max_bytes].decode("utf-8", errors="ignore")
    return truncated.rstrip(" .")


def _sanitize_markdown_filename(title: Any) -> str:
    """Convert a book title into a safe, cross-platform filename stem."""
    raw = unicodedata.normalize("NFC", str(title or ""))
    cleaned = _UNSAFE_FILENAME_CHARS_RE.sub(" ", raw)
    cleaned = _MULTI_DOT_RE.sub(".", cleaned)
    cleaned = _WHITESPACE_RE.sub(" ", cleaned).strip(" .")
    cleaned = _truncate_utf8(cleaned, _MAX_FILENAME_UTF8_BYTES).strip(" .")
    if not cleaned:
        return "untitled"
    first_segment = cleaned.split(".", 1)[0].upper()
    if first_segment in _WINDOWS_RESERVED_FILENAMES:
        cleaned = _truncate_utf8(f"book-{cleaned}", _MAX_FILENAME_UTF8_BYTES).strip(" .")
    return cleaned or "untitled"


def _resolve_zip_timestamp(
    data: Mapping[str, Any],
    now: datetime | None = None,
) -> tuple[int, int, int, int, int, int]:
    raw_exported = data.get("exported_at")
    dt: datetime | None = None
    if isinstance(raw_exported, str) and raw_exported.strip():
        try:
            dt = datetime.fromisoformat(
                raw_exported.strip().replace("Z", "+00:00")
            ).astimezone(UTC)
        except ValueError:
            dt = None
    if dt is None and now is not None:
        dt = now.astimezone(UTC)
    if dt is None or dt.year < 1980:
        return _DEFAULT_ZIP_TIMESTAMP
    return (dt.year, dt.month, dt.day, dt.hour, dt.minute, dt.second)


def _yaml_quote(value: str) -> str:
    """Serialize a string as a safe YAML 1.2 double-quoted scalar via json.dumps."""
    return (
        json.dumps(value, ensure_ascii=False)
        .replace("\u2028", "\\u2028")
        .replace("\u2029", "\\u2029")
    )


def _append_yaml_scalar(lines: list[str], key: str, value: Any) -> None:
    if value is None:
        return
    if isinstance(value, bool):
        lines.append(f"{key}: {'true' if value else 'false'}")
        return
    if isinstance(value, (int, float)):
        if value != value:  # NaN guard
            return
        lines.append(f"{key}: {value}")
        return
    text = str(value)
    lines.append(f"{key}: {_yaml_quote(text)}")


def _append_yaml_string_list(lines: list[str], key: str, values: list[str]) -> None:
    if not values:
        return
    lines.append(f"{key}:")
    for entry in values:
        lines.append(f"  - {_yaml_quote(entry)}")


def _normalize_multiline(text: Any) -> str:
    return str(text or "").replace("\r\n", "\n").replace("\r", "\n").strip()


def _format_blockquote(text: str) -> str:
    quoted_lines: list[str] = []
    for line in text.split("\n"):
        quoted_lines.append(f"> {line}" if line else ">")
    return "\n".join(quoted_lines)


def _extract_list_names_and_notes(
    memberships: Any,
) -> tuple[list[str], list[tuple[str, str]]]:
    if not isinstance(memberships, (list, tuple)):
        return [], []
    names: list[str] = []
    notes: list[tuple[str, str]] = []
    for entry in memberships:
        if not isinstance(entry, Mapping):
            continue
        name = str(entry.get("list") or "").strip()
        if not name:
            continue
        names.append(name)
        note = _normalize_multiline(entry.get("note"))
        if note:
            notes.append((name, note))
    return names, notes


def _extract_year_from_item(item: Mapping[str, Any], *, section: str) -> str | None:
    date_keys: tuple[str, ...]
    if section == "reads":
        date_keys = ("read_at", "created_at")
    elif section == "shortlist":
        date_keys = ("release_date", "updated_at")
    else:
        date_keys = ("decision_at", "updated_at")
    for key in date_keys:
        raw_val = _clean_optional_str(item.get(key))
        if not raw_val:
            continue
        match = _LEADING_YEAR_RE.match(raw_val)
        if match:
            return match.group(1)
    return None


def _build_markdown_filename_stem(
    item: Mapping[str, Any],
    *,
    section: str,
    filename_pattern: str = "title",
) -> str:
    if filename_pattern == "title":
        return _sanitize_markdown_filename(item.get("title"))

    raw_title = _clean_optional_str(item.get("title"))
    if filename_pattern == "author_title":
        raw_author = _clean_optional_str(item.get("author"))
        if raw_author and raw_title:
            candidate = f"{raw_author} - {raw_title}"
        elif raw_title:
            candidate = raw_title
        elif raw_author:
            candidate = raw_author
        else:
            candidate = ""
        return _sanitize_markdown_filename(candidate)

    if filename_pattern == "year_title":
        year = _extract_year_from_item(item, section=section)
        if year and raw_title:
            candidate = f"{year} - {raw_title}"
        elif year:
            candidate = f"{year} - untitled"
        else:
            candidate = raw_title or ""
        return _sanitize_markdown_filename(candidate)

    raise ValueError(
        f"Unsupported filename_pattern {filename_pattern!r}. "
        f"Use one of: {', '.join(MARKDOWN_FILENAME_PATTERNS)}."
    )


def _logseq_clean_value(value: Any) -> str:
    return _WHITESPACE_RE.sub(" ", str(value or "")).strip()


def _append_logseq_property(lines: list[str], key: str, value: Any) -> None:
    if value is None:
        return
    if isinstance(value, bool):
        lines.append(f"{key}:: {'true' if value else 'false'}")
        return
    if isinstance(value, (int, float)):
        if value != value:  # NaN guard
            return
        lines.append(f"{key}:: {value}")
        return
    cleaned = _logseq_clean_value(value)
    if cleaned:
        lines.append(f"{key}:: {cleaned}")


def _append_logseq_string_list(lines: list[str], key: str, values: list[str]) -> None:
    cleaned = [_logseq_clean_value(entry) for entry in values if _logseq_clean_value(entry)]
    if cleaned:
        lines.append(f"{key}:: {', '.join(cleaned)}")


def _render_logseq_book_markdown(item: Mapping[str, Any], *, section: str) -> str:
    title = str(item.get("title") or "").strip()
    author = str(item.get("author") or "").strip()
    status = "read" if section == "reads" else str(item.get("status") or "").strip()

    properties: list[str] = []
    _append_logseq_property(properties, "title", title or "Untitled")
    if author:
        _append_logseq_property(properties, "author", author)
    if status:
        _append_logseq_property(properties, "status", status)

    review_dimensions: dict[str, Any] = {}
    if section == "reads":
        rating = _normalize_rating(item.get("rating"))
        if rating is not None:
            _append_logseq_property(properties, "rating", rating)
        review_dimensions = parse_stored_review_dimensions(
            item.get("review_dimensions")
        )
        if review_dimensions:
            dim_summary = ", ".join(
                f"{REVIEW_DIMENSION_LABELS[dim_key]} {review_dimensions[dim_key]}/5"
                for dim_key in VALID_REVIEW_DIMENSIONS
                if dim_key in review_dimensions
            )
            _append_logseq_property(properties, "review_dimensions", dim_summary)
        read_at = _clean_optional_str(item.get("read_at"))
        if read_at:
            _append_logseq_property(properties, "read_at", read_at)

    isbn = _clean_optional_str(item.get("isbn"))
    if isbn:
        _append_logseq_property(properties, "isbn", isbn)

    raw_tags = item.get("tags")
    tags = [
        str(tag).strip()
        for tag in (raw_tags if isinstance(raw_tags, (list, tuple)) else ())
        if str(tag).strip()
    ]
    _append_logseq_string_list(properties, "tags", tags)

    page_count = _normalize_positive_int(item.get("page_count"))
    if page_count is not None:
        _append_logseq_property(properties, "page_count", page_count)
    audio_minutes = _normalize_positive_int(item.get("audio_minutes"))
    if audio_minutes is not None:
        _append_logseq_property(properties, "audio_minutes", audio_minutes)
    _append_logseq_string_list(properties, "moods", list(item.get("moods") or ()))
    _append_logseq_property(properties, "owned", bool(item.get("owned")))

    book_format = _clean_optional_str(item.get("book_format"))
    if book_format:
        _append_logseq_property(properties, "book_format", book_format)

    list_names, list_notes = _extract_list_names_and_notes(item.get("lists"))
    _append_logseq_string_list(properties, "lists", list_names)

    raw_awards = item.get("awards")
    award_labels = [
        formatted
        for entry in (raw_awards if isinstance(raw_awards, (list, tuple)) else ())
        if isinstance(entry, Mapping) and (formatted := format_award_display(entry))
    ]
    _append_logseq_string_list(properties, "awards", award_labels)

    for optional_key in (
        "recommended_by",
        "pace",
        "narrator",
        "translator",
        "original_language",
        "country",
        "content_warnings",
        "shelf_location",
        "acquisition_source",
        "acquired_at",
        "purchase_price",
        "replacement_value",
        "copy_condition",
        "inventory_status",
        "last_verified_at",
        "disposition_status",
        "deaccessioned_at",
        "disposal_proceeds",
    ):
        val = _clean_optional_str(item.get(optional_key))
        if val:
            _append_logseq_property(properties, optional_key, val)

    if section == "reads":
        if item.get("exclude_from_recommendations"):
            _append_logseq_property(properties, "exclude_from_recommendations", True)
        source = _clean_optional_str(item.get("source"))
        if source:
            _append_logseq_property(properties, "source", source)
    elif section == "shortlist":
        shortlist_position = _normalize_positive_int(item.get("shortlist_position"))
        if shortlist_position is not None:
            _append_logseq_property(
                properties, "shortlist_position", shortlist_position
            )
        release_date = _clean_optional_str(item.get("release_date"))
        if release_date:
            _append_logseq_property(properties, "release_date", release_date)
        source_url = _clean_optional_str(item.get("source_url"))
        if source_url:
            _append_logseq_property(properties, "source_url", source_url)
    elif section == "decisions":
        decision_at = _clean_optional_str(item.get("decision_at"))
        if decision_at:
            _append_logseq_property(properties, "decision_at", decision_at)
        if status == "dnf":
            dnf_reason = _clean_optional_str(item.get("dnf_reason"))
            if dnf_reason:
                _append_logseq_property(properties, "dnf_reason", dnf_reason)
            affects_taste = item.get("affects_taste")
            if isinstance(affects_taste, bool):
                _append_logseq_property(properties, "affects_taste", affects_taste)

    active_loan = item.get("active_loan")
    if isinstance(active_loan, Mapping):
        for loan_key, export_key in (
            ("direction", "loan_direction"),
            ("counterparty", "loan_counterparty"),
            ("loaned_at", "loaned_at"),
            ("due_at", "loan_due_at"),
            ("note", "loan_note"),
        ):
            loan_val = _clean_optional_str(active_loan.get(loan_key))
            if loan_val:
                _append_logseq_property(properties, export_key, loan_val)
        for hold_key, export_key in (
            ("hold_status", "hold_status"),
            ("queue_position", "hold_queue_position"),
            ("estimated_wait_days", "hold_estimated_wait_days"),
            ("pickup_expires_at", "hold_pickup_expires_at"),
        ):
            hold_value = active_loan.get(hold_key)
            if hold_value is not None:
                _append_logseq_property(properties, export_key, hold_value)

    raw_custom_fields = item.get("custom_fields")
    if isinstance(raw_custom_fields, Mapping):
        for cf_slug, cf_value in raw_custom_fields.items():
            clean_slug = str(cf_slug or "").strip()
            if clean_slug and cf_value is not None:
                _append_logseq_property(properties, f"custom_{clean_slug}", cf_value)

    heading_title = _WHITESPACE_RE.sub(" ", title).strip() or "Untitled"
    outline_lines: list[str] = [f"- # {heading_title}"]
    if author:
        clean_author = _WHITESPACE_RE.sub(" ", author).strip()
        if clean_author:
            outline_lines.append(f"  - *by {clean_author}*")

    if section == "reads":
        review = _normalize_multiline(item.get("review"))
        if review:
            outline_lines.append("- ## Review")
            for paragraph in review.split("\n"):
                if paragraph.strip():
                    outline_lines.append(f"  - {paragraph.strip()}")
        if review_dimensions:
            outline_lines.append("- ## Review Breakdown")
            for dim_key in VALID_REVIEW_DIMENSIONS:
                if dim_key in review_dimensions:
                    outline_lines.append(
                        f"  - **{REVIEW_DIMENSION_LABELS[dim_key]}**: {review_dimensions[dim_key]}/5"
                    )
    else:
        note = _normalize_multiline(item.get("note"))
        if note:
            outline_lines.append("- ## Notes")
            for paragraph in note.split("\n"):
                if paragraph.strip():
                    outline_lines.append(f"  - {paragraph.strip()}")

    if section == "reads":
        raw_completions = item.get("completions")
        completions = (
            raw_completions if isinstance(raw_completions, (list, tuple)) else ()
        )
        completion_blocks: list[str] = []
        for comp in completions:
            if not isinstance(comp, Mapping):
                continue
            comp_date = _clean_optional_str(comp.get("read_at")) or "Undated"
            comp_rating = _normalize_rating(comp.get("rating"))
            comp_review = _normalize_multiline(comp.get("review"))
            header = f"  - **{comp_date}**"
            if comp_rating is not None:
                header += f" — Rating: {comp_rating}/5"
            completion_blocks.append(header)
            if comp_review:
                for line in comp_review.split("\n"):
                    if line.strip():
                        completion_blocks.append(f"    - {line.strip()}")
        if completion_blocks:
            outline_lines.append("- ## Reading History")
            outline_lines.extend(completion_blocks)

    if award_labels:
        outline_lines.append("- ## Awards")
        for label in award_labels:
            outline_lines.append(f"  - {label}")

    raw_companion_links = item.get("companion_links")
    companion_links = (
        raw_companion_links
        if isinstance(raw_companion_links, (list, tuple))
        else ()
    )
    companion_link_lines: list[str] = []
    for link in companion_links:
        if not isinstance(link, Mapping):
            continue
        link_title = _clean_optional_str(link.get("title"))
        link_url = _clean_optional_str(link.get("url"))
        if not link_title or not link_url:
            continue
        safe_title = link_title.replace("[", "\\[").replace("]", "\\]")
        safe_url = link_url.replace("(", "%28").replace(")", "%29")
        link_note = _normalize_multiline(link.get("note"))
        if link_note:
            companion_link_lines.append(
                f"  - [{safe_title}]({safe_url}) — {link_note.replace(chr(10), ' ')}"
            )
        else:
            companion_link_lines.append(f"  - [{safe_title}]({safe_url})")
    if companion_link_lines:
        outline_lines.append("- ## Companion Links")
        outline_lines.extend(companion_link_lines)

    if list_notes:
        outline_lines.append("- ## List Notes")
        for name, note_text in list_notes:
            outline_lines.append(
                f"  - **{name}**: {note_text.replace(chr(10), ' ')}"
            )

    if section == "reads":
        raw_quotes = item.get("quotes")
        quotes = raw_quotes if isinstance(raw_quotes, (list, tuple)) else ()
        quote_lines: list[str] = []
        for quote in quotes:
            if not isinstance(quote, Mapping):
                continue
            quote_text = _normalize_multiline(quote.get("quote_text"))
            if not quote_text:
                continue
            collapsed_quote = " ".join(
                line.strip() for line in quote_text.split("\n") if line.strip()
            )
            quote_lines.append(f"  - > {collapsed_quote}")
            location = format_quote_location(
                _clean_optional_str(quote.get("location_type")),
                _clean_optional_str(quote.get("location_value")),
            )
            if location:
                quote_lines.append(f"    - — *{location}*")
            quote_note = _normalize_multiline(quote.get("note"))
            if quote_note:
                quote_lines.append(
                    f"    - Note: {quote_note.replace(chr(10), ' ')}"
                )
        if quote_lines:
            outline_lines.append("- ## Saved Quotes")
            outline_lines.extend(quote_lines)

    return "\n".join(properties) + "\n\n" + "\n".join(outline_lines) + "\n"


def _render_book_markdown(
    item: Mapping[str, Any],
    *,
    section: str,
    pkm_preset: str = "obsidian",
) -> str:
    if pkm_preset not in MARKDOWN_PKM_PRESETS:
        raise ValueError(
            f"Unsupported pkm_preset {pkm_preset!r}. "
            f"Use one of: {', '.join(MARKDOWN_PKM_PRESETS)}."
        )
    if pkm_preset == "logseq":
        return _render_logseq_book_markdown(item, section=section)

    title = str(item.get("title") or "").strip()
    author = str(item.get("author") or "").strip()
    status = "read" if section == "reads" else str(item.get("status") or "").strip()

    frontmatter: list[str] = ["---"]
    _append_yaml_scalar(frontmatter, "title", title)
    if author:
        _append_yaml_scalar(frontmatter, "author", author)
    if status:
        _append_yaml_scalar(frontmatter, "status", status)

    if section == "reads":
        rating = _normalize_rating(item.get("rating"))
        if rating is not None:
            _append_yaml_scalar(frontmatter, "rating", rating)
        if pkm_preset == "obsidian":
            review_dimensions = parse_stored_review_dimensions(
                item.get("review_dimensions")
            )
            if review_dimensions:
                frontmatter.append("review_dimensions:")
                for dim_key in VALID_REVIEW_DIMENSIONS:
                    if dim_key in review_dimensions:
                        frontmatter.append(
                            f"  {dim_key}: {review_dimensions[dim_key]}"
                        )
        read_at = _clean_optional_str(item.get("read_at"))
        if read_at:
            _append_yaml_scalar(frontmatter, "read_at", read_at)

    raw_tags = item.get("tags")
    tags = [
        str(tag).strip()
        for tag in (raw_tags if isinstance(raw_tags, (list, tuple)) else ())
        if str(tag).strip()
    ]

    list_names, list_notes = _extract_list_names_and_notes(item.get("lists"))
    raw_awards = item.get("awards")
    award_labels = [
        formatted
        for entry in (raw_awards if isinstance(raw_awards, (list, tuple)) else ())
        if isinstance(entry, Mapping) and (formatted := format_award_display(entry))
    ]

    if pkm_preset == "minimal":
        _append_yaml_string_list(frontmatter, "tags", tags)
    else:
        isbn = _clean_optional_str(item.get("isbn"))
        if isbn:
            _append_yaml_scalar(frontmatter, "isbn", isbn)

        _append_yaml_string_list(frontmatter, "tags", tags)

        page_count = _normalize_positive_int(item.get("page_count"))
        if page_count is not None:
            _append_yaml_scalar(frontmatter, "page_count", page_count)
        audio_minutes = _normalize_positive_int(item.get("audio_minutes"))
        if audio_minutes is not None:
            _append_yaml_scalar(frontmatter, "audio_minutes", audio_minutes)
        _append_yaml_string_list(frontmatter, "moods", list(item.get("moods") or ()))

        _append_yaml_scalar(frontmatter, "owned", bool(item.get("owned")))

        book_format = _clean_optional_str(item.get("book_format"))
        if book_format:
            _append_yaml_scalar(frontmatter, "book_format", book_format)

        _append_yaml_string_list(frontmatter, "lists", list_names)
        _append_yaml_string_list(frontmatter, "awards", award_labels)

        for optional_key in (
            "recommended_by",
            "pace",
            "narrator",
            "translator",
            "original_language",
            "country",
            "content_warnings",
            "shelf_location",
            "acquisition_source",
            "acquired_at",
            "purchase_price",
            "replacement_value",
            "copy_condition",
            "inventory_status",
            "last_verified_at",
            "disposition_status",
            "deaccessioned_at",
            "disposal_proceeds",
        ):
            val = _clean_optional_str(item.get(optional_key))
            if val:
                _append_yaml_scalar(frontmatter, optional_key, val)

        if section == "reads":
            if item.get("exclude_from_recommendations"):
                _append_yaml_scalar(
                    frontmatter, "exclude_from_recommendations", True
                )
            source = _clean_optional_str(item.get("source"))
            if source:
                _append_yaml_scalar(frontmatter, "source", source)
        elif section == "shortlist":
            shortlist_position = _normalize_positive_int(
                item.get("shortlist_position")
            )
            if shortlist_position is not None:
                _append_yaml_scalar(
                    frontmatter, "shortlist_position", shortlist_position
                )
            release_date = _clean_optional_str(item.get("release_date"))
            if release_date:
                _append_yaml_scalar(frontmatter, "release_date", release_date)
            source_url = _clean_optional_str(item.get("source_url"))
            if source_url:
                _append_yaml_scalar(frontmatter, "source_url", source_url)
        elif section == "decisions":
            decision_at = _clean_optional_str(item.get("decision_at"))
            if decision_at:
                _append_yaml_scalar(frontmatter, "decision_at", decision_at)
            if status == "dnf":
                dnf_reason = _clean_optional_str(item.get("dnf_reason"))
                if dnf_reason:
                    _append_yaml_scalar(frontmatter, "dnf_reason", dnf_reason)
                affects_taste = item.get("affects_taste")
                if isinstance(affects_taste, bool):
                    _append_yaml_scalar(
                        frontmatter, "affects_taste", affects_taste
                    )

        active_loan = item.get("active_loan")
        if isinstance(active_loan, Mapping):
            loan_direction = _clean_optional_str(active_loan.get("direction"))
            loan_counterparty = _clean_optional_str(
                active_loan.get("counterparty")
            )
            loaned_at = _clean_optional_str(active_loan.get("loaned_at"))
            loan_due_at = _clean_optional_str(active_loan.get("due_at"))
            loan_note = _clean_optional_str(active_loan.get("note"))
            if loan_direction:
                _append_yaml_scalar(frontmatter, "loan_direction", loan_direction)
            if loan_counterparty:
                _append_yaml_scalar(
                    frontmatter, "loan_counterparty", loan_counterparty
                )
            if loaned_at:
                _append_yaml_scalar(frontmatter, "loaned_at", loaned_at)
            if loan_due_at:
                _append_yaml_scalar(frontmatter, "loan_due_at", loan_due_at)
            if loan_note:
                _append_yaml_scalar(frontmatter, "loan_note", loan_note)
            for hold_key, export_key in (
                ("hold_status", "hold_status"),
                ("queue_position", "hold_queue_position"),
                ("estimated_wait_days", "hold_estimated_wait_days"),
                ("pickup_expires_at", "hold_pickup_expires_at"),
            ):
                hold_value = active_loan.get(hold_key)
                if hold_value is not None:
                    _append_yaml_scalar(frontmatter, export_key, hold_value)

    raw_custom_fields = item.get("custom_fields")
    if isinstance(raw_custom_fields, Mapping):
        non_empty_custom_fields = [
            (str(cf_slug).strip(), cf_value)
            for cf_slug, cf_value in raw_custom_fields.items()
            if str(cf_slug or "").strip() and cf_value is not None
        ]
        if non_empty_custom_fields:
            frontmatter.append("custom_fields:")
            for cf_slug, cf_value in non_empty_custom_fields:
                _append_yaml_scalar(frontmatter, f"  {cf_slug}", cf_value)

    frontmatter.append("---")

    heading_title = _WHITESPACE_RE.sub(" ", title).strip() or "Untitled"
    body_sections: list[str] = [f"# {heading_title}"]
    if author:
        clean_author = _WHITESPACE_RE.sub(" ", author).strip()
        if clean_author:
            body_sections.append(f"*by {clean_author}*")

    if section == "reads":
        review = _normalize_multiline(item.get("review"))
        if review:
            body_sections.append(f"## Review\n\n{review}")
        review_dimensions = parse_stored_review_dimensions(
            item.get("review_dimensions")
        )
        if review_dimensions:
            dimension_lines = [
                f"- **{REVIEW_DIMENSION_LABELS[dim_key]}**: {review_dimensions[dim_key]}/5"
                for dim_key in VALID_REVIEW_DIMENSIONS
                if dim_key in review_dimensions
            ]
            body_sections.append(
                "## Review Breakdown\n\n" + "\n".join(dimension_lines)
            )
    else:
        note = _normalize_multiline(item.get("note"))
        if note:
            body_sections.append(f"## Notes\n\n{note}")

    if section == "reads":
        raw_completions = item.get("completions")
        completions = (
            raw_completions if isinstance(raw_completions, (list, tuple)) else ()
        )
        completion_lines: list[str] = []
        for comp in completions:
            if not isinstance(comp, Mapping):
                continue
            comp_date = _clean_optional_str(comp.get("read_at")) or "Undated"
            comp_rating = _normalize_rating(comp.get("rating"))
            comp_review = _normalize_multiline(comp.get("review"))
            header = f"- **{comp_date}**"
            if comp_rating is not None:
                header += f" — Rating: {comp_rating}/5"
            if comp_review:
                indented_review = comp_review.replace("\n", "\n  ")
                completion_lines.append(f"{header}\n  {indented_review}")
            else:
                completion_lines.append(header)
        if completion_lines:
            body_sections.append(
                "## Reading History\n\n" + "\n".join(completion_lines)
            )

    if award_labels:
        award_lines = [f"- {label}" for label in award_labels]
        body_sections.append("## Awards\n\n" + "\n".join(award_lines))

    raw_companion_links = item.get("companion_links")
    companion_links = (
        raw_companion_links
        if isinstance(raw_companion_links, (list, tuple))
        else ()
    )
    companion_link_lines: list[str] = []
    for link in companion_links:
        if not isinstance(link, Mapping):
            continue
        link_title = _clean_optional_str(link.get("title"))
        link_url = _clean_optional_str(link.get("url"))
        if not link_title or not link_url:
            continue
        safe_title = link_title.replace("[", "\\[").replace("]", "\\]")
        safe_url = link_url.replace("(", "%28").replace(")", "%29")
        link_note = _normalize_multiline(link.get("note"))
        if link_note:
            companion_link_lines.append(
                f"- [{safe_title}]({safe_url}) — {link_note.replace(chr(10), ' ')}"
            )
        else:
            companion_link_lines.append(f"- [{safe_title}]({safe_url})")
    if companion_link_lines:
        body_sections.append(
            "## Companion Links\n\n" + "\n".join(companion_link_lines)
        )

    if list_notes:
        list_note_lines = [
            f"- **{name}**: {note_text.replace(chr(10), ' ')}"
            for name, note_text in list_notes
        ]
        body_sections.append("## List Notes\n\n" + "\n".join(list_note_lines))

    if section == "reads":
        raw_quotes = item.get("quotes")
        quotes = raw_quotes if isinstance(raw_quotes, (list, tuple)) else ()
        quote_blocks: list[str] = []
        for quote in quotes:
            if not isinstance(quote, Mapping):
                continue
            quote_text = _normalize_multiline(quote.get("quote_text"))
            if not quote_text:
                continue
            parts = [_format_blockquote(quote_text)]
            location = format_quote_location(
                _clean_optional_str(quote.get("location_type")),
                _clean_optional_str(quote.get("location_value")),
            )
            if location:
                parts.append(f"— *{location}*")
            quote_note = _normalize_multiline(quote.get("note"))
            if quote_note:
                parts.append(f"Note: {quote_note}")
            quote_blocks.append("\n\n".join(parts))
        if quote_blocks:
            body_sections.append(
                "## Saved Quotes\n\n" + "\n\n---\n\n".join(quote_blocks)
            )

    return "\n".join(frontmatter) + "\n\n" + "\n\n".join(body_sections) + "\n"


def export_library_markdown_zip(
    payload: Mapping[str, Any] | None = None,
    *,
    now: datetime | None = None,
    pkm_preset: str = "obsidian",
    filename_pattern: str = "title",
    folder_layout: str = "status",
) -> bytes:
    """Render the active profile library as a deterministic ZIP of per-book Markdown notes."""
    if pkm_preset not in MARKDOWN_PKM_PRESETS:
        raise ValueError(
            f"Unsupported pkm_preset {pkm_preset!r}. "
            f"Use one of: {', '.join(MARKDOWN_PKM_PRESETS)}."
        )
    if filename_pattern not in MARKDOWN_FILENAME_PATTERNS:
        raise ValueError(
            f"Unsupported filename_pattern {filename_pattern!r}. "
            f"Use one of: {', '.join(MARKDOWN_FILENAME_PATTERNS)}."
        )
    if folder_layout not in MARKDOWN_FOLDER_LAYOUTS:
        raise ValueError(
            f"Unsupported folder_layout {folder_layout!r}. "
            f"Use one of: {', '.join(MARKDOWN_FOLDER_LAYOUTS)}."
        )

    data = payload if payload is not None else build_library_export_payload(now=now)
    zip_timestamp = _resolve_zip_timestamp(data, now=now)
    buffer = io.BytesIO()
    flat_seen_names: set[str] = set()

    with zipfile.ZipFile(buffer, mode="w", compression=zipfile.ZIP_DEFLATED) as zf:
        for folder in ("reads", "shortlist", "decisions"):
            raw_items = data.get(folder)
            if not isinstance(raw_items, (list, tuple)):
                continue
            seen_names = flat_seen_names if folder_layout == "flat" else set()
            for item in raw_items:
                if not isinstance(item, Mapping):
                    continue
                base_stem = _build_markdown_filename_stem(
                    item,
                    section=folder,
                    filename_pattern=filename_pattern,
                )
                stem = base_stem
                suffix = 2
                while stem.casefold() in seen_names:
                    stem = f"{base_stem}-{suffix}"
                    suffix += 1
                seen_names.add(stem.casefold())

                entry_path = (
                    f"{stem}.md" if folder_layout == "flat" else f"{folder}/{stem}.md"
                )
                markdown = _render_book_markdown(
                    item, section=folder, pkm_preset=pkm_preset
                )
                info = zipfile.ZipInfo(filename=entry_path, date_time=zip_timestamp)
                info.compress_type = zipfile.ZIP_DEFLATED
                info.external_attr = 0o644 << 16
                zf.writestr(info, markdown.encode("utf-8"))

    return buffer.getvalue()


def _safe_embedded_json(value: Any) -> str:
    """Serialize JSON for an HTML <script> tag with closing sequences neutralized."""
    return (
        json.dumps(value, ensure_ascii=False, separators=(",", ":"))
        .replace("&", "\\u0026")
        .replace("<", "\\u003c")
        .replace(">", "\\u003e")
        .replace("\u2028", "\\u2028")
        .replace("\u2029", "\\u2029")
    )


def _html_escape(value: Any) -> str:
    return html.escape(str(value or ""), quote=True)


def _render_html_multiline(text: str) -> str:
    return _html_escape(text).replace("\n", "<br>")


def export_library_html(
    payload: Mapping[str, Any] | None = None,
    *,
    now: datetime | None = None,
) -> str:
    """Render the active profile library as a self-contained offline HTML5 catalog."""
    data = payload if payload is not None else build_library_export_payload(now=now)
    exported_at = _clean_optional_str(data.get("exported_at")) or (
        (now or datetime.now(UTC))
        .astimezone(UTC)
        .replace(microsecond=0)
        .isoformat()
        .replace("+00:00", "Z")
    )

    section_labels: dict[str, str] = {
        "reads": "Reads",
        "shortlist": "Shortlist",
        "decisions": "Decisions",
    }
    section_counts: dict[str, int] = {"reads": 0, "shortlist": 0, "decisions": 0}
    index_records: list[dict[str, Any]] = []
    cards_html: list[str] = []

    book_index = 0
    for section in ("reads", "shortlist", "decisions"):
        raw_items = data.get(section)
        if not isinstance(raw_items, (list, tuple)):
            continue
        for item in raw_items:
            if not isinstance(item, Mapping):
                continue
            section_counts[section] += 1
            title = str(item.get("title") or "").strip() or "Untitled"
            author = str(item.get("author") or "").strip()
            status = (
                "read"
                if section == "reads"
                else str(item.get("status") or "").strip() or section
            )
            rating = (
                _normalize_rating(item.get("rating")) if section == "reads" else None
            )
            date_label = ""
            date_value = ""
            if section == "reads":
                date_value = _clean_optional_str(item.get("read_at")) or ""
                if date_value:
                    date_label = f"Read {date_value}"
            elif section == "shortlist":
                date_value = _clean_optional_str(item.get("release_date")) or ""
                if date_value:
                    date_label = f"Release {date_value}"
            else:
                date_value = _clean_optional_str(item.get("decision_at")) or ""
                if date_value:
                    date_label = f"Decided {date_value[:10]}"

            isbn = _clean_optional_str(item.get("isbn")) or ""
            book_format = _clean_optional_str(item.get("book_format")) or ""
            page_count = _normalize_positive_int(item.get("page_count"))
            owned = bool(item.get("owned"))

            raw_tags = item.get("tags")
            tags = [
                str(tag).strip()
                for tag in (raw_tags if isinstance(raw_tags, (list, tuple)) else ())
                if str(tag).strip()
            ]
            list_names, list_notes = _extract_list_names_and_notes(item.get("lists"))

            review = (
                _normalize_multiline(item.get("review")) if section == "reads" else ""
            )
            note = (
                _normalize_multiline(item.get("note")) if section != "reads" else ""
            )

            raw_quotes = item.get("quotes") if section == "reads" else ()
            quotes_data: list[tuple[str, str, str]] = []
            for quote in raw_quotes if isinstance(raw_quotes, (list, tuple)) else ():
                if not isinstance(quote, Mapping):
                    continue
                quote_text = _normalize_multiline(quote.get("quote_text"))
                if not quote_text:
                    continue
                location = (
                    format_quote_location(
                        _clean_optional_str(quote.get("location_type")),
                        _clean_optional_str(quote.get("location_value")),
                    )
                    or ""
                )
                quote_note = _normalize_multiline(quote.get("note"))
                quotes_data.append((quote_text, location, quote_note))

            search_parts = [
                title,
                author,
                status,
                isbn,
                book_format,
                " ".join(tags),
                " ".join(list_names),
                review,
                note,
                " ".join(q[0] for q in quotes_data),
                " ".join(q[2] for q in quotes_data if q[2]),
            ]
            search_haystack = " ".join(part for part in search_parts if part).lower()

            index_records.append(
                {
                    "id": book_index,
                    "section": section,
                    "title": title,
                    "author": author,
                    "rating": rating,
                    "search": search_haystack,
                }
            )

            meta_badges: list[str] = [
                f'<span class="badge badge-section">{_html_escape(section_labels[section])}</span>'
            ]
            if status and status != section and not (section == "reads" and status == "read"):
                meta_badges.append(
                    f'<span class="badge">{_html_escape(status.replace("_", " "))}</span>'
                )
            if rating is not None:
                meta_badges.append(
                    f'<span class="badge badge-rating" aria-label="Rating {_html_escape(rating)} out of 5">★ {_html_escape(rating)}/5</span>'
                )
            if date_label:
                meta_badges.append(
                    f'<span class="meta-item">{_html_escape(date_label)}</span>'
                )
            if page_count is not None:
                meta_badges.append(
                    f'<span class="meta-item">{page_count} pp.</span>'
                )
            if book_format:
                meta_badges.append(
                    f'<span class="meta-item">{_html_escape(book_format)}</span>'
                )
            if owned:
                meta_badges.append('<span class="meta-item">Owned</span>')
            if isbn:
                meta_badges.append(
                    f'<span class="meta-item">ISBN {_html_escape(isbn)}</span>'
                )

            tags_html = ""
            if tags or list_names:
                pill_items = [
                    f'<span class="tag">#{_html_escape(tag)}</span>' for tag in tags
                ] + [
                    f'<span class="tag tag-list">{_html_escape(name)}</span>'
                    for name in list_names
                ]
                tags_html = f'<div class="tag-row">{"".join(pill_items)}</div>'

            body_parts: list[str] = []
            if review:
                body_parts.append(
                    '<div class="prose-block">'
                    '<h3 class="block-label">Review</h3>'
                    f'<p class="prose">{_render_html_multiline(review)}</p>'
                    "</div>"
                )
            if note:
                body_parts.append(
                    '<div class="prose-block">'
                    '<h3 class="block-label">Notes</h3>'
                    f'<p class="prose">{_render_html_multiline(note)}</p>'
                    "</div>"
                )
            if list_notes:
                ln_items = "".join(
                    f"<li><strong>{_html_escape(name)}:</strong> {_html_escape(note_text)}</li>"
                    for name, note_text in list_notes
                )
                body_parts.append(
                    '<div class="prose-block">'
                    '<h3 class="block-label">List notes</h3>'
                    f'<ul class="note-list">{ln_items}</ul>'
                    "</div>"
                )
            if quotes_data:
                quote_items: list[str] = []
                for q_text, q_loc, q_note in quotes_data:
                    loc_html = (
                        f'<footer class="quote-meta">— {_html_escape(q_loc)}</footer>'
                        if q_loc
                        else ""
                    )
                    qnote_html = (
                        f'<p class="quote-note">Note: {_render_html_multiline(q_note)}</p>'
                        if q_note
                        else ""
                    )
                    quote_items.append(
                        f'<blockquote class="quote-item"><p>{_render_html_multiline(q_text)}</p>{loc_html}{qnote_html}</blockquote>'
                    )
                quote_count = len(quotes_data)
                quote_heading = (
                    "1 saved quote" if quote_count == 1 else f"{quote_count} saved quotes"
                )
                body_parts.append(
                    '<details class="quotes-disclosure" open>'
                    f"<summary>{quote_heading}</summary>"
                    f'<div class="quotes-list">{"".join(quote_items)}</div>'
                    "</details>"
                )

            author_html = (
                f'<p class="book-author">by {_html_escape(author)}</p>'
                if author
                else ""
            )
            cards_html.append(
                f'<article class="book-card" data-book-id="{book_index}" data-section="{_html_escape(section)}">'
                '<header class="book-header">'
                f'<h2 class="book-title">{_html_escape(title)}</h2>'
                f"{author_html}"
                f'<div class="meta-row">{"".join(meta_badges)}</div>'
                f"{tags_html}"
                "</header>"
                f'{"".join(body_parts)}'
                "</article>"
            )
            book_index += 1

    total_books = sum(section_counts.values())
    embedded_json = _safe_embedded_json(
        {
            "exported_at": exported_at,
            "counts": {
                "all": total_books,
                "reads": section_counts["reads"],
                "shortlist": section_counts["shortlist"],
                "decisions": section_counts["decisions"],
            },
            "books": index_records,
        }
    )

    cards_markup = (
        "\n".join(cards_html)
        if cards_html
        else '<p class="empty-state">No books are in this library export yet.</p>'
    )
    exported_date_display = _html_escape(exported_at[:10])
    total_label = "1 book" if total_books == 1 else f"{total_books} books"

    return f"""<!DOCTYPE html>
<html lang="en">
<head>
<meta charset="utf-8">
<meta name="viewport" content="width=device-width, initial-scale=1">
<title>Bookward Library Catalog</title>
<style>
:root {{
  color-scheme: light dark;
  --bg: #fbf9f6;
  --surface: #ffffff;
  --surface-muted: #f3f1ed;
  --border: #d8dcd4;
  --text: #1b1c1a;
  --text-muted: #4b524a;
  --accent: #183b1e;
  --accent-soft: #e3efe3;
  --accent-text: #183b1e;
  --rating-bg: #f6eedc;
  --rating-text: #6e4800;
}}
@media (prefers-color-scheme: dark) {{
  :root {{
    --bg: #151715;
    --surface: #1e211e;
    --surface-muted: #262a26;
    --border: #363c36;
    --text: #f0eee9;
    --text-muted: #b5bcb4;
    --accent: #8dc48e;
    --accent-soft: #223524;
    --accent-text: #bfe4bf;
    --rating-bg: #352b16;
    --rating-text: #f2cf84;
  }}
}}
* {{ box-sizing: border-box; }}
body {{
  margin: 0;
  background: var(--bg);
  color: var(--text);
  font-family: -apple-system, BlinkMacSystemFont, "Segoe UI", Roboto, Helvetica, Arial, sans-serif;
  line-height: 1.55;
}}
.container {{
  max-width: 1040px;
  margin: 0 auto;
  padding: 2rem 1.25rem 4rem;
}}
.page-header {{
  border-bottom: 1px solid var(--border);
  padding-bottom: 1.25rem;
  margin-bottom: 1.5rem;
}}
.page-title {{
  margin: 0;
  font-size: clamp(1.5rem, 2.5vw, 2rem);
  letter-spacing: -0.015em;
}}
.page-subtitle {{
  margin: 0.35rem 0 0;
  color: var(--text-muted);
  font-size: 0.95rem;
}}
.controls {{
  display: flex;
  flex-wrap: wrap;
  gap: 0.75rem 1rem;
  align-items: center;
  justify-content: space-between;
  margin-bottom: 1rem;
}}
.filter-bar {{
  display: flex;
  flex-wrap: wrap;
  gap: 0.5rem;
}}
.filter-btn {{
  appearance: none;
  border: 1px solid var(--border);
  background: var(--surface);
  color: var(--text);
  border-radius: 999px;
  padding: 0.45rem 0.9rem;
  font-size: 0.9rem;
  font-weight: 500;
  cursor: pointer;
}}
.filter-btn[aria-pressed="true"] {{
  background: var(--accent);
  border-color: var(--accent);
  color: var(--bg);
}}
.filter-btn:focus-visible,
.search-input:focus-visible {{
  outline: 2px solid var(--accent);
  outline-offset: 2px;
}}
.search-wrap {{
  flex: 1 1 260px;
  max-width: 360px;
}}
.search-input {{
  width: 100%;
  min-height: 2.5rem;
  padding: 0.45rem 0.85rem;
  border-radius: 0.5rem;
  border: 1px solid var(--border);
  background: var(--surface);
  color: var(--text);
  font-size: 0.95rem;
}}
.results-summary {{
  margin: 0 0 1.25rem;
  color: var(--text-muted);
  font-size: 0.9rem;
}}
.catalog-grid {{
  display: grid;
  grid-template-columns: 1fr;
  gap: 1rem;
}}
.book-card {{
  background: var(--surface);
  border: 1px solid var(--border);
  border-radius: 0.75rem;
  padding: 1.25rem;
}}
.book-card[hidden] {{
  display: none;
}}
.book-title {{
  margin: 0;
  font-size: 1.15rem;
  line-height: 1.35;
}}
.book-author {{
  margin: 0.2rem 0 0;
  color: var(--text-muted);
  font-size: 0.95rem;
}}
.meta-row {{
  display: flex;
  flex-wrap: wrap;
  gap: 0.45rem 0.6rem;
  align-items: center;
  margin-top: 0.7rem;
}}
.badge {{
  display: inline-block;
  font-size: 0.78rem;
  font-weight: 600;
  padding: 0.15rem 0.55rem;
  border-radius: 999px;
  background: var(--surface-muted);
  color: var(--text);
  text-transform: capitalize;
}}
.badge-section {{
  background: var(--accent-soft);
  color: var(--accent-text);
}}
.badge-rating {{
  background: var(--rating-bg);
  color: var(--rating-text);
}}
.meta-item {{
  font-size: 0.85rem;
  color: var(--text-muted);
}}
.tag-row {{
  display: flex;
  flex-wrap: wrap;
  gap: 0.4rem;
  margin-top: 0.65rem;
}}
.tag {{
  font-size: 0.8rem;
  padding: 0.12rem 0.5rem;
  border-radius: 0.35rem;
  background: var(--surface-muted);
  color: var(--text-muted);
}}
.prose-block {{
  margin-top: 0.95rem;
  padding-top: 0.85rem;
  border-top: 1px solid var(--border);
}}
.block-label {{
  margin: 0 0 0.35rem;
  font-size: 0.8rem;
  font-weight: 600;
  text-transform: uppercase;
  letter-spacing: 0.04em;
  color: var(--text-muted);
}}
.prose {{
  margin: 0;
  font-size: 0.95rem;
}}
.note-list {{
  margin: 0;
  padding-left: 1.25rem;
  font-size: 0.92rem;
}}
.quotes-disclosure {{
  margin-top: 0.95rem;
  padding-top: 0.85rem;
  border-top: 1px solid var(--border);
}}
.quotes-disclosure summary {{
  cursor: pointer;
  font-size: 0.88rem;
  font-weight: 600;
  color: var(--accent-text);
}}
.quotes-list {{
  margin-top: 0.65rem;
  display: grid;
  gap: 0.65rem;
}}
.quote-item {{
  margin: 0;
  padding: 0.65rem 0.9rem;
  border-left: 3px solid var(--accent);
  background: var(--surface-muted);
  border-radius: 0 0.4rem 0.4rem 0;
}}
.quote-item p {{
  margin: 0;
  font-size: 0.92rem;
}}
.quote-meta {{
  margin-top: 0.35rem;
  font-size: 0.82rem;
  color: var(--text-muted);
}}
.quote-note {{
  margin-top: 0.35rem !important;
  font-size: 0.85rem;
  color: var(--text-muted);
}}
.empty-state {{
  padding: 2rem;
  text-align: center;
  color: var(--text-muted);
  background: var(--surface);
  border: 1px dashed var(--border);
  border-radius: 0.75rem;
}}
.sr-only {{
  position: absolute;
  width: 1px;
  height: 1px;
  padding: 0;
  margin: -1px;
  overflow: hidden;
  clip: rect(0, 0, 0, 0);
  white-space: nowrap;
  border: 0;
}}
@media print {{
  .controls {{ display: none; }}
  .book-card {{ break-inside: avoid; }}
}}
@media (prefers-reduced-motion: reduce) {{
  * {{ transition: none !important; animation: none !important; }}
}}
</style>
</head>
<body>
<main class="container">
  <header class="page-header">
    <h1 class="page-title">Bookward Library Catalog</h1>
    <p class="page-subtitle">Offline archive exported on {exported_date_display} · {total_label}</p>
  </header>

  <section class="controls" aria-label="Filter and search library">
    <div class="filter-bar" role="group" aria-label="Filter by section">
      <button type="button" class="filter-btn" data-section-filter="all" aria-pressed="true">All ({total_books})</button>
      <button type="button" class="filter-btn" data-section-filter="reads" aria-pressed="false">Reads ({section_counts["reads"]})</button>
      <button type="button" class="filter-btn" data-section-filter="shortlist" aria-pressed="false">Shortlist ({section_counts["shortlist"]})</button>
      <button type="button" class="filter-btn" data-section-filter="decisions" aria-pressed="false">Decisions ({section_counts["decisions"]})</button>
    </div>
    <div class="search-wrap">
      <label class="sr-only" for="catalog-search">Search books by title, author, tag, review, or quote</label>
      <input id="catalog-search" class="search-input" type="search" placeholder="Search title, author, tags, reviews, quotes…" autocomplete="off">
    </div>
  </section>

  <p id="results-summary" class="results-summary" aria-live="polite">Showing {total_label}</p>

  <section id="catalog-grid" class="catalog-grid" aria-label="Books">
{cards_markup}
  </section>
  <p id="no-matches" class="empty-state" hidden>No books match your current filter and search.</p>
</main>

<script id="bookward-catalog-data" type="application/json">{embedded_json}</script>
<script>
(function () {{
  var dataNode = document.getElementById("bookward-catalog-data");
  if (!dataNode) return;
  var catalog;
  try {{
    catalog = JSON.parse(dataNode.textContent || "{{}}");
  }} catch (_err) {{
    return;
  }}
  var books = Array.isArray(catalog.books) ? catalog.books : [];
  var cardsById = new Map();
  document.querySelectorAll("[data-book-id]").forEach(function (el) {{
    cardsById.set(Number(el.getAttribute("data-book-id")), el);
  }});
  var activeSection = "all";
  var searchInput = document.getElementById("catalog-search");
  var summaryEl = document.getElementById("results-summary");
  var noMatchesEl = document.getElementById("no-matches");
  var filterButtons = document.querySelectorAll("[data-section-filter]");

  function applyFilters() {{
    var query = (searchInput && searchInput.value ? searchInput.value : "").trim().toLowerCase();
    var visible = 0;
    for (var i = 0; i < books.length; i++) {{
      var item = books[i];
      var card = cardsById.get(item.id);
      if (!card) continue;
      var sectionMatch = activeSection === "all" || item.section === activeSection;
      var queryMatch = !query || (typeof item.search === "string" && item.search.indexOf(query) !== -1);
      var show = sectionMatch && queryMatch;
      card.hidden = !show;
      if (show) visible++;
    }}
    if (summaryEl) {{
      summaryEl.textContent = "Showing " + (visible === 1 ? "1 book" : visible + " books");
    }}
    if (noMatchesEl) {{
      noMatchesEl.hidden = !(books.length > 0 && visible === 0);
    }}
  }}

  filterButtons.forEach(function (btn) {{
    btn.addEventListener("click", function () {{
      activeSection = btn.getAttribute("data-section-filter") || "all";
      filterButtons.forEach(function (other) {{
        other.setAttribute("aria-pressed", other === btn ? "true" : "false");
      }});
      applyFilters();
    }});
  }});

  if (searchInput) {{
    searchInput.addEventListener("input", applyFilters);
  }}
}})();
</script>
</body>
</html>
"""
