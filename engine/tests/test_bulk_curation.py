from pathlib import Path

from fastapi.testclient import TestClient

from afterword_engine import main as main_module
from afterword_engine.config import settings
from afterword_engine.database import connect
from afterword_engine.main import MAX_BULK_CURATION_IDS, app
from tests.auth_helpers import authenticated_headers


def _insert_read(
    con,
    *,
    title: str,
    author: str,
    source: str = "manual",
    tags: str = "[]",
    exclude_from_recommendations: int = 0,
) -> int:
    cursor = con.execute(
        "INSERT INTO reads(title, author, source, tags, exclude_from_recommendations) "
        "VALUES(?, ?, ?, ?, ?)",
        (title, author, source, tags, exclude_from_recommendations),
    )
    assert cursor.lastrowid is not None
    return int(cursor.lastrowid)


def test_reading_history_bulk_edit_tags_exclusion_single_score_job_and_undo(
    tmp_path: Path, monkeypatch
):
    monkeypatch.setattr(settings, "db", str(tmp_path / "bulk_history.db"))
    monkeypatch.setattr(settings, "backup_dir", "")

    cache_clear_calls: list[str] = []
    score_jobs: list[str] = []
    monkeypatch.setattr(
        main_module,
        "clear_llm_rerank_cache",
        lambda profile_id: cache_clear_calls.append(profile_id),
    )
    monkeypatch.setattr(
        main_module,
        "enqueue_followup_job",
        lambda job_type, connection=None: (score_jobs.append(job_type), f"score-job-{len(score_jobs)}")[1],
    )

    with TestClient(app) as client:
        headers = authenticated_headers()
        with connect() as con:
            r1 = _insert_read(
                con,
                title="Designing Data-Intensive Applications",
                author="Martin Kleppmann",
                tags='["systems"]',
                exclude_from_recommendations=0,
            )
            r2 = _insert_read(
                con,
                title="Operating Systems",
                author="Remzi Arpaci-Dusseau",
                tags='["systems", "old"]',
                exclude_from_recommendations=1,
            )
            r3 = _insert_read(
                con,
                title="Compilers",
                author="Alfred Aho",
                tags="[]",
                exclude_from_recommendations=0,
            )
            con.commit()

        # 1. Tag-only bulk edit: no scoring job, no cache clear
        tag_res = client.post(
            "/api/reading-history/bulk-edit",
            json={
                "ids": [r1, r2, r3],
                "add_tags": ["  technical  ", "TECHNICAL"],
                "remove_tags": ["OLD"],
            },
            headers=headers,
        )
        assert tag_res.status_code == 200, tag_res.text
        tag_data = tag_res.json()
        assert tag_data["updated"] == 3
        assert tag_data["job_id"] is None
        assert tag_data["exclusion_changed_count"] == 0
        assert cache_clear_calls == []
        assert score_jobs == []

        by_id = {item["id"]: item for item in tag_data["items"]}
        assert by_id[r1]["tags"] == ["systems", "technical"]
        assert by_id[r2]["tags"] == ["systems", "technical"]
        assert by_id[r3]["tags"] == ["technical"]

        # 2. Exclusion bulk edit across 3 reads (2 actually change, r2 already excluded):
        #    exactly ONE cache clear and ONE score job
        excl_res = client.post(
            "/api/reading-history/bulk-edit",
            json={
                "ids": [r1, r2, r3],
                "exclude_from_recommendations": True,
            },
            headers=headers,
        )
        assert excl_res.status_code == 200, excl_res.text
        excl_data = excl_res.json()
        assert excl_data["updated"] == 2
        assert excl_data["exclusion_changed_count"] == 2
        assert excl_data["job_id"] == "score-job-1"
        assert len(cache_clear_calls) == 1
        assert score_jobs == ["score"]

        # 3. No-op exclusion (all already excluded): 0 score jobs, job_id is None
        noop_res = client.post(
            "/api/reading-history/bulk-edit",
            json={
                "ids": [r1, r2, r3],
                "exclude_from_recommendations": True,
            },
            headers=headers,
        )
        assert noop_res.status_code == 200, noop_res.text
        noop_data = noop_res.json()
        assert noop_data["updated"] == 0
        assert noop_data["exclusion_changed_count"] == 0
        assert noop_data["job_id"] is None
        assert len(cache_clear_calls) == 1
        assert score_jobs == ["score"]

        # 4. Undo exclusion via restore_items restores exact prior flags (r2 stays excluded!)
        undo_res = client.post(
            "/api/reading-history/bulk-edit",
            json={
                "restore_items": [
                    {
                        "id": item["id"],
                        "tags": item["previous_tags"],
                        "exclude_from_recommendations": item["previous_excluded"],
                    }
                    for item in excl_data["items"]
                ]
            },
            headers=headers,
        )
        assert undo_res.status_code == 200, undo_res.text
        undo_data = undo_res.json()
        assert undo_data["exclusion_changed_count"] == 2
        assert undo_data["job_id"] == "score-job-2"
        assert len(score_jobs) == 2

        with connect() as con:
            excl_rows = {
                int(r["id"]): bool(r["exclude_from_recommendations"])
                for r in con.execute(
                    "SELECT id, exclude_from_recommendations FROM reads WHERE id IN (?,?,?)",
                    (r1, r2, r3),
                ).fetchall()
            }
        assert excl_rows == {r1: False, r2: True, r3: False}


