"""The Options Screener page (v4.136, OPTIONS_SCREENER_DESIGN.md §7-§8):
``routes/options_page.py`` + ``templates/options.html`` + ``models.OptionScreen``.

Most tests run against a FAKE engine (``options_page._load_engine`` is replaced), so they
do not depend on the real engine being finished; one test runs the real engine (when it
imports) on an empty screener database. The v4.135 removals stay removed and the Massive
data pipeline keeps importing.
"""
from __future__ import annotations

import datetime as _dt
import importlib
import importlib.util
import json
import math
import re
import shutil
import sys
from pathlib import Path

import pytest
import sqlalchemy as sa
from fastapi import Depends
from fastapi.testclient import TestClient
from sqlalchemy.orm import sessionmaker

from app import models
from app.db import get_db
from app.main import app
from app.routes import options_page
from app.security import current_user

from .conftest import downgrade, make_engine, table_names

APP_DIR = Path(__file__).resolve().parent.parent / "app"

# ───────────────────────────────────────── a fake engine ─────────────────────────────────────────

FAMILIES = [
    ("Single options", ["Options Screener", "Long Call", "Long Put"]),
    ("Income", ["Covered Call", "Naked Put"]),
    ("Verticals", ["Bull Call Spread", "Bear Call Spread", "Bear Put Spread", "Bull Put Spread"]),
    ("Protection", ["Married Put", "Protective Collar"]),
    ("Straddles & strangles", ["Long Straddle", "Short Straddle", "Long Strangle", "Short Strangle"]),
    ("Calendars & diagonals", ["Long Call Calendar", "Long Put Calendar", "Long Call Diagonal",
                               "Short Call Diagonal", "Long Put Diagonal", "Short Put Diagonal"]),
    ("Butterflies & condors", ["Long Call Butterfly", "Short Call Butterfly", "Long Put Butterfly",
                               "Short Put Butterfly", "Long Iron Butterfly", "Short Iron Butterfly",
                               "Long Call Condor", "Short Call Condor", "Long Put Condor",
                               "Short Put Condor", "Long Iron Condor", "Short Iron Condor"]),
]


def _slug(label: str) -> str:
    return label.lower().replace(" ", "-")


class FakeEngine:
    """The §5 API with canned answers; records what the routes pass in."""

    def __init__(self):
        self.calls: list[tuple] = []
        self.fail = False

    def screens(self):
        return [{"family": fam, "screens": [{"key": _slug(l), "label": l, "desc": f"{l} - test blurb",
                                             "legs": [{}] * (1 if fam == "Single options" else 2)}
                                            for l in labels]}
                for fam, labels in FAMILIES]

    def spec(self, key):
        label = next(l for _, ls in FAMILIES for l in ls if _slug(l) == key)
        return {
            "screen": {"key": key, "label": label, "desc": f"{label} - test blurb"},
            "defaults": {"filters": [{"f": "dte", "op": "between", "lo": 0, "hi": 60},
                                     {"f": "right", "op": "in", "v": ["C", "P"]},
                                     "volume"],
                         "sort": {"col": "volume", "dir": "desc"}},
            "fields": [
                {"key": "dte", "label": "Days to Expiration", "group": "Option Info", "level": "contract",
                 "kind": "range", "unit": "d", "presets": [{"label": "< 60", "hi": 60}, ("60-100", 60, 100)]},
                {"key": "right", "label": "Option Type", "group": "Option Info", "kind": "choice",
                 "choices": [("C", "Call"), ("P", "Put")]},
                {"key": "volume", "label": "Option Volume", "group": "Price & Volume", "kind": "range",
                 "help": "Contracts traded today"},
                {"key": "weekly", "label": "Weekly", "group": "Option Info", "kind": "bool"},
                {"key": "expiry", "label": "Expiration Date", "group": "Option Info", "kind": "date",
                 "ops": ["in", "eq", "between", "within", "gte", "lte"], "within": "days",
                 "presets": [{"label": "7 days", "v": 7}],
                 "choices": [{"v": "2026-10-16", "label": "2026-10-16"}]},
            ],
            "views": {"main": [{"key": "symbol", "label": "Symbol"}, {"key": "volume", "label": "Volume",
                                                                       "fmt": "int"}],
                      "greeks": {"label": "Greeks", "columns": ["delta"]}},
        }

    def run(self, key, payload, *, page=1, per_page=100):
        if self.fail:
            raise RuntimeError("boom")
        self.calls.append(("run", key, payload, page, per_page))
        return {"screen": key, "total": 2, "page": page, "pages": 1,
                "rows": [{"symbol": "AAPL", "volume": 1200, "iv": float("nan"),
                          "legs": [{"side": "sell", "right": "P", "strike": 95, "price": 1.2},
                                   {"side": "buy", "right": "P", "strike": 90, "price": 0.4}]},
                         {"symbol": "MSFT", "volume": 800, "iv": float("inf")}],
                "columns": [{"key": "symbol", "label": "Symbol"}, {"key": "volume", "label": "Volume"}],
                "truncated": False, "ms": 4, "data": {"empty": False, "n_contracts": 10},
                "warnings": ["unknown field 'zzz' ignored"]}

    def csv(self, key, payload, *, limit=1000):
        if self.fail:
            raise RuntimeError("boom")
        self.calls.append(("csv", key, payload, limit))
        return "Symbol,Volume\r\nAAPL,1200\r\n"

    def frame_meta(self):
        return {"pass_id": 7, "n_underlyings": 4512, "n_contracts": 1_020_000, "empty": False}


@pytest.fixture(autouse=True)
def state_file(tmp_path, monkeypatch):
    """The collector's status file the page falls back to - a temp path (absent unless a test
    writes it), never this PC's real dashboard_tst/state/screener_collector.json."""
    p = tmp_path / "state" / "screener_collector.json"
    monkeypatch.setattr(options_page, "STATE_PATH", p)
    return p


@pytest.fixture
def fake(monkeypatch):
    eng = FakeEngine()
    monkeypatch.setattr(options_page, "_load_engine", lambda: (eng, None))
    return eng


@pytest.fixture
def no_screener_db(tmp_path):
    """Aim the screener DB at a file that does not exist (restored after)."""
    from app import screener_db

    screener_db.configure("sqlite:///" + (tmp_path / "absent" / "screener.db").as_posix())
    yield tmp_path / "absent" / "screener.db"
    screener_db.configure(None)


@pytest.fixture
def screener_url(tmp_path):
    """An empty screener DB with the scr_* tables (created from the models, test-only)."""
    from app import screener_db
    from app.screener_models import ScrBase

    url = "sqlite:///" + (tmp_path / "screener.db").as_posix()
    eng = sa.create_engine(url, future=True)
    ScrBase.metadata.create_all(eng)
    eng.dispose()
    screener_db.configure(url)
    yield url
    screener_db.configure(None)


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
def client(engine, user, no_screener_db):
    try:
        yield _client(engine, user.id)
    finally:
        app.dependency_overrides.clear()


def _boot(html: str) -> dict:
    m = re.search(r'<script type="application/json" id="scrBoot">(.*?)</script>', html, re.S)
    assert m, "no boot block"
    return json.loads(m.group(1))


def _no_spec(*_a, **_k):
    raise AssertionError("the page built a screener spec")


# ───────────────────────────────────────── the page ─────────────────────────────────────────

def test_the_page_is_the_volatility_surface_only(client, fake, monkeypatch):
    """v4.159 (user: "remove the Set filter, result and Contract History. We only have the
    Volatility Surface"): /options shows the surface and nothing of the screener - no Go-to
    picker, no tabs, no filter / results panels, no contract history on the page."""
    monkeypatch.setattr(fake, "spec", _no_spec)
    r = client.get("/options")
    assert r.status_code == 200
    html = r.text
    assert 'id="optPage"' in html and 'data-mode="surface"' in html
    for needle in ('id="volPanelSurface"', 'id="volForm"', 'id="volSym"', 'id="volDay"', 'id="volTable"',
                   'id="volPop"', ">Volatility surface</h1>"):
        assert needle in html, needle
    # v4.171: the one tab list is the surface's own (Volatility Surface / Interpolated) - no screener tabs
    assert html.count('role="tablist"') == 1 and 'id="volTabs" class="vol-tabs shrink-0" role="tablist"' in html
    for gone in ('id="scrGoto"', 'class="scr-tab"', "data-tab=", 'id="scrPanelFilters"',
                 'id="scrPanelResults"', 'id="scrNf"', 'id="scrNr"', "Set filters", "Add a filter", "See results",
                 'id="volPanelHistory"', 'id="chForm"', "<optgroup", "optShowTab", 'id="scrEngineErr"',
                 # the old blank page and the v2 page are gone too
                 "optBasket", "optStatus", "/options/rules", "/options/basket", "/options/payoff"):
        assert gone not in html, gone
    assert "Massive · 15-min delayed · prices estimated from IV" in html      # the status line, behind the dot
    boot = _boot(html)
    assert boot["mode"] == "surface" and boot["engine_ok"] is True
    for gone in ("spec", "screen", "saved", "default_id", "chart_url", "per_page"):
        assert gone not in boot, gone


def test_the_page_never_runs_a_screen_on_open(client, fake, monkeypatch):
    """v4.159: opening the page no longer screens the market - no /options/api/run call is in
    the page, and the engine is never asked to run or to build a spec."""
    monkeypatch.setattr(fake, "spec", _no_spec)
    html = client.get("/options").text
    assert "/options/api/run" not in html and "/options/api/csv" not in html and "run(1)" not in html
    assert not [c for c in fake.calls if c[0] in ("run", "csv")]


def test_an_old_screen_link_still_opens_the_surface(client, fake, monkeypatch):
    """A bookmarked /options?screen=... still answers - with the surface; the screen is ignored."""
    monkeypatch.setattr(fake, "spec", _no_spec)
    for q in ("bull-put-spread", "nope", "OPTIONS-SCREENER<script>"):
        r = client.get("/options", params={"screen": q})
        assert r.status_code == 200 and _boot(r.text)["mode"] == "surface"
        assert "OPTIONS-SCREENER<script>" not in r.text


def test_saved_screeners_stay_in_the_api(client, fake, db, user):
    """The page no longer loads saved screeners, but the saved-screener API keeps them."""
    row = models.OptionScreen(user_id=user.id, screen_key="long-call", name="Mine",
                              payload={"filters": [{"f": "dte", "op": "lte", "hi": 30}]}, is_default=True)
    db.add(row)
    db.commit()
    items = client.get("/options/api/saved?screen=long-call").json()["items"]
    assert items[0]["id"] == row.id and items[0]["is_default"] is True
    assert items[0]["payload"]["filters"] == [{"f": "dte", "op": "lte", "hi": 30}]
    assert "saved" not in _boot(client.get("/options").text)


# ───────────────────────────────────────── the engine API ─────────────────────────────────────────

def test_screens_and_spec(client, fake, db, user):
    j = client.get("/options/api/screens").json()
    assert j["ok"] and len(j["screens"]) == 33 and len(j["families"]) == len(FAMILIES)
    assert j["screens"][0] == {"key": "options-screener", "label": "Options Screener",
                               "family": "Single options", "desc": "Options Screener - test blurb",
                               "strategy": False}
    assert j["screens"][3]["strategy"] is True
    db.add(models.OptionScreen(user_id=user.id, screen_key="naked-put", name="A", payload={}))
    db.commit()
    s = client.get("/options/api/spec?screen=naked-put").json()
    assert s["ok"] and s["screen"]["label"] == "Naked Put" and [i["name"] for i in s["saved"]] == ["A"]
    r = client.get("/options/api/spec?screen=nope")
    assert r.status_code == 404 and r.json()["ok"] is False


def test_run_cleans_the_payload_and_returns_json_safe_rows(client, fake):
    body = {"screen": "bull-put-spread", "page": 2, "per_page": 9999,
            "payload": {"filters": [{"f": "dte", "op": "between", "lo": 0, "hi": 45, "junk": 1},
                                    {"f": "right", "op": "in", "v": ["P"]},
                                    {"f": ""}, "not-a-dict"],
                        "sort": {"col": "volume", "dir": "asc"}, "view": "greeks", "flag_earnings": 1,
                        "extra": "dropped"}}
    r = client.post("/options/api/run", json=body)
    assert r.status_code == 200
    j = r.json()
    assert j["ok"] is True and j["total"] == 2 and j["rows"][0]["iv"] is None and j["rows"][1]["iv"] is None
    assert j["warnings"] == ["unknown field 'zzz' ignored"]
    _, key, payload, page, per_page = fake.calls[-1]
    assert key == "bull-put-spread" and page == 2 and per_page == options_page.MAX_PER_PAGE
    assert payload == {"filters": [{"f": "dte", "op": "between", "lo": 0, "hi": 45},
                                   {"f": "right", "op": "in", "v": ["P"]}],
                       "sort": {"col": "volume", "dir": "asc"}, "view": "greeks", "flag_earnings": True}


def test_run_rejects_bad_requests_with_plain_errors(client, fake):
    too_many = {"filters": [{"f": "dte", "op": "gte", "lo": i} for i in range(61)]}
    r = client.post("/options/api/run", json={"screen": "long-call", "payload": too_many})
    assert r.status_code == 400 and "at most 60" in r.json()["error"]
    r = client.post("/options/api/run", json={"screen": "nope", "payload": {}})
    assert r.status_code == 404 and r.json()["code"] == "unknown_screen"
    r = client.post("/options/api/run", content=b"{not json", headers={"Content-Type": "application/json"})
    assert r.status_code == 400 and r.json()["ok"] is False
    r = client.post("/options/api/run", json={"screen": "long-call", "payload": ["x"]})
    assert r.status_code == 400
    fake.fail = True
    r = client.post("/options/api/run", json={"screen": "long-call", "payload": {}})
    assert r.status_code == 500 and r.json()["code"] == "engine_failed"


def test_csv_download_json_and_form(client, fake):
    r = client.post("/options/api/csv", json={"screen": "covered-call", "payload": {"filters": []},
                                              "limit": 50_000})
    assert r.status_code == 200
    assert r.headers["content-type"].startswith("text/csv")
    from app.services import clock
    assert r.headers["content-disposition"] == \
        f'attachment; filename="tradehunter-covered-call-{clock.et_today()}.csv"'
    assert r.text.startswith("Symbol,Volume")
    assert fake.calls[-1] == ("csv", "covered-call", {"filters": [], "view": "main", "flag_earnings": False},
                              options_page.CSV_LIMIT)
    r = client.post("/options/api/csv", data={"screen": "long-put", "limit": "10",
                                              "payload": json.dumps({"filters": [{"f": "dte", "op": "lte", "hi": 9}]})})
    assert r.status_code == 200 and fake.calls[-1][1] == "long-put" and fake.calls[-1][3] == 10
    assert fake.calls[-1][2]["filters"] == [{"f": "dte", "op": "lte", "hi": 9}]
    fake.fail = True
    assert client.post("/options/api/csv", json={"screen": "long-put", "payload": {}}).status_code == 500


def test_the_api_paths_win_over_the_legacy_symbol_catch_all(client, fake):
    paths = [getattr(r, "path", "") for r in app.routes]
    assert paths.index("/options/api/status") < paths.index("/options/{symbol}")
    r = client.get("/options/api/status")
    assert r.status_code == 200 and r.headers["content-type"].startswith("application/json")


# ───────────────────────────────────────── status ─────────────────────────────────────────

def test_status_without_a_screener_db_does_not_fail(client, fake, no_screener_db):
    j = client.get("/options/api/status").json()
    assert j["ok"] and j["dot"] == "slate" and "not started" in j["label"]
    assert j["engine_ok"] is True and j["frame"]["n_contracts"] == 1_020_000
    assert "4,512 underlyings" in j["line"] and "1.02M contracts" in j["line"]
    assert not no_screener_db.exists()          # never creates the file


def test_status_reads_the_collector_heartbeat(client, fake, screener_url):
    from app import screener_db
    from app.screener_models import ScrPass, ScrStatus

    now = _dt.datetime.now(_dt.timezone.utc).replace(tzinfo=None)
    detail = ("Reading the option market (live, 15-min delayed): 1,200 of 4,512 underlyings, 31% of "
              "contracts, about 6 min left.")
    with screener_db.session() as s:
        s.add(ScrStatus(id=1, state="pass", detail=detail, heartbeat=now, symbols_total=4512,
                        symbols_done=1200, universe_n=4512, history_done_n=1204, history_total=4512,
                        progress={"pass_pct": 31, "pass_eta_s": 360}))
        s.add(ScrPass(kind="cycle", session="2026-10-09", started=now - _dt.timedelta(minutes=30),
                      finished=now - _dt.timedelta(minutes=20), n_symbols=4500, n_ok=4490, n_contracts=990_000))
        s.add(ScrPass(kind="cycle", session="2026-10-09", started=now - _dt.timedelta(minutes=5)))
        s.commit()
    j = client.get("/options/api/status").json()
    assert j["dot"] == "green" and j["label"] == "Collector: " + detail and j["alert"] == j["label"]
    # the fake frame (pass 7) carries no finish time: the line names the last finished pass
    assert "· data: " in j["line"] and " ET · " in j["line"]
    assert "IV rank: building (1,204 / 4,512)" in j["line"]
    assert j["last_pass"]["n_contracts"] == 990_000 and j["last_pass"]["finished"].endswith("Z")
    assert j["running_pass"]["id"] == j["last_pass"]["id"] + 1
    assert "1.02M contracts" in j["line"]             # the loaded frame's count wins over the pass's
    assert j["heartbeat"].endswith("Z") and j["heartbeat_age_s"] < 120
    assert j["source"] == "db" and j["collector"]["progress"] == {"pass_pct": 31, "pass_eta_s": 360}
    assert j["empty"] is None                         # data on screen, a pass finished: no panel


TUE_NOON = _dt.datetime(2026, 10, 6, 16, 0)        # 12:00 ET, a trading day (naive UTC)
SUN_NOON = _dt.datetime(2026, 10, 4, 16, 0)        # a Sunday
MON_NIGHT = _dt.datetime(2026, 10, 6, 2, 0)        # Mon 22:00 ET, a weeknight
SAT_NOON = _dt.datetime(2026, 10, 10, 16, 20)      # Sat 12:20 ET
MIN = _dt.timedelta(minutes=1)


def _col(last=None, running=None, **st):
    st.setdefault("state", "idle")
    return {"available": True, "source": "db", "status": st, "last_pass": last, "running_pass": running}


def test_status_dot_rules():
    v = options_page._status_view
    assert options_page.STALE_S == 300 and not hasattr(options_page, "STALE_IDLE_S")
    assert v({}, now=TUE_NOON)["dot"] == "slate"
    assert v(_col(heartbeat=TUE_NOON - 2 * MIN), now=TUE_NOON)["dot"] == "green"
    assert v(_col(heartbeat=TUE_NOON - 6 * MIN), now=TUE_NOON)["dot"] == "amber"
    assert v(_col(heartbeat=SUN_NOON - 2 * MIN), now=SUN_NOON)["dot"] == "green"
    assert v(_col(heartbeat=SUN_NOON - 40 * MIN), now=SUN_NOON)["dot"] == "amber"   # 5 min at any hour
    assert v(_col(heartbeat=MON_NIGHT - 90 * MIN), now=MON_NIGHT)["dot"] == "amber"
    assert v(_col(state="stopped", heartbeat=TUE_NOON), now=TUE_NOON)["dot"] == "amber"
    err = v(_col(state="error", last_error="plan has no options", heartbeat=TUE_NOON), now=TUE_NOON)
    assert err["dot"] == "rose" and err["label"] == "The market collector hit an unexpected problem."
    assert v({}, now=TUE_NOON)["line"].startswith("Massive · 15-min delayed · prices estimated from IV · no market pass yet")
    stale = v(_col(state="stocks", heartbeat=TUE_NOON - 120 * MIN), now=TUE_NOON)
    assert stale["label"] == ("The collector has not reported for 2 h (it was loading daily stock prices) - it has "
                              "probably stopped, so the data is not being refreshed.")


def test_working_label_is_the_collectors_own_detail():
    v = options_page._status_view
    d = ("Step 1 of 2: reading Massive's list of optionable stocks - page 312 (1,840 stocks so far, 4 min). "
         "Results start appearing as soon as the first stocks are read.")
    j = v(_col(state="universe", detail=d, heartbeat=TUE_NOON), now=TUE_NOON)
    assert j["dot"] == "green" and j["label"] == "Collector: " + d and j["alert"] == j["label"]
    assert v(_col(state="universe", heartbeat=TUE_NOON), now=TUE_NOON)["label"] == \
        "Collector refreshing the list of optionable stocks."
    # idle with no universe yet: the collector's words, never "waiting for the next market pass"
    j = v(_col(detail="Waiting for the list of optionable stocks.", heartbeat=TUE_NOON), now=TUE_NOON)
    assert j["dot"] == "green" and j["label"] == "Collector: Waiting for the list of optionable stocks."
    assert len(v(_col(state="stocks", detail="x" * 900, heartbeat=TUE_NOON), now=TUE_NOON)["label"]) == 240
    # jobs running at once are joined (" · ") and often pass the cap: cut at a word, with "…"
    joined = ("Reading the option market (Fri Oct 9 close): 2 of 3 underlyings, 89% of contracts, about 1 min "
              "left. · " + d)
    lab = v(_col(state="pass", detail=joined, heartbeat=TUE_NOON), now=TUE_NOON)["label"]
    assert len(lab) <= 240 and lab.endswith("…") and ("Collector: " + joined).startswith(lab[:-1])
    assert ("Collector: " + joined)[len(lab) - 1] == " "                 # never mid-word
    # the engine's problem rides on the label, never on the alert
    j = v(_col(state="pass", detail="Reading.", heartbeat=TUE_NOON), now=TUE_NOON, engine_error="numpy missing")
    assert j["label"] == "Collector: Reading. numpy missing" and j["alert"] == "Collector: Reading."


def test_error_label_uses_the_detail_and_the_next_try():
    v = options_page._status_view
    st = dict(state="error", error_kind="network", heartbeat=TUE_NOON, next_try=TUE_NOON + 5 * MIN,
              detail="could not reach Massive for the option chain (ConnectError: down); next try 12:05 ET",
              last_error="earnings: Nasdaq answered HTTP 500")
    j = v(_col(**st), now=TUE_NOON)
    assert j["dot"] == "rose" and j["error_kind"] == "network" and j["next_try"] == "2026-10-06T16:05:00Z"
    assert j["label"] == "The server cannot reach the market data feed right now. Retrying at 12:05 ET (in 5 min)."
    # an older collector's row (no error_kind / next_try): read from the detail's own words
    j = v(_col(**dict(st, error_kind=None, next_try=None)), now=TUE_NOON)
    assert j["error_kind"] == "network"
    assert j["label"] == "The server cannot reach the market data feed right now. Retrying at 12:05 ET."
    assert v(_col(**dict(st, next_try=TUE_NOON - MIN)), now=TUE_NOON)["label"].endswith(" Retrying now.")
    for kind, text in (("config", "The server is not connected to the market data feed yet."),
                       ("auth", "The market data feed rejected the server's access key."),
                       ("plan", "The server's data subscription does not cover part of the feed."),
                       ("empty", "The last market pass read no option data."),
                       ("http", "The market collector hit an unexpected problem."),
                       ("rate", "The market collector hit an unexpected problem.")):
        j = v(_col(state="error", error_kind=kind, detail="x", heartbeat=TUE_NOON), now=TUE_NOON)
        assert j["label"] == text and j["dot"] == "rose", kind


