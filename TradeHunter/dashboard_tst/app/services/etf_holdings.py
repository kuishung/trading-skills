"""What an ETF actually holds, with each holding's performance — the Sector ETFs
tab's right-hand panel (user, 2026-09-11: "a right panel to show the list of
component tickers in that ETF and sort by performance").

Two questions, two sources, joined on the ticker:

  * WHAT the fund holds, and at what weight — from the ISSUER, because only the
    issuer knows. State Street publishes a daily holdings workbook for every SPDR
    (the eleven sector funds and SPY); Invesco serves QQQ's book as JSON.

    v4.317 (the industry ETFs of the Multi / Sector Chart, 2026-12-08): one reader per
    issuer - State Street (the SPDR industry funds too), Invesco by CUSIP (TAN, PEJ),
    iShares (a plain ``latest-holdings.csv`` per product id), VanEck (an xlsx behind a
    cookie check - a cookie jar, no JavaScript), Global X (a dated CSV on its assets
    host), First Trust (the holdings page's HTML table) and Vanguard (month-end JSON
    by portfolio id). A holding listed abroad keeps the issuer's own ticker ("6861 JP")
    and is flagged ``foreign`` so the price join skips it. U.S. Global (JETS) blocks
    automated reads, so that fund says so instead of a book.

    Deliberately NOT inferred from a screener's sector filter, which would have
    been one request: Finviz's "Technology ∩ S&P 500" returns 86 names against
    XLK's ~70 real holdings, so the panel would have listed tickers the fund does
    not own — and it carries no weights, which is half of reading an ETF.

  * HOW each holding is doing — from one Finviz performance walk per index (the
    S&P 500 covers every SPDR holding, the Nasdaq-100 covers QQQ). Cached and
    shared by all thirteen funds, so once the walk is warm, flipping between
    sector buttons costs no scraping at all.

The S&P 500 walk is ~25 pages. A web request must never sit on that, so on a cold
cache the walk runs in a background thread and the panel renders the holdings
straight away (weights, no performance yet) and re-requests itself until the
numbers land.

Live sources only (issuer files, Finviz), never parquet — this is a live view
(CLAUDE.md). Everything soft-fails: a blocked issuer serves the last good copy if
there is one, otherwise the panel shows a reason instead of an error page.
"""
from __future__ import annotations

import csv
import datetime as _dt
import html as _html
import http.cookiejar
import io
import json
import re
import threading
import time
import urllib.error
import urllib.request
import xml.etree.ElementTree as ET
import zipfile

from . import resources_bridge

_UA = ("Mozilla/5.0 (Windows NT 10.0; Win64; x64) AppleWebKit/537.36 "
       "(KHTML, like Gecko) Chrome/124.0 Safari/537.36")
_SSGA_URL = ("https://www.ssga.com/us/en/intermediary/library-content/products/"
             "fund-data/etfs/us/holdings-daily-us-en-{sym}.xlsx")
_INVESCO_URL = ("https://dng-api.invesco.com/cache/v1/accounts/en_US/shareclasses/"
                "{sym}/holdings/fund?idType=ticker&interval=monthly&productType=ETF")

# Which issuer publishes which fund's book.
_SSGA_FUNDS = frozenset({"XLK", "XLF", "XLE", "XLV", "XLI", "XLY", "XLP", "XLU",
                         "XLB", "XLRE", "XLC", "SPY",
                         # v4.317: the SPDR industry funds - the same daily workbook URL
                         "XBI", "XPH", "KBE", "KRE", "KIE", "XRT", "XHB", "XOP", "XME"})
_INVESCO_FUNDS = frozenset({"QQQ"})
# v4.317: Invesco's holdings API answers QQQ by ticker but only by CUSIP for the others (a ticker
# gives HTTP 500); the CUSIP is the <meta name="cusip"> of the fund's product page.
_INVESCO_CUSIP = {"TAN": "46138G706", "PEJ": "46137V720"}
# v4.317: iShares - the product id decides the fund (a wrong id quietly serves ANOTHER fund with
# status 200, so these were each checked against line 1 of the file, the fund's name).
_ISHARES_ID = {"SOXX": 239705, "IGV": 239771, "IBB": 239699, "IHI": 239516, "IHF": 239510,
               "IAI": 239504, "ITB": 239512, "ITA": 239502, "IYT": 239501, "ICLN": 239738}
