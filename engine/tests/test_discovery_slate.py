import json
from pathlib import Path

from fastapi.testclient import TestClient

from auth_helpers import authenticated_headers

from afterword_engine.config import settings
from afterword_engine.database import initialize, row, transaction
from afterword_engine import discovery_slate
from afterword_engine.discovery_slate import diversify_discovery_slate
from afterword_engine.main import app, tracked_recommendations


def book(candidate_id, author, score):
    return {"id": candidate_id, "title": f"Book {candidate_id}", "author": author, "score": score}


def test_third_author_repeat_uses_close_candidate_with_bounded_displacement():
    recommendations = [
        book(1, "Niche author", 100),
        book(2, "Niche author", 99),
        book(3, "Niche author", 98),
        book(4, "Different author", 97),
        book(5, "Tail author", 40),
    ]

    ranked, diagnostics = diversify_discovery_slate(recommendations, slate_size=4)

    assert [item["id"] for item in ranked] == [1, 2, 4, 3, 5]
    assert [item["score"] for item in ranked] == [100, 99, 97, 98, 40]
    assert diagnostics["policy_version"] == "discovery-slate-v4"
    assert diagnostics["applied"] is True
    assert diagnostics["author_repeat_swaps"] == 1
    assert diagnostics["similarity_swaps"] == 0
    assert diagnostics["max_displacement"] == 6
    assert ranked[2]["explanation"] == [
        "Moved up for variety so one author does not crowd your top picks"
    ]
    assert "explanation" not in ranked[0]
    assert "explanation" not in ranked[3]
    # The input and its tail are never mutated or reordered.
    assert [item["id"] for item in recommendations] == [1, 2, 3, 4, 5]
    assert all("explanation" not in item for item in recommendations)


def test_low_scoring_alternative_does_not_suppress_niche_author_depth():
    recommendations = [
        book(1, "Niche author", 100),
        book(2, "Niche author", 99),
        book(3, "Niche author", 98),
        book(4, "Different author", 50),
    ]

    ranked, diagnostics = diversify_discovery_slate(recommendations)

    assert [item["id"] for item in ranked] == [1, 2, 3, 4]
    assert diagnostics["applied"] is False


def test_near_duplicate_swaps_only_when_score_floor_and_local_bound_allow_it():
    recommendations = [
        book(1, "One", 100),
        book(2, "Two", 99),
        book(3, "Three", 97),
        book(4, "Four", 96),
        book(5, "Five", 94),
    ]
    vectors = {
        1: [1.0, 0.0],
        2: [0.995, 0.1],
        3: [0.0, 1.0],
        4: [0.0, -1.0],
        5: [-1.0, 0.0],
    }

    ranked, diagnostics = diversify_discovery_slate(
        recommendations, vectors, slate_size=2
    )
    assert [item["id"] for item in ranked] == [1, 3, 2, 4, 5]
    assert diagnostics["similarity_swaps"] == 1
    assert ranked[1]["explanation"] == [
        "Moved up for variety alongside closely related books in your top picks"
    ]
    assert "explanation" not in ranked[2]

    # Cosine ~0.80 (>= 0.75 default near-duplicate threshold) also swaps and appends variety note.
    moderate_dup_vectors = {
        1: [1.0, 0.0],
        2: [0.8, 0.6],
        3: [0.0, 1.0],
        4: [0.0, -1.0],
        5: [-1.0, 0.0],
    }
    moderate_ranked, moderate_diag = diversify_discovery_slate(
        recommendations, moderate_dup_vectors, slate_size=2
    )
    assert [item["id"] for item in moderate_ranked] == [1, 3, 2, 4, 5]
    assert moderate_diag["similarity_swaps"] == 1
    assert moderate_ranked[1]["explanation"] == [
        "Moved up for variety alongside closely related books in your top picks"
    ]

    bounded, bounded_diagnostics = diversify_discovery_slate(
        recommendations, vectors, slate_size=4, max_displacement=1
    )
    assert [item["id"] for item in bounded] == [1, 3, 2, 4, 5]
    assert bounded_diagnostics["similarity_swaps"] == 1
    original_position = {item["id"]: position for position, item in enumerate(recommendations)}
    assert all(
        abs(position - original_position[item["id"]]) <= 1
        for position, item in enumerate(bounded[:4])
    )

    unchanged, unchanged_diagnostics = diversify_discovery_slate(
        recommendations,
        vectors,
        slate_size=4,
        max_displacement=1,
        max_score_sacrifice=1,
    )
    assert [item["id"] for item in unchanged] == [1, 2, 3, 4, 5]
    assert unchanged_diagnostics["applied"] is False


def test_candidate_vectors_are_normalized_once_per_slate(monkeypatch):
    recommendations = [
        book(1, "Repeated author", 100),
        book(2, "Repeated author", 99),
        book(3, "Repeated author", 98),
    ]
    vectors = {1: [1.0, 0.0], 2: [0.0, 1.0], 3: [-1.0, 0.0]}
    original_norm = discovery_slate.np.linalg.norm
    calls = 0

    def count_norm(value):
        nonlocal calls
        calls += 1
        return original_norm(value)

    monkeypatch.setattr(discovery_slate.np.linalg, "norm", count_norm)
    diversify_discovery_slate(recommendations, vectors, slate_size=3)

    assert calls == len(vectors)


def test_close_candidate_from_later_rank_can_enter_visible_slate():
    recommendations = [
        book(1, "One", 100),
        book(2, "Two", 99),
        book(3, "Three", 98),
        book(4, "Four", 97),
        book(5, "Five", 96),
    ]
    vectors = {
        1: [1.0, 0.0],
        2: [0.995, 0.1],
        3: [0.999, 0.01],
        4: [0.0, 1.0],
        5: [0.0, -1.0],
    }

    ranked, diagnostics = diversify_discovery_slate(
        recommendations, vectors, slate_size=2, max_displacement=2
    )
    assert [item["id"] for item in ranked] == [1, 4, 3, 2, 5]
    assert diagnostics["similarity_swaps"] == 1
    assert diagnostics["reordered_items"] == 1


