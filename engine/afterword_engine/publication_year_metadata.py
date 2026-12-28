"""Attach strictly verified Open Library first-work-publication years.

The ranker consumes only ``first_publication_year``. It never interprets a
generic release date itself, which keeps edition dates and unverified catalog
values out of the publication-era feature.
"""

from __future__ import annotations

from collections.abc import Mapping, MutableMapping, Sequence
from datetime import UTC, date, datetime
import hashlib
import json
import re
import sqlite3
import threading
import time
from typing import Any

from .identity import book_openlibrary_work_id, read_metadata_identity_hash
from .read_dates import read_day


PUBLICATION_YEAR_FIELD = "first_publication_year"
_FIRST_PUBLICATION_FIELDS = frozenset({"first_publish_year", "first_publish_date"})
_MIN_YEAR = 1000
_MAX_YEAR = 2100
_QUERY_BATCH_SIZE = 400
_WORKER_YIELD_SECONDS = 0.0002


def _json_object(value: Any) -> dict[str, Any]:
    if isinstance(value, Mapping):
        return dict(value)
    if not isinstance(value, str) or not value:
        return {}
    try:
        decoded = json.loads(value)
    except (TypeError, ValueError, json.JSONDecodeError):
        return {}
    return decoded if isinstance(decoded, dict) else {}


def _strict_work_id(value: Any) -> str:
    """Accept a canonical Open Library work path, never an edition or alias."""
    raw = str(value or "").strip()
    canonical = book_openlibrary_work_id({"openlibrary_work_id": raw})
    return canonical if raw and canonical == raw else ""


def _read_year(value: Any) -> int | None:
    day = read_day(value)
    return day.year if day is not None else None


def _explicit_payload_year(value: Any, source_field: Any) -> int | None:
    """Parse the retained raw Open Library work publication value strictly."""
    text = str(value or "")
    field = str(source_field or "")
    if field not in _FIRST_PUBLICATION_FIELDS:
        return None
    if field == "first_publish_year":
        if not re.fullmatch(r"\d{4}", text):
            return None
        year = int(text)
        return year if _MIN_YEAR <= year <= _MAX_YEAR else None

    if re.fullmatch(r"\d{4}", text):
        year = int(text)
        return year if _MIN_YEAR <= year <= _MAX_YEAR else None
    if re.fullmatch(r"\d{4}-\d{2}", text):
        text = f"{text}-01"
    if not re.fullmatch(r"\d{4}-\d{2}-\d{2}", text):
        return None
    try:
        parsed = date.fromisoformat(text)
    except ValueError:
        return None
    return parsed.year if _MIN_YEAR <= parsed.year <= _MAX_YEAR else None


def _hashed_release_year(
    value: Any,
    field_info: Any,
    *,
    work_id: str,
) -> int | None:
    if not isinstance(field_info, Mapping):
        return None
    text = str(value or "")
    if (
        not text
        or field_info.get("provider") != "openlibrary"
        or field_info.get("provider_id") != work_id
        or field_info.get("source_field") not in _FIRST_PUBLICATION_FIELDS
        or field_info.get("value_sha256") != hashlib.sha256(text.encode("utf-8")).hexdigest()
        or not re.fullmatch(r"\d{4}-\d{2}-\d{2}", text)
    ):
        return None
    try:
        parsed = date.fromisoformat(text)
    except ValueError:
        return None
    return parsed.year if _MIN_YEAR <= parsed.year <= _MAX_YEAR else None


def _ledger_payload_years(ledger_rows: Sequence[Mapping[str, Any]], work_id: str) -> set[int]:
    years: set[int] = set()
    for ledger in ledger_rows:
        if (
            ledger.get("provider") != "openlibrary"
            or ledger.get("provider_id") != work_id
        ):
            continue
        source = _json_object(ledger.get("source_payload"))
        field = str(ledger.get("field") or "")
        field_provenance = source.get("field_provenance")
        payload = source.get("payload")
        if (
            not field
            or source.get("field") != field
            or not isinstance(field_provenance, Mapping)
            or field_provenance.get("provider") != "openlibrary"
            or field_provenance.get("provider_id") != work_id
            or not isinstance(payload, Mapping)
            or payload.get("key") != work_id
            or payload.get("publication_date_source_field") not in _FIRST_PUBLICATION_FIELDS
        ):
            continue
        year = _explicit_payload_year(
            payload.get("publication_date"),
            payload.get("publication_date_source_field"),
        )
        if year is not None:
            years.add(year)
    return years


