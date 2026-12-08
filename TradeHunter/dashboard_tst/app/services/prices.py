"""Live daily OHLC fetch for the MATP price chart.

The chart fetches candles **live** from the Yahoo Finance chart API rather than
from the stored parquet, so it works for any symbol without bars being seeded /
Resilio-synced on the host. Uses ``httpx`` (already a dependency) — no API key.
A short in-process TTL cache avoids hammering Yahoo on repeated page loads.

Returns lightweight-charts-ready dicts: {time:'YYYY-MM-DD', open, high, low,
close, volume} (the chart ignores ``volume``; the setup scans read it). The last
bar also carries ``session_frac`` while its session is still open. Any failure
(network, rate-limit, bad symbol) yields [] so the chart degrades to an empty
state instead of erroring.
"""
from __future__ import annotations

import datetime as _dt
import time

import httpx

_CACHE: dict[tuple[str, str], tuple[float, list[dict]]] = {}
_TTL = 600.0  # seconds — analyst-target charts don't need sub-10-min freshness
_UA = (
    "Mozilla/5.0 (Windows NT 10.0; Win64; x64) AppleWebKit/537.36 "
    "(KHTML, like Gecko) Chrome/124.0 Safari/537.36"
)
# query1/query2 are interchangeable hosts; try both before giving up.
_HOSTS = ("query1.finance.yahoo.com", "query2.finance.yahoo.com")

# ONE pooled client for every Yahoo call in this module. Each `httpx.get(...)`
# opened a fresh connection and paid a full TLS handshake — measured at ~0.8-1.1s
# per call from the Hermes box, which is most of what made a cold chart feel slow.
# Keep-alive reuses the connection across bars / quote / earnings / search, so
# only the first call to a host pays the handshake. Thread-safe by design.
_CLIENT: httpx.Client | None = None


def _client() -> httpx.Client:
    global _CLIENT
    if _CLIENT is None:
        _CLIENT = httpx.Client(
            headers={"User-Agent": _UA},
            timeout=8.0,
            follow_redirects=True,
            limits=httpx.Limits(max_keepalive_connections=8, max_connections=16),
        )
    return _CLIENT


def fetch_daily_ohlc(symbol: str, *, rng: str = "2y") -> list[dict]:
    sym = symbol.strip().upper()
    if not sym:
        return []
    now = time.time()
    # Key on (symbol, range): the RRG asks for a long history while the chart asks
    # for 2y, and a symbol-only key served whichever landed first — so the RRG could
    # silently get 2y of bars and quietly shorten its own lookback window.
    key = (sym, rng)
    hit = _CACHE.get(key)
    if hit and hit[0] > now:
        return hit[1]

    bars = _fetch(sym, rng)
    # Only cache non-empty results, so a transient failure isn't sticky.
    if bars:
        _CACHE[key] = (now + _TTL, bars)
    return bars


def to_weekly(bars: list[dict]) -> list[dict]:
    """Daily ``{time, open, high, low, close}`` bars -> weekly bars by ISO week.

    ``time`` is the week's FIRST session (a Monday, or Tuesday after a holiday) -
    the stamp TradingView puts on a weekly candle. The last bar is the week in
    progress. Same grouping as ``ema_setup.to_weekly``, so the weekly chart and
    the "pin bar W" condition are looking at the same candles."""
    out: list[dict] = []
    key = None
    for b in bars:
        try:
            k = _dt.date.fromisoformat(str(b["time"])[:10]).isocalendar()[:2]
        except (KeyError, ValueError):
            continue
        if k != key:
            key = k
            w = dict(b)
            w.pop("session_frac", None)     # a daily notion; a week is not "x% done"
            out.append(w)
        else:
            w = out[-1]
            w["high"] = max(w["high"], b["high"])
            w["low"] = min(w["low"], b["low"])
            w["close"] = b["close"]
            if b.get("volume") is not None:     # the week's volume is the SUM of its days
                w["volume"] = (w.get("volume") or 0) + b["volume"]
    return out


def to_monthly(bars: list[dict]) -> list[dict]:
    """Daily bars -> monthly bars by calendar month (v4.311, the Multi Chart's Monthly view). ``time`` is the
    month's FIRST session, as TradingView stamps a monthly candle; the last bar is the month in progress."""
    out: list[dict] = []
    key = None
    for b in bars:
        try:
            d = _dt.date.fromisoformat(str(b["time"])[:10])
        except (KeyError, ValueError):
            continue
        k = (d.year, d.month)
        if k != key:
            key = k
            m = dict(b)
            m.pop("session_frac", None)
            out.append(m)
        else:
            m = out[-1]
            m["high"] = max(m["high"], b["high"])
            m["low"] = min(m["low"], b["low"])
            m["close"] = b["close"]
            if b.get("volume") is not None:
                m["volume"] = (m.get("volume") or 0) + b["volume"]
    return out


def fetch_weekly_ohlc(symbol: str, *, rng: str = "10y") -> list[dict]:
    """Weekly candles for the chart's W view (user, 2026-09-19: "in the chart i need
    to be able to view the weekly chart"). Resampled from a long DAILY fetch rather
    than Yahoo's own 1wk interval: one code path for the null-close fix in
    ``_fetch``, and 10y gives the weekly EMA200 (~4 years) room to mean something."""
    return to_weekly(fetch_daily_ohlc(symbol, rng=rng))