def test_diversity_layer_is_deterministic_before_paginated_responses(tmp_path: Path, monkeypatch):
    monkeypatch.setattr(settings, "db", str(tmp_path / "discovery-slate.db"))
    monkeypatch.setattr(settings, "exploration_enabled", False)
    initialize()
    with transaction() as con:
        source_id = con.execute(
            "SELECT id FROM sources WHERE is_default=1 LIMIT 1"
        ).fetchone()[0]
        con.execute("UPDATE candidates SET status='rejected'")
        ids = []
        records = [
            ("Series book one", "Series Author", 100),
            ("Series book two", "Series Author", 99),
            ("Series book three", "Series Author", 98),
            ("Other book one", "Other Author One", 97),
            ("Other book two", "Other Author Two", 96),
            ("Other book three", "Other Author Three", 95),
            ("Other book four", "Other Author Four", 94),
            ("Other book five", "Other Author Five", 93),
            ("Other book six", "Other Author Six", 92),
        ]
        for title, author, score in records:
            candidate_id = con.execute(
                "INSERT INTO candidates(title,author,score,status,source_id,normalized_key) "
                "VALUES(?,?,?,'recommended',?,?)",
                (title, author, score, source_id, f"slate test {title.casefold()}"),
            ).lastrowid
            con.execute(
                "UPDATE candidate_quality SET quality_status='accepted',metadata_confidence=1 "
                "WHERE candidate_id=?",
                (candidate_id,),
            )
            ids.append(candidate_id)

    vectors = {candidate_id: [0.0] * 9 for candidate_id in ids}
    for position, candidate_id in enumerate(ids):
        vectors[candidate_id][position] = 1.0
    monkeypatch.setattr(
        "afterword_engine.main.load_cached_candidate_vectors",
        lambda items, connection=None: vectors,
    )

    full, full_run_id = tracked_recommendations(status="recommended", limit=20)
    repeated, _ = tracked_recommendations(status="recommended", limit=20)
    first_page, _ = tracked_recommendations(status="recommended", limit=4, offset=0)
    second_page, _ = tracked_recommendations(status="recommended", limit=4, offset=4)

    full_ids = [item["id"] for item in full]
    assert full_ids == [item["id"] for item in repeated]
    assert [item["id"] for item in first_page] == full_ids[:4]
    assert [item["id"] for item in second_page] == full_ids[4:8]
    assert full_ids[2] == ids[3]
    assert full_ids[3] == ids[4]

    with TestClient(app, headers=authenticated_headers()) as client:
        api_first = client.get("/api/recommendations?status=recommended&limit=4&offset=0")
        api_second = client.get("/api/recommendations?status=recommended&limit=4&offset=4")
    assert api_first.status_code == api_second.status_code == 200
    assert [item["id"] for item in api_first.json()] == full_ids[:4]
    assert [item["id"] for item in api_second.json()] == full_ids[4:8]
    assert api_first.headers["x-bookward-recommendation-run"]
    assert api_second.headers["x-bookward-recommendation-run"]

    run = row(
        "SELECT policy_version,metadata FROM recommendation_runs WHERE id=?",
        (full_run_id,),
    )
    metadata = json.loads(run["metadata"])
    assert run["policy_version"] == "rating-kernel-recency-era-confidence-interaction-installation-slate-v4"
    assert metadata["discovery_slate"]["policy_version"] == "discovery-slate-v4"
    assert metadata["discovery_slate"]["author_repeat_swaps"] > 0
    assert "Series Author" not in json.dumps(metadata["discovery_slate"])


def test_slate_caps_contributors_across_initials_suffixes_role_notes_and_coauthors():
    recommendations = [
        book(1, "N. K. Jemisin (Goodreads Author)", 100.0),
        book(2, "Kurt Vonnegut III", 99.5),
        book(3, "N.K. Jemisin & Mac Walters", 99.0),
        book(4, "Kurt Vonnegut, Jr. (Author)", 98.5),
        book(5, "Ursula K. Le Guin", 98.0),
        book(6, "Octavia E. Butler", 97.5),
        book(7, "Fran Wilde with N. K. Jemisin, Jr.", 97.0),
        book(8, "Kurt Vonnegut", 96.5),
        {
            **book(9, "Ted Chiang", 96.0),
            "explanation": [
                "Closest highly rated title: Stories of Your Life and Others",
                "From Speculative Feed",
                "Reduced: catalog details are sparse",
            ],
        },
        book(10, "Susanna Clarke", 95.5),
    ]

    ranked, diagnostics = diversify_discovery_slate(recommendations)
    top_eight = ranked[:8]

    from afterword_engine.identity import book_row_author_identity_keys

    contributor_counts: dict[str, int] = {}
    for item in top_eight:
        for key in book_row_author_identity_keys(item):
            contributor_counts[key] = contributor_counts.get(key, 0) + 1

    assert contributor_counts["nk jemisin"] == 2
    assert contributor_counts["kurt vonnegut"] == 2
    assert all(count <= 2 for count in contributor_counts.values())
    assert diagnostics["applied"] is True
    assert diagnostics["author_repeat_swaps"] >= 2

    promoted_chiang = next(item for item in top_eight if item["id"] == 9)
    assert promoted_chiang["explanation"] == [
        "Closest highly rated title: Stories of Your Life and Others",
        "From Speculative Feed",
        "Moved up for variety so one author does not crowd your top picks",
        "Reduced: catalog details are sparse",
    ]


def test_placeholder_and_empty_authors_never_collide_as_repeats():
    recommendations = [
        book(1, "Unknown author", 100.0),
        book(2, "Unknown author", 99.5),
        book(3, "Unknown author", 99.0),
        book(4, "Various", 98.5),
        book(5, "Various", 98.0),
        book(6, "Various", 97.5),
        book(7, "", 97.0),
        book(8, "", 96.5),
        book(9, "Distinct Author", 96.0),
    ]

    ranked, diagnostics = diversify_discovery_slate(recommendations)

    assert [item["id"] for item in ranked] == [1, 2, 3, 4, 5, 6, 7, 8, 9]
    assert diagnostics["applied"] is False
    assert diagnostics["author_repeat_swaps"] == 0


