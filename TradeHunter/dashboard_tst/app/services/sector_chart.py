"""Sector Rotation -> the "Sector Chart" tab (v4.250).

The user (2026-11-09): *"I want a chart on top that will show all the ETF chart with ticker box
when tick the historical data of the etf will be shown in the chart. Then below the chart is a
table that show all the ETF performance with option to compare it as follow 1d..10d, 1w..10w,
1m..6m with a small chart on the table also. With the ETF selected on the 3rd table below it
will list the tickers ... with sector and industry ... and the performance."*

Three products, one live source for prices (Yahoo daily closes through ``services.prices``,
the chart's own path and cache; never parquet - a live view):

* ``etf_table()`` - every ETF (the 11 SPDR sectors + SPY/QQQ): its daily closes for the top
  chart, its return over each of the 26 periods and the closes tail the row's sparkline is
  drawn from.
* ``holdings_table(etf)`` - what the picked fund holds (``services.etf_holdings``, the
  issuer's own book with weights), each holding with its Finviz sector + industry and its
  returns over the same 26 periods from its own daily closes. Returns are computed for the
  heaviest ``RETURN_CAP`` holdings (SPY holds ~500; the tail would cost a minute cold).
* The sector/industry map is built once from the 11 Finviz sector screens
  (``services.industry``), in a background thread the first time, so a cold request never
  waits on ~30 s of scraping - the rows come back with the map's state and the page re-asks.

A "period" is counted in TRADING DAYS: 1d-10d = 1..10 sessions, 1w-10w = 5 sessions each,
1m-6m = 21 sessions each. The return is close[-1] / close[-1-n] - 1.
"""
from __future__ import annotations

import threading
import time
from concurrent.futures import ThreadPoolExecutor

from .etf import ETF_FULL_NAMES, ETF_UNIVERSE, INDEX_ETFS

# ── the periods ─────────────────────────────────────────────────────────────
PERIODS: list[tuple[str, int, str]] = (
    [(f"{n}d", n, "days") for n in range(1, 11)]
    + [(f"{n}w", 5 * n, "weeks") for n in range(1, 11)]
    + [(f"{n}m", 21 * n, "months") for n in range(1, 7)]
)
PERIOD_DAYS = {k: n for k, n, _ in PERIODS}
DEFAULT_PERIOD = "1m"
DEFAULT_GROUP = "months"     # the columns both tables open on: days | weeks | months (v4.251)
MAX_DAYS = max(PERIOD_DAYS.values())          # 126 - the sparkline tail is MAX_DAYS + 1 closes

# one colour per ETF, shared by the tick boxes, the chart lines and the table rows
ETF_COLORS = {
    "XLK": "#38bdf8", "XLF": "#34d399", "XLE": "#f59e0b", "XLV": "#fb7185", "XLI": "#a78bfa",
    "XLY": "#f472b6", "XLP": "#4ade80", "XLU": "#facc15", "XLB": "#fb923c", "XLRE": "#2dd4bf",
    "XLC": "#818cf8", "SPY": "#e2e8f0", "QQQ": "#94a3b8",
}
ETFS: list[tuple[str, str]] = list(ETF_UNIVERSE) + list(INDEX_ETFS)
ETF_SYMBOLS = [s for s, _ in ETFS]

