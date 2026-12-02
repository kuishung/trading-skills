"""v4.304 - the Calendar page's bells (CALENDAR_ALERTS_DESIGN.md §2.1, §6): a member subscribes to a release
(by title) or a ticker for the daily digest; the "Subscribed" filter narrows the month to what they ticked."""
from __future__ import annotations

import datetime as _dt

import pytest

from app import models
from app.main import app
from app.services import cal_subs
from app.services import calendars as cal
from tests.test_calendar_events import _ev
from tests.test_options_page import _client


def _earn(sym, day, cap=1e10):
    return {"symbol": sym, "name": sym + " Inc", "when": "post", "when_label": "After close", "market_cap": cap,
            "market_cap_disp": "$10B", "eps_forecast": "$1.00", "n_ests": "5", "last_year_eps": "$0.90",
            "last_year_date": "", "fiscal_quarter": "Sep/2026", "date": day}


@pytest.fixture
def other(db):
    u = models.User(email="other@local.test", display_name="Other", role=models.ROLE_MEMBER, status=models.APPROVED)
    db.add(u)
    db.commit()
    return u


def test_toggle_on_off_is_idempotent_and_normalises(db, user):
    assert cal_subs.toggle(db, user, "earn", " nvda ", True) is True
    assert cal_subs.toggle(db, user, "earn", "NVDA", True) is True              # twice = still one row
    assert cal_subs.keys(db, user, "earn") == {"NVDA"}
    assert db.query(models.CalSubscription).count() == 1
    cal_subs.toggle(db, user, "econ", "Inflation  Rate YoY", True)
    assert cal_subs.keys(db, user, "econ") == {"Inflation Rate YoY"}
    assert cal_subs.counts(db, user) == {"econ": 1, "earn": 1}
    assert cal_subs.toggle(db, user, "earn", "NVDA", False) is False
    assert cal_subs.toggle(db, user, "earn", "NVDA", False) is False             # off twice = no error
    assert cal_subs.keys(db, user, "earn") == set()
    assert cal_subs.counts(db, user) == {"econ": 1, "earn": 0}


def test_bad_kind_and_key_are_refused(db, user):
    for kind, key in (("macro", "CPI"), ("", "NVDA"), ("earn", ""), ("earn", "   "), ("econ", None), ("econ", "x" * 121)):
        with pytest.raises(ValueError):
            cal_subs.toggle(db, user, kind, key, True)
    assert db.query(models.CalSubscription).count() == 0
    assert cal_subs.keys(db, user, "macro") == set()


def test_union_and_subscribers(db, user, other):
    assert cal_subs.subscribers(db) == [] and cal_subs.all_earn_tickers(db) == set()
    cal_subs.toggle(db, user, "earn", "NVDA", True)
    cal_subs.toggle(db, user, "earn", "AAPL", True)
    cal_subs.toggle(db, other, "earn", "NVDA", True)
    cal_subs.toggle(db, other, "econ", "Non Farm Payrolls", True)
    assert cal_subs.all_earn_tickers(db) == {"NVDA", "AAPL"}
    assert [u.id for u in cal_subs.subscribers(db)] == sorted([user.id, other.id])
    cal_subs.toggle(db, user, "earn", "NVDA", False)
    cal_subs.toggle(db, user, "earn", "AAPL", False)
    assert [u.id for u in cal_subs.subscribers(db)] == [other.id]
    assert cal_subs.all_earn_tickers(db) == {"NVDA"}


def test_the_subscribe_route_and_the_bells_in_the_panel(engine, db, user, monkeypatch):
    d = cal.today_et()
    monkeypatch.setattr(cal, "economic_events", lambda s, e, c, m: [_ev("Inflation Rate YoY", d, 1), _ev("Non Farm Payrolls", d, 1)])
    monkeypatch.setattr(cal, "earnings_range", lambda days: [(x, [_earn("NVDA", x), _earn("AAPL", x)] if x == d else []) for x in days])
    try:
        c = _client(engine, user.id)
        r = c.post("/calendar/subscribe", json={"kind": "earn", "key": "nvda", "on": True})
        assert r.status_code == 200 and r.json() == {"ok": True, "on": True, "counts": {"econ": 0, "earn": 1}}
        assert c.post("/calendar/subscribe", json={"kind": "econ", "key": "Inflation Rate YoY", "on": True}).json()["counts"] == {"econ": 1, "earn": 1}
        db.expire_all()
        assert db.query(models.CalSubscription).filter_by(user_id=user.id, kind="earn", key="NVDA").count() == 1
        assert c.post("/calendar/subscribe", json={"kind": "bogus", "key": "x", "on": True}).status_code == 400
        assert c.post("/calendar/subscribe", json={"kind": "earn", "key": "", "on": True}).status_code == 400

        html = c.get(f"/calendar/month/panel?sel={d.isoformat()}").text
        assert html.count('class="cal-bell') == 4                                   # every release + every reporter
        assert 'data-kind="earn" data-key="NVDA" aria-pressed="true"' in html
        assert 'data-kind="earn" data-key="AAPL" aria-pressed="false"' in html
        assert 'data-kind="econ" data-key="Inflation Rate YoY" aria-pressed="true"' in html
        assert 'data-kind="econ" data-key="Non Farm Payrolls" aria-pressed="false"' in html
        assert "window.__calBellBound" in html
        assert "Link Telegram or Discord on your profile" in html                    # nothing linked yet
        assert "Subscribed</button>" in html and "subs=1" in html

        # the "Subscribed" filter: only the ticked release and ticker, and every control keeps subs=1
        html = c.get(f"/calendar/month/panel?sel={d.isoformat()}&subs=1").text
        assert "NVDA" in html and "AAPL Inc" not in html
        assert "Inflation Rate YoY" in html and "Non Farm Payrolls" not in html
        assert "subs=0" in html and "mine=0&amp;subs=1" in html

        r = c.post("/calendar/subscribe", json={"kind": "earn", "key": "NVDA", "on": False})
        assert r.json() == {"ok": True, "on": False, "counts": {"econ": 1, "earn": 0}}
        db.expire_all()
        assert db.query(models.CalSubscription).filter_by(user_id=user.id, kind="earn").count() == 0
        assert 'data-key="NVDA" aria-pressed="false"' in c.get(f"/calendar/month/panel?sel={d.isoformat()}").text
    finally:
        app.dependency_overrides.clear()


def test_the_note_names_the_linked_channels(engine, db, user, monkeypatch):
    monkeypatch.setattr(cal, "economic_events", lambda s, e, c, m: [])
    monkeypatch.setattr(cal, "earnings_range", lambda days: [])
    user.prefs = {"alerts": {"telegram_chat_id": "123", "channels": ["telegram"]}}
    db.commit()
    try:
        html = _client(engine, user.id).get("/calendar/month/panel").text
        assert "sent to you daily (Telegram)" in html
    finally:
        app.dependency_overrides.clear()