def test_mixed_coauthor_identities_skip_saturated_partner_and_reuse_identity_cache(monkeypatch):
    from afterword_engine import identity as identity_mod

    identity_mod._cached_book_author_identity_keys.cache_clear()
    uncached_calls = 0
    orig_uncached = identity_mod._book_author_identity_keys_uncached

    def counting_uncached(*values):
        nonlocal uncached_calls
        uncached_calls += 1
        return orig_uncached(*values)

    monkeypatch.setattr(
        identity_mod, "_book_author_identity_keys_uncached", counting_uncached
    )

    recommendations = [
        book(1, "A. B. Meridian (Goodreads Author)", 100.0),
        book(2, "C. D. Relay & A.B. Meridian", 99.5),
        book(3, "C.D. Relay (Author)", 99.0),
        book(4, "U. V. Anchor", 98.8),
        book(5, "W. X. Harbor", 98.6),
        book(6, "Y. Z. Beacon", 98.4),
        # Slot 7 (index 6) overflows "ab meridian" (already 2 in slots 1..2).
        book(7, "A. B. Meridian, Jr. with E. F. Beacon", 98.2),
        # Slot 8 (index 7) does NOT mention Meridian, so naive primary-only or single-key
        # checks might promote it into slot 7, but its co-author "cd relay" already has 2 books!
        book(8, "G. H. Prism & C. D. Relay", 98.0),
        # Tied-score valid candidates: nearest/earliest (id=9) must win slot 7, and id=10 wins slot 8.
        book(9, "H. J. Solis", 97.0),
        book(10, "K. L. Vance with M. N. Tor", 97.0),
        book(11, "P. Q. Arden", 96.5),
    ]

    ranked_first, diag_first = diversify_discovery_slate(recommendations)
    first_misses = uncached_calls
    ranked_second, diag_second = diversify_discovery_slate(recommendations)

    # Every unique contributor string tuple was parsed once on the cold call and
    # served 100% from #459's _cached_book_author_identity_keys on the warm call.
    assert first_misses == len(recommendations)
    assert uncached_calls == first_misses
    assert identity_mod._cached_book_author_identity_keys.cache_info().hits >= len(
        recommendations
    )

    assert [item["id"] for item in ranked_first] == [
        item["id"] for item in ranked_second
    ]
    assert diag_first == diag_second
    # Slot 7 promotes id=9 (skipping saturated co-author id=8), slot 8 promotes id=10,
    # and v4 continues past slot 8 to promote distinct author id=11 ahead of evicted repeats.
    assert [item["id"] for item in ranked_first[:8]] == [1, 2, 3, 4, 5, 6, 9, 10]
    assert [item["id"] for item in ranked_first[8:]] == [11, 7, 8]

    original_pos = {item["id"]: idx for idx, item in enumerate(recommendations)}
    for idx, item in enumerate(ranked_first[:8]):
        assert abs(idx - original_pos[item["id"]]) <= discovery_slate.MAX_DISPLACEMENT

    contributor_counts: dict[str, int] = {}
    for item in ranked_first[:8]:
        for key in identity_mod.book_row_author_identity_keys(item):
            contributor_counts[key] = contributor_counts.get(key, 0) + 1
    assert contributor_counts["ab meridian"] == 2
    assert contributor_counts["cd relay"] == 2
    assert all(count <= 2 for count in contributor_counts.values())


def test_shared_translator_narrator_or_editor_never_triggers_author_repeat_swaps_for_distinct_authors():
    shared_secondary_slate = [
        book(1, "Homer, Emily Wilson (Translator)", 95.0),
        book(2, "Euripides, Emily Wilson (Translator)", 94.5),
        book(3, "Sophocles, Emily Wilson (Translator)", 94.0),
        book(4, "Elena Ferrante, Edoardo Ballerini (Narrator)", 93.5),
        book(5, "Karl Ove Knausgaard, Edoardo Ballerini (Narrator)", 93.0),
        book(6, "Jess Walter, Edoardo Ballerini (Narrator)", 92.5),
        book(7, "Kelly Link, Ellen Datlow (Editor)", 92.0),
        book(8, "Ted Chiang, Ellen Datlow (Editor)", 91.5),
        book(9, "Carmen Maria Machado, Ellen Datlow (Editor)", 91.0),
    ]
    diversified, diagnostics = diversify_discovery_slate(shared_secondary_slate)
    assert diagnostics["author_repeat_swaps"] == 0
    assert diagnostics["similarity_swaps"] == 0
    assert diagnostics["applied"] is False
    assert [item["id"] for item in diversified] == [
        item["id"] for item in shared_secondary_slate
    ]
    for item in diversified:
        assert not any(
            "Moved up for variety" in line for line in (item.get("explanation") or [])
        )

    # Works with NO primary author still cap repeats using role-stripped secondary credits,
    # while legacy_author_keys=True remains intact for archived v1 slate replay.
    editor_only_anthologies = [
        book(10, "Ellen Datlow (Editor)", 95.0),
        book(11, "Ellen Datlow (Editor)", 94.5),
        book(12, "Ellen Datlow (Editor)", 94.0),
        book(13, "Gardner Dozois (Editor)", 93.5),
    ]
    anthology_diversified, anthology_diag = diversify_discovery_slate(
        editor_only_anthologies, slate_size=4
    )
    assert anthology_diag["author_repeat_swaps"] == 1
    assert [item["id"] for item in anthology_diversified] == [10, 11, 13, 12]

    _, legacy_diag = diversify_discovery_slate(
        editor_only_anthologies, slate_size=4, legacy_author_keys=True
    )
    assert legacy_diag["policy_version"] == "discovery-slate-v1"

def test_slate_caps_mixed_accented_bylines_retains_mononyms_and_ignores_non_author_roles():
    recommendations = [
        book(1, "José Saramago", 100.0),
        book(2, "Homer, Emily Wilson (Translator)", 99.6),
        book(3, "Jose Saramago, Giovanni Pontiero (Translator)", 99.2),
        book(4, "Homer & Robert Fagles (Translator)", 98.8),
        # Distinct authors sharing the same Narrator / Translator / Editor / Foreword credits
        # must NOT be treated as author repeats!
        book(5, "Octavia E. Butler, Bahni Turpin (Narrator)", 98.4),
        book(6, "N. K. Jemisin, Bahni Turpin (Narrator)", 98.0),
        # Slot 7 (index 6) overflows José/Jose Saramago across mixed accents.
        book(7, "José Saramago (Goodreads Author), Bahni Turpin (Narrator)", 97.6),
        # Slot 8 (index 7) overflows mononym Homer alongside non-author credit.
        book(8, "Homer, Bernard Knox (Introduction)", 97.2),
        book(9, "Ursula K. Le Guin, Bahni Turpin [Narrator]", 96.8),
        book(10, "Stanisław Lem, Emily Wilson (Editor), Neil Gaiman (Foreword)", 96.4),
    ]

    ranked, diagnostics = diversify_discovery_slate(recommendations, slate_size=8)

    top_eight_ids = [item["id"] for item in ranked[:8]]
    # Books 5, 6, 9, 10 all occupy top 8 without false narrator/editor swaps, while
    # 3rd Saramago (id=7) and 3rd Homer (id=8) are pushed out of the top 8!
    assert top_eight_ids == [1, 2, 3, 4, 5, 6, 9, 10]
    assert [item["id"] for item in ranked[8:]] == [7, 8]
    assert diagnostics["policy_version"] == "discovery-slate-v4"
    assert diagnostics["applied"] is True
    assert diagnostics["author_repeat_swaps"] == 2


