"""The Interpolated history lane (v4.281): keeps ``vol_cm_store`` - the Interpolated surface's
day-by-day history, one Parquet file per ticker - up to date on Hermes.

The user (2026-11-30, hovering a cell of ADBE's Interpolated surface on Hermes): *"it take long
time to load the history"*. The answer is to compute that history AHEAD of the hover: a
SEPARATE always-on process (``deploy/cm_history_worker.py``, task ``TST-CM-History``) that every
``TICK_S`` refreshes the universe (``vol_cm_store.universe``: every active option-basket row and
every member's watchlist), asks the store what is missing (``vol_cm_store.pending``: the converted
sessions of the last ``BACKFILL_DAYS`` that a ticker's file lacks, newest day first, so a hover's
window fills from the recent end), and computes each such day ONCE for all its tickers
(``compute_day`` reads the day file once) and writes every ticker's rows (``write``). A new ticker
is therefore backfilled, and after each night's conversion the new session is added for all.

Nothing here calls Massive: the lane reads the Parquet day files the screener collector converted
(``opt_history``) and the stock closes in ``screener.db``.

A day that cannot be computed (a day file unreadable - ``StoreError`` - or a surface that cannot be
built) is skipped for ``ERROR_RETRY_S`` and the reason kept in ``last_error``; the other days go on.
Anything else (a database down, a bug) puts the lane in ``error`` and it tries again after
``ERROR_RETRY_S``. ``stop()`` ends it between two days.

Status: a state file ``state/cm_history.json`` (``STATE_KEYS``), written at every step and at least
every ``BEAT_S`` while a day is being computed, read by the Hermes tray
(``dashboard_intraday/tray_status.py``) and by Settings -> Data Ingest -> Interpolated history
(``cm_history_health``). Timestamps are ISO with offset. Log lines are ASCII only.
"""
from __future__ import annotations

import datetime as _dt
import json
import logging
import os
import threading
import time
from pathlib import Path

log = logging.getLogger(__name__)

WORKER_VERSION = "1.0"
TICK_S = 60.0                     # one look a minute (a new session arrives once a day)
ERROR_RETRY_S = 300.0             # after an error: again in 5 min (and a day that failed is skipped as long)
BEAT_S = 30.0                     # the heartbeat while a long day is being computed
STATE_PATH = Path(__file__).resolve().parents[2] / "state" / "cm_history.json"
FORMAT_MARK = "format.json"       # in the store's folder: the layout its files were written in
STATES = ("starting", "idle", "working", "error", "stopped")
STATE_KEYS = ("version", "pid", "heartbeat", "state", "detail", "format", "universe_n", "stored_n",
              "pending_days", "pending_pairs", "day", "done_days", "done_pairs", "last_day",
              "last_done_at", "last_run_s", "last_error", "written_by")


def _iso(t: _dt.datetime | None) -> str | None:
    if t is None:
        return None
    if t.tzinfo is None:
        t = t.replace(tzinfo=_dt.timezone.utc)
    return t.isoformat(timespec="seconds")


def _utcnow() -> _dt.datetime:
    return _dt.datetime.now(_dt.timezone.utc)


def _plural(n: int, word: str) -> str:
    return "%d %s%s" % (n, word, "" if n == 1 else "s")


def _ascii(text) -> str:
    return str(text).encode("ascii", "replace").decode("ascii")


