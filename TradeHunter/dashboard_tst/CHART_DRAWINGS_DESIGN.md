# Chart drawings - TradingView's drawing tools on every candle chart

**Status: BUILDING (v4.295, 2026-12-01).** The user: *"i need the drawing tool in the chart, the same tool in
tradingview"*, and, asked: on **every candle chart**; tools = **lines** (trend, ray, extended, horizontal, vertical),
**rectangle zones**, **Fibonacci retracement**, **text and measure**; *"by default user see own drawing and can edit
them, but can select to see other user drawing but cannot change other user drawings."*

## 1. What exists already (and is kept)

- The MATP price chart (`templates/_price_chart.html`, included by the Watchlist pane, the Sector chart and the
  Curated chart) has had a drawing layer since v4.9x: a canvas overlay over lightweight-charts, a vertical toolbar
  (cursor, horizontal line, trend line, rectangle, the **trade setup** tool, eraser, clear), date-anchored points,
  selection / handles / drag, a coordinate editor, and persistence **on the server** per member and ticker.
- The store: table `chart_drawings` - ONE row per (user, symbol) holding the shape list as JSON (`models.ChartDrawing`),
  `GET/PUT /drawings/<SYM>` (`routes/drawings.py`), the body re-validated server side (`_clean_shapes`).
- A point is `{t, o, p}`: `t` = the key of the nearest bar (a daily chart: the date `YYYY-MM-DD`), `o` = a fractional
  offset in bars from it (so a point between bars or past the last bar round-trips), `p` = the price. Anchoring to
  the bar's key, not a logical index, keeps a shape where it was when tomorrow's bar arrives.

Nothing of that changes. The trade-setup tool stays the MATP chart's own (it is tied to ATR sizing, the curated
revisions and the setup editor).

## 2. What this adds

### 2.1 One store, every chart

Every candle chart reads and writes the SAME store, so a line drawn on the Option Finder chart is on the Watchlist
chart of that ticker, and the other way round:

| Chart | File | Layer |
|---|---|---|
| MATP price chart (Watchlist / Sector / Curated) | `_price_chart.html` | its own layer, EXTENDED with the new tools |
| Option Finder chart + its own window | `static/of_chart.js`, `options.html`, `options_finder_chart.html` | `static/th_draw.js` (new, shared) |
| Pattern detail chart (`/patterns/<id>`) | `pattern_detail.html` | `static/th_draw.js` |

The store key is the symbol for DAILY bars (as today, so every existing drawing is found) and `SYM@TF` for an
intraday chart (`tf` = `5min` / `3min` / `1min`, the pattern chart's other timeframes): shapes drawn on a 5-minute
chart are anchored to 5-minute bars and would land nowhere sensible on a daily chart. `GET/PUT /drawings/<SYM>?tf=`.

### 2.2 Shapes (the store's schema, validated in `routes/drawings.py::_clean_shapes`)

| type | points | extra | meaning |
|---|---|---|---|
| `hline` | `p` | | horizontal line at a price (unchanged) |
| `tline` | `a`, `b` | | trend line segment (unchanged) |
| `ray` | `a`, `b` | | a line from `a` through `b`, extended to the right only |
| `xline` | `a`, `b` | | a line through `a` and `b`, extended both ways |
| `vline` | `a` | | vertical line at a bar (`a.p` is kept but not used) |
| `rect` | `a`, `b` | | rectangle zone (unchanged) |
| `fib` | `a`, `b` | | Fibonacci retracement from `a` (0 %) to `b` (100 %): 0, 23.6, 38.2, 50, 61.8, 78.6, 100 |
| `text` | `a` | `text` (1-200 chars) | a note anchored at a point |
| `trade` | `a`, `b` | `sl`, `pt`, `lvl`, `off`, `kind`, `rr` | the MATP chart's trade setup (unchanged) |

Every shape may carry a **style**: `c` = colour `#rrggbb`, `w` = width 1-4, `s` = `solid` | `dash`. Missing = the
layer's default (sky blue, 1.5 px, solid). The **measure** tool is not a shape: it shows the price change, the %
and the number of bars between two points while the pointer is held and until the next click, and stores nothing.
Unknown keys are dropped on write, as before; `MAX_SHAPES` = 200 per key.

### 2.3 Other members' drawings (read-only)

`GET /drawings/<SYM>/others?tf=` returns `{"members": [{"id", "name", "shapes"}]}` for every OTHER member with
shapes on that key (a member's own list never appears there). The toolbar's **"others" toggle** (two-heads icon)
shows them under the member's own drawings, dimmed and never selectable - no handle, no drag, no delete; a hover
shows the owner's name. The toggle's state is remembered per browser (`localStorage th:drawOthers`). Only the
member's own list is ever PUT; the server scopes every write by `user_id`, so a member cannot change another's
drawings whatever the client sends.

### 2.4 The toolbar (TradingView's left rail, the same on every chart)

Vertical, top-left of the chart: cursor, trend line, ray, extended line, horizontal line, vertical line, rectangle,
Fibonacci, text, measure, eraser, clear all, then the "others" toggle and the save pip. The MATP chart keeps its
trade-setup button in the same rail. One shape per tool pick, then back to the cursor (as the MATP layer does).
Cursor: click selects (handles), drag a body moves it, drag a handle reshapes it, `Delete` removes it, `Esc` drops
the tool / selection, double-click opens the small properties box (colour swatches, width, solid / dashed, the text
of a note, delete). Keyboard shortcuts as TradingView's where they do not collide with the page: `Alt+T` trend
line, `Alt+H` horizontal, `Alt+V` vertical, `Alt+F` Fibonacci.

### 2.5 `static/th_draw.js` (the shared layer)

`new THDraw(el, chart, series, {symbol, tf, bars, light, blocked})`: a canvas overlay (`pointer-events: none`) plus
pointer listeners on the chart container in the BUBBLE phase, so a host that catches the pointer first in the
capture phase (the Option Finder chart's Entry / Target / Worst drag) wins when it takes the press, and the layer
sees only what the host let through. `blocked()` lets the host say "not now" (a finder line is being dragged);
the host asks `draw.busy()` (a tool is active or a shape is grabbed) before it starts a drag of its own.
`setBars(rows)` re-anchors; `setSymbol(sym, tf)` reloads the store; `destroy()` unbinds. Bars are keyed by
`String(bar.time)` (a date on daily charts, the bar's unix time on intraday ones), and a point's `t` is that key.

## 3. Out of scope (next steps, if asked)

Brush / arrows / channels / pitchfork; per-shape locking; a list of the drawings; sharing a drawing into a
discussion; one layer for the MATP chart too (its own layer and `th_draw.js` paint the same schema the same way
today - consolidating them is a refactor of the Watchlist chart, not done here).
