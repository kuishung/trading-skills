"""MATP board (Median Analyst Target Price) + per-ticker history.

GET /matp           -> current MATP/MBP per symbol (from MATPLevel)
GET /matp/{symbol}  -> how that symbol's MATP evolved (MATPHistory) + a chart

Data is pushed in by the Nous Hermes agent via /api/matp (this process runs no
LLM and does no scraping). Approved members only.
"""
from __future__ import annotations

import datetime as _dt
import logging
from pathlib import Path

from fastapi import APIRouter, Depends, Form, Request
from fastapi.responses import HTMLResponse, RedirectResponse
from fastapi.templating import Jinja2Templates
from sqlalchemy.orm import Session

from ..config import settings
from ..db import get_db
from ..models import (
    FinvizFilter,
    MATPHistory,
    MATPLevel,
    MATPRefreshRequest,
    MATPTarget,
    User,
)
from ..security import require_moderator, require_user
from ..services import discord
from ..services import user_watchlist as uwl

# request states that mean "the agent hasn't finished this yet"
_OPEN_STATES = ("pending", "running")

# Board sort: actionable bounce signals float to the top.
_SIGNAL_RANK = {"HOT": 0, "WARM": 1, "WATCHING": 2}


def _signal_key(lv):
    return (_SIGNAL_RANK.get((lv.signal or "").upper(), 3), lv.symbol)


def _valid_symbol(sym: str) -> bool:
    """Same shape check the ad-hoc Run box uses — a US ticker, not free text."""
    return bool(sym) and 1 <= len(sym) <= 6 and all(c.isalpha() or c in ".-" for c in sym)


def _ensure_first_calc(db: Session, user: User, sym: str) -> bool:
    """Queue the FIRST MATP/MBP calculation for a ticker that has none.

    A ticker starred from anywhere on the platform belongs to no screener, so
    nothing in the scheduled pipeline is obliged to compute it promptly — its
    MATP/MBP columns read "-" until some cycle happens to pick it up. Requesting
    it explicitly is the same thing the row's manual refresh does, so the agent's
    next poll (~10 min) computes it and the row fills in.

    Only for tickers with NO median on record: a ticker that already has one is
    refreshed on its normal cadence, and re-requesting it on every star would
    burn a MarketBeat browse per click. `_enqueue` additionally refuses to create
    a duplicate open request, so repeated stars can't pile up requests.
    """
    if not _valid_symbol(sym):
        return False
    lv = db.query(MATPLevel).filter(MATPLevel.symbol == sym).first()
    if lv is not None and lv.matp is not None:
        return False
    return _enqueue(db, "ticker", symbol=sym, user=user)

router = APIRouter(prefix="/matp", tags=["matp"])
templates = Jinja2Templates(
    directory=str(Path(__file__).resolve().parent.parent / "templates")
)


def _default_wl(db: Session, user: User) -> str:
    """Which watchlist a bare /matp opens on.

    The nav's "Watchlist" link has no ?wl=, and it used to land on **All** — the
    union of every screener, which is the research universe, not the user's own
    list. Clicking "Watchlist" should show YOUR watchlist, so a bare visit now
    opens on **mine**.

    Falls back to All for a user who hasn't starred anything yet: a brand-new
    member would otherwise land on an empty board with no sense of what the
    platform holds. The fallback stops applying the moment they star one ticker.
    An explicit ?wl= is always honoured — this only decides the default.
    """
    return "mine" if uwl.symbols(db, user) else "all"


def _chart_context(db: Session, sel) -> dict:
    """The selected ticker's consensus band + analyst summary + runtime patterns.
    Shared by the full board (matp_home) and the lazy chart-pane swap (matp_chart)
    so clicking a ticker recomputes only THAT ticker, never the whole watchlist."""
    sel_band, sel_targets, sel_patterns = None, [], []
    if sel is not None:
        sel_targets = _ticker_targets(db, sel.symbol, sel.last_earnings_date)
        analysis = _ticker_analysis(sel.symbol)
        sel_patterns = analysis["patterns"]
        latest = (
            db.query(MATPHistory)
            .filter(MATPHistory.symbol == sel.symbol)
            .order_by(MATPHistory.as_of.desc())
            .first()
        )
        if latest is not None:
            incl = [
                {"brokerage": t["brokerage"], "price": t["target_price"]}
                for t in sel_targets if t["included"]
            ]
            sel_band = _build_band(
                latest.target_low, latest.target_high, sel.mbp, sel.matp,
                analysts=incl, current=analysis["current"],
            )
    return {"sel_band": sel_band, "sel_targets": sel_targets, "sel_patterns": sel_patterns}


@router.get("", response_class=HTMLResponse)
def matp_home(
    request: Request,
    symbol: str | None = None,  # ?symbol=NVDA -> show its chart inline on the board
    wl: str | None = None,      # ?wl=all | individual | <filter_id>
    user: User = Depends(require_user),
    db: Session = Depends(get_db),
):
    all_levels = db.query(MATPLevel).all()
    active = sorted(
        [lv for lv in all_levels if (lv.status or "active") == "active"],
        key=_signal_key,
    )
    dropped = sorted(
        [lv for lv in all_levels if (lv.status or "active") == "dropped"],
        key=lambda lv: lv.symbol,
    )
    filters = db.query(FinvizFilter).all()
    # filter id -> description, so the board can label which screen sourced a name
    filt_names = {f.id: f.description for f in filters}
    active_filters = [f for f in filters if f.is_active]

    # open (pending/running) refresh requests -> show status; suppress dup buttons
    open_reqs = (
        db.query(MATPRefreshRequest)
        .filter(MATPRefreshRequest.status.in_(_OPEN_STATES))
        .all()
    )
    open_symbols = {r.symbol for r in open_reqs if r.scope == "ticker" and r.symbol}
    open_filter_ids = {r.filter_id for r in open_reqs if r.scope == "filter"}

    # watchlist rail: group active tickers by their source filter (active order
    # carries through, so signals stay on top within each watchlist)
    by_filter: dict = {}
    for lv in active:
        by_filter.setdefault(lv.filter_id, []).append(lv)
    unfiled = by_filter.get(None, [])

    # selected watchlist: ?wl = all | mine | individual | <filter_id>. "all" shows
    # every active ticker; "mine" is this user's own starred list; "individual"
    # shows the ad-hoc (no-filter) tickers. No ?wl= at all (the nav link) opens
    # on the user's own watchlist — see _default_wl.
    valid_ids = {str(f.id) for f in active_filters}
    sel_wl = (wl or _default_wl(db, user)).strip()
    if sel_wl == "mine":
        shown_tickers = uwl.levels_for(db, user, all_levels)
    elif sel_wl == "individual":
        shown_tickers = list(unfiled)
    elif sel_wl in valid_ids:
        shown_tickers = list(by_filter.get(int(sel_wl), []))
    else:
        sel_wl = "all"
        shown_tickers = list(active)

    # selected ticker: ?symbol=… , else the first ticker of the shown watchlist
    # (so a chart shows on load without a click).
    sel = None
    if symbol:
        sym = symbol.strip().upper()
        sel = next((lv for lv in all_levels if lv.symbol == sym), None)
        # Explicitly asked for a ticker with no MATPLevel row (e.g. one starred
        # into My Watchlist before an MATP run covered it): chart THAT ticker
        # price-only, rather than silently falling through to a different one.
        if sel is None and sym:
            sel = uwl.PlaceholderLevel(sym)
    if sel is None:
        sel = shown_tickers[0] if shown_tickers else (active[0] if active else None)

    # selected ticker's consensus band + analyst summary + live analysis
    ctx = _chart_context(db, sel)

    return templates.TemplateResponse(
        request,
        "matp.html",
        {
            "user": user,
            "active": active,
            "dropped": dropped,
            "filt_names": filt_names,
            "active_filters": active_filters,
            "open_reqs": open_reqs,
            "open_symbols": open_symbols,
            "open_filter_ids": open_filter_ids,
            "sel_wl": sel_wl,
            "sel": sel,
            "my_count": len(uwl.symbols(db, user)),
            **ctx,
        },
    )


