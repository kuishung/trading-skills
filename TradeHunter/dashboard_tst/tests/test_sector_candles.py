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
    assert "cdl-retry" in html and "&symbols=" in html and "/sector/api/candles?tf=" in html   # v4.309: a failed fund's try again
    # v4.311: the timeframe, its history ranges, the Layout icons, the mirrored zoom
    assert 'data-cdl-tf="daily"' in html and 'data-cdl-tf="weekly"' in html and 'data-cdl-tf="monthly"' in html
    assert 'data-cdl-range="10Y" data-cdl-of="weekly"' in html and 'data-cdl-range="Max" data-cdl-of="monthly"' in html
    assert ">Layout</span>" in html and ">Per row</span>" not in html and html.count('class="cdl-cols') == 5
    assert '<rect x="25" y="1" width="6" height="12" rx="1"/>' in html             # the 4-per-row icon's last box
    assert "subscribeVisibleLogicalRangeChange(function (r) { cdlMirror(f.symbol, r); })" in html
    # v4.313: on a phone the settings sit in a bottom sheet behind a button (base.html's th-sheet)
    assert 'data-th-sheet-open="cdlSettings"' in html and 'id="cdlSettings" class="th-sheet lg:contents"' in html
    assert 'data-th-sheet-open="scFunds"' in html and 'id="scFunds" class="th-sheet lg:contents"' in html
    assert ".th-sheet.is-open" in html and "htmx:afterSwap" in html and html.count('class="sc-range') == 10
    assert 'id="cdlGrid" class="p-2 sm:p-3 grid grid-cols-1 sm:grid-cols-2 xl:grid-cols-3 2xl:grid-cols-4 gap-3"' in html
    assert "if (true) candlesLoad();" in html and 'data-cdl-range="6M"' in html
    assert j["ok"] is True and j["as_of"] == "2026-12-03" and len(j["funds"]) == len(sc.ETFS)
    assert [f["symbol"] for f in j["funds"][:3]] == ["SPY", "QQQ", "XLK"]             # v4.312: the index funds on top
    assert [f["symbol"] for f in j["funds"][2:]] == [s for s in sc.ETF_SYMBOLS if s not in ("SPY", "QQQ")]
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
    assert [f["symbol"] for f in one["funds"]] == ["QQQ", "XLI"] and one["funds"][1]["bars"] == BARS   # v4.312: QQQ first


def test_weekly_and_monthly_candles_are_resampled_from_a_longer_daily_read(engine, user, monkeypatch):
    """v4.311 (the user: "i need daily chart, weekly chart and monthly chart with a history to be selectable"):
    ``?tf=`` picks the Yahoo range (2y / 10y / max) and resamples the daily bars; an unknown tf is daily."""
    import datetime as _dt

    seen = {}
    day0 = _dt.date(2026, 1, 5)                                                       # a Monday
    days = [day0 + _dt.timedelta(days=i) for i in range(70) if (day0 + _dt.timedelta(days=i)).weekday() < 5]
    daily = [{"time": d.isoformat(), "open": 100.0 + i, "high": 101.0 + i, "low": 99.0 + i, "close": 100.5 + i, "volume": 10}
             for i, d in enumerate(days)]

    def fake(sym, rng="2y"):
        seen[sym] = rng
        return list(daily)
    monkeypatch.setattr(prices, "fetch_daily_ohlc", fake)
    try:
        c = _client(engine, user.id)
        w = c.get("/sector/api/candles?tf=weekly&symbols=SPY").json()
        assert seen["SPY"] == "10y" and w["tf"] == "weekly"
        m = c.get("/sector/api/candles?tf=monthly&symbols=SPY").json()
        assert seen["SPY"] == "max" and m["tf"] == "monthly"
        d = c.get("/sector/api/candles?tf=bogus&symbols=SPY").json()
        assert seen["SPY"] == "2y" and d["tf"] == "daily" and len(d["funds"][0]["bars"]) == len(daily)
    finally:
        app.dependency_overrides.clear()
    wk = w["funds"][0]["bars"]
    assert len(wk) == 10 and wk[0]["time"] == "2026-01-05" and wk[0]["open"] == 100.0 and wk[0]["close"] == 104.5
    assert wk[0]["high"] == 105.0 and wk[0]["low"] == 99.0 and wk[1]["time"] == "2026-01-12"
    mo = m["funds"][0]["bars"]
    assert [b["time"] for b in mo] == ["2026-01-05", "2026-02-02", "2026-03-02"]       # 70 days reach mid-March
    assert mo[0]["open"] == 100.0 and mo[0]["close"] == daily[19]["close"] and mo[0]["high"] == daily[19]["high"]
    assert m["funds"][0]["last"] == mo[-1]["close"]


