import asyncio
import json

import pytest

from afterword_engine import digest
from afterword_engine.config import settings
from afterword_engine.database import initialize, row

CONFIG = {"app_url": "https://books.example.com"}


def _book(**overrides):
    return {
        "id": 1,
        "title": "Run",
        "author": "Ann Patchett",
        "score": 93,
        "genres": ["Fiction", "Family"],
        "description": "A family is <b>changed</b> by one snowy night.",
        "cover_url": "https://covers.openlibrary.org/b/id/42-L.jpg",
        "source_url": "",
        "release_date": "2007-09-25",
        "date_kind": "day",
        "page_count": 295,
        "explanation": ["You rated a book by this author highly"],
        "matched_content_warnings": ["Grief"],
        **overrides,
    }


def test_email_html_shows_book_context_and_review_link():
    html = digest._email_html([_book()], CONFIG, "2026-W52")
    for text in (
        "1 new book for you",
        "Week 52, 2026",
        "https://covers.openlibrary.org/b/id/42-L.jpg",
        "A family is changed by one snowy night.",
        "Fiction · Family · Published Sep 25, 2007 · 295 pages",
        "You rated a book by this author highly",
        "Content warnings: Grief",
        "https://books.example.com?view=discover&amp;digest=1&amp;digest_period=2026-W52",
    ):
        assert text in html


def test_email_html_escapes_untrusted_text():
    attack = '"><script>alert(1)</script>'
    html = digest._email_html(
        [
            _book(
                title=attack,
                author=attack,
                genres=[attack],
                explanation=[attack],
                matched_content_warnings=[attack],
                description="&lt;script&gt;alert(1)&lt;/script&gt;",
            )
        ],
        CONFIG,
        "2026-W52",
        preset_name=attack,
        resurfaced_quote={"quote_text": attack, "book_title": attack, "note": attack},
    )
    assert "<script" not in html


@pytest.mark.parametrize(
    "cover_url",
    ["", "javascript:alert(1)", "http://127.0.0.1/a.png", "https://placehold.co/640x960/png?text=Run"],
)
def test_email_html_replaces_missing_or_unsafe_covers(cover_url):
    html = digest._email_html([_book(cover_url=cover_url)], CONFIG, "2026-W52")
    assert "<img" not in html


def test_email_html_handles_sparse_books_and_long_synopses():
    sparse = _book(
        description="", genres=[], release_date=None, page_count=None,
        explanation=[], matched_content_warnings=[],
    )
    wordy = _book(description="Words … " * 200)
    html = digest._email_html([sparse, wordy], CONFIG, "2026-W52")
    assert "None" not in html
    assert "……" not in html
    assert len(html) < 20_000


def test_smtp_message_has_plain_text_and_html_parts(monkeypatch):
    sent = []

    class FakeSMTP:
        def __init__(self, *_args, **_kwargs):
            pass

        def __enter__(self):
            return self

        def __exit__(self, *_args):
            return False

        def ehlo(self):
            pass

        def send_message(self, message):
            sent.append(message)

    monkeypatch.setattr(digest, "_resolve_smtp_targets", lambda *_a, **_k: (("192.0.2.1",), "smtp.example.com"))
    monkeypatch.setattr(digest.smtplib, "SMTP", FakeSMTP)
    config = {
        "smtp_host": "smtp.example.com", "smtp_port": 25, "smtp_security": "none", "smtp_username": "",
        "email_from": "bookward@example.com", "email_to": "reader@example.com",
    }
    digest._smtp_send(config, "Subject", "Plain body", "<p>Rich body</p>")
    message = sent[0]
    assert message.get_content_type() == "multipart/alternative"
    assert message.get_body(("plain",)).get_content().strip() == "Plain body"
    assert message.get_body(("html",)).get_content().strip() == "<p>Rich body</p>"


def test_retry_resends_stored_html(tmp_path, monkeypatch):
    monkeypatch.setattr(settings, "db", str(tmp_path / "digest-html.db"))
    initialize()
    sent = []

    async def flaky_email(_config, _subject, _body, html=None):
        sent.append(html)
        if len(sent) == 1:
            raise RuntimeError("temporary failure")

    monkeypatch.setattr(digest, "_send_email", flaky_email)
    values = {"digest_channels": "email", "digest_minimum_score": 0}
    assert asyncio.run(digest.send_digest(values))["status"] == "failed"
    delivery = row("SELECT id,payload FROM notification_deliveries WHERE channel='email'")
    assert asyncio.run(digest.retry_delivery(delivery["id"], values))["status"] == "sent"
    assert sent[0] and sent == [json.loads(delivery["payload"])["html"]] * 2


def test_email_html_renders_and_omits_personal_labels():
    labeled = _book(
        matched_personal_labels=[
            {
                "kind": "author",
                "key": "ann patchett",
                "name": "Ann Patchett",
                "label": "Wait for paperback",
            },
            {
                "kind": "genre",
                "key": "family",
                "name": "Family",
                "label": "Audio only",
            },
            {
                "kind": "genre",
                "key": "fiction",
                "name": "Fiction",
                "label": "Wait for paperback",
            },
        ]
    )
    unlabeled = _book(id=2, title="State of Wonder", matched_personal_labels=[])

    html = digest._email_html([labeled, unlabeled], CONFIG, "2026-W52")
    assert "Labels: Wait for paperback, Audio only" in html
    assert html.count("Labels: ") == 1

    unlabeled_only = digest._email_html([unlabeled], CONFIG, "2026-W52")
    assert "Labels:" not in unlabeled_only


def test_email_html_escapes_untrusted_personal_labels():
    attack = '"><script>alert(1)</script>'
    html = digest._email_html(
        [
            _book(
                matched_personal_labels=[
                    {
                        "kind": "author",
                        "key": "ann patchett",
                        "name": "Ann Patchett",
                        "label": attack,
                    }
                ]
            )
        ],
        CONFIG,
        "2026-W52",
    )
    assert "<script" not in html
    assert "Labels: &quot;&gt;&lt;script&gt;alert(1)&lt;/script&gt;" in html

