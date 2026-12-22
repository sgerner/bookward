import json
from pathlib import Path

from fastapi.testclient import TestClient

from afterword_engine.config import settings
from afterword_engine.database import connect
from afterword_engine.main import app
from tests.auth_helpers import authenticated_headers

METADATA_COLUMNS = (
    "tags",
    "owned",
    "book_format",
    "narrator",
    "translator",
    "content_warnings",
    "shelf_location",
    "acquisition_source",
    "acquired_at",
    "purchase_price",
    "audio_minutes",
    "recommended_by",
    "moods",
    "pace",
)


def _fetch_candidate_metadata(candidate_id: int) -> dict[str, object]:
    cols_sql = ", ".join(METADATA_COLUMNS)
    with connect() as con:
        row = con.execute(
            f"SELECT status, {cols_sql} FROM candidates WHERE id=?",
            (candidate_id,),
        ).fetchone()
    assert row is not None
    return {
        "status": str(row["status"]),
        "tags": json.loads(row["tags"] or "[]"),
        "owned": int(row["owned"] or 0),
        "book_format": row["book_format"],
        "narrator": row["narrator"],
        "translator": row["translator"],
        "content_warnings": row["content_warnings"],
        "shelf_location": row["shelf_location"],
        "acquisition_source": row["acquisition_source"],
        "acquired_at": row["acquired_at"],
        "purchase_price": row["purchase_price"],
        "audio_minutes": row["audio_minutes"],
        "recommended_by": row["recommended_by"],
        "moods": json.loads(row["moods"]) if row["moods"] is not None else None,
        "pace": row["pace"],
    }