def test_bulk_edit_rejects_over_100_ids_and_empty_edits(tmp_path: Path, monkeypatch):
    monkeypatch.setattr(settings, "db", str(tmp_path / "bulk_cap_atomic.db"))
    monkeypatch.setattr(settings, "backup_dir", "")

    with TestClient(app) as client:
        headers = authenticated_headers()
        over_cap = list(range(1, MAX_BULK_CURATION_IDS + 2))
        assert (
            client.post(
                "/api/reading-history/bulk-edit",
                json={"ids": over_cap, "add_tags": ["technical"]},
                headers=headers,
            ).status_code
            == 422
        )
        assert (
            client.post(
                "/api/reading-history/bulk-edit",
                json={"ids": [1]},
                headers=headers,
            ).status_code
            == 400
        )


def _insert_candidate(
    con,
    *,
    title: str,
    author: str,
    status: str = "saved",
    tags: str = "[]",
    owned: int = 0,
    book_format: str | None = None,
    shortlist_position: int | None = None,
) -> int:
    normalized_key = f"{title.lower()}::{author.lower()}"
    cursor = con.execute(
        "INSERT INTO candidates(normalized_key, title, author, status, tags, owned, book_format, shortlist_position, score) "
        "VALUES(?, ?, ?, ?, ?, ?, ?, ?, 80.0)",
        (normalized_key, title, author, status, tags, owned, book_format, shortlist_position),
    )
    assert cursor.lastrowid is not None
    return int(cursor.lastrowid)


