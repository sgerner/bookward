import asyncio
import socket
import sys
from pathlib import Path

import httpx
import pytest
import respx

sys.path.insert(0, str(Path(__file__).resolve().parent))
from afterword_engine import covers, ingestion
from afterword_engine import main as main_module
from afterword_engine.config import settings
from afterword_engine.database import initialize, row, transaction
from afterword_engine.identity import read_metadata_identity_hash


ISBN13 = "9780593418574"
PINNED_ADDRESS = "93.184.216.34"


@pytest.fixture()
def database(tmp_path: Path):
    settings.db = str(tmp_path / "openlibrary-read-work.db")
    initialize()
    return settings.db


def test_recommendation_read_index_tracks_live_identity_inputs(database):
    with transaction() as con:
        read_id = con.execute(
            "INSERT INTO reads(title, author, source) VALUES ('Cache test', 'Example Author', 'test')"
        ).lastrowid
        initial, _ = main_module._recommendation_identity_context(con)
        assert main_module._recommendation_identity_context(con)[0] is initial

        read = con.execute("SELECT * FROM reads WHERE id=?", (read_id,)).fetchone()
        con.execute(
            "INSERT INTO read_metadata(read_id, verified_work_id, identity_provider, "
            "identity_provider_id, identity_hash) VALUES (?, ?, 'openlibrary', ?, ?)",
            (read_id, "/works/OL123W", "/works/OL123W", read_metadata_identity_hash(read)),
        )
        with_metadata, _ = main_module._recommendation_identity_context(con)
        assert with_metadata is not initial
        assert with_metadata.matches({"openlibrary_work_id": "/works/OL123W"})
        assert main_module._recommendation_identity_context(con)[0] is with_metadata

        con.execute("UPDATE reads SET title='Changed title' WHERE id=?", (read_id,))
        changed, _ = main_module._recommendation_identity_context(con)
        assert changed.matches({"title": "Changed title", "author": "Example Author"})
        assert not changed.matches({"openlibrary_work_id": "/works/OL123W"})


def test_rerank_uses_projected_history_in_legacy_prompt_order(database):
    with transaction() as con:
        con.execute("DELETE FROM reads")
        con.executemany(
            "INSERT INTO reads(title, author, source, read_at) VALUES (?, 'Author', 'test', ?)",
            [("Older", "2020-01-02"), ("Newest", "2022-01-02")],
        )
        _, projected = main_module._load_recommendation_read_context(con)
        queries = []
        con.set_trace_callback(queries.append)
        prompt_reads, _ = main_module._load_llm_rerank_inputs(con, [], projected_reads=projected)
        assert queries == []
        assert [item["title"] for item in prompt_reads] == ["Newest", "Older"]
        prompt_reads[0]["title"] = "Modified"
        assert projected[0]["title"] == "Newest"


def pin_openlibrary_dns(monkeypatch):
    monkeypatch.setattr(
        socket,
        "getaddrinfo",
        lambda *_args, **_kwargs: [
            (socket.AF_INET, socket.SOCK_STREAM, 6, "", (PINNED_ADDRESS, 443))
        ],
    )


@respx.mock
def test_openlibrary_isbn_redirect_fetches_the_safe_edition_path(monkeypatch):
    pin_openlibrary_dns(monkeypatch)
    isbn_url = f"https://{PINNED_ADDRESS}/isbn/{ISBN13}.json"
    edition_url = f"https://{PINNED_ADDRESS}/books/OL123M.json"
    isbn_route = respx.get(isbn_url).mock(
        return_value=httpx.Response(302, headers={"location": "/books/OL123M.json"})
    )
    edition_route = respx.get(edition_url).mock(
        return_value=httpx.Response(200, json={"key": "/books/OL123M"})
    )

    async def fetch_edition():
        async with ingestion._source_client() as client:
            return await ingestion._request_openlibrary_edition(client, ISBN13)

    response = asyncio.run(fetch_edition())

    assert response.status_code == 200
    assert isbn_route.call_count == 1
    assert edition_route.call_count == 1
    assert isbn_route.calls[0].request.headers["host"] == "openlibrary.org"
    assert edition_route.calls[0].request.headers["host"] == "openlibrary.org"
    assert edition_route.calls[0].request.url.path == "/books/OL123M.json"


