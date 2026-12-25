#!/usr/bin/env python3
"""Evaluate candidate pool coverage and pre-read ranking on organic reads.

Reads the SQLite database in read-only mode (``file:...?mode=ro``) and measures
how often post-baseline organic reads appeared in the active accepted candidate
pool and where they were ranked in recommendation runs prior to being read.
"""

from __future__ import annotations

import argparse
from datetime import UTC, date, datetime
from email.utils import parsedate_to_datetime
import json
import math
from pathlib import Path
import sqlite3
import statistics
import sys
from typing import Any

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
from afterword_engine.database import (
    fetch_earliest_read_at_map,
    resolve_earliest_read_at,
)
from afterword_engine.identity import (
    AsymmetricIdentityLookup,
    book_openlibrary_work_id,
    read_metadata_identity_hash,
)
from afterword_engine.ingestion import read_identity_rows_with_current_verified_work_ids
from afterword_engine.learning import HISTORICAL_READ_SOURCES
from afterword_engine.read_dates import day_precision_pre_read_cutoff, read_day


DEFAULT_SINCE = "2026-09-21"
EXCLUDED_READ_SOURCES = (HISTORICAL_READ_SOURCES - {"goodreads_rss"}) | {"demo"}


def _connect_readonly(db_path: Path) -> sqlite3.Connection:
    resolved = db_path.resolve()
    con = sqlite3.connect(f"file:{resolved}?mode=ro", uri=True)
    con.row_factory = sqlite3.Row
    return con


def _parse_utc_timestamp(value: Any) -> tuple[datetime | None, bool]:
    """Parse supported SQLite, ISO-8601, slash, or RFC-2822 values into UTC.

    Returns ``(timestamp_utc, day_precision)`` where ``day_precision`` is True
    when the input carries only a calendar day (or midnight RFC-2822 from
    Goodreads RSS).
    """
    raw = str(value or "").strip()
    if not raw:
        return None, False
    if "T" not in raw and " " not in raw:
        day = read_day(raw)
        if day is None:
            return None, False
        return datetime(day.year, day.month, day.day, tzinfo=UTC), True
    try:
        parsed = datetime.fromisoformat(raw)
    except ValueError:
        try:
            parsed = parsedate_to_datetime(raw)
        except (TypeError, ValueError, IndexError, OverflowError):
            return None, False
        if parsed is None:
            return None, False
        if (
            parsed.hour == 0
            and parsed.minute == 0
            and parsed.second == 0
            and parsed.microsecond == 0
        ):
            try:
                utc_day = (
                    parsed.replace(tzinfo=UTC).date()
                    if parsed.tzinfo is None
                    else parsed.astimezone(UTC).date()
                )
            except OverflowError:
                return None, False
            return (
                datetime(utc_day.year, utc_day.month, utc_day.day, tzinfo=UTC),
                True,
            )
    if parsed.tzinfo is None:
        parsed = parsed.replace(tzinfo=UTC)
    else:
        try:
            parsed = parsed.astimezone(UTC)
        except OverflowError:
            return None, False
    return parsed, False


_UNSET: object = object()


def _read_completion_day(
    read: dict[str, Any] | sqlite3.Row,
    *,
    earliest_read_at: Any = _UNSET,
) -> date | None:
    effective_read_at = (
        read["read_at"] if earliest_read_at is _UNSET else earliest_read_at
    )
    raw_read_at = str(effective_read_at or "").strip()
    if raw_read_at:
        return read_day(raw_read_at)
    return read_day(read["created_at"])


def _read_cutoff(
    read: dict[str, Any] | sqlite3.Row,
    *,
    earliest_read_at: Any = _UNSET,
) -> datetime | None:
    """Return the UTC pre-read cutoff timestamp for an organic read row."""
    effective_read_at = (
        read["read_at"] if earliest_read_at is _UNSET else earliest_read_at
    )
    raw_read_at = str(effective_read_at or "").strip()
    created_ts, _ = _parse_utc_timestamp(read["created_at"])
    if not raw_read_at:
        return created_ts
    read_ts, day_precision = _parse_utc_timestamp(raw_read_at)
    if read_ts is None:
        return None
    if day_precision:
        return day_precision_pre_read_cutoff(
            read_ts, created_ts, source=read["source"]
        )
    return read_ts


