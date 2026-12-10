"""Standalone shelf-evidence match key index and migration backfill helpers.

Separates shelf-match key encoding, source/provider shelf attribution, write-path
index persistence, schema DDL/backfill, and B-tree index queries from archive
purge orchestration (`decision_evidence.purge_recommendation_evidence`) and
stale-shelf reconciliation (`ingestion.purge_deleted_shelf_evidence`).
"""

from __future__ import annotations

import itertools
import json
import sqlite3
import unicodedata
from collections import OrderedDict
from collections.abc import Iterable, Mapping, Sequence
from typing import Any

from .evidence_archive import read_zlib_json_mapping
from .identity import (
    CANDIDATE_QUALITY_FLAG_FIELDS,
    _extract_openlibrary_work_token,
    raw_isbn_disqualified,
)
from .isbn import normalize_isbn_identifier


GOODREADS_SHELF_PROVIDER = "goodreads"
STORYGRAPH_SHELF_PROVIDER = "storygraph"
BOOKWYRM_SHELF_PROVIDER = "bookwyrm"
CALIBRE_SHELF_PROVIDER = "calibre"
OPENLIBRARY_SHELF_PROVIDER = "openlibrary"
OPENREADS_SHELF_PROVIDER = "openreads"
LIBRARYTHING_SHELF_PROVIDER = "librarything"
HARDCOVER_SHELF_PROVIDER = "hardcover"
FABLE_SHELF_PROVIDER = "fable"
CUSTOM_CSV_SHELF_PROVIDER = "custom_csv"
ANY_SHELF_PROVIDER = "any"

_SHELF_PROVIDER_DISPLAY_ORDER: tuple[tuple[str, str], ...] = (
    (GOODREADS_SHELF_PROVIDER, "Goodreads"),
    (STORYGRAPH_SHELF_PROVIDER, "StoryGraph"),
    (BOOKWYRM_SHELF_PROVIDER, "BookWyrm"),
    (CALIBRE_SHELF_PROVIDER, "Calibre"),
    (OPENLIBRARY_SHELF_PROVIDER, "Open Library"),
    (OPENREADS_SHELF_PROVIDER, "OpenReads"),
    (LIBRARYTHING_SHELF_PROVIDER, "LibraryThing"),
    (HARDCOVER_SHELF_PROVIDER, "Hardcover"),
    (FABLE_SHELF_PROVIDER, "Fable"),
    (CUSTOM_CSV_SHELF_PROVIDER, "Custom CSV"),
)


def _format_provider_combo_explanation(labels: Sequence[str]) -> str:
    if len(labels) == 1:
        return f"On your {labels[0]} to-read shelf"
    if len(labels) == 2:
        return f"On your {labels[0]} and {labels[1]} to-read shelves"
    leading = ", ".join(labels[:-1])
    return f"On your {leading}, and {labels[-1]} to-read shelves"


GOODREADS_TO_READ_EXPLANATION = "On your Goodreads to-read shelf"
STORYGRAPH_TO_READ_EXPLANATION = "On your StoryGraph to-read shelf"
COMBINED_TO_READ_EXPLANATION = "On your Goodreads and StoryGraph to-read shelves"
_EXPLANATION_TO_PROVIDERS: dict[str, tuple[str, ...]] = {
    _format_provider_combo_explanation([label for _slug, label in combo]): tuple(
        slug for slug, _label in combo
    )
    for size in range(1, len(_SHELF_PROVIDER_DISPLAY_ORDER) + 1)
    for combo in itertools.combinations(_SHELF_PROVIDER_DISPLAY_ORDER, size)
}
TO_READ_SHELF_EXPLANATIONS = frozenset(_EXPLANATION_TO_PROVIDERS)

DEFAULT_STAGE_DELTA_KEYS = frozenset(
    {"id", "score", "explanation", "fatigue_penalty", "propensity"}
)
SHELF_MATCH_QUERY_CHUNK_SIZE = 400
SHELF_IDENTITY_CACHE_MAXSIZE = 4096
BACKFILL_ARCHIVE_PAGE_SIZE = 16
BACKFILL_EXPOSURE_PAGE_SIZE = 256
BACKFILL_FLUSH_MATCH_ROWS = 4096
BACKFILL_FLUSH_PARENT_ROWS = 256
BACKFILL_FLUSH_MATCH_BYTES = 1024 * 1024

_SHELF_PROVIDER_FIELDS = frozenset(
    {
        "explanation",
        "on_storygraph_to_read",
        "on_bookwyrm_to_read",
        "on_goodreads_to_read",
        "shelf_boost",
    }
)
_SNAPSHOT_IDENTITY_FIELDS = frozenset(
    {
        "title",
        "author",
        "additional_authors",
        "isbn",
        "isbn10",
        "isbn13",
        "quality_isbn10",
        "quality_isbn13",
        "quality_isbn_verified",
        "isbn_verified",
        "quality_status",
        "quality_audit_version",
        "audit_version",
        "openlibrary_work_id",
        "quality_openlibrary_work_id",
        "publication_work_id",
        "quality_provider",
        "work_id_provider",
        "provider",
        "quality_work_id",
        "work_id",
        "quality_provider_id",
        "source_url",
        *CANDIDATE_QUALITY_FLAG_FIELDS,
    }
)


def _positive_int(value: Any) -> int | None:
    if value is None or isinstance(value, bool):
        return None
    try:
        parsed = int(value)
    except (TypeError, ValueError, OverflowError):
        return None
    return parsed if parsed > 0 else None


def archive_snapshot_identity_row(item: Mapping[str, Any]) -> Mapping[str, Any]:
    """Treat catalog-derived ISBNs on legacy unannotated snapshots as unverified."""

    if item.get("quality_isbn_verified") is None and item.get("isbn_verified") is None:
        return {**item, "quality_isbn_verified": 0, "quality_audit_version": ""}
    return item


def snapshot_candidate_id(item: Mapping[str, Any]) -> int | None:
    """Extract a positive integer candidate ID from `id` or `candidate_id`."""

    cid = _positive_int(item.get("id"))
    if cid is not None:
        return cid
    return _positive_int(item.get("candidate_id"))


def shelf_provider_for_source(source: Any) -> str | None:
    """Normalize a shelf `source` or provider token into a canonical shelf provider.

    Returns `None` when no source/provider restriction was supplied (unscoped).
    """

    raw = str(source or "").strip().lower()
    if not raw or raw in {"*", "all", ANY_SHELF_PROVIDER}:
        return None
    if raw in {"goodreads_csv", "goodreads_rss", "legacy", GOODREADS_SHELF_PROVIDER}:
        return GOODREADS_SHELF_PROVIDER
    if raw in {"storygraph_csv", STORYGRAPH_SHELF_PROVIDER}:
        return STORYGRAPH_SHELF_PROVIDER
    if raw in {"bookwyrm_csv", BOOKWYRM_SHELF_PROVIDER}:
        return BOOKWYRM_SHELF_PROVIDER
    if raw in {"calibre_csv", CALIBRE_SHELF_PROVIDER}:
        return CALIBRE_SHELF_PROVIDER
    if raw in {"openlibrary_csv", "open library", OPENLIBRARY_SHELF_PROVIDER}:
        return OPENLIBRARY_SHELF_PROVIDER
    if raw in {"openreads_csv", "open reads", OPENREADS_SHELF_PROVIDER}:
        return OPENREADS_SHELF_PROVIDER
    if raw in {"librarything_tsv", "librarything_csv", "library thing", LIBRARYTHING_SHELF_PROVIDER}:
        return LIBRARYTHING_SHELF_PROVIDER
    if raw in {"hardcover_csv", HARDCOVER_SHELF_PROVIDER}:
        return HARDCOVER_SHELF_PROVIDER
    if raw in {"fable_csv", FABLE_SHELF_PROVIDER}:
        return FABLE_SHELF_PROVIDER
    if raw in {"custom_csv", "custom csv", CUSTOM_CSV_SHELF_PROVIDER}:
        return CUSTOM_CSV_SHELF_PROVIDER
    return raw