@pytest.mark.parametrize(
    "location",
    [
        "https://attacker.example/books/OL123M.json",
        "http://openlibrary.org/books/OL123M.json",
        "https://openlibrary.org:8443/books/OL123M.json",
        "https://user@openlibrary.org/books/OL123M.json",
    ],
)
@respx.mock
def test_openlibrary_isbn_redirect_rejects_unsafe_destinations(
    location, monkeypatch
):
    pin_openlibrary_dns(monkeypatch)
    isbn_url = f"https://{PINNED_ADDRESS}/isbn/{ISBN13}.json"
    route = respx.get(isbn_url).mock(
        return_value=httpx.Response(302, headers={"location": location})
    )

    async def fetch_edition():
        async with ingestion._source_client() as client:
            return await ingestion._request_openlibrary_edition(client, ISBN13)

    with pytest.raises(ValueError, match="unsafe redirect"):
        asyncio.run(fetch_edition())

    assert route.call_count == 1


@respx.mock
def test_openlibrary_isbn_redirect_stops_after_the_redirect_limit(monkeypatch):
    pin_openlibrary_dns(monkeypatch)
    isbn_url = f"https://{PINNED_ADDRESS}/isbn/{ISBN13}.json"
    edition_url = f"https://{PINNED_ADDRESS}/books/OL123M.json"
    isbn_route = respx.get(isbn_url).mock(
        return_value=httpx.Response(302, headers={"location": "/books/OL123M.json"})
    )
    edition_route = respx.get(edition_url).mock(
        return_value=httpx.Response(302, headers={"location": "/books/OL123M.json"})
    )

    async def fetch_edition():
        async with ingestion._source_client() as client:
            return await ingestion._request_openlibrary_edition(client, ISBN13)

    with pytest.raises(httpx.TooManyRedirects):
        asyncio.run(fetch_edition())

    assert isbn_route.call_count + edition_route.call_count == (
        ingestion.READ_WORK_IDENTITY_MAX_REDIRECTS + 1
    )


def test_edition_work_id_requires_the_requested_isbn_and_one_valid_work():
    valid_edition = {
        "isbn_13": [ISBN13],
        "works": [{"key": "/works/OL123W"}],
    }
    assert ingestion._openlibrary_work_from_edition(valid_edition, ISBN13) == "/works/OL123W"

    wrong_isbn = {**valid_edition, "isbn_13": ["9780061120084"]}
    assert ingestion._openlibrary_work_from_edition(wrong_isbn, ISBN13) == ""

    invalid_checksum = {**valid_edition, "isbn_13": ["9780593418575"]}
    assert ingestion._openlibrary_work_from_edition(invalid_checksum, ISBN13) == ""

    invalid_work = {**valid_edition, "works": [{"key": "/works/not-a-work"}]}
    assert ingestion._openlibrary_work_from_edition(invalid_work, ISBN13) == ""

    ambiguous_works = {
        **valid_edition,
        "works": [{"key": "/works/OL123W"}, {"key": "/works/OL456W"}],
    }
    assert ingestion._openlibrary_work_from_edition(ambiguous_works, ISBN13) == ""


