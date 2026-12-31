"""Shared Discover recommendation facet matching helpers.

Both the Discover recommendations endpoint (``main.py``) and weekly digest
candidate selection (``digest.py``) call ``_matches_recommendation_filter`` so
saved Discover views produce identical results in both places.
"""

from __future__ import annotations

import json
import re
import sqlite3
from collections.abc import Callable, Collection, Mapping, Sequence
from datetime import date
from typing import Any, Literal

from .book_awards import format_award_display, normalize_honor_level_filter
from .book_format import VALID_BOOK_FORMATS, normalize_book_format
from .database import normalize_contributor_credit, rows
from .genres import genre_groups
from .identity import (
    ReadIdentityIndex,
    StartedSeriesIndex,
    derive_series_label,
    derive_series_metadata_from_label,
    has_nonstarter_series_evidence,
    is_series_starter_volume,
)
from .ingestion import parse_page_count
from .mood_pace import (
    DEFAULT_MOOD_STRICTNESS,
    matches_moods_and_pace_filter,
    normalize_moods,
    normalize_pace,
    score_mood_pace_length,
)
from .ranking import normalize_subjects
from .covers import (
    METADATA_SETTING_PERIOD_LIMIT,
    METADATA_SETTING_PLACE_LIMIT,
    normalize_setting_facets,
)
from .publisher_metadata import normalize_imprint, normalize_publisher
from .world_coverage import (
    is_translated_book,
    normalize_country,
    normalize_original_language,
)

MIN_PUBLICATION_YEAR = 1000
MAX_PUBLICATION_YEAR = 2100
_PUBLICATION_YEAR_PREFIX_RE = re.compile(r"^\s*(\d{4})(?:$|[^\d])")
_RELEASE_DATE_DAY_RE = re.compile(r"^(\d{4})-(\d{2})-(\d{2})(?:$|[T\s])")
_RELEASE_DATE_MONTH_RE = re.compile(r"^(\d{4})-(\d{2})$")
_RELEASE_DATE_YEAR_RE = re.compile(r"^(\d{4})$")


def _parse_json_list(raw: Any) -> list[Any]:
    if isinstance(raw, list):
        return raw
    if not raw:
        return []
    try:
        parsed = json.loads(raw)
        return parsed if isinstance(parsed, list) else []
    except (TypeError, json.JSONDecodeError):
        return []


def _normalize_first_publication_year(value: Any) -> int | None:
    if isinstance(value, bool) or not isinstance(value, int):
        return None
    if MIN_PUBLICATION_YEAR <= value <= MAX_PUBLICATION_YEAR:
        return value
    return None


def _parse_publication_year(
    value: Any,
    date_kind: Any = None,
    *,
    first_publication_year: Any = None,
) -> int | None:
    verified_year = _normalize_first_publication_year(first_publication_year)
    if verified_year is not None:
        return verified_year
    kind = str(date_kind or "").strip().lower()
    if kind == "source":
        return None
    if not isinstance(value, str):
        return None
    match = _PUBLICATION_YEAR_PREFIX_RE.match(value)
    if not match:
        return None
    year = int(match.group(1))
    if MIN_PUBLICATION_YEAR <= year <= MAX_PUBLICATION_YEAR:
        return year
    return None


def _matches_length_bucket(page_count: object, length: str) -> bool:
    pages = parse_page_count(page_count)
    if pages is None:
        return False
    if length == "short":
        return 1 <= pages <= 299
    if length == "medium":
        return 300 <= pages <= 499
    if length == "long":
        return pages >= 500
    return False


def _normalize_release_status(release_status: str | None) -> str | None:
    cleaned = str(release_status or "").strip().lower()
    if cleaned in {"published", "upcoming"}:
        return cleaned
    return None