def test_author_search_exempts_matched_contributors_while_retaining_unfiltered_and_genre_swaps(
    tmp_path: Path, monkeypatch
):
    monkeypatch.setattr(settings, "db", str(tmp_path / "author-search-slate.db"))
    monkeypatch.setattr(settings, "exploration_enabled", False)
    initialize()
    author_slate = [
        book(1, "Iain M. Banks (Goodreads Author)", 99.0),
        book(2, "Iain M. Banks", 98.5),
        book(3, "Iain M. Banks & Coauthor", 98.0),
        book(4, "Iain M. Banks, Jr.", 97.5),
        book(5, "Distinct Author One", 97.2),
        book(6, "Distinct Author Two", 97.0),
    ]
    unfiltered_out, unfiltered_diag = diversify_discovery_slate(author_slate)
    assert unfiltered_diag["author_repeat_swaps"] == 2
    assert [item["id"] for item in unfiltered_out[:4]] == [1, 2, 5, 6]

    for query in ("Banks", "Iain M. Banks", "iain banks"):
        searched_out, searched_diag = diversify_discovery_slate(
            author_slate, search=query
        )
        assert searched_diag["author_repeat_swaps"] == 0
        assert [item["id"] for item in searched_out] == [1, 2, 3, 4, 5, 6]
        for item in searched_out:
            assert not any("Moved up for variety" in line for line in item.get("explanation", []))

    # Non-matching topic search still enforces MAX_BOOKS_PER_AUTHOR.
    topic_out, topic_diag = diversify_discovery_slate(author_slate, search="culture")
    assert topic_diag["author_repeat_swaps"] == 2
    assert [item["id"] for item in topic_out[:4]] == [1, 2, 5, 6]

    # End-to-end serving: author search keeps all 4 books in descending score order,
    # whereas genre-only and unfiltered requests apply diversity swaps.
    with transaction() as con:
        source_id = con.execute(
            "SELECT id FROM sources WHERE is_default=1 LIMIT 1"
        ).fetchone()[0]
        con.execute("UPDATE candidates SET status='rejected'")
        seeded = [
            ("Consider Phlebas", "Iain M. Banks", 99.0, ["Space Opera"]),
            ("The Player of Games", "Iain M. Banks", 98.5, ["Space Opera"]),
            ("Use of Weapons", "Iain M. Banks", 98.0, ["Space Opera"]),
            ("Excession", "Iain M. Banks", 97.5, ["Space Opera"]),
            ("House of Suns", "Alastair Reynolds", 97.0, ["Space Opera"]),
            ("A Fire Upon the Deep", "Vernor Vinge", 96.5, ["Space Opera"]),
        ]
        seeded_ids = []
        for idx, (title, author, score, genres) in enumerate(seeded, start=1):
            cid = con.execute(
                "INSERT INTO candidates(title,author,score,status,source_id,genres,normalized_key) "
                "VALUES(?,?,?,'recommended',?,?,?)",
                (title, author, score, source_id, json.dumps(genres), f"banks-e2e-{idx}"),
            ).lastrowid
            con.execute(
                "UPDATE candidate_quality SET quality_status='accepted',metadata_confidence=1 "
                "WHERE candidate_id=?",
                (cid,),
            )
            seeded_ids.append(cid)

    vectors = {cid: [0.0] * len(seeded_ids) for cid in seeded_ids}
    for pos, cid in enumerate(seeded_ids):
        vectors[cid][pos] = 1.0
    monkeypatch.setattr(
        "afterword_engine.main.load_cached_candidate_vectors",
        lambda items, connection=None: vectors,
    )

    with TestClient(app, headers=authenticated_headers()) as client:
        author_res = client.get(
            "/api/recommendations",
            params={"status": "recommended", "search": "Banks", "limit": 6},
        )
        assert author_res.status_code == 200
        assert [item["id"] for item in author_res.json()] == seeded_ids[:4]
        assert [item["score"] for item in author_res.json()] == [99.0, 98.5, 98.0, 97.5]
        for item in author_res.json():
            assert not any("Moved up for variety" in line for line in item["explanation"])

        genre_res = client.get(
            "/api/recommendations",
            params={"status": "recommended", "genre": "Space Opera", "limit": 6},
        )
        assert genre_res.status_code == 200
        assert [item["id"] for item in genre_res.json()[:4]] == [
            seeded_ids[0],
            seeded_ids[1],
            seeded_ids[4],
            seeded_ids[5],
        ]


def test_six_book_author_cluster_on_page_one_reduces_to_at_most_two():
    recommendations = [
        book(1, "Cluster Author", 100.0),
        book(2, "Cluster Author", 99.5),
        book(3, "Cluster Author", 99.0),
        book(4, "Cluster Author", 98.5),
        book(5, "Cluster Author", 98.0),
        book(6, "Cluster Author", 97.5),
        book(7, "Distinct Author One", 97.0),
        book(8, "Distinct Author Two", 96.5),
        book(9, "Distinct Author Three", 96.0),
        book(10, "Distinct Author Four", 95.5),
        book(11, "Distinct Author Five", 95.0),
        book(12, "Distinct Author Six", 94.5),
    ]

    ranked, diagnostics = diversify_discovery_slate(recommendations)

    page_one = ranked[:8]
    cluster_on_page_one = [item for item in page_one if item["author"] == "Cluster Author"]
    assert len(cluster_on_page_one) <= 2
    assert diagnostics["policy_version"] == "discovery-slate-v4"
    assert diagnostics["max_displacement"] == 6
    assert diagnostics["author_repeat_swaps"] >= 4

    original_positions = {item["id"]: idx for idx, item in enumerate(recommendations)}
    original_scores = {item["id"]: item["score"] for item in recommendations}
    for idx, item in enumerate(ranked):
        assert abs(idx - original_positions[item["id"]]) <= 6
        assert item["score"] == original_scores[item["id"]]


def test_multipage_v4_reevaluates_evicted_page_one_repeats_on_page_two():
    recommendations = [
        book(1, "Repeat Author", 100.0),
        book(2, "Repeat Author", 99.6),
        book(3, "Author C", 99.2),
        book(4, "Author D", 98.8),
        book(5, "Author E", 98.4),
        book(6, "Repeat Author", 98.0),
        book(7, "Repeat Author", 97.6),
        book(8, "Author F", 97.2),
        book(9, "Author G", 96.8),
        book(10, "Author H", 96.4),
        book(11, "Author I", 96.0),
        book(12, "Author J", 95.6),
        book(13, "Author K", 95.2),
        book(14, "Author L", 94.8),
        book(15, "Author M", 94.4),
        book(16, "Author N", 94.0),
    ]

    ranked, diagnostics = diversify_discovery_slate(recommendations)

    # Page 1 caps Repeat Author at 2.
    assert sum(item["author"] == "Repeat Author" for item in ranked[:8]) == 2
    # Page 2 does not start with an unexamined consecutive block of evicted page-one repeats.
    assert not (
        ranked[8]["author"] == "Repeat Author" and ranked[9]["author"] == "Repeat Author"
    )
    assert diagnostics["slate_size"] == len(recommendations)
    assert diagnostics["window_size"] == 8

    original_positions = {item["id"]: idx for idx, item in enumerate(recommendations)}
    for idx, item in enumerate(ranked):
        assert abs(idx - original_positions[item["id"]]) <= 6

    # Trailing 8-slot window allows at most 2 books by Repeat Author in every 8-item window.
    for start in range(len(ranked) - 7):
        window = ranked[start : start + 8]
        assert sum(item["author"] == "Repeat Author" for item in window) <= 2