def providers_match_filter(
    providers: Iterable[str],
    required_provider: str | None,
) -> bool:
    """Return whether archived `providers` match an optional `required_provider` filter."""

    prov_set = set(providers)
    if not prov_set:
        return False
    if required_provider is None:
        return True
    return required_provider in prov_set or ANY_SHELF_PROVIDER in prov_set


def _explanation_shelf_providers(explanation: Any) -> set[str]:
    if isinstance(explanation, str):
        if "to-read shelf" not in explanation and "to-read shelves" not in explanation:
            return set()
        try:
            explanation = json.loads(explanation)
        except (TypeError, ValueError):
            return set()
    if not isinstance(explanation, Sequence) or isinstance(explanation, (str, bytes)):
        return set()
    providers: set[str] = set()
    for entry in explanation:
        if not isinstance(entry, str):
            continue
        exact_provs = _EXPLANATION_TO_PROVIDERS.get(entry)
        if exact_provs is not None:
            providers.update(exact_provs)
        elif "to-read shelf" in entry or "to-read shelves" in entry:
            lowered = entry.lower()
            matched_named = False
            for needle, provider in (
                ("goodreads", GOODREADS_SHELF_PROVIDER),
                ("storygraph", STORYGRAPH_SHELF_PROVIDER),
                ("bookwyrm", BOOKWYRM_SHELF_PROVIDER),
                ("calibre", CALIBRE_SHELF_PROVIDER),
                ("open library", OPENLIBRARY_SHELF_PROVIDER),
                ("openlibrary", OPENLIBRARY_SHELF_PROVIDER),
                ("openreads", OPENREADS_SHELF_PROVIDER),
                ("open reads", OPENREADS_SHELF_PROVIDER),
                ("librarything", LIBRARYTHING_SHELF_PROVIDER),
                ("library thing", LIBRARYTHING_SHELF_PROVIDER),
            ):
                if needle in lowered:
                    providers.add(provider)
                    matched_named = True
            if not matched_named:
                providers.add(ANY_SHELF_PROVIDER)
    return providers


def snapshot_shelf_providers(item: Mapping[str, Any]) -> frozenset[str]:
    """Return the canonical `to-read` shelf providers evidenced on a candidate snapshot.

    Explicit `explanation` shelf labels and `on_storygraph_to_read` take precedence
    over the legacy `on_goodreads_to_read` boolean field (which `scoring_evidence`
    sets for all `to_read_candidate_ids` regardless of shelf source).
    """

    if not isinstance(item, Mapping):
        return frozenset()
    providers = _explanation_shelf_providers(item.get("explanation"))
    if bool(item.get("on_storygraph_to_read")):
        providers.add(STORYGRAPH_SHELF_PROVIDER)
    if bool(item.get("on_bookwyrm_to_read")):
        providers.add(BOOKWYRM_SHELF_PROVIDER)
    if providers:
        return frozenset(providers)
    if bool(item.get("on_goodreads_to_read")):
        return frozenset({GOODREADS_SHELF_PROVIDER})
    try:
        if float(item.get("shelf_boost") or 0.0) > 0:
            return frozenset({ANY_SHELF_PROVIDER})
    except (TypeError, ValueError, OverflowError):
        pass
    return frozenset()


def candidate_has_shelf_evidence(item: Mapping[str, Any]) -> bool:
    """Return whether a candidate row or snapshot carries reading-shelf evidence."""

    return bool(snapshot_shelf_providers(item))


def batch_shelf_providers_by_candidate(
    payload: Mapping[str, Any],
) -> dict[int, frozenset[str]]:
    """Return `{candidate_id: frozenset(providers)}` for shelf-evidenced batch candidates.

    Supports:
    - `input_selection.to_read_candidate_sources` (`{str(cid): [provider, ...]}` from #457)
    - `input_selection.goodreads_to_read_candidate_ids` / `storygraph_to_read_candidate_ids` (#411)
    - `input_selection.to_read_candidate_ids` (current schema v2)
    - `candidate_outputs` (`explanation`, `on_goodreads_to_read`, `on_storygraph_to_read`, `shelf_boost`)
    """

    explicit_by_cid: dict[int, set[str]] = {}
    unscoped_manifest_cids: set[int] = set()
    input_selection = payload.get("input_selection")
    if isinstance(input_selection, Mapping):
        for raw_cid in input_selection.get("to_read_candidate_ids") or ():
            cid = _positive_int(raw_cid)
            if cid is not None:
                unscoped_manifest_cids.add(cid)

        raw_sources = input_selection.get("to_read_candidate_sources")
        if isinstance(raw_sources, Mapping):
            for raw_cid, raw_provs in raw_sources.items():
                cid = _positive_int(raw_cid)
                if (
                    cid is None
                    or isinstance(raw_provs, (str, bytes))
                    or not isinstance(raw_provs, Iterable)
                ):
                    continue
                normalized_provs = {
                    prov
                    for raw_p in raw_provs
                    if isinstance(raw_p, str)
                    and (prov := shelf_provider_for_source(raw_p)) is not None
                }
                if normalized_provs:
                    explicit_by_cid.setdefault(cid, set()).update(normalized_provs)

        has_split_lists = (
            "goodreads_to_read_candidate_ids" in input_selection
            or "storygraph_to_read_candidate_ids" in input_selection
        )
        if has_split_lists:
            for raw_cid in input_selection.get("goodreads_to_read_candidate_ids") or ():
                cid = _positive_int(raw_cid)
                if cid is not None:
                    explicit_by_cid.setdefault(cid, set()).add(GOODREADS_SHELF_PROVIDER)
            for raw_cid in input_selection.get("storygraph_to_read_candidate_ids") or ():
                cid = _positive_int(raw_cid)
                if cid is not None:
                    explicit_by_cid.setdefault(cid, set()).add(STORYGRAPH_SHELF_PROVIDER)
            for cid in unscoped_manifest_cids:
                if cid not in explicit_by_cid:
                    explicit_by_cid[cid] = {GOODREADS_SHELF_PROVIDER}

    outputs_by_cid: dict[int, frozenset[str]] = {}
    for item in payload.get("candidate_outputs") or ():
        if not isinstance(item, Mapping):
            continue
        cid = _positive_int(item.get("candidate_id"))
        if cid is None:
            cid = _positive_int(item.get("id"))
        if cid is None:
            continue
        provs = snapshot_shelf_providers(item)
        if provs:
            prev = outputs_by_cid.get(cid)
            outputs_by_cid[cid] = (prev | provs) if prev else provs

    result: dict[int, frozenset[str]] = {}
    for cid in set(explicit_by_cid) | unscoped_manifest_cids | set(outputs_by_cid):
        if cid in explicit_by_cid and explicit_by_cid[cid]:
            result[cid] = frozenset(explicit_by_cid[cid])
        elif cid in outputs_by_cid and outputs_by_cid[cid]:
            result[cid] = outputs_by_cid[cid]
        elif cid in unscoped_manifest_cids:
            result[cid] = frozenset({GOODREADS_SHELF_PROVIDER})
    return result


def batch_payload_shelf_candidate_ids(payload: Mapping[str, Any]) -> set[int]:
    """Return candidate IDs carrying reading-shelf state inside a batch payload."""

    return set(batch_shelf_providers_by_candidate(payload))


def encode_shelf_match_key(key: Sequence[str]) -> str:
    """Serialize an exact or prefix match tuple with json.dumps (never _canonical_json)."""

    return json.dumps(key, ensure_ascii=False, separators=(",", ":"))


def encode_shelf_candidate_key(candidate_id: int) -> str:
    """Serialize a positive integer candidate ID key with json.dumps."""

    return json.dumps(int(candidate_id))


