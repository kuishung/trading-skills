"""v4.299: the Nous Hermes DROPDOWN in the nav (the user: "if there is any jobs running i need it to shown in a
dropdown on nous hermes; the balance in deepseek also show in a dropdown; I also need to be able to delete jobs in
the queue") - /agent/menu, retry / delete for moderators, the runs card gone from the Watchlist column."""
from __future__ import annotations

import datetime as _dt
from pathlib import Path

from app import models
from app.routes import api as api_routes
from tests.test_agent_credit import _health
from tests.test_discussions import _client, mod  # noqa: F401 - the client + a moderator

ROOT = Path(__file__).resolve().parents[1] / "app"


def test_the_menu_lists_the_jobs_and_the_credit_and_a_moderator_deletes_a_job(db, engine, mod, user, monkeypatch):  # noqa: F811
    monkeypatch.setattr(api_routes.settings, "ingest_api_key", "k-test")
    mod_id, user_id = mod.id, user.id                         # read before any expunge detaches the fixtures
    c = _client(engine, mod_id)
    try:
        body = {"agent": "nous_hermes", "version": "matp 1.9.0 (cron heartbeat)", "host": "nous-agent",
                "polled_at": _dt.datetime.now(_dt.timezone.utc).isoformat(), "health": _health(49.99)}
        assert c.post("/api/agent/heartbeat", json=body, headers={"X-API-Key": "k-test"}).status_code == 200
        html = c.get("/agent/menu").text
        assert "Model credit" in html and "deepseek" in html and "¥49.99" in html
        assert "No jobs in the queue" in html and 'href="/agent"' in html
        req = models.MATPRefreshRequest(scope="ticker", symbol="NVDA", status="pending", requested_by=mod_id)
        db.add(req)
        db.commit()
        html = c.get("/agent/menu").text
        assert "Jobs in the queue" in html and "NVDA" in html and "queued" in html
        assert 'hx-post="/agent/runs/%d/delete"' % req.id in html and "retry" not in html.split("Jobs in the queue")[1]
        r = c.post("/agent/runs/%d/delete" % req.id)
        assert r.status_code == 200 and "No jobs in the queue" in r.text
        db.expunge_all()                                      # the identity map still held the row
        assert db.get(models.MATPRefreshRequest, req.id) is None
        # a stale job offers retry too; retry puts it back as fresh
        old = models.MATPRefreshRequest(scope="ticker", symbol="AMD", status="running", requested_by=mod_id,
                                        claimed_at=_dt.datetime.now(_dt.timezone.utc) - _dt.timedelta(minutes=30), requeues=2)
        db.add(old)
        db.commit()
        html = c.get("/agent/menu").text
        assert 'hx-post="/agent/runs/%d/retry"' % old.id in html
        r = c.post("/agent/runs/%d/retry" % old.id)
        assert r.status_code == 200
        db.expire_all()
        assert old.status == "pending" and old.requeues == 0 and old.note.startswith("re-queued by")
    finally:
        c.app.dependency_overrides.clear()
    # a plain member sees the menu but cannot delete or retry
    c2 = _client(engine, user_id)
    try:
        assert c2.get("/agent/menu").status_code == 200
        assert "delete" not in c2.get("/agent/menu").text.split("Jobs in the queue")[1]
        assert c2.post("/agent/runs/%d/delete" % old.id).status_code == 403
        assert c2.post("/agent/runs/%d/retry" % old.id).status_code == 403
    finally:
        c2.app.dependency_overrides.clear()


def test_the_nav_and_the_watchlist_page_markup():
    base = (ROOT / "templates" / "base.html").read_text(encoding="utf-8")
    assert '<details id="agentMenu"' in base and '<summary id="agentpill" hx-get="/agent/pill"' in base
    assert "hx-get=\"/agent/menu\" hx-trigger=\"load, toggle from:#agentMenu, every 8s [document.getElementById('agentMenu').open]\"" in base
    matp = (ROOT / "templates" / "matp.html").read_text(encoding="utf-8")
    assert '<div id="runsbox" class="hidden"' in matp                         # the card is gone, the poller stays
    assert "&#8635; Run</button>\n  </form>" not in matp and 'id="tickerRun"' in matp   # the magnifying glass
    runs = (ROOT / "templates" / "_runs_panel.html").read_text(encoding="utf-8")
    assert "Active MATP runs" not in runs and "hx-target=\"#wlbox\"" in runs