def _classify_release_date_status(
    release_date: Any,
    kind: str,
    reference_today: date,
    *,
    required_year: int | None = None,
) -> Literal["published", "upcoming"] | None:
    if kind == "source" or not isinstance(release_date, str):
        return None
    raw = release_date.strip()
    if not raw:
        return None

    day_match = _RELEASE_DATE_DAY_RE.match(raw)
    if day_match:
        year = int(day_match.group(1))
        month = int(day_match.group(2))
        day = int(day_match.group(3))
        if not (MIN_PUBLICATION_YEAR <= year <= MAX_PUBLICATION_YEAR):
            return None
        if required_year is not None and year != required_year:
            return None
        try:
            parsed = date(year, month, day)
        except ValueError:
            return None
        if kind == "year":
            return "upcoming" if year > reference_today.year else "published"
        if kind == "month":
            return (
                "upcoming"
                if (year, month) > (reference_today.year, reference_today.month)
                else "published"
            )
        return "upcoming" if parsed > reference_today else "published"

    month_match = _RELEASE_DATE_MONTH_RE.match(raw)
    if month_match:
        year = int(month_match.group(1))
        month = int(month_match.group(2))
        if not (MIN_PUBLICATION_YEAR <= year <= MAX_PUBLICATION_YEAR) or not (1 <= month <= 12):
            return None
        if required_year is not None and year != required_year:
            return None
        if kind == "year":
            return "upcoming" if year > reference_today.year else "published"
        return (
            "upcoming"
            if (year, month) > (reference_today.year, reference_today.month)
            else "published"
        )

    year_match = _RELEASE_DATE_YEAR_RE.match(raw)
    if year_match:
        year = int(year_match.group(1))
        if not (MIN_PUBLICATION_YEAR <= year <= MAX_PUBLICATION_YEAR):
            return None
        if required_year is not None and year != required_year:
            return None
        return "upcoming" if year > reference_today.year else "published"

    return None


def _classify_release_status(
    release_date: Any,
    date_kind: Any = None,
    *,
    first_publication_year: Any = None,
    today: date | None = None,
) -> Literal["published", "upcoming"] | None:
    reference_today = today if today is not None else date.today()
    kind = str(date_kind or "").strip().lower()
    verified_year = _normalize_first_publication_year(first_publication_year)
    if verified_year is not None:
        if verified_year < reference_today.year:
            return "published"
        if verified_year > reference_today.year:
            return "upcoming"
        if kind != "source":
            refined = _classify_release_date_status(
                release_date,
                kind,
                reference_today,
                required_year=verified_year,
            )
            if refined is not None:
                return refined
        return "published"
    if kind == "source":
        return None
    return _classify_release_date_status(release_date, kind, reference_today)


def _parse_release_date_sort_parts(
    release_date: Any,
    date_kind: Any = None,
) -> tuple[int, int | None, int | None] | None:
    """Parse ``release_date`` and ``date_kind`` into ``(year, month, day)`` precision.

    Returns ``None`` for ``source``-dated, missing, or invalid dates so callers can
    place undated items after all dated items without fabricating day or month values.
    """
    kind = str(date_kind or "").strip().lower()
    if kind == "source" or not isinstance(release_date, str):
        return None
    raw = release_date.strip()
    if not raw:
        return None

    day_match = _RELEASE_DATE_DAY_RE.match(raw)
    if day_match:
        year = int(day_match.group(1))
        month = int(day_match.group(2))
        day = int(day_match.group(3))
        if not (MIN_PUBLICATION_YEAR <= year <= MAX_PUBLICATION_YEAR):
            return None
        try:
            date(year, month, day)
        except ValueError:
            return None
        if kind == "year":
            return (year, None, None)
        if kind == "month":
            return (year, month, None)
        return (year, month, day)

    month_match = _RELEASE_DATE_MONTH_RE.match(raw)
    if month_match:
        year = int(month_match.group(1))
        month = int(month_match.group(2))
        if not (MIN_PUBLICATION_YEAR <= year <= MAX_PUBLICATION_YEAR) or not (1 <= month <= 12):
            return None
        if kind == "year":
            return (year, None, None)
        return (year, month, None)

    year_match = _RELEASE_DATE_YEAR_RE.match(raw)
    if year_match:
        year = int(year_match.group(1))
        if not (MIN_PUBLICATION_YEAR <= year <= MAX_PUBLICATION_YEAR):
            return None
        return (year, None, None)

    return None


