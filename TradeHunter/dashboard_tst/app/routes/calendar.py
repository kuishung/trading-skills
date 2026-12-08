"""Calendar — the month view: economic releases and earnings on ONE wall calendar.

  * ``/calendar/month`` — a Mon-first month grid where every day carries both
    feeds, colour-coded (economic = sky, earnings = amber), with a detail panel
    for the selected day (today by default). Rows in the detail carry the
    My-Watchlist star, so a name you spot here is one click from your watchlist.

The standalone Economic and Earnings pages were removed 2026-08-20 (user): the
month view already answers the question they answered, and the day panel gives
the full release/reporter detail the tabs used to. Their filters survive as the
month view's controls (importance, market cap, "mine only", countries).

v4.304: a bell on every release and earnings row of the day panel subscribes the member to it for the
daily Telegram / Discord digest (``POST /calendar/subscribe``, ``services/cal_subs.py``), and a "Subscribed"
control (``subs=1``) narrows the grid and the panel to what they ticked. CALENDAR_ALERTS_DESIGN.md §6.

Every control is a plain HTMX button that re-requests the panel — no client
state, so a reload or a shared URL always reproduces what you were looking at.

Data comes from ``services/calendars.py`` (live HTTP, cached, soft-fail). Dates
are US MARKET dates throughout: the reader is in Malaysia, where the US session
straddles local midnight, so "Thursday's calendar" has to mean Thursday in New
York or nothing lines up. Clock times still render in the viewer's timezone via
the shared ``localtime`` macro.
"""
from __future__ import annotations

import datetime as _dt
from pathlib import Path
from urllib.parse import urlencode

from fastapi import APIRouter, Body, Depends, Form, Request
from fastapi.responses import HTMLResponse, JSONResponse, RedirectResponse
from fastapi.templating import Jinja2Templates
from sqlalchemy.orm import Session

from ..db import get_db
from ..models import User
from ..security import require_user
from ..services import cal_events as ce
from ..services import event_links as _event_links   # v4.306
from ..services import cal_subs
from ..services import calendars as cal

router = APIRouter(prefix="/calendar", tags=["calendar"])
templates = Jinja2Templates(
    directory=str(Path(__file__).resolve().parent.parent / "templates")
)

# Importance filter: label -> the minimum TradingView importance it lets through.
IMPORTANCE_FILTERS = [("high", "High only", 1), ("med", "Medium+", 0), ("all", "All", -1)]
_IMP_MIN = {k: v for k, _, v in IMPORTANCE_FILTERS}

# Market-cap filter for the earnings feed: label -> floor in dollars.
CAP_FILTERS = [("all", "All", 0.0), ("1b", "≥ $1B", 1e9), ("10b", "≥ $10B", 1e10),
               ("100b", "≥ $100B", 1e11)]
_CAP_MIN = {k: v for k, _, v in CAP_FILTERS}


def _day(day: str | None) -> _dt.date:
    """Parse the anchor date, defaulting to today in New York."""
    if day:
        try:
            return _dt.date.fromisoformat(day.strip())
        except ValueError:
            pass
    return cal.today_et()


def _month_bounds(anchor: _dt.date) -> tuple[_dt.date, _dt.date]:
    first = anchor.replace(day=1)
    last = (first + _dt.timedelta(days=32)).replace(day=1) - _dt.timedelta(days=1)
    return first, last


def _step(anchor: _dt.date, direction: int) -> _dt.date:
    """Prev / next month. Steps go through the 1st so a 31st never skids into the
    wrong month (31 Mar + 1 month has to be April, not May)."""
    first = anchor.replace(day=1)
    return ((first + _dt.timedelta(days=32)).replace(day=1) if direction > 0
            else (first - _dt.timedelta(days=1)).replace(day=1))


def _weeks(start: _dt.date, end: _dt.date) -> list[list[_dt.date]]:
    """The month grid: whole Mon–Sun rows covering [start, end]. Leading/trailing
    days belong to the neighbouring months and render dimmed."""
    first = start - _dt.timedelta(days=start.weekday())
    last = end + _dt.timedelta(days=6 - end.weekday())
    out, cur = [], first
    while cur <= last:
        out.append([cur + _dt.timedelta(days=i) for i in range(7)])
        cur += _dt.timedelta(days=7)
    return out


