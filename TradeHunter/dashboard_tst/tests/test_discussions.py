"""v4.275 - Discussions (DISCUSSIONS_DESIGN.md): one thread per subject on Discord and Telegram, the
contributions read back. The structure: open on both channels (soft-fail per channel), post + mirror,
sync Discord, route Telegram updates (topics, groups seen, /start), the page, the Data Ingest card."""
from __future__ import annotations

import datetime as _dt

import pytest
from fastapi.testclient import TestClient
from sqlalchemy.orm import sessionmaker

from app import models
from app.db import get_db
from app.main import app
from app.security import current_user
from app.services import app_settings, discord, discussion_sync, discussions, telegram
from tests.test_admin_integrations import _own_db  # noqa: F401 - the settings reader on the test DB (autouse)


@pytest.fixture
def mod(db):
    u = models.User(email="mod@local.test", display_name="Mod", role=models.ROLE_MODERATOR, status=models.APPROVED)
    db.add(u)
    db.commit()
    return u


def _client(engine, uid):
    Session = sessionmaker(bind=engine, autoflush=False, autocommit=False, future=True)

    def _db():
        s = Session()
        try:
            yield s
        finally:
            s.close()

    app.dependency_overrides[get_db] = _db
    app.dependency_overrides[current_user] = lambda s=__import__("fastapi").Depends(get_db): s.get(models.User, uid)
    return TestClient(app, follow_redirects=False)


@pytest.fixture
def fake_chats(db, mod, monkeypatch):
    """Both bots 'configured'; Discord and Telegram answered by fakes that record what was sent."""
    app_settings.set_many(db, mod, {"discord_bot_token": "t", "discord_channel_id": "777", "discord_guild_id": "999",
                                    "telegram_bot_token": "tt", "telegram_group_id": "-1001234567890"})
    sent = {"discord_threads": [], "discord_posts": [], "tg": []}
    monkeypatch.setattr(discord, "create_study_thread", lambda name, embed=None, **kw: (sent["discord_threads"].append((name, embed)) or "th1"))
    monkeypatch.setattr(discord, "post_thread_message", lambda tid, text, **kw: (sent["discord_posts"].append((tid, text) if not kw.get("reply_to") else (tid, text, kw["reply_to"])) or True))
    monkeypatch.setattr(discord, "fetch_thread_messages", lambda tid, limit=50: [
        {"id": "m1", "author_id": "u1", "author": "Alice", "content": "looks strong", "embed_text": "", "has_attach": False,
         "ts": "2026-01-05 10:00:00", "bot": False, "reply_to": None},
        {"id": "m0", "author_id": "bot", "author": "TradeHunter", "content": "", "embed_text": "opener", "has_attach": False,
         "ts": "2026-01-05 09:59:00", "bot": True, "reply_to": None}])

    def fake_api(method, data, timeout=None):
        sent["tg"].append((method, dict(data)))
        if method == "createForumTopic":
            return {"ok": True, "result": {"message_thread_id": 55, "name": data["name"]}}
        if method == "sendMessage":
            return {"ok": True, "result": {"message_id": 101}}
        return {"ok": True, "result": []}
    monkeypatch.setattr(telegram, "_api", fake_api)
    return sent