def test_recommendations_bulk_edit_tags_metadata_list_and_atomic_undo(
    tmp_path: Path, monkeypatch
):
    monkeypatch.setattr(settings, "db", str(tmp_path / "bulk_shortlist.db"))
    monkeypatch.setattr(settings, "backup_dir", "")

    cache_clear_calls: list[str] = []
    score_jobs: list[str] = []
    monkeypatch.setattr(
        main_module,
        "clear_llm_rerank_cache",
        lambda profile_id: cache_clear_calls.append(profile_id),
    )
    monkeypatch.setattr(
        main_module,
        "enqueue_followup_job",
        lambda job_type, connection=None: (score_jobs.append(job_type), f"score-job-{len(score_jobs)}")[1],
    )

    with TestClient(app) as client:
        headers = authenticated_headers()
        with connect() as con:
            c1 = _insert_candidate(
                con,
                title="Piranesi",
                author="Susanna Clarke",
                tags='["fantasy"]',
                owned=0,
                book_format=None,
                shortlist_position=1,
            )
            c2 = _insert_candidate(
                con,
                title="The Left Hand of Darkness",
                author="Ursula K. Le Guin",
                tags='["sci-fi", "old"]',
                owned=1,
                book_format="print",
                shortlist_position=2,
            )
            c3 = _insert_candidate(
                con,
                title="A Wizard of Earthsea",
                author="Ursula K. Le Guin",
                tags="[]",
                owned=0,
                book_format="ebook",
                shortlist_position=3,
            )
            con.commit()

        # Create a manual list and pre-add c2 so we verify duplicate-skipping without error
        list_res = client.post(
            "/api/lists",
            json={"name": "Weekend Queue", "description": "Shortlist picks"},
            headers=headers,
        )
        assert list_res.status_code == 201, list_res.text
        list_id = int(list_res.json()["id"])

        pre_add = client.post(
            f"/api/lists/{list_id}/items",
            json={"candidate_id": c2},
            headers=headers,
        )
        assert pre_add.status_code == 201, pre_add.text

        # 1. Combined bulk edit: add/remove tags, owned, book_format, add_to_list_id
        edit_res = client.post(
            "/api/recommendations/bulk-edit",
            json={
                "ids": [c1, c2, c3],
                "add_tags": ["  priority  ", "PRIORITY"],
                "remove_tags": ["OLD"],
                "owned": True,
                "book_format": "audiobook",
                "add_to_list_id": list_id,
            },
            headers=headers,
        )
        assert edit_res.status_code == 200, edit_res.text
        edit_data = edit_res.json()
        assert edit_data["updated"] == 3
        assert edit_data["skipped"] == 0
        assert edit_data["list_added_count"] == 2
        assert edit_data["list_skipped_existing_count"] == 1
        assert edit_data["job_id"] is None
        assert cache_clear_calls == []
        assert score_jobs == []

        by_id = {item["id"]: item for item in edit_data["items"]}
        assert by_id[c1]["tags"] == ["fantasy", "priority"]
        assert by_id[c1]["owned"] is True
        assert by_id[c1]["previous_owned"] is False
        assert by_id[c1]["book_format"] == "audiobook"
        assert by_id[c1]["previous_book_format"] is None
        assert by_id[c1]["added_to_list_id"] == list_id

        assert by_id[c2]["tags"] == ["sci-fi", "priority"]
        assert by_id[c2]["previous_tags"] == ["sci-fi", "old"]
        assert by_id[c2]["previous_owned"] is True
        assert by_id[c2]["previous_book_format"] == "print"
        assert by_id[c2]["added_to_list_id"] is None

        assert by_id[c3]["tags"] == ["priority"]
        assert by_id[c3]["added_to_list_id"] == list_id

        detail_after_add = client.get(f"/api/lists/{list_id}", headers=headers)
        assert detail_after_add.status_code == 200
        assert [item["candidate_id"] for item in detail_after_add.json()["items"]] == [c2, c1, c3]

        # 2. Undo via restore_items restores exact prior tags, owned, book_format, and removes only newly added list items
        undo_res = client.post(
            "/api/recommendations/bulk-edit",
            json={
                "restore_items": [
                    {
                        "id": item["id"],
                        "tags": item["previous_tags"],
                        "owned": item["previous_owned"],
                        "book_format": item["previous_book_format"],
                        **(
                            {"remove_from_list_id": item["added_to_list_id"]}
                            if item["added_to_list_id"] is not None
                            else {}
                        ),
                    }
                    for item in edit_data["items"]
                ]
            },
            headers=headers,
        )
        assert undo_res.status_code == 200, undo_res.text
        undo_data = undo_res.json()
        assert undo_data["list_removed_count"] == 2
        assert undo_data["job_id"] is None
        assert cache_clear_calls == []
        assert score_jobs == []

        with connect() as con:
            rows = {
                int(r["id"]): (r["tags"], bool(r["owned"]), r["book_format"])
                for r in con.execute(
                    "SELECT id, tags, owned, book_format FROM candidates WHERE id IN (?,?,?)",
                    (c1, c2, c3),
                ).fetchall()
            }
        assert rows[c1] == ('["fantasy"]', False, None)
        assert rows[c2] == ('["sci-fi", "old"]', True, "print")
        assert rows[c3] == ("[]", False, "ebook")

        # c2 remains in the list; c1 and c3 were removed cleanly
        detail_after_undo = client.get(f"/api/lists/{list_id}", headers=headers)
        assert detail_after_undo.status_code == 200
        assert [item["candidate_id"] for item in detail_after_undo.json()["items"]] == [c2]
        assert [item["position"] for item in detail_after_undo.json()["items"]] == [1]

        # 3. Clearing book_format to null works cleanly
        clear_fmt = client.post(
            "/api/recommendations/bulk-edit",
            json={"ids": [c2], "book_format": None},
            headers=headers,
        )
        assert clear_fmt.status_code == 200, clear_fmt.text
        assert clear_fmt.json()["items"][0]["book_format"] is None
        assert clear_fmt.json()["items"][0]["previous_book_format"] == "print"


