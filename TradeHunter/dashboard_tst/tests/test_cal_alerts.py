"""v4.304 (CALENDAR_ALERTS_DESIGN.md §3-§4, §7): the calendar alerts - the day, the words of the digests, one
pass of sends (shared topics / channels + a member's private digest), the no-repeat rule, the admin card's
fields and the Data Ingest fragment."""
from __future__ import annotations

import datetime as _dt

import pytest
from fastapi import Depends
from fastapi.testclient import TestClient
from sqlalchemy.orm import sessionmaker

from app import models
from app.db import get_db
from app.main import app
from app.security import current_user
from app.services import app_settings, cal_alerts, calendars, discord, member_links, telegram

UTC = _dt.timezone.utc
DAY = _dt.date(2026, 12, 2)            # a Wednesday


@pytest.fixture
def admin(db):
    u = models.User(email="admin@local.test", display_name="Admin", role=models.ROLE_ADMIN, status=models.APPROVED)
    db.add(u)
    db.commit()
    return u


@pytest.fixture(autouse=True)
def _own_db(engine, monkeypatch, tmp_path):
    Session = sessionmaker(bind=engine, autoflush=False, autocommit=False, future=True)
    monkeypatch.setattr("app.db.SessionLocal", Session)
    monkeypatch.setattr(cal_alerts, "STATE_PATH", tmp_path / "cal_alerts.json")
    app_settings.clear_cache()
    yield
    app_settings.clear_cache()


def _sub(db, user, kind, key):
    db.add(models.CalSubscription(user_id=user.id, kind=kind, key=key))
    db.commit()


ECON = [
    {"title": "Fed Interest Rate Decision", "when": _dt.datetime(2026, 12, 2, 19, 0), "forecast": "3.75%", "previous": "4%"},
    {"title": "Inflation Rate YoY", "when": _dt.datetime(2026, 12, 2, 13, 30), "forecast": "2.9%", "previous": "3.0%"},
    {"title": "Initial Jobless Claims", "when": _dt.datetime(2026, 12, 2, 13, 30), "forecast": "220K", "previous": "215K"},
]
EARN = [
    {"symbol": "NVDA", "name": "NVIDIA", "when": "post", "when_label": "After close", "eps_forecast": "1.02"},
    {"symbol": "AAPL", "name": "Apple", "when": "pre", "when_label": "Before open", "eps_forecast": None},
    {"symbol": "XYZ", "name": "Other", "when": "tbd", "when_label": "Time TBD", "eps_forecast": "0.10"},
]


@pytest.fixture
def wired(monkeypatch, db, admin):
    """The feeds faked, the senders recorded, the six settings + the group saved."""
    monkeypatch.setattr(calendars, "economic_events", lambda s, e, codes=("US",), min_importance=0: list(ECON))
    monkeypatch.setattr(calendars, "earnings_for", lambda day: list(EARN))
    calls: list[tuple] = []
    monkeypatch.setattr(telegram, "configured", lambda: True)
    monkeypatch.setattr(telegram, "send_message",
                        lambda html, *, chat_id, thread_id=None, reply_to=None: calls.append(("tg_topic", chat_id, str(thread_id), html)) or {})
    monkeypatch.setattr(telegram, "send", lambda html, *, chat_id=None: (calls.append(("tg_dm", chat_id, None, html)), (True, ""))[1])
    monkeypatch.setattr(discord, "bot_configured", lambda: True)
    monkeypatch.setattr(discord, "post_channel_message", lambda cid, text: calls.append(("dc_channel", cid, None, text)) or True)
    monkeypatch.setattr(discord, "send_dm", lambda uid, text: (calls.append(("dc_dm", uid, None, text)), (True, ""))[1])
    app_settings.set_many(db, admin, {"telegram_group_id": "-100777", "cal_alerts_on": "1", "cal_alerts_time": "20:00",
                                      "cal_alerts_tg_macro_topic": "11", "cal_alerts_tg_earn_topic": "12",
                                      "cal_alerts_dc_macro_channel": "901", "cal_alerts_dc_earn_channel": "902"})
    return calls


