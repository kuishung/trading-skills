"""Finviz filter manager.

Moderators+ curate a list of saved Finviz screener filters: a URL + a
description + an active/inactive flag. This page ONLY manages the list --
it does not run any scan. The active filters are consumed by the scanning
step elsewhere/later. Members can view the list (read-only).
"""
from __future__ import annotations

from pathlib import Path
from urllib.parse import parse_qs, urlparse

from fastapi import APIRouter, Depends, Form, Request
from fastapi.responses import HTMLResponse, RedirectResponse
from fastapi.templating import Jinja2Templates
from sqlalchemy.orm import Session

from ..db import get_db
from ..models import (
    RUN_INTERVALS,
    FinvizFilter,
    MATPLevel,
    User,
    get_selective_schedule,
)
from ..security import require_moderator, require_user


def _selective_tickers(db: Session) -> list[str]:
    """Ad-hoc 'individual' watchlist tickers — active MATPLevels with NO source
    filter (filter_id is None), i.e. the names a user keyed in by hand. These ride
    along in the routine MATP refresh (exposed via /api/filters)."""
    rows = (
        db.query(MATPLevel)
        .filter(MATPLevel.filter_id.is_(None),
                (MATPLevel.status == "active") | (MATPLevel.status.is_(None)))
        .order_by(MATPLevel.symbol)
        .all()
    )
    return [r.symbol for r in rows]

router = APIRouter(prefix="/finviz", tags=["finviz"])
templates = Jinja2Templates(
    directory=str(Path(__file__).resolve().parent.parent / "templates")
)


# --- Finviz screener URL -> readable filter criteria ------------------------
# Decode the `f=` query parameter (comma-separated filter tokens like
# `cap_largeover`, `sh_avgvol_o500`, `ta_sma200_pa`) into human-readable chips
# so the list shows what a filter actually screens for, not a meaningless URL.
_FINVIZ_CATS = {
    "exch": "Exchange", "idx": "Index", "sec": "Sector", "ind": "Industry",
    "geo": "Country", "cap": "Market Cap",
    "sh_price": "Price", "sh_avgvol": "Avg Volume", "sh_relvol": "Rel Volume",
    "sh_curvol": "Volume", "sh_float": "Float", "sh_short": "Short Float",
    "sh_outstanding": "Shares Out",
    "fa_div": "Dividend", "fa_pe": "P/E", "fa_fpe": "Fwd P/E", "fa_peg": "PEG",
    "fa_ps": "P/S", "fa_pb": "P/B", "fa_roe": "ROE", "fa_roa": "ROA",
    "fa_debteq": "Debt/Eq", "fa_curratio": "Current Ratio",
    "fa_grossmargin": "Gross Margin", "fa_opermargin": "Oper Margin",
    "fa_netmargin": "Net Margin", "fa_epsyoy": "EPS grth (yr)",
    "fa_eps5years": "EPS grth (5y)", "fa_sales5years": "Sales grth (5y)",
    "ta_sma20": "SMA20", "ta_sma50": "SMA50", "ta_sma200": "SMA200",
    "ta_perf2": "Performance", "ta_perf": "Performance",
    "ta_volatility": "Volatility", "ta_rsi": "RSI", "ta_gap": "Gap",
    "ta_change": "Change", "ta_highlow52w": "52W Range",
    "an_recom": "Analyst Recom", "targetprice": "Target Price",
    "earningsdate": "Earnings", "ipodate": "IPO Date", "news": "News",
}
_FINVIZ_PREFIXES = sorted(_FINVIZ_CATS, key=len, reverse=True)  # longest match first


def _decode_finviz_value(v: str) -> str:
    if not v:
        return ""
    if v[0] == "o" and v[1:].replace(".", "", 1).isdigit():
        return f"> {v[1:]}"
    if v[0] == "u" and v[1:].replace(".", "", 1).isdigit():
        return f"< {v[1:]}"
    if "to" in v:
        a, _, b = v.partition("to")
        return f"{a}-{b}"
    return v.replace("_", " ")