class Worker:
    """``run_once()`` = one look (compute everything pending); ``run_forever()`` until ``stop()``.

    ``session_factory`` returns a screener.db session, ``app_session_factory`` a tst.db session
    (each called per look and closed after); ``store`` is ``vol_cm_store`` (a fake in tests);
    ``symbols`` fixes the tickers (a run by hand) instead of the universe; ``now`` / ``sleep``
    are the clock and the wait (tests)."""

    def __init__(self, *, session_factory=None, app_session_factory=None, store=None, state_path=None,
                 now=None, sleep=None, tick_s: float = TICK_S, symbols=None, root=None,
                 days_back: int | None = None, beat_s: float = BEAT_S):
        if store is None:
            from . import vol_cm_store as store  # noqa: PLC0415 - numpy / pyarrow only when the lane runs
        if session_factory is None:
            from ..screener_db import SessionLocal as session_factory  # noqa: PLC0415
        if app_session_factory is None and symbols is None:
            from ..db import SessionLocal as app_session_factory  # noqa: PLC0415
        self.store = store
        self.session_factory = session_factory
        self.app_session_factory = app_session_factory
        self.state_path = Path(state_path) if state_path else STATE_PATH
        self.now = now or _utcnow
        self._stopping = threading.Event()
        self.sleep = sleep or self._stopping.wait
        self.tick_s = float(tick_s)
        self.symbols = sorted({str(s).strip().upper() for s in symbols if str(s).strip()}) if symbols else None
        self.root = root
        self.days_back = int(days_back if days_back is not None else getattr(store, "BACKFILL_DAYS", 400))
        self.beat_s = float(beat_s or 0)
        self._universe: list[str] = []
        self._bad_days: dict[str, float] = {}       # day -> monotonic time it may be tried again
        self._lock = threading.Lock()
        self.fields: dict = dict.fromkeys(STATE_KEYS)
        self.fields.update(version=WORKER_VERSION, pid=os.getpid(), state="starting", detail="starting",
                           format=getattr(store, "FORMAT", None), done_days=0, done_pairs=0,
                           written_by="cm_history_worker")

    # ---- status -------------------------------------------------------------
    def _write_state(self) -> None:
        with self._lock:
            doc = dict(self.fields)
            doc["heartbeat"] = _iso(self.now())
            try:
                self.state_path.parent.mkdir(parents=True, exist_ok=True)
                gi = self.state_path.parent / ".gitignore"
                if self.state_path.parent.name == "state" and not gi.exists():
                    gi.write_text("*\n", encoding="utf-8")
                tmp = self.state_path.with_suffix(".json.tmp")
                tmp.write_text(json.dumps(doc, indent=1, default=str), encoding="utf-8")
                try:
                    os.replace(tmp, self.state_path)
                except PermissionError:               # a reader holds it (Windows): write in place
                    self.state_path.write_text(json.dumps(doc, indent=1, default=str), encoding="utf-8")
            except OSError as exc:                     # the status must never kill the lane
                log.warning("state file %s not written: %s", self.state_path, _ascii(exc))

    def _set(self, **fields) -> None:
        with self._lock:
            self.fields.update(fields)
        self._write_state()

    # ---- the pieces of a look ------------------------------------------------
    def _refresh_universe(self) -> list[str]:
        """The tickers to keep: ``symbols`` when fixed, else the app DB's universe - the last one
        known when the app DB cannot be read (raised only when there is none yet)."""
        if self.symbols is not None:
            return list(self.symbols)
        db = None
        try:
            db = self.app_session_factory()
            self._universe = list(self.store.universe(db))
        except Exception as exc:  # noqa: BLE001
            if not self._universe:
                raise
            log.warning("the member list could not be read (%s: %s); keeping the last %d tickers",
                        type(exc).__name__, _ascii(exc), len(self._universe))
        finally:
            if db is not None:
                try:
                    db.close()
                except Exception:  # noqa: BLE001
                    pass
        return list(self._universe)

    def _stored_n(self) -> int | None:
        try:
            return len(self.store.stored_symbols(self.root))
        except Exception:  # noqa: BLE001
            return None

    def _newest_day(self) -> str | None:
        """The newest converted session (the store's day files), None when unknown."""
        oh = getattr(self.store, "opt_history", None)
        try:
            days = oh.converted_days(self.root) if oh is not None else []
        except Exception:  # noqa: BLE001
            return self.fields.get("last_day")
        return days[-1] if days else None

    def _check_format(self) -> None:
        """A ``FORMAT`` bump makes every ticker computed again: the store's folder carries the
        layout its files were written in; when it differs, the files are dropped."""
        fmt = getattr(self.store, "FORMAT", None)
        root_of = getattr(self.store, "store_root", None)
        if fmt is None or root_of is None:
            return
        try:
            folder = root_of(self.root)
            if folder is None:
                return
            d = Path(folder)
            mark = d / FORMAT_MARK
            old = None
            if mark.is_file():
                try:
                    old = json.loads(mark.read_text(encoding="utf-8")).get("format")
                except (OSError, ValueError, AttributeError):
                    old = None
            if old is not None and old != fmt:
                gone = 0
                for s in self.store.stored_symbols(self.root):
                    gone += bool(self.store.remove(s, self.root))
                log.info("stored history format %s -> %s: %d ticker files dropped, all recomputed", old, fmt, gone)
            if old != fmt:
                d.mkdir(parents=True, exist_ok=True)
                mark.write_text(json.dumps({"format": fmt}), encoding="utf-8")
        except OSError as exc:
            log.warning("the store's format mark could not be checked: %s", _ascii(exc))

    def _beat_while(self, done: threading.Event) -> None:
        while not done.wait(self.beat_s):
            self._write_state()

    # ---- one look ------------------------------------------------------------
    def run_once(self) -> dict:
        """Compute every pending (day, tickers) pair, newest day first. Returns ``{universe,
        pending_days, pending_pairs, done_days, done_pairs, failed_days, error}``."""
        t0 = time.monotonic()
        out = {"universe": 0, "pending_days": 0, "pending_pairs": 0, "done_days": 0, "done_pairs": 0,
               "failed_days": 0, "error": None}
        sdb = None
        try:
            self._check_format()
            uni = self._refresh_universe()
            out["universe"] = len(uni)
            sdb = self.session_factory()
            todo = self.store.pending(sdb, uni, root=self.root, days_back=self.days_back) if uni else []
            mono = time.monotonic()
            todo = [(d, s) for d, s in todo if self._bad_days.get(d, 0) <= mono]
            last_day = self._newest_day()
            stored = self._stored_n()
            if not todo:
                if not uni:
                    detail = "no tickers to keep yet (no active option basket row and no watchlist)"
                else:
                    detail = "up to date - %s stored%s" % (_plural(stored or 0, "ticker"),
                                                          (", newest session %s" % last_day) if last_day else "")
                self._set(state="idle", detail=detail, universe_n=len(uni), stored_n=stored, pending_days=0,
                          pending_pairs=0, day=None, last_day=last_day,
                          last_error=self.fields.get("last_error") if self._bad_days else None)
                return out
            n_days, n_pairs = len(todo), sum(len(syms) for _d, syms in todo)
            out.update(pending_days=n_days, pending_pairs=n_pairs)
            self._set(state="working", universe_n=len(uni), stored_n=stored, pending_days=n_days,
                      pending_pairs=n_pairs, done_days=0, done_pairs=0, last_day=last_day, day=todo[0][0],
                      detail="computing %s for %s (1 of %s)" % (todo[0][0], _plural(len(todo[0][1]), "ticker"),
                                                               _plural(n_days, "day")))
            log.info("%d days to compute (%d ticker-days) for %d tickers", n_days, n_pairs, len(uni))
            last_err = None
            for i, (day, syms) in enumerate(todo):
                if self._stopping.is_set():
                    break
                self._set(day=day, detail="computing %s for %s (%d of %s)"
                          % (day, _plural(len(syms), "ticker"), i + 1, _plural(n_days, "day")))
                done_evt = threading.Event()
                beat = None
                if self.beat_s > 0:
                    beat = threading.Thread(target=self._beat_while, args=(done_evt,), daemon=True)
                    beat.start()
                t_day = time.monotonic()
                try:
                    rows = self.store.compute_day(sdb, day, syms, root=self.root)
                    wrote = 0
                    for s in syms:
                        r = (rows or {}).get(s)
                        if not r:
                            log.warning("%s %s: no rows computed", s, day)
                            continue
                        self.store.write(s, r, root=self.root)
                        wrote += 1
                except Exception as exc:  # noqa: BLE001 - StoreError / SurfaceError: skip the day, go on
                    if not _is_day_error(exc, self.store):
                        raise
                    last_err = "%s: %s" % (day, exc)
                    self._bad_days[day] = time.monotonic() + ERROR_RETRY_S
                    out["failed_days"] += 1
                    log.warning("%s skipped for %d s: %s", day, int(ERROR_RETRY_S), _ascii(exc))
                    self._set(last_error=last_err)
                    continue
                finally:
                    done_evt.set()
                    if beat is not None:
                        beat.join(timeout=1.0)
                self._bad_days.pop(day, None)
                out["done_days"] += 1
                out["done_pairs"] += wrote
                log.info("%s: %d tickers written in %.1f s", day, wrote, time.monotonic() - t_day)
                self._set(done_days=out["done_days"], done_pairs=out["done_pairs"], last_done_at=_iso(self.now()),
                          stored_n=self._stored_n())
            run_s = round(time.monotonic() - t0, 1)
            stopped = self._stopping.is_set()
            stored = self._stored_n()
            detail = ("%s computed (%s) in %.0f s%s - %s stored"
                      % (_plural(out["done_days"], "day"), _plural(out["done_pairs"], "ticker-day"), run_s,
                         (", %s skipped" % _plural(out["failed_days"], "day")) if out["failed_days"] else "",
                         _plural(stored or 0, "ticker")))
            self._set(state="idle", day=None, detail=("stopping - " + detail) if stopped else detail, last_run_s=run_s,
                      stored_n=stored, pending_days=max(0, n_days - out["done_days"]),
                      pending_pairs=max(0, n_pairs - out["done_pairs"]), last_error=last_err)
            return out
        except Exception as exc:  # noqa: BLE001 - the lane stays alive, says why, tries again later
            log.exception("the look failed")
            msg = "%s: %s" % (type(exc).__name__, exc)
            out["error"] = msg
            self._set(state="error", day=None, last_error=msg[:2000],
                      detail="the look failed; again in %d min" % int(ERROR_RETRY_S // 60))
            return out
        finally:
            if sdb is not None:
                try:
                    sdb.close()
                except Exception:  # noqa: BLE001
                    pass

    # ---- the loop -------------------------------------------------------------
    def run_forever(self) -> None:
        log.info("interpolated history worker %s started (tick %.0f s, state %s)", WORKER_VERSION, self.tick_s,
                 self.state_path)
        self._set(state="starting", detail="starting")
        try:
            while not self._stopping.is_set():
                out = self.run_once()
                if self._stopping.is_set():
                    break
                self.sleep(ERROR_RETRY_S if out.get("error") else self.tick_s)
        finally:
            self._set(state="stopped", day=None, detail="stopped")
            log.info("interpolated history worker stopped")

    def stop(self) -> None:
        self._stopping.set()


def _is_day_error(exc: Exception, store) -> bool:
    """A day that cannot be computed (the store's ``StoreError`` or the surface's ``SurfaceError``):
    the day is skipped, the lane goes on."""
    kinds = []
    se = getattr(store, "StoreError", None)
    if isinstance(se, type):
        kinds.append(se)
    try:
        from .vol_surface import SurfaceError  # noqa: PLC0415
        kinds.append(SurfaceError)
    except Exception:  # noqa: BLE001
        pass
    return bool(kinds) and isinstance(exc, tuple(kinds))


def read_state(path=None) -> dict | None:
    """The state file as a dict, or None when there is none / it cannot be read."""
    p = Path(path) if path else STATE_PATH
    try:
        doc = json.loads(p.read_text(encoding="utf-8"))
    except (OSError, ValueError):
        return None
    return doc if isinstance(doc, dict) else None


__all__ = ["Worker", "WORKER_VERSION", "STATE_PATH", "STATES", "STATE_KEYS", "TICK_S", "ERROR_RETRY_S", "read_state"]