def test_recommendations_bulk_edit_validation_returns_400(tmp_path: Path, monkeypatch):
    monkeypatch.setattr(settings, "db", str(tmp_path / "bulk_shortlist_val.db"))
    monkeypatch.setattr(settings, "backup_dir", "")

    with TestClient(app) as client:
        headers = authenticated_headers()
        over_cap = list(range(1, MAX_BULK_CURATION_IDS + 2))
        assert (
            client.post(
                "/api/recommendations/bulk-edit",
                json={"ids": over_cap, "add_tags": ["priority"]},
                headers=headers,
            ).status_code
            == 400
        )
        assert (
            client.post(
                "/api/recommendations/bulk-edit",
                json={"ids": [0, -1], "add_tags": ["priority"]},
                headers=headers,
            ).status_code
            == 400
        )
        assert (
            client.post(
                "/api/recommendations/bulk-edit",
                json={"ids": [], "add_tags": ["priority"]},
                headers=headers,
            ).status_code
            == 400
        )
        assert (
            client.post(
                "/api/recommendations/bulk-edit",
                json={"ids": [1]},
                headers=headers,
            ).status_code
            == 400
        )
        assert (
            client.post(
                "/api/recommendations/bulk-edit",
                json={"ids": [1], "owned": "yes"},
                headers=headers,
            ).status_code
            == 400
        )
        assert (
            client.post(
                "/api/recommendations/bulk-edit",
                json={"ids": [1], "book_format": "vinyl"},
                headers=headers,
            ).status_code
            == 400
        )


def test_recommendations_bulk_feedback_snooze_remove_and_undo(
    tmp_path: Path, monkeypatch
):
    monkeypatch.setattr(settings, "db", str(tmp_path / "bulk_feedback_shortlist.db"))
    monkeypatch.setattr(settings, "backup_dir", "")

    with TestClient(app) as client:
        headers = authenticated_headers()
        with connect() as con:
            c1 = _insert_candidate(
                con,
                title="Book One",
                author="Author One",
                status="saved",
                shortlist_position=1,
            )
            c2 = _insert_candidate(
                con,
                title="Book Two",
                author="Author Two",
                status="saved",
                shortlist_position=2,
            )
            c3 = _insert_candidate(
                con,
                title="Book Three",
                author="Author Three",
                status="saved",
                shortlist_position=3,
            )
            con.commit()

        # Snooze without defer_until is rejected
        bad_snooze = client.post(
            "/api/recommendations/bulk-feedback",
            json={"ids": [c1, c2], "action": "maybe_later"},
            headers=headers,
        )
        assert bad_snooze.status_code == 422

        # 1. Bulk snooze c1 and c2 from shortlist
        snooze_res = client.post(
            "/api/recommendations/bulk-feedback",
            json={
                "ids": [c1, c2],
                "action": "maybe_later",
                "defer_until": "2027-03-01",
                "defer_reason": "date",
                "timezone": "UTC",
            },
            headers=headers,
        )
        assert snooze_res.status_code == 200, snooze_res.text
        snooze_data = snooze_res.json()
        assert snooze_data["updated"] == 2
        assert snooze_data["status"] == "maybe_later"
        assert snooze_data["defer_until"] == "2027-03-01"
        assert snooze_data["defer_reason"] == "date"
        assert len(snooze_data["decisions"]) == 2

        with connect() as con:
            rows = {
                int(r["id"]): (r["status"], r["defer_until"], r["defer_return_status"], r["shortlist_position"])
                for r in con.execute(
                    "SELECT id, status, defer_until, defer_return_status, shortlist_position "
                    "FROM candidates WHERE id IN (?,?,?)",
                    (c1, c2, c3),
                ).fetchall()
            }
        assert rows[c1] == ("maybe_later", "2027-03-01", "saved", 1)
        assert rows[c2] == ("maybe_later", "2027-03-01", "saved", 2)
        assert rows[c3] == ("saved", None, None, 3)

        # Undo bulk snooze restores both to saved with defer fields cleared and original positions intact
        undo_snooze = client.post(
            "/api/recommendations/bulk-undo",
            json={"decisions": snooze_data["decisions"]},
            headers=headers,
        )
        assert undo_snooze.status_code == 200, undo_snooze.text
        assert undo_snooze.json()["undone"] == 2

        with connect() as con:
            rows = {
                int(r["id"]): (r["status"], r["defer_until"], r["defer_return_status"], r["shortlist_position"])
                for r in con.execute(
                    "SELECT id, status, defer_until, defer_return_status, shortlist_position "
                    "FROM candidates WHERE id IN (?,?,?)",
                    (c1, c2, c3),
                ).fetchall()
            }
        assert rows[c1] == ("saved", None, None, 1)
        assert rows[c2] == ("saved", None, None, 2)
        assert rows[c3] == ("saved", None, None, 3)

        # 2. Bulk remove (restore) c1 and c2 from shortlist -> c3 compacts to position 1
        remove_res = client.post(
            "/api/recommendations/bulk-feedback",
            json={"ids": [c1, c2], "action": "restore"},
            headers=headers,
        )
        assert remove_res.status_code == 200, remove_res.text
        remove_data = remove_res.json()
        assert remove_data["updated"] == 2
        assert len(remove_data["decisions"]) == 2
        assert remove_data["positions"] == [{"id": c3, "shortlist_position": 1}]

        # Undo bulk remove restores c1, c2 to saved at positions 1, 2 and c3 back to 3
        undo_remove = client.post(
            "/api/recommendations/bulk-undo",
            json={"decisions": remove_data["decisions"]},
            headers=headers,
        )
        assert undo_remove.status_code == 200, undo_remove.text
        assert undo_remove.json()["undone"] == 2
        assert undo_remove.json()["positions"] == [
            {"id": c1, "shortlist_position": 1},
            {"id": c2, "shortlist_position": 2},
            {"id": c3, "shortlist_position": 3},
        ]



