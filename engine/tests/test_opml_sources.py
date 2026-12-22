from __future__ import annotations

import asyncio
from collections import Counter
import json
from pathlib import Path
import socket
import threading
import time
import uuid
import xml.etree.ElementTree as ET

from fastapi.testclient import TestClient
import httpx
import pytest
import respx

from auth_helpers import authenticated_headers

from afterword_engine import opml, profiles, security
from afterword_engine.config import settings
from afterword_engine.database import initialize, row, rows, transaction
from afterword_engine.main import app, handle_job
from afterword_engine.opml import (
    OPML_DNS_CONCURRENCY,
    OPML_DNS_HOST_TIMEOUT_SECONDS,
    OPML_DNS_PER_IMPORT_CONCURRENCY,
    OPML_DNS_TOTAL_TIMEOUT_SECONDS,
    OPML_MAX_BYTES,
    OPML_MAX_SKIP_REASONS,
    import_opml_sources,
)
from afterword_engine.tenancy import current_profile_id, profile_scope


@pytest.fixture()
def database(tmp_path: Path, monkeypatch: pytest.MonkeyPatch):
    monkeypatch.setattr(settings, "db", str(tmp_path / "opml-test.db"))
    monkeypatch.setattr(settings, "backup_dir", str(tmp_path / "backups"))
    initialize()
    profiles.initialize_auth()
    return settings.db


def _mock_public_dns(monkeypatch: pytest.MonkeyPatch, mapping: dict[str, str]) -> None:
    def fake_getaddrinfo(host: str, port: int, *args, **kwargs):
        ip = mapping.get(host.lower().rstrip("."))
        if not ip:
            raise socket.gaierror("Name or service not known")
        return [(socket.AF_INET, socket.SOCK_STREAM, 6, "", (ip, port))]

    monkeypatch.setattr(socket, "getaddrinfo", fake_getaddrinfo)


def test_opml_nested_outlines_lifecycle_filters_and_reupload_dedupe(
    database, monkeypatch: pytest.MonkeyPatch
):
    _mock_public_dns(
        monkeypatch,
        {
            "reactor.example": "93.184.216.34",
            "www.locus.example": "93.184.216.35",
            "bookseller.example": "93.184.216.36",
        },
    )
    opml_xml = b"""<?xml version="1.0" encoding="UTF-8"?>
<opml version="2.0">
  <head><title>Book Subscriptions</title></head>
  <body>
    <outline text="Speculative Fiction">
      <outline text="Magazines">
        <outline type="rss" text="Reactor Label" title="Reactor Magazine" xmlUrl="https://reactor.example/feed.xml" htmlUrl="https://reactor.example/" />
        <outline type="rss" text="" xmlUrl="https://www.locus.example/rss" />
      </outline>
      <outline type="rss" text="Duplicate Reactor" xmlUrl="https://REACTOR.example/feed.xml" />
    </outline>
    <outline version="1.0" text="Indie Bookseller" url="https://bookseller.example/new.atom" />
  </body>
</opml>
"""

    headers = authenticated_headers()
    with TestClient(app) as client:
        first = client.post(
            "/api/sources/opml",
            headers=headers,
            files={"file": ("feeds.opml", opml_xml, "text/x-opml")},
            data={
                "lifecycle": "one_time",
                "filters": json.dumps(
                    {
                        "include_genres": ["science fiction", "fantasy"],
                        "exclude_genres": ["romance"],
                    }
                ),
            },
        )
        assert first.status_code == 200, first.text
        payload = first.json()
        assert payload["imported"] == 3
        assert payload["duplicates"] == 1
        assert payload["skipped"] == 0
        assert payload["skip_reasons"] == []
        assert payload["lifecycle"] == "one_time"
        assert payload["filters"] == {
            "include_genres": ["science fiction", "fantasy"],
            "exclude_genres": ["romance"],
        }
        assert payload["job_id"] is not None

        queued_jobs = rows("SELECT id, kind, status FROM jobs WHERE kind='sync'")
        assert len(queued_jobs) == 1
        assert queued_jobs[0]["id"] == payload["job_id"]
        assert queued_jobs[0]["status"] == "queued"

        inserted = rows(
            "SELECT name, url, enabled, lifecycle, filters FROM sources WHERE id IN (?,?,?) ORDER BY id",
            tuple(payload["source_ids"]),
        )
        assert [item["name"] for item in inserted] == [
            "Reactor Magazine",
            "locus.example",
            "Indie Bookseller",
        ]
        assert [item["url"] for item in inserted] == [
            "https://reactor.example/feed.xml",
            "https://www.locus.example/rss",
            "https://bookseller.example/new.atom",
        ]
        assert all(item["enabled"] == 1 for item in inserted)
        assert all(item["lifecycle"] == "one_time" for item in inserted)
        assert all(
            json.loads(item["filters"])
            == {
                "include_genres": ["science fiction", "fantasy"],
                "exclude_genres": ["romance"],
            }
            for item in inserted
        )

        # Clear queued job so we verify re-uploading queues zero new sync jobs.
        with transaction() as con:
            con.execute("DELETE FROM jobs")

        second = client.post(
            "/api/sources/opml",
            headers=headers,
            files={"file": ("feeds.opml", opml_xml, "text/x-opml")},
        )
        assert second.status_code == 200, second.text
        repeat = second.json()
        assert repeat["imported"] == 0
        assert repeat["duplicates"] == 4
        assert repeat["skipped"] == 0
        assert repeat["job_id"] is None
        assert rows("SELECT id FROM jobs WHERE kind='sync'") == []


def test_opml_skips_http_ssrf_inline_nyt_and_missing_urls_with_bounded_reasons(
    database, monkeypatch: pytest.MonkeyPatch
):
    _mock_public_dns(
        monkeypatch,
        {
            "valid.example": "93.184.216.34",
            "private.example": "10.0.0.25",
            "loopback.example": "127.0.0.1",
            "linklocal.example": "169.254.169.254",
        },
    )

    extra_invalid = "\n".join(
        f'<outline type="rss" text="HTTP {idx}" xmlUrl="http://plain-{idx}.example/feed.xml" />'
        for idx in range(30)
    )
    opml_xml = f"""<?xml version="1.0" encoding="UTF-8"?>
<opml version="1.0">
  <body>
    <outline type="rss" text="Valid Feed" xmlUrl="https://valid.example/books.xml?token=secret123" />
    <outline type="rss" text="HTTP Feed" xmlUrl="http://valid.example/insecure.xml" />
    <outline type="rss" text="Private IP" xmlUrl="https://private.example/internal.xml" />
    <outline type="rss" text="Loopback IP" xmlUrl="https://loopback.example/local.xml" />
    <outline type="rss" text="Metadata SSRF" xmlUrl="https://linklocal.example/meta.xml" />
    <outline type="rss" text="Localhost" xmlUrl="https://localhost/feed.xml" />
    <outline type="rss" text="Inline NYT Key" xmlUrl="https://api.nytimes.com/svc/books/v3/lists/overview.json?api-key=SUPER_SECRET_NYT_KEY" />
    <outline type="rss" text="Missing URL" />
    {extra_invalid}
  </body>
</opml>
""".encode("utf-8")

    headers = authenticated_headers()
    with TestClient(app) as client:
        res = client.post(
            "/api/sources/opml",
            headers=headers,
            files={"file": ("mixed.xml", opml_xml, "application/xml")},
        )
        assert res.status_code == 200, res.text
        body = res.json()
        assert body["imported"] == 1
        assert body["duplicates"] == 0
        assert body["skipped"] == 37
        assert len(body["skip_reasons"]) == OPML_MAX_SKIP_REASONS
        serialized = json.dumps(body)
        assert "SUPER_SECRET_NYT_KEY" not in serialized
        reasons_text = " | ".join(item["reason"] for item in body["skip_reasons"])
        assert "HTTPS" in reasons_text
        assert "Private, loopback, and link-local" in reasons_text
        assert "Local addresses" in reasons_text
        assert "NYT credentials" in reasons_text
        assert "Missing feed URL" in reasons_text


def test_opml_deduplicates_shared_hosts_isolates_bad_urls_and_parses_each_url_once(
    database, monkeypatch: pytest.MonkeyPatch
):
    dns_calls: Counter[tuple[str, int]] = Counter()
    lock = threading.Lock()
    mapping = {
        "shared.example": "93.184.216.34",
        "dead.example": "",
    }

    def counting_getaddrinfo(host: str, port: int, *args, **kwargs):
        normalized_host = host.lower().rstrip(".")
        with lock:
            dns_calls[(normalized_host, int(port))] += 1
        ip = mapping.get(normalized_host)
        if not ip:
            raise socket.gaierror("Name or service not known")
        return [(socket.AF_INET, socket.SOCK_STREAM, 6, "", (ip, port))]

    monkeypatch.setattr(socket, "getaddrinfo", counting_getaddrinfo)

    validated_inputs: list[str] = []
    real_adapter = opml._HTTP_URL_ADAPTER

    class _SpyAdapter:
        def validate_python(self, value: str):
            validated_inputs.append(value)
            return real_adapter.validate_python(value)

    monkeypatch.setattr(opml, "_HTTP_URL_ADAPTER", _SpyAdapter())

    opml_xml = b"""<?xml version="1.0" encoding="UTF-8"?>
<opml version="2.0">
  <body>
    <outline text="Credential Poison" xmlUrl="https://user:pass@shared.example/poison.xml" />
    <outline text="Bad Port Poison" xmlUrl="https://shared.example:99999/bad-port.xml" />
    <outline text="Shared One" xmlUrl="https://shared.example/feed-1.xml" />
    <outline text="Shared Two" xmlUrl="https://SHARED.example.:443/feed-2.xml" />
    <outline text="SharedExactDupe" xmlUrl="https://shared.example/feed-1.xml" />
    <outline text="Dead First" xmlUrl="https://dead.example/first.xml?token=alpha" />
    <outline text="Alt Port One" xmlUrl="https://shared.example:8443/feed-3.xml" />
    <outline text="Alt Port Two" xmlUrl="https://shared.example:8443/feed-4.xml" />
    <outline text="Dead Second" xmlUrl="https://dead.example/second.xml?token=beta" />
  </body>
</opml>
"""

    headers = authenticated_headers()
    with TestClient(app) as client:
        res = client.post(
            "/api/sources/opml",
            headers=headers,
            files={"file": ("shared.opml", opml_xml, "text/x-opml")},
        )
        assert res.status_code == 200, res.text
        body = res.json()
        assert body["imported"] == 4
        assert body["duplicates"] == 1
        assert body["skipped"] == 4
        assert [item["url"] for item in body["skip_reasons"]] == [
            "https://shared.example/poison.xml",
            "[redacted URL]",
            "https://dead.example/first.xml?[redacted]",
            "https://dead.example/second.xml?[redacted]",
        ]
        assert [item["reason"] for item in body["skip_reasons"]] == [
            "Invalid public URL",
            "Invalid public URL",
            "Host could not be resolved",
            "Host could not be resolved",
        ]

        inserted = rows(
            "SELECT name, url FROM sources WHERE id IN (?,?,?,?) ORDER BY id",
            tuple(body["source_ids"]),
        )
        assert [item["name"] for item in inserted] == [
            "Shared One",
            "Shared Two",
            "Alt Port One",
            "Alt Port Two",
        ]

    assert dns_calls == Counter(
        {
            ("shared.example", 443): 1,
            ("shared.example", 8443): 1,
            ("dead.example", 443): 1,
        }
    )
    candidate_urls = {
        "https://user:pass@shared.example/poison.xml",
        "https://shared.example:99999/bad-port.xml",
        "https://shared.example/feed-1.xml",
        "https://SHARED.example.:443/feed-2.xml",
        "https://dead.example/first.xml?token=alpha",
        "https://shared.example:8443/feed-3.xml",
        "https://shared.example:8443/feed-4.xml",
        "https://dead.example/second.xml?token=beta",
    }
    candidate_parse_counts = Counter(
        url for url in validated_inputs if url in candidate_urls
    )
    assert candidate_parse_counts == {url: 1 for url in candidate_urls}