def _project_read_metadata_identities(
    reads: list[sqlite3.Row],
    metadata_rows: list[sqlite3.Row],
) -> list[dict[str, Any]]:
    """Project fresh Open Library and provider-consistent work IDs onto reads."""
    projected = read_identity_rows_with_current_verified_work_ids(reads, metadata_rows)
    metadata_by_read_id: dict[int, dict[str, Any]] = {}
    for row in metadata_rows:
        try:
            metadata_by_read_id[int(row["read_id"])] = dict(row)
        except (KeyError, TypeError, ValueError, OverflowError):
            continue

    for item in projected:
        if item.get("quality_work_id") or item.get("quality_provider_id"):
            continue
        metadata = metadata_by_read_id.get(int(item["id"]))
        if metadata is None:
            continue
        if str(metadata.get("identity_hash") or "") != read_metadata_identity_hash(item):
            continue
        provider = (
            str(metadata.get("identity_provider") or "")
            .strip()
            .casefold()
            .replace(" ", "_")
        )
        if not provider or provider == "openlibrary":
            continue
        verified_work_id = str(metadata.get("verified_work_id") or "").strip()
        provider_id = str(metadata.get("identity_provider_id") or "").strip()
        if book_openlibrary_work_id(item):
            continue
        if book_openlibrary_work_id({"openlibrary_work_id": verified_work_id}):
            continue
        if provider == "apple_books":
            if not provider_id or (verified_work_id and verified_work_id != provider_id):
                continue
            item.update(
                quality_work_id=verified_work_id,
                quality_provider="apple_books",
                quality_provider_id=provider_id,
            )
        elif verified_work_id and verified_work_id == provider_id:
            item.update(
                quality_work_id=verified_work_id,
                quality_provider=provider,
                quality_provider_id=provider_id,
            )
    return projected


def _normalized_rating(value: Any) -> float | None:
    if value is None:
        return None
    try:
        rating = float(value)
    except (TypeError, ValueError):
        return None
    if not math.isfinite(rating) or rating <= 0.0:
        return None
    return rating


def _rank_summary(ranks: list[int]) -> dict[str, Any]:
    if not ranks:
        return {
            "count": 0,
            "median_rank": None,
            "hit_at_8": 0,
            "hit_at_24": 0,
            "mrr": None,
        }
    return {
        "count": len(ranks),
        "median_rank": statistics.median(ranks),
        "hit_at_8": sum(1 for rank in ranks if rank <= 8),
        "hit_at_24": sum(1 for rank in ranks if rank <= 24),
        "mrr": round(sum(1.0 / rank for rank in ranks if rank > 0) / len(ranks), 4),
    }


