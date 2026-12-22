import asyncio
import json
from datetime import UTC, datetime

import httpx
import pytest
import respx

from afterword_engine import digest
from afterword_engine.config import settings
from afterword_engine.database import initialize, row, transaction


@pytest.mark.parametrize("zone", ["/etc/passwd", "../UTC", "America/../UTC"])
def test_invalid_timezone_is_rejected_and_legacy_value_is_safe(zone):
    assert digest.digest_config({"digest_timezone": zone})["timezone"] == "UTC"
    with pytest.raises(ValueError, match="timezone is not recognized"):
        digest.validate_digest_config({"timezone": zone})


def test_untrusted_catalog_text_cannot_trigger_discord_mentions():
    payload = digest._discord_payload(
        [{"title": "@everyone", "author": "<@123>", "score": 90}],
        {"app_url": "https://example.com"},
        "2026-W40",
    )
    assert payload["allowed_mentions"] == {"parse": []}
    assert "@everyone" in payload["content"]
    assert "ranking score 90" in payload["content"]
    assert "90%" not in payload["content"]


def test_legacy_discord_payloads_also_disable_mentions_on_delivery(monkeypatch):
    import socket

    monkeypatch.setattr(
        socket,
        "getaddrinfo",
        lambda *_a, **_kw: [(socket.AF_INET, socket.SOCK_STREAM, 6, "", ("162.159.135.42", 443))],
    )
    url = "https://discord.com/api/webhooks/test"
    with respx.mock as router:
        route = router.post("https://162.159.135.42/api/webhooks/test").mock(
            return_value=httpx.Response(204)
        )
        asyncio.run(digest._send_discord({"discord_webhook_url": url}, {"content": "@everyone"}))
        sent = route.calls[0].request
        assert sent.headers["host"] == "discord.com"
        assert sent.extensions["sni_hostname"] == "discord.com"
        assert json.loads(sent.content)["allowed_mentions"] == {"parse": []}


def test_removing_successful_channel_does_not_block_partial_delivery_retry(tmp_path, monkeypatch):
    monkeypatch.setattr(settings, "db", str(tmp_path / "digest.db"))
    initialize()
    calls = []

    async def discord(*args):
        calls.append("discord")

    async def email(*args):
        calls.append("email")
        if calls.count("email") == 1:
            raise RuntimeError("temporary failure")

    monkeypatch.setattr(digest, "_send_discord", discord)
    monkeypatch.setattr(digest, "_send_email", email)
    values = {"digest_channels": "discord,email", "digest_minimum_score": 0}
    assert asyncio.run(digest.send_digest(values))["status"] == "failed"
    values["digest_channels"] = "email"
    result = asyncio.run(digest.send_digest(values))
    assert result["status"] == "sent"
    assert calls == ["discord", "email", "email"]
    assert row("SELECT value FROM settings WHERE key='digest_last_period'")["value"] == result["period"]


def test_automatic_digest_retries_are_capped_but_manual_run_can_recover(tmp_path, monkeypatch):
    monkeypatch.setattr(settings, "db", str(tmp_path / "bounded-digest.db"))
    initialize()

    async def fail(*_args):
        raise RuntimeError("temporary provider outage")

    monkeypatch.setattr(digest, "_send_discord", fail)
    values = {
        "digest_enabled": "1",
        "digest_channels": "discord",
        "digest_minimum_score": 0,
    }
    for _ in range(digest.MAX_DELIVERY_ATTEMPTS):
        assert asyncio.run(digest.send_digest(values, automatic=True))["status"] == "failed"
    stopped = asyncio.run(digest.send_digest(values, automatic=True))
    assert stopped["reason"] == "retry_limit_reached"
    assert row("SELECT attempts FROM notification_deliveries")["attempts"] == digest.MAX_DELIVERY_ATTEMPTS

    async def succeed(*_args):
        return None

    monkeypatch.setattr(digest, "_send_discord", succeed)
    recovered = asyncio.run(digest.send_digest(values))
    assert recovered["status"] == "sent"
    assert row("SELECT attempts FROM notification_deliveries")["attempts"] == digest.MAX_DELIVERY_ATTEMPTS + 1


def test_capped_channel_does_not_block_another_eligible_digest_channel(tmp_path, monkeypatch):
    monkeypatch.setattr(settings, "db", str(tmp_path / "channel-retry.db"))
    initialize()
    now = datetime.now(UTC)
    key = digest.period_key(now, "UTC")
    with transaction() as con:
        con.execute(
            "INSERT INTO notification_deliveries(id,period_key,channel,status,attempts,updated_at) "
            "VALUES('capped-discord',?,'discord','failed',?,'2000-01-01 00:00:00')",
            (key, digest.MAX_DELIVERY_ATTEMPTS),
        )

    assert digest.digest_is_due(
        {
            "digest_enabled": "1",
            "digest_channels": "discord,email",
            "digest_timezone": "UTC",
            "digest_day": now.isoweekday(),
            "digest_time": "00:00",
        },
        at=now,
    )


def test_digest_channels_are_delivered_concurrently(tmp_path, monkeypatch):
    monkeypatch.setattr(settings, "db", str(tmp_path / "concurrent-digest.db"))
    initialize()
    started = set()
    both_started = asyncio.Event()

    async def wait_for_peer(channel):
        started.add(channel)
        if len(started) == 2:
            both_started.set()
        await asyncio.wait_for(both_started.wait(), timeout=1)

    monkeypatch.setattr(digest, "_send_discord", lambda *_args: wait_for_peer("discord"))
    monkeypatch.setattr(digest, "_send_email", lambda *_args: wait_for_peer("email"))

    result = asyncio.run(
        digest.send_digest(
            {"digest_enabled": "1", "digest_channels": "discord,email", "digest_minimum_score": 0}
        )
    )
    assert started == {"discord", "email"}
    assert result["status"] == "sent"
    assert {item["status"] for item in result["deliveries"]} == {"sent"}


def test_weekly_digest_lines_prefer_positive_or_source_reason_and_drop_legacy_jargon():
    books = [
        {
            "title": "Caveat First Legacy",
            "author": "Writer A",
            "score": 84.2,
            "genres": ["Sci-Fi"],
            "explanation": [
                'Reduced: similar to a 1–2★ book ("Bad Read")',
                "Raised using books you saved, imported, or positively rated (subject sci fi)",
                "From Literary Hub",
            ],
        },
        {
            "title": "Source Fallback Only",
            "author": "Writer B",
            "score": 78.0,
            "explanation": [
                "Ranking confidence reduced: catalog details are sparse",
                "Moved up for variety so one author does not crowd your top picks",
                "From Booker Longlist",
            ],
        },
        {
            "title": "Only Caveats",
            "author": "Writer C",
            "score": 72.5,
            "explanation": [
                "Lowered after appearing on several recent days without a decision",
                "Reduced: books from the 1970s tend to score lower in your reading history",
            ],
        },
    ]
    text = digest._lines(books, {"app_url": "https://bookward.example"}, "2026-W47")
    assert "%" not in text
    assert "held-out ratings" not in text
    assert "imported" not in text
    assert '1–2★ book ("Bad Read")' not in text
    assert "Moved up for variety" not in text
    assert "Lowered after appearing" not in text
    assert "Raised using books you shortlisted, added to Librarr, or rated highly (subject Sci-Fi)" in text
    assert "From Booker Longlist" in text
    assert "• Caveat First Legacy — Writer A (ranking score 84)" in text
    assert "• Only Caveats — Writer C (ranking score 72)" in text


from auth_helpers import authenticated_headers


def _auth_headers(_client=None):
    return authenticated_headers()


def test_saving_channels_while_schedule_off_validates_and_enables_test_delivery(tmp_path, monkeypatch):
    import socket
    from fastapi.testclient import TestClient
    from afterword_engine.main import app, handle_job

    monkeypatch.setattr(settings, "db", str(tmp_path / "save-off.db"))
    monkeypatch.setattr(
        socket,
        "getaddrinfo",
        lambda *args, **kwargs: [(socket.AF_INET, socket.SOCK_STREAM, 6, "", ("162.159.135.42", 443))],
    )
    initialize()

    with respx.mock(assert_all_called=False) as router:
        webhook_url = "https://discord.com/api/webhooks/999/webhook-id"
        discord_route = router.post("https://162.159.135.42/api/webhooks/999/webhook-id").mock(
            return_value=httpx.Response(204)
        )

        client = TestClient(app)
        headers = _auth_headers(client)

        # Saving an enabled channel with missing webhook fails even when enabled=False.
        missing = client.put(
            "/api/digest/settings",
            headers=headers,
            json={
                "enabled": False,
                "channels": ["discord"],
                "app_url": "https://books.example.com",
            },
        )
        assert missing.status_code == 400
        assert "Discord webhook URL is required" in missing.json()["detail"]

        # Saving valid Discord settings with enabled=False succeeds and encrypts webhook.
        saved = client.put(
            "/api/digest/settings",
            headers=headers,
            json={
                "enabled": False,
                "channels": ["discord"],
                "app_url": "https://books.example.com",
                "discord_webhook_url": webhook_url,
            },
        )
        assert saved.status_code == 200
        body = saved.json()["digest"]
        assert body["enabled"] is False
        assert body["channels"] == ["discord"]
        assert body["discord_webhook_set"] is True
        assert "webhook-id" not in json.dumps(saved.json())
        stored_secret = row("SELECT value,secret FROM settings WHERE key='digest_discord_webhook_url'")
        assert stored_secret["secret"] == 1
        assert "webhook-id" not in stored_secret["value"]

        # Test notification succeeds without HTTP 400 while schedule stays off.
        queued = client.post(
            "/api/digest/test",
            headers=headers,
            json={"channel": "discord"},
        )
        assert queued.status_code == 200
        job_result = asyncio.run(handle_job("digest:test:discord"))
        assert job_result["status"] == "sent"
        assert discord_route.call_count == 1

        # One-step schedule disable and channel disable work even if stored secrets cannot unseal.
        with transaction() as con:
            con.execute("UPDATE settings SET value='1' WHERE key='digest_enabled'")
            con.execute(
                "UPDATE settings SET value='',secret=1 WHERE key='digest_discord_webhook_url'"
            )
        disable_schedule = client.put(
            "/api/digest/settings",
            headers=headers,
            json={
                "enabled": False,
                "channels": ["discord"],
                "app_url": "https://books.example.com",
            },
        )
        assert disable_schedule.status_code == 200
        disable_channel = client.put(
            "/api/digest/settings",
            headers=headers,
            json={
                "enabled": False,
                "channels": [],
                "app_url": "https://books.example.com",
            },
        )
        assert disable_channel.status_code == 200


def test_kill_switch_rejects_changed_webhook_host_and_invalid_email(tmp_path, monkeypatch):
    import socket
    from fastapi.testclient import TestClient
    from afterword_engine.main import app

    monkeypatch.setattr(settings, "db", str(tmp_path / "kill-switch-guard.db"))
    monkeypatch.setattr(
        socket,
        "getaddrinfo",
        lambda *args, **kwargs: [(socket.AF_INET, socket.SOCK_STREAM, 6, "", ("162.159.135.42", 443))],
    )
    initialize()

    client = TestClient(app)
    headers = _auth_headers(client)
    valid_webhook = "https://discord.com/api/webhooks/123/valid-hook"

    active = client.put(
        "/api/digest/settings",
        headers=headers,
        json={
            "enabled": True,
            "channels": ["discord", "email"],
            "app_url": "https://books.example.com",
            "discord_webhook_url": valid_webhook,
            "email_to": "reader@example.com",
            "email_from": "bookward@example.com",
            "smtp_host": "smtp.example.com",
        },
    )
    assert active.status_code == 200

    # Kill-switch PUT (enabled=True -> False) with a non-Discord host MUST 400 and never persist.
    hijack = client.put(
        "/api/digest/settings",
        headers=headers,
        json={
            "enabled": False,
            "channels": ["discord", "email"],
            "discord_webhook_url": "https://attacker.example/x",
        },
    )
    assert hijack.status_code == 400
    assert "Discord webhook URL must point to Discord" in hijack.json()["detail"]

    insecure = client.put(
        "/api/digest/settings",
        headers=headers,
        json={
            "enabled": False,
            "channels": ["discord", "email"],
            "discord_webhook_url": "http://discord.com/api/webhooks/123/insecure",
        },
    )
    assert insecure.status_code == 400
    assert "HTTPS" in insecure.json()["detail"]

    bad_email = client.put(
        "/api/digest/settings",
        headers=headers,
        json={
            "enabled": False,
            "channels": ["discord", "email"],
            "email_to": "not-an-email",
        },
    )
    assert bad_email.status_code == 400
    assert "Valid email to is required" in bad_email.json()["detail"]

    # Stored settings remain untouched after all rejected kill-switch payloads.
    assert row("SELECT value FROM settings WHERE key='digest_enabled'")["value"] == "1"
    assert row("SELECT value FROM settings WHERE key='digest_email_to'")["value"] == "reader@example.com"