def _urls(base: str, params: dict) -> dict:
    """Every control on the panel as a ready-made URL, so the template does no
    query-string arithmetic."""
    def url(**over):
        q = {**params, **over}
        return f"{base}?{urlencode(q)}"
    return {"url": url}


# ─────────────────────────────── pages ───────────────────────────────
@router.get("", response_class=HTMLResponse)
def calendar_home(user: User = Depends(require_user)):
    """Bare /calendar lands on the combined month view."""
    return RedirectResponse("/calendar/month", status_code=303)


@router.get("/month", response_class=HTMLResponse)
def month_page(
    request: Request,
    day: str | None = None,
    sel: str | None = None,
    countries: str = "US",
    imp: str = "med",
    cap: str = "all",
    mine: int = 0,
    subs: int = 0,
    user: User = Depends(require_user),
):
    """The month view: ONE wall calendar carrying both feeds, colour-coded, with a
    detail panel for the selected day (today by default)."""
    q = {"day": _day(day).isoformat(), "sel": (sel or ""), "countries": countries,
         "imp": imp, "cap": cap, "mine": int(bool(mine)), "subs": int(bool(subs))}
    return templates.TemplateResponse(
        request, "calendar.html",
        {"user": user, "panel_url": f"/calendar/month/panel?{urlencode(q)}"},
    )


# ───────────────────────── panels (HTMX fragments) ─────────────────────────
def _econ_for(start, end, picked, imp, mode=ce.MODE_ALL, titles=frozenset()) -> tuple[dict, bool]:
    """{market date -> that day's releases, loudest first}, plus a failure flag. v4.263:
    only the releases the member's choice keeps (services/cal_events.py)."""
    try:
        events = cal.economic_events(start, end, picked, _IMP_MIN[imp])
    except Exception:  # noqa: BLE001 — defensive; the service already soft-fails
        return {}, True
    events = ce.filter_events(events, mode, set(titles))
    out: dict[_dt.date, list[dict]] = {}
    for e in events:
        out.setdefault(e["date"], []).append(e)
    # A cell fits ~3 lines, so show the loudest first rather than the earliest —
    # the 08:30 CPI matters more than the 07:00 mortgage-rate print.
    return ({d: sorted(rows, key=lambda e: (-e["importance"], e["when"]))
             for d, rows in out.items()}, False)


def _earn_for(dates, floor, mine, my_syms) -> tuple[dict, bool]:
    """{market date -> that day's reporters, biggest first}, plus a failure flag."""
    try:
        fetched = cal.earnings_range(dates)
    except Exception:  # noqa: BLE001
        return {}, True
    out: dict[_dt.date, list[dict]] = {}
    for d, rows in fetched:
        out[d] = [r for r in rows
                  if not (mine and r["symbol"] not in my_syms)
                  and not (floor and (r["market_cap"] or 0) < floor)]
    return out, False


def _my_symbols(db: Session, user: User) -> set:
    try:
        from ..services.user_watchlist import symbol_set

        return symbol_set(db, user)
    except Exception:  # noqa: BLE001
        return set()


def _title_key(title) -> str:
    """A release title the way ``cal_subs`` stores it (single spaces)."""
    return " ".join(str(title or "").split())


def _subs_for(db: Session, user: User) -> tuple[set, set]:
    """(subscribed release titles, subscribed tickers) - empty on any failure, never a broken page."""
    try:
        return cal_subs.keys(db, user, "econ"), cal_subs.keys(db, user, "earn")
    except Exception:  # noqa: BLE001
        return set(), set()


_TAGS = {"telegram": "TG", "discord": "DC"}


