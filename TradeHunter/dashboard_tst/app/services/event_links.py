"""Where to WATCH a macro release as it lands (v4.306).

The user: *"for intraday trader they need to see exactly what happen to market sentiment when it is announced. So in
the tradehunter, i need the link for user to go to monitor the announcement in realtime."* Every economic release
gets up to three links, on the Calendar page's day panel and in the daily digest lines:

* **live** - a live calendar that shows the actual against the forecast within seconds of the print
  (ForexFactory's day page; its URL carries the day, so the link opens on the right day);
* **source** - the official page that publishes the figure first (BLS, BEA, the Fed, the DOL, ISM, the Census
  Bureau, Michigan), matched by the release title the feed uses;
* **stream** - for the Fed decision only: the press conference, which is where the sentiment turns.

Matching is by title pattern, the same titles TradingView's feed gives (``calendars.economic_events``). A title with
no official match still gets the live link.
"""
from __future__ import annotations

import datetime as _dt
import re

LIVE_LABEL = "live"
_LIVE = "https://www.forexfactory.com/calendar?day={mon}{day}.{year}"
_MONTHS = ("jan", "feb", "mar", "apr", "may", "jun", "jul", "aug", "sep", "oct", "nov", "dec")
FED_STREAM = ("Fed press conference (live)", "https://www.youtube.com/@federalreserve/streams")

# (title pattern, label, url) - the first match wins; patterns are case-insensitive, anchored at the start
SOURCES: list[tuple[str, str, str]] = [
    (r"(core )?inflation rate|cpi\b|consumer price", "BLS CPI release", "https://www.bls.gov/cpi/"),
    (r"ppi\b|producer price", "BLS PPI release", "https://www.bls.gov/ppi/"),
    (r"non farm payrolls|nonfarm payrolls|unemployment rate|average hourly earnings|participation rate|u-6",
     "BLS Employment Situation", "https://www.bls.gov/news.release/empsit.nr0.htm"),
    (r"(core )?pce price|personal income|personal spending", "BEA Personal Income and Outlays",
     "https://www.bea.gov/data/income-saving/personal-income"),
    (r"gdp\b", "BEA GDP release", "https://www.bea.gov/data/gdp/gross-domestic-product"),
    (r"fed interest rate decision|fomc|fed press conference|interest rate projection|fed .*minutes",
     "Federal Reserve press releases", "https://www.federalreserve.gov/newsevents/pressreleases.htm"),
    (r"(initial|continuing) jobless claims", "DOL weekly claims", "https://www.dol.gov/ui/data.pdf"),
    (r"ism (manufacturing|services)", "ISM Report On Business",
     "https://www.ismworld.org/supply-management-news-and-reports/reports/ism-report-on-business/"),
    (r"retail sales", "Census retail sales", "https://www.census.gov/retail/sales.html"),
    (r"jolts", "BLS JOLTS", "https://www.bls.gov/jlt/"),
    (r"michigan consumer", "University of Michigan survey", "http://www.sca.isr.umich.edu/"),
    (r"durable goods", "Census durable goods", "https://www.census.gov/manufacturing/m3/index.html"),
    (r"housing starts|building permits", "Census new residential construction", "https://www.census.gov/construction/nrc/index.html"),
    (r"existing home sales", "NAR existing-home sales", "https://www.nar.realtor/research-and-statistics/housing-statistics/existing-home-sales"),
    (r"adp employment", "ADP National Employment Report", "https://adpemploymentreport.com/"),
]
_COMPILED = [(re.compile(p, re.IGNORECASE), label, url) for p, label, url in SOURCES]


def live_url(day: _dt.date) -> str:
    return _LIVE.format(mon=_MONTHS[day.month - 1], day=day.day, year=day.year)


def source_for(title: str) -> tuple[str, str] | None:
    """``(label, url)`` of the official page for a release title, or None."""
    t = (title or "").strip()
    for pat, label, url in _COMPILED:
        if pat.search(t):
            return label, url
    return None


def is_fed(title: str) -> bool:
    return bool(re.search(r"fed interest rate decision|fomc|fed press conference", title or "", re.IGNORECASE))


def links_for(title: str, day: _dt.date) -> dict:
    """``{"live": url, "source": {"label", "url"} | None, "stream": {"label", "url"} | None}``."""
    src = source_for(title)
    return {"live": live_url(day),
            "source": {"label": src[0], "url": src[1]} if src else None,
            "stream": {"label": FED_STREAM[0], "url": FED_STREAM[1]} if is_fed(title) else None}


def tails(title: str, day: _dt.date) -> tuple[str, str]:
    """The links as a line tail for the digests: Telegram HTML anchors, and Discord text with the URLs in angle
    brackets (so Discord shows no preview card for each)."""
    import html as _html

    lk = links_for(title, day)
    html = [f'<a href="{_html.escape(lk["live"])}">{LIVE_LABEL}</a>']
    text = [f"{LIVE_LABEL} <{lk['live']}>"]
    for k in ("source", "stream"):
        if lk[k]:
            html.append(f'<a href="{_html.escape(lk[k]["url"])}">{_html.escape(lk[k]["label"])}</a>')
            text.append(f"{lk[k]['label']} <{lk[k]['url']}>")
    return " · ".join(html), " · ".join(text)