_ISHARES_URL = "https://www.ishares.com/us/products/{pid}/fund/latest-holdings.csv"
_VANECK_FUNDS = frozenset({"SMH", "OIH", "GDX", "SLX", "MOO"})
_VANECK_URL = "https://www.vaneck.com/us/en/etf/equity/{sym}/holdings/download/xlsx/"
_GLOBALX_FUNDS = frozenset({"BOTZ", "URA", "SIL", "COPX", "LIT", "SOCL", "PAVE"})
_GLOBALX_URL = "https://assets.globalxetfs.com/funds/holdings/{sym}_full-holdings_{ymd}.csv"
_FIRSTTRUST_FUNDS = frozenset({"SKYY", "CIBR", "FDN"})
_FIRSTTRUST_URL = "https://www.ftportfolios.com/Retail/Etf/EtfHoldings.aspx?Ticker={sym}"
_VANGUARD_PORT = {"VNQ": "0986"}         # Vanguard's portfolio id ("portId" on the fund's page)
_VANGUARD_URL = "https://advisors.vanguard.com/investments/products/api/funds/{port}/holdings/latest"
# Funds whose issuer cannot be read by a plain request (checked 2026-12-08): the reason shown instead.
_NO_SOURCE = {
    "JETS": "U.S. Global's site blocks automated reads, so JETS's holdings cannot be fetched.",
}

# Which Finviz index covers every holding of a fund, for the performance join.
_PERF_INDEX = {"QQQ": "idx_ndx"}          # every SPDR: idx_sp500
_PERF_URL = "https://finviz.com/screener.ashx?v=141&f={code}&o=-marketcap"

HOLDINGS_TTL_S = 12 * 3600    # issuers publish once a day
PERF_TTL_S = 15 * 60          # Finviz's free screener is itself ~15 min delayed
_FAIL_BACKOFF_S = 120         # after a failed walk, don't re-hammer Finviz
_MAX_DOWNLOAD = 8 * 1024 * 1024

_CACHE_DIR = resources_bridge.TRADEHUNTER_ROOT / "state" / "cache"

# (url key, row field, button label). Best first for every performance window;
# "weight" sorts heaviest first — how the fund itself is built.
SORTS = [
    ("1d", "chg_1d", "1D"), ("1w", "perf_1w", "1W"), ("1m", "perf_1m", "1M"),
    ("3m", "perf_3m", "3M"), ("ytd", "perf_ytd", "YTD"), ("weight", "weight", "Wt"),
    # The "setup" pill (2026-09-13) is gone: the basket is ranked by the member's
    # four switchable setup conditions instead (components(enabled=...)), and these
    # windows are the value column + the tie-breaker under that ranking.
]
_SORT_FIELD = {k: f for k, f, _ in SORTS}
_SORT_LABEL = {k: lbl for k, _, lbl in SORTS}
# 1M by default: the same window the RRG leaders table ranks sectors by, so a
# fund and its members are read on the same clock.
DEFAULT_SORT = "1m"


# ── small helpers ───────────────────────────────────────────────────────────

def _float(v) -> float | None:
    try:
        f = float(str(v).replace(",", "").strip())
    except (TypeError, ValueError):
        return None
    return f if f == f else None


_EQUITY_TICKER = re.compile(r"^[A-Z][A-Z0-9]*(\.[A-Z])?$")


def _norm(ticker: str) -> str:
    """An issuer's ticker in the dotted share-class form the rest of the codebase
    uses ('BRK.B'; issuers variously write 'BRK/B' or 'BRK B') — or '' for anything
    that is not shaped like a US equity ticker, so every parser's ``if not tick``
    skips it. This is the one choke point both issuer parsers share.

    SSGA books carry corporate-action placeholders under identifier codes — SPY's
    '2602335D' is a zero-weight Hologic contra line — which would otherwise render
    as a phantom holding at the bottom of the list with no performance."""
    t = (ticker or "").strip().upper().replace("/", ".").replace(" ", ".")
    return t if _EQUITY_TICKER.match(t) else ""


_SHARE_CLASS = re.compile(r"^([A-Z]{1,5})\.([A-Z])$")


def chart_symbol(ticker: str) -> str:
    """The form the price chart can fetch. Yahoo spells share classes with a dash
    ('BRK-B'). Mapped HERE, for known US equities only, rather than inside the
    shared price service: a dot on Yahoo can also be an exchange suffix ('RY.TO',
    'VOD.L'), which a blanket replace would break."""
    m = _SHARE_CLASS.match(ticker or "")
    return f"{m.group(1)}-{m.group(2)}" if m else ticker