def _alert_state(db: Session, user: User) -> dict:
    """v4.310 (user: "in the calendar i need the a bell sign to show that the event is actually will be alerted in
    telegram"): whether a belled event REALLY goes out, not just whether it was ticked. The private digest goes
    out when the administrator's switch is on AND the member linked a channel on My profile AND that bot is
    configured - the same three checks ``cal_alerts.run_once`` makes. ``live`` + ``channels`` drive the bells
    (emerald with the channel tag, or amber with the reason), ``note`` is the strip at the top of the day panel,
    ``topic_macro`` / ``topic_earn`` + ``all_earn`` mark the events that ALSO post to the shared group topics.
    Never raises - a broken settings read gives "not sent" bells, not a broken page."""
    st = {"on": False, "time": "", "channels": [], "live": False, "tag": "", "why": "", "note": "", "link_me": False,
          "t_on": "", "topic_macro": False, "topic_earn": False, "all_earn": set()}
    try:
        from ..services import app_settings, cal_alerts, discord, member_links, telegram

        st["on"] = cal_alerts.is_on()
        st["time"] = cal_alerts.send_time()
        links = member_links.read(user)
        wanted = [c for c in ("telegram", "discord") if member_links.wants(user, c)]
        bot_ok = {"telegram": telegram.configured(), "discord": discord.bot_configured()}
        st["channels"] = [c for c in wanted if bot_ok.get(c)]
        st["live"] = bool(st["on"] and st["channels"])
        names = " / ".join(c.capitalize() for c in st["channels"])
        if st["live"]:
            st["tag"] = "·".join(_TAGS[c] for c in st["channels"])
            st["note"] = f"Your belled releases and tickers are sent to you daily ({names}) at {st['time']} MYT."
            st["t_on"] = f"In your daily digest - {names} at {st['time']} MYT"
        else:
            if not wanted:                      # first what the member can fix themself
                st["why"] = "Link Telegram or Discord on your profile (My profile) to receive them daily"
                st["link_me"] = True
            elif not st["on"]:
                st["why"] = "the administrator has the daily digest switched off (Settings → Integration)"
            else:
                st["why"] = " and ".join(f"the {c.capitalize()} bot is not configured" for c in wanted
                                         if not bot_ok.get(c)) + " (Settings → Integration)"
            st["tag"] = "!"
            st["note"] = "Bells are not sent yet - " + st["why"] + "."
            st["t_on"] = "Subscribed, but not sent yet: " + st["why"]
        get = app_settings.get
        if st["on"]:
            st["topic_macro"] = bool((get("cal_alerts_tg_macro_topic") and bot_ok["telegram"])
                                     or (get("cal_alerts_dc_macro_channel") and bot_ok["discord"]))
            st["topic_earn"] = bool((get("cal_alerts_tg_earn_topic") and bot_ok["telegram"])
                                    or (get("cal_alerts_dc_earn_channel") and bot_ok["discord"]))
            if st["topic_earn"]:
                st["all_earn"] = cal_subs.all_earn_tickers(db)
        _ = links
    except Exception as exc:  # noqa: BLE001
        log.warning("calendar: alert state unreadable: %s", exc)
        st["why"] = st["why"] or "the alert settings could not be read"
        st["tag"] = st["tag"] or "!"
        st["note"] = st["note"] or "Bells are not sent yet - the alert settings could not be read."
        st["t_on"] = st["t_on"] or "Subscribed, but not sent yet: the alert settings could not be read"
    return st