# ── the industry ETFs - a SECOND, SEPARATE list for the Multi Chart (v4.315) ─────────────────
# The user (2026-12-08): "in the multi chart the fund i need to be able to select other ETF such as SOXX, can you
# list the major ETFs by industry. Separate it from the original list". The major industry funds, grouped by the
# sector they belong to; (symbol, short name, group, issuer's full name). They are OFFERED on the Multi Chart's Funds
# picker only - never added to ETFS / ETF_SYMBOLS, which drive the Sector Chart, its performance table, the holdings
# and the RRG (an industry fund there would be a 12th "sector"). A new member sees the sector set ticked and none of
# these; ticking one is the member's own choice, saved with the rest.
INDUSTRY_ETFS: list[tuple[str, str, str, str]] = [
    # Technology
    ("SOXX", "Semiconductors", "Technology", "iShares Semiconductor ETF"),
    ("SMH", "Semiconductors (VanEck)", "Technology", "VanEck Semiconductor ETF"),
    ("IGV", "Software", "Technology", "iShares Expanded Tech-Software Sector ETF"),
    ("SKYY", "Cloud computing", "Technology", "First Trust Cloud Computing ETF"),
    ("CIBR", "Cybersecurity", "Technology", "First Trust NASDAQ Cybersecurity ETF"),
    ("FDN", "Internet", "Technology", "First Trust Dow Jones Internet Index Fund"),
    ("BOTZ", "Robotics & AI", "Technology", "Global X Robotics & Artificial Intelligence ETF"),
    # Health Care
    ("XBI", "Biotech (equal weight)", "Health Care", "SPDR S&P Biotech ETF"),
    ("IBB", "Biotech", "Health Care", "iShares Biotechnology ETF"),
    ("IHI", "Medical devices", "Health Care", "iShares U.S. Medical Devices ETF"),
    ("XPH", "Pharmaceuticals", "Health Care", "SPDR S&P Pharmaceuticals ETF"),
    ("IHF", "Health care providers", "Health Care", "iShares U.S. Healthcare Providers ETF"),
    # Financials
    ("KBE", "Banks", "Financials", "SPDR S&P Bank ETF"),
    ("KRE", "Regional banks", "Financials", "SPDR S&P Regional Banking ETF"),
    ("KIE", "Insurance", "Financials", "SPDR S&P Insurance ETF"),
    ("IAI", "Brokers & exchanges", "Financials", "iShares U.S. Broker-Dealers & Securities Exchanges ETF"),
    # Consumer
    ("XRT", "Retail", "Consumer", "SPDR S&P Retail ETF"),
    ("XHB", "Homebuilders", "Consumer", "SPDR S&P Homebuilders ETF"),
    ("ITB", "Home construction", "Consumer", "iShares U.S. Home Construction ETF"),
    ("PEJ", "Leisure & entertainment", "Consumer", "Invesco Leisure and Entertainment ETF"),
    # Industrials
    ("ITA", "Aerospace & defense", "Industrials", "iShares U.S. Aerospace & Defense ETF"),
    ("IYT", "Transportation", "Industrials", "iShares U.S. Transportation ETF"),
    ("JETS", "Airlines", "Industrials", "U.S. Global Jets ETF"),
    ("PAVE", "Infrastructure", "Industrials", "Global X U.S. Infrastructure Development ETF"),
    # Energy
    ("XOP", "Oil & gas E&P", "Energy", "SPDR S&P Oil & Gas Exploration & Production ETF"),
    ("OIH", "Oil services", "Energy", "VanEck Oil Services ETF"),
    ("TAN", "Solar", "Energy", "Invesco Solar ETF"),
    ("ICLN", "Clean energy", "Energy", "iShares Global Clean Energy ETF"),
    ("URA", "Uranium", "Energy", "Global X Uranium ETF"),
    # Materials
    ("GDX", "Gold miners", "Materials", "VanEck Gold Miners ETF"),
    ("SIL", "Silver miners", "Materials", "Global X Silver Miners ETF"),
    ("XME", "Metals & mining", "Materials", "SPDR S&P Metals & Mining ETF"),
    ("COPX", "Copper miners", "Materials", "Global X Copper Miners ETF"),
    ("SLX", "Steel", "Materials", "VanEck Steel ETF"),
    ("LIT", "Lithium & battery", "Materials", "Global X Lithium & Battery Tech ETF"),
    ("MOO", "Agribusiness", "Materials", "VanEck Agribusiness ETF"),
    # Communication Services
    ("SOCL", "Social media", "Communication Services", "Global X Social Media ETF"),
    # Real Estate
    ("VNQ", "REITs", "Real Estate", "Vanguard Real Estate ETF"),
]
INDUSTRY_SYMBOLS = [s for s, _, _, _ in INDUSTRY_ETFS]
INDUSTRY_GROUPS = list(dict.fromkeys(g for _, _, g, _ in INDUSTRY_ETFS))     # in the list's order
INDUSTRY_COLORS = {
    "SOXX": "#38bdf8", "SMH": "#0ea5e9", "IGV": "#7dd3fc", "SKYY": "#67e8f9", "CIBR": "#22d3ee", "FDN": "#a5f3fc", "BOTZ": "#06b6d4",
    "XBI": "#fb7185", "IBB": "#f43f5e", "IHI": "#fda4af", "XPH": "#e11d48", "IHF": "#fecdd3",
    "KBE": "#34d399", "KRE": "#10b981", "KIE": "#6ee7b7", "IAI": "#059669",
    "XRT": "#f472b6", "XHB": "#ec4899", "ITB": "#f9a8d4", "PEJ": "#db2777",
    "ITA": "#a78bfa", "IYT": "#8b5cf6", "JETS": "#c4b5fd", "PAVE": "#7c3aed",
    "XOP": "#f59e0b", "OIH": "#d97706", "TAN": "#fcd34d", "ICLN": "#fbbf24", "URA": "#b45309",
    "GDX": "#fb923c", "SIL": "#fdba74", "XME": "#f97316", "COPX": "#ea580c", "SLX": "#c2410c", "LIT": "#fed7aa", "MOO": "#9a3412",
    "SOCL": "#818cf8", "VNQ": "#2dd4bf",
}
MULTI_SYMBOLS = ETF_SYMBOLS + INDUSTRY_SYMBOLS      # every fund the Multi Chart may show, sector set first