def test_a_plan_pause_keeps_its_reason_over_a_later_failure():
    v = options_page._status_view
    st = dict(state="error", heartbeat=TUE_NOON,
              detail="your Massive plan does not include the option chain snapshot (HTTP 403): Not entitled - "
                     "market passes paused, the rest carries on; next try 12:30 ET",
              last_error="earnings: could not read Nasdaq's calendar (ReadTimeout)")
    j = v(_col(**st), now=TUE_NOON)              # an older row: no error_kind, read from the detail
    assert j["dot"] == "amber" and j["error_kind"] == "plan"
    assert j["label"] == ("Part of the data (the option market reads) is paused; the rest keeps updating. "
                          "Retrying at 12:30 ET.")
    assert "Nasdaq" not in j["label"]
    j = v(_col(**dict(st, error_kind="plan", next_try=TUE_NOON + 30 * MIN)), now=TUE_NOON)
    assert j["label"].endswith("Retrying at 12:30 ET (in 30 min).") and j["dot"] == "amber"


def test_scope_words_match_the_collectors_and_a_dash_in_the_reason_is_not_the_scope():
    from app.services import scr_collector

    assert set(options_page._SCOPE_WORDS) == set(scr_collector._OP_WORDS.values())
    st = dict(state="error", error_kind="plan", heartbeat=TUE_NOON,
              detail="your Massive plan does not include the grouped daily bars (HTTP 403): Not entitled - "
                     "upgrade at massive.com - stock bars and reference reads paused, the rest carries on; "
                     "next try 12:30 ET")
    j = options_page._status_view(_col(**st), now=TUE_NOON)
    assert j["dot"] == "amber" and j["label"].startswith(
        "Part of the data (stock prices and names) is paused; the rest keeps updating.")


def test_member_and_admin_texts():
    v = options_page._status_view
    st = dict(state="error", error_kind="config", heartbeat=TUE_NOON, next_try=TUE_NOON + 4 * MIN,
              detail="TST_MASSIVE_API_KEY is not set on this PC; next try 12:04 ET")
    member = v(_col(**st), now=TUE_NOON)
    admin = v(_col(**st), now=TUE_NOON, is_admin=True)
    assert member["label"] == ("The server is not connected to the market data feed yet. Retrying at 12:04 ET "
                               "(in 4 min).")
    assert "Admin" not in member["label"] and "this PC" not in member["label"]
    assert admin["label"].startswith(member["label"] + " Admin: add TST_MASSIVE_API_KEY to app\\.env on Hermes "
                                                       "(re-read within 5 min).")
    assert "Details: TST_MASSIVE_API_KEY is not set on this PC" in admin["label"]
    assert member["empty"]["admin"] == "" and admin["empty"]["admin"].startswith("Admin: add TST_MASSIVE_API_KEY")
    for kind, hint in (("auth", "Admin: fix the key in app\\.env on Hermes (re-read within 5 min)."),
                       ("plan", "Admin: check the Massive subscription."),
                       ("network", "Admin: check Hermes' internet / DNS."),
                       ("http", "Admin: see logs\\screener_collector.log on Hermes.")):
        j = v(_col(state="error", error_kind=kind, detail="raw", heartbeat=TUE_NOON), now=TUE_NOON, is_admin=True)
        assert f" {hint} Details: raw" in j["label"], kind


def test_a_paused_pass_shows_where_it_stopped():
    v = options_page._status_view
    running = {"id": 5, "kind": "eod", "session": "2026-10-09", "started": TUE_NOON - 10 * MIN, "n_symbols": 4512}
    st = dict(state="error", error_kind="auth", heartbeat=TUE_NOON, next_try=TUE_NOON + 5 * MIN, pass_id=5,
              symbols_done=325, symbols_total=4512, universe_n=4512,
              detail="Massive rejected the API key (HTTP 401); next try 12:05 ET")
    rows = {"pass_id": None, "n_underlyings": 300, "n_contracts": 50_000, "empty": False}
    j = v(_col(running=running, **st), rows, now=TUE_NOON)
    assert j["label"] == ("The market data feed rejected the server's access key. Retrying at 12:05 ET (in 5 min). "
                          "Pass paused at 325 / 4,512 underlyings; results already loaded stay on screen.")
    j = v(_col(running=running, **st), {"n_contracts": 0, "empty": True}, now=TUE_NOON)
    assert j["label"].endswith(" Pass paused at 325 / 4,512 underlyings.")
    assert j["empty"]["title"] == "Reading the option market is paused at 325 of 4,512 underlyings."
    assert j["empty"]["body"] == ("The market data feed rejected the server's access key. It resumes where it "
                                  "stopped at 12:05 ET (in 5 min).")
    # pass_paused_at is a TIME (the collector's "paused since"): the count is symbols_done
    http = dict(st, error_kind="http", symbols_done=320, detail="Massive answered HTTP 502 for the option chain",
                progress={"pass_paused_at": "2026-10-06T16:00:00+00:00"})
    j = v(_col(running=running, **http), rows, now=TUE_NOON)
    assert "Pass paused at 320 / 4,512 underlyings" in j["label"]
    # an idle collector reports its LAST pass's counts: no "paused at" then
    idle = dict(st, state="idle", error_kind=None, detail="Up to date.", next_try=None)
    assert "paused" not in v(_col(**idle), rows, now=TUE_NOON)["label"]


@pytest.mark.parametrize("kind", ["http", "plan"])
def test_a_universe_alert_during_the_first_pass_is_not_a_pause(kind):
    """A first start: one page of the list failed (the walk resumes in 60 s) while the pass
    reads the stocks filed so far - the pass is NOT paused, the panel shows it reading."""
    v = options_page._status_view
    running = {"id": 1, "kind": "eod", "session": "2026-10-09", "started": TUE_NOON - 5 * MIN, "n_symbols": 2}
    st = dict(state="error", error_kind=kind, heartbeat=TUE_NOON, next_try=TUE_NOON + MIN, pass_id=1,
              symbols_done=0, symbols_total=2, universe_n=2, progress={"pass_paused_at": None},
              detail="universe: Massive answered HTTP 502 for the options contracts list - nothing can be "
                     "screened until the list of optionable stocks is read; next try 12:01 ET")
    j = v(_col(running=running, **st), {"n_contracts": 0, "empty": True}, now=TUE_NOON)
    assert "paused" not in j["label"].lower()
    assert j["empty"]["title"] == "Step 2 of 2: reading the option market (Fri Oct 9 close)."
    assert j["empty"]["body"].startswith("0 of 2 underlyings read.")
    # the collector's newer wording (stocks filed: "the universe refresh paused, the rest carries on")
    st["detail"] = ("universe: Massive answered HTTP 502 for the options contracts list - the universe refresh "
                    "paused, the rest carries on; next try 12:01 ET")
    j = v(_col(running=running, **st), {"n_contracts": 0, "empty": True}, now=TUE_NOON)
    assert "paused at" not in j["label"] and not j["empty"]["title"].startswith("Reading the option market is paused")


def test_an_empty_list_of_optionable_stocks_is_not_called_an_empty_pass():
    from app.services import scr_collector

    v = options_page._status_view
    st = dict(state="error", error_kind="empty", heartbeat=TUE_NOON, next_try=TUE_NOON + 15 * MIN, universe_n=0,
              detail=scr_collector.UNIVERSE_EMPTY_TEXT + scr_collector.NO_UNIVERSE_SUFFIX + "; next try 12:15 ET",
              last_error=scr_collector.UNIVERSE_EMPTY_TEXT)
    j = v(_col(**st), {"n_contracts": 0, "empty": True}, now=TUE_NOON)
    assert j["dot"] == "rose" and "market pass" not in j["label"]
    assert j["label"] == ("The market data feed returned an empty list of optionable stocks. Retrying at 12:15 ET "
                          "(in 15 min).")
    assert j["empty"]["title"] == "No option data yet - the list of optionable stocks could not be read."
    # an older collector's row (no error_kind): the same words from its text
    j = v(_col(**dict(st, error_kind=None)), {"n_contracts": 0, "empty": True}, now=TUE_NOON)
    assert j["error_kind"] == "empty" and j["label"].startswith("The market data feed returned an empty list")
    # with a pass reading the stocks filed so far: the panel shows the pass, not "the last pass read nothing"
    running = {"id": 1, "kind": "eod", "session": "2026-10-09", "n_symbols": 2}
    j = v(_col(running=running, **dict(st, pass_id=1, symbols_done=1, symbols_total=2, universe_n=2)),
          {"n_contracts": 0, "empty": True}, now=TUE_NOON)
    assert j["label"].startswith("The market data feed returned an empty list") and "paused" not in j["label"]
    assert j["empty"]["title"] == "Step 2 of 2: reading the option market (Fri Oct 9 close)."
    # an empty MARKET PASS keeps T-47
    j = v(_col(state="error", error_kind="empty", heartbeat=TUE_NOON, universe_n=3,
               detail="eod pass 3 read no option data: Massive returned no contracts (3 of 3 underlyings) - "
                      "market passes paused, the rest carries on"), now=TUE_NOON)
    assert j["label"] == "The last market pass read no option data."


def test_the_data_line_skips_a_pass_that_read_nothing():
    """v4.136 left a finished EOD pass that read nothing; the first real pass runs now. The
    line names neither the empty pass's session nor its finish - it says the first pass runs."""
    v = options_page._status_view
    head = "Massive · 15-min delayed · prices estimated from IV · "
    zero = {"id": 1, "kind": "eod", "session": "2026-10-09", "finished": TUE_NOON - 60 * MIN, "n_symbols": 4512,
            "n_ok": 0, "n_contracts": 0}
    running = {"id": 2, "kind": "eod", "session": "2026-10-09", "n_symbols": 4512}
    st = dict(state="pass", pass_id=2, symbols_done=1240, symbols_total=4512, universe_n=4512, heartbeat=TUE_NOON)
    meta = {"pass_id": 1, "pass_kind": "eod", "session": "2026-10-09", "finished": "2026-10-06T15:00:00Z",
            "pass_contracts": 0, "real_pass_id": None, "real_pass_kind": None, "real_session": None,
            "real_finished": None, "n_contracts": 52_000, "n_underlyings": 1200, "empty": False}
    col = dict(_col(last=zero, running=running, **st), real_pass=None)
    j = v(col, meta, now=TUE_NOON)
    assert j["line"] == head + "first pass: 1,240 / 4,512 read · 1,200 underlyings · 52,000 contracts"
    assert v(col, None, now=TUE_NOON)["line"].startswith(head + "first pass: 1,240 / 4,512 read")
    # an older real pass under the newer empty one: the data comes from the real one
    real = dict(zero, id=0, session="2026-10-08", finished=_dt.datetime(2026, 10, 5, 20, 30), n_ok=4500,
                n_contracts=990_000)
    meta2 = dict(meta, real_pass_id=0, real_pass_kind="eod", real_session="2026-10-08",
                 real_finished="2026-10-05T20:30:00Z")
    col2 = dict(_col(last=zero, **dict(st, state="idle")), real_pass=real)
    assert "· data: Thu Oct 8 close (read Mon 16:30 ET) ·" in v(col2, meta2, now=TUE_NOON)["line"]
    assert "· data: Thu Oct 8 close (read Mon 16:30 ET)" in v(col2, None, now=TUE_NOON)["line"]


def test_the_page_reads_the_frame_once_and_builds_no_spec(client, fake, monkeypatch):
    """An empty frame makes each frame read wait up to 3 s for a reload: the page (v4.159: the
    surface only) builds no screener spec and reads the frame summary exactly once."""
    reads = []

    def one_read():
        reads.append(1)
        return {"n_contracts": 0, "empty": True, "reloading": True}

    monkeypatch.setattr(fake, "spec", _no_spec)
    monkeypatch.setattr(fake, "frame_meta", one_read)
    boot = _boot(client.get("/options").text)
    assert len(reads) == 1
    assert boot["status"]["frame"] == {"n_contracts": 0, "empty": True, "reloading": True}
    assert boot["status"]["empty"]["title"]                  # the panel is there on the first paint


def test_the_crash_file_shows_when_the_collector_could_not_start(client, fake, state_file):
    state_file.parent.mkdir(parents=True)
    state_file.write_text(json.dumps({
        "state": "error", "error_kind": "startup",
        "detail": "The collector could not start on the server: ModuleNotFoundError: No module named 'numpy'. "
                  "- see logs\\screener_collector.log",
        "last_error": "ModuleNotFoundError: No module named 'numpy'",
        "heartbeat": "2026-10-10T04:00:00+00:00", "pid": 4242, "source": "massive",
        "written_by": "dashboard_tst/deploy/screener_collector.py"}), encoding="utf-8")
    j = client.get("/options/api/status").json()
    assert j["source"] == "file" and j["dot"] == "rose"
    assert j["alert"] == "The collector could not start on the server: ModuleNotFoundError: No module named 'numpy'."
    assert j["empty"]["title"] == "No option data yet - the market data collector could not start."
    assert j["empty"]["body"] == j["alert"] and j["empty"]["admin"] == ""
    html = client.get("/options").text
    m = re.search(r'<div id="scrCollectorAlert"([^>]*)>(.*?)</div>', html, re.S)
    assert m and "hidden" not in m.group(1) and "scr-alert-rose" in m.group(1)
    assert "could not start on the server" in m.group(2)
    # the deploy script's own file, with no kind and only the detail's tail: still the start failure
    v = options_page._status_view(_col(state="error", written_by="dashboard_tst/deploy/screener_collector.py",
                                       last_error="init_screener_db failed: locked", heartbeat=TUE_NOON - 600 * MIN),
                                  now=TUE_NOON)
    assert v["dot"] == "rose" and v["alert"] == "The collector could not start on the server: init_screener_db failed: locked."


def test_a_newer_status_file_wins_over_an_older_db_row(client, fake, screener_url, state_file):
    from app import screener_db
    from app.screener_models import ScrStatus

    now = _dt.datetime.now(_dt.timezone.utc).replace(tzinfo=None)
    with screener_db.session() as s:
        s.add(ScrStatus(id=1, state="idle", detail="from the db", heartbeat=now - _dt.timedelta(hours=1)))
        s.commit()
    state_file.parent.mkdir(parents=True)

    def write(hb, detail):
        state_file.write_text(json.dumps({
            "state": "universe", "detail": detail, "heartbeat": hb.isoformat() + "+00:00",
            "progress": {"universe_pages": 3}, "written_by": "dashboard_tst/app/services/scr_collector.py"}),
            encoding="utf-8")

    write(now, "from the file")
    j = client.get("/options/api/status").json()
    assert j["source"] == "file" and j["state"] == "universe" and j["dot"] == "green"
    assert j["label"] == "Collector: from the file" and j["collector"]["progress"] == {"universe_pages": 3}
    write(now - _dt.timedelta(hours=2), "older file")
    j = client.get("/options/api/status").json()
    assert j["source"] == "db" and j["state"] == "idle" and j["dot"] == "amber"      # the db row, an hour old
    state_file.write_text("{not json", encoding="utf-8")
    assert client.get("/options/api/status").json()["source"] == "db"


def test_the_empty_panel_for_each_branch():
    v = options_page._status_view
    E = {"n_contracts": 0, "empty": True}

    def p(col, meta=E, **kw):
        return v(col, meta, now=TUE_NOON, **kw)["empty"]

    e = p({})                                                                    # no status row
    assert e == {"title": "No option data yet - the market data collector is not running.",
                 "body": "TradeHunter reads the whole US option market from Massive with a collector on the "
                         "server. It has never reported in, so there is nothing to screen yet.", "admin": ""}
    assert p({}, is_admin=True)["admin"] == (
        "Hermes: powershell -ExecutionPolicy Bypass -File deploy\\setup_screener_task.ps1 -StartNow, then read "
        "logs\\screener_collector.log.")
    stale = _col(state="pass", heartbeat=TUE_NOON - 120 * MIN)                  # stale
    assert p(stale)["title"] == ("No option data yet - the collector stopped reporting 2 h ago (it was reading the "
                                 "option market).")
    assert p(stale, is_admin=True)["admin"] == "Hermes: Start-ScheduledTask -TaskName TST-Options-Screener."
    prog = {"universe_pages": 312, "universe_symbols": 1840,                    # universe running
            "universe_started": (TUE_NOON - 4 * MIN).isoformat() + "+00:00"}
    e = p(_col(state="universe", heartbeat=TUE_NOON, progress=prog))
    assert e["title"] == "Step 1 of 2: reading the list of optionable stocks."
    assert e["body"] == ("Page 312 of Massive's option contract list (1,840 stocks so far, started 4 min ago). "
                         "Results appear here as soon as the first stocks' option chains are read; this page "
                         "refreshes by itself.")
    assert p(_col(state="universe", heartbeat=TUE_NOON))["body"].startswith("Reading Massive's option contract list")
    e = p(_col(state="error", error_kind="http", heartbeat=TUE_NOON, next_try=TUE_NOON + MIN,   # universe error
               detail="universe: Massive answered HTTP 502 for the options contracts list - the universe refresh "
                      "paused, the rest carries on; next try 12:01 ET", progress={"universe_pages": 40}))
    assert e["title"] == "No option data yet - the list of optionable stocks could not be read."
    assert e["body"] == ("The market collector hit an unexpected problem. The collector tries again at 12:01 ET "
                         "(in 1 min), continuing from page 41.")
    e = p(_col(state="error", error_kind="empty", heartbeat=TUE_NOON, detail="Massive returned an empty options "
               "list (/v3/reference/options/contracts) - the universe refresh paused, the rest carries on"))
    assert e["body"] == "Massive returned an empty options list. The collector tries again by itself."
    running = {"id": 1, "kind": "eod", "session": "2026-10-09", "n_symbols": 4512}
    e = p(_col(running=running, state="pass", pass_id=1, symbols_done=1240, symbols_total=4512,   # pass running
               universe_n=4512, heartbeat=TUE_NOON))
    assert e["title"] == "Step 2 of 2: reading the option market (Fri Oct 9 close)."
    assert e["body"] == ("1,240 of 4,512 underlyings read. Results appear within a minute and grow every couple of "
                         "minutes as more are read; this page refreshes by itself.")
    cyc = dict(running, kind="cycle", session="2026-10-06")
    assert p(_col(running=cyc, state="pass", pass_id=1, symbols_total=4512, universe_n=4512,
                  heartbeat=TUE_NOON))["title"] == "Step 2 of 2: reading the option market (live, 15-min delayed)."
    e = p(_col(running=running, state="error", error_kind="network", pass_id=1, symbols_done=325,  # paused
               symbols_total=4512, universe_n=4512, heartbeat=TUE_NOON, next_try=TUE_NOON + 5 * MIN,
               detail="could not reach Massive for the option chain; next try 12:05 ET"))
    assert e["title"] == "Reading the option market is paused at 325 of 4,512 underlyings."
    assert e["body"] == ("The server cannot reach the market data feed right now. It resumes where it stopped at "
                         "12:05 ET (in 5 min).")
    last0 = {"id": 3, "kind": "eod", "session": "2026-10-09", "finished": TUE_NOON - 30 * MIN,     # an empty pass
             "n_symbols": 4512, "n_ok": 0, "n_contracts": 0}
    e = p(_col(last=last0, state="error", error_kind="empty", universe_n=4512, heartbeat=TUE_NOON,
               next_try=TUE_NOON + 10 * MIN,
               detail="eod pass 3 read no option data: Massive answered HTTP 502 for the option chain (4,512 of "
                      "4,512 underlyings) - market passes paused, the rest carries on; next try 12:10 ET"))
    assert e["title"] == "The last market pass (Fri Oct 9 close) read no option data."
    assert e["body"] == ("eod pass 3 read no option data: Massive answered HTTP 502 for the option chain (4,512 "
                         "of 4,512 underlyings). The collector tries again at 12:10 ET (in 10 min).")
    e = p(_col(last=last0, universe_n=4512, heartbeat=TUE_NOON, detail="Up to date."))           # ... idle
    assert e["title"] == "The last market pass (Fri Oct 9 close) read no option data."
    full = dict(last0, n_ok=4500, n_contracts=1_200_000)                                          # loading
    e = p(_col(last=full, universe_n=4512, heartbeat=TUE_NOON, detail="Up to date."),
          {"n_contracts": 0, "empty": True, "reloading": True})
    assert e is None      # v4.170: the surface reads the pass from the DB - no "loading into the screener" panel
    e = p(_col(universe_n=4512, heartbeat=TUE_NOON, detail="Waiting for the next market pass."))  # idle, nothing
    assert e == {"title": "No option data yet.", "body": "Collector: Waiting for the next market pass.", "admin": ""}
    # data on screen and a finished pass: no panel
    meta = {"pass_id": 3, "pass_kind": "eod", "session": "2026-10-09", "finished": "2026-10-06T15:30:00Z",
            "n_underlyings": 4500, "n_contracts": 1_200_000, "empty": False}
    assert v(_col(last=full, universe_n=4512, heartbeat=TUE_NOON), meta, now=TUE_NOON)["empty"] is None


def test_warnings_and_silent_failures_are_amber():
    v = options_page._status_view
    w = "Universe refresh failed 07:31 ET (Massive answered HTTP 502); next try 07:46 ET - yesterday's list in use."
    j = v(_col(state="pass", detail="Reading the option market.", warn=w, heartbeat=TUE_NOON, universe_n=4512),
          now=TUE_NOON)
    assert j["dot"] == "amber" and j["warn"] == w and j["label"] == "Collector: Reading the option market. " + w
    j = v(_col(detail="waiting for the universe", heartbeat=TUE_NOON,
               last_error="universe: Massive answered HTTP 502 for the options contracts list"), now=TUE_NOON)
    assert j["dot"] == "amber"
    assert j["label"] == ("Collector: waiting for the universe. The last attempt failed: universe: Massive answered "
                          "HTTP 502 for the options contracts list.")
    last0 = {"id": 3, "kind": "eod", "session": "2026-10-09", "finished": TUE_NOON - 30 * MIN, "n_contracts": 0}
    j = v(_col(last=last0, universe_n=4512, heartbeat=TUE_NOON, detail="Up to date."),
          {"n_contracts": 0, "empty": True}, now=TUE_NOON)
    assert j["dot"] == "amber" and j["label"].endswith("The last market pass (Fri Oct 9 close) read no option data.")


