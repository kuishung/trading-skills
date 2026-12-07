"""v4.308 (the user: "in the sector rotation I want to add a tab for individual candle stick chart with shown in a
chart grid auto adjusted based on screen size"): the Candles tab and its bars endpoint."""
from __future__ import annotations

from app.main import app
from app.services import prices
from app.services import sector_chart as sc
from tests.test_options_page import _client

BARS = [{"time": "2026-12-0%d" % d, "open": 100.0 + d, "high": 102.0 + d, "low": 99.0 + d, "close": 101.0 + d} for d in (1, 2, 3)]


def test_the_candles_tab_and_its_grid_of_funds(engine, user, monkeypatch):
    monkeypatch.setattr(prices, "fetch_daily_ohlc", lambda sym, rng="2y": [] if sym == "XLC" else list(BARS))
    try:
        c = _client(engine, user.id)
        html = c.get("/sector?tab=multi").text
        legacy = c.get("/sector?tab=candles").text                                       # v4.309: the old name still opens it
        j = c.get("/sector/api/candles").json()
    finally:
        app.dependency_overrides.clear()
    assert 'data-tab="multi" title="Multi Chart"' in html and 'id="scPane-candles"' in html and "if (true) candlesLoad();" in legacy
    # v4.309: zoomable, the Per row picker, the three EMAs
    assert "handleScroll: true, handleScale: true" in html and 'data-cdl-cols="auto"' in html and 'data-cdl-cols="4"' in html
    assert "var CDL_EMAS = [{n: 20, color: '#ef4444'}, {n: 50, color: '#22c55e'}, {n: 300, color: '#a855f7'}];" in html
    assert "EMA300" in html
    assert "cdl-retry" in html and "/sector/api/candles?symbols=" in html                   # v4.309: a failed fund's try again
    assert 'id="cdlGrid" class="p-2 sm:p-3 grid grid-cols-1 sm:grid-cols-2 xl:grid-cols-3 2xl:grid-cols-4 gap-3"' in html
    assert "if (true) candlesLoad();" in html and 'data-cdl-range="6M"' in html
    assert j["ok"] is True and j["as_of"] == "2026-12-03" and len(j["funds"]) == len(sc.ETFS)
    xlk = next(f for f in j["funds"] if f["symbol"] == "XLK")
    assert xlk["last"] == 104.0 and round(xlk["change_pct"], 3) == round((104.0 - 103.0) / 103.0 * 100, 3) and len(xlk["bars"]) == 3
    xlc = next(f for f in j["funds"] if f["symbol"] == "XLC")
    assert xlc["bars"] == [] and xlc["last"] is None and xlc["change_pct"] is None           # a fund down keeps its card


def test_a_fund_that_failed_once_is_read_again_and_symbols_narrows_the_read(engine, user, monkeypatch):
    """v4.309 (the user: "the XLI chart is not working"): a fund whose first Yahoo read came back empty is fetched
    once more after the first pass; ``?symbols=`` fetches only the named funds (the card's "try again")."""
    calls = {"XLI": 0, "XLC": 0, "all": 0}
    import time as _time

    def fake(sym, rng="2y"):
        calls["all"] += 1
        if sym in ("XLI", "XLC"):
            calls[sym] += 1
            if calls[sym] == 1:
                return []                                                                # the first read fails
            return list(BARS) if sym == "XLI" else []                                     # XLI recovers, XLC stays down
        return list(BARS)
    monkeypatch.setattr(prices, "fetch_daily_ohlc", fake)
    monkeypatch.setattr(_time, "sleep", lambda s: None)
    try:
        c = _client(engine, user.id)
        j = c.get("/sector/api/candles").json()
        one = c.get("/sector/api/candles?symbols=xli,QQQ,NOPE").json()
    finally:
        app.dependency_overrides.clear()
    assert calls["XLI"] == 2 + 1 and calls["XLC"] == 2 and calls["all"] == len(sc.ETFS) + 2 + 2
    assert next(f for f in j["funds"] if f["symbol"] == "XLI")["bars"] == BARS
    assert next(f for f in j["funds"] if f["symbol"] == "XLC")["bars"] == []
    assert [f["symbol"] for f in one["funds"]] == ["XLI", "QQQ"] and one["funds"][0]["bars"] == BARS
