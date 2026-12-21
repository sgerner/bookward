import asyncio
import smtplib
import socket
import ssl
import time
from pathlib import Path

import httpx
import pytest

from afterword_engine import (
    database as db_module,
    digest,
    embeddings,
    ingestion,
    librarr,
    llm_reranker,
    oidc,
    security,
)
from afterword_engine.association_sources.common import fetch_pinned_association_json
from afterword_engine.config import settings


IPV6_UNREACHABLE = "2606:4700:4700::1111"
IPV6_UNREACHABLE_2 = "2606:4700:4700::1001"
IPV6_UNREACHABLE_3 = "2606:4700:4700::2222"
IPV6_UNREACHABLE_4 = "2606:4700:4700::3333"
IPV4_REACHABLE = "93.184.216.34"
IPV4_SECOND = "93.184.216.35"


def _dual_stack_getaddrinfo(
    ipv6_list: list[str],
    ipv4_list: list[str],
    *,
    delay_seconds: float = 0.0,
):
    def _fake_getaddrinfo(host, port, *args, **kwargs):
        if delay_seconds > 0:
            time.sleep(delay_seconds)
        effective_port = port or 443
        records = [
            (socket.AF_INET6, socket.SOCK_STREAM, 6, "", (addr, effective_port, 0, 0))
            for addr in ipv6_list
        ]
        records.extend(
            (socket.AF_INET, socket.SOCK_STREAM, 6, "", (addr, effective_port))
            for addr in ipv4_list
        )
        return records

    return _fake_getaddrinfo


def _init_temp_db(tmp_path: Path, monkeypatch) -> None:
    monkeypatch.setattr(settings, "db", str(tmp_path / "afterword.db"))
    db_module.initialize(seed_demo=False)


def test_resolve_public_target_addresses_interleaves_deduplicates_and_rejects_any_non_global(
    monkeypatch,
) -> None:
    # Interleaves IPv6 and IPv4 starting with first-seen family and deduplicates.
    def _multi_family(host, port, *args, **kwargs):
        return [
            (socket.AF_INET6, socket.SOCK_STREAM, 6, "", (IPV6_UNREACHABLE, 443, 0, 0)),
            (socket.AF_INET6, socket.SOCK_STREAM, 6, "", (IPV6_UNREACHABLE, 443, 0, 0)),
            (socket.AF_INET6, socket.SOCK_STREAM, 6, "", (IPV6_UNREACHABLE_2, 443, 0, 0)),
            (socket.AF_INET6, socket.SOCK_STREAM, 6, "", (IPV6_UNREACHABLE_3, 443, 0, 0)),
            (socket.AF_INET, socket.SOCK_STREAM, 6, "", (IPV4_REACHABLE, 443)),
            (socket.AF_INET, socket.SOCK_STREAM, 6, "", (IPV4_SECOND, 443)),
        ]

    monkeypatch.setattr(socket, "getaddrinfo", _multi_family)
    target = security.PublicTarget("https", "dual.example.test", 443)
    addresses = security.resolve_public_target_addresses(target)
    assert addresses == (
        IPV6_UNREACHABLE,
        IPV4_REACHABLE,
        IPV6_UNREACHABLE_2,
        IPV4_SECOND,
        IPV6_UNREACHABLE_3,
    )
    assert security.resolve_public_target_address(target) == IPV6_UNREACHABLE

    pinned_sync = security.resolve_pinned_target("https://dual.example.test/v1")
    assert pinned_sync.address == IPV6_UNREACHABLE
    assert pinned_sync.addresses == addresses
    assert pinned_sync.pinned is True

    pinned_async = asyncio.run(
        security.resolve_pinned_target_async("https://dual.example.test/v1")
    )
    assert pinned_async.address == IPV6_UNREACHABLE
    assert pinned_async.addresses == addresses

    # Reject the entire target if ANY record in the DNS response is non-global.
    for bad_ip in ("127.0.0.1", "10.0.0.5", "169.254.169.254", "::1", "fe80::1"):
        family = socket.AF_INET6 if ":" in bad_ip else socket.AF_INET
        sockaddr = (bad_ip, 443, 0, 0) if family == socket.AF_INET6 else (bad_ip, 443)

        def _mixed_dns(host, port, *args, _fam=family, _sa=sockaddr, **kwargs):
            return [
                (socket.AF_INET, socket.SOCK_STREAM, 6, "", (IPV4_REACHABLE, 443)),
                (_fam, socket.SOCK_STREAM, 6, "", _sa),
            ]

        monkeypatch.setattr(socket, "getaddrinfo", _mixed_dns)
        with pytest.raises(ValueError, match="Private, loopback, and link-local"):
            security.resolve_public_target_addresses(target)
        with pytest.raises(ValueError, match="Private, loopback, and link-local"):
            asyncio.run(security.resolve_pinned_target_async("https://dual.example.test/v1"))


