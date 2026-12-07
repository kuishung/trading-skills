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
        html = c.get("/sector?tab=candles").text
        j = c.get("/sector/api/candles").json()
    finally:
        app.dependency_overrides.clear()
    assert 'data-tab="candles" title="Candles"' in html and 'id="scPane-candles"' in html
    assert 'id="cdlGrid" class="p-2 sm:p-3 grid grid-cols-1 sm:grid-cols-2 xl:grid-cols-3 2xl:grid-cols-4 gap-3"' in html
    assert "if (true) candlesLoad();" in html and 'data-cdl-range="6M"' in html
    assert j["ok"] is True and j["as_of"] == "2026-12-03" and len(j["funds"]) == len(sc.ETFS)
    xlk = next(f for f in j["funds"] if f["symbol"] == "XLK")
    assert xlk["last"] == 104.0 and round(xlk["change_pct"], 3) == round((104.0 - 103.0) / 103.0 * 100, 3) and len(xlk["bars"]) == 3
    xlc = next(f for f in j["funds"] if f["symbol"] == "XLC")
    assert xlc["bars"] == [] and xlc["last"] is None and xlc["change_pct"] is None           # a fund down keeps its card
