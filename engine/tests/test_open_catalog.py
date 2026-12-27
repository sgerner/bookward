"""Builder identity, anonymity, cross-catalog transfer, and replay controls."""

import asyncio
from dataclasses import replace
import json
from pathlib import Path
import sys

import numpy as np
import pytest

from afterword_engine import open_catalog
from afterword_engine.config import settings
from afterword_engine.database import connect, initialize, transaction
from afterword_engine.embeddings import LocalHashingEmbedder
from afterword_engine.identity import book_identity
from afterword_engine.open_catalog import CATALOG_SHA256, catalog_key, load_open_catalog, topic_key
from afterword_engine.ranking import rank_candidates
from afterword_engine.scoring import score_all
from afterword_engine.scoring_evidence import load_scoring_batch, replay_scoring_batch

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "scripts"))
import build_open_catalog as builder


def test_catalog_size_aggregate_columns_and_entry_guards():
    catalog = load_open_catalog()
    assert len(catalog.keys) == 625196
    assert len(catalog.keys) == len(set(catalog.works))
    assert np.all(catalog.keys[1:] > catalog.keys[:-1])
    assert catalog.labels.shape == (len(catalog.keys), 6)
    assert catalog.labels.max() < len(catalog.topic_codes) == len(set(catalog.topic_codes))
    assert 0 <= catalog.lengths.min() <= catalog.lengths.max() <= 5
    with np.load(open_catalog._CATALOG_PATH, allow_pickle=False) as archive:
        assert set(archive) == {
            "keys", "works", "requires_id", "labels", "topic_keys", "lengths", "publishers", "links",
        }
        assert all(archive[key].dtype.kind == "u" for key in archive.files)
    for array in (
        catalog.keys, catalog.works, catalog.requires_id, catalog.labels, catalog.lengths,
        catalog.publishers, catalog.links,
    ):
        assert not array.flags.writeable
    assert catalog.links.shape == (3, 2 * 25274)
    assert (catalog.links[0] != catalog.links[1]).all()
    assert catalog.links[0].max() < len(catalog.keys)
    assert 0 < catalog.links[2].min() <= catalog.links[2].max() <= 255
    a, b, weight = (int(k) for k in catalog.links[:, 100])
    assert dict(catalog.neighbors(a))[b] == dict(catalog.neighbors(b))[a] == weight / 255
    book = {"title": "Emma", "author": "Jane Austen"}
    work = catalog.match({**book, "openlibrary_work_id": "OL66513W"})
    assert work and work.labels
    assert catalog.match(book) == (None if catalog.requires_id[work.index] else work)
    assert catalog.match({**book, "openlibrary_work_id": "OL31W"}) is None
    assert catalog.match({**book, "quality_provider": "openlibrary", "quality_work_id": "OL41W"}) is None
    assert catalog.match({**book, "author": "A Different Author"}) is None
    ambiguous = replace(catalog, requires_id=np.ones_like(catalog.requires_id))
    assert ambiguous.match(book) is None
    assert ambiguous.match({**book, "openlibrary_work_id": "OL66513W"}) == work
    assert ambiguous.match({
        **book, "openlibrary_work_id": "OL66513W",
        "quality_provider": "openlibrary", "quality_work_id": "OL41W",
    }) is None


def test_library_index_is_aggregate_readonly_and_cannot_supply_list_ids_or_override_conflicts():
    catalog = load_open_catalog()
    library = catalog.library
    assert len(library.keys) == 366012
    assert library.labels.shape == (366012, 6)
    assert len(library.topic_codes) == 8194 and library.labels.max() < len(library.topic_codes)
    assert np.all(library.keys[1:] > library.keys[:-1])
    assert np.union1d(library.keys, catalog.keys).size == 932042
    assert not library.keys.flags.writeable and not library.labels.flags.writeable
    with np.load(open_catalog._SUBJECTS_PATH, allow_pickle=False) as archive:
        assert set(archive) == {"keys", "labels", "topics", "cue_keys", "cue_labels", "cue_weights"}
        assert all(archive[k].dtype.kind == "u" for k in archive)
    book = {"title": "Pride and Prejudice", "author": "Jane Austen"}
    work = catalog.match(book)
    assert work.index is None and catalog_key("romance") in work.library_topics
    assert replace(catalog, library=None).match(book) is None
    assert not work.labels and not work.publisher and not work.length
    assert catalog.match({
        **book, "openlibrary_work_id": "OL31W", "quality_provider": "openlibrary", "quality_work_id": "OL32W",
    }) is None
    assert len(library.cue_keys) == 22756 and np.all(library.cue_keys[1:] > library.cue_keys[:-1])
    assert library.cue_labels.shape == library.cue_weights.shape == (22756, 4)
    assert 0 < library.cue_labels.max() < len(library.topic_codes)
    assert np.array_equal(library.cue_labels != 0, library.cue_weights > 0)
    assert not any(a.flags.writeable for a in (library.cue_keys, library.cue_labels, library.cue_weights))
    assert not catalog.match(book, infer=True).inferred