def parse_finviz_criteria(url: str) -> list[str]:
    """Return readable criteria chips from a Finviz screener URL (empty if none)."""
    try:
        f = parse_qs(urlparse(url).query).get("f", [])
    except Exception:
        return []
    if not f:
        return []
    chips = []
    for tok in (t for t in f[0].split(",") if t):
        label = tok
        for p in _FINVIZ_PREFIXES:
            if tok.startswith(p):
                val = _decode_finviz_value(tok[len(p):].lstrip("_"))
                label = f"{_FINVIZ_CATS[p]}: {val}" if val else _FINVIZ_CATS[p]
                break
        chips.append(label)
    return chips


@router.get("", response_class=HTMLResponse)
def finviz_home(
    request: Request,
    user: User = Depends(require_user),
    db: Session = Depends(get_db),
):
    filters = (
        db.query(FinvizFilter)
        .order_by(FinvizFilter.is_active.desc(), FinvizFilter.created_at.desc())
        .all()
    )
    for f in filters:  # attach decoded criteria chips for the template
        f.criteria = parse_finviz_criteria(f.url)
    from ..models import EdgarIngestHealth, IngestHealth
    from ..services.ingest_health import parquet_health, report_to_display

    # Prefer the report PUSHED by the Hermes reporter cron; fall back to a live
    # local read (works when the dashboard is co-located with the bars store).
    row = db.query(IngestHealth).order_by(IngestHealth.received_at.desc()).first()
    ingest = report_to_display(row.report, row.received_at) if (row and row.report) else parquet_health()

    # EDGAR earnings-filing corpus health — pushed by the AI-Hermes reporter
    # (the web app can't read that box). None until the first report lands.
    from ..services.edgar_health import report_to_display as edgar_to_display

    erow = (
        db.query(EdgarIngestHealth)
        .order_by(EdgarIngestHealth.received_at.desc())
        .first()
    )
    edgar = edgar_to_display(erow.report, erow.received_at) if (erow and erow.report) else None

    # Nightly pipeline (ingest -> deep-check -> profiles) — folded into this page.
    from ..services import pipeline_runs
    pruns = pipeline_runs.list_runs()

    return templates.TemplateResponse(
        request,
        "finviz.html",
        {
            "user": user,
            "filters": filters,
            "selective": _selective_tickers(db),     # ad-hoc manual watchlist tickers
            "selective_sched": get_selective_schedule(db),  # their own refresh cadence
            "can_edit": user.can_moderate,
            "intervals": list(RUN_INTERVALS.keys()),
            "ingest": ingest,
            "edgar": edgar,
            "pipeline": pruns,
            "pipeline_configured": pruns is not None,
            # swing first => default selection (this is the trend & swing site)
            "pipeline_kinds": ("swing", "intraday", "both"),
        },
    )


@router.get("/option-history", response_class=HTMLResponse)
def option_history_panel(request: Request, user: User = Depends(require_user)):
    """The Option History tab (v4.139): how Massive's options day files are downloaded,
    filed and converted to Parquet on Hermes (``services/option_history_view``). An HTML
    fragment; the page fetches it when the tab opens and every 30 s while it is open."""
    from ..services import option_history_view

    try:
        oh = option_history_view.view()
    except Exception as exc:  # noqa: BLE001 - shown in the tab, never a 500 page
        return HTMLResponse('<div class="rounded-lg border border-rose-500/40 bg-rose-500/5 px-4 py-3 text-xs '
                            'text-rose-200">The option history status could not be read (%s).</div>'
                            % type(exc).__name__)
    return templates.TemplateResponse(request, "_option_history.html", {"user": user, "oh": oh})


@router.get("/option-calc", response_class=HTMLResponse)
def option_calc_panel(request: Request, user: User = Depends(require_user), db: Session = Depends(get_db)):
    """The Option Calculator tab (v4.151): the Hermes lane that recomputes every member's saved
    option-calculator setups after each Massive pass (``services/calc_health``). An HTML
    fragment; the page fetches it when the tab opens and every 30 s while it is open."""
    from ..services import calc_health

    try:
        oc = calc_health.view(db=db)
    except Exception as exc:  # noqa: BLE001 - shown in the tab, never a 500 page
        return HTMLResponse('<div class="rounded-lg border border-rose-500/40 bg-rose-500/5 px-4 py-3 text-xs '
                            'text-rose-200">The option calculator status could not be read (%s).</div>'
                            % type(exc).__name__)
    return templates.TemplateResponse(request, "_option_calc_health.html", {"user": user, "oc": oc})