def _fetch_entity_ledger_rows(db, entity_type: str, entity_ids: Sequence[int]):
    found: dict[int, list[dict[str, Any]]] = {}
    in_worker = threading.current_thread() is not threading.main_thread()
    for start in range(0, len(entity_ids), _QUERY_BATCH_SIZE):
        if in_worker and start:
            time.sleep(_WORKER_YIELD_SECONDS)
        batch = entity_ids[start : start + _QUERY_BATCH_SIZE]
        if not batch:
            continue
        marks = ",".join("?" for _ in batch)
        try:
            rows = db.execute(
                "SELECT entity_id,field,provider,provider_id,source_payload "
                "FROM metadata_field_provenance WHERE entity_type=? "
                "AND provider='openlibrary' "
                f"AND entity_id IN ({marks})",
                (entity_type, *batch),
            ).fetchall()
        except sqlite3.OperationalError as exc:
            if "no such table: metadata_field_provenance" not in str(exc).casefold():
                raise
            return found
        for idx, row in enumerate(rows):
            if in_worker and idx and idx % 128 == 0:
                time.sleep(_WORKER_YIELD_SECONDS)
            item = dict(row)
            found.setdefault(int(item["entity_id"]), []).append(item)
    return found


def _fetch_read_metadata(db, read_ids: Sequence[int]):
    found: dict[int, dict[str, Any]] = {}
    in_worker = threading.current_thread() is not threading.main_thread()
    include_identity_provider = True
    for start in range(0, len(read_ids), _QUERY_BATCH_SIZE):
        if in_worker and start:
            time.sleep(_WORKER_YIELD_SECONDS)
        batch = read_ids[start : start + _QUERY_BATCH_SIZE]
        if not batch:
            continue
        marks = ",".join("?" for _ in batch)
        if include_identity_provider:
            try:
                rows = db.execute(
                    "SELECT read_id,verified_work_id,identity_provider,"
                    "identity_provider_id,identity_hash,release_date,metadata_provenance "
                    "FROM read_metadata WHERE read_id IN (" + marks + ")",
                    tuple(batch),
                ).fetchall()
            except sqlite3.OperationalError as exc:
                err = str(exc).casefold()
                if "no such column:" not in err or "identity_provider" not in err:
                    raise
                include_identity_provider = False
                rows = db.execute(
                    "SELECT read_id,verified_work_id,identity_hash,release_date,metadata_provenance "
                    "FROM read_metadata WHERE read_id IN (" + marks + ")",
                    tuple(batch),
                ).fetchall()
        else:
            rows = db.execute(
                "SELECT read_id,verified_work_id,identity_hash,release_date,metadata_provenance "
                "FROM read_metadata WHERE read_id IN (" + marks + ")",
                tuple(batch),
            ).fetchall()
        found.update({int(row["read_id"]): dict(row) for row in rows})
    return found


def _fetch_candidate_quality(db, candidate_ids: Sequence[int]):
    found: dict[int, dict[str, Any]] = {}
    in_worker = threading.current_thread() is not threading.main_thread()
    for start in range(0, len(candidate_ids), _QUERY_BATCH_SIZE):
        if in_worker and start:
            time.sleep(_WORKER_YIELD_SECONDS)
        batch = candidate_ids[start : start + _QUERY_BATCH_SIZE]
        if not batch:
            continue
        marks = ",".join("?" for _ in batch)
        rows = db.execute(
            "SELECT candidate_id,quality_status,provider,work_id "
            "FROM candidate_quality WHERE candidate_id IN (" + marks + ")",
            tuple(batch),
        ).fetchall()
        found.update({int(row["candidate_id"]): dict(row) for row in rows})
    return found


def _entity_ids(items: Sequence[Mapping[str, Any]]) -> list[int]:
    found = set()
    for item in items:
        try:
            entity_id = int(item.get("id"))
        except (TypeError, ValueError, OverflowError):
            continue
        if entity_id > 0:
            found.add(entity_id)
    return sorted(found)


