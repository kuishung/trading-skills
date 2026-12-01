"""`GET /api/refresh-queue` (the Nous agent's poll): since v4.156 a filter request carries
the screener's tickers, resolved server-side, so the agent never browses Finviz (its
browse read nothing after Finviz's 2026 redesign and every filter run came back empty)."""
from __future__ import annotations

import datetime as _dt

import pytest
from fastapi.testclient import TestClient
from sqlalchemy.orm import sessionmaker

from app import models
from app.config import settings
from app.db import get_db
from app.main import app
from app.services import matp_queue

KEY = "test-ingest-key"


@pytest.fixture
def client(engine, monkeypatch):
    Session = sessionmaker(bind=engine, autoflush=False, autocommit=False, future=True)

    def _db():
        s = Session()
        try:
            yield s
        finally:
            s.close()

    monkeypatch.setattr(settings, "ingest_api_key", KEY)
    app.dependency_overrides[get_db] = _db
    try:
        yield TestClient(app, follow_redirects=False)
    finally:
        app.dependency_overrides.clear()


def _seed(db, user, url="https://finviz.com/screener/stocks?t=NVDA,TSM&v=121"):
    f = models.FinvizFilter(description="BI AI Tickers", url=url, is_active=True, created_by=user.id)
    db.add(f)
    db.flush()
    db.add(models.MATPRefreshRequest(scope="filter", filter_id=f.id, requested_by=user.id, status="pending"))
    db.add(models.MATPRefreshRequest(scope="ticker", symbol="AAPL", requested_by=user.id, status="pending"))
    db.commit()
    return f


def test_filter_requests_carry_their_tickers(client, db, user, monkeypatch):
    f = _seed(db, user)
    calls = []

    def fake(flt, *, force_refresh=False):
        calls.append((flt.id, force_refresh))
        return ["NVDA", "TSM"], None
    monkeypatch.setattr(matp_queue, "filter_symbols", fake)
    r = client.get("/api/refresh-queue", headers={"X-API-Key": KEY})
    assert r.status_code == 200
    reqs = r.json()["requests"]
    flt = next(x for x in reqs if x["scope"] == "filter")
    tick = next(x for x in reqs if x["scope"] == "ticker")
    assert flt["filter_id"] == f.id and flt["filter_url"] == f.url
    assert flt["symbols"] == ["NVDA", "TSM"] and flt["n_symbols"] == 2 and flt["symbols_error"] is None
    assert "symbols" not in tick and tick["symbol"] == "AAPL"
    assert calls == [(f.id, False)]            # a good answer is not re-read


def test_an_empty_cached_answer_is_read_again(client, db, user, monkeypatch):
    f = _seed(db, user)
    answers = iter([([], None), (["NVDA"], None)])
    calls = []

    def fake(flt, *, force_refresh=False):
        calls.append(force_refresh)
        return next(answers)
    monkeypatch.setattr(matp_queue, "filter_symbols", fake)
    flt = next(x for x in client.get("/api/refresh-queue", headers={"X-API-Key": KEY}).json()["requests"]
               if x["scope"] == "filter")
    assert flt["symbols"] == ["NVDA"] and calls == [False, True]


def test_a_screener_that_resolves_nothing_says_why(client, db, user, monkeypatch):
    _seed(db, user)
    monkeypatch.setattr(matp_queue, "filter_symbols",
                        lambda flt, *, force_refresh=False: ([], "URLError: finviz unreachable"))
    flt = next(x for x in client.get("/api/refresh-queue", headers={"X-API-Key": KEY}).json()["requests"]
               if x["scope"] == "filter")
    assert flt["symbols"] == [] and flt["n_symbols"] == 0 and "unreachable" in flt["symbols_error"]


def _ago(**kw) -> _dt.datetime:
    """A naive-UTC stamp, as the ORM stores them."""
    return _dt.datetime.now(_dt.timezone.utc).replace(tzinfo=None) - _dt.timedelta(**kw)


def test_a_run_the_agent_went_quiet_on_is_queued_again_by_its_next_poll(client, db, user):
    """v4.291 (the user: an NVDA refresh "working" for 266 m after the agent's turn died on a 402):
    the poll re-queues a 'running' row with no status post for 20 min and hands it out at once;
    a run that posted progress 5 min ago is left alone, however long ago it was claimed."""
    dead = models.MATPRefreshRequest(scope="ticker", symbol="NVDA", requested_by=user.id, status="running",
                                     claimed_at=_ago(minutes=266), note="starting NVDA refresh",
                                     progress_total=1, progress_done=0)
    alive = models.MATPRefreshRequest(scope="ticker", symbol="TSM", requested_by=user.id, status="running",
                                      claimed_at=_ago(minutes=40), progress_at=_ago(minutes=5),
                                      progress_total=25, progress_done=10)
    db.add_all([dead, alive])
    db.commit()
    r = client.get("/api/refresh-queue", headers={"X-API-Key": KEY})
    assert r.status_code == 200
    assert [x["symbol"] for x in r.json()["requests"]] == ["NVDA"]
    db.expire_all()
    assert dead.status == "pending" and dead.claimed_at is None and dead.progress_at is None
    assert dead.progress_done is None and dead.progress_total is None and dead.requeues == 1
    assert dead.note == "re-queued automatically after 266 min without a word from the agent (automatic retry 1 of 2)"
    assert alive.status == "running" and (alive.requeues or 0) == 0 and alive.progress_done == 10


def test_a_run_abandoned_too_often_is_given_up_not_retried_for_ever(client, db, user):
    r3 = models.MATPRefreshRequest(scope="ticker", symbol="NVDA", requested_by=user.id, status="running",
                                   claimed_at=_ago(minutes=30), requeues=2)
    db.add(r3)
    db.commit()
    assert client.get("/api/refresh-queue", headers={"X-API-Key": KEY}).json()["requests"] == []
    db.expire_all()
    assert r3.status == "failed" and r3.completed_at is not None
    assert r3.note.startswith("given up after 2 automatic retries") and "30 min" in r3.note


def test_every_status_post_stamps_the_agents_last_word(client, db, user):
    req = models.MATPRefreshRequest(scope="ticker", symbol="AAPL", requested_by=user.id, status="pending")
    db.add(req)
    db.commit()
    rid = req.id
    r = client.post("/api/refresh-queue/%d/status" % rid, headers={"X-API-Key": KEY},
                    json={"status": "running", "progress_total": 3, "progress_done": 0})
    assert r.status_code == 200
    db.expire_all()
    first = req.progress_at
    assert first is not None and req.claimed_at is not None
    client.post("/api/refresh-queue/%d/status" % rid, headers={"X-API-Key": KEY},
                json={"status": "running", "progress_done": 2})
    db.expire_all()
    assert req.progress_at >= first and req.progress_done == 2
    # the moderator's retry by hand clears the stamp and gives the automatic retries back
    from app.services.matp_queue import requeue
    req.requeues = 2
    requeue(req, _dt.datetime.now(_dt.timezone.utc), "re-queued by a moderator")
    assert req.status == "pending" and req.progress_at is None and req.claimed_at is None


def test_the_key_is_still_required(client, db, user):
    _seed(db, user)
    assert client.get("/api/refresh-queue").status_code == 401
    assert client.get("/api/refresh-queue", headers={"X-API-Key": "wrong"}).status_code == 401
