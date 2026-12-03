from afterword_engine.scoring import document
from afterword_engine.subjects import (
    _cached_normalize_subjects,
    normalize_subjects,
    resolve_subject_label,
)


def test_repeated_normalization_returns_an_independent_list():
    subjects = ["Science fiction", "Fantasy"]
    normalized = normalize_subjects(subjects)
    normalized.clear()
    assert normalize_subjects(subjects) == ["Science fiction", "Fantasy"]
    subjects[0] = "Mystery"
    assert normalize_subjects(subjects) == ["Mystery", "Fantasy"]


def test_normalization_cache_retains_a_full_recommendation_pool_for_reuse():
    # Recommendation preparation normalizes the catalog once, then normalizes
    # those same genres again while applying learned features. Keep a pool-sized
    # set of distinct values resident between those passes.
    values = [f"Unique subject {index}" for index in range(1600)]
    _cached_normalize_subjects.cache_clear()
    try:
        first_pass = [normalize_subjects(value) for value in values]
        first_info = _cached_normalize_subjects.cache_info()
        second_pass = [normalize_subjects(value) for value in values]
        second_info = _cached_normalize_subjects.cache_info()

        assert second_pass == first_pass
        assert first_info.misses == len(values)
        assert second_info.hits - first_info.hits == len(values)
        assert second_info.currsize == len(values)
    finally:
        _cached_normalize_subjects.cache_clear()


def test_subjects_drop_catalog_artifacts_and_deduplicate_normalized_labels():
    assert normalize_subjects(
        [
            "Self-confidence",
            " self confidence ",
            "89.70 international relations: general",
            "nyt:paperback_advice=2007-07-28",
            "New York Times bestseller",
            "Open Library Staff Picks",
            "Confiance en soi",
        ]
    ) == [
        "Self-confidence",
        "international relations: general",
        "Confiance en soi",
    ]


def test_subjects_accept_json_and_schema_values_with_a_bounded_label_count():
    assert normalize_subjects(
        '["Fiction", {"name":"Historical fiction"}, "Fantasy", "Mystery", "Romance"]',
        limit=3,
    ) == ["Fiction", "Historical fiction", "Fantasy"]
    assert normalize_subjects("not valid json") == ["not valid json"]


def test_subjects_decode_html_entities_before_stripping_markup_and_deduplicating():
    assert normalize_subjects(
        [
            "Mystery &amp; Detective",
            "Mystery & Detective",
            "&lt;i&gt;Historical Fiction&lt;/i&gt;",
            "Historical fiction",
            "Science &amp;amp; Technology",
        ]
    ) == [
        "Mystery & Detective",
        "Historical Fiction",
        "Science & Technology",
    ]
    assert resolve_subject_label("Mystery &amp; Detective") == "Mystery & Detective"


def test_subjects_split_bisac_category_paths_while_preserving_ratios_and_initialisms():
    assert normalize_subjects(
        [
            "FICTION / Science Fiction / Space Opera",
            "FICTION / Mystery &amp; Detective / General",
            "BIOGRAPHY & AUTOBIOGRAPHY / Historical",
            "Mystery/Thriller",
            "9/11 Attacks",
            "TCP/IP",
        ],
        limit=12,
    ) == [
        "Fiction",
        "Science Fiction",
        "Space Opera",
        "Mystery & Detective",
        "Biography & autobiography",
        "Historical",
        "Mystery",
        "Thriller",
        "9/11 Attacks",
        "TCP/IP",
    ]


def test_subjects_remove_archive_lending_flags_system_tags_and_nyt_charts():
    assert normalize_subjects(
        [
            "In library",
            "Accessible book",
            "Protected DAISY",
            "Borrowable",
            "Books to borrow",
            "Lending library",
            "Internet Archive",
            "Internet Archive Wishlist",
            "OverDrive",
            "Printdisabled",
            "Books for people with print disabilities",
            "Readable",
            "collection:printdisabled",
            "ia:spaceopera00auth",
            "openlibrary:work",
            "https://archive.org/details/example",
            "Hardcover Fiction",
            "Combined Print and E-Book Nonfiction",
            "Combined Print & E-Book Fiction",
            "Trade Fiction Paperback",
            "Children's Middle Grade Hardcover",
            "Advice, How-To & Miscellaneous",
            "Young Adult Hardcover",
            "Space opera",
            "History",
        ],
        limit=12,
    ) == ["Space opera", "History"]


