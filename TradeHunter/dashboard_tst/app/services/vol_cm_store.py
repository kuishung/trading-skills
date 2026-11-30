"""The STORED interpolated history (v4.281) - the phase-2 constant-maturity history per ticker.

The user (2026-11-30, hovering a cell of ADBE's Interpolated surface on Hermes): *"it take long
time to load the history"*. A cell's history (``vol_cm_series``) is rebuilt on demand from the
whole-market day files, and the first look at a stock scans every day file of the window (~250
files, ~1.3 GB on Hermes's virtual disk) to pull out that one root. This module keeps the
answer: for every ticker a member studies (the option baskets and the watchlists), every
session's interpolated IV at EVERY cell of the Interpolated grid - the ``vol_cm.HORIZONS`` x
``vol_cm.MONEYNESS`` x the four sides (out of the money / calls / puts / call-put average) -
in ONE Parquet file per ticker, ``<option history root>/cm/<SYM>.parquet`` (stored history ->
Parquet, per the carve-out; the live surface never reads the day files through this). A hover
then reads the stored rows at once, and the Interpolated tab tints each tile by where its IV
sits in the cell's OWN past window (the listed tab's rule) instead of among the other cells.

Who writes it: the Hermes lane ``deploy/cm_history_worker.py`` (task ``TST-CM-History``,
``app/services/cm_history_worker.py``): after each day file is converted it computes that day
for every ticker of the universe, and backfills ``BACKFILL_DAYS`` for a ticker that is new.
One read of a day file covers all tickers (``compute_day``), so a year's backfill costs one
scan of the window in all, not one per ticker. Nothing here calls Massive.

The arithmetic is the on-demand series' own: that day's listed contracts solved to IVs from
their closes (``vol_history.implied_vols_fast``), ``vol_surface.build`` on the whole chain of
the day, then ``vol_cm_point.point`` at each cell - the same function the hover's series calls
(``vol_cm_series.day_point``), on the same grid; the stored row has the series row's shape
(``vol_cm_series.point_row``), so a series read from the store is the series computed live.

Columns (one row per session x horizon x moneyness x side): ``on`` (YYYY-MM-DD), ``h`` (days),
``m`` (moneyness), ``side``, ``spot``, ``K`` (spot x m), ``iv`` (PERCENT, null = none that day,
``why`` says why), ``price`` (the model price), ``n`` (contracts in the grid), ``exact``, the
time legs ``lo_date lo_dte lo_iv hi_date hi_dte hi_iv w`` and the strike legs ``k_lo k_lo_iv
k_lo_lo_iv k_lo_hi_iv k_hi k_hi_iv k_hi_lo_iv k_hi_hi_iv wk`` (all null for an exact or empty
cell). ``FORMAT`` is the layout: a bump makes the lane compute every ticker again.
"""
from __future__ import annotations

import datetime as _dt
import logging
import os
import threading
import time
from pathlib import Path

import numpy as np

from . import opt_history, vol_cm, vol_cm_point, vol_history, vol_surface
from .opt_constants import RISK_FREE
from .vol_surface import SurfaceError

FORMAT = 1
SUBDIR = "cm"
SIDES = ("otm", "call", "put", "mid")
HORIZONS = tuple(int(h) for h in vol_cm.HORIZONS)
LEVELS = tuple(float(m) for m in vol_cm.MONEYNESS)
BACKFILL_DAYS = 400             # calendar days of history kept per ticker (the 365-day window + margin)
KEEP_DAYS = 1500                # rows older than this (from the newest stored day) are thinned on write
K_MARGIN = 0.15                 # strikes read: the moneyness range widened by this fraction of the price
COMPRESSION = "zstd"
REPLACE_TRIES, REPLACE_WAIT_S = 24, 0.5     # os.replace retried for 12 s: Resilio Sync may hold the file it just saw change
CACHE_N = 8                     # ticker tables kept in memory (~20 MB each at a year; dropped when the file changes)
_EPOCH = _dt.date(1970, 1, 1)
_LOCK = threading.Lock()
_CACHE: dict = {}               # path -> (mtime, size, table)
log = logging.getLogger(__name__)