def _read_json(path):
    try:
        return json.loads(path.read_text(encoding="utf-8"))
    except Exception:  # noqa: BLE001
        return None


def _write_json(path, obj) -> None:
    try:
        path.parent.mkdir(parents=True, exist_ok=True)
        path.write_text(json.dumps(obj), encoding="utf-8")
    except Exception:  # noqa: BLE001
        pass


def _download(url: str, accept: str, *, cookies: bool = False, timeout: float = 25) -> bytes:
    """One GET. ``cookies=True`` (v4.317, VanEck) runs it through a fresh cookie jar: the site
    answers the download with a redirect to ``?cken=true`` that sets a cookie and redirects back,
    and a jar-less client ends on an empty 302. No JavaScript is involved."""
    req = urllib.request.Request(url, headers={"User-Agent": _UA, "Accept": accept})
    if cookies:
        opener = urllib.request.build_opener(urllib.request.HTTPCookieProcessor(http.cookiejar.CookieJar()))
        resp = opener.open(req, timeout=timeout)
    else:
        resp = urllib.request.urlopen(req, timeout=timeout)
    with resp:
        blob = resp.read(_MAX_DOWNLOAD + 1)
    if len(blob) > _MAX_DOWNLOAD:
        raise ValueError("holdings file unexpectedly large")
    return blob


# ── issuer holdings ─────────────────────────────────────────────────────────

_NS = "{http://schemas.openxmlformats.org/spreadsheetml/2006/main}"
# An index-future line: SSGA lists them as e.g. 'XAK TECHNOLOGY    SEP26'.
_FUTURES_NAME = re.compile(r"\b(JAN|FEB|MAR|APR|MAY|JUN|JUL|AUG|SEP|OCT|NOV|DEC)\d{2}\s*$")


def _xlsx_rows(blob: bytes) -> list[dict[str, str]]:
    """Cell text by column letter, row by row, from the first worksheet.

    Standard library only (an .xlsx is a zip of XML) — openpyxl is not a platform
    dependency, and one small read-only table is not worth adding it to the Hermes
    deploy for. Part sizes are capped so a malformed file cannot balloon in memory.
    """
    with zipfile.ZipFile(io.BytesIO(blob)) as z:
        names = z.namelist()
        if any(z.getinfo(n).file_size > _MAX_DOWNLOAD * 4 for n in names):
            raise ValueError("oversized workbook part")
        shared: list[str] = []
        if "xl/sharedStrings.xml" in names:
            for si in ET.fromstring(z.read("xl/sharedStrings.xml")).iter(_NS + "si"):
                shared.append("".join(t.text or "" for t in si.iter(_NS + "t")))
        sheets = sorted(n for n in names
                        if n.startswith("xl/worksheets/sheet") and n.endswith(".xml"))
        if not sheets:
            raise ValueError("workbook has no sheets")
        root = ET.fromstring(z.read(sheets[0]))
    rows: list[dict[str, str]] = []
    for row in root.iter(_NS + "row"):
        vals: dict[str, str] = {}
        for c in row.iter(_NS + "c"):
            m = re.match(r"[A-Z]+", c.get("r") or "")
            if not m:
                continue
            kind, v = c.get("t"), c.find(_NS + "v")
            if kind == "s" and v is not None and v.text is not None:
                try:
                    val = shared[int(v.text)]
                except (ValueError, IndexError):
                    val = ""
            elif kind == "inlineStr":
                val = "".join(x.text or "" for x in c.iter(_NS + "t"))
            else:
                val = v.text if (v is not None and v.text is not None) else ""
            vals[m.group(0)] = val.strip()
        rows.append(vals)
    return rows


def _ssga(sym: str) -> dict:
    rows = _xlsx_rows(_download(_SSGA_URL.format(sym=sym.lower()), "*/*"))
    as_of = None
    for r in rows[:8]:                      # "Holdings: As of 09-Sep-2026"
        for v in r.values():
            m = re.search(r"As of (\d{2}-[A-Za-z]{3}-\d{4})", v)
            if m:
                try:
                    as_of = _dt.datetime.strptime(m.group(1), "%d-%b-%Y").date().isoformat()
                except ValueError:
                    pass
    hdr = next((i for i, r in enumerate(rows)
                if "Ticker" in r.values() and "Weight" in r.values()), None)
    if hdr is None:
        raise ValueError("holdings header not found")
    col = {v: k for k, v in rows[hdr].items()}
    out = []
    for r in rows[hdr + 1:]:
        tick = _norm(r.get(col["Ticker"], ""))
        name = r.get(col.get("Name", ""), "")
        # Cash and the money-market sweep carry "-" as their ticker; index futures
        # are named with a contract month. Neither is a company you can chart.
        if (not tick or tick == "-" or _FUTURES_NAME.search(name.upper())
                or _is_future_ticker(tick)):
            continue
        w = _float(r.get(col["Weight"], ""))
        if w is None or w <= 0:
            continue
        out.append({"symbol": tick, "name": name, "weight": w})
    if not out:
        raise ValueError("no holdings parsed")
    return {"symbol": sym, "as_of": as_of, "source": "State Street", "rows": out}