def test_market_day_before_and_after_the_close_and_over_a_weekend():
    # 20:00 MYT = 12:00 UTC = 07:00 ET (winter): the same date
    assert cal_alerts.market_day(_dt.datetime(2026, 12, 2, 12, 0, tzinfo=UTC)) == DAY
    # 21:30 UTC = 16:30 ET: past the close -> the next weekday
    assert cal_alerts.market_day(_dt.datetime(2026, 12, 2, 21, 30, tzinfo=UTC)) == _dt.date(2026, 12, 3)
    # Friday 17:00 ET -> Monday; Saturday morning -> Monday
    assert cal_alerts.market_day(_dt.datetime(2026, 12, 4, 22, 0, tzinfo=UTC)) == _dt.date(2026, 12, 7)
    assert cal_alerts.market_day(_dt.datetime(2026, 12, 5, 14, 0, tzinfo=UTC)) == _dt.date(2026, 12, 7)
    # the send window: Sunday 20:00 MYT is > 24 h before Monday's open -> not due; Monday 20:00 MYT is
    assert not cal_alerts._within_a_day(_dt.datetime(2026, 12, 6, 12, 0, tzinfo=UTC))
    assert cal_alerts._within_a_day(_dt.datetime(2026, 12, 7, 12, 0, tzinfo=UTC))
    assert cal_alerts.parse_time("20:00") == (20, 0) and cal_alerts.parse_time("25:00") is None
    assert cal_alerts.parse_time("8:00") is None and cal_alerts.parse_time("x") is None


def test_the_words_of_a_macro_and_an_earnings_digest():
    rows = [ECON[1], ECON[0]]
    html, text = cal_alerts.words_macro(rows, DAY)
    assert html.startswith("<b>Macro Events · Wed 2 Dec 2026</b>")
    assert "08:30 ET (21:30 MYT) · Inflation Rate YoY · forecast 2.9% · prior 3.0%" in html
    assert "14:00 ET (03:00 MYT) · Fed Interest Rate Decision" in text and text.startswith("**Macro Events")
    html, text = cal_alerts.words_earnings(EARN, DAY)
    assert "NVDA · after the close · EPS est 1.02" in html
    assert "AAPL · before the open" in text and "AAPL · before the open · EPS" not in text     # a missing figure is left out
    # summer time: 08:30 EDT = 20:30 MYT; an ISO string works too
    assert cal_alerts.time_words({"when": "2026-07-15T12:30:00Z"}) == "08:30 ET (20:30 MYT)"
    assert "&lt;b&gt;" in cal_alerts.words_macro([{"title": "<b>", "when": None}], DAY)[0]     # escaped


def test_build_macro_keeps_the_macro_set_sorted_by_time(monkeypatch):
    monkeypatch.setattr(calendars, "economic_events", lambda s, e, codes=("US",), min_importance=0: list(ECON))
    assert [e["title"] for e in cal_alerts.build_macro(DAY)] == ["Inflation Rate YoY", "Fed Interest Rate Decision"]
    monkeypatch.setattr(calendars, "earnings_for", lambda day: list(EARN))
    assert [r["symbol"] for r in cal_alerts.build_earnings(DAY, {"nvda", "XYZ"})] == ["NVDA", "XYZ"]
    assert cal_alerts.build_earnings(DAY, set()) == []