def test_remove_read_to_shortlist_restores_all_fourteen_metadata_fields_on_empty_candidates(
    tmp_path: Path, monkeypatch
):
    monkeypatch.setattr(settings, "db", str(tmp_path / "remove_read_empty_shortlist.db"))
    monkeypatch.setattr(settings, "backup_dir", "")

    with TestClient(app) as client:
        headers = authenticated_headers()
        with connect() as con:
            con.execute("DELETE FROM reads")
            con.execute("DELETE FROM candidates")
            source_id = int(con.execute("SELECT id FROM sources LIMIT 1").fetchone()["id"])

            c_saved = int(
                con.execute(
                    "INSERT INTO candidates(title,author,description,source_url,source_id,status,normalized_key) "
                    "VALUES('Piranesi','Susanna Clarke','Labyrinth house','https://example.test/piranesi',?,'saved','piranesi::susanna clarke')",
                    (source_id,),
                ).lastrowid
            )
            con.execute(
                "INSERT OR REPLACE INTO candidate_quality(candidate_id,quality_status,quality_score,flags_json) "
                "VALUES(?,'accepted',0.91,'[]')",
                (c_saved,),
            )

            c_imported = int(
                con.execute(
                    "INSERT INTO candidates(title,author,description,source_url,source_id,status,normalized_key) "
                    "VALUES('The Dispossessed','Ursula K. Le Guin','Anarchist moon','https://example.test/dispossessed',?,'imported','the dispossessed::ursula k. le guin')",
                    (source_id,),
                ).lastrowid
            )
            con.execute(
                "INSERT OR REPLACE INTO candidate_quality(candidate_id,quality_status,quality_score,flags_json) "
                "VALUES(?,'accepted',0.93,'[]')",
                (c_imported,),
            )
            con.execute(
                "INSERT INTO librarr_imports(candidate_id,idempotency_key,status) VALUES(?,'import-meta-key','complete')",
                (c_imported,),
            )
            con.commit()

        r_saved = client.post(
            f"/api/recommendations/{c_saved}/read", json={"rating": 5}, headers=headers
        ).json()["read_id"]
        r_imported = client.post(
            f"/api/recommendations/{c_imported}/read", json={"rating": 4}, headers=headers
        ).json()["read_id"]

        saved_payload = {
            "tags": ["favorites", "book-club"],
            "owned": True,
            "book_format": "audiobook",
            "narrator": "Chiwetel Ejiofor",
            "translator": "Sample Translator",
            "content_warnings": "Isolation\nGaslighting",
            "shelf_location": "Bedroom Shelf A",
            "acquisition_source": "Libro.fm",
            "acquired_at": "2025-10-15",
            "purchase_price": "$14.99",
            "audio_minutes": 418,
            "recommended_by": "Book Club",
            "moods": ["mysterious", "reflective"],
            "pace": "medium",
        }
        imported_payload = {
            "tags": ["sci-fi-classics"],
            "owned": True,
            "book_format": "print",
            "narrator": "Don Leslie",
            "translator": "Another Translator",
            "content_warnings": "Famine",
            "shelf_location": "Office Top",
            "acquisition_source": "Powell's Books",
            "acquired_at": "2024-06",
            "purchase_price": "$26.00",
            "audio_minutes": 725,
            "recommended_by": "Sam",
            "moods": ["challenging", "hopeful"],
            "pace": "slow",
        }

        assert (
            client.put(
                f"/api/reading-history/{r_saved}", json=saved_payload, headers=headers
            ).status_code
            == 200
        )
        assert (
            client.put(
                f"/api/reading-history/{r_imported}",
                json=imported_payload,
                headers=headers,
            ).status_code
            == 200
        )

        del_saved = client.delete(
            f"/api/reading-history/{r_saved}?target_status=shortlist", headers=headers
        )
        assert del_saved.status_code == 200
        assert {"id": c_saved, "status": "saved"} in del_saved.json()["restored_candidates"]

        del_imported = client.delete(
            f"/api/reading-history/{r_imported}?target_status=shortlist", headers=headers
        )
        assert del_imported.status_code == 200
        assert {"id": c_imported, "status": "imported"} in del_imported.json()[
            "restored_candidates"
        ]

        assert _fetch_candidate_metadata(c_saved) == {
            "status": "saved",
            "tags": ["favorites", "book-club"],
            "owned": 1,
            "book_format": "audiobook",
            "narrator": "Chiwetel Ejiofor",
            "translator": "Sample Translator",
            "content_warnings": "Isolation\nGaslighting",
            "shelf_location": "Bedroom Shelf A",
            "acquisition_source": "Libro.fm",
            "acquired_at": "2025-10-15",
            "purchase_price": "$14.99",
            "audio_minutes": 418,
            "recommended_by": "Book Club",
            "moods": ["mysterious", "reflective"],
            "pace": "medium",
        }
        assert _fetch_candidate_metadata(c_imported) == {
            "status": "imported",
            "tags": ["sci-fi-classics"],
            "owned": 1,
            "book_format": "print",
            "narrator": "Don Leslie",
            "translator": "Another Translator",
            "content_warnings": "Famine",
            "shelf_location": "Office Top",
            "acquisition_source": "Powell's Books",
            "acquired_at": "2024-06",
            "purchase_price": "$26.00",
            "audio_minutes": 725,
            "recommended_by": "Sam",
            "moods": ["challenging", "hopeful"],
            "pace": "slow",
        }