COLUMNS = ("on", "h", "m", "side", "spot", "K", "iv", "price", "n", "exact", "why",
           "lo_date", "lo_dte", "lo_iv", "hi_date", "hi_dte", "hi_iv", "w",
           "k_lo", "k_lo_iv", "k_lo_lo_iv", "k_lo_hi_iv", "k_hi", "k_hi_iv", "k_hi_lo_iv", "k_hi_hi_iv", "wk")


class StoreError(Exception):
    """A stored-history file that cannot be read or written (plain words)."""


# ───────────────────────────────────────── where ─────────────────────────────────────────

def store_root(root=None) -> Path:
    """The folder of the per-ticker files: ``<option history root>/cm``."""
    return opt_history._root(root) / SUBDIR  # noqa: SLF001 - the module's own root resolver


def path_of(symbol, root=None) -> Path:
    return store_root(root) / ("%s.parquet" % _sym(symbol))


def _sym(symbol) -> str:
    return vol_surface._sym(symbol)  # noqa: SLF001


def _pa():
    import pyarrow as pa  # noqa: PLC0415
    import pyarrow.compute as pc  # noqa: PLC0415
    import pyarrow.parquet as pq  # noqa: PLC0415

    return pa, pc, pq


def _schema():
    pa, _pc, _pq = _pa()
    return pa.schema([("on", pa.string()), ("h", pa.int32()), ("m", pa.float64()), ("side", pa.string()),
                      ("spot", pa.float64()), ("K", pa.float64()), ("iv", pa.float64()), ("price", pa.float64()),
                      ("n", pa.int32()), ("exact", pa.bool_()), ("why", pa.string()),
                      ("lo_date", pa.string()), ("lo_dte", pa.int32()), ("lo_iv", pa.float64()),
                      ("hi_date", pa.string()), ("hi_dte", pa.int32()), ("hi_iv", pa.float64()), ("w", pa.float64()),
                      ("k_lo", pa.float64()), ("k_lo_iv", pa.float64()), ("k_lo_lo_iv", pa.float64()),
                      ("k_lo_hi_iv", pa.float64()), ("k_hi", pa.float64()), ("k_hi_iv", pa.float64()),
                      ("k_hi_lo_iv", pa.float64()), ("k_hi_hi_iv", pa.float64()), ("wk", pa.float64())])


def is_cell(h, m, side) -> bool:
    """Is (h, m, side) a cell the store keeps (a grid horizon, a grid moneyness level, a side)?"""
    try:
        hh, mm = int(h), float(m)
    except (TypeError, ValueError):
        return False
    return hh in HORIZONS and any(abs(mm - lv) < 1e-9 for lv in LEVELS) and str(side or "otm") in SIDES


# ─────────────────────────────────── the universe ───────────────────────────────────

def universe(db) -> list[str]:
    """The tickers the lane keeps: every ACTIVE option-basket row (any member, the system) and
    every member's watchlist symbol, as the surface's symbols, sorted. ``db`` = the app DB."""
    from ..models import OptionBasket, UserWatchlist  # noqa: PLC0415

    out = set()
    for (s,) in db.query(OptionBasket.symbol).filter(OptionBasket.active.is_(True)).all():
        if _sym(s):
            out.add(_sym(s))
    for (s,) in db.query(UserWatchlist.symbol).all():
        if _sym(s):
            out.add(_sym(s))
    return sorted(out)


# ──────────────────────────────────── one day, all tickers ────────────────────────────────────

def _day_arrays(day: str, roots: list[str], root=None) -> dict[str, dict]:
    """The day file read ONCE for every root wanted: ``{root: {expiry (days since 1970), strike,
    call, close}}`` (contracts with a close and an expiry after the day). Missing day file: {}."""
    pa, pc, pq = _pa()
    p = opt_history.day_path(day, opt_history._root(root))  # noqa: SLF001
    if not p.is_file() or not roots:
        return {}
    try:
        tbl = pq.read_table(str(p), columns=["root", "expiry", "right", "strike", "close"],
                            filters=[("root", "in", sorted({str(r).upper() for r in roots}))])
    except Exception as exc:  # noqa: BLE001
        raise StoreError("the day file %s cannot be read (%s: %s)" % (p.name, type(exc).__name__, str(exc)[:200])) from None
    if tbl.num_rows == 0:
        return {}
    dn = (_dt.date.fromisoformat(day) - _EPOCH).days
    rt = np.array(tbl["root"].to_pylist(), dtype=object)
    ex = pc.cast(tbl["expiry"], pa.int32()).to_numpy().astype(np.int64)
    strike = tbl["strike"].to_numpy(zero_copy_only=False).astype(np.float64)
    call = np.array(pc.equal(tbl["right"], "C").to_numpy(zero_copy_only=False), dtype=bool)
    close = tbl["close"].to_numpy(zero_copy_only=False).astype(np.float64)
    keep = (ex > dn) & (close > 0)
    out = {}
    for r in np.unique(rt[keep]):
        sel = keep & (rt == r)
        out[str(r)] = {"expiry": ex[sel], "strike": strike[sel], "call": call[sel], "close": close[sel]}
    return out