def _norm_identity_text(value: Any) -> str:
    if not value:
        return ""
    return unicodedata.normalize("NFKC", str(value)).strip().casefold()


def _norm_trimmed_str(value: Any) -> str:
    if not value:
        return ""
    return str(value).strip()


def _norm_casefold_token(value: Any) -> str:
    if not value:
        return ""
    return str(value).strip().casefold()


def _norm_provider_token(value: Any) -> str:
    if not value:
        return ""
    return str(value).strip().casefold().replace(" ", "_")


def _norm_isbn_field(value: Any) -> str | tuple[str, ...]:
    if not value or isinstance(value, bool):
        return ""
    if isinstance(value, (list, tuple, set, frozenset)):
        seq = sorted(value, key=str) if isinstance(value, (set, frozenset)) else value
        return tuple(
            cleaned
            for entry in seq
            if entry
            and not isinstance(entry, bool)
            and (cleaned := normalize_isbn_identifier(entry))
        )
    return normalize_isbn_identifier(value)


def snapshot_identity_cache_key(item: Mapping[str, Any]) -> tuple[Any, ...]:
    """Build a normalized, hashable identity signature covering all snapshot key fields.

    Includes every title, author, ISBN, quality/audit-version, and work-ID field
    read by `archive_snapshot_identity_row` and `identity._parse_row_identity`.
    """

    raw_q_verified = item.get("quality_isbn_verified")
    raw_isbn_verified = item.get("isbn_verified")
    if raw_q_verified is None and raw_isbn_verified is None:
        eff_isbn_verified = False
        eff_audit_version = _norm_casefold_token(item.get("audit_version"))
    else:
        verified_flag = (
            raw_q_verified if raw_q_verified is not None else raw_isbn_verified
        )
        eff_isbn_verified = bool(verified_flag)
        eff_audit_version = _norm_casefold_token(
            item.get("quality_audit_version") or item.get("audit_version")
        )

    ol_work = item.get("openlibrary_work_id")
    q_ol_work = item.get("quality_openlibrary_work_id")
    pub_work = item.get("publication_work_id")
    src_url = item.get("source_url")
    return (
        _norm_identity_text(item.get("title")),
        _norm_identity_text(item.get("author")),
        _norm_identity_text(item.get("additional_authors")),
        _norm_isbn_field(item.get("isbn")),
        _norm_isbn_field(item.get("isbn10")),
        _norm_isbn_field(item.get("isbn13")),
        _norm_isbn_field(item.get("quality_isbn10")),
        _norm_isbn_field(item.get("quality_isbn13")),
        eff_isbn_verified,
        _norm_casefold_token(item.get("quality_status")),
        eff_audit_version,
        _extract_openlibrary_work_token(ol_work, allow_bare=True) if ol_work else "",
        _extract_openlibrary_work_token(q_ol_work, allow_bare=True) if q_ol_work else "",
        _extract_openlibrary_work_token(pub_work, allow_bare=True) if pub_work else "",
        _norm_provider_token(item.get("quality_provider")),
        _norm_provider_token(item.get("work_id_provider")),
        _norm_provider_token(item.get("provider")),
        _norm_trimmed_str(item.get("quality_work_id")),
        _norm_trimmed_str(item.get("work_id")),
        _norm_trimmed_str(item.get("quality_provider_id")),
        _extract_openlibrary_work_token(src_url, allow_bare=False) if src_url else "",
        bool(raw_isbn_disqualified(item)),
    )


def _compute_encoded_identity_entries(
    item: Mapping[str, Any],
) -> tuple[tuple[str, str], ...]:
    from .identity import book_row_exact_and_prefix_match_keys

    exact_keys, prefix_keys = book_row_exact_and_prefix_match_keys(
        archive_snapshot_identity_row(item)
    )
    if not exact_keys and not prefix_keys:
        return ()
    encoded: set[tuple[str, str]] = set()
    for key in exact_keys:
        encoded.add(("exact", encode_shelf_match_key(key)))
    for key in prefix_keys:
        encoded.add(("prefix", encode_shelf_match_key(key)))
    return tuple(sorted(encoded))


class ShelfIdentityKeyCache:
    """Bounded LRU cache of encoded `(key_kind, match_key)` exact/prefix tuples."""

    __slots__ = ("maxsize", "_entries")

    def __init__(self, maxsize: int = SHELF_IDENTITY_CACHE_MAXSIZE) -> None:
        self.maxsize = max(0, int(maxsize))
        self._entries: OrderedDict[tuple[Any, ...], tuple[tuple[str, str], ...]] = (
            OrderedDict()
        )

    def __len__(self) -> int:
        return len(self._entries)

    def clear(self) -> None:
        self._entries.clear()

    def get_or_compute(
        self, item: Mapping[str, Any]
    ) -> tuple[tuple[str, str], ...]:
        if self.maxsize <= 0:
            return _compute_encoded_identity_entries(item)
        cache_key = snapshot_identity_cache_key(item)
        cached = self._entries.get(cache_key)
        if cached is not None:
            self._entries.move_to_end(cache_key)
            return cached
        computed = _compute_encoded_identity_entries(item)
        self._entries[cache_key] = computed
        if len(self._entries) > self.maxsize:
            self._entries.popitem(last=False)
        return computed


def shelf_evidence_match_entries(
    item: Mapping[str, Any] | None,
    *,
    candidate_id: int | None = None,
    precomputed_keys: tuple[Iterable[Sequence[str]], Iterable[Sequence[str]]] | None = None,
    identity_cache: ShelfIdentityKeyCache | None = None,
) -> list[tuple[str, str]]:
    """Return deduplicated `(key_kind, match_key)` pairs for a shelf-evidenced snapshot.

    Uses `json.dumps` directly without calling `_canonical_json`, `_identity_hash`, or
    `content_hash`, and without mutating `_TrackedDict` or `_TrackedList` instances.
    """

    resolved_cid = _positive_int(candidate_id)
    if precomputed_keys is not None:
        entries: set[tuple[str, str]] = set()
        if hasattr(precomputed_keys, "exact_keys") and hasattr(
            precomputed_keys, "prefix_keys"
        ):
            exact_keys, prefix_keys = (
                precomputed_keys.exact_keys,
                precomputed_keys.prefix_keys,
            )
        else:
            exact_keys, prefix_keys = precomputed_keys
        for key in exact_keys:
            entries.add(("exact", encode_shelf_match_key(key)))
        for key in prefix_keys:
            entries.add(("prefix", encode_shelf_match_key(key)))
        if resolved_cid is None and isinstance(item, Mapping):
            resolved_cid = snapshot_candidate_id(item)
        if resolved_cid is not None and resolved_cid > 0:
            entries.add(("candidate", encode_shelf_candidate_key(resolved_cid)))
        return sorted(entries)

    if isinstance(item, Mapping):
        encoded_identity = (
            identity_cache.get_or_compute(item)
            if identity_cache is not None
            else _compute_encoded_identity_entries(item)
        )
        if resolved_cid is None:
            resolved_cid = snapshot_candidate_id(item)
        if resolved_cid is not None and resolved_cid > 0:
            return [
                ("candidate", encode_shelf_candidate_key(resolved_cid)),
                *encoded_identity,
            ]
        return list(encoded_identity)

    if resolved_cid is not None and resolved_cid > 0:
        return [("candidate", encode_shelf_candidate_key(resolved_cid))]
    return []