_QCACHE: dict = {}
_QTTL = 60  # quote header is intraday-ish; refresh ~every minute


def fetch_quote(symbol: str) -> dict | None:
    """Light quote for the chart header: {name, price, change, change_pct} from the
    Yahoo chart meta (same source as the bars, separate 1d call). Cached ~1 min.
    None on failure (header then just shows the ticker)."""
    sym = symbol.strip().upper()
    if not sym:
        return None
    n = time.time()
    hit = _QCACHE.get(sym)
    if hit and hit[0] > n:
        return hit[1]
    headers = {"User-Agent": _UA}
    for host in _HOSTS:
        try:
            r = _client().get(f"https://{host}/v8/finance/chart/{sym}",
                              params={"range": "1d", "interval": "1d"})
            r.raise_for_status()
            res = (r.json().get("chart", {}).get("result") or [None])[0]
            if not res:
                continue
            m = res.get("meta") or {}
            price = m.get("regularMarketPrice")
            prev = m.get("chartPreviousClose") or m.get("previousClose")
            chg = (price - prev) if (price is not None and prev) else None
            pct = (chg / prev * 100.0) if (chg is not None and prev) else None
            q = {
                "name": m.get("longName") or m.get("shortName") or "",
                "price": round(price, 2) if price is not None else None,
                "change": round(chg, 2) if chg is not None else None,
                "change_pct": round(pct, 2) if pct is not None else None,
            }
            _QCACHE[sym] = (n + _QTTL, q)
            return q
        except Exception:  # noqa: BLE001
            continue
    return None


# --- Next earnings date (Yahoo calendarEvents) ------------------------------
# Yahoo's quoteSummary now requires a consent cookie + a matching crumb. We do
# that handshake once (cached ~1h) and reuse it across symbols. Everything is
# soft-fail: any hiccup -> None, and the chart simply omits the earnings line.
_EARN_CACHE: dict[str, tuple[float, dict | None]] = {}
_EARN_TTL = 6 * 3600.0   # earnings dates move slowly
_EARN_MISS_TTL = 900.0   # but don't hammer on a miss
_YH_SESSION: dict = {"crumb": None, "cookies": None, "exp": 0.0}


def _yahoo_session():
    """(crumb, cookies) for authenticated quoteSummary, cached. -> (None, None)
    on any failure."""
    now = time.time()
    if _YH_SESSION["crumb"] and _YH_SESSION["exp"] > now:
        return _YH_SESSION["crumb"], _YH_SESSION["cookies"]
    try:
        with httpx.Client(headers={"User-Agent": _UA}, timeout=6.0, follow_redirects=True) as c:
            c.get("https://fc.yahoo.com")  # sets the A1/A3 consent cookies
            r = c.get("https://query2.finance.yahoo.com/v1/test/getcrumb")
            crumb = (r.text or "").strip()
            if not crumb or "<" in crumb:  # an HTML error page = no usable crumb
                return None, None
            _YH_SESSION.update(crumb=crumb, cookies=c.cookies, exp=now + 3600.0)
            return crumb, c.cookies
    except Exception:
        return None, None


def fetch_next_earnings(symbol: str) -> dict | None:
    """Soonest upcoming earnings for `symbol` (today or later) from Yahoo, cached
    + soft-fail. Returns ``{"date": "YYYY-MM-DD", "days": <int from today>}`` or
    None when unavailable."""
    sym = symbol.strip().upper()
    if not sym:
        return None
    now = time.time()
    hit = _EARN_CACHE.get(sym)
    if hit and hit[0] > now:
        return hit[1]
    res = _fetch_next_earnings(sym)
    _EARN_CACHE[sym] = (now + (_EARN_TTL if res else _EARN_MISS_TTL), res)
    return res


def _fetch_next_earnings(sym: str) -> dict | None:
    crumb, cookies = _yahoo_session()
    if not crumb:
        return None
    today = _dt.date.today()
    for host in _HOSTS:
        try:
            r = _client().get(
                f"https://{host}/v10/finance/quoteSummary/{sym}",
                params={"modules": "calendarEvents", "crumb": crumb},
                cookies=cookies,
            )
            if r.status_code != 200:
                continue
            res = (r.json().get("quoteSummary") or {}).get("result") or []
            if not res:
                continue
            raw_dates = (
                ((res[0].get("calendarEvents") or {}).get("earnings") or {}).get("earningsDate") or []
            )
            days = []
            for d in raw_dates:
                raw = d.get("raw")
                if raw is not None:
                    days.append(_dt.datetime.utcfromtimestamp(raw).date())
            days = sorted(set(days))
            nxt = next((d for d in days if d >= today), days[-1] if days else None)
            if nxt is None:
                continue
            return {"date": nxt.isoformat(), "days": (nxt - today).days}
        except Exception:
            continue
    return None


_US_TICKER = __import__("re").compile(r"^[A-Z]{1,5}([.\-][A-Z])?$")