def test_bulk_shortlist_actions_handle_dnf_stopping_point_like_single_actions(
    tmp_path: Path, monkeypatch
):
    """Bulk snooze/remove must treat the DNF note as the single actions do."""
    monkeypatch.setattr(settings, "db", str(tmp_path / "bulk_dnf_note.db"))
    monkeypatch.setattr(settings, "backup_dir", "")

    with TestClient(app) as client:
        headers = authenticated_headers()
        with connect() as con:
            book = _insert_candidate(con, title="Stopped", author="Writer", status="saved")
            con.execute(
                "UPDATE candidates SET dnf_stopped_at='page 90' WHERE id=?", (book,)
            )
            con.commit()

        def stored() -> str | None:
            with connect() as con:
                return con.execute(
                    "SELECT dnf_stopped_at FROM candidates WHERE id=?", (book,)
                ).fetchone()[0]

        for body, expected in (
            ({"action": "maybe_later", "defer_until": "2099-01-01"}, "page 90"),
            ({"action": "restore"}, None),
        ):
            acted = client.post(
                "/api/recommendations/bulk-feedback",
                json={"ids": [book], **body},
                headers=headers,
            )
            assert acted.status_code == 200
            assert stored() == expected
            undone = client.post(
                "/api/recommendations/bulk-undo",
                json={"decisions": acted.json()["decisions"]},
                headers=headers,
            )
            assert undone.status_code == 200
            assert stored() == "page 90"


def test_bulk_edit_book_format_keeps_primary_copy_in_step(tmp_path: Path, monkeypatch):
    monkeypatch.setattr(settings, "db", str(tmp_path / "bulk_copy.db"))
    monkeypatch.setattr(settings, "backup_dir", "")

    with TestClient(app) as client:
        headers = authenticated_headers()
        with connect() as con:
            book = _insert_candidate(con, title="Copied", author="Writer", status="saved")
            con.execute("UPDATE candidates SET book_format='print' WHERE id=?", (book,))
            con.execute(
                "INSERT INTO book_copies(candidate_id, book_format, is_primary) "
                "VALUES(?, 'print', 1)",
                (book,),
            )
            con.commit()

        def copy_format() -> str | None:
            with connect() as con:
                return con.execute(
                    "SELECT book_format FROM book_copies WHERE candidate_id=?", (book,)
                ).fetchone()[0]

        edited = client.post(
            "/api/recommendations/bulk-edit",
            json={"ids": [book], "book_format": "ebook"},
            headers=headers,
        )
        assert edited.status_code == 200
        assert copy_format() == "ebook"

        restored = client.post(
            "/api/recommendations/bulk-edit",
            json={"restore_items": [{"id": book, "book_format": "print"}]},
            headers=headers,
        )
        assert restored.status_code == 200
        assert copy_format() == "print"