def release_date_sort_key(
    item: Mapping[str, Any],
) -> tuple[int, int, int, int, int, float, str, str, int]:
    """Return a deterministic ascending release-date sort key for a recommendation row.

    Ordering:
    1. Exact-day releases first within each month.
    2. Month-only releases after exact-day releases for that month.
    3. Year-only releases at the end of that year.
    4. ``source``-dated or undated items after all dated items.
    Tie-breakers: match score descending, title ascending, then candidate id ascending.
    """
    parts = _parse_release_date_sort_parts(
        item.get("release_date"),
        item.get("date_kind"),
    )
    raw_score = item.get("score")
    try:
        score = float(raw_score) if raw_score is not None else 0.0
    except (TypeError, ValueError):
        score = 0.0
    title = str(item.get("title") or "")
    title_norm = title.casefold()
    raw_id = item.get("id")
    try:
        candidate_id = int(raw_id) if raw_id is not None else 0
    except (TypeError, ValueError):
        candidate_id = 0

    if parts is None:
        return (1, 9999, 99, 3, 99, -score, title_norm, title, candidate_id)
    year, month, day = parts
    if month is not None and day is not None:
        return (0, year, month, 0, day, -score, title_norm, title, candidate_id)
    if month is not None:
        return (0, year, month, 1, 0, -score, title_norm, title, candidate_id)
    return (0, year, 13, 2, 0, -score, title_norm, title, candidate_id)


def _literal_query_relevance_tier(
    item: Mapping[str, Any],
    search_norm: str,
) -> float:
    """Return a non-personalized literal query match strength tier for ``item``."""
    if not search_norm:
        return 0.0
    title_norm = str(item.get("title") or "").strip().casefold()
    if title_norm == search_norm:
        return 5.0
    if title_norm.startswith(search_norm):
        return 4.5
    if search_norm in title_norm:
        return 4.0
    author_norm = str(item.get("author") or "").strip().casefold()
    series_label = str(item.get("series_label") or "").strip().casefold()
    series_name = str(item.get("series_name") or "").strip().casefold()
    if author_norm == search_norm or (series_name and series_name == search_norm):
        return 3.5
    if (
        search_norm in author_norm
        or (series_label and search_norm in series_label)
        or (series_name and search_norm in series_name)
    ):
        return 3.0
    raw_genres = _parse_json_list(item.get("genres"))
    genres_text = " ".join(
        str(entry).strip().casefold() for entry in raw_genres if str(entry).strip()
    )
    meta_haystack = " ".join(
        (
            genres_text,
            str(item.get("narrator") or "").casefold(),
            str(item.get("translator") or "").casefold(),
            str(item.get("original_language") or "").casefold(),
            str(item.get("country") or "").casefold(),
            " ".join(
                str(entry).casefold()
                for entry in _parse_json_list(item.get("setting_places"))
            ),
            " ".join(
                str(entry).casefold()
                for entry in _parse_json_list(item.get("setting_periods"))
            ),
        )
    )
    if search_norm in meta_haystack:
        return 2.0
    description_haystack = (
        f"{item.get('description') or ''} {item.get('note') or ''}"
    ).casefold()
    if search_norm in description_haystack:
        return 1.0
    return 0.0


def neutral_recommendation_sort_key(
    item: Mapping[str, Any],
    *,
    search: str | None = None,
    soft_filter_score: float = 0.0,
) -> tuple[float, float, int, int, int, int, float, str, str, int]:
    """Return a deterministic, taste-free sort key for neutral Discover browsing.

    Ordering (never consults personal taste ``score``):
    1. Active soft mood/pace/length filter relevance descending (0.0 when inactive).
    2. Literal search query match tier descending (title > author/series > metadata > description).
    3. Catalog recency: dated releases before undated, newest release date descending.
    4. Catalog metadata confidence descending.
    5. Deterministic tie-breakers: title ascending (case-insensitive, then exact), candidate id ascending.
    """
    search_norm = (search or "").strip().casefold()
    query_tier = _literal_query_relevance_tier(item, search_norm) if search_norm else 0.0

    parts = _parse_release_date_sort_parts(
        item.get("release_date"),
        item.get("date_kind"),
    )
    if parts is not None:
        year, month, day = parts
        has_date_rank = 0
        neg_year = -year
        neg_month = -(month if month is not None else 0)
        neg_day = -(day if day is not None else 0)
    else:
        raw_first_year = item.get("first_publication_year")
        try:
            first_year = int(raw_first_year) if raw_first_year is not None else None
        except (TypeError, ValueError):
            first_year = None
        if first_year is not None and MIN_PUBLICATION_YEAR <= first_year <= MAX_PUBLICATION_YEAR:
            has_date_rank = 0
            neg_year = -first_year
            neg_month = 0
            neg_day = 0
        else:
            has_date_rank = 1
            neg_year = 0
            neg_month = 0
            neg_day = 0

    raw_confidence = item.get("metadata_confidence")
    try:
        confidence = float(raw_confidence) if raw_confidence is not None else 0.0
    except (TypeError, ValueError):
        confidence = 0.0

    title = str(item.get("title") or "")
    title_norm = title.casefold()
    raw_id = item.get("id")
    try:
        candidate_id = int(raw_id) if raw_id is not None else 0
    except (TypeError, ValueError):
        candidate_id = 0

    return (
        -float(soft_filter_score),
        -query_tier,
        has_date_rank,
        neg_year,
        neg_month,
        neg_day,
        -confidence,
        title_norm,
        title,
        candidate_id,
    )