def test_a_pass_sends_the_shared_and_private_digests_once(db, admin, user, wired):
    calls = wired
    _sub(db, user, "earn", "NVDA")
    _sub(db, admin, "earn", "AAPL")
    member_links.write(db, user, telegram_chat_id="555", channels=["telegram"])

    res = cal_alerts.run_once(db, force=True, now=_dt.datetime(2026, 12, 2, 12, 0, tzinfo=UTC))
    assert res["ran"] and res["day"] == "2026-12-02" and res["errors"] == 0
    assert res["sent"] == 5 and res["members"] == 1          # macro tg+dc, earn tg+dc, the member's telegram
    tg = [c for c in calls if c[0] == "tg_topic"]
    assert [(c[1], c[2]) for c in tg] == [("-100777", "11"), ("-100777", "12")]
    assert "Inflation Rate YoY" in tg[0][3] and "Initial Jobless Claims" not in tg[0][3]
    assert "NVDA" in tg[1][3] and "AAPL" in tg[1][3] and "XYZ" not in tg[1][3]       # the union of subscriptions
    dc = [c for c in calls if c[0] == "dc_channel"]
    assert [c[1] for c in dc] == ["901", "902"]
    dm = [c for c in calls if c[0] == "tg_dm"]
    assert len(dm) == 1 and dm[0][1] == "555" and "NVDA" in dm[0][3] and "AAPL" not in dm[0][3]
    assert not [c for c in calls if c[0] == "dc_dm"]                                # the member ticked Telegram only
    rows = {r.key: r for r in db.query(models.CalAlertSend)}
    assert set(rows) == {"2026-12-02:macro:telegram:0", "2026-12-02:macro:discord:0", "2026-12-02:earn:telegram:0",
                         "2026-12-02:earn:discord:0", f"2026-12-02:member:telegram:{user.id}"}
    assert all(r.status == "sent" for r in rows.values())

    # the no-repeat rule: the clock's own pass (not forced) after the send time sends nothing again
    calls.clear()
    again = cal_alerts.run_once(db, now=_dt.datetime(2026, 12, 2, 12, 30, tzinfo=UTC))
    assert again["ran"] and again["sent"] == 0 and again["repeats"] == 5 and calls == []


def test_the_clock_and_the_switch_and_skips(db, admin, user, wired, monkeypatch):
    calls = wired
    # before 20:00 MYT: not yet
    assert cal_alerts.run_once(db, now=_dt.datetime(2026, 12, 2, 11, 0, tzinfo=UTC))["reason"] == "not yet"
    app_settings.set_many(db, admin, {"cal_alerts_on": ""})
    assert cal_alerts.run_once(db, now=_dt.datetime(2026, 12, 2, 12, 0, tzinfo=UTC))["reason"] == "off"
    assert calls == []
    # on, no earnings subscriptions and no Discord earnings channel: skipped rows, and a failing Telegram send
    app_settings.set_many(db, admin, {"cal_alerts_on": "1", "cal_alerts_dc_earn_channel": ""})

    def boom(html, *, chat_id, thread_id=None, reply_to=None):
        raise telegram.TelegramError("Bad Request: message thread not found")
    monkeypatch.setattr(telegram, "send_message", boom)
    res = cal_alerts.run_once(db, now=_dt.datetime(2026, 12, 2, 12, 0, tzinfo=UTC))
    assert res["sent"] == 1 and res["errors"] == 1 and res["skipped"] == 2
    rows = {r.key: r for r in db.query(models.CalAlertSend)}
    assert rows["2026-12-02:macro:telegram:0"].status == "error" and "thread not found" in rows["2026-12-02:macro:telegram:0"].error
    assert rows["2026-12-02:earn:telegram:0"].error == "no subscribed tickers"          # v4.305: the reason names why
    assert "thread not found" in cal_alerts.summary_words(res)
    assert "skipped 2 (no subscribed tickers x2)" in cal_alerts.summary_words(res)


def test_a_test_message_reaches_every_configured_destination_and_says_what_is_missing(db, admin, wired):
    """v4.305 (the user: "Send now - sent 0, errors 0, skipped 4 · 0 members. i press send"): the plumbing checked
    without waiting for a day with something due."""
    calls = wired
    app_settings.set_many(db, admin, {"cal_alerts_dc_earn_channel": ""})
    res = cal_alerts.send_test(db, by="Admin", now=_dt.datetime(2026, 12, 3, 12, 0, tzinfo=UTC))
    assert [(r["dest"], r["ok"]) for r in res] == [("Telegram Macro Events topic", True), ("Telegram Earnings topic", True),
                                                   ("Discord Macro Events channel", True), ("Discord Earnings channel", False)]
    assert res[-1]["why"] == "no Discord channel id"
    assert [c[:3] for c in calls] == [("tg_topic", "-100777", "11"), ("tg_topic", "-100777", "12"), ("dc_channel", "901", None)]
    assert "test message from Admin at 2026-12-03 20:00 MYT" in calls[0][3]
    assert db.query(models.CalAlertSend).count() == 0                                  # a test is never a digest
    words = cal_alerts.test_words(res)
    assert words.startswith("Test - Telegram Macro Events topic: sent") and words.endswith("Discord Earnings channel: no Discord channel id")