def test_bulk_remove_and_undo_succeeds_for_manual_check_and_mixed_shortlist_books(
    tmp_path: Path, monkeypatch
):
    """Bulk remove persists recommended/new/checked and bulk undo accepts checked without HTTP 409."""
    from afterword_engine.scoring import DORMANT_CHECK_STATUS, _ensure_manual_check_source

    monkeypatch.setattr(settings, "db", str(tmp_path / "bulk_manual_check_undo.db"))
    monkeypatch.setattr(settings, "backup_dir", "")

    with TestClient(app) as client:
        headers = authenticated_headers()
        with connect() as con:
            enabled_source_id = int(
                con.execute(
                    "INSERT INTO sources(name, kind, url, enabled) VALUES('Enabled Catalog', 'rss', 'https://example.test/enabled.xml', 1)"
                ).lastrowid
            )
            disabled_source_id = int(
                con.execute(
                    "INSERT INTO sources(name, kind, url, enabled) VALUES('Disabled Catalog', 'rss', 'https://example.test/disabled.xml', 0)"
                ).lastrowid
            )
            manual_source_id = _ensure_manual_check_source(con)

            def _insert_sourced(
                *,
                title: str,
                author: str,
                source_id: int,
                shortlist_position: int,
                dnf_stopped_at: str | None = None,
            ) -> int:
                cid = int(
                    con.execute(
                        "INSERT INTO candidates(normalized_key, title, author, source_id, status, shortlist_position, dnf_stopped_at, score) "
                        "VALUES(?, ?, ?, ?, 'saved', ?, ?, 85.0)",
                        (
                            f"{title.lower()}::{author.lower()}",
                            title,
                            author,
                            source_id,
                            shortlist_position,
                            dnf_stopped_at,
                        ),
                    ).lastrowid
                )
                con.execute(
                    "INSERT OR REPLACE INTO candidate_sources(candidate_id, source_id) VALUES(?, ?)",
                    (cid, source_id),
                )
                con.execute(
                    "INSERT OR REPLACE INTO candidate_quality(candidate_id, quality_status, quality_score, flags_json) "
                    "VALUES(?, 'accepted', 0.95, '[]')",
                    (cid,),
                )
                return cid

            eligible_id = _insert_sourced(
                title="Eligible Pick",
                author="Author One",
                source_id=enabled_source_id,
                shortlist_position=1,
            )
            disabled_id = _insert_sourced(
                title="Disabled Source Pick",
                author="Author Two",
                source_id=disabled_source_id,
                shortlist_position=2,
            )
            manual_id = _insert_sourced(
                title="Manual Check Pick",
                author="Author Three",
                source_id=manual_source_id,
                shortlist_position=3,
                dnf_stopped_at="chapter 4",
            )
            con.commit()

        remove_res = client.post(
            "/api/recommendations/bulk-feedback",
            json={"ids": [eligible_id, disabled_id, manual_id], "action": "restore"},
            headers=headers,
        )
        assert remove_res.status_code == 200, remove_res.text
        remove_data = remove_res.json()
        assert remove_data["updated"] == 3
        assert remove_data["status"] == "recommended"
        assert len(remove_data["decisions"]) == 3

        with connect() as con:
            rows = {
                int(r["id"]): (r["status"], r["dnf_stopped_at"])
                for r in con.execute(
                    "SELECT id, status, dnf_stopped_at FROM candidates WHERE id IN (?,?,?)",
                    (eligible_id, disabled_id, manual_id),
                ).fetchall()
            }
        assert rows[eligible_id] == ("recommended", None)
        assert rows[disabled_id] == ("new", None)
        assert rows[manual_id] == (DORMANT_CHECK_STATUS, None)

        undo_res = client.post(
            "/api/recommendations/bulk-undo",
            json={"decisions": remove_data["decisions"]},
            headers=headers,
        )
        assert undo_res.status_code == 200, undo_res.text
        assert undo_res.json()["undone"] == 3

        with connect() as con:
            restored_rows = {
                int(r["id"]): (r["status"], r["shortlist_position"], r["dnf_stopped_at"])
                for r in con.execute(
                    "SELECT id, status, shortlist_position, dnf_stopped_at FROM candidates WHERE id IN (?,?,?)",
                    (eligible_id, disabled_id, manual_id),
                ).fetchall()
            }
        assert restored_rows[eligible_id] == ("saved", 1, None)
        assert restored_rows[disabled_id] == ("saved", 2, None)
        assert restored_rows[manual_id] == ("saved", 3, "chapter 4")


