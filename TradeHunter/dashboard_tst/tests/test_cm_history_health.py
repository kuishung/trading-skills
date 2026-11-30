"""Settings -> Data Ingest -> Interpolated history (v4.281): the view model of the Hermes lane
(``services/cm_history_health``), the tab + fragment on the Data Ingest page, and the tray line
(``get_cm_history_status`` in dashboard_intraday/tray_status.py)."""
from __future__ import annotations

import ast
import datetime as _dt
import json
import re
from pathlib import Path

import pytest
from fastapi import Depends
from fastapi.testclient import TestClient
from sqlalchemy.orm import sessionmaker

from app import models
from app.db import get_db
from app.main import app
from app.security import current_user
from app.services import cm_history_health, cm_history_worker, vol_cm_store

from .conftest import DASH_ROOT

TRAY = DASH_ROOT.parent / "dashboard_intraday" / "tray_status.py"
NOW = _dt.datetime(2026, 11, 30, 2, 0)            # naive UTC = 21:00 ET (EST) on the 29th
STATE = {"version": "1.0", "pid": 4242, "heartbeat": "2026-11-30T01:59:40+00:00", "state": "idle",
         "detail": "up to date - 2 tickers stored, newest session 2026-11-27", "format": 1, "universe_n": 3,
         "stored_n": 2, "pending_days": 0, "pending_pairs": 0, "day": None, "done_days": 3, "done_pairs": 5,
         "last_day": "2026-11-27", "last_done_at": "2026-11-30T01:58:00+00:00", "last_run_s": 12.5,
         "last_error": None, "written_by": "cm_history_worker"}


@pytest.fixture(autouse=True)
def state_path(tmp_path, monkeypatch):
    """The lane's state file - a temp path, never this PC's real dashboard_tst/state/cm_history.json -
    and the store's folder under the test's own option history root."""
    p = tmp_path / "state" / "cm_history.json"
    monkeypatch.setattr(cm_history_worker, "STATE_PATH", p)
    monkeypatch.setenv("TST_OPTION_HISTORY_DIR", str(tmp_path / "option_history"))
    vol_cm_store.clear_cache()
    return p


def _write(p, doc):
    p.parent.mkdir(parents=True, exist_ok=True)
    p.write_text(json.dumps(doc), encoding="utf-8")


def _rows(sym, days):
    return [{"on": d, "h": 30, "m": 1.0, "side": "otm", "spot": 100.0, "K": 100.0, "iv": 30.0} for d in days]


@pytest.fixture
def kept(db, user):
    """AAPL + NVDA on a watchlist, MSFT in an active basket, TSLA in a switched-off one; AAPL and
    an old ticker (ZZZ) stored."""
    db.add_all([models.UserWatchlist(user_id=user.id, symbol="AAPL"), models.UserWatchlist(user_id=user.id, symbol="NVDA"),
                models.OptionBasket(user_id=user.id, owner_key="u%d" % user.id, symbol="MSFT", added_on="2026-11-01"),
                models.OptionBasket(user_id=user.id, owner_key="u%d" % user.id, symbol="TSLA", added_on="2026-11-01",
                                    active=False)])
    db.commit()
    vol_cm_store.write("AAPL", _rows("AAPL", ["2026-11-25", "2026-11-26", "2026-11-27"]))
    vol_cm_store.write("ZZZ", _rows("ZZZ", ["2026-11-20"]))
    return user


def test_view_without_a_state_file_says_it_is_not_running(db):
    v = cm_history_health.view(NOW, db=db)
    assert (v["known"], v["state"], v["word"], v["tone"]) == (False, "absent", "not running here", "amber")
    assert "has not reported on this server" in v["detail"] and "TST-CM-History" in v["detail"]
    assert v["universe_n"] == 0 and v["stored_n"] == 0 and v["tickers"] == [] and v["db_error"] is None
    assert v["task"] == "TST-CM-History"


def test_view_idle_with_the_universe_and_the_coverage(db, kept, state_path):
    _write(state_path, STATE)
    v = cm_history_health.view(NOW, db=db)
    assert (v["known"], v["state"], v["word"], v["tone"], v["stale"]) == (True, "idle", "up to date", "emerald", False)
    assert v["detail"] == "up to date - 2 tickers stored, newest session 2026-11-27" and v["age"] == "20 s ago"
    assert (v["universe_n"], v["stored_n"], v["pending_days"], v["last_day"]) == (3, 2, 0, "2026-11-27")
    assert v["newest_stored"] == "2026-11-27"
    assert v["last_done_at"] == "Sun 2026-11-29 20:58 ET (2 min ago)"
    rows = {r["symbol"]: r for r in v["tickers"]}
    assert list(rows) == ["AAPL", "MSFT", "NVDA", "ZZZ"]
    assert (rows["AAPL"]["days"], rows["AAPL"]["first"], rows["AAPL"]["last"]) == (3, "2026-11-25", "2026-11-27")
    assert rows["MSFT"]["stored"] is False and rows["MSFT"]["words"] == "not stored yet"
    assert rows["ZZZ"]["kept"] is False and rows["ZZZ"]["days"] == 1
    assert v["folder"].endswith("cm") and v["store_error"] is None


