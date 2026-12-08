"""Sector & Industry — sector rotation (ETF leaders, RRG, correlation) and, later,
industry KPI / peer views.

The rotation cards HTMX-load this router's own fragments (/sector/returns, /sector/rrg,
/sector/chart) off the shared, cached services.etf helpers — no data duplication. (They
originally reused /today/* fragments; that page was removed 2026-09-07.) The
industry-KPI view is Phase 2 (agent-computed peer scorecards; see
COMPANY_ANALYSIS_DESIGN.md).
"""
from __future__ import annotations

from pathlib import Path

from fastapi import APIRouter, Body, Depends, Form, Request
from fastapi.responses import HTMLResponse
from fastapi.templating import Jinja2Templates
from sqlalchemy.orm import Session

from ..db import get_db
from ..models import User
from ..security import require_user

router = APIRouter(prefix="/sector", tags=["sector"])
templates = Jinja2Templates(
    directory=str(Path(__file__).resolve().parent.parent / "templates")
)


def _sector_filter_url(user: User) -> str:
    """The user's saved Finviz screener URL for the Symbol-panel filter ('' if none)."""
    prefs = getattr(user, "prefs", None) or {}
    return prefs.get("sector_finviz_filter") or ""


FILTER_ON_PREF = "sector_finviz_filter_on"   # User.prefs: bool, default True


def _sector_filter_on(user: User) -> bool:
    """Whether the saved filter is switched ON (user, 2026-09-15: "the filter user
    can turn it on or off"). Saved criteria stay saved when it is off; they just
    stop narrowing the lists until it is switched back on. Default on, so a member
    who has never touched the switch sees what they saw before it existed."""
    prefs = getattr(user, "prefs", None) or {}
    return bool(prefs.get(FILTER_ON_PREF, True))


def _sector_saved_codes(user: User) -> str:
    """The sanitized Finviz `f=` criteria codes from the user's saved filter URL —
    whether or not the filter is switched on."""
    from ..services.industry import parse_finviz_filters

    return parse_finviz_filters(_sector_filter_url(user))


def _sector_extra_filters(user: User) -> str:
    """The criteria codes to APPLY: the saved ones when the filter is on, else
    none. Every list on the page (industry symbols, industry counts, the ETF
    basket) reads this, so the switch governs all of them at once."""
    return _sector_saved_codes(user) if _sector_filter_on(user) else ""


def _filter_fragment(request: Request, user: User) -> HTMLResponse:
    url = _sector_filter_url(user)
    codes = _sector_saved_codes(user)
    return templates.TemplateResponse(
        request, "_sector_filter.html",
        {"user": user, "filter_url": url, "codes": codes, "filter_on": _sector_filter_on(user)},
    )


@router.post("/filter/toggle", response_class=HTMLResponse)
def sector_filter_toggle(
    request: Request,
    on: str = Form("1"),
    user: User = Depends(require_user),
    db: Session = Depends(get_db),
):
    """Switch the saved filter on or off without touching the saved URL. Returns
    the refreshed control and fires `sector-filter-changed`, so whichever list is
    showing re-fetches with (or without) the criteria."""
    u = db.get(User, user.id)
    if u is None:
        return _filter_fragment(request, user)
    prefs = dict(u.prefs or {})
    prefs[FILTER_ON_PREF] = on.strip() not in ("0", "", "false", "off")
    u.prefs = prefs
    db.commit()
    resp = _filter_fragment(request, u)
    resp.headers["HX-Trigger"] = "sector-filter-changed"
    return resp