def test_open_post_sync_and_route(db, mod, fake_chats):
    d = discussions.open_discussion(db, kind="company", ref="nvda", title="NVDA after earnings", body="What now?", user=mod)
    assert d.kind == "company" and d.ref == "nvda" and d.status == "open"
    assert d.discord_thread_id == "th1" and d.discord_channel_id == "777"
    assert d.telegram_chat_id == "-1001234567890" and d.telegram_topic_id == "55" and not d.channel_errors
    assert fake_chats["discord_threads"][0][0] == "NVDA after earnings"
    assert fake_chats["tg"][0][0] == "createForumTopic" and fake_chats["tg"][1][0] == "sendMessage"
    assert fake_chats["tg"][1][1]["message_thread_id"] == "55" and "What now?" in fake_chats["tg"][1][1]["text"]
    assert d.n_contributions == 1 and db.query(models.Contribution).filter_by(discussion_id=d.id, is_opener=True).count() == 1
    assert discussions.links(d) == {"discord": "https://discord.com/channels/999/th1", "telegram": "https://t.me/c/1234567890/55"}
    assert discussions.subject_url("company", "nvda") == "/company-analysis?symbol=NVDA"
    assert discussions.for_subject(db, "company", "nvda").id == d.id

    # an app post is stored and mirrored into both chats as "Name: text"
    c = discussions.post(db, d, "I would wait for the gap to fill", mod)
    assert c.channel == "app" and c.external_id == f"app:{c.id}" and c.mirrored == {"discord": True, "telegram": "101"}
    assert fake_chats["discord_posts"][-1] == ("th1", "Mod: I would wait for the gap to fill")
    assert d.n_contributions == 2

    # the Discord sync stores the member's message, skips the bot's, and is idempotent
    assert discussions.sync_discord(db, d) == 1 and discussions.sync_discord(db, d) == 0
    assert d.n_contributions == 3 and d.last_synced_at is not None

    # a Telegram update in the topic is stored once; the bot's own, a service message and other chats are not
    upd = {"update_id": 1, "message": {"message_id": 7, "date": 1767610800, "message_thread_id": 55,
                                       "chat": {"id": -1001234567890, "type": "supergroup", "title": "TradeHunter", "is_forum": True},
                                       "from": {"id": 42, "first_name": "Bob", "last_name": "K", "is_bot": False},
                                       "text": "agree, wait", "reply_to_message": {"message_id": 55}}}
    r = discussions.route_telegram_update(db, upd)
    assert r["stored"] is True and r["chat"] == {"id": "-1001234567890", "title": "TradeHunter", "is_forum": True}
    assert discussions.route_telegram_update(db, upd)["stored"] is False
    bot_upd = {"update_id": 2, "message": {"message_id": 8, "date": 1795700001, "message_thread_id": 55,
                                           "chat": {"id": -1001234567890, "type": "supergroup"}, "from": {"id": 1, "is_bot": True}, "text": "Mod: x"}}
    assert discussions.route_telegram_update(db, bot_upd)["stored"] is False
    other = {"update_id": 3, "message": {"message_id": 9, "date": 1795700002, "message_thread_id": 99,
                                         "chat": {"id": -1001234567890, "type": "supergroup"}, "from": {"id": 42, "is_bot": False}, "text": "lost"}}
    assert discussions.route_telegram_update(db, other)["stored"] is False
    msgs = discussions.messages(db, d, me=mod)                        # time order: the chat messages are dated earlier
    assert [m["source"] for m in msgs] == ["discord", "telegram", "web", "web"] and msgs[2]["is_opener"]
    assert msgs[1]["author"] == "Bob K" and msgs[1]["text"] == "agree, wait" and msgs[3]["me"] is True
    bob = db.query(models.Contribution).filter_by(channel="telegram").one()
    assert bob.external_id == "7" and bob.author_external_id == "42" and bob.reply_to_external_id is None

    # /start in a private chat is answered with the chat id (the link-up handshake's first half)
    start = {"update_id": 4, "message": {"message_id": 1, "date": 1795700003, "chat": {"id": 5, "type": "private"},
                                         "from": {"id": 5, "first_name": "Kui", "is_bot": False}, "text": "/start"}}
    assert discussions.route_telegram_update(db, start)["start"] is True
    assert fake_chats["tg"][-1][1]["chat_id"] == "5" and "Your chat id is 5" in fake_chats["tg"][-1][1]["text"]

    discussions.close(db, d)
    assert d.status == "closed" and discussions.for_subject(db, "company", "nvda") is None
    assert discussions.for_subject(db, "company", "nvda", open_only=False).id == d.id