def search_tickers(q: str, *, limit: int = 8) -> list[dict]:
    """Typeahead: match a ticker or company name to US equities via Yahoo's
    search API. Returns [{symbol, name}] (US stocks only). [] on any failure."""
    q = (q or "").strip()
    if not q:
        return []
    try:
        r = _client().get(
            "https://query1.finance.yahoo.com/v1/finance/search",
            params={"q": q, "quotesCount": limit + 6, "newsCount": 0},
        )
        r.raise_for_status()
        out: list[dict] = []
        for it in (r.json().get("quotes") or []):
            if it.get("quoteType") not in ("EQUITY", "ETF"):  # stocks + ETFs
                continue
            sym = (it.get("symbol") or "").upper()
            if not _US_TICKER.match(sym):  # US-listed plain tickers only
                continue
            name = it.get("shortname") or it.get("longname") or ""
            kind = "ETF" if it.get("quoteType") == "ETF" else ""
            out.append({"symbol": sym, "name": name, "kind": kind})
            if len(out) >= limit:
                break
        return out
    except Exception:
        return []


def _session_frac(meta: dict) -> float | None:
    """How much of the regular session had elapsed at ``regularMarketTime``, 0..1.

    Yahoo's daily bar for a session that is still open carries the volume traded
    SO FAR, so anything that compares it with a full day's average has to know how
    far through the day it is. 1.0 = the bell has rung (the bar is complete); None
    = the meta did not say."""
    try:
        reg = (meta.get("currentTradingPeriod") or {}).get("regular") or {}
        start, end = int(reg["start"]), int(reg["end"])
        at = int(meta["regularMarketTime"])
    except (KeyError, TypeError, ValueError):
        return None
    if end <= start:
        return None
    if at < start:
        # pre-market: ``currentTradingPeriod`` is already TODAY's, while the last
        # trade (and the last bar) belong to the previous, finished session
        return 1.0
    return round(min(1.0, max(0.0, (at - start) / (end - start))), 3)


def _fetch(sym: str, rng: str) -> list[dict]:
    params = {"range": rng, "interval": "1d"}
    for host in _HOSTS:
        url = f"https://{host}/v8/finance/chart/{sym}"
        try:
            r = _client().get(url, params=params)
            r.raise_for_status()
            res = (r.json().get("chart", {}).get("result") or [None])[0]
            if not res:
                continue
            ts = res.get("timestamp") or []
            quote = (res.get("indicators", {}).get("quote") or [{}])[0]
            o, h, l, c = (
                quote.get("open") or [],
                quote.get("high") or [],
                quote.get("low") or [],
                quote.get("close") or [],
            )
            vol = quote.get("volume") or []
            # The most recent session is listed with a NULL close (sometimes more)
            # for hours after the bell while Yahoo finalises it, although the same
            # response's meta already carries the session's last price, day high
            # and day low. Skipping that bar left every chart, the EMA setups and
            # the curated marks one day behind (user, 2026-09-16: "the candles
            # market data in the app is not up to date"). Fill the LAST bar from
            # meta when its date matches regularMarketTime; older gaps stay gaps.
            meta = res.get("meta") or {}
            rm_day = None
            try:
                rm_day = _dt.datetime.utcfromtimestamp(
                    int(meta.get("regularMarketTime") or 0)).strftime("%Y-%m-%d")
            except Exception:  # noqa: BLE001
                rm_day = None
            out: list[dict] = []
            last_i = len(ts) - 1
            for i, t in enumerate(ts):
                try:
                    bo, bh, bl, bc = o[i], h[i], l[i], c[i]
                except IndexError:
                    continue
                day = _dt.datetime.utcfromtimestamp(t).strftime("%Y-%m-%d")
                if None in (bo, bh, bl, bc) and i == last_i and rm_day == day:
                    bc = bc if bc is not None else meta.get("regularMarketPrice")
                    bh = bh if bh is not None else meta.get("regularMarketDayHigh")
                    bl = bl if bl is not None else meta.get("regularMarketDayLow")
                    bo = bo if bo is not None else (meta.get("chartPreviousClose") or bc)
                if None in (bo, bh, bl, bc):
                    continue  # Yahoo leaves gaps as null
                # Volume rides along (v4.124: the support-bounce setup asks whether
                # the bounce candle traded on high volume). Extra keys are ignored by
                # the chart; None = Yahoo had no figure for that session.
                bv = vol[i] if i < len(vol) else None
                if bv is None and i == last_i and rm_day == day:
                    bv = meta.get("regularMarketVolume")
                bar = {"time": day, "open": round(bo, 2), "high": round(bh, 2),
                       "low": round(bl, 2), "close": round(bc, 2),
                       "volume": int(bv) if bv is not None else None}
                if i == last_i and rm_day == day:
                    frac = _session_frac(meta)
                    if frac is not None and frac < 1.0:
                        # the session is still open: this bar's volume is only
                        # ``frac`` of a day's worth so far (see ``_session_frac``)
                        bar["session_frac"] = frac
                out.append(bar)
            if out:
                return out
        except Exception:
            continue
    return []