def rank_neutral_recommendations(
    items: list[dict[str, Any]],
    *,
    search: str | None = None,
    selected_moods: Sequence[str] | None = None,
    selected_pace: str | None = None,
    selected_length: str | None = None,
    mood_strictness: str = DEFAULT_MOOD_STRICTNESS,
    soft_mood_ranking_active: bool = False,
) -> list[dict[str, Any]]:
    """Filter (when soft mood/pace/length filters are active) and order items neutrally."""
    if not items:
        return []
    clean_moods = normalize_moods(list(selected_moods or ()))
    clean_pace = normalize_pace(selected_pace)
    scored: list[tuple[dict[str, Any], float]] = []
    if soft_mood_ranking_active and (
        clean_moods or clean_pace is not None or selected_length is not None
    ):
        for item in items:
            soft = score_mood_pace_length(
                item,
                selected_moods=clean_moods,
                selected_pace=clean_pace,
                selected_length=selected_length,
            )
            if mood_strictness == "exact":
                if not soft.exact_match:
                    continue
            elif mood_strictness == "balanced":
                if not soft.passes_balanced:
                    continue
            scored.append((item, soft.score))
    else:
        scored = [(item, 0.0) for item in items]

    scored.sort(
        key=lambda entry: neutral_recommendation_sort_key(
            entry[0],
            search=search,
            soft_filter_score=entry[1],
        )
    )
    return [item for item, _ in scored]


def _normalize_series_mode(series_mode: str | None) -> str | None:
    cleaned = str(series_mode or "").strip().casefold()
    if cleaned in {"standalone", "started_series", "series_starter"}:
        return cleaned
    return None


def _normalize_book_format_filter(book_format: str | None) -> str | None:
    cleaned = str(book_format or "").strip().casefold()
    if cleaned in VALID_BOOK_FORMATS:
        return cleaned
    return None


def _normalize_author_familiarity(author_familiarity: str | None) -> str | None:
    cleaned = str(author_familiarity or "").strip().casefold()
    if cleaned in {"read_authors", "new_authors", "followed_authors"}:
        return cleaned
    return None


def _normalize_country_familiarity(country_familiarity: str | None) -> str | None:
    cleaned = str(country_familiarity or "").strip().casefold()
    if cleaned in {"new_countries", "read_countries"}:
        return cleaned
    return None


def _matches_book_awards(
    raw_awards: Any,
    *,
    award_norm: str,
    honor_level: str | None,
) -> bool:
    if not isinstance(raw_awards, Sequence) or isinstance(raw_awards, (str, bytes)):
        return False
    for entry in raw_awards:
        if not isinstance(entry, Mapping):
            continue
        if honor_level is not None:
            entry_honor = str(entry.get("honor_level") or "").strip().lower()
            if entry_honor != honor_level:
                continue
        if award_norm:
            haystacks = (
                str(entry.get("award_name") or "").casefold(),
                str(entry.get("category") or "").casefold(),
                str(entry.get("award_year") or "").casefold(),
                format_award_display(entry).casefold(),
            )
            if not any(award_norm in text for text in haystacks):
                continue
        return True
    return False


_MAX_SAFE_CHALLENGE_ID = 9_007_199_254_740_991


def _normalize_challenge_filter(value: str | None) -> str | None:
    if value is None:
        return None
    cleaned = str(value).strip().lower()
    if not cleaned or cleaned == "all":
        return None
    if cleaned in ("any", "none"):
        return cleaned
    if (
        cleaned.isascii()
        and cleaned.isdigit()
        and not cleaned.startswith("0")
        and 1 <= int(cleaned) <= _MAX_SAFE_CHALLENGE_ID
    ):
        return cleaned
    return None