def test_the_relay_copies_a_reply_into_the_other_chat_when_the_admin_switch_is_on(db, mod, fake_chats):
    """v4.278 (user: "make it an optional setting by admin, if admin turn on the feature, then both discord and
    telegram message will be relayed"): off by default - a Telegram reply stays in Telegram; on - it is posted into
    the Discord thread as "Name (Telegram): text" and a Discord reply into the topic as "Name (Discord): text"."""
    d = discussions.open_discussion(db, kind="topic", ref="", title="Relay test", body=None, user=mod)
    n_posts, n_tg = len(fake_chats["discord_posts"]), len(fake_chats["tg"])
    upd = {"update_id": 20, "message": {"message_id": 70, "date": 1767610800, "message_thread_id": 55,
                                        "chat": {"id": -1001234567890, "type": "supergroup"},
                                        "from": {"id": 42, "first_name": "Bob", "is_bot": False}, "text": "from telegram"}}
    assert discussions.relay_on() is False
    assert discussions.route_telegram_update(db, upd)["stored"] is True
    assert len(fake_chats["discord_posts"]) == n_posts                                   # off: nothing relayed
    app_settings.set_many(db, mod, {"discussions_relay": "1"})
    assert discussions.relay_on() is True
    upd["update_id"], upd["message"]["message_id"], upd["message"]["text"] = 21, 71, "again, relayed"
    assert discussions.route_telegram_update(db, upd)["stored"] is True
    assert fake_chats["discord_posts"][-1] == ("th1", "Bob (Telegram): again, relayed")
    c = db.query(models.Contribution).filter_by(channel="telegram", external_id="71").one()
    assert c.mirrored == {"discord": True}
    assert discussions.sync_discord(db, d) == 1                                            # Alice's Discord reply
    assert fake_chats["tg"][-1][0] == "sendMessage" and fake_chats["tg"][-1][1]["text"] == "Alice (Discord): looks strong"
    assert fake_chats["tg"][-1][1]["message_thread_id"] == "55"
    assert db.query(models.Contribution).filter_by(channel="discord", external_id="m1").one().mirrored == {"telegram": "101"}
    assert discussions.sync_discord(db, d) == 0 and fake_chats["tg"][-1][1]["text"] == "Alice (Discord): looks strong"   # not re-sent


def test_a_channel_that_fails_is_recorded_in_words(db, mod, monkeypatch):
    app_settings.set_many(db, mod, {"telegram_bot_token": "tt", "telegram_group_id": "-100555"})

    def fake_api(method, data, timeout=None):
        raise telegram.TelegramError("HTTP 400 Bad Request: the chat is not a forum")
    monkeypatch.setattr(telegram, "_api", fake_api)
    d = discussions.open_discussion(db, kind="topic", ref="", title="Free topic", body=None, user=mod)
    assert d.telegram_topic_id is None and d.discord_thread_id is None
    assert "switch Topics on" in d.channel_errors["telegram"] and "no Discord bot token" in d.channel_errors["discord"]
    assert d.ref is None and discussions.links(d) == {"discord": None, "telegram": None}
    with pytest.raises(ValueError):
        discussions.open_discussion(db, kind="nope", ref="", title="x", body=None, user=mod)


def test_the_sync_poll_routes_updates_and_remembers_groups(db, mod, fake_chats, monkeypatch, tmp_path):
    d = discussions.open_discussion(db, kind="topic", ref="", title="Poll test", body=None, user=mod, channels=("telegram",))
    updates = [{"update_id": 10, "message": {"message_id": 70, "date": 1795700000, "message_thread_id": int(d.telegram_topic_id),
                                              "chat": {"id": -1001234567890, "type": "supergroup", "title": "TradeHunter", "is_forum": True},
                                              "from": {"id": 42, "first_name": "Bob", "is_bot": False}, "text": "from the poll"}},
               {"update_id": 11, "my_chat_member": {"chat": {"id": -100777, "type": "group", "title": "Another"}}}]
    monkeypatch.setattr(telegram, "get_updates", lambda offset, timeout=20: updates if not offset else [])
    monkeypatch.setattr(discussion_sync, "STATE_PATH", tmp_path / "s.json")
    monkeypatch.setattr(discussion_sync, "_started", True)          # status() answers from the live state
    Session = sessionmaker(bind=db.get_bind(), autoflush=False, autocommit=False, future=True)
    assert discussion_sync.poll_telegram_once(Session) == 1
    assert discussion_sync.poll_telegram_once(Session) == 0            # the offset moved on
    st = discussion_sync.status()
    tg = st["telegram"]
    assert tg["offset"] == 12 and tg["stored_total"] == 1 and tg["updates_total"] == 2
    assert [g["id"] for g in tg["seen_groups"]] == ["-100777", "-1001234567890"]
    threads, stored = discussion_sync.discord_pass(Session)
    assert threads == 0 and stored == 0                                 # this one has no Discord thread
    assert db.query(models.Contribution).filter_by(channel="telegram").count() == 1


