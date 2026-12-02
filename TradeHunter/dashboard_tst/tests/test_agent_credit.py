"""v4.285 (2026-12-01) - the model credit beside "Nous Hermes" and the reason a MATP run stalls.

The user, after the MATP queue sat 20 hours on DeepSeek's HTTP 402 "Insufficient Balance" while the pill stayed
green: "can tradehunter has a indicator next to nous hermes to show the credit?". The heartbeat (nous_hermes/
heartbeat.sh) now carries ``health.credit`` and ``health.last_job_error``; the server turns them into the pill's
badge, the Agent page's lines, a degraded verdict and the run cards' words."""
from __future__ import annotations

import datetime as _dt

from app import models
from app.routes import agent as agent_routes
from app.routes import api as api_routes
from tests.test_discussions import _client, mod  # noqa: F401 - the client + a moderator


def _health(balance=50.0, available=True, ok=True, err=None, job_err=None, at=None):
    h = {"agent_ok": True, "agent_error": "", "agent_version": "Hermes Agent v0.15.1", "gateway": "active",
         "disk_pct": 29, "disk_free": "80G", "disk_path": "/",
         "credit": {"provider": "deepseek", "ok": ok, "available": available, "currency": "CNY", "balance": balance,
                    "error": err, "checked_at": "2026-12-01T06:50:00Z"}}
    if job_err:
        h["last_job_error"] = {"at": at or _dt.datetime.now().strftime("%Y-%m-%d %H:%M:%S"),
                               "job": "Run the matp skill in queue-poll mode. First GET /", "error": job_err}
    return h


def test_credit_view_levels():
    cv = agent_routes.credit_view(_health(50.0))
    assert cv["level"] == "ok" and cv["text"] == "¥50.00" and cv["sign"] == "¥" and cv["reason"] is None
    cv = agent_routes.credit_view(_health(7.5))
    assert cv["level"] == "low" and "low" in cv["reason"] and "¥7.50" in cv["reason"]
    cv = agent_routes.credit_view(_health(0.0))
    assert cv["level"] == "out" and "EXHAUSTED" in cv["reason"]
    cv = agent_routes.credit_view(_health(30.0, available=False))
    assert cv["level"] == "out"                                   # the provider says not available: out, whatever the figure
    cv = agent_routes.credit_view(_health(ok=False, err="DEEPSEEK_API_KEY not in the agent env file"))
    assert cv["level"] == "unknown" and cv["text"] == "credit ?" and "DEEPSEEK_API_KEY" in cv["reason"]
    assert agent_routes.credit_view({"agent_ok": True}) is None   # an older heartbeat.sh: no badge
    assert agent_routes.credit_view(None) is None
    usd = agent_routes.credit_view({"credit": {"provider": "openai", "ok": True, "available": True, "currency": "USD", "balance": 3}})
    assert usd["text"] == "$3.00" and usd["level"] == "low"


def test_job_error_view_is_fresh_and_plain():
    now = _dt.datetime.now(_dt.timezone.utc)
    h = _health(job_err="RuntimeError: Error code: 402 - {'error': {'message': 'Insufficient Balance (request_id: x)'}}")
    je = agent_routes.job_error_view(h, now)
    assert je and "HTTP 402 Insufficient Balance" in je["text"] and je["job"].startswith("Run the matp skill")
    old = _health(job_err="boom", at="2026-01-01 10:00:00")
    assert agent_routes.job_error_view(old, now) is None          # stale: history, not a current fault
    # v4.290 (the user: "credit is top up"): the 402 with the credit fine is a calm note that names the balance
    h = _health(50.0, job_err="RuntimeError: Error code: 402 - Insufficient Balance (request_id: x)",
                at=(now - _dt.timedelta(minutes=5)).strftime("%Y-%m-%d %H:%M:%S"))   # fresh against the real clock
    je = agent_routes.job_error_view(h, now)
    assert je["stale"] is True and je["text"] == (
        "the poll at %s failed on credit (HTTP 402 Insufficient Balance) - topped up since (deepseek credit "
        "¥50.00); the next poll runs on it" % (now - _dt.timedelta(minutes=5)).strftime("%H:%M"))
    assert agent_routes.job_error_view(_health(0.0, job_err="Insufficient Balance"), now)["stale"] is False
    assert agent_routes.job_error_view(_health(50.0, job_err="boom"), now)["stale"] is False
    assert agent_routes.job_error_view(_health(), now) is None
    assert agent_routes.job_error_view({"last_job_error": {"at": "x", "job": "", "error": ""}}, now) is None