def _snapshot_spot(symbol, day, root=None):
    """The stock price the closing snapshot of ``day`` carried (``opt_snapshot``), when the screener
    DB has no unadjusted close for the day (a PC whose stock lane has not filed it); None otherwise."""
    try:
        from . import opt_snapshot  # noqa: PLC0415

        tbl = opt_snapshot.chain(symbol, day, columns=["spot"])
    except Exception:  # noqa: BLE001 - a fallback only
        return None
    if tbl is None or tbl.num_rows == 0:
        return None
    for v in tbl["spot"].to_pylist():
        f = _f(v)
        if f is not None and f > 0:
            return f
    return None


def _grid(d: _dt.date, spot: float, a: dict, side: str, r: float) -> dict | None:
    """One ticker-day's listed grid for ``side``: every contract whose strike is within the
    moneyness range (widened by ``K_MARGIN``) and whose expiry is at least ``MIN_LEG_DTE`` and at
    most ``dte_cap(max horizon)`` days out, closes solved to IVs, built with no common-strikes cut."""
    from .vol_cm_series import dte_cap  # noqa: PLC0415

    dn = (d - _EPOCH).days
    dte = a["expiry"] - dn
    lo_k, hi_k = spot * (min(LEVELS) - K_MARGIN), spot * (max(LEVELS) + K_MARGIN)
    sel = (dte >= vol_cm.MIN_LEG_DTE) & (dte <= dte_cap(max(HORIZONS))) & (a["strike"] >= lo_k) & (a["strike"] <= hi_k)
    if not sel.any():
        return None
    ex, Ks, call, close = a["expiry"][sel], a["strike"][sel], a["call"][sel], a["close"][sel]
    T = (ex - dn) / 365.0
    iv = vol_history.implied_vols_fast(close, np.full(close.shape, float(spot)), Ks, T, call, r)
    rows = [{"expiry": _EPOCH + _dt.timedelta(days=int(e)), "right": "C" if c else "P", "strike": float(kk),
             "iv": (None if v != v else float(v))}
            for e, kk, c, v in zip(ex.tolist(), Ks.tolist(), call.tolist(), iv.tolist())]
    o = vol_surface.norm_options(side, 0, 0, "all")
    try:
        grid = vol_surface.build(rows, spot, d, common=False, **o)
    except SurfaceError:
        return None
    return grid if grid.get("n_cells") else None