@router.get("", response_class=HTMLResponse)
def sector_home(request: Request, tab: str = "", user: User = Depends(require_user)):
    """The page (v4.250): two side tabs - the RRG Chart (Optuma's embed) and the Sector
    Chart (the ETF history chart with tick boxes, the performance table over 26 periods,
    the picked fund's holdings with sector / industry / performance). Data comes from
    ``/sector/api/etfs`` and ``/sector/api/holdings``; see services/sector_chart.py."""
    from ..services import sector_chart as sc

    etfs = [{"symbol": s, "name": n, "full_name": sc.ETF_FULL_NAMES.get(s, n),
             "color": sc.ETF_COLORS.get(s, "#94a3b8"), "index": s in dict(sc.INDEX_ETFS)}
            for s, n in sc.ETFS]
    return templates.TemplateResponse(
        request, "sector.html",
        {"user": user, "etfs": etfs,
         # v4.308: + the multi-chart tab (named Candles then; "multi" since v4.309, "candles" still accepted)
         "tab": "multi" if tab in ("multi", "candles") else ("chart" if tab == "chart" else "rrg"),
         "periods": [{"key": k, "days": n, "group": g} for k, n, g in sc.PERIODS],
         "default_period": sc.DEFAULT_PERIOD, "default_group": sc.DEFAULT_GROUP,
         "ticked": _sector_ticked(user),
         "multi_picks": _multi_picks(user),                  # v4.314: the funds the member shows on the Multi Chart
         # v4.315: the industry ETFs, a separate list grouped by sector, offered on the Multi Chart's picker only
         "industry_groups": [{"group": g, "funds": [sc.multi_fund(s) for s, _, gg, _ in sc.INDUSTRY_ETFS if gg == g]}
                             for g in sc.INDUSTRY_GROUPS],
         "multi_total": len(sc.MULTI_SYMBOLS)},
    )


MULTI_PREF = "sector_multi_picks"     # User.prefs: the funds shown on the Multi Chart (v4.314); absent = every fund


def _multi_picks(user: User) -> list[str]:
    """v4.314 (user: "a selector for user to select what assets is shown on the multichart, and this should be a per
    user function. list all the ETF"): the member's picks, in the grid's order (SPY, QQQ, then the sectors); every
    fund of the SECTOR SET for a member who has never picked. An empty saved list is kept (= none shown).

    v4.315 (user: "i need to be able to select other ETF such as SOXX ... list the major ETFs by industry. Separate
    it from the original list"): the industry ETFs (``sector_chart.INDUSTRY_ETFS``) may be picked too and follow
    the sector set in the grid; none of them is on by default."""
    from ..services import sector_chart as sc

    prefs = getattr(user, "prefs", None) or {}
    saved = prefs.get(MULTI_PREF)
    order = _multi_order()
    if not isinstance(saved, list):
        return [s for s in order if s in sc.ETF_SYMBOLS]
    keep = {str(s).strip().upper() for s in saved}
    return [s for s in order if s in keep]


@router.post("/api/multi-picks")
def sector_api_multi_picks(
    payload: dict = Body(...),
    user: User = Depends(require_user),
    db: Session = Depends(get_db),
):
    """v4.314: remember which funds the member shows on the Multi Chart - ``{"symbols": [...]}``, unknown symbols
    dropped, an empty list kept (= none shown); anything else clears the memory (= every fund again)."""
    from ..services import sector_chart as sc

    u = db.get(User, user.id)
    if u is None:
        return {"ok": False}
    syms = payload.get("symbols")
    prefs = dict(u.prefs or {})
    if isinstance(syms, list):
        known = set(sc.MULTI_SYMBOLS)                 # v4.315: the industry ETFs too
        seen: list[str] = []
        for s in syms:
            s = str(s).strip().upper()
            if s in known and s not in seen:
                seen.append(s)
        prefs[MULTI_PREF] = seen
    else:
        prefs.pop(MULTI_PREF, None)
    u.prefs = prefs
    db.commit()
    return {"ok": True, "symbols": _multi_picks(u)}


TICKED_PREF = "sector_chart_ticked"   # User.prefs: the funds ticked on the Sector Chart (v4.258)
DEFAULT_TICKED = ["SPY"]              # what a member who has never ticked anything sees


def _sector_ticked(user: User) -> list[str]:
    """The funds the member last ticked on the Sector Chart (user, 2026-11-09: "when user
    tick to show in chart it will remember and show it when the page is loaded"). Saved per
    member, so the choice follows them to any browser; an empty list is a real choice (every
    fund unticked) and is kept as such - only a member who has never ticked gets the default."""
    from ..services import sector_chart as sc

    prefs = getattr(user, "prefs", None) or {}
    saved = prefs.get(TICKED_PREF)
    if not isinstance(saved, list):
        return list(DEFAULT_TICKED)
    known = set(sc.MULTI_SYMBOLS)                 # v4.316: the industry ETFs may be ticked here too
    return [str(s).upper() for s in saved if str(s).upper() in known]