def _matches_recommendation_filter(
    item: dict[str, Any],
    *,
    search: str | None = None,
    search_mode: str = "literal",
    genre: str | None = None,
    genres: Sequence[str] | None = None,
    exclude_genres: Sequence[str] | None = None,
    source_id: int | None = None,
    published_after: int | None = None,
    published_before: int | None = None,
    release_status: str | None = None,
    length: str | None = None,
    series_mode: str | None = None,
    started_series: StartedSeriesIndex | None = None,
    author_familiarity: str | None = None,
    read_author_keys: Collection[str] | None = None,
    followed_author_keys: Collection[str] | None = None,
    owned_only: bool = False,
    book_format: str | None = None,
    narrator: str | None = None,
    translator: str | None = None,
    publisher: str | None = None,
    imprint: str | None = None,
    translated_only: bool = False,
    original_language: str | None = None,
    country: str | None = None,
    country_familiarity: str | None = None,
    read_countries: Collection[str] | None = None,
    setting_place: str | None = None,
    setting_period: str | None = None,
    on_loan_only: bool = False,
    on_hold_only: bool = False,
    award: str | None = None,
    honor_level: str | None = None,
    moods: Sequence[str] | None = None,
    pace: str | None = None,
    challenge: str | None = None,
    today: date | None = None,
) -> bool:
    clean_search_mode = str(search_mode or "literal").strip().casefold()
    search_norm = (
        ""
        if clean_search_mode == "semantic"
        else (search or "").strip().casefold()
    )
    included_norms = {
        value.strip().casefold()
        for value in (genres or ())
        if value and value.strip()
    }
    if genre and genre.strip():
        included_norms.add(genre.strip().casefold())
    length_norm = (length or "").strip().lower()
    clean_release_status = _normalize_release_status(release_status)
    clean_series_mode = _normalize_series_mode(series_mode)
    clean_author_familiarity = _normalize_author_familiarity(author_familiarity)
    clean_country_familiarity = _normalize_country_familiarity(country_familiarity)
    clean_book_format = _normalize_book_format_filter(book_format)
    narrator_norm = (normalize_contributor_credit(narrator) or "").casefold()
    translator_norm = (normalize_contributor_credit(translator) or "").casefold()
    publisher_norm = (normalize_publisher(publisher) or "").casefold()
    imprint_norm = (normalize_imprint(imprint) or "").casefold()
    award_norm = (award or "").strip().casefold()
    clean_honor_level = normalize_honor_level_filter(honor_level)
    clean_moods = normalize_moods(list(moods or ()))
    clean_pace = normalize_pace(pace)
    clean_challenge = _normalize_challenge_filter(challenge)
    original_language_norm = (
        normalize_original_language(original_language) or ""
    ).casefold()
    country_norm = (normalize_country(country) or "").casefold()
    setting_place_norm = (setting_place or "").strip().casefold()
    setting_period_norm = (setting_period or "").strip().casefold()
    excluded_norms = {
        value.strip().casefold()
        for value in (exclude_genres or ())
        if value and value.strip()
    }
    if (
        not search_norm
        and not included_norms
        and not excluded_norms
        and source_id is None
        and published_after is None
        and published_before is None
        and clean_release_status is None
        and not length_norm
        and clean_series_mode is None
        and clean_author_familiarity is None
        and not owned_only
        and clean_book_format is None
        and not narrator_norm
        and not translator_norm
        and not publisher_norm
        and not imprint_norm
        and not translated_only
        and not original_language_norm
        and not country_norm
        and clean_country_familiarity is None
        and not setting_place_norm
        and not setting_period_norm
        and not on_loan_only
        and not on_hold_only
        and not award_norm
        and clean_honor_level is None
        and not clean_moods
        and clean_pace is None
        and clean_challenge is None
    ):
        return True
    if clean_challenge is not None:
        raw_prompts = item.get("challenge_prompts")
        active_prompts = (
            raw_prompts
            if isinstance(raw_prompts, Sequence)
            and not isinstance(raw_prompts, (str, bytes))
            else ()
        )
        if clean_challenge == "any":
            if not active_prompts:
                return False
        elif clean_challenge == "none":
            if active_prompts:
                return False
        else:
            target_challenge_id = int(clean_challenge)
            if not any(
                isinstance(entry, Mapping)
                and entry.get("challenge_id") == target_challenge_id
                for entry in active_prompts
            ):
                return False
    if owned_only and not bool(item.get("owned")):
        return False
    if clean_book_format is not None:
        if normalize_book_format(item.get("book_format")) != clean_book_format:
            return False
    if narrator_norm:
        item_narrator = (normalize_contributor_credit(item.get("narrator")) or "").casefold()
        if narrator_norm not in item_narrator:
            return False
    if translator_norm:
        item_translator = (
            normalize_contributor_credit(item.get("translator")) or ""
        ).casefold()
        if translator_norm not in item_translator:
            return False
    if publisher_norm:
        item_publisher = (normalize_publisher(item.get("publisher")) or "").casefold()
        if publisher_norm not in item_publisher:
            return False
    if imprint_norm:
        item_imprint = (normalize_imprint(item.get("imprint")) or "").casefold()
        if imprint_norm not in item_imprint:
            return False
    if on_loan_only or on_hold_only:
        active_loan = item.get("active_loan")
        if not isinstance(active_loan, Mapping):
            return False
        loan_direction = str(active_loan.get("direction") or "").strip().lower()
        if on_loan_only and on_hold_only:
            if loan_direction not in ("lent", "borrowed", "hold"):
                return False
        elif on_hold_only:
            if loan_direction != "hold":
                return False
        else:
            if loan_direction not in ("lent", "borrowed"):
                return False
    if award_norm or clean_honor_level is not None:
        if not _matches_book_awards(
            item.get("awards"),
            award_norm=award_norm,
            honor_level=clean_honor_level,
        ):
            return False
    if translated_only and not is_translated_book(
        translator=item.get("translator"),
        original_language=item.get("original_language"),
    ):
        return False
    if original_language_norm:
        item_language = (
            normalize_original_language(item.get("original_language")) or ""
        ).casefold()
        if item_language != original_language_norm:
            return False
    if country_norm:
        item_country = (normalize_country(item.get("country")) or "").casefold()
        if item_country != country_norm:
            return False
    if clean_country_familiarity is not None:
        item_country = (normalize_country(item.get("country")) or "").casefold()
        if not item_country:
            return False
        read_country_keys = {
            (normalize_country(value) or "").casefold()
            for value in (read_countries or ())
            if value
        }
        read_country_keys.discard("")
        is_read_country = item_country in read_country_keys
        if clean_country_familiarity == "read_countries" and not is_read_country:
            return False
        if clean_country_familiarity == "new_countries" and is_read_country:
            return False
    setting_places = normalize_setting_facets(
        item.get("setting_places"), limit=METADATA_SETTING_PLACE_LIMIT
    )
    setting_periods = normalize_setting_facets(
        item.get("setting_periods"), limit=METADATA_SETTING_PERIOD_LIMIT
    )
    if setting_place_norm and not any(
        value.casefold() == setting_place_norm for value in setting_places
    ):
        return False
    if setting_period_norm and not any(
        value.casefold() == setting_period_norm for value in setting_periods
    ):
        return False
    if published_after is not None or published_before is not None:
        release_year = _parse_publication_year(
            item.get("release_date"),
            item.get("date_kind"),
            first_publication_year=item.get("first_publication_year"),
        )
        if release_year is None:
            return False
        if published_after is not None and release_year < published_after:
            return False
        if published_before is not None and release_year > published_before:
            return False
    if clean_release_status is not None:
        item_release_status = _classify_release_status(
            item.get("release_date"),
            item.get("date_kind"),
            first_publication_year=item.get("first_publication_year"),
            today=today,
        )
        if item_release_status != clean_release_status:
            return False
    if source_id is not None:
        item_source_id = item.get("source_id")
        if item_source_id is None or int(item_source_id) != int(source_id):
            return False
    if length_norm and not _matches_length_bucket(item.get("page_count"), length_norm):
        return False
    if (clean_moods or clean_pace is not None) and not matches_moods_and_pace_filter(
        item, clean_moods, clean_pace
    ):
        return False
    raw_genres = _parse_json_list(item.get("genres"))
    item_genres = normalize_subjects(raw_genres, limit=8)
    if included_norms or excluded_norms:
        # A filter value is a raw subject or a curated "group:" genre.
        groups = item.get("genre_groups")
        if groups is None:
            raw_subjects = item.get("_raw_genres")
            groups = genre_groups(
                raw_subjects if isinstance(raw_subjects, list) else raw_genres
            )
        labels = {value.casefold() for value in (*item_genres, *groups)}
        if included_norms and not included_norms.issubset(labels):
            return False
        if not excluded_norms.isdisjoint(labels):
            return False
    series_sources = (
        item["_raw_genres"]
        if isinstance(item.get("_raw_genres"), list)
        else raw_genres
    )
    if clean_series_mode is not None:
        if "is_standalone" in item and "series_continuation" in item:
            is_standalone = bool(item["is_standalone"])
            is_continuation = bool(item["series_continuation"])
            if "series_volume" in item:
                series_volume = item["series_volume"]
            else:
                series_volume = derive_series_metadata_from_label(
                    item.get("series_label")
                    or derive_series_label(item.get("title"), series_sources)
                ).series_volume
        else:
            meta = derive_series_metadata_from_label(
                derive_series_label(item.get("title"), series_sources)
            )
            is_standalone = meta.is_standalone
            series_volume = meta.series_volume
            if started_series is not None:
                is_continuation, _ = started_series.match_candidate(
                    item,
                    series_name=meta.series_name,
                    series_label=meta.series_label,
                )
            else:
                is_continuation = False
        if clean_series_mode == "standalone" and not is_standalone:
            return False
        if clean_series_mode == "started_series" and not is_continuation:
            return False
        if clean_series_mode == "series_starter" and (
            is_standalone
            or not is_series_starter_volume(series_volume)
            or item.get("is_series_starter") is False
            or has_nonstarter_series_evidence(item.get("title"), series_sources)
        ):
            return False
    if clean_author_familiarity is not None:
        if clean_author_familiarity == "followed_authors":
            if followed_author_keys is not None:
                is_followed_author = ReadIdentityIndex.matches_author_keys(
                    item, followed_author_keys
                )
            else:
                is_followed_author = bool(item.get("followed_author", False))
            if not is_followed_author:
                return False
        else:
            if read_author_keys is not None:
                is_known_author = ReadIdentityIndex.matches_author_keys(
                    item, read_author_keys
                )
            else:
                is_known_author = bool(item.get("known_author", False))
            if clean_author_familiarity == "read_authors" and not is_known_author:
                return False
            if clean_author_familiarity == "new_authors" and is_known_author:
                return False
    if search_norm:
        if "series_label" in item and item["series_label"] != "":
            series_label = item["series_label"] or ""
            series_name = item.get("series_name") or ""
        else:
            meta = derive_series_metadata_from_label(
                derive_series_label(item.get("title"), series_sources)
            )
            series_label = meta.series_label or ""
            series_name = meta.series_name or ""
        haystack = (
            f"{item.get('title', '')} {item.get('author', '')} "
            f"{item.get('narrator') or ''} {item.get('translator') or ''} "
            f"{item.get('publisher') or ''} {item.get('imprint') or ''} "
            f"{item.get('original_language') or ''} {item.get('country') or ''} "
            f"{' '.join(setting_places)} {' '.join(setting_periods)} "
            f"{series_label} {series_name} "
            f"{' '.join(item_genres)} {item.get('description', '')} {item.get('note', '')}"
        ).casefold()
        if search_norm not in haystack:
            return False
    return True