def compute_day(sdb, day, symbols, *, root=None, r: float = RISK_FREE, roots: dict | None = None) -> dict[str, list[dict]]:
    """Every cell of every ticker in ``symbols`` for ``day``: ``{symbol: [row, ...]}`` (a row per
    horizon x level x side, ``vol_cm_series.point_row``'s shape plus ``h``, ``m``, ``side``). The
    day file is read ONCE for all the roots. A ticker with no stock close on file or no option
    root (an index) gets rows with ``why`` set, so the day counts as done for it. ``roots``: a
    ``{symbol: option root}`` map already known (else looked up)."""
    from .vol_cm_series import point_row  # noqa: PLC0415

    day = str(day)[:10]
    d = _dt.date.fromisoformat(day)
    syms = [s for s in (_sym(x) for x in symbols) if s]
    rmap = dict(roots or {})
    for s in syms:
        if s not in rmap:
            rmap[s] = vol_surface.option_root_of(sdb, s)
    arrays = _day_arrays(day, [v for v in rmap.values() if v], root)
    out = {}
    for s in syms:
        spot = vol_surface.raw_closes(sdb, s, [day]).get(day)
        if spot is None:
            spot = _snapshot_spot(s, day, root)
        a = arrays.get(rmap.get(s) or "")
        rows = []
        if rmap.get(s) is None:
            why_all = "no option root (an index)"
        elif spot is None or spot <= 0:
            why_all = "no stock close on file"
        elif a is None or a["close"].size == 0:
            why_all = "no trade"
        else:
            why_all = None
        for side in SIDES:
            grid = _grid(d, spot, a, side, r) if why_all is None else None
            n = int(len(grid.get("strikes") or ()) * len(grid.get("expiries") or ())) if grid else 0
            for h in HORIZONS:
                for m in LEVELS:
                    K = round(float(spot) * m, 2) if spot else None
                    if grid is None:
                        row = point_row(d, spot, K, h, None, why_all or "no contract near the level traded", r)
                    else:
                        try:
                            pt, why = vol_cm_point.point(grid, h, m=m, r=r), None
                        except (SurfaceError, ValueError) as exc:
                            pt, why = None, str(exc)
                        row = point_row(d, spot, K, h, pt, why, r)
                        if pt is not None and not row.get("n"):
                            row["n"] = n
                    row.update({"h": int(h), "m": float(m), "side": side})
                    rows.append(row)
        out[s] = rows
    return out


# ─────────────────────────────────────── the files ───────────────────────────────────────

def _flat(row: dict) -> dict:
    lo, hi, kl, kh = row.get("lo") or {}, row.get("hi") or {}, row.get("k_lo") or {}, row.get("k_hi") or {}
    return {"on": row["on"], "h": int(row["h"]), "m": float(row["m"]), "side": str(row["side"]),
            "spot": _f(row.get("spot")), "K": _f(row.get("K")), "iv": _f(row.get("iv")), "price": _f(row.get("price")),
            "n": int(row.get("n") or 0), "exact": bool(row.get("exact")), "why": row.get("why"),
            "lo_date": _s(lo.get("date")), "lo_dte": _i(lo.get("dte")), "lo_iv": _f(lo.get("iv")),
            "hi_date": _s(hi.get("date")), "hi_dte": _i(hi.get("dte")), "hi_iv": _f(hi.get("iv")), "w": _f(row.get("w")),
            "k_lo": _f(kl.get("strike")), "k_lo_iv": _f(kl.get("iv")), "k_lo_lo_iv": _f(kl.get("lo_iv")),
            "k_lo_hi_iv": _f(kl.get("hi_iv")), "k_hi": _f(kh.get("strike")), "k_hi_iv": _f(kh.get("iv")),
            "k_hi_lo_iv": _f(kh.get("lo_iv")), "k_hi_hi_iv": _f(kh.get("hi_iv")), "wk": _f(row.get("wk"))}


def unflat(rec: dict) -> dict:
    """A stored record back into the series row (``vol_cm_series.point_row``'s shape + h, m, side)."""
    has_t = rec.get("lo_date") is not None
    has_k = rec.get("k_lo") is not None
    return {"on": rec["on"], "h": int(rec["h"]), "m": float(rec["m"]), "side": rec["side"],
            "spot": rec.get("spot"), "K": rec.get("K"), "iv": rec.get("iv"),
            "lo": {"date": rec["lo_date"], "dte": rec.get("lo_dte"), "iv": rec.get("lo_iv")} if has_t else None,
            "hi": {"date": rec["hi_date"], "dte": rec.get("hi_dte"), "iv": rec.get("hi_iv")} if has_t else None,
            "w": rec.get("w") if has_t else None,
            "k_lo": {"strike": rec["k_lo"], "iv": rec.get("k_lo_iv"), "lo_iv": rec.get("k_lo_lo_iv"), "hi_iv": rec.get("k_lo_hi_iv")} if has_k else None,
            "k_hi": {"strike": rec["k_hi"], "iv": rec.get("k_hi_iv"), "lo_iv": rec.get("k_hi_lo_iv"), "hi_iv": rec.get("k_hi_hi_iv")} if has_k else None,
            "wk": rec.get("wk") if has_k else None,
            "price": rec.get("price"), "n": int(rec.get("n") or 0), "why": rec.get("why"), "exact": bool(rec.get("exact"))}