@router.post("/api/ticks")
def sector_api_ticks(
    payload: dict = Body(...),
    user: User = Depends(require_user),
    db: Session = Depends(get_db),
):
    """Remember which funds the member has ticked on the Sector Chart: ``{"symbols": [...]}``,
    unknown symbols dropped, an empty list kept (= none ticked). Anything else clears the
    memory, so the page opens on the default again."""
    from ..services import sector_chart as sc

    u = db.get(User, user.id)
    if u is None:
        return {"ok": False}
    syms = payload.get("symbols")
    prefs = dict(u.prefs or {})
    if isinstance(syms, list):
        known = set(sc.MULTI_SYMBOLS)             # v4.316: the industry ETFs too
        seen: list[str] = []
        for s in syms:
            s = str(s).strip().upper()
            if s in known and s not in seen:
                seen.append(s)
        prefs[TICKED_PREF] = seen
    else:
        prefs.pop(TICKED_PREF, None)
    u.prefs = prefs
    db.commit()
    return {"ok": True, "symbols": prefs.get(TICKED_PREF)}


@router.get("/holdings", response_class=HTMLResponse)
def sector_holdings_window(request: Request, symbol: str = "", group: str = "",
                           user: User = Depends(require_user)):
    """v4.268: one fund's holdings as a full page, opened in a pop-up window from the Sector
    Chart tab's Performance table (user, 2026-11-23: "when user click the ETF i need a new
    window to pop up to show the ticker rather than shown in the panel below. Remove the panel
    below."). ``group`` (days | weeks | months) opens the window on the columns the tab was
    showing. Chromeless, as the chart window is: no site header / menu."""
    from ..services import sector_chart as sc

    sym = (symbol or "").strip().upper()
    if sym not in sc.MULTI_SYMBOLS:              # v4.316: an industry fund opens too (the window says no book is wired)
        return HTMLResponse("<p class='p-6 text-slate-400'>unknown fund</p>", status_code=404)
    info = sc.multi_fund(sym)
    group = group if group in ("days", "weeks", "months") else sc.DEFAULT_GROUP
    return templates.TemplateResponse(
        request, "sector_holdings.html",
        {"user": user, "chromeless": True, "symbol": sym, "name": info["name"],
         "full_name": info["full_name"], "color": info["color"],
         "periods": [{"key": k, "days": n, "group": g} for k, n, g in sc.PERIODS],
         "group": group, "default_group": sc.DEFAULT_GROUP},
    )


CANDLE_TF = {"daily": "2y", "weekly": "10y", "monthly": "max"}     # v4.311: the Yahoo range fetched per timeframe
CANDLE_FIRST = ("SPY", "QQQ")                                       # v4.312: always the first two cards


def _multi_order() -> list[str]:
    """The Multi Chart's grid order: SPY, QQQ (v4.312), the eleven sectors, then the industry ETFs (v4.315)."""
    from ..services import sector_chart as sc

    return list(CANDLE_FIRST) + [s for s in sc.ETF_SYMBOLS if s not in CANDLE_FIRST] + list(sc.INDUSTRY_SYMBOLS)