@router.get("/ticker-search")
def ticker_search(q: str = "", user: User = Depends(require_user)):
    """Typeahead suggestions for the ad-hoc ticker box: US tickers + company
    names matching the query (Yahoo search). Returns [] on failure."""
    from ..services.prices import search_tickers

    return {"results": search_tickers(q)}


# ── My Watchlist (per-user stars) ────────────────────────────────────────────
# Declared BEFORE the "/{symbol}" routes below, otherwise "my" would be captured
# as a ticker symbol by the catch-all.

@router.post("/my/toggle")
def my_watchlist_toggle(
    symbol: str = Form(...),
    user: User = Depends(require_user),
    db: Session = Depends(get_db),
):
    """Star / unstar a ticker on THIS user's watchlist. Idempotent per state, so
    a double-click can't 500. Returns the new state for the UI to paint."""
    sym = (symbol or "").strip().upper()
    if not sym:
        return {"ok": False, "error": "no symbol"}
    starred = uwl.toggle(db, user, sym)
    # Starring a ticker nobody has ever computed queues that first calculation —
    # otherwise the row would show "-" for MATP/MBP indefinitely.
    queued = _ensure_first_calc(db, user, sym) if starred else False
    return {"ok": True, "symbol": sym, "starred": starred, "queued": queued,
            "count": len(uwl.symbols(db, user))}


@router.post("/my/add")
def my_watchlist_add(
    symbol: str = Form(...),
    note: str | None = Form(None),
    user: User = Depends(require_user),
    db: Session = Depends(get_db),
):
    """Add-only (the "Add to Watchlist" buttons on Sector & Industry and the
    Company page). Already-present is a success, not an error."""
    sym = (symbol or "").strip().upper()
    if not sym:
        return {"ok": False, "error": "no symbol"}
    added = uwl.add(db, user, sym, note)
    queued = _ensure_first_calc(db, user, sym)
    return {"ok": True, "symbol": sym, "added": added, "starred": True,
            "queued": queued, "count": len(uwl.symbols(db, user))}


def _watchlist_context(
    db: Session, user: User, wl: str | None, sym: str | None
) -> dict:
    """Everything `_watchlist.html` renders. Split out from the GET handler so
    the + quick-add POST can re-render the same panel from its own response."""
    all_levels = db.query(MATPLevel).all()
    active = sorted(
        [lv for lv in all_levels if (lv.status or "active") == "active"], key=_signal_key
    )
    dropped = sorted(
        [lv for lv in all_levels if (lv.status or "active") == "dropped"],
        key=lambda lv: lv.symbol,
    )
    active_filters = [f for f in db.query(FinvizFilter).all() if f.is_active]
    open_reqs = (
        db.query(MATPRefreshRequest)
        .filter(MATPRefreshRequest.status.in_(_OPEN_STATES))
        .all()
    )
    open_symbols = {r.symbol for r in open_reqs if r.scope == "ticker" and r.symbol}
    by_filter: dict = {}
    for lv in active:
        by_filter.setdefault(lv.filter_id, []).append(lv)
    unfiled = by_filter.get(None, [])

    valid_ids = {str(f.id) for f in active_filters}
    sel_wl = (wl or _default_wl(db, user)).strip()
    if sel_wl == "mine":
        shown = uwl.levels_for(db, user, all_levels)
    elif sel_wl == "individual":
        shown = list(unfiled)
    elif sel_wl in valid_ids:
        shown = list(by_filter.get(int(sel_wl), []))
        if not shown and not any(lv.filter_id == int(sel_wl) for lv in all_levels):
            # v4.195: a screen no run has touched yet lists its tickers at once, price only
            shown = _seed_filter(db, int(sel_wl))
    else:
        shown = list(active)

    live = _watchlist_signals_fast(shown)
    liq = _watchlist_liquidity(shown, user)       # v4.186: the option-liquidity verdict per ticker

    # "Refreshed" stamp for this watchlist: for a Finviz-filter watchlist it's
    # the filter's last completed run (advanced by the scheduled MATP run); for
    # All / Selective it falls back to the newest ticker as_of in the set.
    wl_refreshed = None
    if sel_wl in valid_ids:
        f = next((x for x in active_filters if str(x.id) == sel_wl), None)
        wl_refreshed = f.last_run_at if f else None
    if wl_refreshed is None:
        stamps = [lv.as_of for lv in shown if lv.as_of is not None]
        wl_refreshed = max(stamps) if stamps else None

    # split: disqualified = live price ABOVE the max-buy price (MBP) OR the ticker
    # is in a downtrend (EMA20<EMA50<EMA200) — no long setup either way.
    qualified, disqualified = [], []
    for lv in shown:
        lr = live.get(lv.symbol, {})
        cur = lr.get("current")
        above_mbp = cur is not None and lv.mbp is not None and cur > lv.mbp
        is_down = str(lr.get("trend") or lv.trend or "").lower().startswith("down")
        if above_mbp or is_down:
            disqualified.append(lv)
        else:
            qualified.append(lv)

    return {
        "user": user,
        "qualified": qualified,
        "disqualified": disqualified,
        "dropped": dropped,
        "open_symbols": open_symbols,
        "sel_sym": (sym or "").strip().upper(),
        "sel_wl": sel_wl,
        "live": live,
        "liq": liq,
        "liq_thresholds": _liq_thresholds(user),
        "liq_error": "",
        "wl_refreshed": wl_refreshed,
        "my_syms": uwl.symbol_set(db, user),
    }