# Invesco's own security classification, ALLOW-listed. Taken from inspecting QQQ's
# book (2026-09-11), not assumed: it carries COM (99 names), ADR (ARM, PDD) and
# DRNY (ASML, an NY-registered ADR) — alongside IFUT (the NQ index future, which
# leaked into the first version of this panel as a "holding"), CURR / CURRCOL
# (cash, pending dividends, collateral) and SYN (the future's synthetic contra
# line). A common-stock-only filter would have silently dropped ASML, ARM and PDD,
# three real Nasdaq-100 companies; an equity allow-list keeps them and nothing else.
# v4.317: + DR, the depositary receipts TAN carries (foreign names listed in the US).
_INVESCO_EQUITY_TYPES = frozenset({"COM", "ADR", "DRNY", "DR"})


def _is_future_ticker(tick: str) -> bool:
    """A listed future's code ends in its contract-year digit ('NQU6', 'IXTU6'); a
    US equity ticker never does. The backstop behind each issuer's own signal, so a
    futures line that gets renamed or re-coded still cannot pass for a holding."""
    return bool(tick) and tick[-1].isdigit()


def _invesco(sym: str) -> dict:
    cusip = _INVESCO_CUSIP.get(sym)
    url = (_INVESCO_URL.format(sym=cusip).replace("idType=ticker", "idType=cusip") if cusip
           else _INVESCO_URL.format(sym=sym))
    return _parse_invesco(json.loads(_download(url, "application/json").decode("utf-8")), sym)


def _parse_invesco(data: dict, sym: str) -> dict:
    """v4.317: split from ``_invesco`` for the tests. A ticker that is not US-shaped ("3800", "BCPG-R" -
    TAN's Hong Kong / Taiwan / Thai lines) is a foreign listing: kept with its weight, never priced."""
    out = []
    for h in data.get("holdings") or []:
        if (h.get("securityTypeCode") or "").upper() not in _INVESCO_EQUITY_TYPES:
            continue
        raw = (h.get("ticker") or "").strip()
        tick = _norm(raw)
        if tick and _is_future_ticker(tick):
            continue
        row = _row(raw, h.get("issuerName") or "", _float(h.get("percentageOfTotalNetAssets")), not tick)
        if row:
            out.append(row)
    if not out:
        raise ValueError("no holdings parsed")
    return {"symbol": sym, "as_of": data.get("effectiveDate"), "source": "Invesco",
            "rows": out}


# ── v4.317: the other issuers ───────────────────────────────────────────────

def _row(raw: str, name: str, weight: float | None, foreign: bool) -> dict | None:
    """One holding as the panel keeps it. A US-listed name goes through ``_norm`` (and the futures
    backstop); a holding listed abroad keeps the issuer's own ticker ("6861 JP", "BAYN GR",
    "HO.FP") and is flagged ``foreign`` - listed with its weight, never priced (no US chart)."""
    if weight is None or weight <= 0:
        return None
    if foreign:
        tick = (raw or "").strip().upper()
        if not tick:
            return None
        return {"symbol": tick, "name": (name or "").strip(), "weight": weight, "foreign": True}
    tick = _norm(raw)
    if not tick or tick == "-" or _is_future_ticker(tick):
        return None
    return {"symbol": tick, "name": (name or "").strip(), "weight": weight}


def _pct(v) -> float | None:
    return _float(str(v).replace("%", "")) if v not in (None, "") else None


_US_EXCHANGE = re.compile(r"NASDAQ|NYSE|NEW YORK|CBOE|BATS|NO MARKET", re.I)