def test_series_cap_volume_normalization_and_search_exemption():
    recommendations = [
        {**book(1, "Author One", 100.0), "series_label": "Dune #1"},
        {**book(2, "Author Two", 99.5), "series_label": "Dune #2"},
        {**book(3, "Author Three", 99.0), "series_label": "Dune #3"},
        {**book(4, "Author Four", 98.5), "series_label": "Foundation #1"},
        {**book(5, "Author Five", 98.0), "series_label": "Culture #1"},
        {**book(6, "Author Six", 97.5), "series_label": None},
    ]

    ranked, diagnostics = diversify_discovery_slate(recommendations)

    assert [item["id"] for item in ranked[:4]] == [1, 4, 5, 6]
    assert diagnostics["series_repeat_swaps"] == 3
    assert any(
        "one series does not crowd" in line
        for line in ranked[1].get("explanation", [])
    )

    # Search matching the series exempts that series from series-cap swaps.
    searched, searched_diag = diversify_discovery_slate(recommendations, search="Dune")
    assert [item["id"] for item in searched] == [1, 2, 3, 4, 5, 6]
    assert searched_diag["series_repeat_swaps"] == 0

    # Non-matching search still enforces series cap.
    topic_out, topic_diag = diversify_discovery_slate(recommendations, search="politics")
    assert topic_diag["series_repeat_swaps"] == 3
    assert [item["id"] for item in topic_out[:4]] == [1, 4, 5, 6]

    # Generic volume-only badges never collide as the same series.
    volume_only = [
        {**book(10, "Author A", 100.0), "series_label": "Book 1"},
        {**book(11, "Author B", 99.5), "series_label": "Book 1"},
        {**book(12, "Author C", 99.0), "series_label": "Vol. 2"},
        {**book(13, "Author D", 98.5), "series_label": "Vol. 2"},
    ]
    vol_ranked, vol_diag = diversify_discovery_slate(volume_only)
    assert [item["id"] for item in vol_ranked] == [10, 11, 12, 13]
    assert vol_diag["series_repeat_swaps"] == 0


def test_source_cap_diversifies_single_source_blocks_without_spurious_swaps():
    recommendations = [
        {**book(1, "Author 1", 100.0), "source_id": 10},
        {**book(2, "Author 2", 99.5), "source_id": 10},
        {**book(3, "Author 3", 99.0), "source_id": 10},
        {**book(4, "Author 4", 98.5), "source_id": 10},
        {**book(5, "Author 5", 98.0), "source_id": 10},
        {**book(6, "Author 6", 97.5), "source_id": 20},
        {**book(7, "Author 7", 97.0), "source_id": 30},
        {**book(8, "Author 8", 96.5), "source_id": 40},
    ]

    ranked, diagnostics = diversify_discovery_slate(recommendations)

    assert sum(item["source_id"] == 10 for item in ranked[:6]) == 3
    assert [item["id"] for item in ranked[:6]] == [1, 2, 3, 6, 7, 8]
    assert diagnostics["source_repeat_swaps"] == 3
    assert any(
        "across recommendation sources" in line
        for line in ranked[3].get("explanation", [])
    )

    # A single-source pool never performs pointless swaps.
    same_source = [
        {**book(idx, f"Author {idx}", 100.0 - idx * 0.2), "source_id": 10}
        for idx in range(1, 7)
    ]
    same_ranked, same_diag = diversify_discovery_slate(same_source)
    assert [item["id"] for item in same_ranked] == [1, 2, 3, 4, 5, 6]
    assert same_diag["applied"] is False
    assert same_diag["source_repeat_swaps"] == 0


def test_end_to_end_series_hydration_and_v4_decision_evidence_replay(
    tmp_path: Path, monkeypatch
):
    from afterword_engine.database import connect
    from afterword_engine.decision_evidence import (
        load_decision_evidence,
        verify_decision_evidence_replay,
    )

    monkeypatch.setattr(settings, "db", str(tmp_path / "slate-v4-e2e.db"))
    monkeypatch.setattr(settings, "exploration_enabled", False)
    initialize()

    with transaction() as con:
        source_one = con.execute(
            "SELECT id FROM sources WHERE is_default=1 LIMIT 1"
        ).fetchone()[0]
        source_two = con.execute(
            "INSERT INTO sources(name, url, kind, enabled) VALUES('Alt Feed', 'https://example.invalid/alt.xml', 'rss', 1)"
        ).lastrowid
        con.execute("UPDATE candidates SET status='rejected'")
        seeded = [
            ("Dune (Dune #1)", "Frank Herbert", 100.0, source_one),
            ("Dune Messiah (Dune #2)", "Frank Herbert", 99.5, source_one),
            ("Children of Dune (Dune #3)", "Brian Herbert", 99.0, source_one),
            ("Left Hand of Darkness", "Ursula K. Le Guin", 98.5, source_one),
            ("Parable of the Sower", "Octavia E. Butler", 98.0, source_two),
            ("Piranesi", "Susanna Clarke", 97.5, source_two),
            ("Stories of Your Life", "Ted Chiang", 97.0, source_two),
            ("A Memory Called Empire", "Arkady Martine", 96.5, source_two),
        ]
        ids = []
        for idx, (title, author, score, src) in enumerate(seeded, start=1):
            cid = con.execute(
                "INSERT INTO candidates(title,author,score,status,source_id,normalized_key) "
                "VALUES(?,?,?,'recommended',?,?)",
                (title, author, score, src, f"v4-e2e-{idx}"),
            ).lastrowid
            con.execute(
                "UPDATE candidate_quality SET quality_status='accepted',metadata_confidence=1 "
                "WHERE candidate_id=?",
                (cid,),
            )
            ids.append(cid)

    vectors = {cid: [0.0] * len(ids) for cid in ids}
    for pos, cid in enumerate(ids):
        vectors[cid][pos] = 1.0
    monkeypatch.setattr(
        "afterword_engine.main.load_cached_candidate_vectors",
        lambda items, connection=None: vectors,
    )

    full, run_id = tracked_recommendations(status="recommended", limit=20)
    page_one, _ = tracked_recommendations(status="recommended", limit=4, offset=0)
    page_two, _ = tracked_recommendations(status="recommended", limit=4, offset=4)

    full_ids = [item["id"] for item in full]
    assert [item["id"] for item in page_one] == full_ids[:4]
    assert [item["id"] for item in page_two] == full_ids[4:8]
    # Series hydration ran before diversification, pushing Dune #2 out of slot 1.
    assert full_ids[0] == ids[0]
    assert full_ids[1] != ids[1]

    with connect() as con:
        evidence = load_decision_evidence(con, run_id)
    assert evidence is not None
    assert evidence["decision"]["policy"]["discovery_slate"]["policy_version"] == "discovery-slate-v4"
    assert evidence["decision"]["policy"]["discovery_slate"]["series_repeat_swaps"] >= 1
    assert any(
        item.get("series_label") == "Dune #1"
        for item in evidence["decision"]["pools"]["base"]
    )
    replay = verify_decision_evidence_replay(evidence)
    assert replay["matches_archived"] is True

    # Verify archived discovery-slate-v3 snapshot still replays identically.
    import copy

    v3_decision = copy.deepcopy(evidence["decision"])
    v3_decision["policy"]["discovery_slate"]["policy_version"] = "discovery-slate-v3"
    v3_decision["policy"]["discovery_slate"]["max_displacement"] = 3
    v3_decision["policy"]["discovery_slate"]["slate_size"] = 8
    v3_rec = [
        dict(item)
        for item in v3_decision["pools"]["personalized"]
        if item.get("status") == "recommended"
    ]
    v3_final, v3_diag = diversify_discovery_slate(v3_rec, vectors, v3_slate_policy=True)
    assert v3_diag["policy_version"] == "discovery-slate-v3"
    assert v3_diag["series_repeat_swaps"] == 0
    assert v3_diag["source_repeat_swaps"] == 0
    v3_decision["pools"]["final"] = v3_final + [
        item for item in v3_decision["pools"]["personalized"] if item.get("status") != "recommended"
    ]
    v3_replay = verify_decision_evidence_replay({**evidence, "decision": v3_decision})
    assert v3_replay["matches_archived"] is True