def _read_metadata_identity_matches(
    read: Mapping[str, Any], metadata: Mapping[str, Any]
) -> bool:
    # A projected catalog work is not part of the imported read identity used
    # to create the metadata fingerprint. Check that identity independently,
    # then reject any contradictory projections rather than silently ignoring
    # them when a raw work ID happens to take precedence.
    original = {key: read.get(key) for key in ("title", "author", "isbn", "openlibrary_work_id")}
    if str(metadata.get("identity_hash") or "") != read_metadata_identity_hash(original):
        return False
    work_id = _strict_work_id(metadata.get("verified_work_id"))
    if not work_id:
        return False
    for field in (
        "openlibrary_work_id", "quality_openlibrary_work_id", "quality_work_id", "work_id",
        "read_metadata_work_id", "read_metadata_identity_provider_id",
    ):
        value = read.get(field)
        if value and book_openlibrary_work_id({"openlibrary_work_id": value}) != work_id:
            return False
    for field in ("quality_provider", "read_metadata_identity_provider"):
        if read.get(field) and str(read[field]).strip().casefold() != "openlibrary":
            return False
    if (read.get("quality_provider") or read.get("read_metadata_identity_provider")) and (
        str(metadata.get("identity_provider") or "").strip().casefold() != "openlibrary"
    ):
        return False
    if read.get("read_metadata_identity_provider_id") and (
        book_openlibrary_work_id({"openlibrary_work_id": metadata.get("identity_provider_id")}) != work_id
    ):
        return False
    projected_hash = read.get("read_metadata_identity_hash")
    return not projected_hash or str(projected_hash) == str(metadata.get("identity_hash") or "")


def _verified_read_year(
    read: Mapping[str, Any],
    metadata: Mapping[str, Any] | None,
    ledger_rows: Sequence[Mapping[str, Any]],
    *,
    identity_verified: bool | None = None,
) -> int | None:
    if not isinstance(metadata, Mapping):
        return None
    if identity_verified is False:
        return None
    if identity_verified is None and not _read_metadata_identity_matches(read, metadata):
        return None
    work_id = _strict_work_id(metadata.get("verified_work_id"))
    current_work_id = book_openlibrary_work_id(read)
    if not work_id or (current_work_id and current_work_id != work_id):
        return None

    provenance = _json_object(metadata.get("metadata_provenance"))
    fields = provenance.get("fields")
    release_info = fields.get("release_date") if isinstance(fields, Mapping) else None
    years = set(_ledger_payload_years(ledger_rows, work_id))
    direct_year = _hashed_release_year(metadata.get("release_date"), release_info, work_id=work_id)
    if direct_year is not None:
        years.add(direct_year)
    if len(years) != 1:
        return None

    year = next(iter(years))
    read_year = _read_year(read.get("read_at"))
    if read_year is None or year > read_year:
        return None
    return year


def _verified_candidate_year(
    candidate: Mapping[str, Any],
    quality: Mapping[str, Any] | None,
    ledger_rows: Sequence[Mapping[str, Any]],
    *,
    max_work_year: int | None = None,
) -> int | None:
    if not isinstance(quality, Mapping) or quality.get("quality_status") != "accepted":
        return None
    if quality.get("provider") != "openlibrary":
        return None
    work_id = _strict_work_id(quality.get("work_id"))
    if not work_id:
        return None
    passed_work_id = candidate.get("quality_work_id")
    if passed_work_id and _strict_work_id(passed_work_id) != work_id:
        return None

    years: set[int] = set()
    release_date = candidate.get("release_date")
    for ledger in ledger_rows:
        if (
            ledger.get("provider") != "openlibrary"
            or ledger.get("provider_id") != work_id
        ):
            continue
        source = _json_object(ledger.get("source_payload"))
        field = str(ledger.get("field") or "")
        field_provenance = source.get("field_provenance")
        payload = source.get("payload")
        if (
            field
            and source.get("field") == field
            and isinstance(field_provenance, Mapping)
            and field_provenance.get("provider") == "openlibrary"
            and field_provenance.get("provider_id") == work_id
            and isinstance(payload, Mapping)
            and payload.get("key") == work_id
            and payload.get("publication_date_source_field") in _FIRST_PUBLICATION_FIELDS
        ):
            payload_year = _explicit_payload_year(
                payload.get("publication_date"),
                payload.get("publication_date_source_field"),
            )
            if payload_year is not None:
                years.add(payload_year)
        if field == "release_date" and source.get("field") == "release_date":
            direct_year = _hashed_release_year(
                release_date, field_provenance, work_id=work_id
            )
            if direct_year is not None:
                years.add(direct_year)
    if len(years) != 1:
        return None
    year = next(iter(years))
    resolved_max_year = (
        max_work_year
        if max_work_year is not None
        else datetime.now(UTC).date().year + 1
    )
    return year if year <= resolved_max_year else None


