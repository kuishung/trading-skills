"""v4.288 - the Discussions chat window in the style of Telegram Web: the fragment's shell + boot JSON
(_discussion_chat.html), the two-pane Discussions page, and /static/chat.js (window.THChat)."""
from __future__ import annotations

import json
import re
from types import SimpleNamespace

from fastapi.testclient import TestClient

from app import models
from app.main import app
from app.routes import discussions as droutes
from app.services import discussions
from tests.test_discussions import _client, mod  # noqa: F401 - the moderator fixture


def _msg(i, text, *, me=False, author="Alice", reply=None, photo=None, src="telegram"):
    return {"id": i, "author": author, "author_key": "k-" + author, "me": me, "text": text,
            "ts_iso": "2026-12-01T06:50:%02dZ" % i, "channel": "app" if src == "web" else src, "source": src,
            "is_opener": i == 1, "edited": False, "reply": reply, "photo": photo}


def _render(**ctx):
    tpl = droutes.templates.env.get_template("_discussion_chat.html")
    base = {"links": {}, "can_moderate": False, "user": SimpleNamespace(id=7, display_name="Mod", email="m@x"),
            "me": {"id": 7, "name": "Mod"}, "messages": []}
    base.update(ctx)
    return tpl.render(**base)


def _boot(html, did):
    m = re.search(r'<script type="application/json" id="dsc-boot-%d">(.*?)</script>' % did, html, re.S)
    assert m, "the boot JSON is missing"
    return json.loads(m.group(1))


def test_the_fragment_renders_the_window_shell_and_the_boot_json():
    d = SimpleNamespace(id=42, title="CPI week", status="open", kind="macro")
    msgs = [_msg(1, "the print"), _msg(2, "my view </script><b>x</b>", me=True, src="web",
                                         reply={"id": 1, "author": "Alice", "excerpt": "the print"}),
            _msg(3, "", photo="/discussions/media/a.jpg")]
    html = _render(d=d, messages=msgs, links={"discord": "https://discord.com/channels/1/2", "telegram": "https://t.me/c/1/55"})
    assert 'id="thchat-42"' in html and 'data-did="42"' in html
    assert 'data-role="list"' in html and 'data-role="input"' in html and 'data-role="send"' in html
    assert 'data-role="replybar"' in html and 'data-role="down"' in html
    assert re.search(r"/static/chat\.js\?v=[\w.\-]+", html)
    assert "THChat.mount" in html and "window.__thChatLoad" in html
    assert 'hx-trigger="load delay:15s"' not in html                       # the old 15 s self-poll is gone
    assert "Open in Discord" in html and "Open in Telegram" in html
    assert "Attachments are not sent from the web app" in html
    assert "</script><b>" not in html                                       # tojson escapes the payload
    boot = _boot(html, 42)
    assert boot["did"] == 42 and boot["status"] == "open" and boot["me"] == {"id": 7, "name": "Mod"}
    assert [m["id"] for m in boot["messages"]] == [1, 2, 3]
    assert boot["messages"][1]["reply"]["id"] == 1 and boot["messages"][2]["photo"] == "/discussions/media/a.jpg"
    assert boot["links"]["telegram"] == "https://t.me/c/1/55"
    # an open discussion: the composer shows, the closed bar is hidden
    assert re.search(r'data-role="closed"[^>]*style="display:none"', html)
    assert not re.search(r'data-role="composer"[^>]*style="display:none"', html)


def test_the_fragment_closed_and_empty_states():
    d = SimpleNamespace(id=5, title="t", status="closed", kind="topic")
    html = _render(d=d, messages=[], me=None)
    assert "This discussion is closed" in html
    assert re.search(r'data-role="composer"[^>]*style="display:none"', html)
    assert "No contributions yet" in html and not re.search(r'data-role="empty"[^>]*style="display:none"', html)
    boot = _boot(html, 5)
    assert boot["status"] == "closed" and boot["messages"] == []
    assert boot["me"]["id"] == 7 and boot["me"]["name"] == "Mod"            # no `me` in the context: from the user
    assert _render(d=None).strip() == ""                                    # the {% if d %} guard


def test_the_page_has_the_two_panes_and_the_row_attributes(engine, db, mod, monkeypatch):  # noqa: F811
    try:
        d = discussions.open_discussion(db, kind="topic", ref="", title="Rates talk", body="where next?", user=mod,
                                        channels=())
        c = _client(engine, mod.id)
        html = c.get(f"/discussions?id={d.id}&status=all").text
        assert 'id="dsc-list"' in html and 'id="dscbox"' in html and 'id="thchat-%d"' % d.id in html
        assert 'data-did="%d"' % d.id in html and "data-last-id=" in html
        assert "Rates talk" in html and "New discussion" in html and "dsl-row" in html
        assert "th.chat.seen." in html and "thchat:message" in html          # the list's unread dot + live preview
        assert "where next?" in html                                          # the opener, in the boot JSON
        assert "Close the discussion" in html                                 # the moderator's ⋮ menu
        app.dependency_overrides.clear()
        # the row attributes the backend adds (last message preview) are drawn when present
        row = SimpleNamespace(id=9, title="T", kind="company", ref="nvda", status="open", last_text="hello\nthere",
                              last_author="Bob", last_at_iso="2026-12-01T06:00:00Z", last_id=77, n_contributions=3,
                              channel_errors=None, last_activity_at=None)
        tpl = droutes.templates.env.get_template("discussions.html")
        out = tpl.render(request=SimpleNamespace(url=SimpleNamespace(path="/discussions"), query_params={}, cookies={}),
                         user=SimpleNamespace(can_moderate=False, is_admin=False, id=1, email="a@b", display_name="A",
                                              role="member"),
                         rows=[row], sel=None, kind="", status="open", kinds=[], kind_labels=discussions.KIND_LABELS,
                         statuses=("open", "closed", "all"), links_of=discussions.links,
                         subject_url_of=discussions.subject_url, discord_ready=False, telegram_ready=False,
                         telegram_token=False, relay_on=False, chat={})
        assert 'data-last-id="77"' in out and 'data-utc="2026-12-01T06:00:00Z"' in out
        assert "Bob:" in out and "hello there" in out and ">NVDA<" in out
    finally:
        app.dependency_overrides.clear()


def test_chat_js_serves_and_holds_the_behaviour():
    c = TestClient(app)
    r = c.get("/static/chat.js")
    assert r.status_code == 200
    js = r.text
    assert "window.THChat" in js and "mount: function (root, opts)" in js
    for col in ("#e17076", "#7bc862", "#e5ca77", "#65aadd", "#a695e7", "#ee7aae", "#6ec9cb", "#faa774"):
        assert col in js
    assert "'/discussions/' + did + '/messages?after='" in js
    assert "'/discussions/' + did + '/post'" in js and "reply_to" in js
    assert "th.chat.seen." in js and "Unread messages" in js
    assert "e.key === 'Enter' && !e.shiftKey" in js                        # Enter sends, Shift+Enter a new line
    assert "document.visibilityState" in js                                 # the poll pauses in a hidden tab
    assert "Today" in js and "Yesterday" in js
    assert "not sent - retry" in js