def test_opml_resolves_slow_hosts_concurrently_with_deterministic_order(
    database, monkeypatch: pytest.MonkeyPatch
):
    second_account = profiles.create_account(
        "parallel-reader", "parallel-reader-strong-password", role="user"
    )
    target_profile_id = second_account["profile_id"]
    with profile_scope(target_profile_id):
        initialize()

    host_count = 6
    barrier = threading.Barrier(host_count, timeout=5.0)
    release_events = [threading.Event() for _ in range(host_count)]
    observed_profiles: list[str | None] = []
    completion_order: list[str] = []
    lock = threading.Lock()

    def concurrent_getaddrinfo(host: str, port: int, *args, **kwargs):
        normalized = host.lower().rstrip(".")
        idx = int(normalized.split("-")[1].split(".")[0])
        with lock:
            observed_profiles.append(current_profile_id())
        party = barrier.wait(timeout=5.0)
        if party == 0:
            # Release hosts in reverse index order so worker futures complete out of document order.
            for rev_idx in reversed(range(host_count)):
                release_events[rev_idx].set()
        assert release_events[idx].wait(timeout=5.0)
        # Ensure host-5 finishes before host-0.
        time.sleep((host_count - 1 - idx) * 0.004)
        with lock:
            completion_order.append(normalized)
        if idx in {1, 4}:
            raise socket.gaierror("Timed out")
        return [
            (
                socket.AF_INET,
                socket.SOCK_STREAM,
                6,
                "",
                (f"93.184.216.{40 + idx}", port),
            )
        ]

    monkeypatch.setattr(socket, "getaddrinfo", concurrent_getaddrinfo)

    outlines = [
        '<outline type="rss" text="Local Skip Before" xmlUrl="http://plain.example/before.xml" />',
        *[
            f'<outline type="rss" text="Host {idx}" xmlUrl="https://slow-{idx}.example/feed.xml" />'
            for idx in range(host_count)
        ],
        '<outline type="rss" text="Local Skip After" xmlUrl="https://localhost/after.xml" />',
    ]
    opml_xml = (
        '<?xml version="1.0" encoding="UTF-8"?><opml version="2.0"><body>'
        + "".join(outlines)
        + "</body></opml>"
    ).encode("utf-8")

    with profile_scope(target_profile_id):
        result = import_opml_sources(opml_xml)
        inserted = rows(
            "SELECT name, url FROM sources WHERE id IN (?,?,?,?) ORDER BY id",
            tuple(result["source_ids"]),
        )

    assert observed_profiles == [target_profile_id] * host_count
    assert completion_order[0] == "slow-5.example"
    assert result["imported"] == 4
    assert result["skipped"] == 4
    assert [item["name"] for item in inserted] == [
        "Host 0",
        "Host 2",
        "Host 3",
        "Host 5",
    ]
    assert [item["url"] for item in result["skip_reasons"]] == [
        "http://plain.example/before.xml",
        "https://slow-1.example/feed.xml",
        "https://slow-4.example/feed.xml",
        "https://localhost/after.xml",
    ]


def test_opml_caps_dns_worker_concurrency_and_skips_executor_for_zero_or_one_target(
    database, monkeypatch: pytest.MonkeyPatch
):
    assert OPML_DNS_CONCURRENCY == 16
    assert OPML_DNS_PER_IMPORT_CONCURRENCY == 8
    assert OPML_DNS_HOST_TIMEOUT_SECONDS == 5.0
    assert OPML_DNS_TOTAL_TIMEOUT_SECONDS == 15.0

    opml.shutdown_opml_resolver(wait=True)
    real_executor = opml.ThreadPoolExecutor

    def forbidden_executor(*args, **kwargs):
        raise AssertionError("ThreadPoolExecutor must not be created for 0 targets")

    # Zero-target upload (only local/invalid skips) must avoid creating ThreadPoolExecutor.
    monkeypatch.setattr(opml, "ThreadPoolExecutor", forbidden_executor)
    zero_target_xml = b"""<?xml version="1.0" encoding="UTF-8"?>
<opml version="2.0">
  <body>
    <outline text="Local" xmlUrl="https://localhost/skip.xml" />
  </body>
</opml>
"""
    zero_res = import_opml_sources(zero_target_xml)
    assert zero_res["imported"] == 0
    assert zero_res["skipped"] == 1

    # Single-target upload uses the shared executor so single-target lookups honor DNS timeouts.
    monkeypatch.setattr(opml, "ThreadPoolExecutor", real_executor)
    dns_calls: list[str] = []

    def single_target_dns(host: str, port: int, *args, **kwargs):
        dns_calls.append(host.lower().rstrip("."))
        return [(socket.AF_INET, socket.SOCK_STREAM, 6, "", ("93.184.216.34", port))]

    monkeypatch.setattr(socket, "getaddrinfo", single_target_dns)

    single_host_xml = b"""<?xml version="1.0" encoding="UTF-8"?>
<opml version="2.0">
  <body>
    <outline text="One" xmlUrl="https://single-host.example/one.xml" />
    <outline text="Two" xmlUrl="https://single-host.example/two.xml" />
    <outline text="Local" xmlUrl="https://localhost/skip.xml" />
  </body>
</opml>
"""
    first = import_opml_sources(single_host_xml)
    assert first["imported"] == 2
    assert first["skipped"] == 1
    assert dns_calls == ["single-host.example"]

    # Re-uploading has 0 lookup targets (2 duplicates + 1 local skip) and skips executor creation.
    opml.shutdown_opml_resolver(wait=True)
    monkeypatch.setattr(opml, "ThreadPoolExecutor", forbidden_executor)
    second = import_opml_sources(single_host_xml)
    assert second["imported"] == 0
    assert second["duplicates"] == 2
    assert second["skipped"] == 1
    assert dns_calls == ["single-host.example"]

    # Verify a stalled single-target lookup times out cleanly within OPML_DNS_HOST_TIMEOUT_SECONDS.
    monkeypatch.setattr(opml, "ThreadPoolExecutor", real_executor)
    monkeypatch.setattr(opml, "OPML_DNS_HOST_TIMEOUT_SECONDS", 0.05)
    monkeypatch.setattr(opml, "OPML_DNS_TOTAL_TIMEOUT_SECONDS", 1.0)
    release_single = threading.Event()

    def stalled_single_dns(host: str, port: int, *args, **kwargs):
        release_single.wait(timeout=5.0)
        return [(socket.AF_INET, socket.SOCK_STREAM, 6, "", ("93.184.216.34", port))]

    monkeypatch.setattr(socket, "getaddrinfo", stalled_single_dns)
    stalled_single_xml = b"""<?xml version="1.0" encoding="UTF-8"?>
<opml version="2.0">
  <body>
    <outline text="Stalled Single" xmlUrl="https://stalled-single.example/feed.xml" />
  </body>
</opml>
"""
    try:
        started = time.monotonic()
        stalled_res = import_opml_sources(stalled_single_xml)
        elapsed = time.monotonic() - started
        assert stalled_res["imported"] == 0
        assert stalled_res["skipped"] == 1
        assert stalled_res["skip_reasons"] == [
            {
                "url": "https://stalled-single.example/feed.xml",
                "reason": "Host resolution timed out",
            }
        ]
        assert elapsed < 0.5
    finally:
        release_single.set()
        opml.shutdown_opml_resolver(wait=True)

    # Verify OPML_DNS_CONCURRENCY bounds active worker threads when many unique hosts are uploaded.
    monkeypatch.setattr(opml, "OPML_DNS_HOST_TIMEOUT_SECONDS", 5.0)
    monkeypatch.setattr(opml, "OPML_DNS_TOTAL_TIMEOUT_SECONDS", 15.0)
    monkeypatch.setattr(opml, "OPML_DNS_CONCURRENCY", 3)

    active = 0
    max_active = 0
    lock = threading.Lock()

    def bounded_dns(host: str, port: int, *args, **kwargs):
        nonlocal active, max_active
        with lock:
            active += 1
            max_active = max(max_active, active)
        try:
            time.sleep(0.015)
            return [(socket.AF_INET, socket.SOCK_STREAM, 6, "", ("93.184.216.34", port))]
        finally:
            with lock:
                active -= 1

    monkeypatch.setattr(socket, "getaddrinfo", bounded_dns)
    many_hosts_xml = (
        '<?xml version="1.0" encoding="UTF-8"?><opml version="2.0"><body>'
        + "".join(
            f'<outline text="Batch {idx}" xmlUrl="https://batch-{idx}.example/rss.xml" />'
            for idx in range(10)
        )
        + "</body></opml>"
    ).encode("utf-8")
    batch = import_opml_sources(many_hosts_xml)
    assert batch["imported"] == 10
    assert 2 <= max_active <= 3
    opml.shutdown_opml_resolver(wait=True)


def test_opml_reresolves_hosts_across_uploads_and_preserves_custom_validate_url(
    database, monkeypatch: pytest.MonkeyPatch
):
    mapping = {"rebind.example": "93.184.216.34"}
    lookup_count = 0

    def dynamic_dns(host: str, port: int, *args, **kwargs):
        nonlocal lookup_count
        lookup_count += 1
        ip = mapping[host.lower().rstrip(".")]
        return [(socket.AF_INET, socket.SOCK_STREAM, 6, "", (ip, port))]

    monkeypatch.setattr(socket, "getaddrinfo", dynamic_dns)

    first_xml = b'<opml version="2.0"><body><outline text="First" xmlUrl="https://rebind.example/a.xml" /></body></opml>'
    second_xml = b'<opml version="2.0"><body><outline text="Second" xmlUrl="https://rebind.example/b.xml" /></body></opml>'

    first = import_opml_sources(first_xml)
    assert first["imported"] == 1
    assert lookup_count == 1

    # Host flips to loopback before a subsequent OPML upload; must re-resolve instead of reusing stale results.
    mapping["rebind.example"] = "127.0.0.1"
    second = import_opml_sources(second_xml)
    assert lookup_count == 2
    assert second["imported"] == 0
    assert second["skipped"] == 1
    assert "Private, loopback, and link-local" in second["skip_reasons"][0]["reason"]

    # Custom validate_url callbacks check every unique candidate URL even when sharing a host.
    checked_urls: list[str] = []
    callback_lock = threading.Lock()

    def custom_validator(url: str) -> str:
        with callback_lock:
            checked_urls.append(url)
        if url.endswith("/blocked.xml"):
            raise ValueError("Blocked by custom policy")
        return url

    custom_xml = b"""<?xml version="1.0" encoding="UTF-8"?>
<opml version="2.0">
  <body>
    <outline text="Allowed A" xmlUrl="https://custom-shared.example/a.xml" />
    <outline text="Blocked" xmlUrl="https://custom-shared.example/blocked.xml" />
    <outline text="Allowed B" xmlUrl="https://custom-shared.example/b.xml" />
    <outline text="Duplicate A" xmlUrl="https://CUSTOM-SHARED.example/a.xml" />
  </body>
</opml>
"""
    custom_result = import_opml_sources(custom_xml, validate_url=custom_validator)
    assert custom_result["imported"] == 2
    assert custom_result["duplicates"] == 1
    assert custom_result["skipped"] == 1
    assert custom_result["skip_reasons"] == [
        {
            "url": "https://custom-shared.example/blocked.xml",
            "reason": "Blocked by custom policy",
        }
    ]
    assert Counter(checked_urls) == Counter(
        [
            "https://custom-shared.example/a.xml",
            "https://custom-shared.example/blocked.xml",
            "https://custom-shared.example/b.xml",
        ]
    )


def test_opml_reuses_security_public_target_policy(
    database, monkeypatch: pytest.MonkeyPatch
):
    assert not hasattr(opml, "_public_url_target")
    monkeypatch.setattr(
        security,
        "BLOCKED_HOSTS",
        {*security.BLOCKED_HOSTS, "policy-blocked.example"},
    )

    dns_calls: list[tuple[str, int]] = []

    def tracking_dns(host: str, port: int, *args, **kwargs):
        normalized = host.lower().rstrip(".")
        dns_calls.append((normalized, int(port)))
        return [(socket.AF_INET, socket.SOCK_STREAM, 6, "", ("93.184.216.34", port))]

    monkeypatch.setattr(socket, "getaddrinfo", tracking_dns)

    parse_calls: list[str] = []
    real_parse_public_target = security.parse_public_target

    def spy_parse_public_target(url: str, allow_http: bool = False):
        parse_calls.append(url)
        return real_parse_public_target(url, allow_http=allow_http)

    monkeypatch.setattr(security, "parse_public_target", spy_parse_public_target)

    opml_xml = b"""<?xml version="1.0" encoding="UTF-8"?>
<opml version="2.0">
  <body>
    <outline text="Blocked Host" xmlUrl="https://policy-blocked.example/rss.xml" />
    <outline text="Empty User" xmlUrl="https://@allowed.example/rss.xml" />
    <outline text="Port Zero" xmlUrl="https://allowed.example:0/rss.xml" />
    <outline text="Loopback Literal" xmlUrl="https://127.0.0.1/rss.xml" />
    <outline text="IPv6 Loopback" xmlUrl="https://[::1]/rss.xml" />
    <outline text="Allowed Feed" xmlUrl="https://allowed.example/valid.xml" />
  </body>
</opml>
"""
    result = import_opml_sources(opml_xml)
    assert result["imported"] == 1
    assert result["skipped"] == 5
    assert [item["reason"] for item in result["skip_reasons"]] == [
        "Local addresses are not allowed",
        "Invalid public URL",
        "Invalid public URL",
        "Private, loopback, and link-local addresses are not allowed",
        "Private, loopback, and link-local addresses are not allowed",
    ]
    assert len(parse_calls) == 6
    assert dns_calls == [("allowed.example", 443)]

    with pytest.raises(ValueError, match="Local addresses are not allowed"):
        security.validate_public_url("https://policy-blocked.example/rss.xml")
    with pytest.raises(ValueError, match="Invalid public URL"):
        security.validate_public_url("https://allowed.example:0/rss.xml")