def test_security_async_helpers_fallback_from_unreachable_ipv6_to_ipv4(monkeypatch) -> None:
    monkeypatch.setattr(
        socket,
        "getaddrinfo",
        _dual_stack_getaddrinfo(
            [IPV6_UNREACHABLE, IPV6_UNREACHABLE_2, IPV6_UNREACHABLE_3],
            [IPV4_REACHABLE],
        ),
    )

    seen_hosts: list[tuple[str, str, str | None]] = []

    def handler(request: httpx.Request) -> httpx.Response:
        seen_hosts.append(
            (
                request.url.host,
                request.headers.get("host", ""),
                request.extensions.get("sni_hostname"),
            )
        )
        if request.url.host == IPV6_UNREACHABLE:
            raise httpx.ConnectError(
                f"Network is unreachable [{IPV6_UNREACHABLE}]",
                request=request,
            )
        if request.url.path == "/json":
            return httpx.Response(200, json={"ok": True}, request=request)
        if request.url.path == "/stream":
            return httpx.Response(
                200,
                headers={"content-type": "text/plain"},
                content=b"stream-data",
                request=request,
            )
        return httpx.Response(
            200,
            headers={"content-type": "text/plain"},
            content=b"bytes-data",
            request=request,
        )

    async def run():
        async with httpx.AsyncClient(
            transport=httpx.MockTransport(handler),
            follow_redirects=False,
            trust_env=False,
        ) as client:
            _r1, body = await security.send_pinned_bytes_async(
                "GET",
                "https://dual.example.test/bytes",
                client=client,
                max_bytes=1024,
            )
            assert body == b"bytes-data"

            _r2, payload = await security.send_pinned_json_async(
                "GET",
                "https://dual.example.test/json",
                client=client,
                max_bytes=1024,
            )
            assert payload == {"ok": True}

    asyncio.run(run())

    # Verify open_pinned_stream_async also falls back cleanly.
    real_async_client = httpx.AsyncClient

    def client_factory(*args, **kwargs):
        return real_async_client(
            *args,
            transport=httpx.MockTransport(handler),
            **kwargs,
        )

    monkeypatch.setattr(security.httpx, "AsyncClient", client_factory)

    async def run_stream():
        stream_client, response = await security.open_pinned_stream_async(
            "GET",
            "https://dual.example.test/stream",
        )
        try:
            chunks = [chunk async for chunk in response.aiter_bytes()]
            assert b"".join(chunks) == b"stream-data"
        finally:
            await response.aclose()
            await stream_client.aclose()

    asyncio.run(run_stream())

    # Each of the 3 calls tried IPv6 first, then immediately fell back to IPv4 (due to interleaving).
    assert seen_hosts == [
        (IPV6_UNREACHABLE, "dual.example.test", "dual.example.test"),
        (IPV4_REACHABLE, "dual.example.test", "dual.example.test"),
        (IPV6_UNREACHABLE, "dual.example.test", "dual.example.test"),
        (IPV4_REACHABLE, "dual.example.test", "dual.example.test"),
        (IPV6_UNREACHABLE, "dual.example.test", "dual.example.test"),
        (IPV4_REACHABLE, "dual.example.test", "dual.example.test"),
    ]


def test_non_connect_errors_do_not_retry_second_ip(monkeypatch) -> None:
    monkeypatch.setattr(
        socket,
        "getaddrinfo",
        _dual_stack_getaddrinfo([IPV6_UNREACHABLE], [IPV4_REACHABLE]),
    )

    # 1. ReadTimeout after connect must not retry.
    read_timeout_hosts: list[str] = []

    def read_timeout_handler(request: httpx.Request) -> httpx.Response:
        read_timeout_hosts.append(request.url.host)
        raise httpx.ReadTimeout(
            f"Read timed out talking to [{IPV6_UNREACHABLE}]",
            request=request,
        )

    async def run_read_timeout():
        async with httpx.AsyncClient(
            transport=httpx.MockTransport(read_timeout_handler),
            follow_redirects=False,
            trust_env=False,
        ) as client:
            with pytest.raises(httpx.ReadTimeout) as exc_info:
                await security.send_pinned_json_async(
                    "POST",
                    "https://dual.example.test/submit?token=secret",
                    client=client,
                    max_bytes=1024,
                )
            assert IPV6_UNREACHABLE not in str(exc_info.value)
            assert "dual.example.test" in str(exc_info.value)

    asyncio.run(run_read_timeout())
    assert read_timeout_hosts == [IPV6_UNREACHABLE]

    # 2. HTTP 500 after connect must not retry.
    http_500_hosts: list[str] = []

    def http_500_handler(request: httpx.Request) -> httpx.Response:
        http_500_hosts.append(request.url.host)
        return httpx.Response(500, json={"error": "boom"}, request=request)

    async def run_http_500():
        async with httpx.AsyncClient(
            transport=httpx.MockTransport(http_500_handler),
            follow_redirects=False,
            trust_env=False,
        ) as client:
            with pytest.raises(httpx.HTTPStatusError):
                await security.send_pinned_json_async(
                    "POST",
                    "https://dual.example.test/submit",
                    client=client,
                    max_bytes=1024,
                )

    asyncio.run(run_http_500())
    assert http_500_hosts == [IPV6_UNREACHABLE]

    # 3. TLS certificate verification error wrapped in ConnectError must not retry.
    tls_hosts: list[str] = []

    def tls_handler(request: httpx.Request) -> httpx.Response:
        tls_hosts.append(request.url.host)
        ssl_exc = ssl.SSLCertVerificationError("certificate verify failed")
        raise httpx.ConnectError(
            f"TLS failed for [{IPV6_UNREACHABLE}]",
            request=request,
        ) from ssl_exc

    async def run_tls_error():
        async with httpx.AsyncClient(
            transport=httpx.MockTransport(tls_handler),
            follow_redirects=False,
            trust_env=False,
        ) as client:
            with pytest.raises(httpx.ConnectError) as exc_info:
                await security.send_pinned_bytes_async(
                    "POST",
                    "https://dual.example.test/submit",
                    client=client,
                    max_bytes=1024,
                )
            assert IPV6_UNREACHABLE not in str(exc_info.value)

    asyncio.run(run_tls_error())
    assert tls_hosts == [IPV6_UNREACHABLE]


def test_connect_attempts_capped_at_four_and_errors_sanitize_all_ips(monkeypatch) -> None:
    monkeypatch.setattr(
        socket,
        "getaddrinfo",
        _dual_stack_getaddrinfo(
            [
                IPV6_UNREACHABLE,
                IPV6_UNREACHABLE_2,
                IPV6_UNREACHABLE_3,
                IPV6_UNREACHABLE_4,
            ],
            [IPV4_REACHABLE, IPV4_SECOND],
        ),
    )

    attempted: list[str] = []

    def always_fail(request: httpx.Request) -> httpx.Response:
        attempted.append(request.url.host)
        raise httpx.ConnectTimeout(
            f"Timed out connecting to {request.url.host} for https://{request.url.host}/path?api_key=supersecret",
            request=request,
        )

    async def run():
        async with httpx.AsyncClient(
            transport=httpx.MockTransport(always_fail),
            follow_redirects=False,
            trust_env=False,
        ) as client:
            with pytest.raises(httpx.ConnectTimeout) as exc_info:
                await security.send_pinned_bytes_async(
                    "GET",
                    "https://multi.example.test/path?api_key=supersecret",
                    client=client,
                    max_bytes=1024,
                )
            msg = str(exc_info.value)
            for ip in (
                IPV6_UNREACHABLE,
                IPV6_UNREACHABLE_2,
                IPV6_UNREACHABLE_3,
                IPV6_UNREACHABLE_4,
                IPV4_REACHABLE,
                IPV4_SECOND,
            ):
                assert ip not in msg
            assert "supersecret" not in msg
            assert "multi.example.test" in msg
            assert str(exc_info.value.request.url) == "https://multi.example.test/path?[redacted]"

    asyncio.run(run())
    assert len(attempted) == security.PINNED_MAX_CONNECT_ATTEMPTS == 4
    assert attempted == [
        IPV6_UNREACHABLE,
        IPV4_REACHABLE,
        IPV6_UNREACHABLE_2,
        IPV4_SECOND,
    ]