def test_v4_decision_record_with_hydrated_series_labels_replays_same_order(
    tmp_path: Path, monkeypatch
):
    import copy

    from afterword_engine.database import connect
    from afterword_engine.decision_evidence import (
        load_decision_evidence,
        replay_decision_evidence,
    )

    monkeypatch.setattr(settings, "db", str(tmp_path / "slate-v4-replay.db"))
    monkeypatch.setattr(settings, "exploration_enabled", False)
    initialize()

    with transaction() as con:
        source_id = con.execute(
            "SELECT id FROM sources WHERE is_default=1 LIMIT 1"
        ).fetchone()[0]
        con.execute("UPDATE candidates SET status='rejected'")
        seeded = [
            ("Dune (Dune #1)", "Frank Herbert", 100.0),
            ("Dune Messiah (Dune #2)", "Frank Herbert", 99.5),
            ("Children of Dune (Dune #3)", "Brian Herbert", 99.0),
            ("Left Hand of Darkness", "Ursula K. Le Guin", 98.5),
            ("Parable of the Sower", "Octavia E. Butler", 98.0),
            ("Piranesi", "Susanna Clarke", 97.5),
        ]
        ids = []
        for idx, (title, author, score) in enumerate(seeded, start=1):
            cid = con.execute(
                "INSERT INTO candidates(title,author,score,status,source_id,normalized_key) "
                "VALUES(?,?,?,'recommended',?,?)",
                (title, author, score, source_id, f"v4-replay-{idx}"),
            ).lastrowid
            con.execute(
                "UPDATE candidate_quality SET quality_status='accepted',metadata_confidence=1 "
                "WHERE candidate_id=?",
                (cid,),
            )
            ids.append(cid)

    vectors = {cid: [0.0] * len(ids) for cid in ids}
    for pos, cid in enumerate(ids):
        vectors[cid][pos] = 1.0
    monkeypatch.setattr(
        "afterword_engine.main.load_cached_candidate_vectors",
        lambda items, connection=None: vectors,
    )

    served, run_id = tracked_recommendations(status="recommended", limit=20)
    served_ids = [item["id"] for item in served]

    with connect() as con:
        evidence = load_decision_evidence(con, run_id)
    assert evidence is not None
    decision = evidence["decision"]
    assert decision["policy"]["discovery_slate"]["policy_version"] == "discovery-slate-v4"

    # Every recommended item in the stored base pool carries its hydrated series label.
    base = decision["pools"]["base"]
    assert all("series_label" in item for item in base if item["status"] == "recommended")
    assert {i["id"]: i["series_label"] for i in base}[ids[0]] == "Dune #1"

    replay = replay_decision_evidence(evidence)
    assert replay["verification"]["matches_archived"] is True
    replayed_ids = [item["id"] for item in replay["pools"]["final"]]
    assert replayed_ids[: len(served_ids)] == served_ids

    # Without the stored series labels the slate would order differently, so replay
    # depends on the hydrated labels being persisted.
    stripped = copy.deepcopy(evidence)
    for item in stripped["decision"]["pools"]["base"]:
        item.pop("series_label", None)
    stripped_ids = [
        item["id"] for item in replay_decision_evidence(stripped)["pools"]["final"]
    ]
    assert stripped_ids != served_ids