def test_disabling_schedule_and_unchecking_channels_skip_unchanged_host_checks(tmp_path, monkeypatch):
    import socket
    from fastapi.testclient import TestClient
    from afterword_engine.main import app

    monkeypatch.setattr(settings, "db", str(tmp_path / "disable-dns-outage.db"))
    monkeypatch.setattr(settings, "smtp_allowed_hosts", "mail.internal")
    dns_available = True

    def fake_getaddrinfo(host, *args, **kwargs):
        if host == "mail.internal":
            return [(socket.AF_INET, socket.SOCK_STREAM, 6, "", ("10.0.0.5", 587))]
        if not dns_available:
            raise socket.gaierror("temporary DNS outage")
        return [(socket.AF_INET, socket.SOCK_STREAM, 6, "", ("162.159.135.42", 443))]

    monkeypatch.setattr(socket, "getaddrinfo", fake_getaddrinfo)
    initialize()

    client = TestClient(app)
    headers = _auth_headers(client)
    valid_webhook = "https://discord.com/api/webhooks/123/valid-hook"
    email_fields = {
        "email_to": "reader@example.com",
        "email_from": "bookward@example.com",
        "smtp_host": "mail.internal",
    }

    active = client.put(
        "/api/digest/settings",
        headers=headers,
        json={
            "enabled": True,
            "channels": ["discord", "email"],
            "app_url": "https://books.example.com",
            "discord_webhook_url": valid_webhook,
            **email_fields,
        },
    )
    assert active.status_code == 200

    # Simulate allowlist removal breaking SMTP while Discord DNS is still healthy:
    # unchecking email while keeping Discord active succeeds and preserves smtp_host.
    monkeypatch.setattr(settings, "smtp_allowed_hosts", "")
    uncheck_email_while_active = client.put(
        "/api/digest/settings",
        headers=headers,
        json={
            "enabled": True,
            "channels": ["discord"],
            **email_fields,
        },
    )
    assert uncheck_email_while_active.status_code == 200
    assert uncheck_email_while_active.json()["digest"]["enabled"] is True
    assert uncheck_email_while_active.json()["digest"]["channels"] == ["discord"]
    assert uncheck_email_while_active.json()["digest"]["smtp_host"] == "mail.internal"

    # Re-enable both channels with allowlist restored, then simulate both a DNS outage
    # (breaking Discord) and allowlist removal (breaking SMTP).
    monkeypatch.setattr(settings, "smtp_allowed_hosts", "mail.internal")
    re_enabled = client.put(
        "/api/digest/settings",
        headers=headers,
        json={
            "enabled": True,
            "channels": ["discord", "email"],
            **email_fields,
        },
    )
    assert re_enabled.status_code == 200

    dns_available = False
    monkeypatch.setattr(settings, "smtp_allowed_hosts", "")

    # Active channel saves must still reject hosts failing live DNS/allowlist checks.
    active_discord = client.put(
        "/api/digest/settings",
        headers=headers,
        json={
            "enabled": True,
            "channels": ["discord"],
            **email_fields,
        },
    )
    assert active_discord.status_code == 400

    active_email = client.put(
        "/api/digest/settings",
        headers=headers,
        json={
            "enabled": True,
            "channels": ["email"],
            **email_fields,
        },
    )
    assert active_email.status_code == 400

    # Editing webhook URL or SMTP host while disabling schedule must still reject.
    edited_webhook = client.put(
        "/api/digest/settings",
        headers=headers,
        json={
            "enabled": False,
            "channels": ["discord", "email"],
            "discord_webhook_url": "https://discord.com/api/webhooks/999/other-hook",
            **email_fields,
        },
    )
    assert edited_webhook.status_code == 400

    edited_smtp = client.put(
        "/api/digest/settings",
        headers=headers,
        json={
            "enabled": False,
            "channels": ["discord", "email"],
            **email_fields,
            "smtp_host": "smtp.other.example",
        },
    )
    assert edited_smtp.status_code == 400

    # Kill-switch disable (enabled=True -> False) succeeds with unchanged credentials preserved.
    disable_schedule = client.put(
        "/api/digest/settings",
        headers=headers,
        json={
            "enabled": False,
            "channels": ["discord", "email"],
            **email_fields,
        },
    )
    assert disable_schedule.status_code == 200
    assert disable_schedule.json()["digest"]["enabled"] is False
    assert disable_schedule.json()["digest"]["discord_webhook_set"] is True
    assert disable_schedule.json()["digest"]["smtp_host"] == "mail.internal"

    # Unchecking Discord while keeping email fails while email's SMTP host is disallowed,
    # whereas unchecking both channels succeeds without deleting saved credentials.
    uncheck_discord_only = client.put(
        "/api/digest/settings",
        headers=headers,
        json={
            "enabled": False,
            "channels": ["email"],
            **email_fields,
        },
    )
    assert uncheck_discord_only.status_code == 400

    uncheck_all = client.put(
        "/api/digest/settings",
        headers=headers,
        json={
            "enabled": False,
            "channels": [],
            **email_fields,
        },
    )
    assert uncheck_all.status_code == 200
    assert uncheck_all.json()["digest"]["channels"] == []
    assert uncheck_all.json()["digest"]["discord_webhook_set"] is True
    assert uncheck_all.json()["digest"]["smtp_host"] == "mail.internal"

    # Editing an unchecked channel's host still validates and rejects failing hosts.
    edited_unchecked_smtp = client.put(
        "/api/digest/settings",
        headers=headers,
        json={
            "enabled": False,
            "channels": [],
            **email_fields,
            "smtp_host": "127.0.0.1",
        },
    )
    assert edited_unchecked_smtp.status_code == 400

    edited_unchecked_webhook = client.put(
        "/api/digest/settings",
        headers=headers,
        json={
            "enabled": False,
            "channels": [],
            "discord_webhook_url": "https://discord.com/api/webhooks/456/new-hook",
            **email_fields,
        },
    )
    assert edited_unchecked_webhook.status_code == 400

    # Test endpoints and delivery helpers still enforce live DNS and allowlist checks.
    test_discord = client.post("/api/digest/test", headers=headers, json={"channel": "discord"})
    assert test_discord.status_code == 400
    test_email = client.post("/api/digest/test", headers=headers, json={"channel": "email"})
    assert test_email.status_code == 400

    with pytest.raises(ValueError):
        asyncio.run(digest._send_discord({"discord_webhook_url": valid_webhook}, {"content": "hi"}))
    with pytest.raises(ValueError):
        asyncio.run(
            digest._send_email(
                {
                    "smtp_host": "mail.internal",
                    "smtp_port": 587,
                    "smtp_security": "starttls",
                    "email_to": "reader@example.com",
                    "email_from": "bookward@example.com",
                },
                "Subject",
                "Body",
            )
        )

    # Without previous config, validate_digest_config still validates every non-empty host.
    base = {
        "enabled": False,
        "channels": [],
        "day": 1,
        "time": "09:00",
        "timezone": "UTC",
        "minimum_score": 80,
        "maximum_books": 5,
        "only_new": True,
        "app_url": "https://books.example.com",
        "smtp_security": "starttls",
    }
    with pytest.raises(ValueError):
        digest.validate_digest_config({**base, "discord_webhook_url": valid_webhook})
    with pytest.raises(ValueError):
        digest.validate_digest_config({**base, "smtp_host": "mail.internal"})


def test_stored_non_discord_webhook_is_refused_at_delivery_time(tmp_path, monkeypatch):
    import socket

    monkeypatch.setattr(settings, "db", str(tmp_path / "stored-non-discord.db"))
    monkeypatch.setattr(
        socket,
        "getaddrinfo",
        lambda *args, **kwargs: [(socket.AF_INET, socket.SOCK_STREAM, 6, "", ("93.184.216.34", 443))],
    )
    initialize()

    attacker_url = "https://attacker.example/x"
    with respx.mock(assert_all_called=False) as router:
        attacker_route = router.post(attacker_url).mock(return_value=httpx.Response(204))

        with pytest.raises(ValueError, match="Discord webhook URL must point to Discord"):
            asyncio.run(digest._send_discord({"discord_webhook_url": attacker_url}, {"content": "hi"}))
        assert attacker_route.call_count == 0

        outcome = asyncio.run(
            digest.send_digest(
                {
                    "digest_enabled": "0",
                    "digest_channels": "discord",
                    "digest_minimum_score": "0",
                    "digest_discord_webhook_url": attacker_url,
                }
            )
        )
        assert outcome["status"] == "failed"
        assert "Discord webhook URL must point to Discord" in outcome["deliveries"][0]["error"]
        assert attacker_route.call_count == 0

        delivery_id = row("SELECT id FROM notification_deliveries LIMIT 1")["id"]
        retry = asyncio.run(
            digest.retry_delivery(
                delivery_id,
                {
                    "digest_enabled": "0",
                    "digest_channels": "discord",
                    "digest_minimum_score": "0",
                    "digest_discord_webhook_url": attacker_url,
                },
            )
        )
        assert retry["status"] == "failed"
        assert "Discord webhook URL must point to Discord" in retry["error"]
        assert attacker_route.call_count == 0


def test_public_url_upgrades_untouched_docker_default_and_preserves_custom_url(tmp_path, monkeypatch):
    from fastapi.testclient import TestClient
    from afterword_engine.main import DigestSettingsIn, app

    monkeypatch.setattr(settings, "db", str(tmp_path / "docker-url.db"))
    monkeypatch.setattr(settings, "public_url", "http://127.0.0.1:3000")
    initialize()

    assert row("SELECT value FROM settings WHERE key='digest_app_url'")["value"] == "http://127.0.0.1:3000"
    assert digest.digest_config({})["app_url"] == "http://127.0.0.1:3000"
    assert DigestSettingsIn().app_url is None

    # Operator configures AFTERWORD_PUBLIC_URL and restarts container: untouched 127.0.0.1:3000 upgrades.
    monkeypatch.setattr(settings, "public_url", "https://bookward.example.org")
    initialize()
    assert row("SELECT value FROM settings WHERE key='digest_app_url'")["value"] == "https://bookward.example.org"

    # Operator saves a custom URL in Settings: partial PUTs omitting app_url and restarts preserve it.
    client = TestClient(app)
    headers = _auth_headers(client)
    res = client.put(
        "/api/digest/settings",
        headers=headers,
        json={
            "enabled": False,
            "channels": [],
            "app_url": "https://custom-reader.example.net",
        },
    )
    assert res.status_code == 200
    assert res.json()["digest"]["app_url"] == "https://custom-reader.example.net"

    partial = client.put(
        "/api/digest/settings",
        headers=headers,
        json={
            "enabled": False,
            "channels": [],
            "minimum_score": 85,
        },
    )
    assert partial.status_code == 200
    assert partial.json()["digest"]["app_url"] == "https://custom-reader.example.net"
    assert row("SELECT value FROM settings WHERE key='digest_app_url'")["value"] == "https://custom-reader.example.net"
    assert row("SELECT value FROM settings WHERE key='digest_app_url_custom'")["value"] == "1"

    monkeypatch.setattr(settings, "public_url", "https://another-host.example.org")
    initialize()
    assert row("SELECT value FROM settings WHERE key='digest_app_url'")["value"] == "https://custom-reader.example.net"


