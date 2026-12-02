"""v4.304 - My profile (CALENDAR_ALERTS_DESIGN.md §5): the page, the Telegram code link-up through the
discussions poller's private-chat branch, the Discord id, the channel choice."""
from __future__ import annotations

import pytest

from app import models
from app.main import app
from app.services import discord, discussions, member_links, telegram
from tests.test_discussions import _client


@pytest.fixture(autouse=True)
def _clean():
    member_links.PENDING.clear()
    yield
    member_links.PENDING.clear()
    app.dependency_overrides.clear()


@pytest.fixture
def sent(monkeypatch):
    out = []
    monkeypatch.setattr(telegram, "send", lambda html, chat_id=None: (out.append((chat_id, html)) or (True, "")))
    monkeypatch.setattr(telegram, "configured", lambda: False)     # no getMe on the network
    return out


def _fresh(db, uid):
    db.expire_all()
    return member_links.read(db.get(models.User, uid))


def test_page_renders(engine, user, sent):
    r = _client(engine, user.id).get("/me")
    assert r.status_code == 200
    assert "My profile" in r.text and "Link Telegram" in r.text


def test_code_then_private_message_links(engine, db, user, sent):
    c = _client(engine, user.id)
    r = c.post("/me/telegram/code")
    assert r.status_code == 303 and r.headers["location"].startswith("/me?ok=")
    code = member_links.pending_for(user.id)
    assert code and member_links.PENDING[code][0] == user.id
    assert code in c.get("/me").text
    assert c.get("/me/link-status").json() == {"linked": False, "name": None}

    upd = {"message": {"chat": {"id": 555, "type": "private"}, "from": {"username": "kui", "first_name": "Kui"},
                       "text": code}}
    out = discussions.route_telegram_update(db, upd)
    assert out["linked"] is True
    a = _fresh(db, user.id)
    assert a["telegram_chat_id"] == "555" and a["telegram_name"] == "@kui" and "telegram" in a["channels"]
    assert sent and sent[-1][0] == "555" and "Linked" in sent[-1][1]
    assert code not in member_links.PENDING
    assert c.get("/me/link-status").json() == {"linked": True, "name": "@kui"}
    assert "Linked to" in c.get("/me").text


def test_unknown_code(db, user, sent):
    upd = {"message": {"chat": {"id": 556, "type": "private"}, "from": {"first_name": "X"}, "text": "123456"}}
    out = discussions.route_telegram_update(db, upd)
    assert out["linked"] is False
    assert "unknown or expired" in sent[-1][1]
    assert _fresh(db, user.id)["telegram_chat_id"] is None


def test_start_still_answered(db, sent):
    upd = {"message": {"chat": {"id": 557, "type": "private"}, "from": {"first_name": "X"}, "text": "/start"}}
    out = discussions.route_telegram_update(db, upd)
    assert out["start"] is True and out["linked"] is False


def test_discord_id(engine, db, user, sent, monkeypatch):
    c = _client(engine, user.id)
    r = c.post("/me/discord", data={"discord_user_id": "abc123"})
    assert "err=" in r.headers["location"]
    assert _fresh(db, user.id)["discord_user_id"] is None
    r = c.post("/me/discord", data={"discord_user_id": " 987654321012 "})
    assert "ok=" in r.headers["location"]
    assert _fresh(db, user.id)["discord_user_id"] == "987654321012"

    dms = []
    monkeypatch.setattr(discord, "send_dm", lambda uid, text: (dms.append(uid) or (True, "")))
    r = c.post("/me/discord/test")
    assert "ok=" in r.headers["location"] and dms == ["987654321012"]


def test_channels_only_linked(engine, db, user, sent):
    c = _client(engine, user.id)
    r = c.post("/me/channels", data={"channels": ["telegram", "discord"]})
    assert "err=" in r.headers["location"]
    assert _fresh(db, user.id)["channels"] == []
    c.post("/me/discord", data={"discord_user_id": "12345678"})
    c.post("/me/channels", data={"channels": ["telegram", "discord"]})
    assert _fresh(db, user.id)["channels"] == ["discord"]
    c.post("/me/discord/unlink")
    a = _fresh(db, user.id)
    assert a["discord_user_id"] is None and a["channels"] == []