def test_bulk_edit_shelf_location_syncs_primary_copy_and_supports_undo(
    tmp_path: Path, monkeypatch
):
    monkeypatch.setattr(settings, "db", str(tmp_path / "bulk_shelf.db"))
    monkeypatch.setattr(settings, "backup_dir", "")

    with TestClient(app) as client:
        headers = authenticated_headers()
        with connect() as con:
            r1 = _insert_read(con, title="Shelf Move Test One", author="Test Author A")
            r2 = _insert_read(con, title="Shelf Move Test Two", author="Test Author B")
            con.execute(
                "UPDATE reads SET shelf_location='Living Room > Bookcase A > Shelf 1' WHERE id=?",
                (r1,),
            )
            con.execute(
                "INSERT INTO book_copies(read_id, shelf_location, is_primary) "
                "VALUES(?, 'Living Room > Bookcase A > Shelf 1', 1)",
                (r1,),
            )
            c1 = _insert_candidate(
                con, title="Invisible Cities", author="Italo Calvino", status="saved"
            )
            con.execute(
                "UPDATE candidates SET shelf_location='Office > Shelf 1' WHERE id=?",
                (c1,),
            )
            con.execute(
                "INSERT INTO book_copies(candidate_id, shelf_location, is_primary) "
                "VALUES(?, 'Office > Shelf 1', 1)",
                (c1,),
            )
            con.commit()

        # Reading history bulk move + primary copy sync
        hist_move = client.post(
            "/api/reading-history/bulk-edit",
            json={
                "ids": [r1, r2],
                "shelf_location": "Living Room > Bookcase B > Shelf 2",
            },
            headers=headers,
        )
        assert hist_move.status_code == 200, hist_move.text
        hist_data = hist_move.json()
        assert hist_data["updated"] == 2
        by_id = {item["id"]: item for item in hist_data["items"]}
        assert by_id[r1]["shelf_location"] == "Living Room > Bookcase B > Shelf 2"
        assert (
            by_id[r1]["previous_shelf_location"] == "Living Room > Bookcase A > Shelf 1"
        )
        assert by_id[r2]["previous_shelf_location"] is None

        with connect() as con:
            assert (
                con.execute(
                    "SELECT shelf_location FROM book_copies WHERE read_id=? AND is_primary=1",
                    (r1,),
                ).fetchone()[0]
                == "Living Room > Bookcase B > Shelf 2"
            )

        # Undo restores both parent rows and primary copy
        hist_undo = client.post(
            "/api/reading-history/bulk-edit",
            json={
                "restore_items": [
                    {
                        "id": item["id"],
                        "shelf_location": item["previous_shelf_location"],
                    }
                    for item in hist_data["items"]
                ]
            },
            headers=headers,
        )
        assert hist_undo.status_code == 200, hist_undo.text
        with connect() as con:
            assert (
                con.execute(
                    "SELECT shelf_location FROM reads WHERE id=?", (r1,)
                ).fetchone()[0]
                == "Living Room > Bookcase A > Shelf 1"
            )
            assert (
                con.execute(
                    "SELECT shelf_location FROM reads WHERE id=?", (r2,)
                ).fetchone()[0]
                is None
            )
            assert (
                con.execute(
                    "SELECT shelf_location FROM book_copies WHERE read_id=? AND is_primary=1",
                    (r1,),
                ).fetchone()[0]
                == "Living Room > Bookcase A > Shelf 1"
            )

        # Clear with null on shortlist candidate + undo
        cand_clear = client.post(
            "/api/recommendations/bulk-edit",
            json={"ids": [c1], "shelf_location": None},
            headers=headers,
        )
        assert cand_clear.status_code == 200, cand_clear.text
        cand_data = cand_clear.json()
        assert cand_data["updated"] == 1
        assert cand_data["items"][0]["shelf_location"] is None
        assert cand_data["items"][0]["previous_shelf_location"] == "Office > Shelf 1"
        with connect() as con:
            assert (
                con.execute(
                    "SELECT shelf_location FROM book_copies WHERE candidate_id=? AND is_primary=1",
                    (c1,),
                ).fetchone()[0]
                is None
            )

        cand_undo = client.post(
            "/api/recommendations/bulk-edit",
            json={
                "restore_items": [
                    {
                        "id": c1,
                        "shelf_location": cand_data["items"][0][
                            "previous_shelf_location"
                        ],
                    }
                ]
            },
            headers=headers,
        )
        assert cand_undo.status_code == 200, cand_undo.text
        with connect() as con:
            assert (
                con.execute(
                    "SELECT shelf_location FROM candidates WHERE id=?", (c1,)
                ).fetchone()[0]
                == "Office > Shelf 1"
            )
            assert (
                con.execute(
                    "SELECT shelf_location FROM book_copies WHERE candidate_id=? AND is_primary=1",
                    (c1,),
                ).fetchone()[0]
                == "Office > Shelf 1"
            )

        # Reject >120 char shelf_location
        too_long = client.post(
            "/api/reading-history/bulk-edit",
            json={"ids": [r1], "shelf_location": "A" * 121},
            headers=headers,
        )
        assert too_long.status_code == 400