def test_remove_read_to_shortlist_persists_read_side_edits_and_clears(
    tmp_path: Path, monkeypatch
):
    monkeypatch.setattr(settings, "db", str(tmp_path / "remove_read_edits_clears.db"))
    monkeypatch.setattr(settings, "backup_dir", "")

    with TestClient(app) as client:
        headers = authenticated_headers()
        with connect() as con:
            con.execute("DELETE FROM reads")
            con.execute("DELETE FROM candidates")
            source_id = int(con.execute("SELECT id FROM sources LIMIT 1").fetchone()["id"])

            c_saved = int(
                con.execute(
                    "INSERT INTO candidates("
                    "title,author,description,source_url,source_id,status,normalized_key,"
                    "tags,owned,book_format,narrator,translator,content_warnings,"
                    "shelf_location,acquisition_source,acquired_at,purchase_price,"
                    "audio_minutes,recommended_by,moods,pace"
                    ") VALUES("
                    "'The Memory Police','Yoko Ogawa','Disappearing objects',"
                    "'https://example.test/memory-police',?,'saved',"
                    "'the memory police::yoko ogawa',"
                    "'[\"pre-read\"]',1,'print','Old Narrator','Stephen Snyder',"
                    "'Old warning','Hallway Shelf','Gift','2023-01-01','$20.00',"
                    "510,'Old Friend','[\"dark\",\"mysterious\"]','slow'"
                    ")",
                    (source_id,),
                ).lastrowid
            )
            con.execute(
                "INSERT OR REPLACE INTO candidate_quality(candidate_id,quality_status,quality_score,flags_json) "
                "VALUES(?,'accepted',0.9,'[]')",
                (c_saved,),
            )
            con.commit()

        read_id = client.post(
            f"/api/recommendations/{c_saved}/read", json={"rating": 5}, headers=headers
        ).json()["read_id"]

        # Edit several fields and explicitly clear others while on Read
        edit_resp = client.put(
            f"/api/reading-history/{read_id}",
            json={
                "tags": ["translated-fiction", "re-read"],
                "owned": False,
                "book_format": "ebook",
                "narrator": None,
                "translator": "Stephen Snyder",
                "content_warnings": None,
                "shelf_location": "Living Room B2",
                "acquisition_source": None,
                "acquired_at": "2025-11",
                "purchase_price": None,
                "audio_minutes": None,
                "recommended_by": "Updated Recommender",
                "moods": [],
                "pace": None,
            },
            headers=headers,
        )
        assert edit_resp.status_code == 200

        del_resp = client.delete(
            f"/api/reading-history/{read_id}?target_status=shortlist", headers=headers
        )
        assert del_resp.status_code == 200
        assert {"id": c_saved, "status": "saved"} in del_resp.json()["restored_candidates"]

        assert _fetch_candidate_metadata(c_saved) == {
            "status": "saved",
            "tags": ["translated-fiction", "re-read"],
            "owned": 0,
            "book_format": "ebook",
            "narrator": None,
            "translator": "Stephen Snyder",
            "content_warnings": None,
            "shelf_location": "Living Room B2",
            "acquisition_source": None,
            "acquired_at": "2025-11",
            "purchase_price": None,
            "audio_minutes": None,
            "recommended_by": "Updated Recommender",
            "moods": None,
            "pace": None,
        }