def test_opml_bounds_aggregate_resolver_work_across_concurrent_imports(
    database, monkeypatch: pytest.MonkeyPatch
):
    from concurrent.futures import ThreadPoolExecutor as RealThreadPoolExecutor

    opml.shutdown_opml_resolver(wait=True)
    monkeypatch.setattr(opml, "OPML_DNS_CONCURRENCY", 4)

    created_executors: list[RealThreadPoolExecutor] = []
    executor_lock = threading.Lock()

    def counting_executor_factory(*args, **kwargs):
        instance = RealThreadPoolExecutor(*args, **kwargs)
        with executor_lock:
            created_executors.append(instance)
        return instance

    monkeypatch.setattr(opml, "ThreadPoolExecutor", counting_executor_factory)

    upload_count = 6
    profile_ids: list[str] = []
    for idx in range(upload_count):
        account = profiles.create_account(
            f"concurrent-importer-{idx}",
            f"concurrent-importer-{idx}-strong-password",
            role="user",
        )
        pid = account["profile_id"]
        with profile_scope(pid):
            initialize(seed_demo=False)
        profile_ids.append(pid)

    active = 0
    max_active = 0
    dns_calls: Counter[str] = Counter()
    shared_started = threading.Event()
    release_shared = threading.Event()
    state_lock = threading.Lock()

    def bounded_concurrent_dns(host: str, port: int, *args, **kwargs):
        nonlocal active, max_active
        normalized = host.lower().rstrip(".")
        with state_lock:
            active += 1
            max_active = max(max_active, active)
            dns_calls[normalized] += 1
        try:
            if normalized == "shared-burst.example":
                shared_started.set()
                assert release_shared.wait(timeout=5.0)
            else:
                time.sleep(0.02)
            if normalized.endswith("-dead.example"):
                raise socket.gaierror("Name or service not known")
            return [(socket.AF_INET, socket.SOCK_STREAM, 6, "", ("93.184.216.34", port))]
        finally:
            with state_lock:
                active -= 1

    monkeypatch.setattr(socket, "getaddrinfo", bounded_concurrent_dns)

    start_barrier = threading.Barrier(upload_count + 1, timeout=5.0)

    def run_upload(upload_idx: int) -> tuple[dict, list[dict]]:
        xml_payload = f"""<?xml version="1.0" encoding="UTF-8"?>
<opml version="2.0">
  <body>
    <outline text="U{upload_idx} Shared" xmlUrl="https://shared-burst.example/u{upload_idx}.xml" />
    <outline text="U{upload_idx} H0" xmlUrl="https://u{upload_idx}-h0.example/rss.xml" />
    <outline text="U{upload_idx} Dead" xmlUrl="https://u{upload_idx}-dead.example/rss.xml" />
    <outline text="U{upload_idx} H1" xmlUrl="https://u{upload_idx}-h1.example/rss.xml" />
    <outline text="U{upload_idx} H2" xmlUrl="https://u{upload_idx}-h2.example/rss.xml" />
    <outline text="U{upload_idx} H3" xmlUrl="https://u{upload_idx}-h3.example/rss.xml" />
  </body>
</opml>
""".encode("utf-8")
        start_barrier.wait(timeout=5.0)
        with profile_scope(profile_ids[upload_idx]):
            res = import_opml_sources(xml_payload)
            inserted = rows(
                "SELECT name, url FROM sources WHERE id IN (?,?,?,?,?) ORDER BY id",
                tuple(res["source_ids"]),
            )
            return res, inserted

    with RealThreadPoolExecutor(max_workers=upload_count) as caller_pool:
        upload_futures = [
            caller_pool.submit(run_upload, idx) for idx in range(upload_count)
        ]
        start_barrier.wait(timeout=5.0)
        assert shared_started.wait(timeout=5.0)
        # Let all 6 concurrent uploads register against the in-flight shared-burst lookup.
        time.sleep(0.03)
        release_shared.set()
        outcomes = [fut.result(timeout=10.0) for fut in upload_futures]

    # Across 6 concurrent uploads (31 distinct hosts, 36 candidate feeds), only ONE shared
    # executor is created and aggregate concurrent DNS lookups never exceed OPML_DNS_CONCURRENCY (4).
    assert len(created_executors) == 1
    assert 2 <= max_active <= 4
    assert dns_calls["shared-burst.example"] == 1

    for idx, (res, inserted) in enumerate(outcomes):
        assert res["imported"] == 5
        assert res["skipped"] == 1
        assert [item["name"] for item in inserted] == [
            f"U{idx} Shared",
            f"U{idx} H0",
            f"U{idx} H1",
            f"U{idx} H2",
            f"U{idx} H3",
        ]
        assert res["skip_reasons"] == [
            {
                "url": f"https://u{idx}-dead.example/rss.xml",
                "reason": "Host could not be resolved",
            }
        ]

    # Concurrent 1-target uploads also share the aggregate semaphore without creating new executors.
    max_active = 0
    single_upload_count = 10
    single_barrier = threading.Barrier(single_upload_count, timeout=5.0)

    def run_single_target_upload(idx: int) -> dict:
        payload = (
            f'<opml version="2.0"><body>'
            f'<outline text="Single {idx}" xmlUrl="https://single-burst-{idx}.example/rss.xml" />'
            f"</body></opml>"
        ).encode("utf-8")
        single_barrier.wait(timeout=5.0)
        with profile_scope(profile_ids[idx % len(profile_ids)]):
            return import_opml_sources(payload)

    with RealThreadPoolExecutor(max_workers=single_upload_count) as caller_pool:
        single_results = list(
            caller_pool.map(run_single_target_upload, range(single_upload_count))
        )

    assert all(item["imported"] == 1 for item in single_results)
    assert len(created_executors) == 1
    assert 2 <= max_active <= 4

    opml.shutdown_opml_resolver(wait=True)


def test_opml_resolver_pool_slot_enforces_timeout():
    pool = opml._ResolverPool(1, opml.ThreadPoolExecutor)
    with pool.slot(timeout=0.1):
        started = time.monotonic()
        with pytest.raises(TimeoutError):
            with pool.slot(timeout=0.04):
                raise AssertionError("Should not acquire exhausted slot")
        elapsed = time.monotonic() - started
        assert 0.03 <= elapsed < 0.5
    # Slot is released and acquirable again.
    with pool.slot(timeout=0.1):
        pass


def test_opml_per_host_timeout_imports_fast_feeds_and_skips_stalled_hosts(
    database, monkeypatch: pytest.MonkeyPatch
):
    opml.shutdown_opml_resolver(wait=True)
    monkeypatch.setattr(opml, "OPML_DNS_HOST_TIMEOUT_SECONDS", 0.06)
    monkeypatch.setattr(opml, "OPML_DNS_TOTAL_TIMEOUT_SECONDS", 2.0)

    release_stalled = threading.Event()

    def mixed_dns(host: str, port: int, *args, **kwargs):
        normalized = host.lower().rstrip(".")
        if normalized.startswith("stalled-"):
            release_stalled.wait(timeout=5.0)
        return [(socket.AF_INET, socket.SOCK_STREAM, 6, "", ("93.184.216.34", port))]

    monkeypatch.setattr(socket, "getaddrinfo", mixed_dns)

    opml_xml = b"""<?xml version="1.0" encoding="UTF-8"?>
<opml version="2.0">
  <body>
    <outline text="Fast A" xmlUrl="https://fast-a.example/rss.xml" />
    <outline text="Stalled One" xmlUrl="https://stalled-1.example/rss.xml" />
    <outline text="Fast B" xmlUrl="https://fast-b.example/rss.xml" />
    <outline text="Stalled Two" xmlUrl="https://stalled-2.example/rss.xml" />
  </body>
</opml>
"""
    try:
        started = time.monotonic()
        result = import_opml_sources(opml_xml)
        elapsed = time.monotonic() - started

        assert result["imported"] == 2
        assert result["skipped"] == 2
        assert result["skip_reasons"] == [
            {
                "url": "https://stalled-1.example/rss.xml",
                "reason": "Host resolution timed out",
            },
            {
                "url": "https://stalled-2.example/rss.xml",
                "reason": "Host resolution timed out",
            },
        ]
        # Should finish right after the per-host timeout, not wait for the 2.0s total deadline.
        assert elapsed < 0.5
    finally:
        release_stalled.set()
        opml.shutdown_opml_resolver(wait=True)


def test_opml_total_deadline_bounds_mixed_slow_and_fast_feeds(
    database, monkeypatch: pytest.MonkeyPatch
):
    opml.shutdown_opml_resolver(wait=True)
    monkeypatch.setattr(opml, "OPML_DNS_CONCURRENCY", 4)
    monkeypatch.setattr(opml, "OPML_DNS_PER_IMPORT_CONCURRENCY", 2)
    monkeypatch.setattr(opml, "OPML_DNS_HOST_TIMEOUT_SECONDS", 1.0)
    monkeypatch.setattr(opml, "OPML_DNS_TOTAL_TIMEOUT_SECONDS", 0.12)

    release_slow = threading.Event()
    started_hosts: list[str] = []
    lock = threading.Lock()

    def slow_and_fast_dns(host: str, port: int, *args, **kwargs):
        normalized = host.lower().rstrip(".")
        with lock:
            started_hosts.append(normalized)
        if normalized.startswith("slow-"):
            release_slow.wait(timeout=5.0)
        return [(socket.AF_INET, socket.SOCK_STREAM, 6, "", ("93.184.216.34", port))]

    monkeypatch.setattr(socket, "getaddrinfo", slow_and_fast_dns)

    opml_xml = b"""<?xml version="1.0" encoding="UTF-8"?>
<opml version="2.0">
  <body>
    <outline text="Fast 0" xmlUrl="https://fast-0.example/rss.xml" />
    <outline text="Slow 0" xmlUrl="https://slow-0.example/rss.xml" />
    <outline text="Fast 1" xmlUrl="https://fast-1.example/rss.xml" />
    <outline text="Slow 1" xmlUrl="https://slow-1.example/rss.xml" />
    <outline text="Queued Behind Stalled" xmlUrl="https://queued-2.example/rss.xml" />
  </body>
</opml>
"""
    try:
        started = time.monotonic()
        result = import_opml_sources(opml_xml)
        elapsed = time.monotonic() - started

        assert elapsed < 0.6
        assert result["imported"] == 2
        assert result["skipped"] == 3
        assert result["skip_reasons"] == [
            {
                "url": "https://slow-0.example/rss.xml",
                "reason": "Host resolution timed out",
            },
            {
                "url": "https://slow-1.example/rss.xml",
                "reason": "Host resolution timed out",
            },
            {
                "url": "https://queued-2.example/rss.xml",
                "reason": "Host resolution timed out",
            },
        ]
        # Because both per-import slots were occupied by slow-0 and slow-1, queued-2 was never started.
        assert "queued-2.example" not in started_hosts
    finally:
        release_slow.set()
        opml.shutdown_opml_resolver(wait=True)


def test_opml_custom_validate_url_enforces_host_and_total_timeouts(
    database, monkeypatch: pytest.MonkeyPatch
):
    opml.shutdown_opml_resolver(wait=True)
    monkeypatch.setattr(opml, "OPML_DNS_HOST_TIMEOUT_SECONDS", 0.06)
    monkeypatch.setattr(opml, "OPML_DNS_TOTAL_TIMEOUT_SECONDS", 0.25)

    release_slow = threading.Event()

    def custom_validator(url: str) -> str:
        if "slow" in url:
            release_slow.wait(timeout=5.0)
        if "blocked" in url:
            raise ValueError("Blocked by policy")
        return url

    single_slow_xml = b"""<?xml version="1.0" encoding="UTF-8"?>
<opml version="2.0">
  <body>
    <outline text="Slow Custom" xmlUrl="https://custom-slow.example/rss.xml" />
  </body>
</opml>
"""
    mixed_custom_xml = b"""<?xml version="1.0" encoding="UTF-8"?>
<opml version="2.0">
  <body>
    <outline text="Fast Custom" xmlUrl="https://custom-fast.example/rss.xml" />
    <outline text="Blocked Custom" xmlUrl="https://custom-blocked.example/rss.xml" />
    <outline text="Slow Custom 2" xmlUrl="https://custom-slow-2.example/rss.xml" />
  </body>
</opml>
"""
    try:
        started = time.monotonic()
        single_res = import_opml_sources(single_slow_xml, validate_url=custom_validator)
        assert time.monotonic() - started < 0.5
        assert single_res["imported"] == 0
        assert single_res["skipped"] == 1
        assert single_res["skip_reasons"] == [
            {
                "url": "https://custom-slow.example/rss.xml",
                "reason": "Host resolution timed out",
            }
        ]

        mixed_res = import_opml_sources(mixed_custom_xml, validate_url=custom_validator)
        assert mixed_res["imported"] == 1
        assert mixed_res["skipped"] == 2
        assert mixed_res["skip_reasons"] == [
            {
                "url": "https://custom-blocked.example/rss.xml",
                "reason": "Blocked by policy",
            },
            {
                "url": "https://custom-slow-2.example/rss.xml",
                "reason": "Host resolution timed out",
            },
        ]
    finally:
        release_slow.set()
        opml.shutdown_opml_resolver(wait=True)