def test_the_page_the_strip_and_the_health_card(engine, db, mod, user, fake_chats):
    try:
        c = _client(engine, mod.id)
        html = c.get("/discussions").text
        assert "Discussions" in html and "New discussion" in html and "No discussions" in html
        assert 'Discord ready' in html and 'Telegram ready' in html
        r = c.post("/discussions/new", data={"kind": "macro", "ref": "inflation", "title": "CPI week", "body": "the print",
                                               "ch_discord": "1", "ch_telegram": "1"})
        assert r.status_code == 303 and r.headers["location"].startswith("/discussions?id=")
        did = int(r.headers["location"].split("id=")[1].split("&")[0])
        html = c.get(f"/discussions?id={did}&status=all").text
        assert "CPI week" in html and 'href="/macro#inflation"' in html and "Open in Discord" in html and "Open in Telegram" in html
        assert "opener" in html and "the print" in html
        frag = c.post(f"/discussions/{did}/post", data={"body": "my view"}, headers={"HX-Request": "true"}).text
        # v4.288: the fragment is the chat window's shell + its boot JSON (the messages inside), no HTMX self-poll
        assert "my view" in frag and 'data-did="%d"' % did in frag and 'id="dsc-boot-%d"' % did in frag
        assert 'hx-get="/discussions/%d/chat"' % did not in frag
        # v4.303: the chat no longer reads Discord inline (the sync thread does, or a background poke once it runs)
        assert "looks strong" not in c.get(f"/discussions/{did}/chat").text
        assert discussions.sync_discord(db, db.get(models.Discussion, did)) == 1
        assert "looks strong" in c.get(f"/discussions/{did}/chat").text
        # v4.303: a thread is picked without a page reload - the pane fragment, pushed as the page URL
        page = c.get(f"/discussions?id={did}&status=all").text
        assert 'hx-get="/discussions/%d/pane?kind=&status=all"' % did in page and 'hx-target="#dsc-pane"' in page
        assert 'id="dsc-pane"' in page
        pane = c.get(f"/discussions/{did}/pane", params={"status": "all"}).text
        assert "CPI week" in pane and 'id="dsc-boot-%d"' % did in pane and "<html" not in pane
        assert c.post(f"/discussions/{did}/close").status_code == 303
        assert "This discussion is closed" in c.get(f"/discussions/{did}/chat").text
        health = c.get("/discussions/health").text
        assert "Discussions" not in health or "sync" in health
        assert "group id -1001234567890" in health
        # a member sees no New discussion form and cannot open one
        app.dependency_overrides.clear()
        m = _client(engine, user.id)
        assert "New discussion" not in m.get("/discussions").text
        assert m.post("/discussions/new", data={"title": "x"}).status_code in (401, 403)
    finally:
        app.dependency_overrides.clear()


def test_the_study_chat_reads_through_the_discussion(engine, db, mod, fake_chats):
    s = models.Setup(symbol="NVDA", title="Breakout", created_by=mod.id)
    db.add(s)
    db.commit()
    try:
        c = _client(engine, mod.id)
        html = c.get(f"/studies/{s.id}/chat").text
        assert "Open the discussion in Discord / Telegram" in html
        assert c.post(f"/studies/{s.id}/discord-thread").status_code == 303
        d = discussions.for_subject(db, "setup", str(s.id))
        assert d is not None and d.discord_thread_id == "th1" and d.telegram_topic_id == "55"
        discussions.sync_discord(db, d)                                        # v4.303: no inline read any more
        html = c.get(f"/studies/{s.id}/chat").text
        assert "Reply in Discord" in html and "Reply in Telegram" in html and "looks strong" in html
        frag = c.post(f"/studies/{s.id}/comment", data={"body": "noted"}, headers={"HX-Request": "true"}).text
        assert "noted" in frag and fake_chats["discord_posts"][-1][1] == "Mod: noted"
        assert db.query(models.Comment).count() == 0                            # mirrored, not a legacy comment
    finally:
        app.dependency_overrides.clear()


# ───────────────────────── v4.288: the chat window's backend ─────────────────────────