@router.get("/cm-history", response_class=HTMLResponse)
def cm_history_panel(request: Request, user: User = Depends(require_user), db: Session = Depends(get_db)):
    """The Interpolated history tab (v4.281): the Hermes lane that keeps the Interpolated surface's
    day-by-day history per ticker (``services/cm_history_health``). An HTML fragment; the page
    fetches it when the tab opens and every 30 s while it is open."""
    from ..services import cm_history_health

    try:
        ch = cm_history_health.view(db=db)
    except Exception as exc:  # noqa: BLE001 - shown in the tab, never a 500 page
        return HTMLResponse('<div class="rounded-lg border border-rose-500/40 bg-rose-500/5 px-4 py-3 text-xs '
                            'text-rose-200">The interpolated history status could not be read (%s).</div>'
                            % type(exc).__name__)
    return templates.TemplateResponse(request, "_cm_history_health.html", {"user": user, "ch": ch})


@router.get("/logos", response_class=HTMLResponse)
def logos_panel(request: Request, user: User = Depends(require_user)):
    """v4.222 - the Ticker Logos tab: how many logos the server has downloaded, how many tickers have none anywhere,
    what is still queued and what the background worker did last (``services/logos.status``). An HTML fragment;
    the page fetches it when the tab opens and every 15 s while it is open."""
    from ..services import logos

    try:
        st = logos.status()
    except Exception as exc:  # noqa: BLE001
        return HTMLResponse('<div class="rounded-lg border border-rose-500/40 bg-rose-500/5 px-4 py-3 text-xs '
                            'text-rose-200">The logo status could not be read (%s).</div>' % type(exc).__name__)
    return templates.TemplateResponse(request, "_logos_health.html", {"user": user, "lg": st,
                                                                       "sample": logos.queued()[:12]})


@router.get("/macro", response_class=HTMLResponse)
def macro_panel(request: Request, user: User = Depends(require_user), db: Session = Depends(get_db)):
    """v4.243 - the Macro Series tab: the daily refresh of the Macro topics' FRED / Yahoo series
    (``services/macro_refresh``) and each stored series' newest observation. An HTML fragment;
    the page fetches it when the tab opens and every 30 s while it is open."""
    from ..models import MacroIndicator, MacroReading
    from ..services import macro_refresh, macro_topics
    from sqlalchemy import func

    try:
        from ..services import indicators as _indicators
        _indicators.ensure_seeded(db)          # the table lists every series, fetched or not
        st = macro_refresh.status()
        last = dict(db.query(MacroReading.indicator_key, func.max(MacroReading.as_of))
                    .group_by(MacroReading.indicator_key).all())
        counts = dict(db.query(MacroReading.indicator_key, func.count(MacroReading.id))
                      .group_by(MacroReading.indicator_key).all())
        topic_keys = set(macro_topics.all_series_keys())
        results = {r["key"]: r for r in st.get("results") or []}
        rows = []
        for ind in db.query(MacroIndicator).filter(MacroIndicator.active.is_(True)).order_by(MacroIndicator.sort):
            rows.append({"key": ind.key, "label": ind.label, "source": f"{ind.source} {ind.source_ref}",
                         "topic": ind.key in topic_keys, "last": last.get(ind.key), "n": counts.get(ind.key, 0),
                         "result": results.get(ind.key)})
    except Exception as exc:  # noqa: BLE001
        return HTMLResponse('<div class="rounded-lg border border-rose-500/40 bg-rose-500/5 px-4 py-3 text-xs '
                            'text-rose-200">The macro series status could not be read (%s).</div>'
                            % type(exc).__name__)
    return templates.TemplateResponse(request, "_macro_health.html", {"user": user, "ms": st, "rows": rows})