def _iter_run_shelf_evidenced_snapshots_with_base(
    pools: Mapping[str, Any],
    *,
    stage_delta_keys: frozenset[str] = DEFAULT_STAGE_DELTA_KEYS,
):
    """Yield `(candidate_id, hydrated_snapshot, providers, base_identity_source)`."""

    base_by_id: dict[int, Mapping[str, Any]] = {}
    indexed_base_providers: dict[int, set[str]] = {}
    base_items = pools.get("base")
    if isinstance(base_items, Sequence) and not isinstance(base_items, (str, bytes)):
        for bitem in base_items:
            if not isinstance(bitem, Mapping):
                continue
            bcid = snapshot_candidate_id(bitem)
            if bcid is not None:
                base_by_id[bcid] = bitem
            bprovs = snapshot_shelf_providers(bitem)
            if bprovs:
                if bcid is not None:
                    indexed_base_providers.setdefault(bcid, set()).update(bprovs)
                yield bcid, bitem, bprovs, (bitem if bcid is not None else None)

    for pool_key in ("personalized", "final"):
        stage_items = pools.get(pool_key)
        if not isinstance(stage_items, Sequence) or isinstance(stage_items, (str, bytes)):
            continue
        for pitem in stage_items:
            if not isinstance(pitem, Mapping):
                continue
            cid = snapshot_candidate_id(pitem)
            base_item = base_by_id.get(cid) if cid is not None else None
            if base_item is not None:
                pitem_keys = set(pitem)
                is_compact_delta = pitem_keys.issubset(stage_delta_keys)
                if is_compact_delta and pitem_keys.isdisjoint(_SHELF_PROVIDER_FIELDS):
                    continue
                hydrated: dict[str, Any] = dict(base_item)
                for key, value in pitem.items():
                    if key in {"fatigue_penalty", "propensity"} and value is None:
                        hydrated.pop(key, None)
                    else:
                        hydrated[key] = value
                hprovs = snapshot_shelf_providers(hydrated)
                if hprovs:
                    if (
                        is_compact_delta
                        and cid is not None
                        and hprovs.issubset(indexed_base_providers.get(cid, set()))
                    ):
                        continue
                    if cid is not None and is_compact_delta:
                        indexed_base_providers.setdefault(cid, set()).update(hprovs)
                    base_identity_source = (
                        base_item
                        if cid is not None
                        and pitem_keys.isdisjoint(_SNAPSHOT_IDENTITY_FIELDS)
                        else None
                    )
                    yield cid, hydrated, hprovs, base_identity_source
            else:
                pprovs = snapshot_shelf_providers(pitem)
                if pprovs:
                    yield cid, pitem, pprovs, None


def iter_run_shelf_evidenced_snapshots(
    pools: Mapping[str, Any],
    *,
    stage_delta_keys: frozenset[str] = DEFAULT_STAGE_DELTA_KEYS,
):
    """Yield `(candidate_id, hydrated_snapshot, providers)` for shelf-evidenced run pool items.

    Hydrates compact stage deltas from `pools["base"]` into plain read-only dicts
    without mutating `_TrackedDict` or `_TrackedList` instances.
    """

    for cid, snap, provs, _base_source in _iter_run_shelf_evidenced_snapshots_with_base(
        pools, stage_delta_keys=stage_delta_keys
    ):
        yield cid, snap, provs


def batch_payload_shelf_match_rows_with_status(
    batch_id: str,
    payload: Mapping[str, Any],
    *,
    candidate_match_keys: Mapping[
        int, tuple[Iterable[Sequence[str]], Iterable[Sequence[str]]]
    ]
    | None = None,
    identity_cache: ShelfIdentityKeyCache | None = None,
) -> tuple[list[tuple[str, str, str, str, int]], bool]:
    """Return `(rows, fully_indexed)` for `scoring_batch_shelf_matches`.

    Each row is `(key_kind, match_key, shelf_provider, batch_id, candidate_id)`.
    `fully_indexed` is `False` only when a legacy batch output carries shelf
    evidence without a valid positive `candidate_id` (so fallback scanning must
    remain enabled via `shelf_evidence_indexed = 0`).
    """

    fully_indexed = True
    for out in payload.get("candidate_outputs") or ():
        if isinstance(out, Mapping) and snapshot_shelf_providers(out):
            out_cid = _positive_int(out.get("candidate_id"))
            if out_cid is None:
                out_cid = _positive_int(out.get("id"))
            if out_cid is None:
                fully_indexed = False

    providers_by_cid = batch_shelf_providers_by_candidate(payload)
    if not providers_by_cid:
        return [], fully_indexed

    inputs_by_cid: dict[int, Mapping[str, Any]] = {}
    for cinput in payload.get("candidate_inputs") or ():
        if not isinstance(cinput, Mapping):
            continue
        cid = snapshot_candidate_id(cinput)
        if cid is not None and cid in providers_by_cid:
            inputs_by_cid[cid] = cinput

    outputs_map: dict[int, Mapping[str, Any]] = {}
    for cout in payload.get("candidate_outputs") or ():
        if not isinstance(cout, Mapping):
            continue
        cid = _positive_int(cout.get("candidate_id"))
        if cid is None:
            cid = _positive_int(cout.get("id"))
        if cid is not None and cid in providers_by_cid:
            outputs_map[cid] = cout

    effective_cache = (
        identity_cache if identity_cache is not None else ShelfIdentityKeyCache()
    )
    rows_set: set[tuple[str, str, str, str, int]] = set()
    for cid, provs in providers_by_cid.items():
        source_snap = inputs_by_cid.get(cid) or outputs_map.get(cid)
        precomputed = (
            candidate_match_keys.get(cid)
            if isinstance(candidate_match_keys, Mapping)
            else None
        )
        entries = shelf_evidence_match_entries(
            source_snap,
            candidate_id=cid,
            precomputed_keys=precomputed,
            identity_cache=effective_cache,
        )
        if not entries:
            fully_indexed = False
            continue
        for prov in provs:
            for key_kind, match_key in entries:
                rows_set.add((key_kind, match_key, prov, batch_id, cid))
    return sorted(rows_set), fully_indexed


def batch_payload_shelf_match_rows(
    batch_id: str,
    payload: Mapping[str, Any],
    *,
    identity_cache: ShelfIdentityKeyCache | None = None,
) -> list[tuple[str, str, str, str, int]]:
    rows, _ = batch_payload_shelf_match_rows_with_status(
        batch_id, payload, identity_cache=identity_cache
    )
    return rows


def run_pools_shelf_match_rows_with_status(
    run_id: str,
    pools: Mapping[str, Any],
    *,
    stage_delta_keys: frozenset[str] = DEFAULT_STAGE_DELTA_KEYS,
    candidate_match_keys: Mapping[
        int, tuple[Iterable[Sequence[str]], Iterable[Sequence[str]]]
    ]
    | None = None,
    identity_cache: ShelfIdentityKeyCache | None = None,
) -> tuple[list[tuple[str, str, str, str]], bool]:
    """Return `(rows, fully_indexed)` for `recommendation_run_shelf_matches`.

    Each row is `(key_kind, match_key, shelf_provider, run_id)`.
    """

    effective_cache = (
        identity_cache if identity_cache is not None else ShelfIdentityKeyCache()
    )
    base_entries_by_cid: dict[int, list[tuple[str, str]]] = {}
    rows_set: set[tuple[str, str, str, str]] = set()
    fully_indexed = True
    for cid, snap, provs, base_source in _iter_run_shelf_evidenced_snapshots_with_base(
        pools, stage_delta_keys=stage_delta_keys
    ):
        precomputed = (
            candidate_match_keys.get(cid)
            if isinstance(candidate_match_keys, Mapping) and cid is not None
            else None
        )
        if base_source is not None and cid is not None:
            entries = base_entries_by_cid.get(cid)
            if entries is None:
                entries = shelf_evidence_match_entries(
                    base_source,
                    candidate_id=cid,
                    precomputed_keys=precomputed,
                    identity_cache=effective_cache,
                )
                base_entries_by_cid[cid] = entries
        else:
            entries = shelf_evidence_match_entries(
                snap,
                candidate_id=cid,
                precomputed_keys=precomputed,
                identity_cache=effective_cache,
            )
        if not entries:
            fully_indexed = False
            continue
        for prov in provs:
            for key_kind, match_key in entries:
                rows_set.add((key_kind, match_key, prov, run_id))
    return sorted(rows_set), fully_indexed