def test_catalog_degrades_safely_with_missing_or_corrupt_supplement(tmp_path, monkeypatch):
    damaged = tmp_path / "wrong.npz"
    monkeypatch.setattr(open_catalog, "_SUBJECTS_PATH", damaged)
    try:
        for data in (None, b"broken"):
            if data:
                damaged.write_bytes(data)
            load_open_catalog.cache_clear()
            catalog = load_open_catalog()
            assert catalog.library is None
            assert catalog.match({"title": "Emma", "author": "Jane Austen", "openlibrary_work_id": "OL66513W"})
        monkeypatch.setattr(open_catalog, "_CATALOG_PATH", damaged)
        load_open_catalog.cache_clear()
        assert load_open_catalog() is None
    finally:
        load_open_catalog.cache_clear()


def test_out_of_sample_identity_collision_search_checks_author_aliases_and_redirects(monkeypatch):
    names = {1: "Violet A. Blake", 2: "Violet A Blake"}
    rows = {
        "authors": [
            (None, f"/authors/OL{k}A".encode(), None, None, json.dumps({"name": v}))
            for k, v in names.items()
        ],
        "works": [
            (None, f"/works/OL{k}W".encode(), None, None, json.dumps({
                "title": title,
                "authors": [{"author": {"key": f"/authors/OL{a}A"}}],
            }))
            for k, title, a in [
                (8, "Falling away", 1), (9, "Far away", 1), (10, "Far away", 2), (11, "Falling away", 3),
            ]
        ],
    }
    monkeypatch.setattr(builder, "_rows", lambda _, kind: rows[kind])
    selected = builder._unique({
        8: builder.Work("Falling away", 1, ()),
        9: builder.Work("Far away", 1, ()),
    }, names)
    assert builder._ambiguous(None, selected, names, {10: 9}, {3: 2}) == {selected[8].key}


def test_ambiguous_and_generic_titles_do_not_seed_a_work_key():
    records = {
        8: builder.Work("The Brilliant Moon", 1, ()),
        10: builder.Work("The Brilliant Moon", 2, ()),
        9: builder.Work("A different work", 2, ()),
        11: builder.Work("A third work", 3, ()),
    }
    unique = builder._unique(records, {1: "Violet Blake", 2: "Violet Blake", 3: "Various Authors"})
    assert set(unique) == {9}
    assert unique[9].key == catalog_key(book_identity("A different work", "Violet Blake"))


def test_lists_count_distinct_creators_even_when_interleaved_and_redirected():
    def row(name, *values):
        return (None, f"/people/{name}/lists/OL1L".encode(), None, None,
                json.dumps({"seeds": [f"/works/OL{k}W" for k in values]}).encode())

    records = [row("alice", 1, 2), row("bob", 1, 2), row("alice", 1, 2, 2, 4), row("carol", 1, 3)]
    shelves = list(builder._shelves(records, {4: 2}))
    assert shelves == [[1, 2], [1, 2], [1, 3]]
    assert builder._links(shelves, {1: 0, 2: 1, 3: 2}).shape == (0, 3)
    edges = builder._links([*shelves, [1, 2, 2]], {1: 0, 2: 1, 3: 2})
    assert edges.shape == (1, 3) and edges[:, :2].tolist() == [[0, 1]]
    assert not list(builder._shelves([row("heavy", *range(1, 152)), row("heavy", 1, 2)], {}))


def test_edition_length_needs_independent_consensus_and_publisher_needs_majority():
    work = builder.Work("Example", 1, ())
    work.editions["first"] = (240, "wordsmith")
    assert builder._traits(work, set()) == (0, "wordsmith")
    work.editions["second"] = (245, "other")
    assert builder._traits(work, set()) == (2, "")
    work.editions["third"] = (900, "wordsmith")
    assert builder._traits(work, set()) == (0, "wordsmith")
    assert builder._traits(work, {"third"}) == (2, "")
    assert builder._publisher(["Independently Published"]) == ""