def _parse_ishares(text: str, sym: str) -> dict:
    """iShares' ``latest-holdings.csv``: 9 preamble lines (line 2 ``Fund Holdings as of,"Dec 07, 2026"``),
    a header starting ``Ticker,`` (``Weight (%)`` - or ``Market Weight`` on IAI), the rows, a blank
    line, then a multi-line disclaimer. Equities only (``Asset Class``); a holding whose ``Exchange``
    is not a US one is a foreign listing (every Currency is USD-converted, and Location is the
    company's country, which would wrongly flag a US-listed ADR such as CSIQ)."""
    lines = text.splitlines()
    as_of = None
    for ln in lines[:12]:
        m = re.search(r'Fund Holdings as of,"?([A-Za-z]{3} \d{1,2}, \d{4})', ln)
        if m:
            try:
                as_of = _dt.datetime.strptime(m.group(1), "%b %d, %Y").date().isoformat()
            except ValueError:
                pass
    hdr = next((i for i, ln in enumerate(lines) if ln.startswith("Ticker,")), None)
    if hdr is None:
        raise ValueError("holdings header not found")
    body = []
    for ln in lines[hdr:]:
        if not ln.strip():
            break
        body.append(ln)
    out = []
    for r in csv.DictReader(io.StringIO("\n".join(body))):
        if (r.get("Asset Class") or "").strip() != "Equity":
            continue
        raw = (r.get("Ticker") or "").strip()
        if raw in ("", "-"):
            continue
        w = _float(r.get("Weight (%)") if "Weight (%)" in r else r.get("Market Weight"))
        row = _row(raw, r.get("Name") or "", w, not _US_EXCHANGE.search(r.get("Exchange") or ""))
        if row:
            out.append(row)
    if not out:
        raise ValueError("no holdings parsed")
    return {"symbol": sym, "as_of": as_of, "source": "iShares", "rows": out}


def _ishares(sym: str) -> dict:
    text = _download(_ISHARES_URL.format(pid=_ISHARES_ID[sym]), "text/csv,*/*").decode("utf-8-sig", "replace")
    if text.lstrip().startswith("<"):
        raise ValueError("iShares answered a web page, not the holdings file")
    return _parse_ishares(text, sym)


def _parse_vaneck(rows: list[dict[str, str]], sym: str) -> dict:
    """VanEck's daily workbook (``_xlsx_rows``): row 1 ``Daily Holdings (%)  12/07/2026``, a header
    with ``Ticker`` / ``Holding Name`` / ``Asset Class`` / ``% of Net Assets`` ("15.94%"), cash lines
    (``Cash Bal`` per currency, ``Cash``) and a disclaimer last. Stocks only; a ticker with a space
    is a foreign listing ("BAYN GR")."""
    as_of = None
    for r in rows[:4]:
        for v in r.values():
            m = re.search(r"(\d{2})/(\d{2})/(\d{4})", v)
            if m:
                as_of = f"{m.group(3)}-{m.group(1)}-{m.group(2)}"
    hdr = next((i for i, r in enumerate(rows) if "Ticker" in r.values() and "% of Net Assets" in r.values()), None)
    if hdr is None:
        raise ValueError("holdings header not found")
    col = {v: k for k, v in rows[hdr].items()}
    out = []
    for r in rows[hdr + 1:]:
        if (r.get(col.get("Asset Class", ""), "") or "").strip() != "Stock":
            continue
        raw = (r.get(col["Ticker"], "") or "").strip()
        row = _row(raw, r.get(col.get("Holding Name", ""), ""), _pct(r.get(col["% of Net Assets"], "")), " " in raw)
        if row:
            out.append(row)
    if not out:
        raise ValueError("no holdings parsed")
    return {"symbol": sym, "as_of": as_of, "source": "VanEck", "rows": out}


def _vaneck(sym: str) -> dict:
    blob = _download(_VANECK_URL.format(sym=sym.lower()), "*/*", cookies=True, timeout=30)
    return _parse_vaneck(_xlsx_rows(blob), sym)


def _parse_globalx(text: str, sym: str) -> dict:
    """Global X's full-holdings CSV: line 2 ``Fund Holdings Data as of 12/07/2026``, a header starting
    ``% of Net Assets,Ticker,Name,...``, rows in no particular order, a quoted disclaimer last. A line
    with no ticker is cash / a currency / a payable (weights can be negative); a ticker with a space
    is a foreign listing ("6861 JP", "CCO CN")."""
    lines = text.splitlines()
    as_of = None
    for ln in lines[:4]:
        m = re.search(r"as of (\d{2})/(\d{2})/(\d{4})", ln)
        if m:
            as_of = f"{m.group(3)}-{m.group(1)}-{m.group(2)}"
    hdr = next((i for i, ln in enumerate(lines) if ln.startswith("% of Net Assets")), None)
    if hdr is None:
        raise ValueError("holdings header not found")
    out = []
    for r in csv.DictReader(io.StringIO("\n".join(lines[hdr:]))):
        w = _float(r.get("% of Net Assets"))
        raw = (r.get("Ticker") or "").strip()
        if w is None or not raw:
            continue
        row = _row(raw, r.get("Name") or "", w, " " in raw)
        if row:
            out.append(row)
    if not out:
        raise ValueError("no holdings parsed")
    out.sort(key=lambda h: -h["weight"])
    return {"symbol": sym, "as_of": as_of, "source": "Global X", "rows": out}