@router.get("/api/candles")
def api_candles(symbols: str = "", tf: str = "daily", user: User = Depends(require_user)):
    """v4.308 (user: "in the sector rotation I want to add a tab for individual candle stick chart with shown in a
    chart grid auto adjusted based on screen size"): two years of daily candles for every fund of the Sector Chart
    (the 11 SPDR sectors + SPY / QQQ), fetched LIVE from Yahoo through ``prices.fetch_daily_ohlc`` (the chart's
    own cache, 2y, so a fund already charted is a cache hit) - never the parquet store (CLAUDE.md: a live view).
    The page slices 3M / 6M / 1Y / 2Y itself. ``{as_of, funds: [{symbol, name, color, last, change_pct, bars}]}``;
    a fund whose fetch failed comes with ``bars: []`` so the grid still shows its card.

    v4.309 (user: "the XLI chart is not working" - one fund's Yahoo read had failed, so its card said "no bars"
    until the whole page was reloaded): a fund that comes back empty is fetched ONCE MORE after the first pass
    (Yahoo's chart API times out or rate-limits a single request now and then), and ``?symbols=XLI,XLF`` fetches
    only those funds - the card's "try again" uses it.

    v4.311 (user: "i need daily chart, weekly chart and monthly chart with a history to be selectable"):
    ``?tf=daily|weekly|monthly`` - daily = 2 years of daily bars, weekly = 10 years resampled by ISO week
    (``prices.to_weekly``), monthly = Yahoo's whole history resampled by calendar month (``prices.to_monthly``);
    the page slices the history range itself. The response carries ``tf``.

    v4.315: ``?symbols=`` may name the industry ETFs (``sector_chart.INDUSTRY_ETFS``, e.g. SOXX) as well; they come
    after the sector set. With no ``symbols`` the sector set alone is fetched, as before."""
    import time
    from concurrent.futures import ThreadPoolExecutor

    from ..services import prices
    from ..services import sector_chart as sc

    tf = tf if tf in CANDLE_TF else "daily"

    def one(sym: str) -> list[dict]:
        try:
            rows = prices.fetch_daily_ohlc(sym, rng=CANDLE_TF[tf]) or []
        except Exception:  # noqa: BLE001 - one fund down must not empty the grid
            return []
        out = []
        for b in rows:
            try:
                out.append({"time": str(b["time"])[:10], "open": float(b["open"]), "high": float(b["high"]),
                            "low": float(b["low"]), "close": float(b["close"])})
            except (KeyError, TypeError, ValueError):
                continue
        if tf == "weekly":
            out = prices.to_weekly(out)
        elif tf == "monthly":
            out = prices.to_monthly(out)
        return out

    want = [s.strip().upper() for s in symbols.split(",") if s.strip()]
    syms = [s for s in sc.MULTI_SYMBOLS if s in want] if want else list(sc.ETF_SYMBOLS)
    with ThreadPoolExecutor(max_workers=8) as ex:
        bars = dict(zip(syms, ex.map(one, syms)))
    missing = [s for s in syms if not bars.get(s)]
    if missing:                                     # v4.309: one more try, one at a time, a moment later
        time.sleep(1.0)
        for s in missing:
            bars[s] = one(s)
    funds, as_of = [], None
    # v4.312 (user: "I want the QQQ and SPY chart always on top"): the two index funds lead the grid, then the
    # sectors in the Sector Chart's order
    for sym in _multi_order():
        if sym not in bars:
            continue
        info = sc.multi_fund(sym)
        rows = bars.get(sym) or []
        last = rows[-1]["close"] if rows else None
        prev = rows[-2]["close"] if len(rows) > 1 else None
        chg = (last - prev) / prev * 100 if (last is not None and prev) else None
        if rows and (as_of is None or rows[-1]["time"] > as_of):
            as_of = rows[-1]["time"]
        funds.append({"symbol": sym, "name": info["full_name"], "color": info["color"], "group": info["group"],
                      "last": last, "change_pct": chg, "bars": rows})
    return {"ok": True, "as_of": as_of, "tf": tf, "funds": funds}


@router.get("/api/etfs")
def sector_api_etfs(extra: str = "", user: User = Depends(require_user)):
    """The Sector Chart tab's ETF data: 2 years of daily closes per fund for the chart, each
    fund's return over the 26 periods and its sparkline tail.

    v4.316: ``?extra=SOXX,GDX`` adds the named industry funds (``sector_chart.INDUSTRY_ETFS``) after the sector
    set - the page asks for the ones the member has ticked, and for one more when a box is ticked."""
    from ..services import sector_chart as sc

    want = [s.strip().upper() for s in (extra or "").split(",") if s.strip()]
    return {"ok": True, **sc.etf_table(extra=want)}


@router.get("/api/holdings")
def sector_api_holdings(symbol: str = "", user: User = Depends(require_user)):
    """The picked fund's holdings with sector, industry and the 26-period returns."""
    from ..services import sector_chart as sc

    sym = (symbol or "").strip().upper()
    if sym not in sc.MULTI_SYMBOLS:              # v4.316: an industry fund answers with the "no source wired" error
        return {"ok": False, "error": "unknown fund"}
    return {"ok": True, **sc.holdings_table(sym)}