def test_embedding_document_uses_clean_subject_text_not_raw_catalog_fields():
    text = document(
        {
            "title": "A Book",
            "author": "A Writer",
            "description": "A concise description.",
            "genres": '["Fiction", "nyt:paperback_advice=2007-07-28", "89.70 Politics"]',
        }
    )
    assert text == "A Book A Writer A concise description. Subjects: Fiction; Politics"
    assert "2007-07-28" not in text


def test_read_embedding_document_preserves_historical_cache_representation():
    assert document({"title": "A read", "author": "Writer", "rating": 5}) == "A read Writer [] "


def test_subjects_exclude_raw_series_tags_and_extract_series_subjects_separately():
    from afterword_engine.subjects import extract_series_subjects

    raw = [
        "Fantasy",
        "series:Alex_Stern",
        " series:The_Broken_Earth ",
        "nyt:hardcover-fiction=2023-01-29",
        "Dark Academia",
    ]
    assert normalize_subjects(raw) == ["Fantasy", "Dark Academia"]
    assert extract_series_subjects(raw) == ["series:Alex Stern", "series:The Broken Earth"]

    text = document(
        {
            "title": "Hell Bent",
            "author": "Leigh Bardugo",
            "description": "A descent into the underworld.",
            "genres": raw,
        }
    )
    assert "series:" not in text.lower()
    assert "alex_stern" not in text.lower()
    assert "Subjects: Fantasy; Dark Academia" in text


