"""v4.292 (the user: "the candle colour used in the chart is not the same with the tradingview red and green,
please make the same"): every candlestick series in the web app - the MATP price chart, the pattern detail
chart and the Option Finder chart - uses TradingView's own candle colours, #26a69a up and #ef5350 down."""
from __future__ import annotations

from pathlib import Path

import pytest

ROOT = Path(__file__).resolve().parents[1] / "app"
TV_UP, TV_DOWN = "#26a69a", "#ef5350"


@pytest.mark.parametrize("rel", [
    "templates/_price_chart.html",
    "templates/pattern_detail.html",
    "static/of_chart.js",
])
def test_the_candles_are_tradingviews_green_and_red(rel):
    src = (ROOT / rel).read_text(encoding="utf-8")
    assert "addCandlestickSeries(" in src
    assert "upColor: '%s'" % TV_UP in src and "wickUpColor: '%s'" % TV_UP in src
    assert "downColor: '%s'" % TV_DOWN in src and "wickDownColor: '%s'" % TV_DOWN in src
    # the old Tailwind emerald / red / rose candles are gone
    for old in ("upColor: '#10b981'", "downColor: '#ef4444'", "upColor: '#34d399'", "downColor: '#fb7185'"):
        assert old not in src