@router.get("/returns", response_class=HTMLResponse)
def sector_returns_panel(
    request: Request, tf: str = "weekly", user: User = Depends(require_user)
):
    """Left-panel fragment: per-sector 1/2/4/8-month returns, grouped by RRG quadrant.

    `tf` picks the RRG timeframe the grouping uses, and it matters more than it
    sounds: measured 2026-09-07, **5 of the 11 sectors sit in a different quadrant
    daily vs weekly**. Health Care was Leading on weekly and Lagging on daily;
    Communication Services the reverse.

    Defaults to **weekly**, which is the timeframe the RRG chart is read on and what
    `services.etf.rrg()` itself defaults to. It previously defaulted to daily on the
    belief that daily was the embed's default -- it is not, and the panel therefore
    contradicted the chart beside it for half the sectors. Daily is still available
    from the toggle for anyone who switches the chart to it.
    """
    from ..services.etf import sector_returns

    ctx = sector_returns(timeframe=tf)
    ctx["user"] = user
    return templates.TemplateResponse(request, "_sector_returns.html", ctx)


@router.get("/etf-structure", response_class=HTMLResponse)
def sector_etf_structure(request: Request, user: User = Depends(require_user)):
    """Swing-structure monitor for every ETF on the Sector ETFs tab.

    User's rule (2026-09-10): *Higher High, Higher Low = Bullish Trend. Lower High
    or Lower Low = Momentum Decreased.* Implemented once in
    `services/structure.py` and read here for all thirteen symbols at once, so the
    tab answers "which sectors are still making higher lows?" at a glance instead
    of one chart at a time.

    Grouped by verdict rather than listed in sector order: the useful question is
    which names sit on each side of the line, and reading that off a mixed list
    means checking thirteen colours one by one.
    """
    from ..services.etf import ETF_UNIVERSE, INDEX_ETFS, panel_symbol_order
    from ..services.structure import structure_for_many

    names = dict(ETF_UNIVERSE) | dict(INDEX_ETFS)
    syms = panel_symbol_order("weekly") + [s for s, _ in INDEX_ETFS]
    res = structure_for_many(syms)

    buckets: dict[str, list] = {"bullish": [], "decelerated": [], "unclear": []}
    for s in syms:
        st = res.get(s) or {}
        buckets.setdefault(st.get("state", "unclear"), []).append({
            "symbol": s, "name": names.get(s, s),
            "verdict": st.get("verdict", "Unclear"), "reason": st.get("reason", ""),
            "high": st.get("high"), "low": st.get("low"),
        })
    groups = [
        {"state": "bullish", "label": "bullish", "rows": buckets["bullish"]},
        {"state": "decelerated", "label": "decelerated", "rows": buckets["decelerated"]},
        {"state": "unclear", "label": "unclear", "rows": buckets["unclear"]},
    ]
    return templates.TemplateResponse(
        request, "_sector_structure.html",
        # 5 min: the underlying structure moves on DAILY bars, so this is about
        # picking up an intraday break of the last swing soon after it happens,
        # not about churning. Every symbol is served from the 15-min price cache
        # in between, so a poll is nearly free.
        {"user": user, "groups": groups, "poll_in": 300},
    )


@router.get("/rrg", response_class=HTMLResponse)
def sector_rrg(request: Request, user: User = Depends(require_user)):
    """Interactive RRG fragment: full weekly RS-Ratio/RS-Momentum series per sector,
    with a scrubbable tail (HTMX-loaded into the center card). Initializes the
    sector show/hide state from the user's saved preference. Also carries the
    leaders table (relative strength vs SPY) for the collapsed, click-to-expand
    panel below the chart — same source that orders the RRG list."""
    from ..services.etf import etf_leaders, rrg_series

    ctx = rrg_series()
    prefs = getattr(user, "prefs", None) or {}
    # list of VISIBLE sector symbols; None => all visible (default).
    ctx["visible"] = prefs.get("rrg_sectors")
    lead = etf_leaders()
    ctx["leaders"] = lead.get("rows") or []
    ctx["leaders_spy"] = lead.get("spy")
    return templates.TemplateResponse(request, "_sector_rrg.html", ctx)