def test_ingestion_association_and_embeddings_fallback_from_ipv6_to_ipv4(
    tmp_path: Path, monkeypatch
) -> None:
    _init_temp_db(tmp_path, monkeypatch)
    monkeypatch.setattr(
        socket,
        "getaddrinfo",
        _dual_stack_getaddrinfo([IPV6_UNREACHABLE], [IPV4_REACHABLE]),
    )

    # 1. ingestion._request_pinned
    ingestion_attempts: list[str] = []

    def ingestion_handler(request: httpx.Request) -> httpx.Response:
        ingestion_attempts.append(request.url.host)
        if request.url.host == IPV6_UNREACHABLE:
            raise httpx.ConnectError("IPv6 unreachable", request=request)
        return httpx.Response(200, text="<rss></rss>", request=request)

    async def run_ingestion():
        async with httpx.AsyncClient(
            transport=httpx.MockTransport(ingestion_handler),
            follow_redirects=False,
            trust_env=False,
        ) as client:
            async with ingestion._request_pinned(
                client, "GET", "https://feeds.example.test/rss.xml"
            ) as response:
                body = await response.aread()
                assert body == b"<rss></rss>"

    asyncio.run(run_ingestion())
    assert ingestion_attempts == [IPV6_UNREACHABLE, IPV4_REACHABLE]

    # 2. association_sources.common.fetch_pinned_association_json
    assoc_attempts: list[str] = []

    def assoc_handler(request: httpx.Request) -> httpx.Response:
        assoc_attempts.append(request.url.host)
        if request.url.host == IPV6_UNREACHABLE:
            raise httpx.ConnectTimeout("IPv6 timed out", request=request)
        return httpx.Response(200, json={"items": ["ok"]}, request=request)

    real_async_client = httpx.AsyncClient
    monkeypatch.setattr(
        httpx,
        "AsyncClient",
        lambda *args, **kwargs: real_async_client(
            *args,
            transport=httpx.MockTransport(assoc_handler),
            **kwargs,
        ),
    )

    payload, _headers = asyncio.run(
        fetch_pinned_association_json(
            "https://assoc.example.test/v1/books",
            provider="test_provider",
            request_key="books",
            source_label="Test",
            timeout_seconds=5.0,
            max_bytes=1024,
        )
    )
    assert payload == {"items": ["ok"]}
    assert assoc_attempts == [IPV6_UNREACHABLE, IPV4_REACHABLE]

    # 3. embeddings._request_embedding_json
    embed_attempts: list[str] = []

    def embed_handler(request: httpx.Request) -> httpx.Response:
        embed_attempts.append(request.url.host)
        if request.url.host == IPV6_UNREACHABLE:
            raise httpx.ConnectError("IPv6 unreachable", request=request)
        return httpx.Response(200, json={"data": [{"embedding": [0.1, 0.2]}]}, request=request)

    monkeypatch.setattr(
        embeddings.httpx,
        "AsyncClient",
        lambda *args, **kwargs: real_async_client(
            *args,
            transport=httpx.MockTransport(embed_handler),
            **kwargs,
        ),
    )

    embed_payload = asyncio.run(
        embeddings._request_embedding_json(
            "POST",
            "https://embed.example.test",
            "/v1/embeddings",
            json_body={"input": ["hello"]},
            timeout_seconds=5.0,
        )
    )
    assert embed_payload == {"data": [{"embedding": [0.1, 0.2]}]}
    assert embed_attempts == [IPV6_UNREACHABLE, IPV4_REACHABLE]


def test_llm_reranker_fallback_from_ipv6_to_ipv4_per_hop_and_sanitizes_errors(
    monkeypatch,
) -> None:
    monkeypatch.setattr(
        socket,
        "getaddrinfo",
        _dual_stack_getaddrinfo([IPV6_UNREACHABLE], [IPV4_REACHABLE]),
    )

    seen_requests: list[tuple[str, str, str, str | None]] = []
    real_client = httpx.Client

    def handler(request: httpx.Request) -> httpx.Response:
        seen_requests.append(
            (
                request.url.host,
                request.url.path,
                request.headers.get("host", ""),
                request.extensions.get("sni_hostname"),
            )
        )
        if request.url.host == IPV6_UNREACHABLE:
            raise httpx.ConnectError(
                f"Connect failed for [{IPV6_UNREACHABLE}]",
                request=request,
            )
        if request.url.path == "/v1/chat/completions":
            return httpx.Response(
                307,
                headers={"location": "/v2/chat/completions"},
                request=request,
            )
        return httpx.Response(
            200,
            json={"ok": True},
            request=request,
        )

    monkeypatch.setattr(
        llm_reranker.httpx,
        "Client",
        lambda *args, **kwargs: real_client(
            *args,
            transport=httpx.MockTransport(handler),
            **kwargs,
        ),
    )

    result = llm_reranker.send_pinned_llm_json_request(
        method="POST",
        api_url="https://llm.example.test/v1/chat/completions",
        api_key="sk-secret-key-1234567890",
        json_body={"model": "gpt-4o-mini"},
        mode="cloud",
        endpoint="chat",
    )
    assert result == {"ok": True}
    assert seen_requests == [
        (IPV6_UNREACHABLE, "/v1/chat/completions", "llm.example.test", "llm.example.test"),
        (IPV4_REACHABLE, "/v1/chat/completions", "llm.example.test", "llm.example.test"),
        (IPV6_UNREACHABLE, "/v2/chat/completions", "llm.example.test", "llm.example.test"),
        (IPV4_REACHABLE, "/v2/chat/completions", "llm.example.test", "llm.example.test"),
    ]

    # All addresses fail -> sanitized RuntimeError with zero IP literals and no API key.
    def all_fail(request: httpx.Request) -> httpx.Response:
        raise httpx.ConnectError(
            f"Connection failed to {request.url.host} with sk-secret-key-1234567890",
            request=request,
        )

    monkeypatch.setattr(
        llm_reranker.httpx,
        "Client",
        lambda *args, **kwargs: real_client(
            *args,
            transport=httpx.MockTransport(all_fail),
            **kwargs,
        ),
    )
    with pytest.raises(RuntimeError) as exc_info:
        llm_reranker.send_pinned_llm_json_request(
            method="POST",
            api_url="https://llm.example.test/v1/chat/completions",
            api_key="sk-secret-key-1234567890",
            json_body={"model": "gpt-4o-mini"},
            mode="cloud",
            endpoint="chat",
        )
    msg = str(exc_info.value)
    assert IPV6_UNREACHABLE not in msg
    assert IPV4_REACHABLE not in msg
    assert "sk-secret-key-1234567890" not in msg
    assert "llm.example.test" in msg