@router.get("/month/panel", response_class=HTMLResponse)
def month_panel(
    request: Request,
    day: str | None = None,
    sel: str | None = None,
    countries: str = "US",
    imp: str = "med",
    cap: str = "all",
    mine: int = 0,
    subs: int = 0,
    user: User = Depends(require_user),
    db: Session = Depends(get_db),
):
    """The combined month grid + the selected day's detail panel.

    Both feeds land in ONE calendar, colour-coded (economic = sky, earnings =
    amber), because that's the question the month view answers: what is happening
    to the market on each day — not "what does source X have".
    """
    anchor = _day(day)
    imp = imp if imp in _IMP_MIN else "med"
    cap = cap if cap in _CAP_MIN else "all"
    mine = int(bool(mine))
    subs = int(bool(subs))
    picked = [c.strip().upper() for c in (countries or "").split(",") if c.strip()] or ["US"]
    start, end = _month_bounds(anchor)
    today = cal.today_et()

    # The detail panel defaults to TODAY, and to the 1st when today is in another
    # month — a panel about a day you can't see on the grid would be a puzzle.
    sel_d = _day(sel) if sel else today
    if not (start <= sel_d <= end):
        sel_d = today if start <= today <= end else start

    my_syms = _my_symbols(db, user)
    ev_mode, ev_titles = ce.selection(user)                  # v4.263: the member's own set of releases
    econ, econ_failed = _econ_for(start, end, picked, imp, ev_mode, ev_titles)
    # Nasdaq is one HTTP call per day; US companies don't report at the weekend,
    # so the month asks for weekdays only — 31 calls become 22 and the cells that
    # would have been filled are empty anyway.
    weekdays = [start + _dt.timedelta(days=i) for i in range((end - start).days + 1)]
    weekdays = [d for d in weekdays if d.weekday() < 5]
    earn, earn_failed = _earn_for(weekdays, _CAP_MIN[cap], mine, my_syms)

    # v4.304: the member's bells, loaded ONCE for the grid and the day panel. The user: "the user when in the
    # calendar page can have an access to tick which event it want it to be sent (what subsribed)".
    subs_econ, subs_earn = _subs_for(db, user)
    if subs:                                                  # "Subscribed": only what the member ticked
        econ = {d: [e for e in rows if _title_key(e.get("title")) in subs_econ] for d, rows in econ.items()}
        earn = {d: [r for r in rows if (r.get("symbol") or "").upper() in subs_earn] for d, rows in earn.items()}
        econ = {d: rows for d, rows in econ.items() if rows}
        earn = {d: rows for d, rows in earn.items() if rows}

    by_date = {d: {"econ": econ.get(d, []), "earn": earn.get(d, [])}
               for d in {*econ, *earn}}
    counts = {d: len(v["econ"]) + len(v["earn"]) for d, v in by_date.items()}
    # v4.310: the bell on a grid cell - a day with a belled event; "live" when the digest really goes out
    al = _alert_state(db, user)
    marks = {}
    for d, v in by_date.items():
        if (any(_title_key(e.get("title")) in subs_econ for e in v["econ"])
                or any((r.get("symbol") or "").upper() in subs_earn for r in v["earn"])):
            marks[d] = "live" if al["live"] else "held"

    params = {"day": anchor.isoformat(), "sel": sel_d.isoformat(),
              "countries": ",".join(picked), "imp": imp, "cap": cap, "mine": mine, "subs": subs}
    _url = _urls("/calendar/month/panel", params)["url"]
    ctx = {
        # clicking any day SELECTS it (the detail panel follows); it does not
        # navigate away, so the grid stays put while you read the day.
        "cell_href": lambda d: _url(sel=d.isoformat()),
        "user": user,
        "anchor": anchor, "start": start, "end": end, "today": today, "sel": sel_d,
        "weeks": _weeks(start, end), "by_date": by_date, "counts": counts,
        "sel_econ": econ.get(sel_d, []), "sel_earn": earn.get(sel_d, []),
        # v4.306: where to watch a release land - live calendar, official source, the Fed's stream
        "event_links": (lambda title, d=sel_d: _event_links.links_for(title, d)),
        "failed": econ_failed and earn_failed,
        "econ_failed": econ_failed, "earn_failed": earn_failed,
        "picked": picked, "imp": imp, "cap": cap, "mine": mine,
        # v4.304: the bells + the "Subscribed" filter + where the daily digest goes
        "subs": subs, "subs_econ": subs_econ, "subs_earn": subs_earn,
        # v4.310: the real alert state (the bells' colour + tag, the strip, the grid marks, the group chips)
        "al": al, "marks": marks, "is_macro": ce.is_macro,
        "countries_all": cal.COUNTRIES,
        "importance_filters": IMPORTANCE_FILTERS, "cap_filters": CAP_FILTERS,
        "my_syms": my_syms,
        "n_econ": sum(len(v["econ"]) for v in by_date.values()),
        "n_earn": sum(len(v["earn"]) for v in by_date.values()),
        "prev_day": _step(anchor, -1).isoformat(),
        "next_day": _step(anchor, +1).isoformat(),
        "params": params,
        # v4.263: the Events button - which releases this member's calendar shows
        "ev_mode": ev_mode, "ev_label": ce.MODE_LABELS[ev_mode],
        "ev_n": len(ev_titles) if ev_mode == ce.MODE_CUSTOM else None,
        "events_url": "/calendar/events/panel?" + urlencode({"countries": ",".join(picked), "back": _url()}),
        **_urls("/calendar/month/panel", params),
    }
    return templates.TemplateResponse(request, "_cal_month.html", ctx)