def run_pools_shelf_match_rows(
    run_id: str,
    pools: Mapping[str, Any],
    *,
    stage_delta_keys: frozenset[str] = DEFAULT_STAGE_DELTA_KEYS,
    identity_cache: ShelfIdentityKeyCache | None = None,
) -> list[tuple[str, str, str, str]]:
    rows, _ = run_pools_shelf_match_rows_with_status(
        run_id,
        pools,
        stage_delta_keys=stage_delta_keys,
        identity_cache=identity_cache,
    )
    return rows


def exposure_shelf_match_rows_with_status(
    run_id: str,
    candidate_id: int,
    snapshot_dict: Mapping[str, Any],
    *,
    source_item: Mapping[str, Any] | None = None,
    snapshot_status: str = "complete",
    candidate_match_keys: dict[int, Any] | Mapping[int, Any] | None = None,
    identity_cache: ShelfIdentityKeyCache | None = None,
) -> tuple[list[tuple[str, str, str, str, int]], bool]:
    """Return `(rows, fully_indexed)` for `recommendation_exposure_shelf_matches`.

    Checks `source_item` when `snapshot_dict` was truncated to `minimal` status
    so served exposures exceeding `MAX_FIELD_BYTES` still index shelf provenance.
    """

    provs = snapshot_shelf_providers(snapshot_dict)
    if not provs and isinstance(source_item, Mapping):
        provs = snapshot_shelf_providers(source_item)
    if not provs:
        return [], True
    cid = _positive_int(candidate_id)
    if cid is None:
        return [], False
    precomputed = (
        candidate_match_keys.get(cid)
        if isinstance(candidate_match_keys, Mapping)
        else None
    )
    if precomputed is not None:
        entries_set = set(
            shelf_evidence_match_entries(
                snapshot_dict, candidate_id=cid, precomputed_keys=precomputed
            )
        )
    elif snapshot_status == "complete" and bool(snapshot_dict):
        if identity_cache is not None and not isinstance(candidate_match_keys, dict):
            entries_set = set(
                shelf_evidence_match_entries(
                    snapshot_dict, candidate_id=cid, identity_cache=identity_cache
                )
            )
        else:
            from .identity import book_row_exact_and_prefix_match_keys

            parsed_pair = book_row_exact_and_prefix_match_keys(
                archive_snapshot_identity_row(snapshot_dict)
            )
            if isinstance(candidate_match_keys, dict):
                candidate_match_keys[cid] = parsed_pair
            entries_set = set(
                shelf_evidence_match_entries(
                    snapshot_dict, candidate_id=cid, precomputed_keys=parsed_pair
                )
            )
    else:
        effective_cache = (
            identity_cache if identity_cache is not None else ShelfIdentityKeyCache()
        )
        entries_set = set(
            shelf_evidence_match_entries(
                snapshot_dict, candidate_id=cid, identity_cache=effective_cache
            )
        )
        if isinstance(source_item, Mapping) and source_item is not snapshot_dict:
            entries_set.update(
                shelf_evidence_match_entries(
                    source_item, candidate_id=cid, identity_cache=effective_cache
                )
            )
    if not entries_set:
        return [], False
    rows = sorted(
        (key_kind, match_key, prov, run_id, cid)
        for prov in provs
        for key_kind, match_key in entries_set
    )
    return rows, True


def query_scoring_batch_shelf_matches(
    connection,
    *,
    key_kind: str,
    encoded_keys: Sequence[str],
    providers: Sequence[str] | None = None,
    chunk_size: int = SHELF_MATCH_QUERY_CHUNK_SIZE,
) -> tuple[set[str], set[int]]:
    """Query `scoring_batch_shelf_matches` in bounded chunks via its `WITHOUT ROWID` PK."""

    matched_batches: set[str] = set()
    matched_cids: set[int] = set()
    prov_tuple = tuple(dict.fromkeys(providers)) if providers is not None else None
    if prov_tuple is not None and not prov_tuple:
        return matched_batches, matched_cids
    for start in range(0, len(encoded_keys), chunk_size):
        chunk = encoded_keys[start : start + chunk_size]
        if not chunk:
            continue
        marks = ",".join("?" for _ in chunk)
        if prov_tuple is None:
            sql = (
                "SELECT batch_id, candidate_id FROM scoring_batch_shelf_matches "
                f"WHERE key_kind=? AND match_key IN ({marks})"
            )
            params: tuple[Any, ...] = (key_kind, *chunk)
        else:
            pmarks = ",".join("?" for _ in prov_tuple)
            sql = (
                "SELECT batch_id, candidate_id FROM scoring_batch_shelf_matches "
                f"WHERE key_kind=? AND match_key IN ({marks}) "
                f"AND shelf_provider IN ({pmarks})"
            )
            params = (key_kind, *chunk, *prov_tuple)
        for row in connection.execute(sql, params):
            bid = row[0]
            if bid:
                matched_batches.add(str(bid))
            cid = _positive_int(row[1])
            if cid is not None:
                matched_cids.add(cid)
    return matched_batches, matched_cids


def query_run_shelf_matches_table(
    connection,
    table_name: str,
    *,
    key_kind: str,
    encoded_keys: Sequence[str],
    providers: Sequence[str] | None = None,
    chunk_size: int = SHELF_MATCH_QUERY_CHUNK_SIZE,
) -> set[str]:
    """Query `recommendation_run_shelf_matches` or `recommendation_exposure_shelf_matches`."""

    if table_name not in {
        "recommendation_run_shelf_matches",
        "recommendation_exposure_shelf_matches",
    }:
        raise ValueError(f"Unsupported run shelf match table: {table_name}")
    matched_runs: set[str] = set()
    prov_tuple = tuple(dict.fromkeys(providers)) if providers is not None else None
    if prov_tuple is not None and not prov_tuple:
        return matched_runs
    for start in range(0, len(encoded_keys), chunk_size):
        chunk = encoded_keys[start : start + chunk_size]
        if not chunk:
            continue
        marks = ",".join("?" for _ in chunk)
        if prov_tuple is None:
            sql = (
                f"SELECT DISTINCT run_id FROM {table_name} "
                f"WHERE key_kind=? AND match_key IN ({marks})"
            )
            params: tuple[Any, ...] = (key_kind, *chunk)
        else:
            pmarks = ",".join("?" for _ in prov_tuple)
            sql = (
                f"SELECT DISTINCT run_id FROM {table_name} "
                f"WHERE key_kind=? AND match_key IN ({marks}) "
                f"AND shelf_provider IN ({pmarks})"
            )
            params = (key_kind, *chunk, *prov_tuple)
        for row in connection.execute(sql, params):
            rid = row[0]
            if rid:
                matched_runs.add(str(rid))
    return matched_runs