def test_the_funds_shown_on_the_multi_chart_are_the_members_own_choice(engine, db, user, monkeypatch):
    """v4.314 (the user: "a selector for user to select what assets is shown on the multichart, and this should be
    a per user function. list all the ETF"): every fund listed with a tick box; the picks saved in User.prefs."""
    from app import models

    monkeypatch.setattr(prices, "fetch_daily_ohlc", lambda sym, rng="2y": list(BARS))
    try:
        c = _client(engine, user.id)
        html = c.get("/sector?tab=multi").text
        total = len(sc.MULTI_SYMBOLS)
        assert 'id="cdlFundsBox"' in html and html.count('class="cdl-fund') == total and 'id="cdlFundsN"' in html
        assert f">13/{total}<" in html and html.count("checked>") >= len(sc.ETFS)   # never picked = the sector set
        assert html.index('value="SPY"') < html.index('value="QQQ"') < html.index('value="XLK"')   # the grid's order
        assert "&symbols=' + encodeURIComponent(picks.join(','))" in html            # the page asks only for its picks

        r = c.post("/sector/api/multi-picks", json={"symbols": ["xlk", "QQQ", "NOPE", "QQQ"]})
        assert r.json() == {"ok": True, "symbols": ["QQQ", "XLK"]}
        db.expire_all()
        assert db.get(models.User, user.id).prefs["sector_multi_picks"] == ["XLK", "QQQ"]
        html = c.get("/sector?tab=multi").text
        assert f">2/{total}<" in html
        assert 'class="cdl-fund accent-emerald-500" data-set="sector" value="QQQ" checked' in html
        assert 'class="cdl-fund accent-emerald-500" data-set="sector" value="SPY" checked' not in html

        assert c.post("/sector/api/multi-picks", json={"symbols": []}).json()["symbols"] == []   # none = kept
        assert f">0/{total}<" in c.get("/sector?tab=multi").text
        assert c.post("/sector/api/multi-picks", json={"symbols": None}).json()["symbols"][:2] == ["SPY", "QQQ"]   # cleared = all
    finally:
        app.dependency_overrides.clear()


def test_the_industry_etfs_are_a_separate_list_the_member_may_pick(engine, db, user, monkeypatch):
    """v4.315 (the user: "i need to be able to select other ETF such as SOXX, can you list the major ETFs by
    industry. Separate it from the original list"): a second section grouped by sector; none on by default; a
    picked one is saved and charted after the sector set; the Sector Chart's own list is untouched."""
    monkeypatch.setattr(prices, "fetch_daily_ohlc", lambda sym, rng="2y": list(BARS))
    assert "SOXX" in sc.INDUSTRY_SYMBOLS and "SOXX" not in sc.ETF_SYMBOLS       # separate from the original list
    assert not set(sc.INDUSTRY_SYMBOLS) & set(sc.ETF_SYMBOLS) and len(set(sc.INDUSTRY_SYMBOLS)) == len(sc.INDUSTRY_SYMBOLS)
    assert sc.multi_fund("SOXX")["group"] == "Technology" and sc.multi_fund("XLK")["group"] == ""
    try:
        c = _client(engine, user.id)
        html = c.get("/sector?tab=multi").text
        assert ">Sector set<" in html and ">Industry ETFs<" in html and html.count('class="cdl-set') == 4
        for g in sc.INDUSTRY_GROUPS:
            assert f">{g}</div>" in html
        assert 'data-set="industry" value="SOXX" >' in html                          # offered, not ticked
        assert html.index('value="XLRE"') < html.index(">Industry ETFs<") < html.index('value="SOXX"')

        r = c.post("/sector/api/multi-picks", json={"symbols": ["SOXX", "SPY", "GDX"]})
        assert r.json()["symbols"] == ["SPY", "SOXX", "GDX"]                        # the sector set first
        html = c.get("/sector?tab=multi").text
        assert 'data-set="industry" value="SOXX" checked' in html and f">3/{len(sc.MULTI_SYMBOLS)}<" in html

        j = c.get("/sector/api/candles?symbols=GDX,SOXX,SPY").json()
        assert [f["symbol"] for f in j["funds"]] == ["SPY", "SOXX", "GDX"]
        soxx = j["funds"][1]
        assert soxx["name"] == "iShares Semiconductor ETF" and soxx["group"] == "Technology" and len(soxx["bars"]) == len(BARS)
        assert len(c.get("/sector/api/candles").json()["funds"]) == len(sc.ETFS)   # no symbols = the sector set alone
    finally:
        app.dependency_overrides.clear()