# ───────────── v4.304: the bells - subscribe to a release / a ticker for the daily digest ─────────────
@router.post("/subscribe")
def subscribe(
    payload: dict = Body(...),
    user: User = Depends(require_user),
    db: Session = Depends(get_db),
):
    """Tick / untick one release (``kind`` = econ, ``key`` = its title) or one ticker (``kind`` = earn).
    JSON in, JSON out: ``{ok, on, counts}``; 400 on a bad kind or key. CALENDAR_ALERTS_DESIGN.md §6."""
    payload = payload if isinstance(payload, dict) else {}
    kind = str(payload.get("kind") or "")
    raw_on = payload.get("on")
    on = raw_on.strip().lower() not in ("", "0", "false", "off", "no") if isinstance(raw_on, str) else bool(raw_on)
    try:
        state = cal_subs.toggle(db, user, kind, payload.get("key"), on)
    except ValueError:
        return JSONResponse({"ok": False, "error": "Unknown kind or empty key."}, status_code=400)
    return {"ok": True, "on": state, "counts": cal_subs.counts(db, user)}


# ───────────── v4.263: which economic releases a member's calendar shows ─────────────
def _safe_back(back: str | None) -> str:
    """The month panel URL to reload after a save - only ever our own panel path."""
    b = (back or "").strip()
    return b if b.startswith("/calendar/month/panel") else "/calendar/month/panel"


@router.get("/events/panel", response_class=HTMLResponse)
def events_panel(
    request: Request,
    countries: str = "US",
    back: str | None = None,
    user: User = Depends(require_user),
):
    """The picker: Macro Insights (the default) / all events / the member's own list, over
    every release title the feed has around today for the picked countries."""
    picked = [c.strip().upper() for c in (countries or "").split(",") if c.strip()] or ["US"]
    mode, titles = ce.selection(user)
    rows = ce.catalogue(picked, mode, titles)
    return templates.TemplateResponse(
        request, "_cal_events.html",
        {"user": user, "mode": mode, "modes": [(m, ce.MODE_LABELS[m]) for m in ce.MODES],
         "rows": rows, "n_macro": sum(1 for r in rows if r["macro"]), "picked": picked,
         "back": _safe_back(back), "titles": titles},
    )


@router.post("/events/save", response_class=HTMLResponse)
def events_save(
    request: Request,
    mode: str = Form(ce.MODE_MACRO),
    titles: list[str] = Form([]),
    back: str | None = Form(None),
    user: User = Depends(require_user),
    db: Session = Depends(get_db),
):
    """Save the member's choice, close the picker and reload the month panel (an
    out-of-band swap of #calPanel back to the view the member was reading)."""
    mode = mode if mode in ce.MODES else ce.MODE_MACRO
    ce.save(db, user, mode, titles)
    return HTMLResponse(
        '<div id="calPanel" class="flex-1 min-h-0 flex flex-col" hx-swap-oob="true" '
        f'hx-get="{_safe_back(back)}" hx-trigger="load" hx-swap="innerHTML">'
        '<div class="flex-1 flex items-center justify-center text-xs text-slate-500 py-8">Loading&hellip;</div></div>'
    )


@router.get("/events/close", response_class=HTMLResponse)
def events_close(user: User = Depends(require_user)):
    """Close the picker without saving (empties #calEvents)."""
    return HTMLResponse("")