def query_exposure_shelf_matches(
    connection,
    *,
    key_kind: str,
    encoded_keys: Sequence[str],
    providers: Sequence[str] | None = None,
    chunk_size: int = SHELF_MATCH_QUERY_CHUNK_SIZE,
) -> tuple[set[str], set[tuple[str, int]], set[int]]:
    """Query `recommendation_exposure_shelf_matches` via its `WITHOUT ROWID` PK."""

    matched_runs: set[str] = set()
    matched_exposures: set[tuple[str, int]] = set()
    matched_cids: set[int] = set()
    prov_tuple = tuple(dict.fromkeys(providers)) if providers is not None else None
    if prov_tuple is not None and not prov_tuple:
        return matched_runs, matched_exposures, matched_cids
    for start in range(0, len(encoded_keys), chunk_size):
        chunk = encoded_keys[start : start + chunk_size]
        if not chunk:
            continue
        marks = ",".join("?" for _ in chunk)
        if prov_tuple is None:
            sql = (
                "SELECT run_id, candidate_id FROM recommendation_exposure_shelf_matches "
                f"WHERE key_kind=? AND match_key IN ({marks})"
            )
            params: tuple[Any, ...] = (key_kind, *chunk)
        else:
            pmarks = ",".join("?" for _ in prov_tuple)
            sql = (
                "SELECT run_id, candidate_id FROM recommendation_exposure_shelf_matches "
                f"WHERE key_kind=? AND match_key IN ({marks}) "
                f"AND shelf_provider IN ({pmarks})"
            )
            params = (key_kind, *chunk, *prov_tuple)
        for row in connection.execute(sql, params):
            rid = row[0]
            cid = _positive_int(row[1])
            if rid:
                rid_str = str(rid)
                matched_runs.add(rid_str)
                if cid is not None:
                    matched_exposures.add((rid_str, cid))
            if cid is not None:
                matched_cids.add(cid)
    return matched_runs, matched_exposures, matched_cids


def _mark_ids_indexed(
    con: sqlite3.Connection,
    table_name: str,
    id_column: str,
    ids: list[str],
) -> None:
    for start in range(0, len(ids), 400):
        batch = ids[start : start + 400]
        marks = ",".join("?" for _ in batch)
        con.execute(
            f"UPDATE {table_name} SET shelf_evidence_indexed = 1 "
            f"WHERE {id_column} IN ({marks}) AND shelf_evidence_indexed = 0",
            batch,
        )


def _estimate_match_rows_bytes(rows: Sequence[tuple[Any, ...]]) -> int:
    return 128 * len(rows) + sum(len(row[1]) + len(row[3]) for row in rows)


def _should_flush_backfill_buffer(
    *,
    pending_match_count: int,
    pending_parent_count: int,
    pending_bytes: int,
    flush_match_rows: int,
    flush_parent_rows: int,
    flush_match_bytes: int,
) -> bool:
    return (
        pending_match_count >= flush_match_rows
        or pending_parent_count >= flush_parent_rows
        or pending_bytes >= flush_match_bytes
    )


def _backfill_scoring_batches(
    con: sqlite3.Connection,
    *,
    identity_cache: ShelfIdentityKeyCache,
    page_size: int,
    flush_match_rows: int,
    flush_parent_rows: int,
    flush_match_bytes: int,
) -> None:
    indexed_batch_ids: list[str] = []
    pending_batch_rows: list[tuple[str, str, str, str, int]] = []
    pending_bytes = 0

    def _flush() -> None:
        nonlocal pending_bytes
        if pending_batch_rows:
            pending_batch_rows.sort()
            con.executemany(
                "INSERT OR IGNORE INTO scoring_batch_shelf_matches("
                "key_kind, match_key, shelf_provider, batch_id, candidate_id) "
                "VALUES(?, ?, ?, ?, ?)",
                pending_batch_rows,
            )
            pending_batch_rows.clear()
        if indexed_batch_ids:
            _mark_ids_indexed(con, "scoring_batches", "id", indexed_batch_ids)
            indexed_batch_ids.clear()
        pending_bytes = 0

    cursor_id: Any = None
    while True:
        if cursor_id is None:
            rows: list[sqlite3.Row | None] = list(
                con.execute(
                    "SELECT id, capture_status, payload_encoding, payload "
                    "FROM scoring_batches "
                    "WHERE shelf_evidence_indexed = 0 AND id IS NOT NULL "
                    "ORDER BY id ASC LIMIT ?",
                    (page_size,),
                ).fetchall()
            )
        else:
            rows = list(
                con.execute(
                    "SELECT id, capture_status, payload_encoding, payload "
                    "FROM scoring_batches "
                    "WHERE shelf_evidence_indexed = 0 AND id > ? "
                    "ORDER BY id ASC LIMIT ?",
                    (cursor_id, page_size),
                ).fetchall()
            )
        if not rows:
            break
        page_len = len(rows)
        for idx in range(page_len):
            brow = rows[idx]
            rows[idx] = None
            if brow is None:
                continue
            raw_id = brow["id"]
            cursor_id = raw_id
            bid = str(raw_id or "")
            if not bid:
                continue
            if brow["capture_status"] != "complete":
                del brow
                indexed_batch_ids.append(bid)
                pending_bytes += 48 + len(bid)
                if _should_flush_backfill_buffer(
                    pending_match_count=len(pending_batch_rows),
                    pending_parent_count=len(indexed_batch_ids),
                    pending_bytes=pending_bytes,
                    flush_match_rows=flush_match_rows,
                    flush_parent_rows=flush_parent_rows,
                    flush_match_bytes=flush_match_bytes,
                ):
                    _flush()
                continue
            bpayload = read_zlib_json_mapping(
                brow["payload_encoding"], brow["payload"]
            )
            del brow
            if bpayload is None:
                continue
            match_rows, fully_indexed = batch_payload_shelf_match_rows_with_status(
                bid, bpayload, identity_cache=identity_cache
            )
            del bpayload
            if match_rows:
                pending_batch_rows.extend(match_rows)
                pending_bytes += _estimate_match_rows_bytes(match_rows)
            if fully_indexed:
                indexed_batch_ids.append(bid)
                pending_bytes += 48 + len(bid)
            del match_rows
            if _should_flush_backfill_buffer(
                pending_match_count=len(pending_batch_rows),
                pending_parent_count=len(indexed_batch_ids),
                pending_bytes=pending_bytes,
                flush_match_rows=flush_match_rows,
                flush_parent_rows=flush_parent_rows,
                flush_match_bytes=flush_match_bytes,
            ):
                _flush()
        del rows
        if page_len < page_size:
            break
    _flush()


def _backfill_run_evidence(
    con: sqlite3.Connection,
    *,
    identity_cache: ShelfIdentityKeyCache,
    page_size: int,
    flush_match_rows: int,
    flush_parent_rows: int,
    flush_match_bytes: int,
) -> None:
    indexed_run_ids: list[str] = []
    pending_run_rows: list[tuple[str, str, str, str]] = []
    pending_bytes = 0

    def _flush() -> None:
        nonlocal pending_bytes
        if pending_run_rows:
            pending_run_rows.sort()
            con.executemany(
                "INSERT OR IGNORE INTO recommendation_run_shelf_matches("
                "key_kind, match_key, shelf_provider, run_id) VALUES(?, ?, ?, ?)",
                pending_run_rows,
            )
            pending_run_rows.clear()
        if indexed_run_ids:
            _mark_ids_indexed(
                con, "recommendation_run_evidence", "run_id", indexed_run_ids
            )
            indexed_run_ids.clear()
        pending_bytes = 0

    cursor_run_id: Any = None
    while True:
        if cursor_run_id is None:
            rows: list[sqlite3.Row | None] = list(
                con.execute(
                    "SELECT run_id, capture_status, payload_encoding, payload "
                    "FROM recommendation_run_evidence "
                    "WHERE shelf_evidence_indexed = 0 AND run_id IS NOT NULL "
                    "ORDER BY run_id ASC LIMIT ?",
                    (page_size,),
                ).fetchall()
            )
        else:
            rows = list(
                con.execute(
                    "SELECT run_id, capture_status, payload_encoding, payload "
                    "FROM recommendation_run_evidence "
                    "WHERE shelf_evidence_indexed = 0 AND run_id > ? "
                    "ORDER BY run_id ASC LIMIT ?",
                    (cursor_run_id, page_size),
                ).fetchall()
            )
        if not rows:
            break
        page_len = len(rows)
        for idx in range(page_len):
            rrow = rows[idx]
            rows[idx] = None
            if rrow is None:
                continue
            raw_rid = rrow["run_id"]
            cursor_run_id = raw_rid
            rid = str(raw_rid or "")
            if not rid:
                continue
            if rrow["capture_status"] != "complete":
                del rrow
                indexed_run_ids.append(rid)
                pending_bytes += 48 + len(rid)
                if _should_flush_backfill_buffer(
                    pending_match_count=len(pending_run_rows),
                    pending_parent_count=len(indexed_run_ids),
                    pending_bytes=pending_bytes,
                    flush_match_rows=flush_match_rows,
                    flush_parent_rows=flush_parent_rows,
                    flush_match_bytes=flush_match_bytes,
                ):
                    _flush()
                continue
            rpayload = read_zlib_json_mapping(
                rrow["payload_encoding"], rrow["payload"]
            )
            del rrow
            if rpayload is None:
                continue
            pools = rpayload.get("pools")
            if not isinstance(pools, Mapping):
                del rpayload
                continue
            match_rows, fully_indexed = run_pools_shelf_match_rows_with_status(
                rid, pools, identity_cache=identity_cache
            )
            del pools, rpayload
            if match_rows:
                pending_run_rows.extend(match_rows)
                pending_bytes += _estimate_match_rows_bytes(match_rows)
            if fully_indexed:
                indexed_run_ids.append(rid)
                pending_bytes += 48 + len(rid)
            del match_rows
            if _should_flush_backfill_buffer(
                pending_match_count=len(pending_run_rows),
                pending_parent_count=len(indexed_run_ids),
                pending_bytes=pending_bytes,
                flush_match_rows=flush_match_rows,
                flush_parent_rows=flush_parent_rows,
                flush_match_bytes=flush_match_bytes,
            ):
                _flush()
        del rows
        if page_len < page_size:
            break
    _flush()