def test_messages_api_replies_photos_and_edits(db, engine, mod, fake_chats, monkeypatch, tmp_path):  # noqa: F811
    """v4.288 (user: "telegram-web style windows for discussion including its function"): the JSON feed with
    ``after``, an app reply mirrored as a reply into the chats, a Telegram photo kept as a file and served, a
    Telegram edit applied, the chat list's preview."""
    from app.routes import discussions as droutes

    monkeypatch.setattr(discussions, "MEDIA_DIR", tmp_path / "media")
    d = discussions.open_discussion(db, kind="topic", ref=None, title="Chat test", body="Opening words", user=mod,
                                    channels=("discord", "telegram"))
    # a Telegram message with a photo, then a reply to it from Telegram, then an edit of the first
    monkeypatch.setattr(telegram, "download_file", lambda fid, **kw: b"\xff\xd8jpegbytes" if fid == "big" else None)
    import time as _time
    now_ts = int(_time.time())
    opener = db.query(models.Contribution).filter_by(discussion_id=d.id, is_opener=True).one()
    opener.posted_at = opener.posted_at - __import__("datetime").timedelta(minutes=10)   # the opener first, then
    db.commit()                                                                           # Telegram, then the app post
    upd = {"update_id": 1, "message": {"message_id": 501, "message_thread_id": "55", "date": now_ts - 120,
                                       "chat": {"id": -1001234567890, "type": "supergroup", "title": "TH"},
                                       "from": {"id": 7, "first_name": "Bob"}, "caption": "my chart",
                                       "photo": [{"file_id": "small", "file_size": 100, "width": 90}, {"file_id": "big", "file_size": 9000, "width": 800}]}}
    assert discussions.route_telegram_update(db, upd)["stored"] is True
    c_photo = db.query(models.Contribution).filter_by(channel="telegram", external_id="501").one()
    assert c_photo.media and (tmp_path / "media" / c_photo.media).read_bytes().startswith(b"\xff\xd8") and c_photo.text == "my chart"
    upd2 = {"update_id": 2, "message": {"message_id": 502, "message_thread_id": "55", "date": now_ts - 60,
                                        "chat": {"id": -1001234567890, "type": "supergroup"}, "from": {"id": 8, "first_name": "Ann"},
                                        "text": "nice one", "reply_to_message": {"message_id": 501}}}
    assert discussions.route_telegram_update(db, upd2)["stored"] is True
    upd3 = {"update_id": 3, "edited_message": {"message_id": 501, "message_thread_id": "55", "edit_date": now_ts - 30,
                                               "chat": {"id": -1001234567890, "type": "supergroup"}, "from": {"id": 7, "first_name": "Bob"},
                                               "caption": "my chart (edited)"}}
    out = discussions.route_telegram_update(db, upd3)
    assert out["edited"] is True and out["stored"] is False
    db.expire_all()
    c_photo = db.get(models.Contribution, c_photo.id)
    assert c_photo.text == "my chart (edited)" and c_photo.edited_at is not None
    # the feed
    msgs = discussions.messages(db, d, me=mod)
    assert [m["source"] for m in msgs] == ["web", "telegram", "telegram"] and msgs[0]["is_opener"]
    ph = next(m for m in msgs if m["id"] == c_photo.id)
    assert ph["photo"] == "/discussions/media/" + c_photo.media and ph["edited"] is True and ph["author_key"] == "telegram:7"
    rep = msgs[-1]
    assert rep["reply"] == {"id": c_photo.id, "author": "Bob", "excerpt": "my chart (edited)"} and rep["me"] is False
    assert set(msgs[0]) >= {"id", "author", "author_key", "me", "text", "ts_iso", "channel", "source", "is_opener", "edited", "reply", "photo"}
    assert [m["id"] for m in discussions.messages(db, d, me=mod, after=c_photo.id)] == [rep["id"]]
    # an app reply to the Telegram photo: mirrored as a REPLY (Telegram's message id; Discord: none, it was never there)
    c = discussions.post(db, d, "agreed", mod, reply_to=c_photo.id)
    assert c.reply_to_external_id == "501"
    tg_last = [x for x in fake_chats["tg"] if x[0] == "sendMessage"][-1][1]
    assert tg_last.get("reply_to_message_id") == "501"
    assert fake_chats["discord_posts"][-1] == ("th1", "Mod: agreed")
    me_msg = discussions.messages(db, d, me=mod)[-1]
    assert me_msg["me"] is True and me_msg["reply"]["id"] == c_photo.id and me_msg["author_key"] == "u%d" % mod.id
    # the chat list's preview
    assert discussions.last_message(db, d).id == c.id
    # over HTTP
    cl = _client(engine, mod.id)
    try:
        r = cl.get(f"/discussions/{d.id}/messages")
        assert r.status_code == 200
        j = r.json()
        assert j["ok"] and j["did"] == d.id and j["status"] == "open" and j["title"] == "Chat test" and j["me"]["id"] == mod.id
        assert j["n"] == 4 and j["last_id"] == c.id and j["messages"][-1]["text"] == "agreed"
        j2 = cl.get(f"/discussions/{d.id}/messages", params={"after": c_photo.id}).json()
        assert [m["id"] for m in j2["messages"]] == [rep["id"], c.id] and j2["last_id"] == c.id
        j3 = cl.get(f"/discussions/{d.id}/messages", params={"after": c.id}).json()
        assert j3["n"] == 0 and j3["last_id"] == c.id
        assert cl.get("/discussions/999999/messages").status_code == 404
        # a JSON post with a reply
        r = cl.post(f"/discussions/{d.id}/post", json={"body": "from the window", "reply_to": rep["id"]})
        assert r.status_code == 200 and r.json()["ok"]
        m = r.json()["message"]
        assert m["text"] == "from the window" and m["me"] is True and m["reply"]["id"] == rep["id"] and m["source"] == "web"
        assert cl.post(f"/discussions/{d.id}/post", json={"body": "   "}).status_code == 400
        assert cl.post(f"/discussions/{d.id}/post", content=b"{bad", headers={"Content-Type": "application/json"}).status_code == 400
        # the photo is served to a member; a name that is not ours is refused
        r = cl.get("/discussions/media/" + c_photo.media)
        assert r.status_code == 200 and r.content.startswith(b"\xff\xd8")
        assert cl.get("/discussions/media/..%2F..%2Fsecret.jpg").status_code in (404, 422)
        assert cl.get("/discussions/media/nope.jpg").status_code == 404
        # the form post still answers the fragment
        r = cl.post(f"/discussions/{d.id}/post", data={"body": "old style"}, headers={"HX-Request": "true"})
        assert r.status_code == 200 and "old style" in r.text
        # closed: the JSON post is refused
        discussions.close(db, d)
        assert cl.post(f"/discussions/{d.id}/post", json={"body": "late"}).status_code == 409
        assert cl.get(f"/discussions/{d.id}/messages").json()["status"] == "closed"
        # the Discussions page carries the chat list's preview
        r = cl.get("/discussions", params={"status": "all"})
        assert r.status_code == 200
    finally:
        cl.app.dependency_overrides.clear()
    assert discussions.media_path("tg_1_2.jpg") is not None and discussions.media_path("../x.jpg") is None
    assert discussions.media_url(None) is None and discussions.media_url("bad name") is None
    assert droutes._me(mod) == {"id": mod.id, "name": discussions._name(mod)}


