from fastapi.testclient import TestClient

from afterword_engine.config import settings
from afterword_engine.database import initialize, transaction
from afterword_engine.main import app
from auth_helpers import authenticated_headers


def test_check_book_scores_ephemerally_without_saving_candidate(tmp_path, monkeypatch):
    monkeypatch.setattr(settings, "db", str(tmp_path / "afterword.db"))
    initialize(seed_demo=False)

    async def fake_enrich(items, **_kwargs):
        return [
            {
                **item,
                "description": "A gripping space opera set on a desert planet.",
                "genres": ["science fiction", "space opera"],
            }
            for item in items
        ]

    monkeypatch.setattr("afterword_engine.ingestion.enrich_book_metadata", fake_enrich)

    with TestClient(app, headers=authenticated_headers()) as client:
        with transaction() as con:
            con.execute(
                """INSERT INTO reads(title, author, rating, source)
                VALUES(?, ?, ?, 'manual')""",
                ("Dune", "Frank Herbert", 5),
            )

        resp = client.post(
            "/api/check-book",
            json={"title": "Dune Messiah", "author": "Frank Herbert"},
        )
        assert resp.status_code == 200, resp.text
        data = resp.json()
        assert data["title"] == "Dune Messiah"
        assert data["author"] == "Frank Herbert"
        assert data["has_reads"] is True
        assert 0.0 <= data["score"] <= 100.0
        assert data["verdict"] in {"Strong fit", "Good fit", "Mixed fit", "Weak fit"}
        assert isinstance(data["explanation"], list) and len(data["explanation"]) >= 1

        empty = client.post("/api/check-book", json={"title": "", "author": ""})
        assert empty.status_code == 400