def test_the_data_line_wording():
    v = options_page._status_view
    eod = {"id": 3, "kind": "eod", "session": "2026-10-09", "finished": _dt.datetime(2026, 10, 10, 16, 9),
           "n_symbols": 4512, "n_ok": 4500, "n_contracts": 1_020_000}
    meta = {"pass_id": 3, "pass_kind": "eod", "session": "2026-10-09", "finished": "2026-10-10T16:09:00Z",
            "n_underlyings": 4500, "n_contracts": 1_020_000, "empty": False}
    head = "Massive · 15-min delayed · prices estimated from IV · "
    col = _col(last=eod, heartbeat=SAT_NOON, universe_n=4512)
    j = v(col, meta, now=SAT_NOON)
    assert j["line"] == head + "data: Fri Oct 9 close (read Sat 12:09 ET) · 4,500 underlyings · 1.02M contracts"
    assert v(col, None, now=SAT_NOON)["line"] == j["line"]          # no engine: the same words from the pass
    # the frame is still empty though the pass stored rows: the pass's counts, never "0 contracts"
    assert v(col, {"n_contracts": 0, "n_underlyings": 0, "empty": True}, now=SAT_NOON)["line"] == j["line"]
    cyc = dict(eod, kind="cycle", session="2026-10-12", finished=_dt.datetime(2026, 10, 12, 15, 45))
    cmeta = dict(meta, pass_kind="cycle", session="2026-10-12", finished="2026-10-12T15:45:00Z")
    now = _dt.datetime(2026, 10, 12, 15, 50)
    assert "· data: Mon Oct 12 11:45 ET ·" in v(_col(last=cyc, heartbeat=now), cmeta, now=now)["line"]
    j = v(_col(universe_n=4512, heartbeat=TUE_NOON), {"n_contracts": 0, "empty": True}, now=TUE_NOON)
    assert j["line"] == head + "list of optionable stocks 4,512 · none read yet"
    running = {"id": 1, "kind": "eod", "session": "2026-10-09", "n_symbols": 4512}
    first = dict(state="pass", pass_id=1, symbols_done=1240, symbols_total=4512, universe_n=4512, heartbeat=TUE_NOON)
    j = v(_col(running=running, **first), {"n_contracts": 52_000, "n_underlyings": 1200, "empty": False,
                                           "pass_id": None}, now=TUE_NOON)
    assert j["line"] == head + "first pass: 1,240 / 4,512 read · 1,200 underlyings · 52,000 contracts"
    hist = dict(first, history_total=4512, history_done_n=0, progress={"stock_days_pending": 312})
    assert v(_col(running=running, **hist), None, now=TUE_NOON)["line"].endswith(
        "· IV history starts after the stock prices")
    hist.update(history_done_n=1204, progress={})
    assert v(_col(running=running, **hist), None, now=TUE_NOON)["line"].endswith("· IV rank: building (1,204 / 4,512)")
    hist.update(history_done_n=4512)
    assert v(_col(running=running, **hist), None, now=TUE_NOON)["line"].endswith("· IV history 4,512 / 4,512")


def test_the_day_file_iv_history_on_the_line_the_label_and_the_panel():
    """v4.138: the collector's flat lane (progress.flat_*) on the page - its progress on the
    data line and in the empty panel, Massive refusing the files as an amber warning (plain
    words for members, the Flat Files keys for admins); an older collector changes nothing."""
    v = options_page._status_view
    eod = {"id": 3, "kind": "eod", "session": "2026-10-09", "finished": _dt.datetime(2026, 10, 10, 16, 9),
           "n_symbols": 4512, "n_ok": 4500, "n_contracts": 1_020_000}
    meta = {"pass_id": 3, "pass_kind": "eod", "session": "2026-10-09", "finished": "2026-10-10T16:09:00Z",
            "n_underlyings": 4500, "n_contracts": 1_020_000, "empty": False}
    prog = {"flat_state": "building", "flat_days_done": 187, "flat_days_total": 252, "flat_eta_s": 360,
            "flat_error": None}
    st = dict(state="history", heartbeat=TUE_NOON, universe_n=4512, history_total=4512, history_done_n=1204,
              detail="Building IV history from Massive's daily files: 187 of 252 days, about 6 min left.",
              progress=prog)
    j = v(_col(last=eod, **st), meta, now=TUE_NOON)
    assert j["line"].endswith(" · 1.02M contracts · IV rank: building from daily files (187 / 252 days)")
    assert j["dot"] == "green" and j["label"] == "Collector: " + st["detail"]
    assert j["flat"] == {"state": "building", "done": 187, "total": 252, "error": None, "kind": None,
                         "building": True, "blocked": False}
    for state in ("waiting", "retry"):                       # waiting for stock prices / retrying: still building
        got = v(_col(last=eod, **dict(st, progress=dict(prog, flat_state=state))), meta, now=TUE_NOON)
        assert got["line"].endswith("IV rank: building from daily files (187 / 252 days)") and got["dot"] == "green"
    done = dict(prog, flat_state="ready", flat_days_done=252)                    # every day filed
    assert v(_col(last=eod, **dict(st, progress=done)), meta, now=TUE_NOON)["line"].endswith(
        "· IV rank: building (1,204 / 4,512)")
    for old in (None, {}, {"history_left": 3}, {"flat_state": "off"}):          # an older collector / the lane off
        got = v(_col(last=eod, **dict(st, progress=old)), meta, now=TUE_NOON)
        assert got["line"].endswith("· IV rank: building (1,204 / 4,512)") and got["dot"] == "green", old
    # Massive refused the files: amber, plain words for members, the keys + the reason for admins
    err = ("Massive did not accept the Flat Files keys for the file list for 2026-10 (HTTP 403, InvalidAccessKeyId) "
           "- copy the Access Key ID and the Secret Access Key again from massive.com/dashboard/keys into app\.env")
    bad = dict(st, state="idle", detail="Up to date with the Fri Oct 9 close; next market pass Mon Oct 12 09:45 ET.",
               progress={"flat_state": "error", "flat_error": err, "flat_days_done": 40, "flat_days_total": 252})
    m = v(_col(last=eod, **bad), meta, now=TUE_NOON)
    a = v(_col(last=eod, **bad), meta, now=TUE_NOON, is_admin=True)
    assert m["dot"] == a["dot"] == "amber" and m["alert"] == m["label"]
    assert m["label"] == "Collector: " + bad["detail"] + " " + options_page._FLAT_PAUSED
    assert "TST_MASSIVE_S3" not in m["label"] and "Admin" not in m["label"] and "403" not in m["label"]
    assert a["label"].startswith(m["label"] + " Admin: check TST_MASSIVE_S3_KEY_ID and TST_MASSIVE_S3_SECRET in "
                                              "app\.env on Hermes")
    assert a["label"].endswith(" Details: " + err[:300])
    assert m["line"].endswith("· IV rank: building (1,204 / 4,512)")       # (no "building from daily files")
    # the collector's own error wins over the files' warning
    e = v(_col(**dict(bad, state="error", error_kind="network", detail="could not reach Massive")), now=TUE_NOON)
    assert e["dot"] == "rose" and options_page._FLAT_PAUSED not in e["label"]
    # the empty panel says the same
    E = {"n_contracts": 0, "empty": True}
    e = v(_col(**dict(st, state="idle", detail="Waiting for the next market pass.")), E, now=TUE_NOON)["empty"]
    assert e == {"title": "No option data yet.", "admin": "",
                 "body": "Collector: Waiting for the next market pass. IV rank: building from daily files (187 / "
                         "252 days)."}
    running = {"id": 1, "kind": "eod", "session": "2026-10-09", "n_symbols": 4512}
    e = v(_col(running=running, state="pass", pass_id=1, symbols_done=1240, symbols_total=4512, universe_n=4512,
               heartbeat=TUE_NOON, progress=prog), E, now=TUE_NOON)["empty"]
    assert e["body"].endswith("this page refreshes by itself. IV rank: building from daily files (187 / 252 days).")
    member = v(_col(**dict(bad, detail="Waiting for the next market pass.")), E, now=TUE_NOON)["empty"]
    admin = v(_col(**dict(bad, detail="Waiting for the next market pass.")), E, now=TUE_NOON, is_admin=True)["empty"]
    assert member["body"] == "Collector: Waiting for the next market pass. " + options_page._FLAT_PAUSED
    assert member["admin"] == "" and admin["admin"] == options_page._FLAT_ADMIN + " Details: " + err


def test_the_day_file_warnings_say_what_is_wrong():
    """v4.138: three day-file warnings, each in its own words - Massive refused the files
    (auth / plan, or no kind from an older collector), the files keep failing for another
    reason (network / http / missing / a bug: the REST reads took over), the lane off WITH a
    reason (keys set but a setup problem on Hermes) - amber, plain words for members and the
    fix plus the collector's full reason for admins, on the label and on the empty panel. Off
    without a reason (no keys) and a short retry stay green."""
    v = options_page._status_view
    eod = {"id": 3, "kind": "eod", "session": "2026-10-09", "finished": _dt.datetime(2026, 10, 10, 16, 9),
           "n_symbols": 4512, "n_ok": 4500, "n_contracts": 1_020_000}
    meta = {"pass_id": 3, "pass_kind": "eod", "session": "2026-10-09", "finished": "2026-10-10T16:09:00Z",
            "n_underlyings": 4500, "n_contracts": 1_020_000, "empty": False}
    idle = dict(state="idle", heartbeat=TUE_NOON, universe_n=4512, history_total=4512, history_done_n=1204,
                detail="Up to date with the Fri Oct 9 close; next market pass Mon Oct 12 09:45 ET.")
    boto = "boto3 is not installed on this PC - run: pip install -r app\\requirements.txt"
    net = ("could not reach Massive Flat Files for the file list for 2026-10 after 5 tries "
           "(EndpointConnectionError: Could not connect)")
    cases = [
        ({"flat_state": "error", "flat_kind": "plan", "flat_error": "Massive refused ..."},
         options_page._FLAT_PAUSED, options_page._FLAT_ADMIN),
        ({"flat_state": "error", "flat_kind": "network", "flat_error": net},
         options_page._FLAT_FAILING, options_page._FLAT_FAIL_ADMIN),
        ({"flat_state": "error", "flat_kind": "http", "flat_error": "Massive Flat Files answered HTTP 409"},
         options_page._FLAT_FAILING, options_page._FLAT_FAIL_ADMIN),
        ({"flat_state": "error", "flat_kind": "error", "flat_error": "boom"},
         options_page._FLAT_FAILING, options_page._FLAT_BUG_ADMIN),
        ({"flat_state": "off", "flat_kind": "config", "flat_error": boto},
         options_page._FLAT_SETUP, options_page._FLAT_SETUP_ADMIN),
    ]
    E = {"n_contracts": 0, "empty": True}
    for prog, member_words, admin_words in cases:
        prog = dict(prog, flat_days_done=40, flat_days_total=252)
        st = dict(idle, progress=prog)
        m = v(_col(last=eod, **st), meta, now=TUE_NOON)
        a = v(_col(last=eod, **st), meta, now=TUE_NOON, is_admin=True)
        assert m["dot"] == a["dot"] == "amber", prog
        assert m["label"] == "Collector: " + idle["detail"] + " " + member_words, prog
        assert "Admin" not in m["label"] and "TST_MASSIVE_S3" not in m["label"] and "pip" not in m["label"]
        assert a["label"] == m["label"] + " " + admin_words + " Details: " + prog["flat_error"], prog
        assert m["line"].endswith("· IV rank: building (1,204 / 4,512)")        # the REST progress, not the files'
        assert m["flat"]["kind"] == prog["flat_kind"] and m["flat"]["blocked"] is (prog["flat_state"] == "off")
        em = v(_col(**dict(st, detail="Waiting for the next market pass.")), E, now=TUE_NOON)["empty"]
        ea = v(_col(**dict(st, detail="Waiting for the next market pass.")), E, now=TUE_NOON, is_admin=True)["empty"]
        assert em["body"] == "Collector: Waiting for the next market pass. " + member_words and em["admin"] == ""
        assert ea["admin"] == admin_words + " Details: " + prog["flat_error"]
    # the setup reason reaches the admin whole (the fix included)
    a = v(_col(last=eod, **dict(idle, progress={"flat_state": "off", "flat_kind": "config", "flat_error": boto})),
          meta, now=TUE_NOON, is_admin=True)
    assert a["label"].endswith("Details: " + boto)
    # off WITHOUT a reason (no keys) and a short retry (not handed over yet) stay green
    for quiet in ({"flat_state": "off", "flat_error": None},
                  {"flat_state": "retry", "flat_kind": "network", "flat_error": net, "flat_days_done": 40,
                   "flat_days_total": 252}):
        got = v(_col(last=eod, **dict(idle, progress=quiet)), meta, now=TUE_NOON, is_admin=True)
        assert got["dot"] == "green" and "Admin" not in got["label"], quiet
    got = v(_col(last=eod, **dict(idle, progress={"flat_state": "retry", "flat_kind": "network", "flat_error": net,
                                                   "flat_days_done": 40, "flat_days_total": 252})), meta, now=TUE_NOON)
    assert got["line"].endswith("· IV rank: building from daily files (40 / 252 days)")


def test_the_status_api_and_the_first_paint_carry_the_day_file_progress(client, fake, state_file):
    state_file.parent.mkdir(parents=True)
    state_file.write_text(json.dumps({
        "state": "history", "detail": "Building IV history from Massive's daily files: 12 of 252 days.",
        "heartbeat": _dt.datetime.now(_dt.timezone.utc).isoformat(), "universe_n": 4512,
        "progress": {"flat_state": "building", "flat_days_done": 12, "flat_days_total": 252, "flat_eta_s": None,
                     "flat_error": None},
        "written_by": "dashboard_tst/app/services/scr_collector.py"}), encoding="utf-8")
    j = client.get("/options/api/status").json()
    assert j["source"] == "file" and j["line"].endswith("IV rank: building from daily files (12 / 252 days)")
    assert j["flat"]["building"] is True and j["dot"] == "green"
    assert "IV rank: building from daily files (12 / 252 days)" in client.get("/options").text


def test_the_first_paint_and_the_first_poll_say_the_same(client, fake, screener_url):
    from app import screener_db
    from app.screener_models import ScrPass, ScrStatus

    now = _dt.datetime.now(_dt.timezone.utc).replace(tzinfo=None)
    with screener_db.session() as s:
        s.add(ScrStatus(id=1, state="pass", detail="Reading the option market.", heartbeat=now, universe_n=4512,
                        pass_id=2, symbols_done=10, symbols_total=4512))
        s.add(ScrPass(id=1, kind="eod", session="2026-10-09", started=now - _dt.timedelta(hours=2),
                      finished=now - _dt.timedelta(hours=1), n_symbols=4512, n_ok=4500, n_contracts=990_000))
        s.add(ScrPass(id=2, kind="cycle", session="2026-10-12", started=now))
        s.commit()
    boot = _boot(client.get("/options").text)
    j = client.get("/options/api/status").json()
    for k in ("dot", "label", "alert", "line", "empty", "state"):
        assert boot["status"][k] == j[k], k
    assert boot["is_admin"] is False and boot["no_data"]


def test_the_template_carries_the_alert_the_panel_and_the_boot_status(client, fake):
    html = client.get("/options").text
    for i in ("scrCollectorAlert", "scrEmptyPanel", "scrEmptyTitle", "scrEmptyBody", "scrEmptyAdmin",
              "scrDataState", "scrDot", "scrDataLine"):
        assert f'id="{i}"' in html, i
    boot = _boot(html)
    assert boot["status"]["dot"] == "slate" and boot["status"]["empty"]["title"]
    assert boot["no_data"] == options_page._no_data_text()
    assert "setInterval(pollStatus" not in html and "schedulePoll(pollDelay" in html
    assert "fetch('/options/api/status')" in html          # the polls the surface's countdown reads
    m = re.search(r'<div id="scrCollectorAlert"([^>]*)>(.*?)</div>', html, re.S)
    assert m and "hidden" not in m.group(1) and "The market collector has not started yet" in m.group(2)
    # the fake frame holds data: the panel stays hidden on the first paint
    m = re.search(r'<div id="scrEmptyPanel" class="([^"]*)"', html)
    assert m and "hidden" in m.group(1)


def test_the_panel_is_painted_on_the_server_when_the_market_is_empty(client, fake, monkeypatch):
    monkeypatch.setattr(fake, "frame_meta", lambda: {"n_contracts": 0, "empty": True})
    html = client.get("/options").text
    m = re.search(r'<div id="scrEmptyPanel" class="([^"]*)"', html)
    assert m and "hidden" not in m.group(1)
    assert ">No option data yet - the market data collector is not running.<" in html
    assert _boot(html)["status"]["empty"]["admin"] == ""          # a member: no admin line


def test_admins_get_the_fix_in_the_panel(client, fake, monkeypatch, db, user):
    u = db.get(models.User, user.id)
    u.role = models.ROLE_ADMIN
    db.commit()
    monkeypatch.setattr(fake, "frame_meta", lambda: {"n_contracts": 0, "empty": True})
    j = client.get("/options/api/status").json()
    assert j["empty"]["admin"].startswith("Hermes: powershell -ExecutionPolicy Bypass")
    html = client.get("/options").text
    assert _boot(html)["is_admin"] is True and "setup_screener_task.ps1 -StartNow" in html


# ───────────────────────────────────────── numpy missing ─────────────────────────────────────────

def test_numpy_missing_gives_a_clear_notice_and_the_page_still_renders(client, monkeypatch):
    why = options_page._missing_reason(ModuleNotFoundError("No module named 'numpy'"))
    assert "numpy" in why and "pip install -r app\\requirements.txt" in why
    monkeypatch.setattr(options_page, "_load_engine", lambda: (None, why))
    r = client.get("/options")
    assert r.status_code == 200
    # v4.159: the page is the volatility surface (no screener on it), so the screener's notice is
    # not shown there; the screener API still says why
    assert 'id="volPanelSurface"' in r.text and 'id="scrEngineErr"' not in r.text
    boot = _boot(r.text)
    assert boot["engine_ok"] is False
    for method, url, kw in (("post", "/options/api/run", {"json": {"screen": "long-call", "payload": {}}}),
                            ("post", "/options/api/csv", {"json": {"screen": "long-call", "payload": {}}}),
                            ("get", "/options/api/screens", {}),
                            ("get", "/options/api/spec?screen=long-call", {})):
        res = getattr(client, method)(url, **kw)
        assert res.status_code == 503 and res.json()["code"] == "engine_missing" and "numpy" in res.json()["error"]
    st = client.get("/options/api/status").json()
    assert st["ok"] and st["engine_ok"] is False and "numpy" in st["label"]
    # saved screeners do not need the engine
    assert client.get("/options/api/saved?screen=long-call").json()["items"] == []


def test_the_real_import_path_turns_a_missing_numpy_into_a_reason(monkeypatch):
    for name in [m for m in sys.modules if m == "app.services.screener" or m.startswith("app.services.screener.")]:
        monkeypatch.delitem(sys.modules, name)
    monkeypatch.setitem(sys.modules, "numpy", None)        # "import numpy" now raises ImportError
    eng, why = options_page._load_engine()
    if not (APP_DIR / "services" / "screener" / "engine.py").exists():
        assert eng is None and why                           # the engine is not deployed: a reason, no crash
        return
    if eng is not None:
        pytest.skip("this engine imports numpy lazily (inside its functions)")
    assert "numpy" in why and "pip install" in why


# ───────────────────────────────────────── saved screeners ─────────────────────────────────────────

def _save(client, **body):
    body.setdefault("screen", "bull-put-spread")
    body.setdefault("payload", {"filters": [{"f": "dte", "op": "lte", "hi": 45}]})
    return client.post("/options/api/saved", json=body)


def test_saved_create_update_default_delete(client, db, user):
    j = _save(client, name="  Weekly   puts ").json()
    assert j["ok"] and j["created"] and j["item"]["name"] == "Weekly puts" and j["item"]["is_default"] is False
    a = j["item"]["id"]
    j = _save(client, name="weekly PUTS", payload={"filters": [], "view": "greeks"}).json()
    assert j["created"] is False and j["item"]["id"] == a and j["item"]["name"] == "weekly PUTS"
    assert j["item"]["payload"] == {"filters": [], "view": "greeks", "flag_earnings": False}
    b = _save(client, name="Second", is_default=True).json()["item"]["id"]
    items = client.get("/options/api/saved?screen=bull-put-spread").json()["items"]
    assert [(i["name"], i["is_default"]) for i in items] == [("Second", True), ("weekly PUTS", False)]
    j = client.post(f"/options/api/saved/{a}/default").json()
    assert {i["id"]: i["is_default"] for i in j["items"]} == {a: True, b: False}
    j = client.post(f"/options/api/saved/{a}/default", json={"on": False}).json()
    assert not any(i["is_default"] for i in j["items"])
    j = client.post(f"/options/api/saved/{b}/delete").json()
    assert [i["id"] for i in j["items"]] == [a]
    assert db.query(models.OptionScreen).count() == 1
    # another screen keeps its own list
    assert client.get("/options/api/saved?screen=long-call").json()["items"] == []


def test_saved_validation_and_limits(client, db, user):
    assert _save(client, name="").status_code == 400
    assert _save(client, name="x" * 81).status_code == 400
    assert _save(client, name="ok", screen="Not A Slug!").status_code == 404
    too_many = {"filters": [{"f": "dte", "op": "gte", "lo": i} for i in range(61)]}
    r = _save(client, name="big", payload=too_many)
    assert r.status_code == 400 and "at most 60" in r.json()["error"]
    assert client.post("/options/api/saved", json=["not", "a", "dict"]).status_code == 400
    db.add_all([models.OptionScreen(user_id=user.id, screen_key="bull-put-spread", name=f"s{i:02d}", payload={})
                for i in range(options_page.MAX_SAVED_PER_SCREEN)])
    db.commit()
    r = _save(client, name="one more")
    assert r.status_code == 400 and r.json()["code"] == "limit"
    assert _save(client, name="S07").json()["created"] is False        # updating at the limit still works
    assert _save(client, name="other screen", screen="long-call").json()["created"] is True


def test_saved_screeners_are_private(client, db, user):
    other = models.User(email="other@local.test", display_name="Other", role=models.ROLE_MEMBER,
                        status=models.APPROVED)
    db.add(other)
    db.commit()
    theirs = models.OptionScreen(user_id=other.id, screen_key="bull-put-spread", name="Theirs", payload={})
    db.add(theirs)
    db.commit()
    assert client.get("/options/api/saved?screen=bull-put-spread").json()["items"] == []
    assert client.post(f"/options/api/saved/{theirs.id}/default").status_code == 404
    assert client.post(f"/options/api/saved/{theirs.id}/delete").status_code == 404
    mine = _save(client, name="Theirs").json()          # same name, my own row
    assert mine["created"] is True and mine["item"]["id"] != theirs.id
    db.expire_all()
    assert db.get(models.OptionScreen, theirs.id).user_id == other.id


def test_saved_rows_go_with_the_member(engine, db, user):
    db.add(models.OptionScreen(user_id=user.id, screen_key="long-call", name="A", payload={}))
    db.commit()
    with engine.begin() as c:
        c.execute(sa.text("DELETE FROM users WHERE id = :i"), {"i": user.id})
    assert db.query(models.OptionScreen).count() == 0


# ───────────────────────────────────────── the migration ─────────────────────────────────────────

