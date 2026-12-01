"""The MATP work queue — the DEDUPLICATED set of tickers to compute.

The problem this solves (user, 2026-08-16): screener filters overlap. If AAPL
matches three saved filters, the agent used to walk each filter's universe in
turn and compute AAPL's MATP three times — three MarketBeat browse sessions and
three DeepSeek passes for one answer. Pure wasted token cost.

The fix is to invert who owns the ticker list. A **screener is only a
container**: it says which tickers belong to it, nothing more. The queue is the
UNION of every active container plus the manual/selective names, deduplicated to
one row per symbol, and THAT is the list the agent works through — so every
ticker is computed exactly once per cycle no matter how many filters hold it.

Membership resolution happens here, in the dashboard, via the shared
resources.finviz_screener (public-page scrape, 1h disk cache). That's the same
expansion the agent used to do per filter, done once and shared.

Everything soft-fails: a filter whose URL can't be resolved right now is
reported with `error` set and simply contributes no tickers, rather than
breaking the queue for every other filter.
"""
from __future__ import annotations

import datetime as _dt
import logging
import time

from sqlalchemy.orm import Session

from ..models import (FinvizFilter, MATPLevel, MATPRefreshRequest, UserWatchlist,
                      get_selective_schedule)

log = logging.getLogger(__name__)

# v4.291 - abandoned runs. The agent claims a request ("running"), posts progress per ticker and
# finishes it; if its own turn dies in between (a DeepSeek 402, a crash) the row stays "running"
# and nothing ever re-claims it - the queue hands out "pending" rows only. An NVDA refresh sat
# "working" for 266 minutes that way (the user, 2026-12-01). So the agent's poll re-queues any
# running row with no status post for ABANDONED_AFTER, at most MAX_AUTO_REQUEUES times; after
# that the run is given up (failed, with the reason) rather than retried for ever on a run that
# kills the agent each time.
ABANDONED_AFTER = _dt.timedelta(minutes=20)   # two polls (~10 min each) with no word
MAX_AUTO_REQUEUES = 2


def _as_utc(ts: _dt.datetime | None) -> _dt.datetime | None:
    if ts is None:
        return None
    return ts.replace(tzinfo=_dt.timezone.utc) if ts.tzinfo is None else ts


def last_activity(r: MATPRefreshRequest) -> _dt.datetime | None:
    """When the agent last said anything about a claimed run: its newest status post, else the
    claim itself (rows from before v4.291 have no ``progress_at``)."""
    return _as_utc(r.progress_at or r.claimed_at)


def requeue(r: MATPRefreshRequest, now: _dt.datetime, note: str) -> None:
    """Put an open request back to a fresh 'pending': clear the claim and progress, restart the
    "waited" clock, and say why in the note. The agent re-claims it on its next poll."""
    r.status = "pending"
    r.claimed_at = None
    r.completed_at = None
    r.progress_done = None
    r.progress_total = None
    r.progress_at = None
    r.created_at = now.replace(tzinfo=None) if now.tzinfo else now
    r.note = note