def evaluate_organic_reads(db_path: Path, *, since: str = DEFAULT_SINCE) -> dict[str, Any]:
    """Compute organic-read pool recall and pre-read rank metrics."""
    since_day = read_day(since)
    if since_day is None:
        raise ValueError(f"Invalid --since date: {since!r}")

    con = _connect_readonly(db_path)
    try:
        read_columns = {
            str(col[1]) for col in con.execute("PRAGMA table_info(reads)").fetchall()
        }
        additional_authors_expr = (
            "additional_authors"
            if "additional_authors" in read_columns
            else "'' AS additional_authors"
        )
        raw_reads = con.execute(
            "SELECT id, title, author, "
            f"{additional_authors_expr}, "
            "rating, read_at, source, created_at, isbn, "
            "openlibrary_work_id "
            "FROM reads "
            "ORDER BY created_at, id"
        ).fetchall()
        earliest_read_at_by_id = fetch_earliest_read_at_map(con)

        filtered_reads: list[sqlite3.Row] = []
        for read in raw_reads:
            source = str(read["source"] or "").strip().casefold()
            if source in EXCLUDED_READ_SOURCES:
                continue
            earliest_read_at = resolve_earliest_read_at(
                dict(read), earliest_read_at_by_id
            )
            completion_day = _read_completion_day(
                read, earliest_read_at=earliest_read_at
            )
            if completion_day is None or completion_day < since_day:
                continue
            if _read_cutoff(read, earliest_read_at=earliest_read_at) is None:
                continue
            filtered_reads.append(read)

        filtered_reads.sort(
            key=lambda row: (
                _parse_utc_timestamp(row["created_at"])[0]
                or datetime.min.replace(tzinfo=UTC),
                int(row["id"]),
            )
        )

        read_metadata_rows = con.execute(
            "SELECT read_id, verified_work_id, identity_provider, "
            "identity_provider_id, identity_hash "
            "FROM read_metadata "
            "WHERE verified_work_id != '' OR identity_provider_id != ''"
        ).fetchall()
        reads = _project_read_metadata_identities(filtered_reads, read_metadata_rows)

        quality_cols = {
            str(col[1])
            for col in con.execute("PRAGMA table_info(candidate_quality)").fetchall()
        }
        ol_expr = "q.openlibrary_work_id" if "openlibrary_work_id" in quality_cols else "''"
        verified_expr = (
            "COALESCE(q.isbn_verified, 0)" if "isbn_verified" in quality_cols else "NULL"
        )
        version_expr = "q.audit_version" if "audit_version" in quality_cols else "''"
        # Older snapshots predate the compressed scoring archive.
        archived_clause = (
            "  OR EXISTS (SELECT 1 FROM scoring_batch_archive_keys k "
            "WHERE k.kind = 'candidate' AND k.entity_id = c.id) "
            if con.execute(
                "SELECT 1 FROM sqlite_master WHERE name = 'scoring_batch_archive_keys'"
            ).fetchone()
            else ""
        )
        candidates = con.execute(
            "SELECT c.id, c.title, c.author, c.source_id, c.source_url, c.created_at, "
            "c.isbn13, c.isbn10, "
            f"{ol_expr} AS quality_openlibrary_work_id, "
            "q.work_id AS quality_work_id, q.provider AS quality_provider, "
            "q.provider_id AS quality_provider_id, "
            "q.isbn13 AS quality_isbn13, q.isbn10 AS quality_isbn10, "
            f"{verified_expr} AS quality_isbn_verified, "
            f"q.quality_status AS quality_status, {version_expr} AS quality_audit_version "
            "FROM candidates c "
            "LEFT JOIN sources s ON s.id = c.source_id "
            "JOIN candidate_quality q ON q.candidate_id = c.id "
            "WHERE q.quality_status = 'accepted' AND ("
            "  s.enabled = 1 "
            "  OR s.lifecycle = 'one_time' "
            "  OR EXISTS ("
            "    SELECT 1 FROM candidate_sources cs "
            "    JOIN sources s2 ON s2.id = cs.source_id "
            "    WHERE cs.candidate_id = c.id "
            "      AND (s2.enabled = 1 OR s2.lifecycle = 'one_time')"
            "  ) "
            "  OR c.source_id IS NULL "
            "  OR c.status != 'new' "
            "  OR EXISTS (SELECT 1 FROM recommendation_impressions i WHERE i.candidate_id = c.id) "
            "  OR EXISTS (SELECT 1 FROM recommendation_evidence_exposures e WHERE e.candidate_id = c.id) "
            "  OR EXISTS (SELECT 1 FROM recommendation_run_evidence_candidates rc WHERE rc.candidate_id = c.id) "
            "  OR EXISTS (SELECT 1 FROM scoring_batch_candidates sbc WHERE sbc.candidate_id = c.id) "
            f"{archived_clause}"
            "  OR EXISTS (SELECT 1 FROM feedback f WHERE f.candidate_id = c.id) "
            "  OR EXISTS (SELECT 1 FROM librarr_imports li WHERE li.candidate_id = c.id) "
            "  OR EXISTS (SELECT 1 FROM recommendation_events re WHERE re.candidate_id = c.id)"
            ")"
        ).fetchall()
        cand_created_by_id: dict[int, datetime | None] = {
            int(cand["id"]): _parse_utc_timestamp(cand["created_at"])[0]
            for cand in candidates
        }
        candidate_lookup = AsymmetricIdentityLookup.from_rows(candidates)

        details: list[dict[str, Any]] = []
        in_pool = 0
        completed_ranks: list[int] = []
        unrated_ranks: list[int] = []
        high_ranks: list[int] = []
        neutral_ranks: list[int] = []
        disliked_ranks: list[int] = []

        for read in reads:
            earliest_read_at = resolve_earliest_read_at(read, earliest_read_at_by_id)
            read_cutoff = _read_cutoff(read, earliest_read_at=earliest_read_at)
            assert read_cutoff is not None

            matched_by_id: dict[int, sqlite3.Row] = {}
            for cand in candidate_lookup.matching_rows(read):
                cand_id = int(cand["id"])
                cand_created = cand_created_by_id.get(cand_id)
                if cand_created is not None and cand_created < read_cutoff:
                    matched_by_id[cand_id] = cand

            best_rank: int | None = None
            best_score: float | None = None
            for cand_id in matched_by_id:
                impression_rows = con.execute(
                    "SELECT i.rank, i.score, r.created_at AS run_created_at "
                    "FROM recommendation_impressions i "
                    "JOIN recommendation_runs r ON r.id = i.run_id "
                    "WHERE i.candidate_id = ?",
                    (cand_id,),
                ).fetchall()
                pre_read_impressions: list[tuple[datetime, int, sqlite3.Row]] = []
                for imp in impression_rows:
                    run_ts, _ = _parse_utc_timestamp(imp["run_created_at"])
                    if run_ts is not None and run_ts < read_cutoff:
                        pre_read_impressions.append((run_ts, -int(imp["rank"]), imp))
                if pre_read_impressions:
                    _, _, latest_imp = max(
                        pre_read_impressions, key=lambda item: (item[0], item[1])
                    )
                    rank = int(latest_imp["rank"])
                    if best_rank is None or rank < best_rank:
                        best_rank = rank
                        best_score = (
                            float(latest_imp["score"])
                            if latest_imp["score"] is not None
                            else None
                        )

            pool_hit = bool(matched_by_id)
            if pool_hit:
                in_pool += 1
            rating = _normalized_rating(read["rating"])
            if best_rank is not None:
                completed_ranks.append(best_rank)
                if rating is None:
                    unrated_ranks.append(best_rank)
                elif rating >= 4.0:
                    high_ranks.append(best_rank)
                elif rating <= 2.0:
                    disliked_ranks.append(best_rank)
                else:
                    neutral_ranks.append(best_rank)

            details.append(
                {
                    "title": read["title"],
                    "author": read["author"],
                    "rating": rating,
                    "read_at": earliest_read_at,
                    "created_at": read["created_at"],
                    "in_pool": pool_hit,
                    "pre_read_rank": best_rank,
                    "pre_read_score": round(best_score, 2) if best_score is not None else None,
                }
            )

        total = len(reads)
        return {
            "since": since,
            "total_organic_reads": total,
            "in_pool_count": in_pool,
            "in_pool_rate": round(in_pool / total, 4) if total else 0.0,
            "pre_read_ranked_count": len(completed_ranks),
            "all_completed": _rank_summary(completed_ranks),
            "unrated_ranked": _rank_summary(unrated_ranks),
            "high_rated_ranked": _rank_summary(high_ranks),
            "neutral_rated_ranked": _rank_summary(neutral_ranks),
            "disliked_ranked": _rank_summary(disliked_ranks),
            "reads": details,
        }
    finally:
        con.close()


def main() -> None:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("db_path", type=Path, help="Path to SQLite database")
    parser.add_argument(
        "--since",
        default=DEFAULT_SINCE,
        help="Minimum UTC completion date cutoff (ISO date)",
    )
    args = parser.parse_args()
    report = evaluate_organic_reads(args.db_path, since=args.since)
    print(json.dumps(report, indent=2, sort_keys=True, allow_nan=False))


if __name__ == "__main__":
    main()