def _f(v):
    try:
        f = float(v)
    except (TypeError, ValueError):
        return None
    return f if f == f else None


def _i(v):
    try:
        return int(v)
    except (TypeError, ValueError):
        return None


def _s(v):
    return None if v is None else str(v)[:10]


def _table(symbol, root=None):
    """The ticker's stored table (pyarrow), None when there is no file. Cached until the file changes."""
    pa, _pc, pq = _pa()
    p = path_of(symbol, root)
    try:
        st = p.stat()
    except OSError:
        return None
    key = str(p)
    with _LOCK:
        hit = _CACHE.get(key)
        if hit and hit[0] == st.st_mtime_ns and hit[1] == st.st_size:
            return hit[2]
    try:
        tbl = pq.read_table(str(p))
    except Exception as exc:  # noqa: BLE001
        raise StoreError("the stored history %s cannot be read (%s: %s)" % (p.name, type(exc).__name__, str(exc)[:200])) from None
    with _LOCK:
        _CACHE[key] = (st.st_mtime_ns, st.st_size, tbl)
        while len(_CACHE) > CACHE_N:
            _CACHE.pop(next(iter(_CACHE)))
    return tbl


def clear_cache() -> None:
    with _LOCK:
        _CACHE.clear()


def _cols(symbol, cols, root=None):
    """A few columns of the ticker's file read straight from disk (no table cache: the lane's
    ``pending`` look asks for every ticker every minute); None when there is no file."""
    pa, _pc, pq = _pa()
    p = path_of(symbol, root)
    if not p.is_file():
        return None
    try:
        return pq.read_table(str(p), columns=list(cols))
    except Exception as exc:  # noqa: BLE001
        raise StoreError("the stored history %s cannot be read (%s: %s)" % (p.name, type(exc).__name__, str(exc)[:200])) from None


def days_stored(symbol, root=None) -> list[str]:
    """The sessions the ticker's file holds, oldest first ([] when there is none)."""
    pa, pc, _pq = _pa()
    tbl = _cols(symbol, ("on",), root)
    if tbl is None or tbl.num_rows == 0:
        return []
    return sorted(set(pc.unique(tbl["on"]).to_pylist()))


def coverage(symbol, root=None) -> dict:
    """``{days, first, last, rows}`` of the ticker's file (days 0 when there is none)."""
    tbl = _cols(symbol, ("on",), root)
    ds = sorted(set(tbl["on"].to_pylist())) if tbl is not None and tbl.num_rows else []
    return {"days": len(ds), "first": ds[0] if ds else None, "last": ds[-1] if ds else None,
            "rows": int(tbl.num_rows) if tbl is not None else 0}


def write(symbol, rows, *, root=None, sleep=time.sleep) -> dict:
    """Add ``rows`` (``compute_day``'s rows, any days) to the ticker's file: a day already there is
    REPLACED, rows older than ``KEEP_DAYS`` before the newest day are thinned, the file is written
    whole (temp + replace). ``{days, rows, path}``."""
    pa, pc, pq = _pa()
    sym = _sym(symbol)
    if not sym:
        raise ValueError("a symbol is needed")
    recs = [_flat(r) for r in rows or ()]
    schema = _schema()
    new = pa.Table.from_pylist(recs, schema=schema) if recs else pa.Table.from_pylist([], schema=schema)
    old = _table(sym, root)
    if old is not None and old.num_rows:
        if old.schema != schema:
            old = old.cast(schema)
        days_new = set(r["on"] for r in recs)
        if days_new:
            old = old.filter(pc.invert(pc.is_in(old["on"], value_set=pa.array(sorted(days_new), pa.string()))))
        tbl = pa.concat_tables([old, new]) if new.num_rows else old
    else:
        tbl = new
    if tbl.num_rows:
        newest = max(pc.unique(tbl["on"]).to_pylist())
        cut = (_dt.date.fromisoformat(newest) - _dt.timedelta(days=KEEP_DAYS)).isoformat()
        tbl = tbl.filter(pc.greater_equal(tbl["on"], cut))
        tbl = tbl.sort_by([("on", "ascending"), ("side", "ascending"), ("h", "ascending"), ("m", "ascending")])
    p = path_of(sym, root)
    p.parent.mkdir(parents=True, exist_ok=True)
    tmp = p.with_name(p.name + ".tmp")
    try:
        pq.write_table(tbl, str(tmp), compression=COMPRESSION)
        for n in range(REPLACE_TRIES):
            try:
                os.replace(tmp, p)
                break
            except PermissionError:
                if n + 1 >= REPLACE_TRIES:
                    raise
                sleep(REPLACE_WAIT_S)
    except Exception as exc:  # noqa: BLE001
        try:
            tmp.unlink()
        except OSError:
            pass
        raise StoreError("the stored history %s cannot be written (%s: %s)" % (p.name, type(exc).__name__, str(exc)[:200])) from None
    with _LOCK:
        _CACHE.pop(str(p), None)
    ds = sorted(set(pc.unique(tbl["on"]).to_pylist())) if tbl.num_rows else []
    return {"days": len(ds), "rows": int(tbl.num_rows), "path": str(p)}


