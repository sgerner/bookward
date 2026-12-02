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