def test_digest_smtp_send_fallback_from_ipv6_to_ipv4_for_starttls_and_ssl(
    monkeypatch,
) -> None:
    monkeypatch.setattr(
        socket,
        "getaddrinfo",
        _dual_stack_getaddrinfo([IPV6_UNREACHABLE], [IPV4_REACHABLE]),
    )

    # 1. STARTTLS mode
    smtp_attempts: list[tuple[str, int]] = []
    sent_messages: list[str] = []

    class FakeSMTP:
        def __init__(self, host, port, timeout=None):
            smtp_attempts.append((host, port))
            if host == IPV6_UNREACHABLE:
                raise OSError(f"Network is unreachable: {host}")
            self._host = host
            self.starttls_called = False

        def __enter__(self):
            return self

        def __exit__(self, *args):
            return False

        def ehlo(self):
            return (250, b"ok")

        def starttls(self, context=None):
            assert self._host == "smtp.example.test"
            self.starttls_called = True

        def send_message(self, message):
            sent_messages.append(message["Subject"])

    monkeypatch.setattr(smtplib, "SMTP", FakeSMTP)
    recipient = digest._smtp_send(
        {
            "smtp_host": "smtp.example.test",
            "smtp_port": 587,
            "smtp_security": "starttls",
            "smtp_username": "",
            "smtp_password": "",
            "email_from": "bookward@example.com",
            "email_to": "reader@example.com",
        },
        "Weekly Digest",
        "Hello",
    )
    assert recipient == "reader@example.com"
    assert smtp_attempts == [(IPV6_UNREACHABLE, 587), (IPV4_REACHABLE, 587)]
    assert sent_messages == ["Weekly Digest"]

    # 2. Implicit SSL mode preserves _PinnedSMTP_SSL and server_hostname verification
    ssl_attempts: list[tuple[str, int, str]] = []

    class FakePinnedSMTPSSL:
        def __init__(self, connect_host, port, *, server_hostname, timeout, context):
            ssl_attempts.append((connect_host, port, server_hostname))
            if connect_host == IPV6_UNREACHABLE:
                raise OSError(f"Network is unreachable: [{connect_host}]")

        def __enter__(self):
            return self

        def __exit__(self, *args):
            return False

        def ehlo(self):
            return (250, b"ok")

        def send_message(self, message):
            sent_messages.append(message["Subject"])

    monkeypatch.setattr(digest, "_PinnedSMTP_SSL", FakePinnedSMTPSSL)
    recipient = digest._smtp_send(
        {
            "smtp_host": "smtp.example.test",
            "smtp_port": 465,
            "smtp_security": "ssl",
            "smtp_username": "",
            "smtp_password": "",
            "email_from": "bookward@example.com",
            "email_to": "reader@example.com",
        },
        "Weekly Digest SSL",
        "Hello SSL",
    )
    assert recipient == "reader@example.com"
    assert ssl_attempts == [
        (IPV6_UNREACHABLE, 465, "smtp.example.test"),
        (IPV4_REACHABLE, 465, "smtp.example.test"),
    ]

    # 3. All SMTP addresses fail -> OSError is sanitized with logical hostname and zero IP literals.
    class AlwaysFailSMTP:
        def __init__(self, host, port, timeout=None):
            raise ConnectionRefusedError(f"Connection refused for {host}")

    monkeypatch.setattr(smtplib, "SMTP", AlwaysFailSMTP)
    with pytest.raises(OSError) as exc_info:
        digest._smtp_send(
            {
                "smtp_host": "smtp.example.test",
                "smtp_port": 587,
                "smtp_security": "starttls",
                "smtp_username": "",
                "smtp_password": "",
                "email_from": "bookward@example.com",
                "email_to": "reader@example.com",
            },
            "Fail",
            "Body",
        )
    assert IPV4_REACHABLE not in str(exc_info.value)
    assert IPV6_UNREACHABLE not in str(exc_info.value)
    assert "smtp.example.test" in str(exc_info.value)