def test_the_migration_creates_and_drops_option_screens(migrated_url):
    assert "option_screens" in table_names(migrated_url)
    eng = make_engine(migrated_url)
    try:
        cols = {c["name"] for c in sa.inspect(eng).get_columns("option_screens")}
        uniq = sa.inspect(eng).get_unique_constraints("option_screens")
    finally:
        eng.dispose()
    assert cols == {"id", "user_id", "screen_key", "name", "payload", "is_default", "created_at", "updated_at"}
    assert any(set(u["column_names"]) == {"user_id", "screen_key", "name"} for u in uniq)
    downgrade(migrated_url, "7c1e5a9d2b40")
    assert "option_screens" not in table_names(migrated_url)


# ───────────────────────────────────────── the real engine (when it imports) ─────────────────────────────────────────

def test_the_real_engine_on_an_empty_screener_db(client, screener_url):
    try:
        importlib.import_module("app.services.screener.engine")
    except ImportError as exc:
        pytest.skip(f"the screener engine does not import here: {exc}")
    from app.services.screener import frame

    frame.reset()                       # load from the empty test DB, not a cached frame
    try:
        _real_engine_checks(client)
    finally:
        frame.reset()


def _real_engine_checks(client):
    j = client.get("/options/api/screens").json()
    assert j["ok"] and len(j["screens"]) == 33
    keys = [s["key"] for s in j["screens"]]
    assert "options-screener" in keys and "bull-put-spread" in keys
    html = client.get("/options").text
    boot = _boot(html)
    assert boot["engine_ok"] is True and boot["mode"] == "surface"
    # v4.137: the status carries the frame's reloading flag, and the empty panel is painted on the server
    assert boot["status"]["frame"]["empty"] is True and boot["status"]["frame"]["reloading"] is False
    assert boot["no_data"] == "No option data loaded yet."
    m = re.search(r'<div id="scrEmptyPanel" class="([^"]*)"', html)
    assert m and "hidden" not in m.group(1)
    assert boot["status"]["empty"]["title"] == "No option data yet - the market data collector is not running."
    for key in ("options-screener", "bull-put-spread", "long-call-calendar", "short-iron-condor"):
        s = client.get(f"/options/api/spec?screen={key}").json()
        assert s["ok"] and s["fields"] and s["views"], key
        r = client.post("/options/api/run", json={"screen": key, "payload": s["defaults"], "page": 1})
        assert r.status_code == 200, (key, r.text)
        assert r.json()["total"] == 0 and r.json()["rows"] == []
    r = client.post("/options/api/csv", json={"screen": "options-screener", "payload": {}})
    assert r.status_code == 200 and r.headers["content-type"].startswith("text/csv")
    assert client.get("/options/api/status").json()["ok"] is True


# ───────────────────────────────────────── what v4.135 removed stays removed ─────────────────────────────────────────

def test_the_router_serves_the_screener_paths():
    paths = {(r.path, tuple(sorted(r.methods))) for r in options_page.router.routes}
    assert paths == {
        ("/options", ("GET",)),
        ("/options/history", ("GET",)),                     # v4.159: one contract's history, its own window
        ("/options/api/watchlists", ("GET",)),              # v4.165: the surface's watchlist pane
        ("/options/interpolation", ("GET",)),               # v4.209: one interpolated cell opened up (3 tabs)
        ("/options/api/cm/point", ("GET",)),
        ("/options/api/cm/series", ("GET",)),
        ("/options/api/finder", ("GET",)),                  # v4.219: the Option Finder tab
        ("/options/rr", ("GET",)),                          # v4.269: the Reward / risk working window
        ("/options/finder-chart", ("GET",)),                # v4.277: the finder chart in its own window
        ("/options/api/watchlists/remove", ("POST",)),      # v4.267: the watchlist pane's remove button
        ("/options/api/liquidity", ("GET",)),               # v4.186: the pane's option-liquidity verdicts
        ("/options/api/screens", ("GET",)),
        ("/options/api/spec", ("GET",)),
        ("/options/api/run", ("POST",)),
        ("/options/api/csv", ("POST",)),
        ("/options/api/status", ("GET",)),
        ("/options/api/saved", ("GET",)),
        ("/options/api/saved", ("POST",)),
        ("/options/api/saved/{sid}/default", ("POST",)),
        ("/options/api/saved/{sid}/delete", ("POST",)),
        ("/options/api/surface", ("GET",)),                 # v4.139: the volatility surface
        ("/options/api/surface/history", ("GET",)),         # v4.141: each cell's own history behind it
        ("/options/api/surface/cm", ("GET",)),              # v4.171: the interpolated (fixed-horizon) surface
        ("/options/api/surface/xlsx", ("GET",)),            # v4.232: either surface as an Excel workbook
        ("/options/api/history/days", ("GET",)),            # v4.139: the contract history
        ("/options/api/history/chain", ("GET",)),
        ("/options/api/history/contract", ("GET",)),
    }


def test_the_v2_screener_and_page_files_are_gone():
    for mod in ("opt_rules", "opt_screen", "payoff", "opt_legs"):
        with pytest.raises(ModuleNotFoundError):
            importlib.import_module(f"app.services.{mod}")
    for name in ("_opt_basket", "_opt_help", "_opt_results", "_opt_rules", "_opt_status", "_opt_trade",
                 "_payoff_chart"):
        assert not (APP_DIR / "templates" / f"{name}.html").exists(), name
    assert "--po-" not in (APP_DIR / "templates" / "base.html").read_text(encoding="utf-8")


def test_the_massive_pipeline_stays():
    from app.services import black_scholes, massive, opt_collector, opt_massive, opt_store  # noqa: F401

    assert opt_massive.implied_vol is black_scholes.implied_vol
    # the solver round-trips a Black-Scholes price at the platform rate
    from app.services.opt_constants import RISK_FREE

    p = black_scholes.black_scholes(100.0, 95.0, 45 / 365, RISK_FREE, 0.32, "put").price
    assert abs(black_scholes.implied_vol(p, 100.0, 95.0, 45 / 365, "P") - 0.32) < 1e-6
    assert black_scholes.implied_vol(0.0, 100.0, 95.0, 45 / 365, "P") is None
    assert black_scholes.implied_vol(p, 100.0, 95.0, 0, "P") is None
    assert black_scholes.implied_vol(None, 100.0, 95.0, 45 / 365, "C") is None


def test_the_menu_entry_stays():
    """The nav keeps its Options item (the page keeps its require_menu("options") gate in main.py)."""
    from app import menus

    assert ("options", "Volatility Surface", "Options", "/options") in menus.MENUS


def test_a_payload_without_filters_means_the_screen_defaults():
    """No "filters" key = the screen's defaults (the engine's rule, §5); [] = no filters."""
    from app.routes import options_page as op

    clean, err = op._clean_payload({"sort": {"col": "volume", "dir": "desc"}})
    assert err is None and "filters" not in clean and clean["sort"] == {"col": "volume", "dir": "desc"}
    clean, err = op._clean_payload({"filters": []})
    assert err is None and clean["filters"] == []
    clean, err = op._clean_payload(None)
    assert err is None and "filters" not in clean


# ─────────────────── v4.139: the VOLATILITY SURFACE + CONTRACT HISTORY tabs, Option History ───────────────────

def test_the_surface_cells_open_the_contract_history_in_a_new_window(client, fake):
    """v4.159: a click on a surface cell opens /options/history?symbol=&expiry=&right=&strike=&day=
    in a new window - the right is the cell's own (out of the money: put below the price, call
    above), the day the surface's own date or, on the latest pass, the newest history day."""
    html = client.get("/options").text
    for needle in ('id="volPanelSurface"', 'id="volForm"', "/options/api/surface",
                   "'/options/history?' + q.toString()", "window.open(historyUrl(sym, expiry, right, strike, day), '_blank', 'noopener')",
                   "openContract(j.symbol, ex.date, sideOf(j, k), k, day)",
                   "j.source === 'latest' ? ((H.days && H.days.length) ? H.days[0] : null) : j.on",
                   "return k < j.spot ? 'P' : 'C';", "click: contract history in a new window",
                   'class="vol-iv"', 'class="vol-l2"', 'class="vol-l3"'):
        assert needle in html, needle
    # v4.198 (user: "I do not want the small tooltip that cover the larger info box"): no title on a cell of either
    # grid; the click hint lives in the hover cards
    rs_ = html[html.index("function renderSurface("):html.index("function tileLoad(")]
    assert "data-c=\"' + c + '\">' +" in rs_ and "title=\"' +" not in rs_.split("<td class=\"vol-cell")[1][:400]
    rcm_ = html[html.index("function renderCm("):html.index("function cmMoneyWork(")]
    assert "esc(tip)" not in rcm_ and "data-c=\"' + c + '\" style=\"' + cmTint(j, r, c, v) + '\">'" in rcm_
    pop_ = html[html.index("function popoverHtml("):html.index("function showPop(")]
    assert "'<div class=\"vol-cap\">Click: contract history in a new window.</div>'" in pop_
    # v4.199 (user: the chart's dates = the rank window's start and end, the earnings dates stated in the E line's
    # amber; a contract listed after an earnings day still shows the E line): the x axis spans the window
    assert "var endD = dayNum((hs.window && hs.window[1]) || s.last), startD = endD != null ? endD - wd : dayNum(s.first);" in pop_
    assert "return d != null && startD != null && endD != null && d >= startD && d <= endD;" in pop_
    assert "var chart = sparkline(s, cur, win, nowWord, span);" in pop_
    assert "'<span style=\"color:#d97706\">' + esc(e.on) + '</span>'" in pop_ and "Earnings in the window:" in pop_
    sp_ = html[html.index("function sparkline("):html.index("function popoverHtml(")]
    assert "var x0 = span && span.a != null ? Math.min(span.a, pts[0][0]) : pts[0][0];" in sp_
    # v4.201 (user: "if the earning date are too long in the chart, i need it to be slope degree"): the "E" flat at
    # the top, the date sloped 60 degrees up the line from its foot (mirrored at the right edge)
    # v4.202 (user: "the earning date put on top of the chart, the height of the info box can be higher"): taller chart,
    # the sloped "E date" in the top band above the plot
    assert "var w = 300, hgt = 120, padL = 4, padR = 50, padT = 46, padB = 16, pts = s.series || [];" in sp_
    assert "transform=\"rotate(' + rot + ' ' + lx.toFixed(1) + ' ' + ly + ')\"" in sp_
    assert "var lx = right ? xn - 2 : xn + 2, rot = right ? 25 : -25;" in sp_   # v4.204: 25 degrees, fits the band
    assert "var right = place === 'l' || place === 'L', ly = padT - 3;" in sp_ and "if (place === 'n') return;" in sp_ and "var EP = earnPlace(EL.map(function (e) { return X(e.d); }), 0, w - 2);" in sp_
    assert "(short ? '<title>' + esc(e.on) + '</title>' : '') + '</text>'" in sp_ and "'E ' + e.on;" in sp_ and "text-anchor=\"middle\">E<title>' + esc(e.on) + '</title></text>'" in sp_
    assert ".vol-pop .vol-earn-dt { fill: #d97706; font-size: 9px; font-weight: 600; }" in html
    assert ".vol-pop svg { display: block; width: 100%; height: 8rem; margin-top: .35rem; }" in html   # v4.203: not squeezed
    # v4.205 (user: "for the model price I need you to show workings in info box ... a separate calculation"): the
    # Black-Scholes working recomputed on the page from the pass's spot, the strike, days / 365, the rate the
    # answer carries and the cell's IV, beside the stored figure
    mw = html[html.index("function modelWorkHtml("):html.index("function figsHtml(")]
    assert "var S = +j.spot, K = +k, days = ex && ex.dte != null ? +ex.dte : null, r = j.rate != null ? +j.rate : 0.04;" in mw
    assert "var iv = cur != null ? +cur / 100 : null;" in mw and "T = Math.max(days, 0.5) / 365" in mw
    assert "var d1 = (Math.log(S / K) + (r + iv * iv / 2) * T) / sT, d2 = d1 - sT, disc = Math.exp(-r * T);" in mw
    assert "price = isCall ? S * normCdf(d1) - K * disc * normCdf(d2) : K * disc * normCdf(-d2) - S * normCdf(-d1);" in mw
    assert "return popPanel('Model price', '<div class=\"vol-pop-row\"><span>Black-Scholes, from the inputs below</span>" in mw
    assert "the same as the pass stored." in mw and "No dividend; T has a half-day floor." in mw
    assert "function normCdf(z) {" in html and "0.3275911" in html
    assert "figsHtml(j, xf), modelWorkHtml(j, xf, k, ex, cur)) + rankPanel(j, k, ex.date);" in html
    assert ".vol-pop .vol-pop-sec { border-top: 1px solid var(--tv-border);" in html
    # v4.206 (user: "separated by way of separator so that each information is neatly separated"): a rule before
    # the history block, the earnings row, the chart, the click hint (both cards)
    assert ".vol-pop .vol-sep { border: 0; border-top: 1px solid var(--tv-border); margin: .4rem 0 .3rem; }" in html
    pop6 = html[html.index("function popoverHtml("):html.index("function showPop(")]
    # v4.207 (user: "use panel to separate the following: Greeks / Volatility / Model Price"): three titled panels,
    # the rules now only inside the Volatility panel (before the earnings row and the chart)
    assert "function popPanel(title, body)" in html and "'<div class=\"vol-panel\"><div class=\"vol-panel-t\">' + title + '</div>' + body + '</div>'" in html
    assert "return h + popPanel('Greeks', figs || '') + popPanel('Volatility', vol + (extra || '')) + (model || '') +" in pop6
    assert pop6.count("'<hr class=\"vol-sep\">'") == 2
    assert ".vol-pop .vol-panel { border: 1px solid var(--tv-border); border-radius: .4rem;" in html
    assert ".vol-pop .vol-panel-t { font-size: 10px; text-transform: uppercase;" in html
    fg = html[html.index("function figsHtml("):html.index("var GREY = ")]
    assert "rows.push(['Model price'" not in fg                     # the model price has its own panel
    cmp6 = html[html.index("function cmPopHtml("):html.index("function placePop(")]
    assert "h += '<hr class=\"vol-sep\">' + '<div class=\"vol-cap\">Click: the interpolation page in a new window" in cmp6
    assert "'\">' + esc(fromIso) + '</text>'" in sp_ and "text-anchor=\"end\">' + esc(toIso) + '</text></svg>'" in sp_
    assert ".vol-grid td.vol-cell { cursor: pointer; }" in html
    # squarish cells, the IV figure centred both ways; an empty reserved line takes no room
    assert "vertical-align: middle; text-align: center; position: relative;" in html
    assert ".vol-grid .vol-l2:empty, .vol-grid .vol-l3:empty { display: none; }" in html
    # the old #history link is sent to the history window
    assert "location.replace('/options/history'" in html


def test_the_surface_tiles_are_configurable(client, fake):
    """v4.166 (user: "configurable tiles in the vol surface ... the top to show the greeks. the
    bottom will show the last price"): a Tile block in the controls pane - Delta / Gamma / Theta /
    Vega for the top line (Delta + Theta on), the IV in the middle, Last / Model price / OI /
    Volume / Nothing for the bottom (Last on) - remembered in th.vol.tile; the cell renderer and
    the hover card read j.extra; a change repaints without a new request."""
    html = client.get("/options").text
    for needle in ('<details id="volTile"', 'id="volTileSum"', 'id="volTileBottom"',
                   'id="volTileNote"', "Greeks and prices are on the latest pass only",
                   "'th.vol.tile'", "var TILE_DEFAULT = {g: ['d', 't'], b: 'last'};",
                   "var x = extraAt(j, r, c);", "'<div class=\"vol-l2\">' + tileTop(x) + '</div><div class=\"vol-iv\">'",
                   "'<div class=\"vol-l3\">' + tileBottom(x) + '</div></td>'",
                   "figsHtml(j, xf), modelWorkHtml(j, xf, k, ex, cur)) + rankPanel(j, k, ex.date);", "j.has_greeks === false",
                   "$('volTile').addEventListener('change', function () { tileRead(); paintTiles(); });",
                   "Model price", "Open interest", "'Delta'", "'Gamma'", "'Theta'", "'Vega'",
                   "g[2].charAt(0) + ' ' + greekText("):      # v4.168: the initials D G T V, not the signs
        assert needle in html, needle
    # v4.208 (user: "only 2 line which will only show 2 greeks at any time, Delta and Theta by default, then Gamma
    # and Vega ... switch with a dropdown menu above the table"): the pair dropdown, no greek checkboxes
    assert 'id="volTileTop"' not in html and 'id="volTileD"' not in html
    assert '<select id="volGreeks" class="vol-sel">' in html
    assert '<option value="dt" selected>Delta &amp; Theta</option>' in html and '<option value="gv">Gamma &amp; Vega</option>' in html
    assert "var PAIRS = {dt: ['d', 't'], gv: ['g', 'v']};" in html
    assert "$('volGreeks').addEventListener('change', function () { tileRead(); paintTiles(); });" in html
    assert "TILE.g = (PAIRS[$('volGreeks') ? $('volGreeks').value : 'dt'] || PAIRS.dt).slice();" in html
    assert "height: 3.1rem;" in html and "height: 3.75rem" not in html       # the shorter tile
    assert 'name="volTileB" value="last" checked' in html
    for v in ("price", "oi", "vol", "none"):
        assert f'name="volTileB" value="{v}">' in html, v
    # the Tile block sits in the controls pane, after the form
    ctl = html[html.index('id="volCtlPane"'):html.index('id="volLegend"')]
    assert ctl.index('id="volForm"') < ctl.index('id="volTile"')
    # a repaint does not ask the server again
    paint = html[html.index("function paintTiles("):html.index("function figsHtml(")]
    assert "getJSON" not in paint and "fetch(" not in paint and "runSurface" not in paint
    # the greeks: 2 decimals, no leading zero; OI / volume in thousands with k
    assert "if (s.charAt(0) === '0') s = s.slice(1);" in html and "+ 'k';" in html
    assert ".vol-grid .vol-l2 { font-size: 9px;" in html and ".vol-grid .vol-l3 { font-size: 9px;" in html


def test_the_history_window_renders_the_contract_from_the_url(client, fake):
    """v4.159: /options/history renders the same template in history mode - only the contract
    history (pickers, table, CSV), the contract in the boot so the page draws it on load, a
    header naming it and a link back to the surface."""
    r = client.get("/options/history", params={"symbol": "acme", "expiry": "2026-12-18", "right": "c",
                                               "strike": "100", "day": "2026-10-16"})
    assert r.status_code == 200
    html = r.text
    boot = _boot(html)
    assert boot["mode"] == "history"
    assert boot["contract"] == {"symbol": "ACME", "expiry": "2026-12-18", "right": "C", "strike": 100.0,
                                "day": "2026-10-16", "label": "ACME 2026-12-18 100 C"}
    assert "Contract history &middot; ACME 2026-12-18 100 C</h1>" in html
    assert 'href="/options?symbol=ACME#surface"' in html and "&larr; Volatility surface" in html
    for needle in ('id="volPanelHistory"', 'id="chForm"', 'id="chSym"', 'id="chDay"', 'id="chExp"',
                   'id="chRight"', 'id="chStrike"', 'id="chCsv"', 'id="chMsg"', "/options/api/history/contract",
                   "/options/api/history/chain", "openFromBoot(BOOT.contract || {})",
                   "C.want = full ? {expiry: c.expiry, right: c.right, strike: Number(c.strike)} : null",
                   "is not in the list of contracts that traded on"):
        assert needle in html, needle
    for gone in ('id="volPanelSurface"', 'id="volForm"', 'id="volTable"', 'id="scrDot"', 'id="scrGoto"',
                 "Set filters"):
        assert gone not in html, gone
    assert "/options/api/run" not in html


def test_the_history_window_drops_bad_values(client, fake):
    r = client.get("/options/history", params={"symbol": "<script>", "expiry": "2026-13-40", "right": "X",
                                               "strike": "abc", "day": "nope"})
    assert r.status_code == 200
    c = _boot(r.text)["contract"]
    assert c == {"symbol": "", "expiry": "", "right": "", "strike": None, "day": "", "label": ""}
    assert 'href="/options#surface"' in r.text and "<script>alert" not in r.text
    assert ">Contract history</h1>" in r.text
    # a strike like 182.5 keeps its decimals; inf / negative are dropped
    assert options_page._clean_contract("nvda", "2026-11-20", "P", "182.5")["label"] == "NVDA 2026-11-20 182.5 P"
    for bad in ("inf", "-5", "0"):
        assert options_page._clean_contract("NVDA", strike=bad)["strike"] is None, bad
    # only the symbol: the pickers start on it (no contract drawn)
    c = _boot(client.get("/options/history", params={"symbol": "NVDA"}).text)["contract"]
    assert c["symbol"] == "NVDA" and c["expiry"] == "" and c["label"] == "NVDA"


def test_the_surface_api_answers_with_the_grid_or_a_plain_reason(client, fake, screener_url):
    from app import screener_db
    from app.screener_models import ScrContract, ScrUnderlying

    asof = _dt.datetime(2026, 10, 7, 19, 30)
    with screener_db.session() as s:
        s.add(ScrUnderlying(symbol="AAPL", name="Apple", sec_type="stock", spot=100.0, history_done=False,
                            history_tries=0))
        for k in (90.0, 100.0, 110.0):
            for rt in "CP":
                s.add(ScrContract(symbol="AAPL", expiry="2026-11-20", right=rt, strike=k, weekly=False, iv=0.3,
                                  session="2026-10-07", as_of=asof, delta=(0.45 if rt == "C" else -0.55),
                                  theta=-0.03, last=2.5, oi=12400, volume=None))
        s.commit()
    j = client.get("/options/api/surface", params={"symbol": "aapl"}).json()
    assert j["ok"] is True and j["symbol"] == "AAPL" and j["strikes"] == [90.0, 100.0, 110.0]
    assert j["cells"] == [[30.0], [30.0], [30.0]] and j["expiries"][0]["date"] == "2026-11-20"
    # v4.166: the tile figures beside the cells (the same contract: put below 100, call at / above)
    assert j["has_greeks"] is True
    assert [[x["d"] for x in row] for row in j["extra"]] == [[-0.55], [0.45], [0.45]]
    assert j["extra"][0][0] == {"d": -0.55, "g": None, "t": -0.03, "v": None, "last": 2.5, "price": None,
                                "chg": None, "oi": 12400, "vol": None, "liq": 0.5, "rk": 1}   # v4.181 / v4.184: ranked among the chain
    assert j["source"] == "latest" and j["as_of"] == "2026-10-07T19:30:00Z"
    assert j["levels"] == {}                                           # v4.192: no MATP row for AAPL on the board
    assert j["common"] is True and j["hidden_strikes"] == 0
    assert client.get("/options/api/surface", params={"symbol": "AAPL", "common": "0"}).json()["common"] is False
    # v4.141: the per-cell history for the same surface (no day converted here: an honest empty answer)
    h = client.get("/options/api/surface/history", params={"symbol": "AAPL"}).json()
    assert h["ok"] is True and h["cells"] == {} and h["days"] == 0 and "converted" in h["note"] and h["on"] == "2026-10-07"
    h = client.get("/options/api/surface/history", params={"symbol": "NOPE"}).json()
    assert h["ok"] is False and "NOPE" in h["error"]
    j = client.get("/options/api/surface", params={"symbol": "NOPE"}).json()
    assert j["ok"] is False and "NOPE" in j["error"]
    j = client.get("/options/api/surface", params={"symbol": "AAPL", "day": "2026-10-02"}).json()
    assert j["ok"] is False and "no closing snapshot is saved for 2026-10-02" in j["error"]   # v4.225: blank