def _backfill_exposures(
    con: sqlite3.Connection,
    *,
    identity_cache: ShelfIdentityKeyCache,
    page_size: int,
    flush_match_rows: int,
    flush_parent_rows: int,
    flush_match_bytes: int,
) -> None:
    indexed_exposure_keys: list[tuple[str, int]] = []
    pending_exposure_rows: list[tuple[str, str, str, str, int]] = []
    pending_bytes = 0

    def _flush() -> None:
        nonlocal pending_bytes
        if pending_exposure_rows:
            pending_exposure_rows.sort()
            con.executemany(
                "INSERT OR IGNORE INTO recommendation_exposure_shelf_matches("
                "key_kind, match_key, shelf_provider, run_id, candidate_id) "
                "VALUES(?, ?, ?, ?, ?)",
                pending_exposure_rows,
            )
            pending_exposure_rows.clear()
        if indexed_exposure_keys:
            con.executemany(
                "UPDATE recommendation_evidence_exposures "
                "SET shelf_evidence_indexed = 1 "
                "WHERE run_id = ? AND candidate_id = ? AND shelf_evidence_indexed = 0",
                indexed_exposure_keys,
            )
            indexed_exposure_keys.clear()
        pending_bytes = 0

    cursor_key: tuple[Any, Any] | None = None
    while True:
        if cursor_key is None:
            rows: list[sqlite3.Row | None] = list(
                con.execute(
                    "SELECT run_id, candidate_id, candidate_snapshot_json "
                    "FROM recommendation_evidence_exposures "
                    "WHERE shelf_evidence_indexed = 0 "
                    "AND run_id IS NOT NULL AND candidate_id IS NOT NULL "
                    "ORDER BY run_id ASC, candidate_id ASC LIMIT ?",
                    (page_size,),
                ).fetchall()
            )
        else:
            rows = list(
                con.execute(
                    "SELECT run_id, candidate_id, candidate_snapshot_json "
                    "FROM recommendation_evidence_exposures "
                    "WHERE shelf_evidence_indexed = 0 "
                    "AND (run_id, candidate_id) > (?, ?) "
                    "ORDER BY run_id ASC, candidate_id ASC LIMIT ?",
                    (cursor_key[0], cursor_key[1], page_size),
                ).fetchall()
            )
        if not rows:
            break
        page_len = len(rows)
        for idx in range(page_len):
            erow = rows[idx]
            rows[idx] = None
            if erow is None:
                continue
            raw_rid = erow["run_id"]
            raw_cid = erow["candidate_id"]
            cursor_key = (raw_rid, raw_cid)
            rid = str(raw_rid or "")
            cid = _positive_int(raw_cid)
            if not rid or cid is None:
                del erow
                continue
            raw_snap_json = erow["candidate_snapshot_json"]
            del erow
            try:
                esnap = json.loads(raw_snap_json or "{}")
            except Exception:
                continue
            finally:
                del raw_snap_json
            if not isinstance(esnap, Mapping):
                del esnap
                continue
            exp_rows, fully_indexed = exposure_shelf_match_rows_with_status(
                rid, cid, esnap, identity_cache=identity_cache
            )
            del esnap
            if exp_rows:
                pending_exposure_rows.extend(exp_rows)
                pending_bytes += _estimate_match_rows_bytes(exp_rows)
            if fully_indexed:
                indexed_exposure_keys.append((rid, cid))
                pending_bytes += 64 + len(rid)
            del exp_rows
            if _should_flush_backfill_buffer(
                pending_match_count=len(pending_exposure_rows),
                pending_parent_count=len(indexed_exposure_keys),
                pending_bytes=pending_bytes,
                flush_match_rows=flush_match_rows,
                flush_parent_rows=flush_parent_rows,
                flush_match_bytes=flush_match_bytes,
            ):
                _flush()
        del rows
        if page_len < page_size:
            break
    _flush()


