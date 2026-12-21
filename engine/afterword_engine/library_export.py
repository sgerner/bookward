"""Stdlib CSV and JSON library export for the active Bookward profile."""

from __future__ import annotations

import csv
import io
import json
from collections.abc import Mapping
from datetime import UTC, datetime
from typing import Any

from .book_format import normalize_book_format
from .book_quotes import format_quotes_for_csv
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
from .reading_challenges import build_challenges_export_payload
from .shelf_acquisition import (
    normalize_acquired_at,
    normalize_acquisition_source,
    normalize_purchase_price,
    normalize_recommended_by,
    normalize_shelf_location,
)

LIBRARY_EXPORT_SCHEMA_VERSION = 1

LIBRARY_CSV_HEADERS: tuple[str, ...] = (
    "Title",
    "Author",
    "Narrator",
    "Translator",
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
    "Shelf Location",
    "Acquisition Source",
    "Acquired At",
    "Purchase Price",
    "Recommended By",
    "Moods",
    "Pace",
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
    return {
        "direction": str(loan.get("direction") or ""),
        "counterparty": str(loan.get("counterparty") or ""),
        "loaned_at": str(loan.get("loaned_at") or ""),
        "due_at": _clean_optional_str(loan.get("due_at")),
        "note": str(loan.get("note") or ""),
    }


def _csv_loan_cells(loan: Mapping[str, Any] | None) -> tuple[str, str, str, str, str]:
    if not loan:
        return ("", "", "", "", "")
    return (
        neutralize_csv_cell(str(loan.get("direction") or "")),
        neutralize_csv_cell(str(loan.get("counterparty") or "")),
        neutralize_csv_cell(str(loan.get("loaned_at") or "")),
        neutralize_csv_cell(str(loan.get("due_at") or "")),
        neutralize_csv_cell(str(loan.get("note") or "")),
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
            "SELECT id, title, author, rating, read_at, isbn, review, tags, "
            "content_warnings, page_count, audio_minutes, source, exclude_from_recommendations, created_at, "
            "owned, book_format, narrator, translator, "
            "shelf_location, acquisition_source, acquired_at, purchase_price, recommended_by, moods, pace "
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
                "SELECT id, name, description, created_at, updated_at "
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
                        "created_at": str(lrow["created_at"] or ""),
                        "updated_at": str(lrow["updated_at"] or ""),
                        "items": items_by_list.get(lid, []),
                    }
                )
        read_loans_map = (
            fetch_active_loans_by_read_ids(con, read_ids) if read_ids else {}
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
                }
                for quote in raw_quotes
            ]
            reads_payload.append(
                {
                    "title": str(item["title"] or ""),
                    "author": str(item["author"] or ""),
                    "narrator": normalize_contributor_credit(item["narrator"]),
                    "translator": normalize_contributor_credit(item["translator"]),
                    "rating": _normalize_rating(item["rating"]),
                    "read_at": _clean_optional_str(item["read_at"]),
                    "isbn": _clean_optional_str(item["isbn"]),
                    "review": str(item["review"] or ""),
                    "content_warnings": _clean_optional_str(item["content_warnings"]),
                    "tags": parse_stored_personal_tags(item["tags"]),
                    "page_count": _normalize_positive_int(item["page_count"]),
                    "audio_minutes": _normalize_positive_int(item["audio_minutes"]),
                    "source": str(item["source"] or ""),
                    "exclude_from_recommendations": bool(
                        item["exclude_from_recommendations"]
                    ),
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
                    "recommended_by": normalize_recommended_by(item["recommended_by"]),
                    "created_at": str(item["created_at"] or ""),
                    "completions": completions,
                    "quotes": quotes,
                    "lists": read_list_memberships.get(read_id, []),
                    "active_loan": _format_export_active_loan(
                        read_loans_map.get(read_id)
                    ),
                }
            )

        shortlist_rows = con.execute(
            "SELECT id, title, author, status, note, content_warnings, tags, page_count, audio_minutes, release_date, "
            "source_url, shortlist_position, isbn10, isbn13, updated_at, "
            "owned, book_format, narrator, translator, "
            "shelf_location, acquisition_source, acquired_at, purchase_price, recommended_by, moods, pace "
            "FROM candidates "
            "WHERE status IN ('saved', 'imported') "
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

        shortlist_payload: list[dict[str, Any]] = [
            {
                "title": str(item["title"] or ""),
                "author": str(item["author"] or ""),
                "narrator": normalize_contributor_credit(item["narrator"]),
                "translator": normalize_contributor_credit(item["translator"]),
                "status": str(item["status"] or ""),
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
                "recommended_by": normalize_recommended_by(item["recommended_by"]),
                "updated_at": str(item["updated_at"] or ""),
                "lists": candidate_list_memberships.get(int(item["id"]), []),
                "active_loan": _format_export_active_loan(
                    shortlist_loans_map.get(int(item["id"]))
                ),
            }
            for item in shortlist_rows
        ]

        decision_query = (
            "SELECT c.id, c.title, c.author, c.status, c.note, c.content_warnings, c.tags, c.page_count, c.audio_minutes, "
            "c.isbn10, c.isbn13, c.owned, c.book_format, c.narrator, c.translator, "
            "c.shelf_location, c.acquisition_source, c.acquired_at, c.purchase_price, c.recommended_by, "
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
            "OR c.status = 'dnf' OR c.status = 'maybe_later') "
            "ORDER BY "
            "COALESCE(unixepoch(decision_at, 'subsec'), 0) DESC, "
            "decision_at DESC, active_decision_id DESC, c.id DESC"
        )
        decision_rows = con.execute(decision_query).fetchall()

        decisions_payload: list[dict[str, Any]] = []
        for item in decision_rows:
            decision_status = str(item["status"] or "")
            is_dnf = decision_status == "dnf"
            decisions_payload.append(
                {
                    "title": str(item["title"] or ""),
                    "author": str(item["author"] or ""),
                    "narrator": normalize_contributor_credit(item["narrator"]),
                    "translator": normalize_contributor_credit(item["translator"]),
                    "status": decision_status,
                    "note": str(item["note"] or ""),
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
                    "recommended_by": normalize_recommended_by(item["recommended_by"]),
                    "decision_at": str(item["decision_at"] or ""),
                    "lists": candidate_list_memberships.get(int(item["id"]), []),
                    "content_warnings": _clean_optional_str(item["content_warnings"]),
                    "dnf_reason": (
                        normalize_dnf_reason(item["dnf_reason"]) if is_dnf else None
                    ),
                    "affects_taste": (
                        normalize_stored_affects_taste(item["affects_taste"])
                        if is_dnf
                        else None
                    ),
                }
            )

        challenges_payload = build_challenges_export_payload(con)

    return {
        "schema_version": LIBRARY_EXPORT_SCHEMA_VERSION,
        "exported_at": exported_at,
        "reads": reads_payload,
        "shortlist": shortlist_payload,
        "decisions": decisions_payload,
        "challenges": challenges_payload,
        "lists": lists_payload,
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


def export_library_csv(payload: Mapping[str, Any] | None = None) -> str:
    """Render the active profile library as a formula-safe UTF-8 CSV string."""
    data = payload if payload is not None else build_library_export_payload()
    buffer = io.StringIO()
    writer = csv.writer(buffer, lineterminator="\r\n")
    writer.writerow(LIBRARY_CSV_HEADERS)

    for item in data.get("reads", ()):
        completions = item.get("completions") or ()
        read_count = len(completions) if completions else 1
        quotes = item.get("quotes") or ()
        lists_cell, list_notes_cell = _format_list_memberships(item.get("lists"))
        writer.writerow(
            (
                neutralize_csv_cell(str(item.get("title") or "")),
                neutralize_csv_cell(str(item.get("author") or "")),
                neutralize_csv_cell(str(item.get("narrator") or "")),
                neutralize_csv_cell(str(item.get("translator") or "")),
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
                neutralize_csv_cell(", ".join(item.get("moods") or ())),
                neutralize_csv_cell(str(item.get("pace") or "")),
            )
        )

    for item in data.get("shortlist", ()):
        lists_cell, list_notes_cell = _format_list_memberships(item.get("lists"))
        writer.writerow(
            (
                neutralize_csv_cell(str(item.get("title") or "")),
                neutralize_csv_cell(str(item.get("author") or "")),
                neutralize_csv_cell(str(item.get("narrator") or "")),
                neutralize_csv_cell(str(item.get("translator") or "")),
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
                neutralize_csv_cell(", ".join(item.get("moods") or ())),
                neutralize_csv_cell(str(item.get("pace") or "")),
            )
        )

    for item in data.get("decisions", ()):
        is_dnf = str(item.get("status") or "") == "dnf"
        raw_dnf_reason = item.get("dnf_reason") if is_dnf else None
        raw_affects_taste = item.get("affects_taste") if is_dnf else None
        lists_cell, list_notes_cell = _format_list_memberships(item.get("lists"))
        writer.writerow(
            (
                neutralize_csv_cell(str(item.get("title") or "")),
                neutralize_csv_cell(str(item.get("author") or "")),
                neutralize_csv_cell(str(item.get("narrator") or "")),
                neutralize_csv_cell(str(item.get("translator") or "")),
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
                "", "", "", "", "",
                neutralize_csv_cell(str(item.get("shelf_location") or "")),
                neutralize_csv_cell(str(item.get("acquisition_source") or "")),
                neutralize_csv_cell(str(item.get("acquired_at") or "")),
                neutralize_csv_cell(str(item.get("purchase_price") or "")),
                neutralize_csv_cell(str(item.get("recommended_by") or "")),
                neutralize_csv_cell(", ".join(item.get("moods") or ())),
                neutralize_csv_cell(str(item.get("pace") or "")),
            )
        )

    return buffer.getvalue()


def export_library_json(payload: Mapping[str, Any] | None = None) -> str:
    """Render the active profile library as formatted UTF-8 JSON."""
    data = payload if payload is not None else build_library_export_payload()
    return json.dumps(data, ensure_ascii=False, indent=2) + "\n"