def test_discord_librarr_and_oidc_inherit_multi_address_fallback(monkeypatch) -> None:
    monkeypatch.setattr(
        socket,
        "getaddrinfo",
        _dual_stack_getaddrinfo([IPV6_UNREACHABLE], [IPV4_REACHABLE]),
    )
    real_async_client = httpx.AsyncClient
    attempts: list[tuple[str, str]] = []

    def handler(request: httpx.Request) -> httpx.Response:
        attempts.append((request.headers.get("host", ""), request.url.host))
        if request.url.host == IPV6_UNREACHABLE:
            raise httpx.ConnectError("IPv6 unreachable", request=request)
        if request.url.path == "/api/search/stream":
            return httpx.Response(
                200,
                headers={"content-type": "text/event-stream"},
                content=b"data: {}\n\n",
                request=request,
            )
        return httpx.Response(
            200,
            headers={"content-type": "application/json"},
            json={"results": [{"title": "Dune"}], "issuer": "https://sso.example.test"},
            request=request,
        )

    monkeypatch.setattr(
        httpx,
        "AsyncClient",
        lambda *args, **kwargs: real_async_client(
            *args,
            transport=httpx.MockTransport(handler),
            **kwargs,
        ),
    )

    # 1. Discord webhook
    asyncio.run(
        digest._send_discord(
            {"discord_webhook_url": "https://discord.com/api/webhooks/123456/token-abc"},
            {"content": "hello"},
        )
    )

    # 2. Librarr search & open_search_stream
    librarr_cfg = {"librarr_url": "https://librarr.example.test", "librarr_api_key": "key"}
    search_result = asyncio.run(librarr.search(librarr_cfg, "Dune", "ebook"))
    assert len(search_result["results"]) == 1

    async def run_librarr_stream():
        client, resp = await librarr.open_search_stream(librarr_cfg, "Dune", "ebook")
        await resp.aclose()
        await client.aclose()

    asyncio.run(run_librarr_stream())

    # 3. OIDC client _request_json
    oidc_client = oidc.OidcClient()
    oidc_payload = asyncio.run(
        oidc_client._request_json(
            "GET",
            "https://sso.example.test/.well-known/openid-configuration",
            timeout_seconds=5.0,
            endpoint_kind="discovery",
        )
    )
    assert oidc_payload["issuer"] == "https://sso.example.test"

    assert attempts == [
        ("discord.com", IPV6_UNREACHABLE),
        ("discord.com", IPV4_REACHABLE),
        ("librarr.example.test", IPV6_UNREACHABLE),
        ("librarr.example.test", IPV4_REACHABLE),
        ("librarr.example.test", IPV6_UNREACHABLE),
        ("librarr.example.test", IPV4_REACHABLE),
        ("sso.example.test", IPV6_UNREACHABLE),
        ("sso.example.test", IPV4_REACHABLE),
    ]


def test_async_dns_offload_does_not_stall_event_loop_heartbeat(
    tmp_path: Path, monkeypatch
) -> None:
    _init_temp_db(tmp_path, monkeypatch)
    monkeypatch.setattr(
        socket,
        "getaddrinfo",
        _dual_stack_getaddrinfo([], [IPV4_REACHABLE], delay_seconds=0.15),
    )

    async def measure_with_heartbeat(coro):
        ticks = 0
        done = asyncio.Event()

        async def heartbeat():
            nonlocal ticks
            while not done.is_set():
                await asyncio.sleep(0.02)
                ticks += 1

        hb_task = asyncio.create_task(heartbeat())
        try:
            result = await coro
        finally:
            done.set()
            await hb_task
        return result, ticks

    # 1. ingestion._request_pinned
    async def run_request_pinned():
        async with httpx.AsyncClient(
            transport=httpx.MockTransport(
                lambda req: httpx.Response(200, text="ok", request=req)
            ),
            follow_redirects=False,
            trust_env=False,
        ) as client:
            async with ingestion._request_pinned(
                client, "GET", "https://slowdns.example.test/feed.xml"
            ) as resp:
                return await resp.aread()

    body, ticks_pinned = asyncio.run(measure_with_heartbeat(run_request_pinned()))
    assert body == b"ok"
    assert ticks_pinned >= 3, f"Event loop stalled during _request_pinned DNS: {ticks_pinned} ticks"

    # 2. association_sources.common.fetch_pinned_association_json
    real_async_client = httpx.AsyncClient
    monkeypatch.setattr(
        httpx,
        "AsyncClient",
        lambda *args, **kwargs: real_async_client(
            *args,
            transport=httpx.MockTransport(
                lambda req: httpx.Response(200, json={"ok": True}, request=req)
            ),
            **kwargs,
        ),
    )

    (payload, _headers), ticks_assoc = asyncio.run(
        measure_with_heartbeat(
            fetch_pinned_association_json(
                "https://slowdns.example.test/books.json",
                provider="slow_provider",
                request_key="books",
                source_label="Slow",
                timeout_seconds=5.0,
                max_bytes=1024,
            )
        )
    )
    assert payload == {"ok": True}
    assert ticks_assoc >= 3, f"Event loop stalled during association DNS: {ticks_assoc} ticks"

    # 3. ingestion._discover_best_html_feed
    rss_xml = (
        b'<?xml version="1.0"?><rss><channel><title>Book Reviews</title>'
        b"<item><title>Dune by Frank Herbert</title>"
        b"<link>https://slowdns.example.test/dune</link></item></channel></rss>"
    )

    async def fake_fetch_bytes(url, *, client=None):
        return rss_xml, "application/rss+xml", url, url

    monkeypatch.setattr(ingestion, "_call_fetch_bytes", fake_fetch_bytes)

    candidates = [
        {
            "url": "https://slowdns.example.test/feed.xml",
            "title": "Book Reviews",
            "is_comment": False,
            "has_book_hint": True,
            "order": 0,
        }
    ]
    discovered, ticks_discover = asyncio.run(
        measure_with_heartbeat(
            ingestion._discover_best_html_feed(
                b"<html></html>",
                "https://slowdns.example.test/",
                candidates=candidates,
            )
        )
    )
    assert discovered is not None
    assert ticks_discover >= 3, (
        f"Event loop stalled during _discover_best_html_feed DNS: {ticks_discover} ticks"
    )