def test_existing_install_with_custom_loopback_app_url_is_preserved_on_upgrade(tmp_path, monkeypatch):
    monkeypatch.setattr(settings, "db", str(tmp_path / "legacy-loopback.db"))
    monkeypatch.setattr(settings, "public_url", "http://localhost:5173")
    initialize()

    # Simulate an existing installation before digest_app_url_custom existed where the
    # operator saved a custom loopback port (http://localhost:3000).
    with transaction() as con:
        con.execute("UPDATE settings SET value='http://localhost:3000' WHERE key='digest_app_url'")
        con.execute("DELETE FROM settings WHERE key='digest_app_url_custom'")

    monkeypatch.setattr(settings, "public_url", "https://bookward.example.org")
    initialize()

    assert row("SELECT value FROM settings WHERE key='digest_app_url'")["value"] == "http://localhost:3000"
    assert row("SELECT value FROM settings WHERE key='digest_app_url_custom'")["value"] == "1"


@pytest.mark.parametrize(
    "blocked_host",
    [
        "127.0.0.1",
        "0.0.0.0",
        "::1",
        "[::1]",
        "::ffff:127.0.0.1",
        "10.0.0.5",
        "192.168.1.10",
        "169.254.169.254",
        "localhost",
        "mail.local",
        "host.docker.internal",
        "engine",
        "ollama",
        "127.0.0.1.nip.io",
        "unspecified.example",
    ],
)
def test_smtp_host_rejects_loopback_private_and_local_targets_unless_allowlisted(
    tmp_path, monkeypatch, blocked_host
):
    import socket
    from fastapi.testclient import TestClient
    from afterword_engine.main import app

    dns_map = {
        "host.docker.internal": "192.168.65.2",
        "engine": "172.18.0.3",
        "ollama": "172.18.0.4",
        "127.0.0.1.nip.io": "127.0.0.1",
        "unspecified.example": "0.0.0.0",
    }

    def fake_getaddrinfo(host, port, *_args, **_kwargs):
        normalized = str(host).lower().rstrip(".")
        if normalized in dns_map:
            return [(socket.AF_INET, socket.SOCK_STREAM, 6, "", (dns_map[normalized], port))]
        raise socket.gaierror(socket.EAI_NONAME, "Name or service not known")

    monkeypatch.setattr(socket, "getaddrinfo", fake_getaddrinfo)
    monkeypatch.setattr(settings, "db", str(tmp_path / "smtp-guard.db"))
    monkeypatch.setattr(settings, "smtp_allowed_hosts", "")
    initialize()

    with pytest.raises(ValueError, match="SMTP host"):
        digest.validate_smtp_host(blocked_host)

    client = TestClient(app)
    headers = _auth_headers(client)

    rejected = client.put(
        "/api/digest/settings",
        headers=headers,
        json={
            "enabled": False,
            "channels": ["email"],
            "email_to": "reader@example.com",
            "email_from": "bookward@example.com",
            "smtp_host": blocked_host,
        },
    )
    assert rejected.status_code == 400
    assert "SMTP host" in rejected.json()["detail"]

    with pytest.raises(ValueError, match="SMTP host"):
        digest._smtp_send(
            {
                "smtp_host": blocked_host,
                "smtp_port": 587,
                "smtp_security": "starttls",
                "smtp_username": "",
                "smtp_password": "",
                "email_from": "bookward@example.com",
                "email_to": "reader@example.com",
            },
            "Subject",
            "Body",
        )

    # Explicit operator allowlist permits local mail relays (e.g. self-hosted bridge).
    monkeypatch.setattr(settings, "smtp_allowed_hosts", blocked_host)
    assert digest.validate_smtp_host(blocked_host) == blocked_host
    allowed = client.put(
        "/api/digest/settings",
        headers=headers,
        json={
            "enabled": False,
            "channels": ["email"],
            "email_to": "reader@example.com",
            "email_from": "bookward@example.com",
            "smtp_host": blocked_host,
        },
    )
    assert allowed.status_code == 200


def test_empty_manual_run_keeps_weekly_schedule_armed_while_automatic_run_marks_period(
    tmp_path, monkeypatch
):
    monkeypatch.setattr(settings, "db", str(tmp_path / "empty-manual.db"))
    initialize()
    now = datetime.now(UTC)
    values = {
        "digest_enabled": "1",
        "digest_channels": "discord",
        "digest_timezone": "UTC",
        "digest_day": str(now.isoweekday()),
        "digest_time": "00:00",
        "digest_minimum_score": "99",
        "digest_only_new": "1",
    }

    manual = asyncio.run(digest.send_digest(values, automatic=False))
    assert manual["status"] == "skipped"
    assert manual["reason"] == "no_new_recommendations"
    assert row("SELECT value FROM settings WHERE key='digest_last_period'")["value"] == ""
    assert digest.digest_is_due(values, at=now) is True

    automatic = asyncio.run(digest.send_digest(values, automatic=True))
    assert automatic["status"] == "skipped"
    assert automatic["reason"] == "no_new_recommendations"
    expected_period = digest.period_key(now, "UTC")
    assert row("SELECT value FROM settings WHERE key='digest_last_period'")["value"] == expected_period
    values["digest_last_period"] = expected_period
    assert digest.digest_is_due(values, at=now) is False


def test_stateless_channel_test_writes_zero_delivery_rows_and_preserves_failed_weekly_delivery(
    tmp_path, monkeypatch
):
    import socket
    from fastapi.testclient import TestClient
    from afterword_engine.database import rows
    from afterword_engine.main import app, handle_job

    monkeypatch.setattr(settings, "db", str(tmp_path / "stateless-test.db"))
    monkeypatch.setattr(
        socket,
        "getaddrinfo",
        lambda *args, **kwargs: [(socket.AF_INET, socket.SOCK_STREAM, 6, "", ("162.159.135.42", 443))],
    )
    initialize()

    webhook_url = "https://discord.com/api/webhooks/555/stateless-hook"
    client = TestClient(app)
    headers = _auth_headers(client)

    saved = client.put(
        "/api/digest/settings",
        headers=headers,
        json={
            "enabled": True,
            "channels": ["discord"],
            "app_url": "https://books.example.com",
            "discord_webhook_url": webhook_url,
        },
    )
    assert saved.status_code == 200

    with transaction() as con:
        con.execute(
            "INSERT INTO notification_deliveries(id,period_key,channel,status,attempts,error,updated_at) "
            "VALUES('weekly-fail-1','2026-W47','discord','failed',1,'Webhook HTTP 500','2026-11-20 10:00:00')"
        )
        con.execute(
            "INSERT INTO notification_deliveries(id,period_key,channel,status,attempts,updated_at) "
            "VALUES('legacy-test-1','test-20261121010101','discord','sent',1,'2026-11-21 01:01:01')"
        )

    # Legacy test-* row is excluded from settings status and deliveries API.
    before_settings = client.get("/api/digest/settings", headers=headers).json()
    assert before_settings["last_delivery"]["id"] == "weekly-fail-1"
    assert before_settings["last_delivery"]["status"] == "failed"
    assert before_settings["channel_deliveries"]["discord"]["id"] == "weekly-fail-1"
    assert before_settings["channel_deliveries"]["email"] is None

    deliveries_list = client.get("/api/digest/deliveries", headers=headers).json()["deliveries"]
    assert [item["id"] for item in deliveries_list] == ["weekly-fail-1"]

    with respx.mock(assert_all_called=False) as router:
        router.post(str(httpx.URL(webhook_url).copy_with(host="162.159.135.42"))).mock(
            return_value=httpx.Response(204)
        )
        count_before = len(rows("SELECT id FROM notification_deliveries"))
        outcome = asyncio.run(handle_job("digest:test:discord"))
        assert outcome["status"] == "sent"
        assert outcome["deliveries"] == [{"channel": "discord", "status": "sent"}]
        count_after = len(rows("SELECT id FROM notification_deliveries"))
        assert count_after == count_before

    # Failed stateless channel tests also write zero rows and preserve armed schedule state.
    now_due = datetime.now(UTC)
    with transaction() as con:
        con.execute("UPDATE settings SET value='UTC' WHERE key='digest_timezone'")
        con.execute(
            "UPDATE settings SET value=? WHERE key='digest_day'",
            (str(now_due.isoweekday()),),
        )
        con.execute("UPDATE settings SET value='00:00' WHERE key='digest_time'")
    with respx.mock(assert_all_called=False) as router:
        router.post(str(httpx.URL(webhook_url).copy_with(host="162.159.135.42"))).mock(
            return_value=httpx.Response(502)
        )
        failed_test = asyncio.run(handle_job("digest:test:discord"))
        assert failed_test["status"] == "failed"
        assert failed_test["deliveries"][0]["channel"] == "discord"
        assert failed_test["deliveries"][0]["status"] == "failed"
        assert len(rows("SELECT id FROM notification_deliveries")) == count_before
    assert row("SELECT value FROM settings WHERE key='digest_last_period'")["value"] == ""
    from afterword_engine.database import private_settings
    assert digest.digest_is_due(private_settings(), at=now_due) is True

    # Failed weekly row remains visible and unmasked after stateless channel tests.
    after_settings = client.get("/api/digest/settings", headers=headers).json()
    assert after_settings["last_delivery"]["id"] == "weekly-fail-1"
    assert after_settings["channel_deliveries"]["discord"]["id"] == "weekly-fail-1"
    assert after_settings["channel_deliveries"]["discord"]["status"] == "failed"


def test_prune_operational_history_does_not_shield_legacy_test_rows(tmp_path, monkeypatch):
    from afterword_engine.database import connect, rows
    from afterword_engine.maintenance import DELIVERIES_KEEP_PER_CHANNEL, prune_operational_tables

    monkeypatch.setattr(settings, "db", str(tmp_path / "prune-test-rows.db"))
    initialize()

    with transaction() as con:
        con.execute(
            "INSERT INTO notification_deliveries(id,period_key,channel,status,attempts,created_at,updated_at) "
            "VALUES('weekly-keep','2025-W02','discord','sent',1,'2025-01-10 00:00:00','2025-01-10 00:00:00')"
        )
        for idx in range(DELIVERIES_KEEP_PER_CHANNEL + 2):
            con.execute(
                "INSERT INTO notification_deliveries(id,period_key,channel,status,attempts,created_at,updated_at) "
                "VALUES(?,?, 'discord','sent',1,'2025-02-01 00:00:00','2025-02-01 00:00:00')",
                (f"legacy-test-{idx}", f"test-202502010000{idx:02d}"),
            )

    with connect() as con:
        prune_operational_tables(con, now=datetime(2026, 11, 28, tzinfo=UTC))
        con.commit()

    remaining = rows("SELECT id, period_key FROM notification_deliveries")
    assert [item["id"] for item in remaining] == ["weekly-keep"]