def test_view_working_stale_and_error(db, state_path):
    _write(state_path, dict(STATE, state="working", day="2026-11-20", pending_days=180, done_days=11,
                            detail="computing 2026-11-20 for 3 tickers (12 of 180 days)"))
    v = cm_history_health.view(NOW, db=db)
    assert (v["state"], v["word"], v["tone"]) == ("working", "computing", "sky")
    assert v["detail"] == "working on 2026-11-20 (12 of 180 days)" and v["day"] == "2026-11-20"

    _write(state_path, dict(STATE, heartbeat="2026-11-30T01:53:00+00:00"))
    v = cm_history_health.view(NOW, db=db)
    assert (v["state"], v["word"], v["tone"], v["stale"]) == ("stale", "not running", "amber", True)
    assert v["detail"] == "The interpolated history lane last reported 7 min ago - is the TST-CM-History task running?"

    _write(state_path, dict(STATE, state="error", detail="the look failed; again in 5 min",
                            last_error="OperationalError:   database is locked"))
    v = cm_history_health.view(NOW, db=db)
    assert (v["state"], v["word"], v["tone"]) == ("error", "problem", "rose")
    assert v["detail"] == "error: OperationalError: database is locked"
    assert v["last_error"] == "OperationalError: database is locked"


def test_view_never_raises_on_a_broken_file_or_database(state_path):
    state_path.parent.mkdir(parents=True, exist_ok=True)
    state_path.write_text("{not json", encoding="utf-8")

    class Broken:
        def query(self, *a, **k):
            raise RuntimeError("no such table")

        def rollback(self):
            pass

    v = cm_history_health.view(NOW, db=Broken())
    assert v["state"] == "absent" and v["universe_n"] is None
    assert v["db_error"] == "The option baskets and watchlists could not be read (RuntimeError)."
    v = cm_history_health.view(NOW, state=dict(STATE), db=Broken())       # the file's own count stands in
    assert v["universe_n"] == 3 and v["state"] == "idle"


# ───────────────────────────────────────── the page ─────────────────────────────────────────

def _client(engine, uid):
    Session = sessionmaker(bind=engine, autoflush=False, autocommit=False, future=True)

    def _db():
        s = Session()
        try:
            yield s
        finally:
            s.close()

    def _user(s=Depends(get_db)):
        return s.get(models.User, uid)

    app.dependency_overrides[get_db] = _db
    app.dependency_overrides[current_user] = _user
    return TestClient(app, follow_redirects=False)


@pytest.fixture
def admin_client(engine, db):
    """Settings -> Data Ingest is admin-only (main.py)."""
    admin = models.User(email="admin@local.test", display_name="Admin", role=models.ROLE_ADMIN,
                        status=models.APPROVED, created_at=_dt.datetime(2026, 1, 5))
    db.add(admin)
    db.commit()
    try:
        yield _client(engine, admin.id)
    finally:
        app.dependency_overrides.clear()


def test_the_data_ingest_page_has_the_interpolated_history_tab(admin_client):
    html = admin_client.get("/finviz").text
    assert 'data-tab="cmhist"' in html and ">Interpolated history</button>" in html
    assert 'data-panel="cmhist"' in html and 'id="chBox"' in html
    assert "/finviz/cm-history" in html and "window.loadCmHist" in html
    assert "if (name === 'cmhist') loadCmHist();" in html
    assert html.index('data-tab="optcalc"') < html.index('data-tab="cmhist"') < html.index('data-tab="logos"')


def test_the_fragment_renders_absent_working_and_idle(admin_client, kept, state_path):
    frag = admin_client.get("/finviz/cm-history")
    assert frag.status_code == 200
    for needle in ("not running here", "has not reported on this server", "How to start it",
                   "setup_cm_history_task.ps1 -StartNow", "TST-CM-History", "logs\\cm_history_worker.log",
                   "How it updates", "never calls Massive", "not stored yet", "AAPL", "2026-11-25"):
        assert needle in frag.text, needle
    now = _dt.datetime.now(_dt.timezone.utc).replace(microsecond=0)
    _write(state_path, dict(STATE, heartbeat=now.isoformat(), state="working", day="2026-11-20", pending_days=180,
                            done_days=11))
    frag = admin_client.get("/finviz/cm-history").text
    assert "working on 2026-11-20 (12 of 180 days)" in frag and "How to start it" not in frag
    _write(state_path, dict(STATE, heartbeat=now.isoformat(), state="error",
                            last_error="OperationalError: database is locked"))
    frag = admin_client.get("/finviz/cm-history").text
    assert "Last error: OperationalError: database is locked" in frag and "How to start it" in frag
    _write(state_path, dict(STATE, heartbeat=now.isoformat()))
    frag = admin_client.get("/finviz/cm-history").text
    assert "up to date" in frag and "Tickers stored" in frag and "How to start it" not in frag