def reap_abandoned(db: Session, now: _dt.datetime | None = None) -> list[dict]:
    """Re-queue (or give up) every 'running' request the agent went quiet on. Called from the
    agent's own poll - the poll proves the agent is alive, so a run with no post for
    ``ABANDONED_AFTER`` is one whose turn died, not one that is slow. Returns what was done:
    ``[{id, symbol|filter_id, idle_min, action: 'requeued'|'given_up'}]`` (empty when nothing was)."""
    now = now or _dt.datetime.now(_dt.timezone.utc)
    now = _as_utc(now)
    acted: list[dict] = []
    rows = db.query(MATPRefreshRequest).filter(MATPRefreshRequest.status == "running").all()
    for r in rows:
        last = last_activity(r) or _as_utc(r.created_at)
        if last is None or now - last < ABANDONED_AFTER:
            continue
        idle_min = int((now - last).total_seconds() // 60)
        n = (r.requeues or 0)
        what = r.symbol or ("filter #%s" % r.filter_id)
        if n >= MAX_AUTO_REQUEUES:
            r.status = "failed"
            r.completed_at = now.replace(tzinfo=None)
            r.note = ("given up after %d automatic retries - the agent claimed this run each time and went "
                      "quiet (last: %d min without progress); check the Agent page, then retry by hand"
                      % (n, idle_min))
            acted.append({"id": r.id, "what": what, "idle_min": idle_min, "action": "given_up"})
            log.warning("refresh request %s (%s): given up after %d automatic retries", r.id, what, n)
        else:
            requeue(r, now, "re-queued automatically after %d min without a word from the agent (automatic "
                            "retry %d of %d)" % (idle_min, n + 1, MAX_AUTO_REQUEUES))
            r.requeues = n + 1
            acted.append({"id": r.id, "what": what, "idle_min": idle_min, "action": "requeued"})
            log.warning("refresh request %s (%s): re-queued after %d min without progress (retry %d of %d)",
                        r.id, what, idle_min, n + 1, MAX_AUTO_REQUEUES)
    if acted:
        db.commit()
    return acted

log = logging.getLogger(__name__)

# v4.291 - abandoned runs. The agent claims a request ("running"), posts progress per ticker and
# finishes it; if its own turn dies in between (a DeepSeek 402, a crash) the row stays "running"
# and nothing ever re-claims it - the queue hands out "pending" rows only. An NVDA refresh sat
# "working" for 266 minutes that way (the user, 2026-12-01). So the agent's poll re-queues any
# running row with no status post for ABANDONED_AFTER, at most MAX_AUTO_REQUEUES times; after
# that the run is given up (failed, with the reason) rather than retried for ever on a run that
# kills the agent each time.
ABANDONED_AFTER = _dt.timedelta(minutes=20)   # two polls (~10 min each) with no word
MAX_AUTO_REQUEUES = 2


def _as_utc(ts: _dt.datetime | None) -> _dt.datetime | None:
    if ts is None:
        return None
    return ts.replace(tzinfo=_dt.timezone.utc) if ts.tzinfo is None else ts


def last_activity(r: MATPRefreshRequest) -> _dt.datetime | None:
    """When the agent last said anything about a claimed run: its newest status post, else the
    claim itself (rows from before v4.291 have no ``progress_at``)."""
    return _as_utc(r.progress_at or r.claimed_at)


def requeue(r: MATPRefreshRequest, now: _dt.datetime, note: str) -> None:
    """Put an open request back to a fresh 'pending': clear the claim and progress, restart the
    "waited" clock, and say why in the note. The agent re-claims it on its next poll."""
    r.status = "pending"
    r.claimed_at = None
    r.completed_at = None
    r.progress_done = None
    r.progress_total = None
    r.progress_at = None
    r.created_at = now.replace(tzinfo=None) if now.tzinfo else now
    r.note = note


def reap_abandoned(db: Session, now: _dt.datetime | None = None) -> list[dict]:
    """Re-queue (or give up) every 'running' request the agent went quiet on. Called from the
    agent's own poll - the poll proves the agent is alive, so a run with no post for
    ``ABANDONED_AFTER`` is one whose turn died, not one that is slow. Returns what was done:
    ``[{id, symbol|filter_id, idle_min, action: 'requeued'|'given_up'}]`` (empty when nothing was)."""
    now = now or _dt.datetime.now(_dt.timezone.utc)
    now = _as_utc(now)
    acted: list[dict] = []
    rows = db.query(MATPRefreshRequest).filter(MATPRefreshRequest.status == "running").all()
    for r in rows:
        last = last_activity(r) or _as_utc(r.created_at)
        if last is None or now - last < ABANDONED_AFTER:
            continue
        idle_min = int((now - last).total_seconds() // 60)
        n = (r.requeues or 0)
        what = r.symbol or ("filter #%s" % r.filter_id)
        if n >= MAX_AUTO_REQUEUES:
            r.status = "failed"
            r.completed_at = now.replace(tzinfo=None)
            r.note = ("given up after %d automatic retries - the agent claimed this run each time and went "
                      "quiet (last: %d min without progress); check the Agent page, then retry by hand"
                      % (n, idle_min))
            acted.append({"id": r.id, "what": what, "idle_min": idle_min, "action": "given_up"})
            log.warning("refresh request %s (%s): given up after %d automatic retries", r.id, what, n)
        else:
            requeue(r, now, "re-queued automatically after %d min without a word from the agent (automatic "
                            "retry %d of %d)" % (idle_min, n + 1, MAX_AUTO_REQUEUES))
            r.requeues = n + 1
            acted.append({"id": r.id, "what": what, "idle_min": idle_min, "action": "requeued"})
            log.warning("refresh request %s (%s): re-queued after %d min without progress (retry %d of %d)",
                        r.id, what, idle_min, n + 1, MAX_AUTO_REQUEUES)
    if acted:
        db.commit()
    return acted
from . import resources_bridge

# Resolved-membership cache: filter_id -> (expires_at, [symbols], error|None).
# Short in-process TTL on top of finviz_screener's own 1h disk cache, so
# rendering the tab repeatedly doesn't re-walk the page list.
_TTL = 900.0
_cache: dict[int, tuple[float, list[str], str | None]] = {}


def _clean(sym: str) -> str:
    return (sym or "").strip().upper()


def filter_symbols(f: FinvizFilter, *, force_refresh: bool = False) -> tuple[list[str], str | None]:
    """Resolve one filter's URL to its ticker membership. Returns (symbols, error)."""
    hit = _cache.get(f.id)
    if hit and hit[0] > time.time() and not force_refresh:
        return hit[1], hit[2]
    symbols: list[str] = []
    error: str | None = None
    try:
        rows = resources_bridge.screen_universe(f.url, force_refresh=force_refresh)
        seen = set()
        for r in rows:
            s = _clean(r.get("symbol") if isinstance(r, dict) else r)
            if s and s not in seen:
                seen.add(s)
                symbols.append(s)
    except Exception as exc:  # noqa: BLE001
        error = f"{type(exc).__name__}: {exc}"[:200]
    _cache[f.id] = (time.time() + _TTL, symbols, error)
    return symbols, error


def _is_due(next_run_at, now: _dt.datetime) -> bool:
    if next_run_at is None:
        return True
    if next_run_at.tzinfo is None:
        next_run_at = next_run_at.replace(tzinfo=_dt.timezone.utc)
    return next_run_at <= now


def watchlist_uncovered(db: Session) -> set[str]:
    """Symbols a MEMBER starred that have no MATP on record yet.

    A ticker added from the Sector or Company page lands on someone's My Watchlist
    but belongs to no screener and isn't a "selective" name, so nothing in the
    scheduled pipeline would ever compute it — its MATP/MBP columns would read
    "not yet calculated" forever. These are therefore pulled into the queue
    UNCONDITIONALLY (not only when a filter is due): a ticker with no value at all
    can't sensibly wait on a screener schedule it isn't part of.

    The set is self-limiting — once a ticker HAS an MATP it drops out of here, so
    this only ever covers the first calculation. Afterwards it refreshes through
    whatever container it belongs to, or on demand via the Recalc button.
    """
    starred = {s for (s,) in db.query(UserWatchlist.symbol).distinct().all() if s}
    if not starred:
        return set()
    have = {
        lv.symbol
        for lv in db.query(MATPLevel).filter(MATPLevel.symbol.in_(starred)).all()
        if lv.matp is not None
    }
    return {_clean(s) for s in (starred - have)}


def manual_symbols(db: Session) -> list[str]:
    """Ad-hoc 'selective' names — active MATPLevels with no source filter."""
    rows = (
        db.query(MATPLevel)
        .filter(MATPLevel.filter_id.is_(None),
                (MATPLevel.status == "active") | (MATPLevel.status.is_(None)))
        .order_by(MATPLevel.symbol)
        .all()
    )
    return [r.symbol for r in rows]


def progress(db: Session) -> dict:
    """Catch-up progress for the MATP Tickers page.

    Measures the OUTCOME (how many queue tickers now carry a fresh MATP), not the
    process. The agent drains the deduplicated queue across several ~10-minute
    polls under a per-run API budget, so no single run has a percentage we could
    report — but "N of M recalculated in the last 24h" is true regardless of how
    many runs it takes, and keeps advancing while they happen.

    `active` drives both the fast poll cadence and the nav pill's blink: work is
    outstanding when a filter/selective schedule is due or a ticker request is
    open. Reuses build_queue's caches, so polling this is cheap.
    """
    q = build_queue(db, due_only=False)
    tickers = q["tickers"]
    total = len(tickers)
    cutoff = _dt.datetime.now(_dt.timezone.utc) - _dt.timedelta(hours=24)

    def _fresh(as_of) -> bool:
        if as_of is None:
            return False
        if as_of.tzinfo is None:
            as_of = as_of.replace(tzinfo=_dt.timezone.utc)
        return as_of >= cutoff

    fresh = [t for t in tickers if _fresh(t["as_of"])]
    done = len(fresh)
    # WHICH tickers are outstanding — without this the bar can park below 100%
    # with no way to tell whether the agent is stuck or those tickers simply
    # cannot be computed. Some never will be: MarketBeat has no post-earnings
    # analyst targets for thin-coverage names, recent IPOs, or symbols that don't
    # resolve, and the skill correctly skips those rather than inventing a median.
    # So 100% is not always attainable, and the UI has to say so.
    outstanding = [t for t in tickers if not _fresh(t["as_of"])]
    never = [t["symbol"] for t in outstanding if t["as_of"] is None]
    filters_due = sum(1 for f in q["filters"] if f.get("due"))
    pending = sum(1 for t in tickers if t.get("queued"))
    active = bool(filters_due or pending or q["selective"].get("due"))
    return {
        "total": total,
        "done": done,
        "pct": int(round(done * 100 / total)) if total else 0,
        "filters_due": filters_due,
        "pending": pending,
        "active": active,
        "remaining": [t["symbol"] for t in outstanding],
        "never": never,          # never calculated at all (vs merely stale)
        # poll briskly while work is outstanding, calmly otherwise
        "poll_in": 15 if active else 90,
    }


def build_queue(db: Session, *, due_only: bool = False,
                force_refresh: bool = False) -> dict:
    """The deduplicated MATP work queue.

    `due_only=True` restricts the container set to filters whose schedule is due
    (plus the selective set when its own schedule is due) — that's what the agent
    asks for. `due_only=False` is the full picture the dashboard tab shows.

    Returns:
        {
          tickers:   [ {symbol, filters:[{id,description}], n_sources, manual,
                        matp, mbp, as_of, has_matp} ],   # one row per symbol
          filters:   [ {id, description, interval, due, n_symbols, error} ],
          counts:    {tickers, rows_before_dedup, saved, overlapped, filters, errors},
          selective: {due, interval, n},
        }
    """
    now = _dt.datetime.now(_dt.timezone.utc)
    active = (
        db.query(FinvizFilter)
        .filter(FinvizFilter.is_active.is_(True))
        .order_by(FinvizFilter.description)
        .all()
    )

    sched = get_selective_schedule(db)
    selective_due = sched.run_interval != "off" and _is_due(sched.next_run_at, now)

    # symbol -> list of containing filters (ORDER of first sighting preserved)
    membership: dict[str, list[dict]] = {}
    rows_before_dedup = 0
    filt_rows, n_errors = [], 0

    for f in active:
        due = f.run_interval != "off" and _is_due(f.next_run_at, now)
        if due_only and not due:
            filt_rows.append({"id": f.id, "description": f.description,
                              "interval": f.run_interval, "due": False,
                              "n_symbols": None, "error": None,
                              "last_run_at": f.last_run_at, "next_run_at": f.next_run_at})
            continue
        syms, err = filter_symbols(f, force_refresh=force_refresh)
        if err:
            n_errors += 1
        rows_before_dedup += len(syms)
        for s in syms:
            membership.setdefault(s, []).append({"id": f.id, "description": f.description})
        # last_run_at/next_run_at are the ONLY visible proof that a "Recalculate
        # all" was actually picked up: that action marks filters due rather than
        # creating refresh requests, so the /agent "working now" panel (which
        # tracks ticker requests) stays empty and would otherwise look idle.
        filt_rows.append({"id": f.id, "description": f.description,
                          "interval": f.run_interval, "due": due,
                          "n_symbols": len(syms), "error": err,
                          "last_run_at": f.last_run_at, "next_run_at": f.next_run_at})

    # manual / selective names ride along (they have no container)
    manual = manual_symbols(db)
    include_manual = (not due_only) or selective_due or any(r["due"] for r in filt_rows)
    manual_set: set[str] = set()
    if include_manual:
        for s in manual:
            s = _clean(s)
            if not s:
                continue
            manual_set.add(s)
            rows_before_dedup += 1
            membership.setdefault(s, [])

    # Member-starred tickers with NO MATP yet — always included, even when nothing
    # is due, because they belong to no container that could ever become due.
    # See watchlist_uncovered(): the set empties itself as they get computed.
    watchlist_set = watchlist_uncovered(db)
    for s in watchlist_set:
        if s and s not in membership:
            rows_before_dedup += 1
        membership.setdefault(s, [])

    # attach what we already know about each symbol (last computed MATP)
    syms = list(membership.keys())
    levels = {}
    if syms:
        for lv in db.query(MATPLevel).filter(MATPLevel.symbol.in_(syms)).all():
            levels[lv.symbol] = lv

    # symbols with a recalculation already queued/running, so the UI can show
    # "queued" instead of offering a button that would be a no-op (_enqueue
    # refuses to create a duplicate open request).
    pending = {
        r.symbol
        for r in db.query(MATPRefreshRequest)
        .filter(MATPRefreshRequest.scope == "ticker",
                MATPRefreshRequest.status.in_(("pending", "running")))
        .all()
        if r.symbol
    }

    tickers = []
    for sym in sorted(membership):
        srcs = membership[sym]
        lv = levels.get(sym)
        tickers.append({
            "symbol": sym,
            "filters": srcs,
            "n_sources": len(srcs),
            "manual": sym in manual_set,
            "matp": getattr(lv, "matp", None),
            "mbp": getattr(lv, "mbp", None),
            "as_of": getattr(lv, "as_of", None),
            # last known listing venue — the agent needs it to build the right
            # MarketBeat URL rather than guessing NASDAQ vs NYSE
            "exchange": getattr(lv, "exchange", None),
            "has_matp": lv is not None and getattr(lv, "matp", None) is not None,
            "queued": sym in pending,
            # starred by a member and never calculated -> pulled in automatically
            "watchlist": sym in watchlist_set,
        })

    n_unique = len(tickers)
    overlapped = sum(1 for t in tickers if t["n_sources"] > 1)
    return {
        "tickers": tickers,
        "filters": filt_rows,
        "selective": {"due": selective_due, "interval": sched.run_interval,
                      "n": len(manual_set)},
        "counts": {
            "tickers": n_unique,
            "rows_before_dedup": rows_before_dedup,
            # MATP computations avoided by deduplicating the union
            "saved": max(0, rows_before_dedup - n_unique),
            "overlapped": overlapped,
            "filters": len(active),
            "errors": n_errors,
            # member-starred tickers awaiting their FIRST calculation
            "watchlist_new": len(watchlist_set),
        },
    }


def seed_filter_members(db: Session, f: FinvizFilter, now: _dt.datetime | None = None) -> list:
    """v4.195 (the user added an ETF screen in Data Ingest and saw nothing under its watchlist
    until a MATP run): list the screen's tickers AT ONCE, price only - one MATPLevel row per
    ticker that has no row yet (``matp`` None, ``n_targets`` None = "not computed yet"), tied
    to this screen. The MATP run fills the median in later; its closing push lists what it
    skipped (``routes/api.py::_list_unposted``). Returns the rows added. Soft-fail: a screen
    that cannot be read seeds nothing."""
    from ..models import MATPLevel  # noqa: PLC0415

    when = now or _dt.datetime.now(_dt.timezone.utc)
    try:
        syms, _err = filter_symbols(f)
    except Exception:  # noqa: BLE001
        return []
    added = []
    for sym in syms:
        if db.query(MATPLevel).filter(MATPLevel.symbol == sym).first() is not None:
            continue
        row = MATPLevel(symbol=sym, filter_id=f.id, matp=None, mbp=None, n_targets=None,
                        status="active", last_seen_at=when, as_of=when)
        db.add(row)
        added.append(row)
    if added:
        db.commit()
    return added