def test_partial_weekly_delivery_exposes_both_channel_deliveries_and_retries_failed_channel(
    tmp_path, monkeypatch
):
    from fastapi.testclient import TestClient
    from afterword_engine.main import app, handle_job

    monkeypatch.setattr(settings, "db", str(tmp_path / "partial-channels.db"))
    monkeypatch.setattr(settings, "smtp_allowed_hosts", "smtp.example.com")
    initialize()

    calls: list[str] = []
    fail_email = True

    async def fake_discord(*_args):
        calls.append("discord")

    async def fake_email(*_args):
        calls.append("email")
        if fail_email:
            raise RuntimeError("SMTP auth rejected")

    monkeypatch.setattr(digest, "_send_discord", fake_discord)
    monkeypatch.setattr(digest, "_send_email", fake_email)

    client = TestClient(app)
    headers = _auth_headers(client)
    with transaction() as con:
        con.execute("UPDATE settings SET value='discord,email' WHERE key='digest_channels'")
        con.execute("UPDATE settings SET value='0' WHERE key='digest_minimum_score'")

    partial = asyncio.run(handle_job("digest:manual"))
    assert partial["status"] == "failed"
    assert calls == ["discord", "email"]

    status_body = client.get("/api/digest/settings", headers=headers).json()
    assert status_body["channel_deliveries"]["discord"]["status"] == "sent"
    assert status_body["channel_deliveries"]["email"]["status"] == "failed"
    assert "SMTP auth rejected" in status_body["channel_deliveries"]["email"]["error"]
    failed_email_id = status_body["channel_deliveries"]["email"]["id"]

    fail_email = False
    retry_queued = client.post(
        f"/api/digest/deliveries/{failed_email_id}/retry",
        headers=headers,
    )
    assert retry_queued.status_code == 200
    retried = asyncio.run(handle_job(f"notification_retry:{failed_email_id}"))
    assert retried["status"] == "sent"
    assert calls == ["discord", "email", "email"]

    recovered_body = client.get("/api/digest/settings", headers=headers).json()
    assert recovered_body["channel_deliveries"]["discord"]["status"] == "sent"
    assert recovered_body["channel_deliveries"]["email"]["status"] == "sent"


def test_off_schedule_saved_credentials_validate_and_allow_test_without_enabling_channel(
    tmp_path, monkeypatch
):
    import socket
    from fastapi.testclient import TestClient
    from afterword_engine.main import app, handle_job

    monkeypatch.setattr(settings, "db", str(tmp_path / "off-schedule-creds.db"))
    monkeypatch.setattr(
        socket,
        "getaddrinfo",
        lambda *args, **kwargs: [(socket.AF_INET, socket.SOCK_STREAM, 6, "", ("162.159.135.42", 443))],
    )
    initialize()

    client = TestClient(app)
    headers = _auth_headers(client)
    webhook_url = "https://discord.com/api/webhooks/777/off-schedule-secret"

    # Unconfigured channel test returns HTTP 400.
    unconfigured = client.post("/api/digest/test", headers=headers, json={"channel": "discord"})
    assert unconfigured.status_code == 400
    assert "Discord webhook URL is required" in unconfigured.json()["detail"]

    # Save Discord webhook while channels=[] (off schedule).
    saved_discord = client.put(
        "/api/digest/settings",
        headers=headers,
        json={
            "enabled": False,
            "channels": [],
            "app_url": "https://books.example.com",
            "discord_webhook_url": webhook_url,
        },
    )
    assert saved_discord.status_code == 200
    assert saved_discord.json()["digest"]["channels"] == []
    assert saved_discord.json()["digest"]["discord_webhook_set"] is True
    assert "off-schedule-secret" not in json.dumps(saved_discord.json())

    with respx.mock(assert_all_called=False) as router:
        route = router.post(str(httpx.URL(webhook_url).copy_with(host="162.159.135.42"))).mock(
            return_value=httpx.Response(204)
        )
        test_discord = client.post("/api/digest/test", headers=headers, json={"channel": "discord"})
        assert test_discord.status_code == 200
        result = asyncio.run(handle_job("digest:test:discord"))
        assert result["status"] == "sent"
        assert route.call_count == 1

    # Save SMTP settings while channels=[] (off schedule) and test email statelessly.
    sent_emails: list[tuple[str, str]] = []
    monkeypatch.setattr(
        digest,
        "_smtp_send",
        lambda cfg, subject, body, _html=None: sent_emails.append((cfg["email_to"], subject)),
    )
    saved_email = client.put(
        "/api/digest/settings",
        headers=headers,
        json={
            "enabled": False,
            "channels": [],
            "email_to": "reader@example.com",
            "email_from": "bookward@example.com",
            "smtp_host": "smtp.example.com",
            "smtp_port": 587,
            "smtp_security": "starttls",
            "smtp_username": "smtp-user",
            "smtp_password": "super-secret-smtp-password",
        },
    )
    assert saved_email.status_code == 200
    digest_payload = saved_email.json()["digest"]
    assert digest_payload["channels"] == []
    assert digest_payload["smtp_username_set"] is True
    assert digest_payload["smtp_password_set"] is True
    assert "super-secret-smtp-password" not in json.dumps(saved_email.json())

    test_email = client.post("/api/digest/test", headers=headers, json={"channel": "email"})
    assert test_email.status_code == 200
    email_result = asyncio.run(handle_job("digest:test:email"))
    assert email_result["status"] == "sent"
    assert len(sent_emails) == 1
    assert sent_emails[0][0] == "reader@example.com"


def test_digest_preview_v1_and_internal_endpoints_are_non_mutating_and_safe(
    tmp_path, monkeypatch
):
    import socket
    from fastapi.testclient import TestClient
    from afterword_engine.database import private_settings, rows
    from afterword_engine.learning import create_recommendation_run
    from afterword_engine.main import app

    monkeypatch.setattr(settings, "db", str(tmp_path / "preview-v1.db"))
    monkeypatch.setattr(
        socket,
        "getaddrinfo",
        lambda *args, **kwargs: [(socket.AF_INET, socket.SOCK_STREAM, 6, "", ("162.159.135.42", 443))],
    )
    initialize()

    client = TestClient(app)
    headers = _auth_headers(client)
    due_now = datetime(2026, 11, 30, 12, 0, tzinfo=UTC)

    client.put(
        "/api/digest/settings",
        headers=headers,
        json={
            "enabled": True,
            "channels": ["discord"],
            "day": due_now.isoweekday(),
            "time": "09:00",
            "timezone": "UTC",
            "minimum_score": 0,
            "maximum_books": 3,
            "discord_webhook_url": "https://discord.com/api/webhooks/888/preview-secret-hook",
            "smtp_password": "preview-secret-smtp-pass",
        },
    )

    token_res = client.post(
        "/api/settings/api-tokens",
        headers=headers,
        json={"name": "Digest Preview Reader"},
    )
    assert token_res.status_code == 200
    bearer = {"Authorization": f"Bearer {token_res.json()['token']}"}

    v1_root = client.get("/api/v1", headers=bearer).json()
    assert v1_root["endpoints"]["digest_preview"] == "GET /api/v1/digest/preview"

    unauth_v1 = client.get("/api/v1/digest/preview")
    assert unauth_v1.status_code == 401

    preview_items: list[dict] = []
    for path, req_headers in (
        ("/api/digest/preview", headers),
        ("/api/v1/digest/preview", bearer),
    ):
        res = client.get(path, headers=req_headers)
        assert res.status_code == 200
        payload = res.json()
        assert payload["count"] >= 1
        assert payload["count"] == len(payload["items"])
        assert payload["maximum_books"] == 3
        assert payload["minimum_score"] == 0
        assert payload["channels"] == ["discord"]
        serialized = json.dumps(payload)
        assert "preview-secret-hook" not in serialized
        assert "preview-secret-smtp-pass" not in serialized
        preview_items = payload["items"]

    assert row("SELECT value FROM settings WHERE key='digest_last_period'")["value"] == ""
    assert digest.digest_is_due(private_settings(), at=due_now) is True
    assert rows("SELECT * FROM digest_items") == []
    assert rows("SELECT * FROM notification_deliveries") == []
    assert rows("SELECT * FROM recommendation_runs") == []
    assert rows("SELECT * FROM recommendation_impressions") == []

    # Seed pre-existing delivery state and recommendation impressions, then verify
    # repeated preview calls leave every delivery and impression record untouched.
    seeded_candidate_id = int(preview_items[0]["id"])
    with transaction() as con:
        con.execute(
            "INSERT INTO notification_deliveries("
            "id,period_key,channel,status,recipient,payload,candidate_ids,attempts,error,created_at,updated_at"
            ") VALUES(?,?,?,?,?,?,?,?,?,?,?)",
            (
                "prior-failed-discord",
                "2026-W48",
                "discord",
                "failed",
                "discord webhook",
                "{}",
                json.dumps([seeded_candidate_id]),
                1,
                "webhook timeout",
                "2026-11-23 09:00:00",
                "2026-11-23 09:00:05",
            ),
        )
        con.execute(
            "INSERT INTO digest_items(candidate_id,first_period) VALUES(?,?)",
            (seeded_candidate_id, "2026-W47"),
        )
    create_recommendation_run(
        [{"id": seeded_candidate_id, "score": 88.5, "propensity": 1.0}],
        session_id="preview-check-session",
    )

    deliveries_before = rows("SELECT * FROM notification_deliveries ORDER BY id")
    digest_items_before = rows("SELECT * FROM digest_items ORDER BY candidate_id, first_period")
    safe_digest_before = digest.safe_digest_settings(private_settings())
    runs_before = rows("SELECT * FROM recommendation_runs ORDER BY id")
    impressions_before = rows("SELECT * FROM recommendation_impressions ORDER BY id")
    assert len(deliveries_before) == 1
    assert len(impressions_before) == 1

    for path, req_headers in (
        ("/api/digest/preview", headers),
        ("/api/v1/digest/preview", bearer),
    ):
        res = client.get(path, headers=req_headers)
        assert res.status_code == 200

    assert row("SELECT value FROM settings WHERE key='digest_last_period'")["value"] == ""
    assert digest.digest_is_due(private_settings(), at=due_now) is True
    assert rows("SELECT * FROM notification_deliveries ORDER BY id") == deliveries_before
    assert rows("SELECT * FROM digest_items ORDER BY candidate_id, first_period") == digest_items_before
    assert digest.safe_digest_settings(private_settings()) == safe_digest_before
    assert rows("SELECT * FROM recommendation_runs ORDER BY id") == runs_before
    assert rows("SELECT * FROM recommendation_impressions ORDER BY id") == impressions_before


def test_smtp_send_pins_non_allowlisted_socket_and_verifies_tls_against_hostname(monkeypatch):
    import smtplib
    import socket
    import ssl

    public_ip = "93.184.216.34"
    lookup_count = 0

    def flip_after_first_lookup(host, port, *_args, **_kwargs):
        nonlocal lookup_count
        lookup_count += 1
        assert host == "smtp.example.com"
        if lookup_count == 1:
            return [(socket.AF_INET, socket.SOCK_STREAM, 6, "", (public_ip, port))]
        return [(socket.AF_INET, socket.SOCK_STREAM, 6, "", ("127.0.0.1", port))]

    monkeypatch.setattr(socket, "getaddrinfo", flip_after_first_lookup)
    monkeypatch.setattr(settings, "smtp_allowed_hosts", "")

    tcp_targets: list[tuple[str, int]] = []
    tls_server_hostnames: list[str] = []

    class DummySocket:
        def close(self):
            return None

    class DummyTLSContext:
        def wrap_socket(self, sock, *, server_hostname=None):
            tls_server_hostnames.append(server_hostname)
            return sock

    monkeypatch.setattr(ssl, "create_default_context", lambda: DummyTLSContext())
    monkeypatch.setattr(
        smtplib.SMTP,
        "_get_socket",
        lambda self, host, port, timeout: (tcp_targets.append((host, port)), DummySocket())[1],
    )
    monkeypatch.setattr(
        smtplib.SMTP,
        "connect",
        lambda self, host="localhost", port=0, source_address=None: (
            setattr(self, "sock", self._get_socket(host, port, self.timeout)),
            (220, b"ready"),
        )[1],
    )
    monkeypatch.setattr(smtplib.SMTP, "ehlo", lambda self, name="": (250, b"STARTTLS"))
    monkeypatch.setattr(
        smtplib.SMTP,
        "has_extn",
        lambda self, opt: opt.lower() == "starttls",
    )
    monkeypatch.setattr(
        smtplib.SMTP,
        "docmd",
        lambda self, cmd, args="": (221, b"bye") if cmd.upper() == "QUIT" else (220, b"ready"),
    )
    monkeypatch.setattr(smtplib.SMTP, "send_message", lambda self, message: {})
    monkeypatch.setattr(smtplib.SMTP, "quit", lambda self: (221, b"bye"))

    # 1. STARTTLS pins TCP to public_ip in a single DNS lookup and verifies TLS against smtp.example.com.
    digest._smtp_send(
        {
            "smtp_host": "smtp.example.com",
            "smtp_port": 587,
            "smtp_security": "starttls",
            "smtp_username": "",
            "smtp_password": "",
            "email_from": "bookward@example.com",
            "email_to": "reader@example.com",
        },
        "Subject",
        "Body",
    )
    assert lookup_count == 1
    assert tcp_targets == [(public_ip, 587)]
    assert tls_server_hostnames == ["smtp.example.com"]

    # 2. Implicit SSL (465) also pins TCP to public_ip and verifies TLS against smtp.example.com.
    lookup_count = 0
    tcp_targets.clear()
    tls_server_hostnames.clear()
    digest._smtp_send(
        {
            "smtp_host": "smtp.example.com",
            "smtp_port": 465,
            "smtp_security": "ssl",
            "smtp_username": "",
            "smtp_password": "",
            "email_from": "bookward@example.com",
            "email_to": "reader@example.com",
        },
        "Subject",
        "Body",
    )
    assert lookup_count == 1
    assert tcp_targets == [(public_ip, 465)]
    assert tls_server_hostnames == ["smtp.example.com"]

    # 3. Allowlisted SMTP relays skip resolve_public_target_address and connect directly by hostname.
    lookup_count = 0
    tcp_targets.clear()
    tls_server_hostnames.clear()
    monkeypatch.setattr(settings, "smtp_allowed_hosts", "mailpit")
    digest._smtp_send(
        {
            "smtp_host": "mailpit",
            "smtp_port": 1025,
            "smtp_security": "starttls",
            "smtp_username": "",
            "smtp_password": "",
            "email_from": "bookward@example.com",
            "email_to": "reader@example.com",
        },
        "Subject",
        "Body",
    )
    assert lookup_count == 0
    assert tcp_targets == [("mailpit", 1025)]
    assert tls_server_hostnames == ["mailpit"]