def test_opml_stalled_import_cannot_starve_concurrent_fast_import(
    database, monkeypatch: pytest.MonkeyPatch
):
    from concurrent.futures import ThreadPoolExecutor as RealThreadPoolExecutor

    opml.shutdown_opml_resolver(wait=True)
    monkeypatch.setattr(opml, "OPML_DNS_CONCURRENCY", 4)
    monkeypatch.setattr(opml, "OPML_DNS_PER_IMPORT_CONCURRENCY", 2)
    monkeypatch.setattr(opml, "OPML_DNS_HOST_TIMEOUT_SECONDS", 0.08)
    monkeypatch.setattr(opml, "OPML_DNS_TOTAL_TIMEOUT_SECONDS", 0.25)

    slow_account = profiles.create_account(
        "stalled-importer", "stalled-importer-strong-password", role="user"
    )
    fast_account = profiles.create_account(
        "fast-importer", "fast-importer-strong-password", role="user"
    )
    for account in (slow_account, fast_account):
        with profile_scope(account["profile_id"]):
            initialize(seed_demo=False)

    release_stalled = threading.Event()
    stalled_entered = threading.Event()
    active_stalled = 0
    max_active_stalled = 0
    lock = threading.Lock()

    def isolated_dns(host: str, port: int, *args, **kwargs):
        nonlocal active_stalled, max_active_stalled
        normalized = host.lower().rstrip(".")
        if normalized.startswith("dead-"):
            with lock:
                active_stalled += 1
                max_active_stalled = max(max_active_stalled, active_stalled)
                if active_stalled >= 2:
                    stalled_entered.set()
            try:
                release_stalled.wait(timeout=5.0)
            finally:
                with lock:
                    active_stalled -= 1
        return [(socket.AF_INET, socket.SOCK_STREAM, 6, "", ("93.184.216.34", port))]

    monkeypatch.setattr(socket, "getaddrinfo", isolated_dns)

    dead_xml = (
        '<?xml version="1.0" encoding="UTF-8"?><opml version="2.0"><body>'
        + "".join(
            f'<outline text="Dead {idx}" xmlUrl="https://dead-{idx}.example/rss.xml" />'
            for idx in range(6)
        )
        + "</body></opml>"
    ).encode("utf-8")
    fast_xml = (
        '<?xml version="1.0" encoding="UTF-8"?><opml version="2.0"><body>'
        + "".join(
            f'<outline text="Fast {idx}" xmlUrl="https://fast-{idx}.example/rss.xml" />'
            for idx in range(4)
        )
        + "</body></opml>"
    ).encode("utf-8")

    def run_stalled() -> dict:
        with profile_scope(slow_account["profile_id"]):
            return import_opml_sources(dead_xml)

    def run_fast() -> tuple[dict, float]:
        assert stalled_entered.wait(timeout=5.0)
        started = time.monotonic()
        with profile_scope(fast_account["profile_id"]):
            res = import_opml_sources(fast_xml)
        return res, time.monotonic() - started

    try:
        with RealThreadPoolExecutor(max_workers=2) as caller_pool:
            stalled_future = caller_pool.submit(run_stalled)
            fast_future = caller_pool.submit(run_fast)

            fast_result, fast_elapsed = fast_future.result(timeout=5.0)
            stalled_result = stalled_future.result(timeout=5.0)

        # The responsive import must complete well before the stalled workers are released.
        assert fast_result["imported"] == 4
        assert fast_result["skipped"] == 0
        assert fast_elapsed < 0.2

        # The stalled import never exceeded its per-import cap of 2 workers even after its
        # initial per-host timeout expired while workers remained blocked.
        assert max_active_stalled == 2
        assert stalled_result["imported"] == 0
        assert stalled_result["skipped"] == 6
        assert all(
            item["reason"] == "Host resolution timed out"
            for item in stalled_result["skip_reasons"]
        )
    finally:
        release_stalled.set()
        opml.shutdown_opml_resolver(wait=True)


def test_opml_shared_inflight_target_enforces_independent_caller_timeouts(
    database, monkeypatch: pytest.MonkeyPatch
):
    from concurrent.futures import ThreadPoolExecutor as RealThreadPoolExecutor

    opml.shutdown_opml_resolver(wait=True)
    monkeypatch.setattr(opml, "OPML_DNS_CONCURRENCY", 4)

    lookup_started = threading.Event()
    release_lookup = threading.Event()
    lookup_count = 0
    lock = threading.Lock()

    def shared_slow_dns(host: str, port: int, *args, **kwargs):
        nonlocal lookup_count
        with lock:
            lookup_count += 1
        lookup_started.set()
        assert release_lookup.wait(timeout=5.0)
        return [(socket.AF_INET, socket.SOCK_STREAM, 6, "", ("93.184.216.34", port))]

    monkeypatch.setattr(socket, "getaddrinfo", shared_slow_dns)

    pool = opml._resolver_pool()
    target = security.parse_public_target("https://shared-timeout.example/feed.xml")

    try:
        # Caller 1 has a generous timeout and starts the shared lookup.
        monkeypatch.setattr(opml, "OPML_DNS_HOST_TIMEOUT_SECONDS", 2.0)
        monkeypatch.setattr(opml, "OPML_DNS_TOTAL_TIMEOUT_SECONDS", 2.0)
        with RealThreadPoolExecutor(max_workers=2) as caller_pool:
            caller_one = caller_pool.submit(opml._resolve_public_targets, pool, [target])
            assert lookup_started.wait(timeout=5.0)

            # Caller 2 joins the same in-flight future with a short timeout and times out cleanly.
            monkeypatch.setattr(opml, "OPML_DNS_HOST_TIMEOUT_SECONDS", 0.05)
            monkeypatch.setattr(opml, "OPML_DNS_TOTAL_TIMEOUT_SECONDS", 0.05)
            caller_two_result = opml._resolve_public_targets(pool, [target])
            assert caller_two_result == {target: "Host resolution timed out"}

            # Releasing the shared lookup lets Caller 1 finish cleanly with only 1 DNS call.
            release_lookup.set()
            caller_one_result = caller_one.result(timeout=5.0)
            assert caller_one_result == {target: None}
        assert lookup_count == 1
        assert target not in pool.inflight
    finally:
        release_lookup.set()
        opml.shutdown_opml_resolver(wait=True)


@respx.mock
def test_opml_retains_fetch_time_address_validation_on_sync(
    database, monkeypatch: pytest.MonkeyPatch
):
    mapping = {
        "rebind-fetch.example": "93.184.216.34",
        "openlibrary.org": "93.184.216.35",
        "www.googleapis.com": "93.184.216.36",
    }
    rebind_resolutions = 0

    def dynamic_dns(host: str, port: int, *args, **kwargs):
        nonlocal rebind_resolutions
        normalized = host.lower().rstrip(".")
        if normalized == "rebind-fetch.example":
            rebind_resolutions += 1
        ip = mapping.get(normalized)
        if not ip:
            raise socket.gaierror("Name or service not known")
        return [(socket.AF_INET, socket.SOCK_STREAM, 6, "", (ip, port))]

    monkeypatch.setattr(socket, "getaddrinfo", dynamic_dns)
    with transaction() as con:
        con.execute("UPDATE sources SET enabled=0")
        con.execute("DELETE FROM candidates")

    respx.route(host="openlibrary.org").mock(
        return_value=httpx.Response(200, json={"docs": [], "numFound": 0})
    )
    respx.route(host="www.googleapis.com").mock(
        return_value=httpx.Response(200, json={"items": [], "totalItems": 0})
    )
    rebind_route = respx.route(host="93.184.216.34").mock(
        return_value=httpx.Response(200, text="<rss version='2.0'><channel/></rss>")
    )

    opml_xml = b"""<?xml version="1.0" encoding="UTF-8"?>
<opml version="2.0">
  <body>
    <outline text="Rebind Feed" xmlUrl="https://rebind-fetch.example/rss.xml" />
  </body>
</opml>
"""
    imported = import_opml_sources(opml_xml)
    assert imported["imported"] == 1
    assert rebind_resolutions == 1
    source_id = imported["source_ids"][0]

    # Flip DNS to loopback after OPML import; sync must re-resolve at fetch time and block outbound traffic.
    mapping["rebind-fetch.example"] = "127.0.0.1"
    sync_result = asyncio.run(handle_job("sync"))
    assert rebind_resolutions == 2
    assert rebind_route.call_count == 0
    assert len(sync_result["errors"]) == 1
    assert "Private, loopback, and link-local" in sync_result["errors"][0]["error"]
    stored = row("SELECT last_status FROM sources WHERE id=?", (source_id,))
    assert stored is not None
    assert "Private, loopback, and link-local" in (stored["last_status"] or "")


@pytest.mark.parametrize(
    ("payload", "expected_status", "expected_fragment"),
    [
        (b"", 400, "empty"),
        (b"   \n\t  ", 400, "empty"),
        (b"<opml version='2.0'><body><outline", 400, "Malformed"),
        (b"<rss version='2.0'><channel/></rss>", 400, "Invalid OPML"),
        (b"<opml version='2.0'><head/></opml>", 400, "Invalid OPML"),
        (b"<opml version='2.0'><body><outline text='Empty Folder'/></body></opml>", 400, "No feed URLs"),
        (
            b'<?xml version="1.0"?><!DOCTYPE opml [<!ELEMENT opml ANY>]><opml version="2.0"><body><outline xmlUrl="https://a.example/rss"/></body></opml>',
            400,
            "DOCTYPE or ENTITY",
        ),
        (
            b'<?xml version="1.0"?><!entity lol "lol"><opml version="2.0"><body><outline xmlUrl="https://a.example/rss"/></body></opml>',
            400,
            "DOCTYPE or ENTITY",
        ),
        (
            '<?xml version="1.0" encoding="UTF-16"?><!DOCTYPE opml><opml version="2.0"><body><outline xmlUrl="https://a.example/rss"/></body></opml>'.encode(
                "utf-16"
            ),
            400,
            "DOCTYPE or ENTITY",
        ),
        (
            b'<?xml version="1.0"?><opml version="2.0"><body>'
            + (b"<!-- pad -->" * 200_000)
            + b"</body></opml>",
            413,
            "2 MB",
        ),
    ],
)
def test_opml_rejects_malformed_dtd_entity_empty_and_oversized_payloads(
    database,
    payload: bytes,
    expected_status: int,
    expected_fragment: str,
):
    if expected_status == 413:
        assert len(payload) > OPML_MAX_BYTES
    headers = authenticated_headers()
    with TestClient(app) as client:
        res = client.post(
            "/api/sources/opml",
            headers=headers,
            files={"file": ("bad.opml", payload, "application/xml")},
        )
        assert res.status_code == expected_status, res.text
        assert expected_fragment.lower() in res.json()["detail"].lower()


def test_opml_enforces_250_unique_feed_cap(database, monkeypatch: pytest.MonkeyPatch):
    _mock_public_dns(
        monkeypatch,
        {f"feed-{idx}.example": "93.184.216.34" for idx in range(255)},
    )
    headers = authenticated_headers()

    too_many = (
        '<?xml version="1.0"?><opml version="2.0"><body>'
        + "".join(
            f'<outline type="rss" text="Feed {idx}" xmlUrl="https://feed-{idx}.example/rss" />'
            for idx in range(251)
        )
        + "</body></opml>"
    ).encode("utf-8")

    exactly_250 = (
        '<?xml version="1.0"?><opml version="2.0"><body>'
        + "".join(
            f'<outline type="rss" text="Feed {idx}" xmlUrl="https://feed-{idx}.example/rss" />'
            for idx in range(250)
        )
        + "</body></opml>"
    ).encode("utf-8")

    with TestClient(app) as client:
        over = client.post(
            "/api/sources/opml",
            headers=headers,
            files={"file": ("251.opml", too_many, "application/xml")},
        )
        assert over.status_code == 400
        assert "250" in over.json()["detail"]

        ok = client.post(
            "/api/sources/opml",
            headers=headers,
            files={"file": ("250.opml", exactly_250, "application/xml")},
        )
        assert ok.status_code == 200, ok.text
        assert ok.json()["imported"] == 250


