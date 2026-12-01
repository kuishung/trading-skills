"""v4.295 (CHART_DRAWINGS_DESIGN.md): /static/th_draw.js - the TradingView-style drawing layer shared by the Option
Finder chart and the pattern detail chart (the MATP price chart has its own layer painting the same schema)."""
from __future__ import annotations

from pathlib import Path

ROOT = Path(__file__).resolve().parents[1] / "app"


def test_the_layer_has_the_tools_the_store_and_the_others_toggle():
    js = (ROOT / "static" / "th_draw.js").read_text(encoding="utf-8")
    for tool in ("cursor", "tline", "ray", "xline", "hline", "vline", "rect", "fib", "text", "measure", "erase", "clear", "others"):
        assert "{id: '%s'," % tool in js, tool
    for needle in ("window.THDraw = THDraw;", "var FIB = [0, 0.236, 0.382, 0.5, 0.618, 0.786, 1];",
                   "'/drawings/' + encodeURIComponent(this.symbol) + (tail || '') + '?tf='", "this.url('/others')",
                   "ls('th:drawOthers'", "ctx.globalAlpha = 0.5;",                     # others: dimmed, never hit-tested
                   "THDraw.prototype.busy = function ()", "THDraw.prototype.setSymbol = function (sym, tf)",
                   "var KEYS = {t: 'tline', h: 'hline', v: 'vline', f: 'fib'};",      # Alt+T / H / V / F
                   "el.addEventListener('pointerdown', this._on.down);",               # bubble phase: the host's capture wins
                   "THDraw.prototype._paintMeasure", "var SWATCHES = [",
                   # v4.298: the double-click box carries the price(s) to type in
                   "inp.className = 'th-draw-price';", "if (d.type === 'hline') priceRow('Price', function () { return d.p; }",
                   "priceRow('A', function () { return d.a.p; }", "priceRow('B', function () { return d.b.p; }",
                   "if (first) { first.focus(); first.select(); }"):
        assert needle in js, needle
    assert "localStorage.setItem" in js and "method: 'PUT'" in js


def test_the_pattern_chart_mounts_the_layer_per_ticker_and_timeframe():
    html = (ROOT / "templates" / "pattern_detail.html").read_text(encoding="utf-8")
    assert '<script src="/static/th_draw.js?v={{ version }}"></script>' in html
    assert "new THDraw(el, chart, series, { symbol: '', tf: 'daily' })" in html
    assert "DRAW.setSymbol(sym, tf);" in html and "DRAW.setBars(loaded.map(" in html