def _reference_diversify_discovery_slate(
    recommendations,
    candidate_vectors=None,
    *,
    slate_size=None,
    window_size=discovery_slate.DEFAULT_WINDOW_SIZE,
    max_displacement=None,
    max_score_sacrifice=discovery_slate.MAX_SCORE_SACRIFICE,
    legacy_author_keys=False,
    v2_author_keys=False,
    v3_slate_policy=False,
    search=None,
):
    """Straightforward linear-scan reference implementation for equivalence testing."""
    is_legacy = legacy_author_keys or v2_author_keys or v3_slate_policy
    items = [dict(item) for item in recommendations]
    author_sets = discovery_slate._resolve_slate_contributor_keys(
        items,
        legacy_author_keys=legacy_author_keys,
        v2_author_keys=v2_author_keys,
    )
    exempt_authors = discovery_slate._matched_search_contributor_keys(
        items, author_sets, search, legacy_author_keys=legacy_author_keys
    )
    enforce_series_and_source = not is_legacy
    series_keys = (
        [discovery_slate._series_key(item) for item in items]
        if enforce_series_and_source
        else [""] * len(items)
    )
    source_keys = (
        [discovery_slate._source_key(item) for item in items]
        if enforce_series_and_source
        else [""] * len(items)
    )
    exempt_series = (
        discovery_slate._matched_search_series_keys(series_keys, search)
        if enforce_series_and_source
        else frozenset()
    )
    original_positions = list(range(len(items)))
    if slate_size is None:
        effective_slate_size = (
            min(discovery_slate.DEFAULT_SLATE_SIZE, len(items))
            if is_legacy
            else len(items)
        )
    else:
        effective_slate_size = min(int(slate_size), len(items))
    effective_window_size = int(window_size)
    effective_max_displacement = (
        (
            discovery_slate.LEGACY_MAX_DISPLACEMENT
            if is_legacy
            else discovery_slate.MAX_DISPLACEMENT
        )
        if max_displacement is None
        else int(max_displacement)
    )
    vectors = candidate_vectors or {}
    normalized_vectors = {}
    active_policy_version = (
        discovery_slate.LEGACY_POLICY_VERSION
        if legacy_author_keys
        else discovery_slate.V2_POLICY_VERSION
        if v2_author_keys
        else discovery_slate.V3_POLICY_VERSION
        if v3_slate_policy
        else discovery_slate.POLICY_VERSION
    )
    diagnostics = discovery_slate.empty_diagnostics(
        "no_qualifying_swaps", policy_version=active_policy_version
    )
    diagnostics.update(
        {
            "slate_size": effective_slate_size,
            "window_size": effective_window_size,
            "max_displacement": effective_max_displacement,
            "max_score_sacrifice": float(max_score_sacrifice),
        }
    )

    def ref_redundancy(idx, w_items, w_authors, w_series, w_sources):
        cand_authors = author_sets[idx]
        author_overflow = int(
            any(
                ak not in exempt_authors
                and sum(ak in a for a in w_authors) >= discovery_slate.MAX_BOOKS_PER_AUTHOR
                for ak in cand_authors
            )
        )
        similar_pairs = sum(
            (
                sim := discovery_slate._similarity(
                    items[idx], other, vectors, normalized_vectors
                )
            )
            is not None
            and sim >= discovery_slate.NEAR_DUPLICATE_COSINE
            for other in w_items
        )
        series_overflow = 0
        source_overflow = 0
        if enforce_series_and_source:
            cs = series_keys[idx]
            if cs and cs not in exempt_series:
                series_overflow = int(
                    sum(k == cs for k in w_series) >= discovery_slate.MAX_BOOKS_PER_SERIES
                )
            csrc = source_keys[idx]
            if csrc:
                source_overflow = int(
                    sum(k == csrc for k in w_sources) >= discovery_slate.MAX_BOOKS_PER_SOURCE
                )
        return author_overflow, int(similar_pairs), series_overflow, source_overflow

    author_swaps = similarity_swaps = series_swaps = source_swaps = 0
    for position in range(effective_slate_size):
        window_start = 0 if is_legacy else max(0, position - effective_window_size)
        w_items = items[window_start:position]
        w_authors = author_sets[window_start:position]
        w_series = series_keys[window_start:position]
        w_sources = source_keys[window_start:position]
        cur_red = ref_redundancy(position, w_items, w_authors, w_series, w_sources)
        cur_cost = sum(cur_red)
        if cur_cost == 0:
            continue
        cur_score = discovery_slate._score(items[position])
        best = None
        last_pos = min(len(items) - 1, position + effective_max_displacement)
        for cand_pos in range(position + 1, last_pos + 1):
            moved_forward = original_positions[cand_pos]
            moved_back = original_positions[position]
            if abs(moved_forward - position) > effective_max_displacement:
                continue
            pairwise_ok = abs(moved_back - cand_pos) <= effective_max_displacement
            use_shift = False
            if not pairwise_ok:
                if is_legacy:
                    continue
                if not all(
                    abs(original_positions[i] - (i + 1)) <= effective_max_displacement
                    for i in range(position, cand_pos)
                ):
                    continue
                use_shift = True
            cand_score = discovery_slate._score(items[cand_pos])
            if cand_score < cur_score - float(max_score_sacrifice):
                continue
            cand_red = ref_redundancy(cand_pos, w_items, w_authors, w_series, w_sources)
            cand_cost = sum(cand_red)
            if cand_cost >= cur_cost:
                continue
            key = (cand_cost, -cand_score, cand_pos - position, moved_forward)
            if best is None or key < best[0]:
                best = (key, cand_pos, cand_red, use_shift)
        if best is None:
            continue
        _, cand_pos, cand_red, use_shift = best
        a_red = cur_red[0] > cand_red[0]
        sim_red = cur_red[1] > cand_red[1]
        ser_red = cur_red[2] > cand_red[2]
        src_red = cur_red[3] > cand_red[3]
        author_swaps += int(a_red)
        similarity_swaps += int(sim_red)
        series_swaps += int(ser_red)
        source_swaps += int(src_red)
        if use_shift:
            for seq in (items, author_sets, series_keys, source_keys, original_positions):
                discovery_slate._rotate_right(seq, position, cand_pos)
        else:
            for seq in (items, author_sets, series_keys, source_keys, original_positions):
                seq[position], seq[cand_pos] = seq[cand_pos], seq[position]
        promoted = items[position]
        existing = promoted.get("explanation")
        exp_list = list(existing) if isinstance(existing, list) else []
        if a_red and not sim_red and not ser_red and not src_red:
            reason = "Moved up for variety so one author does not crowd your top picks"
        elif ser_red and not a_red and not sim_red and not src_red:
            reason = "Moved up for variety so one series does not crowd your recommendations"
        elif src_red and not a_red and not sim_red and not ser_red:
            reason = "Moved up for variety across recommendation sources"
        else:
            reason = "Moved up for variety alongside closely related books in your top picks"
        if reason not in exp_list:
            promoted["explanation"] = discovery_slate._insert_variety_explanation(
                exp_list, reason, legacy_append=legacy_author_keys
            )

    reordered = sum(
        original_positions[p] != p for p in range(effective_slate_size)
    )
    diagnostics.update(
        {
            "applied": reordered > 0,
            "reason": "bounded_swaps" if reordered else "no_qualifying_swaps",
            "author_repeat_swaps": author_swaps,
            "similarity_swaps": similarity_swaps,
            "series_repeat_swaps": series_swaps,
            "source_repeat_swaps": source_swaps,
            "reordered_items": reordered,
        }
    )
    return items, diagnostics