def load_candidate_provenance_series_tags(
    candidate_ids: Sequence[int], connection: sqlite3.Connection | None = None
) -> dict[int, list[str]]:
    ids = sorted({int(cid) for cid in candidate_ids if cid is not None})
    if not ids:
        return {}
    out: dict[int, list[str]] = {}
    for start in range(0, len(ids), 500):
        batch = ids[start : start + 500]
        placeholders = ",".join("?" for _ in batch)
        sql = (
            "SELECT entity_id,source_payload FROM metadata_field_provenance "
            f"WHERE entity_type='candidate' AND field='genres' AND entity_id IN ({placeholders}) "
            "AND instr(source_payload, '\"series_tags\"') > 0 "
            "ORDER BY id"
        )
        try:
            prov_rows = (
                [dict(item) for item in connection.execute(sql, batch).fetchall()]
                if connection is not None
                else rows(sql, batch)
            )
        except sqlite3.OperationalError:
            return out
        for prov in prov_rows:
            try:
                decoded = json.loads(prov.get("source_payload") or "{}")
            except (TypeError, ValueError):
                continue
            payload = decoded.get("payload") if isinstance(decoded, dict) else None
            tags = payload.get("series_tags") if isinstance(payload, dict) else None
            if isinstance(tags, list) and tags:
                bucket = out.setdefault(int(prov["entity_id"]), [])
                for tag in tags:
                    tag_str = str(tag).strip()
                    if tag_str and tag_str not in bucket:
                        bucket.append(tag_str)
    return out