def test_pinned_attempt_connect_timeout_and_with_connect_timeout_helpers() -> None:
    assert security.pinned_attempt_connect_timeout(None, remaining_attempts=2) is None
    assert security.pinned_attempt_connect_timeout(100.0, remaining_attempts=2, now=100.0) == 0.0
    assert security.pinned_attempt_connect_timeout(100.0, remaining_attempts=2, now=101.5) == 0.0

    # Equal share when multiple attempts remain; full remaining budget on final attempt.
    assert security.pinned_attempt_connect_timeout(
        110.0, remaining_attempts=4, now=100.0
    ) == pytest.approx(2.5)
    assert security.pinned_attempt_connect_timeout(
        110.0, remaining_attempts=2, now=105.0
    ) == pytest.approx(2.5)
    assert security.pinned_attempt_connect_timeout(
        110.0, remaining_attempts=1, now=107.5
    ) == pytest.approx(2.5)

    # Small budgets (such as 0.2s) divide evenly without an oversized fixed floor.
    assert security.pinned_attempt_connect_timeout(
        10.2, remaining_attempts=2, now=10.0
    ) == pytest.approx(0.1)
    assert security.pinned_attempt_connect_timeout(
        10.2, remaining_attempts=4, now=10.0
    ) == pytest.approx(0.05)

    # with_connect_timeout overrides only connect while keeping read/write/pool unchanged.
    assert security.with_connect_timeout(30.0, None) is None
    base_obj = httpx.Timeout(connect=10.0, read=45.0, write=25.0, pool=7.0)
    sliced_obj = security.with_connect_timeout(base_obj, 2.5)
    assert sliced_obj == httpx.Timeout(connect=2.5, read=45.0, write=25.0, pool=7.0)

    sliced_float = security.with_connect_timeout(12.0, 3.0)
    assert sliced_float == httpx.Timeout(connect=3.0, read=12.0, write=12.0, pool=12.0)

    sliced_none = security.with_connect_timeout(None, 3.0)
    assert sliced_none == httpx.Timeout(connect=3.0, read=None, write=None, pool=None)


def test_security_async_pinned_loops_slice_connect_timeout_for_ipv6_blackhole(
    monkeypatch,
) -> None:
    monkeypatch.setattr(
        socket,
        "getaddrinfo",
        _dual_stack_getaddrinfo([IPV6_UNREACHABLE], [IPV4_REACHABLE]),
    )

    clock = {"now": 1000.0}
    monkeypatch.setattr(security.time, "monotonic", lambda: clock["now"])

    seen: list[tuple[str, str, dict[str, float | None]]] = []

    def blackhole_ipv6_handler(request: httpx.Request) -> httpx.Response:
        timeout_ext = dict(request.extensions.get("timeout", {}))
        seen.append((request.url.path, request.url.host, timeout_ext))
        connect_timeout = timeout_ext["connect"]
        assert connect_timeout is not None and connect_timeout > 0
        if request.url.host == IPV6_UNREACHABLE:
            clock["now"] += connect_timeout
            raise httpx.ConnectTimeout(
                f"Timed out connecting to [{IPV6_UNREACHABLE}]",
                request=request,
            )
        if request.url.path == "/json":
            return httpx.Response(200, json={"ok": True}, request=request)
        return httpx.Response(
            200,
            headers={"content-type": "text/plain"},
            content=b"ok-body",
            request=request,
        )

    async def run_bounded_and_pinned_stream() -> None:
        # 1. send_pinned_bytes_async with explicit httpx.Timeout
        bytes_timeout = httpx.Timeout(connect=10.0, read=45.0, write=25.0, pool=7.0)
        start = clock["now"]
        async with httpx.AsyncClient(
            timeout=bytes_timeout,
            transport=httpx.MockTransport(blackhole_ipv6_handler),
            follow_redirects=False,
            trust_env=False,
        ) as client:
            _resp, body = await security.send_pinned_bytes_async(
                "GET",
                "https://blackhole.example.test/bytes",
                client=client,
                max_bytes=1024,
            )
        assert body == b"ok-body"
        assert clock["now"] - start == pytest.approx(5.0)

        # 2. send_pinned_json_async with small 0.2s timeout
        start = clock["now"]
        async with httpx.AsyncClient(
            timeout=0.2,
            transport=httpx.MockTransport(blackhole_ipv6_handler),
            follow_redirects=False,
            trust_env=False,
        ) as client:
            _resp, payload = await security.send_pinned_json_async(
                "GET",
                "https://blackhole.example.test/json",
                client=client,
                max_bytes=1024,
            )
        assert payload == {"ok": True}
        assert clock["now"] - start == pytest.approx(0.1)

        # 3. pinned_stream_async with explicit httpx.Timeout
        stream_timeout = httpx.Timeout(connect=8.0, read=60.0, write=20.0, pool=6.0)
        start = clock["now"]
        async with httpx.AsyncClient(
            timeout=stream_timeout,
            transport=httpx.MockTransport(blackhole_ipv6_handler),
            follow_redirects=False,
            trust_env=False,
        ) as client:
            async with security.pinned_stream_async(
                client,
                "GET",
                "https://blackhole.example.test/pinned-stream",
            ) as (resp, active_addr):
                assert active_addr == IPV4_REACHABLE
                assert await resp.aread() == b"ok-body"
        assert clock["now"] - start == pytest.approx(4.0)

    asyncio.run(run_bounded_and_pinned_stream())

    # 4. open_pinned_stream_async
    real_async_client = httpx.AsyncClient
    monkeypatch.setattr(
        security.httpx,
        "AsyncClient",
        lambda *args, **kwargs: real_async_client(
            *args,
            transport=httpx.MockTransport(blackhole_ipv6_handler),
            **kwargs,
        ),
    )

    async def run_open_stream() -> None:
        start = clock["now"]
        stream_client, resp = await security.open_pinned_stream_async(
            "GET",
            "https://blackhole.example.test/open-stream",
            timeout=6.0,
        )
        try:
            assert await resp.aread() == b"ok-body"
        finally:
            await resp.aclose()
            await stream_client.aclose()
        assert clock["now"] - start == pytest.approx(3.0)

    asyncio.run(run_open_stream())

    assert [entry[:2] for entry in seen] == [
        ("/bytes", IPV6_UNREACHABLE),
        ("/bytes", IPV4_REACHABLE),
        ("/json", IPV6_UNREACHABLE),
        ("/json", IPV4_REACHABLE),
        ("/pinned-stream", IPV6_UNREACHABLE),
        ("/pinned-stream", IPV4_REACHABLE),
        ("/open-stream", IPV6_UNREACHABLE),
        ("/open-stream", IPV4_REACHABLE),
    ]
    # Verify per-attempt connect slicing and preservation of read/write/pool timeouts.
    assert seen[0][2] == {"connect": 5.0, "read": 45.0, "write": 25.0, "pool": 7.0}
    assert seen[1][2] == {"connect": 5.0, "read": 45.0, "write": 25.0, "pool": 7.0}
    assert seen[2][2]["connect"] == pytest.approx(0.1)
    assert seen[2][2]["read"] == pytest.approx(0.2)
    assert seen[3][2]["connect"] == pytest.approx(0.1)
    assert seen[3][2]["read"] == pytest.approx(0.2)
    assert seen[4][2] == {"connect": 4.0, "read": 60.0, "write": 20.0, "pool": 6.0}
    assert seen[5][2] == {"connect": 4.0, "read": 60.0, "write": 20.0, "pool": 6.0}
    assert seen[6][2] == {"connect": 3.0, "read": 6.0, "write": 6.0, "pool": 6.0}
    assert seen[7][2] == {"connect": 3.0, "read": 6.0, "write": 6.0, "pool": 6.0}