log = logging.getLogger(__name__)


def _seed_filter(db: Session, fid: int) -> list:
    """v4.195: the first look at a screen's watchlist before any MATP run - its tickers,
    price only, sorted by symbol (``matp_queue.seed_filter_members``); [] when the screen
    cannot be read."""
    from ..services.matp_queue import seed_filter_members

    f = db.get(FinvizFilter, fid)
    if f is None:
        return []
    try:
        rows = seed_filter_members(db, f)
    except Exception:  # noqa: BLE001
        log.exception("seeding filter %s failed", fid)
        return []
    return sorted(rows, key=lambda lv: lv.symbol or "")


def _liq_thresholds(user) -> dict:
    from ..services import opt_liquidity

    return opt_liquidity.read_thresholds(user)


def _watchlist_liquidity(levels, user) -> dict:
    """v4.186: ``{symbol: verdict}`` from the screener's last pass for the tickers shown -
    soft-fail (an empty dict: every verdict reads "-") when the screener DB is not there."""
    from .. import screener_db
    from ..services import opt_liquidity

    syms = []
    for lv in levels or ():
        if lv.symbol and lv.symbol not in syms:
            syms.append(lv.symbol)
    if not syms:
        return {}
    try:
        with screener_db.session() as s:
            return opt_liquidity.verdicts(s, syms, opt_liquidity.read_thresholds(user))
    except Exception:  # noqa: BLE001 - the column shows "-" rather than breaking the watchlist
        log.exception("watchlist option liquidity failed")
        return {}


@router.get("/watchlist", response_class=HTMLResponse)
def matp_watchlist(
    request: Request,
    wl: str | None = None,    # all | mine | individual | <filter_id>
    sym: str | None = None,
    user: User = Depends(require_user),
    db: Session = Depends(get_db),
):
    """Lazy-loaded watchlist grid with RUNTIME trend/signal + a price>MBP split.
    Loaded via HTMX after the page renders so computing live signals never
    freezes the main view (cached + bounded concurrency)."""
    return templates.TemplateResponse(
        request, "_watchlist.html", _watchlist_context(db, user, wl, sym)
    )


@router.post("/my/quick-add", response_class=HTMLResponse)
def my_watchlist_quick_add(
    request: Request,
    symbol: str = Form(...),
    wl: str = Form("mine"),
    sym: str = Form(""),
    user: User = Depends(require_user),
    db: Session = Depends(get_db),
):
    """The + box on My Watchlist: star a ticker and compute it if it's new.

    My Watchlist is the one list a member fills themselves, so it's also the one
    place a ticker can arrive with no MATP/MBP at all. Adding therefore does both
    halves of what the user means by "add": the star, and — when nothing has ever
    computed that symbol — the first MATP/MBP calculation (see _ensure_first_calc).

    Returns the re-rendered panel rather than JSON so the new row appears at once,
    already carrying the amber queued marker; `HX-Trigger: refreshRuns` wakes the
    runs panel above it, which would otherwise have stopped polling while idle.
    """
    s = (symbol or "").strip().upper()
    if _valid_symbol(s):
        uwl.add(db, user, s)
        _ensure_first_calc(db, user, s)
    resp = templates.TemplateResponse(
        request, "_watchlist.html", _watchlist_context(db, user, wl or "mine", sym)
    )
    resp.headers["HX-Trigger"] = "refreshRuns"
    return resp


@router.post("/liq-thresholds", response_class=HTMLResponse)
def liq_thresholds_save(
    request: Request,
    wl: str = Form(""),
    sym: str = Form(""),
    liquid_oi: str = Form(""),
    liquid_vol: str = Form(""),
    liquid_chain: str = Form(""),
    fair_oi: str = Form(""),
    fair_vol: str = Form(""),
    fair_chain: str = Form(""),
    band_pct: str = Form(""),
    monthlies: str = Form(""),
    user: User = Depends(require_user),
    db: Session = Depends(get_db),
):
    """v4.186: the member's option-liquidity lines (the Opt liq column) - saved to User.prefs,
    the panel re-rendered with the new verdicts; a bad value is reported, nothing written.
    v4.214: also the scope - the near-the-money band (% of the price) and the number of monthlies."""
    from ..services import opt_liquidity

    _t, err = opt_liquidity.write_thresholds(
        db, user, liquid_oi=liquid_oi, liquid_vol=liquid_vol, liquid_chain=liquid_chain,
        fair_oi=fair_oi, fair_vol=fair_vol, fair_chain=fair_chain, band_pct=band_pct, monthlies=monthlies)
    ctx = _watchlist_context(db, user, wl or None, sym)
    ctx["liq_error"] = err
    return templates.TemplateResponse(request, "_watchlist.html", ctx)


@router.get("/chart", response_class=HTMLResponse)
def matp_chart(
    request: Request,
    symbol: str,
    wl: str | None = None,      # kept for the pushed URL only; not used server-side
    user: User = Depends(require_user),
    db: Session = Depends(get_db),
):
    """Just the chart pane for ONE ticker. Swapped into #chartPane via HTMX when a
    watchlist row is clicked, so selecting a ticker recomputes only that ticker —
    not the whole watchlist's live trend/signal grid (the slow part)."""
    sym = (symbol or "").strip().upper()
    sel = db.query(MATPLevel).filter(MATPLevel.symbol == sym).first()
    # A ticker can be on the board WITHOUT an MATPLevel row — e.g. starred into
    # My Watchlist from the Sector or Company page before any MATP run has covered
    # it. Without this fallback the pane rendered its "No tickers yet — run a
    # watchlist to populate" empty state, which read as "your watchlist is broken".
    # Fall back to the same placeholder the grid uses: a price-only chart with no
    # MATP/MBP lines (identical to how the Company page charts an uncovered ticker).
    if sel is None and sym:
        sel = uwl.PlaceholderLevel(sym)
    return templates.TemplateResponse(
        request,
        "_chart_pane.html",
        {"user": user, "sel": sel, **_chart_context(db, sel)},
    )


