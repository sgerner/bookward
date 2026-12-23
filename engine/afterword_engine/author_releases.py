"""New books by authors the reader has already read and not disliked.

Other sources list whatever is popular. This one starts from the reader's own
history: verified Open Library works identify the exact authors, which avoids
namesakes, and one batched search finds their recent and upcoming books.
"""

from __future__ import annotations

from collections.abc import Awaitable, Callable, Mapping, Sequence
from datetime import UTC, datetime, timedelta
import re
from typing import Any
from urllib.parse import urlencode

from .catalog_guards import catalog_language_codes
from .database import rows
from .identity import folded_author_matches
from .isbn import canonical_isbn

AUTHOR_RELEASES_URL = "https://openlibrary.org/authors?new=from-your-reading"
AUTHOR_RELEASES_NAME = "Open Library · New books by authors you've read"
# New books by authors averaging below this did no better than the general pool.
MIN_AUTHOR_AVERAGE = 2.5
RECENT_DAYS = 180
WORKS_PER_REQUEST = 100
AUTHORS_PER_REQUEST = 60
RESULTS_PER_REQUEST = 200
MAX_PAGES = 5
_FIELDS = (
    "key,title,author_key,author_name,first_publish_year,language,cover_i,isbn,subject"
)


def _english_isbns(document: dict[str, Any]) -> list[str]:
    isbns = [canonical_isbn(value) for value in document.get("isbn") or []]
    return [isbn for isbn in isbns if isbn and re.match(r"978[01]|9798", isbn)]


async def _search(
    fetch: Callable[[str], Awaitable[Any]], query: str, fields: str, limit: int, page: int = 1
) -> dict[str, Any]:
    parameters = {"q": query, "fields": fields, "limit": limit, "page": page}
    # A failed page must fail the scan: a short list would drop the missing books.
    payload = (await fetch(f"/search.json?{urlencode(parameters)}")).json()
    if not isinstance(payload, dict) or not isinstance(payload.get("docs"), list):
        raise ValueError("Open Library search returned an unexpected response")
    if page == 1 and not payload["docs"] and int(payload.get("numFound") or 0) > 0:
        raise ValueError("Open Library search omitted the results it counted")
    return payload


_RATED_READS = (
    "r.rating > 0 AND r.rating <= 5 AND COALESCE(r.exclude_from_recommendations, 0) = 0"
)


def has_rated_reads() -> bool:
    return bool(rows(f"SELECT 1 FROM reads r WHERE {_RATED_READS} LIMIT 1"))


def load_rated_works() -> dict[str, list[tuple[tuple[str, str], float]]]:
    works: dict[str, list[tuple[tuple[str, str], float]]] = {}
    for read in rows(
        "SELECT r.author,COALESCE(r.additional_authors,'') AS additional_authors,"
        "r.rating,COALESCE(NULLIF(r.openlibrary_work_id,''),"
        "m.verified_work_id,'') AS work_id FROM reads r "
        "LEFT JOIN read_metadata m ON m.read_id=r.id "
        f"WHERE {_RATED_READS} ORDER BY r.id"
    ):
        if re.fullmatch(r"/works/OL\d+W", read["work_id"]):
            works.setdefault(read["work_id"], []).append(
                (
                    (str(read["author"] or ""), str(read["additional_authors"] or "")),
                    float(read["rating"]),
                )
            )
    return works


async def collect_author_releases(
    fetch: Callable[[str], Awaitable[Any]],
    works: Mapping[str, Sequence[tuple[str | tuple[str, ...], float]]],
) -> list[dict[str, Any]]:
    """Return Open Library documents, best-rated authors first."""
    ratings: dict[str, list[float]] = {}
    work_ids = list(works)
    matched_a_read = False
    for start in range(0, len(work_ids), WORKS_PER_REQUEST):
        batch = work_ids[start : start + WORKS_PER_REQUEST]
        query = "key:(" + " OR ".join(f'"{work_id}"' for work_id in batch) + ")"
        payload = await _search(fetch, query, "key,author_key,author_name", len(batch))
        for document in payload["docs"]:
            matched_a_read = matched_a_read or document.get("key") in works
            for author_key, name in zip(
                document.get("author_key") or [], document.get("author_name") or []
            ):
                for read_author, rating in works.get(document.get("key"), ()):
                    # Skip translators and narrators the read does not credit.
                    if folded_author_matches(read_author, name):
                        ratings.setdefault(author_key, []).append(rating)
    # An outage can answer with nothing, which must not read as "no authors".
    if works and not matched_a_read:
        raise ValueError("Open Library search found none of the rated books")
    averages = {
        author_key: sum(values) / len(values)
        for author_key, values in ratings.items()
        if re.fullmatch(r"OL\d+A", author_key)
        and sum(values) / len(values) >= MIN_AUTHOR_AVERAGE
    }

    now = datetime.now(UTC)
    # The catalog dates books by year only. Older years are mostly misdated reprints.
    first_year = (now - timedelta(days=RECENT_DAYS)).year
    found: dict[str, dict[str, Any]] = {}
    author_keys = sorted(averages)
    for start in range(0, len(author_keys), AUTHORS_PER_REQUEST):
        batch = author_keys[start : start + AUTHORS_PER_REQUEST]
        query = (
            f"author_key:({' OR '.join(batch)}) "
            f"AND first_publish_year:[{first_year} TO {now.year + 1}]"
        )
        for page in range(1, MAX_PAGES + 1):
            payload = await _search(fetch, query, _FIELDS, RESULTS_PER_REQUEST, page)
            found.update({str(document.get("key")): document for document in payload["docs"]})
            if page * RESULTS_PER_REQUEST >= int(payload.get("numFound") or 0):
                break

    if found and not any(str(doc.get("title") or "").strip() for doc in found.values()):
        raise ValueError("Open Library search returned no readable books")

    releases = []
    for document in found.values():
        isbns = _english_isbns(document)
        languages = catalog_language_codes(document.get("language"))
        # Fall back to English-group ISBNs only when language metadata is absent.
        if "en" in languages or (not languages and isbns):
            average = max(
                averages.get(key, 0.0) for key in document.get("author_key") or [""]
            )
            releases.append((average, {**document, "isbn": isbns}))
    releases.sort(key=lambda release: (-release[0], str(release[1].get("key"))))
    return [document for _, document in releases]