def test_opml_export_and_v1_profile_isolation(database, monkeypatch: pytest.MonkeyPatch):
    _mock_public_dns(
        monkeypatch,
        {
            "alpha-books.example": "93.184.216.34",
            "disabled-books.example": "93.184.216.35",
            "beta-books.example": "93.184.216.36",
        },
    )

    admin_headers = authenticated_headers()
    second_account = profiles.create_account(
        "reader-two", "second-reader-strong-password", role="user"
    )
    profiles.update_password(second_account["id"], f"cred-{uuid.uuid4().hex}")
    second_profile_id = second_account["profile_id"]
    with profile_scope(second_profile_id):
        initialize()
    second_session, _ = profiles.create_session(second_account["id"])
    second_session_headers = {"x-bookward-session": second_session}

    alpha_opml = b"""<?xml version="1.0" encoding="UTF-8"?>
<opml version="2.0">
  <body>
    <outline text="Alpha Sci-Fi &amp; Fantasy" xmlUrl="https://alpha-books.example/feed.xml" />
    <outline text="Disabled Custom" xmlUrl="https://disabled-books.example/feed.xml" />
  </body>
</opml>
"""

    with TestClient(app) as client:
        admin_token = client.post(
            "/api/settings/api-tokens",
            headers=admin_headers,
            json={"name": "admin-opml-cli"},
        ).json()["token"]
        second_token = client.post(
            "/api/settings/api-tokens",
            headers=second_session_headers,
            json={"name": "opml-cli", "scope": "read_write"},
        ).json()["token"]

        unauth = client.get("/api/v1/sources/opml")
        assert unauth.status_code == 401

        imported_alpha = client.post(
            "/api/sources/opml",
            headers=admin_headers,
            files={"file": ("alpha.opml", alpha_opml, "text/x-opml")},
        )
        assert imported_alpha.status_code == 200
        disabled_id = imported_alpha.json()["source_ids"][1]

        # Disable the second custom source; export should include both active and paused
        # custom web sources with Bookward metadata, while excluding default, builtin,
        # association, and pasted sources.
        toggled = client.put(f"/api/sources/{disabled_id}/toggle", headers=admin_headers)
        assert toggled.status_code == 200

        exported_internal = client.get("/api/sources/opml", headers=admin_headers)
        assert exported_internal.status_code == 200
        assert "xml" in exported_internal.headers["content-type"]
        assert "bookward-sources.opml" in exported_internal.headers.get(
            "content-disposition", ""
        )

        exported_v1 = client.get(
            "/api/v1/sources/opml",
            headers={"Authorization": f"Bearer {admin_token}"},
        )
        assert exported_v1.status_code == 200
        root = ET.fromstring(exported_v1.content)
        assert root.tag == "opml"
        assert root.attrib.get("version") == "2.0"
        outlines = root.findall("./body/outline")
        assert len(outlines) == 2
        assert outlines[0].attrib["xmlUrl"] == "https://alpha-books.example/feed.xml"
        assert outlines[0].attrib["title"] == "Alpha Sci-Fi & Fantasy"
        assert (
            outlines[0].attrib[f"{{{opml.BOOKWARD_OPML_NAMESPACE}}}enabled"] == "true"
        )
        assert outlines[1].attrib["xmlUrl"] == "https://disabled-books.example/feed.xml"
        assert outlines[1].attrib["title"] == "Disabled Custom"
        assert (
            outlines[1].attrib[f"{{{opml.BOOKWARD_OPML_NAMESPACE}}}enabled"] == "false"
        )

        # Second profile starts with zero custom sources in its OPML export.
        second_initial_export = client.get(
            "/api/v1/sources/opml",
            headers={"Authorization": f"Bearer {second_token}"},
        )
        assert second_initial_export.status_code == 200
        assert ET.fromstring(second_initial_export.content).findall("./body/outline") == []

        # Import exported OPML + a profile-specific feed into second profile via raw XML body (Miniflux style).
        raw_opml = b"""<?xml version="1.0" encoding="UTF-8"?>
<opml version="2.0">
  <body>
    <outline text="Alpha Sci-Fi &amp; Fantasy" xmlUrl="https://alpha-books.example/feed.xml" />
    <outline text="Beta Only" xmlUrl="https://beta-books.example/rss.xml" />
  </body>
</opml>
"""
        v1_import = client.post(
            "/api/v1/sources/opml?lifecycle=one_time&include_genres=mystery",
            headers={
                "Authorization": f"Bearer {second_token}",
                "Content-Type": "application/xml",
            },
            content=raw_opml,
        )
        assert v1_import.status_code == 200, v1_import.text
        v1_body = v1_import.json()
        assert v1_body["imported"] == 2
        assert v1_body["lifecycle"] == "one_time"
        assert v1_body["filters"] == {
            "include_genres": ["mystery"],
            "exclude_genres": [],
        }

        # Admin profile still does not see Beta Only.
        admin_reexport = client.get("/api/sources/opml", headers=admin_headers)
        admin_urls = [
            el.attrib["xmlUrl"]
            for el in ET.fromstring(admin_reexport.content).findall("./body/outline")
        ]
        assert admin_urls == [
            "https://alpha-books.example/feed.xml",
            "https://disabled-books.example/feed.xml",
        ]

        # Second profile exports both Alpha and Beta.
        second_reexport = client.get(
            "/api/v1/sources/opml",
            headers={"Authorization": f"Bearer {second_token}"},
        )
        second_urls = [
            el.attrib["xmlUrl"]
            for el in ET.fromstring(second_reexport.content).findall("./body/outline")
        ]
        assert second_urls == [
            "https://alpha-books.example/feed.xml",
            "https://beta-books.example/rss.xml",
        ]


@respx.mock
def test_opml_batch_sync_job_scans_and_scores_imported_feeds(
    database, monkeypatch: pytest.MonkeyPatch
):
    _mock_public_dns(
        monkeypatch,
        {
            "feed-one.example": "93.184.216.34",
            "feed-two.example": "93.184.216.35",
        },
    )
    # Disable pre-seeded default web sources so the sync pass scans only our newly imported OPML feeds.
    with transaction() as con:
        con.execute("UPDATE sources SET enabled=0 WHERE kind='web'")

    # Pinned source fetches connect to the resolved IP with the Host header preserved.
    respx.get(url__regex=r"^https://93\.184\.216\.34/rss\.xml$").mock(
        return_value=httpx.Response(
            200,
            headers={"content-type": "application/rss+xml"},
            content=b"""<?xml version="1.0" encoding="UTF-8"?>
<rss version="2.0"><channel><title>Feed One</title>
  <item>
    <title>The Mountain in the Sea by Ray Nayler</title>
    <link>https://feed-one.example/books/mountain-in-the-sea</link>
    <description>A speculative novel about consciousness, octopuses, and marine biology.</description>
  </item>
</channel></rss>""",
        )
    )
    respx.get(url__regex=r"^https://93\.184\.216\.35/rss\.xml$").mock(
        return_value=httpx.Response(
            200,
            headers={"content-type": "application/rss+xml"},
            content=b"""<?xml version="1.0" encoding="UTF-8"?>
<rss version="2.0"><channel><title>Feed Two</title>
  <item>
    <title>Translation State by Ann Leckie</title>
    <link>https://feed-two.example/books/translation-state</link>
    <description>An interstellar mystery exploring identity, diplomacy, and belonging.</description>
  </item>
</channel></rss>""",
        )
    )
    # Stub catalog lookups during post-scan metadata/quality passes.
    respx.route(host="openlibrary.org").mock(
        return_value=httpx.Response(200, json={"docs": [], "numFound": 0})
    )
    respx.route(host="www.googleapis.com").mock(
        return_value=httpx.Response(200, json={"items": [], "totalItems": 0})
    )

    opml_xml = b"""<?xml version="1.0" encoding="UTF-8"?>
<opml version="2.0">
  <body>
    <outline text="Feed One" xmlUrl="https://feed-one.example/rss.xml" />
    <outline text="Feed Two" xmlUrl="https://feed-two.example/rss.xml" />
  </body>
</opml>
"""

    headers = authenticated_headers()
    with TestClient(app) as client:
        res = client.post(
            "/api/sources/opml",
            headers=headers,
            files={"file": ("batch.opml", opml_xml, "text/x-opml")},
            data={"lifecycle": "one_time"},
        )
        assert res.status_code == 200
        body = res.json()
        assert body["imported"] == 2
        assert body["job_id"] is not None
        assert len(rows("SELECT id FROM jobs WHERE kind='sync' AND status='queued'")) == 1

    sync_result = asyncio.run(handle_job("sync"))
    assert sync_result["collected"] >= 2
    assert sync_result["scored"] >= 2
    scanned = rows(
        "SELECT last_scanned_at, last_status FROM sources WHERE id IN (?,?)",
        tuple(body["source_ids"]),
    )
    assert all(item["last_scanned_at"] is not None for item in scanned)


@respx.mock
def test_opml_sync_promotes_permanent_redirects_and_autodiscovered_feeds_in_exports(
    database, monkeypatch: pytest.MonkeyPatch
):
    _mock_public_dns(
        monkeypatch,
        {
            "legacy-301.example": "93.184.216.34",
            "canonical-301.example": "93.184.216.35",
            "legacy-308.example": "93.184.216.36",
            "canonical-308.example": "93.184.216.37",
            "homepage-opml.example": "93.184.216.38",
            "temp-302.example": "93.184.216.39",
            "ephemeral-cdn.example": "93.184.216.40",
        },
    )
    with transaction() as con:
        con.execute("UPDATE sources SET enabled=0 WHERE kind='web'")
        con.execute("DELETE FROM candidates")

    # 1. HTTP 301 permanent redirect
    respx.get(url__regex=r"^https://93\.184\.216\.34/rss\.xml$").mock(
        return_value=httpx.Response(
            301, headers={"location": "https://canonical-301.example/feed.xml"}
        )
    )
    respx.get(url__regex=r"^https://93\.184\.216\.35/feed\.xml$").mock(
        return_value=httpx.Response(
            200,
            headers={"content-type": "application/rss+xml"},
            content=b"""<?xml version="1.0" encoding="UTF-8"?>
<rss version="2.0"><channel><title>Canonical 301</title>
  <item>
    <title>Kindred by Octavia E. Butler</title>
    <link>/books/kindred</link>
    <description>A contemporary writer is pulled repeatedly into the antebellum South.</description>
    <enclosure url="https://www.canonical-301.example/covers/kindred.jpg" type="image/jpeg" />
  </item>
</channel></rss>""",
        )
    )

    # 2. HTTP 308 permanent redirect
    respx.get(url__regex=r"^https://93\.184\.216\.36/rss\.xml$").mock(
        return_value=httpx.Response(
            308, headers={"location": "https://canonical-308.example/atom.xml"}
        )
    )
    respx.get(url__regex=r"^https://93\.184\.216\.37/atom\.xml$").mock(
        return_value=httpx.Response(
            200,
            headers={"content-type": "application/atom+xml"},
            content=b"""<?xml version="1.0" encoding="UTF-8"?>
<feed xmlns="http://www.w3.org/2005/Atom">
  <title>Canonical 308</title>
  <entry>
    <title>Parable of the Sower</title>
    <author><name>Octavia E. Butler</name></author>
    <link rel="alternate" href="/books/parable-of-the-sower" />
    <summary>Lauren Olamina forges Earthseed amid near-future collapse.</summary>
  </entry>
</feed>""",
        )
    )

    # 3. HTML homepage autodiscovery
    respx.get(url__regex=r"^https://93\.184\.216\.38/$").mock(
        return_value=httpx.Response(
            200,
            headers={"content-type": "text/html; charset=utf-8"},
            content=b"""<html><head>
  <link rel="alternate" type="application/rss+xml" title="Books RSS" href="/books/feed.xml" />
</head><body><p>Book reviews homepage.</p></body></html>""",
        )
    )
    respx.get(url__regex=r"^https://93\.184\.216\.38/books/feed\.xml$").mock(
        return_value=httpx.Response(
            200,
            headers={"content-type": "application/rss+xml"},
            content=b"""<?xml version="1.0" encoding="UTF-8"?>
<rss version="2.0"><channel><title>Discovered Books</title>
  <item>
    <title>Earthsea by Ursula K. Le Guin</title>
    <link>/reviews/earthsea</link>
    <description>A young mage confronts the shadow he loosed upon the archipelago.</description>
  </item>
</channel></rss>""",
        )
    )

    # 4. HTTP 302 temporary redirect (must NOT overwrite exported xmlUrl)
    respx.get(url__regex=r"^https://93\.184\.216\.39/rss\.xml$").mock(
        return_value=httpx.Response(
            302, headers={"location": "https://ephemeral-cdn.example/rss.xml"}
        )
    )
    respx.get(url__regex=r"^https://93\.184\.216\.40/rss\.xml$").mock(
        return_value=httpx.Response(
            200,
            headers={"content-type": "application/rss+xml"},
            content=b"""<?xml version="1.0" encoding="UTF-8"?>
<rss version="2.0"><channel><title>Temporary Redirect Feed</title>
  <item>
    <title>The Tombs of Atuan by Ursula K. Le Guin</title>
    <link>/books/atuan</link>
    <description>Tenar guards the nameless labyrinth beneath the desert temple.</description>
    <enclosure url="https://ephemeral-cdn.example/covers/atuan.jpg" type="image/jpeg" />
  </item>
</channel></rss>""",
        )
    )

    respx.route(host="openlibrary.org").mock(
        return_value=httpx.Response(200, json={"docs": [], "numFound": 0})
    )
    respx.route(host="www.googleapis.com").mock(
        return_value=httpx.Response(200, json={"items": [], "totalItems": 0})
    )

    opml_xml = b"""<?xml version="1.0" encoding="UTF-8"?>
<opml version="2.0">
  <body>
    <outline text="Feed 301" xmlUrl="https://legacy-301.example/rss.xml" />
    <outline text="Feed 308" xmlUrl="https://legacy-308.example/rss.xml" />
    <outline text="Feed Autodiscover" xmlUrl="https://homepage-opml.example/" />
    <outline text="Feed 302" xmlUrl="https://temp-302.example/rss.xml" />
  </body>
</opml>
"""

    headers = authenticated_headers()
    with TestClient(app) as client:
        token = client.post(
            "/api/settings/api-tokens",
            headers=headers,
            json={"name": "opml-redirect-check"},
        ).json()["token"]
        imported = client.post(
            "/api/sources/opml",
            headers=headers,
            files={"file": ("redirects.opml", opml_xml, "text/x-opml")},
        )
        assert imported.status_code == 200, imported.text
        assert imported.json()["imported"] == 4

        sync_result = asyncio.run(handle_job("sync"))
        assert sync_result["collected"] == 4
        assert not sync_result["errors"]

        for export_resp in (
            client.get("/api/sources/opml", headers=headers),
            client.get(
                "/api/v1/sources/opml",
                headers={"Authorization": f"Bearer {token}"},
            ),
        ):
            assert export_resp.status_code == 200
            exported_by_title = {
                el.attrib["title"]: el.attrib["xmlUrl"]
                for el in ET.fromstring(export_resp.content).findall("./body/outline")
            }
            assert exported_by_title == {
                "Feed 301": "https://canonical-301.example/feed.xml",
                "Feed 308": "https://canonical-308.example/atom.xml",
                "Feed Autodiscover": "https://homepage-opml.example/books/feed.xml",
                "Feed 302": "https://temp-302.example/rss.xml",
            }

    kindred = row(
        "SELECT source_url, cover_url FROM candidates WHERE title='Kindred'"
    )
    assert kindred["source_url"] == "https://canonical-301.example/books/kindred"
    assert kindred["cover_url"] == "https://www.canonical-301.example/covers/kindred.jpg"
    atuan = row(
        "SELECT source_url, cover_url FROM candidates WHERE title='The Tombs of Atuan'"
    )
    assert atuan["source_url"] == "https://ephemeral-cdn.example/books/atuan"
    assert atuan["cover_url"] == "https://ephemeral-cdn.example/covers/atuan.jpg"