def test_failed_lookup_timestamp_blocks_immediate_retry_but_allows_stale_retry(
    database, monkeypatch
):
    with transaction() as con:
        source_id = con.execute(
            "SELECT id FROM sources WHERE url='builtin://upcoming'"
        ).fetchone()[0]
        candidate_id = con.execute(
            "INSERT INTO candidates(title,author,source_url,source_id,score,status,normalized_key) "
            "VALUES(?,?,?,?,?,'new',?)",
            (
                "Another Book",
                "Retry Writer",
                "https://example.test/another-book",
                source_id,
                95,
                "another-book-retry-writer",
            ),
        ).lastrowid
        con.execute(
            "UPDATE candidate_quality SET quality_status='accepted',provider='openlibrary',"
            "provider_id='/works/OL456W',work_id='/works/OL456W' WHERE candidate_id=?",
            (candidate_id,),
        )
        read_id = con.execute(
            "INSERT INTO reads(title,author,isbn,source) VALUES(?,?,?,'test')",
            ("A Different Edition", "Retry Writer", ISBN13),
        ).lastrowid

    attempts = []

    async def failed_lookup(_client, isbn13):
        attempts.append(isbn13)
        raise httpx.ConnectError("temporary Open Library failure")

    monkeypatch.setattr(ingestion, "_request_openlibrary_edition", failed_lookup)
    monkeypatch.setattr(covers, "OPEN_LIBRARY_MIN_REQUEST_INTERVAL_SECONDS", 0)

    first = asyncio.run(ingestion.refresh_read_work_identities())
    attempted_at = row(
        "SELECT openlibrary_lookup_attempted_at FROM reads WHERE id=?", (read_id,)
    )["openlibrary_lookup_attempted_at"]
    assert first == {"checked": 1, "matched": 0, "lookup_failures": 1, "remaining": 0}
    assert attempted_at
    assert attempts == [ISBN13]

    recent_retry = asyncio.run(ingestion.refresh_read_work_identities())
    assert recent_retry["checked"] == 0
    assert attempts == [ISBN13]

    with transaction() as con:
        con.execute(
            "UPDATE reads SET openlibrary_lookup_attempted_at='2000-01-01T00:00:00+00:00' WHERE id=?",
            (read_id,),
        )

    stale_retry = asyncio.run(ingestion.refresh_read_work_identities())
    assert stale_retry == {"checked": 1, "matched": 0, "lookup_failures": 1, "remaining": 0}
    assert attempts == [ISBN13, ISBN13]


def test_refresh_read_work_identities_resolves_coauthor_collisions_without_suffix_false_hits(
    database, monkeypatch
):
    secondary_isbn = "9780060853983"
    suffix_isbn = "9780307474278"
    with transaction() as con:
        source_id = con.execute(
            "SELECT id FROM sources WHERE url='builtin://upcoming'"
        ).fetchone()[0]
        con.execute("UPDATE candidates SET status='rejected'")
        cand_multi = con.execute(
            "INSERT INTO candidates(title,author,source_url,source_id,score,status,normalized_key) "
            "VALUES(?,?,?,?,?,'recommended',?)",
            (
                "The Golden Compass",
                "Philip Pullman & Chris Wormell",
                "https://example.test/golden-compass",
                source_id,
                96,
                "golden-compass-coauthor",
            ),
        ).lastrowid
        cand_secondary = con.execute(
            "INSERT INTO candidates(title,author,source_url,source_id,score,status,normalized_key) "
            "VALUES(?,?,?,?,?,'recommended',?)",
            (
                "Agnes Nutter Prophecies",
                "Terry Pratchett",
                "https://example.test/agnes-nutter",
                source_id,
                94,
                "agnes-nutter-secondary",
            ),
        ).lastrowid
        cand_suffix = con.execute(
            "INSERT INTO candidates(title,author,source_url,source_id,score,status,normalized_key) "
            "VALUES(?,?,?,?,?,'recommended',?)",
            (
                "Unrelated Work",
                "Walter M. Miller, Jr.",
                "https://example.test/unrelated-jr",
                source_id,
                92,
                "unrelated-jr",
            ),
        ).lastrowid
        for cid, work_id in (
            (cand_multi, "/works/OL111W"),
            (cand_secondary, "/works/OL222W"),
            (cand_suffix, "/works/OL333W"),
        ):
            con.execute(
                "UPDATE candidate_quality SET quality_status='accepted',provider='openlibrary',"
                "provider_id=?,work_id=? WHERE candidate_id=?",
                (work_id, work_id, cid),
            )
        read_single = con.execute(
            "INSERT INTO reads(title,author,isbn,source) VALUES(?,?,?,'goodreads_rss')",
            ("Northern Lights", "Philip Pullman", ISBN13),
        ).lastrowid
        read_additional = con.execute(
            "INSERT INTO reads(title,author,additional_authors,isbn,source) "
            "VALUES(?,?,?,?,'goodreads_csv')",
            ("Good Omens", "Neil Gaiman", "Terry Pratchett", secondary_isbn),
        ).lastrowid
        read_suffix = con.execute(
            "INSERT INTO reads(title,author,isbn,source) VALUES(?,?,?,'goodreads_csv')",
            ("Slaughterhouse-Five", "Kurt Vonnegut, Jr.", suffix_isbn),
        ).lastrowid

    looked_up = []

    async def fake_edition_lookup(_client, isbn13):
        looked_up.append(isbn13)
        work_map = {
            ISBN13: "/works/OL111W",
            secondary_isbn: "/works/OL222W",
        }
        return httpx.Response(
            200,
            json={
                "isbn_13": [isbn13],
                "works": [{"key": work_map[isbn13]}],
            },
            request=httpx.Request("GET", f"https://openlibrary.org/isbn/{isbn13}.json"),
        )

    monkeypatch.setattr(ingestion, "_request_openlibrary_edition", fake_edition_lookup)
    monkeypatch.setattr(covers, "OPEN_LIBRARY_MIN_REQUEST_INTERVAL_SECONDS", 0)

    result = asyncio.run(ingestion.refresh_read_work_identities())
    assert result == {"checked": 2, "matched": 2, "lookup_failures": 0, "remaining": 0}
    assert set(looked_up) == {ISBN13, secondary_isbn}
    assert suffix_isbn not in looked_up
    assert row("SELECT openlibrary_work_id FROM reads WHERE id=?", (read_single,)) == {
        "openlibrary_work_id": "/works/OL111W"
    }
    assert row("SELECT openlibrary_work_id FROM reads WHERE id=?", (read_additional,)) == {
        "openlibrary_work_id": "/works/OL222W"
    }
    assert row("SELECT openlibrary_work_id FROM reads WHERE id=?", (read_suffix,)) == {
        "openlibrary_work_id": ""
    }