def attach_publication_years(
    db,
    reads: Sequence[MutableMapping[str, Any]],
    candidates: Sequence[MutableMapping[str, Any]],
) -> None:
    """Attach a fail-closed ``first_publication_year`` to each mutable row.

    Read years require a current read-metadata identity hash and are bounded by
    the read year. Candidate years require accepted Open Library work identity.
    For both entities, direct dates need matching field hashes; retained raw
    payloads must identify the same work and name an explicit first-publication
    field. Conflicting evidence and malformed values remain unknown.
    """
    mutable_reads = [item for item in reads if isinstance(item, MutableMapping)]
    mutable_candidates = [item for item in candidates if isinstance(item, MutableMapping)]
    for item in (*mutable_reads, *mutable_candidates):
        item[PUBLICATION_YEAR_FIELD] = None
        item["publication_work_id"] = None

    read_ids = _entity_ids(mutable_reads)
    candidate_ids = _entity_ids(mutable_candidates)
    if not read_ids and not candidate_ids:
        return

    read_metadata = _fetch_read_metadata(db, read_ids)
    read_ledger = _fetch_entity_ledger_rows(db, "read", read_ids)
    candidate_quality = _fetch_candidate_quality(db, candidate_ids)
    candidate_ledger = _fetch_entity_ledger_rows(db, "candidate", candidate_ids)

    in_worker = threading.current_thread() is not threading.main_thread()
    if in_worker:
        time.sleep(_WORKER_YIELD_SECONDS)
    for idx, read in enumerate(mutable_reads):
        if in_worker and idx and idx % 64 == 0:
            time.sleep(_WORKER_YIELD_SECONDS)
        try:
            read_id = int(read.get("id"))
        except (TypeError, ValueError, OverflowError):
            continue
        metadata = read_metadata.get(read_id)
        identity_matches = bool(
            isinstance(metadata, Mapping)
            and _read_metadata_identity_matches(read, metadata)
        )
        read[PUBLICATION_YEAR_FIELD] = _verified_read_year(
            read,
            metadata,
            read_ledger.get(read_id, ()),
            identity_verified=identity_matches,
        )
        if identity_matches and metadata is not None:
            work_id = _strict_work_id(metadata.get("verified_work_id"))
            current_work_id = book_openlibrary_work_id(read)
            provider = str(metadata.get("identity_provider") or "").strip().casefold()
            if provider:
                provider_work_id = book_openlibrary_work_id(
                    {"openlibrary_work_id": metadata.get("identity_provider_id") or ""}
                )
                provider_verified = (
                    provider == "openlibrary" and provider_work_id == work_id
                )
            else:
                provider_verified = read[PUBLICATION_YEAR_FIELD] is not None
            if (
                work_id
                and provider_verified
                and (not current_work_id or current_work_id == work_id)
            ):
                read["publication_work_id"] = work_id
    max_work_year = datetime.now(UTC).date().year + 1
    for idx, candidate in enumerate(mutable_candidates):
        if in_worker and idx and idx % 64 == 0:
            time.sleep(_WORKER_YIELD_SECONDS)
        try:
            candidate_id = int(candidate.get("id"))
        except (TypeError, ValueError, OverflowError):
            continue
        candidate[PUBLICATION_YEAR_FIELD] = _verified_candidate_year(
            candidate,
            candidate_quality.get(candidate_id),
            candidate_ledger.get(candidate_id, ()),
            max_work_year=max_work_year,
        )
        if candidate[PUBLICATION_YEAR_FIELD] is not None:
            candidate["publication_work_id"] = _strict_work_id(
                candidate_quality[candidate_id].get("work_id")
            )