def test_post_source_reactivates_paused_custom_feed_restores_eligibility_and_rejects_active_or_builtin_duplicates(
    database, monkeypatch: pytest.MonkeyPatch
):
    _mock_public_dns(
        monkeypatch,
        {
            "custom-revive.example": "93.184.216.50",
            "locusmag.com": "93.184.216.51",
        },
    )
    headers = authenticated_headers()
    with TestClient(app) as client:
        created = client.post(
            "/api/sources",
            headers=headers,
            json={
                "name": "Original Custom Feed",
                "url": "https://custom-revive.example/feed.xml",
                "lifecycle": "permanent",
                "filters": {"include_genres": ["fantasy"], "exclude_genres": []},
            },
        )
        assert created.status_code == 200, created.text
        source_id = created.json()["id"]

        with transaction() as con:
            con.execute("DELETE FROM jobs")
            rec_id = int(
                con.execute(
                    "INSERT INTO candidates(title,author,description,genres,score,explanation,status,source_id,normalized_key) "
                    "VALUES(?,?,?,?,?,?,?,?,?)",
                    (
                        "The Forgotten Archive",
                        "Ada Example",
                        "A speculative novel.",
                        json.dumps(["Science Fiction"]),
                        82.0,
                        json.dumps(["From Original Custom Feed"]),
                        "recommended",
                        source_id,
                        "the forgotten archive::ada example",
                    ),
                ).lastrowid
            )
            con.execute(
                "UPDATE candidate_quality SET quality_status='accepted',quality_score=0.9,metadata_confidence=0.85 WHERE candidate_id=?",
                (rec_id,),
            )
            con.execute(
                "INSERT OR REPLACE INTO candidate_sources(candidate_id,source_id,source_url) VALUES(?,?,?)",
                (rec_id, source_id, "https://custom-revive.example/books/archive"),
            )

            passed_id = int(
                con.execute(
                    "INSERT INTO candidates(title,author,description,genres,score,explanation,status,source_id,normalized_key) "
                    "VALUES(?,?,?,?,?,?,?,?,?)",
                    (
                        "Starlight Ledger",
                        "Ada Example",
                        "A space opera novel.",
                        json.dumps(["Science Fiction"]),
                        78.0,
                        json.dumps(["From Original Custom Feed"]),
                        "rejected",
                        source_id,
                        "starlight ledger::ada example",
                    ),
                ).lastrowid
            )
            con.execute(
                "UPDATE candidate_quality SET quality_status='accepted',quality_score=0.88,metadata_confidence=0.85 WHERE candidate_id=?",
                (passed_id,),
            )
            con.execute(
                "INSERT OR REPLACE INTO candidate_sources(candidate_id,source_id,source_url) VALUES(?,?,?)",
                (passed_id, source_id, "https://custom-revive.example/books/ledger"),
            )

        assert (
            client.post(
                f"/api/recommendations/{passed_id}/feedback",
                headers=headers,
                json={"action": "maybe_later"},
            ).status_code
            == 200
        )

        # Pause the custom source: row remains non-destructively in sources, recommended candidate demotes to 'new', and decision becomes ineligible.
        paused = client.put(f"/api/sources/{source_id}/toggle", headers=headers)
        assert paused.status_code == 200, paused.text
        assert paused.json()["enabled"] == 0
        assert row("SELECT status FROM candidates WHERE id=?", (rec_id,))["status"] == "new"
        paused_patches = {
            item["id"]: item for item in paused.json()["candidate_eligibility"]
        }
        assert paused_patches[passed_id]["source_enabled"] is False
        assert paused_patches[passed_id]["source_filter_eligible"] is False

        # Posting enabled=False for a paused custom source must still return 409.
        disabled_dup = client.post(
            "/api/sources",
            headers=headers,
            json={
                "name": "Still Disabled",
                "url": "https://custom-revive.example/feed.xml",
                "enabled": False,
            },
        )
        assert disabled_dup.status_code == 409

        # Submitting the paused custom URL (even with canonical uppercase host + :443) reactivates in place!
        revived = client.post(
            "/api/sources",
            headers=headers,
            json={
                "name": "Revived Sci-Fi Feed",
                "url": "https://CUSTOM-REVIVE.example:443/feed.xml",
                "weight": 1.5,
                "lifecycle": "one_time",
                "filters": {
                    "include_genres": ["science fiction"],
                    "exclude_genres": ["romance"],
                },
            },
        )
        assert revived.status_code == 200, revived.text
        revived_body = revived.json()
        assert revived_body["id"] == source_id
        assert revived_body["reactivated"] is True
        assert revived_body["job_id"] is not None
        assert revived_body["source"]["id"] == source_id
        assert revived_body["source"]["enabled"] == 1
        assert revived_body["source"]["name"] == "Revived Sci-Fi Feed"
        assert revived_body["source"]["lifecycle"] == "one_time"
        assert revived_body["source"]["filters"] == {
            "include_genres": ["science fiction"],
            "exclude_genres": ["romance"],
        }

        # Non-destructive preservation: same source_id, historical candidate_sources intact, decision eligibility restored!
        assert (
            row("SELECT COUNT(*) count FROM candidate_sources WHERE source_id=?", (source_id,))[
                "count"
            ]
            == 2
        )
        patches = {
            item["id"]: item for item in revived_body["candidate_eligibility"]
        }
        assert patches[passed_id]["source_id"] == source_id
        assert patches[passed_id]["source_enabled"] is True
        assert patches[passed_id]["source_filter_eligible"] is True

        queued = rows("SELECT id, kind, status FROM jobs WHERE kind=?", (f"source:{source_id}",))
        assert len(queued) == 1
        assert queued[0]["id"] == revived_body["job_id"]

        # Submitting again while active must return 409.
        active_dup = client.post(
            "/api/sources",
            headers=headers,
            json={
                "name": "Duplicate Active",
                "url": "https://custom-revive.example/feed.xml",
            },
        )
        assert active_dup.status_code == 409

        # Pausing a bundled starter web source and posting its URL via /api/sources must still return 409.
        default_src = row(
            "SELECT id, url FROM sources WHERE url='https://openlibrary.org/subjects/mystery_and_detective_stories.json?limit=50'"
        )
        assert default_src is not None
        with transaction() as con:
            con.execute("UPDATE sources SET enabled=0 WHERE id=?", (default_src["id"],))
        _mock_public_dns(
            monkeypatch,
            {
                "custom-revive.example": "93.184.216.50",
                "openlibrary.org": "93.184.216.52",
            },
        )
        builtin_dup = client.post(
            "/api/sources",
            headers=headers,
            json={
                "name": "Attempt Default Override",
                "url": default_src["url"],
            },
        )
        assert builtin_dup.status_code == 409
        assert (
            row("SELECT enabled FROM sources WHERE id=?", (default_src["id"],))["enabled"]
            == 0
        )