@respx.mock
def test_send_discord_offloads_dns_and_pins_transport_with_error_sanitization(monkeypatch):
    import socket
    import threading
    import uuid

    public_ip = "162.159.135.42"
    dns_threads: list[int] = []

    def offloop_getaddrinfo(host, port, *_args, **_kwargs):
        dns_threads.append(threading.get_ident())
        return [(socket.AF_INET, socket.SOCK_STREAM, 6, "", (public_ip, port))]

    monkeypatch.setattr(socket, "getaddrinfo", offloop_getaddrinfo)
    observed_clients: list[dict] = []
    real_client = httpx.AsyncClient

    def spy_client(*args, **kwargs):
        observed_clients.append(dict(kwargs))
        return real_client(*args, **kwargs)

    monkeypatch.setattr(httpx, "AsyncClient", spy_client)

    hook_token = f"hook-{uuid.uuid4().hex}"
    webhook_url = f"https://discord.com/api/webhooks/4242/{hook_token}"
    pinned_route = respx.post(f"https://{public_ip}/api/webhooks/4242/{hook_token}").mock(
        return_value=httpx.Response(204)
    )

    async def run_check():
        loop_thread = threading.get_ident()
        await digest._send_discord({"discord_webhook_url": webhook_url}, {"content": "hello"})
        return loop_thread

    loop_tid = asyncio.run(run_check())
    assert len(dns_threads) == 1
    assert dns_threads[0] != loop_tid
    assert pinned_route.call_count == 1
    sent = pinned_route.calls[0].request
    assert sent.url.host == public_ip
    assert sent.headers["host"] == "discord.com"
    assert sent.extensions["sni_hostname"] == "discord.com"
    assert observed_clients[0]["follow_redirects"] is False
    assert observed_clients[0]["trust_env"] is False

    respx.routes.clear()
    respx.post(f"https://{public_ip}/api/webhooks/4242/{hook_token}").mock(
        side_effect=httpx.ConnectTimeout(f"Timed out connecting to {public_ip}:443 for {webhook_url}")
    )
    with pytest.raises(RuntimeError, match="Discord webhook request failed") as err_info:
        asyncio.run(digest._send_discord({"discord_webhook_url": webhook_url}, {"content": "hello"}))
    assert "Timed out connecting" in str(err_info.value)
    assert public_ip not in str(err_info.value)
    assert hook_token not in str(err_info.value)
    assert public_ip not in str(err_info.value.__cause__)
    assert hook_token not in str(err_info.value.__cause__)


@respx.mock
def test_generic_webhook_ssrf_allowlist_and_secret_persistence(tmp_path, monkeypatch):
    import socket
    from fastapi.testclient import TestClient
    from afterword_engine import database, main

    db_path = tmp_path / "webhook.db"
    monkeypatch.setattr(settings, "db", str(db_path))
    monkeypatch.setattr(settings, "webhook_allowed_hosts", "")
    database.initialize(seed_demo=False)

    public_ip = "93.184.216.34"

    def fake_getaddrinfo(host, port, *_args, **_kwargs):
        if host == "hooks.example.com":
            return [(socket.AF_INET, socket.SOCK_STREAM, 6, "", (public_ip, port))]
        if host == "ntfy.internal":
            return [(socket.AF_INET, socket.SOCK_STREAM, 6, "", ("10.0.0.42", port))]
        raise socket.gaierror(f"unknown host {host}")

    monkeypatch.setattr(socket, "getaddrinfo", fake_getaddrinfo)

    with TestClient(main.app) as client:
        headers = _auth_headers(client)
        # 1. Reject loopback, private IP, and non-HTTPS public URLs when not allowlisted.
        for bad_url in (
            "http://127.0.0.1:8080/topic",
            "http://10.0.0.42/topic",
            "https://10.0.0.42/topic",
            "http://hooks.example.com/bookward",
            "https://ntfy.internal/bookward",
        ):
            res = client.put(
                "/api/digest/settings",
                headers=headers,
                json={
                    "enabled": False,
                    "channels": ["webhook"],
                    "webhook_url": bad_url,
                    "webhook_auth_header": "Bearer token",
                },
            )
            assert res.status_code == 400, (bad_url, res.status_code, res.text)

        # 2. Reject unsigned and unauthenticated HTTPS webhooks on save (enabled or off-schedule).
        for channels in (["webhook"], []):
            res = client.put(
                "/api/digest/settings",
                headers=headers,
                json={
                    "enabled": False,
                    "channels": channels,
                    "webhook_url": "https://hooks.example.com/bookward",
                },
            )
            assert res.status_code == 400, (channels, res.status_code, res.text)
            assert "authorization header or signing secret" in res.text.lower()

        # 3. Save a valid public HTTPS webhook with auth header and signing secret.
        secret_url = "https://hooks.example.com/secret-topic-xyz?token=abc"
        auth_value = "Bearer super-secret-token"
        signing_secret = "hmac-signing-secret-123"
        res = client.put(
            "/api/digest/settings",
            headers=headers,
            json={
                "enabled": False,
                "channels": ["webhook"],
                "webhook_url": secret_url,
                "webhook_format": "json",
                "webhook_auth_header": auth_value,
                "webhook_secret": signing_secret,
            },
        )
        assert res.status_code == 200, res.text
        body = res.json()["digest"]
        assert body["channels"] == ["webhook"]
        assert body["webhook_url_set"] is True
        assert body["webhook_auth_header_set"] is True
        assert body["webhook_secret_set"] is True
        assert body["webhook_format"] == "json"
        # Decrypted secrets must never be returned to the frontend.
        serialized = json.dumps(body)
        assert secret_url not in serialized
        assert auth_value not in serialized
        assert signing_secret not in serialized

        # Values stored in SQLite must be Fernet-encrypted (not plaintext).
        with database.connect() as con:
            for key, raw in (
                ("digest_webhook_url", secret_url),
                ("digest_webhook_auth_header", auth_value),
                ("digest_webhook_secret", signing_secret),
            ):
                row_data = con.execute(
                    "SELECT value, secret FROM settings WHERE key=?", (key,)
                ).fetchone()
                assert row_data is not None
                assert row_data["secret"] == 1
                assert row_data["value"] != raw
                assert raw not in row_data["value"]

        # 4. Clearing both auth header and signing secret while webhook_url remains set is rejected.
        res = client.put(
            "/api/digest/settings",
            headers=headers,
            json={
                "enabled": False,
                "channels": ["webhook"],
                "webhook_auth_header": "",
                "webhook_secret": "",
            },
        )
        assert res.status_code == 400, res.text
        assert "authorization header or signing secret" in res.text.lower()

        # 5. Private/local HTTP endpoints are rejected even when explicitly allowlisted.
        monkeypatch.setattr(
            settings, "webhook_allowed_hosts", "ntfy.internal,10.0.0.42,127.0.0.1"
        )
        for private_http in (
            "http://ntfy.internal:8080/bookward",
            "http://10.0.0.42:8080/bookward",
            "http://127.0.0.1:8080/bookward",
        ):
            res = client.put(
                "/api/digest/settings",
                headers=headers,
                json={
                    "enabled": False,
                    "channels": ["webhook"],
                    "webhook_url": private_http,
                    "webhook_auth_header": auth_value,
                    "webhook_secret": signing_secret,
                },
            )
            assert res.status_code == 400, (private_http, res.status_code, res.text)
            assert "https" in res.text.lower()

        # 6. Allowlisted private HTTPS host is accepted with signing secret only (no auth header).
        res = client.put(
            "/api/digest/settings",
            headers=headers,
            json={
                "enabled": False,
                "channels": ["webhook"],
                "webhook_url": "https://ntfy.internal:8443/bookward",
                "webhook_format": "text",
                "webhook_auth_header": "",
                "webhook_secret": signing_secret,
            },
        )
        assert res.status_code == 200, res.text
        assert res.json()["digest"]["webhook_format"] == "text"
        assert res.json()["digest"]["webhook_url_set"] is True
        assert res.json()["digest"]["webhook_auth_header_set"] is False
        assert res.json()["digest"]["webhook_secret_set"] is True

        # 7. Public HTTPS host is accepted with authorization header only (no signing secret).
        res = client.put(
            "/api/digest/settings",
            headers=headers,
            json={
                "enabled": False,
                "channels": ["webhook"],
                "webhook_url": "https://hooks.example.com/auth-only",
                "webhook_format": "json",
                "webhook_auth_header": auth_value,
                "webhook_secret": "",
            },
        )
        assert res.status_code == 200, res.text
        assert res.json()["digest"]["webhook_auth_header_set"] is True
        assert res.json()["digest"]["webhook_secret_set"] is False