def test_remove_read_merges_metadata_into_already_shortlisted_candidate_nondestructively(
    tmp_path: Path, monkeypatch
):
    monkeypatch.setattr(settings, "db", str(tmp_path / "remove_read_already_shortlisted.db"))
    monkeypatch.setattr(settings, "backup_dir", "")

    with TestClient(app) as client:
        headers = authenticated_headers()
        with connect() as con:
            con.execute("DELETE FROM reads")
            con.execute("DELETE FROM candidates")
            source_id = int(con.execute("SELECT id FROM sources LIMIT 1").fetchone()["id"])

            # Live shortlisted candidate with partial metadata; no 'read' candidate exists
            c_shortlist = int(
                con.execute(
                    "INSERT INTO candidates("
                    "title,author,description,source_url,source_id,status,normalized_key,"
                    "tags,owned,book_format,narrator,translator,content_warnings,"
                    "shelf_location,acquisition_source,acquired_at,purchase_price,"
                    "audio_minutes,recommended_by,moods,pace"
                    ") VALUES("
                    "'A Wizard of Earthsea','Ursula K. Le Guin','Archipelago magic',"
                    "'https://example.test/earthsea',?,'saved',"
                    "'a wizard of earthsea::ursula k. le guin',"
                    "'[\"owned\",\"Shortlist-Keep\"]',0,'hardcover',NULL,'Existing Translator',"
                    "'Existing warning\nShared warning','Living Room',NULL,NULL,'$18.00',"
                    "NULL,'Existing Recommender','[\"adventurous\",\"reflective\"]','medium'"
                    ")",
                    (source_id,),
                ).lastrowid
            )
            con.execute(
                "INSERT OR REPLACE INTO candidate_quality(candidate_id,quality_status,quality_score,flags_json) "
                "VALUES(?,'accepted',0.91,'[]')",
                (c_shortlist,),
            )

            r_imported = int(
                con.execute(
                    "INSERT INTO reads("
                    "title,author,source,tags,owned,book_format,narrator,translator,"
                    "content_warnings,shelf_location,acquisition_source,acquired_at,purchase_price,"
                    "audio_minutes,recommended_by,moods,pace"
                    ") VALUES("
                    "'A Wizard of Earthsea','Ursula K. Le Guin','goodreads_csv',"
                    "'[\"OWNED\",\"favorites\",\"  reread  \"]',1,'audiobook',"
                    "'Rob Inglis','Other Translator','shared warning\nNew warning',"
                    "'Basement','Local Bookstore','2025-11-04','$24.00',"
                    "435,'Other Recommender','[\"REFLECTIVE\",\"mysterious\"]','fast'"
                    ")"
                ).lastrowid
            )

            # Second already-shortlisted candidate where owned=1 already and read has owned=0 + empty/invalid fields
            c_keep_owned = int(
                con.execute(
                    "INSERT INTO candidates("
                    "title,author,description,source_url,source_id,status,normalized_key,"
                    "tags,owned,book_format,shelf_location,"
                    "audio_minutes,recommended_by,moods,pace"
                    ") VALUES("
                    "'The Left Hand of Darkness','Ursula K. Le Guin','Winter planet',"
                    "'https://example.test/left-hand',?,'saved',"
                    "'the left hand of darkness::ursula k. le guin',"
                    "'[\"keep\"]',1,'ebook','Kindle',"
                    "620,'Library Friend','[\"challenging\"]','slow'"
                    ")",
                    (source_id,),
                ).lastrowid
            )
            con.execute(
                "INSERT OR REPLACE INTO candidate_quality(candidate_id,quality_status,quality_score,flags_json) "
                "VALUES(?,'accepted',0.92,'[]')",
                (c_keep_owned,),
            )
            r_empty = int(
                con.execute(
                    "INSERT INTO reads(title,author,source,tags,owned,audio_minutes,moods) "
                    "VALUES('The Left Hand of Darkness','Ursula K. Le Guin','goodreads_csv','[]',0,0,'[]')"
                ).lastrowid
            )
            con.commit()

        del_merged = client.delete(
            f"/api/reading-history/{r_imported}?target_status=shortlist", headers=headers
        )
        assert del_merged.status_code == 200
        assert {"id": c_shortlist, "status": "saved"} in del_merged.json()[
            "restored_candidates"
        ]

        assert _fetch_candidate_metadata(c_shortlist) == {
            "status": "saved",
            "tags": ["owned", "Shortlist-Keep", "favorites", "reread"],
            "owned": 1,
            "book_format": "print",
            "narrator": "Rob Inglis",
            "translator": "Existing Translator",
            "content_warnings": "Existing warning\nShared warning\nNew warning",
            "shelf_location": "Living Room",
            "acquisition_source": "Local Bookstore",
            "acquired_at": "2025-11-04",
            "purchase_price": "$18.00",
            "audio_minutes": 435,
            "recommended_by": "Existing Recommender",
            "moods": ["adventurous", "mysterious", "reflective"],
            "pace": "medium",
        }

        del_empty = client.delete(
            f"/api/reading-history/{r_empty}?target_status=shortlist", headers=headers
        )
        assert del_empty.status_code == 200
        assert {"id": c_keep_owned, "status": "saved"} in del_empty.json()[
            "restored_candidates"
        ]

        assert _fetch_candidate_metadata(c_keep_owned) == {
            "status": "saved",
            "tags": ["keep"],
            "owned": 1,
            "book_format": "ebook",
            "narrator": None,
            "translator": None,
            "content_warnings": None,
            "shelf_location": "Kindle",
            "acquisition_source": None,
            "acquired_at": None,
            "purchase_price": None,
            "audio_minutes": 620,
            "recommended_by": "Library Friend",
            "moods": ["challenging"],
            "pace": "slow",
        }