def test_shelf_locations_rename_atomic_prefix_and_rollback_on_overflow(
    tmp_path: Path, monkeypatch
):
    monkeypatch.setattr(settings, "db", str(tmp_path / "shelf_rename.db"))
    monkeypatch.setattr(settings, "backup_dir", "")

    with TestClient(app) as client:
        headers = authenticated_headers()
        with connect() as con:
            r_match = _insert_read(con, title="Book One", author="Author One")
            r_flat = _insert_read(con, title="Book Flat", author="Author Flat")
            r_other = _insert_read(con, title="Book Other", author="Author Other")
            con.execute(
                "UPDATE reads SET shelf_location='Office > Tall Case > Shelf 2' WHERE id=?",
                (r_match,),
            )
            con.execute(
                "UPDATE reads SET shelf_location='Bedroom shelf' WHERE id=?",
                (r_flat,),
            )
            con.execute(
                "UPDATE reads SET shelf_location='Living Room > Bookcase A > Shelf 1' WHERE id=?",
                (r_other,),
            )
            con.execute(
                "INSERT INTO book_copies(read_id, shelf_location, is_primary) "
                "VALUES(?, 'Office > Tall Case > Shelf 2', 1)",
                (r_match,),
            )
            c_match = _insert_candidate(
                con, title="Cand Match", author="Author C", status="saved"
            )
            con.execute(
                "UPDATE candidates SET shelf_location='Office > Tall Case' WHERE id=?",
                (c_match,),
            )
            con.execute(
                "INSERT INTO book_copies(candidate_id, shelf_location, is_primary) "
                "VALUES(?, 'Office > Tall Case', 1)",
                (c_match,),
            )
            con.commit()

        # Prefix rename updates book_copies, reads, and candidates atomically
        renamed = client.post(
            "/api/shelf-locations/rename",
            json={
                "from_path": "Office > Tall Case",
                "to_path": "Study > Tall Case",
            },
            headers=headers,
        )
        assert renamed.status_code == 200, renamed.text
        body = renamed.json()
        assert body["updated_reads"] == 1
        assert body["updated_candidates"] == 1
        assert body["updated_copies"] == 2
        assert body["total_updated"] == 4

        with connect() as con:
            assert (
                con.execute(
                    "SELECT shelf_location FROM reads WHERE id=?", (r_match,)
                ).fetchone()[0]
                == "Study > Tall Case > Shelf 2"
            )
            assert (
                con.execute(
                    "SELECT shelf_location FROM reads WHERE id=?", (r_other,)
                ).fetchone()[0]
                == "Living Room > Bookcase A > Shelf 1"
            )
            assert (
                con.execute(
                    "SELECT shelf_location FROM candidates WHERE id=?", (c_match,)
                ).fetchone()[0]
                == "Study > Tall Case"
            )
            assert (
                con.execute(
                    "SELECT shelf_location FROM book_copies WHERE read_id=?",
                    (r_match,),
                ).fetchone()[0]
                == "Study > Tall Case > Shelf 2"
            )

        # Flat label rename works
        flat_res = client.post(
            "/api/shelf-locations/rename",
            json={
                "from_path": "Bedroom shelf",
                "to_path": "Bedroom > Main Case",
            },
            headers=headers,
        )
        assert flat_res.status_code == 200, flat_res.text
        assert flat_res.json()["updated_reads"] == 1

        # Rollback: if any descendant would exceed 120 chars, reject with 400 and mutate 0 rows
        long_prefix = "Study > " + "X" * 105
        overflow = client.post(
            "/api/shelf-locations/rename",
            json={
                "from_path": "Study > Tall Case",
                "to_path": long_prefix,
            },
            headers=headers,
        )
        assert overflow.status_code == 400
        with connect() as con:
            assert (
                con.execute(
                    "SELECT shelf_location FROM candidates WHERE id=?", (c_match,)
                ).fetchone()[0]
                == "Study > Tall Case"
            )
            assert (
                con.execute(
                    "SELECT shelf_location FROM reads WHERE id=?", (r_match,)
                ).fetchone()[0]
                == "Study > Tall Case > Shelf 2"
            )