def _soon(minutes: int) -> str:
    """A Discord timestamp a few minutes from now: the synced messages must sort AFTER the opener (posted
    at "now"), and a fixed "2026-12-01 06:00" only did so until that morning."""
    return (_dt.datetime.now(_dt.timezone.utc) + _dt.timedelta(minutes=minutes)).strftime("%Y-%m-%d %H:%M:%S")


def test_an_admin_deletes_a_thread_and_an_option_discussion_has_a_chart_button(db, mod, fake_chats, monkeypatch, engine):  # noqa: F811
    """v4.302 (the user: "admin can delete a thread"; "we need a button to open the chart of the setup in new window")."""
    deleted = []
    monkeypatch.setattr(discord, "delete_thread", lambda tid: (deleted.append(tid) or True))
    s = models.OptionStudy(symbol="NVDA", expiry="2027-01-15", right="C", strike=200.0, spot=152.55, entry=152.55,
                           target=170.0, worst=140.0, mode="expiry", created_by=mod.id)
    db.add(s)
    db.commit()
    d = discussions.open_discussion(db, kind="option", ref=str(s.id), title="NVDA 200C", body="x", user=mod,
                                    channels=("discord", "telegram"))
    s.discussion_id = d.id
    db.commit()
    admin = models.User(email="root@local.test", display_name="Root", role=models.ROLE_ADMIN, status=models.APPROVED,
                        created_at=_dt.datetime(2026, 1, 2, tzinfo=_dt.timezone.utc))
    db.add(admin)
    db.commit()
    did, sid, mod_id, admin_id = d.id, s.id, mod.id, admin.id
    # the moderator sees the Chart button (the setup's prices in the window's query) but no delete entry
    c = _client(engine, mod_id)
    try:
        page = c.get("/discussions", params={"id": did}).text
        assert "Chart &#8599;" in page                                        # the URL is JSON in onclick: & is &
        assert r"/options/finder-chart?symbol=NVDA\u0026setup=%d\u0026entry=152.55\u0026target=170.00\u0026worst=140.00" % sid in page
        assert "Delete the thread" not in page
        assert c.post("/discussions/%d/delete" % did, follow_redirects=False).status_code == 403
        # the window itself draws the preset
        w = c.get("/options/finder-chart", params={"symbol": "NVDA", "setup": str(sid), "entry": "152.55", "target": "170", "worst": "140"}).text
        assert '"entry": 152.55' in w and '"setup": "%d"' % sid in w and "S.fixed" in w
    finally:
        c.app.dependency_overrides.clear()
    # the admin deletes it: the row, its messages, the Discord thread and the Telegram topic go; the setup stays
    c = _client(engine, admin_id)
    try:
        page = c.get("/discussions", params={"id": did}).text
        assert "Delete the thread" in page and 'action="/discussions/%d/delete"' % did in page
        r = c.post("/discussions/%d/delete" % did, follow_redirects=False)
        assert r.status_code == 303 and r.headers["location"] == "/discussions?status=all"
    finally:
        c.app.dependency_overrides.clear()
    db.expunge_all()
    assert db.get(models.Discussion, did) is None
    assert db.query(models.Contribution).filter_by(discussion_id=did).count() == 0
    assert db.get(models.OptionStudy, sid).discussion_id is None
    assert deleted == ["th1"]
    assert fake_chats["tg"][-1][0] == "deleteForumTopic" and fake_chats["tg"][-1][1]["message_thread_id"] == 55


