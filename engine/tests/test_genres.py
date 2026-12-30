import json

import pytest
from fastapi.testclient import TestClient

from afterword_engine import profiles
from afterword_engine.database import initialize, transaction
from afterword_engine.genres import genre_groups
from afterword_engine.main import _distinct_genres, app
from afterword_engine.recommendation_filters import _matches_recommendation_filter
from auth_helpers import authenticated_headers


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


def test_filter_multi_genre_intersection_over_raw_and_curated_labels():
    scifi_mystery = {"genres": '["Science Fiction", "Mystery", "Space Opera"]'}
    scifi_only = {"genres": '["Science Fiction", "Space Opera"]'}
    scifi_mystery_horror = {"genres": '["Science Fiction", "Mystery", "Horror"]'}

    assert _matches_recommendation_filter(
        scifi_mystery, genres=["Science Fiction", "Mystery"]
    )
    assert not _matches_recommendation_filter(
        scifi_only, genres=["Science Fiction", "Mystery"]
    )
    # Curated group: labels and mixed curated + raw labels intersect properly.
    assert _matches_recommendation_filter(
        scifi_mystery,
        genres=["group:Science fiction", "group:Mystery & thriller"],
    )
    assert not _matches_recommendation_filter(
        scifi_only,
        genres=["group:Science fiction", "group:Mystery & thriller"],
    )
    assert _matches_recommendation_filter(
        scifi_mystery,
        genres=["group:Science fiction", "space opera"],
    )
    # Legacy single genre merges with genres sequence.
    assert _matches_recommendation_filter(
        scifi_mystery,
        genre="group:Science fiction",
        genres=["group:Mystery & thriller"],
    )
    assert not _matches_recommendation_filter(
        scifi_only,
        genre="group:Science fiction",
        genres=["group:Mystery & thriller"],
    )
    # Combined with exclude_genres.
    assert not _matches_recommendation_filter(
        scifi_mystery_horror,
        genres=["group:Science fiction", "group:Mystery & thriller"],
        exclude_genres=["group:Horror"],
    )


def test_recommendations_api_multi_genre_intersection_and_validation():
    initialize(seed_demo=False)
    profiles.initialize_auth()
    headers = authenticated_headers()

    with transaction() as con:
        src_id = int(
            con.execute(
                "INSERT INTO sources(name, url, kind, enabled) VALUES(?, ?, 'web', 1)",
                ("Genre Test Feed", "https://example.com/genres"),
            ).lastrowid
        )
        books = [
            ("Sci-Fi Mystery", "Author A", ["Science Fiction", "Mystery"], 95.0),
            ("Sci-Fi Only", "Author B", ["Science Fiction"], 92.0),
            ("Mystery Only", "Author C", ["Mystery"], 90.0),
            (
                "Sci-Fi Mystery Horror",
                "Author D",
                ["Science Fiction", "Mystery", "Horror"],
                88.0,
            ),
        ]
        for title, author, genres, score in books:
            cand_id = int(
                con.execute(
                    "INSERT INTO candidates("
                    "title, author, description, genres, score, status, source_id, normalized_key"
                    ") VALUES(?, ?, ?, ?, ?, 'recommended', ?, ?)",
                    (
                        title,
                        author,
                        f"Synopsis for {title}",
                        json.dumps(genres),
                        score,
                        src_id,
                        f"{title.lower()}::{author.lower()}",
                    ),
                ).lastrowid
            )
            con.execute(
                "UPDATE candidate_quality SET quality_status='accepted' WHERE candidate_id=?",
                (cand_id,),
            )

    with TestClient(app, headers=headers) as client:
        single_resp = client.get(
            "/api/recommendations?status=recommended&genre=group:Science+fiction"
        )
        assert single_resp.status_code == 200
        assert {item["title"] for item in single_resp.json()} == {
            "Sci-Fi Mystery",
            "Sci-Fi Only",
            "Sci-Fi Mystery Horror",
        }

        multi_resp = client.get(
            "/api/recommendations?status=recommended"
            "&genre=group:Science+fiction&genre=group:Mystery+%26+thriller&genre=group:science+fiction"
        )
        assert multi_resp.status_code == 200
        assert {item["title"] for item in multi_resp.json()} == {
            "Sci-Fi Mystery",
            "Sci-Fi Mystery Horror",
        }

        with_exclude_resp = client.get(
            "/api/recommendations?status=recommended"
            "&genre=group:Science+fiction&genre=group:Mystery+%26+thriller&exclude_genre=group:Horror"
        )
        assert with_exclude_resp.status_code == 200
        assert [item["title"] for item in with_exclude_resp.json()] == ["Sci-Fi Mystery"]

        too_many_query = "&".join(f"genre=Genre+{idx}" for idx in range(21))
        too_many_resp = client.get(f"/api/recommendations?status=recommended&{too_many_query}")
        assert too_many_resp.status_code == 400

        too_long_resp = client.get(
            f"/api/recommendations?status=recommended&genre={'x' * 101}"
        )
        assert too_long_resp.status_code == 400