def remove(symbol, root=None) -> bool:
    """Drop the ticker's file (a FORMAT bump, or a ticker gone from the universe for good)."""
    p = path_of(symbol, root)
    with _LOCK:
        _CACHE.pop(str(p), None)
    try:
        p.unlink()
        return True
    except OSError:
        return False


def stored_symbols(root=None) -> list[str]:
    """The tickers with a file, sorted."""
    d = store_root(root)
    if not d.is_dir():
        return []
    return sorted(p.stem.upper() for p in d.glob("*.parquet"))


# ────────────────────────────────────────── reads ──────────────────────────────────────────

def read(symbol, *, h, m, side="otm", start=None, end=None, root=None) -> list[dict] | None:
    """The stored rows of ONE cell, newest first, for the sessions ``start`` < on <= ``end``
    (dates, either None): None when the ticker has no file, [] when the file has none for it."""
    pa, pc, _pq = _pa()
    tbl = _table(symbol, root)
    if tbl is None:
        return None
    if tbl.num_rows == 0 or not is_cell(h, m, side):
        return []
    mm = next(lv for lv in LEVELS if abs(float(m) - lv) < 1e-9)
    mask = pc.and_(pc.and_(pc.equal(tbl["h"], int(h)), pc.equal(tbl["side"], str(side or "otm"))),
                   pc.less(pc.abs(pc.subtract(tbl["m"], mm)), 1e-9))
    if start is not None:
        mask = pc.and_(mask, pc.greater(tbl["on"], str(start)[:10]))
    if end is not None:
        mask = pc.and_(mask, pc.less_equal(tbl["on"], str(end)[:10]))
    sub = tbl.filter(mask)
    recs = sub.to_pylist()
    recs.sort(key=lambda r: r["on"], reverse=True)
    return [unflat(r) for r in recs]