# ───────────────────────────────────────── the tray ─────────────────────────────────────────

_TRAY_FUNCS = ("get_cm_history_status", "cm_history_toast")
_TRAY_CONSTS = ("CM_HISTORY_STALE_SEC", "CM_HISTORY_DETAIL_MAX")
TRAY_NOW = _dt.datetime(2026, 11, 30, 2, 0, tzinfo=_dt.timezone.utc)


def _tray_ns(state_path) -> dict:
    """The tray's interpolated-history part lifted out of tray_status.py (the module imports
    pystray / PIL and cannot load here)."""
    tree = ast.parse(TRAY.read_text(encoding="utf-8"))
    keep = [n for n in tree.body
            if (isinstance(n, ast.FunctionDef) and n.name in _TRAY_FUNCS)
            or (isinstance(n, ast.Assign) and any(getattr(t, "id", None) in _TRAY_CONSTS for t in n.targets))]
    assert len(keep) == len(_TRAY_FUNCS) + len(_TRAY_CONSTS)
    ns = {"json": json, "re": re, "datetime": _dt.datetime, "timezone": _dt.timezone, "Path": Path,
          "CM_HISTORY_STATE_PATH": Path(state_path)}
    exec(compile(ast.Module(body=keep, type_ignores=[]), str(TRAY), "exec"), ns)   # noqa: S102
    return ns


def _tray(tmp_path, change=None):
    p = tmp_path / "tray" / "cm_history.json"
    if change is not None:
        _write(p, dict(STATE, **change))
    return _tray_ns(p)["get_cm_history_status"](p, now=TRAY_NOW)


def test_tray_reads_every_key_the_lane_writes():
    assert set(STATE) == set(cm_history_worker.STATE_KEYS)
    assert '"dashboard_tst" / "state" / "cm_history.json"' in TRAY.read_text(encoding="utf-8")


def test_tray_line_idle_working_stale_error_absent(tmp_path):
    got = _tray(tmp_path)
    assert (got["state"], got["color"], got["tip"]) == ("absent", "grey", "CM -")
    assert got["line"] == "Interpolated history: not running on this PC (no state file)"

    got = _tray(tmp_path, {})
    assert (got["state"], got["level"], got["color"], got["tip"]) == ("idle", "ok", "green", "CM idle")
    assert got["line"] == "Interpolated history: idle · 2 tickers stored of 3 · newest 2026-11-27 · hb 20s ago"
    assert got["detail"] == STATE["detail"]

    got = _tray(tmp_path, {"state": "working", "day": "2026-11-20", "pending_days": 180, "done_days": 11})
    assert (got["color"], got["tip"]) == ("green", "CM 12/180")
    assert got["line"].startswith("Interpolated history: working on 2026-11-20 (12 of 180 days) · 2 tickers stored")

    got = _tray(tmp_path, {"heartbeat": "2026-11-30T01:53:00+00:00"})
    assert (got["state"], got["color"], got["tip"]) == ("stale", "amber", "CM stale 7m")
    assert got["line"] == "Interpolated history: NO HEARTBEAT for 7m (last: idle) - is TST-CM-History running?"

    got = _tray(tmp_path, {"state": "error", "last_error": "OperationalError: database is locked",
                           "detail": "the look failed; again in 5 min"})
    assert (got["state"], got["color"], got["tip"]) == ("error", "amber", "CM ERR")
    assert got["line"].endswith(" - OperationalError: database is locked")
    assert got["detail"] == "the look failed; again in 5 min"

    toast = _tray_ns(tmp_path / "x.json")["cm_history_toast"]
    idle = _tray(tmp_path, {})
    err = _tray(tmp_path, {"state": "error", "last_error": "boom"})
    assert toast(idle, err) == "Interpolated history: ERROR - boom"
    assert toast(err, err) is None and toast(err, idle) is None and toast(None, err) is None


def test_tray_wires_the_line_into_tooltip_and_window():
    src = TRAY.read_text(encoding="utf-8")
    tree = ast.parse(src)
    callers: dict[str, set] = {}
    for fn in tree.body:
        if isinstance(fn, ast.FunctionDef):
            for node in ast.walk(fn):
                if isinstance(node, ast.Call) and isinstance(node.func, ast.Name):
                    callers.setdefault(node.func.id, set()).add(fn.name)
    assert {"_update_loop", "_build_progress_window"} <= callers["get_cm_history_status"]
    assert callers["cm_history_toast"] == {"_update_loop"}
    assert "{cmh_str}" in src and "cmh_detail_var.set(ch_detail)" in src