@router.post("/rrg/prefs")
def sector_rrg_prefs(
    payload: dict = Body(...),
    user: User = Depends(require_user),
    db: Session = Depends(get_db),
):
    """Persist the user's RRG sector show/hide selection (list of VISIBLE symbols)."""
    syms = payload.get("sectors")
    u = db.get(User, user.id)
    if u is None:
        return {"ok": False}
    prefs = dict(u.prefs or {})
    if isinstance(syms, list):
        prefs["rrg_sectors"] = [str(s).strip().upper() for s in syms if s][:20]
    else:
        prefs.pop("rrg_sectors", None)
    u.prefs = prefs
    db.commit()
    return {"ok": True}


@router.get("/industries", response_class=HTMLResponse)
def sector_industries_panel(
    request: Request, sector: str = "", user: User = Depends(require_user)
):
    """Fragment: the picked sector's INDUSTRY HEADERS (name + count), rendered as
    child rows under the sector in the 'Sector and Industry' tree. Clicking an
    industry loads its symbols into the Symbol panel. Honours the user's active
    Symbol-panel Finviz filter so the counts reflect only matching tickers."""
    from ..services.industry import sector_industries

    return templates.TemplateResponse(
        request, "_sector_industry_headers.html",
        sector_industries(sector, _sector_extra_filters(user)),
    )


SYM_CONDS_PREF = "sym_conds"     # User.prefs key: {c1..c4: bool}


def _symbols_context(request: Request, sector: str, industry: str, user: User,
                     db: Session) -> dict:
    """The Symbol panel's context, with the member's four setup conditions
    applied (user, 2026-09-15): tickers are scored from live daily bars against
    whichever conditions are switched on and sorted best-first; each row carries
    chips for the conditions it meets. All four off = the plain list."""
    from ..services import ema_setup as es
    from ..services import user_watchlist as uwl
    from ..services.industry import sector_industries

    data = sector_industries(sector, _sector_extra_filters(user))
    if industry:
        match = next((i for i in data["industries"] if i["name"] == industry), None)
        tickers = list(match["tickers"]) if match else []
    else:
        # No industry = the WHOLE sector (user, 2026-09-15: "when click on a
        # sector, all the stock under the filter will be shown in the ticker
        # panel"). Every industry's tickers, de-duplicated, still under the
        # member's Finviz filter because sector_industries applied it.
        seen: set[str] = set()
        tickers = []
        for ind in data["industries"]:
            for t in ind["tickers"]:
                if t["symbol"] not in seen:
                    seen.add(t["symbol"])
                    tickers.append(dict(t, industry=ind["name"]))
    prefs = getattr(user, "prefs", None) or {}
    enabled = es.clean_enabled(prefs.get(SYM_CONDS_PREF))

    if tickers and any(enabled.values()):
        setups = es.setups_for_many([t["symbol"] for t in tickers],
                                    deep=es.needs_deep(enabled))
        for t in tickers:
            st = setups.get(t["symbol"]) or es._blank()
            t["rank"] = es.rank(st, enabled)
            t["setup"] = st
        tickers.sort(key=lambda t: (
            t["rank"]["score"] is None, -(t["rank"]["score"] or 0),
            t["setup"].get("above_pct") if t["setup"].get("above_pct") is not None else 99.0,
            t["symbol"]))
    return {
        "sector": data["sector"], "sector_name": data["name"],
        "industry": industry, "tickers": tickers,
        "filtered": data.get("filtered", False),
        "my_syms": uwl.symbol_set(db, user),
        "enabled": enabled, "cond_labels": es.COND_LABELS, "cond_keys": es.COND_KEYS,
        "ranked": bool(tickers and any(enabled.values())),
    }


@router.get("/symbols", response_class=HTMLResponse)
def sector_symbols_panel(
    request: Request, sector: str = "", industry: str = "",
    user: User = Depends(require_user), db: Session = Depends(get_db),
):
    """Fragment: the tickers of one selected sector+industry (Symbol / Full Name /
    Last Price), rendered into the bottom Symbol panel. When the user has an active
    Finviz filter, only tickers matching the criteria (within the industry) show.
    Each row carries a My-Watchlist star, pre-filled from this user's list, and the
    list is sorted by the member's switched-on setup conditions (_symbols_context)."""
    return templates.TemplateResponse(
        request, "_sector_symbols.html", _symbols_context(request, sector, industry, user, db))