def ranks(symbol, *, day, window_days, side="otm", root=None, values=None) -> dict | None:
    """v4.281 - the tiles' own-history rank: for the surface shown on ``day`` (``YYYY-MM-DD``),
    each cell's position of ITS value within the cell's own past ``window_days`` calendar days
    up to that day (the listed tab's arithmetic: 0 = at its lowest, 1 = at its highest, over
    the stored sessions with a value, at least ``vol_history.MIN_HISTORY`` of them): ``{cells:
    {(h, m): {rank, lo, hi, n, pct, iv}}, day, window_days, first, last}``. ``values``
    (``{(h, m): iv percent}``) = the surface's own figures to rank (the LATEST pass is not in
    the store until its day file arrives the next morning; a past day's figure is the stored
    one anyway) - without it the stored value on ``day`` is ranked, and the day must be
    stored. None when the ticker has no file or nothing is stored in the window. A cell with
    too few sessions, or no figure to rank, is left out."""
    pa, pc, _pq = _pa()
    tbl = _table(symbol, root)
    if tbl is None or tbl.num_rows == 0:
        return None
    day = str(day)[:10]
    start = (_dt.date.fromisoformat(day) - _dt.timedelta(days=int(window_days))).isoformat()
    mask = pc.and_(pc.and_(pc.equal(tbl["side"], str(side or "otm")), pc.greater(tbl["on"], start)),
                   pc.less_equal(tbl["on"], day))
    sub = tbl.filter(mask).select(["on", "h", "m", "iv"])
    if sub.num_rows == 0:
        return None
    on = np.array(sub["on"].to_pylist(), dtype=object)
    if values is None and not (on == day).any():
        return None
    hs = sub["h"].to_numpy().astype(np.int64)
    ms = sub["m"].to_numpy().astype(np.float64)
    iv = sub["iv"].to_numpy(zero_copy_only=False).astype(np.float64)
    min_days = int(getattr(vol_history, "MIN_HISTORY", 10) or 10)
    given = {(int(k[0]), round(float(k[1]), 4)): _f(v) for k, v in (values or {}).items()}
    cells = {}
    for h in HORIZONS:
        for m in LEVELS:
            sel = (hs == h) & (np.abs(ms - m) < 1e-9) & (iv == iv)
            if not sel.any():
                continue
            vals, ds = iv[sel], on[sel]
            if values is not None:
                cur = given.get((int(h), round(m, 4)))
            else:
                today = vals[ds == day]
                cur = float(today[0]) if today.size else None
            if cur is None or vals.size < min_days:
                continue
            lo, hi = float(vals.min()), float(vals.max())
            cells[(h, m)] = {"rank": round(max(0.0, min(1.0, (cur - lo) / (hi - lo))), 4) if hi > lo else None,
                             "lo": round(lo, 4), "hi": round(hi, 4), "n": int(vals.size),
                             "pct": round(float((vals < cur).sum()) / vals.size, 4), "iv": round(float(cur), 4)}
    return {"cells": cells, "day": day, "window_days": int(window_days),
            "first": str(on.min()), "last": str(on.max()), "sessions": int(len(set(on.tolist()))),
            "need": min_days}


# ───────────────────────────────────── what is left to do ─────────────────────────────────────

RETRY_RECENT = 3                # a stored day with NO value among the newest this many sessions is computed again


def day_flags(symbol, root=None) -> dict[str, bool]:
    """``{day: has any value}`` of the ticker's file ({} when there is none)."""
    tbl = _cols(symbol, ("on", "iv"), root)
    if tbl is None or tbl.num_rows == 0:
        return {}
    on = tbl["on"].to_pylist()
    iv = tbl["iv"].to_pylist()
    out: dict[str, bool] = {}
    for d, v in zip(on, iv):
        out[d] = out.get(d, False) or (v is not None)
    return out


def pending(sdb, symbols, *, root=None, days_back: int = BACKFILL_DAYS, newest_first: bool = True) -> list[tuple[str, list[str]]]:
    """The (day, [symbols]) pairs still to compute: for each converted session of the last
    ``days_back`` calendar days, the tickers whose file lacks it - or holds it with NO value at
    all while it is one of the newest ``RETRY_RECENT`` sessions (the stock close is filed by the
    collector's stock lane around 20:00 ET; a day computed before that has "no stock close on
    file" everywhere and is computed again, until it is old enough to be taken as truly empty).
    ``sdb`` is unused for now (the closes are read at compute time) but kept so a caller can
    pass what it has. Newest day first, so a hover's window fills from the recent end."""
    days = opt_history.converted_days(root)            # oldest first
    if not days:
        return []
    newest = _dt.date.fromisoformat(days[-1])
    cut = (newest - _dt.timedelta(days=int(days_back))).isoformat()
    want = [d for d in days if d > cut]
    recent = set(days[-RETRY_RECENT:])
    have = {}
    for s in (_sym(x) for x in symbols):
        if s:
            flags = day_flags(s, root)
            have[s] = {d for d, ok in flags.items() if ok or d not in recent}
    out = []
    for d in (reversed(want) if newest_first else want):
        todo = [s for s, ds in have.items() if d not in ds]
        if todo:
            out.append((d, todo))
    return out


def dnum(day: str) -> int:
    return (_dt.date.fromisoformat(str(day)[:10]) - _EPOCH).days


__all__ = ["FORMAT", "SUBDIR", "SIDES", "HORIZONS", "LEVELS", "BACKFILL_DAYS", "KEEP_DAYS", "RETRY_RECENT", "COLUMNS",
           "StoreError", "store_root", "path_of", "is_cell", "universe", "compute_day", "write", "remove", "read", "ranks",
           "pending", "coverage", "days_stored", "day_flags", "stored_symbols", "unflat", "clear_cache"]
