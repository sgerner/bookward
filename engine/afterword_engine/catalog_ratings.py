"""Small, identity-bound rating priors from existing catalog lookups."""

from __future__ import annotations

from collections.abc import Mapping
import json
import re
from typing import Any

from .config import settings
from .identity import book_identity, book_openlibrary_work_id


# Conservative reference levels for different rating populations. These are
# tuning constants, not estimates of the reader's own rating scale.
_PROVIDERS = {
    "openlibrary": ("Open Library", 4.0),
    "google_books": ("Google Books", 4.0),
    "apple_books": ("Apple Books", 4.4),
}


def parse_catalog_rating(average: object, count: object) -> tuple[float, int] | None:
    if (
        isinstance(average, (int, float)) and not isinstance(average, bool) and 1 <= average <= 5
        and type(count) is int and 5 <= count <= 1_000_000_000
    ):
        return float(average), count
    return None


def _rating_binding(title: str, author: str, audit: Mapping[str, Any]) -> tuple[str, str, str] | None:
    provider, provider_id = audit.get("provider"), audit.get("provider_id")
    if (
        not isinstance(provider, str) or provider not in _PROVIDERS or not isinstance(provider_id, str)
        or not provider_id.strip() or len(provider_id) > 128
        or audit.get("quality_score") != 1 or audit.get("identifier_mismatch")
        or audit.get("identifier_evidence") == "mismatch"
    ):
        return None
    if provider == "apple_books" and (
        not re.fullmatch(r"[1-9][0-9]*", provider_id) or audit.get("work_id") != provider_id
    ):
        return None
    if provider == "google_books" and not re.fullmatch(r"[a-zA-Z0-9_-]+", provider_id):
        return None
    if provider == "openlibrary" and (
        book_openlibrary_work_id(audit) != provider_id or audit.get("work_id") != provider_id
    ):
        return None
    identity = book_identity(title, author)
    if not all(identity.split("\x1f")) or identity != book_identity(
        audit.get("catalog_title"), audit.get("catalog_author")
    ):
        return None
    return provider, provider_id, identity


def _snapshot(binding: tuple[str, str, str], pair: tuple[float, int] | None) -> str | None:
    if pair is None:
        return None
    provider, provider_id, identity = binding
    average, count = pair
    return json.dumps({
        "identity": identity, "provider": provider, "provider_id": provider_id,
        "average": round(average, 4), "count": count,
    }, ensure_ascii=False, separators=(",", ":"))


def rating_snapshot(title: str, author: str, audit: Mapping[str, Any]) -> str | None:
    """Bind one validated aggregate to the accepted primary provider and work."""
    if settings.community_ratings_enabled and (binding := _rating_binding(title, author, audit)):
        return _snapshot(binding, parse_catalog_rating(audit.get("rating_average"), audit.get("rating_count")))
    return None


def matched_ratings(records: list[dict[str, object]]) -> dict[tuple[str, str, str], str | None]:
    """Index the records that passed metadata lookup guards, for the lifetime of the batch.

    A missing key means the record was not checked. A present null value
    means that exact record no longer has a usable aggregate.
    """
    results: dict[tuple[str, str, str], str | None] = {}
    if not settings.community_ratings_enabled:
        return results
    for record in records:
        average, count = record.get("rating_average"), record.get("rating_count")
        pair = parse_catalog_rating(average, count)
        # We explicitly request both rating fields from Open Library.
        # Missing optional Google Books fields and malformed values are
        # inconclusive. An explicit drop below five votes is conclusive.
        missing = record.get("provider") == "openlibrary" and average is None and count is None
        if pair is None and not missing and not (type(count) is int and 0 <= count < 5):
            continue
        audit = {
            **record, "quality_score": 1,
            "work_id": record.get("provider_id") if record.get("provider") == "openlibrary" else "",
        }
        binding = _rating_binding(str(record["catalog_title"]), str(record["catalog_author"]), audit)
        if binding and not results.get(binding):
            results[binding] = _snapshot(binding, pair)
    return results


def attach_catalog_rating(item: dict, quality: Mapping[str, Any]) -> None:
    """Project only current, verified aggregates. Never accept ratings from a feed."""
    item.pop("catalog_rating", None)
    raw = quality.get("_catalog_rating")
    if (
        not settings.community_ratings_enabled or not isinstance(raw, str) or len(raw) > 4096
        or quality.get("quality_status") != "accepted" or quality.get("catalog_confidence") != 1
    ):
        return
    try:
        data = json.loads(raw)
    except (ValueError, RecursionError):
        return
    provider = quality.get("quality_provider")
    provider_id = quality.get("quality_provider_id")
    if (
        not isinstance(data, dict) or not isinstance(provider, str) or provider not in _PROVIDERS
        or not isinstance(provider_id, str) or not provider_id
        or data.get("provider") != provider or data.get("provider_id") != provider_id
        or data.get("identity") != book_identity(item.get("title"), item.get("author"))
        or not parse_catalog_rating(data.get("average"), data.get("count"))
    ):
        return
    if provider == "apple_books" and quality.get("quality_work_id") != provider_id:
        return
    if provider == "openlibrary" and (
        quality.get("quality_work_id") != provider_id or book_openlibrary_work_id(quality) != provider_id
        or (book_openlibrary_work_id(item) or provider_id) != provider_id
    ):
        return
    item["catalog_rating"] = {key: data[key] for key in ("provider", "average", "count")}


def rating_adjustment(signal: Mapping[str, Any]) -> tuple[float, str]:
    """Shrink small samples toward neutral. Use the saved projection on replay."""
    pair = parse_catalog_rating(signal.get("average"), signal.get("count"))
    provider = _PROVIDERS.get(str(signal.get("provider")))
    if provider is None or pair is None:
        return 0.0, ""
    average, count = pair
    name, center = provider
    # A high average alone is weak evidence of personal interest. Avoid
    # letting well-reviewed books crowd a reader's own favorites out.
    delta = (average - center) * count / (count + 25)
    points = max(-6.0, min(3.0, (8 if delta > 0 else 16) * delta))
    return points, f"{average:.2f} out of 5 from {count:,} {name} ratings"