def _open_run_items(db: Session):
    """Build the active-runs list (pending + running), newest first, each tagged
    with how long it's waited/run and whether it looks stale."""
    runs = (
        db.query(MATPRefreshRequest)
        .filter(MATPRefreshRequest.status.in_(_OPEN_STATES))
        .order_by(MATPRefreshRequest.created_at.desc())
        .all()
    )
    now = _dt.datetime.now(_dt.timezone.utc)

    def _mins(ts):
        if ts is None:
            return None
        if ts.tzinfo is None:
            ts = ts.replace(tzinfo=_dt.timezone.utc)
        return max(0, int((now - ts).total_seconds() // 60))

    items = []
    for r in runs:
        waited = _mins(r.created_at)
        ran = _mins(r.claimed_at)
        idle = _mins(r.progress_at or r.claimed_at)      # v4.291: since the agent's last status post
        # 'pending' too long, or 'running' with no word from the agent for a while = likely stuck
        stale = (
            (r.status == "pending" and waited is not None and waited >= 15)
            or (r.status == "running" and idle is not None and idle >= 8)
        )
        items.append({"r": r, "waited": waited, "ran": ran, "idle": idle, "stale": stale})
    return items


def _runs_context(db: Session, user: User, wl: str = "", sym: str = "", poll: int = 0) -> dict:
    """Template context for the runs panel, including an adaptive self-poll
    cadence so the page doesn't refresh forever:
      - a run actively *running* → poll 5s (watch the progress bar)
      - a fresh *pending* run     → poll 10s (waiting for the agent to claim it)
      - everything stale, or no runs → poll_in = 0 → STOP auto-refreshing
        (a stale run means the agent likely isn't polling — hammering won't help;
        the manual ↻ refresh / ↻ retry buttons resume it).

    The cadence is deliberately calm (no fast progress-bar churn): we poll just
    often enough to NOTICE completion, then reload the board ONCE. `poll`
    distinguishes a self-poll from the initial page load, so an empty result
    from a poll means "a run just finished → reload the watchlist", whereas an
    empty result on first load just means nothing is running yet."""
    items = _open_run_items(db)
    running_live = any(it["r"].status == "running" and not it["stale"] for it in items)
    pending_live = any(it["r"].status == "pending" and not it["stale"] for it in items)
    poll_in = 10 if running_live else (20 if pending_live else 0)
    completed = bool(poll) and not items  # a watched run just finished
    # v4.285: a stalled run says WHY when the agent's heartbeat knows (the model credit exhausted, the last
    # poll's error) - "the agent may not be polling" hid 20 hours of DeepSeek "Insufficient Balance"
    fault = None
    if any(it["stale"] for it in items):
        try:
            from .agent import agent_fault  # noqa: PLC0415

            fault = agent_fault(db)
        except Exception:  # noqa: BLE001 - the panel never fails over the heartbeat
            fault = None
    return {
        "user": user, "items": items, "poll_in": poll_in,
        "wl": wl or "", "sym": sym or "", "completed": completed,
        "reload_url": "/matp/watchlist?wl=" + (wl or "") + "&sym=" + (sym or ""),
        "agent_fault": fault,
    }


@router.get("/runs", response_class=HTMLResponse)
def matp_runs(
    request: Request,
    wl: str = "",
    sym: str = "",
    poll: int = 0,
    user: User = Depends(require_user),
    db: Session = Depends(get_db),
):
    """HTMX fragment: the active-runs panel. Self-polls calmly while a run is in
    flight, then reloads the board once when it finishes (see _runs_context)."""
    return templates.TemplateResponse(
        request, "_runs_panel.html", _runs_context(db, user, wl=wl, sym=sym, poll=poll)
    )


@router.post("/runs/{rid}/retry", response_class=HTMLResponse)
def retry_run(
    rid: int,
    request: Request,
    wl: str = Form(""),
    sym: str = Form(""),
    user: User = Depends(require_moderator),
    db: Session = Depends(get_db),
):
    """Re-queue a stuck request so the agent's next poll picks it up again.

    The agent is outbound-only — we can't push it a 'go now'. All we can do is
    reset the request to a fresh 'pending' (clear the claim + progress and reset
    the wait clock); the agent re-claims it on its next poll. If NOTHING is
    polling, this won't help — that's a cron/agent problem, surfaced on /agent.
    """
    r = db.get(MATPRefreshRequest, rid)
    if r is not None and r.status in _OPEN_STATES:
        from ..services.matp_queue import requeue  # noqa: PLC0415

        now = _dt.datetime.now(_dt.timezone.utc)
        requeue(r, now, "re-queued by " + (user.display_name or user.email or "a moderator"))
        r.requeues = 0          # v4.291: a retry by hand gives the run its automatic retries back
        db.commit()
    return templates.TemplateResponse(
        request, "_runs_panel.html", _runs_context(db, user, wl=wl, sym=sym, poll=1)
    )


@router.post("/{symbol}/delete")
def delete_ticker(
    symbol: str,
    user: User = Depends(require_moderator),
    db: Session = Depends(get_db),
):
    """Remove a ticker from the MATP watchlist (moderators+).

    Hard-deletes the MATPLevel row(s) for the symbol — that row IS the watchlist
    entry. MATPHistory is kept as a record. A Finviz-filter ticker can reappear on
    the next filter run (this is a manual removal, not a permanent block); a
    Selective/individual ticker stays gone until re-added. Returns JSON so the
    front-end can drop just that row without reloading the list.
    """
    sym = (symbol or "").strip().upper()
    rows = db.query(MATPLevel).filter(MATPLevel.symbol == sym).all()
    n = len(rows)
    for r in rows:
        db.delete(r)
    if n:
        db.commit()
    return {"ok": True, "symbol": sym, "deleted": n}


def _build_chart(points, width=600, height=170, pad=28):
    """points: list of (date_str, value) ascending by time. Returns an SVG-ready
    dict (polyline + area path + dots) or None if <2 points."""
    if len(points) < 2:
        return None
    vals = [v for _, v in points]
    vmin, vmax = min(vals), max(vals)
    span = (vmax - vmin) or 1.0
    n = len(points)
    iw, ih = width - 2 * pad, height - 2 * pad
    dots = []
    for i, (_, v) in enumerate(points):
        x = round(pad + iw * i / (n - 1), 1)
        y = round(pad + ih * (1 - (v - vmin) / span), 1)
        dots.append({"x": x, "y": y, "v": v})
    polyline = " ".join(f"{d['x']},{d['y']}" for d in dots)
    area = (
        f"M {dots[0]['x']},{height - pad} "
        + " ".join(f"L {d['x']},{d['y']}" for d in dots)
        + f" L {dots[-1]['x']},{height - pad} Z"
    )
    return {
        "width": width, "height": height, "pad": pad,
        "polyline": polyline, "area": area, "dots": dots,
        "vmin": vmin, "vmax": vmax,
        "first_date": points[0][0], "last_date": points[-1][0],
    }


def _ticker_targets(db: Session, sym: str, earn):
    """Analyst targets for `sym`, ordered **relevant-and-high first**: the
    included (post-earnings, MATP-counting) targets come first, then the dropped
    ones, and within each group by target price descending (highest first).
    `included` is computed against `earn` so it never goes stale."""
    rows = db.query(MATPTarget).filter(MATPTarget.symbol == sym).all()
    out = [
        {
            "brokerage": t.brokerage,
            "target_price": t.target_price,
            "target_date": t.target_date,
            "as_of": t.as_of,                       # when WE extracted/recorded it
            "included": bool(earn and t.target_date and t.target_date > earn),
        }
        for t in rows
    ]
    # relevant (included) first, then highest target first within each group
    out.sort(key=lambda t: (not t["included"], -(t["target_price"] or 0.0)))
    return out


@router.get("/{symbol}/targets", response_class=HTMLResponse)
def matp_targets_modal(
    symbol: str,
    request: Request,
    user: User = Depends(require_user),
    db: Session = Depends(get_db),
):
    """HTMX fragment: analyst targets for a ticker, rendered into the pop-out
    modal (so the board/detail screen stays clean)."""
    sym = symbol.strip().upper()
    level = db.query(MATPLevel).filter(MATPLevel.symbol == sym).first()
    earn = level.last_earnings_date if level else None
    return templates.TemplateResponse(
        request,
        "_targets_modal.html",
        {"user": user, "symbol": sym, "targets": _ticker_targets(db, sym, earn), "earnings": earn},
    )


@router.post("/{symbol}/share-discord", response_class=HTMLResponse)
def share_discord(
    symbol: str,
    user: User = Depends(require_moderator),
    db: Session = Depends(get_db),
):
    """Moderator 'Share to Discord' — post this ticker's pick (price, MATP, MBP,
    signal, next earnings) to the channel on demand. HTMX fragment result.
    Synchronous (user-initiated) and soft-fail."""
    if not discord.configured():
        return HTMLResponse('<span class="text-rose-300">No Discord webhook configured.</span>')
    from ..services.prices import fetch_daily_ohlc, fetch_next_earnings

    sym = symbol.strip().upper()
    lv = db.query(MATPLevel).filter(MATPLevel.symbol == sym).first()
    bars = fetch_daily_ohlc(sym)
    price = bars[-1]["close"] if bars else None
    ok = discord.post_embed(
        **discord.build_ticker_embed(
            symbol=sym,
            matp=lv.matp if lv else None, mbp=lv.mbp if lv else None,
            signal=lv.signal if lv else None, price=price,
            next_earnings=fetch_next_earnings(sym),
            last_earnings=lv.last_earnings_date if lv else None,
            note=f"Shared by {user.display_name or user.email}",
            title_prefix="📌 Pick", public_url=settings.public_url,
        )
    )
    return HTMLResponse(
        '<span class="text-emerald-300">Shared to Discord ✓</span>' if ok
        else '<span class="text-rose-300">Discord post failed — see server log.</span>'
    )


_ANALYSIS_CACHE: dict = {}   # symbol -> (expiry_epoch, result)
_ANALYSIS_TTL = 900.0        # 15 min — runtime trend/signal/patterns are cached


def _ticker_analysis(symbol: str) -> dict:
    """RUNTIME detection from the shared resources.patterns on live daily bars:
    trend (up/down/sideways), a bounce-style signal (HOT/WARM/WATCHING), pattern
    flags, and the current price. Cached per symbol (15 min) and soft-fail, so
    the watchlist can compute these without freezing the dashboard."""
    import time

    sym = symbol.strip().upper()
    hit = _ANALYSIS_CACHE.get(sym)
    if hit and hit[0] > time.time():
        return hit[1]

    out: dict = {"current": None, "patterns": [], "trend": None, "signal": None}
    try:
        from ..services import resources_bridge  # noqa: F401  (puts TradeHunter on sys.path)
        from ..services.prices import fetch_daily_ohlc

        raw = fetch_daily_ohlc(sym)
        if not raw:
            return out
        out["current"] = raw[-1]["close"]
        bars = [
            {"t": b["time"], "o": b["open"], "h": b["high"],
             "l": b["low"], "c": b["close"], "v": 0}
            for b in raw
        ]
        from resources import patterns

        # EMA-stack trend: strong_up (EMA20>EMA50>EMA200) / up (EMA20>EMA50) /
        # down (EMA20<EMA50<EMA200) / sideways. (trend() above is the intraday
        # slope rule — not used here.)
        d = (patterns.ema_stack_trend(bars) or {}).get("direction")
        is_up = d in ("up", "strong_up")
        consol = (patterns.consolidation(bars) or {}).get("is_consol")
        flag = (patterns.bull_flag(bars) or {}).get("detected")
        out["trend"] = d
        if is_up and flag:
            out["signal"] = "HOT"
        elif is_up and consol:
            out["signal"] = "WARM"
        elif is_up:
            out["signal"] = "WATCHING"
        pats = []
        _trend_label = {"strong_up": "strong uptrend", "up": "uptrend",
                        "down": "downtrend", "sideways": "sideways"}
        if d in _trend_label:
            pats.append({"name": "Trend", "value": _trend_label[d], "good": is_up})
        if consol:
            pats.append({"name": "Consolidation", "value": "tight range", "good": True})
        if flag:
            pats.append({"name": "Bull flag", "value": "", "good": True})
        out["patterns"] = pats
        _ANALYSIS_CACHE[sym] = (time.time() + _ANALYSIS_TTL, out)
    except Exception:
        pass
    return out


def _watchlist_signals(symbols) -> dict:
    """Runtime {symbol: {trend, signal}} for a list of tickers, computed in a
    bounded thread pool (cached). Bounded concurrency + the 15-min cache keep
    this from hammering Yahoo or blocking. Soft-fail per symbol."""
    from concurrent.futures import ThreadPoolExecutor

    syms = list(dict.fromkeys(s for s in symbols if s))  # unique, ordered
    out: dict = {}
    if not syms:
        return out

    def work(s):
        a = _ticker_analysis(s)
        return s, {"trend": a.get("trend"), "signal": a.get("signal"), "current": a.get("current")}

    try:
        with ThreadPoolExecutor(max_workers=8) as ex:
            for s, r in ex.map(work, syms):
                out[s] = r
    except Exception:
        out = {s: {"trend": None, "signal": None, "current": None} for s in syms}
    return out


def _watchlist_signals_fast(levels) -> dict:
    """FAST {symbol: {trend, signal, current}} for the watchlist grid.

    The slow path (_watchlist_signals) fetches 2 YEARS of daily bars from Yahoo per
    ticker and re-runs trend/pattern detection — dozens of heavy calls on the "All"
    board, and the in-memory cache cold-starts on every restart. That's what makes
    the watchlist crawl.

    This path takes trend + signal from the STORED MATPLevel values (the Nous agent
    already computes them on its runs) and fetches ONLY the current price — via the
    lightweight 1-day quote (fetch_quote, 60s cache), not a 2y history + recompute.
    The qualified/disqualified split (price > MBP, downtrend) stays accurate because
    it needs exactly those two things: a live price and the trend. Each ticker goes
    from "download 2y + run 3 detectors" to "one tiny quote call". Soft-fail per sym.
    """
    from concurrent.futures import ThreadPoolExecutor
    from ..services.prices import fetch_quote

    by_sym: dict = {}
    for lv in levels:
        if lv.symbol and lv.symbol not in by_sym:
            by_sym[lv.symbol] = lv
    if not by_sym:
        return {}

    def work(sym_lv):
        sym, lv = sym_lv
        cur = None
        try:
            q = fetch_quote(sym)
            if q:
                cur = q.get("price")
        except Exception:
            pass
        return sym, {"trend": lv.trend, "signal": lv.signal, "current": cur}

    out: dict = {}
    try:
        with ThreadPoolExecutor(max_workers=12) as ex:
            for sym, r in ex.map(work, list(by_sym.items())):
                out[sym] = r
    except Exception:
        out = {sym: {"trend": lv.trend, "signal": lv.signal, "current": None}
               for sym, lv in by_sym.items()}
    return out


def _build_band(low, high, mbp, matp, analysts=None, current=None):
    """Levels band. The DISPLAY range extends past the analyst low->high to
    include the current price (and MBP/MATP, and any analyst outlier) so an
    out-of-range value shows proportionately instead of clamped at the edge.
    Each analyst target becomes a vertical line (``band["lines"]``) positioned
    as a %-offset within the display range — clustered lines read as
    concentration, no heatmap needed. None unless we have a low->high range.

    ``analysts`` = list of ``{"brokerage": str, "price": float}`` (the included,
    post-earnings targets)."""
    if low is None or high is None or high <= low:
        return None

    analysts = [a for a in (analysts or []) if a.get("price") is not None]
    apx = [a["price"] for a in analysts]

    # display range = analyst range, extended to include current/mbp/matp + any
    # analyst outlier, + pad
    los = [low] + [v for v in (current, mbp) if v is not None] + ([min(apx)] if apx else [])
    his = [high] + [v for v in (current, matp) if v is not None] + ([max(apx)] if apx else [])
    dlo, dhi = min(los), max(his)
    pad = (dhi - dlo) * 0.04 or 1.0
    dlo -= pad
    dhi += pad
    dspan = dhi - dlo

    def pct(v):
        if v is None:
            return None
        return round(max(0.0, min(100.0, (v - dlo) / dspan * 100.0)), 2)

    band = {
        "low": low, "high": high, "mbp": mbp, "matp": matp, "current": current,
        "mbp_pct": pct(mbp), "matp_pct": pct(matp), "current_pct": pct(current),
        "low_pct": pct(low), "high_pct": pct(high),
    }

    # one vertical line per analyst target — density shows concentration.
    lines = [
        {"price": a["price"], "pct": pct(a["price"]),
         "brokerage": a.get("brokerage") or "Analyst"}
        for a in analysts
    ]
    lines.sort(key=lambda x: x["price"])
    band["lines"] = lines
    band["n"] = len(lines)
    return band


@router.get("/{symbol}/prices")
def matp_prices(symbol: str, tf: str = "D", user: User = Depends(require_user)):
    """Daily OHLC for the price chart (lightweight-charts shape), fetched LIVE
    from Yahoo (cached ~10 min), plus the next earnings date and a header quote.
    Returns an empty list / null on any failure so the chart degrades gracefully.

    ``tf=W`` (the chart's D / W switch) returns WEEKLY candles over ~10 years
    instead, and the swing structure is then read from those weekly candles so the
    chip and its markers still agree with what is on screen.

    The three fetches are INDEPENDENT, so they run concurrently. Serially they
    were ~1.1s + ~1.1s + ~0.8s of pure Yahoo round-trip — measured 3-5s for a
    cold chart, which is what made opening a ticker feel slow. In parallel the
    endpoint costs about as much as its slowest single call. (Warm cache is
    ~10ms either way; this is entirely about the first view of a symbol.)

    Threads, not async: the underlying calls are blocking httpx and each one
    soft-fails on its own, so a thread pool keeps the failure isolation the
    sequential version had.
    """
    from concurrent.futures import ThreadPoolExecutor

    from ..services.prices import (fetch_daily_ohlc, fetch_next_earnings, fetch_quote,
                                   fetch_weekly_ohlc)

    sym = symbol.strip().upper()
    weekly = (tf or "").strip().upper() == "W"

    def _safe(fn, default):
        try:
            return fn(sym)
        except Exception:  # noqa: BLE001  — one dead call must not empty the chart
            return default

    with ThreadPoolExecutor(max_workers=3) as ex:
        bars = ex.submit(_safe, fetch_weekly_ohlc if weekly else fetch_daily_ohlc, [])
        earn = ex.submit(_safe, fetch_next_earnings, None)
        quote = ex.submit(_safe, fetch_quote, None)
        rows = bars.result()
        # Swing structure (HH/HL vs LH/LL) rides along on the bars we ALREADY
        # have — classify() is pure arithmetic over that list, so the chart's
        # monitor costs no extra network call and can never disagree with the
        # candles it is drawn on. See services/structure.py for the rule.
        try:
            from ..services.structure import classify

            struct = classify(rows)
        except Exception:  # noqa: BLE001  — a monitor must not break the chart
            struct = None
        # W: the drawing tools still work in DAILY units (every stored point is a daily
        # date + an offset in daily bars, and the trade tool sizes its stop from the
        # DAILY ATR), so the chart needs the daily calendar the weekly candles were
        # built from, and enough recent daily bars to compute that ATR. Same cached
        # fetch the weekly bars came from - no extra Yahoo call.
        daily = None
        if weekly:
            try:
                drows = fetch_daily_ohlc(sym, rng="10y")
                daily = {"times": [r["time"] for r in drows], "tail": drows[-260:]}
            except Exception:  # noqa: BLE001  — without it W falls back to view-only
                daily = None
        return {
            "symbol": sym,
            "tf": "W" if weekly else "D",
            "daily": daily,
            "bars": rows,
            "next_earnings": earn.result(),
            "earnings": _past_earnings(sym, rows),   # v4.286: the past dates for the chart's E marks
            "quote": quote.result(),   # {name, price, change, change_pct} for the header
            "structure": struct,
        }


def _past_earnings(sym: str, rows: list) -> list:
    """v4.286 (user: "show the earnings in the chart, just same symbol used in tradingview"): the stored
    earnings dates (the screener collector's calendar, ``scr_store.earnings_dates``) from the first bar to
    today, ``[{on, when}]`` oldest first; [] when the screener DB is not on this PC. Never raises."""
    if not rows:
        return []
    try:
        from .. import screener_db  # noqa: PLC0415
        from ..services import scr_store  # noqa: PLC0415

        start = str(rows[0].get("time") or "")[:10] or None
        with screener_db.session() as sdb:
            return [{"on": e["on"], "when": e.get("when")} for e in scr_store.earnings_dates(sdb, sym, start, None)]
    except Exception:  # noqa: BLE001 - a chart decoration, never a reason to fail the feed
        return []


@router.get("/{symbol}", response_class=HTMLResponse)
def matp_detail(
    symbol: str,
    request: Request,
    user: User = Depends(require_user),
    db: Session = Depends(get_db),
):
    sym = symbol.strip().upper()
    level = db.query(MATPLevel).filter(MATPLevel.symbol == sym).first()
    history = (
        db.query(MATPHistory)
        .filter(MATPHistory.symbol == sym)
        .order_by(MATPHistory.as_of.asc())
        .all()
    )
    points = [(h.as_of.strftime("%Y-%m-%d") if h.as_of else "", h.matp) for h in history]
    chart = _build_chart(points)

    # evidence: the individual analyst targets, newest issue date first.
    earn = level.last_earnings_date if level else None
    targets = _ticker_targets(db, sym, earn)

    # levels band: MBP/MATP against the analyst low->high range (latest snapshot),
    # plus a consensus histogram from the post-earnings target prices.
    latest = history[-1] if history else None
    band = None
    if level and latest:
        incl_analysts = [
            {"brokerage": t["brokerage"], "price": t["target_price"]}
            for t in targets if t["included"]
        ]
        band = _build_band(
            latest.target_low, latest.target_high, level.mbp, level.matp,
            analysts=incl_analysts,
        )
    # archived runs that included this ticker (raw extraction, newest first)
    from ..services.matp_archive import runs_for_symbol

    archive_runs = []
    for r in runs_for_symbol(sym):
        it = r["item"]
        earn_r = it.get("last_earnings_date")
        rows_r = sorted(
            it.get("targets", []),
            key=lambda t: (t.get("target_date") or ""),
            reverse=True,
        )
        archive_runs.append(
            {
                "file": r["file"],
                "saved_at": r["saved_at"],
                "source": r["source"],
                "filter_desc": r["filter_desc"],
                "matp": it.get("matp"),
                "mbp": it.get("mbp"),
                "n_targets": it.get("n_targets"),
                "last_earnings_date": earn_r,
                "targets": [
                    {
                        "brokerage": t.get("brokerage"),
                        "target_price": t.get("target_price"),
                        "target_date": t.get("target_date"),
                        "included": bool(
                            earn_r and t.get("target_date") and t["target_date"] > earn_r
                        ),
                    }
                    for t in rows_r
                ],
            }
        )

    # latest ad-hoc refresh request for this ticker (status banner)
    last_req = (
        db.query(MATPRefreshRequest)
        .filter(MATPRefreshRequest.scope == "ticker", MATPRefreshRequest.symbol == sym)
        .order_by(MATPRefreshRequest.created_at.desc())
        .first()
    )
    return templates.TemplateResponse(
        request,
        "matp_detail.html",
        {
            "user": user, "symbol": sym, "level": level,
            "history": list(reversed(history)),  # newest-first table
            "chart": chart,
            "band": band,
            "targets": targets,
            "earnings": earn,
            "last_req": last_req,
            "req_open": bool(last_req and last_req.status in _OPEN_STATES),
            "archive_runs": archive_runs,
            "discord_configured": discord.configured(),
        },
    )


# ---------------------------------------------------------------------------
# Ad-hoc refresh queue (moderators/admins) — enqueue only; the Nous Hermes
# agent polls /api/refresh-queue, does the work, and marks rows done.
# ---------------------------------------------------------------------------
def _enqueue(db: Session, scope: str, *, symbol=None, filter_id=None, user: User):
    """Create a pending request unless an identical one is already open."""
    q = db.query(MATPRefreshRequest).filter(
        MATPRefreshRequest.scope == scope,
        MATPRefreshRequest.status.in_(_OPEN_STATES),
    )
    q = q.filter(MATPRefreshRequest.symbol == symbol) if scope == "ticker" \
        else q.filter(MATPRefreshRequest.filter_id == filter_id)
    if q.first() is not None:
        return False  # already queued/running — don't duplicate
    db.add(
        MATPRefreshRequest(
            scope=scope, symbol=symbol, filter_id=filter_id,
            requested_by=user.id, status="pending",
        )
    )
    db.commit()
    return True


@router.post("/{symbol}/refresh")
def request_ticker_refresh(
    symbol: str,
    request: Request,
    user: User = Depends(require_moderator),
    db: Session = Depends(get_db),
):
    sym = symbol.strip().upper()
    _enqueue(db, "ticker", symbol=sym, user=user)
    return RedirectResponse(url=f"/matp/{sym}", status_code=303)


@router.post("/run-ticker")
def run_ticker(
    request: Request,
    symbol: str = Form(...),
    user: User = Depends(require_user),
    db: Session = Depends(get_db),
):
    """Ad-hoc single US ticker run — available to any approved member. Enqueues a
    ticker-scope request (no prune); the agent fetches just that ticker."""
    sym = (symbol or "").strip().upper()
    valid = 1 <= len(sym) <= 6 and all(c.isalpha() or c in ".-" for c in sym)
    if valid:
        _enqueue(db, "ticker", symbol=sym, user=user)
        return RedirectResponse(url=f"/matp?symbol={sym}", status_code=303)
    return RedirectResponse(url="/matp", status_code=303)


# ---------------------------------------------------------------------------
# "Run MATP" from any chart (user, 2026-09-11: "in the chart, i want a button run
# to calculate MATP and MBP"). JSON twins of /run-ticker for the chart toolbar's
# button. The button cannot compute anything — this process runs no LLM and
# fetches no analyst targets — so it enqueues the same ticker request the agent
# already works, and then WATCHES it. Open to any approved member, like /run-ticker.
# ---------------------------------------------------------------------------
def _valid_ticker(sym: str) -> bool:
    """The same shape check /run-ticker applies."""
    return 1 <= len(sym) <= 6 and all(c.isalpha() or c in ".-" for c in sym)


def _run_state(db: Session, sym: str) -> dict:
    """What the chart's Run-MATP button should show for `sym` right now.

    The ticker request that matters — an OPEN one if there is any, otherwise the most
    recent — with its age, flagged ``stale`` by the SAME rule the Watchlist runs panel
    uses (_open_run_items): pending for 15+ min, or running 8+ min without progress,
    means the agent is probably not polling — so the button stops watching instead
    of polling forever. Plus the MATP/MBP currently on record, so the button can
    redraw the chart's lines the moment a finished run lands, without a reload.
    """
    # Open request first, exactly what _enqueue looks for before refusing a
    # duplicate, so the button always describes the request a click would join.
    # "Newest" is by id, never created_at: a re-queue rewrites created_at, and
    # ordering on it let a stuck request hide behind an older finished run — the
    # button then said "done" while _enqueue (correctly) held the open one.
    base = db.query(MATPRefreshRequest).filter(
        MATPRefreshRequest.scope == "ticker", MATPRefreshRequest.symbol == sym)
    r = (
        base.filter(MATPRefreshRequest.status.in_(_OPEN_STATES))
        .order_by(MATPRefreshRequest.id.desc()).first()
        or base.order_by(MATPRefreshRequest.id.desc()).first()
    )
    lv = db.query(MATPLevel).filter(MATPLevel.symbol == sym).first()
    now = _dt.datetime.now(_dt.timezone.utc)

    def _utc(ts):
        if ts is None:
            return None
        return ts.replace(tzinfo=_dt.timezone.utc) if ts.tzinfo is None else ts

    def _mins(ts):
        ts = _utc(ts)
        return None if ts is None else max(0, int((now - ts).total_seconds() // 60))

    def _iso(ts):
        ts = _utc(ts)
        return None if ts is None else ts.isoformat()

    status_ = r.status if r is not None else "none"
    waited = _mins(r.created_at) if r is not None else None
    ran = _mins(r.claimed_at) if r is not None else None
    idle = _mins(r.progress_at or r.claimed_at) if r is not None else None   # v4.291
    stale = r is not None and (
        (status_ == "pending" and waited is not None and waited >= 15)
        or (status_ == "running" and idle is not None and idle >= 8)
    )
    return {
        "symbol": sym, "status": status_,
        "request_id": r.id if r is not None else None,
        "progress_done": r.progress_done if r is not None else None,
        "progress_total": r.progress_total if r is not None else None,
        "note": (r.note or None) if r is not None else None,
        "waited_min": waited, "ran_min": ran, "stale": bool(stale),
        "completed_at": _iso(r.completed_at) if r is not None else None,
        "matp": lv.matp if lv is not None else None,
        "mbp": lv.mbp if lv is not None else None,
        "as_of": _iso(lv.as_of) if lv is not None else None,
    }


@router.post("/{symbol}/run")
def run_matp_from_chart(
    symbol: str,
    user: User = Depends(require_user),
    db: Session = Depends(get_db),
):
    """Queue a MATP/MBP calculation for one ticker and report its state as JSON.

    ``queued`` is False when an identical request is already open — _enqueue never
    duplicates — and the state then describes THAT request, so a second click (or a
    second member) watches the run in flight instead of starting another."""
    sym = (symbol or "").strip().upper()
    if not _valid_ticker(sym):
        return {"ok": False, "error": "Not a US ticker symbol."}
    queued = _enqueue(db, "ticker", symbol=sym, user=user)
    return {"ok": True, "queued": queued, **_run_state(db, sym)}


@router.get("/{symbol}/run-status")
def matp_run_status(
    symbol: str,
    user: User = Depends(require_user),
    db: Session = Depends(get_db),
):
    """The Run-MATP button's poll: the latest ticker request plus MATP/MBP on record."""
    sym = (symbol or "").strip().upper()
    if not _valid_ticker(sym):
        return {"ok": False, "error": "Not a US ticker symbol."}
    return {"ok": True, **_run_state(db, sym)}


@router.post("/filter/{filter_id}/refresh")
def request_filter_refresh(
    filter_id: int,
    request: Request,
    user: User = Depends(require_moderator),
    db: Session = Depends(get_db),
):
    _enqueue(db, "filter", filter_id=filter_id, user=user)
    return RedirectResponse(url="/matp", status_code=303)


@router.post("/run-filter")
def run_filter_from_select(
    request: Request,
    filter_id: int = Form(...),
    next: str = Form("/matp"),
    user: User = Depends(require_moderator),
    db: Session = Depends(get_db),
):
    """Filter-selector form (MATP board + admin console). Only active filters
    are runnable. Redirects back to the page that submitted (`next`, internal
    paths only)."""
    f = db.get(FinvizFilter, filter_id)
    if f is not None and f.is_active:
        _enqueue(db, "filter", filter_id=filter_id, user=user)
    dest = next if next.startswith("/") else "/matp"
    return RedirectResponse(url=dest, status_code=303)