def test_a_post_is_answered_first_and_mirrored_after_when_a_scheduler_is_given(db, mod, fake_chats):  # noqa: F811
    """v4.303: with ``background`` the post is stored and returned before the chats are written."""
    d = discussions.open_discussion(db, kind="topic", ref=None, title="Speed", body="x", user=mod, channels=("discord", "telegram"))
    n_posts, n_tg = len(fake_chats["discord_posts"]), len(fake_chats["tg"])
    scheduled = []
    c = discussions.post(db, d, "quick one", mod, background=lambda fn, *a: scheduled.append((fn, a)))
    assert c is not None and c.mirrored is None and len(fake_chats["discord_posts"]) == n_posts   # nothing sent yet
    assert len(scheduled) == 1 and scheduled[0][0] is discussions.mirror_app_post_bg and scheduled[0][1][0] == c.id
    discussions.mirror_app_post(db, c.id, None, None)                                              # what the task does
    db.expire_all()
    assert fake_chats["discord_posts"][-1] == ("th1", "Mod: quick one") and fake_chats["tg"][-1][0] == "sendMessage"
    assert db.get(models.Contribution, c.id).mirrored == {"discord": True, "telegram": "101"}
    assert len(fake_chats["tg"]) == n_tg + 1
    # without the sync thread the route mirrors inline, so a test sees the copies at once
    assert discussions.poke_sync(d) is False


def test_discord_sync_keeps_an_image_attachment(db, mod, fake_chats, monkeypatch, tmp_path):  # noqa: F811
    monkeypatch.setattr(discussions, "MEDIA_DIR", tmp_path / "media")
    monkeypatch.setattr(discord, "fetch_attachment", lambda url, **kw: b"\x89PNGbytes" if "cdn" in url else None)
    monkeypatch.setattr(discord, "fetch_thread_messages", lambda tid, limit=50: [
        {"id": "m9", "author_id": "u9", "author": "Cy", "content": "", "embed_text": "", "has_attach": True, "bot": False,
         "attachments": [{"url": "https://cdn.discordapp.com/a.png", "content_type": "image/png", "filename": "a.png"}],
         "ts": _soon(1), "reply_to": None},   # after the opener, whatever the clock says
        {"id": "m10", "author_id": "u9", "author": "Cy", "content": "see above", "embed_text": "", "has_attach": False, "bot": False,
         "attachments": [], "ts": _soon(2), "reply_to": "m9"}])
    d = discussions.open_discussion(db, kind="topic", ref=None, title="Pics", body="x", user=mod, channels=("discord",))
    assert discussions.sync_discord(db, d) == 2
    c = db.query(models.Contribution).filter_by(channel="discord", external_id="m9").one()
    assert c.media and c.media.endswith(".png") and c.text == "(photo)" and (tmp_path / "media" / c.media).read_bytes().startswith(b"\x89PNG")
    msgs = discussions.messages(db, d, me=mod)
    assert msgs[-1]["reply"]["id"] == c.id and msgs[-2]["photo"].endswith(c.media)
    assert discussions.sync_discord(db, d) == 0                                     # a second read stores nothing again