def hydrate_recommendation_series_labels(
    items: list[dict[str, Any]],
    connection: sqlite3.Connection | None = None,
    *,
    started_series: StartedSeriesIndex | None = None,
    provenance_loader: Callable[
        [Sequence[int], sqlite3.Connection | None], dict[int, list[str]]
    ]
    | None = None,
    parse_json_list: Callable[[Any], list[Any]] | None = None,
    derive_label: Callable[[Any, Any], str | None] | None = None,
) -> list[dict[str, Any]]:
    load_provenance = provenance_loader or load_candidate_provenance_series_tags
    parse_list = parse_json_list or _parse_json_list
    derive_label_fn = derive_label or derive_series_label
    pending: list[tuple[dict[str, Any], list[Any], bool]] = []
    missing_ids: list[int] = []
    for item in items:
        popped_raw = item.pop("_raw_genres", None)
        has_label = "series_label" in item and item["series_label"] != ""
        if has_label:
            existing_label = item["series_label"]
            if (
                "series_name" not in item
                or "series_volume" not in item
                or "is_standalone" not in item
            ):
                meta = derive_series_metadata_from_label(existing_label)
                item.setdefault("series_name", meta.series_name)
                item.setdefault("series_volume", meta.series_volume)
                item.setdefault("is_standalone", meta.is_standalone)
            if started_series is not None:
                is_cont, context = started_series.match_candidate(
                    item,
                    series_name=item.get("series_name"),
                    series_label=existing_label,
                )
                item["series_continuation"] = is_cont
                item["series_context"] = context
            else:
                item.setdefault("series_continuation", False)
                item.setdefault("series_context", None)
            if item["is_standalone"] or not is_series_starter_volume(item["series_volume"]):
                item["is_series_starter"] = False
            if isinstance(item.get("is_series_starter"), bool):
                continue
        raw_genres = popped_raw if isinstance(popped_raw, list) else parse_list(item.get("genres"))
        pending.append((item, raw_genres, has_label))
        if item.get("id") is not None:
            missing_ids.append(int(item["id"]))
    if not pending:
        return items
    provenance_series_map = (
        load_provenance(missing_ids, connection) if missing_ids else {}
    )
    for item, raw_genres, has_label in pending:
        prov_tags = (
            provenance_series_map.get(int(item["id"]), [])
            if item.get("id") is not None
            else []
        )
        if prov_tags or any(
            isinstance(entry, dict)
            or (isinstance(entry, str) and "series" in entry.lower())
            for entry in raw_genres
        ):
            raw_subjects: list[Any] | None = [*raw_genres, *prov_tags]
        else:
            raw_subjects = None
        if has_label:
            item["is_series_starter"] = not has_nonstarter_series_evidence(item.get("title"), raw_subjects)
            continue
        series_label = derive_label_fn(item.get("title"), raw_subjects)
        meta = derive_series_metadata_from_label(series_label)
        item["series_label"] = series_label
        item["series_name"] = meta.series_name
        item["series_volume"] = meta.series_volume
        item["is_standalone"] = meta.is_standalone
        item["is_series_starter"] = (
            not meta.is_standalone
            and is_series_starter_volume(meta.series_volume)
            and not has_nonstarter_series_evidence(item.get("title"), raw_subjects)
        )
        if started_series is not None:
            is_cont, context = started_series.match_candidate(
                item,
                series_name=meta.series_name,
                series_label=series_label,
            )
            item["series_continuation"] = is_cont
            item["series_context"] = context
        else:
            item["series_continuation"] = False
            item["series_context"] = None
    return items


_load_candidate_provenance_series_tags = load_candidate_provenance_series_tags
_hydrate_recommendation_series_labels = hydrate_recommendation_series_labels