def test_csv_upload_offloads_to_worker_thread_orders_score_before_identities_and_requeues_score_on_match(
    tmp_path: Path, monkeypatch
):
    from fastapi.testclient import TestClient

    from afterword_engine import backups, main
    from afterword_engine.database import connect
    from auth_helpers import authenticated_headers

    db_path = tmp_path / "csv-jobs.db"
    monkeypatch.setattr(settings, "db", str(db_path))
    initialize(seed_demo=False)

    # Seed an already-running score job to prove CSV import queues a follow-up score job
    # ahead of read_work_identities instead of deduping onto the stale running score job.
    with transaction() as con:
        con.execute(
            "INSERT INTO jobs(id, kind, status) VALUES('in-flight-score', 'score', 'running')"
        )

    thread_ids: list[int] = []
    real_commit = main._commit_csv_upload_import

    def tracked_commit(payload: bytes):
        import threading

        thread_ids.append(threading.get_ident())
        return real_commit(payload)

    monkeypatch.setattr(main, "_commit_csv_upload_import", tracked_commit)

    import threading

    caller_tid = threading.get_ident()
    csv_bytes = (
        "Title,Authors,Read Status,Star Rating,ISBN/UID\n"
        "Piranesi,Susanna Clarke,read,4.75,9781635575637\n"
    ).encode("utf-8")

    with TestClient(main.app, headers=authenticated_headers()) as client:
        res = client.post(
            "/api/import/csv",
            files={"file": ("storygraph.csv", csv_bytes, "text/csv")},
        )
        assert res.status_code == 200
        payload = res.json()
        assert payload["imported"] == 1
        assert payload["source"] == "storygraph_csv"
        assert payload["job_id"] != "in-flight-score"

    assert len(thread_ids) == 1
    assert thread_ids[0] != caller_tid

    with connect() as con:
        queued_jobs = con.execute(
            "SELECT rowid, id, kind, status FROM jobs WHERE status='queued' ORDER BY rowid ASC"
        ).fetchall()
    assert [(r["kind"], r["status"]) for r in queued_jobs] == [
        ("score", "queued"),
        ("read_work_identities", "queued"),
    ]
    assert queued_jobs[0]["id"] == payload["job_id"]

    # When read_work_identities finishes and resolves >= 1 work ID, it queues follow-up score + read_metadata.
    with transaction() as con:
        con.execute("DELETE FROM jobs")
        con.execute(
            "INSERT INTO jobs(id, kind, status) VALUES('running-score-2', 'score', 'running')"
        )
    main._finish_read_work_identities_job(
        {"checked": 1, "matched": 1, "lookup_failures": 0, "remaining": 0}
    )
    with connect() as con:
        followup_kinds = [
            r["kind"]
            for r in con.execute(
                "SELECT kind FROM jobs WHERE status='queued' ORDER BY rowid ASC"
            ).fetchall()
        ]
    assert followup_kinds == ["score", "read_metadata"]

    # In-flight CSV upload across a profile restore fails closed with 409 via restore-epoch fencing
    # and never mutates the restored database.
    backup_dir = tmp_path / "csv-backups"
    monkeypatch.setattr(settings, "backup_dir", str(backup_dir))
    headers = authenticated_headers()
    snapshot = backups.create_backup()

    async def verify_in_flight_restore_fence():
        entered_worker = asyncio.Event()
        release_worker = asyncio.Event()

        def delayed_commit(payload: bytes):
            loop.call_soon_threadsafe(entered_worker.set)
            import time

            deadline = time.monotonic() + 2.0
            while not release_worker.is_set() and time.monotonic() < deadline:
                time.sleep(0.01)
            return real_commit(payload)

        loop = asyncio.get_running_loop()
        monkeypatch.setattr(main, "_commit_csv_upload_import", delayed_commit)
        transport = httpx.ASGITransport(app=main.app)
        async with httpx.AsyncClient(
            transport=transport, base_url="http://testserver", headers=headers
        ) as async_client:
            upload_task = asyncio.create_task(
                async_client.post(
                    "/api/import/csv",
                    files={
                        "file": (
                            "blocked.csv",
                            b"Title,Authors,Read Status,Star Rating\nBlocked Book,Author,read,4\n",
                            "text/csv",
                        )
                    },
                )
            )
            await asyncio.wait_for(entered_worker.wait(), timeout=2)
            restore_res = await async_client.post(
                f"/api/backups/{snapshot['id']}/restore", json={}
            )
            assert restore_res.status_code == 200
            release_worker.set()
            fenced = await asyncio.wait_for(upload_task, timeout=2)
            assert fenced.status_code == 409
            assert "restored" in fenced.json()["detail"].lower()

    asyncio.run(verify_in_flight_restore_fence())
    with connect() as con:
        assert (
            con.execute("SELECT 1 FROM reads WHERE title='Blocked Book'").fetchone()
            is None
        )

    # Atomic BEGIN IMMEDIATE rollback: if job enqueue fails mid-commit, neither reads nor shelves commit.
    monkeypatch.setattr(main, "_commit_csv_upload_import", real_commit)

    def boom_enqueue(*_args, **_kwargs):
        raise RuntimeError("simulated job queue failure")

    monkeypatch.setattr(main, "_enqueue_job_in_connection", boom_enqueue)
    with pytest.raises(RuntimeError, match="simulated job queue failure"):
        with TestClient(main.app, headers=headers) as client:
            client.post(
                "/api/import/csv",
                files={
                    "file": (
                        "atomic.csv",
                        b"Title,Authors,Read Status,Star Rating\nRollback Read,Author,read,5\nRollback Queue,Author,to-read,\n",
                        "text/csv",
                    )
                },
            )
    with connect() as con:
        assert (
            con.execute("SELECT 1 FROM reads WHERE title='Rollback Read'").fetchone()
            is None
        )
        assert (
            con.execute(
                "SELECT 1 FROM goodreads_shelf_items WHERE title='Rollback Queue'"
            ).fetchone()
            is None
        )