def multi_fund(sym: str) -> dict:
    """One fund of the Multi Chart's set as the page / API describe it: ``{symbol, name, full_name, color, group,
    industry}`` - ``name`` is the short label, ``full_name`` the issuer's; ``group`` the sector an industry fund
    belongs to (the sector set's own funds carry no group)."""
    s = (sym or "").strip().upper()
    for sy, name, group, full in INDUSTRY_ETFS:
        if sy == s:
            return {"symbol": sy, "name": name, "full_name": full, "color": INDUSTRY_COLORS.get(sy, "#94a3b8"),
                    "group": group, "industry": True}
    name = dict(ETFS).get(s, s)
    return {"symbol": s, "name": name, "full_name": ETF_FULL_NAMES.get(s, name), "color": ETF_COLORS.get(s, "#94a3b8"),
            "group": "", "industry": False}

_RNG = "5y"            # the same Yahoo range services.etf uses, so the two share one cache entry
_HOLD_RNG = "2y"       # the charts' default range: a holding's bars are then a cache hit for its chart
RETURN_CAP = 120       # holdings priced per fund (the heaviest), see the module docstring
_WORKERS = 12


def _closes(bars: list[dict] | None) -> tuple[list[str], list[float]]:
    dates, closes = [], []
    for b in bars or []:
        c = b.get("close")
        t = b.get("time")
        if c is None or not t:
            continue
        dates.append(t)
        closes.append(float(c))
    return dates, closes


def ret(closes: list[float], n: int) -> float | None:
    """close[-1] / close[-1-n] - 1, as a PERCENT; None when the series is too short."""
    if n <= 0 or len(closes) <= n or not closes[-1 - n]:
        return None
    return (closes[-1] / closes[-1 - n] - 1.0) * 100.0


def returns(closes: list[float]) -> dict[str, float | None]:
    return {k: ret(closes, n) for k, n, _ in PERIODS}


def _fetch_many(symbols: list[str], rng: str) -> dict[str, tuple[list[str], list[float]]]:
    from .prices import fetch_daily_ohlc

    out: dict[str, tuple[list[str], list[float]]] = {}
    if not symbols:
        return out
    with ThreadPoolExecutor(max_workers=min(_WORKERS, len(symbols))) as ex:
        for sym, bars in zip(symbols, ex.map(lambda s: _safe_bars(fetch_daily_ohlc, s, rng), symbols)):
            out[sym] = _closes(bars)
    return out


def _safe_bars(fn, sym: str, rng: str):
    try:
        return fn(sym, rng=rng)
    except Exception:  # noqa: BLE001
        return []


# ── the ETF table + chart series ───────────────────────────────────────────
_ETF_TTL = 600.0
_etf_cache: dict = {}