def test_llm_reranker_slices_connect_timeout_for_ipv6_blackhole_and_preserves_read_timeout(
    monkeypatch,
) -> None:
    monkeypatch.setattr(
        socket,
        "getaddrinfo",
        _dual_stack_getaddrinfo([IPV6_UNREACHABLE], [IPV4_REACHABLE]),
    )

    clock = {"now": 2000.0}
    monkeypatch.setattr(llm_reranker.time, "monotonic", lambda: clock["now"])
    monkeypatch.setattr(security.time, "monotonic", lambda: clock["now"])

    seen_timeouts: list[tuple[str, dict[str, float | None]]] = []
    real_client = httpx.Client

    def handler(request: httpx.Request) -> httpx.Response:
        timeout_ext = dict(request.extensions.get("timeout", {}))
        seen_timeouts.append((request.url.host, timeout_ext))
        connect_timeout = timeout_ext["connect"]
        assert connect_timeout is not None and connect_timeout > 0
        if request.url.host == IPV6_UNREACHABLE:
            clock["now"] += connect_timeout
            raise httpx.ConnectTimeout(
                f"Timed out connecting to [{IPV6_UNREACHABLE}]",
                request=request,
            )
        return httpx.Response(200, json={"ok": True}, request=request)

    monkeypatch.setattr(
        llm_reranker.httpx,
        "Client",
        lambda *args, **kwargs: real_client(
            *args,
            transport=httpx.MockTransport(handler),
            **kwargs,
        ),
    )

    start = clock["now"]
    result = llm_reranker.send_pinned_llm_json_request(
        method="POST",
        api_url="https://llm.example.test/v1/chat/completions",
        api_key="sk-secret-key-1234567890",
        json_body={"model": "gpt-4o-mini"},
        timeout_seconds=12.0,
        mode="cloud",
        endpoint="chat",
    )
    assert result == {"ok": True}
    assert clock["now"] - start == pytest.approx(6.0)
    assert seen_timeouts == [
        (IPV6_UNREACHABLE, {"connect": 6.0, "read": 12.0, "write": 12.0, "pool": 12.0}),
        (IPV4_REACHABLE, {"connect": 6.0, "read": 6.0, "write": 6.0, "pool": 6.0}),
    ]


def test_llm_reranker_rejects_response_body_completed_after_deadline(monkeypatch) -> None:
    monkeypatch.setattr(
        socket,
        "getaddrinfo",
        _dual_stack_getaddrinfo([IPV6_UNREACHABLE], [IPV4_REACHABLE]),
    )

    clock = {"now": 4000.0}
    monkeypatch.setattr(llm_reranker.time, "monotonic", lambda: clock["now"])
    seen: list[tuple[str, dict[str, float | None]]] = []
    real_client = httpx.Client

    class LateBody(httpx.SyncByteStream):
        def __iter__(self):
            clock["now"] += 0.6
            yield b'{"ok": true}'

        def close(self) -> None:
            pass

    def handler(request: httpx.Request) -> httpx.Response:
        seen.append((request.url.host, dict(request.extensions.get("timeout", {}))))
        connect_timeout = request.extensions["timeout"]["connect"]
        assert connect_timeout is not None
        if request.url.host == IPV6_UNREACHABLE:
            clock["now"] += connect_timeout
            raise httpx.ConnectTimeout("simulated connect timeout", request=request)
        return httpx.Response(200, stream=LateBody(), request=request)

    monkeypatch.setattr(
        llm_reranker.httpx,
        "Client",
        lambda *args, **kwargs: real_client(
            *args,
            transport=httpx.MockTransport(handler),
            **kwargs,
        ),
    )

    with pytest.raises(RuntimeError, match="timed out"):
        llm_reranker.send_pinned_llm_json_request(
            method="POST",
            api_url="https://llm.example.test/v1/chat/completions",
            api_key="sk-secret-key-1234567890",
            json_body={"model": "gpt-4o-mini"},
            timeout_seconds=1.0,
            mode="cloud",
            endpoint="chat",
        )

    assert [host for host, _timeout in seen] == [IPV6_UNREACHABLE, IPV4_REACHABLE]
    assert seen[1][1]["read"] == pytest.approx(0.5)
    assert clock["now"] > 4001.0