def test_the_card_saves_the_six_settings_and_checks_the_time(engine, db, admin, monkeypatch):
    Session = sessionmaker(bind=engine, autoflush=False, autocommit=False, future=True)

    def _db():
        s = Session()
        try:
            yield s
        finally:
            s.close()

    app.dependency_overrides[get_db] = _db
    app.dependency_overrides[current_user] = lambda s=Depends(get_db): s.get(models.User, admin.id)
    try:
        c = TestClient(app, follow_redirects=False)
        html = c.get("/admin/integrations").text
        for needle in ("Calendar alerts", 'name="cal_alerts_on"', 'name="cal_alerts_time"', 'name="cal_alerts_tg_macro_topic"',
                       'name="cal_alerts_dc_earn_channel"', 'formaction="/admin/cal-alerts/send-now"',
                       "20:00 MYT is 07:00 ET in US summer time, 08:00 in winter"):
            assert needle in html, needle
        r = c.post("/admin/integrations", data={"cal_alerts_on": "1", "cal_alerts_time": "7:30", "cal_alerts_tg_macro_topic": "11",
                                                "cal_alerts_dc_earn_channel": "902"})
        assert r.status_code == 303 and r.headers["location"] == "/admin/integrations?saved=4"
        app_settings.clear_cache()
        assert app_settings.get("cal_alerts_time") == "07:30" and cal_alerts.is_on()
        r = c.post("/admin/integrations", data={"cal_alerts_on": "1", "cal_alerts_time": "25:99", "cal_alerts_tg_macro_topic": "11",
                                                "cal_alerts_dc_earn_channel": "902"})
        assert "error=" in r.headers["location"]
        app_settings.clear_cache()
        assert app_settings.get("cal_alerts_time") == "07:30"                     # a bad time keeps the saved one
        # Send now: a forced pass, the summary flashed back
        monkeypatch.setattr(cal_alerts, "run_once", lambda db, force=False, now=None: {
            "day": "2026-12-02", "ran": True, "sent": 2, "errors": 0, "skipped": 1, "repeats": 0, "members": 1})
        r = c.post("/admin/cal-alerts/send-now")
        assert r.status_code == 303 and "calsent=" in r.headers["location"]
        page = c.get(r.headers["location"]).text
        assert "Send now - 2026-12-02: sent 2, errors 0, skipped 1" in page
        # the Data Ingest fragment
        db.add(models.CalAlertSend(key="2026-12-02:macro:telegram:0", day="2026-12-02", scope="macro", channel="telegram",
                                   status="sent", sent_at=_dt.datetime(2026, 12, 2, 12, 0)))
        db.commit()
        frag = c.get("/admin/cal-alerts/health").text
        assert "Last sends" in frag and "2026-12-02" in frag and "shared" in frag and "Members" in frag
    finally:
        app.dependency_overrides.clear()


def test_the_health_fragment_is_moderator_only(engine, db, user):
    Session = sessionmaker(bind=engine, autoflush=False, autocommit=False, future=True)

    def _db():
        s = Session()
        try:
            yield s
        finally:
            s.close()

    app.dependency_overrides[get_db] = _db
    app.dependency_overrides[current_user] = lambda s=Depends(get_db): s.get(models.User, user.id)
    try:
        assert TestClient(app).get("/admin/cal-alerts/health").status_code == 403
    finally:
        app.dependency_overrides.clear()


def test_the_state_file_and_status(db, admin, wired, tmp_path):
    res = cal_alerts.send_now(db)
    st = cal_alerts.status()
    assert st["last_result"]["day"] == res["day"] and st["on"] is True and st["send_time"] == "20:00"
    assert st["next_due"] and st["next_due"].endswith("+08:00")