@router.post("/macro/refresh")
def macro_refresh_now(mod: User = Depends(require_moderator)):
    """v4.243 - "Refresh now": fetch every macro series from FRED / Yahoo at once (moderators)."""
    from ..services import macro_refresh

    return macro_refresh.run_once()


@router.post("/logos/warm")
def logos_warm(mod: User = Depends(require_moderator)):
    """v4.222 - "Download missing now": queue every ticker without a fresh logo at once (moderators)."""
    from ..services import logos

    return {"ok": True, "queued": logos.warm(), "running": bool(logos.status().get("started"))}


@router.get("/queue", response_class=HTMLResponse)
def matp_queue_panel(
    request: Request,
    user: User = Depends(require_user),
    db: Session = Depends(get_db),
):
    """Fragment: the deduplicated MATP work queue (the "All Tickers" tab).

    Lazy-loaded because building it resolves every active filter's Finviz URL to
    its ticker membership. That walk is disk-cached for an hour by
    resources.finviz_screener, and cached again in-process for 15 min, so only a
    cold first load is slow."""
    from ..services.matp_queue import build_queue

    return templates.TemplateResponse(
        request, "_matp_queue.html", {"user": user, "q": build_queue(db)}
    )


@router.post("/queue/refresh")
def matp_queue_refresh(mod: User = Depends(require_moderator), db: Session = Depends(get_db)):
    """Re-read each screener's ticker MEMBERSHIP from Finviz (bypasses the 15-min
    in-process and 1-hour disk caches). Computes nothing — no MATP is calculated
    and no agent work is queued; see /queue/recalc for that."""
    from ..services.matp_queue import build_queue

    build_queue(db, force_refresh=True)
    # back to the tab the user was on (the tab script reads location.hash)
    return RedirectResponse(url="/finviz#queue", status_code=303)


@router.get("/queue/progress", response_class=HTMLResponse)
def matp_queue_progress(
    request: Request,
    user: User = Depends(require_user),
    db: Session = Depends(get_db),
):
    """Self-polling progress bar for the MATP catch-up. Cheap: reuses the
    build_queue caches, so this can poll every 15s without re-scraping Finviz."""
    from ..services.matp_queue import progress

    return templates.TemplateResponse(
        request, "_matp_progress.html", {"user": user, "p": progress(db)}
    )


@router.post("/queue/recalc")
def matp_queue_recalc_one(
    symbol: str = Form(...),
    mod: User = Depends(require_moderator),
    db: Session = Depends(get_db),
):
    """Queue a MATP/MBP recalculation for ONE ticker.

    Reuses the existing refresh-request queue that the Nous agent drains on its
    ~10-minute poll — this endpoint does no computation itself (TradeHunter runs
    no LLM and does no scraping). `_enqueue` refuses to create a duplicate while
    one is already open, so double-clicking is harmless."""
    from .matp import _enqueue

    sym = (symbol or "").strip().upper()
    if not sym:
        return {"ok": False, "error": "no symbol"}
    queued = _enqueue(db, "ticker", symbol=sym, user=mod)
    return {"ok": True, "symbol": sym, "queued": queued,
            "note": "queued" if queued else "already queued"}