def test_the_verdict_degrades_on_credit_out_or_a_failed_job():
    assert agent_routes.health_view(_health(50.0), True)["state"] == "ok"
    v = agent_routes.health_view(_health(0.0), True)
    assert v["state"] == "degraded" and any("EXHAUSTED" in r for r in v["reasons"])
    v = agent_routes.health_view(_health(5.0), True)
    assert v["state"] == "degraded" and any("low" in r for r in v["reasons"])
    # v4.290: a 402 while the same heartbeat shows the credit fine = topped up since that poll - no fault
    v = agent_routes.health_view(_health(50.0, job_err="Error code: 402 - Insufficient Balance"), True)
    assert v["state"] == "ok" and v["reasons"] == []
    v = agent_routes.health_view(_health(50.0, job_err="ConnectionError: gateway down"), True)
    assert v["state"] == "degraded" and any("last poll failed" in r for r in v["reasons"])
    v = agent_routes.health_view(_health(5.0, job_err="Error code: 402 - Insufficient Balance"), True)
    assert v["state"] == "degraded"                               # low credit: the 402 still counts
    v = agent_routes.health_view(_health(ok=False, err="no key"), True)
    assert v["state"] == "ok"                                     # unknown credit is not a fault


def test_the_pill_the_page_and_the_run_cards(db, engine, mod, monkeypatch):  # noqa: F811
    monkeypatch.setattr(api_routes.settings, "ingest_api_key", "k-test")
    c = _client(engine, mod.id)
    try:
        body = {"agent": "nous_hermes", "version": "matp 1.9.0 (cron heartbeat)", "host": "nous-agent",
                "polled_at": _dt.datetime.now(_dt.timezone.utc).isoformat(),
                "health": _health(0.0, job_err="RuntimeError: Error code: 402 - Insufficient Balance (request_id: a)")}
        r = c.post("/api/agent/heartbeat", json=body, headers={"X-API-Key": "k-test"})
        assert r.status_code == 200, r.text
        row = db.query(models.AgentHeartbeat).filter(models.AgentHeartbeat.agent == "nous_hermes").first()
        assert row.health["credit"]["balance"] == 0.0 and row.health["last_job_error"]["error"].startswith("RuntimeError")
        # v4.300: the pill carries no badge any more - the dropdown shows the balance, red words when out
        pill = c.get("/agent/pill").text
        assert "bg-rose-500/20" not in pill and "tabular-nums" not in pill      # no badge; the dot's title still says why
        assert "DEGRADED" in pill
        menu = c.get("/agent/menu").text
        assert "¥0.00" in menu and "EXHAUSTED" in menu and "text-rose-300" in menu
        # the Agent page: the credit line and the last failed job
        page = c.get("/agent").text
        assert "deepseek credit" in page and "¥0.00" in page and "last failed job at" in page and "Insufficient Balance" in page
        # a stalled queued run says why
        req = models.MATPRefreshRequest(scope="ticker", symbol="NVDA", status="pending", requested_by=mod.id,
                                        created_at=_dt.datetime.now(_dt.timezone.utc) - _dt.timedelta(hours=3))
        db.add(req)
        db.commit()
        assert agent_routes.agent_fault(db).startswith("deepseek credit EXHAUSTED")
        runs = c.get("/agent/active").text
        assert "deepseek credit EXHAUSTED" in runs and "may not be polling" not in runs
        panel = c.get("/agent/menu").text                      # v4.299: the Nous Hermes dropdown
        assert "deepseek credit EXHAUSTED" in panel and "may not be polling" not in panel
        # a healthy, funded agent: a slate badge, no fault
        body["health"] = _health(120.0)
        assert c.post("/api/agent/heartbeat", json=body, headers={"X-API-Key": "k-test"}).status_code == 200
        db.expire_all()                                           # the client wrote through its own session
        pill = c.get("/agent/pill").text
        assert "¥120.00" not in pill and "tabular-nums" not in pill and "DEGRADED" not in pill
        assert "¥120.00" in c.get("/agent/menu").text
        assert agent_routes.agent_fault(db) is None
        assert "may not be polling" in c.get("/agent/menu").text
        # an older heartbeat.sh (no credit object): no badge at all
        body["health"] = {"agent_ok": True, "gateway": "active", "disk_pct": 10}
        assert c.post("/api/agent/heartbeat", json=body, headers={"X-API-Key": "k-test"}).status_code == 200
        db.expire_all()                                           # the client wrote through its own session
        assert "not reported" in c.get("/agent/menu").text
    finally:
        c.app.dependency_overrides.clear()