def test_opml_import_reactivates_paused_custom_sources_restores_eligibility_and_dedupes_sync_job(
    database, monkeypatch: pytest.MonkeyPatch
):
    default_src = row(
        "SELECT id, url FROM sources WHERE url='https://openlibrary.org/subjects/mystery_and_detective_stories.json?limit=50'"
    )
    assert default_src is not None
    default_host = "openlibrary.org"
    _mock_public_dns(
        monkeypatch,
        {
            "paused-one.example": "93.184.216.61",
            "paused-two.example": "93.184.216.62",
            "already-active.example": "93.184.216.63",
            default_host: "93.184.216.64",
        },
    )

    headers = authenticated_headers()
    with TestClient(app) as client:
        s1 = client.post(
            "/api/sources",
            headers=headers,
            json={"name": "Paused One", "url": "https://paused-one.example/rss.xml"},
        ).json()["id"]
        s2 = client.post(
            "/api/sources",
            headers=headers,
            json={"name": "Paused Two", "url": "https://paused-two.example/atom.xml"},
        ).json()["id"]
        s_active = client.post(
            "/api/sources",
            headers=headers,
            json={"name": "Active Three", "url": "https://already-active.example/rss.xml"},
        ).json()["id"]

        with transaction() as con:
            con.execute(
                "UPDATE sources SET enabled=0, last_scanned_at='2026-10-01T00:00:00Z' WHERE id IN (?,?,?)",
                (s1, s2, default_src["id"]),
            )
            con.execute("DELETE FROM jobs")
            cand_id = int(
                con.execute(
                    "INSERT INTO candidates(title,author,description,genres,score,explanation,status,source_id,normalized_key) "
                    "VALUES(?,?,?,?,?,?,?,?,?)",
                    (
                        "OPML Restored Book",
                        "Author One",
                        "Restored when feed is re-enabled via OPML.",
                        json.dumps(["Fantasy"]),
                        84.0,
                        json.dumps(["From Paused One"]),
                        "hidden",
                        s1,
                        "opml restored book::author one",
                    ),
                ).lastrowid
            )
            con.execute(
                "UPDATE candidate_quality SET quality_status='accepted',quality_score=0.9,metadata_confidence=0.85 WHERE candidate_id=?",
                (cand_id,),
            )
            con.execute(
                "INSERT OR REPLACE INTO candidate_sources(candidate_id,source_id,source_url) VALUES(?,?,?)",
                (cand_id, s1, "https://paused-one.example/books/1"),
            )
            rejected_id = int(
                con.execute(
                    "INSERT INTO candidates(title,author,description,genres,score,explanation,status,source_id,normalized_key) "
                    "VALUES(?,?,?,?,?,?,?,?,?)",
                    (
                        "OPML Passed Book",
                        "Author Two",
                        "Passed book whose eligibility updates.",
                        json.dumps(["Fantasy"]),
                        79.0,
                        json.dumps(["From Paused Two"]),
                        "maybe_later",
                        s2,
                        "opml passed book::author two",
                    ),
                ).lastrowid
            )
            con.execute(
                "UPDATE candidate_quality SET quality_status='accepted',quality_score=0.88,metadata_confidence=0.85 WHERE candidate_id=?",
                (rejected_id,),
            )
            con.execute(
                "INSERT OR REPLACE INTO candidate_sources(candidate_id,source_id,source_url) VALUES(?,?,?)",
                (rejected_id, s2, "https://paused-two.example/books/2"),
            )

        opml_xml = f"""<?xml version="1.0" encoding="UTF-8"?>
<opml version="2.0">
  <body>
    <outline type="rss" text="Revived One" xmlUrl="https://PAUSED-ONE.example:443/rss.xml" />
    <outline type="rss" text="Duplicate One" xmlUrl="https://paused-one.example/rss.xml" />
    <outline type="rss" text="" xmlUrl="https://paused-two.example/atom.xml" />
    <outline type="rss" text="Active Three" xmlUrl="https://already-active.example/rss.xml" />
    <outline type="rss" text="Paused Default" xmlUrl="{default_src['url']}" />
  </body>
</opml>
""".encode("utf-8")

        resp = client.post(
            "/api/sources/opml",
            headers=headers,
            files={"file": ("reactivate.opml", opml_xml, "text/x-opml")},
            data={
                "lifecycle": "one_time",
                "filters": json.dumps(
                    {"include_genres": ["fantasy"], "exclude_genres": ["horror"]}
                ),
            },
        )
        assert resp.status_code == 200, resp.text
        body = resp.json()
        assert body["imported"] == 0
        assert body["reactivated"] == 2
        assert body["reactivated_source_ids"] == [s1, s2]
        assert body["duplicates"] == 3
        assert body["skipped"] == 0
        assert body["job_id"] is not None

        # Exactly one deduplicated sync job queued
        sync_jobs = rows("SELECT id, kind, status FROM jobs WHERE kind='sync'")
        assert len(sync_jobs) == 1
        assert sync_jobs[0]["id"] == body["job_id"]

        # Reactivated custom rows kept their IDs, updated settings, and cleared one_time scan timestamps
        updated_s1 = row("SELECT * FROM sources WHERE id=?", (s1,))
        updated_s2 = row("SELECT * FROM sources WHERE id=?", (s2,))
        assert updated_s1["enabled"] == 1
        assert updated_s1["name"] == "Revived One"
        assert updated_s1["lifecycle"] == "one_time"
        assert updated_s1["last_scanned_at"] is None
        assert json.loads(updated_s1["filters"]) == {
            "include_genres": ["fantasy"],
            "exclude_genres": ["horror"],
        }
        assert updated_s2["enabled"] == 1
        assert updated_s2["name"] == "Paused Two"  # preserved existing name when OPML title was empty
        assert updated_s2["lifecycle"] == "one_time"

        # Active source untouched and paused default source NOT reactivated
        assert row("SELECT enabled FROM sources WHERE id=?", (s_active,))["enabled"] == 1
        assert (
            row("SELECT enabled FROM sources WHERE id=?", (default_src["id"],))["enabled"]
            == 0
        )

        # Hidden candidate with positive score restored to 'recommended' and candidate_eligibility patches returned
        assert (
            row("SELECT status FROM candidates WHERE id=?", (cand_id,))["status"]
            == "recommended"
        )
        patches = {item["id"]: item for item in body["candidate_eligibility"]}
        assert patches[rejected_id]["source_id"] == s2
        assert patches[rejected_id]["source_enabled"] is True
        assert patches[rejected_id]["source_filter_eligible"] is True


def test_opml_roundtrip_preserves_paused_lifecycles_and_genre_filters(
    database, monkeypatch: pytest.MonkeyPatch
):
    _mock_public_dns(
        monkeypatch,
        {
            "perm-active.example": "93.184.216.71",
            "onetime-active.example": "93.184.216.72",
            "perm-paused.example": "93.184.216.73",
            "onetime-paused.example": "93.184.216.74",
        },
    )
    admin_headers = authenticated_headers()
    second_account = profiles.create_account(
        "roundtrip-reader", "roundtrip-strong-password", role="user"
    )
    profiles.update_password(second_account["id"], f"cred-{uuid.uuid4().hex}")
    second_profile_id = second_account["profile_id"]
    with profile_scope(second_profile_id):
        initialize()
    second_session, _ = profiles.create_session(second_account["id"])
    second_headers = {"x-bookward-session": second_session}

    with TestClient(app) as client:
        s1 = client.post(
            "/api/sources",
            headers=admin_headers,
            json={
                "name": "Active Permanent",
                "url": "https://perm-active.example/feed.xml",
                "lifecycle": "permanent",
                "filters": {
                    "include_genres": ["science fiction", "fantasy"],
                    "exclude_genres": ["romance"],
                },
            },
        )
        assert s1.status_code == 200, s1.text
        s2 = client.post(
            "/api/sources",
            headers=admin_headers,
            json={
                "name": "Active One-Time",
                "url": "https://onetime-active.example/list.xml",
                "lifecycle": "one_time",
                "filters": {"include_genres": ["mystery"], "exclude_genres": []},
            },
        )
        assert s2.status_code == 200, s2.text
        s3 = client.post(
            "/api/sources",
            headers=admin_headers,
            json={
                "name": "Paused Permanent",
                "url": "https://perm-paused.example/feed.xml",
                "lifecycle": "permanent",
                "filters": {
                    "include_genres": ["history"],
                    "exclude_genres": ["cookbook"],
                },
            },
        )
        assert s3.status_code == 200, s3.text
        s4 = client.post(
            "/api/sources",
            headers=admin_headers,
            json={
                "name": "Paused One-Time",
                "url": "https://onetime-paused.example/list.xml",
                "lifecycle": "one_time",
                "filters": {"include_genres": [], "exclude_genres": ["horror"]},
            },
        )
        assert s4.status_code == 200, s4.text

        # Pause s3 and s4, plus insert a pasted list that must be omitted from OPML export.
        assert (
            client.put(f"/api/sources/{s3.json()['id']}/toggle", headers=admin_headers).status_code
            == 200
        )
        assert (
            client.put(f"/api/sources/{s4.json()['id']}/toggle", headers=admin_headers).status_code
            == 200
        )
        with transaction() as con:
            con.execute(
                "INSERT INTO sources(name,url,kind,enabled,weight,lifecycle,filters) "
                "VALUES('Pasted List','pasted://list-1','pasted',1,1.0,'one_time','{}')"
            )

        exported = client.get("/api/sources/opml", headers=admin_headers)
        assert exported.status_code == 200, exported.text
        xml_text = exported.content.decode("utf-8")
        assert 'xmlns:bookward="' in xml_text
        root = ET.fromstring(exported.content)
        assert root.tag == "opml"
        assert root.attrib["version"] == "2.0"
        outlines = root.findall("./body/outline")
        assert len(outlines) == 4
        by_url = {el.attrib["xmlUrl"]: el for el in outlines}
        assert set(by_url.keys()) == {
            "https://perm-active.example/feed.xml",
            "https://onetime-active.example/list.xml",
            "https://perm-paused.example/feed.xml",
            "https://onetime-paused.example/list.xml",
        }
        ns = opml.BOOKWARD_OPML_NAMESPACE
        for el in outlines:
            assert el.attrib["text"]
            assert el.attrib["title"] == el.attrib["text"]
            assert el.attrib["type"] == "rss"
            assert el.attrib["xmlUrl"]

        assert by_url["https://perm-paused.example/feed.xml"].attrib[f"{{{ns}}}enabled"] == "false"
        assert by_url["https://perm-paused.example/feed.xml"].attrib[f"{{{ns}}}lifecycle"] == "permanent"
        assert by_url["https://perm-paused.example/feed.xml"].attrib[f"{{{ns}}}includeGenres"] == "history"
        assert by_url["https://perm-paused.example/feed.xml"].attrib[f"{{{ns}}}excludeGenres"] == "cookbook"

        # Import exported OPML into a clean profile with conflicting form defaults;
        # embedded Bookward metadata must win by default.
        reimported = client.post(
            "/api/sources/opml",
            headers=second_headers,
            files={"file": ("bookward-sources.opml", exported.content, "application/xml")},
            data={
                "lifecycle": "one_time",
                "filters": json.dumps({"include_genres": ["poetry"], "exclude_genres": []}),
            },
        )
        assert reimported.status_code == 200, reimported.text
        payload = reimported.json()
        assert payload["imported"] == 4
        assert payload["imported_paused"] == 2
        assert payload["job_id"] is not None

        with profile_scope(second_profile_id):
            migrated = {
                item["url"]: item
                for item in rows(
                    "SELECT name, url, kind, is_default, enabled, lifecycle, filters FROM sources"
                )
                if opml._is_exportable_custom_source(item)
            }
            assert len(migrated) == 4
            assert migrated["https://perm-active.example/feed.xml"]["enabled"] == 1
            assert migrated["https://perm-active.example/feed.xml"]["lifecycle"] == "permanent"
            assert json.loads(migrated["https://perm-active.example/feed.xml"]["filters"]) == {
                "include_genres": ["science fiction", "fantasy"],
                "exclude_genres": ["romance"],
            }
            assert migrated["https://onetime-active.example/list.xml"]["enabled"] == 1
            assert migrated["https://onetime-active.example/list.xml"]["lifecycle"] == "one_time"
            assert json.loads(migrated["https://onetime-active.example/list.xml"]["filters"]) == {
                "include_genres": ["mystery"],
                "exclude_genres": [],
            }
            assert migrated["https://perm-paused.example/feed.xml"]["enabled"] == 0
            assert migrated["https://perm-paused.example/feed.xml"]["lifecycle"] == "permanent"
            assert json.loads(migrated["https://perm-paused.example/feed.xml"]["filters"]) == {
                "include_genres": ["history"],
                "exclude_genres": ["cookbook"],
            }
            assert migrated["https://onetime-paused.example/list.xml"]["enabled"] == 0
            assert migrated["https://onetime-paused.example/list.xml"]["lifecycle"] == "one_time"
            assert json.loads(migrated["https://onetime-paused.example/list.xml"]["filters"]) == {
                "include_genres": [],
                "exclude_genres": ["horror"],
            }


def test_opml_paused_only_import_override_and_no_reactivation_when_paused(
    database, monkeypatch: pytest.MonkeyPatch
):
    _mock_public_dns(
        monkeypatch,
        {
            "paused-feed.example": "93.184.216.81",
            "override-feed.example": "93.184.216.82",
        },
    )
    headers = authenticated_headers()
    paused_opml = f"""<?xml version="1.0" encoding="UTF-8"?>
<opml version="2.0" xmlns:bookward="{opml.BOOKWARD_OPML_NAMESPACE}">
  <body>
    <outline text="Paused Feed" title="Paused Feed" type="rss"
      xmlUrl="https://paused-feed.example/rss.xml"
      bookward:lifecycle="one_time"
      bookward:enabled="false"
      bookward:includeGenres="fantasy"
      bookward:excludeGenres="romance" />
  </body>
</opml>
""".encode("utf-8")

    with TestClient(app) as client:
        with transaction() as con:
            con.execute("DELETE FROM jobs")

        first = client.post(
            "/api/sources/opml",
            headers=headers,
            files={"file": ("paused.opml", paused_opml, "application/xml")},
        )
        assert first.status_code == 200, first.text
        first_body = first.json()
        assert first_body["imported"] == 1
        assert first_body["imported_paused"] == 1
        assert first_body["job_id"] is None
        assert rows("SELECT id FROM jobs WHERE kind='sync'") == []

        # Re-importing the paused outline must NOT reactivate the paused source.
        second = client.post(
            "/api/sources/opml",
            headers=headers,
            files={"file": ("paused.opml", paused_opml, "application/xml")},
        )
        assert second.status_code == 200, second.text
        second_body = second.json()
        assert second_body["imported"] == 0
        assert second_body["reactivated"] == 0
        assert second_body["duplicates"] == 1
        assert second_body["job_id"] is None
        assert (
            row("SELECT enabled FROM sources WHERE url='https://paused-feed.example/rss.xml'")[
                "enabled"
            ]
            == 0
        )

        # Importing with override_metadata=true overrides embedded paused/lifecycle/filters
        # with the form defaults and queues a sync job.
        override_opml = f"""<?xml version="1.0" encoding="UTF-8"?>
<opml version="2.0" xmlns:bookward="{opml.BOOKWARD_OPML_NAMESPACE}">
  <body>
    <outline text="Override Feed" title="Override Feed" type="rss"
      xmlUrl="https://override-feed.example/rss.xml"
      bookward:lifecycle="one_time"
      bookward:enabled="false"
      bookward:includeGenres="fantasy"
      bookward:excludeGenres="romance" />
  </body>
</opml>
""".encode("utf-8")
        overridden = client.post(
            "/api/sources/opml",
            headers=headers,
            files={"file": ("override.opml", override_opml, "application/xml")},
            data={
                "lifecycle": "permanent",
                "filters": json.dumps({"include_genres": ["sci-fi"], "exclude_genres": []}),
                "override_metadata": "true",
            },
        )
        assert overridden.status_code == 200, overridden.text
        overridden_body = overridden.json()
        assert overridden_body["imported"] == 1
        assert overridden_body["imported_paused"] == 0
        assert overridden_body["job_id"] is not None
        inserted = row(
            "SELECT enabled, lifecycle, filters FROM sources WHERE url='https://override-feed.example/rss.xml'"
        )
        assert inserted["enabled"] == 1
        assert inserted["lifecycle"] == "permanent"
        assert json.loads(inserted["filters"]) == {
            "include_genres": ["sci-fi"],
            "exclude_genres": [],
        }