def test_topic_normalization_uses_explicit_audiences_and_filters_stores():
    assert topic_key("Children's Books") == topic_key("Juvenile fiction") != ""
    assert topic_key("Women's Fiction") != topic_key("Women")
    assert topic_key("Science Fiction") != topic_key("Science")
    assert topic_key("Kindle eBooks") == topic_key("Fiction") == topic_key("Kindle Store") == ""


def _read(i, rating, genres=()):
    return {"id": i, "title": f"Work {i}", "author": f"Author {i}", "rating": rating, "catalog_subjects": genres}


def _rank(history, candidate, *, exclude=False, catalog=None, semantic=False):
    return rank_candidates(
        history, [[1.0, 0.0] if b["rating"] <= 2 else [0.0, 1.0] for b in history],
        [candidate], [[1.0, 0.0]], reader_interests=True,
        exact_words=not semantic, semantic_interests=semantic,
        open_catalog=catalog, exclude_candidate_identity=exclude, publication_era=False,
    )[0]


def test_interests_are_bounded_signed_and_abstain_on_negative_text_contradiction():
    space = ["Science fiction"]
    query = {"id": 20, "title": "Enduring", "author": "Unrelated Person", "genres": space}
    reads = [_read(1, 5, space), _read(2, 5, space), _read(3, 1, ["Birds"])]
    positive = _rank(reads, query)["reader_interest"]
    assert 0 < positive["points"] <= 6 and not positive["catalog"]
    assert _rank(reads, query, catalog=load_open_catalog())["reader_interest"] == positive
    familiar = {**query, "author": reads[0]["author"]}
    assert _rank(reads, familiar)["reader_interest"]["points"] == pytest.approx(
        0.4 * positive["points"], abs=0.0001,
    )
    assert "reader_interest" not in _rank(reads, query, semantic=True)
    negatives = [_read(1, 1, space), _read(2, 2, space), _read(3, 5, ["Birds"])]
    caution = _rank(negatives, query)["reader_interest"]
    assert -6 <= caution["points"] < 0
    assert _rank(negatives, familiar)["reader_interest"] == caution
    assert "reader_interest" not in _rank(reads[:1], query)
    all_favorites = [_read(i, 5, space) for i in range(600)]
    assert _rank(all_favorites, query).get("reader_interest", {}).get("points", 0) < positive["points"]


def test_weak_cues_fill_missing_subjects_without_changing_work_identity_or_overriding_metadata():
    catalog = load_open_catalog()
    query = {"id": 40, "title": "A distant dragon", "author": "Example Writer"}
    assert catalog.match(query) is None
    inferred = catalog.match(query, infer=True)
    assert inferred.index is None and not inferred.library_topics and not inferred.labels
    assert catalog_key("fantasy") in dict(inferred.inferred)
    reads = [_read(1, 5, ["Fantasy"]), _read(2, 1, ["Cooking"])]
    match = _rank(reads, query, catalog=catalog)
    assert match["reader_interest"]["inferred"]
    assert any("Possible topic" in item for item in match["explanation"])
    direct = _rank(reads, {**query, "genres": ["Fantasy"]}, catalog=catalog)
    assert "inferred" not in direct["reader_interest"]
    assert 0 < match["reader_interest"]["points"] < direct["reader_interest"]["points"]
    assert "reader_interest" not in _rank(reads, {**query, "genres": ["Travel"]}, catalog=catalog)
    assert "reader_interest" not in _rank(reads, query)
    assert "reader_interest" not in _rank(reads, query, catalog=catalog, semantic=True)
    unknown = {**query, "rating": 5}
    query = {"id": 41, "title": "Spire", "author": "Other Writer", "genres": ["Fantasy"]}
    signal = _rank([unknown, *reads], query, catalog=catalog)["reader_interest"]
    assert signal["inferred"] and signal["library"]
    # Removing the only inferred read must also remove its provenance.
    target = {**query, "title": unknown["title"], "author": unknown["author"]}
    scored = _rank([unknown, *reads], target, catalog=catalog, exclude=True)
    assert scored["reader_interest"] == _rank(reads, target, catalog=catalog)["reader_interest"]
    assert "inferred" not in scored["reader_interest"]