def _fund_row(sym: str, dates: list[str], closes: list[float]) -> tuple[dict, list]:
    """One fund's Performance-table row and its chart series (2 years of daily closes) from its history."""
    info = multi_fund(sym)
    keep = 2 * 252 + 5
    series = [[d, round(c, 4)] for d, c in zip(dates[-keep:], closes[-keep:])]
    row = {
        "symbol": sym, "name": info["name"], "full_name": info["full_name"], "color": info["color"],
        "industry": info["industry"], "group": info["group"],          # v4.316: an industry fund says which sector
        "last": round(closes[-1], 2) if closes else None, "as_of": dates[-1] if dates else None,
        "ret": {k: (round(v, 2) if v is not None else None) for k, v in returns(closes).items()},
        "tail": [round(c, 4) for c in closes[-(MAX_DAYS + 1):]],
    }
    return row, series


def etf_table(extra: list[str] | tuple[str, ...] = ()) -> dict:
    """{periods, default, etfs:[{symbol, name, full_name, color, industry, group, last, as_of, ret:{period: %},
    tail:[closes]}], series:{symbol:[[date, close], ...]}} - the chart's history (2 years of
    daily closes per ETF) and the performance table's rows. The sector set is cached 10 min as one.

    v4.316 (user: "in sector chart i need the funds to be listed like those in multi chart"): ``extra`` names
    industry funds (``INDUSTRY_ETFS``) to add after the sector set - the ones the member has ticked; each is
    fetched on its own and cached 10 min (``industry_rows``), so the sector set's one cache entry never depends
    on which industry funds a member happens to show."""
    hit = _etf_cache.get("table")
    if hit and hit[0] > time.time():
        out = hit[1]
    else:
        data = _fetch_many(ETF_SYMBOLS, _RNG)
        etfs, series = [], {}
        for sym, _name in ETFS:
            dates, closes = data.get(sym) or ([], [])
            row, ser = _fund_row(sym, dates, closes)
            etfs.append(row)
            series[sym] = ser
        out = {
            "periods": [{"key": k, "days": n, "group": g} for k, n, g in PERIODS],
            "default": DEFAULT_PERIOD, "etfs": etfs, "series": series,
        }
        if any(e["last"] is not None for e in etfs):
            _etf_cache["table"] = (time.time() + _ETF_TTL, out)
    if not extra:
        return out
    rows, series = industry_rows(extra)
    return {**out, "etfs": list(out["etfs"]) + rows, "series": {**out["series"], **series}}


_ind_cache: dict = {}        # v4.316: symbol -> (expiry, row, series) for the industry funds, one entry each


def industry_rows(symbols) -> tuple[list[dict], dict]:
    """The Performance-table rows + chart series of the named industry funds (``INDUSTRY_ETFS`` order; anything
    else ignored), each fetched from Yahoo once per 10 min. ``([rows], {symbol: series})``."""
    want = {str(s).strip().upper() for s in (symbols or [])}
    want_l = [s for s in INDUSTRY_SYMBOLS if s in want]
    now = time.time()
    need = [s for s in want_l if not (_ind_cache.get(s) and _ind_cache[s][0] > now)]
    data = _fetch_many(need, _RNG) if need else {}
    rows, series = [], {}
    for sym in want_l:
        hit = _ind_cache.get(sym)
        if hit and hit[0] > now:
            row, ser = hit[1], hit[2]
        else:
            dates, closes = data.get(sym) or ([], [])
            row, ser = _fund_row(sym, dates, closes)
            if closes:
                _ind_cache[sym] = (time.time() + _ETF_TTL, row, ser)
        rows.append(row)
        series[sym] = ser
    return rows, series


# ── ticker -> (sector, industry), from the 11 Finviz sector screens ────────
_IND_LOCK = threading.Lock()
_IND: dict = {"state": "cold", "map": {}, "built": 0.0, "error": None}
_IND_TTL = 6 * 3600.0


def _build_industry_map() -> None:
    from .industry import _SECTOR_NAMES, sector_industries

    m: dict[str, dict] = {}
    err = None
    try:
        for sym, _ in ETF_UNIVERSE:
            data = sector_industries(sym)
            for ind in data.get("industries") or []:
                for t in ind.get("tickers") or []:
                    m.setdefault(t["symbol"], {"sector": _SECTOR_NAMES.get(sym, sym), "industry": ind["name"],
                                               "company": t.get("company") or ""})
    except Exception as exc:  # noqa: BLE001
        err = f"{type(exc).__name__}: {exc}"[:160]
    with _IND_LOCK:
        _IND.update({"state": "ready" if m else "failed", "map": m or _IND["map"],
                     "built": time.time(), "error": err})