def _globalx(sym: str) -> dict:
    """The file name carries the holdings date and today's is not up until the evening: step back a
    day at a time (a week at most) until one answers."""
    today = _dt.date.today()
    for back in range(0, 8):
        d = today - _dt.timedelta(days=back)
        try:
            blob = _download(_GLOBALX_URL.format(sym=sym.lower(), ymd=d.strftime("%Y%m%d")), "text/csv,*/*")
        except urllib.error.HTTPError as exc:
            if exc.code == 404:
                continue
            raise
        return _parse_globalx(blob.decode("utf-8-sig", "replace"), sym)
    raise ValueError("no Global X holdings file in the last week")


_FT_FOREIGN = re.compile(r"^[A-Z0-9]+\.[A-Z]{2}$")       # HO.FP, 4704.JP, OTEX.CN
_TAGS = re.compile(r"<[^>]+>")


def _parse_firsttrust(page: str, sym: str) -> dict:
    """First Trust's holdings page: the one ``<table class="fundSilverGrid">`` - Security Name |
    Identifier | CUSIP | Classification | Shares | Market Value | Weighting ("4.40%"); cash lines
    carry a ``$USD``-style identifier; "Holdings of the Fund as of 12/7/2026" above it."""
    as_of = None
    m = re.search(r"as of (\d{1,2})/(\d{1,2})/(\d{4})", page)
    if m:
        as_of = f"{m.group(3)}-{int(m.group(1)):02d}-{int(m.group(2)):02d}"
    t = re.search(r'<table[^>]*class="[^"]*fundSilverGrid[^"]*"[^>]*>(.*?)</table>', page, re.S | re.I)
    if not t:
        raise ValueError("holdings table not found")
    out = []
    for tr in re.findall(r"<tr[^>]*>(.*?)</tr>", t.group(1), re.S | re.I):
        cells = [_html.unescape(_TAGS.sub("", c)).strip() for c in re.findall(r"<td[^>]*>(.*?)</td>", tr, re.S | re.I)]
        if len(cells) < 7:
            continue
        name, ident, weight = cells[0], cells[1].upper(), _pct(cells[6])
        if not ident or ident.startswith("$") or weight is None:
            continue
        row = _row(ident, name, weight, bool(_FT_FOREIGN.match(ident)))
        if row:
            out.append(row)
    if not out:
        raise ValueError("no holdings parsed")
    return {"symbol": sym, "as_of": as_of, "source": "First Trust", "rows": out}


def _firsttrust(sym: str) -> dict:
    """The page stalls now and then (a read that hangs, then answers in 2 s on the retry)."""
    last: Exception | None = None
    for _attempt in range(3):
        try:
            page = _download(_FIRSTTRUST_URL.format(sym=sym), "text/html,*/*", timeout=20).decode("utf-8", "replace")
            return _parse_firsttrust(page, sym)
        except (urllib.error.URLError, TimeoutError, OSError) as exc:
            last = exc
    raise last or ValueError("First Trust did not answer")


def _parse_vanguard(data: dict, sym: str) -> dict:
    """Vanguard's holdings JSON: ``latestEffectiveDate`` names the month-end and keys the block whose
    ``equity`` list has ``ticker`` / ``holdingName`` / ``percentOfFunds``. Month-end, not daily - the
    source says so."""
    as_of = data.get("latestEffectiveDate")
    block = data.get(as_of) or {} if as_of else {}
    out = []
    for h in block.get("equity") or []:
        row = _row(h.get("ticker") or "", h.get("holdingName") or "", _float(h.get("percentOfFunds")), False)
        if row:
            out.append(row)
    if not out:
        raise ValueError("no holdings parsed")
    out.sort(key=lambda r: -r["weight"])
    return {"symbol": sym, "as_of": as_of, "source": "Vanguard (month-end)", "rows": out}


def _vanguard(sym: str) -> dict:
    data = json.loads(_download(_VANGUARD_URL.format(port=_VANGUARD_PORT[sym]), "application/json").decode("utf-8"))
    return _parse_vanguard(data, sym)