def test_remove_read_to_discover_restores_all_fourteen_metadata_fields(
    tmp_path: Path, monkeypatch
):
    monkeypatch.setattr(settings, "db", str(tmp_path / "remove_read_discover.db"))
    monkeypatch.setattr(settings, "backup_dir", "")

    with TestClient(app) as client:
        headers = authenticated_headers()
        with connect() as con:
            con.execute("DELETE FROM reads")
            con.execute("DELETE FROM candidates")
            source_id = int(con.execute("SELECT id FROM sources LIMIT 1").fetchone()["id"])

            # 1. Recommended candidate (score > 0) -> restored as recommended
            c_recommended = int(
                con.execute(
                    "INSERT INTO candidates(title,author,description,source_url,source_id,status,score,normalized_key) "
                    "VALUES('Solaris','Stanislaw Lem','Ocean planet','https://example.test/solaris',?,'recommended',85,'solaris::stanislaw lem')",
                    (source_id,),
                ).lastrowid
            )
            con.execute(
                "INSERT OR REPLACE INTO candidate_quality(candidate_id,quality_status,quality_score,flags_json) "
                "VALUES(?,'accepted',0.89,'[]')",
                (c_recommended,),
            )

            # 2. Unscored candidate (score == 0) -> restored as new
            c_new = int(
                con.execute(
                    "INSERT INTO candidates(title,author,description,source_url,source_id,status,score,normalized_key) "
                    "VALUES('Invisible Cities','Italo Calvino','Imagined cities','https://example.test/cities',?,'new',0,'invisible cities::italo calvino')",
                    (source_id,),
                ).lastrowid
            )
            con.execute(
                "INSERT OR REPLACE INTO candidate_quality(candidate_id,quality_status,quality_score,flags_json) "
                "VALUES(?,'accepted',0.86,'[]')",
                (c_new,),
            )

            # 3. Reconciled hidden Discover candidate (hidden candidate restored via Discover)
            c_hidden_primary = int(
                con.execute(
                    "INSERT INTO candidates(title,author,description,source_url,source_id,status,score,isbn13,normalized_key) "
                    "VALUES('Roadside Picnic','Arkady Strugatsky','The Zone','https://example.test/picnic-1',?,'hidden',80,'9781613743416','roadside picnic::arkady strugatsky')",
                    (source_id,),
                ).lastrowid
            )
            con.execute(
                "INSERT OR REPLACE INTO candidate_quality(candidate_id,quality_status,quality_score,flags_json) "
                "VALUES(?,'accepted',0.9,'[]')",
                (c_hidden_primary,),
            )
            c_hidden_reconciled = int(
                con.execute(
                    "INSERT INTO candidates(title,author,description,source_url,source_id,status,score,isbn13,normalized_key) "
                    "VALUES('Roadside Picnic Deluxe','Arkady Strugatsky','The Zone alt edition','https://example.test/picnic-2',?,'hidden',70,'9781613743416','roadside picnic deluxe::arkady strugatsky')",
                    (source_id,),
                ).lastrowid
            )
            con.execute(
                "INSERT OR REPLACE INTO candidate_quality(candidate_id,quality_status,quality_score,flags_json) "
                "VALUES(?,'accepted',0.85,'[]')",
                (c_hidden_reconciled,),
            )
            r_hidden = int(
                con.execute(
                    "INSERT INTO reads("
                    "title,author,isbn,source,tags,owned,book_format,narrator,translator,"
                    "content_warnings,shelf_location,acquisition_source,acquired_at,purchase_price,"
                    "audio_minutes,recommended_by,moods,pace"
                    ") VALUES("
                    "'Roadside Picnic','Arkady Strugatsky','9781613743416','manual',"
                    "'[\"russian-sf\"]',1,'print','Robert Forster','Olena Bormashenko',"
                    "'Body horror','Sci-Fi Shelf','Bookshop.org','2025-08-12','$17.95',"
                    "390,'Sci-Fi Podcast','[\"dark\",\"tense\"]','fast'"
                    ")"
                ).lastrowid
            )
            con.commit()

        r_recommended = client.post(
            f"/api/recommendations/{c_recommended}/read",
            json={"rating": 5},
            headers=headers,
        ).json()["read_id"]
        r_new = client.post(
            f"/api/recommendations/{c_new}/read",
            json={"rating": 4},
            headers=headers,
        ).json()["read_id"]

        rec_payload = {
            "tags": ["sci-fi", "classic"],
            "owned": True,
            "book_format": "ebook",
            "narrator": "Alessandro Juliani",
            "translator": "Bill Johnston",
            "content_warnings": "Grief",
            "shelf_location": "Kobo",
            "acquisition_source": "Kobo Store",
            "acquired_at": "2025-03-20",
            "purchase_price": "$9.99",
            "audio_minutes": 480,
            "recommended_by": "Alex",
            "moods": ["mysterious", "sad"],
            "pace": "slow",
        }
        new_payload = {
            "tags": ["literary", "short"],
            "owned": True,
            "book_format": "print",
            "narrator": "John Lee",
            "translator": "William Weaver",
            "content_warnings": "Melancholy",
            "shelf_location": "Study C1",
            "acquisition_source": "Used Bookstore",
            "acquired_at": "2022",
            "purchase_price": "$8.50",
            "audio_minutes": 295,
            "recommended_by": "Professor Kim",
            "moods": ["reflective", "relaxing"],
            "pace": "medium",
        }

        assert (
            client.put(
                f"/api/reading-history/{r_recommended}",
                json=rec_payload,
                headers=headers,
            ).status_code
            == 200
        )
        assert (
            client.put(
                f"/api/reading-history/{r_new}", json=new_payload, headers=headers
            ).status_code
            == 200
        )

        del_rec = client.delete(
            f"/api/reading-history/{r_recommended}?target_status=discover",
            headers=headers,
        )
        assert del_rec.status_code == 200
        assert {"id": c_recommended, "status": "recommended"} in del_rec.json()[
            "restored_candidates"
        ]

        del_new = client.delete(
            f"/api/reading-history/{r_new}?target_status=discover", headers=headers
        )
        assert del_new.status_code == 200
        assert {"id": c_new, "status": "new"} in del_new.json()["restored_candidates"]

        del_hidden = client.delete(
            f"/api/reading-history/{r_hidden}?target_status=discover", headers=headers
        )
        assert del_hidden.status_code == 200
        restored_hidden_ids = {
            int(item["id"]): str(item["status"])
            for item in del_hidden.json()["restored_candidates"]
        }
        assert c_hidden_primary in restored_hidden_ids

        assert _fetch_candidate_metadata(c_recommended) == {
            "status": "recommended",
            "tags": ["sci-fi", "classic"],
            "owned": 1,
            "book_format": "ebook",
            "narrator": "Alessandro Juliani",
            "translator": "Bill Johnston",
            "content_warnings": "Grief",
            "shelf_location": "Kobo",
            "acquisition_source": "Kobo Store",
            "acquired_at": "2025-03-20",
            "purchase_price": "$9.99",
            "audio_minutes": 480,
            "recommended_by": "Alex",
            "moods": ["mysterious", "sad"],
            "pace": "slow",
        }
        assert _fetch_candidate_metadata(c_new) == {
            "status": "new",
            "tags": ["literary", "short"],
            "owned": 1,
            "book_format": "print",
            "narrator": "John Lee",
            "translator": "William Weaver",
            "content_warnings": "Melancholy",
            "shelf_location": "Study C1",
            "acquisition_source": "Used Bookstore",
            "acquired_at": "2022",
            "purchase_price": "$8.50",
            "audio_minutes": 295,
            "recommended_by": "Professor Kim",
            "moods": ["reflective", "relaxing"],
            "pace": "medium",
        }

        expected_hidden_meta = {
            "tags": ["russian-sf"],
            "owned": 1,
            "book_format": "print",
            "narrator": "Robert Forster",
            "translator": "Olena Bormashenko",
            "content_warnings": "Body horror",
            "shelf_location": "Sci-Fi Shelf",
            "acquisition_source": "Bookshop.org",
            "acquired_at": "2025-08-12",
            "purchase_price": "$17.95",
            "audio_minutes": 390,
            "recommended_by": "Sci-Fi Podcast",
            "moods": ["dark", "tense"],
            "pace": "fast",
        }
        primary_meta = _fetch_candidate_metadata(c_hidden_primary)
        assert primary_meta["status"] in {"recommended", "new"}
        assert {k: primary_meta[k] for k in METADATA_COLUMNS} == expected_hidden_meta

        reconciled_meta = _fetch_candidate_metadata(c_hidden_reconciled)
        if reconciled_meta["status"] in {"recommended", "new"}:
            assert {k: reconciled_meta[k] for k in METADATA_COLUMNS} == expected_hidden_meta