def industry_map(*, wait: bool = False) -> tuple[dict[str, dict], str]:
    """(ticker -> {sector, industry, company}, state). ``state`` is ready | loading | failed.
    A cold map is built in a background thread (``wait=True`` builds it in this thread -
    tests and one-off scripts)."""
    with _IND_LOCK:
        fresh = _IND["state"] == "ready" and time.time() - _IND["built"] < _IND_TTL
        if fresh:
            return _IND["map"], "ready"
        if _IND["state"] == "failed" and time.time() - _IND["built"] < 300:
            return _IND["map"], "failed"
        if _IND["state"] == "loading":
            return _IND["map"], "loading"
        _IND["state"] = "loading"
    if wait:
        _build_industry_map()
        with _IND_LOCK:
            return _IND["map"], _IND["state"]
    threading.Thread(target=_build_industry_map, daemon=True, name="sector-industry-map").start()
    with _IND_LOCK:
        return _IND["map"], "loading"


PREWARM_DELAY_S = 60.0


def start_prewarm(delay: float = PREWARM_DELAY_S) -> bool:
    """Build the sector / industry map in the background ``delay`` seconds after the web app
    starts (main.py), so the first Holdings table has its columns. Off with
    ``TST_SECTOR_PREWARM=0``; the delay keeps test runs and quick restarts from scraping."""
    import os

    if os.environ.get("TST_SECTOR_PREWARM", "1").strip().lower() in ("0", "false", "off", "no"):
        return False
    t = threading.Timer(delay, lambda: industry_map())
    t.daemon = True
    t.name = "sector-industry-prewarm"
    t.start()
    return True


# ── the holdings table ─────────────────────────────────────────────────────
def holdings_table(etf: str, *, cap: int = RETURN_CAP) -> dict:
    """{etf, name, full_name, as_of, source, stale, error, industry_state, capped, rows:[{symbol,
    name, weight, sector, industry, last, as_of, ret:{period: %}}]}. Rows in weight order."""
    from . import etf_holdings as eh

    sym = (etf or "").strip().upper()
    hold = eh.holdings(sym)
    ind_map, ind_state = industry_map()
    rows = sorted(hold.get("rows") or [], key=lambda r: -(r.get("weight") or 0.0))
    # v4.317: a holding listed abroad (the issuer's own ticker, e.g. "6861 JP") has no US chart - listed, never priced
    priceable = [r for r in rows if not r.get("foreign")]
    priced = priceable[:cap]
    bars = _fetch_many([eh.chart_symbol(r["symbol"]) for r in priced], _HOLD_RNG)
    priced_syms = {r["symbol"] for r in priced}
    out_rows = []
    for r in rows:
        info = ind_map.get(r["symbol"]) or {}
        dates, closes = (bars.get(eh.chart_symbol(r["symbol"])) or ([], [])) if r["symbol"] in priced_syms else ([], [])
        out_rows.append({
            "symbol": r["symbol"], "chart_symbol": eh.chart_symbol(r["symbol"]), "foreign": bool(r.get("foreign")),
            "name": info.get("company") or (r.get("name") or "").title(),
            "weight": r.get("weight"),
            "sector": info.get("sector"), "industry": info.get("industry"),
            "last": round(closes[-1], 2) if closes else None,
            "as_of": dates[-1] if dates else None,
            "ret": {k: (round(v, 2) if v is not None else None) for k, v in returns(closes).items()}
                   if closes else None,
        })
    fund = multi_fund(sym)          # v4.317: an industry fund's short + full name too (the window said "ITB · ITB")
    return {
        "etf": sym, "name": fund["name"], "full_name": fund["full_name"],
        "as_of": hold.get("as_of"), "source": hold.get("source"), "stale": hold.get("stale"),
        "error": hold.get("error"), "industry_state": ind_state,
        "capped": cap if len(priceable) > cap else None, "n": len(rows), "rows": out_rows,
    }