def reader_for(sym: str):
    """The issuer reader for a fund, or None when no source is wired."""
    s = (sym or "").strip().upper()
    if s in _SSGA_FUNDS:
        return _ssga
    if s in _INVESCO_FUNDS or s in _INVESCO_CUSIP:
        return _invesco
    if s in _ISHARES_ID:
        return _ishares
    if s in _VANECK_FUNDS:
        return _vaneck
    if s in _GLOBALX_FUNDS:
        return _globalx
    if s in _FIRSTTRUST_FUNDS:
        return _firsttrust
    if s in _VANGUARD_PORT:
        return _vanguard
    return None


_HOLD_MEM: dict[str, tuple[float, dict]] = {}


def holdings(etf: str) -> dict:
    """{symbol, as_of, source, rows:[{symbol, name, weight}], error, stale}.

    Order of preference: memory, disk (both 12h), the issuer, and — if the issuer
    fails — the last good copy on disk however old, marked ``stale``. A day-old
    book is far more useful than an empty panel, and the as-of date says how old.
    """
    sym = (etf or "").strip().upper()
    base = {"symbol": sym, "as_of": None, "source": None, "rows": [],
            "error": None, "stale": False}
    reader = reader_for(sym)
    if reader is None:
        return {**base, "error": _NO_SOURCE.get(sym) or f"No holdings source is wired for {sym or 'this fund'}."}

    now = time.time()
    hit = _HOLD_MEM.get(sym)
    if hit and now - hit[0] <= HOLDINGS_TTL_S:
        return hit[1]
    path = _CACHE_DIR / f"etf_holdings_{sym.lower()}.json"
    disk = _read_json(path)
    if disk and disk.get("rows") and now - float(disk.get("fetched_at", 0)) <= HOLDINGS_TTL_S:
        data = {**base, **disk}
        _HOLD_MEM[sym] = (float(disk["fetched_at"]), data)
        return data
    try:
        fresh = reader(sym)
    except Exception:  # noqa: BLE001
        if disk and disk.get("rows"):
            return {**base, **disk, "stale": True}
        return {**base, "error": f"Couldn't load {sym}'s holdings from the issuer right now."}
    data = {**base, **fresh, "fetched_at": now}
    _HOLD_MEM[sym] = (now, data)
    _write_json(path, data)
    return data


# ── performance, warmed in the background ───────────────────────────────────

_PERF_LOCK = threading.Lock()
_PERF_RUNNING: set[str] = set()
_PERF_FAILED: dict[str, float] = {}


def _walk(key: str, url: str) -> None:
    from resources import finviz_screener as fv

    try:
        rows = fv.fetch_performance_rows(url, cache_ttl_s=PERF_TTL_S,
                                         page_sleep_s=0.3, force_refresh=True)
        with _PERF_LOCK:
            if rows:
                _PERF_FAILED.pop(key, None)
            else:
                _PERF_FAILED[key] = time.time()
    except Exception:  # noqa: BLE001
        with _PERF_LOCK:
            _PERF_FAILED[key] = time.time()
    finally:
        with _PERF_LOCK:
            _PERF_RUNNING.discard(key)


def _perf_rows(etf: str, extra_filters: str = "") -> tuple[list[dict], str]:
    """(rows, state) — state is 'ready', 'loading' or 'failed'. Never blocks: a
    cold cache starts ONE background walk per index (concurrent clicks share it).

    ``extra_filters`` = the member's Finviz criteria codes (see
    industry.parse_finviz_filters), ANDed into the index screen — so the walk
    returns only the index members matching them, and the caller keeps only
    holdings the walk returned. A filtered walk is its own cache key."""
    from resources import finviz_screener as fv

    code = _PERF_INDEX.get(etf, "idx_sp500")
    extra = (extra_filters or "").strip()
    key = f"{code},{extra}" if extra else code
    url = _PERF_URL.format(code=key)
    rows = fv.fetch_performance_rows(url, cache_ttl_s=PERF_TTL_S, cache_only=True)
    if rows:
        return rows, "ready"
    with _PERF_LOCK:
        failed_at = _PERF_FAILED.get(key)
        if failed_at and time.time() - failed_at < _FAIL_BACKOFF_S:
            return [], "failed"
        if key not in _PERF_RUNNING:
            _PERF_RUNNING.add(key)
            threading.Thread(target=_walk, args=(key, url), daemon=True,
                             name=f"etf-perf-{code}").start()
    return [], "loading"