def test_optimized_v4_and_legacy_match_reference_across_diverse_inputs():
    import numpy as np

    rng = np.random.default_rng(12345)

    # 1. Multi-source pool with dense author, series, source, and near-duplicate conflicts
    #    that trigger swaps, right-rotations (shifts), and tie-breaking.
    multi_source = []
    multi_vectors = {}
    base_dirs = [rng.standard_normal(16).astype(np.float32) for _ in range(8)]
    for i in range(60):
        multi_source.append(
            {
                "id": i + 1,
                "title": f"Book {i + 1}",
                "author": f"Author {i % 7}" if i % 4 != 0 else f"Author {i % 7} & Coauthor {i % 5}",
                "score": 100.0 - (i // 3) * 0.4,
                "source_id": 10 if i % 5 < 3 else 20 + (i % 3),
                "series_label": f"Saga {i % 6} #{(i % 4) + 1}" if i % 3 == 0 else None,
                "explanation": [f"Match {i}", "Reduced: sparse metadata"] if i % 5 == 0 else [],
            }
        )
        # Create intentional near-duplicates for every 4th item.
        if i % 4 == 1:
            multi_vectors[i + 1] = base_dirs[i % len(base_dirs)] + rng.normal(
                0, 0.05, size=16
            ).astype(np.float32)
        else:
            multi_vectors[i + 1] = base_dirs[i % len(base_dirs)]

    for kwargs in (
        {},
        {"window_size": 4},
        {"window_size": 0},
        {"slate_size": 12},
        {"search": "Author 1"},
        {"search": "Saga 0"},
        {"legacy_author_keys": True},
        {"v2_author_keys": True},
        {"v3_slate_policy": True},
        {"v3_slate_policy": True, "window_size": 0},
    ):
        actual_items, actual_diag = diversify_discovery_slate(
            multi_source, multi_vectors, **kwargs
        )
        ref_items, ref_diag = _reference_diversify_discovery_slate(
            multi_source, multi_vectors, **kwargs
        )
        assert actual_items == ref_items, f"Item mismatch for kwargs={kwargs}"
        assert actual_diag == ref_diag, f"Diagnostic mismatch for kwargs={kwargs}"

    # 2. Single-source pool with mixed author repeats and near-duplicates.
    single_source = [
        {
            "id": i + 1,
            "title": f"Single Source {i + 1}",
            "author": f"Author {i % 6}",
            "score": 100.0 - i * 0.1,
            "source_id": 99,
            "series_label": f"Chronicle {i % 5} #{(i % 3) + 1}" if i % 4 == 0 else None,
        }
        for i in range(40)
    ]
    single_vectors = {
        i + 1: base_dirs[i % 4] + rng.normal(0, 0.03, size=16).astype(np.float32)
        for i in range(40)
    }
    actual_single, actual_single_diag = diversify_discovery_slate(
        single_source, single_vectors
    )
    ref_single, ref_single_diag = _reference_diversify_discovery_slate(
        single_source, single_vectors
    )
    assert actual_single == ref_single
    assert actual_single_diag == ref_single_diag

    # 3. Mixed-dimension, missing, zero, non-finite, and duplicate-ID vectors.
    mixed_items = [
        {**book(1, "A1", 100.0), "source_id": 1},
        {**book(2, "A2", 99.5), "source_id": 1},
        {**book(3, "A3", 99.0), "source_id": 2},
        {**book(4, "A4", 98.5), "source_id": 2},
        {**book(5, "A5", 98.0), "source_id": 3},
        {**book(6, "A6", 97.5), "source_id": 3},
        {**book(7, "A7", 97.0), "source_id": 4},
        {**book(8, "A8", 96.5), "source_id": 4},
        {**book(9, "A9", 96.0), "source_id": 5},
        {**book(10, "A10", 95.5), "source_id": 5},
        {"id": "bad-id", "title": "Invalid ID", "author": "A11", "score": 95.0, "source_id": 6},
        {**book(2, "A12", 94.5), "source_id": 6},  # duplicate ID
    ]
    mixed_vectors = {
        1: [1.0, 0.0],
        2: [0.99, 0.05],  # 2D near-dup of 1
        3: [1.0, 0.0, 0.0],  # 3D triggers mixed-dimension fallback
        4: [0.98, 0.1, 0.0],  # 3D near-dup of 3
        5: [0.0, 0.0, 0.0],  # zero norm -> None
        6: [float("nan"), 1.0],  # non-finite -> None
        7: [float("inf"), 0.0],  # non-finite -> None
        # 8 is intentionally missing
        9: [0.0, 1.0],  # 2D orthogonal to 1
        10: [0.0, 0.0, 1.0],  # 3D orthogonal to 3
    }
    actual_mixed, actual_mixed_diag = diversify_discovery_slate(
        mixed_items, mixed_vectors, window_size=5
    )
    ref_mixed, ref_mixed_diag = _reference_diversify_discovery_slate(
        mixed_items, mixed_vectors, window_size=5
    )
    assert actual_mixed == ref_mixed
    assert actual_mixed_diag == ref_mixed_diag
    assert actual_mixed_diag["similarity_swaps"] >= 1


def test_lazy_vector_normalization_skips_untouched_tail_and_zero_window(monkeypatch):
    recommendations = [
        {**book(i, f"Author {i}", 100.0 - i * 0.5), "source_id": (i % 5) + 1}
        for i in range(1, 21)
    ]
    vectors = {i: [1.0 if i % 2 else 0.0, 0.0 if i % 2 else 1.0] for i in range(1, 21)}
    original_norm = discovery_slate.np.linalg.norm
    calls = 0

    def count_norm(value):
        nonlocal calls
        calls += 1
        return original_norm(value)

    monkeypatch.setattr(discovery_slate.np.linalg, "norm", count_norm)

    # window_size=0 under v4 never builds a window, so zero vectors are normalized.
    ranked_zero, diag_zero = diversify_discovery_slate(
        recommendations, vectors, window_size=0
    )
    assert [item["id"] for item in ranked_zero] == list(range(1, 21))
    assert diag_zero["applied"] is False
    assert calls == 0

    # Bounded slate_size=4 leaves the far tail untouched and unnormalized.
    diversify_discovery_slate(recommendations, vectors, slate_size=4)
    assert calls < len(vectors)
    assert calls <= 10


def test_single_source_lookahead_prunes_vector_similarity(monkeypatch):
    recommendations = [
        {**book(i, f"Distinct Author {i}", 100.0 - i * 0.05), "source_id": 1}
        for i in range(1, 31)
    ]
    vectors = {i: [0.0] * 30 for i in range(1, 31)}
    for i in range(1, 31):
        vectors[i][i - 1] = 1.0

    orig_count_similar = discovery_slate._WindowVectors.count_similar
    sim_calls = 0

    def tracked_count_similar(self, vec):
        nonlocal sim_calls
        sim_calls += 1
        return orig_count_similar(self, vec)

    monkeypatch.setattr(
        discovery_slate._WindowVectors, "count_similar", tracked_count_similar
    )

    ranked, diagnostics = diversify_discovery_slate(recommendations, vectors)

    assert [item["id"] for item in ranked] == list(range(1, 31))
    assert diagnostics["applied"] is False
    # Only one similarity check per non-zero position (29 total); all lookahead
    # candidates are pruned by O(1) metadata cost (source_overflow == 1 >= current_cost).
    assert sim_calls == len(recommendations) - 1


def test_large_pool_v4_benchmark_and_invariants():
    import time
    import numpy as np

    rng = np.random.default_rng(7)
    n = 1000
    dim = 128
    vectors = {i + 1: rng.standard_normal(dim).astype(np.float32) for i in range(n)}

    for single_source in (True, False):
        pool = [
            {
                "id": i + 1,
                "title": f"Book {i + 1}",
                "author": f"Author {i % 120}",
                "score": 100.0 - i * 0.01,
                "source_id": 1 if single_source else (i % 5) + 1,
                "series_label": f"Series {i % 40} #{(i % 4) + 1}" if i % 5 == 0 else None,
            }
            for i in range(n)
        ]
        t0 = time.perf_counter()
        ranked, diag = diversify_discovery_slate(pool, vectors)
        elapsed = time.perf_counter() - t0

        assert len(ranked) == n
        assert diag["policy_version"] == "discovery-slate-v4"
        assert diag["slate_size"] == n
        assert elapsed < 1.0, f"Expected <1.0s for N={n} (single_source={single_source}), took {elapsed:.3f}s"

        original_pos = {item["id"]: idx for idx, item in enumerate(pool)}
        for idx, item in enumerate(ranked):
            assert abs(idx - original_pos[item["id"]]) <= discovery_slate.MAX_DISPLACEMENT