@router.post("/symbols/conds", response_class=HTMLResponse)
async def sector_symbols_conds(
    request: Request, user: User = Depends(require_user), db: Session = Depends(get_db),
):
    """Save which of the four setup conditions are on (checkboxes; an unticked box
    is absent from the form) and re-render the panel, re-sorted."""
    from ..services import ema_setup as es

    form = await request.form()
    enabled = {k: form.get(k) is not None for k in es.COND_KEYS}
    prefs = dict(getattr(user, "prefs", None) or {})
    prefs[SYM_CONDS_PREF] = enabled
    user = db.merge(user)
    user.prefs = prefs
    db.commit()
    return templates.TemplateResponse(
        request, "_sector_symbols.html",
        _symbols_context(request, form.get("sector") or "", form.get("industry") or "", user, db))


@router.get("/chart", response_class=HTMLResponse)
def sector_chart(
    request: Request,
    symbol: str,
    bounce: int = 0,
    user: User = Depends(require_user),
    db: Session = Depends(get_db),
):
    """The inline Chart tab fragment for ONE ticker — the same watchlist chart
    (EMA20/50/200 + MATP/MBP lines + analyst band when the ticker is on the MATP
    board; a plain price chart otherwise). Rendered into #sectorChartBody when a
    Symbol-panel ticker is clicked, so the chart shows in-page (no new window).
    Reuses matp's _chart_context so it matches the Watchlist exactly.

    ``bounce=1`` (the IV Rank list, v4.124) also draws the SUPPORT BOUNCE the setup
    scan found on this ticker - the level, its counted touches and the bounce
    candle - read from the same cached setup the list's chip came from, so the
    line on the chart is the line the chip is talking about."""
    ctx = _chart_ctx(db, user, symbol)
    if bounce:
        ctx["bounce"] = _bounce_overlay(user, ctx["symbol"])
    return templates.TemplateResponse(request, "_sector_chart.html", ctx)


def _bounce_overlay(user: User, sym: str) -> dict | None:
    """The chart's ``chart_bounce`` for ``sym``, or None when the scan found no
    support bounce there. Same switch set (and so the same fetch depth) as the
    list, so this is a cache hit right after a scan."""
    from ..services import ema_setup as es

    enabled = es.clean_enabled((getattr(user, "prefs", None) or {}).get(SYM_CONDS_PREF))
    sup = (es.setup_for(sym, deep=es.needs_deep(enabled)) or {}).get("sup")
    if not sup:
        return None
    return {"level": sup["level"], "zone": sup.get("zone"), "touches": sup.get("touches") or [],
            "bounce": sup.get("bounce"), "d_ema": sup.get("d_ema"), "w_ema": sup.get("w_ema"),
            "vol_ratio": sup.get("vol_ratio"),
            "label": "Support" + (f" ≈ {sup['d_ema']}" if sup.get("d_ema") else "")}


def _chart_ctx(db: Session, user: User, symbol: str) -> dict:
    """The one chart context that both the inline Chart tab and the pop-out chart
    window render, so a holding opened in its own window is the SAME chart —
    MATP/MBP, analyst band, drawing tools, Curate setup, Plot on TV — rather than a
    lookalike that drifts from it."""
    from ..models import MATPLevel
    from .matp import _chart_context

    from ..services import curated as cur

    sym = (symbol or "").strip().upper()
    sel = db.query(MATPLevel).filter(MATPLevel.symbol == sym).first()
    cc = _chart_context(db, sel)
    return {"user": user, "symbol": sym, "sel": sel,
            "sel_band": cc["sel_band"], "sel_patterns": cc["sel_patterns"],
            # This member's newest curated call on the ticker, if any: the chart
            # then mounts and frames it exactly as the Curated page does (user,
            # 2026-09-15: "if there is a curated chart i need it to focus on the
            # curation and it will look like this").
            "curated": cur.latest_for_symbol(db, user, sym)}


@router.get("/chart-window", response_class=HTMLResponse)
def sector_chart_window(request: Request, symbol: str = "",
                        user: User = Depends(require_user),
                        db: Session = Depends(get_db)):
    """A ticker's chart as a full page, opened in its own window from the Sector ETFs
    holdings panel (user, 2026-09-11: "when i click the tickers i will open into a
    chart into a new window, same chart function").

    chromeless: no site header / menu in the pop-out (user, 2026-09-11: "when i click
    on the ticker with the new windows pop up, do no show the heading and menu") — it
    is a chart window, not a second copy of the site. base.html honours the flag."""
    return templates.TemplateResponse(
        request, "sector_chart_window.html",
        {**_chart_ctx(db, user, symbol), "chromeless": True,
         # frame the stored trade setup on load (user, 2026-09-15: "the chart needs
         # to focus on the current candle, zoomed to the setup")
         "focus_setup": True})