# ── the panel ───────────────────────────────────────────────────────────────

def _etf_name(sym: str) -> str:
    from .etf import ETF_UNIVERSE, INDEX_ETFS

    return dict(ETF_UNIVERSE + INDEX_ETFS).get(sym, sym)


def _etf_full_name(sym: str) -> str:
    from .etf import etf_full_name

    return etf_full_name(sym)


# Setup ranking costs one daily-bar fetch per holding (concurrent, cached 15 min,
# shared with the charts). A sector SPDR holds 25-80 names — a few seconds cold.
# SPY holds 500: rank its heaviest RANK_CAP only, and say so in the panel, rather
# than make the first click wait a minute for the tail of the index.
RANK_CAP = 150


def components(etf: str, sort: str = DEFAULT_SORT, *, extra_filters: str = "",
               enabled: dict | None = None, rank_cap: int = RANK_CAP) -> dict:
    """Everything _sector_basket.html renders: the fund's holdings, each joined to
    its performance, FILTERED by the member's Finviz criteria (``extra_filters``,
    when set — only holdings the filtered index screen returns are kept) and
    RANKED by the member's switched-on setup conditions (``enabled``, the same
    {c1..c4} the industry list uses; all off = plain performance order).

    Without a filter, a holding Finviz has no row for keeps its weight and sorts to
    the bottom of a performance sort rather than being dropped — the fund still
    owns it. While a FILTERED walk is still loading, no rows are returned (the panel
    polls) — an unfiltered list would be the wrong answer to the filter.
    """
    sym = (etf or "").strip().upper()
    sort = sort if sort in _SORT_FIELD else DEFAULT_SORT
    extra = (extra_filters or "").strip()
    hold = holdings(sym)
    perf_rows, perf_state = _perf_rows(sym, extra) if hold["rows"] else ([], "ready")
    perf = {r["symbol"]: r for r in perf_rows}

    rows = []
    for h in hold["rows"]:
        p = perf.get(h["symbol"]) or {}
        if extra and not p:
            continue          # filtered: only what the filtered screen returned
        rows.append({
            "symbol": h["symbol"], "chart_symbol": chart_symbol(h["symbol"]),
            # Finviz's "NVIDIA Corp" reads better than the issuer's "NVIDIA CORP"
            "name": p.get("company") or h["name"].title(),
            "weight": h["weight"], "price": p.get("price"),
            "chg_1d": p.get("chg_1d"), "perf_1w": p.get("perf_1w"),
            "perf_1m": p.get("perf_1m"), "perf_3m": p.get("perf_3m"),
            "perf_ytd": p.get("perf_ytd"),
        })
    field = _SORT_FIELD[sort]
    # the chosen window first — it is the tie-breaker under the ranking below
    rows.sort(key=lambda r: (r[field] is None, -(r[field] or 0.0), r["symbol"]))

    ranked = bool(rows and enabled and any(enabled.values()))
    capped = None
    if ranked:
        from . import ema_setup as es

        heaviest = sorted(rows, key=lambda r: -(r["weight"] or 0.0))[:rank_cap]
        if len(rows) > len(heaviest):
            capped = len(heaviest)
        scope = {r["symbol"] for r in heaviest}
        st = es.setups_for_many([r["symbol"] for r in heaviest], deep=es.needs_deep(enabled))
        for r in rows:
            if r["symbol"] in scope:
                r["setup"] = st.get(r["symbol"]) or es._blank()
                r["rank"] = es.rank(r["setup"], enabled)
            else:
                r["setup"] = es._blank("outside the ranked heaviest holdings")
                r["rank"] = {"score": None, "met": {}, "chips": [], "gated": False,
                             "summary": "not ranked (outside the %d heaviest)" % rank_cap}
        # stable: rows already carry the window order, so equal scores keep it
        rows.sort(key=lambda r: (r["rank"]["score"] is None, -(r["rank"]["score"] or 0)))

    return {
        "etf": sym, "etf_name": _etf_name(sym), "etf_full_name": _etf_full_name(sym), "rows": rows,
        "sort": sort, "sorts": SORTS, "perf_field": field, "perf_label": _SORT_LABEL[sort],
        "as_of": hold["as_of"], "source": hold["source"], "stale": hold["stale"],
        "error": hold["error"], "perf_state": perf_state, "filtered": bool(extra),
        "ranked": ranked, "rank_cap": capped,
        "n_priced": sum(1 for r in rows if r["chg_1d"] is not None),
    }