@respx.mock
def test_generic_webhook_json_text_hmac_and_independent_retry(tmp_path, monkeypatch):
    import hashlib
    import hmac
    import socket
    from afterword_engine import database

    db_path = tmp_path / "webhook_dispatch.db"
    monkeypatch.setattr(settings, "db", str(db_path))
    monkeypatch.setattr(settings, "webhook_allowed_hosts", "ntfy.local")
    database.initialize(seed_demo=False)

    public_ip = "93.184.216.34"

    def fake_getaddrinfo(host, port, *_args, **_kwargs):
        if host == "hooks.example.com":
            return [(socket.AF_INET, socket.SOCK_STREAM, 6, "", (public_ip, port))]
        raise socket.gaierror(f"unknown host {host}")

    monkeypatch.setattr(socket, "getaddrinfo", fake_getaddrinfo)

    # Seed one accepted recommended candidate.
    with database.connect() as con:
        cur = con.execute(
            "INSERT INTO sources(name,url,kind,enabled,is_default) VALUES('Test Feed','https://feed.example.com','web',1,0)"
        )
        source_id = cur.lastrowid
        con.execute(
            "INSERT INTO candidates(id,title,author,description,source_id,score,explanation,status,normalized_key) "
            "VALUES(101,'Piranesi','Susanna Clarke','Labyrinth',?,92.5,'[\"Matches literary fantasy\"]','recommended','piranesi|susanna clarke')",
            (source_id,),
        )
        con.execute(
            "INSERT OR REPLACE INTO candidate_quality(candidate_id,quality_status,audit_version) VALUES(101,'accepted',1)"
        )
        con.commit()

    signing_secret = "top-secret-hmac-key"
    auth_header = "Bearer ntfy-token-42"

    # 1. Authenticated-only JSON delivery on pinned public HTTPS host (no signing secret).
    json_route = respx.post(f"https://{public_ip}/digest-hook").mock(
        return_value=httpx.Response(200, text="ok")
    )
    auth_only_values = {
        "digest_enabled": "1",
        "digest_channels": "webhook",
        "digest_minimum_score": "80",
        "digest_maximum_books": "5",
        "digest_app_url": "https://bookward.example.com",
        "digest_webhook_url": "https://hooks.example.com/digest-hook",
        "digest_webhook_format": "json",
        "digest_webhook_auth_header": auth_header,
        "digest_webhook_secret": "",
    }
    test_result = asyncio.run(digest.send_digest(auth_only_values, test_channel="webhook"))
    assert test_result["status"] == "sent"
    assert json_route.call_count == 1
    req = json_route.calls[0].request
    assert req.url.host == public_ip
    assert req.headers["host"] == "hooks.example.com"
    assert req.headers["authorization"] == auth_header
    assert "x-bookward-signature-256" not in req.headers
    parsed_json = json.loads(req.content.decode("utf-8"))
    assert parsed_json["event"] == "digest.test"
    assert parsed_json["count"] == 0
    assert parsed_json["books"] == []

    # 2. Signed-only plain-text delivery with Title header on allowlisted private HTTPS host,
    # failing first then retrying independently.
    respx.routes.clear()
    fail_route = respx.post("https://ntfy.local:8443/bookward-topic").mock(
        return_value=httpx.Response(503, text="temporarily unavailable")
    )
    signed_only_values = {
        **auth_only_values,
        "digest_webhook_url": "https://ntfy.local:8443/bookward-topic",
        "digest_webhook_format": "text",
        "digest_webhook_auth_header": "",
        "digest_webhook_secret": signing_secret,
    }
    run_result = asyncio.run(digest.send_digest(signed_only_values))
    assert run_result["status"] == "failed"
    assert fail_route.call_count == 1
    delivery_id = run_result["deliveries"][0]["id"]
    delivery_row = database.row(
        "SELECT channel,status,recipient,error FROM notification_deliveries WHERE id=?",
        (delivery_id,),
    )
    assert delivery_row["channel"] == "webhook"
    assert delivery_row["status"] == "failed"
    assert delivery_row["recipient"] == "Webhook"
    assert "bookward-topic" not in (delivery_row["error"] or "")
    assert "HTTP 503" in (delivery_row["error"] or "")

    # Now endpoint recovers -> retry_delivery succeeds and sends Title + text/plain + HMAC (without Authorization).
    respx.routes.clear()
    ok_route = respx.post("https://ntfy.local:8443/bookward-topic").mock(
        return_value=httpx.Response(200, text="accepted")
    )
    retry_result = asyncio.run(digest.retry_delivery(delivery_id, signed_only_values))
    assert retry_result["status"] == "sent"
    assert ok_route.call_count == 1
    retry_req = ok_route.calls[0].request
    assert retry_req.headers["content-type"].startswith("text/plain")
    assert retry_req.headers["title"] == "Bookward: 1 new book recommendation"
    assert "authorization" not in retry_req.headers
    retry_sig = (
        "sha256="
        + hmac.new(
            signing_secret.encode("utf-8"), retry_req.content, hashlib.sha256
        ).hexdigest()
    )
    assert retry_req.headers["x-bookward-signature-256"] == retry_sig
    assert "Piranesi" in retry_req.content.decode("utf-8")

    safe = digest.safe_digest_settings(signed_only_values)
    assert safe["channel_deliveries"]["webhook"]["status"] == "sent"


@respx.mock
def test_generic_webhook_pre_delivery_validation_rejects_private_http_and_unauthenticated_existing_settings(
    tmp_path, monkeypatch
):
    import socket
    from fastapi.testclient import TestClient
    from afterword_engine import database, main

    db_path = tmp_path / "webhook_pre_delivery.db"
    monkeypatch.setattr(settings, "db", str(db_path))
    monkeypatch.setattr(settings, "webhook_allowed_hosts", "ntfy.local,127.0.0.1")
    database.initialize(seed_demo=False)

    public_ip = "93.184.216.34"

    def fake_getaddrinfo(host, port, *_args, **_kwargs):
        if host == "hooks.example.com":
            return [(socket.AF_INET, socket.SOCK_STREAM, 6, "", (public_ip, port))]
        raise socket.gaierror(f"unknown host {host}")

    monkeypatch.setattr(socket, "getaddrinfo", fake_getaddrinfo)

    with database.connect() as con:
        cur = con.execute(
            "INSERT INTO sources(name,url,kind,enabled,is_default) VALUES('Test Feed','https://feed.example.com','web',1,0)"
        )
        source_id = cur.lastrowid
        con.execute(
            "INSERT INTO candidates(id,title,author,description,source_id,score,explanation,status,normalized_key) "
            "VALUES(201,'Dune','Frank Herbert','Arrakis',?,95.0,'[\"Matches sci-fi\"]','recommended','dune|frank herbert')",
            (source_id,),
        )
        con.execute(
            "INSERT OR REPLACE INTO candidate_quality(candidate_id,quality_status,audit_version) VALUES(201,'accepted',1)"
        )
        con.commit()

    # Catch-all mocks to assert zero outbound requests are ever dispatched.
    private_http_route = respx.post("http://ntfy.local:8080/bookward").mock(
        return_value=httpx.Response(200, text="should-not-run")
    )
    public_https_route = respx.post(f"https://{public_ip}/unauthenticated").mock(
        return_value=httpx.Response(200, text="should-not-run")
    )

    # 1. Existing/stored allowlisted private HTTP webhook is rejected before test, scheduled, and retry delivery.
    private_http_values = {
        "digest_enabled": "1",
        "digest_channels": "webhook",
        "digest_minimum_score": "80",
        "digest_maximum_books": "5",
        "digest_app_url": "https://bookward.example.com",
        "digest_webhook_url": "http://ntfy.local:8080/bookward",
        "digest_webhook_format": "json",
        "digest_webhook_auth_header": "Bearer token",
        "digest_webhook_secret": "signing-secret",
    }
    test_res = asyncio.run(digest.send_digest(private_http_values, test_channel="webhook"))
    assert test_res["status"] == "failed"
    assert "https" in (test_res["deliveries"][0]["error"] or "").lower()
    sched_res = asyncio.run(digest.send_digest(private_http_values, automatic=True))
    assert sched_res["status"] == "failed"
    assert "https" in (sched_res["deliveries"][0]["error"] or "").lower()
    retry_res = asyncio.run(
        digest.retry_delivery(sched_res["deliveries"][0]["id"], private_http_values)
    )
    assert retry_res["status"] == "failed"
    assert "https" in (retry_res["error"] or "").lower()
    assert private_http_route.call_count == 0

    # 2. Existing/stored unauthenticated and unsigned HTTPS webhook is rejected before test, scheduled, and retry delivery.
    unauth_https_values = {
        "digest_enabled": "1",
        "digest_channels": "webhook",
        "digest_minimum_score": "80",
        "digest_maximum_books": "5",
        "digest_app_url": "https://bookward.example.com",
        "digest_webhook_url": "https://hooks.example.com/unauthenticated",
        "digest_webhook_format": "json",
        "digest_webhook_auth_header": "",
        "digest_webhook_secret": "",
    }
    test_res = asyncio.run(digest.send_digest(unauth_https_values, test_channel="webhook"))
    assert test_res["status"] == "failed"
    assert "authorization header or signing secret" in (
        test_res["deliveries"][0]["error"] or ""
    ).lower()
    sched_res = asyncio.run(digest.send_digest(unauth_https_values, automatic=True))
    assert sched_res["status"] == "failed"
    assert "authorization header or signing secret" in (
        sched_res["deliveries"][0]["error"] or ""
    ).lower()
    retry_res = asyncio.run(
        digest.retry_delivery(sched_res["deliveries"][0]["id"], unauth_https_values)
    )
    assert retry_res["status"] == "failed"
    assert "authorization header or signing secret" in (retry_res["error"] or "").lower()
    assert public_https_route.call_count == 0

    # 3. POST /api/digest/test also rejects existing unauthenticated HTTPS or private HTTP settings with HTTP 400.
    with TestClient(main.app) as client:
        headers = _auth_headers(client)
        database.upsert_settings(
            {
                "digest_channels": "webhook",
                "digest_webhook_url": "https://hooks.example.com/unauthenticated",
                "digest_webhook_auth_header": "",
                "digest_webhook_secret": "",
            }
        )
        res = client.post(
            "/api/digest/test", headers=headers, json={"channel": "webhook"}
        )
        assert res.status_code == 400, res.text
        assert "authorization header or signing secret" in res.text.lower()

        database.upsert_settings(
            {
                "digest_channels": "webhook",
                "digest_webhook_url": "http://ntfy.local:8080/bookward",
                "digest_webhook_auth_header": "Bearer token",
                "digest_webhook_secret": "",
            }
        )
        res = client.post(
            "/api/digest/test", headers=headers, json={"channel": "webhook"}
        )
        assert res.status_code == 400, res.text
        assert "https" in res.text.lower()


def test_digest_preview_and_send_exclude_suppressed_shelf_items(tmp_path, monkeypatch):
    monkeypatch.setattr(settings, "db", str(tmp_path / "digest-suppressed-shelves.db"))
    initialize(seed_demo=False)

    with transaction() as con:
        cur = con.execute(
            "INSERT INTO sources(name, url, enabled) VALUES(?, ?, 1)",
            ("Speculative Feed", "https://example.com/spec.xml"),
        )
        source_id = int(cur.lastrowid)
        candidates = [
            (
                "Piranesi",
                "Susanna Clarke",
                "piranesi::susanna-clarke",
                98.0,
            ),
            (
                "The Spear Cuts Through Water",
                "Simon Jimenez",
                "the-spear-cuts-through-water::simon-jimenez",
                96.0,
            ),
            (
                "A Memory Called Empire",
                "Arkady Martine",
                "a-memory-called-empire::arkady-martine",
                94.0,
            ),
            (
                "The Goblin Emperor",
                "Katherine Addison",
                "the-goblin-emperor::katherine-addison",
                92.0,
            ),
        ]
        for title, author, norm_key, score in candidates:
            cur = con.execute(
                "INSERT INTO candidates("
                "source_id, title, author, normalized_key, score, status, genres, explanation"
                ") VALUES(?, ?, ?, ?, ?, 'recommended', '[\"Fantasy\"]', '[]')",
                (source_id, title, author, norm_key, score),
            )
            con.execute(
                "INSERT OR REPLACE INTO candidate_quality(candidate_id, quality_status) VALUES(?, 'accepted')",
                (int(cur.lastrowid),),
            )

        con.execute(
            "INSERT INTO goodreads_shelf_items(shelf, source, title, author) "
            "VALUES('currently-reading', 'goodreads_csv', 'Piranesi', 'Susanna Clarke')"
        )
        con.execute(
            "INSERT INTO goodreads_shelf_items(shelf, source, title, author) "
            "VALUES('did-not-finish', 'storygraph_csv', 'The Spear Cuts Through Water', 'Simon Jimenez')"
        )
        con.execute(
            "INSERT INTO goodreads_shelf_items(shelf, source, title, author) "
            "VALUES('to-read', 'goodreads_csv', 'A Memory Called Empire', 'Arkady Martine')"
        )

    values = {
        "digest_enabled": "1",
        "digest_channels": "discord",
        "digest_minimum_score": "80",
        "digest_maximum_books": "2",
        "digest_only_new": "1",
        "digest_app_url": "https://books.example.com",
    }

    preview = digest.digest_preview(values)
    assert [item["title"] for item in preview["items"]] == [
        "A Memory Called Empire",
        "The Goblin Emperor",
    ]

    sent_discord: list[dict] = []

    async def fake_discord(_config, payload):
        sent_discord.append(payload)

    monkeypatch.setattr(digest, "_send_discord", fake_discord)
    result = asyncio.run(digest.send_digest(values))
    assert result["status"] == "sent"
    assert result["items"] == 2
    assert "A Memory Called Empire" in sent_discord[0]["content"]
    assert "The Goblin Emperor" in sent_discord[0]["content"]
    assert "Piranesi" not in sent_discord[0]["content"]
    assert "The Spear Cuts Through Water" not in sent_discord[0]["content"]