def test_the_surface_apis_carry_the_tickers_matp_and_mbp(client, fake, screener_url, db):
    """v4.192 (user: "add an MATP and MBP in the tile so that user will know the strike of the MBP and
    MATP"): both surface answers carry ``levels`` from the Watchlist's MATP board - an active row wins
    over a dropped one; a missing figure is left out; a ticker off the board gets ``{}``."""
    from app import screener_db
    from app.screener_models import ScrContract, ScrUnderlying

    asof = _dt.datetime(2026, 10, 7, 19, 30)
    with screener_db.session() as s:
        s.add(ScrUnderlying(symbol="AMD", name="AMD", sec_type="stock", spot=100.0, history_done=False, history_tries=0))
        for exp in ("2026-11-20", "2026-12-18"):
            for k in (90.0, 100.0, 110.0):
                for rt in "CP":
                    s.add(ScrContract(symbol="AMD", expiry=exp, right=rt, strike=k, weekly=False, iv=0.3,
                                      session="2026-10-07", as_of=asof, oi=100, volume=5))
        s.commit()
    db.add(models.MATPLevel(symbol="AMD", exchange="NASDAQ", matp=107.5, mbp=93.25, status="dropped"))
    db.add(models.MATPLevel(symbol="AMD", exchange="NASDAQ", matp=108.0, mbp=None, status="active"))
    db.commit()
    j = client.get("/options/api/surface", params={"symbol": "amd"}).json()
    assert j["ok"] is True and j["levels"]["matp"] == 108.0 and "mbp" not in j["levels"]
    assert len(j["levels"]["as_of"]) == 19                                  # v4.297: when it was calculated (UTC)
    j = client.get("/options/api/surface/cm", params={"symbol": "AMD", "horizons": "30,60"}).json()
    assert j["ok"] is True and j["levels"]["matp"] == 108.0 and "as_of" in j["levels"]
    # the page: a line per level between the strike rows (orange MATP, green MBP) and a tag on the nearest strike
    html = client.get("/options").text
    for needle in ("var LVL = {matp: {word: 'MATP', cls: 'vol-lvl-matp'", "function levelsBefore(st, k, n)",
                   "function levelTags(j, rows)", "h += levelsRest(lst, vw.cols.length);",
                   "h += levelsBefore(lst, j.spot, vw.cols.length) + spotRow(j, vw.cols.length); spotDone = true; }",
                   "h += levelsBefore(lst, j.spot, vw.cols.length) + cmSpotRow(j, vw.cols.length); spotDone = true; }",
                   "esc(strikeText(k)) + tagHtml(ltags[r]) + '</th>'", "esc(mText(row)) + tagHtml(ltags[r]) + '</th>'",
                   ".vol-grid tr.vol-lvl.vol-lvl-matp th, .vol-grid tr.vol-lvl.vol-lvl-matp td { color: #fb923c; border-bottom-color: #f97316; }",
                   ".vol-grid tbody tr:not(.vol-spot):not(.vol-lvl) > td {",
                   '<span class="vol-leg-matp">MATP</span> / <span class="vol-leg-mbp">MBP</span> lines from the Watchlist'):
        assert needle in html, needle
    assert html.count("lines from the Watchlist") == 2                  # both tabs' legends


def test_the_history_days_api_lists_the_converted_sessions(client, fake, monkeypatch, tmp_path):
    pytest.importorskip("pyarrow")
    from app.services import opt_history

    root = tmp_path / "pq"
    monkeypatch.setenv("TST_OPTION_HISTORY_DIR", str(root))
    days = ("2026-10-05", "2026-10-06")
    for d in days:
        p = opt_history.day_path(d, root)
        p.parent.mkdir(parents=True, exist_ok=True)
        p.write_bytes(b"x")
    (root / "manifest.json").write_text(json.dumps({d: {"fmt": opt_history.FORMAT} for d in days}), encoding="utf-8")
    j = client.get("/options/api/history/days").json()
    assert j["ok"] is True and j["available"] is True and j["days"] == ["2026-10-06", "2026-10-05"]


def test_the_contract_apis_say_why_when_they_cannot(client, fake, screener_url):
    j = client.get("/options/api/history/chain", params={"symbol": "", "day": "2026-10-06"}).json()
    assert j["ok"] is False and "symbol" in j["error"]
    j = client.get("/options/api/history/contract",
                   params={"symbol": "AAPL", "expiry": "x", "right": "C", "strike": "1"}).json()
    assert j["ok"] is False and j["error"]


def test_the_data_ingest_page_has_the_option_history_tab(engine, db, no_screener_db, monkeypatch, tmp_path):
    """Settings -> Data Ingest is admin-only (main.py); the new tab and its fragment come with it."""
    from app.services import flat_files

    monkeypatch.setattr(flat_files, "DEFAULT_ROOT", tmp_path / "flat")
    admin = models.User(email="admin@local.test", display_name="Admin", role=models.ROLE_ADMIN,
                        status=models.APPROVED, created_at=_dt.datetime(2026, 1, 5, tzinfo=_dt.timezone.utc))
    db.add(admin)
    db.commit()
    try:
        client = _client(engine, admin.id)
        html = client.get("/finviz").text
        assert 'data-tab="opthist"' in html and 'id="ohBox"' in html and "/finviz/option-history" in html
        frag = client.get("/finviz/option-history")
        assert frag.status_code == 200
        for needle in ("1 &middot; Download from Massive", "2 &middot; IV Rank history",
                       "3 &middot; Convert to Parquet", "By month", "How it updates", "has not reported on this server",
                       "4 &middot; Closing IV snapshot", "Closing IV snapshot - last 10 trading days", "Saved</th>"):
            assert needle in frag.text, needle
    finally:
        app.dependency_overrides.clear()


def test_every_surface_helper_the_page_calls_is_defined():
    """v4.146: the v4.145 patch dropped ``sideOf()`` along with the band helpers it replaced, and
    the hover card threw a ReferenceError in the browser. Every helper the surface and history
    scripts call must be defined exactly once in the page."""
    html = (APP_DIR / "templates" / "options.html").read_text(encoding="utf-8")
    script = html[html.index("VOLATILITY SURFACE"):]
    for name in ("sideOf", "rankHue", "rankColor", "rankText", "rankBar", "cellStyle", "sameGrid",
                 "paintHistory", "loadHistory", "spotRow", "renderSurface", "popoverHtml", "sparkline",
                 "showPop", "hidePop", "runSurface", "openContract", "strikeText", "dayNum",
                 # v4.171: the tabs, the interpolated surface, the tidy-up
                 "activeLast", "tabSet", "drawIfStale", "syncTick", "legends", "runCm", "renderCm", "cmView",
                 "cmPopHtml", "showCmPop", "hideCmPop", "cmBottom", "cmNear", "cmExact", "placePop", "hzChosen",
                 "hzLoad", "surfaceParams", "cmParams", "passNow", "cleanOn", "tidy", "fullView", "allIdx",
                 "youngCols", "youngKey", "surfaceView", "tidyNote", "cmSpotRow"):
        assert re.search("(?<![A-Za-z0-9_])" + name + "[(]", script), f"{name} is never called - update this list"
        assert html.count(f"function {name}(") == 1, f"{name} must be defined exactly once"


def test_the_surface_opens_on_every_expiry_and_reads_the_atm_line_the_right_way(client, fake):
    """v4.149: every expiry by default (monthly one click away); the ATM line says what is above it
    (the strikes below the price: calls in the money, puts out); the countdown to the next market
    pass is wired to the status polls."""
    html = client.get("/options").text
    # v4.160 (user: "i still want them"): the Show / Strikes / Expiries / Common-strikes controls
    # are back, defaulting to what v4.159 had fixed: out of the money, every strike, every
    # expiry, common strikes on; a change redraws
    # v4.164 (user: "by default the Volatility surface load Strike +%, on monthly"): strikes
    # within 20 % of the price and the monthly expiries open first
    for back in ('<select id="volSide"', '<option value="otm" selected>', '<select id="volBand"',
                 '<option value="20" selected>&plusmn;20%</option>', '<select id="volDte"', '<select id="volExp"',
                 '<option value="monthly" selected>monthly</option>', 'type="checkbox" id="volCommon" checked',
                 'id="volGo"', "['volSide', 'volBand', 'volDte', 'volExp', 'volCommon'].forEach"):
        assert back in html, back
    assert 'type="hidden" id="volSide"' not in html
    assert "above: calls in the money, puts out &middot; below: calls out of the money, puts in" in html
    for needle in ('id="volTick"', 'id="volInfoRow"', "window.optOnStatus", "window.optGetStatus",
                   "window.optPollNow", "next_pass_in_s", "stored day &middot; fixed",
                   "next pass: waiting for the collector", "market pass paused"):
        assert needle in html, needle
    # v4.178 (user: "this line is too long ... just put the ticker name in bigger font size, apply to both
    # surface"): both grids head with the ticker large; the old line and the method are the tooltip
    head = html[html.index("function infoHead("):html.index("function renderSurface(")]
    assert "el.title = (detail ? detail + '\\n' : '') + (j.method || '');" in head
    assert "'<span class=\"vol-head\">' + (window.tkLogo ? tkLogo(j.symbol, 22, 'tk-lg') : '') + '<b>' + esc(j.symbol) + '</b>'" in head and "vol-head-name" in head   # v4.221: the logo
    assert html.count("infoHead($('volInfo'), j, detail);") == 1 and html.count("infoHead($('cmInfo'), j, detail);") == 1
    assert "$('volInfo').innerHTML" not in html and "$('cmInfo').innerHTML" not in html
    assert ".vol-head > b { font-size: 1.25rem;" in html
    # v4.177 (user: "if the edge of the table is showing blank, trim it"): the box shrinks to its grid
    assert ".vol-wrap { width: fit-content; max-width: 100%; align-self: center; }" in html
    assert "@media (min-width: 1024px) { .vol-wrap { flex: 0 1 auto; min-height: 0; } }" in html
    # v4.176 (user: "this should be show on the tab header"): the countdown sits in the tab row, not the left panel
    tabs = html[html.index('<div id="volTabs"'):html.index('id="scrCollectorAlert"')]
    assert '<span id="volTick" class="vol-tick ml-auto hidden"></span>' in tabs
    assert html.count('id="volTick"') == 1 and ".vol-tabs .vol-tick { align-self: center; margin-left: auto;" in html


def test_the_page_no_longer_says_options_screener():
    """v4.149: the user - "remove the word option scanner". The generic screen is "All contracts";
    the template's rendered text never says "Options Screener" (Jinja comments aside)."""
    src = (APP_DIR / "templates" / "options.html").read_text(encoding="utf-8")
    assert "Options Screener" not in re.sub(r"\{#.*?#\}", "", src, flags=re.S)
    pytest.importorskip("numpy")
    from app.services.screener import screens

    assert screens.SCREENS["options-screener"].label == "All contracts"
    assert "Options Screener" not in Path(options_page.__file__).read_text(encoding="utf-8").split('"label": ')[1][:40]


def test_symbol_in_the_url_opens_the_surface_for_it(client, fake):
    """v4.154: /options?symbol=NVDA#surface (the Watchlist's "Vol surface" button) fills the
    symbol in and draws the surface without typing - the hand-off script is on the page."""
    r = client.get("/options", params={"symbol": "NVDA"})
    assert r.status_code == 200
    html = r.text
    assert "URLSearchParams(location.search).get('symbol')" in html
    assert "loadDays().then(function () { runSurface(); })" in html
    assert "optShowTab" not in html                     # v4.159: no tabs - the surface is the page


def test_watchlist_chart_pane_links_to_the_surface_for_its_ticker(client, fake):
    """v4.154: the selected ticker's pane carries a "Vol surface" link to the options page
    in a new window, with the ticker on screen - nothing to type."""
    r = client.get("/matp/chart", params={"symbol": "nvda"})
    assert r.status_code == 200
    html = r.text
    assert 'href="/options?symbol=NVDA#surface"' in html
    assert 'target="_blank"' in html and "Vol surface" in html
    assert 'href="/calc' not in html and "Calculator &#8599;" not in html               # v4.218: the button went with the page


# ─────────────────────────────── the surface's watchlist (v4.165) ───────────────────────────────

def _seed_watchlists(db, user):
    f1 = models.FinvizFilter(description="Big caps", url="https://finviz.com/screener.ashx?v=1", is_active=True)
    f2 = models.FinvizFilter(description="Switched off", url="https://finviz.com/screener.ashx?v=2", is_active=False)
    f3 = models.FinvizFilter(description="Empty screen", url="https://finviz.com/screener.ashx?v=3", is_active=True)
    db.add_all([f1, f2, f3])
    db.flush()
    db.add_all([
        models.MATPLevel(symbol="NVDA", matp=210.5, filter_id=f1.id, status="active"),
        models.MATPLevel(symbol="AAPL", matp=None, filter_id=f1.id, status="active"),
        models.MATPLevel(symbol="OFF1", matp=50.0, filter_id=f2.id, status="active"),
        models.MATPLevel(symbol="SOLO", matp=12.25, filter_id=None, status="active"),
        models.MATPLevel(symbol="GONE", matp=9.0, filter_id=f1.id, status="dropped"),
    ])
    db.add_all([models.UserWatchlist(user_id=user.id, symbol="NVDA"),
                models.UserWatchlist(user_id=user.id, symbol="ZZZZ")])      # starred, no MATP row
    db.commit()
    return f1, f2, f3


def test_the_watchlists_api_lists_the_members_lists(client, db, user):
    """v4.165 (user: "in the Vol surface the left side panel i need to add a watchlist"): one call
    carries every list the Watchlist page offers - My Watchlist first, then one per ACTIVE Finviz
    screener (an empty one left out), Selective (no screener), All - each ticker with its MATP."""
    f1, _f2, f3 = _seed_watchlists(db, user)
    r = client.get("/options/api/watchlists")
    assert r.status_code == 200
    j = r.json()
    assert j["ok"] is True and j["default"] == "mine"            # the member has starred tickers
    keys = [x["key"] for x in j["lists"]]
    assert keys == ["mine", str(f1.id), "individual", "all"], keys
    assert str(f3.id) not in keys                                 # an empty screener is left out
    by = {x["key"]: x for x in j["lists"]}
    assert by["mine"]["label"] == "My Watchlist"
    assert {s["symbol"]: s["matp"] for s in by["mine"]["symbols"]} == {"NVDA": 210.5, "ZZZZ": None}
    assert by[str(f1.id)]["label"] == "Big caps"
    assert by[str(f1.id)]["symbols"] == [{"symbol": "AAPL", "matp": None}, {"symbol": "NVDA", "matp": 210.5}]
    assert by["individual"] == {"key": "individual", "label": "Selective", "n": 1,
                                "symbols": [{"symbol": "SOLO", "matp": 12.25}], "can_remove": False}
    assert by["all"]["label"] == "All"
    assert [s["symbol"] for s in by["all"]["symbols"]] == ["AAPL", "NVDA", "OFF1", "SOLO"]   # active rows, sorted
    for x in j["lists"]:
        assert x["n"] == len(x["symbols"])
    # v4.267: a member may remove from their own list only; a moderator from every list
    assert by["mine"]["can_remove"] is True and by["all"]["can_remove"] is False


def test_the_pane_removes_a_ticker_by_the_lists_own_rule(client, db, user):
    """v4.267 (user: "the watchlist in option i need to have the remove button"): POST /options/api/watchlists/remove
    unstars from My Watchlist; the screener / Selective / All lists are the MATP rows, moderators only."""
    from app import models
    _seed_watchlists(db, user)
    j = client.post("/options/api/watchlists/remove", json={"key": "mine", "symbol": "nvda"}).json()
    assert j == {"ok": True, "key": "mine", "symbol": "NVDA", "n": 1}
    by = {x["key"]: x for x in client.get("/options/api/watchlists").json()["lists"]}
    assert [s["symbol"] for s in by["mine"]["symbols"]] == ["ZZZZ"]
    assert "NVDA" in [s["symbol"] for s in by["all"]["symbols"]]                 # the MATP row is untouched
    j = client.post("/options/api/watchlists/remove", json={"key": "all", "symbol": "SOLO"}).json()
    assert j["ok"] is False and "moderator" in j["error"]
    assert client.post("/options/api/watchlists/remove", json={"key": "mine", "symbol": ""}).json()["ok"] is False
    user.role = models.ROLE_MODERATOR
    db.commit()
    j = client.post("/options/api/watchlists/remove", json={"key": "all", "symbol": "SOLO"}).json()
    assert j == {"ok": True, "key": "all", "symbol": "SOLO", "n": 1}
    by = {x["key"]: x for x in client.get("/options/api/watchlists").json()["lists"]}
    assert "individual" not in by and "SOLO" not in [s["symbol"] for s in by["all"]["symbols"]]
    assert by["all"]["can_remove"] is True
    html = client.get("/options").text
    for needle in ("function wlRemove(sym)", "fetch('/options/api/watchlists/remove'", 'class="vol-wl-x" role="button"',
                   "(l.can_remove ? '<span class=\"vol-wl-x\"", "if (x) { e.stopPropagation(); wlRemove(x.dataset.rm); return; }"):
        assert needle in html, needle


def test_the_watchlists_api_without_any_list_keeps_mine_and_all(client, db, user):
    """A member with no stars and an empty universe still gets My Watchlist and All (empty), and
    the default falls back to All - the Watchlist page's own rule."""
    j = client.get("/options/api/watchlists").json()
    assert j["ok"] is True and j["default"] == "all"
    assert [(x["key"], x["n"]) for x in j["lists"]] == [("mine", 0), ("all", 0)]


def test_the_watchlists_api_answers_an_error_in_plain_json(client, monkeypatch):
    def boom(*_a, **_k):
        raise RuntimeError("db gone")

    monkeypatch.setattr(options_page, "_watchlists_payload", boom)
    r = client.get("/options/api/watchlists")
    assert r.status_code == 200
    j = r.json()
    assert j["ok"] is False and "could not be read" in j["error"]


def test_the_left_panel_has_the_watchlist_on_top_and_an_adjustable_split(client, fake):
    """v4.165 (user: "up panel is watchlist and the up and down panel adjustable"): the left panel
    is the watchlist pane (list picker + tickers), a horizontal drag handle, then the controls; a
    click on a ticker fills the Ticker box and draws the surface; the list and the split are
    remembered per browser."""
    html = client.get("/options").text
    for needle in ('id="volAside"', 'id="volWlPane"', '<select id="volWl"', 'id="volWlList"', 'id="volWlCount"',
                   'id="volSplit" role="separator" aria-orientation="horizontal"', "cursor-row-resize",
                   'id="volCtlPane"', "'/options/api/watchlists'", "'th.vol.wl'", "'th.vol.split'",
                   "No tickers in this list yet.", "bg-emerald-500/15", "text-emerald-300",
                   "$('volSym').value = row.dataset.sym;", "touchstart", "mousedown", "--vol-wl-h"):
        assert needle in html, needle
    # v4.284 (user: "the watchlist ticker name no sufficient space to show up ... add a divider so that the left panel
    # can be adjusted"): a VERTICAL handle after the panel sets its width (12-40rem, th.vol.aside, 17rem default);
    # the watchlist row never cuts the ticker (the liquidity verdict gives way first)
    for needle in ('id="volVSplit" role="separator" aria-orientation="vertical"', "'th.vol.aside'", "--vol-aside-w",
                   "#volVSplit { width: 6px; cursor: col-resize; }", "function vsplitInit()", "vsplitInit();",
                   "Math.max(12 * r, Math.min(px, 40 * r))", ".vol-aside { width: var(--vol-aside-w, 17rem); }",
                   ".vol-wl-sym { flex: none; }", ".vol-wl-row { overflow: hidden; }",
                   "if (e.key !== 'ArrowLeft' && e.key !== 'ArrowRight') return;"):
        assert needle in html, needle
    assert "lg:w-60" not in html[html.index('<aside id="volAside"'):html.index('<aside id="volAside"') + 200]
    assert html.index('id="volVSplit"') > html.index("</aside>") and html.index('id="volVSplit"') < html.index('id="volTabs"')
    # the order in the panel: watchlist pane, handle, controls (form), then the right panel
    order = [html.index(x) for x in ('id="volWlPane"', 'id="volSplit"', 'id="volCtlPane"', 'id="volForm"',
                                     'id="volLegend"', 'id="volPanelSurface"')]
    assert order == sorted(order), order
    # a click on a ticker row calls runSurface; runSurface marks the drawn ticker in the list
    script = html[html.index("THE SURFACE'S WATCHLIST"):]
    click = script[script.index("$('volWlList').addEventListener('click'"):]
    assert "runSurface();" in click[:800]          # v4.267: the x's branch comes first in the handler
    run = html[html.index("function runSurface("):html.index("function historyUrl(")]
    assert "wlMark(sym);" in run
    for name in ("wlMark", "wlPaint", "wlLoad", "splitInit", "splitSet", "splitClamp"):
        assert html.count(f"function {name}(") == 1, name
    # the split keeps the controls in reach: top pane at least 6rem, at most the panel less 14rem
    assert "6 * r" in html and "h - 14 * r" in html
    assert "height: var(--vol-wl-h, 45%)" in html and ".vol-wlpane { flex: none; height: 12rem; }" in html


# ─────────────────── v4.171: the INTERPOLATED VOLATILITY SURFACE tab + "Hide new and thinly listed" ───────────────────

def _seed_cm(screener_db):
    from app.screener_models import ScrContract, ScrUnderlying

    asof = _dt.datetime(2026, 10, 7, 19, 30)
    with screener_db.session() as s:
        s.add(ScrUnderlying(symbol="AAPL", name="Apple", sec_type="stock", spot=100.0, history_done=False,
                            history_tries=0))
        for exp, iv in (("2026-11-20", 0.34), ("2026-12-18", 0.32)):          # 44 and 72 days out
            for k in (90.0, 100.0, 110.0):
                for rt in "CP":
                    s.add(ScrContract(symbol="AAPL", expiry=exp, right=rt, strike=k, weekly=False, iv=iv,
                                      session="2026-10-07", as_of=asof, delta=(0.45 if rt == "C" else -0.55),
                                      gamma=0.02, theta=-0.03, vega=0.1, last=2.5, oi=100, volume=5))
        s.commit()


