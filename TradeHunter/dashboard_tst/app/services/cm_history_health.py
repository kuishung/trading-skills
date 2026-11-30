"""Settings -> Data Ingest -> Interpolated history (v4.281): the Hermes lane that keeps the
Interpolated surface's day-by-day history per ticker (``cm_history_worker``, task
``TST-CM-History``, the files of ``vol_cm_store``), in one view model for
``templates/_cm_history_health.html``.

The user (2026-11-30): *"it take long time to load the history"* - this card shows whether the
history is being kept ahead of the hover, and how far each ticker's file reaches.

Read-only: the lane's state file (``cm_history_worker.read_state``; the web app runs on Hermes
beside the lane, so it is a local read), the universe from tst.db (``vol_cm_store.universe``,
SQLAlchemy ORM only) and each ticker file's sessions (only its ``on`` column, cached until the
file changes). Never raises - a missing file or a database error becomes words.
"""
from __future__ import annotations

import datetime as _dt
import logging
import threading

from . import clock, cm_history_worker
from .option_history_view import ago_text

log = logging.getLogger(__name__)

STALE_S = 5 * 60            # the lane writes its file at least every minute: 5 min without one is stale
TASK = "TST-CM-History"
SHOW_TICKERS = 60           # per-ticker coverage rows shown

WORDS = {"starting": "starting", "idle": "up to date", "working": "computing", "error": "problem",
         "stopped": "stopped", "stale": "not running", "absent": "not running here"}
TONES = {"starting": "sky", "idle": "emerald", "working": "sky", "error": "rose", "stopped": "amber",
         "stale": "amber", "absent": "amber"}

_COV_LOCK = threading.Lock()
_COV_CACHE: dict = {}       # path -> (mtime_ns, size, {days, first, last})


def _utcnow() -> _dt.datetime:
    return _dt.datetime.now(_dt.timezone.utc).replace(tzinfo=None)


def _parse_ts(v) -> _dt.datetime | None:
    """ISO text (``...Z`` / offset / naive = UTC) or a datetime -> naive UTC."""
    if v is None:
        return None
    if isinstance(v, _dt.datetime):
        t = v
    else:
        try:
            t = _dt.datetime.fromisoformat(str(v).strip().replace("Z", "+00:00"))
        except ValueError:
            return None
    if t.tzinfo is not None:
        t = t.astimezone(_dt.timezone.utc).replace(tzinfo=None)
    return t


def _stamp_words(v, now: _dt.datetime) -> str | None:
    """``Thu 2026-10-08 14:32 ET (3 min ago)`` for a UTC stamp."""
    t = _parse_ts(v)
    if t is None:
        return None
    et = clock.et_now(t)
    return "%s ET (%s)" % (et.strftime("%a %Y-%m-%d %H:%M"), ago_text((now - t).total_seconds()))


def _int(v):
    try:
        return int(v)
    except (TypeError, ValueError):
        return None


def _words(v) -> str | None:
    return " ".join(str(v or "").split()) or None


# ─────────────────────────────────── the files on disk ───────────────────────────────────

def _file_coverage(path) -> dict | None:
    """``{days, first, last}`` of one ticker file from its ``on`` column; None when there is none."""
    try:
        st = path.stat()
    except OSError:
        return None
    key = str(path)
    with _COV_LOCK:
        hit = _COV_CACHE.get(key)
        if hit and hit[0] == st.st_mtime_ns and hit[1] == st.st_size:
            return dict(hit[2])
    try:
        import pyarrow.compute as pc  # noqa: PLC0415
        import pyarrow.parquet as pq  # noqa: PLC0415

        days = sorted(set(pc.unique(pq.read_table(str(path), columns=["on"])["on"]).to_pylist()))
    except Exception as exc:  # noqa: BLE001 - shown as words
        return {"days": None, "first": None, "last": None, "error": "unreadable (%s)" % type(exc).__name__}
    cov = {"days": len(days), "first": days[0] if days else None, "last": days[-1] if days else None}
    with _COV_LOCK:
        _COV_CACHE[key] = (st.st_mtime_ns, st.st_size, dict(cov))
        while len(_COV_CACHE) > 4 * SHOW_TICKERS:
            _COV_CACHE.pop(next(iter(_COV_CACHE)))
    return cov


def _universe(db) -> tuple[list[str] | None, str | None]:
    """The tickers the lane keeps (tst.db), or (None, words) when they cannot be read."""
    own = db is None
    try:
        from . import vol_cm_store  # noqa: PLC0415

        if own:
            from ..db import SessionLocal  # noqa: PLC0415

            db = SessionLocal()
        return list(vol_cm_store.universe(db)), None
    except Exception as exc:  # noqa: BLE001
        log.debug("cm history health: no universe (%s)", exc)
        try:
            if db is not None:
                db.rollback()
        except Exception:  # noqa: BLE001
            pass
        return None, "The option baskets and watchlists could not be read (%s)." % type(exc).__name__
    finally:
        if own and db is not None:
            try:
                db.close()
            except Exception:  # noqa: BLE001
                pass