def test_digest_preview_falls_back_when_goodreads_shelf_items_table_is_absent(
    tmp_path, monkeypatch
):
    monkeypatch.setattr(settings, "db", str(tmp_path / "digest-no-shelf-table.db"))
    initialize(seed_demo=False)

    with transaction() as con:
        cur = con.execute(
            "INSERT INTO sources(name, url, enabled) VALUES(?, ?, 1)",
            ("Minimal Feed", "https://example.com/minimal.xml"),
        )
        source_id = int(cur.lastrowid)
        cur = con.execute(
            "INSERT INTO candidates("
            "source_id, title, author, normalized_key, score, status, genres, explanation"
            ") VALUES(?, 'Piranesi', 'Susanna Clarke', 'piranesi::susanna-clarke', 95.0, "
            "'recommended', '[\"Fantasy\"]', '[]')",
            (source_id,),
        )
        con.execute(
            "INSERT OR REPLACE INTO candidate_quality(candidate_id, quality_status) VALUES(?, 'accepted')",
            (int(cur.lastrowid),),
        )
        con.execute("DROP TABLE goodreads_shelf_items")

    preview = digest.digest_preview(
        {
            "digest_minimum_score": "80",
            "digest_maximum_books": "5",
            "digest_only_new": "1",
        }
    )
    assert [item["title"] for item in preview["items"]] == ["Piranesi"]


@respx.mock
def test_discord_and_webhook_preserve_sanitized_failure_causes(monkeypatch):
    import socket
    import uuid
    from afterword_engine.http_bounds import ResponseTooLargeError
    from afterword_engine.security import PinnedRequestTarget

    public_ip = "93.184.216.34"
    secondary_ip = "93.184.216.35"

    def fake_getaddrinfo(host, port, *_args, **_kwargs):
        if host in {"discord.com", "hooks.example.com"}:
            return [
                (socket.AF_INET, socket.SOCK_STREAM, 6, "", (public_ip, port)),
            ]
        raise socket.gaierror(f"unknown host {host}")

    monkeypatch.setattr(socket, "getaddrinfo", fake_getaddrinfo)

    discord_token = f"discord-tok-{uuid.uuid4().hex}"
    discord_url = f"https://discord.com/api/webhooks/4242/{discord_token}"
    discord_pinned = f"https://{public_ip}/api/webhooks/4242/{discord_token}"

    secret_slug = f"secret-slug-{uuid.uuid4().hex}"
    webhook_url = f"https://hooks.example.com/notify/{secret_slug}"
    webhook_pinned = f"https://{public_ip}/notify/{secret_slug}"
    bearer_token = f"tok-{uuid.uuid4().hex}"
    auth_header = f"Bearer {bearer_token}"
    signing_secret = f"sig-{uuid.uuid4().hex}"
    webhook_cfg = {
        "webhook_url": webhook_url,
        "webhook_format": "json",
        "webhook_auth_header": auth_header,
        "webhook_secret": signing_secret,
    }

    # 1. Discord: ReadTimeout (non-empty and empty message), TLS ConnectError, HTTP 302 redirect, ResponseTooLargeError.
    respx.post(discord_pinned).mock(
        side_effect=httpx.ReadTimeout(f"Read timed out from {public_ip} for {discord_url}")
    )
    with pytest.raises(RuntimeError, match="Discord webhook request failed:") as exc_info:
        asyncio.run(digest._send_discord({"discord_webhook_url": discord_url}, {"content": "hi"}))
    msg = str(exc_info.value)
    assert "Read timed out" in msg
    assert public_ip not in msg
    assert discord_token not in msg
    assert isinstance(exc_info.value.__cause__, httpx.ReadTimeout)

    respx.routes.clear()
    respx.post(discord_pinned).mock(side_effect=httpx.ReadTimeout(""))
    with pytest.raises(RuntimeError, match="Discord webhook request failed: ReadTimeout") as exc_info:
        asyncio.run(digest._send_discord({"discord_webhook_url": discord_url}, {"content": "hi"}))
    assert not str(exc_info.value).endswith(":")
    assert isinstance(exc_info.value.__cause__, httpx.ReadTimeout)

    respx.routes.clear()
    respx.post(discord_pinned).mock(
        side_effect=httpx.ConnectError(
            f"[SSL: CERTIFICATE_VERIFY_FAILED] certificate verify failed for {public_ip}"
        )
    )
    with pytest.raises(RuntimeError, match="Discord webhook request failed:") as exc_info:
        asyncio.run(digest._send_discord({"discord_webhook_url": discord_url}, {"content": "hi"}))
    msg = str(exc_info.value)
    assert "CERTIFICATE_VERIFY_FAILED" in msg
    assert public_ip not in msg
    assert msg == (
        "Discord webhook request failed: "
        "[SSL: CERTIFICATE_VERIFY_FAILED] certificate verify failed for discord.com"
    )

    respx.routes.clear()
    respx.post(discord_pinned).mock(
        return_value=httpx.Response(302, headers={"location": "https://evil.example/redirect"})
    )
    with pytest.raises(RuntimeError, match="Discord webhook returned HTTP 302") as exc_info:
        asyncio.run(digest._send_discord({"discord_webhook_url": discord_url}, {"content": "hi"}))
    assert isinstance(exc_info.value.__cause__, httpx.HTTPStatusError)

    respx.routes.clear()
    monkeypatch.setattr(settings, "discord_max_bytes", 16)
    respx.post(discord_pinned).mock(return_value=httpx.Response(200, content=b"x" * 64))
    with pytest.raises(RuntimeError, match="Discord webhook request failed:") as exc_info:
        asyncio.run(digest._send_discord({"discord_webhook_url": discord_url}, {"content": "hi"}))
    assert "response is too large" in str(exc_info.value).lower()
    assert isinstance(exc_info.value.__cause__, ResponseTooLargeError)

    # 2. Generic webhook: ConnectTimeout, ReadTimeout (empty + detailed), TLS ConnectError,
    # HTTP 302 redirect, ResponseTooLargeError, __cause__ chaining, and secret/path/IP redaction.
    respx.routes.clear()
    respx.post(webhook_pinned).mock(
        side_effect=httpx.ConnectTimeout(
            f"Timed out connecting to {public_ip}:443 for {webhook_url} auth={auth_header} sig={signing_secret}"
        )
    )
    with pytest.raises(RuntimeError, match="Webhook request failed:") as exc_info:
        asyncio.run(digest._send_webhook(webhook_cfg, {"format": "json", "body": {"ok": True}}))
    msg = str(exc_info.value)
    assert "Timed out connecting" in msg
    assert public_ip not in msg
    assert secret_slug not in msg
    assert auth_header not in msg
    assert bearer_token not in msg
    assert signing_secret not in msg
    assert isinstance(exc_info.value.__cause__, httpx.ConnectTimeout)

    respx.routes.clear()
    respx.post(webhook_pinned).mock(side_effect=httpx.ReadTimeout(""))
    with pytest.raises(RuntimeError, match="Webhook request failed: ReadTimeout") as exc_info:
        asyncio.run(digest._send_webhook(webhook_cfg, {"format": "json", "body": {"ok": True}}))
    assert not str(exc_info.value).endswith(":")
    assert isinstance(exc_info.value.__cause__, httpx.ReadTimeout)

    respx.routes.clear()
    respx.post(webhook_pinned).mock(
        side_effect=httpx.ConnectError(
            f"[SSL: CERTIFICATE_VERIFY_FAILED] tls handshake failed on {public_ip} for {webhook_url}"
        )
    )
    with pytest.raises(RuntimeError, match="Webhook request failed:") as exc_info:
        asyncio.run(digest._send_webhook(webhook_cfg, {"format": "json", "body": {"ok": True}}))
    msg = str(exc_info.value)
    assert "CERTIFICATE_VERIFY_FAILED" in msg
    assert public_ip not in msg
    assert secret_slug not in msg
    assert isinstance(exc_info.value.__cause__, httpx.ConnectError)

    respx.routes.clear()
    respx.post(webhook_pinned).mock(
        return_value=httpx.Response(302, headers={"location": "https://evil.example/redirect"})
    )
    with pytest.raises(RuntimeError, match="Webhook returned HTTP 302") as exc_info:
        asyncio.run(digest._send_webhook(webhook_cfg, {"format": "json", "body": {"ok": True}}))
    assert isinstance(exc_info.value.__cause__, httpx.HTTPStatusError)

    respx.routes.clear()
    monkeypatch.setattr(settings, "webhook_max_bytes", 16)
    respx.post(webhook_pinned).mock(return_value=httpx.Response(200, content=b"y" * 64))
    with pytest.raises(RuntimeError, match="Webhook request failed:") as exc_info:
        asyncio.run(digest._send_webhook(webhook_cfg, {"format": "json", "body": {"ok": True}}))
    assert "response is too large" in str(exc_info.value).lower()
    assert isinstance(exc_info.value.__cause__, ResponseTooLargeError)

    # 3. Direct helper check: redacts all resolved IPs in target.addresses + target.address,
    # non-/webhooks/ secret paths, auth headers, bearer tokens, and signing secrets.
    multi_target = PinnedRequestTarget(
        original=httpx.URL(webhook_url + "?token=query-secret"),
        hostname="hooks.example.com",
        address=public_ip,
        pinned=True,
        addresses=(public_ip, secondary_ip),
    )
    formatted = digest._format_webhook_request_error(
        "Webhook request failed",
        httpx.ConnectError(
            f"failed {public_ip} and {secondary_ip} on {webhook_url}?token=query-secret "
            f"with {bearer_token} and {signing_secret}"
        ),
        multi_target,
        secrets=(auth_header, signing_secret),
    )
    assert formatted.startswith("Webhook request failed: ")
    assert public_ip not in formatted
    assert secondary_ip not in formatted
    assert secret_slug not in formatted
    assert "query-secret" not in formatted
    assert bearer_token not in formatted
    assert signing_secret not in formatted
    assert formatted.split(" on ", 1)[0] == (
        "Webhook request failed: failed hooks.example.com and hooks.example.com"
    )


