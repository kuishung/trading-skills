"""`/drawings/<SYM>` (CHART_DRAWINGS_DESIGN.md): v4.295 - the TradingView shape set (ray / xline / vline / fib / text)
with an optional style, the `SYM@TF` key for intraday charts, and other members' drawings read-only."""
from __future__ import annotations

import datetime as _dt

import pytest
from fastapi import Depends
from fastapi.testclient import TestClient
from sqlalchemy.orm import sessionmaker

from app import models
from app.db import get_db
from app.main import app
from app.routes import drawings as dr
from app.security import current_user


@pytest.fixture
def other(db):
    u = models.User(email="other@local.test", display_name="Ana Lee", role=models.ROLE_MEMBER, status=models.APPROVED,
                    created_at=_dt.datetime(2026, 1, 6, tzinfo=_dt.timezone.utc))
    db.add(u)
    db.commit()
    return u


@pytest.fixture
def client(engine, user):
    Session = sessionmaker(bind=engine, autoflush=False, autocommit=False, future=True)

    def _db():
        s = Session()
        try:
            yield s
        finally:
            s.close()
    uid = user.id
    app.dependency_overrides[get_db] = _db
    app.dependency_overrides[current_user] = lambda s=Depends(get_db): s.get(models.User, uid)
    try:
        yield TestClient(app, follow_redirects=False)
    finally:
        app.dependency_overrides.clear()


A = {"t": "2026-11-03", "o": 0.0, "p": 100.0}
B = {"t": "2026-11-20", "o": 0.5, "p": 112.0}


def test_the_new_shapes_and_their_style_are_kept_and_the_rest_dropped():
    shapes = dr._clean_shapes([
        {"type": "ray", "a": A, "b": B, "c": "#F59E0B", "w": 2, "s": "dash", "junk": 1},
        {"type": "xline", "a": A, "b": B},
        {"type": "vline", "a": A, "c": "#22c55e"},
        {"type": "fib", "a": A, "b": B, "w": 9},                       # width out of range: dropped, the shape kept
        {"type": "text", "a": A, "text": "  breakout retest  ", "s": "dotted"},
        {"type": "text", "a": A, "text": "   "},                        # an empty note is nothing
        {"type": "hline", "p": 99.5, "c": "red"},                       # not a hex colour
        {"type": "measure", "a": A, "b": B},                            # never stored
        {"type": "vline"},                                              # no point
    ])
    assert shapes == [
        {"type": "ray", "a": A, "b": B, "c": "#f59e0b", "w": 2, "s": "dash"},
        {"type": "xline", "a": A, "b": B},
        {"type": "vline", "a": A, "c": "#22c55e"},
        {"type": "fib", "a": A, "b": B},
        {"type": "text", "a": A, "text": "breakout retest"},
        {"type": "hline", "p": 99.5},
    ]
    long = dr._clean_shapes([{"type": "text", "a": A, "text": "x" * 500}])[0]["text"]
    assert len(long) == dr.MAX_TEXT_LEN


def test_the_store_key_is_the_symbol_for_daily_and_sym_at_tf_for_intraday():
    assert dr.store_key("nvda", None) == "NVDA" and dr.store_key("NVDA", "daily") == "NVDA"
    assert dr.store_key("nvda", "5min") == "NVDA@5MIN" and dr.store_key("BRK-B", "1min") == "BRK-B@1MIN"
    with pytest.raises(Exception):
        dr.store_key("NVDA", "5 min")
    with pytest.raises(Exception):
        dr.store_key("NVDA@5MIN", None)                                  # the key is not a symbol


def test_intraday_shapes_live_apart_from_the_daily_ones(client):
    r = client.put("/drawings/NVDA?tf=5min", json={"shapes": [{"type": "vline", "a": A}]})
    assert r.status_code == 200 and r.json()["symbol"] == "NVDA@5MIN"
    assert client.get("/drawings/NVDA").json()["shapes"] == []
    assert client.get("/drawings/NVDA?tf=5min").json()["shapes"] == [{"type": "vline", "a": A}]


def test_other_members_drawings_are_read_only_and_named(client, db, user, other):
    db.add(models.ChartDrawing(user_id=other.id, symbol="NVDA", shapes=[
        {"type": "tline", "a": A, "b": B, "c": "#ef4444"},
        {"type": "trade", "a": A, "b": B, "sl": 95.0, "pt": 110.0},      # a trade setup is the owner's plan, not shown
    ]))
    db.add(models.ChartDrawing(user_id=user.id, symbol="NVDA", shapes=[{"type": "hline", "p": 101.0}]))
    db.commit()
    j = client.get("/drawings/NVDA/others").json()
    assert j["symbol"] == "NVDA"
    assert j["members"] == [{"id": other.id, "name": "Ana Lee", "shapes": [{"type": "tline", "a": A, "b": B, "c": "#ef4444"}]}]
    # the member's own list is not in "others", and the member's PUT never touches the other's row
    client.put("/drawings/NVDA", json={"shapes": []})
    db.expire_all()
    mine = db.query(models.ChartDrawing).filter_by(user_id=user.id, symbol="NVDA").one_or_none()
    theirs = db.query(models.ChartDrawing).filter_by(user_id=other.id, symbol="NVDA").one()
    assert mine is None and len(theirs.shapes) == 2          # a cleared chart drops the member's own row only
    assert client.get("/drawings/NVDA/others?tf=5min").json()["members"] == []
