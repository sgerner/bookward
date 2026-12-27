import pytest

from afterword_engine.genres import genre_groups
from afterword_engine.main import _distinct_genres
from afterword_engine.recommendation_filters import _matches_recommendation_filter


def names(*subjects: str) -> set[str]:
    return {value.removeprefix("group:") for value in genre_groups(subjects)}


@pytest.mark.parametrize(
    ("subjects", "expected"),
    [
        (("Science Fiction",), {"Science fiction"}),
        (("Fiction, science fiction, general",), {"Science fiction"}),
        (("Sci-Fi & Fantasy",), {"Science fiction", "Fantasy"}),
        (("Sci Fi & Fantasy", "Fantasy"), {"Fantasy"}),
        (("Fiction",), {"General fiction"}),
        (("Speculative Fiction",), {"Science fiction", "Fantasy"}),
        (("Speculative Fiction", "Science Fiction"), {"Science fiction"}),
        (("Nonfiction",), {"Nonfiction"}),
        (("Romans, nouvelles",), set()),
        (("Historical fiction",), {"Historical fiction"}),
        (("History",), {"History"}),
        (("English literature, history and criticism",), set()),
        (("Social science",), {"Politics & society"}),
        (("Juvenile nonfiction",), {"Children's", "Nonfiction"}),
        # Subjects of a novel do not make it a nonfiction book.
        (("Fiction", "Psychology", "World history"), {"General fiction"}),
        (("Romance", "History"), {"Romance"}),
        (("Fiction", "Nonfiction", "Business"), {"Nonfiction", "Business & money"}),
        (("genre:litrpg", "genre:science fiction"), {"Science fiction"}),
        (("award:hugo_award=1966", "serie:A_Mystery", "New York Times reviewed"), set()),
    ],
)
def test_genre_groups(subjects, expected):
    assert names(*subjects) == expected


def test_filter_matches_curated_genre_and_keeps_raw_values_exact():
    book = {"genres": '["Fiction, science fiction, general", "Space warfare"]'}

    assert _matches_recommendation_filter(book, genre="group:Science fiction")
    assert not _matches_recommendation_filter(book, exclude_genres=["group:science fiction"])
    assert _matches_recommendation_filter(book, genre="space warfare")
    # A raw value saved before the curated list keeps its exact meaning.
    assert not _matches_recommendation_filter(book, genre="science fiction")


def test_filter_reads_subjects_past_the_displayed_eight():
    subjects = [f"subject {index}" for index in range(8)] + ["Fantasy"]

    assert _matches_recommendation_filter(
        {"genres": subjects[:8], "_raw_genres": subjects}, genre="group:Fantasy"
    )


def test_distinct_genres_prefers_precomputed_groups_then_raw_genres_then_json_genres():
    truncated_subjects = ["Fiction"] + [f"subject {index}" for index in range(1, 8)]
    full_subjects = [*truncated_subjects, "Science fiction"]

    assert _distinct_genres(
        [
            {
                "genres": truncated_subjects,
                "_raw_genres": full_subjects,
                "genre_groups": ["group:Science fiction"],
            }
        ]
    ) == ["group:Science fiction"]

    # An empty precomputed list is authoritative and does not fall back to truncated genres.
    assert (
        _distinct_genres(
            [
                {
                    "genres": truncated_subjects,
                    "_raw_genres": full_subjects,
                    "genre_groups": [],
                }
            ]
        )
        == []
    )

    # Without precomputed genre_groups, _raw_genres is used when it is a list.
    assert _distinct_genres(
        [
            {
                "genres": truncated_subjects,
                "_raw_genres": full_subjects,
            }
        ]
    ) == ["group:Science fiction"]

    # Non-list _raw_genres and raw DB rows without _raw_genres fall back to parsed JSON genres.
    assert _distinct_genres(
        [
            {
                "genres": '["Fiction", "Mystery"]',
                "_raw_genres": "not-a-list",
            },
            {
                "genres": '["History"]',
            },
        ]
    ) == ["group:History", "group:Mystery & thriller"]