def test_the_interpolated_surface_api(client, fake, screener_url):
    """GET /options/api/surface/cm: the same rows on fixed horizons (default 30 ... 365 days; ``horizons=``
    picks), each cell interpolated in total variance between the two listed expiries around it."""
    from app import screener_db

    _seed_cm(screener_db)
    j = client.get("/options/api/surface/cm", params={"symbol": "aapl"}).json()
    assert j["ok"] is True and j["symbol"] == "AAPL" and j["source"] == "latest" and j["has_greeks"] is True
    hz = [30, 60, 90, 180, 270, 365, 456, 547, 638, 730]               # v4.175: out to two years
    assert [h["days"] for h in j["horizons"]] == hz and j["horizons_requested"] == hz
    T1, T2, T = 44 / 365, 72 / 365, 60 / 365
    w = (T2 - T) / (T2 - T1)
    want = math.sqrt((0.34 ** 2 * T1 * w + 0.32 ** 2 * T2 * (1 - w)) / T) * 100
    # v4.175: the primary rows are fixed moneyness levels - 100 x m inside the listed 90 ... 110
    assert j["rows_mode"] == "moneyness" and j["n_expiries_used"] == 2
    assert [r["pct"] for r in j["rows"]] == [90.0, 95.0, 97.5, 100.0, 102.5, 105.0, 110.0]
    assert j["rows"][2] == {"m": 0.975, "pct": 97.5, "strike": 97.5} and j["spot_row"] == 3
    for row in j["cells"]:
        assert row[0] is None and row[2] is None and row[5] is None and row[9] is None   # nothing extrapolated
        assert row[1] == pytest.approx(want, abs=1e-9)               # a flat smile stays flat by strike
    b = j["brackets"][2][1]                                            # 97.5: between 90 and 100, 44d and 72d
    assert b["lo"]["date"] == "2026-11-20" and b["hi"]["date"] == "2026-12-18" and b["w"] == pytest.approx(w)
    assert b["k_lo"]["strike"] == 90.0 and b["k_hi"]["strike"] == 100.0 and b["wk"] == pytest.approx(0.25)
    assert j["nearest"][2][1] == {"date": "2026-12-18", "dte": 72, "strike": 100.0}
    assert j["exact"][3] == [False] * 10 and j["exact_k"][3][1] is True   # 100 %: a listed strike, not a listed expiry
    x = j["extra"][0][1]                                               # 90 %: the listed 90 put
    assert set(x) == {"d", "g", "t", "v", "price"} and x["d"] == pytest.approx(-0.55) and x["price"] > 0
    # 97.5 % is a put: the 100 call's delta (0.45) is restated as the 100 put's by parity (0.45 - 1)
    assert j["extra"][2][1]["d"] == pytest.approx(-0.55 * 0.25 + (0.45 - 1.0) * 0.75)
    assert "linear in total variance" in j["method"] and "linear in strike" in j["method"]
    # the by-strike grid rides along (the page's "Rows: strikes" needs no second request)
    bs_ = j["by_strike"]
    assert bs_["strikes"] == [90.0, 100.0, 110.0] and bs_["spot_row"] == 1
    assert bs_["nearest"][0][1] == {"date": "2026-12-18", "dte": 72}   # 12 days from 72, 16 from 44
    assert bs_["cells"][0][1] == pytest.approx(want, abs=1e-9)
    k = client.get("/options/api/surface/cm", params={"symbol": "AAPL", "rows": "strike"}).json()
    assert k["ok"] is True and k["rows_mode"] == "strike" and k["rows"] is None and k["strikes"] == [90.0, 100.0, 110.0]
    assert k["cells"] == bs_["cells"]
    m = client.get("/options/api/surface/cm", params={"symbol": "AAPL", "rows": "moneyness"}).json()
    assert m["ok"] is True and m["rows_mode"] == "moneyness"
    r = client.get("/options/api/surface/cm", params={"symbol": "AAPL", "rows": "bad"})
    assert r.status_code == 400 and r.json()["ok"] is False and "rows" in r.json()["error"]
    # v4.175: the Expiries setting (all / monthly) does not reach this surface - every listed expiry is a leg
    mo = client.get("/options/api/surface/cm", params={"symbol": "AAPL", "exp": "monthly"}).json()
    assert mo["ok"] is True and mo["exp_mode"] == "all" and mo["cells"] == j["cells"]
    one = client.get("/options/api/surface/cm", params={"symbol": "AAPL", "horizons": "60, 60"}).json()
    assert one["ok"] is True and [h["days"] for h in one["horizons"]] == [60]
    for bad in ("abc", "0", "-30", "12.5", "60,x"):
        r = client.get("/options/api/surface/cm", params={"symbol": "AAPL", "horizons": bad})
        assert r.status_code == 400 and r.json()["ok"] is False and "horizon" in r.json()["error"], bad
    none = client.get("/options/api/surface/cm", params={"symbol": "AAPL", "horizons": "30,365"}).json()
    assert none["ok"] is False and "bracket" in none["error"]
    assert client.get("/options/api/surface/cm", params={"symbol": "NOPE"}).json()["ok"] is False
    j = client.get("/options/api/surface/cm", params={"symbol": "AAPL", "day": "2026-10-02"}).json()
    assert j["ok"] is False and "no closing snapshot is saved for 2026-10-02" in j["error"]   # v4.225: blank


def test_the_interpolated_surface_ranks_each_cell_in_its_own_stored_history(client, fake, screener_url, monkeypatch):
    """v4.281 (user: "it take long time to load the history"): ``ranks`` / ``rank_meta`` on the interpolated surface -
    with the stored history (vol_cm_store.ranks, given the grid's own figures and the member's rank window) each
    cell's rank in its OWN past window, None where the store has too little; src "surface" and ranks None when the
    ticker is not stored or the rows are strikes."""
    from app import screener_db
    from app.services import vol_cm_store

    _seed_cm(screener_db)
    j = client.get("/options/api/surface/cm", params={"symbol": "AAPL"}).json()
    assert j["ok"] is True and j["ranks"] is None and j["rank_meta"] == {"src": "surface", "window_days": 365, "n": 0}
    seen = {}

    def fake_ranks(symbol, *, day, window_days, side="otm", root=None, values=None):
        seen.update(symbol=symbol, day=day, window_days=window_days, side=side, values=values)
        cells = {(60, 1.0): {"rank": 0.25, "lo": 30.0, "hi": 40.0, "n": 12, "pct": 0.2, "iv": 32.5},
                 (60, 0.95): {"rank": 1.0, "lo": 30.0, "hi": 31.0, "n": 15, "pct": 1.0, "iv": 31.0}}
        for m in (0.9, 0.975, 1.025, 1.1):                   # 6 of the 7 valued cells ranked (1.05 left out)
            cells[(60, m)] = {"rank": 0.5, "lo": 30.0, "hi": 32.0, "n": 11, "pct": 0.5, "iv": 31.0}
        return {"cells": cells, "day": day, "window_days": window_days, "first": "2025-10-08", "last": "2026-10-06",
                "sessions": 15, "need": 10}

    monkeypatch.setattr(vol_cm_store, "ranks", fake_ranks)
    j = client.get("/options/api/surface/cm", params={"symbol": "AAPL", "window": "90"}).json()
    assert j["ok"] is True and seen["symbol"] == "AAPL" and seen["day"] == j["on"] and seen["window_days"] == 90 and seen["side"] == "otm"
    assert (60, 1.0) in seen["values"] and seen["values"][(60, 1.0)] == pytest.approx(j["cells"][3][1])   # the grid's own figure
    assert (30, 1.0) not in seen["values"]                                                             # an empty cell is not ranked
    rows_ = [r["m"] for r in j["rows"]]
    assert j["ranks"][rows_.index(1.0)][1] == 0.25 and j["ranks"][rows_.index(0.95)][1] == 1.0
    assert j["ranks"][rows_.index(1.05)][1] is None and j["ranks"][rows_.index(1.0)][0] is None
    assert j["rank_meta"]["src"] == "store" and j["rank_meta"]["window_days"] == 90 and j["rank_meta"]["n"] == 6
    assert j["rank_meta"]["first"] == "2025-10-08" and j["rank_meta"]["stats"]["60|1"] == {"lo": 30.0, "hi": 40.0, "n": 12, "pct": 0.2}
    assert "60|0.95" in j["rank_meta"]["stats"]                      # v4.282: %g keys, as the page's String(row.m)
    k = client.get("/options/api/surface/cm", params={"symbol": "AAPL", "rows": "strike"}).json()
    assert k["ok"] is True and k["ranks"] is None and k["rank_meta"]["src"] == "surface"
    bad = client.get("/options/api/surface/cm", params={"symbol": "AAPL", "window": "zzz"}).json()
    assert bad["ok"] is True and bad["rank_meta"]["window_days"] == 365                             # a bad window = the default

    def boom(*a, **k):
        raise OSError("disk")

    monkeypatch.setattr(vol_cm_store, "ranks", boom)
    j = client.get("/options/api/surface/cm", params={"symbol": "AAPL"}).json()
    assert j["ok"] is True and j["ranks"] is None                                                   # a bad file never breaks the surface

    # v4.283: a stored window too short for a rank on most cells (the lane still backfilling) keeps the within-surface
    # colouring instead of greying every tile - src "surface", short, with the sessions stored and the sessions needed
    def short_ranks(symbol, *, day, window_days, side="otm", root=None, values=None):
        return {"cells": {(60, 1.0): {"rank": 0.5, "lo": 30.0, "hi": 40.0, "n": 12, "pct": 0.5, "iv": 35.0}},
                "day": day, "window_days": window_days, "first": "2026-10-01", "last": "2026-10-06", "sessions": 4, "need": 10}

    monkeypatch.setattr(vol_cm_store, "ranks", short_ranks)
    j = client.get("/options/api/surface/cm", params={"symbol": "AAPL"}).json()
    assert j["ok"] is True and j["ranks"] is None
    assert j["rank_meta"]["src"] == "surface" and j["rank_meta"]["short"] is True and j["rank_meta"]["sessions"] == 4 and j["rank_meta"]["need"] == 10
    assert "j.rank_meta.short" in client.get("/options", params={"tab": "cm"}).text


def test_the_page_has_the_two_tabs_and_the_horizons(client, fake):
    """v4.171 (user: "put the current Vol Surface into a tab called Volatility Surface ... duplicate it into a
    new tab called Interpolated Volatility Surface. Both surfaces will reuse the left hand panel"): two tabs
    over the right panel (remembered in th.vol.tab, ?tab=cm), the Horizons checkboxes in the shared left
    panel (all six ticked, th.vol.horizons, shown on the interpolated tab only), the interpolated grid's own
    ids, the exact mark, and a click on a cell opening the NEARER bracketing contract."""
    html = client.get("/options", params={"tab": "cm"}).text
    js = html[html.index("function cmMoneyWork("):]
    for needle in ('id="volTabSurface" role="tab" data-vtab="surface" aria-selected="true"',
                   'id="volTabCm" role="tab" data-vtab="cm" aria-selected="false"',
                   ">Volatility Surface</button>", ">Interpolated Volatility Surface</button>",
                   'id="volPanelCm"', 'id="cmInfoRow"', 'id="cmInfo"', 'id="cmMsg"', 'id="cmWrap"', 'id="cmTable"',
                   'id="cmPop"', 'id="cmLegend"', 'id="volHz"', "'th.vol.tab'", "'th.vol.horizons'",
                   "get('tab')", "'/options/api/surface/cm?' + q.toString()",
                   "if (TAB === 'cm') { runCm(quiet); return; }",
                   "show($('volHz'), TAB === 'cm');",
                   "a listed expiry falls on this horizon - this is that contract\\'s own IV",
                   "% weighted by time (linear in total variance)'", "' falls on ' + hz.days + 'd' +",
                   "model price",
                   "(on ? shortDate(on) + '<div class=\"vol-sub\">' + d + 'd</div>' : d + 'd')", "on = hzDate(j.on, d)",
                   "linear in total variance · legs: every listed expiry at least 7 days out "
                               "(the Expiries setting applies to the other tab)",
                   "rows at fixed moneyness (strike / price), interpolated by strike",
                   "Tick at least one horizon above the grid (30 days to 2 years)."):
        assert needle in html, needle
    # v4.227: the horizon's own date under its days - the surface's day + N calendar days (run under node)
    import shutil
    import subprocess
    if shutil.which("node"):
        src = html[html.index("function hzDate("):html.index("function shortDate(")]
        out = subprocess.run(["node", "-e", src + "console.log([hzDate('2026-10-30', 30), hzDate('2026-12-15', 365),"
                                                  " hzDate('2026-02-27', 2), hzDate('', 30)].join(','));"],
                             capture_output=True, text=True, check=True).stdout.strip()
        assert out == "2026-11-29,2027-12-15,2026-03-01,"
    # v4.175: out to two years, every horizon ticked by default; the new ones say their months
    for h in (30, 60, 90, 180, 270, 365, 456, 547, 638, 730):
        assert 'id="volHz%d" data-h="%d" checked' % (h, h) in html, h
    assert '<label class="scr-check" title="15 months"><input type="checkbox" id="volHz456"' in html
    assert '<label class="scr-check" title="24 months (2 years)"><input type="checkbox" id="volHz730"' in html
    assert "var HZ_ALL = [30, 60, 90, 180, 270, 365, 456, 547, 638, 730];" in html
    assert "456: '15 months'" in html and "(HZ_MONTHS[d] ? HZ_MONTHS[d] + ' - ' : '')" in html
    # a member's remembered choice from before keeps the new horizons ticked ("chosen|offered")
    hzl = html[html.index("function hzLoad("):html.index("function hzSave(")]
    assert "seen.indexOf(h) < 0 || want.indexOf(h) >= 0" in hzl and "HZ_OLD" in hzl
    assert "lsSet(HZ_KEY, hzChosen().join(',') + '|' + HZ_ALL.join(','))" in html
    # v4.174: the horizons sit above the interpolated grid, inside its tab (not in the left panel's form)
    form = html[html.index('id="volForm"'):html.index('id="volGo"')]
    assert 'id="volHz"' not in form
    cm = html[html.index('<section id="volPanelCm"'):html.index('id="cmTable"')]
    assert cm.index('id="volHz"') < cm.index('id="cmRows"') < cm.index('id="cmInfoRow"')
    order = [html.index(x) for x in ('id="volTabs"', 'id="volPanelSurface"', 'id="volPanelCm"')]
    assert order == sorted(order)
    # v4.175: the rows toggle - moneyness (default) or strikes, remembered, repainting without a request
    assert '<input type="radio" name="cmRows" id="cmRowsM" value="moneyness" checked> moneyness' in cm
    assert '<input type="radio" name="cmRows" id="cmRowsK" value="strike"> strikes' in cm
    assert "var ROWS_KEY = 'th.vol.cmrows';" in html
    rows = html[html.index("$('cmRows').addEventListener('change'"):]
    rows = rows[:rows.index("});") + 3]
    assert "lsSet(ROWS_KEY, cmRowsMode())" in rows and "renderCm(CM.last)" in rows and "getJSON" not in rows
    assert "Object.assign({}, j, j.by_strike, {rows: null, rows_mode: 'strike'})" in html
    # the row label "97.5% · 327.11", its title, and the 100% row as the at-the-money line
    assert "function mText(row) { return pctText(row.pct) + '% \\u00B7 ' + num(row.strike, 2); }" in html
    rcm0 = html[html.index("function renderCm("):html.index("function cmMoneyWork(")]
    assert "'strike / price = ' + pctText(row.pct) + ' % - strike ' + num(row.strike, 2) + ' at price ' + spot" in rcm0
    assert "'at the money - price ' + spot" in rcm0 and "' class=\"vol-atm\"'" in rcm0
    assert "var spotDone = atmShown;" in rcm0 and ".vol-grid tr.vol-atm > th" in html
    # the hover card: the strike step after the time step
    assert "'% = strike ' + esc(num(row.strike, 2))" in js and "'% weighted by strike = <b>'" in js   # v4.210: two lines
    # the click: the nearer listed expiry AND the nearer listed strike, the cell's own right
    click = html[html.index("$('cmTable').addEventListener('click'"):]
    click = click[:click.index("window.open('/options/interpolation") + 120]
    # v4.209 (user: "when clicked in, we need to see how the interpolated works"): the click opens the Interpolation
    # page (the cell's horizon and moneyness / strike, the day, the rank window) instead of a leg's history
    assert "window.open('/options/interpolation?' + q.toString(), '_blank', 'noopener');" in click
    assert "if (g.rows && g.rows[r]) q.set('m', String(g.rows[r].m)); else q.set('k', String(k));" in click
    assert "h: String(g.horizons[c].days)" in click and "window: String(winChosen())" in click
    assert "openContract(" not in click
    assert "Click: the interpolation page in a new window" in html
    # the cm request never carries the Expiries setting (all legs, always)
    cmp = html[html.index("function cmParams("):html.index("function syncTick(")]
    assert "exp:" not in cmp and "dte" not in cmp.split("return")[1]
    assert '<section id="volPanelCm" class="hidden' in html
    # the interpolated tiles: the bottom line is the MODEL price (last / OI / volume do not exist at a horizon)
    cmb = html[html.index("function cmBottom("):html.index("function cmView(")]
    assert "TILE.b === 'last' || TILE.b === 'price'" in cmb and "x.price" in cmb
    # no past-year rank on the interpolated grid: tint (v4.172) and the slim bottom bar (v4.176) both come
    # from the cell's level within this surface, never from cellStyle / the other tab's rank
    rcm = html[html.index("function renderCm("):html.index("function cmMoneyWork(")]
    assert "rankColor" not in rcm and "rankBar" not in rcm and "cellStyle" not in rcm and "cmSpotRow(j" in rcm
    assert "cmTint(j, r, c, v)" in rcm and "'</div>' + cmBar(j, r, c, v) + '</td>'" in rcm
    bar = html[html.index("function cmBar("):html.index("function cmLegendWords(")]
    assert "var l = cmLevelAt(j, r, c, v); return l == null ? '' : rankBar(l);" in bar
    # v4.281: with the stored history (rank_meta.src = store) the tile's level is the cell's OWN rank (j.ranks); a
    # cell without one stays grey; without the store the level within this surface stands in; the legend says which
    lv = html[html.index("function cmLevelAt("):html.index("function cmTint(")]
    assert "if (cmOwn(j)) { var rk = j.ranks && j.ranks[r] ? j.ranks[r][c] : null; return rk == null ? null : rk; }" in lv
    assert "return cmLevel(j, v);" in lv
    assert '<span id="cmLegWords" title="">IV vs this surface:</span>' in html
    assert "el.textContent = 'IV vs own past ' + j.rank_meta.window_days + ' days:';" in html
    assert "window: String(winChosen())" in html[html.index("function cmParams("):html.index("function syncTick(")]
    # the pre-warm: the ATM cell at the first horizon asked for with wait 0 once per symbol and day, store-less tickers only
    warm = html[html.index("function cmWarm("):html.index("function cmMoneyWork(")]
    assert "if (!j || cmOwn(j) || !j.rows || !j.horizons || !j.horizons.length) return;" in warm
    assert "Object.assign({wait: '0'}, q)" in warm and "CM.warm[key] = true;" in warm
    assert "cmWarm(j);" in rcm and "cmLegendWords(j);" in rcm
    assert "the bar under each figure shows the same level" in html
    assert 'class="vol-x"' in rcm and ".vol-grid .vol-x { position: absolute;" in html
    assert "'<div class=\"vol-l2\">' + tileTop(x) + '</div><div class=\"vol-iv\">'" in rcm
    # a tab switch draws the newly shown tab only when its last answer is for other settings / an older pass
    stale = html[html.index("function drawIfStale("):html.index("function tabSet(")]
    assert "S.want !== want || older" in stale
    # the tiles repaint both grids
    paint = html[html.index("function paintTiles("):html.index("function figsHtml(")]
    assert "['#cmTable', cmGrid(CM.last), cmBottom]" in paint and "getJSON" not in paint