def test_digest_quote_resurface_toggle_preview_formatting_and_atomic_stamping(
    tmp_path, monkeypatch
):
    from afterword_engine.main import _save_digest_settings

    monkeypatch.setattr(settings, "db", str(tmp_path / "digest-quotes.db"))
    initialize()

    # Default is opted-out
    assert digest.digest_config({})["include_quote_resurface"] is False
    assert digest.safe_digest_settings({})["include_quote_resurface"] is False

    # Empty library: even when enabled, preview returns resurfaced_quote=None and text omits section
    preview_empty = digest.digest_preview(
        {"digest_include_quote_resurface": "1", "digest_minimum_score": "0"}
    )
    assert preview_empty["include_quote_resurface"] is True
    assert preview_empty["resurfaced_quote"] is None

    # Insert a read and two saved quotes
    with transaction() as con:
        read_id = int(
            con.execute(
                "INSERT INTO reads (title, author, rating, read_at, source) "
                "VALUES ('The Dispossessed', 'Ursula K. Le Guin', 5.0, '2026-01-01', 'manual')"
            ).lastrowid
        )
        q1_id = int(
            con.execute(
                "INSERT INTO book_quotes (read_id, quote_text, location_type, location_value, note) "
                "VALUES (?, ?, 'page', '19', 'Opening mood')",
                (read_id, "You cannot buy the revolution."),
            ).lastrowid
        )
        q2_id = int(
            con.execute(
                "INSERT INTO book_quotes (read_id, quote_text) VALUES (?, ?)",
                (read_id, "True journey is return."),
            ).lastrowid
        )

    # Preview returns q1 without mutating last_surfaced_at
    preview_on = digest.digest_preview(
        {"digest_include_quote_resurface": "1", "digest_minimum_score": "0"}
    )
    assert preview_on["include_quote_resurface"] is True
    assert preview_on["resurfaced_quote"] is not None
    assert preview_on["resurfaced_quote"]["id"] == q1_id
    assert row("SELECT last_surfaced_at FROM book_quotes WHERE id=?", (q1_id,))[
        "last_surfaced_at"
    ] is None

    # Plain-text email formatting includes "From your saved quotes" section
    sample_items = [{"id": 1, "title": "The Spear Cuts Through Water", "author": "Simon Jimenez", "score": 92}]
    text_body = digest._lines(
        sample_items,
        {"app_url": "https://bookward.example"},
        "2026-W50",
        resurfaced_quote=preview_on["resurfaced_quote"],
    )
    assert "From your saved quotes" in text_body
    assert "You cannot buy the revolution." in text_body
    assert "The Dispossessed — Ursula K. Le Guin (p. 19)" in text_body
    assert "Note: Opening mood" in text_body

    # Discord payload caps length at 1,990 chars and disables mentions even for long quotes with mentions
    long_quote = {
        "id": q1_id,
        "read_id": read_id,
        "quote_text": "@everyone <@123456> " + ("word " * 600),
        "book_title": "The Dispossessed",
        "book_author": "Ursula K. Le Guin",
        "location_type": "page",
        "location_value": "19",
        "note": "",
    }
    discord_payload = digest._discord_payload(
        sample_items,
        {"app_url": "https://bookward.example"},
        "2026-W50",
        resurfaced_quote=long_quote,
    )
    assert len(discord_payload["content"]) <= 1990
    assert discord_payload["allowed_mentions"] == {"parse": []}
    assert "From your saved quotes" in discord_payload["content"]

    # Webhook JSON payload includes structured resurfaced_quote when provided, omits when None
    webhook_with_quote = digest._webhook_payload(
        sample_items,
        {"app_url": "https://bookward.example", "webhook_format": "json"},
        "2026-W50",
        resurfaced_quote=preview_on["resurfaced_quote"],
    )
    assert webhook_with_quote["body"]["resurfaced_quote"]["id"] == q1_id
    assert webhook_with_quote["body"]["resurfaced_quote"]["book_title"] == "The Dispossessed"

    webhook_without_quote = digest._webhook_payload(
        sample_items,
        {"app_url": "https://bookward.example", "webhook_format": "json"},
        "2026-W50",
        resurfaced_quote=None,
    )
    assert "resurfaced_quote" not in webhook_without_quote["body"]

    # Persist toggle via _save_digest_settings
    saved = _save_digest_settings({"include_quote_resurface": True})
    assert saved["include_quote_resurface"] is True

    # Test channel send NEVER stamps last_surfaced_at
    sent_emails: list[tuple[str, str]] = []
    sent_discords: list[dict] = []

    async def fake_discord(_config, payload):
        sent_discords.append(payload)

    fail_email = {"should_fail": True}

    async def fake_email(_config, subject, body, _html=None):
        if fail_email["should_fail"]:
            raise RuntimeError("smtp temporary failure")
        sent_emails.append((subject, body))

    monkeypatch.setattr(digest, "_send_discord", fake_discord)
    monkeypatch.setattr(digest, "_send_email", fake_email)

    values = {
        "digest_channels": "discord,email",
        "digest_minimum_score": "0",
        "digest_include_quote_resurface": "1",
    }
    test_res = asyncio.run(digest.send_digest(values, test_channel="discord"))
    assert test_res["status"] == "sent"
    assert row("SELECT last_surfaced_at FROM book_quotes WHERE id=?", (q1_id,))[
        "last_surfaced_at"
    ] is None

    # Partial multi-channel failure does NOT stamp last_surfaced_at
    partial = asyncio.run(digest.send_digest(values))
    assert partial["status"] == "failed"
    assert len(sent_discords) == 2  # 1 test + 1 partial digest
    assert "From your saved quotes" in sent_discords[-1]["content"]
    assert row("SELECT last_surfaced_at FROM book_quotes WHERE id=?", (q1_id,))[
        "last_surfaced_at"
    ] is None

    # Once the remaining channel succeeds, _mark_period_sent stamps q1 atomically
    fail_email["should_fail"] = False
    completed = asyncio.run(digest.send_digest(values))
    assert completed["status"] == "sent"
    assert len(sent_emails) == 1
    assert "From your saved quotes" in sent_emails[0][1]
    assert row("SELECT last_surfaced_at FROM book_quotes WHERE id=?", (q1_id,))[
        "last_surfaced_at"
    ] is not None
    assert row("SELECT last_surfaced_at FROM book_quotes WHERE id=?", (q2_id,))[
        "last_surfaced_at"
    ] is None

    # Next preview rotates to q2
    next_preview = digest.digest_preview(values)
    assert next_preview["resurfaced_quote"] is not None
    assert next_preview["resurfaced_quote"]["id"] == q2_id


def test_retry_delivery_stamps_only_persisted_original_quote_id(
    tmp_path, monkeypatch
):
    from afterword_engine.database import mark_quote_surfaced

    monkeypatch.setattr(settings, "db", str(tmp_path / "digest-retry-quotes.db"))
    initialize()

    with transaction() as con:
        read_id = int(
            con.execute(
                "INSERT INTO reads (title, author, rating, read_at, source) "
                "VALUES ('The Left Hand of Darkness', 'Ursula K. Le Guin', 5.0, '2026-01-01', 'manual')"
            ).lastrowid
        )
        q1_id = int(
            con.execute(
                "INSERT INTO book_quotes (read_id, quote_text) VALUES (?, ?)",
                (read_id, "Light is the left hand of darkness."),
            ).lastrowid
        )
        q2_id = int(
            con.execute(
                "INSERT INTO book_quotes (read_id, quote_text) VALUES (?, ?)",
                (read_id, "To learn which questions are unanswerable."),
            ).lastrowid
        )

    sent_discords: list[dict] = []
    sent_emails: list[tuple[str, str]] = []
    fail_discord = {"should_fail": True}

    async def fake_discord(_config, payload):
        if fail_discord["should_fail"]:
            raise RuntimeError("discord temporary outage")
        sent_discords.append(payload)

    async def fake_email(_config, subject, body, _html=None):
        sent_emails.append((subject, body))

    monkeypatch.setattr(digest, "_send_discord", fake_discord)
    monkeypatch.setattr(digest, "_send_email", fake_email)

    values = {
        "digest_channels": "discord,email",
        "digest_minimum_score": "0",
        "digest_include_quote_resurface": "1",
    }

    # Case 1: Failed send -> manual resurfacing -> retry_delivery stamps only q1 (never q2)
    initial = asyncio.run(digest.send_digest(values))
    assert initial["status"] == "failed"
    assert len(sent_emails) == 1
    assert "Light is the left hand of darkness." in sent_emails[0][1]
    assert row("SELECT last_surfaced_at FROM book_quotes WHERE id=?", (q1_id,))[
        "last_surfaced_at"
    ] is None
    assert row("SELECT last_surfaced_at FROM book_quotes WHERE id=?", (q2_id,))[
        "last_surfaced_at"
    ] is None

    failed_discord = next(
        d for d in initial["deliveries"] if d["channel"] == "discord"
    )
    stored_row = row(
        "SELECT payload FROM notification_deliveries WHERE id=?",
        (failed_discord["id"],),
    )
    stored_payload = json.loads(stored_row["payload"])
    assert stored_payload["_resurfaced_quote_id"] == q1_id

    # Simulate manual resurfacing of q1 before retry_delivery runs so preview now points to q2
    with transaction() as con:
        assert mark_quote_surfaced(con, q1_id) is True
        con.execute(
            "UPDATE book_quotes SET last_surfaced_at = '2026-01-01 00:00:00' WHERE id = ?",
            (q1_id,),
        )
    preview_before_retry = digest.digest_preview(values)
    assert preview_before_retry["resurfaced_quote"] is not None
    assert preview_before_retry["resurfaced_quote"]["id"] == q2_id

    # Retry succeeds: sends stored payload (q1) without leaking internal key and stamps only q1
    fail_discord["should_fail"] = False
    retried = asyncio.run(digest.retry_delivery(failed_discord["id"], values))
    assert retried["status"] == "sent"
    assert len(sent_discords) == 1
    assert "_resurfaced_quote_id" not in sent_discords[0]
    assert "Light is the left hand of darkness." in sent_discords[0]["content"]
    assert "To learn which questions are unanswerable." not in sent_discords[0]["content"]
    q1_after_retry = row(
        "SELECT last_surfaced_at FROM book_quotes WHERE id=?", (q1_id,)
    )["last_surfaced_at"]
    assert q1_after_retry is not None
    assert q1_after_retry != "2026-01-01 00:00:00"
    assert row("SELECT last_surfaced_at FROM book_quotes WHERE id=?", (q2_id,))[
        "last_surfaced_at"
    ] is None

    # Preview still rotates to q2 since q2 was never sent or stamped
    preview_after_retry = digest.digest_preview(values)
    assert preview_after_retry["resurfaced_quote"] is not None
    assert preview_after_retry["resurfaced_quote"]["id"] == q2_id

    # Case 2: Failed send -> manual resurfacing + deleted original quote -> retry_delivery
    monkeypatch.setattr(settings, "db", str(tmp_path / "digest-retry-deleted-quote.db"))
    initialize()

    with transaction() as con:
        read_id_2 = int(
            con.execute(
                "INSERT INTO reads (title, author, rating, read_at, source) "
                "VALUES ('Earthsea', 'Ursula K. Le Guin', 5.0, '2026-01-02', 'manual')"
            ).lastrowid
        )
        del_q1_id = int(
            con.execute(
                "INSERT INTO book_quotes (read_id, quote_text) VALUES (?, ?)",
                (read_id_2, "Only in silence the word."),
            ).lastrowid
        )
        del_q2_id = int(
            con.execute(
                "INSERT INTO book_quotes (read_id, quote_text) VALUES (?, ?)",
                (read_id_2, "Only in dark the light."),
            ).lastrowid
        )

    sent_emails_2: list[tuple[str, str]] = []
    fail_email_2 = {"should_fail": True}

    async def fake_email_2(_config, subject, body, _html=None):
        if fail_email_2["should_fail"]:
            raise RuntimeError("smtp temporary outage")
        sent_emails_2.append((subject, body))

    monkeypatch.setattr(digest, "_send_email", fake_email_2)
    email_values = {
        "digest_channels": "email",
        "digest_minimum_score": "0",
        "digest_include_quote_resurface": "1",
    }

    failed_run = asyncio.run(digest.send_digest(email_values))
    assert failed_run["status"] == "failed"
    failed_email_id = failed_run["deliveries"][0]["id"]

    # Manually resurface and then delete the original quote before retry
    with transaction() as con:
        assert mark_quote_surfaced(con, del_q1_id) is True
        con.execute("DELETE FROM book_quotes WHERE id = ?", (del_q1_id,))

    preview_deleted = digest.digest_preview(email_values)
    assert preview_deleted["resurfaced_quote"] is not None
    assert preview_deleted["resurfaced_quote"]["id"] == del_q2_id

    fail_email_2["should_fail"] = False
    retried_deleted = asyncio.run(digest.retry_delivery(failed_email_id, email_values))
    assert retried_deleted["status"] == "sent"
    assert len(sent_emails_2) == 1
    assert "Only in silence the word." in sent_emails_2[0][1]
    assert "Only in dark the light." not in sent_emails_2[0][1]
    assert row("SELECT last_surfaced_at FROM book_quotes WHERE id=?", (del_q2_id,))[
        "last_surfaced_at"
    ] is None