@router.get("/basket", response_class=HTMLResponse)
def sector_basket(request: Request, symbol: str = "", sort: str = "",
                  user: User = Depends(require_user), db: Session = Depends(get_db)):
    """Fragment: the ETF basket — what one fund holds, filtered by the member's
    Finviz criteria and ranked by their setup conditions (user, 2026-09-15: "select
    by ETF basket of tickers where it will be shortlisted based on the criteria
    given"). The bottom of the ticker panel in ETF-basket mode."""
    return templates.TemplateResponse(
        request, "_sector_basket.html", _basket_context(symbol, sort, user, db))


@router.post("/basket/conds", response_class=HTMLResponse)
async def sector_basket_conds(
    request: Request, user: User = Depends(require_user), db: Session = Depends(get_db),
):
    """Save which setup conditions are on — the SAME preference the industry list
    uses (one technical setup, two ways of picking tickers) — and re-render the
    basket, re-ranked."""
    from ..services import ema_setup as es

    form = await request.form()
    enabled = {k: form.get(k) is not None for k in es.COND_KEYS}
    prefs = dict(getattr(user, "prefs", None) or {})
    prefs[SYM_CONDS_PREF] = enabled
    user = db.merge(user)
    user.prefs = prefs
    db.commit()
    return templates.TemplateResponse(
        request, "_sector_basket.html",
        _basket_context(form.get("symbol") or "", form.get("sort") or "", user, db))


def _basket_context(symbol: str, sort: str, user: User, db: Session) -> dict:
    import datetime as _dt

    from ..models import CuratedTicker
    from ..services import ema_setup as es
    from ..services import etf_holdings as eh
    from ..services import user_watchlist as uwl

    prefs = getattr(user, "prefs", None) or {}
    enabled = es.clean_enabled(prefs.get(SYM_CONDS_PREF))
    ctx = eh.components(symbol, sort, extra_filters=_sector_extra_filters(user),
                        enabled=enabled)
    # which holdings THIS member curated TODAY (user, 2026-09-13), so a name already
    # worked on this session is marked in the list
    today = _dt.date.today().isoformat()
    curated = db.query(CuratedTicker.symbol).filter(
        CuratedTicker.user_id == user.id, CuratedTicker.curated_on == today).all()
    ctx.update({
        "my_syms": uwl.symbol_set(db, user),
        "curated_today": {r[0] for r in curated},
        "enabled": enabled, "cond_labels": es.COND_LABELS, "cond_keys": es.COND_KEYS,
    })
    return ctx


@router.get("/filter", response_class=HTMLResponse)
def sector_filter_control(request: Request, user: User = Depends(require_user)):
    """The Symbol-panel filter control (toggle button + URL form), reflecting the
    user's currently-saved Finviz screener filter. Loaded into the Symbol pane header."""
    return _filter_fragment(request, user)


@router.post("/filter", response_class=HTMLResponse)
def sector_set_filter(
    request: Request,
    url: str = Form(""),
    user: User = Depends(require_user),
    db: Session = Depends(get_db),
):
    """Save (or clear, when empty / no criteria) the user's Symbol-panel Finviz
    filter URL. Returns the refreshed control and fires `sector-filter-changed` so
    the page re-fetches the currently-selected industry's (now filtered) symbols."""
    from ..services.industry import parse_finviz_filters

    u = db.get(User, user.id)
    if u is None:
        return _filter_fragment(request, user)
    prefs = dict(u.prefs or {})
    codes = parse_finviz_filters(url)
    if codes:
        prefs["sector_finviz_filter"] = url.strip()
    else:
        prefs.pop("sector_finviz_filter", None)
    u.prefs = prefs
    db.commit()
    resp = _filter_fragment(request, u)
    resp.headers["HX-Trigger"] = "sector-filter-changed"
    return resp
