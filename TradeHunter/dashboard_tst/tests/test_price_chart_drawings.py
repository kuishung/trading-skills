"""v4.295: the MATP price chart's drawing layer carries TradingView's tool set.

Needle tests on ``app/templates/_price_chart.html`` (a Jinja template, so its JS cannot be
imported): the new tool ids, the read-only "others" layer, the Fibonacci levels, the
Alt-key shortcuts and the style swatches must all be in the layer - CHART_DRAWINGS_DESIGN.md
§2.2-§2.4 is the contract, and a later edit that drops one of them should fail here.
"""
from pathlib import Path

TPL = Path(__file__).resolve().parents[1] / "app" / "templates" / "_price_chart.html"


def test_price_chart_has_tradingview_tool_set():
    src = TPL.read_text(encoding="utf-8")
    # the new shapes, each a toolbar button and painted by the layer
    for tool in ("ray", "xline", "vline", "fib", "text", "measure"):
        assert "id: '%s'" % tool in src, tool
        assert "'%s'" % tool in src.split("function paint(ctx, d, w, h, sel)")[1], tool
    # Fibonacci retracement: TradingView's levels and colours
    assert "var FIB_LEVELS = [[0, '#787b86'], [0.236, '#f23645'], [0.382, '#ff9800'], [0.5, '#4caf50']," in src
    assert "[0.618, '#089981'], [0.786, '#00bcd4'], [1, '#787b86']]" in src
    # the measure tool is never stored
    assert "if (pending.type === 'measure') measure = pending;" in src
    # Alt+T / H / V / F, only while the chart is hovered (after the hovered guard)
    keys = src.split("if (!hovered) return;")[1]
    assert "{ KeyT: 'tline', KeyH: 'hline', KeyV: 'vline', KeyF: 'fib' }" in keys
    # the style row's eight swatches
    assert ("var SWATCHES = ['#38bdf8', '#f59e0b', '#22c55e', '#ef4444', '#a855f7', "
            "'#f472b6', '#e2e8f0', '#64748b'];") in src


def test_price_chart_others_layer_is_read_only():
    src = TPL.read_text(encoding="utf-8")
    assert "fetch(URL_ + '/others', { credentials: 'same-origin' })" in src
    assert "localStorage.getItem('th:drawOthers') === '1'" in src
    assert "localStorage.setItem('th:drawOthers', showOthers ? '1' : '0')" in src
    assert "Show other members' drawings (read-only)" in src
    # painted dimmed, and hit() only ever walks the member's own list
    assert "ctx.globalAlpha = 0.5;" in src
    hit = src.split("function hit(x, y) {")[1].split("\n    }\n")[0]
    assert "others" not in hit


def test_the_matp_calculation_day_sits_under_the_axis_label():
    """v4.296 (the user: "make it cal xx.xx.xxxx below the MATP wordings in the chart")."""
    html = TPL.read_text(encoding="utf-8")
    for needle in ("calTag.className = 'matp-cal';", "return 'cal ' + p2(d.getDate()) + '.' + p2(d.getMonth() + 1) + '.' + d.getFullYear();",
                   "var MATP_AS_OF = {{ (chart_as_of.strftime('%Y-%m-%dT%H:%M:%S') if (chart_as_of is defined and chart_as_of) else None)|tojson }};",
                   "position:absolute;right:2px;", "calText = calWords(new Date().toISOString());"):
        assert needle in html, needle