def test_bulk_toggle_sources_recomputes_provenance_excludes_demo_and_queues_single_job(
    database, monkeypatch: pytest.MonkeyPatch
):
    _mock_public_dns(
        monkeypatch,
        {
            "bulk-one.example": "93.184.216.91",
            "bulk-two.example": "93.184.216.92",
            "bulk-stay.example": "93.184.216.93",
        },
    )
    headers = authenticated_headers()

    with TestClient(app) as client:
        s1 = client.post(
            "/api/sources",
            headers=headers,
            json={"name": "Bulk One", "url": "https://bulk-one.example/rss.xml"},
        ).json()["id"]
        s2 = client.post(
            "/api/sources",
            headers=headers,
            json={"name": "Bulk Two", "url": "https://bulk-two.example/rss.xml"},
        ).json()["id"]
        s_stay = client.post(
            "/api/sources",
            headers=headers,
            json={"name": "Bulk Stay", "url": "https://bulk-stay.example/rss.xml"},
        ).json()["id"]
        default_src = row("SELECT id, enabled FROM sources WHERE is_default=1")
        assert default_src is not None
        default_id = int(default_src["id"])

        with transaction() as con:
            pasted_id = int(
                con.execute(
                    "INSERT INTO sources(name,url,kind,enabled,weight,lifecycle,filters,last_scanned_at,last_status) "
                    "VALUES('Pasted Bulk','pasted://bulk-1','pasted',1,1.0,'one_time','{}','2026-04-01T00:00:00Z','ok:2')"
                ).lastrowid
            )
            # C1 owned exclusively by s1; C2 shared by s1 and s2; C3 shared by s1 and s_stay.
            c1 = int(
                con.execute(
                    "INSERT INTO candidates(title,author,normalized_key,status,score,source_id,source_url) "
                    "VALUES('Exclusive Book','Author A','exclusive-book::author-a','recommended',80,?,'https://bulk-one.example/b1')",
                    (s1,),
                ).lastrowid
            )
            con.execute(
                "INSERT OR IGNORE INTO candidate_sources(candidate_id,source_id,source_url) VALUES(?,?,'https://bulk-one.example/b1')",
                (c1, s1),
            )
            c2 = int(
                con.execute(
                    "INSERT INTO candidates(title,author,normalized_key,status,score,source_id,source_url) "
                    "VALUES('Shared Paused Book','Author B','shared-paused-book::author-b','recommended',78,?,'https://bulk-one.example/b2')",
                    (s1,),
                ).lastrowid
            )
            con.execute(
                "INSERT OR IGNORE INTO candidate_sources(candidate_id,source_id,source_url) VALUES(?,?,'https://bulk-one.example/b2')",
                (c2, s1),
            )
            con.execute(
                "INSERT OR IGNORE INTO candidate_sources(candidate_id,source_id,source_url) VALUES(?,?,'https://bulk-two.example/b2')",
                (c2, s2),
            )
            c3 = int(
                con.execute(
                    "INSERT INTO candidates(title,author,normalized_key,status,score,source_id,source_url) "
                    "VALUES('Reassigned Book','Author C','reassigned-book::author-c','recommended',82,?,'https://bulk-one.example/b3')",
                    (s1,),
                ).lastrowid
            )
            con.execute(
                "INSERT OR IGNORE INTO candidate_sources(candidate_id,source_id,source_url) VALUES(?,?,'https://bulk-one.example/b3')",
                (c3, s1),
            )
            con.execute(
                "INSERT OR IGNORE INTO candidate_sources(candidate_id,source_id,source_url) VALUES(?,?,'https://bulk-stay.example/b3')",
                (c3, s_stay),
            )
            con.execute("DELETE FROM jobs")

        # Bulk pause s1, s2, and attempt to include default_id: default demo must remain untouched.
        paused = client.put(
            "/api/sources/bulk-toggle",
            headers=headers,
            json={"source_ids": [s1, s2, default_id], "enabled": False},
        )
        assert paused.status_code == 200, paused.text
        paused_body = paused.json()
        assert paused_body["enabled"] == 0
        assert paused_body["updated_count"] == 2
        assert set(paused_body["updated_ids"]) == {s1, s2}
        assert paused_body["job_id"] is None
        assert paused_body["demoted_candidates"] == 2
        assert row("SELECT enabled FROM sources WHERE id=?", (default_id,))["enabled"] == 1
        assert row("SELECT status FROM candidates WHERE id=?", (c1,))["status"] == "new"
        assert row("SELECT status FROM candidates WHERE id=?", (c2,))["status"] == "new"
        c3_row = row("SELECT status, source_id FROM candidates WHERE id=?", (c3,))
        assert c3_row["status"] == "recommended"
        assert c3_row["source_id"] == s_stay

        # Bulk resume s1 and s2: reconciles and queues exactly one sync job.
        resumed = client.put(
            "/api/sources/bulk-toggle",
            headers=headers,
            json={"source_ids": [s1, s2], "enabled": True},
        )
        assert resumed.status_code == 200, resumed.text
        resumed_body = resumed.json()
        assert resumed_body["enabled"] == 1
        assert resumed_body["updated_count"] == 2
        assert resumed_body["job_id"] is not None
        sync_jobs = rows("SELECT id, kind FROM jobs WHERE kind='sync'")
        assert len(sync_jobs) == 1
        assert sync_jobs[0]["id"] == resumed_body["job_id"]

        # Pausing and resuming a completed pasted source queues a single score job (not sync).
        with transaction() as con:
            con.execute("DELETE FROM jobs")
        assert (
            client.put(
                "/api/sources/bulk-toggle",
                headers=headers,
                json={"source_ids": [pasted_id], "enabled": False},
            ).status_code
            == 200
        )
        resumed_pasted = client.put(
            "/api/sources/bulk-toggle",
            headers=headers,
            json={"source_ids": [pasted_id], "enabled": True},
        )
        assert resumed_pasted.status_code == 200, resumed_pasted.text
        assert resumed_pasted.json()["job_id"] is not None
        jobs = rows("SELECT id, kind FROM jobs")
        assert len(jobs) == 1
        assert jobs[0]["kind"] == "score"

        # Passing only the default demo source must be rejected with 400.
        demo_only = client.put(
            "/api/sources/bulk-toggle",
            headers=headers,
            json={"source_ids": [default_id], "enabled": False},
        )
        assert demo_only.status_code == 400

        # The id cap is generous enough for "all visible sources" selections.
        many = client.put(
            "/api/sources/bulk-toggle",
            headers=headers,
            json={"source_ids": list(range(10_000, 10_600)) + [s1], "enabled": True},
        )
        assert many.status_code != 422, many.text
        too_many = client.put(
            "/api/sources/bulk-toggle",
            headers=headers,
            json={"source_ids": list(range(1, 10_002)), "enabled": True},
        )
        assert too_many.status_code == 422


def test_bulk_pause_reconciles_hidden_candidates_once_and_promotes_duplicates(
    database, monkeypatch: pytest.MonkeyPatch
):
    from afterword_engine import main as main_module
    from afterword_engine import quality as quality_module

    _mock_public_dns(
        monkeypatch,
        {
            "pause-one.example": "93.184.216.94",
            "pause-two.example": "93.184.216.95",
            "pause-three.example": "93.184.216.96",
            "pause-stay.example": "93.184.216.97",
        },
    )
    headers = authenticated_headers()

    with TestClient(app) as client:
        s1 = client.post(
            "/api/sources",
            headers=headers,
            json={"name": "Pause One", "url": "https://pause-one.example/rss.xml"},
        ).json()["id"]
        s2 = client.post(
            "/api/sources",
            headers=headers,
            json={"name": "Pause Two", "url": "https://pause-two.example/rss.xml"},
        ).json()["id"]
        s3 = client.post(
            "/api/sources",
            headers=headers,
            json={"name": "Pause Three", "url": "https://pause-three.example/rss.xml"},
        ).json()["id"]
        s_stay = client.post(
            "/api/sources",
            headers=headers,
            json={"name": "Pause Stay", "url": "https://pause-stay.example/rss.xml"},
        ).json()["id"]

        with transaction() as con:
            w1_paused = int(
                con.execute(
                    "INSERT INTO candidates(title,author,normalized_key,status,score,source_id,source_url) "
                    "VALUES('Shared Work','Author Dup','shared-work::author-dup','recommended',90,?,'https://pause-one.example/w1')",
                    (s1,),
                ).lastrowid
            )
            w1_stay = int(
                con.execute(
                    "INSERT INTO candidates(title,author,normalized_key,status,score,source_id,source_url) "
                    "VALUES('Shared Work (Paperback)','Author Dup','shared-work-paperback::author-dup','recommended',84,?,'https://pause-stay.example/w1')",
                    (s_stay,),
                ).lastrowid
            )
            con.execute(
                "UPDATE candidate_quality SET quality_status='accepted',quality_score=0.96,"
                "provider='openlibrary',work_id='/works/OLBULK1',audit_version=?,audited_at='2026-06-01 00:00:00' "
                "WHERE candidate_id=?",
                (quality_module.QUALITY_VERSION, w1_paused),
            )
            con.execute(
                "UPDATE candidate_quality SET quality_status='accepted',quality_score=0.85,"
                "provider='openlibrary',work_id='/works/OLBULK1',audit_version=?,audited_at='2026-06-01 00:00:00' "
                "WHERE candidate_id=?",
                (quality_module.QUALITY_VERSION, w1_stay),
            )
            c2 = int(
                con.execute(
                    "INSERT INTO candidates(title,author,normalized_key,status,score,source_id,source_url) "
                    "VALUES('Paused Book Two','Author Two','paused-book-two::author-two','recommended',80,?,'https://pause-two.example/b2')",
                    (s2,),
                ).lastrowid
            )
            c3 = int(
                con.execute(
                    "INSERT INTO candidates(title,author,normalized_key,status,score,source_id,source_url) "
                    "VALUES('Paused Book Three','Author Three','paused-book-three::author-three','recommended',78,?,'https://pause-three.example/b3')",
                    (s3,),
                ).lastrowid
            )
            quality_module._dedupe_and_hide(con)

        assert row("SELECT status FROM candidates WHERE id=?", (w1_paused,))["status"] == "recommended"
        assert row("SELECT status FROM candidates WHERE id=?", (w1_stay,))["status"] == "hidden"

        orig_reconcile = quality_module.reconcile_hidden_candidates
        reconcile_calls = 0

        def spy_reconcile(*args, **kwargs):
            nonlocal reconcile_calls
            reconcile_calls += 1
            return orig_reconcile(*args, **kwargs)

        monkeypatch.setattr(quality_module, "reconcile_hidden_candidates", spy_reconcile)
        monkeypatch.setattr(main_module, "reconcile_hidden_candidates", spy_reconcile)

        paused = client.put(
            "/api/sources/bulk-toggle",
            headers=headers,
            json={"source_ids": [s1, s2, s3], "enabled": False},
        )
        assert paused.status_code == 200, paused.text
        paused_body = paused.json()
        assert paused_body["updated_count"] == 3
        assert paused_body["demoted_candidates"] == 3
        assert reconcile_calls == 1
        assert row("SELECT status FROM candidates WHERE id=?", (w1_stay,))["status"] == "recommended"
        assert (
            json.loads(
                row("SELECT flags_json FROM candidate_quality WHERE candidate_id=?", (w1_stay,))[
                    "flags_json"
                ]
            )
            == []
        )
        assert row("SELECT status FROM candidates WHERE id=?", (w1_paused,))["status"] == "hidden"
        assert row("SELECT status FROM candidates WHERE id=?", (c2,))["status"] == "new"
        assert row("SELECT status FROM candidates WHERE id=?", (c3,))["status"] == "new"

        reconcile_calls = 0
        noop_pause = client.put(
            "/api/sources/bulk-toggle",
            headers=headers,
            json={"source_ids": [s1, s2, s3], "enabled": False},
        )
        assert noop_pause.status_code == 200, noop_pause.text
        noop_body = noop_pause.json()
        assert noop_body["updated_count"] == 0
        assert noop_body["demoted_candidates"] == 0
        assert reconcile_calls == 0