def test_the_hide_new_and_thinly_listed_tick(client, fake):
    """v4.171 (user, on SNDK): "Hide new and thinly listed contracts" under Common strikes, on by default,
    remembered in th.vol.clean: an expiry whose cells mostly have under 10 days of history is left out (once
    the history is in), then every strike with a gap; the info row says how many; the tick repaints both
    tabs from the answers on hand."""
    html = client.get("/options").text
    assert '<input type="checkbox" id="volClean" checked> Hide new and thinly listed contracts' in html
    assert ("Leaves out expiries listed less than 10 days ago, which have no history to colour yet, and strikes "
            "that only some expiries carry. The grid then shows no grey cells and no gaps. On a past day only the "
            "contracts that traded are on file, so an empty cell means no trade - there a strike stays while at "
            "least half of the expiries have a value. Untick to see everything.") in html
    form = html[html.index('id="volForm"'):html.index('id="volGo"')]
    assert form.index('id="volCommon"') < form.index('id="volClean"')
    assert "'th.vol.clean'" in html and "var MIN_HIST = 10;" in html
    young = html[html.index("function youngCols("):html.index("function surfaceView(")]
    # v4.175: a column goes when fewer than half of its cells are RANKED in the chosen rank window
    assert "s.rank != null" in young and "old * 2 < n" in young and "sameGrid(j, hs)" in young
    assert "'|' + winChosen()" in html[html.index("function youngKey("):html.index("function youngCols(")]
    # the interpolated tab: a horizon goes only when fewer than half of the rows WITH ANY VALUE reach it
    cv = html[html.index("function cmView("):html.index("function cmLevel(")]
    assert "got * 2 < live" in cv and "j.cells[r].some(function (v) { return v != null; })" in cv
    td = html[html.index("function tidy("):html.index("function fullView(")]
    assert "cols.every(function (c) { return cells[r][c] != null; })" in td
    # v4.200 (user: "remove the liquidity edge bar and also the hover tooltip liquidity information"): the per-tile
    # gauge (v4.181-4.185), its fade, the "Show liquidity" tick, the legend line and the hover card's Liquidity
    # block are gone; the server still ranks (liq / rk in extra) and the watchlist's Opt liq verdict stays
    for gone in ('id="volLiq"', "function liqHtml(", "function liqBar(", "liqAttr(", "vol-lq-pt", "vol-thin",
                 "vol-nolq", 'id="volLegLiq"', "LIQ_KEY", "data-lq", ".vol-chip"):
        assert gone not in html, gone
    rs = html[html.index("function renderSurface("):html.index("function tileLoad(")]
    assert "'<td class=\"vol-cell\" data-r=\"' + r + '\" data-c=\"' + c + '\">' +" in rs
    assert "td.style.cssText = cellStyle(s);" in html
    assert "'background-color:hsla(' + rankHue(rank) + ',70%,45%,.35)'" in html and "var GREY = 'background-color:hsla(0,0%,50%,.18)';" in html
    # v4.189 (user: "when the interface is toggled to dark, the chart background is still white"): the toggle in
    # base.html tells the page, and the charts repaint in place
    assert "document.dispatchEvent(new CustomEvent('th:theme', {detail: {light: light}}));" in html
    from pathlib import Path
    tpl = Path(__file__).resolve().parents[1] / "app" / "templates"
    pc = (tpl / "_price_chart.html").read_text(encoding="utf-8")
    assert "document.addEventListener('th:theme', onTheme);" in pc and "document.addEventListener('th:theme', onThemeDraw);" in pc
    assert "chart.applyOptions({ layout: { background: { color: l ? '#ffffff' : '#0b1220' }, textColor: l ? '#334155' : '#94a3b8' } });" in pc
    assert "if (!el.isConnected) { document.removeEventListener('th:theme', onTheme); return; }" in pc
    assert "IDLE_FG = light ? '#334155' : '#cbd5e1';\n      try { updateBtns(); } catch (e) {}\n      try { redraw(); } catch (e) {}" in pc
    pd = (tpl / "pattern_detail.html").read_text(encoding="utf-8")
    assert "layout: { background: { color: _lightPD ? '#ffffff' : '#0b1220' }, textColor: _lightPD ? '#334155' : '#94a3b8' }," in pd
    assert "document.addEventListener('th:theme', function (ev) {" in pd
    # v4.186: the watchlist pane's per-ticker verdict (Liquid / Fair / Thin) from /options/api/liquidity
    wp = html[html.index("function wlPaint("):html.index("function wlLoad(")]
    assert "'<span class=\"vol-wl-lq text-[10px] whitespace-nowrap text-slate-600\" data-sym=\"' + esc(r.symbol) + '\"></span>'" in wp
    # v4.239: the stock price (with its day change) before the verdict
    assert "'<span class=\"vol-wl-px text-[11px] whitespace-nowrap tabular-nums text-slate-300\" data-sym=\"' + esc(r.symbol) + '\"></span>'" in wp
    assert "LQP = j.prices || {};" in wp
    # v4.240: price and day change in fixed, right-aligned columns, the verdict too
    assert "el.innerHTML = '<span class=\"vol-wl-pv\">' + (ss[2] ? '~' : '') + esc(num(p.spot, 2)) + '</span>' +" in wp
    assert "'<span class=\"vol-wl-pc ' + (c > 0 ?" in wp
    for rule in (".vol-wl-pv { width: 2.95rem; text-align: right; }", ".vol-wl-pc { width: 2.45rem; text-align: right; }",
                 ".vol-wl-lq { flex: 0 1 3.5rem; min-width: 0; overflow: hidden; text-overflow: ellipsis; text-align: right; }"):
        assert rule in html, rule
    assert "wlLiq(l.symbols.map(function (r) { return r.symbol; }));" in wp
    assert "MATP ' + esc(num(r.matp" not in wp          # v4.233: the pane shows the liquidity only, no MATP
    assert "getJSON('/options/api/liquidity?symbols=' + encodeURIComponent(syms.join(',')))" in wp
    assert "var LQ_CLS = {liquid: 'text-emerald-300', fair: 'text-amber-300', thin: 'text-slate-500'};" in wp
    assert "el.textContent = (v.num && v.num !== '-' ? v.num + ' ' : '') + v.label;" in wp   # v4.187: the near OI, then the verdict
    # v4.190 (user: "the liquidity hover tooltip also need to be the same with the vol surface page"): the table popover
    assert '<div id="volLqPop" class="vol-pop hidden" role="tooltip" style="width:19rem"></div>' in html
    # v4.191 (user: the pane "does not show liquidity tooltip table"): the popover sits OUTSIDE both tab panels -
    # inside the hidden Interpolated panel it could never show on the Surface tab
    cm_end = html.index("</section>", html.index('<section id="volPanelCm"'))
    assert html.index('id="volLqPop"') > cm_end
    lt = html[html.index("function lqTipHtml("):html.index("function lqPopPlace(")]
    assert "<th>Fair &ge;</th><th>Liquid &ge;</th>" in lt and "lq-name" in lt and "(LQ_VAL[f.level] || '')" in lt
    assert "Near the money = ' + esc(v.near_words || '')" in lt
    assert "var row = e.target.closest ? e.target.closest('.vol-wl-row') : null, v = row && LQV[row.dataset.sym];" in html
    assert "pop.innerHTML = lqTipHtml(row.dataset.sym, v);" in html and ".vol-pop .lq-tbl { width: 100%;" in html
    # v4.179 (user, AMD on 2026-10-13: "only 2 strike listed"): a past day's grid holds only the contracts that
    # traded, so a gap is no trade - a row stays while half of the shown expiries have a value; the latest pass
    # keeps the every-column rule
    assert "function tidy(cells, nCols, dropCol, minShare)" in td
    assert "if (minShare == null) return cols.every(" in td and "return got >= Math.ceil(cols.length * minShare);" in td
    sv = html[html.index("function surfaceView("):html.index("function tidyNote(")]
    assert "tidy(j.cells || [], n, youngCols(j), j.source === 'latest' ? null : 0.5)" in sv
    assert "an empty cell: no open interest, volume or IV at the close" in html     # v4.225: the closing snapshot
    assert "' hidden by the tick'" in html and "tidyNote(vw, 'expiry', 'expiries')" in html
    assert "tidyNote(vw, 'horizon', 'horizons')" in html and "tidyNote(vw, 'horizon', 'horizons', 'row', 'rows')" in html
    # the history's arrival redraws the tidy grid; the tick repaints without a request
    assert "if (cleanOn()) renderSurface(j); else paintHistory(j, h);" in html
    tick = html[html.index("$('volClean').addEventListener('change'"):]
    tick = tick[:tick.index("});") + 3]
    assert "renderSurface(V.last)" in tick and "renderCm(CM.last)" in tick and "getJSON" not in tick


def test_the_rank_window_api(client, fake, screener_url, monkeypatch):
    """v4.175: GET /options/api/surface/history?window=N - one rank window for the whole surface, in
    calendar days (30 / 60 / 90 / 180 / 270 / 365, default 365); a bad value is a 400."""
    from app.routes import options_page

    seen = []

    def fake_history(s, symbol, day, window_days=None, **o):
        seen.append(window_days)
        return {"cells": {}, "days": 0, "window": None, "window_days": window_days}

    monkeypatch.setattr(options_page, "_surface_history", fake_history)
    j = client.get("/options/api/surface/history", params={"symbol": "AAPL"}).json()
    assert j["ok"] is True and j["window_days"] == 365 and seen[-1] == 365
    j = client.get("/options/api/surface/history", params={"symbol": "AAPL", "window": "90"}).json()
    assert j["ok"] is True and j["window_days"] == 90 and seen[-1] == 90
    for bad in ("9", "abc", "0", "1501", "90.5"):          # v4.197: 45 and 400 are now valid custom windows
        r = client.get("/options/api/surface/history", params={"symbol": "AAPL", "window": bad})
        assert r.status_code == 400 and r.json()["ok"] is False and "window" in r.json()["error"], bad
    assert len(seen) == 2


def test_the_page_has_the_rank_window(client, fake):
    """v4.175 (user: a contract's colour must be over the same span for every cell): a radio row at the top
    of the Volatility Surface tab - 30 ... 365 days, 365 by default, remembered in th.vol.window; a change
    re-fetches the history only (no new surface) and repaints; the legend and the hover card name the window."""
    html = client.get("/options").text
    panel = html[html.index('<section id="volPanelSurface"'):html.index('id="volTable"')]
    assert panel.index('id="volWin"') < panel.index('id="volInfoRow"')
    # v4.208 (user: "Rank window use drop down ... the text box and the apply only shown when [custom] selected")
    assert '<select id="volWinSel" class="vol-sel">' in panel and 'type="radio" name="volWin"' not in panel
    for w in (30, 60, 90, 180, 270):
        assert '<option value="%d">%d days</option>' % (w, w) in panel, w
    assert '<option value="365" selected>365 days</option>' in panel and '<option value="custom">custom&hellip;</option>' in panel
    assert '<span id="volWinCustomBox" class="hidden items-center gap-1"' in panel
    assert "var WIN_KEY = 'th.vol.window', WINS = [30, 60, 90, 180, 270, 365], WIN_MIN = 10, WIN_MAX = 1500;" in html
    # v4.197 (user: "a radio button custom for user to key in the rank window ... a button to click"): the custom
    # radio, its number box (10-1500) and an Apply button; Enter / blur apply too; out of range keeps the last window
    assert '<input type="number" id="volWinN" min="10" max="1500" step="1" placeholder="days"' in panel
    assert '<button type="button" id="volWinGo"' in panel and ">Apply</button>" in panel
    assert "if (sel === 'custom') { var c = winCustom(); return c == null ? 365 : c; }" in html
    assert "show($('volWinCustomBox'), c);" in html and "if (!c) { winApply(false); return; }" in html
    assert "$('volWinGo').addEventListener('click', function () { winApply(true); });" in html
    assert "if (e.key === 'Enter') { e.preventDefault(); winApply(true); }" in html
    assert "if (w >= WIN_MIN && w <= WIN_MAX) { $('volWinN').value = String(w); $('volWinSel').value = 'custom'; show($('volWinCustomBox'), true); }" in html
    assert '<span id="volLegWin">IV vs own past 365 days:</span>' in html
    assert "'IV vs own past ' + winChosen() + ' days:'" in html
    # the history request carries the window; a change re-fetches the history only
    assert "getJSON('/options/api/surface/history?' + histParams(q).toString())" in html
    assert "h.set('window', String(winChosen()));" in html
    ch = html[html.index("function winApply(custom)"):]
    ch = ch[:ch.index("$('volWinSel').addEventListener('change'")]
    assert "lsSet(WIN_KEY, String(winChosen()))" in ch and "loadHistory(V.last, V.histQ, V.seq)" in ch
    assert "/options/api/surface?" not in ch and "runSurface" not in ch
    assert "hseq !== V.histSeq" in html                                   # the last window picked wins
    # the hover card: the window in words, the percentile over it, the reason a cell stays grey
    pop = html[html.index("function popoverHtml("):html.index("function showPop(")]
    assert "'<div class=\"vol-pop-row\"><span>Past ' + wd + ' days, ' + intText(s.n) + ' sessions'" in pop
    assert "' sits in that ' + wd + '-day range</span>" in pop
    assert "No colour: ' + esc(s.why || 'under 10 days of history')" in pop
    # v4.180 (user: "i need a colour progress bar to show where it sit today"): the bar under that row, low to
    # high of the window, filled to today's position in its hue
    assert "posBar(s.rank, s.lo, s.hi) +" in pop
    pb = html[html.index("function posBar("):html.index("function sideOf(")]
    assert "'<div class=\"vol-pos\"><i style=\"width:' + pct + '%;background:hsla(' + rankHue(rank) + ',70%,45%,.9)\"></i>'" in pb
    assert "'<b style=\"left:' + pct + '%\"></b></div>'" in pb and "vol-pos-ends" in pb
    assert ".vol-pop .vol-pos { position: relative; height: 6px;" in html
    # v4.280: the Interpolated card's only bar is the cell against its OWN window (cmSeriesHtml), not this surface
    cmp_ = html[html.index("function cmPopHtml("):html.index("function placePop(")]
    assert "posBar(lv," not in cmp_ and "cmSeriesHtml(cmSeriesFor(j, r, c), v, nowWord, j, r, c)" in cmp_
    # v4.282: the bar at once from the surface's stored stats (rank_meta.stats["<h>|<m>"]), the chart when the series lands
    qb = html[html.index("function cmQuickBar("):html.index("function cmSeriesHtml(")]
    assert "j.rank_meta.stats[String(j.horizons[c].days) + '|' + String(j.rows[r].m)]" in qb
    assert "posBar(rk, st.lo, st.hi)" in qb and "if (!cmOwn(j) || !j.rows || !j.horizons || !j.rank_meta.stats || cur == null) return '';" in qb
    sh2 = html[html.index("function cmSeriesHtml("):html.index("function cmModelHtml(")]
    assert "var quick = (j && r != null) ? cmQuickBar(j, r, c, cur, nowWord) : '';" in sh2
    assert "return quick + '<div class=\"text-slate-500 mt-1\">' + (quick ? 'Chart loading - ' : 'History loading - ')" in sh2


def test_the_interpolated_hover_card_has_the_three_panels_and_its_own_history(client, fake):
    """v4.210 (user: "when hover in the interpolated surface, i need the graph to be shown also ... the info box
    should be like the one in the volatility surface with greeks, volatility and the model price but all based
    on the interpolated data"): the Interpolated tab's card = Greeks / Volatility / Model price panels from the
    interpolated figures; the Volatility panel ends with the cell's own day-by-day series (/options/api/cm/series,
    fetched on the first hover after a pause, kept per cell, `end=` for a past-day surface) and the sparkline;
    the Model price panel is Black-Scholes at the cell's strike, the fixed horizon and the interpolated IV. Also
    the normal CDF fix that both tabs' working rely on."""
    html = client.get("/options", params={"tab": "cm"}).text
    cmp_ = html[html.index("function cmPopHtml("):html.index("function placePop(")]
    for needle in ("h += popPanel('Greeks', figs) + popPanel('Volatility', vol) + cmModelHtml(j, x, k, hz, v, mon ? j.rows[r] : null);",
                   "vol += '<hr class=\"vol-sep\">' + cmSeriesHtml(cmSeriesFor(j, r, c), v, nowWord, j, r, c);",
                   "'<div class=\"vol-pop-row\"><span>' + esc(nowCap) + ', interpolated</span><b>'",
                   "vol += cmMoneyWork(j, r, c, b, v, hz);",
                   "The legs\\' greeks, weighted like the IV (by time'",
                   "Click: the interpolation page in a new window - the full working, the term structure and smile, the day-by-day history."):
        assert needle in cmp_, needle
    # v4.280 (user: "in the Interpolated surface need to compare with own historical volatility instead of other
    # expiry or other strike on the same surface"): the card no longer ranks the cell against the other cells of
    # this surface - its only position bar is the cell against its OWN past-N-days range (cmSeriesHtml)
    assert "Where this IV sits on this surface</span>" not in cmp_ and "posBar(lv," not in cmp_ and "cmLevel(j, v)" not in cmp_
    sh = html[html.index("function cmSeriesHtml("):html.index("function cmModelHtml(")]
    assert "'<div class=\"vol-pop-row\"><span>Where ' + nowWord + ' sits in that ' + wd + '-day range</span>" in sh
    assert "posBar(rk, st.lo, st.hi)" in sh
    # the series: one request per cell after a 180 ms pause, kept in CM.series, the card redrawn when it lands
    sf = html[html.index("function cmSeriesFor("):html.index("function cmSeriesHtml(")]
    for needle in ("var q = cmCellQuery(j, r, c), key = cmSeriesKey(q), hit = CM.series[key];",
                   "hit = CM.series[key] = {state: 'loading', s: null, why: '', timer: null};", "}, 180);",
                   "if (CM.popKey !== key) { delete CM.series[key]; return; }",
                   "getJSON('/options/api/cm/series?' + new URLSearchParams(Object.assign({wait: '8'}, q)).toString())",
                   "if (res && res.pending) {", "if (CM.popKey === key) { done(); setTimeout(ask, 1500); } else delete CM.series[key];",
                   "showCmPop(CM.popTd, null)"):
        assert needle in sf, needle
    cq = html[html.index("function cmCellQuery("):html.index("function cmSeriesKey(")]
    assert "if (j.rows) q.m = j.rows[r].m; else q.k = j.strikes[r];" in cq
    assert "if (j.source !== 'latest' && j.on) q.end = j.on;" in cq and "window: winChosen()" in cq
    sh = html[html.index("function cmSeriesHtml("):html.index("function cmModelHtml(")]
    for needle in ("'this cell\\'s interpolated IV, day by day' +", "the first look at a stock reads a year of day files", "History unavailable: ",
                   "'<div class=\"vol-pop-row\"><span>Past ' + wd + ' days, ' + intText(st.n) + ' sessions'",
                   "rk = Math.max(0, Math.min(1, (cur - st.lo) / (st.hi - st.lo)));", "posBar(rk, st.lo, st.hi)",
                   "Days with a lower IV than ' + nowWord",
                   "sparkline({series: s.series, lo: st.lo, hi: st.hi, first: st.first, last: st.last}, cur, win, nowWord, span)",
                   "Earnings in the window:", "<span style=\"color:#d97706\">"):
        assert needle in sh, needle
    # the Model price panel from the interpolated inputs
    mh = html[html.index("function cmModelHtml("):html.index("function cmPopHtml(")]
    for needle in ("var S = +j.spot, K = +k, days = hz && hz.days != null ? +hz.days : null, r = j.rate != null ? +j.rate : 0.04;",
                   "Black-Scholes, from the interpolated inputs below", "K, strike' + (mon ? ' (' + esc(pctText(mon.pct)) + '% of S)' : '')",
                   "' days / 365 (fixed)</span>", "&sigma;, this cell\\'s interpolated IV",
                   "the same as the surface\\'s figure.", "No listed contract has exactly this horizon"):
        assert needle in mh, needle
    # the card's own state, cleared with the grid; the wider card
    assert "CM.series = {};" in html and "CM.popKey = null; CM.popTd = null; CM.popEv = null;" in html
    assert "if (!CM.quiet) { CM.series = {}; CM.popKey = null; }" in html
    assert "function hideCmPop() { $('cmPop').classList.add('hidden'); CM.popKey = null; }" in html
    assert "#cmPop.vol-pop { width: 24rem; }" in html
    sp = html[html.index("function showCmPop(td, ev) {"):html.index("function hideCmPop()")]
    assert "CM.popKey = cmSeriesKey(cmCellQuery(cmGrid(j), r, c));" in sp and "if (CM.popEv) placePop(pop, CM.popEv);" in sp
    # the normal CDF: z / sqrt 2 into the erf approximation, exp(-x^2) - N(0.34) is 0.63, not 0.66 (v4.205's slip)
    nc = html[html.index("function normCdf(z) {"):html.index("function modelWorkHtml(")]
    assert "var x = Math.abs(z) / Math.SQRT2, t = 1 / (1 + 0.3275911 * x);" in nc and "Math.exp(-x * x)" in nc
    assert "Math.exp(-z * z / 2)" not in nc
    if shutil.which("node"):
        import subprocess, tempfile, pathlib
        js = nc + "\nconsole.log(normCdf(0.3368).toFixed(4), normCdf(-0.3368).toFixed(4), normCdf(0).toFixed(4), normCdf(3).toFixed(4));"
        path = pathlib.Path(tempfile.mkdtemp()) / "cdf.js"
        path.write_text(js, encoding="utf-8")
        out = subprocess.run(["node", str(path)], capture_output=True, text=True)
        assert out.stdout.split() == ["0.6319", "0.3681", "0.5000", "0.9987"], out.stdout + out.stderr


def test_a_dropped_connection_is_retried_before_the_page_says_the_server_did_not_answer(client, fake):
    """v4.213 (user: "sometimes when loading the vol surface, it show a message error server did not answer"): getJSON
    tries three times on no connection or a 502 / 503 / 504 (the server restarting behind the tunnel), noting each
    retry in the message box; a page error of our own is reported as such, not as the server's silence."""
    html = client.get("/options").text
    for needle in ("var FETCH_TRIES = 3, FETCH_WAIT = [1500, 3500, 6000];", "function getJSON(url, opts) {",
                   "if ((r.status === 502 || r.status === 503 || r.status === 504) && n < FETCH_TRIES - 1) return again('the server answered ' + r.status);",
                   "err.network = true; throw err;", "function retryNote(n, why)", "function failText(err, what)",
                   "getJSON('/options/api/surface?' + q.toString(), {onRetry: function (n, why) { if (!V.quiet && my === V.seq) msg($('volMsg'), retryNote(n, why)); }})",
                   "getJSON('/options/api/surface/cm?' + q.toString(), {onRetry: function (n, why) { if (!CM.quiet && my === CM.seq) msg($('cmMsg'), retryNote(n, why)); }})",
                   "else msg($('volMsg'), failText(err, 'the surface'));", "else msg($('cmMsg'), failText(err, 'the interpolated surface'));"):
        assert needle in html, needle
    assert "msg($('volMsg'), 'The server did not answer. Try again in a minute.')" not in html
    if shutil.which("node"):
        import pathlib, subprocess, tempfile
        js = html[html.index("  var FETCH_TRIES = 3, FETCH_WAIT"):html.index("  function show(el, on)")]
        js = """var window = {console: console}; var calls = [], log = [];
var fetch = function (url) { calls.push(url); var k = calls.filter(function (u) { return u === url; }).length;
  if (url === 'drop') return k < 3 ? Promise.reject(new TypeError('Failed to fetch')) : Promise.resolve({status: 200, json: function () { return Promise.resolve({ok: true, k: k}); }});
  if (url === 'dead') return Promise.reject(new TypeError('Failed to fetch'));
  if (url === 'gw') return k < 2 ? Promise.resolve({status: 503, json: function () { return Promise.reject(new Error('html')); }}) : Promise.resolve({status: 200, json: function () { return Promise.resolve({ok: true, k: k}); }});
  return Promise.resolve({status: 500, json: function () { return Promise.reject(new Error('html')); }}); };
""" + js + """
FETCH_WAIT = [1, 1, 1];
getJSON('drop', {onRetry: function (n, why) { log.push(n + ':' + why); }}).then(function (j) { console.log('drop', j.ok, j.k, log.join(' ')); log = [];
  return getJSON('gw', {onRetry: function (n, why) { log.push(n + ':' + why); }}); }).then(function (j) { console.log('gw', j.ok, j.k, log.join(' '));
  return getJSON('dead').then(function () { console.log('dead resolved?'); }, function (e) { console.log('dead', e.network === true, calls.filter(function (u) { return u === 'dead'; }).length); }); })
  .then(function () { return getJSON('x'); }).then(function (j) { console.log('x', j.ok, j.error); console.log(failText(new Error('boom'), 'the surface')); console.log(failText({network: true}, 'the surface')); });
"""
        path = pathlib.Path(tempfile.mkdtemp()) / "retry.js"
        path.write_text(js, encoding="utf-8")
        out = subprocess.run(["node", str(path)], capture_output=True, text=True)
        lines = out.stdout.strip().splitlines()
        assert lines[0] == "drop true 3 1:no connection 2:no connection", out.stdout + out.stderr
        assert lines[1] == "gw true 2 1:the server answered 503", out.stdout
        assert lines[2] == "dead true 3", out.stdout
        assert lines[3] == "x false The server answered 500.", out.stdout
        assert lines[4].startswith("The page hit an error drawing the surface (boom)") and lines[5].startswith("The server did not answer after 3 tries - it may be restarting"), out.stdout


def test_the_earnings_dates_on_the_chart_never_sit_on_each_other(client, fake):
    """v4.216 (user, on 2026-05-05 printed over 2026-08-04: "please look into the date"): earnPlace sends a date up-right
    from its line, else up-left, else in short form ("E Aug 4"), turning the one before it left to make room, else only
    an "E"; run as written - the expected layouts are the ones without overlap."""
    html = client.get("/options").text
    js = html[html.index("  function earnPlace(xs, lo, hi) {"):html.index("  function sparkline(s, cur, earn, nowWord, span) {")]
    assert "var LEN = {r: 66, l: 66, R: 38, L: 38}, H = 10," in js and "function apart(a, b) {" in js
    if not shutil.which("node"):
        return
    import pathlib, subprocess, tempfile
    js += """
console.log(earnPlace([20, 120, 220], 0, 298).join(''));          // far apart: all up-right
console.log(earnPlace([32, 103, 175, 243], 0, 298).join(''));     // the user's AMD chart: the last one in short form
console.log(earnPlace([20, 160, 200], 0, 298).join(''));          // two close, both up-right: parallel, no clash
console.log(earnPlace([270], 0, 298).join(''));                   // near the right edge: up-left
console.log(earnPlace([100, 110, 120], 0, 298).join(''));         // three in a crowd
console.log(earnPlace([10, 30], 0, 298).join(''));                // at the left edge
"""
    path = pathlib.Path(tempfile.mkdtemp()) / "earn.js"
    path.write_text(js, encoding="utf-8")
    out = subprocess.run(["node", str(path)], capture_output=True, text=True)
    assert out.stdout.split() == ["rrr", "rrrR", "rrr", "l", "lrn", "rn"], out.stdout + out.stderr