def _store_part(universe: list[str] | None, root) -> dict:
    """The store folder, the tickers with a file and the per-ticker rows (up to ``SHOW_TICKERS``)."""
    try:
        from . import vol_cm_store  # noqa: PLC0415

        folder = str(vol_cm_store.store_root(root))
        stored = vol_cm_store.stored_symbols(root)
    except Exception as exc:  # noqa: BLE001
        return {"folder": None, "stored": [], "rows": [], "more": 0, "newest_stored": None,
                "store_error": "The stored history folder could not be read (%s)." % type(exc).__name__}
    names = list(universe) if universe is not None else []
    for s in stored:                       # a file of a ticker no longer kept is listed after the universe
        if s not in names:
            names.append(s)
    rows, newest = [], None
    stored_set = set(stored)
    for s in names[:SHOW_TICKERS]:
        if s not in stored_set:
            rows.append({"symbol": s, "stored": False, "days": 0, "first": None, "last": None,
                         "kept": universe is None or s in universe, "words": "not stored yet"})
            continue
        cov = _file_coverage(vol_cm_store.path_of(s, root)) or {"days": 0, "first": None, "last": None}
        rows.append({"symbol": s, "stored": True, "days": cov.get("days"), "first": cov.get("first"),
                     "last": cov.get("last"), "kept": universe is None or s in universe,
                     "words": cov.get("error")})
    for s in stored:                       # the newest stored day over every file (cached reads)
        cov = _file_coverage(vol_cm_store.path_of(s, root))
        if cov and cov.get("last") and (newest is None or cov["last"] > newest):
            newest = cov["last"]
    return {"folder": folder, "stored": stored, "rows": rows, "more": max(0, len(names) - SHOW_TICKERS),
            "newest_stored": newest, "store_error": None}


# ──────────────────────────────────────── the view ────────────────────────────────────────

def view(now: _dt.datetime | None = None, *, state: dict | None = None, root=None, db=None) -> dict:
    """Everything the tab shows (see ``templates/_cm_history_health.html``). ``state`` defaults
    to the lane's state file, ``db`` to a fresh tst.db session, ``root`` to the option history
    root of this PC."""
    now = _parse_ts(now) if now is not None else _utcnow()
    try:
        st = state if state is not None else cm_history_worker.read_state()
    except Exception as exc:  # noqa: BLE001
        log.debug("cm history health: state file not read (%s)", exc)
        st = None
    if st is not None and not isinstance(st, dict):
        st = None
    st = st or {}
    known = bool(st)
    hb = _parse_ts(st.get("heartbeat"))
    age_s = (now - hb).total_seconds() if hb else None
    stale = known and (age_s is None or age_s > STALE_S)
    raw = str(st.get("state") or "").strip().lower()
    if not known:
        key = "absent"
    elif stale:
        key = "stale"
    else:
        key = raw if raw in cm_history_worker.STATES else "idle"

    pending_days = _int(st.get("pending_days"))
    done_days = _int(st.get("done_days")) or 0
    day = st.get("day")
    if not known:
        detail = "The interpolated history lane has not reported on this server - is the %s task running?" % TASK
    elif stale:
        detail = ("The interpolated history lane last reported %s - is the %s task running?"
                  % (ago_text(age_s) or "long ago", TASK))
    elif key == "working" and day:
        detail = "working on %s" % day + ((" (%d of %d days)" % (min(done_days + 1, pending_days), pending_days))
                                         if pending_days else "")
    elif key == "error":
        why = _words(st.get("last_error")) or _words(st.get("detail")) or "an error"
        detail = "error: %s" % why
    else:
        detail = _words(st.get("detail")) or WORDS.get(key, key)

    universe, uni_error = _universe(db)
    store = _store_part(universe, root)
    universe_n = len(universe) if universe is not None else _int(st.get("universe_n"))
    return {
        "known": known,
        "state": key,
        "word": WORDS.get(key, key),
        "tone": TONES.get(key, "slate"),
        "detail": detail,
        "lane_detail": _words(st.get("detail")),
        "age": ago_text(age_s),
        "stale": stale,
        "day": day if key == "working" else None,
        "done_days": done_days,
        "done_pairs": _int(st.get("done_pairs")),
        "pending_days": pending_days,
        "pending_pairs": _int(st.get("pending_pairs")),
        "universe_n": universe_n,
        "stored_n": len(store["stored"]) if store["folder"] is not None else _int(st.get("stored_n")),
        "last_day": st.get("last_day"),
        "newest_stored": store["newest_stored"],
        "last_done_at": _stamp_words(st.get("last_done_at"), now),
        "last_run_s": st.get("last_run_s"),
        "last_error": _words(st.get("last_error")),
        "tickers": store["rows"],
        "tickers_more": store["more"],
        "folder": store["folder"],
        "store_error": store["store_error"],
        "db_error": uni_error,
        "format": st.get("format"),
        "version": st.get("version"),
        "pid": _int(st.get("pid")),
        "task": TASK,
        "now_et": clock.et_now(now).strftime("%Y-%m-%d %H:%M ET"),
    }


__all__ = ["view", "STALE_S", "TASK", "SHOW_TICKERS"]
