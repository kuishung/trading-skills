"""v4.306 (the user: "for intraday trader they need to see exactly what happen to market sentiment when it is
announced ... i need the link for user to go to monitor the announcement in realtime"): the live / source / stream
links per release, on the Calendar day panel and in the digest lines."""
from __future__ import annotations

import datetime as _dt

from app.services import cal_alerts, event_links


def test_the_links_per_release_title():
    day = _dt.date(2026, 12, 4)
    assert event_links.live_url(day) == "https://www.forexfactory.com/calendar?day=dec4.2026"
    assert event_links.source_for("Non Farm Payrolls") == ("BLS Employment Situation", "https://www.bls.gov/news.release/empsit.nr0.htm")
    assert event_links.source_for("Core Inflation Rate YoY")[1] == "https://www.bls.gov/cpi/"
    assert event_links.source_for("Core PCE Price Index MoM")[0] == "BEA Personal Income and Outlays"
    assert event_links.source_for("GDP Growth Rate QoQ Adv")[1].startswith("https://www.bea.gov/data/gdp")
    assert event_links.source_for("Fed Interest Rate Decision")[0] == "Federal Reserve press releases"
    assert event_links.source_for("Baker Hughes Oil Rig Count") is None            # no official match: the live link alone
    lk = event_links.links_for("Fed Interest Rate Decision", day)
    assert lk["stream"]["url"].startswith("https://www.youtube.com/@federalreserve") and lk["source"]
    assert event_links.links_for("Unemployment Rate", day)["stream"] is None


def test_the_digest_lines_carry_the_links():
    day = _dt.date(2026, 12, 4)
    rows = [{"title": "Non Farm Payrolls", "when": _dt.datetime(2026, 12, 4, 13, 30), "forecast": "150K", "previous": "119K"}]
    html, text = cal_alerts.words_macro(rows, day)
    assert '<a href="https://www.forexfactory.com/calendar?day=dec4.2026">live</a>' in html
    assert '<a href="https://www.bls.gov/news.release/empsit.nr0.htm">BLS Employment Situation</a>' in html
    assert "Non Farm Payrolls · forecast 150K · prior 119K · live <https://www.forexfactory.com/calendar?day=dec4.2026>" in text
    assert "BLS Employment Situation <https://www.bls.gov/news.release/empsit.nr0.htm>" in text
    h2, _ = cal_alerts.words_member(rows, [], day)
    assert ">live</a>" in h2