def test_the_option_finder_tab(client, fake):
    """v4.219 (user: "we use the word option find and user can select based on what strategy they are looking at";
    "make this sortable by choice"; "give a date picker"): a third tab with the strategy dropdown (only Buy a call
    built, the rest "coming soon"), today's price, the two prices, the time decay choice with a date picker, the
    rank choice, the table and the coloured surface."""
    html = client.get("/options").text
    for needle in ('id="volTabFind" role="tab" data-vtab="find"', ">Option Finder</button>", 'id="volPanelFind"',
                   '<option value="long_call">Buy a call</option>', '<option value="long_put" disabled>Buy a put - coming soon</option>',
                   '<option value="bull_call_spread" disabled>Bull call spread - coming soon</option>',
                   '<input id="ofTarget" type="hidden">', '<input id="ofWorst" type="hidden">', 'id="ofModeE" value="expiry" checked', 'id="ofModeD" value="date"',
                   'id="ofDate" class="of-in hidden" type="date"', '<option value="rr">Reward over risk</option>',
                   '<option value="roi">Return on investment</option>', "<option value=\"be\">Breakeven closest to the entry price</option>",
                   "fetch" if False else "getJSON('/options/api/finder?' + q.toString()",
                   "if (TAB === 'find') { if (!quiet) runFind(); return; }", "['find', 'volTabFind', 'volPanelFind']",
                   "function ofSorted(rows, key)", "function paintFindMap(rows)", "return r.be_pct == null ? -Infinity : -Math.abs(r.be_pct);",
                   # v4.269: a tile or a row opens the call's Reward / risk working in a window (the history is linked there)
                   "openRR(c.dataset.exp, Number(c.dataset.k));", "function rrUrl(exp, k)", "function openRR(exp, k)",
                   "window.open(rrUrl(exp, k), 'th_of_rr',", "'<td class=\"of-rr'", "call\\'s Reward / risk working"):
        assert needle in html, needle
    assert "openContract(OF.last.symbol, c.dataset.exp, 'C', Number(c.dataset.k), null);" not in html


def test_the_price_bar_range_is_the_members_own(client, fake):
    """v4.262 (user: "the rate +- % of the price movement to be adjustable by user manually key in the value ...
    right click on the price ... preset value from +-10% to +-100% or a custom price ... auto adjust the button
    range on the left side"): a fourth range button takes a keyed %, the bar's right-click menu offers +-10..100 %,
    a keyed range and a keyed price the bar widens to show, and on a handle that handle's price; any range is kept."""
    html = client.get("/options").text
    for needle in ('id="ofRangeCustom" data-ofrange=""', '<div id="ofMenu" class="of-menu hidden" role="menu"',
                   "var OFB_PRESETS = [10, 20, 30];", "function ofbSetRange(r)", "function ofbRangeFor(price)",
                   "function ofbAskRange()", "function ofbAskPrice(k)", "function ofMenuOpen(e, k)",
                   "for (var p = 10; p <= 100; p += 10) h += '<button type=\"button\" data-ofm=\"range:' + p + '\"",
                   'data-ofm="range:ask">Custom range %', 'data-ofm="price:">Key in a price&hellip;',
                   # v4.264 (user: "after click custom price and input figure the status bar did not change in price"):
                   # a keyed price MOVES a handle - above the current price the Target, below it the Worst - and the
                   # menu always offers Set Target / Worst (and Entry when movable) with each one's current price
                   "ofbSet(k, v);                        // the handle moves there",
                   "['target', 'worst', 'entry'].filter(function (x) { return x !== k && (x !== 'entry' || ofEntryUser()); })",
                   ".of-bar-h.flash::before {",
                   # v4.265 (user: "after changing the figures the table in the options finder is not showing"): the
                   # finder's own rules checked as the figure is keyed, so a refused figure keeps the old price and the
                   # table; a refusal from the server stands out and says how to get the table back
                   "if (k === 'target' && v <= px) { window.alert('Buy a call profits when the stock rises: the Target must be above '",
                   "if (k === 'worst' && v >= tgt) { window.alert('The Worst case must be below the Target ('",
                   "k = v > px ? 'target' : 'worst';", "$('ofMsg').classList.toggle('of-msg-err', !(j && j.need_prices));",
                   "The table shows again once the prices are fixed - drag a handle or right-click the bar.", "#ofMsg.of-msg-err {",
                   # v4.266 (the user's screenshot: a stale saved entry of 218.10 on ARM at 152.20, an empty table): the bar
                   # widens by itself so every handle is on the scale; a refusal offers the fix as buttons
                   "if (needR > OFB.range) OFB.range = Math.min(OFB_RANGE_MAX, Math.ceil(needR / 5) * 5);",
                   "function ofRefusal(j) {", "if (j && j.refused) { ofRefusal(j); return; }",
                   'data-offix="entry">Price from today\\\'s price ', 'data-offix="defaults">Start over: Target +10%, Worst -5% of ',
                   "$('ofMsg').addEventListener('click', function (e) {",
                   # v4.276 (user: "showing the chart and user can adjust from the chart the Entry, target and SL and the
                   # bar will be adjusted accordingly"): the price chart under the bar, its three lines draggable, kept in
                   # step with the bar both ways; the chart library loaded on first use
                   'id="ofChartBtn" aria-pressed="false"', 'id="ofChartBox" class="hidden', 'id="ofChart" class="relative select-none"',
                   '<script src="/static/of_chart.js?v=', "new THFinderChart($('ofChart'), {onDrag: ofcApply, onUnlock: ofUnlockEntry})",
                   "function ofcSync()", "function ofcApply(k, price)", "getJSON('/matp/' + encodeURIComponent(sym) + '/prices')",
                   "    ofcSync();                           // v4.276: the chart's lines follow the bar",
                   "if (lsGet('th.of.chart') === '1') ofcToggle(true, false);",
                   "lightweight-charts@4.2.0/dist/lightweight-charts.standalone.production.js",
                   # v4.277 (user: "the entry price cannot be set from the chart"; "open the chart in separate windows and
                   # adjust it"): a drag on Entry unticks the lock; the chart's own window over a BroadcastChannel
                   "function ofUnlockEntry()", "if (h.dataset.ofh === 'entry') ofUnlockEntry();", "if (k === 'entry') ofUnlockEntry();",
                   'id="ofChartPop"', "function ofcPop()", "window.open('/options/finder-chart?symbol=' + encodeURIComponent(OF.sym), 'th_of_chart'",
                   "OFC.bc = new BroadcastChannel('th_of_chart');", "else if (m.type === 'of-set' && m.sym && m.sym === OF.sym) ofcApply(m.k, +m.price);",
                   "$('ofBar').addEventListener('contextmenu', function (e) {",
                   "if (b.id === 'ofRangeCustom') { ofbAskRange(); return; }",
                   "if (r0 >= OFB_RANGE_MIN && r0 <= OFB_RANGE_MAX) OFB.range = r0;",
                   "if (!h || !(OF.spot > 0) || e.button !== 0) return;",
                   "b.innerHTML = preset ? '&plusmn;&hellip;' : '&plusmn;' + OFB.range + '%';"):
        assert needle in html, needle
    assert "if (r0 === 10 || r0 === 20 || r0 === 30) OFB.range = r0;" not in html


def test_the_finder_chart_window_and_the_shared_chart_script(client, fake):
    """v4.277: /options/finder-chart is the chart in its own chromeless window, on the shared /static/of_chart.js,
    linked to the finder page over the BroadcastChannel "th_of_chart"; the script serves and holds the drag logic."""
    html = client.get("/options/finder-chart?symbol=nvda").text
    for needle in ('<b id="fcSym" class="text-slate-100 text-base">NVDA</b>', '<script src="/static/of_chart.js?v=',
                   "new BroadcastChannel('th_of_chart')", "send({type: 'of-hello', sym: S.sym});",
                   "send({type: 'of-set', sym: S.sym, k: k, price: price});", "if (m.type === 'of-state') onState(m);",
                   "fetch('/matp/' + encodeURIComponent(sym) + '/prices'", 'href="/options?tab=find&symbol=NVDA"'):
        assert needle in html, needle
    assert 'href="/options"' not in html                                  # chromeless: no site menu
    js = client.get("/static/of_chart.js")
    assert js.status_code == 200
    # v4.286 (user: "show the ATR(14) ... EMA20 Red EMA50 Green EMA 200 Purple"): the three EMA lines (TradingView's
    # seeding) and ATR(14) (Wilder) computed from the bars, a legend of the hovered bar's figures
    for needle in ("var EMAS = [{n: 20, color: '#ef4444'}, {n: 50, color: '#22c55e'}, {n: 200, color: '#a855f7'}];",
                   "var ATR_N = 14;", "function ema(closes, n)", "if (i === n - 1) out[i] = sum / n;",
                   "else if (i >= n) out[i] = closes[i] * k + out[i - 1] * (1 - k);", "function atr(rows, n)",
                   "else if (i >= n) out[i] = (out[i - 1] * (n - 1) + t) / n;",
                   "self.emaSeries[e.n] = self.chart.addLineSeries({color: e.color, lineWidth: 1, priceLineVisible: false, lastValueVisible: false,",
                   "this.chart.subscribeCrosshairMove(function (param) {", "FinderChart.prototype.indAt = function (i)",
                   "FinderChart.prototype.lastInd = function ()", "ATR(' + ATR_N + ')</span> '", "this.legend.className = 'th-ofc-legend';",
                   # the E badges ON THE TIME AXIS (TradingView's: a boxed E per past date, a dashed purple E + a dashed vertical
                   # line at the upcoming one), re-placed as the chart scrolls; the next date also in the legend
                   "FinderChart.prototype.setEarnings = function (past, next)", "this.axis.className = 'th-ofc-axis';",
                   "this.chart.timeScale().subscribeVisibleLogicalRangeChange(function () { self._place(); });",
                   "b.className = 'th-ofc-e';", "b2.className = 'th-ofc-e th-ofc-e-next';", "line.className = 'th-ofc-e-line';",
                   "function weekdaysBetween(a, b)", "FinderChart.prototype._place = function ()",
                   "if (b.ahead) { if (lastX != null && spacing) x = lastX + b.ahead * spacing; }",
                   "try { this.chart.timeScale().applyOptions({rightOffset: ahead + 5}); } catch (err) { /* ignore */ }",
                   "FinderChart.prototype._nextEarnWords = function ()",
                   # a double-click on a line: a box to type its price; Enter applies through onDrag (the Entry unlocks first)
                   "el.addEventListener('dblclick', function (ev) { self._dbl(ev); }, true);",
                   "FinderChart.prototype._edit = function (k)", "box.className = 'th-ofc-edit';",
                   "if (k === 'entry' && self.lock && self.opts.onUnlock) self.opts.onUnlock();",
                   "if (self.opts.onDrag) self.opts.onDrag(k, p);", "else if (e.key === 'Escape') { e.preventDefault(); self._closeEditor(); }",
                   # the drag's pointer capture swallows the browser's dblclick: a second press on the same line within 400 ms opens the box
                   "if (last && last.k === k && now - last.at < 400 && Math.abs(last.y - this._y(ev)) < 8) {",
                   # v4.293 (user: "when double click on entry, i need to be able to click a button to make the SL to be 1ATR"):
                   # the Entry's and the Worst's box carry the button; the stop goes one ATR(14) from the Entry through onDrag
                   "if (k === 'entry' || k === 'worst') {", "btn.className = 'th-ofc-atr'; btn.textContent = 'SL = 1 ATR';",
                   "self._stopAtAtr(k === 'entry' ? parseFloat(inp.value) : 0, 1);",
                   "FinderChart.prototype._lastAtr = function ()", "FinderChart.prototype._stopAtAtr = function (typedEntry, mult)",
                   "var long = !(this.prices.target > 0) || !(this.prices.entry > 0) || this.prices.target >= this.prices.entry;",
                   "var worst = Math.round((long ? entry - mult * a : entry + mult * a) * 100) / 100;",
                   "if (this.opts.onDrag) this.opts.onDrag('worst', worst);",
                   # v4.295 (CHART_DRAWINGS_DESIGN.md): the drawing layer rides on the finder chart; the line drag keeps priority
                   "FinderChart.prototype.attachDraw = function (symbol)", "blocked: function () { return self.drag != null; }",
                   # v4.297: "cal dd.mm.yyyy" under the MATP axis label, from levels.as_of
                   "FinderChart.prototype._placeCal = function ()", "this.calTag.className = 'th-ofc-cal';",
                   "return 'cal ' + p2(d.getDate()) + '.' + p2(d.getMonth() + 1) + '.' + d.getFullYear();",
                   "if (this.draw && this.draw.busy()) return;", "if (this.draw) this.draw.setBars(rows);",
                   "['pointerdown', 'mousedown'].forEach(function (t) { btn.addEventListener(t, function (e) { e.preventDefault(); e.stopPropagation(); }); });",
                   # v4.294 (user: "when i press the 1 ATR the worst line did not move"): the chart's CAPTURE-phase pointerdown took the
                   # press on the button (the box sits on the line's y) as a drag of the line; a press inside the box is now the box's own
                   "if (this.editor && this.editor.contains(ev.target)) return;",
                   "if (typedEntry > 0 && Math.abs(typedEntry - this.prices.entry) >= 0.005) {"):
        assert needle in js.text, needle
    assert "OFC.inst.setEarnings((j && j.earnings) || [], j && j.next_earnings);" in client.get("/options").text
    assert "OFC.inst.attachDraw(sym);" in client.get("/options").text and "S.inst.attachDraw(sym);" in html   # v4.295
    assert '<script src="/static/th_draw.js?v=' in html and '<script src="/static/th_draw.js?v=' in client.get("/options").text
    assert "S.inst.setEarnings((j && j.earnings) || [], j && j.next_earnings);" in html
    assert "EMA20</b> <b style=\"color:#22c55e\">EMA50</b> <b style=\"color:#a855f7\">EMA200</b>" in client.get("/options").text
    for needle in ("window.THFinderChart = FinderChart;", "FinderChart.load = function (url)", "autoscaleInfoProvider: function (orig)",
                   "FinderChart.prototype._hit = function (y)", "if (k === 'entry' && this.lock && this.opts.onUnlock) this.opts.onUnlock();",
                   "if (p != null && p > 0 && this.opts.onDrag) this.opts.onDrag(this.drag, p);",
                   "el.addEventListener('pointerdown', function (ev) { self._down(ev); }, true);"):
        assert needle in js.text, needle


def test_the_price_says_where_it_came_from(client, fake):
    """v4.220 (user: "show where the price came from"): the surface heading and the Option Finder name the price's
    source - the official close of its day, an estimate from the option prices (amber), or a delayed quote."""
    html = client.get("/options").text
    sp = html[html.index("function spotSource(j) {"):html.index("function infoHead(el, j, detail) {")]
    for needle in ("if (src === 'close') return ['official close'", "if (src === 'parity') return ['estimated from options'",
                   "official close is read at 20:10 ET (08:10 MYT in US summer time, 09:10 in winter)", "if (src === 'massive') return ['stock quote, 15-min delayed'",
                   "if (j && j.source === 'history') return ['close of '"):
        assert needle in sp, needle
    assert "timeZone: 'America/New_York'" in html and ".vol-head-src.est { color: #d97706; }" in html
    assert "'<span class=\"vol-head-src' + (ss[2] ? ' est' : '') + '\" title=\"' + esc(ss[1]) + '\">'" in html
    assert 'id="ofSpotSrc" class="vol-head-src"' in html and "var ofs = spotSource(j);" in html



def test_the_option_finder_ranking_lays_over_the_surface(client, fake):
    """v4.223 (user: "a button so that the ranking of the result can be overlay to the vol surface ... the vol surface
    with the result is to be open in new window"): the finder's button opens /options?tab=surface&rank=... in a new
    window; that window reads the ranking's inputs, shows every call of every expiry, ranks the cells (a #n badge,
    five green tiers, the best ringed, the rest dimmed), a bar with a Rank-by switch and a show / hide tick, and an
    Option Finder panel in the hover card."""
    html = client.get("/options").text
    for needle in ('id="ofSurf"', "Show this ranking on the volatility surface &#8599;",
                   "var q = new URLSearchParams({symbol: j.symbol, tab: 'surface', rank: j.strategy, target: String(j.target),",
                   "window.open('/options?' + q.toString(), '_blank', 'noopener');",
                   'id="volRankBar" class="vol-rankbar hidden"', 'id="volRankSort"', 'id="volRankShow" checked',
                   "if (!q.get('rank') || !q.get('target') || !q.get('worst')) return;",
                   "$('volSide').value = 'call'; $('volExp').value = 'all'; $('volDte').value = '0';",
                   "if ($('volClean')) $('volClean').checked = false;",
                   "function paintRank()", "if (!ex || sideOf(j, k) !== 'C') return;", "td.classList.add('vol-rk', 'vol-rk' + rankTier(hit.i, RK.n));",
                   "'<span class=\"vol-rkb\">#' + (hit.i + 1) + '</span>'", "function rankPanel(j, k, expiry)",
                   "'Option Finder - rank ' + (hit.i + 1) + ' of ' + RK.n", "if (RK.params) { if (RK.sym !== j.symbol && !RK.sym) loadRank(j.symbol); else paintRank(); }",
                   ".vol-grid.vol-rk-on td.vol-cell:not(.vol-rk) { opacity: .28; }", ".vol-grid td.vol-rk1 { background-color: rgba(16,185,129,.62) !important; }",
                   ".vol-grid td.vol-rk-top { box-shadow: inset 0 0 0 2px #d97706; }"):
        assert needle in html, needle
    import shutil, subprocess, tempfile, pathlib
    if shutil.which("node"):
        js = html[html.index("  function rankTier(i, n)"):html.index("  function paintRank()")]
        js += "console.log([0, 1, 3, 5, 8, 9].map(function (i) { return rankTier(i, 10); }).join(''), rankTier(0, 1));"
        path = pathlib.Path(tempfile.mkdtemp()) / "tier.js"
        path.write_text(js, encoding="utf-8")
        out = subprocess.run(["node", str(path)], capture_output=True, text=True)
        assert out.stdout.split() == ["123455", "1"], out.stdout + out.stderr



def test_the_ranking_list_picks_calls_onto_the_surface(client, fake):
    """v4.224 (user: "give me a ranking list and when I click the list the selected will be overlay in the vol surface"):
    in the window the finder opens, the ranked calls as a list in the left panel; a click picks a call (more clicks
    compare several, a second click drops it) and the surface then shows only the picked calls, scrolled to the one
    clicked with its hover card open; "Show all" goes back to the whole ranking."""
    html = client.get("/options").text
    for needle in ('id="volRankPane" class="hidden vol-rankpane', 'id="volRankList"', 'aria-multiselectable="true"', 'id="volRankClear"',
                   "function paintRankList()", "function rankCell(key)", "function focusRank(key)",
                   "if (picked && !RK.sel[key]) return;", "if (picked) td.classList.add('vol-rk-pick');",
                   "if (RK.sel[key]) delete RK.sel[key]; else RK.sel[key] = true;", "if (RK.sel[key]) focusRank(key); else hidePop();",
                   "$('volRankClear').addEventListener('click', function () { RK.sel = {}; hidePop(); paintRank(); });",
                   "td.scrollIntoView({block: 'center', inline: 'center', behavior: 'smooth'});", "showPop(td, {clientX: b.right, clientY: b.top});",
                   "'<span class=\"v\">' + esc(ofCellText(r, RK.sort)) + '</span></button>'",
                   ".vol-grid td.vol-rk-pick { box-shadow: inset 0 0 0 2px #10b981; }", ".vol-rk-row.on { background: rgba(16,185,129,.22);"):
        assert needle in html, needle


def test_the_pane_liquidity_answer_carries_each_tickers_price(client, fake, screener_url):
    """v4.239 (user: "in the watchlist in option surface, I need the last price of the ticker"): the screener's
    stock price, its source and day change ride along with the verdicts; a ticker without a price is left out."""
    from app import screener_db
    from app.screener_models import ScrUnderlying

    with screener_db.session() as s:
        s.add(ScrUnderlying(symbol="AAPL", name="Apple", sec_type="stock", spot=231.5, spot_src="close",
                            spot_as_of=_dt.datetime(2026, 10, 30, 20, 0), chg_pct=1.25, history_done=False,
                            history_tries=0))
        s.add(ScrUnderlying(symbol="AMD", name="AMD", sec_type="stock", spot=None, history_done=False, history_tries=0))
        s.commit()
    j = client.get("/options/api/liquidity", params={"symbols": "aapl,amd,zzzz"}).json()
    assert j["ok"] is True
    assert j["prices"] == {"AAPL": {"spot": 231.5, "spot_src": "close", "spot_as_of": "2026-10-30T20:00:00Z",
                                    "chg_pct": 1.25}}


def test_the_prices_feed_carries_the_past_earnings_dates(monkeypatch):
    """v4.286: /matp/<sym>/prices adds ``earnings`` = the screener's stored earnings dates from the first bar on, for
    the chart's E marks; [] when the screener DB is not there (never an error)."""
    from app import screener_db
    from app.routes import matp as matp_routes
    from app.services import scr_store

    class _S:
        def __enter__(self):
            return self

        def __exit__(self, *a):
            return False

    seen = {}

    def fake_dates(sdb, sym, start, end):
        seen.update(sym=sym, start=start, end=end)
        return [{"on": "2026-07-30", "when": "amc"}, {"on": "2026-10-29", "when": "amc"}]

    monkeypatch.setattr(screener_db, "session", lambda: _S())
    monkeypatch.setattr(scr_store, "earnings_dates", fake_dates)
    rows = [{"time": "2026-06-01", "open": 1, "high": 1, "low": 1, "close": 1}, {"time": "2026-11-30", "open": 1, "high": 1, "low": 1, "close": 1}]
    assert matp_routes._past_earnings("AAPL", rows) == [{"on": "2026-07-30", "when": "amc"}, {"on": "2026-10-29", "when": "amc"}]
    assert seen == {"sym": "AAPL", "start": "2026-06-01", "end": None}
    assert matp_routes._past_earnings("AAPL", []) == []

    def boom(*a, **k):
        raise RuntimeError("no screener db")

    monkeypatch.setattr(scr_store, "earnings_dates", boom)
    assert matp_routes._past_earnings("AAPL", rows) == []