def test_digest_smtp_slices_connect_timeout_and_restores_20s_socket_timeout(
    monkeypatch,
) -> None:
    monkeypatch.setattr(
        socket,
        "getaddrinfo",
        _dual_stack_getaddrinfo([IPV6_UNREACHABLE], [IPV4_REACHABLE]),
    )

    clock = {"now": 3000.0}
    monkeypatch.setattr(digest.time, "monotonic", lambda: clock["now"])
    monkeypatch.setattr(security.time, "monotonic", lambda: clock["now"])

    class FakeSocket:
        def __init__(self, initial_timeout: float) -> None:
            self.timeout = initial_timeout
            self.settimeout_calls: list[float] = []

        def settimeout(self, value: float) -> None:
            self.timeout = value
            self.settimeout_calls.append(value)

    # 1. STARTTLS mode
    starttls_attempts: list[tuple[str, float]] = []
    starttls_events: list[tuple[str, float, float]] = []

    class BlackholeSMTP:
        def __init__(self, host, port, timeout=None):
            assert timeout is not None
            starttls_attempts.append((host, timeout))
            if host == IPV6_UNREACHABLE:
                clock["now"] += timeout
                raise TimeoutError(f"timed out connecting to {host}")
            self._host = host
            self.timeout = timeout
            self.sock = FakeSocket(timeout)

        def __enter__(self):
            return self

        def __exit__(self, *args):
            return False

        def ehlo(self):
            starttls_events.append(("ehlo", self.timeout, self.sock.timeout))
            return (250, b"ok")

        def starttls(self, context=None):
            starttls_events.append(("starttls", self.timeout, self.sock.timeout))

        def login(self, username, password):
            starttls_events.append(("login", self.timeout, self.sock.timeout))

        def send_message(self, message):
            starttls_events.append(("send_message", self.timeout, self.sock.timeout))

    monkeypatch.setattr(smtplib, "SMTP", BlackholeSMTP)
    start = clock["now"]
    recipient = digest._smtp_send(
        {
            "smtp_host": "smtp.example.test",
            "smtp_port": 587,
            "smtp_security": "starttls",
            "smtp_username": "user",
            "smtp_password": "secret",
            "email_from": "bookward@example.com",
            "email_to": "reader@example.com",
        },
        "Weekly Digest",
        "Hello",
    )
    assert recipient == "reader@example.com"
    assert clock["now"] - start == pytest.approx(10.0)
    assert starttls_attempts == [
        (IPV6_UNREACHABLE, 10.0),
        (IPV4_REACHABLE, 10.0),
    ]
    assert starttls_events == [
        ("ehlo", 20.0, 20.0),
        ("starttls", 20.0, 20.0),
        ("ehlo", 20.0, 20.0),
        ("login", 20.0, 20.0),
        ("send_message", 20.0, 20.0),
    ]

    # 2. Implicit SSL mode (_PinnedSMTP_SSL)
    ssl_attempts: list[tuple[str, float, str]] = []
    ssl_events: list[tuple[str, float, float]] = []

    class BlackholePinnedSMTPSSL:
        def __init__(self, connect_host, port, *, server_hostname, timeout, context):
            ssl_attempts.append((connect_host, timeout, server_hostname))
            if connect_host == IPV6_UNREACHABLE:
                clock["now"] += timeout
                raise TimeoutError(f"timed out connecting to [{connect_host}]")
            self.timeout = timeout
            self.sock = FakeSocket(timeout)

        def __enter__(self):
            return self

        def __exit__(self, *args):
            return False

        def ehlo(self):
            ssl_events.append(("ehlo", self.timeout, self.sock.timeout))
            return (250, b"ok")

        def login(self, username, password):
            ssl_events.append(("login", self.timeout, self.sock.timeout))

        def send_message(self, message):
            ssl_events.append(("send_message", self.timeout, self.sock.timeout))

    monkeypatch.setattr(digest, "_PinnedSMTP_SSL", BlackholePinnedSMTPSSL)
    start = clock["now"]
    recipient = digest._smtp_send(
        {
            "smtp_host": "smtp.example.test",
            "smtp_port": 465,
            "smtp_security": "ssl",
            "smtp_username": "user",
            "smtp_password": "secret",
            "email_from": "bookward@example.com",
            "email_to": "reader@example.com",
        },
        "Weekly Digest SSL",
        "Hello SSL",
    )
    assert recipient == "reader@example.com"
    assert clock["now"] - start == pytest.approx(10.0)
    assert ssl_attempts == [
        (IPV6_UNREACHABLE, 10.0, "smtp.example.test"),
        (IPV4_REACHABLE, 10.0, "smtp.example.test"),
    ]
    assert ssl_events == [
        ("ehlo", 20.0, 20.0),
        ("login", 20.0, 20.0),
        ("send_message", 20.0, 20.0),
    ]


def test_all_blackholed_addresses_stay_within_connect_budget_and_sanitize(
    monkeypatch,
) -> None:
    monkeypatch.setattr(
        socket,
        "getaddrinfo",
        _dual_stack_getaddrinfo(
            [IPV6_UNREACHABLE, IPV6_UNREACHABLE_2],
            [IPV4_REACHABLE, IPV4_SECOND],
        ),
    )

    clock = {"now": 4000.0}
    monkeypatch.setattr(security.time, "monotonic", lambda: clock["now"])

    attempt_slices: list[tuple[str, float]] = []

    def always_timeout(request: httpx.Request) -> httpx.Response:
        connect_timeout = request.extensions["timeout"]["connect"]
        attempt_slices.append((request.url.host, connect_timeout))
        clock["now"] += connect_timeout
        raise httpx.ConnectTimeout(
            f"Timed out connecting to {request.url.host}",
            request=request,
        )

    async def run() -> None:
        start = clock["now"]
        async with httpx.AsyncClient(
            timeout=httpx.Timeout(connect=10.0, read=30.0, write=30.0, pool=10.0),
            transport=httpx.MockTransport(always_timeout),
            follow_redirects=False,
            trust_env=False,
        ) as client:
            with pytest.raises(httpx.ConnectTimeout) as exc_info:
                await security.send_pinned_bytes_async(
                    "GET",
                    "https://unreachable.example.test/feed",
                    client=client,
                    max_bytes=1024,
                )
        elapsed = clock["now"] - start
        assert elapsed == pytest.approx(10.0)
        msg = str(exc_info.value)
        for ip in (IPV6_UNREACHABLE, IPV4_REACHABLE, IPV6_UNREACHABLE_2, IPV4_SECOND):
            assert ip not in msg
        assert "unreachable.example.test" in msg

    asyncio.run(run())
    assert attempt_slices == [
        (IPV6_UNREACHABLE, pytest.approx(2.5)),
        (IPV4_REACHABLE, pytest.approx(2.5)),
        (IPV6_UNREACHABLE_2, pytest.approx(2.5)),
        (IPV4_SECOND, pytest.approx(2.5)),
    ]