def test_normalization_cache_unifies_limits_json_strings_and_lists_across_large_pools():
    import json

    from afterword_engine.subjects import (
        _normalize_subjects_uncached,
        subject_display_map,
    )

    raw_list = [f"Topic {idx}" for idx in range(15)]
    raw_json = json.dumps(raw_list)
    _cached_normalize_subjects.cache_clear()
    try:
        # JSON string at limit=8 populates both the JSON key and the underlying tuple key at limit=12.
        from_json_8 = normalize_subjects(raw_json, limit=8)
        info_after_json_8 = _cached_normalize_subjects.cache_info()
        assert from_json_8 == [f"Topic {idx}" for idx in range(8)]
        assert info_after_json_8.currsize == 2

        # List and tuple calls across limit=8 and limit=12 hit the shared tuple key with zero new misses.
        from_list_12 = normalize_subjects(raw_list, limit=12)
        from_tuple_8 = normalize_subjects(tuple(raw_list), limit=8)
        from_json_12 = normalize_subjects(raw_json, limit=12)
        from_display = subject_display_map(raw_list, limit=8)
        info_shared = _cached_normalize_subjects.cache_info()

        assert from_list_12 == [f"Topic {idx}" for idx in range(12)]
        assert from_tuple_8 == from_json_8
        assert from_json_12 == from_list_12
        assert from_display["topic 0"] == "Topic 0"
        assert info_shared.misses == info_after_json_8.misses
        assert info_shared.hits - info_after_json_8.hits == 4

        # Returned lists are independent copies that cannot mutate cached tuples.
        from_list_12.append("Mutated")
        from_json_8.clear()
        assert normalize_subjects(raw_list, limit=8) == [f"Topic {idx}" for idx in range(8)]
        assert normalize_subjects(raw_json, limit=12) == [f"Topic {idx}" for idx in range(12)]

        # Limits 13..64 keep exact per-limit caching without truncating at 12.
        from_list_14 = normalize_subjects(raw_list, limit=14)
        info_before_repeat_14 = _cached_normalize_subjects.cache_info()
        assert from_list_14 == [f"Topic {idx}" for idx in range(14)]
        assert normalize_subjects(raw_list, limit=14) == from_list_14
        assert _cached_normalize_subjects.cache_info().hits == info_before_repeat_14.hits + 1

        # A 5,800-item candidate + event pool stays 100% resident across warm passes.
        _cached_normalize_subjects.cache_clear()
        pool_lists = [[f"Pool {i} Genre {g}" for g in range(10)] for i in range(5800)]
        pool_jsons = [json.dumps(items) for items in pool_lists]

        for raw in pool_jsons:
            normalize_subjects(raw, limit=8)
        cold_info = _cached_normalize_subjects.cache_info()

        for raw, parsed in zip(pool_jsons, pool_lists):
            assert normalize_subjects(raw, limit=12) == parsed
            assert normalize_subjects(parsed, limit=8) == parsed[:8]
        warm_info = _cached_normalize_subjects.cache_info()
        assert warm_info.misses == cold_info.misses
        assert warm_info.hits - cold_info.hits == 2 * len(pool_lists)

        # Edge-case fallbacks match _normalize_subjects_uncached without corrupting cache state.
        before_edge_info = _cached_normalize_subjects.cache_info()
        oversized_list = [f"Item {i}" for i in range(130)]
        long_char_list = ["x" * 70 for _ in range(60)]  # > 4,096 total chars
        long_str = json.dumps([f"Long subject entry {i}" for i in range(220)])  # > 4,096 chars
        non_str_list = ["Sci-Fi", {"name": "Cyberpunk"}, 42]

        for edge_val, edge_limit in (
            (raw_list, False),
            (raw_list, True),
            (raw_list, 0),
            (raw_list, -3),
            (raw_list, 65),
            (oversized_list, 8),
            (long_char_list, 8),
            (long_str, 8),
            (non_str_list, 8),
        ):
            assert normalize_subjects(edge_val, limit=edge_limit) == _normalize_subjects_uncached(
                edge_val, limit=edge_limit
            )
        assert _cached_normalize_subjects.cache_info() == before_edge_info

        for malformed_or_mixed_json in (
            "[malformed json",
            json.dumps([f"Many {i}" for i in range(130)]),
            '["Fantasy", {"name": "Urban Fantasy"}]',
        ):
            assert normalize_subjects(malformed_or_mixed_json, limit=8) == _normalize_subjects_uncached(
                malformed_or_mixed_json, limit=8
            )
    finally:
        _cached_normalize_subjects.cache_clear()


def test_normalize_explanation_items_defers_subject_display_map_until_parenthesized_tokens(
    monkeypatch,
):
    from afterword_engine import ranking

    calls: list[tuple[object, int]] = []
    real_display_map = ranking.subject_display_map

    def counting_display_map(value: object, limit: int = 8) -> dict[str, str]:
        calls.append((value, limit))
        return real_display_map(value, limit=limit)

    monkeypatch.setattr(ranking, "subject_display_map", counting_display_map)

    plain = ranking.normalize_explanation_items(
        [
            "Closest highly rated title: Hyperion",
            "From Locus Recommended Reading",
            "Lowered slightly after appearing on several recent days without a decision",
        ],
        genres=["Sci-Fi & Fantasy", "Space Opera"],
        author="Dan Simmons",
    )
    assert plain == [
        "Closest highly rated title: Hyperion",
        "From Locus Recommended Reading",
        "Lowered after appearing on several recent days without a decision",
    ]
    assert calls == []

    with_features = ranking.normalize_explanation_items(
        [
            "Raised using books you saved, imported, or positively rated (author dan simmons, subject sci fi fantasy)",
            "Lowered using books you rejected (subject space opera)",
            "From Locus Recommended Reading",
        ],
        genres=["Sci-Fi & Fantasy", "Space Opera"],
        author="Dan Simmons",
    )
    assert with_features == [
        "Raised using books you shortlisted, added to Librarr, or rated highly (author Dan Simmons, subject Sci-Fi & Fantasy)",
        "From Locus Recommended Reading",
        "Lowered using books you rejected (subject Space Opera)",
    ]
    assert len(calls) == 1

