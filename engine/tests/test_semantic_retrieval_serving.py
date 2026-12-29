"""Single-anchor parity without provider calls or changes to cached text."""
import numpy as np
import pytest

from afterword_engine import main, similar_books
from afterword_engine.database import transaction
from afterword_engine.read_profile import normalized_vector_matrix
from test_coauthor_refresh_regression import _cache_synopsis
from test_similar_books_filter import _insert_candidate, _insert_embedding, _insert_source, _set_embedding_target

TARGET = ("fastembed", "BAAI/bge-small-en-v1.5", 384)
QWEN = ("ollama", "qwen3-embedding:4b", 2560)


def test_hybrid_selection_is_specific_to_model_and_query():
    assert similar_books.uses_hybrid(*QWEN, "candidate", 120)
    assert not similar_books.uses_hybrid(*QWEN, "blend", 120)
    assert not similar_books.uses_hybrid("ollama", QWEN[1], 1024, "read", 120)
    assert not similar_books.uses_hybrid("ollama", "qwen3-embedding:0.6b", 1024, "read", 120)
    assert similar_books.uses_hybrid(*TARGET, "read", 60)
    assert similar_books.uses_hybrid(*TARGET, "candidate", 960)
    assert similar_books.uses_hybrid(*TARGET, "candidate", 4800)
    assert not similar_books.uses_hybrid(*TARGET, "candidate", 4801)
    assert not similar_books.uses_hybrid(*TARGET, "read", 59)
    for kind in ("list", "blend"):
        assert not similar_books.uses_hybrid(*TARGET, kind, 120)
    for backend in (("ollama", TARGET[1], 384), ("fastembed", TARGET[1], 256),
                    ("fastembed", "other", 384)):
        assert not similar_books.uses_hybrid(*backend, "read", 120)


@pytest.mark.parametrize("anchor_type", ["read", "candidate"])
@pytest.mark.parametrize("target", [TARGET, QWEN])
def test_transient_hybrid_matches_formula_and_gates_on_indexed_pool(monkeypatch, anchor_type, target):
    read, synopsis = _cache_synopsis("openlibrary_work")
    monkeypatch.setattr(main.settings, "community_ratings_enabled", False)
    unit = [1.0, *([0.0] * (target[2] - 1))]
    with transaction() as con:
        _set_embedding_target(con, backend=target[0], model=target[1])
        sid = _insert_source(con, "Feed", "https://example.com/catalog")
        if anchor_type == "read":
            anchor = read["id"]
        else:
            anchor = _insert_candidate(
                con, title="Islands", author="Sarah Reese", source_id=sid,
                description=synopsis, score=40,
            )
        _insert_embedding(con, entity_type=anchor_type, entity_id=anchor, vector=unit)
        items, directions = [], []
        for i, cosine in enumerate([.8, .91, *np.linspace(-.6, .6, 58)]):
            title = "Albatross" if i == 0 else f"Vegetable dishes {i}"
            cid = _insert_candidate(
                con, title=title, author=f"Kate {i}", source_id=sid, score=5 if i == 0 else 95,
            )
            vector = [cosine, np.sqrt(1 - cosine**2), *([0.0] * (target[2] - 2))]
            _insert_embedding(con, entity_type="candidate", entity_id=cid, vector=vector)
            directions.append(vector)
            items.append(dict(con.execute("SELECT * FROM candidates WHERE id=?", (cid,)).fetchone()))
        before = list(con.execute("SELECT * FROM embeddings ORDER BY rowid"))

        def search():
            result, meta = main._apply_similarity_filter_in_connection(
                con, items, **{"similar_to_" + anchor_type: anchor},
            )
            assert meta["cache_status"] == "cached" and meta["entity_type"] == anchor_type
            assert synopsis not in str(meta)
            return [r["id"] for r in result]

        result = search()
        seed = dict(con.execute(
            f"SELECT * FROM {'reads' if anchor_type == 'read' else 'candidates'} WHERE id=?", (anchor,),
        ).fetchone())
        if anchor_type == "read":
            seed.update(catalog_subjects=["Science fiction"], catalog_synopsis=synopsis)
        lexical = similar_books.local_similarities([seed], items, None)
        matrix = normalized_vector_matrix(directions)
        cosines = matrix[:, 0].astype(np.float64)
        expected = cosines - .5 * matrix @ matrix.mean(axis=0, dtype=np.float64)
        expected += 8 * np.std(cosines) * np.sqrt(lexical)
        order = sorted(range(len(items)), key=lambda i: (expected[i], items[i]["score"], items[i]["id"]), reverse=True)
        assert result == [items[i]["id"] for i in order]
        assert len(result) == 60 and result[0] == items[0]["id"]
        assert list(con.execute("SELECT * FROM embeddings ORDER BY rowid")) == before
        # One stale item drops the usable pool below the threshold.
        items[-1]["description"] = "A new description"
        shortened = search()
        assert len(shortened) == 59 and shortened[0] == items[1]["id"]
        assert items[-1]["id"] not in shortened