def backfill_shelf_evidence_matches(
    con: sqlite3.Connection,
    *,
    archive_page_size: int = BACKFILL_ARCHIVE_PAGE_SIZE,
    exposure_page_size: int = BACKFILL_EXPOSURE_PAGE_SIZE,
    flush_match_rows: int = BACKFILL_FLUSH_MATCH_ROWS,
    flush_parent_rows: int = BACKFILL_FLUSH_PARENT_ROWS,
    flush_match_bytes: int = BACKFILL_FLUSH_MATCH_BYTES,
    identity_cache_size: int = SHELF_IDENTITY_CACHE_MAXSIZE,
) -> None:
    """Create shelf-match index tables and backfill existing archive rows via streaming cursors."""

    eff_archive_page = max(1, int(archive_page_size))
    eff_exposure_page = max(1, int(exposure_page_size))
    eff_flush_rows = max(1, int(flush_match_rows))
    eff_flush_parents = max(1, int(flush_parent_rows))
    eff_flush_bytes = max(1, int(flush_match_bytes))
    identity_cache = ShelfIdentityKeyCache(maxsize=identity_cache_size)

    previous_row_factory = con.row_factory
    con.row_factory = sqlite3.Row
    try:
        tables = {
            str(item[0])
            for item in con.execute("SELECT name FROM sqlite_master WHERE type='table'")
        }
        for parent_table in (
            "scoring_batches",
            "recommendation_run_evidence",
            "recommendation_evidence_exposures",
        ):
            if parent_table not in tables:
                continue
            cols = {
                str(col[1])
                for col in con.execute(f"PRAGMA table_info({parent_table})").fetchall()
            }
            if "shelf_evidence_indexed" not in cols:
                con.execute(
                    f"ALTER TABLE {parent_table} "
                    "ADD COLUMN shelf_evidence_indexed INTEGER NOT NULL DEFAULT 0 "
                    "CHECK(shelf_evidence_indexed IN (0, 1))"
                )

        # If upgrading from an intermediate branch build without `shelf_provider`,
        # rebuild the child index table and re-index its parent rows cleanly.
        rebuilt_parents: set[str] = set()
        for child_table, parent_table in (
            ("scoring_batch_shelf_matches", "scoring_batches"),
            ("recommendation_run_shelf_matches", "recommendation_run_evidence"),
            ("recommendation_exposure_shelf_matches", "recommendation_evidence_exposures"),
        ):
            if child_table in tables:
                child_cols = {
                    str(col[1])
                    for col in con.execute(f"PRAGMA table_info({child_table})").fetchall()
                }
                if "shelf_provider" not in child_cols:
                    con.execute(f"DROP TABLE IF EXISTS {child_table}")
                    rebuilt_parents.add(parent_table)

        if "scoring_batches" in tables:
            con.execute(
                """
                CREATE TABLE IF NOT EXISTS scoring_batch_shelf_matches (
                    key_kind TEXT NOT NULL CHECK(key_kind IN ('exact', 'prefix', 'candidate')),
                    match_key TEXT NOT NULL,
                    shelf_provider TEXT NOT NULL DEFAULT 'goodreads' CHECK(length(shelf_provider) > 0),
                    batch_id TEXT NOT NULL REFERENCES scoring_batches(id) ON DELETE CASCADE,
                    candidate_id INTEGER NOT NULL,
                    PRIMARY KEY (key_kind, match_key, shelf_provider, batch_id, candidate_id)
                ) WITHOUT ROWID
                """
            )
            con.execute(
                "CREATE TRIGGER IF NOT EXISTS scoring_batch_shelf_matches_immutable "
                "BEFORE UPDATE ON scoring_batch_shelf_matches "
                "BEGIN SELECT RAISE(ABORT,'scoring batch shelf matches are immutable'); END"
            )

        if "recommendation_run_evidence" in tables:
            con.execute(
                """
                CREATE TABLE IF NOT EXISTS recommendation_run_shelf_matches (
                    key_kind TEXT NOT NULL CHECK(key_kind IN ('exact', 'prefix', 'candidate')),
                    match_key TEXT NOT NULL,
                    shelf_provider TEXT NOT NULL DEFAULT 'goodreads' CHECK(length(shelf_provider) > 0),
                    run_id TEXT NOT NULL REFERENCES recommendation_run_evidence(run_id) ON DELETE CASCADE,
                    PRIMARY KEY (key_kind, match_key, shelf_provider, run_id)
                ) WITHOUT ROWID
                """
            )
            con.execute(
                "CREATE TRIGGER IF NOT EXISTS recommendation_run_shelf_matches_immutable "
                "BEFORE UPDATE ON recommendation_run_shelf_matches "
                "BEGIN SELECT RAISE(ABORT,'recommendation run shelf matches are immutable'); END"
            )

        if "recommendation_evidence_exposures" in tables:
            con.execute(
                """
                CREATE TABLE IF NOT EXISTS recommendation_exposure_shelf_matches (
                    key_kind TEXT NOT NULL CHECK(key_kind IN ('exact', 'prefix', 'candidate')),
                    match_key TEXT NOT NULL,
                    shelf_provider TEXT NOT NULL DEFAULT 'goodreads' CHECK(length(shelf_provider) > 0),
                    run_id TEXT NOT NULL,
                    candidate_id INTEGER NOT NULL,
                    PRIMARY KEY (key_kind, match_key, shelf_provider, run_id, candidate_id),
                    FOREIGN KEY (run_id, candidate_id)
                        REFERENCES recommendation_evidence_exposures(run_id, candidate_id)
                        ON DELETE CASCADE
                ) WITHOUT ROWID
                """
            )
            con.execute(
                "CREATE TRIGGER IF NOT EXISTS recommendation_exposure_shelf_matches_immutable "
                "BEFORE UPDATE ON recommendation_exposure_shelf_matches "
                "BEGIN SELECT RAISE(ABORT,'recommendation exposure shelf matches are immutable'); END"
            )

        primary_error: BaseException | None = None
        try:
            con.execute("DROP TRIGGER IF EXISTS scoring_batches_immutable")
            con.execute("DROP TRIGGER IF EXISTS recommendation_run_evidence_immutable")
            con.execute(
                "DROP TRIGGER IF EXISTS recommendation_evidence_exposures_immutable"
            )

            for parent_table in rebuilt_parents:
                if parent_table in tables:
                    con.execute(
                        f"UPDATE {parent_table} SET shelf_evidence_indexed = 0 "
                        "WHERE shelf_evidence_indexed != 0"
                    )

            if "scoring_batches" in tables:
                _backfill_scoring_batches(
                    con,
                    identity_cache=identity_cache,
                    page_size=eff_archive_page,
                    flush_match_rows=eff_flush_rows,
                    flush_parent_rows=eff_flush_parents,
                    flush_match_bytes=eff_flush_bytes,
                )

            if "recommendation_run_evidence" in tables:
                _backfill_run_evidence(
                    con,
                    identity_cache=identity_cache,
                    page_size=eff_archive_page,
                    flush_match_rows=eff_flush_rows,
                    flush_parent_rows=eff_flush_parents,
                    flush_match_bytes=eff_flush_bytes,
                )

            if "recommendation_evidence_exposures" in tables:
                _backfill_exposures(
                    con,
                    identity_cache=identity_cache,
                    page_size=eff_exposure_page,
                    flush_match_rows=eff_flush_rows,
                    flush_parent_rows=eff_flush_parents,
                    flush_match_bytes=eff_flush_bytes,
                )
        except BaseException as exc:
            primary_error = exc
            raise
        finally:
            identity_cache.clear()
            for table_name, trigger_sql in (
                (
                    "scoring_batches",
                    "CREATE TRIGGER IF NOT EXISTS scoring_batches_immutable "
                    "BEFORE UPDATE ON scoring_batches "
                    "BEGIN SELECT RAISE(ABORT,'scoring batch evidence is immutable'); END",
                ),
                (
                    "recommendation_run_evidence",
                    "CREATE TRIGGER IF NOT EXISTS recommendation_run_evidence_immutable "
                    "BEFORE UPDATE ON recommendation_run_evidence "
                    "BEGIN SELECT RAISE(ABORT,'recommendation run evidence is immutable'); END",
                ),
                (
                    "recommendation_evidence_exposures",
                    "CREATE TRIGGER IF NOT EXISTS recommendation_evidence_exposures_immutable "
                    "BEFORE UPDATE ON recommendation_evidence_exposures "
                    "BEGIN SELECT RAISE(ABORT,'recommendation evidence exposures are immutable'); END",
                ),
            ):
                if table_name not in tables:
                    continue
                try:
                    con.execute(trigger_sql)
                except sqlite3.Error:
                    if primary_error is None:
                        raise

        if "scoring_batches" in tables:
            con.execute(
                "CREATE INDEX IF NOT EXISTS idx_scoring_batch_shelf_matches_batch "
                "ON scoring_batch_shelf_matches(batch_id)"
            )
            con.execute(
                "CREATE INDEX IF NOT EXISTS idx_scoring_batches_shelf_unindexed "
                "ON scoring_batches(capture_status, id) "
                "WHERE shelf_evidence_indexed = 0"
            )
        if "recommendation_run_evidence" in tables:
            con.execute(
                "CREATE INDEX IF NOT EXISTS idx_recommendation_run_shelf_matches_run "
                "ON recommendation_run_shelf_matches(run_id)"
            )
            con.execute(
                "CREATE INDEX IF NOT EXISTS idx_recommendation_run_evidence_shelf_unindexed "
                "ON recommendation_run_evidence(capture_status, run_id) "
                "WHERE shelf_evidence_indexed = 0"
            )
        if "recommendation_evidence_exposures" in tables:
            con.execute(
                "CREATE INDEX IF NOT EXISTS idx_recommendation_exposure_shelf_matches_exposure "
                "ON recommendation_exposure_shelf_matches(run_id, candidate_id)"
            )
            con.execute(
                "CREATE INDEX IF NOT EXISTS idx_recommendation_evidence_exposures_shelf_unindexed "
                "ON recommendation_evidence_exposures(run_id, candidate_id) "
                "WHERE shelf_evidence_indexed = 0"
            )
    finally:
        con.row_factory = previous_row_factory