@router.post("/queue/recalc-all")
def matp_queue_recalc_all(
    mod: User = Depends(require_moderator), db: Session = Depends(get_db)
):
    """Recalculate EVERY ticker in the list, each exactly once.

    Two mechanisms, because one alone doesn't cover everything:

    1. **Scheduled containers** — clear `next_run_at` on every active filter with
       a schedule (and on the selective set), marking them due through the same
       path the schedule uses. The agent then pulls /api/matp-queue and works the
       deduplicated union in one pass. This is how the bulk gets done, and it is
       why we do NOT simply enqueue one request per ticker: that would be ~81 rows
       and would bypass the deduplication this tab exists to provide.

    2. **Tickers no scheduled run would reach** — a ticker whose only containers
       are filters set to `run_interval="off"` is invisible to step 1, so "all"
       would quietly not mean all. Those get an individual ticker request. They're
       disjoint from the step-1 set by construction, so nothing is computed twice.

    Filters set to `off` keep their schedule — "recalculate now" must not silently
    switch a filter back on.
    """
    from ..models import get_selective_schedule
    from ..services.matp_queue import build_queue

    from .matp import _enqueue

    n_filters = 0
    for f in db.query(FinvizFilter).filter(FinvizFilter.is_active.is_(True)).all():
        if f.run_interval != "off":
            f.next_run_at = None      # due now
            n_filters += 1
    sched = get_selective_schedule(db)
    if sched.run_interval != "off":
        sched.next_run_at = None
    db.commit()

    # Whatever the (now-due) scheduled run will NOT reach, request individually.
    everything = {t["symbol"] for t in build_queue(db, due_only=False)["tickers"]}
    covered = {t["symbol"] for t in build_queue(db, due_only=True)["tickers"]}
    missed = sorted(everything - covered)
    n_tickers = sum(1 for s in missed if _enqueue(db, "ticker", symbol=s, user=mod))

    return {
        "ok": True,
        "filters_due": n_filters,
        "tickers_queued": n_tickers,
        "total": len(everything),
        "note": (
            f"{len(everything)} tickers queued — {n_filters} filter(s) marked due"
            + (f", {n_tickers} ticker(s) requested individually" if n_tickers else "")
            + ". The agent picks these up on its next poll (~10 min)."
        ),
    }


@router.post("/filters/{fid}/interval")
def set_interval(
    fid: int,
    interval: str = Form(...),
    mod: User = Depends(require_moderator),
    db: Session = Depends(get_db),
):
    """Set a filter's scheduled-run cadence (the agent's poll cron runs it when
    due). Setting an interval makes it due immediately (next_run_at cleared)."""
    f = db.get(FinvizFilter, fid)
    if f is not None and interval in RUN_INTERVALS:
        f.run_interval = interval
        f.next_run_at = None  # due now (then advances on the next completed run)
        db.commit()
    return RedirectResponse(url="/finviz", status_code=303)


@router.post("/selective/interval")
def set_selective_interval(
    interval: str = Form(...),
    mod: User = Depends(require_moderator),
    db: Session = Depends(get_db),
):
    """Set the cadence for the whole Selective-tickers set. Like a filter: setting
    an interval makes it due now (next_run_at cleared); it advances on the next
    completed selective run (POSTed by the agent to /api/selective)."""
    if interval in RUN_INTERVALS:
        sched = get_selective_schedule(db)
        sched.run_interval = interval
        sched.next_run_at = None  # due now
        db.commit()
    return RedirectResponse(url="/finviz", status_code=303)


@router.post("/filters")
def add_filter(
    request: Request,
    description: str = Form(...),
    url: str = Form(...),
    is_active: str | None = Form(None),  # checkbox: present only when checked
    mod: User = Depends(require_moderator),
    db: Session = Depends(get_db),
):
    desc, link = description.strip(), url.strip()
    if desc and link:
        f = FinvizFilter(
            description=desc,
            url=link,
            is_active=is_active is not None,
            created_by=mod.id,
        )
        db.add(f)
        db.commit()
        # v4.195: the screen's tickers appear on its watchlist at once (price only); the MATP
        # run fills the medians in later
        try:
            from ..services.matp_queue import seed_filter_members

            seed_filter_members(db, f)
        except Exception:  # noqa: BLE001 - seeding is a convenience, never the reason an add fails
            pass
    return RedirectResponse(url="/finviz", status_code=303)


@router.post("/filters/{fid}/toggle")
def toggle_filter(fid: int, mod: User = Depends(require_moderator), db: Session = Depends(get_db)):
    f = db.get(FinvizFilter, fid)
    if f:
        f.is_active = not f.is_active
        db.commit()
    return RedirectResponse(url="/finviz", status_code=303)


@router.post("/filters/{fid}/delete")
def delete_filter(fid: int, mod: User = Depends(require_moderator), db: Session = Depends(get_db)):
    f = db.get(FinvizFilter, fid)
    if f:
        db.delete(f)
        db.commit()
    return RedirectResponse(url="/finviz", status_code=303)