def test_no_store_signal_or_conflicting_history_leak():
    store = ["Kindle eBooks", "Kindle Store"]
    reads = [_read(1, 5, store), _read(2, 4, store), _read(3, 1)]
    query = {"id": 50, "title": "Enduring", "author": "Green Blue", "genres": store}
    actual = _rank(reads, query)
    assert "reader_interest" not in actual
    assert not any("Kindle" in r for r in actual["explanation"])
    reads[0]["catalog_subjects"] = ["Ancient history"]
    query["genres"] = ["Ancient history"]
    original = _rank(reads, query)
    for rating in (1, 3, 5):
        entry = {**query, "rating": rating}
        omitted = _rank([*reads, entry], query, exclude=True)
        assert omitted["reader_interest"] == original["reader_interest"]
        assert omitted["score"] == original["score"]


def test_catalog_transfers_missing_subjects_with_no_live_lookup_or_identity_override():
    # A missing-catalog fallback cannot itself add these subjects.
    read = {
        "id": 1, "title": "The Hobbit", "author": "J.R.R. Tolkien", "rating": 5,
        "openlibrary_work_id": "OL27482W",
    }
    history = [read, _read(2, 2)]
    query = {"id": 42, "title": "Spire", "author": "Unrelated Person", "genres": ["Fantasy"]}
    catalog = load_open_catalog()
    result = _rank(history, query, catalog=catalog)
    assert result["reader_interest"]["catalog"] and result["reader_interest"]["points"] > 0
    assert "reader_interest" not in _rank(history, query)
    conflict = [{**read, "openlibrary_work_id": "OL12345W"}, history[1]]
    assert "reader_interest" not in _rank(conflict, query, catalog=catalog)


@pytest.mark.parametrize("book, subject, library", [
    (("The Hobbit", "J.R.R. Tolkien", 5, "OL27482W"), "Fantasy", False),
    (("Pride and Prejudice", "Jane Austen", 5, ""), "Romance", True),
])
def test_archived_context_replays_without_catalog_and_restores_v5(monkeypatch, book, subject, library):
    initialize()
    with transaction() as con:
        con.execute("DELETE FROM candidates")
        con.execute("DELETE FROM reads")
        con.executemany(
            "INSERT INTO reads(title,author,rating,openlibrary_work_id,source) VALUES(?,?,?,?,'test')",
            [book, ("Another Book", "Someone Else", 1, "")],
        )
        source = con.execute("SELECT id FROM sources WHERE url='builtin://upcoming'").fetchone()[0]
        cid = con.execute(
            "INSERT INTO candidates(title,author,genres,status,normalized_key,source_id) "
            "VALUES('Spire','Unrelated Person',?,'new','spire',?)", (json.dumps([subject]), source),
        ).lastrowid
        con.execute("UPDATE candidate_quality SET quality_status='accepted',quality_score=1")
    assert asyncio.run(score_all(embedder=LocalHashingEmbedder())) == 1
    with connect() as con:
        key = con.execute("SELECT score_batch_id FROM candidates WHERE id=?", (cid,)).fetchone()[0]
        batch = load_scoring_batch(con, key)
    decision = batch["decision"]
    assert decision["candidate_inputs"][0]["reader_interest"]["points"] > 0
    assert decision["policy"]["open_catalog_sha256"] == CATALOG_SHA256
    assert decision["policy"]["library_subjects_sha256"] == (open_catalog.SUBJECTS_SHA256 if library else None)
    availability = decision["policy"]["reference_availability"]
    assert availability["enabled"] is True
    assert availability["open_catalog_sha256"] == CATALOG_SHA256
    assert availability["library_subjects_sha256"] == open_catalog.SUBJECTS_SHA256
    assert availability["reader_model_sha256"]
    assert decision["policy"]["reader_model_sha256"] is None  # two reads cannot activate it
    monkeypatch.setattr(settings, "community_ratings_enabled", False)
    monkeypatch.setattr(open_catalog, "load_open_catalog", lambda: pytest.fail("replay opened the catalog"))
    replay = replay_scoring_batch(batch, compare_v5=True)
    assert replay["verification"]["matches_archived"]
    assert replay["v5_base_scores"][cid] < replay["candidate_outputs"][0]["base_score"]
