# dashboard_tst/ — operational UI (trend & swing trading)

The **trend & swing** dashboard. FastAPI + WebSocket backend, static
HTML/Tailwind frontend, served on **port 8001**. Runs as a SEPARATE
process alongside the intraday dashboard (`dashboard_intraday/`, port
8000) — both can run at the same time.

Created 2026-05-29 as an **independent copy** of
`dashboard_intraday/server.py` (user request: *"I want to wire another
dashboard call dashboard_tst which is for trend and swing trading"*).
The copy is the working baseline; content is being trimmed / extended
to the trend-and-swing workflow per ongoing user direction.

## Relationship to dashboard_intraday/

| | dashboard_intraday | dashboard_tst |
|---|---|---|
| Port | 8000 | **8001** |
| Purpose | Intraday bot control + DITP/GUNS scanner | Trend & swing trading |
| Bot lifecycle (orchestrator) | **Owns it** — auto-start, ON/OFF, ARM | **None** — auto-start disabled |
| Code | canonical | independent copy, diverging |

**Hard rule (CLAUDE.md):** only ONE dashboard may control the live
orchestrator, because the per-strategy state flags don't coordinate
across processes. `dashboard_tst` therefore has `_auto_start_loop`
**omitted from its lifespan** — it never spawns `execution/orchestrator.py`.
It's a read-only observer + trend/swing scanner. The bot start/stop
endpoints still exist (inherited from the copy) but must not be used
from this dashboard.

## Contents

- `server.py` — FastAPI app on port 8001. Same endpoint surface as the
  intraday server MINUS the auto-start coroutine. sys.path bootstrap
  adds `dashboard_tst` (not `dashboard_intraday`). `title="dashboard_tst
  (trend & swing)"`.
- `web/index.html` — single-page UI (copied from intraday; branding
  updated to "TST · trend & swing"). Uses RELATIVE API URLs so it works
  on 8001 automatically.
- `start_dashboard.bat` / `stop_dashboard.bat` / `_supervise_dashboard.bat`
  — Windows launchers, port 8001, ASCII-only, `%~dp0`-relative.
- `setup_launcher.py` — one-time installer. Drops `TST Dashboard.lnk` /
  `TST Dashboard (stop).lnk` (distinct names from the intraday shortcuts
  so both can live on the Desktop). Gitignored, per-PC. Run once per PC:
  `py dashboard_tst/setup_launcher.py`.
- `app/` — **the collaboration platform** (FastAPI app, Phase 1 scaffold).
  Separate application from the legacy operational `server.py` fork. Run
  from this folder: `uvicorn app.main:app --reload`. Layout:
  `config.py` (env-driven settings, `TST_*`), `db.py` (SQLAlchemy;
  `TST_DATABASE_URL` → SQLite dev / Postgres prod), `models.py`
  (`User`/`MATPLevel`/`Setup`/`Comment`), `security.py` (PBKDF2 hashing +
  session auth + `require_user`/`require_admin`), `main.py` (app factory,
  admin bootstrap, `/health`, `/status`, `/`), `models.py` also has
  `Feedback`; `routes/` (`auth`, `studies`, `feedback` [the development
  comment board], `portfolio` [**the member's own open option spreads**, graded
  daily against their exit lines — `/portfolio`, menu key `positions`], admin-only
  `admin` with the **control-plane-only** swing-bot
  stubs), `services/` (`black_scholes.py` — working pure-math option
  pricing/prob-ITM; `bull_put.py` — the credit-spread playbook: entry selection
  plus the pure `monitor()` exit rule (delta line + % of max loss);
  `option_quotes.py` — **Cboe's public delayed chain WITH GREEKS, server-side**,
  no key and no broker session, which is what lets the daily sweep run without
  the member's TWS; `spread_monitor.py` — the I/O half: chain + position ->
  today's verdict, and the sweep that records it;
  `resources_bridge.py` — import seam to the shared
  `resources/`/`review/` library, Phase-tagged stubs), `templates/` +
  `static/`, `requirements.txt`, `.env.example`. Deps are per-PC
  (gitignored); the SQLite db (`*.db`) and `.env` are gitignored.
- `deploy/` — **deployment kit for Hermes (Cloudflare Tunnel model).**
  `run_app.ps1` (create venv [prefers py 3.12], install deps, launch uvicorn
  bound to 127.0.0.1), `setup_hermes_webapp_task.ps1` (the `TST-Dashboard-Web`
  service task), `update.ps1` (the refresh step: `git pull --ff-only` +
  restart the service — does NOT rely on `--reload`), `setup_hermes_autopull_task.ps1`
  (`TST-Dashboard-Autopull` — polls `update.ps1` every 5 min so pushes
  auto-deploy), `portfolio_daily_check.py` + `setup_portfolio_check_task.ps1`
  (**`TST-Portfolio-Check`** — the daily option-spread monitoring sweep; grades
  every member's open bull put spreads against their delta and max-loss exit
  lines and writes one `spread_checks` row per spread per trading day. Runs
  06:00 local = after the US close, same ET day, on both sides of DST. A task
  rather than a thread inside uvicorn so it has an exit code and a log),
  `cloudflared-config.example.yml` (named-tunnel ingress
  template → `localhost:8000`), and `status_check.ps1` (poll `/status` +
  task state). All ASCII-only, parse-clean. Also holds the **push reporters**
  that run where data lives and report into the app: `report_ingest_health.py`
  (parquet freshness, on Hermes) and `report_edgar_health.py` (EDGAR filing-corpus
  completeness, on **AI-Hermes** — folder-scans
  `C:\HermesSync\MarketResearch\QuarterlyReport` for missing quarters / stub MDs,
  POSTs `/api/ingest/edgar`; scheduled task).
- **Calculator — the option calculator + setup pairing (v4.150-4.151; contract
  `OPTION_CALCULATOR_DESIGN.md`, flow `design/option_calculator_flow.svg`).** The user's Excel
  strategy calculator as an engine, a page where a member types two prices (expected and
  worst-case) and gets the sheet's indicators for legs they picked or for the leg sets the
  pairing found per strategy family, and a Hermes lane that recomputes every saved setup
  after each Massive pass.
  - `app/services/option_calc.py` — the engine (`evaluate(legs, scenario)`, vectorised BSM);
    `calc_chain.py` (one symbol's last-pass chain -> engine legs); `calc_store.py` (member
    defaults in `User.prefs`, `option_calc_requests` / `option_calc_results`, migration
    `a7c3e91d5b24`, retention); `calc_pair.py` (direction -> families -> horizons -> window ->
    numpy scoring -> criteria -> ranked rows); `calc_worker.py` + `deploy/option_calc_worker.py`
    + `deploy/setup_option_calc_task.ps1` — the lane, task `TST-Option-Calc` (DEPLOY.md I);
    `calc_health.py` — the Settings -> Data Ingest card.
  - `app/services/cm_history_worker.py` + `deploy/cm_history_worker.py` +
    `deploy/setup_cm_history_task.ps1` — the Interpolated history lane, task `TST-CM-History`
    (DEPLOY.md J), keeping `vol_cm_store`'s per-ticker files up to date (v4.281);
    `cm_history_health.py` + `_cm_history_health.html` — its Settings -> Data Ingest card.
  - `app/routes/calc.py` + `calc.html` — the page (`/calc`, nav key `calc`) and `/calc/api/*`.
  - Tests: `test_option_calc.py`, `test_calc_store.py`, `test_calc_pair.py`, `test_calc_cli.py`,
    `test_calc_page.py`, `test_calc_health.py`.
- **Options — the Options Screener (v4.136; contract `OPTIONS_SCREENER_DESIGN.md`).** A
  Barchart-style screener over the whole US options market Massive covers: the Options
  Screener plus 32 strategy screeners, Set Filters / Results tabs, saved screeners per member.
  Every option / stock figure comes from **Massive** (formerly Polygon.io — Options Starter +
  Stocks Basic; earnings dates from Nasdaq via `calendars.py`); no bid/ask (prices are
  estimated from each contract's IV).
  - `app/routes/options_page.py` + `options.html` — the page (`/options?screen=`) and its JSON
    API under `/options/api/` (screens, spec, run, csv, status, saved). The engine is imported
    lazily, so the app boots without numpy (the page then says so).
  - `app/services/screener/` — the engine (numpy): `frame.py` (the market loaded into arrays,
    reloaded in the background after each finished pass), `fields.py` (every filter / column),
    `screens.py` (the 33 screens: legs, defaults, columns), `single.py`, `strategies.py`
    (vectorised pairing), `engine.py` (`screens`, `spec`, `run`, `csv`).
  - `app/screener_models.py` + `app/screener_db.py` — the screener's OWN database
    (`TST_SCREENER_DATABASE_URL`, default `screener.db` beside `tst.db`): `scr_contract` (~1M
    rows, replaced per underlying each pass), `scr_underlying`, `scr_underlying_daily`,
    `scr_universe`, `scr_pass`, `scr_status`; migrations in `alembic_screener/` +
    `alembic_screener.ini` (version table `alembic_version_screener`).
  - `app/services/flat_files.py` + `scr_flativ.py` (v4.138) — Massive Flat Files: the options
    day files (S3, kept under `state\flatfiles\`) and the per-day IV30 of every underlying
    worked out from them; the collector's "flat IV" lane files them as the IV history.
  - `app/services/opt_history.py` (v4.139) — the contract history: every day file as a Parquet
    file (one per session, in `TST_OPTION_HISTORY_DIR` / `MarketData\option_history`), written by
    the collector's "parquet" lane; reads one chain on a day or one contract's life.
    `vol_surface.py` + `contract_view.py` — the Options page's Volatility surface and Contract
    history tabs (`/options/api/surface`, `/options/api/history/*`); `vol_history.py` (v4.141) —
    each cell's own IV history behind the surface's colours and hover card
    (`/options/api/surface/history`). `option_history_view.py` +
    `templates/_option_history.html` — Settings -> Data Ingest -> Option History
    (`/finviz/option-history`): the download, the IV filing and the conversion.
  - `app/services/scr_collector.py` + `scr_store.py` — the Hermes market collector (universe
    from Massive's contract list daily, a market pass every 30 min in the session + one after
    the close, grouped daily stock bars, technicals, identity, earnings, IV history) and its
    store; `deploy/screener_collector.py` + `deploy/setup_screener_task.ps1` — task
    `TST-Options-Screener` (DEPLOY.md H).
  - `app/models.py` — `OptionScreen` (`option_screens`: saved screeners; migration
    `alembic/versions/3069a57385d1_option_screens.py`).
  - The basket data pipeline stays beside it, unchanged: `massive.py` (the REST client — v4.136
    added `option_underlyings`, `grouped_daily`, `reference_tickers`), `opt_massive.py`,
    `opt_store.py`, `opt_collector.py`, `black_scholes.py` (incl. `implied_vol`),
    `option_store.py`; `deploy/options_collector.py` (task `TST-Options-Collector`, DEPLOY.md G).
  - `bridge/` — the member IBKR bridge 2.0 (`ibkr_bridge.py`, `th_ibkr.py`). Not used for
    Options data; it stays for the legacy hidden pages (see `bridge/README.md`).
  - Tests: `test_screener_engine.py`, `test_screener_strategies.py`, `test_screener_frame.py`,
    `test_scr_store.py`, `test_scr_collector.py`, `test_screener_cli.py`, `test_clock_closures.py`,
    `test_flat_files.py`, `test_scr_flativ.py`, `test_opt_history.py`, `test_vol_surface.py`,
    `test_options_page.py`, `test_massive.py`, `test_opt_massive.py`,
    `test_opt_collector.py`, `test_opt_store.py`, `test_option_store.py`, `test_connector.py` +
    `test_th_ibkr.py` (the bridge).
  - **Removed in v4.135:** the whole v2 page and its screener — `services/{opt_rules,
    opt_screen, payoff, opt_legs}.py`, templates `_opt_{basket, rules, results, trade, status,
    help}.html` and `_payoff_chart.html`, the `--po-*` colours in `base.html`, tests
    `test_opt_rules.py`, `test_opt_screen.py`, `test_options_v2_page.py`, `test_payoff.py`.
  - **Removed in v4.134:** `services/opt_connector_pkg.py` (the connector zip) and
    `_opt_connector.html`; the IBKR read path of the collector.
  - **Removed in v4.133:** `services/{option_engine, chart_state, strike_picker,
    premium_gauge, order_ticket, option_exits, option_nightly, option_data,
    option_backfill, option_vol, option_sizing}.py`, `deploy/options_nightly.py`,
    `deploy/setup_options_nightly_task.ps1`, templates `_options_{card, read, vol, picks,
    chain, chart, ticket, positions_tab, rules, status, basket}.html`, tests
    `test_option_{engines, nightly, backfill, vol, data, prefs}.py`, `test_options_page.py`;
    and before release the Telegram ideas-push island — `services/{telegram_push,
    strategy_rules, option_words, option_prefs}.py`, `test_telegram_push.py` — with the v1
    golden fixtures `tests/fixtures/options/{expected, isrg, lrcx}.json` + `regen.py`.
- `DEPLOY.md` — **deployment runbook.** Active **Path B** (Hamachi VPN,
  `http://<server-hamachi-ip>:8000`, password auth, no domain/TLS — the VPN
  tunnel is encrypted) step-by-step: pull → `.env` → first run → firewall
  lock to the `25.0.0.0/8` Hamachi subnet → service install → members join
  → update loop. Plus the future **Path A** (public + Google) upgrade notes.
- `alembic/` + `alembic.ini` — **DB migrations.** `env.py` is wired to the
  app's `Base` + `TST_DATABASE_URL` (`render_as_batch=True` for SQLite ALTERs);
  `versions/` holds the migration scripts (baseline = `d555dc88d20b`). The app
  runs `alembic upgrade head` on startup (with safe onboarding for legacy DBs —
  see `app/db.py::init_db`). To add a schema change: edit the models, then
  `alembic revision --autogenerate -m "..."` from `dashboard_tst/`; it
  auto-applies on next start. **Never** add a column model-only — always a
  migration (per the CLAUDE.md data-handling rule).
- `DESIGN.md` — **product blueprint** (DRAFT, pre-implementation). The
  agreed vision: `dashboard_tst` as TradeHunter's trend & swing product +
  members-only, internet-facing collaboration platform (Finviz → MATP/MBP
  quarterly → pattern study → collaborate on entry/SL/PT → Black-Scholes
  option win-rate → parquet backtest), driving its own trend-swing bot
  that journals/reviews/self-improves via the shared Layer 4/5 code.
  Captures the roof model, the swing-bot gating/clientId/state plan, the
  public/trusted security split (control plane vs execution plane), the
  reuse map, a phased roadmap, and the still-OPEN decisions. Read this
  before building anything here.

## URLs

- `http://localhost:8001/` — main dashboard
- `http://localhost:8001/snapshot` — JSON snapshot (state + health)

## Run

```
py dashboard_tst/server.py
```
or `dashboard_tst\start_dashboard.bat` (with restart supervisor).

## Status / TODO

This is a fresh fork. The trend & swing content (which panels, which
scanner, which setups) is being defined by the user. Likely first
additions:
- The `resources/trend_state.py` 4-state classifier (UPTREND / DOWNTREND
  / CONSOLIDATION / SIDEWAYS) surfaced as a sortable universe board.
- Swing-trade setup family tab(s) once swing strategies are taught
  (none coded yet — DITP/GUNS are intraday).

Intraday-specific UI inherited from the copy (gating drawer, bot
controls, intraday scanner setups) will be trimmed as the trend/swing
surface takes shape.

## Changelog

> **Release rule:** every changelog bump here MUST also bump `app/__init__.py`
> `__version__` — that constant is the version shown on the login page / nav / `/status`
> (it is NOT derived from git). They drifted (README hit v3.66 while the app still
> reported 3.60); keep them in lockstep.

### 2026-12-08 - v4.317: holdings for the industry ETFs - a reader per issuer

The user opened ITB's holdings window and saw "ITB · ITB - No holdings source is wired for ITB." Two fixes.
**The name:** `holdings_table` now names the fund through `multi_fund` (short + full name), so the window's
header reads "ITB · Home construction". **The holdings:** `services/etf_holdings.py` has a reader for every
issuer of the 38 industry funds (`reader_for(sym)`), each checked against the issuer's live file on 2026-12-08:
State Street's daily workbook for the nine SPDR industry funds (same URL as the sector set); **Invesco by CUSIP**
for TAN / PEJ (the API answers QQQ by ticker but HTTP 500 for the others; the CUSIP is the product page's
`<meta name="cusip">`); **iShares** - the plain `https://www.ishares.com/us/products/<id>/fund/latest-holdings.csv`
per product id (the old `.ajax?fileType=csv` URL now serves the web page with status 200; a wrong id quietly
serves another fund, so every id was checked against the file's first line; IAI's weight column is
`Market Weight`); **VanEck** - the daily xlsx behind a cookie check (`_download(cookies=True)`, a fresh cookie
jar, no JavaScript; the stdlib xlsx reader); **Global X** - the dated CSV on `assets.globalxetfs.com`, stepping
back a day until one answers; **First Trust** - the holdings page's `fundSilverGrid` HTML table (3 tries, the
page stalls now and then); **Vanguard** - the month-end JSON by portfolio id (VNQ = 0986; the source says
"month-end"). **JETS has no source**: U.S. Global's site blocks automated reads (Cloudflare), and the window says
so. A holding listed abroad keeps the issuer's own ticker ("6861 JP", "BAYN GR", "HO.FP"), is flagged
`foreign`, listed with its weight and never priced (no US chart); the price cap counts US lines only. Tests:
`test_etf_holdings_readers` (each parser on a sample of the issuer's layout, the registry, the table).

### 2026-12-08 - v4.316: Sector Chart - the fund list like the Multi Chart's

The user: *"in sector chart i need the funds to be listed like those in multi chart"*. The Sector Chart's tick
list has the same two sections as the Multi Chart's Funds picker: **Sector set** (the 13 as before) then
**Industry ETFs** grouped by sector (the 38 of `INDUSTRY_ETFS`, with their own All / None; the toolbar's All ticks
the sector set only). A ticked industry fund draws on the line chart (rebased like the rest), gets a tag and a %
beside its box, is listed in the Performance table while ticked, and is remembered with the rest
(`/sector/api/ticks` accepts `MULTI_SYMBOLS`). Data: `etf_table(extra=[...])` / `GET /sector/api/etfs?extra=SOXX,GDX`
adds the named industry funds after the sector set - each fetched on its own and cached 10 min
(`industry_rows`, `_ind_cache`), so the sector set's one cache entry is untouched; the page sends the ticked ones
with its first read and fetches a newly ticked one on the spot (`loadExtra`, one read for a batch). A row click on
an industry fund opens the holdings window, which says no holdings source is wired for it (the issuer books cover
the sector set). Checked at phone and desktop width. Test: `test_sector_chart`.

### 2026-12-08 - v4.315: Multi Chart - the industry ETFs, a separate list

The user: *"in the multi chart the fund i need to be able to select other ETF such as SOXX, can you list the major
ETFs by industry. Separate it from the original list"*. `services/sector_chart.py` gains **`INDUSTRY_ETFS`** - 38
major industry funds grouped by sector (Technology: SOXX, SMH, IGV, SKYY, CIBR, FDN, BOTZ; Health Care: XBI, IBB,
IHI, XPH, IHF; Financials: KBE, KRE, KIE, IAI; Consumer: XRT, XHB, ITB, PEJ; Industrials: ITA, IYT, JETS, PAVE;
Energy: XOP, OIH, TAN, ICLN, URA; Materials: GDX, SIL, XME, COPX, SLX, LIT, MOO; Communication Services: SOCL;
Real Estate: VNQ), each with its colour and the issuer's full name (`multi_fund(sym)`), and `MULTI_SYMBOLS` = the
sector set + these. They are a SEPARATE list: `ETFS` / `ETF_SYMBOLS` (the Sector Chart, its table, the holdings,
the RRG) are untouched. The Multi Chart's **Funds** picker now has two sections, **Sector set** and **Industry
ETFs** (grouped by sector, each section with its own All / None); a never-picked member sees the sector set ticked
and no industry fund; a picked industry fund is saved with the rest (`POST /sector/api/multi-picks`) and charted
after the sector set (`/sector/api/candles?symbols=` accepts them; `group` in the reply). Checked at phone and
desktop width. Test: `test_sector_candles`.

### 2026-12-08 - v4.314: Multi Chart - a Funds picker, the member's own

The user: *"i want a selector for user to select what assets is shown on the multichart, and this should be a per
user function. list all the ETF"*. A **Funds** dropdown in the Multi Chart's settings lists every fund of the set
(SPY, QQQ, then the eleven sectors, each with its colour and name) with a tick box, All / None, and the count
(`n/13`). The picks are saved per member in `User.prefs["sector_multi_picks"]` (`POST /sector/api/multi-picks`;
never picked = every fund; none ticked = an empty grid with a hint); the page asks `/sector/api/candles` only for
its picks, so fewer Yahoo reads. On a phone the list sits inside the Settings sheet. Checked at phone and desktop
width. Test: `test_sector_candles`.

### 2026-12-08 - v4.313: on a phone, a settings panel hides behind a button (the shared bottom sheet)

The user: *"in the mobile page, the setting panel such as [the Multi Chart toolbar, the Sector Chart's fund list, the
Calendar's filter bar, the Options controls] to be hide and only show up with a button"*. `base.html` gained the
shared **`th-sheet`** pattern (MOBILE_DESIGN.md §3): below lg a panel with that class is a bottom sheet, slid up by
any button carrying `data-th-sheet-open="<id>"`, closed by its ✕, the backdrop or Esc; at lg and up the class does
nothing and `lg:contents` puts the panel back in its desktop place. One delegated handler, so a panel inside an
HTMX-swapped fragment works and a sheet open at the moment of a swap is re-opened (the Calendar: tap several filters
in a row). Applied to: the **Calendar's filter pills** (a Filters button beside the month; the month nav and the
totals stay visible), the **Multi Chart's Candles / History / Layout rows** (a Settings button; the EMA legend and
the closes date stay), the **Sector Chart's range pills + fund tick boxes** (a "Funds & range" button; the sheet
carries a phone-only copy of the range pills, painted by the same handler). The Options page already had its
Controls sheet (v4.307, `.vol-sheet`) and is unchanged. Checked at 375 px and desktop. Tests: `test_sector_candles`,
`test_cal_subs`.

### 2026-12-08 - v4.312: Multi Chart - SPY and QQQ always on top

The user: *"I want the QQQ and SPY chart always on top"*. `GET /sector/api/candles` lists SPY, then QQQ, then the
eleven sectors in the Sector Chart's order (`CANDLE_FIRST` in `routes/sector.py`), so the two index funds are the
first two cards of the grid at every layout. Test: `test_sector_candles`.

### 2026-12-08 - v4.311: Multi Chart - one zoom for all, a Layout picker with grid icons, Daily / Weekly / Monthly

The user: *"when i zoom a chart, all other chart will be zoomed"*, *"the per row change it to layout and a box
logo to shown the layout rather than use 1234"*, *"i need daily chart, weekly chart and monthly chart with a
history to be selectable by user"*. **Mirrored zoom**: a chart's visible range change (wheel, pinch, drag, the
double-click fit) is set on every other chart, aligned on the LATEST bar so a fund with a shorter history (XLC,
XLRE) still lines up on the right (`cdlMirror`, a guard against the echo). **Layout**: the Per row pills are a
Layout picker - Auto, then one icon of 1 / 2 / 3 / 4 boxes. **Candles**: Daily / Weekly / Monthly, each with its
own History pills (daily 3M-2Y, weekly 1Y-10Y, monthly 5Y-Max) and its own remembered choice; `GET
/sector/api/candles?tf=` fetches 2 years / 10 years / Yahoo's whole history of daily bars and resamples
(`prices.to_weekly`, the new `prices.to_monthly`: the month's first session as the stamp, like TradingView).
Checked at phone and desktop width. Tests: `test_sector_candles`.

### 2026-12-08 - v4.310: Calendar - the bell shows whether the event will REALLY be alerted

The user: *"in the calendar i need the a bell sign to show that the event is actually will be alerted in
telegram"*. Until now the bell only meant "ticked"; whether a Telegram / Discord message goes out also depends on
the administrator's switch, the member's link on My profile and the bot being configured - the three checks the
digest worker makes. `routes/calendar.py::_alert_state` now makes them for the page: a ticked bell is **emerald
with the channel tag (TG / DC)** when the digest really goes out, **amber with "!"** and the reason in its tooltip
when it will not; a strip under the date says the same in words (with a link to My profile when nothing is
linked); every grid cell with a belled event carries a small bell of the same colour (`marks`, through the
`monthgrid` macro); and a **"group" chip** marks a Macro Insights release or a ticker anyone belled that ALSO
posts to the shared Macro Events / Earnings topic. The bell script flips colour, tag and tooltip in place.
Checked at phone and desktop width. Tests: `test_cal_subs`. CALENDAR_ALERTS_DESIGN.md §6.

### 2026-12-08 - v4.309: Multi Chart - zoomable, 1-4 per row, EMA20 / 50 / 300

The user: *"the candle tab rename it Multi Chart; the chart need to be zoomable; user can set the chart layout to
1,2,3,4 per row; in the chart the EMA20, 50, 300 need to be shown"*. The tab is **Multi Chart** (`/sector?tab=multi`;
`?tab=candles` still opens it). Every chart scales by wheel / pinch and pans by drag (`handleScroll` / `handleScale`
on), a double-click fits the range again. A **Per row** picker - Auto (the responsive 1 / 2 / 3 / 4 by screen width)
or a fixed 1-4 - sets the grid's columns and is remembered per browser. **EMA20 (red), EMA50 (green), EMA300
(purple)** on every chart, computed over the whole two years in the page (`cdlEma`, the SMA of the first n closes
seeding it) and sliced with the candles so the shown part is exact; a legend in the toolbar. **The user's "the XLI
chart is not working"**: one fund's Yahoo read had failed (a timeout or a rate limit on that single request) and its
card said "no bars" until the whole page was reloaded. Now the API fetches a fund that came back empty once more
after the first pass, `?symbols=XLI` fetches only the named funds, and the card says which fund Yahoo did not answer
for with a **try again** button that refetches just that one. Checked at phone and desktop width. Tests:
`test_sector_candles`, `test_sector_chart`.

### 2026-12-08 - v4.308: Sector Rotation - a Candles tab, one candlestick chart per fund in a grid that follows the screen

The user: *"in the sector rotation I want to add a tab for individual candle stick chart with shown in a chart grid
auto adjusted based on screen size"*. A third side tab, **Candles** (`/sector?tab=candles`): a card per fund of the
Sector Chart (the 11 SPDR sectors + SPY / QQQ) - logo, symbol, name, last close, the day's change, a ↗ to the full
chart window with the drawing tools - each with a daily candlestick chart in TradingView's colours that sizes
itself to its card (`autoSize`). The grid is 1 column on a phone, 2 from `sm`, 3 from `xl`, 4 from `2xl`. Range pills
3M / 6M / 1Y / 2Y slice the two years the page fetched once (`GET /sector/api/candles`, `prices.fetch_daily_ohlc`,
live from Yahoo through the chart's own cache - never parquet); the choice is remembered per browser; the charts
follow the dark / light switch. Checked at 375 px and desktop width. Tests: `test_sector_candles`, `test_sector_chart`.

### 2026-12-08 - v4.307: every page usable on a phone (MOBILE_DESIGN.md) - the `mobile` branch merged as one change

The user: *"when i view tradehunter in a handphone, the layout is for desktop, user hardly can use tradehunter in a
mobile phone browser. can you rewrite the whole thing to include a layout for mobile phone view and it will auto
detect mobile phone or desktop and it will adapt accordingly."* Decided: **all pages before any deploy** (built on the
`mobile` branch, merged once), **the charts keep their drawing tools on the phone**, and a standing rule in CLAUDE.md
("Mobile + desktop rule"): every change from now on ships usable on a phone AND a desktop, checked at 375 px and at
desktop width. `MOBILE_DESIGN.md` is the contract. Layouts adapt by SCREEN WIDTH (Tailwind's breakpoints), never by
browser sniffing.

- **The frame** (`base.html`): below lg the menu lives in a drawer opened by a ☰ (every entry, My profile, Profile,
  the admin's Settings entries, the theme switch, the text size, Logout); dropdown panels capped to 92vw; under sm
  every main table scrolls sideways inside the page and inputs are 16 px (no zoom on focus); `.th-touch` (44 px
  targets) and `.th-scroll-x` helpers.
- **Calendar**: the controls wrap into pill rows, the month grid is a sideways-scrolling strip with count badges, the
  day panel full width below it. **Discussions**: one pane at a time below lg - the list, then the chat full screen
  with ← back; the composer sticks to the bottom. **Watchlist**: List | Chart tabs below lg, the chart full width
  with the drawing rail. **Options**: a Controls sheet (the control pane as a bottom sheet), the surface scrolling
  both ways, the finder table and chart full width. **Macro / Sector / Company / Industry**: the rails as pill strips,
  charts full width, tables scroll sideways. **My profile, Agent, Settings, Admin, Data Ingest, Patterns, Studies,
  Curated, Portfolio, IV scan, Spreads, Research**: stacked, tables scroll, no fixed widths.
- Not in this pass (design §5): a PWA / app shell, offline, touch gestures beyond lightweight-charts' own.

### 2026-12-04 - v4.306: where to watch a release land - links on every macro event

The user: *"for intraday trader they need to see exactly what happen to market sentiment when it is announced. So in
the tradehunter, i need the link for user to go to monitor the announcement in realtime."* `services/event_links.py`:
for a release title, **live** (ForexFactory's calendar opened on that day - the actual against the forecast within
seconds of the print), **source** (the official page: BLS for CPI / PPI / jobs / JOLTS, BEA for PCE / GDP, the Fed's
press releases, the DOL claims, ISM, Census, Michigan, NAR, ADP - matched by the feed's title) and, for the Fed
decision, **stream** (the press conference). Shown under every release in the Calendar day panel (`_cal_daydetail.html`,
`event_links` in the panel's context) and appended to every release line of the digests (`cal_alerts._section`
takes a line's HTML / text tail; Telegram gets anchors, Discord the URLs in angle brackets so no preview cards).
Tests: `test_event_links`.

### 2026-12-03 - v4.305: Calendar alerts - "Send a test message", and the skips say why

The user pressed Send now on the first day and read *"sent 0, errors 0, skipped 4 · 0 members"* - correct (no Macro
Insights release that day, no subscribed tickers yet) but mute. `services/cal_alerts`: every skip names its reason
("no Macro Insights release today", "no subscribed tickers", "none of the subscribed tickers reports today",
"nothing due for the member's picks", or the missing destination) and the flash counts them - *"skipped 4 (no Macro
Insights release today x2, no subscribed tickers x2)"*. New **Send a test message** on the card
(`POST /admin/cal-alerts/send-test`, `send_test`): one line into each of the four topics / channels and the admin's
own linked chats, each answered "sent" or the reason, nothing recorded as a digest. Test: `test_cal_alerts`.

### 2026-12-02 - v4.304: Calendar alerts - the day's releases and earnings into Telegram and Discord (CALENDAR_ALERTS_DESIGN.md)

The user: *"in telegram or discord i want to add channel to inform me about the calendar event like FOMC meeting or
earnings. The earning i want it to inform only my selected tickers."* Decided in discussion: **two topics in the
group** (Macro Events, Earnings - the admin creates them, *"all events stays within the same topic not opening new
topic each event"*), **each member's own alerts privately** after linking Telegram or Discord on **their profile
page**, **subscriptions ticked on the Calendar page**, **one daily digest at a time the admin picks**.

- **Data** (migration `d9e0f1a2b3c4`): `cal_subscriptions` (member, kind econ | earn, key = the release title | the
  ticker) and `cal_alert_sends` (one row per digest that went out, keyed by day / scope / channel / member - a
  restart never repeats a day). The member's links and channel choice live in `User.prefs["alerts"]`
  (`services/member_links.py`). Six admin settings: `cal_alerts_on`, `cal_alerts_time` (HH:MM MYT), the two
  Telegram topic ids, the two Discord channel ids.
- **Calendar page** (`services/cal_subs.py`, `routes/calendar.py`, `_cal_daydetail.html`, `_cal_controls.html`): a
  bell on every release and every earnings row of the day panel (`POST /calendar/subscribe`), a "Subscribed" filter
  (`subs=1`), and a note saying where the alerts go.
- **My profile** (`/me`, `routes/me.py`, `me.html`, the user menu): "Link Telegram" shows a six-digit code the member
  sends to the bot in a private chat (the discussions poller matches it - `discussions.route_telegram_update` -
  and stores the chat id); the Discord user id pasted in; "Send me a test" for each; the Telegram / Discord choice.
- **The worker** (`services/cal_alerts.py`, started with the others in `main.py`; `TST_CAL_ALERTS=0` switches it
  off): every 30 s, at the admin's time, the shared Macro Events digest (the Macro Insights releases, ET and MYT
  times, forecast and prior) and the shared Earnings digest (the union of the members' subscribed tickers) to the
  topics and channels, then each member's private digest of their own releases and tickers to the channels they
  linked. `discord.post_channel_message` / `discord.send_dm` are new.
- **Visibility**: Settings → Integration "Calendar alerts" card (on/off, time, the four ids, last run, Send now),
  a Data Ingest card (`/admin/cal-alerts/health`), a "Calendar alerts:" line on the Hermes tray (state file
  `state/cal_alerts.json`). After a pull: restart `IntradayBot-Tray` for the tray line.
- Not built (design §8): reminders before an event, the actual figure after a print, per-member Discord by code.
- Tests: `test_cal_subs`, `test_me`, `test_cal_alerts`; conftest HEAD → `d9e0f1a2b3c4`.

### 2026-12-01 - v4.303: Discussions - responsive, "just like normal chat page"

The user: *"the discussion page when a button is click, it seems slow and have to wait, can you make it
responsive"* - *"just like normal chat page"*. Three things made every click wait:

- **A live Discord read on every click.** The page, the chat strip and every 4-second poll re-read the Discord
  thread INLINE when it was over 10 s old - a chat round trip before the answer. Now `discussions.poke_sync`
  asks for that read in a daemon thread with its own session (one at a time per discussion, only once the sync
  thread runs in this process - `discussion_sync.is_running`) and the response comes from what is stored; the next
  poll shows what the re-read found. The sync thread's own 60-second Discord pass and the Telegram long-poll are
  unchanged.
- **A post waited for its two mirrors.** `discussions.post` now stores the message, answers, and mirrors it into
  Discord / Telegram AFTER the response (`mirror_app_post_bg` on FastAPI's `BackgroundTasks`, its own session) when
  the sync thread runs; without one (the tests, a PC with the sync switched off) it mirrors inline as before.
- **Picking a thread reloaded the whole page.** The right pane is a fragment, `_discussion_pane.html`
  (`GET /discussions/<id>/pane`): the list's links swap it in with HTMX and push the URL, the chat window mounts
  itself in the swapped pane, and the picked row is marked. The previews of the list come from ONE query
  (`last_messages`) instead of one per thread.
- Tests: `test_discussions` (the pane, the post answered before its mirror, no inline read).

### 2026-12-01 - v4.302: Discussions - an admin deletes a thread; the setup's chart in a new window

The user: *"in the discussion menu 1. admin can delete a thread 2. we need a button to open the chart of the setup
in new window."*

- **Delete the thread** (administrators only, in the thread's ⋮ menu, with a confirm): `POST /discussions/{id}/delete`
  → `services/discussions.delete` removes the discussion and its contributions, the photos kept for it on disk,
  unhooks an option setup that pointed at it (the setup stays), and deletes the **Discord thread**
  (`discord.delete_thread`, `DELETE /channels/{id}`, Manage Threads) and the **Telegram forum topic**
  (`telegram.delete_forum_topic`, `deleteForumTopic`, Manage Topics) - each soft-fail. Moderators keep close / reopen.
- **Chart ↗** on an option-setup discussion (`setup_chart_url` from `option_studies.chart_url`): opens
  `/options/finder-chart?symbol=&setup=&entry=&target=&worst=` in a new window. The chart window (v4.302) takes
  those from the query (`preset`) and draws the setup's Entry / Target / Worst itself - no finder page needed; the
  finder's broadcasts are ignored there and a dragged line moves in that window only. Its note says "shared setup #n".
- Tests: `test_discussions` (the button, the window's preset, a moderator refused, the admin's delete and what it
  reaches).
- Also (user: *"in option page, the ticket column box when select the edge is covered"*): the Volatility Surface's
  left control pane (`#volCtlPane`) gives its fields room beside the scrollbar (`pr-2`, `pl-0.5`) and draws the
  focus ring inside the box, so the Ticker box's edge is no longer clipped when selected.

### 2026-12-01 - v4.301: Curated leaves the menu bar

The user: *"since we already have the discussion, we can remove the curated menu"*. `app/menus.py`: the `curated` entry
moves from `MENUS` to `HIDDEN_KEYS` - the same treatment as the 2026-10-01 removals - so the page stays reachable by
URL and by its in-page links (the Watchlist chart's "Curated" button, the setup editor's "Curate setup", the shared
option-setup links `/setups/option/<id>`), every stored grant (and the legacy "portfolio" one) stays valid, and the
admin's grant list still labels it "Curated". Test: `test_menus`.

### 2026-12-01 - v4.300: the credit badge leaves the nav pill

The user: *"with the credit shown in the dropdown, you can remove the credit next to the nous hermes"*. `_agent_pill.html`
no longer carries the v4.285 badge; the balance is in the Nous Hermes dropdown (v4.299), and the pill's dot still goes
amber when the credit is low or out (the health verdict). `test_agent_credit` reads the balance from the menu.

### 2026-12-01 - v4.299: the Nous Hermes dropdown (jobs, credit, delete); the runs card leaves the Watchlist; the magnifying glass

The user, on the "Active MATP runs" card in the Watchlist column: *"I prefer not shown this here, if there is any
jobs running i need it to shown in a dropdown on nous hermes. the balance in deepseek also show in a dropdown. I also
need to be able to delete jobs in the queue."* And: *"remove the run botton and make it a magnifying glass within the
ticker text box"*.

- **The Nous Hermes pill is a dropdown** (`base.html`: a `<details>` like the Settings gear; the pill fragment is its
  summary, so the dot and the credit badge still self-refresh). Its body `GET /agent/menu` (`_agent_menu.html`,
  `routes/agent._pill_context` + `_active_context`): the status line with the Agent-page link, the **model credit**
  (provider, balance, level words, when checked - "not reported" on an older heartbeat), and the **jobs in the
  queue** - every pending / running MATP refresh request with its progress bar, requester, time, note and the stale
  warning - with **↻ retry** (stale ones) and **✕ delete** (any, after a confirm) for moderators:
  `POST /agent/runs/{id}/retry` (the same `requeue()` as the Watchlist's) and `POST /agent/runs/{id}/delete` (the row
  removed; the agent's next poll no longer sees it). Loaded when the dropdown opens and every 8 s while open.
- **The Active-runs card is gone from the Watchlist column.** `#runsbox` stays hidden because its calm poller is
  what reloads the board once a watched run completes; `_runs_panel.html` keeps only that. `/matp/runs` and
  `/matp/runs/{id}/retry` still answer (nothing visible).
- **The ticker box**: the "↻ Run" button is replaced by a magnifying glass inside the box (`#tickerRun`, submit).
- Tests: `test_agent_menu` (the menu, delete, retry, a member refused, the markup), `test_agent_credit` (the fault
  text now read from the menu).

### 2026-12-01 - v4.298: drawing tools - the price typed in on a double-click

The user: *"in the drawing tool of the chart, if the tool are drawing in price level when double click user can
adjust the value by typing in"*. `static/th_draw.js` (the Option Finder and pattern charts): the double-click
box now opens with the shape's price(s) as inputs - a horizontal line's price, the A and B prices of a trend line /
ray / extended line / rectangle / Fibonacci, a note's anchor price - the first one focused and selected, so a
double-click then a number moves the line; Enter applies and saves, Esc closes, the colour / width / style row
stays. The Watchlist chart's own editor already offered this (its coordinate editor has the price and date per
point). Test: `test_th_draw`.

### 2026-12-01 - v4.297: Option Finder chart - the MATP calculation day too

The user: *"it does not show in the option finder chart"* (after v4.296 put "cal dd.mm.yyyy" under the MATP label
on the Watchlist chart). The finder chart draws its own MATP / MBP lines from `levels` (`routes/options_page._levels_for`,
on the surface, cm and finder answers), which now carry `as_of` = when the level was calculated (naive UTC);
`static/of_chart.js` puts the same small orange "cal dd.mm.yyyy" under the "MATP" label on the price axis
(`_placeCal`, re-placed with the earnings marks on pan / zoom / resize and on the price scale's rescale), on the
finder tab and in the chart's own window (the levels travel in the finder's state over the BroadcastChannel).
Tests: `test_options_page` (the `as_of` in the levels, the needles).

### 2026-12-01 - v4.296: Watchlist chart - "cal dd.mm.yyyy" under the MATP label

The user: *"in the chart i also need know the MATP calculated when"* - *"make it cal xx.xx.xxxx below the MATP
wordings in the chart"*. `_price_chart.html`: a small orange tag just under the MATP line, aligned with the "MATP"
label on the price axis ("MATP 135.00" - the title lightweight-charts draws at the left of the line sits under the
drawing rail, so the axis label is the wording the member sees), with the day the level was calculated in the
member's local day (`chart_as_of`, the same stamp the legend's "calculated ..." shows). It follows the line through
pan / zoom / resize and the price scale's own rescale, hides when the ticker has no MATP, and says today's date
after a Run-MATP lands.

### 2026-12-01 - v4.295: TradingView's drawing tools on every candle chart (CHART_DRAWINGS_DESIGN.md)

The user: *"i need the drawing tool in the chart, the same tool in tradingview"* - on **every candle chart**, with
lines, zones, Fibonacci, text and measure, and *"by default user see own drawing and can edit them, but can select to
see other user drawing but cannot change other user drawings"*. `CHART_DRAWINGS_DESIGN.md` is the contract.

- **One store, every chart.** The existing `chart_drawings` row per (member, symbol) and `GET/PUT /drawings/<SYM>`
  are the store of every chart now, so a line drawn on the Option Finder chart is on the Watchlist chart of that
  ticker and the other way round (verified in the browser). `routes/drawings.py`: the new shape types `ray` /
  `xline` / `vline` / `fib` / `text`, an optional style `{c, w, s}` on any shape (`_clean_style`), the key `SYM@TF`
  for an intraday chart (`?tf=5min`, `store_key`), and **`GET /drawings/<SYM>/others`** = the OTHER members' shapes
  with the owner's name (trade setups left out; nothing in it writes). A member's PUT is scoped by `user_id` as
  before, so nobody can change another's drawings whatever the client sends.
- **`static/th_draw.js`** (new, shared): the TradingView rail - cursor, trend line, ray, extended line, horizontal
  line, vertical line, rectangle, Fibonacci (0 / 23.6 / 38.2 / 50 / 61.8 / 78.6 / 100 in TradingView's level colours,
  with the faint fills and the "0.618 (199.63)" labels), text, measure (the price change, % and bars; not stored),
  eraser, clear all, and the **◎ others toggle** (other members' drawings under the member's own at half opacity, a
  name tag, never selectable; remembered per browser in `th:drawOthers`). Select / handles / move / Delete /
  Esc, double-click = a properties box (8 swatches, 1-3 px, solid / dashed, delete; a note's text), Alt+T / H / V /
  F. Pointer listeners in the BUBBLE phase, so a host that takes the press in the capture phase (the finder's
  line drag) wins; the rail wraps into a second column on a short chart. Mounted on the **Option Finder chart**
  (`of_chart.attachDraw(symbol)`, the finder page and the chart's own window; the Entry / Target / Worst drag
  keeps priority and is blocked only while a tool is active; the legend moves clear of the rail) and on the
  **pattern detail chart** (`pattern_detail.html`: the ticker and timeframe picked, daily shapes = the shared list,
  an intraday timeframe its own `SYM@TF` list).
- **The MATP price chart (`_price_chart.html`) keeps its own layer, extended** with the same tools, the same look,
  the style row in its coordinate editor, the others toggle, the measure tool and the shortcuts; the trade-setup
  tool, the Curated page's ephemeral mode and the weekly `axis` conversion are untouched (an Opus subagent did this
  part; verified in the browser on the Watchlist chart: Fibonacci, vertical line, measure, others).
- Not consolidated: the two layers paint one schema; folding the MATP chart onto `th_draw.js` is a refactor of
  the Watchlist chart for another day (design §3). Not checked in a browser: the pattern detail chart (no pattern
  in the dev DB) - the same module as the finder chart, its wiring covered by `test_th_draw`.
- Tests: `test_drawings` (the schema, the key, others), `test_th_draw`, `test_price_chart_drawings`,
  `test_options_page` (the wiring needles).

### 2026-12-01 - v4.294: Option Finder chart - the "SL = 1 ATR" press reaches the button

The user: *"when i press the 1 ATR the worst line did not move in the chart"*. The chart's `pointerdown` handler
runs in the CAPTURE phase (so a line is dragged before the chart pans), and the price box sits on the line's own
y: a press on the button was taken as the start of a drag of that line, the pointer was captured by the chart
element and the button's click never came (v4.293's check had used a programmatic click, which skips the pointer
path). `_down` and `_dbl` now return at once for a press inside the box (its input or its button) - verified with
a real double-click and a real click in the browser: the Worst line moves to Entry - 1 ATR. Also: the typed Entry
counts as changed only when it differs by a cent (the box shows cents; a float tail no longer re-applied and
unlocked the Entry). Test: `test_options_page` (needles).

### 2026-12-01 - v4.293: Option Finder chart - "SL = 1 ATR" in the Entry's price box

The user: *"in the option finder chart when double click on entry, i need to be able to click a button to make the SL
to be 1ATR"*. The price box a double-click opens on the **Entry** line (and on the **Worst** line) now carries a
**SL = 1 ATR** button (`static/of_chart.js`): it puts the Worst case - the stop - one ATR(14) of the last bar from the
Entry, below it for a long (the Target above the Entry, the finder's buy-a-call case), above it otherwise, rounded
to the cent, and sends it through `onDrag` exactly as a drag of the Worst line would (the finder page's own checks
and re-ranking run; in the chart's own window it travels over the BroadcastChannel). An Entry typed in the box
before the click is applied first (unlocking the Entry, as a drag does) and is the Entry the stop is measured from.
The button's tooltip shows the ATR value; with fewer than 15 bars it is greyed out and says so. The ATR is the
chart's own `atr()` (Wilder's, v4.286), the one the legend shows. Test: `test_options_page` (needles).

### 2026-12-01 - v4.292: candles in TradingView's green and red

The user: *"the candle colour used in the chart is not the same with the tradingview red and green, please make the
same"*. Every candlestick series now uses TradingView's own defaults - **#26a69a** up, **#ef5350** down, wicks the
same - instead of Tailwind's emerald / red (`_price_chart.html`, `pattern_detail.html`) and emerald / rose
(`static/of_chart.js`, the Option Finder chart and its own window). Nothing else on the charts changed (the EMA,
MATP / MBP and finder level colours are as before). Test: `test_candle_colours`.

### 2026-12-01 - v4.291: MATP runs the agent abandoned are re-queued by its next poll

An NVDA refresh showed *"0/1 tickers - working - 266m - no progress for 266m"*: the agent claimed it at 11:00,
then its own LLM turn died on the DeepSeek 402, so it never posted "done" or "failed"; the row stayed `running`,
and `GET /api/refresh-queue` hands out `pending` rows only - nothing ever re-claimed it, however long the agent
polled after the top-up. Until now the only way out was a moderator's retry click.

- `services/matp_queue.reap_abandoned` (called first thing in the agent's poll, `routes/api.refresh_queue`): a
  `running` request with no status post for 20 min (`ABANDONED_AFTER`, two polls) is put back to `pending` by
  `requeue()` - claim, progress and the "waited" clock cleared, the note *"re-queued automatically after N min
  without a word from the agent (automatic retry 1 of 2)"* - and handed out in that same poll. The poll itself
  proves the agent is alive, so a quiet run is a dead one, not a slow one.
- `requeues` counts the automatic retries; after `MAX_AUTO_REQUEUES` (2) the run is marked `failed` with *"given up
  after 2 automatic retries - the agent claimed this run each time and went quiet"* rather than retried for ever
  on a run that kills the agent each time. A retry by hand (`/matp/runs/{id}/retry`, now through `requeue()`)
  resets the counter.
- `progress_at` = the agent's last status post (`POST /api/refresh-queue/{id}/status` stamps it). The run cards'
  "stale" rule (Watchlist runs panel, Agent page, the ticker run summary) is now *no word for 8 min* instead of
  *claimed 8 min ago and no progress yet* - a run that died at 10/25 was never flagged before, and the panel kept
  polling it every 10 s. The warning line says "re-queued automatically after 20m".
- Migration `c8d9e0f1a2b3` adds the two nullable columns (`init_db` runs it on the Hermes start). Tests:
  `test_refresh_queue` (the re-queue, the give-up, the stamp).

### 2026-12-01 - v4.290: Agent page - a 402 from before a visible top-up is a calm note, not "Degraded"

The user topped up DeepSeek (*"credit is top up"*); the Agent page showed the new balance AND a red "Degraded"
banner for the poll that failed on "Insufficient Balance" five minutes earlier - true at once, but alarming for
the two hours the heartbeat keeps reporting that error.

- `routes/agent.job_error_view` returns `stale`: True when the error is the provider's "Insufficient Balance"
  but the same heartbeat reports the credit as fine (`credit_view` level ok) - the heartbeat reads the log and
  the balance together, so the balance is the newer fact. Its text then reads *"the poll at 13:40 failed on
  credit (HTTP 402 Insufficient Balance) - topped up since (deepseek credit $49.99); the next poll runs on it"*.
- `health_view` leaves a stale error out of the degraded reasons (pill green, verdict OK); `agent.html` shows it
  as a slate info line instead of the rose warning. A 402 with the credit low or out, and any other error, are
  faults as before. The MATP run cards keep the text (a stalled run then says the top-up is in and the next poll
  picks it up).
- Tests: `test_agent_credit` (the stale flag and words, the verdict).

### 2026-12-01 - v4.289: Screener collector - a "before end of day" 403 is "not published yet", not a plan alarm

At 20:01 ET the collector asked Massive for the day's grouped stock bars and was refused (HTTP 403, Massive's
words: *"Attempted to request today's data before end of day. Please upgrade your plan"*). The collector could
not tell that from a plan that lacks the endpoint, so it paused the stock lane and showed *"Admin: check the
Massive subscription"* - a false alarm (the user: *"what this means?"*; the subscription is fine, the bars were
simply not out yet).

- `massive._plan_error` / `MassiveError.early`: a plan refusal whose message says "before end of day" (or
  "today's data") is marked `early` - a timing matter, neither the plan nor the window.
- `scr_collector.job_stock_day` passes `early` on; `_stock_day_refused` then keeps the day due and asks it again
  in 10 min (`EARLY_DAY_RETRY_S`), logs *"not published by Massive yet"*, raises no alert - also before any stock
  day came back in the process (the check that made it a "plan lacks the endpoint" pause).
- `opt_massive.BARS_PUBLISHED` 20:00 -> **20:10 ET**: the bars land around 20:00, the 10-min margin spares the
  first refusal on most nights. The words that stated 20:00 (the hover on the price source, docstrings, the
  design doc, DEPLOY.md, CLAUDE.md) say so.
- Tests: `test_massive.test_403_before_end_of_day_is_an_early_refusal`,
  `test_scr_collector.test_stock_403_before_end_of_day_asks_the_day_again_in_10_min`,
  `test_opt_massive.test_published_session` (20:00 not yet, 20:10 out).
- Hermes: after the pull, restart `TST-Options-Screener` (`setup_screener_task.ps1 -StartNow`) - the canonical
  web restart does not restart the collector.

### 2026-12-01 - v4.288: Discussions - the chat window in Telegram Web's style, with its functions

The user: *"I need the chat windows function to be exactly like telegram web"*, *"yes telegram-web style windows for
discussion including its function"*. There is no Telegram plugin for a private group's topics and Telegram Web cannot
be embedded, so the window is built in TradeHunter on top of the mirroring (v4.275): members without Telegram get the
same window, and what they type still lands in the Telegram topic and the Discord thread.

- `static/chat.js` (new, `window.THChat`): bubbles - others on the left with an initials avatar coloured from the
  author over Telegram's palette (the avatar on the last bubble of a run, the name on the first; a run breaks after
  5 min, at a day change, at the unread line and at the opener), my own on the right, tinted, with a check; a TG / DC
  pill, "edited" and the local HH:MM in the meta line; the opener marked; day pills (Today / Yesterday / the date);
  reply quotes that scroll to and flash the replied message (Reply by the hover button, a double-click, a long-press
  or a tap on the time); photos (320 px, 240 compact; click = full size); the composer (1-6 lines, Enter sends,
  Shift+Enter a new line, PageUp / PageDown scroll, Esc cancels the reply bar); optimistic sending (a clock, then
  the server's copy; red "not sent - retry" on failure); live every 4 s (`GET /discussions/<id>/messages?after=`,
  paused while the tab is hidden), pinned to the bottom or a "↓ n" button; an "Unread messages" line from
  `th.chat.seen.<id>` (localStorage) and the list scrolled to it; closed = the composer replaced by a note; compact
  mode under 560 px (the option-setup page, the Curated panel).
- `_discussion_chat.html`: the window's shell + its boot JSON (`dsc-boot-<id>`), loads `/static/chat.js?v=<version>`
  once and mounts on every HTMX swap (a registry stops the earlier poller); the composer is a real form, so it works
  without JS. The 15 s self-poll is gone.
- `discussions.html`: Telegram Web's two panes - the chat list (avatar, title, time, "Author: text" preview, closed /
  channel-error tags, an unread dot from `th.chat.seen` vs `data-last-id`, never for my own last message) with the
  filters and "+ New discussion" in its header; the window on the right under a header bar (title, kind, subject ↗,
  count, "opened ... by") with the moderator actions in a ⋮ menu; the row's preview, time and order follow the window
  live. Fills the viewport; stacked under 1024 px.
- Backend: `GET /discussions/<id>/messages?after=` (JSON, `services/discussions.messages` / `message_dict`:
  author_key, me, edited, reply {id, author, excerpt}, photo), `POST /discussions/<id>/post` with a JSON body
  `{body, reply_to}` (a reply from the app is mirrored as a REPLY into Telegram and Discord - `telegram.send_message
  reply_to=`, `discord.post_thread_message reply_to=`; the form post still answers the fragment),
  `GET /discussions/media/<name>`. Telegram photos (`telegram.download_file`, the largest size) and Discord image
  attachments (`discord.fetch_attachment`) are kept under `state/discussion_media/` (never in git) and shown; a
  Telegram `edited_message` updates the text and stamps `edited_at`. Migration `b7c8d9e0f1a2`: `contributions.media`,
  `edited_at`. The Discussions page rows carry `last_text / last_author / last_at_iso / last_id / last_me`.
- Not covered (the Bot API does not stream them): reactions, stickers, voice notes, deletes; an edit made after a
  message is on screen shows on the next load (the poll fetches only new ids).
- Tests: `tests/test_discussions.py` (the feed, replies, photos, edits, the media route, the JSON post),
  `tests/test_discussions_ui.py` (the fragment, the page, the script); `conftest.HEAD` -> `b7c8d9e0f1a2`. The chat
  window was checked in the browser in both themes. Subagent on Opus (the window).

### 2026-12-01 - v4.287: Option Finder chart - the earnings E badges on the time axis, as TradingView draws them

The user (a TradingView chart beside it): *"the earning should be in the x axis like the tradingview style"*. v4.286
had put a circled E under each earnings bar.

- `static/of_chart.js`: the marks are badges in a layer over the time axis - a boxed grey E at each past earnings
  date, a dashed purple E with a dashed vertical line at the upcoming one (placed the right number of trading days
  past the last bar; the right margin widens to reach it when it is within 60 trading days) - placed by
  `timeToCoordinate` and re-placed as the chart scrolls or resizes; each badge's tooltip says the date and
  before / after the session. The badges take the theme's background (no black boxes on the light theme).
- `templates/options.html`: the chart note says "an E on the time axis = earnings (dashed purple = the next one)".

### 2026-12-01 - v4.286: Option Finder chart - EMA20 / EMA50 / EMA200 lines, an ATR(14) legend, the E earnings marks, double-click to type a line's price

The user: *"in the TV chart in the option finder, i need to show the ATR(14). I also need to show the EMA20 Red,
EMA50 Green, EMA 200 Purple"*.

- `static/of_chart.js` (the finder tab's chart AND its own window share it): three EMA line series over the candles
  (red / green / purple; TradingView's EMA - the SMA of the first N closes seeds it, then alpha = 2 / (N + 1)) and
  ATR(14) (Wilder's smoothing of the true range), computed in the page from the bars already loaded (two years of
  daily closes from `/matp/<sym>/prices`, so the 200-day line has its warm-up; no new server call). A legend at the
  chart's top-left shows the figures of the hovered bar (with its date), else the last bar's; ATR also as a percent
  of the close. The EMA series add no price-scale labels and do not stretch the scale (the three dragged lines still
  do). `indAt(i)` / `lastInd()` hand the figures to a page.
- Earnings (user: *"show the earnings in the chart, just same symbol used in tradingview"*, then *"the earning
  should be in the x axis like the tradingview style"*): TradingView's "E" badges ON THE TIME AXIS - a boxed E at
  each past earnings date (the screener's stored calendar, now on `/matp/<sym>/prices` as `earnings`,
  `_past_earnings`; [] without the screener DB) and a dashed purple E with a dashed vertical line at the upcoming
  date (from the feed's `next_earnings`, placed the right number of trading days past the last bar), re-placed as the
  chart scrolls or resizes; the next date also in the legend. (The first cut put the marks under the bars.)
- Double-click (user: *"the Entry SL and target when double clicked in the chart i need to be able to edit the
  value"*): a double-click on the Entry, Target or Worst line opens a small box at the line with its price; Enter
  applies it exactly as a drag would (the bar, the boxes and the ranking follow; the Entry unlocks from the last
  price first), Esc or a click elsewhere cancels. Works on the finder tab and in the chart's own window.
- `templates/options.html`: the chart box's note names the lines, the legend, the E mark and the double-click.
- Both pages load the script as `/static/of_chart.js?v=<version>` so a browser never keeps an old copy after a
  deploy (the local check first ran the cached v4.277 script).
- `tests/test_options_page.py`: the script's needles.

### 2026-12-01 - v4.285: the model credit beside "Nous Hermes"; a stalled MATP run says why

The user, after the MATP queue sat 20 hours while every poll of the Nous agent died on DeepSeek's HTTP 402
"Insufficient Balance" and the nav pill stayed green (the box WAS healthy): *"can tradehunter has a indicator next to
nous hermes to show the credit?"*. The heartbeat (`nous_hermes/heartbeat.sh` 1.9.0) now carries `health.credit`
(DeepSeek's balance, read with the agent's own key on the agent box - the key never leaves it) and
`health.last_job_error` (the newest failed cron job of the last 2 hours from the agent's error log).

- `routes/api.py`: `AgentHealthIn` accepts `credit` and `last_job_error` (stored in `agent_heartbeats.health`).
- `routes/agent.py`: `credit_view` (ok / low under `CREDIT_LOW` 20 / out at `CREDIT_OUT` 0.5 or "not available" /
  unknown, the figure in the provider's currency sign), `job_error_view` (fresh within 2 hours, the 402 said in
  plain words), `agent_fault` (one sentence for the run cards); `health_view` is DEGRADED on credit out / low or a
  fresh failed job; the pill route passes `credit`; `/agent/active` and `/matp/runs` pass `agent_fault`.
- `_agent_pill.html`: a badge after the name - "¥120.00" slate when fine, amber when low, red and blinking when out,
  the reason in its tooltip; no badge while the agent is on an older heartbeat.sh. `agent.html`: the credit line
  (with the check time) and the last failed job. `_runs_panel.html` / `_agent_runs.html`: a stalled run says
  "deepseek credit EXHAUSTED (¥0.00) - every model call fails until it is topped up" / "the agent's last poll
  failed at 06:51: HTTP 402 Insufficient Balance ..." instead of "the agent may not be polling".
- `tests/test_agent_credit.py`. On the agent box: `bash nous_hermes/install.sh` redeploys the heartbeat.

### 2026-12-01 - v4.284: Options page - the left panel has a vertical drag handle; the watchlist never cuts the ticker

The user: *"in the vol surface and the tab of inter and option finder the watchlist ticker name no sufficient space to
show up. Please show the ticker name and add a divider so that the left panel can be adjusted"*. The left panel was a
fixed 15rem and the watchlist row cut the TICKER (ellipsis) to keep its fixed price / change / liquidity columns.

- `templates/options.html`: `#volVSplit`, a vertical handle between the left panel and the grid (large screens):
  drag (mouse / touch) or arrow left / right sets the panel's width, 12rem to 40rem, remembered per browser in
  `th.vol.aside`; a double-click returns to the default, now 17rem (was 15rem). `.vol-aside` takes
  `var(--vol-aside-w, 17rem)`. One panel serves all three tabs (Volatility Surface, Interpolated, Option Finder).
- The watchlist row: the ticker keeps its width (never an ellipsis); what does not fit is hidden from the right -
  the liquidity verdict first (it shrinks with an ellipsis), then the price block - and the handle makes room.
- `tests/test_options_page.py`: the handle, the width variable and limits, the row's rules.

### 2026-11-30 - v4.283: Interpolated surface - the tiles keep their colour while the stored window is still filling

The user: *"the interpolated vol surface will not show the colour in tiles?"* While the TST-CM-History lane is
backfilling, a ticker is "stored" with only its newest few sessions; a rank needs 10 sessions, so no cell had one and
every tile went grey - worse than before the store.

- `routes/options_page.py` (`_cm_ranks`): when fewer than half of the valued cells can be ranked, the answer is
  `rank_meta.src = "surface"` with `short: true`, `sessions` (stored in the window) and `need` (10), and `ranks` None -
  the within-surface colouring of v4.172 stays until the window is in. `vol_cm_store.ranks` reports `sessions` / `need`.
- `templates/options.html`: the legend's tooltip and the heading's working say "the stored history holds N sessions so
  far; 10 are needed" in that case. The hover card's own-history block (v4.282) is unaffected: it shows whatever the
  store holds.

### 2026-11-30 - v4.282: Interpolated surface - the hover card's position bar at once (from the stored stats), the chart when the series lands

The user (the listed tab's card beside it): *"i still need the progress bar in the interpolated vol surface when hover
and also the chart like the one in vol surface"*. The Interpolated card had both, but only once the cell's series had
arrived - on a ticker the lane has not stored yet that is the long rebuild, so the card showed "History loading" and
nothing else. The listed tab shows its bar at once because the ranks come with the surface.

- `templates/options.html` (`cmQuickBar`, `cmSeriesHtml(hit, cur, nowWord, j, r, c)`): for a stored ticker the card
  draws the own-history block at once from the stats that came with the surface (`rank_meta.stats["<h>|<m>"]`: the
  window's low / high, the sessions, the share of days below) - "Past 365 days, N sessions · stored", the range, where
  today sits, the bar, the days with a lower IV - and says "Chart loading" until the series lands, then the full block
  with the sparkline (E lines, the band, today) replaces it. A ticker without stored history still waits for the rebuild
  (its root read is pre-warmed since v4.281) and its words say so.
- `routes/options_page.py`: `rank_meta.stats` keys use `%g` ("60|1", "60|0.975") so the page's `String(row.m)` matches.

### 2026-11-30 - v4.281: Interpolated surface - the STORED interpolated history (the TST-CM-History lane); tiles coloured against their own past; the pre-warm

The user (hovering ADBE on Hermes, "History loading ... 8 s so far"): *"it take long time to load the history"*,
then *"Yes, build both"* (the store and the pre-warm). Why it was slow: a cell's history was rebuilt on demand from
the whole-market day files - the first look at a stock scanned every day file of the window (~250 files, ~1.3 GB on
Hermes's virtual disk) for that one root, then solved and interpolated ~250 days per hovered cell. The listed tab
only needs each contract's close per day and asks once for the whole grid, which is why it felt fast.

- `services/vol_cm_store.py` (new): the phase-2 constant-maturity history. For every ticker in an option basket or a
  watchlist (`universe`), every session's interpolated IV at EVERY cell of the Interpolated grid - the 10 horizons x
  the 11 moneyness levels x the 4 sides (otm / call / put / mid) - in one Parquet file per ticker,
  `<option history root>\cm\<SYM>.parquet` (stored history -> Parquet, per the carve-out). `compute_day` reads a
  day file ONCE for all the tickers (a year's backfill = one scan of the window in all, not one per ticker) and calls
  `vol_cm_point.point` on the day's whole grid - the same arithmetic as the live series (`vol_cm_series.point_row`,
  shared), so a stored row IS the live row. The stock price is the screener's unadjusted close, else the closing
  snapshot's. `pending` = the (session, tickers) pairs still to compute, newest first; a recent session stored with no
  value at all (computed before the stock lane filed the close) is computed again (`RETRY_RECENT`). `read` (one cell's
  rows), `ranks` (each cell's position of the surface's own figure within its stored window, the listed tab's rule),
  `coverage`, `stored_symbols`. The write is temp + replace, retried for 12 s (Resilio holds a file it just saw change).
- `services/vol_cm_series.py`: `series` reads the store FIRST (`src: "store"`) and rebuilds live only a cell or a ticker
  the store lacks (`src: "live"`); `point_row` factored out of `day_point` for the store.
- `routes/options_page.py`: `/options/api/surface/cm` takes `window=` (the member's rank window) and answers `ranks`
  ([[0..1 | None]] per row per horizon) + `rank_meta` ({src: store | surface, window_days, n, first, last, stats}).
- `templates/options.html`: with `rank_meta.src = store` each tile's colour and slim bar = where ITS figure sits in the
  cell's own past window (grey under 10 sessions); without the store the level within this surface stands in (v4.172);
  the legend says which ("IV vs own past 365 days:" / "IV vs this surface:") and so does the heading's tooltip; the
  hover card marks a stored history ("· stored"). PRE-WARM: when a ticker without stored history is shown, the page
  asks for the at-the-money cell's history at once with `wait=0`, so the server's root read starts before the first
  hover (once per symbol and day).
- The Hermes lane `TST-CM-History` (`deploy/cm_history_worker.py`, `deploy/setup_cm_history_task.ps1`,
  `services/cm_history_worker.py`, state `state\cm_history.json`): every minute, the universe's pending pairs are
  computed and written, newest session first; the day's rows for all tickers after each day file is converted; a
  backfill of `BACKFILL_DAYS` (400) for a new ticker. Timing on the laptop: ~0.45 s per ticker-day (100 tickers x 275
  sessions = ~3.5 h once; a few minutes a day after that). `services/cm_history_health.py` + Settings -> Data Ingest ->
  Interpolated history (`_cm_history_health.html`, `GET /finviz/cm-history`), a tray line "Interpolated history:"
  (tray-sync rule), DEPLOY.md section J.
- Tests: `tests/test_vol_cm_store.py` (the grid, one read for every ticker, a stored row = the live row, write / read /
  coverage / pending / thinning, ranks with the surface's figures, the universe, the snapshot-spot fallback, the
  recent-empty retry, the series from the store), the surface route's ranks in `test_options_page.py`, the page's
  needles, `test_cm_history_worker.py` / `test_cm_history_health.py`.
- After the pull on Hermes: `deploy\setup_cm_history_task.ps1 -StartNow` (a new task) and restart `IntradayBot-Tray`.

### 2026-11-30 - v4.280: Interpolated surface - the hover card ranks a cell against its OWN history only

The user (a picture of the card's red "Where this IV sits on this surface - 100%" bar): *"in the Interpolated
surface need to compare with own historical volatility instead of other expiry or other strike on the same
surface"*. That bar ranked the cell's IV among the OTHER cells of the same surface (the 5th-95th percentile of
the shown values, v4.172's stand-in until the constant-maturity history existed) - a far-dated or deep
out-of-the-money cell always read near 100% simply because its IV is higher than the near, at-the-money cells.

- `templates/options.html` (`cmPopHtml`): the "Where this IV sits on this surface" row and its bar are gone
  from the Interpolated tab's hover card. The Volatility panel is now the IV and its working, then the cell's
  own day-by-day interpolated history (v4.210, `/options/api/cm/series`): the past-N-days range, where today
  sits in it, the days with a lower IV, the sparkline with the E lines.
- Unchanged: the tiles' tint and the slim bar under each tile still come from the cell's level within this
  surface (there is no stored constant-maturity history per cell yet - the phase-2 job); the legend says so.
- `tests/test_options_page.py`: the card has no within-surface bar; the own-range bar is in `cmSeriesHtml`.

### 2026-11-27 - v4.279: Option Finder - a right-click shares a call to Discord & Telegram, with the chart picture; the Curated page's Option setups panel

The user: *"in option finder, i want a right click on the tiles or the table item it will give the moderator and above
(moderator and administrator) to be able to send the studies to telegram and discord the setup. I will give user the
link so that when user open the link, it will go to tradehunter to the page. In the studies, i need also the snapshot
of the chart showing its Entry, SL, PT and also the detail of the selected strike so that user reading the telegram
and discord know the setup and can discuss on it. In the curated list, we need studies panel to show the curated list
and also the user messages for the discussion."* The first SUBJECT that opens a discussion automatically
(`DISCUSSIONS_DESIGN.md` §6 item 1): a shared option setup.
- **A right-click on a finder tile or table row** (`options.html`: `#ofRowMenu`, `ofRowMenuOpen`) opens a menu:
  Reward / risk working, Contract history and, for moderators and admins (`boot.can_moderate`), **"Share this setup
  to Discord & Telegram…"** - a card under the table (`ofShareCard`) with the Entry / Target / Worst, the call's
  cost, breakeven, R/R and ROI, a note box and a tick per chat. **Send** opens the finder chart if it is closed,
  takes its picture (`chart.takeScreenshot()` - the candles with the Entry / Target / Worst lines and the MATP /
  MBP levels), and POSTs it with the call's figures to `/setups/option`; the answer links the page the members get
  and the Discord thread / Telegram topic.
- **`OptionStudy`** (`option_studies` table, migration `a6b7c8d9e0f1`; `services/option_studies.py`): the call,
  the stock prices it was judged against, the finder's figures as JSON, the note, the snapshot file name
  (`state/snapshots/option_<id>.png`, never in git) and the discussion it opened. `create()` saves all of it and
  calls `discussions.open_discussion(kind="option", image=…, page=…)` - the new discussion kind **`option`**
  (`subject_url` → `/setups/option/<id>`).
- **Pictures in the openers:** `discord.create_study_thread(…, image=)` posts the opener as multipart with the PNG
  shown inside the embed (`attachment://snapshot.png`; `post_thread_image`); `telegram.send_photo()` (multipart
  `sendPhoto`, caption ≤ 1024 characters, the rest as a message) - the Telegram opener IS the photo with the details
  as its caption. `open_discussion` also takes `page=` so the openers link the setup's page, not `/discussions`.
- **The page** `GET /setups/option/<id>` (`routes/option_studies.py`, `option_study.html`): the snapshot, the note,
  the setup's details (stock entry / target / worst with %, valued on, contract, IV, OI, cost, at target / worst,
  breakeven, R/R, ROI, chance), buttons to the Reward / risk working, the contract history, the Option Finder,
  Discord and Telegram, and the discussion strip (`_discussion_chat.html`, posts mirror into both chats).
  `GET /setups/option/<id>/snapshot.png`, `GET /setups/option/<id>/chat`. The prefix is `/setups` so it never
  collides with `/studies/{sid}`.
- **The Curated page's Option setups panel** (`GET /setups/panel?sel=`, `_option_studies_panel.html`, loaded at
  the end of `#curatedSide` in `_curated_list.html`): the shared calls newest first (ticker + strike, target, R/R,
  shared date, reply count) - a click shows that setup's snapshot thumbnail, key figures and its discussion strip.
- Tests: `tests/test_option_studies.py` (decode, create + both openers with the picture, no-image path, bad
  payloads, the endpoint / page / snapshot / chat / panel, member 403, the finder boot); the Discord fake in
  `test_discussions.py` accepts the new `image=` keyword; `conftest.HEAD` → `a6b7c8d9e0f1`.

### 2026-11-27 - v4.278: Discussions - an admin switch relays replies between Discord and Telegram

The user: *"if user reply from telegram, the message will be shown in discord?"* - no, until now - *"i want to make it
an optional setting by admin, if admin turn on the feature, then both discord and telegram message will be relayed"*.
`services/app_settings.py`: the key `discussions_relay` (off by default). `services/discussions.py`: `relay_on()`
and `_relay()` - when the switch is on, `_store` posts a new Telegram reply into the Discord thread as
"Name (Telegram): text" and a new Discord reply into the Telegram topic as "Name (Discord): text", recording what
was sent on the contribution's `mirrored` map; the sync skips the bot's own messages, so a relayed copy is never
read back and nothing loops; replies stored before the switch are not re-sent. Settings → Integration gains a
**Discussions** card with the tick box (`routes/admin.py`, `admin_integrations.html`); the Discussions page and
the Data Ingest → Discussions card show "Relay on / off". `DISCUSSIONS_DESIGN.md` §6 item 3 marked built. Test added.

### 2026-11-26 - v4.277: Option Finder - the Entry is always draggable; the chart in its own window

The user, on v4.276: *"the entry price cannot be set from the chart"* and *"is it possible to open the chart in
separate windows and adjust it"*. (1) A drag on the **Entry** - on the chart or on the bar's handle, or the
arrow keys on it - **unticks "fixed at the last price" by itself** (`ofUnlockEntry`) and moves it; ticking the box
again pins the entry to the last price. (2) The chart code moved to **`static/of_chart.js`** (`THFinderChart`: bars
in, prices in, a drag out through `onDrag` / `onUnlock`; the library loader; the autoscale that keeps the three
lines on the scale), shared by the finder tab and by the new **chart window** `GET /options/finder-chart?symbol=`
(`templates/options_finder_chart.html`, chromeless; the "Chart ↗" button beside Chart opens it as one named window).
The two windows talk over a same-origin **BroadcastChannel** `th_of_chart`: the window says hello, the finder
answers with its state (ticker, price, the three prices, the lock, MATP / MBP) on every bar change, a line dragged
in the window comes back as `of-set` and the finder applies it as a bar handle - so the bar, the ranking and both
charts stay in step; the window follows the ticker the finder shows and says when no finder page is open.
`routes/options_page.py::options_finder_chart`. Tests extended.

### 2026-11-26 - v4.276: Option Finder - the price chart under the bar; Entry / Target / Worst dragged on the candles

The user: *"in option finder i need another control by showing the chart and user can adjust from the chart the
Entry, target and SL and the bar will be adjusted accordingly"*. `templates/options.html`: a **Chart** button in
the bar's button column (remembered per browser, `th.of.chart`) opens a 300 px candlestick chart of the ticker
under the bar - daily bars from the Watchlist chart's feed (`/matp/<sym>/prices`, Yahoo, a live view) - with the
three prices as lines in the bar's colours (Entry dashed while "fixed at the last price" is ticked, and not
draggable then), plus the MATP / MBP marks when the finder knows them. **Drag a line** (the pointer turns to
a resize arrow within 8 px of it; the drag is caught before the chart's own pan) and it calls `ofbSet()` exactly as
a bar handle does - the box, the bar and the ranking follow; every bar change (a handle, a keyed price, All /
None) calls `ofcSync()` so the lines follow the bar. The price scale always includes the three lines (an
`autoscaleInfoProvider`), so a far target never falls off the chart. The chart library (lightweight-charts 4.2.0)
is loaded on first use, so the page pays nothing until the button is pressed; the chart moves to the ticker on
screen when it changes.

### 2026-11-26 - v4.275: Discussions - one thread per subject on Discord and Telegram, read back (the structure)

The user: *"we moderator put up a topic or study in the chat either discord or telegram, there will be a thread
created for that topic or studies and user can contribute in the thread which can be read in tradehunter"* -
and *"build the structure first, I have not decided which topic or studies will be created from tradehunter ...
a curated setup, a macro study, a company insight ... the manner how the thread is created has not been decided"*.
**`DISCUSSIONS_DESIGN.md` is the contract** (§6 = what is left to decide). Built:
- **Models + migration `f5a6b7c8d9e0`**: `Discussion` (kind `setup | curated | macro | company | topic`, ref, title,
  body, status, the Discord thread id and the Telegram chat + topic id, counts, `channel_errors`) and
  `Contribution` (channel `app | discord | telegram`, the chat's message id - unique per discussion and channel,
  author, text, time, reply-to, opener flag, the ids an app post got in each chat).
- **`services/discussions.py`**: `open_discussion` (a Discord thread via the bot + a Telegram forum TOPIC in the
  group saved as `telegram_group_id`, the opener posted into both, a failing channel recorded in words), `post`
  (stored, mirrored as "Name: text" into both chats), `sync_discord`, `route_telegram_update` (topic messages
  stored once, the bot's own skipped, groups seen remembered, a private `/start` answered with the chat id),
  `for_subject`, `messages`, `links`, `subject_url`.
- **`services/discussion_sync.py`**: a daemon thread in the web app - the Telegram long poll (the ONE poller per
  token; `TST_DISCUSSIONS_SYNC=0` switches it off) and a Discord pass every 60 s over the discussions active in
  30 days; state in `state/discussions_sync.json`.
- **`services/telegram.py`**: `send_message` (into a topic, returns the message), `create_forum_topic`,
  `get_updates` (long poll), `topic_link`, `group_id`; `_api` takes a timeout. `services/discord.py`: a fetched
  thread message carries its `id`, `author_id` and `reply_to`. `app_settings`: the key `telegram_group_id`.
- **Nav → Discussions** (`routes/discussions.py`, `templates/discussions.html` + `_discussion_chat.html`): the
  list (filters by kind and status), New discussion for moderators (kind, ref, title, body, which chats), the picked
  one as a chat strip (Discord / Telegram / web badges, opener, composer, Open in Discord / Telegram, Refresh,
  Close / Reopen, channel errors in words). Menu key `discussions`.
- **Studies** read through the layer: a study's existing Discord thread is adopted into a `kind=setup`
  discussion on first read; "Open the discussion in Discord / Telegram" opens both; the chatroom shows Telegram
  replies with a sky badge and a "Reply in Telegram" link; a typed reply goes through `discussions.post`.
- **Settings → Integration**: the "Telegram group id (discussions)" field with "groups the bot has seen" and a
  Use button (no JSON reading); **Settings → Data Ingest → Discussions** card (`/discussions/health`); the
  **Hermes tray** gains a "Discussions: …" line and a `Disc OK / stale / err` tooltip piece (tray-sync rule).
- Tests in `tests/test_discussions.py`.

### 2026-11-26 - v4.274: Settings - Integration - the webhook shape check accepts Discord's variants and shows the saved URL masked

The user's real URL tripped v4.273's shape check. `services/discord.py`: `WEBHOOK_SHAPE` now accepts every form
Discord hands out (discord.com / discordapp.com, the ptb / canary hosts, an `/api/vN/` prefix, a trailing slash, a
`?thread_id=` / `?wait=` query; token 20+ url-safe characters), and a failing check shows the saved URL MASKED
(`masked_webhook`: host + path, any piece over 20 characters - the token - as `<…>`, a query as `?…`) so the
member can see what shape is saved without the token ever appearing on screen. Tests extended.

### 2026-11-26 - v4.273: Settings - Integration - a wrong kind of Discord URL is named before any POST

The user, with v4.272: *"Webhook POST failed: HTTP 400"* and no message - Discord answers a bare 400 when the
URL is not a webhook at all (a channel link, a token, a URL with spaces). `services/discord.py`:
`webhook_shape_problem(url)` says in words what is wrong (a channel link → "open the channel's settings →
Integrations → Webhooks → New Webhook → Copy Webhook URL"; spaces; not https; not the
`https://discord.com/api/webhooks/<numbers>/<token>` shape) or None; `post_embed_why` now also carries
Discord's field-level `errors` and, when the reply has no message, its raw text or "(no message in the reply)".
`routes/admin.py::discord_test` runs the shape check first. Test extended.

### 2026-11-26 - v4.272: Settings - Integration - the Discord test says why it failed

The user, after Telegram went through: the Discord "Send test post" read *"Webhook POST failed - see the server
log"* and nothing else. `services/discord.py`: new `post_embed_why(hook, embed)` answers `(ok, why)` - Discord's
status and message ("404 Unknown Webhook" = the webhook was deleted or the URL is wrong) or the network error;
`post_embed` delegates to it, unchanged for its callers. `routes/admin.py::discord_test`: the reason, escaped,
with the likely fix in words (404 → make a new webhook in the channel's Integrations → Webhooks and save its URL;
401/403 → copy the URL again; 429 → wait; a connection / TLS error → the server could not reach discord.com).

### 2026-11-26 - v4.271: deploy/tls_peek.py - what a host's TLS handshake hands this Python

With v4.270 the Telegram test on Hermes read *"CERTIFICATE_VERIFY_FAILED: self-signed certificate in certificate
chain"*. New `deploy/tls_peek.py <host>` (diagnostic only, no token, changes nothing): with verification off it
prints the TLS version and every certificate the server sent (subject / issuer / validity; the last one is the
root, which tells a real public chain from an intercepting firewall), then what this Python verifies against
(OpenSSL paths, `SSL_CERT_FILE` and friends, the store count, certifi) and a verified handshake as the app does
it with the exact error. From the laptop: Telegram's chain ends in "Go Daddy Root Certificate Authority - G2",
trusted here - so on Hermes that root is missing from the Windows trust store (a Server 2019 VM whose root
auto-update never fetched it). Run it on Hermes: `py -3.12 deploy\tls_peek.py api.telegram.org`.
**Outcome (2026-11-26):** confirmed - Hermes's Python loaded only 25 roots and the verified handshake failed with
code 19. Fixed on Hermes without touching the app: `certutil -generateSSTFromWU C:\temp\roots.sst` then
`certutil -addstore -f Root C:\temp\roots.sst` (411 roots after; the `Import-Certificate` form kept being
doubled by the RDP paste, certutil's short line went through). The test message then arrived in the chat with
`@Tradehuntersetupbot`, the platform's bot (token + the admin's chat id saved on Settings → Integration, not in
the vault). No restart needed - Python reads the store on every call. If a future Hermes rebuild shows
`CERTIFICATE_VERIFY_FAILED` on any public site, run the same two certutil lines first.

### 2026-11-26 - v4.270: Settings - Integration - the Telegram test says why it failed

The user linked a bot (`@Tradehuntersetupbot`) and pressed "Send test message": the card read *"Telegram send
failed:"* and nothing after it. The reason was there but unescaped - a network error from `urllib` reads
`<urlopen error ...>`, which the browser took for a tag and hid. `routes/admin.py::telegram_test`: the reason is
HTML-escaped, and a network-shaped reason (urlopen / getaddrinfo / timed out / refused) adds "the server could
not reach api.telegram.org (DNS, firewall or proxy on Hermes)". Test added.

### 2026-11-24 - v4.269: Option Finder - a tile or row opens the call's Reward / risk working in a window

The user: *"when clicked on the tile, we need to show the R/R in a new window which is the option value model
price. Example: [C(2000) - c(1000)] / [c(1000) - c(900)]. Reward = call option price if share price reach $2000
- call option price if share price is at $1000. Risk = call option price if share price is at $1000 - call option
price if share drops to $900. R/R = Reward/Risk"* and *"the reward/risk column in the panel below will also
show this?"* (yes - a click anywhere on a table row, the Reward / risk cell included). New
`services/opt_finder.working()`: one call's figures with the finder's own rules and inputs - c(entry) today
with the stock at the entry price, c(target) and c(worst) on the valuation date (the payoff at expiry, else
Black-Scholes at the contract's own IV), each split into intrinsic and time value, Reward, Risk, R/R, ROI,
breakeven and the chance above it - so the window agrees with the table to the cent. New
`GET /options/rr?symbol=&expiry=&strike=&target=&worst=&mode=&date=&entry=` (`routes/options_page.py`) renders
`templates/options_rr.html`: a chromeless page with the inputs, the three model prices as cards, the fraction
written the way the user wrote it with the numbers filled in, the result, ROI / breakeven / chance, a
"Contract history" link and Close; a refused input is shown in words. `templates/options.html`: a click on a
finder tile or table row now opens that page in one named window (`th_of_rr`; the next click replaces the
call) instead of the contract's history, which the window links to. Tests added.

### 2026-11-23 - v4.268: Sector Rotation - a fund's holdings open in their own window; the panel below is gone

The user: *"when user click the ETF i need a new window to pop up to show the ticker rather than shown in the
panel below. Remove the panel below."* `templates/sector.html`: the Holdings section under the Performance
table and its script are removed; a row click still ticks the fund on the chart and marks the row, and now
opens `/sector/holdings?symbol=<fund>&group=<days|weeks|months>` in a pop-up window (one named window,
`th_sector_holdings`, so the next click replaces the fund in the same window). The tab no longer lands on the
best sector's holdings on load. New `templates/sector_holdings.html` + `routes/sector.py::sector_holdings_window`:
the holdings table as it was - #, Ticker, Weight, Sector, Industry, Last, every period of the group with the
tinted cells, a Show selector (opens on the group the tab showed), the find box, sort by a heading, a ticker
opens its chart window - on a chromeless page (no site header / menu, the chart window's rule); an unknown
fund is a 404. Tests updated and added.

### 2026-11-23 - v4.267: Options - a remove button on the watchlist pane

The user: *"the watchlist in option i need to have the remove button"*. `templates/options.html`: every row of
the surface's watchlist pane carries a **×** (faint until the row is hovered, red under the pointer; Enter /
Space by keyboard) on the lists the member may edit; a click asks "Remove X from <list>?" then posts to the new
`POST /options/api/watchlists/remove` (`routes/options_page.py`, `{key, symbol}`), drops the row at once and
re-reads the lists. The rule is the Watchlist page's: **My Watchlist** = unstar (any member); a **screener /
Selective / All** list is the MATP rows, which only a moderator may delete (every MATPLevel row of the symbol
goes; a screener run can list it again) - a member sees no × there, and the server refuses in words anyway.
`/options/api/watchlists` now says `can_remove` per list. Tests added.

### 2026-11-23 - v4.266: Option Finder - a refused price shows why, and the fix is one click

The user's screenshot after v4.265: ARM at 152.20, the bar a bare line with one dot at its left edge, the note
*"set a target above your entry price (218.10)"* and no table. Cause: the entry handle was unlocked and the entry
price saved for ARM on an earlier day (218.10) is far above today's 152.20, so every Target is below it and the
finder refuses; the refusal answer carried no price, so the bar could not draw "Now" and the handles piled at an
edge. Three changes. `routes/options_page.py`: a refused price (`FinderError`) still answers with the stock's
price (`refused: true`, `spot`, `symbol`, `name`), so the bar draws. `templates/options.html`: (1) the bar widens
by itself so every handle - entry, Target, Worst - is on the scale (shown, not saved), so a stale price is seen
and can be dragged; (2) the refusal note (`ofRefusal`) offers the fix as buttons: **"Price from today's price
… instead of your entry …"** (puts the entry back to "fixed at the last price") and **"Start over: Target +10%,
Worst -5%"**, each re-running the finder at once; "drag a handle / right-click the bar" stays as the manual way.

### 2026-11-23 - v4.265: Option Finder - a keyed figure the finder would refuse is refused on the spot

The user, on v4.264: *"after changing the figures the table in the options finder is not showing"*. Reproduced
locally with a mocked answer: the page's path is sound (the finder re-runs with the new prices and the table
draws), so the table vanishes when the SERVER refuses the prices - `opt_finder.find` rejects a Target at or below
the price the calls are priced from (today's, or the member's entry) and a Worst at or above the Target - and on
any refusal the page empties the table and prints a one-line note that is easy to miss. `templates/options.html`:
(1) `ofbAskPrice` checks the same rules as the figure is keyed - a Target not above the entry price, a Worst not
below the Target, a Target not above the Worst, an entry beyond 50 % of today's price - and refuses it with the
rule and what to do, keeping the old price and the table; "Key in a price…" splits Target / Worst at the entry
price (not today's) when the entry is the member's own. (2) A refusal from the server now stands out (rose box)
and ends with how to get the table back ("drag a handle or right-click the bar").

### 2026-11-23 - v4.264: Option Finder - a keyed price moves a handle

The user, on v4.262: *"after click custom price and input figure the status bar did not change in price"* - the
"Custom price" item only widened the bar to reach the price and moved nothing, so the bar read the same.
`templates/options.html`: the item is now **"Key in a price…"** and the price SETS a handle - above the current
price it becomes the Target, below it the Worst case (the bar still widens to the next 5 % when it must); the
current price itself is refused with a hint. The menu also always lists **Set Target price… / Set Worst price…**
(and Set Entry price… while the entry is movable), each with its present price, the handle under the pointer
first in bold. The moved handle flashes for a second so the change is seen.

### 2026-11-14 - v4.263: Calendar - which economic releases a member's calendar shows

The user: *"the economic calendar is set to have all event and it is so many. I want user to be able to select
which event to show in his calendar so it is a per user setting. By default the calendar for the item in the
macro insight will be default calendar events"*. New `services/cal_events.py`: each member keeps one of three
choices in `User.prefs["cal_econ_events"]` - **Macro Insights** (absent = the default: the releases the Macro
page's topics read - CPI, PCE, PPI, the Fed decision / FOMC, unemployment, payrolls, GDP - derived from
`macro_topics` so a new topic joins by itself), **All events** (`"all"`, what the page showed before) or **My own
list** (`{"titles": [...]}`, the feed's release titles, matched across every picked country; an empty list =
none). `routes/calendar.py`: the month panel filters the feed through that choice (`_econ_for`); an **Events**
button in the Econ group (showing the choice) opens `GET /calendar/events/panel` - a drawer (`_cal_events.html`)
with the three choices over every title the feed has ten weeks either side of today (Macro titles first, loudest
first, then the rest A-Z, impact dot and count per title, a find box, Tick / Untick shown; ticking a box switches
to My own list); `POST /calendar/events/save` stores it and reloads the month panel to the view the member was
reading (an out-of-band swap; only our own panel path is accepted as the return URL); `/calendar/events/close`.
`calendar.html` carries the `#calEvents` host. Tests in `tests/test_calendar_events.py`. Found while checking
against the live feed: TradingView now titles the US Fed decision plainly "Interest Rate", so the Fed Funds
topic's release pattern in `services/macro_topics.py` gains it (the Macro page's "next release" for the Fed
had been missing it too).

### 2026-11-14 - v4.262: Option Finder - the price bar's range is the member's own

The user: *"i need the rate +- % of the price movement to be adjustable by user manually key in the value, so when
use right click on the price, it will give a list of price to be selectable by user which will give preset value
from +-10% to +-100% or a custom price to be key in by user and that will auto adjust the button range on the left
side"*. `templates/options.html`, the finder's price bar: **a right-click anywhere on the bar** (the price, a
handle, the buttons) opens a menu - the presets ±10 % to ±100 % in steps of 10, "Custom range %…" (key in any whole
percent, 1-500), "Custom price…" (key in a price; the bar widens to the next 5 % that reaches it), and, when the
right-click was on a movable handle, "Set Worst / Target / Entry price…" (the handle moves there, the bar widens if
it must). The range buttons on the bar's left gain a **fourth button** that shows the member's own range (±45 %)
when it is not 10 / 20 / 30 and, clicked, asks for a keyed %. Any range is remembered (`th.of.range`, no longer
only 10 / 20 / 30); the tick marks walk out from 0 so an odd range still ends on a labelled tick at each edge. A
right-click on a handle no longer starts a drag. Test added.

### 2026-11-09 - v4.261: Sector Rotation - larger type again

The user, after v4.260: *"i need the font to be bigger"*. `templates/sector.html`: the tables and tick boxes
14 -> 16 px, column headings 11 -> 12 px, helper lines / controls / buttons 12 -> 13 px, card titles 16 -> 18 px,
side-tab labels 14 -> 16 px, the line tags and the chart's axis text 12 -> 13 px; the tick column 16 -> 18 rem.

### 2026-11-09 - v4.260: Sector Rotation - larger type

The user: *"the font size in the sector rotation page too small, please increase it"*. `templates/sector.html`:
every size on the page steps up - the Performance and Holdings tables and the tick boxes 12 -> 14 px, their
column headings 10 -> 11 px, the helper lines, controls and range / group buttons 11 -> 12 px, the card titles
14 -> 16 px, the side-tab labels 13 -> 14 px, the line tags 11 -> 12 px, the chart's axis text 11 -> 12 px
(`layout.fontSize`). The tick column widens 14 -> 16 rem so the fund names still fit at the new size.

### 2026-11-09 - v4.259: Sector Rotation - the chart and the Performance table are adjustable in height

The user: *"make the chart and the performance pane in sector rotation adjustible"*. `templates/sector.html`: a
drag grip (a short bar) under the ETF history chart sets the chart's height (220-1600 px; the tick column
follows, the chart re-fits through `autoSize`, the line tags re-place), and one under the Performance table sets
the height the table scrolls inside (no cap until dragged, the column headings stay put while it scrolls).
Double-click a grip to reset (the chart to 400 px, the table to its whole height). Each size is kept per
browser (`localStorage` `th_sector_h_chart` / `th_sector_h_perf`, screens differ per device). Both card bodies
are wrapped (`#scFold-chart`, `#scFold-perf`) so a grip folds away with its card; the table now sits in
`#scPerfScroll`. Pointer events with capture, so a drag works with a mouse or a finger.

### 2026-11-09 - v4.258: Sector Rotation - the ticked funds are remembered per member

The user: *"the selection of the ETF list make it a user memory, when user tick to show in chart it will
remember and show it when the page is loaded"*. The funds ticked on the Sector Chart are saved **per member on
the server** (`User.prefs["sector_chart_ticked"]`, not the browser), so the chart opens on the same lines from
any PC or phone. `routes/sector.py`: `sector_home` renders the saved set as the checked boxes (`_sector_ticked`;
SPY for a member who has never ticked; an empty set is kept as "none ticked"); new `POST /sector/api/ticks`
(`{"symbols": [...]}`, unknown symbols dropped, `null` clears back to the default). `templates/sector.html`:
every tick change - a box, All / None, a row click that ticks its fund - posts the current set once, 400 ms
after the last change. Test added.

### 2026-11-09 - v4.257: Sector Rotation - the Performance and chart cards collapse

The user: *"in the performance table I need to have able to collapse so that user can see the ticker table"*.
A chevron button at the right of the Performance card's header folds the table away (the header with the
Show selector stays), so the Holdings table rises into view; the ETF history card has the same button. Each
choice is kept per browser (`localStorage` `th_sector_fold_perf` / `th_sector_fold_chart`); re-opening the
chart card refits it and re-places the line tags. `templates/sector.html` + the new
`templates/_sector_fold_btn.html` (the button, included twice with `_fold` set).

### 2026-11-09 - v4.256: Sector Rotation - the tick boxes stand to the right of the chart; the folded strip stays left

The user, correcting v4.254: *"when hide the tab should still stay right [where it is]. I want the ticker panel to
show at right"*. `templates/sector.html`: the tick-box panel ("ticker panel") is now a column to the RIGHT of
the ETF history chart - one row per fund (tick, swatch, ticker, name, the value at the range end / under the
crosshair), 14 rem wide, scrolling inside the chart's height, under the chart on narrow screens - instead of
the wrapped row above it; the folded side rail is back to a 3 rem strip on the LEFT (the v4.254 move to the
right edge is undone), the chevron points left to hide and right to bring it back.

### 2026-11-09 - v4.255: Sector Rotation - headings gone; the chart tags carry the fund's name

The user: *"i do not want the sector rotation wording (save some space), the ETF History and the description
also remove. The ticker name in chart show the full name not the ticker"*. `templates/sector.html`: the page
heading row and the chart card's "ETF history" title + description are removed (the "closes to" date moves
into the chart card's header row); the tag at the end of each drawn line and the price-axis label now show
the fund's NAME ("Health Care", "S&P 500") instead of the ticker. The browser-tab title keeps "Sector Rotation".

### 2026-11-09 - v4.254: Sector Rotation - the folded panel parks on the right; a name tag on every line

The user, after v4.253: *"when hide the ticker panel does not move to right"* and *"the name of the ticker is not
shown in the chart"*. `templates/sector.html`: (1) the folded rail is now a 3 rem strip at the RIGHT edge of the
page (`order: 2`, grid `1fr 3rem`), so the chart, the tables and the RRG embed slide left and span the whole
window; the chevron points right to hide, left to bring it back. (2) Every drawn line on the ETF history chart
carries a tag at its end INSIDE the plot - the ticker and the fund's name in the line's colour ("XLV Health
Care"), tags nudged apart when two line ends sit close - placed by `placeTags()` from the series'
`priceToCoordinate` / `timeToCoordinate` and re-placed on range change, tick change, fold and resize. The
price-axis label of v4.253 ("XLV +26.9%") stays.

### 2026-11-09 - v4.253: Sector Rotation - the side panel folds away; the chart names each line

The user: *"I want the side panel to be able to hide to the side with a button ... want in the chart it will
show the name of the ticker"*. `templates/sector.html`: a chevron button at the top of the rail folds it to a
3 rem icon strip (the two tab icons stay clickable, their names in the tooltip) and the panes take the room;
the button turns to unfold it; the choice is kept per browser (`localStorage` `th_sector_rail_folded`). On the
ETF history chart each line now carries its ticker: the price-axis label reads e.g. "XLV +26.9%" (the series
`title`), so a drawn line is named without looking back at the tick boxes.

### 2026-11-09 - v4.252: Sector Rotation fills the window

The user: *"i want the page to occupy full page not in the center"*. `templates/sector.html` overrides
`base.html`'s `main_class` block (the default is a centred `max-w-6xl` column) with a full-width main, as the
Watchlist, Options and Calendar pages already do - the RRG embed, the ETF chart and the two wide tables now
use the whole window.

### 2026-11-09 - v4.251: Sector Chart - all days, all weeks or all months as columns

The user, on the 26 periods: *"this i need it to be in shown all day, all week, or all month"*. The Performance
table no longer shows ONE picked period: a **Show** selector - **All days | All weeks | All months** - makes
every period of the group a column (1d-10d, 1w-10w or 1m-6m), each cell the return tinted green / red against
the biggest move in the table, a click on a column heading sorts the funds by it (the heading highlighted, the
column bold), the Trend sparkline covers the group's longest window (10d / 10w / 6m). The **Holdings** table
follows the same group: its Return + bar + 1w/1m/3m/6m columns are replaced by the group's columns, all
sortable, the same tint. Opens on months, sorted by 1m. `templates/sector.html` (the 26 periods arrive as
JSON; both table heads are built by the page), `routes/sector.py` + `services/sector_chart.py`
(`DEFAULT_GROUP`), `tests/test_sector_chart.py`. No server-side data change.

### 2026-11-09 - v4.250: Sector Rotation revamped - two side tabs, RRG Chart | Sector Chart

The user: *"in sector rotation page i need to revamp it. Currently is a 3 panel in vertical page. I need two side tab.
First Tab - The RRG Chart. Second Tab - Sector Chart. I want a chart on top that will show all the ETF chart with
ticker box when tick the historical data of the etf will be shown in the chart. Then below the chart is a table that
show all the ETF performance with option to compare it as follow 1d..10d, 1w..10w, 1m..6m with a small chart on the
table also. with the ETF selected on the 3rd table below it will list the tickers in table and stock in the ETF will
be shown with sector and industry will be shown and the performance will also be shown."*

- `app/services/sector_chart.py` (new): `PERIODS` (26, in TRADING days: 1d-10d, 1w-10w = 5 each, 1m-6m = 21 each),
  `ret` / `returns`; `etf_table()` - the 13 funds (11 SPDR sectors + SPY / QQQ) with 2 years of daily closes for the
  chart (`series`), the return over every period and the sparkline tail (Yahoo through `services.prices`, the same
  5y cache entry `services.etf` uses; 10-min cache); `holdings_table(etf)` - the issuer's book (`etf_holdings`,
  weights) joined to a ticker -> sector / industry map built from the 11 Finviz sector screens (`services.industry`)
  in a background thread the first time (`industry_map()`, state ready | loading | failed), each of the heaviest
  `RETURN_CAP` = 120 holdings priced from its own daily closes (12 threads) for the same 26 returns.
- `app/routes/sector.py`: `GET /sector?tab=rrg|chart` renders the new page; `GET /sector/api/etfs` and
  `GET /sector/api/holdings?symbol=` feed it. The old fragment routes (`/returns`, `/rrg`, `/industries`, `/symbols`,
  `/basket`, `/filter`, `/chart`, `/chart-window`, `/etf-structure`) are untouched; the page no longer calls them
  except `/chart-window` (a holding click opens its chart in a new window, as before).
- `app/templates/sector.html` (rewritten): a left rail with the two tabs (icons, Macro's style); RRG Chart = Optuma's
  embed as before; Sector Chart = (1) the ETF history chart - a tick box per fund in the fund's colour (SPY on by
  default; All / None), lines rebased to 0% at the start of the range (1M 3M 6M 1Y 2Y), the end-of-range % beside each
  ticked fund (the crosshair value while hovering); (2) the Performance table - period pills in three rows (days /
  weeks / months), rows best-first with the return, a centred bar and a sparkline of that window; a row click picks
  the fund (and ticks it on the chart); first load picks the period's best sector; (3) the fund's Holdings - logo,
  full name, book date; ticker (logo), weight, sector, industry, last, the picked period's return with a bar, and
  1w / 1m / 3m / 6m; sortable headers, a find box, the sector/industry columns fill in once the map is built (the
  page re-asks every 5 s); a row click opens the ticker's chart window. The earlier three columns (Finviz filter,
  Sector & Industry drill-down with setup conditions, ticker list, inline chart) are gone from the page.
- `tests/test_sector_chart.py` (new): the periods, the ETF table shape and returns, the holdings join (weight order,
  cap, share-class chart symbol, missing map entries), the page's two tabs / 13 ticks / 26 pills and the API.

### 2026-11-08 - v4.249: the Macro study board removed

The user: *"remove the micro study page"* - the pre-v4.243 six-section study board kept at `/macro/study`.

- `app/routes/macro.py`: `GET /macro/study`, `GET /macro/section/{key}`, `POST /macro/section/{key}/refresh` and
  `POST /macro/section/{key}` are gone (all answer 404 now), with their helpers and imports; the module keeps the
  seven-topic page and its three API routes. The `macro_analysis` table stays (no schema drop), still written by
  `POST /api/macro/{section}` in `routes/api.py` for the agent.
- `app/templates/macro_study.html` and `app/templates/_macro_section.html`: deleted.
- `app/templates/macro.html`: the "Study board →" link is gone from the page header.
- `MACRO_STUDY_DESIGN.md`: status line says superseded / page removed, with what survives of it.
- Left in place, now unused by any page: `services/indicators.section_summaries` / `refresh_section` and
  `services/macro.py` (the cross-asset tiles). Remove them in a later tidy-up if nothing picks them up.
- `tests/test_macro_topics.py`: the study page and its fragment answer 404; no "Study board" link on `/macro`.

### 2026-11-08 - v4.248: an icon per Macro topic, animated on the active one

The user: *"can you add some icon to the or gif for the each item in macro?"*.

- `app/services/macro_topics.py`: `ICONS` - one inline SVG line icon (24x24, stroke = currentColor, Lucide-style
  paths, no external file) per topic with its colour and a motion name: Inflation a flame (flickers), Fed Funds a
  landmark, Exchange Rates two arrows (slide), Unemployment a briefcase, Economic Cycles circling arrows (turn),
  Economic Growth a rising line (lifts), National Debt a balance (tilts). `icon(key)`; `rail()` rows and the API's
  `topic` carry it.
- `app/templates/macro.html`: the rail shows the icon as a tinted tile (`.mc-ico`, `--c` = the topic colour) with the
  tone dot on its corner, the label and figure beside it; the header shows the same icon larger (`#mcIcon`). The
  active rail icon and the header icon draw themselves in (`stroke-dashoffset`) and then run the topic's own small
  loop - the "gif" the user asked for, without an image file; off under `prefers-reduced-motion`. Light theme keeps
  the dot's white ring. The post-load dot/word refresh uses the new markup.
- `tests/test_macro_topics.py`: seven icon tiles in the rail, an icon for every topic key, the API's topic icon.

### 2026-11-07 - v4.247: Yahoo series without yfinance; the Exchange Rates page is never blank

The user, on Hermes: *"why i dont see the data on chart?"* - Exchange Rates showed "No data yet", a "-" headline and
an empty chart, with only the hidden FRED broad index holding a value. Cause: `indicators._fetch_yahoo` went through
`resources/yf_daily_bars` → `yfinance`, which is NOT in `app/requirements.txt`, so in the Hermes venv every Yahoo
series (DXY, VIX, TNX, GLD, USO, EEM) failed with an ImportError (visible per series under Settings → Data Ingest →
Macro Series) while every FRED series loaded. The dollar page's only default-on series was the empty DXY.

- `app/services/indicators.py`: `_fetch_yahoo` now reads Yahoo's chart endpoint over the app's OWN pooled httpx
  client (`_fetch_yahoo_chart`, `services/prices._client()`, the MATP chart's path), asked by DATE WINDOW
  (`period1`/`period2`, `interval=1d`) - `range=max` makes Yahoo downsample (DX-Y.NYB came back as 169 three-month
  bars; the window gives ~7,600 daily closes); null closes dropped. The yfinance path is `_fetch_yahoo_yf`, the
  fallback for a machine that has it. No new requirement - the deploy's restart runs the refresh 90 s later and
  stores DXY.
- `app/services/macro_topics.py`: `read_dollar` falls back to the Fed's broad index (`dtwexbgs`) when DXY is empty -
  headline "Broad dollar index", the same 52-week range / 200-day reading, a line saying DXY is not fetched yet.
- `app/templates/macro.html`: when none of a chart's default-on series has any points, every hidden series that does
  is switched on (`onMap`), so a chart with data is never blank; the reference lines attach to the first visible
  series WITH DATA (right axis preferred, else any), never to an empty one.
- `tests/test_macro_topics.py`: the broad-index fallback; the Yahoo read goes through `prices.fetch_daily_ohlc` with
  `rng="max"`, drops rows before `start` and null closes.

### 2026-11-07 - v4.246: the SPY and QQQ tick boxes removed again

The user, on seeing v4.245: *"i dont need the SPY and QQQ tick box"*. The Fed Funds Rate tick (v4.244) stays.

- `app/services/macro_topics.py`: the `spy` / `qqq` toggle series and their panel entries are gone; the Inflation
  topic's series are `cpi`, `pce`, `ppi`, `effr` again.
- `app/services/indicators.py`: the two `SEED` rows are gone. A table that already seeded them (a Hermes that pulled
  v4.245) keeps the rows; they are unused and harmless.
- `app/templates/macro.html`: unchanged - the generic bits of v4.245 (ticks grouped at the legend's right, `$` in
  `fmt`) stay for any future toggle.
- `tests/test_macro_topics.py`: the inflation payload test expects `effr` as the only tick.

### 2026-11-07 - v4.245: SPY and QQQ tick boxes on the CPI, PCE and PPI charts

The user: *"i also want QQQ and SPY ticker box"*. Two more tick boxes beside the Fed Funds one on each inflation chart,
so the course's "how it reaches stocks" can be seen against the data.

- `app/services/indicators.py`: two Yahoo-sourced series in `SEED` (section `topics`): `spy` (SPY) and `qqq` (QQQ),
  daily closes in dollars, the whole stored window. `ensure_seeded` adds them to a live table at the next page load;
  the daily refresh (or Settings -> Data Ingest -> Macro Series -> Refresh now) fetches them.
- `app/services/macro_topics.py`: the Inflation topic's series gain `spy` (emerald) and `qqq` (slate) as toggles on the
  LEFT axis (prices, not percentages), and every panel lists them after `effr`.
- `app/templates/macro.html`: the tick boxes sit together at the legend's right (`first` on the first tick carries the
  `margin-left: auto`); `fmt` writes a `$` unit as `$123.45`. The left price scale appears while any ticked series
  uses it (already the case since v4.244).
- `tests/test_macro_topics.py`: the inflation payload test now expects `effr`, `spy`, `qqq` after each index and
  checks the ETFs' axis, unit and source.

### 2026-11-07 - v4.244: the Fed Funds Rate as a tick on the CPI, PCE and PPI charts

The user: *"in the CPI PCE and PPI I want you to give a ticker to show the Fed Fund Rate in the chart"*. The course's
point is that the Fed moves the rate to keep inflation in the 2-4% zone, so the two belong on one chart.

- `app/services/macro_topics.py`: the Inflation topic's series gain `effr` (the effective Fed Funds Rate, FRED `DFF`,
  already stored for the Fed Funds topic) with `on: False` and a new `toggle: True` flag, and every panel (CPI, PCE,
  PPI) lists it after its own index; `payload()` passes `toggle` through to the page. Same % axis, a thin rose line.
- `app/templates/macro.html`: a series flagged `toggle` is drawn in the legend as a TICK BOX ("✓ Fed Funds Rate
  (effective)"), right-aligned, off until ticked. The tick is ONE state shared by all the tabs (`ticks` map + `isOn`):
  tick it on CPI and the PCE and PPI charts open with it on. The legend's show/hide click handler now goes through
  `setOn()`, which also keeps the left price scale's visibility right; the reference lines never attach to a toggle
  series.
- `tests/test_macro_topics.py`: the inflation payload test checks every panel ends with `effr`, that it is a toggle
  off by default, and that nothing else is.

### 2026-11-07 - v4.243: Insights -> Macro is the course's seven topics - gauges, history charts, readings, the link sheet

The user shared the Beyond Insights "Macro Insights" material (`BI Materials/`: Section 1 slides + "Key Data Source
Links v1.20") and asked for a macro DASHBOARD rather than a re-read of it: *"I want the 7 topics to be on a side menu
tab and when user click on it, it will show the interactive historical data which user can interact with and based on
the materials which give interpretation of the data"*, *"if the data only showing the latest it has no meaning, we need
to see the historical data so that we can see the trend"*, *"the page looks too wordy, can you make it more graphical"*.
- **`/macro` is rebuilt** (`routes/macro.py`, `templates/macro.html`): a left rail of the seven topics - Inflation,
  Fed Funds Rate, Exchange Rates, Unemployment, Economic Cycles, Economic Growth, US National Debt - each with a colour
  dot, the headline figure and the verdict word. The chosen topic shows: the headline number with a **gauge** (the
  course's healthy zone shaded - CPI/PCE 2-4%, unemployment 4-6%, the Fed's target range, the dollar's 52-week range
  with the 200-day tick, GDP's 0 line with the GDPNow tick, debt's 100%-of-GDP line; Cycles shows a four-stage track),
  3m/12m trend chips, flags for the course's warning rules (rising streaks, the Sahm rule, two negative quarters), a
  next-release chip (Calendar feed, countdown, forecast/previous); the **full stored history as an interactive chart**
  (lightweight-charts, up to 25 years, the zone tinted, reference lines, legend toggles, 1Y-All ranges, hover readout);
  four glance cards (the cause-and-effect chain, stock winners/losers, watch-for rules, the one-sentence reading) and
  **"Where to look it up"** - the sheet's links for that topic grouped under the sheet's headings (user: no separate
  tab, *"put the data link to each of the page which is relevant"*); the course notes folded away.
- **Inflation has CPI | PCE | PPI tabs** over one chart, each with ITS OWN reading, gauge and next release (user:
  *"when i press CPI, PCE and PPI the top data did not change"*). CPI and PCE carry the 2-4% zone; PPI has none - the
  course gives it none (*"the CPI PCE and PPI are all 2% -4%?"*).
- `services/macro_topics.py` (new): the topics, bands, per-topic readers (`read_price_index`, `read_fed_funds`,
  `read_dollar`, `read_unemployment`, `read_cycle` + `cycle_stage` (estimated - Fidelity's chart has no feed),
  `read_growth`, `read_debt`), gauges, glance content, `next_release`, `payload`. `services/macro_links.py` (new): the
  108 links of the sheet, each tagged with its topic(s). The old six-section study board stays at **`/macro/study`**.
- `services/indicators.py`: 12 new FRED series in `SEED` (PCEPI, PPIFIS, DFEDTARU/L, DFF, DTWEXBGS, SAHMREALTIME,
  A191RL1Q225SBEA, GDPC1, GDPNOW, GFDEBTN, GFDEGDQ188S; section `topics`); `ensure_seeded` now ADDS missing keys to a
  live table; FRED is fetched **without an API key** through its public `fredgraph.csv` when `TST_FRED_API_KEY` is
  unset; a refresh UPDATES revised values; `refresh_keys` / `points_for`; the Yahoo fetch asks yfinance directly for
  an index symbol (the batch fetcher turned `DX-Y.NYB` into `DX-Y-NYB`, so DXY had never been stored).
- `services/macro_refresh.py` (new): the series are refreshed **once a day inside the web app** (90 s after start,
  then every 24 h; `TST_MACRO_REFRESH=0` turns it off), state mirrored to `state/macro_refresh.json` for the tray.
  **Settings -> Data Ingest -> Macro Series** (`/finviz/macro`, `_macro_health.html`): the last run, every series'
  newest observation, failures, "Refresh now" (moderators). Hermes tray: a "Macro series" line (tray-sync rule).
- Tests: `tests/test_macro_topics.py` (new). Checked in the local preview with real FRED/Yahoo history (33 series,
  106k observations in 56 s).

### 2026-11-06 - v4.242: an "Insights" menu (Macro, Industry, Company); Sector & Industry becomes Sector Rotation

The user: *"I need to build a menu call Insights"*, *"there will be Macro, Industrial and Company as submenu"*, *"after
calendar"*, the label *"Industry"*, *"i want to revamp the whole thing but you can keep what you have already done"*,
then *"the sector and industry menu change it to Sector Rotation"*.
- `app/menus.py`: a new **Insights** dropdown right after Calendar - **Macro** (`/macro`) and **Company**
  (`/company-analysis`) open the pages that exist today (back from `OFF_NAV_KEYS`, off the bar since 2026-10-01) until
  the revamp replaces them; **Industry** is a new menu key `industry`. The top-level **Sector & Industry** is renamed
  **Sector Rotation** (key `sector` and `/sector` unchanged, so grants and links keep working) and sits after Insights.
- `app/routes/insights.py` (new): `/insights/industry`, an under-construction page (the shared `strategy.html`
  layout) pointing to Sector Rotation for now; `app/main.py` registers it behind `require_menu("industry")`.
- `app/templates/sector.html`: the page's help text says Sector Rotation.
- A member whose menu access is a fixed list sees Industry only once an admin ticks it in the admin console
  (everyone else sees it at once).
- Tests: `tests/test_menus.py` (new).

### 2026-11-02 - v4.241: the Option Finder follows the ticker clicked in the watchlist

The user: *"in option finder when a ticker is clicked, the option finder details did not change"*. With "fixed at the
last price" unticked, a ticker with no entry price saved yet stopped the finder ("Drag the Entry handle...") and the
LAST ticker's table, map and bar stayed on screen. In `options.html` (`runFind`):
- When the ticker changes, the previous ranking (table, map, info line, price) is cleared at once.
- A ticker without its own entry price is priced from its last price, and the Entry handle starts there (saved for
  that ticker); the member drags it from there.
- Checked in the local preview with two tickers, entry fixed and not fixed. Tests: `test_opt_finder.py`.

### 2026-11-01 - v4.240: the watchlist pane's price, change and liquidity line up in columns

The user: *"the price and the percentage in all the watchlist should align so it looks neat"*. In `options.html`:
the price, the day change and the liquidity verdict sit in fixed-width, right-aligned columns (`.vol-wl-pv`,
`.vol-wl-pc`, `.vol-wl-lq`), so every row lines up whatever the figures; the left panel is 1 rem wider (`lg:w-60`) so a
four-letter ticker keeps its full name (a longer one ends in an ellipsis; the hover names it). Checked in the local
preview (four tickers, prices 8.07 to 1234.50, all edges equal, no overflow). Tests: `test_options_page.py`.

### 2026-11-01 - v4.239: the Volatility Surface's watchlist pane shows each ticker's price

The user: *"in the watchlist in option surface, I need the last price of the ticker. Did massive provide last price of
stock?"* Our Massive plans carry **no live stock quote** (Options Starter has no stock snapshot; Stocks Basic gives
end-of-day bars only), so the price is the one the surface already uses (v4.220): the **official close** once Stocks
Basic publishes it (20:00 ET / 08:00 MYT), else the **estimate from the option prices** (put-call parity, 15 min
delayed).
- `routes/options_page.py`: `/options/api/liquidity` also answers `prices` - `{symbol: {spot, spot_src, spot_as_of,
  chg_pct}}` from `scr_underlying` (`_pane_prices`; a failure there leaves the verdicts intact).
- `options.html`: each pane row shows the price and its day change (green / red) before the liquidity verdict; an
  estimate is marked `~`. The hover table opens with the price, the change and where the price came from.
- Tests: `test_options_page.py`.

### 2026-11-01 - v4.238: the Option Finder's price bar marks the MATP and MBP

The user: *"i need the MATP and MBP to be shown in the bar also"*. In `options.html`:
- The bar carries the ticker's **MATP** (orange) and **MBP** (green) from the Watchlist's MATP run - the finder's
  `levels`, the Volatility Surface's colours - as fixed dashed marks with their price (hover: what each is and how far
  from now). A level outside the bar's range sits at that end with an arrow; a ticker without them shows none.
- **Labels never overlap**: each row's labels (Worst / Entry / Target above the line; Now / MBP / MATP under it) are
  laid out side by side as near their marks as the others allow, and kept inside the bar (`ofbSpread` - replaces the
  v4.237 alternate-row rule, which could put a crowded label on top of "Now"). The bar is laid out again when the
  Option Finder tab opens.
- Checked in the local preview at ±10% and ±20% (no overlaps; MATP at the edge on ±10%). Tests: `test_opt_finder.py`.

### 2026-11-01 - v4.237: the Option Finder - settings in the left panel, a slim full-width price bar on top

The user: *"I want to make this panel height slimmer"*, *"i think this we put in left panel add a new one"* and *"so the
bar will occupy the whole top of the table to fix the size"*. In `options.html`:
- **Strategy, Entry price (the "fixed at the last price" tick), Value each call (at its own expiry / on a date) and Rank
  by** move to a new **"Option Finder" box in the left panel**, under the Ticker - shown only while the Option Finder tab
  is open (`tabSet`), stacked to fit the panel.
- The fixed head now holds only the **price bar**, **full width** and slim: the ±10/20/30% buttons stacked on its left,
  the handle labels on one row above the line, the % ticks and "Now" on one row under it (a crowded label drops under
  the line; a label near an end opens inwards so it is never cut off; the explanation is the bar's tooltip). The head is
  61 px high at desktop width (it was about 215).
- Checked in the local preview at 1600 px (the box shows on the Option Finder tab only; no console error).
  Tests: `test_opt_finder.py`.

### 2026-11-01 - v4.236: the Option Finder - prices only on the bar, a tick fixes the entry, the top panel stays put

The user: *"we do not need the target price column, worst case column since we have the bar; we also do not need the
radio button ... my entry price also make it moveable in the bar; just add the button to make the fix entry price as
last price so the entry bar cannot be moved, untick it make it movable ... so we have the two column free up space"*;
then *"the top selection panel in option finder make it fixed and cannot be scrolled"*. In `options.html`:
- The **Target price** and **Worst case** boxes and the **entry radio buttons** are gone; the prices are set on the bar
  only (hidden boxes keep them for the request and for this browser's memory per ticker).
- **"Entry price - fixed at the last price"** tick (with the last price and its source beside it; remembered,
  `th.of.lock`): ticked, the Entry handle sits on the last price and cannot be dragged or nudged; unticked, it drags like
  the others (starting from the last price) and every figure is worked from it.
- A ticker with no saved prices **starts from the bar's defaults** - target +10 %, worst case -5 % - and ranks at once.
- The **top panel** (the inputs and the bar) is **fixed**: it stays at the top while the chart and the table scroll
  under it (sticky).
- Checked in the local preview at desktop width (the results scrolled 400 px under the fixed panel; the fixed entry did
  not move; unticked, it dragged to $98.90 and the table re-priced). Tests: `test_opt_finder.py`, `test_options_page.py`.

### 2026-11-01 - v4.235: the Option Finder - drag the entry, target and worst case on a price bar

The user: *"so now we have current price, entry price, target price, worst case - i want to combine these into a bar
where the bar will indicate 10% to 30% plus minus range and user will be able to drag a line in the bar rather than
typing the price"*. Under the inputs (`options.html`):
- **A price bar** around the current price with a **±10% / ±20% / ±30%** switch (remembered, `th.of.range`; ±20% at
  first), ticks every 2 / 5 %, the **current price fixed** as a blue line ("Now $101.30"), and three handles: **Worst**
  (red), **Entry** (amber), **Target** (green), each labelled with its price and its % from now; the span from the worst
  case to the target is shaded red -> green.
- **Drag a handle** (mouse or touch) to set its price - it snaps to a sensible step ($0.01 under $20, $0.05 under $100,
  $0.10 under $500, else $0.50), writes its box and the finder re-ranks (the same debounce as typing). Dragging the Entry
  handle switches to "my entry price". Typing in a box moves its handle. Arrow keys nudge a focused handle (Shift = x10).
  An empty box's handle waits faded at a default spot ("(drag)"); a price outside the range sits at the edge with an
  arrow.
- Checked in the local preview (a made-up chain: target dragged 115 -> 118.90, entry 101.30 -> 98.70, re-ranked each
  time). Test: `test_opt_finder.py`.

### 2026-11-01 - v4.234: the Option Finder - price from the current price or your own entry price

The user: *"in the option finder, the data is calculated based on the current price. We need an entry price column. So
in option finder, when the current price radio button is selected is based on the last price (massive has 15 delay);
another radio button will be user defined entry price, the table will be recalculated based on user price"*.
- **Entry price (stock)** - two radio buttons where "Current price" stood: **current price** (the last market pass's
  price, Massive, 15 minutes delayed - as before) or **my entry price** (a box, prefilled with the current price;
  remembered per ticker with the target and worst case). Changing it re-ranks at once.
- `opt_finder.find(entry=...)` works every figure from that stock price: each call's price there (at its own IV, held
  where it is), the strike band, the breakeven's distance and the chance above it; the target must be above it, and it
  must lie within 50 % of the last price. The answer carries `entry` / `entry_src` (last | user); `/options/api/finder`
  takes `entry`.
- The table's **Cost** column is now **Entry price** (what one call costs per share with the stock at that price); the
  info line says "priced from the current price" or "priced from your entry price $X"; "Breakeven closest to the entry
  price" replaces "... today's price". The ranked-surface window opened from the finder carries the entry price too.
  The chart's ATM line stays at the market price.
- Checked in the local preview (a made-up chain: the top call's entry price $1.33 at $101.30 -> $0.57 at $97).
  Tests: `test_opt_finder.py`, `test_options_page.py`.

### 2026-11-01 - v4.233: the Volatility Surface's watchlist pane shows the liquidity only

The user: *"in the option watchlist only show the liquidity column, not need to show the MATP"*. Each ticker in the
watchlist pane (left of the Volatility Surface) now shows the option-liquidity verdict (Liquid / Fair / Thin) alone; the
"MATP 123.45" label is gone (`options.html`, `wlPaint`). The MATP / MBP lines on the surfaces are unchanged.
`test_options_page.py`.

### 2026-10-31 - v4.232: download the Volatility Surface and the Interpolated surface to Excel

The user: *"I need to be able to download data from vol surface IV, price, contract expiry, strike (no need greeks) in
to excel. Both the vol surface and the Interpolated"*.
- A **Download Excel** button on each tab's ticker line (`options.html`, `xlsxDownload`) sends the page's own settings
  (day, options shown, strikes, expiries, common strikes; the ticked horizons on the Interpolated tab) to the new
  `GET /options/api/surface/xlsx?tab=surface|cm` (`routes/options_page.py`), which rebuilds the same grid and returns
  an .xlsx (`services/vol_export.py`, new):
  - **Volatility Surface** - sheet *Contracts*: Expiry, Days to expiry, Monthly (M), Strike, Call / put, IV %, Price
    (Black-Scholes at that IV), Last trade - one row per cell; sheet *IV grid*: strikes down, expiries across.
  - **Interpolated** - sheet *Contracts*: Horizon (days), Horizon date, Strike, Call / put, IV %, Price (at that IV),
    How (the listed expiry, or "interpolated between <expiry> and <expiry>"); sheets *IV grid (moneyness)* and *IV grid
    (strike)*.
  - Every sheet opens with the ticker, the day (latest pass / closing snapshot), the stock price and its source, and the
    method. No greeks (the user's choice). The page's "Hide new and thinly listed" tick is a view only: the workbook has
    every strike of the grid.
- **`openpyxl` added to `app/requirements.txt`** - `deploy\update.ps1` installs it on Hermes (it reinstalls when the
  requirements change).
- Checked in the local preview (both downloads 200). Tests: `tests/test_vol_export.py` (new), `test_options_page.py`.
- (The code went out in commit 36a2d7a, which by mistake carries the v4.231 title; this entry and the version bump
  followed in the next commit.)

### 2026-10-31 - v4.231: the Option Finder - a tick hides the thinly listed contracts from the colour chart

The user: *"in the option finder i need a button ticker to tick to hide the thin contract so that the gaps will disappear
in the colour chart"*. A tick above the chart, **"Hide thinly listed contracts (no gaps in the chart)"** - on by default,
remembered in this browser (`th.of.clean`): the chart leaves out the expiries that carry fewer than half as many ranked
calls as the fullest one, then every strike that still has a gap (the Volatility Surface's own `tidy()`), so it shows
no gaps. The ranked table below keeps every call; the chart's title says how many expiries / strikes were hidden and
whether the #1 call is among them. Redrawn at once, no new request. Checked in the local preview (6 x 6 with 5 gaps ->
5 x 5 with none). `options.html`; `test_opt_finder.py`.

### 2026-10-31 - v4.230: the Option Finder - the coloured surface on top, as wide as its columns, with the price / MATP / MBP lines

The user: *"in the option finder, i want to switch the table to be bottom and the colour up and i want to make the colour
table width to fit and also i need the MATP and MBP and Current price to be marked like the vol surface"*.
- The coloured surface now comes first and the ranked table under it (`options.html`); the surface is only as wide as
  its columns (`.of-mapwrap`: fit-content, capped at the panel).
- On that surface: the **price line (ATM)** between the strikes below and above the price, and the **MATP / MBP lines**
  with the tags on the nearest strikes - the Volatility Surface's own helpers (`levelState`, `levelsBefore`,
  `spotRow`, `levelTags`, `tagHtml`), coloured the same. `/options/api/finder` returns `levels` (the ticker's MATP and
  MBP, `_levels_for`).
- Checked in the local preview with a made-up chain. Tests: `test_opt_finder.py`.

### 2026-10-31 - v4.229: the Option Finder's expiry headings like the Volatility Surface's

The user: *"in the option finder the strike and expiry column - need the expiry horizon like the vol surface and
another surface"*. The finder's surface (under the results) now heads each expiry column the way the Volatility
Surface does: the date, an **M** for the standard monthly, and the days to expiry under it ("Nov 20 '26 M / 21d");
the corner reads "Strike \ Expiry". The results table's Expiry column shows the M too. `opt_finder.find` gives each
row `monthly` (`vol_surface.is_monthly`). Tests: `test_opt_finder.py` (the new flag and headings; and the one-date
test no longer assumes the TOP-ranked call keeps time value - by the calendar its next expiry can be days after the
valuation date - it checks the farthest at-the-money call instead).

### 2026-10-31 - v4.228: the Interpolated tab's headings put the date on top, like the listed tab

The user: *"make the same vol surface, date on top"*. Each horizon column now reads "Nov 29 '26" with "30d" under it -
the same layout as the listed tab's expiry headings (date, then days). `options.html`; `test_options_page.py`.

### 2026-10-31 - v4.227: the Interpolated tab's column headings show each horizon's date

The user: *"in the interpolated vol surface the top column I need the expiry date to be stated - the horizon"*. Each
horizon column now reads e.g. "30d" with "Nov 29 '26" under it - the date that fixed horizon falls on (the surface's
day + N calendar days; a past day's surface counts from that day), as the listed tab shows each expiry's date. The
heading's tooltip names the date too. `options.html` (`hzDate`); test in `test_options_page.py` (the date math run
under node).

### 2026-10-27 - v4.226: Settings shows whether each day's closing snapshot was collected

The user: *"I need to know if the daily snapshot is collected"*. Settings -> Data Ingest -> Option History:
- **Card 4** adds the next close to be read ("Next: the 2026-10-28 close, read from Wed 2026-10-28 16:20 ET (Thu
  04:20 MYT)") and, in amber, how many trading days were missed since the first snapshot.
- **A new table "Closing IV snapshot - last 10 trading days"**: per session `collected` (with the contracts, size and
  when it was saved), `due tonight - after 16:20 ET` (read but not saved yet - it can still be caught up until the next
  open), `today - after 16:20 ET`, `missed` (the next session opened without one: lost, Massive keeps no closing IV
  history) or `not kept yet` (before the first snapshot).
- `option_history_view.snapshot_days`, `opt_snapshot.day_info`. Tests: `test_opt_snapshot.py`, `test_options_page.py`.

### 2026-10-27 - v4.225: Massive's closing IV kept every day; a past day without it is blank

The user: *"our definition of close is the quoted price at the end of the day when market closes"* - and, on the
past-day IV solved from the last trade, *"I prefer it to be left blank when no snapshot exists for that day"*.
Massive's daily options files hold only trades (no IV, no quotes), and the collector's end-of-day pass (from 16:20 ET)
reads Massive's quote-based IV of every contract but each pass replaced the one before.
- **The closing snapshot** - new `app/services/opt_snapshot.py`: after an EOD pass on the full list the screener
  collector (`scr_collector`, lane 4d, its own thread) writes that pass's stored contracts - the contract's DAY BAR
  (open / high / low / close / volume / VWAP) and Massive's IV (from the bid / ask quote), greeks, open interest, the
  price it saw, all from the SAME read (the user: *"we want the time consistency of the data rather than rely on
  separate data source"*) - to
  `<option history>/snapshot/YYYY/YYYY-MM-DD.parquet` (on Hermes `C:\HermesSync\MarketData\option_history\snapshot`),
  once per session; at a start the last such pass is written when its file is missing; skipped when a newer session's
  pass has begun replacing the rows; a failure is tried again in 10 min. Progress keys `snap_state / snap_session /
  snap_rows / snap_at / snap_error`.
- **Past days on the Volatility surface** (`vol_surface.history_rows`, so also the Interpolated tab and the
  interpolation page) read the snapshot: Massive's closing IV, with the greeks and tile figures, every contract with
  open interest (not only those that traded), the official close as the stock price. **A day without a snapshot is
  blank** (a message says from when they are kept) - the IV solved from the last trade is no longer drawn
  (`trade_rows` keeps it for a by-hand look). The day picker lists only the days with a closing snapshot.
- **The day bar is stored** (`scr_contract.bar_open / bar_high / bar_low / vwap`, screener migration
  `e5f7a9b1c3d6`; `massive.parse_snapshot_result` reads the bar's open / high / low; None when the contract has not
  traded in the session read).
- **Contract history** (`contract_view`): a snapshot day takes EVERY figure from the snapshot (day bar + closing IV,
  "Source: closing snapshot"); a day before the snapshots keeps the trade file's prices with a blank IV ("Source:
  trade file"); a snapshot day appears even when the contract did not trade. The CSV gains `vwap` and `source`.
- **Settings -> Data Ingest -> Option History**: a 4th card "Closing IV snapshot" (sessions saved, size, last saved,
  error); card 1 counts the days of the window ("495 of 495 ... plus 12 older"); card 2 says the files carry prices
  only and TradeHunter works the IV30 out of them.
- Not changed: the cell colours / rank / sparkline of the listed tab (`vol_history`) and the Interpolated tab's history
  (`vol_cm_series`) still solve each day's IV from the last trade; IV Rank / IV Percentile (IV30) are unchanged.
- After the pull on Hermes: restart `TST-Options-Screener` (`deploy\setup_screener_task.ps1 -StartNow`) and the
  `IntradayBot-Tray` task.
- Tests: `tests/test_opt_snapshot.py` (new), `test_scr_collector.py` (the EOD pass saved once, the tray line).

### 2026-10-25 - v4.224: a ranking list beside the ranked surface - click a call to show it on the surface

The user: *"or you will give me a ranking list and when I click the list the selected will be overlay in the vol
surface"*. In the window the Option Finder opens (`options.html`):
- **The list**: the left panel gains a "Ranking" list above the watchlist - every ranked call, best first by the
  bar's Rank-by choice: rank, expiry, strike and the ranked figure (its tooltip: cost, breakeven, reward / risk, ROI,
  chance above breakeven).
- **A click picks a call**: the surface then shows only the picked calls (tinted by rank, ringed in green, the rest
  dimmed), scrolls to the one clicked and opens its hover card (with its Option Finder panel). More clicks add calls
  to compare; a second click drops one; **"Show all"** returns to the whole ranking. The Rank-by switch re-orders the
  list and keeps the picks.
- Tests: `test_options_page.py` (the list, picking, dropping, "Show all", the scroll and the hover card).

### 2026-10-25 - v4.223: the Option Finder's ranking laid over the Volatility Surface, in a new window

The user: *"can you give me a button so that the ranking of the result can be overlay to the vol surface? so that I can
use back the same vol surface with the ranking of the ranking result. the vol surface with the result is to be open in
new window"*. In `options.html`:
- **The button** under the Option Finder's info line, "Show this ranking on the volatility surface", opens
  `/options?symbol=&tab=surface&rank=long_call&target=&worst=&mode=&date=&sort=` in a new window.
- **That window** is the ordinary Volatility Surface (tiles, greeks, history colours, hover card, a click for the
  contract's history) set to show every call (Show: Calls, every expiry - weeklies too -, no expiry limit, common
  strikes and the thin-strike tidy-up off, so every ranked call has its cell). It reads the ranking from
  `/options/api/finder` and lays it over the cells (`paintRank`, after every draw): each ranked call's cell carries a
  **#n badge** and a **green tint in five tiers** by rank (classes, so the history colouring never wipes them), the
  **best ringed in amber**, cells outside the ranking dimmed. A **bar** above the grid states the ranking (strategy,
  ticker, target, worst case, time decay, how many ranked, #1) with a **Rank by** switch (reward over risk, ROI,
  breakeven closest to today's price, chance above breakeven - re-ranked on the page) and a **Show the ranking** tick.
  The **hover card** gains an **"Option Finder - rank n of N"** panel: cost, breakeven, worth at target and at worst,
  reward / risk, ROI, chance above breakeven, valued-on. Typing another ticker in that window keeps the surface but not
  the ranking (the bar says to open it again from the finder for that ticker).
- Tests: `test_options_page.py` (the button, the window's settings, the overlay, the bar, the hover panel, the five
  tiers run under node).

### 2026-10-25 - v4.222: ticker logos are downloaded ahead of time, so pages never wait for one

The user: *"when loading the logo it takes too long can we download it in hermes so it load fast?"* In v4.221 a logo
was downloaded the first time a page asked for it, and the page waited (a few seconds per new logo, longer when the
first service had none and the second was tried).
- **A background download** (`services/logos.py`): a worker thread in the web app (started in `main.py`'s
  lifespan; `TST_LOGO_WARM=0` switches it off - the tests do) downloads a queue of tickers, one every 0.4 s. Twenty
  seconds after a start and then every 12 hours it queues every ticker the platform shows that has no fresh logo -
  the members' watchlists, MATP tickers and Curated calls first, then every stock and ETF in the options data.
- **`GET /logo/<SYM>` never waits**: the stored logo at once (the browser keeps it a week); else the letters badge at
  once (kept two minutes) with the ticker queued at the front, so the real logo shows on the next view; a ticker no
  service has keeps its letters for a day.
- **Settings -> Data Ingest -> Ticker Logos** (`routes/finviz.py` `/finviz/logos`, `_logos_health.html`): stored,
  waiting, without a logo, what the worker did last and when it last looked, the next tickers up; **"Download missing
  now"** (moderators, `POST /finviz/logos/warm`) queues the missing ones at once. The tray is unchanged: logos are
  decoration, not a health signal of Hermes.
- Tests: `test_logos.py` (the route answers at once and queues at the front, a known "none" is not queued, the queue,
  a worker step, the status, the Data Ingest tab and its button).

### 2026-10-25 - v4.221: the company logo beside every ticker

The user: *"I will want the logo of the ticker in wherever it is shown be it in the watchlist or in a chart or in the
vol surface"*.
- **Where**: the Watchlist rows and the chart heading (`_wl_macros.html`, `_price_chart.html`); the Volatility
  Surface page's heading on both tabs, its watchlist pane and the Option Finder line (`options.html`); the
  Interpolation page's title (`options_interp.html`); and the other pages that list tickers - Curated (list and chart),
  the Calendar's day detail, Sector & Industry's symbols.
- **How**: `services/logos.py` fetches a ticker's logo ONCE from a free public logo service that needs no key -
  Financial Modeling Prep (`/image-stock/<SYM>.png`), else Parqet - and keeps it in `state/logos/<SYM>.png` on the
  server (refreshed after 30 days; a ticker no service knows is remembered and asked again after 3 days). Massive's
  ticker details also carry logos but would spend the Stocks Basic allowance the screener collector needs.
  `GET /logo/<SYM>` (`routes/logos.py`, signed-in members) serves it - browsers never call the outside services - or,
  with none, an SVG badge of the ticker's first letters. Templates use `{{ ticker_logo(sym, px) }}` (a Jinja global
  in `main.py`), scripts `window.tkLogo(sym, px)` (`base.html`); `.tk-logo` draws it on a small white rounded tile
  so dark logos stay visible on the dark theme.
- Tests: `test_logos.py` (fetched once and kept, a failed refresh keeps the old one, a missing logo remembered then
  asked again, only real PNGs, the letters badge, the route, the template helper); `test_options_page.py`,
  `test_watchlist_grid.py` adjusted for the logo beside the ticker.

### 2026-10-25 - v4.220: the stock price is the official close once the session has closed, and says where it came from

The user: *"AMD closed price is 516.79 but tradehunter is 515.95"*, then *"use the official close once the session has
closed, keep the option-implied price only during market hours, and show where the price came from"*.
- **Why it differed**: on Options Starter a pass prices the stock from the options themselves (put-call parity,
  `spot_src = "parity"`, `opt_massive.estimate_spot`). The end-of-day pass runs right after the 16:00 ET close, but
  Stocks Basic publishes the day's official closes only at **20:00 ET**, so that session's price stayed the estimate
  - 0.84 below AMD's close here - and nothing replaced it afterwards.
- **`scr_store.settle_spots`**: every underlying whose price is not already a close, and whose session's close
  (`close_raw` first, else the adjusted `close`) - or a later one - is on file, takes that close (`spot_src =
  "close"`, `spot_as_of` = 16:00 ET of the session, the day change against the session before). `spot_session` maps
  a reading time to its session (a weekend or pre-open reading belongs to the trading day before). A price read
  during today's session keeps its estimate until today's close is published.
- **The collector** (`scr_collector.py`) settles: right after each symbol's pass (when the close is already out),
  right after a grouped stock day is filed (`job_stock_day`), and every 15 minutes - including the first look after a
  start, which settles the prices stored before this release (AMD shows 516.79 once the collector restarts).
- **Where the price came from** (`options.html`): the surface heading (both tabs) and the Option Finder show it beside
  the price - "official close Oct 23", "estimated from options" (amber; the tooltip says it is replaced by the
  official close at 20:00 ET / 08:00 MYT), "stock quote, 15-min delayed", or "close of <day>" for a past day. The
  surface and interpolated answers and the finder carry `spot_as_of` (`vol_surface`, `vol_cm`, `calc_chain.Chain`,
  `opt_finder`).
- Tests: `test_scr_store.py` (the session of a reading; settling: parity and snapshot prices take the close, a price
  of an open session waits, a close stays, the adjusted close when the unadjusted is missing, the day change),
  `test_options_page.py` (the labels).

### 2026-10-25 - v4.219: the Option Finder - your Excel calculator run over every call, ranked

The user, after the calculator page was removed: *"the inputs are Current Stock Price (fed from TradeHunter), Target
Stock Price, Worst case Stock Price (the stop loss), Time Decay ... the legs data can be fed by TradeHunter ... the
output is Breakeven Stock Price, Reward over Risk, Return on Investment ... we make it easy first by working on the
single leg naked call ... auto calculate the strike and each expiry and generate a report ... rank it"*; then both
time-decay choices confirmed (*"at each call's own expiry - yes confirm"*, *"on a target date ... OK, give a date
picker"*), *"make this sortable by choice"*, *"we use the word option find and user can select based on what strategy
they are looking at"*, *"ok wire it"*.
- **A third tab on the Volatility Surface page, "Option Finder"** (`options.html`, `?tab=find`, remembered in
  `th.vol.tab`): **Strategy** dropdown (Buy a call; Buy a put, bull call spread, bear put spread, iron condor /
  butterfly listed as "coming soon"), **Current price** from the market pass, **Target price**, **Worst case
  (stop)** (remembered per ticker in this browser), **Time decay** - value each contract *at its own expiry* or *on a
  date* (a date picker; blank = 45 days out), **Rank by** - reward over risk, return on investment, breakeven closest
  to today's price, or chance above breakeven (also by clicking those column heads). The ticker and watchlist are the
  surface page's own.
- **The table**: rank, expiry (days), strike, IV, open interest, cost, worth at target, worth at worst, breakeven (and
  % from today's price), reward / risk, ROI, chance above breakeven, valued-on; the top 30, "Show all"; an amber E
  where earnings fall before the valuation date. **Under it the same calls on the surface** (strikes x expiries),
  each cell showing the chosen figure and coloured by its rank, the best ringed. A row or a cell opens that
  contract's history.
- **`services/opt_finder.py`** `find()`: every call within 15 % of the price, 7+ days out, open interest 100+, through
  `option_calc.evaluate` (the engine that IS the workbook; the contract's own IV, the platform's rate, no dividend);
  contracts worth under $0.05 or expiring before the chosen date are left out (counted in the info line). Because
  "at its own expiry" ranks near-dated cheap calls first (they need the target reached within days), every row also
  carries **the model's chance the stock ends above the breakeven** by the valuation date (`prob_above`, N(d2) at the
  contract's IV) - a figure, not a forecast. `GET /options/api/finder?symbol&strategy&target&worst&mode&date`
  (before both prices are typed it answers today's price; problems in words).
- Tests: `test_opt_finder.py` (both modes against the engine, the filters, the order, the inputs refused in words,
  N(d2), the API), `test_options_page.py` (the tab and the route).

### 2026-10-25 - v4.218: the Calculator page is removed

The user: *"the current interface of the calculator is too difficult to understand. remove the interface."* The
page goes; what it stood on stays, for the page that replaces it:
- **Removed**: `templates/calc.html` (the Sheet view and the Setups view), the **Calculator** entry of the Options
  dropdown (`menus.py`: its tuple is kept there as a comment), the **"Calculator ↗"** button in the Watchlist's
  chart pane (`_chart_pane.html`), the page handler in `routes/calc.py` and its templates object (and the entry in
  `main.py`'s template-globals loop).
- **`/calc`** now forwards (303) to the Volatility Surface, so an old link or bookmark lands somewhere useful.
- **Kept**: the JSON API `/calc/api/*` (gated by the `calc` menu key, now in `HIDDEN_KEYS` so existing grants keep
  working), the engine (`option_calc.py`), the chain / store / pairing services, the members' saved setups and the
  Hermes lane `TST-Option-Calc` that recomputes them, and Settings -> Data Ingest -> Option Calculator (its wording
  no longer points at the page).
- Tests: `test_calc_page.py` (the address forwards, no nav link, no template, the API gate), the page tests of
  `test_calc_sheet.py` / `test_calc_sheet_api.py` removed (their API tests stay), `test_options_page.py` (no button).

### 2026-10-25 - v4.217: the Calculator - an IV change on the target date

The user: *"Start with the IV-change scenario on the target date in the calculator."* (and *"you have studies the
excel sheet i gave you before?"* - yes: the engine is the workbook and is tested against it; the workbook holds IV
constant and has no input for this, its own flaw 5, so this is an addition beyond the sheet).
- **The Sheet view** (`calc.html`): a new input under Sets, **"IV change on the target date"** in **vol points**
  (-10 = a leg at 30 % priced at 20 % on the target date), a number box plus quick buttons -20 / -10 / -5 / 0 / +5 /
  +10, bounds -50 to +100; 0 = the sheet's own assumption. Today's prices keep today's IV.
- **The comparison**: with a change, **Option Values** gains an **"IV unchanged"** column; **Decision indicators**
  open with "IV on the target date" and add "IV unchanged: ..." beside breakeven, reward / risk, ROI, total gains and
  total risk; the **chart** draws a dotted line for the target date at IV unchanged (and the hover says its value);
  the legs table has an **"IV on target date"** row; the earnings warning suggests trying -10 when IV is left
  unchanged.
- **The API** (`routes/calc.py`): `/calc/api/preview` takes `iv_shift` (vol points), answers it back, adds
  `figures.base` / `curves.net_target_base` (the IV-unchanged figures and curve) and `iv_target` per leg; a value out
  of bounds is refused in words. `/calc/api/requests` create / update take `iv_shift`; setups carry it.
- **Saved setups** keep it: `option_calc_requests.iv_shift` (Float, migration `c5d8e2a4f7b1`; NULL = unchanged),
  `calc_store.norm_iv_shift` / `add_base`; the **Hermes lane** (`calc_worker.compute_request`) prices a manual setup
  with its IV change and stores the IV-unchanged figures beside; the saved result view shows the change and the
  dotted line. "Open in sheet" restores it. Pair setups never carry one (the pairing search keeps IV unchanged).
- Tests: `test_option_calc.py` (only the target date moves; floored at 0), `test_calc_store.py` (kept, bounds, pair
  never, the column), `test_calc_pair.py` (the lane), `test_calc_sheet_api.py` (the preview, the page and its
  scripts parse).

### 2026-10-24 - v4.216: the hover chart's earnings dates never print over each other

The user, on an AMD hover card where "E 2026-05-05" and "E 2026-08-04" were drawn on top of each other: *"please look
into the date"*. The cause: a date near the chart's right edge was always sent up-LEFT (v4.204), straight into its
neighbour's date going up-right. `options.html` `earnPlace` now places every date, on both the listed and the
Interpolated cards (they share `sparkline`): each label is treated as the sloped rectangle its text covers (25
degrees, 9 px), and two labels clash only if those rectangles overlap (a separating-axis test) - two dates leaning
the same way can stand close, two leaning toward each other cannot. Each date tries, in order: up-right, up-left,
the short form "E Aug 4" either way (the full date in its hover title), turning the date before it to the left to
make room, then a lone "E", then the line alone; every date is still listed in words above the chart. The AMD
window now reads "E 2025-11-04, E 2026-02-03, E 2026-05-05, E 2026-08-04", all up-right. Test: `test_options_page.py`
runs `earnPlace` under node on six layouts, including the AMD one.

### 2026-10-24 - v4.215: the interpolated history no longer times out ("The server did not answer")

The user, on the History tab of an AMD 90-day cell: *"it says The server did not answer"*, then *"does it exceed the
API call?"* - no API is involved (the history is rebuilt from the Parquet days stored on Hermes); the request
outlasted Cloudflare's ~100 s limit. Causes and fixes (`services/vol_cm_series.py`, `routes/options_page.py`,
`options_interp.html`, `options.html`):
- **One read per stock, shared by every horizon.** The year of day files was read once per expiry cap, so a 30-day,
  a 90-day and a 365-day cell of the same stock were three full scans (~1.3 GB each on Hermes's virtual disk). The
  read now goes out to `READ_CAP` (the longest horizon's cap) and is cached per stock and window; it is sorted by
  day so each day is a slice instead of a scan of every row.
- **Each day solves only the legs and their neighbours**: the listed expiries `NEAR_EXP` (6) either side of the
  horizon and, on each, its own `NEAR_K` (3) strikes either side of the level. When that finds no value (mostly
  long horizons, where the strike pair sits further out), the day is solved again on the full band - so every
  value equals the full computation's. Checked on AMD (30 / 90 / 365 d), AAPL 60 d, NVDA 180 d and TSLA 90 d over
  251 sessions each: every day identical to the old code (one AMD 365-day session now has a value the old,
  shorter read had cut off). AMD 90 d: about 1.9 s on the laptop with the read cached.
- **A background job instead of one long request.** `series_async` runs a series in its own thread (one job per
  cell - a second caller joins it; at most `MAX_JOBS` = 2 compute at once, so hovering across many cells no longer
  piles up work); `/options/api/cm/series` waits at most `wait` seconds (20 for the History tab, 8 for the hover
  card) and otherwise answers `{pending: true, elapsed}`. The History tab asks again every 1.5 s, showing the
  seconds so far, and tries a dropped connection three times; the hover card keeps asking while the mouse stays
  on the cell. The log line "interpolated history: ..." gives each read's and each series' time on Hermes.
- Tests: `test_vol_cm_point.py` (the job: pending, joined, done, error; the narrow day and its fallback),
  `test_options_interp_page.py` (the pending answer), `test_options_page.py` (the hover card's polling).

### 2026-10-24 - v4.214: option liquidity - near-the-money open interest SUMMED; the band and monthlies are the member's

The user: *"in the watchlist, Option liquidity should be based on sum of open interest rather than median currently
is under within 10 % of the current stock price, in the first two standard monthly expiries from today. (this has
to be user define in setting)"*. `services/opt_liquidity.py`:
- **Near OI is the sum** of the open interest of every contract (calls and puts) within the band of the price in
  the first N standard monthly expiries - it was the median per contract. The column's number, the hover table
  ("Near OI (sum)") and the sentence follow. A sum measures how much is resting where a trade happens; the median
  only said what a typical contract held, so a name with a few deep strikes and many empty ones read the same as
  a name deep everywhere.
- **The band and the number of monthlies are the member's own** (`band_pct` 1-50, default 10; `monthlies` 1-6,
  default 2), saved with the lines in `User.prefs` (`liq_band_pct`, `liq_monthlies`). The box under the Watchlist
  is now **"Option liquidity settings"**: "Near the money: within ± [10] % of the price, in the first [2] monthly
  expiries", then the three lines. The route `/matp/liq-thresholds` takes the two new fields; a value out of
  bounds is reported and nothing is written. The surface page's watchlist pane reads the same settings.
- **New default lines for the sum**: Liquid ≥ 20,000 / Fair ≥ 5,000 near-the-money open interest (volume and chain
  lines unchanged). Lines a member saved under the median rule would pass every name once summed, so open-interest
  lines saved before this release (no `liq_rule: "sum"` in the prefs) are read as the new defaults until the member
  saves again; their volume and chain lines are kept.
- Tests: `test_opt_liquidity.py` (the sums, the member's band and monthlies, the bounds, the median-era fallback),
  `test_watchlist_grid.py` (the settings box, the save route with the two new fields).

### 2026-10-24 - v4.213: the smile chart zooms too

The user, on the smile: *"this cannot zoom"*. The zoom machinery of v4.211 is now one zoomer per chart kind
(`zoomer`, `zClamp`, `zTo`, `zBy`, `zAt`): the term charts share `TERM` (days), the smile has `SMILE` (strike),
each with its own zoom bar, and the wheel / drag act on whichever chart the mouse is over. The smile **opens on the
strikes within 30 % of the price** ("Near the price" button; the chain's far strikes - 25 to 1290 on a 516 stock -
had squashed the smile into a sliver), **Legs** zooms to the two strikes around the level with two listed strikes
either side, **All** shows the whole chain. Its y-axis follows the points in view, the strike labels and the IV
labels above the dots are placed only where they fit, the level's tag drops under its dot when the legs crowd it,
and the axis caption sits under the axis.

Also in v4.213 - **"The server did not answer"** (the user: *"sometimes when loading the vol surface, it show a
message error server did not answer"*): the page's `getJSON` now **retries** a fetch that could not connect, or met
a 502 / 503 / 504, up to three times (1.5 s, 3.5 s, 6 s apart) with "trying again, 2 of 3..." in the message box -
the usual cause is the web app restarting behind the Cloudflare tunnel for ~15 s after a deploy or an autopull
restart (there were several today). Only after the third failure does the page say the server did not answer, now
with the likely reason. A JavaScript error of the page's own while drawing used to fall into the same catch and
wear the same words; it now reads "The page hit an error drawing the surface (...)" and is logged to the console,
so a real page bug can no longer hide behind the server's silence. Test: `test_options_page.py` runs the helper
under node against a dropped connection, a 503 and a dead server.

### 2026-10-24 - v4.212: the Interpolation page's first tab - the surface as a map replaces the contract table

The user, shown a sample with expiries across and moneyness up: *"i want this to replace the working on the contract
table"*. The first tab is now **"Surface map & working"** (`options_interp.html`, `mapSvg`):
- **The map**: every listed expiry across on a **log scale** (near expiries get room, far ones are not squeezed),
  the listed strikes near the price up (label: strike · strike / price %), each tile coloured light peach to coral
  by that contract's own IV and written with it where the tile is wide enough (hover gives it always); a tile with
  no IV is grey. **The horizon** is a vertical dashed line at its day, **the level** a horizontal one at its strike
  (between the two listed strikes when the level sits between them); **the four legs** are ringed in amber and
  boxed; **the cell** is the green dot at the cross with its interpolated IV in a tag. A click on a tile opens that
  contract's history, as before. The working tables (step 1, step 2, the greeks) stay below the map.
- Data: `vol_cm_point.point` adds `map` - every listed expiry, the strikes within ±20 % of the price (`MAP_BAND`),
  at most 26 nearest the level (`MAP_ROWS`, `capped` says when the band held more), the cells, the leg flags.
  `table` is still returned (the API is unchanged) but the page no longer draws it; the overlay code and the
  step pills are gone.
- Tests: `test_vol_cm_point.py` (the map's rows, legs and shape), `test_options_interp_page.py` (the tab, the map).

### 2026-10-24 - v4.211: the Interpolation page's term-structure charts - smaller, zoomable, no overlapping labels

The user: *"the graph in term structure have to make it smaller and can be animated to zoom in and out so the data
does not overlapped"*. On the "Term structure & smile" tab (`options_interp.html`):
- The term and smile charts are drawn at 640 x 200 and **no longer stretch across the card** (`.ip-term`,
  `.ip-smile`: max 40 rem), so the labels keep their size.
- **Zoom** (the term charts, which share one x-range so both move together): a bar above them with **+ / -**
  (about the centre), **Legs** (the two legs around the horizon, with room either side) and **All**; the **mouse
  wheel** over a chart zooms about the cursor; a **drag** pans. Button zooms animate over 300 ms (ease-out,
  `requestAnimationFrame`); wheel and drag follow the mouse at once. The range is clamped to the data and never
  under three days. Both axes rescale to the points in view; lines are clipped to the plot; the bottom caption
  says the days in view.
- **Labels that would collide are skipped** (`pickLabels`): the day labels along the bottom keep the legs and
  the horizon first, then whatever fits 26 px apart; each point's IV is written above its dot only when there
  is 48 px of room (the legs always); the smile's strike labels work the same way (30 px, legs first) instead of
  every n-th strike. The result's tag moves under its dot when the legs crowd the horizon (zoomed out), and the
  right axis caption sits under the axis instead of on its top label.
- Tests: `test_options_interp_page.py` (the zoom bar, the handlers, the shared range, the label picker).

### 2026-10-24 - v4.210: the Interpolated tab's hover card - Greeks, Volatility (with the chart), Model price, all interpolated

The user: *"when hover in the interpolated surface, i need the graph to be shown also with the interpolated
surface. the info box should be like the one in the volatility surface with greeks, volatility and the model
price but all based on the interpolated data"*. The Interpolated tab's card now has the listed tab's three panels:
- **Greeks**: the cell's interpolated greeks (the legs' greeks weighted like the IV: by time, then by strike).
- **Volatility**: the interpolated IV, its working in two lines (the time step with its weights, the strike step
  with its weights - the full working with every leg's figure stays on the Interpolation page), where it sits on
  this surface (the bar), then **the cell's own history**: the past-N-days range of the interpolated IV, where
  today sits in it (the coloured bar, the percentile, the days below), the earnings dates in the window, and
  **the chart** - the same sparkline as the listed tab, over the rank window, with the amber E lines.
- **Model price**: Black-Scholes with the interpolated inputs - S, the cell's strike (its moneyness), T = the
  fixed horizon / 365, r, the interpolated IV - every value shown, the result against the surface's figure.
- The history is **`/options/api/cm/series`** fetched on the first hover of a cell after a 180 ms pause (the
  card says "History loading..." and redraws when it lands) and kept per cell for the grid's life; a new grid
  drops them. A past-day surface asks for the history up to its own day (**`end=YYYY-MM-DD`**, new).
- **`vol_cm_series` is fast enough for a hover now**: the root's rows over the window are read ONCE from the
  Parquet day files into numpy arrays (`_root_rows`, kept for four windows) - every contract of the root traded
  on a day of the window with an expiry up to `dte_cap(h)` past its end, expired-inside-the-window contracts
  included (an early day's near leg is one) - and each day solves only the ~20 contracts near the level and the
  horizon. AAPL, 365 days, 251 sessions: ~2.7 s cold, ~2 s with the rows cached (was one Parquet read per day).
  History rows carry a Black-Scholes **`price`** at the row's IV (a past day has no greeks pass) and the payload
  carries `series` ([days since 1970, IV] oldest first), `earnings`, `next_earnings`, `earnings_coverage`.
- The card is 24 rem wide (the listed one stays 20 rem) so its rows stay on one line; captions shortened. Measured:
  the interpolated card 946 px against the listed card's 900 px.
- **Fixed on both tabs: the hover card's Black-Scholes working used a wrong normal CDF.** `normCdf` fed |z|
  straight into Abramowitz & Stegun 7.1.26 (an erf approximation) with exp(-z²/2): N(0.34) came out 0.66
  instead of 0.63, so the recomputed price never matched the stored one (the card blamed "its spot or IV
  differed slightly"). Now z / √2 and exp(-x²); the working's price equals the stored figure to the cent.
- The interpolated surface answer carries `rate` (the rate behind its greeks and model price).
- Tests: `test_options_page.py` (the card's panels, the series fetch, the width, the CDF), `test_vol_cm_point.py`
  (the series' `series` / `price` / earnings keys, `end`, a direct `day_point`), `test_options_interp_page.py`
  (`end` on the API).

### 2026-10-24 - v4.209: the Interpolation page - one interpolated cell opened up, three tabs

The user: *"when clicked in, we need to see how the interpolated works and represented by graphical ... a table
based on original contract and then show the interpolate based on a linear line of moneyness and the time
horizon ... if i want to show this historical table but based on interpolated data? ... make it in a new page
with 3 tabs each of the mock up will show in the page"*. A click on a cell of the Interpolated tab now opens
**`/options/interpolation?symbol&day&h&m|k&side&window`** in a new window (`options_interp.html`):
- **Working on the contract table**: the listed contracts around the cell (the two leg expiries ± 1, the two leg
  strikes ± 1, each figure that contract's own IV, legs highlighted, the rest dimmed but clickable to their
  history), with the horizon line placed between the two expiry columns at the fraction time puts it and the
  level line between the two strike rows at the fraction strike puts it; step 1's cuts (purple) and step 2's
  result (green) drawn on; a Both / Time / Strike toggle; then the working tables with the formulas and the
  numbers in them, and the greeks and model price by the same weights.
- **Term structure & smile**: per leg strike, every listed expiry as a dot in total-variance space (IV dashed on
  the right axis), the two legs joined straight, the horizon's cut; and the smile at the horizon, every listed
  strike after step 1, the two bracketing strikes joined, the level's cut, the stock price marked.
- **Interpolated history**: the same cell day by day over the rank window - each row rebuilt from THAT day's
  listed contracts (the Parquet history, closes solved to IVs) and stock close at the fixed horizon and fixed
  moneyness (the strike moves with the price): IV, model price, the legs and both weights, the contract count,
  a red note where a day has no figure; the range and where the newest sits; a chart; CSV. This is the
  constant-maturity history of the phase-2 note, computed on demand for one cell and cached ten minutes.
Services: `vol_cm_point.py` (`point` / `point_for`; `vol_cm._by_moneyness` gained a `levels` parameter) and
`vol_cm_series.py` (`series`, `day_point`; strikes within 12 % of the level, expiries 7 days to 2 x horizon + 60).
APIs `GET /options/api/cm/point` and `/options/api/cm/series`. The Interpolated tab's hover card says what a
click opens and names the nearer listed contract. Tests: `tests/test_vol_cm_point.py`,
`tests/test_options_interp_page.py`, `tests/test_options_page.py`.

### 2026-10-24 - v4.208: Volatility surface - shorter tiles (one greeks line), the greeks pair and the rank window as dropdowns

The user: *"reduce the height of the tiles so that the screen can show more tiles ... only 2 greeks at any time,
Delta and Theta by default, then Gamma and Vega ... switch with a dropdown menu above the table. Rank window use
drop down so that the screen not too glutted and when custom is selected then the text box and the apply only
shown when selected"*.
- **Tiles**: one greeks line of two greeks side by side, the IV, the bottom line - 3.1 rem tall instead of 3.75,
  so about a fifth more rows fit on a screen.
- **Greeks dropdown** above the grid (`#volGreeks`): Delta & Theta (default) or Gamma & Vega; remembered in
  `th.vol.tile` as before (an older saved set of four falls back to the pair it names). The four checkboxes left
  the Tile block, which keeps the bottom-line choice.
- **Rank window dropdown** (`#volWinSel`): 30 / 60 / 90 / 180 / 270 / 365 days or custom…; a preset applies at
  once; choosing custom reveals the number box and the Apply button (hidden otherwise), applied on Apply, Enter
  or clicking away. The radios are gone.
Tests in `tests/test_options_page.py`.

### 2026-10-24 - v4.207: Volatility surface hover card - three panels: Greeks, Volatility, Model price

The user: *"the info box, use panel to separate the following: Greeks, Volatility, Model Price"*. The card is now
the contract's heading and three bordered, titled panels (`popPanel`, `.vol-panel` / `.vol-panel-t`): **Greeks**
(delta, gamma, theta, vega, last, OI, volume), **Volatility** (today's IV, the window's range, where today sits
with its bar, the percentile, the earnings row, the chart - thin rules between those), **Model price** (the
Black-Scholes working of v4.205, the figure in its header; the "Model price" row left the Greeks grid), then the
click hint. Test in `tests/test_options_page.py`.

### 2026-10-24 - v4.206: hover cards - a rule between the blocks

The user: *"in the info box I want it to be separated by way of separator so that each information is neatly
separated"*. A thin rule (`.vol-sep`) now sits between the hover card's blocks: the heading and figures, the
history range / rank / percentile, the earnings row, the chart, the model-price working (its own bordered
section since v4.205) and the click hint; the Interpolated card gets the rule before its click line.

### 2026-10-24 - v4.205: Volatility surface hover card - the model price's working

The user: *"for the model price I need you to show workings in info box. what value you provide in the formula
to derive the model price. Put in a separate calculation on the model price"*. The hover card (latest pass) now
carries a **Model price working (Black-Scholes)** section after the figures: S (the pass's stock price), K, T
(days / 365, half-day floor), r (the rate the surface answer now carries, `rate` = `RISK_FREE` 4 %), σ (the
cell's IV), the right, σ√T, e^-rT, d1 and d2 with their formulas, N(d1) / N(d2) (or N(-d1) / N(-d2) for a put),
the price formula with the numbers in it and its result, recomputed on the page (`modelWorkHtml`, `normCdf` =
Abramowitz & Stegun 7.1.26), and whether it matches the figure the pass stored. Two caveats in the card: no
dividend, and the IV is Massive's own for the contract, so the model price is what a mid would be at that
volatility, not a quote. Tests in `tests/test_options_page.py` and `tests/test_vol_surface.py`.

### 2026-10-24 - v4.204: hover chart - the earnings dates at 25 degrees

The user (three dates clipped at the top of the card): *"the date cannot be seen fully, make it 25% slope"*. At
60 degrees a label rose 48 px, past the 46 px band. The labels now rise at 25 degrees (about 50 px across and
23 px up), mirrored up-left when the line sits within 56 px of the right edge, so every date is whole.

### 2026-10-24 - v4.203: hover chart - rendered at its new height (the plot was squeezed)

The user: *"i need the chart to be previously big, you have make it small"*. v4.202 made the SVG's viewBox 120
units tall but the card's CSS still rendered it 5 rem high, so the whole drawing - plot included - shrank. The
rendered height is now 8 rem (300 x 120 at the card's 20 rem width), so the plot is as tall as before and the
earnings band sits above it.

### 2026-10-24 - v4.202: hover chart - taller, the sloped earnings date above the plot

The user: *"the earning date put in on top of the chart, the height of the info box can be higher"*. The chart
grew from 84 to 120 px tall; the top 46 px is a band above the plot where each earnings line's label "E
2026-08-05" rises at 60 degrees from the top of the line (up-right, or up-left ending at the line when it sits
near the right edge). The flat "E" of v4.201 is folded into that label.

### 2026-10-24 - v4.201: hover chart - the earnings date sloped along its line

The user: *"if the earning date are too long in the chart, i need it to be slope degree"*. The flat "E 2026-08-05"
at the top of the chart could run off the chart or over the range labels. Now the "E" stays flat at the top and
the date runs up the earnings line at 60 degrees from its foot (`.vol-earn-dt`, the line's amber, 8 px): a
12-character date is about 50 px long, so 25 px across and 43 px up, inside the plot whatever the window; near
the right edge it slopes to the left of the line instead.

### 2026-10-24 - v4.200: Volatility surface - the per-tile liquidity gauge and the hover card's Liquidity block removed

The user: *"remove the liquidity edge bar and also the hover tooltip liquidity information"*. Gone from the
Volatility Surface tab: the right-edge gauge and its pointer (v4.181-4.183), the fade of the thinnest quarter,
the "Show liquidity" tick (`th.vol.liq`), the legend line and the hover card's Liquidity block (rank / total,
open interest, volume, turnover, last vs model). The server still ranks each contract within its chain
(`vol_surface.liquidity_ranks`, `liq` / `rk` in each cell's `extra`) - unused by the page now, kept for the
Calculator and a future need. The Watchlist's **Opt liq** verdict and the surface pane's label and table
(v4.186-4.191) are untouched. Test in `tests/test_options_page.py`.

### 2026-10-24 - v4.199: Volatility surface hover chart - the window's dates, the earnings dates, the E line for every tile

The user: *"in the graph, the date put it from start date and end date of the rank window and also include the
earning date ... use the same colour as the earning line. Also ... if the rank window has an earning, why some
tile do not show the earning line?"* Cause of the missing line: the chart's x axis and the earnings filter ran
from the CONTRACT's first session to its last, so a contract listed after an earnings day (within the window)
never showed it. Now the axis spans the whole rank window - its last session back `window_days` calendar days
(`span` in `popoverHtml`, from the history answer's `window` and `window_days`) - so the line of a later-listed
contract starts part-way across and every earnings day inside the window is marked. The two dates under the
chart are the window's start and end; each E carries its date in the line's amber (`E 2026-08-05`), and the
"Earnings in the window:" row lists the dates in the same amber. Test in `tests/test_options_page.py`.

### 2026-10-24 - v4.198: Volatility surface - no browser tooltip over the hover card

The user: *"when hover to the vol surface, I do not want the small tooltip that cover the larger info box"*.
Each cell carried a `title` attribute ("AMD 430 put 2027-02-19 - click: contract history in a new window"), so
the browser's own tooltip popped up over the hover card. Both grids' cells lost the attribute; the surface's
hover card ends with "Click: contract history in a new window" (the interpolated card already named the
contract a click opens). Test in `tests/test_options_page.py`.

### 2026-10-24 - v4.197: Volatility surface - a custom rank window

The user: *"i need a radio button 'custom' for user to key in the rank window"*. The rank-window row above the
grid gained a **custom** radio with a number box (10 to 1500 calendar days). Typing in the box ticks custom;
Enter or clicking away applies it (the history is re-read over that span, every cell's colour, bar and hover
card with it); a number out of range turns the box red and keeps the last good window; the choice is
remembered like the presets (`th.vol.window`). `vol_history.norm_window` now accepts any whole number from
`WINDOW_MIN` to `WINDOW_MAX` (the presets stay as `WINDOWS`); the 80 % coverage rule still applies to any
window shorter than 365 days. Tests in `tests/test_vol_history.py` and `tests/test_options_page.py`.

### 2026-10-24 - v4.196: Watchlist grid - Last, MATP, MBP, then the gap; the plot column gone

The user: *"In the Watchlist MATP $ and % difference is to be put after MBP column. the price should change to
last, the plot MBP and MATP column in the watchlist to remove"*. `_wl_macros.html` ticker_grid: the columns
are now Sym, **Last** (was "Price"), MATP, MBP, **Δ$**, **Δ%** (moved after the MBP), Opt liq, and the
TradingView plot column (the ▣ per row) is gone - the chart pane keeps its own "Plot on TV" button. Test in
`tests/test_watchlist_grid.py`.

### 2026-10-24 - v4.195: Watchlist - a new screen's tickers appear at once, before any MATP run

The user, after v4.194 with the Robotics run still "queued - waiting for the agent": *"the ticker is not shown
in the watchlist when i click robotics"*. A screen's membership should not wait for a MATP run. Now
`matp_queue.seed_filter_members` lists a screen's tickers price only - one `MATPLevel` row per ticker that has
no row yet (`matp` None, `n_targets` None = "not computed yet", hover on the dash says so) - and it runs (a)
when a filter is added in Data Ingest (`routes/finviz.py::add_filter`) and (b) on the first look at a screen
no run has touched (`routes/matp.py::_seed_filter`, from `_watchlist_context`; a screen whose rows were all
dropped by a run is left alone). The MATP run then fills the medians in and its closing push (v4.194) lists
what it skipped with `n_targets = 0`. Tests in `tests/test_filter_seed.py`.

### 2026-10-24 - v4.194: Watchlist - a screened ticker with no analyst targets is still listed (ETF screens)

The user added Finviz's ETF screener (`/screener/etf?v=181&t=BOTZ,ROBO,...`) as a watchlist and read "No
tickers here yet" after a completed run. The scrape was fine (13 of the 14 tickers; DMAT is not in Finviz's
ETF list). The cause is the MATP itself: the agent keeps only tickers with analyst price targets issued after
the latest earnings, and an ETF has neither, so it posted nothing and the run closed empty. Now, on the closing
push, `POST /api/matp` lists every ticker a covered screen holds that the agent did not post, with no MATP
(`_list_unposted` in `routes/api.py`: price only, `n_targets = 0`, the screen's tickers from the same
server-side resolve the queue hands the agent; a ticker already listed under another screen stays there; one
this screen dropped earlier comes back price-only). The answer carries `listed_without_matp`. The grid's MATP
dash says why on hover ("no analyst price targets after the latest earnings (an ETF has none)"). Such rows
sit in the qualified list (no MBP to be above), so the Vol surface pane and the Opt liq verdict can use them.
Tests in `tests/test_matp_ingest_listing.py`.

### 2026-10-21 - v4.193: the Settings gear - User Management, Integration, Data Ingest

The user: *"the setting menu i want to move it to the toggle dark light and i want to use the logo to represent
setting. the sub menu will be User Management ... next will be Integration where discord and telegram will be
set here. Next will be the data ingest. also all under the setting logo wheel"*.
- **Nav** (`base.html`): the Settings dropdown and the Admin link are gone from the menu bar; a **gear icon**
  beside the dark / light toggle (admin-only, `#settingsGear`) opens **User Management** (`/admin`, the console
  renamed), **Integration** (`/admin/integrations`, new) and **Data Ingest** (`/finviz`).
- **Integration page** (`routes/admin.py`, `admin_integrations.html`): the Discord webhook URL, bot token,
  channel id and server id, and the Telegram bot token and default chat id, each with where it comes from
  ("saved in the app" / "from the server's environment" / "not set anywhere"); secrets typed into password
  fields, shown masked (last four characters), a blank keeps the saved value, a "clear" box removes it; a
  "Send test post" (Discord) and "Send test message" (Telegram) beside each card. The Integrations card left
  the User Management page.
- **The store** (`services/app_settings.py`, table `app_settings`, migration `b9d2e4f6a8c1`): a saved value
  WINS over the environment variable it stands in for and is used at once (10-second read cache, no restart);
  a blank or missing row falls back to `app\.env` / the vault, so nothing already configured on Hermes changes
  until someone types a value. `services/discord.py` and `services/telegram.py` read through it (`_cfg`,
  `creds`); the intraday bot keeps reading the vault's `telegram.env` directly.
Tests: `tests/test_admin_integrations.py`; `tests/conftest.py` HEAD -> `b9d2e4f6a8c1`.

### 2026-10-21 - v4.192: both surfaces - the ticker's MATP and MBP as lines between the strike rows

The user: *"in the vol surface and the interpolated vol surface i want you to add an MATP and MBP in the tile so
that user will know the strike of the MBP and MATP"*. `GET /options/api/surface` and `/options/api/surface/cm`
now carry `levels = {matp, mbp}` from the Watchlist's MATP board (`_levels_for`: an active row wins over a
dropped one; `{}` off the board). On both grids a line is drawn between the strike rows at each level, like the
price line - orange for the MATP, green for the MBP (the Watchlist's colours), the value and what it is in the
line - in value order with the price line; the listed strike nearest each level carries a small MATP / MBP tag
in its strike cell. Both legends say so. Tests in `tests/test_options_page.py`.

### 2026-10-21 - v4.191: Volatility surface - the pane's liquidity table actually shows

The user: *"the watchlist in the vol surface does not show liquidity tooltip table"*. v4.190 put the popover
element inside the Interpolated tab's panel, which is `hidden` while the Volatility Surface tab is shown - so
on that tab the table could never appear. The element now sits outside both tab panels (`#volLqPop` in
`options.html`). Test in `tests/test_options_page.py` pins its position.

### 2026-10-21 - v4.190: Volatility surface - the watchlist pane's liquidity hover is the same table

The user: *"the liquidity hover tooltip also need to be the same with the vol surface page"*. The pane's
"number + verdict" label had the old sentence as its title; it now opens the same table as the Watchlist page's
Opt liq hover (`lqTipHtml` in `options.html`, in a `.vol-pop` so it follows the theme): one row per figure,
the ticker's value against the Fair and Liquid lines, the value coloured by the line it clears, the two caption
lines. `GET /options/api/liquidity` carries the rows (`figs`, `near_words`). Hovering a row of the pane shows
it; leaving the pane or scrolling it hides it. Test in `tests/test_options_page.py`.

### 2026-10-21 - v4.189: the price chart follows the light / dark toggle in place

The user: *"when the interface is toggled to dark, the chart background is still white, i need it to change to
dark also and the words"*. The lightweight-charts price chart (`_price_chart.html`) read the theme once when it
was built, so a toggle left it on the old colours until the pane was swapped. The toggle in `base.html` now
fires a `th:theme` event; the chart re-applies its layout (background and text colours) in place, the ATR tag
and the drawing overlay (toolbar buttons, labels, boxes) repaint with it, and each listener lets go once its
chart's element has left the page (HTMX swaps). The Pattern Trainer's chart (`pattern_detail.html`), which was
always white, now starts in the current theme and follows the toggle too. Test in `tests/test_options_page.py`.

### 2026-10-21 - v4.188: Watchlist - the Opt liq hover table follows the light / dark toggle

The user (light theme): *"the black wording cannot see. I need it to be with background and follow the setting
of the toggle dark/light"*. The popover (`#wlLiqPop` in `_watchlist.html`) had a hard-coded dark surface while
the site's light theme turned its Tailwind slate text dark. It is now painted with the theme variables the
surface's hover card uses (`--tv-panel`, `--tv-border-2`, `--tv-text`, `--tv-text-hi`, `--tv-muted`), and the
table's figure names and lines carry theme classes (`.wl-liq-name`, `.wl-liq-line`) instead of slate colours,
so it reads in both themes. The green / amber / red values are unchanged.

### 2026-10-21 - v4.187: Watchlist - the Opt liq column shows the number and the verdict; the hover is a table

The user: *"i want to show the liquidity in watchlist in numbers and then the fair, thin, liquid next to it; in the
tooltip I do not want a full string of words, i need a table and classification can show the criteria"*.
- **The column** reads "12.4k Liquid" / "410 Fair" / "57 Thin": the near-the-money median open interest (the
  figure that decides a fill) then the verdict, coloured as before. The surface's watchlist pane shows the
  same "number + verdict".
- **The hover** is a table (`.wl-liq-tip` in `_wl_macros.html`, shown as one fixed popover `#wlLiqPop` by a
  delegated handler in `_watchlist.html` - the `title` attribute cannot hold a table): one row per figure -
  Near OI (median), Near volume today (or "prev. session" before the open), Chain OI - with the ticker's
  value, the Fair line and the Liquid line; the value is green at the Liquid line, amber between the lines,
  red below Fair, so the figure that held the verdict back is the odd colour out. Two short caption lines:
  what "near the money" was for this ticker (price, the two monthlies, contract count) and the data caveats.
- `opt_liquidity.verdict` adds `num`, `figs` (the table rows) and `near_words`; the sentence `text` stays for
  the pane's title.

### 2026-10-21 - v4.186: Watchlist - an option-liquidity verdict per ticker ("is it liquid enough?")

The user: *"if i want liquidity in the watchlist ... I do not want to compare against each other on the
watchlist. I want to know the ticker is liquid enough."* So an ABSOLUTE verdict, not a rank:
- **`app/services/opt_liquidity.py`**: from the screener's last pass, judged where a trade would happen -
  the median open interest and today's volume of the contracts within 10 % of the price in the first two
  standard monthlies (weeklies never count), plus the chain's open interest (calls + puts). Three levels,
  **Liquid / Fair / Thin**; a name must clear ALL THREE figures for a level, and the verdict names the figure
  that held it back. Before the open (nothing traded yet) the previous session's volume stands in and the
  text says so. Default lines: Liquid >= 1,000 / 5,000 / 100 k, Fair >= 250 / 1,000 / 20 k (near OI / near
  volume / chain OI) - rules of thumb, so **each member can change them** (`User.prefs` `liq_*`,
  `read_thresholds` / `write_thresholds`; a Fair line may not sit above its Liquid line). No bid/ask in this
  data, so the spread stays unknown; open interest is yesterday's.
- **Watchlist page** (`_wl_macros.html` ticker_grid, `routes/matp.py`): a new **"Opt liq"** column after MBP -
  the label in green / amber / grey, the figures and the lines in its hover, "-" for a ticker the screener
  does not list; **"Option liquidity lines"** under the list (`_watchlist.html`) edits the six numbers
  (`POST /matp/liq-thresholds` re-renders the panel; a bad line is reported, nothing written). Soft-fail:
  without the screener DB every verdict reads "-".
- **Volatility Surface watchlist pane** (`options.html`, `GET /options/api/liquidity?symbols=`): the same
  label after each ticker, hover for the figures.
Tests: `tests/test_opt_liquidity.py`, `tests/test_watchlist_grid.py`, `tests/test_options_page.py`.

### 2026-10-21 - v4.185: Volatility surface - the hover card's liquidity bar in the gauge's blue

The user: *"the liquidity progress bar in the tooltip i need the colour in blue like the one of the edge bar"*.
The hover card's liquidity position bar (`.vol-pos-lq` / `.vol-pos-grey` in `options.html`) now uses the edge
gauge's dark blue for the fill and its pale blue for the track, with the same lighter blues in dark mode.

### 2026-10-21 - v4.184: Volatility surface - the liquidity rank as "rank / total" in the hover card

The user: *"in the tooltip i need xx/xx of the liquidity ranking - this rank/total rank"*. `liquidity_ranks`
now also sets `liq_rank` per contract (1 = the deepest of the chain; a tie shares the better rank = 1 + the
contracts strictly deeper) and `latest_rows` / `surface()` carry `liq_n` (the chain's ranked contracts); the
rank travels in each cell's `extra` as `rk`. The hover card's chip reads "deep · rank 312 / 4,860 · top 6 %"
with a line under it saying how many contracts are deeper. The percentile and the gauge are unchanged.

### 2026-10-21 - v4.183: Volatility surface - the liquidity gauge is the same width in every column

The user, on a live screenshot: *"why some edge bar looks bolder and some thinner?"* - with nearly every cell full,
some columns drew a 4 px gauge and others 2 px. Cause: the gauge was its own absolutely positioned box, and the
columns sit at fractional pixel positions, so each column's box pixel-snapped differently. Now the gauge is the
CELL'S OWN BACKGROUND-IMAGE (`td.vol-cell[data-lq]`: two flat gradients, the fill from the bottom to `--lq` and the
track behind it, both anchored at the cell's right edge), which snaps with the cell - the same 3 px everywhere.
The IV tint became a `background-color` beneath it (`rankColor` / `GREY`, the shorthand would have wiped the
image), and the history repaint keeps `--lq`. The pointer stays an arrow inside the tile. Test in
`tests/test_options_page.py`.

### 2026-10-21 - v4.182: Volatility surface - the liquidity gauge (3 px, dark blue, a pointer)

The user, on the live v4.181 tiles: *"it looks like nothing. i need like a fuel gauge"*, then after three rounds of
mock-ups: *"a side edge with a pointer ... the pointer should be pointing the edge not inside ... use 3px with dark
blue colour edge bar"*. The 1.5 px slate line is now a gauge: a 3 px dark-blue track on the tile's right edge
(`.vol-lq`), filled from the bottom up to the contract's depth, and a small arrow INSIDE the tile pointing out at
the level reached (`.vol-lq > b`, top = 100 - depth %). Lighter blues in dark mode. The tick's tooltip and the
legend say "gauge" and "arrow = the level". Score, fade, tick and hover block unchanged from v4.181.

### 2026-10-21 - v4.181: Volatility surface - a liquidity indicator on the tiles

The user: *"i want a liquidity indicator on the tiles"*, settled after a discussion with mock-ups: *"on/off
button ... right edge bar that cover the top and bottom of the tile and fading (for low liquidity)"*, a soft
tone (*"the whole screen looks very contrast with the solid black"*), 1.5 px, and *"only ... in the vol surface
not the interpolated"*.
- **The score** (`vol_surface.liquidity_ranks`, run by `latest_rows`): depth = log(1 + open interest) +
  0.5 x log(1 + today's volume), ranked 0..1 among EVERY contract of the stock's last-pass chain (ties share
  the mid rank) - ticker-relative, no dollar cut-off, so the scale means the same on NVDA and a thin name. It
  travels in each cell's `extra` as `liq`. Latest pass only: the day files behind a past day carry no open
  interest. No bid/ask is in the data, so the spread itself stays unknown.
- **The tiles** (`options.html`): a 1.5 px bar on the right edge of each tile, top to bottom, filled from the
  bottom with the depth in a soft slate (`.vol-lq`); the thinnest quarter of the chain drawn at 38 % opacity
  (`.vol-thin`, full on hover). A **"Show liquidity" tick** under the other ticks (on by default, remembered
  in `th.vol.liq`) hides both without a new request. The legend names them.
- **The hover card**: a Liquidity block - the rank in words ("deep · top 6 % of AMD's contracts", deep ≥ 75 %,
  fair, thin < 25 %) over a grey position bar, open interest (yesterday's close), today's volume (15 min
  delayed), turnover (volume / open interest), the last trade against the model price (the only hint at the
  spread), and how the score is built.
- Nothing on the Interpolated tab: its cells are derived, not traded (discussed; the user chose to leave it).
Tests in `tests/test_vol_surface.py` and `tests/test_options_page.py`.

### 2026-10-21 - v4.180: Volatility surface - a coloured position bar in the hover card

The user: *"in the tooltip of the vol surface where it sit today, i need a colour progress bar to show where
it sit today"*. The hover card's "Where today sits in that N-day range" row now carries a bar under it
(`posBar` in `options.html`, CSS `.vol-pos`): a track from the window's low (green) to its high (red), filled
to today's position in that position's own hue - the same hue as the cell's tint and bottom bar - with a dot
at the end and the low / high IV figures at the two ends. The Interpolated tab's hover card gets the same bar
for its "within this surface" level. Test in `tests/test_options_page.py`.

### 2026-10-21 - v4.179: Volatility surface - a past day keeps its strikes under the "Hide new and thinly listed" tick

The user (AMD on 2026-10-13, 14 monthlies): *"when i change the date, the strike become lesser ... only 2
strike listed"* - "22 strikes hidden by the tick". Cause: the tick's second rule kept a strike row only when
EVERY shown expiry had a value there. That is right on the latest pass (every listed contract has an IV, so a
gap is a strike that expiry does not list) but wrong on a past day, whose grid holds only the contracts that
TRADED that day (the Massive day files) - there a gap is an honest "no trade", and the far monthlies always
have some, so nearly every row went. Checked against the local Parquet copy: the server's Common-strikes rule
left 24 strikes x 9 monthlies that day; the page then cut them to 2. Now `tidy` (`options.html`) takes a
`minShare`: the latest pass keeps "every column"; a past day keeps a row while at least HALF of the shown
expiries have a value, the same bar as Common strikes - so the 24 strikes stay. The tick's tooltip and the
heading's tooltip say that on a past day an empty cell means no trade. Test in `tests/test_options_page.py`.

### 2026-10-21 - v4.178: Volatility surface - the ticker as the heading of both grids

The user (on the long "AMD - Advanced Micro Devices · derived from 12 listed expiries … · price 537.30" line):
*"this line is too long. we do not need this, just put the ticker name in bigger font size, apply to both
surface"*. Both grids now head with the ticker in a larger font, the company name and the stock price small
beside it (`infoHead` in `options.html`, CSS `.vol-head`). Everything the line used to say - the source and
session, the counts, the interpolation method, the "hidden by the tick" note - plus the volatility method is
the heading's tooltip (hover the ticker). Test in `tests/test_options_page.py`.

### 2026-10-21 - v4.177: Volatility surface - the grid's box is trimmed to the grid

The user (on the Interpolated tab, the table centred inside a box as wide as the panel): *"if the edge of the
table is showing blank, trim it"*. The bordered box around either surface grid (`.vol-wrap` in `options.html`)
now shrinks to its table - `width: fit-content` capped at the panel, centred, and on a large screen its height
is the table's rather than the rest of the page - so no blank margin shows inside the border. A grid wider or
taller than the panel still scrolls inside the box with sticky headers, as before. Test in
`tests/test_options_page.py`.

### 2026-10-21 - v4.176: Interpolated surface level bar; the countdown on the tab row; "did you mean" for a mistyped ticker

- **The slim level bar** (user: *"in the interpolated Vol Surface i need the bottom progress bar indicator
  also"*): each cell of the interpolated grid now carries the same slim bar as the Volatility Surface tab
  (`cmBar` in `options.html`, reusing `rankBar`), filled to the cell's level within this surface - the very
  number the tint uses (5th to 95th percentile of the shown values), so the bar and the colour always agree.
  The legend says so. Once the constant-maturity history exists (phase 2) the bar will switch to the cell's
  own past-window rank like the other tab.
- **The next-pass countdown on the tab header** (user: *"this should be show on the tab header"*): the
  "next market pass in …" tick (`#volTick`) moved from the left panel to the right end of the
  Volatility Surface / Interpolated tab row, above whichever surface is shown. Same element, same script.
- **A mistyped ticker names the closest listed ones** (the user typed MFST and read *"No surface: MFST is not
  in the screener's list of optionable stocks"*): `vol_surface.unknown_symbol_text` adds *"- did you mean
  MSFT?"* - tickers made of the same letters first (a transposition), then difflib's closest matches from the
  screener's own list (the whole US optionable market Massive covers); the Calculator's chain loader
  (`calc_chain.load_chain`) uses the same text. The surface still draws only what the screener collector has
  stored; a real ticker it has not reached yet still says so.
Tests in `tests/test_options_page.py` and `tests/test_vol_surface.py`.

### 2026-10-20 - v4.175: Interpolated Volatility Surface - columns out to two years, rows at fixed moneyness

The user: *"include a 30-day column and extend more columns after 1-year by quarterly intervals to up to 2-years
... the strike price of 340 today is not comparable to the same strike price of 340 last week in terms of
moneyness. For the columns, we interpolated for a fixed time to maturity. For the rows, we need to interpolate
for a fixed level of moneyness."*
- **Columns**: 30, 60, 90, 180, 270, 365, 456, 547, 638 and 730 days (15, 18, 21 and 24 months), all on by
  default in the Horizons row; a far horizon a name has no LEAPS for stays blank.
- **Rows at fixed moneyness** (`vol_cm.py`, `MONEYNESS` = 80 % to 120 % of the price in steps, with 97.5 and
  102.5 near the money): after the time step, each horizon's IV is interpolated **linearly in strike** between
  the two listed strikes around `price x moneyness`; nothing is extrapolated beyond the listed strikes. Rows
  read `97.5% · 327.11` (the moneyness and today's implied strike); the 100 % row is the at-the-money line.
  Greeks follow the same two steps; the model price is at the derived IV and strike. A "Rows: moneyness /
  strikes" toggle in the Horizons row brings the by-strike grid back (`rows=` on the endpoint). The hover card
  shows both steps of the working; a click opens the nearer listed expiry and strike.
- **Every listed expiry is a leg** on the interpolated tab, whatever the Expiries dropdown says (user: *"why
  there is no 30d?"* - with "monthly" the first leg was 32 days out, so 30d could not be bracketed and the
  hide tick removed the empty column). The Expiries and days-cap settings apply to the other tab only.
- **Rank window on the Volatility Surface tab** (user: contracts of different ages were ranked over different
  histories, *"not comparing apples to apples ... if the user gets to define how long the historical window
  is"*; calendar days agreed): a radio row above the grid - 30 / 60 / 90 / 180 / 270 / 365 days, default 365,
  remembered in the browser. Every cell is ranked within the sessions dated inside that window ending on the
  selected day (`vol_history.grid_history(window_days=)`, `GET /options/api/surface/history?window=`). A
  contract that covers less than 80 % of the window is left grey and its hover card says "listed N days
  ago, shorter than the W-day window". The hover card and legend name the window and the session count.
  **At the default 365 the coverage rule is NOT applied** (it would grey every contract younger than about
  ten months, most of a typical surface), so the default behaves exactly as before; the rule bites on the
  shorter windows. Greeks of a leg of the other right (out-of-the-money mixes puts below the price and
  calls above) are restated by put-call parity before the strike step, so an ATM delta reads about 0.5.
- Tests: `tests/test_vol_cm.py`, `tests/test_vol_history.py`, `tests/test_options_page.py`.

### 2026-10-20 - v4.174: Interpolated Volatility Surface - the Horizons row sits above its grid, not in the left panel

The user: *"This should be in the interpolating vol surface not in the panel"*. `options.html`: the six horizon
checkboxes now sit inside the Interpolated tab, in a row above its grid, and leave the left panel. Same ids,
same memory in the browser, same redraw on change.

### 2026-10-20 - v4.173: Interpolated Volatility Surface - the Horizons row moved to the top of the controls

The user: *"i did not see the horizon in the interpolated vol surface"*. The six horizon checkboxes sat at the
bottom of the controls pane, below the fold when the left panel scrolls. `options.html`: the row now sits at
the top of the controls, above Ticker, whenever the Interpolated tab is open (still hidden on the other tab).

### 2026-10-20 - v4.172: Interpolated Volatility Surface - coloured by IV level within the surface

The user: *"the interpolated surface also need a coloring scheme"*. `options.html`: until the constant-maturity
history exists (phase 2), each cell of the interpolated tab is tinted by where its IV sits within the surface on
screen - the 5th to 95th percentile of the shown values (`scale`) runs green (low) to red (high), the same hues
as the other tab. The legend says "IV vs this surface"; the hover card gives the cell's position in percent
and says the against-its-own-past colour comes with the constant-maturity history. No rank bar on this tab.

### 2026-10-20 - v4.171: Interpolated Volatility Surface - a second tab with fixed horizons (30/60/90/180/270/365 days)

The user: *"put the current Vol Surface into a tab called Volatility Surface. Copy it into a new tab called
Interpolated Volatility Surface. Both reuse the left hand panel. The original shows contracts with a fixed
expiry date; what we need is a fixed time horizon ... derive the fixed horizons and generate a new vol surface
with the fixed-maturity data."* Discussed 2026-10-20 and built as **phase 1**; phase 2 (a constant-maturity
history per ticker and day at the money / 25-delta, for a rank tint and z-scores) is not built yet.

- **Two tabs in the right panel**: Volatility Surface (unchanged) and Interpolated Volatility Surface. The
  left panel (watchlist, controls, Tile) drives both; a "Horizons" row of checkboxes (30 60 90 180 270 365,
  all on) shows while the interpolated tab is active. The choice of tab and horizons is remembered.
- **The derivation** (`app/services/vol_cm.py`, `interpolate` / `surface_cm`): per strike and horizon, the
  two listed expiries that bracket the horizon (legs at least 7 days out) are interpolated **linearly in
  total variance** (σ²T), calendar days / 365; a horizon that lands on a listed expiry is that contract's own
  IV and is marked exact; nothing is extrapolated - a horizon outside the listed expiries, or a strike
  missing on a leg, is blank. Greeks are interpolated in time between the same legs; the bottom figure is
  the model price at the derived IV. No tint on this tab until phase 2.
- **Endpoint** `GET /options/api/surface/cm?symbol=&day=&side=&band=&exp=&common=&horizons=`. Columns read
  `30d`, `60d`...; the hover card shows the working (both legs, their IVs, the weight); a click opens the
  contract history of the nearer leg. The Date picker drives both tabs (latest pass or a past day).
- **"Hide new and thinly listed contracts"** (user, seeing grey columns and gaps on SNDK: *"i need tick in the
  left hand side panel to hide the gaps or new contract ... by default it is clicked"*): a tick under Common
  strikes, on by default, remembered in the browser. It drops an expiry column when fewer than half of its
  contracts have 10 days of history (the ones the colouring leaves grey - newly listed expiries), then drops a
  strike row that any remaining expiry does not list (the gaps of 20-dollar-step expiries). The info line says
  how many were hidden; untick to see everything. On the interpolated tab it drops rows with a blank horizon.
- Tests: `tests/test_vol_cm.py`, `tests/test_options_page.py`.

### 2026-10-20 - v4.170: Volatility surface - the "new market data is loading into the screener" panel is gone

The user, seeing the banner: *"what is this for?"*. It was the screener's notice while the web app reloads
its in-memory market table after a Massive pass (about ten seconds). The Volatility surface reads the pass
from the database and never waits for that table, so `options_page._empty_view` now returns no panel for the
reloading state. The real collector states (never reported, stopped, stale, a pass that read nothing)
still show.

### 2026-10-20 - v4.169: Volatility surface - two Greeks per row on the tile

The user: *"make the greek to show 2 greeks side by side so you will only have 2 lines"*. `options.html`: the
tile's top band is a two-column grid - `D .42  G .01` over `T -.05  V .12` - so the four Greeks take two
rows and the cell stays compact. With fewer Greeks ticked the rows shrink accordingly.

### 2026-10-20 - v4.168: Volatility surface - the tile's Greeks labelled D, G, T, V

The user: *"show only D,G,T,V as the greek"*. `options.html`: the tile's top rows read `D .42`, `G .01`,
`T -.05`, `V .12` - the English initials - and the Tile block's summary line uses the same letters. The
checkboxes and the hover card keep the full words.

### 2026-10-20 - v4.167: Volatility surface - the Greeks on the tiles are written in English

The user: *"the greeks i need to use the english rather the sign, i dont understand them"*. `options.html`: the
tile's top band says `Delta .42`, `Gamma .01`, `Theta -.05`, `Vega .12`, one per row, instead of the Greek
letters; **all four are on by default** (*"i need all 4 greeks to show"*), each can be unticked; the Tile
block's summary line uses the same words. The cell grows with the rows.

### 2026-10-20 - v4.166: Volatility surface - configurable tiles: Greeks on top, the IV in the middle, the last price below

The user: *"i want to have a configurable tiles in the vol surface. where the tile, i need to utilise the top to
show the greeks. the bottom will show the last price"*.
- **Data** (`vol_surface.py`): `latest_rows` now carries each contract's delta, gamma, theta, vega, last
  trade, model price, day change, open interest and volume from the last pass; `build()` returns a parallel
  `extra` grid (the same contract the cell's IV came from; `mixed` on the call / put average) and `surface()`
  says `has_greeks` (true on the latest pass, false on a past day - the Parquet history holds only IV).
- **The tile** (`options.html`): three bands - the chosen Greeks on top (Delta, Gamma, Theta, Vega as
  checkboxes; Delta + Theta by default), the IV % centred as before, and below it the Last price (default),
  the Model price, Open interest, Volume, or nothing. A "Tile" block in the controls pane holds the
  choice, remembered in the browser; a change repaints at once. On a past day the top line is blank and
  the block says Greeks and prices are on the latest pass only. The hover card lists the same figures.
- Tests: `tests/test_vol_surface.py` (fields, `extra`, `has_greeks`), `tests/test_options_page.py` (payload
  and the Tile block).

### 2026-10-20 - v4.165: Volatility surface - a watchlist pane above the controls in the left panel, with an adjustable split

The user: *"the left side panel i need to add a watchlist and the drop down boxes at the left bottom panel. up
panel is watchlist and the up and down panel adjustable"*. `options.html` + `options_page.py`:
- **Top pane: the member's watchlists** - a list picker (My Watchlist, each active Finviz screener by its
  name, Selective, All; the member's default list first, the choice remembered in the browser) over a
  scrollable ticker list (symbol + MATP). Clicking a ticker draws its surface; the drawn ticker is
  highlighted. New `GET /options/api/watchlists` serves the lists (`{default, lists:[{key, label, n,
  symbols:[{symbol, matp}]}]}`) from the same tables the Watchlist page reads.
- **Bottom pane: the controls** (Ticker, Date, Show, Strikes, Expiries, Common strikes, Show), the data dot
  and the legend, as before.
- **An adjustable split**: a horizontal drag handle between the panes (mouse and touch); the top pane's
  height is remembered in the browser. On a phone the watchlist pane sits above the controls at a fixed
  height, no handle.
- Tests in `tests/test_options_page.py` (the endpoint and the pane markup).

### 2026-10-20 - v4.164: Volatility surface - opens on strikes within 20 % and the monthly expiries

The user: *"by default the Volatility surface load Strike +%, on monthly"*. `options.html`: the Strikes
control defaults to &plusmn;20 % and the Expiries control to monthly (the third-Friday expiries); every strike
and every expiry are one click away as before. Show (out of the money), the days cap (all) and Common
strikes (on) are unchanged.

### 2026-10-20 - v4.163: Volatility surface - the panel and the table sit together in the middle of the screen

The user: *"the panel and the table make it shown center screen"*. `options.html`: the two-panel row is
centred on wide screens and the right panel takes only the table's width (it still scrolls inside when the
table is wider than the space), so the control panel and the table appear as one centred block.

### 2026-10-20 - v4.162: Volatility surface - the controls in a left panel, the table in the right panel

The user: *"the top dropdown boxes make it in the left panel and the table on the right panel"*. `options.html`:
a two-panel layout - the heading, Ticker, Date, Show, Strikes, Expiries, Common strikes, the Show button, the
data dot and the legend stacked in a narrow left panel; the surface (info line, messages, the grid) filling
the right panel. On a phone the panels stack, controls first. Nothing else changes (cells, click, history).

### 2026-10-20 - v4.161: Volatility surface - the table is centred on the screen

The user: *"the vol surface make the whole table center to the screen"*. `options.html`: `.vol-grid` gets
auto side margins, so a table narrower than the page sits in the middle; a wider one still scrolls inside
its box from the left, with the sticky strike column and header unchanged.

### 2026-10-20 - v4.160: Volatility surface - the Show / Strikes / Expiries / Common-strikes controls are back

The user, after v4.159 removed them: *"i still want them"*. `options.html`: the four controls and the Show
button return beside Ticker and Date, with v4.159's fixed values as their defaults (out of the money, every
strike, every expiry, common strikes on); any change redraws at once. The Show choice also decides which
contract a cell click opens (calls / puts; out of the money and the average follow the put-below /
call-above rule). Everything else from v4.159 stands: the page is the surface alone, full screen, squarish
centred cells, a cell click opens the contract history in a new window.

### 2026-10-20 - v4.159: Options page - the Volatility surface only; a cell click opens that contract's history in a new window

The user: *"in the option page remove the Set filter, result and Contract History. We only have the Volatility
Surface. the Option menu, sub menu will be the Volatility Surface. We click into any cell in the Volatility
Surface then open new window for Contract History of the selected"*.

- **Nav** (`menus.py`): the Options dropdown now reads **Volatility Surface** (`/options`) and **Calculator**
  (`/calc`).
- **`/options`** (`options.html`, `options_page.py`): the page shows the Volatility surface alone - no Set
  filters / Results tabs, no Go-to picker, no Contract history tab, and the screener no longer runs a query
  on open. `?symbol=X` still pre-fills and draws (the Watchlist's "Vol surface" button).
- **A cell click opens `/options/history?symbol=&expiry=&right=&strike=&day=`** in a new window: the same
  template in history mode, which loads that contract's daily bars and IV at once (the existing Contract
  history table, CSV included), with a "← Volatility surface" link back. The right comes from the surface's
  side setting (call / put; for mid / otm: put below the spot, call above).
- Nothing behind the page changed: the screener engine and its `/options/api/*` endpoints, saved screeners,
  the Hermes screener collector and the contract-history Parquet lane all stay (the surface reads from them).
  `OPTIONS_SCREENER_DESIGN.md` describes the engine; its page sections are history as of this version.
- Tests: `tests/test_options_page.py` page assertions updated to the surface-only page + the history route.

### 2026-10-20 - v4.158: Watchlist - the price-to-MATP gap in $ and %, Trend and Sig columns removed

The user: *"in the watchlist, I want to show Stock Price - MATP in $ and % difference. remove the Trend & Sig"*.
`_wl_macros.html` `ticker_grid`: the Trend and Sig columns are gone; in their place two columns, **&Delta;$**
(stock price minus MATP) and **&Delta;%** (the same as a percent of the MATP), signed, green when the price
sits below the MATP (room up to the target) and red when above it; "-" when either figure is missing. Price,
MATP and MBP stay. The trend still drives the qualified / disqualified split behind the scenes (a downtrend
still moves a row to the lower group); it is just no longer a column. The `trend_badge` / `signal_badge`
macros remain in the file for the rail.

### 2026-10-19 - v4.157: Calculator - the Sheet view (legs picked from the volatility surface, the Excel layout, instant recompute); pairing no longer comes back empty because of earnings

The user: *"with the calculator presently provided, i come out no result most of the time. I would want a
interface to follow the excel sheet and then on the leg user can select the leg from the volatility surface.
So every leg selected will be calculate with the result as per the excel sheet format."*

- **Why "no result most of the time"** (`calc_pair.horizons_for`): the avoid-earnings rule dropped every
  horizon whose target date lay past the next earnings date; the horizons start three weeks out, so any
  name with earnings inside the next month or two (AAPL's 2 Nov, for one) lost all its horizons and the
  search returned nothing. It now prefers horizons that end before earnings and drops the crossing ones only
  while a clean horizon remains; when every horizon crosses, all are kept and FLAGGED (`earnings_in_window`
  and `earnings_date` on each row, `earnings_note` in the summary). Days the member typed are never dropped.
- **The Sheet view** on `/calc` (`?view=sheet`, the default for a fresh open; "Setups" keeps the existing
  view): the Excel sheet's layout - Inputs (current price from the pass, expected, worst, days, sets), four
  leg columns, Option Values (current / target / worst / post-decayed with $ and % change), Decision
  Indicators (breakevens, reward over risk, ROI, sets, total gains / risk / outlay, probability of profit,
  deltas, decay) and the payoff chart. **Each leg is picked by clicking a cell of the volatility surface**
  (strikes down, expiries across, IV % tinted, a Call / Put toggle; click = buy 1, again = sell 1, again =
  remove; up to four legs). Every change recomputes at once; "Save this setup" hands it to the Hermes lane.
  `?symbol=NVDA` preloads a ticker.
- New endpoints in `routes/calc.py`: `GET /calc/api/surface?symbol=` (call and put IV, OI, ATM per expiry,
  strikes within +/- 35 % of spot, from the last pass) and `POST /calc/api/preview` (the engine's figures and
  curves for the legs on screen; nothing saved). Tests: `tests/test_calc_sheet_api.py` (4),
  `tests/test_calc_sheet.py`, `test_calc_pair.py` (earnings cases).

### 2026-10-19 - v4.156: filter runs - TradeHunter hands the agent the screener's tickers; the agent no longer browses Finviz

The user, after v4.155: *"i have deleted the previous filter and reinserted but it still show no tickers"*.
The watchlist shows `MATPLevel` rows the Nous agent pushes back after a run. For a filter request the
agent's skill expanded the Finviz URL ITSELF (a browse of the page) - and since Finviz's redesign that
browse reads no tickers, so every filter run finished with nothing to compute and the watchlist stayed
"No tickers here yet". `GET /api/refresh-queue` (`routes/api.py`) now resolves each filter request's
tickers server-side with the fixed shared reader (`matp_queue.filter_symbols`; a cached empty answer is
read again) and returns them as `symbols` / `n_symbols` / `symbols_error`; the `markets/matp` skill
(`nous_hermes/`, v1.10.0) uses that list as Stage 1 and never opens Finviz. Both sides must be deployed:
the web app on Hermes AND `install.sh` on the Nous agent (see `nous_hermes/README.md`). Test:
`tests/test_refresh_queue.py`.

### 2026-10-19 - v4.155: Watchlist - saved Finviz screeners load their tickers again (Finviz changed its page)

The user: *"i add finviz filter in the setting page … but when i try to load the filter it does not show up
the tickers in the watchlist"*. Not the filter: Finviz redesigned its screener page and the shared scraper
(`resources/finviz_screener.py`, see that folder's changelog) found no tickers on ANY screener URL. It now
reads the JSON block the new page embeds, with the old markup as the fallback. Nothing in `dashboard_tst`
changed except this entry, the version and a new test file - the Watchlist's run-filter path
(`matp_queue.filter_symbols` -> `resources_bridge.screen_universe`), the Sector page's industry grouping
(`industry.sector_industries`) and the ETF performance walk (`etf_holdings`) all go through that module.
Verified live with the user's URL (17 tickers). Tests: `tests/test_finviz_screener.py` (5, no network).
Note: a filter run while the scraper was broken may have cached an empty answer for up to an hour; the
next run after the pull reads afresh.

### 2026-10-19 - v4.154: Watchlist - a "Vol surface" button opens the volatility surface for the selected ticker in a new window

The user: *"In the watchlist page, i need a button where i will open the option volatility surface in new
window where user will not have to type a ticker"*.

- **`/options?symbol=NVDA#surface`** (`options.html`): when the URL carries a `symbol`, the page opens the
  Volatility surface tab, fills the symbol in and draws the surface at once (after the day list loads) -
  nothing to type. Any other open of `/options` is unchanged.
- **Watchlist** (`_chart_pane.html`): a "Vol surface &#8599;" link beside the Chart | Options tabs of the
  selected ticker's pane opens that URL in a new window (`target=_blank`, `rel=noopener`). Because the pane
  is the part HTMX swaps when a row is clicked, the link always carries the ticker on screen. The
  per-ticker detail page (`matp_detail.html`) has the same link in its header.
- Tested in `test_options_page.py`: the symbol hand-off script is on the page, and the chart pane carries
  the link for its ticker.

### 2026-10-19 - v4.153: Calculator - the mode switch no longer looks like the run button

The user keyed in a setup, pressed the blue "Find the legs for me" and waited: that button only
chooses the mode (it was already chosen) and was styled in the same solid blue as "Save and
calculate", the button that actually runs. `calc.html`: the selected mode now reads as a chosen tab
(a tick, bold text, an accent underline, no fill); "Save and calculate" is the only solid-blue
button in the form and is a size larger. No behaviour change.

### 2026-10-17 - v4.152: nav - Options and Calculator under one "Options" dropdown

The user: *"Move Calculator under an Options dropdown with Options and Calculator as its two entries."*
`app/menus.py`: both entries now carry the group `"Options"`, so `nav_for` renders one dropdown at the
Options position with Options and Calculator inside it (the same mechanism the Calendar group used).
Keys and URLs unchanged (`options` -> `/options`, `calc` -> `/calc`); member menu grants are untouched.

### 2026-10-17 - v4.151: Option calculator - the Calculator page, the Hermes lane that recomputes saved setups after every Massive pass, and setup pairing from two prices

The user (from the phone, after checking the flow diagram): *"I want the user to pick the expected price and
the worst case price only"*, then *"ok build it"*. Steps 2 and 3 of `OPTION_CALCULATOR_DESIGN.md` (§10 = what
was built and where; §5 decisions 6-12 = the two-price input, horizons searched, directional first).

- **Calculator page `/calc`** (nav "Calculator", key `calc`; `app/routes/calc.py`, `app/templates/calc.html`):
  a member saves a setup with **two numbers, the expected price and the worst-case price** (days optional -
  their default otherwise), either *find the legs for me* (pair) or *I pick the legs* (manual, legs chosen
  from the live chain: expiry and strike lists, call/put, +/- qty). Saving computes at once ("compute now",
  the same code the lane runs) so nothing waits for a pass. A manual setup shows the sheet's layout: the legs,
  the indicator cards (entry cost, value at spot / expected / worst on the target date, gain, loss, reward over
  risk, ROI, breakevens, model probability of profit, deltas, decay, dollar totals) and the payoff chart; a
  pair setup shows what was searched (direction, horizons, window, counts, what was dropped and why) and one
  card per strategy family, best first, with its alternatives and "Open in calculator". A Defaults drawer
  holds the member's horizon, horizons to search and criteria (defined risk only, max loss per set, min
  reward over risk, min open interest, avoid earnings, debit / credit, alternatives). JSON under
  `/calc/api/*` (chain, requests, compute, prefs, status). Every figure says which pass and spot it came
  from.
- **Setup pairing `app/services/calc_pair.py`**: direction from the expected price against spot picks the
  families (bull: long call, bull call / bull put spread, call calendar / diagonal, short put when undefined
  risk is allowed; bear: the mirror). Horizons: the first N monthly expiries at least three weeks out, each
  evaluated five days before expiry, or the member's days. Window per horizon: expiries on / after the target
  date (two), strikes between the two prices widened by one expected-move unit, open interest floor, at most
  24 strikes per expiry and right. Every leg set of every family inside the window is scored at once with
  numpy (each contract's target-date value curve once; a leg set is a weighted sum), filtered by the
  criteria, ranked by reward over risk; the best few per family go through the engine for the full figures,
  the curves and a lognormal probability of profit; `score = min(R/R, 10) x P(profit)`. Three horizons on a
  synthetic chain run in well under a second.
- **The Hermes lane `TST-Option-Calc`** (`app/services/calc_worker.py`, `deploy/option_calc_worker.py`,
  `deploy/setup_option_calc_task.ps1`): a separate always-on process (both databases; the screener collector
  is untouched). One look a minute at the collector's newest finished pass; every active setup not yet
  computed on it (or changed since) is computed and its rows written with the pass stamp; a setup the chain
  cannot serve keeps the reason on the page. Retention: every pass for the two newest sessions, the last pass
  of each older session. State file `state\option_calc_worker.json`; one lane at a time (lock file); a
  failed start writes an error state. Tray line "Option calculator: …" and **Settings -> Data Ingest ->
  Option Calculator** show it. Runbook: `DEPLOY.md` section I.
- **Store + tables** (`app/services/calc_store.py`, `calc_chain.py`): `option_calc_requests` and
  `option_calc_results` (migration `a7c3e91d5b24`, portable types, cascade with the member); the member's
  defaults in `User.prefs` (`calc_*`) like the trade prefs; the chain view over screener.db's last pass.
- **Tested** (`py -m pytest tests -q -p no:warnings`): new `test_calc_store.py` (9), `test_calc_pair.py`
  (11, pairing + the lane), `test_calc_cli.py` (5), `test_calc_page.py`, `test_calc_health.py`, tray tests
  in `test_scr_collector.py`; `conftest.HEAD` is the new migration.
- **Hermes:** pull, restart the web app (it migrates tst.db), then
  `powershell -ExecutionPolicy Bypass -File deploy\setup_option_calc_task.ps1 -StartNow` once to install the
  lane, and restart `IntradayBot-Tray` for the new tray line.

### 2026-10-17 - v4.150: Option calculator engine - the user's Excel strategy calculator as one function, proven against the sheet

The user shared *Option Pricing - Clean Sample 20261017.xlsm* (a four-leg Black-Scholes strategy
calculator with VBA; study notes and parked flaws in `strategies-reference/OPTION_PRICING_CALCULATOR.md`)
and asked for it to become the basis of an automatic strategy pairer fed by Massive: *"with the massive
data we have now, i do not want to manually pairing the legs"*. Design and the agreed three steps:
**`OPTION_CALCULATOR_DESIGN.md`** (+ the flow diagram `design/option_calculator_flow.svg/.png`).

- **Step 1 built: `app/services/option_calc.py`.** `evaluate(legs, scenario)` - up to four legs
  (call/put, strike, days to expiry, IV, +/- qty) and a scenario (spot, target price, worst price,
  days to the target date) in; the sheet's decision indicators out: entry cost, value at spot /
  target / worst on the TARGET DATE (the position is repriced, not expired), gain, loss, reward over
  risk, ROI, total decay, net deltas, every breakeven, max profit / loss on the grid, the dollar
  totals for N sets, and the payoff curves per leg and net. Black-Scholes-Merton with dividend yield,
  days/365, each leg its own IV (`iv_override` reproduces the sheet's one flat IV; `iv_shift` is
  reserved). Vectorised over an array of prices (`bs_price`, `bs_delta`, `leg_curve`, `net_value`),
  exact normal CDF (`math.erf`, not the screener's 1e-7 fit). Deliberate differences from the sheet:
  the dividend exponent is right, breakevens are every crossing found by bisection, the price grid is
  dense and spot-relative, an expired leg is intrinsic.
- **Tested: `tests/test_option_calc.py` (14)** - the sheet's cached cell values (long 100 C / short
  150 C, 120 DTE, 20 % IV, 4.8 %, decay 85 d, target 175, worst 50, 13 sets) reproduce to 1e-9:
  per-leg prices and deltas (rows 15-19), C10/C11/C12/C14, D11/D12, C25, E11, Q25, W82, C29-C31;
  the breakeven agrees with the sheet's interpolated 104.016 within 2 cents and is an exact root.
- Nothing user-facing yet; steps 2 (manual calculator on Hermes) and 3 (setup pairing) follow.

### 2026-10-17 - v4.149: Volatility surface - every expiry by default, the ATM line reads the right way, a live countdown to the next market pass; "Options Screener" gone from the page

The user: *"a default to show every expiry"*; *"this line ATM 214.10 price 214.10 · above: calls out of
the money, puts in · below: calls in the money, puts out, is this inversed"*; *"if latest market pass,
the data keep changing and data is being pull from massive, then i need the timer that will animate
like a ticker that show when the new data will be fetched"*; *"remove the word option scanner"*.

- **Every expiry by default.** The Expiries picker opens on "every expiry"; "monthly" is one click
  away (v4.142 had made monthly the default).
- **The ATM line was inverted.** Strikes run upward down the grid, so the rows ABOVE the line are
  the strikes BELOW the price: calls in the money, puts out. The line and its tooltip now say so
  (v4.143 wrote it the other way round; the cells themselves were always right).
- **Latest vs a past day, in plain words.** "Latest" is the screener collector's last market pass:
  Massive's chain snapshot (15 min delayed), stored on Hermes once per pass - every
  `TST_SCREENER_CYCLE_MIN` minutes during the US session (default 30) and once after the close. It
  changes with every pass. A past date is read from the stored day files (Parquet) and never changes.
- **A live countdown.** On "Latest" a small ticker beside the info line counts down to the next
  market pass second by second, with the ET time and a thin bar that fills over the cycle; while a
  pass runs it reads "reading the market now · 43% · 2:10 left"; when the collector is down,
  "collector not running · data of 10:00 ET". **When a new pass is stored the surface refreshes
  itself** (same grid, scroll kept, the history recoloured). On a past date the tag reads
  "stored day · fixed". The collector publishes `next_pass`, `next_pass_in_s` and `cycle_min` in its
  `progress` (status row + state file, `PROGRESS_KEYS`); the page's status poll already carries
  `progress`, `last_pass` and `heartbeat_age_s`, which the ticker reads. The Hermes tray shows the
  same next-pass time in the collector's detail line, so it needs no change.
- **"Options Screener" is gone**: the generic screen in the Go to list is "All contracts" (the
  browser tab stays "TradeHunter" - `base.html` fixes it; the page's inert title block just says
  "Options" now).
- The ticker's "down" cases follow the status view's own dot: slate = not started, rose = a problem,
  state stopped, or a heartbeat older than 3 min ("collector not reporting"); amber warnings keep
  the countdown running. A pass that runs while the status reads "error" (an alert on another lane)
  still shows as "reading the market now", a paused one as "market pass paused". A pass that is
  due but cannot start yet (the list of optionable stocks still loading, the end-of-day read done
  on the partial list) publishes no time and the ticker says "next pass: waiting for the
  collector". The seconds are counted between instants (UTC), so a weekend with a daylight-saving
  change counts right. A background refresh that fails keeps the grid on screen (the tooltip says
  so) and is tried again at the next status poll; a grid built before any pass had finished takes
  the first stored pass as new.
- Guard from the v4.146 outage check: `tests/test_options_page_loading.py` renders the page and its
  status API with the real engine while the start-up load holds the frame lock (no 500).
- Deploy: `scr_collector.py` changed - after the pull on Hermes re-run
  `deploy\setup_screener_task.ps1 -StartNow` (DEPLOY.md H), then the web app restart.

### 2026-10-15 - v4.148: Options page - fixed screen, the table scrolls, and no title

User: *"make the header scrollable and remove the word option screener"*, then *"make it fixed
screen and on scroll on the table"*.

- **Fixed screen.** On a large screen the page never scrolls: `main` is a flex column with
  `overflow-hidden`, `#optPage` and the active tab panel are flex columns that fill it, and the
  table box (`.scr-wrap`) takes the remaining height (`flex: 1 1 0`) and scrolls on its own, both
  ways, with its column headers held at the top of the box. The header, tabs and controls stay
  put. The old `max-height: calc(100vh - 15rem)` guess is gone - the box now takes exactly what
  is left, which is more than before now that the header is one line. Set filters, which can be
  long, scrolls inside its panel. Stacked small screens keep a scrolling page with the box
  capped at 75vh.
- The `<h1>` ("Options Screener" / the strategy name) is gone; the Go to selector already
  names the screen and now carries the screen's one-liner as its tooltip. The header row is
  the status dot / data toggle on the left and Go to on the right.

Verified by rendering `/options` through the app (dev DB): no `<h1>`, the selector carries the
tooltip, the flex-column classes are on `main`, `#optPage` and every tab panel, and `.scr-wrap`
is `flex: 1 1 0`.

### 2026-10-15 - v4.147: Options page decluttered

User: *"these are taking too much space of the screen, I do not need the explanations and i do
not want the screen to glutted. I need it to be with easier to understand and simple interface"*

- **Header:** the screen's one-liner is now the title's tooltip; the two-line data line (source,
  session, counts, collector state) sits behind the status dot - the dot stays beside the title
  (dashboard-visibility rule), a click on "data" shows the detail, and a collector problem still
  gets its own alert box.
- **Volatility surface:** the explanatory paragraph and the long legend are gone; what they said
  is the legend line's tooltip ("IV vs own past year: low ▬ high"). The controls read Ticker /
  Date (Latest) / Show (Out of the money, Calls, Puts, Call / put average) / Strikes (±10%…all) /
  Expiries (1 year · monthly) / Common strikes / Show. The info line is one line (the method is
  its tooltip; "N hidden" instead of the untick sentence).
- **Results:** the footer paragraph is one short line (est. = price estimated from IV · check
  the live price in TWS), the rest in its tooltip.
- **Contract history:** Ticker / Traded on labels, the footer paragraph removed.

Verified by rendering `/options` through the app with the login dependency overridden (dev DB):
the removed paragraphs are absent, the status dot and alert box remain, and the toggle, legend
and info elements the script addresses are all present.


The user: *"the mouse over detail not showing"*.

- v4.145's patch replaced the colour helpers of the page script in one span, and that span also
  held `sideOf()` (which option a cell shows: call, put, or by the side of the price). The hover
  card and click-to-open both call it, so from v4.145 hovering a cell threw a `ReferenceError`
  and no card appeared (only the "call + put average" side, which does not call it, still
  worked). The helper is back.
- Guard: `tests/test_options_page.py` now checks that every helper the surface and history
  scripts call is defined exactly once in the page, so a patch that drops one fails the suite
  instead of the browser.
- Three small looks of the v4.145 bar, found by the review of that patch: the marker dot is no
  longer clipped by its own 3 px track (it stands over the track as designed, whole at 0 % and
  100 %); the strike labels line up with the figures again (the cells align to the top now that a
  figure cell is taller than its label); and the hover card's "where today sits" percentage takes
  a darker shade of the cell's hue on the light theme and a lighter one on the dark theme, so it
  reads on both.

### 2026-10-14 - v4.145: Volatility surface - the continuous green-to-red tint is back, with a slim rank bar under each figure

The user: *"on the colour scheme of the Volatility surface i still prefer the old one. perhaps we
put a bar progress bar below the figure to show which one is lowest and which one is highest. Do
it in a sleek design"*.

- The five bands of v4.142 are gone; a cell's tint is v4.141's continuous hue again (green at the
  contract's lowest IV of its past year, through yellow, to red at its highest).
- **A slim bar under each figure** (3 px, rounded, a faint track with a fill in the cell's hue and a
  small marker at the end) shows how far up its own range today's IV sits - the same thing as
  the colour, readable at a glance cell by cell. No bar without history; grey tint under 10 days.
- The legend is one gradient bar again ("at its lowest IV ... at its highest"); the hover card's
  "Where today sits in that range" keeps the percentage in the same hue.

### 2026-10-14 - v4.144: the Options page no longer waits for the market to load after a restart; its build is timed

The user: *"it takes quite a while to load the option page. why is this?"* Nothing in the page's
own request is heavy (one screen's spec, the collector's status, the saved screeners); the two
real costs are the first request after a restart - it waited for the whole market to load from
the screener DB (~10 s for 1.1M contracts) because the start-up load held the frame lock - and
the screening run the page fires on opening (its time already shows on the Results line).

- **No waiting at start:** a request that arrives while the start-up load runs gets an empty
  placeholder frame (not cached) with the warning "The option market is loading on this server -
  results appear in a few seconds"; the page shows its loading panel and polls every 15 s until
  the market is in, then screens. (`frame.current`: a non-blocking try of the load lock.)
- **The page's build is timed:** the log says `options page options-screener for <email>: spec 40
  ms (market loaded), status 12 ms, total 60 ms`; admins see "(page built in 60 ms, it waited for
  the market to load)" next to the Results line. With that, the next slow load names its cause.
- **Tested: 730 pass.**

### 2026-10-14 - v4.143: Volatility surface - earnings marked on the hover chart, the card in plain words; the collector keeps every earnings date it sees

The user, on the hover card: *"here in this chart we want the earnings and the clearer description
on the chart"*, and *"what in its range means / what days below now means"*.

- **The ATM row is gone** - the user: *"the ATM column data is not based on the massive data?
  there is no such contract. Should just put a line to separate the ITM and OTM contracts"*. A
  thin line at the price now separates them (below it calls are in the money and puts out; above
  it the reverse), as in v4.139; every cell on the grid is one real contract.
- **The card, in plain words.** "Today 29.3 %"; "Past year, 91 trading days since 2025-10-10:
  27.1 % - 47.7 %"; "Where today sits in that range: 11 % (lowest fifth)" with the note "0 % = at
  its lowest IV of the year, 100 % = at its highest"; "Days with a lower IV than today: 18 % (16 of
  91)"; "Earnings: 4 in this window (E), next 2026-10-29 - before this expiry" (or "after this
  expiry" / "next date not known").
- **The chart** is taller and labelled: the window's first and last dates along the bottom, "high
  47.7" / "low 27.1" at the range band, "today 29.3" at the end of the dashed line, and an amber
  dashed **E** mark on every earnings day inside the window; a caption says what the line, the
  dashed line and the band are.
- **Where the earnings dates come from** - a new screener table **`scr_earnings`** (+
  `scr_earnings_day`, migration `d4e6f8a0b2c4`, applied by the web app at start): the collector's
  daily read of Nasdaq's calendar (the next 70 days, as before) now KEEPS every (symbol, date) it
  sees (`scr_store.file_earnings_day`), and a one-off backfill on the same lane reads the past
  260 weekdays' calendars, 10 a job and one job a tick (~7 minutes), until the past year is on file
  (`job_earnings_history`; progress `earnings_history_left`, the detail "Loading past earnings
  dates: N days to go", the tray "earnings history N days to go"). `vol_history.earnings_in`
  gives the surface the dates inside its window and the next one (`scr_earnings`, else the
  underlying's next date).
- **Review (an Opus panel, 15 confirmed findings, all fixed):** the backfill could not tell a
  failed Nasdaq request from a day with nobody reporting (the cached reader answers `[]` for
  both) - the collector now uses a strict reader (`calendars.earnings_for_strict`: no cache, a
  failure RAISES) so a bad day waits for the next try, and a trading day once filed as empty is
  read once more; the daily read filed Nasdaq's projections for the next 70 days, which move,
  leaving phantom dates - it keeps only the day that has arrived, and the next date is the
  underlying's own (re-read daily) unless a kept date comes first; an earnings date on the
  surface's own day showed nowhere - it is now "reports today, before the open"; the backfill
  reaches a year before the contract history's first day (a past-day surface's window), at most
  800 weekdays; Nasdaq's pre / post / tbd are stored as bmo / amc / unknown; the card says "On
  2026-10-09" instead of "today" for a past day, "on expiry day, after the close (after this
  expiry)" when the date equals the expiry, "history still loading (120 of 252 days on file)"
  while the backfill runs (the payload carries the window's coverage), and its caption names
  the amber E marks and appears only with a chart.
- **Deploy:** re-run `setup_screener_task.ps1 -StartNow` (the collector changed) and restart the
  tray (DEPLOY.md H); the backfill takes about 20 minutes on its first evening (three years of
  weekdays, ten a tick).
- **Tested** - the store (first sighting wins, empty days count as fetched, per-symbol reads), the
  collector (the daily read keeps its dates, the backfill runs after it and files the past
  weekdays batch by batch, the progress key, the tray line), the payload (the window's dates, the
  next one from either source, a past day's surface); checked in the browser.

### 2026-10-14 - v4.142: Volatility surface - five contrasting colour bands, monthly expiries by default, the history timed

The user, on the deployed v4.141: *"it is taking too long to load, can you test how long it takes
to compute"*, *"the colour does not show clearly to differentiate the different contract, i need
colour to be more contrast"*, *"in default monthly contract only"*.

- **Timed on the real data** (the laptop's Resilio copy of the 498-day Parquet history, the stock
  closes from `price_history`, a realistic grid from the newest day's chain): AAPL at a 20 % band
  (386 cells) = 0.6 s cold (Parquet read 0.23 s, solve 0.19 s), 0.08 s warm; TSLA / NVDA ~0.5 s;
  MSFT at a 50 % band (736 cells) 0.6 s. The computation is not the slow part; a cold VM disk (and
  Defender scanning 252 files on first touch) is the likely one on Hermes. So:
- **The read now skips expired contracts** (a filter on the expiry: only contracts alive at the
  window's end, whole row groups skipped - AAPL's rows 360k -> 152k) and **the solve precomputes
  the per-contract terms once** and bisects 40 times instead of 50 (5 / 2^40, nothing lost):
  AAPL cold 0.38 s, MSFT 50 % 0.53 s on the laptop.
- **Every history request is timed** (`timing_ms`: window / closes / read / solve / stats / grid /
  request) - logged by the web app (`surface history AAPL 2026-10-13: ... read 230 ms, solve 190 ms,
  total 600 ms`) and shown in the legend ("... in 0.6 s (read 0.2, solve 0.2)"), so a slow Hermes
  says which phase.
- **Five colour bands** instead of a pale continuous tint: deep green = today's IV in the lowest
  fifth of the contract's own range, light green = low, yellow = middle, orange = high, red = the
  highest fifth; stronger (alpha .62-.75), with a swatch legend and the band's name on the hover
  card ("48 % (middle)").
- **"Which expiries" defaults to Monthly only.**
- **Tested: 725 pass**; checked in the browser.

### 2026-10-14 - v4.141: Volatility surface - the ATM row at the price, colours from each contract's own history, a history card on hover

The user: *"the ATM row data should be in the strike that is middle where current strike level is.
currently the colour scheme is based on the page comparison between the different contracts of the
same day, I want it to be based on the IV of the same contract compared to its own historical IV.
with the lowest IV be coloured green and the highest IV to the red. when mouse over, it will shown
the historical IV versus the current IV with a small graphical representation."*

- **The ATM row** now sits where the price falls between the strikes (it replaces the price line;
  its header says "ATM / price 341.40"), bold, with the price-coloured rules above and below.
- **The colour** is each contract against ITS OWN past year, not the other contracts of the day:
  green = at its lowest implied volatility of the last 252 sessions, red = at its highest, in
  between by IV rank ((now - low) / (high - low), the screener's own convention); grey = under 10
  days of history. The ATM row and the "average of call and put" option use the per-day average
  of the two legs' histories.
- **Hover** a cell (or an ATM cell) for its card: the contract, now, the past year's low - high and
  how many days, its place in the range and the share of days below now, and a sparkline of the
  history with the current level as a dashed line (the shaded band = the past year's range).
  Click still opens the contract's history.
- **`app/services/vol_history.py`** - the history behind it, from the contract history (Parquet):
  for every contract in the grid, its close on each day it traded in the 252 sessions before the
  surface's day -> Black-Scholes IV against the stock's unadjusted close that day. A numpy-only
  solver (`implied_vols_fast`: the normal CDF by Abramowitz-Stegun 7.1.26) does 200,000 contracts a
  second - within 0.005 points of the exact solver on anything with vega (tested), which a rank or a
  sparkline never notices. The root's rows for the window are read once (AAPL: 670k rows in 2.4 s
  on the laptop's Resilio copy) and kept, solved series are kept per contract, so the first surface
  of a symbol takes a few seconds and the next ones milliseconds. The page fetches it AFTER the grid
  is painted (`GET /options/api/surface/history`, the same parameters as the surface) and says
  "colouring each cell by its own history..." meanwhile, so the grid never waits for it.
- **Review (an Opus panel, three lenses, every finding verified by a skeptic; all 11 confirmed
  points fixed):** the ATM row and the "average of call and put" cells ranked against a history
  that mixed single-leg days (a put sits above its call in the no-dividend model, so those days
  stretched the range - GILD's ATM rank 0.70 instead of 1.00 on the real data): now only days both
  legs traded count, and a leg without history means no colour; the 3,000-leg cap on a huge view
  silently left cells uncoloured: the cap is 6,000 and the skipped cells are named (the legend and
  the card say "not computed - narrow the strikes or the expiries"); the hover card said "no
  history" while the history was still loading, or forever after it failed: it now says loading /
  the failure's reason; "grey under 10 days" was promised but not drawn: it is; the history was
  keyed to a grid the server rebuilt - it now names its strikes, expiries and side and the page
  checks they match the grid on screen (else "press Show surface again"); a series solved while the
  stock's closes were still arriving stayed cached short: a window with closes missing is answered
  but not kept, and the cache key carries the contract history's manifest time; two requests for
  the same root no longer both read the Parquet; the sparkline keeps the lowest and highest days
  and its labels stay inside the box; a Parquet read error reaches the page with its cause.
- **Tested: 725 pass** - the solver against the scalar one and by repricing, the per-cell figures
  (rank, share below, the downsampled sparkline with its extremes, under-10-days), the grid payload
  on a synthetic 30-day history with rising IVs (ranks 1.0 / 0.0 / a third, the ATM average, the
  both-legs rule, caching and the not-cached-while-incomplete rule, the grid named in the payload,
  a past day's history stopping the session before it, an index's note), the endpoint; checked in
  the browser.

### 2026-10-14 - v4.140: Volatility surface - "Common strikes only", ticked by default

The user, looking at AAPL's live surface: *"why there are so many gap without data"* - most empty
cells are strikes the exchange does not list for that expiry (the $2.50 strikes only the near
weeklies carry, the $10 steps of the far 2027 expiries, the narrow range of a newly listed weekly),
a few are contracts with no open interest and no volume (the collector keeps neither) or no IV
from Massive. Every strike any expiry lists became a row, mostly empty. Then: *"Common strikes only
do a default for this with a box ticked. If untick it will show all data"*.

- **`vol_surface.build(common=True)`** - a strike is kept only when at least half
  (`COMMON_SHARE`) of the expiries shown have a cell at it; `common=False` shows every strike. The
  result says `common` and `hidden_strikes`; a grid where no strike is common keeps them all.
- **`/options/api/surface?common=0|1`** (default 1) and the page: a **Common strikes only** box,
  ticked by default, next to the other surface options; changing it redraws at once; the info line
  says how many rarely listed strikes are hidden ("untick Common strikes only to see them").
- **Tested: 717 pass** - the hidden / shown strikes, the exactly-half case, the never-empty
  fallback, the API flag; checked in the browser on dev data with real listing quirks (half-step
  strikes on the near weeklies, double steps far out): ticked 10 strikes, unticked 17.

### 2026-10-13 - v4.139: the contract history in Parquet, the Option History settings tab, and the volatility surface

The user: *"the flat file now is downloaded but not ingested as a data for live queries?"* - right:
v4.138 boiled each of Massive's ~500 options day files down to one IV30 per stock, and every
contract's own daily bar stayed inside the gzip files. Then: *"ok i need that contract history
queryable and in the Settings, I need to add and new tab to see how update the option flatfile data,
the download and the also the conversion to parquet file"*, and *"I want to build a volatility
surface ... when a underlying asset is selected, it will show the volatility table where y-axis will
show the strikes and the x-axis will show the maturities"* (financetrainingcourse.com, "Creating the
volatility surface data set using implied volatilities": one date, one underlying, every strike x
maturity, each cell that option's implied vol).

- **`app/services/opt_history.py`** - the contract history: each day file -> one Parquet file
  (`<root>/day/YYYY/YYYY-MM-DD.parquet`: on, root, expiry, right, strike, open / high / low / close,
  volume, trades; sorted by underlying, 16k-row groups with statistics, zstd; ~1 s a day), a
  manifest, what is pending (new, re-published by Massive, an older format), and the reads: one
  underlying's chain on a day, one contract's whole life. The folder: `TST_OPTION_HISTORY_DIR`,
  else `option_history` beside `TST_PRICE_HISTORY_DIR` (`C:\HermesSync\MarketData\option_history`
  on Hermes - Resilio carries it to the laptop for backtests), else `state\option_history`.
- **`scr_collector`** - a "parquet" lane on its own thread (no Massive request, no key): every day
  file without a current Parquet file is converted, newest first; a new file within a minute of its
  download; a damaged file fails alone (tried again hourly, or as soon as it changes); pyarrow
  missing or a folder that cannot be written is reported (`progress.pq_*`, the page, the tray).
- **Settings -> Data Ingest -> Option History** (`option_history_view.py`, `_option_history.html`,
  `GET /finviz/option-history`; admin-only like the page): 1 the download (days on Hermes of the
  window, size, the last file, the next file and when it is due in ET and MYT, missing days, the
  lane's error), 2 the IV Rank history filed from the files, 3 the conversion (days, contract-days,
  size, time left, failures, the folder), a month table and the latest days. Refreshes every 30 s
  while it is open.
- **Options page -> Volatility surface** (`vol_surface.py`, `GET /options/api/surface`): pick an
  underlying and a date - the latest market pass (Massive's own IV per contract) or any day of the
  contract history (the IV solved from each contract's close against the stock's unadjusted close,
  the IV history's own solver) - and see the strikes down the side, the expiries across (days left,
  M = monthly), an ATM row, the price line and a colour scale. Options: out of the money (default:
  puts below the price, calls above) / calls / puts / their average; strikes within 10-50 % or all;
  expiries up to 30 days - 2 years or all; monthly only. An empty cell stays empty (nothing
  interpolated). A click on a cell opens that contract's history.
- **Options page -> Contract history** (`contract_view.py`, `GET /options/api/history/*`): pick a
  contract from the chain that traded on a day; its open / high / low / close, volume, trades, the
  stock's close and the IV for every day it traded, and a CSV download.
- **Tray** - the screener line shows "Parquet 120/497 days, about 6 min" while converting and an
  amber WARN when the conversion fails or pyarrow is missing (`dashboard_intraday/README.md`).
- `app/requirements.txt` adds **pyarrow**; `.env.example` documents `TST_OPTION_HISTORY_DIR`.
- **Review (an independent Sonnet pass), all fixed:** day files that kept failing left the lane
  "ready" (green, "0 of 497 converted") - the state now comes from the facts, and failing days make
  it `error` with the newest one's reason (the tab marks them "cannot convert"); a disk / folder
  problem no longer marks the newest day as failed for an hour; an unexpected pyarrow error fails
  only its day; a fresh copy of a failed day (same size and etag) is tried at once; a Parquet file in
  use on Windows fails only that day (10 min); one contract's read (~1 s over 500 files) is cached
  until the next day is converted.
- **`deploy/check_vol_surface.py`** (added the same day, after the user asked *"can you check and verify
  the data shown on the Volatility surface is correct?"*) - a read-only Hermes check per symbol: 1 the
  grid shows exactly the stored Massive IVs (all four cell choices + the ATM row), 2 Massive's IV
  against the IV solved from each contract's own last trade (liquid near-the-money contracts must
  agree within 2 points for 90 %), 3 call vs put IV at the same strike, 4 Massive's end-of-day IV
  against the IV solved from Massive's daily file for the same session, 5 a past day's grid against
  an independent solve; plus contracts to compare with TWS. Its Black-Scholes is its own
  (`statistics.NormalDist`), not the app's (DEPLOY.md H "Checking the volatility surface").
- **`deploy/ibkr_iv_snapshot.py` + check 6 `--ibkr`** (same day; the user: *"i am connect to IBKR for
  trading can you connect to the API"*) - a source outside Massive: on the LAPTOP, a READ-ONLY
  snapshot of IBKR's own option-model IV from the user's TWS (clientId 90, market data only: the
  low-level client connect, no position / order / account sync, the order methods replaced by a
  guard) for a few underlyings' near expiries + monthlies and the 12 strikes nearest the price,
  written to `<MarketData>\iv_check\ibkr_<date>_<HHMM>ET.json` (Resilio carries it to Hermes);
  on Hermes `check_vol_surface.py --ibkr` matches every contract with Massive's last pass and
  reports the gap (liquid near-the-money contracts with a tight IBKR quote: 90 % within 2 points),
  the price difference, the time gap, and - for scale - IBKR's model against the plain
  Black-Scholes on IBKR's own mid. Found while running it: ib_insync hands back a weekly's
  `lastTradeDateOrContractMonth` one day late after qualifying (SPY 2026-10-16 -> "20261017", a
  Saturday), so the snapshot keys every contract by the expiry it ASKED for (the chain's date).
- **Tested: 716 pass** (`py -m pytest tests -q -p no:warnings`): new `test_opt_history.py` (15) and
  `test_vol_surface.py` (6 - the grid's rules, and a round trip: closes priced at 30 % come back as
  30 %), plus the parquet lane (incl. failing days), the tray line in `test_scr_collector.py` and
  the page, the API and the settings tab in `test_options_page.py`. Checked in the browser on a
  seeded dev server (light, dark, phone width); that check found and fixed a cell click that left
  the contract pickers empty.

### 2026-10-12 - v4.138: IV Rank / IV Percentile for the whole market from Massive's daily files - 2 years in under an hour

The user asked how IV Rank is calculated (Massive has no IV Rank, IV Percentile, HV or stored IV
history - only each contract's IV today and past option prices), then whether it could be built
faster: *"this is doable and how to do it?"* - and *"i need all the 2 years data backfill"*.
Massive's **Flat Files** (S3, included in Options Starter) hold one file per trading day with
every option contract's daily bar for the whole market; the user created the Flat Files key pair
and a one-time Hermes test confirmed it (2026-10-09 file: 3.9 MB, 331,809 contracts, 4,424
roots, columns `ticker,volume,open,close,high,low,window_start,transactions`, 12 months back
readable).

- **`app/services/flat_files.py`** - the downloader: lists Massive's month folders (never guesses
  names), downloads a day only when missing or changed (size / etag), checks the gzip before an
  atomic rename, keeps every file under `state\flatfiles\` with a manifest (Starter serves a
  rolling 2 years, so a day once downloaded is never lost), maps S3 errors to plain kinds
  (auth / plan / config / network / missing), retries with back-off, and masks the Flat Files
  secret and key id everywhere (`massive._scrub` now covers them, so both collectors' logs,
  status and tray text do too). A damaged copy is moved aside as `.bad` and fetched again.
- **`app/services/scr_flativ.py`** - one day file -> every underlying's 30-day IV, by **the same
  method** as the per-stock history: standard monthly expiries 15-45 days out, the strike nearest
  that day's unadjusted close (within 15 %), call + put IV from the option close (a vectorised copy
  of `black_scholes.implied_vol` that returns its numbers to the last bit), averaged, blended to
  30 days. Option roots map to our symbols (BRKB -> BRK-B); adjusted roots (GME1) and index roots
  (SPX, SPXW, NDX ...) are skipped. ~1 s for a 400k-row day.
- **`scr_store`** - `file_iv_day` (fills a day only when it has no IV30 or a history one - a live
  end-of-day reading always wins) and helpers; a new column `scr_underlying_daily.iv30_src`
  (`live` / `flat` / `rest`; screener migration `c3d9e5f1a7b2`).
- **`scr_collector`** - a "flat IV" lane on its own thread: **every session Massive still serves
  (~2 years, newest first)** whose stock closes are on file -> file -> IV rank / percentile
  recomputed and histories marked done; the previous session's file from 11:15 ET (23:15 MYT now,
  00:15 MYT after 1 Nov), a weekly check for days Massive re-published, the stored files re-read
  for a stock added later (no download). The per-stock REST history now only takes what the files
  cannot fill, and runs exactly as before when the keys are not set. A lasting failure (5 in a
  row) turns the lane to error and hands everything back to REST. IV Rank / IV Percentile still use
  the latest 52 weeks; the second year is stored for later use.
- **Visible** - the Options page data line ("IV rank: building from daily files (187 / 500 days)")
  and the empty panel; amber with plain words when the lane is paused (admins also see what to
  check); the Hermes tray line ("IV files 187/500 days, about 6 min", or the reason it is off).
- **`deploy/screener_collector.py --flat-iv`** - a one-off build / refresh (stop the task first).
- `app/requirements.txt` adds **boto3**; `app/.env.example` documents `TST_MASSIVE_S3_KEY_ID` /
  `TST_MASSIVE_S3_SECRET` (+ optional endpoint / bucket).
- **Tested: 684 pass** (`py -m pytest tests -q -p no:warnings`): new `test_flat_files.py` (32, a
  fake S3 - no boto3 or network needed) and `test_scr_flativ.py` (equivalence with the per-stock
  method within 1e-9, speed), plus additions across `test_scr_collector.py`, `test_scr_store.py`,
  `test_options_page.py`, `test_screener_cli.py`. End to end on 260 synthetic day files with known
  IV paths: every day filed once, IV rank correct, no REST option-bar request, a second run
  downloads nothing. Three reviewers' 8 findings were all confirmed and fixed.

### 2026-10-11 - v4.137: the screener's first run - data within minutes, and the page and tray always say what the collector is doing

After the v4.136 deploy (Sat 2026-10-10 20:18 MYT) the Options page showed only *"No screener data
yet - the Hermes screener collector has not finished a market pass"* for as long as the first start
took. The user: *"what does it means?"* An audit (four lenses - a code trace, an end-to-end
simulation against a fake Massive, Massive's own docs, what the page and tray show; every finding
re-checked by skeptics: 38 of 40 confirmed) found the cause: the first start read Massive's whole
option-contract list (~500-800 pages, one after another) before reading any chain, all-or-nothing
and in silence, and the page never told the member which step it was on. It also found defects that
could have kept the page empty afterwards. All fixed here; the full plan and the findings are
recorded in `OPTIONS_SCREENER_DESIGN.md` §12.

- **Data within minutes on a fresh start** (`scr_collector`, `massive`): the universe walk runs on
  its own thread, sends `contract_type=call` (half the pages), reports every page, files the stocks
  it has found as it goes (first page at once, then every 25 pages / 30 s) and resumes from the page
  that failed instead of page 1. The first market pass starts with the first stocks found and grows
  as the list grows; a pass read on a partial list is marked (`scr_pass.partial`) so the full
  end-of-day pass still runs once the list is complete. A later day's refresh stays all-or-nothing
  (yesterday's list keeps feeding the passes) but shows its progress too.
- **No single stock or failed read can stall the passes**: a 403 on one stock is a per-stock
  failure (skipped, retried next day) - only 25 refusals with no success at all pause the passes as
  a plan problem; a pass that stores nothing is not finished (alert + back-off 10 min -> 2 h) and
  never marks the session done; an end-of-day pass still open when the session opens closes
  unfinished; an empty or adjusted-only answer never wipes good rows (an all-adjusted chain clears
  them); a restart ignores a 0-contract end-of-day pass. Index options are listed under the bare
  symbol (SPX) - resolved against Massive's docs; adjusted roots (GME1, BRKB1) are dropped.
- **What the page shows** (`options_page`, `options.html`, `frame`, `engine`): the collector's live
  step in plain words - "Step 1 of 2: reading Massive's list of optionable stocks - page 312 (1,840
  stocks so far, 6 min)", "Reading the option market (Fri Oct 9 close): 1,240 of 4,512 underlyings,
  38% of contracts, about 6 min left", stock-price and IV-history progress with time left - in the
  data line and in an empty-results panel; errors in a coloured box in member words with the next
  retry time (admins also get the technical detail and what to do on Hermes); amber when no
  heartbeat for 5 min at any hour (was 10 min / 3 h). The page polls every 15 s while loading and
  re-runs the screen by itself when data arrives; an empty frame is re-checked every 5 s (a request
  waits at most 3 s for a load); the first pass's partial results grow every ~2 min. Until security
  types are loaded, the default Security Type filter is skipped with a note instead of hiding every
  row.
- **The Hermes tray** (`dashboard_intraday/tray_status.py`): the screener line carries the
  collector's detail and progress, "first pass running", amber WARN for a warning / a pass that
  stored nothing / no universe after an error, NOT RUNNING / NEVER CHECKED IN from the crash file,
  and a pop-up notice when the collector errors or stops, and when the first pass finishes.
- **The collector keeps itself alive** (`deploy/screener_collector.py`, `setup_screener_task.ps1`,
  `setup_options_collector_task.ps1`): a start that fails (an import, the DB migration) writes a
  crash state the page and tray show, and `--forever` keeps retrying every 5 min instead of exiting;
  both tasks gain a 15-minute revive trigger; both collectors take a single-instance lock
  (`state\screener_collector.lock`, `state\options_collector.lock`), so a by-hand run never races
  the task (it exits 1 while the task holds the lock - see DEPLOY.md for the hand-run sequence). A
  key corrected in `app\.env` is picked up within 5 min without a restart (both collectors).
- **Lanes**: the stock-bar window is clamped to Stocks Basic's 2 years (dated 403s retire that day
  instead of pausing the lane); technicals run hourly once the newest 260 sessions are filed instead
  of after the whole 2-year backfill; earnings dates are not re-read on a same-day restart; the IV
  history skips index underlyings; the trading calendar knows NYSE's one-off closures (2025-01-09
  and four older ones).
- Schema (screener DB, `alembic_screener/`): `8d2f4b6a1c37` adds `scr_status.error_kind / next_try /
  warn / universe_done / earnings_on / progress`; `b4e1f7c9d2a6` adds `scr_pass.partial`. Both run
  at web-app start and collector start.
- **Tested: 594 pass** (`py -m pytest tests -q -p no:warnings`): new `test_screener_frame.py`,
  `test_screener_cli.py`, `test_clock_closures.py`, and additions across `test_scr_collector.py`,
  `test_scr_store.py`, `test_massive.py`, `test_opt_massive.py`, `test_options_page.py`,
  `test_screener_engine.py`. An end-to-end run on a fake Massive (Saturday clock): rows landed while
  the universe walk was still on page 2 and the page showed them within 5 s. Four reviewers then
  read the change; their 14 findings were all confirmed and fixed (each with a test). Checked in the
  browser: the populated page, the "Step 1 of 2" first-start panel, and the network-error box.

### 2026-10-10 - v4.136: the Options Screener - Barchart's screener on Massive data, the whole market, 33 screeners

The user: *"this is the screener i see from barchart.com ... I want to build exactly this screener
in which user can set his own preference and setting"* · *"i need the result too"*. Their
answers: search **"what massive API available"** (the whole US options market), **"ignore the
bid ask in the filter"**, **"Include strategy screeners now"**. Contract:
`OPTIONS_SCREENER_DESIGN.md` (§11 = what the build decided where the contract was silent).

- **The page (`/options`).** Barchart's layout in our theme: the screen's title and a GO TO
  dropdown of all **33 screeners** (Options Screener, Long Call / Put, Covered Call, Naked Put,
  the four verticals, Married Put, Protective Collar, long / short straddle and strangle, call /
  put calendars, the four diagonals, the six butterflies, the six condors); a one-line plain
  description; the **data line** (Massive · 15-min delayed · prices estimated from IV · last
  market pass HH:MM ET · underlyings · contracts · IV history done / total, with the collector's
  coloured dot, polled every 60 s - the dashboard-visibility rule). **SET FILTERS**: filter
  cards (checkboxes, range boxes with Barchart's preset chips, a comparator for single values),
  remove / move up / down, **Add a filter** (group -> field), clear, reset to defaults; saved
  screeners: load, save, save as, delete, make default (a member's default loads when they open
  that screen). **RESULTS**: the count, views (Main / Filter / Greeks / Volatility), Flag
  earnings, refresh, Download CSV (<= 1000 rows), a sortable sticky-header table, 100 rows a
  page; a click on a row opens its legs and an at-expiry **profit / loss chart**; the Symbol
  links to the chart page. Works at phone width (only the table scrolls sideways).
- **No bid / ask** (Options Starter has none; the user's decision): every leg price is the
  Black-Scholes price from the contract's own IV, marked *est.*; the last trade is shown as
  Last. Barchart's Bid / Ask columns are our "Sell price (est.)" / "Buy price (est.)".
- **The engine (`services/screener/`, numpy).** The market is loaded into arrays (~8 s for 1M
  contracts from SQLite, in the background after each finished pass; `frame.warm()` at
  startup); a single-option screen takes ~0.02 s, a strategy screen with its defaults
  0.1-2.5 s at full size (measured on a synthetic 1M-contract market). Strategy legs are
  filtered BEFORE pairing; strikes at most 10 listed strikes apart; a run over 4M candidate
  combinations stops with a warning; at most 5,000 sorted rows are kept per run.
  Probabilities: lognormal with the IV of the leg nearest each break-even.
- **The data (`TST-Options-Screener`, a new Hermes task).** `scr_collector.py`: the universe
  daily from Massive's contract list (every underlying with options listed in the next 60
  days); a **market pass** every 30 min from 09:45 to 16:00 ET plus one after 16:20 ET -
  every underlying's whole chain, 8 threads at <= 40 requests/s, standard contracts with open
  interest or volume kept (~1M rows); Stocks Basic **grouped daily** bars (2 years, adjusted
  and as traded) -> SMA 20/50/200, RSI, ATR, HV 20/60, 52-week range, trend (the MATP
  `classify_trend` rule); name / type / exchange from Massive's ticker reference; earnings
  dates from Nasdaq; **IV history** per underlying from option daily bars
  (`opt_massive.iv30_history`) -> IV rank / percentile. Its own database (`screener.db`,
  `alembic_screener/`) so `tst.db` never carries the churn. First start: the stock history
  takes ~3.5 h (5 requests/min), the market's IV history ~12-20 h; IV rank reads "-" for an
  underlying until its history is in.
- **Saved screeners:** `option_screens` (main DB, migration `3069a57385d1`): per member, per
  screen, by name; one default per screen; <= 50 per screen; members see only their own.
- `app/main.py` migrates the screener DB and warms the engine at startup, both soft-fail (a
  screener problem never stops the platform). `app/requirements.txt` adds **numpy**.
- **Tested: 463 pass** (`py -m pytest tests -q -p no:warnings`): `test_screener_engine.py` +
  `test_screener_strategies.py` 113 (every screen with its defaults, hand-checked formulas per
  family, filters / sort / paging / views / CSV, the DB loader, a tunable-size performance
  test), `test_scr_store.py` 19, `test_scr_collector.py` 28, `test_massive.py` +7,
  `test_options_page.py` 25 (every endpoint, saved screeners and their ownership / limits, the
  numpy-missing path, the migration). Checked in the browser on a made-up 40-underlying market
  seeded through the real store: all 33 screens with their defaults, the legs + P/L chart
  (bull put: best $46 / worst -$454 / BE 504.54; iron condor: $74 / -$676 / 71.76-95.74), light
  and dark, 375 px.

### 2026-10-10 - v4.135: the Options page is blank; only the Massive data stays (non-Massive rows purged)

The user: *"I want to revamp the full page of this. delete everything except the massive
data"* - the new page: **blank for now**; keep: **nothing else**; old IBKR-era data: **purge
now**.

- **The page.** `routes/options_page.py` serves only `GET /options` (a blank `options.html`
  with the page title); the menu entry and its `require_menu("options")` gate stay. Removed:
  the status strip, the basket (add / remove / import / sort / refresh now), the strategy
  dropdown, the rules panel, the trade list, the legs and the payoff chart, with every
  endpoint under `/options/{basket, refresh, rules, results, trade, payoff, status, help}`.
- **The screener.** Deleted `services/opt_rules.py`, `opt_screen.py`, `payoff.py` and
  `opt_legs.py` (its only user was `payoff`), the `_opt_*.html` fragments and
  `_payoff_chart.html`, and the payoff colour variables (`--po-*`) in `base.html`.
  `implied_vol` (the Massive IV-history backfill uses it) moved to `black_scholes.py`, the
  same bisection on [0.01, 5] at `opt_constants.RISK_FREE`; `opt_massive` imports it there.
- **Kept, unchanged in behaviour:** the Massive pipeline - `massive.py`, `opt_massive.py`,
  `opt_store.py`, `opt_collector.py`, `option_metrics.py`, `option_store.py` (retention),
  the Hermes collector task and its tray line. The collector's universe is still
  `option_basket`, so the tickers already in members' baskets keep being collected while
  there is no page to edit the basket.
- **Purge (migration `7c1e5a9d2b40`, data only, runs at app start).** Deletes the non-Massive
  rows of `opt_quote`, `opt_refresh_log` and `option_chain_snapshot`; empties
  `opt_underlying_daily` (a day row is updated field by field and relabelled `massive` by the
  last writer, so a Massive-touched row could still hold an IBKR IV30 - rebuilding is the only
  way to be sure), `iv_daily` and `option_signal`; clears `opt_underlying`'s derived figures
  (ATR, HV, average volume, IV30 and rank) and any spot not read from Massive, and resets
  `history_done` - so the collector rebuilds every basket ticker's 2 years of bars and 1 year
  of IV30 from Massive on its next start. Earnings dates, the basket, member trade records and
  the legacy IV screener's `iv_history` are untouched. Downgrade is a no-op.
- **Tested: 276 pass** (`py -m pytest tests -q -p no:warnings`): the 524 of v4.134 minus the
  254 in the four deleted test files, plus `test_options_page.py` (5: the blank page, the
  one route, the deleted files, the kept pipeline incl. an `implied_vol` round trip, the menu
  entry) and `test_opt_store.py` +1 (the purge keeps only Massive rows, empties the history,
  clears the derived figures, leaves the basket).

### 2026-10-10 - v4.134: Options data from Massive (Polygon) - Options Starter + Stocks Basic, IBKR data path removed

**Why.** v4.133 (the day before) took every Options figure from IBKR: a Hermes collector on IB
Gateway that could only read outside the ingest supervisor's weekday 08:00-20:10 ET blackout, so
during the US session the live data depended on each member downloading and running an IBKR
connector. After it shipped the user asked whether a Massive (formerly Polygon.io) subscription
would be easier, then decided: *"ok i will build it with polygon API for the data"*. The Q&A
(`OPTIONS_V2_DESIGN.md` §13.0): **Options Starter ($29/month)** - the whole-chain snapshot with
greeks, IV, open interest and the day bar, 15 minutes delayed, **no bid/ask quotes**, unlimited
requests, and daily bars of option contracts (expired ones too) for 2 years; **Stocks Basic
(free)** - end-of-day daily bars, about 5 requests a minute. (The free Options Basic plan was
checked and cannot run the screener: no chain snapshot, no greeks / IV.) *"We only use
TradeHunter to get the opportunity; the entry is still done in IBKR TWS"* - so delayed,
quote-less data is acceptable: the page finds candidates, the price is checked live in TWS.
Remove the IBKR parts; the earnings date stays on Yahoo. The contract is `OPTIONS_V2_DESIGN.md`
§13 (it supersedes the IBKR data path of §2.3-§6); §13.8 lists every place the build differs
from it, and the open points.

**What was removed.** The Hermes collector's IBKR read path (IB Gateway, the blackout gate and
the `waiting` state, the ingest-supervisor top-up wait, clientId 89 - retired in CLAUDE.md), the
member connector download (`app/services/opt_connector_pkg.py` and its three build_zip tests in
`tests/test_connector.py`), the green / amber / red connector pill, the connector help
(`_opt_connector.html`), the page's contribution loop and its endpoints (`GET /options/data/next`,
`POST /options/data/contribute`, `/contribute_history`, `/data/failed`,
`GET /options/connector[/download]`), "Refresh these legs live", and in `opt_store` the whole
member-data machinery (contribution and history validation, the IBKR-anchored spot band, rate
buckets, leases, `next_for_member`, the failure back-off). The `bridge/` folder stays - the legacy
hidden pages (IV Rank / Spread / Positions) and the basket's optional "Run my TWS scanner" import
use it - but the Options page no longer probes it. No table changed and there is no migration:
the v4.133 rows (source `hermes` / `member`) are read like any other until `prune_v2`'s 7-day
rule removes them, and any Massive write replaces one.

**The client (`app/services/massive.py`).** A sync `httpx` client for `https://api.massive.com`:
the chain snapshot (`/v3/snapshot/options/{T}`, 250 a page, following `next_url` - only to the
same host), stock daily bars and option daily bars (`/v2/aggs/ticker/.../range/1/day/...`). The
key, `TST_MASSIVE_API_KEY`, lives only in `app\.env` on Hermes; it is sent ONLY as
`Authorization: Bearer` - never as the `apiKey` query parameter, never in a URL, a log line or an
error text. A token bucket (20 requests/s), a separate 5-a-minute window for Stocks Basic, and
typed errors: `auth` (401 "Massive rejected the API key"), `plan` (403 "your Massive plan does not
include ..."), `rate` (429 after `Retry-After` / 15 s doubling, 4 tries), `http`, `network`,
`config` (no key: "TST_MASSIVE_API_KEY is not set on this PC").

**The ingest (`app/services/opt_massive.py`).** `ingest_symbol` reads one ticker's chain
(expiries up to 1,100 days, strikes 0.3-3 x a known spot), keeps the same ticker-relative window
the IBKR build used (weeklies to 63 days, monthlies to 1,100; strikes within spot +/- 2.5 x spot x
IV x sqrt(DTE/365), 6-40 a side), and files every
contract with `source="massive"`, `mdt="delayed"` and **its own feed time** (`last_updated`), so
the market-time age logic keeps working. **Model prices:** Options Starter has no bid/ask, so a
leg's `mid` is the Black-Scholes price from the contract's own IV (same risk-free rate and no
dividend as `payoff`, so a model mid, a payoff curve and a solved IV agree); on a plan with quotes
(`TST_MASSIVE_QUOTES=1`) it is the bid/ask midpoint. The stock price comes from the snapshot when
the plan gives it, else from put-call parity on the nearest expiry at least a week out, else the
last Stocks Basic close - each filed with its own time and type. Today's IV30 is computed from the
stored chain (`option_metrics.atm_iv_by_expiry(require_quote=False)` - no bid needed) and filed
under the session it belongs to. **IV-rank backfill from option bars:** IBKR's daily implied-vol
series is gone, so `backfill_history` rebuilds about a year of IV30 from Massive's daily bars of
the monthly contracts the stock traded near (per expiry, the few strikes it closed near during its
15-45 DTE window, call and put; IV solved from the closes, interpolated to 30 days in variance
time) on top of 2 years of Stocks Basic bars - about 150-300 requests per new ticker, with early
stops for young listings and tickers without options; `history_done` needs 20 bars and 20 IV points.
`daily_update` re-reads the last ten days of bars each evening.

**The collector (`opt_collector.py` 2.0, `deploy/options_collector.py`).** Same task
`TST-Options-Collector`, same heartbeat row and `state\options_collector.json`, now the venv
python over HTTPS (no `py -3.12`, no `ib_insync`). One 15 s tick: history first (one new ticker per
tick, retried after 30 min doubling to 6 h when it has too little data); session passes every
`TST_OPTIONS_CYCLE_MIN` minutes (default 15) over every basket ticker, 09:30-16:00 ET on trading
days, a few tickers per tick; one end-of-day pass after 16:20 ET (the chain, the day's record into
`option_chain_snapshot`, the Stocks Basic bars, the Yahoo earnings date, the prune), caught up
before the next open when missed. A missing or rejected key pauses everything (looked at again every
5 min); a plan without an endpoint pauses only that part; Massive unreachable backs off 60 s to 5
min; one ticker's failure is logged and the loop moves on. The Hermes tray line follows
(`dashboard_intraday/README.md`): running / idle / history / eod green, error / stopped / stale
amber, "Massive failing" when the last request failed.

**The page.** The strip now shows the collector line - "Massive: running · pass 12 · 40/98 tickers
· data 15 min delayed", "Massive: idle · ...", "Collector error: Massive rejected the API key (HTTP
401)", "Massive collector: no heartbeat for 9 min" - and one plain line *"prices are estimated from
IV (no bid/ask on this plan) - check live in TWS before entering"*; an administrator also sees
"TST_MASSIVE_API_KEY is not set on the server" when the web app has no key. Every basket row (and
an opened trade) has **"Refresh now"**: `POST /options/refresh/<sym>` reads that ticker from
Massive server-side through the collector's own `ingest_symbol` (a few seconds), at most once per
ticker per member per minute, swaps the refreshed row in and re-screens the list; a failure says
plainly why (busy, not reachable, key rejected) and swaps nothing. The rules panel greys out the two
bid/ask rules ("not used - the current data plan (Massive Starter) has no bid/ask"); the funnel adds
one line "Bid/ask rules not applied - your data plan has no quotes"; a leg needs a usable price
(bid/ask, or a model price from its IV); the trade detail marks estimated prices, shows OI and day
volume, and says "Prices are estimated from IV - check the live price in TWS before entering". The
Data column reads "16 min · Massive (delayed)". The connector help became a data help
(`GET /options/help`). Nothing on the page places an order.

**Integration (this release's M5 part).** The four build parts (client + ingest, collector, store
+ screener + rules, page) agreed - the whole suite was green (505) before integration touched
anything - so no cross-part fix was needed. Integration removed `opt_connector_pkg.py` and its
tests, rewrote `.env.example` (`TST_MASSIVE_API_KEY` commented - it lives only in `app\.env` on
Hermes; `TST_MASSIVE_BASE_URL`, `TST_MASSIVE_QUOTES=0`, `TST_OPTIONS_CYCLE_MIN=15`; the dead
`TST_IBKR_PORT` / `TST_OPTIONS_COLLECTOR_CLIENT_ID` / `TST_OPTIONS_MAX_LINES` gone), the
`requirements.txt` comments (`httpx` is the Massive client; `ib_insync` is now only for the legacy
`deploy/iv_seed_ibkr.py`), DEPLOY.md section G, `OPTIONS_V2_DESIGN.md` §13.8, the Options v2
model comments in `app/models.py` (comments only - no schema change), `bridge/README.md`, CLAUDE.md
and the version.

**Tested: 502 pass** (`py -m pytest tests -q -p no:warnings`, ~2 min): `test_opt_screen.py` 153,
`test_connector.py` 87, `test_th_ibkr.py` 47, `test_options_v2_page.py` 40, `test_opt_rules.py` 35,
`test_opt_collector.py` 33 (including the Hermes tray line), `test_massive.py` 26,
`test_opt_store.py` 26, `test_payoff.py` 25, `test_opt_massive.py` 22, `test_option_store.py` 8.
**Nothing touches the network**: the client runs on an `httpx.MockTransport` fake server built from
Black-Scholes fixtures, the collector against a fake Massive client and a fake clock, the page
through the real app on a fresh SQLite file brought to head by the real migrations (its "Refresh
now" through the real ingest on a fake transport); tests check the key never reaches a URL, a log
or an error text. Also: `py -c "import app.main"` is clean and `alembic heads` is one head
(`3b26d60468a0`). The page was also checked in a browser on a local dev server (the strip, the
no-quotes note, the admin badge, the greyed rules, the no-quote trade detail, the refresh error
toast, a 375 px phone).

**Not verified (no Massive key on the laptop).** Nothing has run against the real API yet. The
first checks on Hermes are in DEPLOY.md section G; the main open point (§13.8 #1) is what Massive's
per-contract `day.last_updated` means - if it is the last-trade time, thinly traded contracts would
look old and the 24 h age rule would drop them late in the day (the fix would be to stamp rows with
the snapshot time). Also open (§13.8): the parity spot falls back to yesterday's close when too few
pairs traded; Stocks Basic's current-day bar may not be out at 16:20 ET (ATR / HV can lag a day);
the first deploy's history backfill holds the session passes for ~30-50 min; with the download gone
the TWS-scanner import works only for members who already run the bridge.

**Review before release.** A focused review of this build ran before release, and three fix
groups (client, ingest, collector + page) fixed its confirmed findings, twelve changes in all, each
with a test (`OPTIONS_V2_DESIGN.md` §13.8 "Review fixes", V1-V12). A ticker written BRK-B is now requested from Massive as `BRK.B`
(`massive.massive_symbol`) and still stored under the member's spelling. `stock_daily` takes
`adjusted=`, and the IV history is rebuilt from unadjusted closes, so a split no longer empties it
(the filed bars stay split-adjusted). Only standard 100-share contracts reach the spot, the window
and the store. The parity spot pairs a call and a put only from the same session. The history read
steps down to the exchanges' standard strike grid ($2.50 / $5 / $10) and reads the strikes that
bracket the close before calling an expiry empty. A quote-less row is stamped with the read time
minus 15 min, not its contract's last-trade time; this supersedes "its own feed time" above and
settles the main "Not verified" point. Stock-bar reads end at the last published session (the day
itself only after 20:00 ET), and `daily_update` reports `complete`. In the collector, a due session
pass goes before pending histories, and a history read leaves a running pass's counts alone.
End-of-day stock bars stay owed, retried on the next tick and then after 5 min doubling to 2 h,
until they include the session asked for. The page's error line now shows what paused the
collector (the same text as the tray), not the latest one-ticker failure. A verify pass found the
parts in agreement and changed no code. **Tested: 524 pass** (`test_opt_massive.py` 33,
`test_massive.py` 32, `test_opt_collector.py` 37, `test_options_v2_page.py` 41, the rest
unchanged); `import app.main` is clean, and `alembic heads` is still `3b26d60468a0`. Still open:
the 16:20 ET pass now files bars only up to the previous session, so a session's own bar arrives
with the next trading day's pass and ATR / HV lag one session (a top-up read after 20:00 ET would
close it), and the `.` share-class spelling has not been tried against the live API.

**Hermes (PowerShell):** put `TST_MASSIVE_API_KEY=<key>` in `app\.env` (never in the repo), pull and
restart the web app (the canonical script), then re-run
`powershell -ExecutionPolicy Bypass -File deploy\setup_options_collector_task.ps1 -StartNow` - and
again after any pull that changes `opt_collector.py`, `opt_massive.py`, `massive.py`, `opt_store.py`,
`models.py` or `deploy\options_collector.py` (DEPLOY.md section G). Delete the dead IBKR lines from
`app\.env`.

### 2026-10-09 - v4.133: Options v2 - browse by rules, IBKR-only data, Hermes collector, member connector 2.0

User, 2026-10-09 (`OPTIONS_V2_DESIGN.md` §0): *"Instead of the system auto check for setup, I want
user to be able browse."* *"Remove all the idea, position, chart, and option & date functions. We
will re-write the whole function."* *"For option data, I want every data to be from IBKR. Not sourced
from elsewhere."* *"The data from IBKR will be run at the backend and stored in the TradeHunter DB
every day, and updated during the live trading session."* *"When the user is using the system the
user will use his own IBKR API to get live data."* *"When the option data gets updated from any user
using IBKR live data, other users also benefit ... keep track when the option data is updated with a
timestamp and from which source."* *"Different strategies ... the user can set rules ... the option
filter ... the user rules is always visible and can be adjusted to shortlist."* And in the Q&A:
*"I need a link for user to download the IBKR connector and it can set the setting there. When it
runs it shows a green pill; if it is not running it shows red."*, *"it will show based on what the
user rules set and will only show those fulfil criteria"*, *"use a dropdown list so that only one
strategy is shown at once."* The contract is `OPTIONS_V2_DESIGN.md` (committed earlier the same day,
now marked BUILT); its new §12 lists every place the build deliberately differs from it.

**What was removed.** The auto-setup Options page of v4.127-v4.132: the Ideas tab, the card with its
Chart / Options & dates tabs, the price and volatility charts, "What the system read", the strategy
recommender and its chips, "What has to happen", the order ticket, Track this, the Positions tab
and its nav badge (`/options/badge` and the `base.html` poller), the nightly Cboe job
(`deploy/options_nightly.py` + `setup_options_nightly_task.ps1` - so the Telegram idea pushes it
triggered stop too), the v4.131 first-time-read machinery (`option_backfill`, the `iv_seed_ibkr`
subprocess and its thread) and the admin "Run the data job now". The files are listed under
Contents. The old tables (`option_signal`, `option_trades`, `option_trade_checks`,
`option_idea_push`, `iv_daily`) stay in the DB unused - no destructive migration; the legacy hidden
pages (IV Rank / Spread / Positions) and their Cboe code are untouched; `option_metrics`,
`opt_legs`, `payoff` (+ `_payoff_chart.html`), `opt_constants`, `job_runs`, `clock` and
`option_quotes` are kept. The Telegram ideas-push island, which nothing called any more
(`telegram_push`, `strategy_rules`, `option_words`, `option_prefs`, `test_telegram_push.py`, and the
v1 golden fixtures with their `regen.py`), was removed too before release.

**The data model and the merge rule.** One migration (`3b26d60468a0`, off `f4a5b6c7d8e9`), five ORM
tables with portable types: `opt_quote` - the latest quote per contract, the **shared pool** (bid /
ask / mid / last, sizes, volume, open interest, IV as a FRACTION, the greeks, the spot when
quoted); `opt_underlying` - one row per stock (spot, Wilder ATR14, HV20 / HV60, 20-day average
volume, IBKR's 30-day IV with its rank and percentile, the earnings date); `opt_underlying_daily` -
IBKR daily bars + IBKR's daily `OPTION_IMPLIED_VOLATILITY` close (PERCENT), which the IV rank, HV and
ATR are computed from, so the IV rank is IBKR's own series - the one TWS's IV Rank uses;
`opt_refresh_log` - one row per fetch (the audit trail and the freshness badges, 30 days); and
`opt_collector_status` - the Hermes heartbeat. Every figure carries **its time (UTC), its source
(`hermes` or `member` + who) and its market-data type** (live / frozen / delayed / delayed frozen).
The merge rule (`opt_store.upsert_quotes`): per contract, the newer time wins (an equal time: the
better data type); contracts missing from a payload are left alone; a member's time is the
SERVER's receive time, never the connector's clock. So one member's live read is what every member
sees for that contract, and a trade can mix legs from different sources - it shows its oldest
leg's age and every source involved. Member data is validated (`validate_contribution`: the stock
is in some member's basket, at most 4000 contracts, the spot within 20% of a recent stored one,
per-row sanity) and rate-limited (one per stock per 20 s, 30 a minute, per member). The earnings
date is the one non-IBKR figure (free source, stored with `earnings_src = "yahoo"` so it is visibly
the exception).

**The collector, and the blackout reality.** `deploy/options_collector.py` + `app/services/
opt_collector.py`, Hermes task **`TST-Options-Collector`**, IB Gateway on 127.0.0.1, **clientId
89**, read-only; one step per 15 s tick, heartbeating into `opt_collector_status` and
`state/options_collector.json` (which the Hermes tray reads). Its universe is every active basket
ticker of every member. The design had it refreshing chains through the US session; on Hermes that
cannot happen - the ingest supervisor keeps the Gateway **OFF Mon-Fri 08:00-20:10 ET** so it never
competes with the user's manual trading (IBKR shares market data between the paper and the live
login, but not at the same time), opens it at 20:10 ET for the nightly top-up, closes it the moment
the top-up is done, and keeps it up over the weekend. So **Hermes collects the history and the
daily EOD record outside the blackout** - on weekday evenings from 20:10 ET the EOD pass (a
frozen-first chain read per ticker, the day's quotes copied into `option_chain_snapshot`, the
earnings date, the retention prune), and the history (two years of bars + a year of IBKR's IV for a
new ticker, and the daily increments) whenever no top-up can be running, which on Hermes means the
weekend - and **during the US session the live updates come from members' connectors**. While the
Gateway is down by design the collector's state is `waiting` (no error: the page strip says
"Hermes: waiting · Gateway off by design" in grey, the tray shows a grey line); a real outage is
`error` (a red strip, an amber tray). Historical requests share IBKR's per-login pacing with the
top-up, so they wait until the supervisor's state file shows tonight's top-up done; chain quotes
never wait - a new ticker gets its chain read at once in the evening window, and a member's
connector can file its year of history meanwhile. Where a Gateway IS up during the session (the
laptop, a supervisor override) the session cycle runs: never-read first, then most-held and
stalest, skipping a ticker a member refreshed in the last 10 min, a new cycle at most every 10 min.

**The member connector 2.0 and its download.** The connector (`bridge/`, its own entry in
`bridge/README.md`) is a download on the page: `GET /options/connector/download` builds
`TradeHunter-IBKR-Connector-2.0.zip` in memory (`app/services/opt_connector_pkg.py`: the connector,
`th_ibkr.py`, the launcher, the installer, requirements and a plain README.txt). The installer
checks for / offers Python 3.12, installs `ib_insync`, registers the Start handler and opens the
connector's own settings page (`http://127.0.0.1:9224/`: TWS host, the port with its four presets,
client ID, market-data lines). `GET /options/connector` is the three-step help. The page probes the
connector's `/health` every 10 s: **green** connected (live / delayed data), **amber** running but
TWS not reachable (the tooltip says why), **red** not running (Download / Start). While it is green
and the tab is visible, the page loops `GET /options/data/next` (the member's stalest basket
ticker, leased for 60 s) -> the connector's `/chain2` -> `POST /options/data/contribute` (stored as
`source="member"` with the member's id), and once per ticker posts its year of history
(`/underlying` -> `POST /options/data/contribute_history`) while Hermes has not pulled it. The
collector and the connector read IBKR through ONE library, `bridge/th_ibkr.py`, so they cannot
disagree on how a chain is read.

**Rules v2 (`opt_rules.py`).** A shared block (stock price, 20-day stock volume, open interest,
option volume, bid/ask in $ and in %, monthly expiries only, quote age, best N per ticker) above the
chosen strategy's own block; every field has a plain label and a tooltip, bounds clamp with the
error listed; stored sparse in the existing `user_option_prefs` row (`schema: 2`; a v1 row is
migrated on read), so a later change to a default reaches everyone who never touched that field.
Ten strategies in the dropdown: buy call, buy put, bull call spread, bear put spread, LEAPS call,
diagonal call spread, bull put spread, bear call spread, iron condor, calendar spread. Decided at
build: **the earnings rule is per strategy** - `none_inside` (no report on or before the last
expiry) for every one-expiry trade, `allow` for the LEAPS (9-18 months always spans reports;
bought instead of the stock, it holds through them as the shares would), and a new `short_leg` (no
report before the SOLD leg's expiry) for the diagonal and the calendar, whose far leg is meant to
hold through a report; and **the debit-spread width defaults to 1.0-6.0 ATR** (bull call / bear
put) - the contract's 0.5-2.0 could never list a trade, because a bought delta of .60-.70 and a sold
.25-.35 at 30-60 days sit about 3 to 5.5 ATR apart on any stock. The LEAPS time-value cap is 25%
of the price for the same reason (10% could never pass).

**The screeners (`opt_screen.py`).** One strategy over the member's whole basket, pure functions over
the stored pool: stock filters -> expiry window (DTE, monthly only, the earnings rule) -> the
family's structures (pruned by the delta and ATR-width bands before legs are paired) -> leg filters
(a two-sided quote, open interest, option volume, bid/ask $ and %, quote age) -> family rules
(credit, debit, daily decay, time value, cost against the stock) -> score, the best N per ticker.
Each trade carries its legs (each with its own time, source and data type), the net at mids and at
bid/ask, max profit / loss per contract, breakevens, POP (risk-neutral lognormal), return on risk,
liquidity and its data age. Every removal counts against the FIRST rule that removed it - the "Why
so few?" funnel.

**The page.** `/options` (same menu key): a status strip (the connector pill, the Hermes line polled
every 60 s, Download connector, help); the basket on the left (kept and resizable; each ticker's
data-age dot and source; a new ticker reads "waiting for first read"); a **Strategy dropdown**
(remembered per browser, default bull put spread) with the **rules always visible** (changes apply
as you type); the **results - only the trades that pass every rule** - sortable by ticker, expiry,
credit / debit, max profit, max loss, RoR, POP, delta, IV rank, liquidity and data age. A row opens
the detail: the legs with each one's time and source, the payoff chart (at expiry + today, $ | R),
the breakevens, and **"Refresh these legs live"** through the member's connector. The data column
reads "12 min · Hermes live" / "2 min · Kui (live)"; a quote older than the member's limit never
appears, and one older than 60 min is amber in market hours. Nothing on the page places an order.

**Integration fixes in this release** (mismatches between the build parts): (1) the page test still
expected `/options/badge`, which the v1 removal rightly deleted together with its `base.html` poller
- the test now asserts both are gone; (2) the strip read the collector's new `waiting` state (which
writes `gateway_ok = False`) as a red "gateway down" all through the US session -
`options_page._collector_view` now shows it neutral grey, "Hermes: waiting · Gateway off by
design", with the reason and until-when in the tooltip, and the strip test covers it.

**Hermes (PowerShell):** `.\.venv\Scripts\python.exe -m pip install -r app\requirements.txt`
(`ib_insync`), `schtasks /Change /TN TST-Options-Nightly /DISABLE`, then
`powershell -ExecutionPolicy Bypass -File deploy\setup_options_collector_task.ps1 -StartNow` - and
re-run that last line after any pull that changes `opt_collector.py`, `th_ibkr.py` or
`options_collector.py` (DEPLOY.md section G). `app\.env`: `TST_IBKR_PORT` stays optional, the new
`TST_OPTIONS_COLLECTOR_CLIENT_ID` (89) and `TST_OPTIONS_MAX_LINES` (60) are optional, and
`TST_OPTIONS_SOURCE` / `_FALLBACK` / `TST_ALPACA_FEED` / `TST_IV_SEED_IBKR` / `TST_IBKR_PYTHON` are
gone (`.env.example` updated).

Tested at build (before the review below): **419 pass** (`py -m pytest tests -q`): `test_opt_screen.py` 107, `test_connector.py` 80,
`test_opt_store.py` 47, `test_opt_collector.py` 44 (including the Hermes tray line),
`test_th_ibkr.py` 39, `test_opt_rules.py` 21, `test_options_v2_page.py` 17, plus the kept
`test_payoff.py` 25, `test_option_store.py` 11 and `test_telegram_push.py` 28. Nothing in the suite
touches IBKR or the network: `th_ibkr` runs against a fake IB, the collector against a fake fetch
module and a fake clock (the blackout / starting / closed windows and the top-up gate included),
the connector against a stub `th_ibkr`, and the page through the real app on a fresh SQLite file
brought to head by the real migrations. Also checked: `py -c "import app.main"` is clean, `alembic
heads` is one head (`3b26d60468a0`), and no file in `app/` or `deploy/` imports a deleted module.
The connector was also run for real under Python 3.12 against a closed TWS port (see its entry).
**Not yet run against a live Gateway / TWS**: the first evening on Hermes after the deploy and the
first session with a member's pill green are the real checks - the strip should go "waiting" ->
"end-of-day pass" -> "EOD <day> done".

**Review before release (2026-10-09/10).** A six-lens review of the build made 36 findings (a few seen by two lenses); four fix
groups (data layer, screener + rules, IBKR side, page) fixed them and an integration pass made the
four agree. Every fix, with its reason, is listed in `OPTIONS_V2_DESIGN.md` §12 "Review fixes"
(R1-R30), and §2-§9 now match the code. In short: **shared data cannot be pushed around** - a
member's stock price is checked against IBKR's own reference (Hermes's spot, its newest quote's
price, or its last daily close) inside a ticker-relative band, max(15%, 4 x daily sigma x
sqrt(trading days + 1)), so it can no longer be walked step by step nor lock everyone out after a
real gap; a member's delayed data is filed 15 min back so it never replaces a newer live quote; a
posted mid is recomputed and implausible prices / weekend or far expiries / off-grid strikes are
dropped; quotes nobody refreshed for 7 days are pruned; member history goes through
`validate_history` and Hermes's own pull replaces member rows; first-time history counts as done
only when IBKR really returned it (20 bars and 20 IV points, or a young listing seen again on a
later day). **Big chains are read in chunks that fit** - a member's connector gets at most 6
expiries x 25 strikes a side per read (`next_for_member`), the connector stops at 150 s and returns
what it read by 135 s (`partial`), answers `busy` instead of an empty read, and the page waits 160 s;
a read that fails is reported (`POST /options/data/failed`) and the ticker backs off for 10 min,
doubling to 2 h, so the loop moves on; leases last 240 s and belong to one member. **The list
tells the truth** - quote age is market time (a Friday-close quote is still current on Saturday;
the tooltip adds the clock age, `data.wall_age_min`), the no-trade reason names "the last rule in
the way", the $0.50 bid/ask cap applies to the three premium-selling strategies only (it blocked
every LEAPS above ~$110), the list re-screens after any contribution (5 s debounce) and a refresh
swaps only the basket rows (inputs and sort survive). **The results are cheap** - only the
strategy's expiry window and young-enough quotes are loaded (`chain_view` windowed and cached), a
ticker that fails the stock filters is not loaded at all (about 4 s / 140 MB per request before).
**The connector is safer and clearer** - no-Origin cross-site requests do no work, loopback origins
are dev ports 8000-8099 only, market-data lines can no longer leak on a cancel, "contract does not
exist" is remembered 3 days, an old 1.x connector gets an orange "out of date" pill and a
browser-blocked one a "blocked by the browser" pill. **The collector's log stays small** - state
lines are throttled, ib_insync's connect / unknown-contract noise is filtered, and the collector now
writes and rotates its own log (`--log-file`, 5 MB x 5 files); the task runs python directly with it
instead of appending stdout with `>>`. Integration fixes: the connector's busy answer now carries
`"busy": true` (the contract between server, page and connector), and the log rotation above. Left
open (§12): the installer's `Unblock-File` covers every file in its folder and the zip has no
top-level folder; in a session the age clock is the wall clock, so Friday-evening quotes drop
under the 24 h default on a Monday until members' reads arrive. **Hermes:** after this pull re-run
`powershell -ExecutionPolicy Bypass -File deploy\setup_options_collector_task.ps1 -StartNow` - it
re-registers the task with `--log-file` as well as restarting the collector.

Tested (final, after the review): **482 pass** (`py -m pytest tests -q -p no:warnings`, ~2 min):
`test_opt_screen.py` 136, `test_connector.py` 90, `test_opt_store.py` 70, `test_opt_collector.py` 52,
`test_th_ibkr.py` 47, `test_options_v2_page.py` 31, `test_payoff.py` 25, `test_opt_rules.py` 23,
`test_option_store.py` 8. `py -c "import app.main"` is clean and `alembic heads` is one head
(`3b26d60468a0`).

### 2026-10-08 - v4.132: the Options card in two tabs, a volatility chart, plain words for term / skew / expected move, and WHY no strategy fits

User, 2026-10-08: *"i need to use tab to separate the contents - the chart will be the first tab, the
chart setup details put it in the same chart tab; another tab will be the option data and the dates.
The volatility i need it to be represented by chart whether I need to see the HV, IV and IV Rank. The
term structure i do not understand ... put / call skew, user do not know what does it means ... the
expected move how do you get it? ... all of the ticker find no strategy fits today."*

**Two tabs on the card** (`_options_card.html`; the picks - strikes, sizing, payoff, ticket - stay
below both): **Chart** = the price chart + "What the system read on the chart" (trend, EMAs, weekly,
structure, setup, volume, support, resistance, stop / target, price · ATR); **Options & dates** = the
new volatility chart + "What the options say" (IV, the stock's own movement, IV vs movement, IV rank,
IV percentile, the verdict, term structure, skew, expected move) + the dates (earnings, data read, the
evidence). `_options_read.html` renders either section by `read_section`; the chosen tab is
remembered per browser (`th.options.cardTab`), and the second tab's chart loads the first time it is
opened (`hx-trigger="optvol once"`).

**The volatility chart** (`GET /options/vol/<sym>` -> `_options_vol.html`; `services/option_vol.py`,
new): IV30 (amber) and the stock's own HV20 (teal) / HV60 (grey, dashed) on the left scale in percent;
the IV rank (blue) on the right scale 0-100 with the two rule lines the strategies read (sell spreads
from 30, iron condors from 50). The IV is every stored daily reading (`iv_daily` - the nightly's, the
screener copy, the IB seed, a TWS bootstrap); the rank is recomputed at every point with the ONE
formula (`option_metrics.iv_rank_pct`, a trailing 252-reading window), so the line shows how the
rank itself moved and why it is blank under 60 readings; HV is `option_metrics.hv` on a rolling
window of live daily closes (`prices.fetch_daily_ohlc`, two years - a live view fetches live). The
legend carries the latest of each with a plain tag ("what options are priced for" / "what the stock
actually did"), and a "How to read it" line explains the IV-above-HV gap and the rank lines. Follows
the page theme (redraws on the dark / light toggle). lightweight-charts is loaded on demand if this
tab is opened before the price chart.

**Plain words.** Every label in both sections now has a hover tooltip saying what the figure is, and
the three rows members did not understand say it in the note itself: *Term structure* reads "near 29%
· later 33% - options expiring in about a month cost less than those 2-3 months out - nothing
special is expected soon" (or "cost MORE ... the market expects news before then (earnings?)");
*Put / call skew* reads "puts +3.3 pts - puts (downside insurance) cost 3.3 volatility points more than
calls the same distance from price - the usual shape; traders pay up for protection" (or "calls +x pts
- unusual; the crowd is chasing upside"); *Expected move* reads "±$19.8 (8.3%) - over the next 30
days, one standard deviation, from the IV: 238.90 × 29% × √(30/365) ≈ 19.8 - about two days in three
the stock stays inside this band".

**Why no strategy fits.** "No strategy fits today" is never bare any more: it lists one line per
built strategy with its first failure ("Bull put spread: no support bounce on the chart today",
"Bear call spread: the trend is up, not down") and the unbuilt fits ("Bull call spread would fit
today, but is not in TradeHunter yet"), plus the sentence that an idea needs three things at once -
the trend, a fresh setup candle on the latest bar, and option prices that pay for it - and that most
days one is missing. (`options_page._no_fit_lines`; the chips' reasons already existed as hover
titles, which nobody saw.) The answer to the user's observation is in that list: with only the two
credit spreads built, each needs a setup candle on the latest bar AND a measured IV rank of 30 or
more; before v4.131's backfill every ticker's rank was provisional, and a bounce candle is a specific
day, so an empty board on most days is the design, not a fault.

Tested: `tests/test_option_vol.py` (new, 3: the rank at every point equals the metrics formula and
is blank under 60 readings, HV from the rolling closes and the open-session skip, the last-year
window and the latest values, a failed price fetch leaves the IV lines), `test_options_page.py` (+1:
the no-fit list on an earnings-blocked card and the volatility fragment; the card test now checks the
tabs, the two sections in their tabs, the plain-words rows and a tooltip) - **274 pass**. Verified
in the browser on the dev server with AMD (a year of IV history): the Chart tab with the price chart
and the chart facts, the Options & dates tab loading the volatility chart with four lines and the
rule lines, the tab remembered across cards, and the new wording on the three rows.

**Reviewed before the commit** (two lenses, each finding re-checked by a skeptic; five confirmed,
all fixed; 275 pass): the tab wiring moved out of the card into `options.html` as a delegated click
handler plus an apply-once step after every htmx settle and after a Live render - an inline script in
the card is inert on the Live path, which inserts the card with `outerHTML`, so the tabs would have
died after pressing Live; the volatility fragment releases its chart and its theme observer when it is
swapped out (`htmx:beforeCleanupElement`) or replaced by the next render (`window.__thVolDispose`),
instead of leaking one per ticker click; the route's soft-fail path (the series builder raising)
renders "The chart could not be built: ..." with the rows below, not a 500 (the legend reads every
figure with `.get`); `option_metrics._window` now always trims to 252 readings including today, so
the nightly's rank (which used to see 253 when today's row was not yet stored), the stored recompute
and the chart's rank agree (`test_chart_rank_equals_the_nightly_and_stored_rank`); the expected-move
note prints the price the figure was computed on (solved back from it) so its factors multiply out to
the printed result; and the legend names the dates its IV and HV figures are from.

### 2026-10-06 - v4.131: a new basket ticker gets ALL its data the first time (IV history backfill + an immediate read)

User: *"when a new ticker is added in the option basket, all the data backfill required to compute the
result need to be backfill in for the first time"* - after asking why a card's IV rank read "not yet ·
provisional - 1 of 60 days". The only accumulating input a card needs is the IV history behind the
rank (`iv_daily`: 20 readings for a percentile, 60 for a trusted rank, 252 for the full window);
everything else (bars, earnings, today's chain) is fetched live on every read. Before this release a
new ticker started at one reading and waited about three months; the Spread screener's own year of
nightly readings (`iv_history`, since 2026-09-13, plus anything `deploy/iv_seed_ibkr.py` seeded) sat
unused because the nightly only copied it with a `--backfill` flag the Hermes task never passed.

**What happens now when a ticker is added** (typed, pasted or imported; the NEW symbols only): the add
returns at once with the toast "NVDA added - reading its chain and IV history now", and a background
thread runs the **first-time read** (`app/services/option_backfill.py`, new):
1. **Copy** the screener's history for those symbols into `iv_daily` (`backfill_from_iv_history(symbols=...)`,
   insert-only, idempotent).
2. **Seed from IB Gateway** for whoever is still under 60 days: the existing seeder
   `deploy/iv_seed_ibkr.py` runs as a `py -3.12` subprocess (ib_insync cannot import on 3.14 and the
   web venv needs no IBKR package), only when a 1.5 s TCP probe finds something on the IB API port -
   a box without a Gateway skips it in milliseconds with the reason recorded. Switches:
   `TST_IV_SEED_IBKR=0` (off), `TST_IBKR_PORT` (default 7496 = TWS live; 7497 paper; 4001 / 4002
   Gateway), `TST_IBKR_PYTHON` (default `py -3.12`). The seed also lands in `iv_history`, so the
   Spread screen benefits too.
3. **Read** each symbol the way the Refresh button does (`option_nightly.refresh_symbol`: today's
   delayed Cboe chain -> metrics -> engines -> the house and the member's signal rows), Cboe-paced.
A `backfill` job row (`option_jobs`) records what landed when anything changed; today's rank is
recomputed from the full window and the symbol's signal rows go `stale_iv` so the next card read
recomputes the gauge (`option_store.rank_after_history`, extracted from the Live bootstrap).

**The nightly job does it too.** `run_nightly(backfill=True)` is now the default: step 1 runs the
same copy + seed for the whole universe before any chain is read, so the tickers already in baskets
get their history on the next night without re-registering `TST-Options-Nightly`. `--no-backfill`
skips it; `--backfill` is kept as a no-op for old scripts. The rank is computed by step 3's metrics,
so the nightly's backfill does not recompute separately.

**Visible on the page** (the dashboard-visibility rule): while a first-time read runs the basket row
pulses sky-blue and reads "reading...", the card says "Reading NVDA now: its IV history (...), today's
delayed chain and the strategy engines" and polls itself every 4 s until the read lands (a re-added
ticker with an old card shows a one-line note and polls every 6 s), and the status strip says
"reading N new tickers..." and re-polls every 10 s. When a read finishes the next card or strip
response carries `options:basket-changed`, so the basket row updates once. The strip also shows the
last backfill: "history 09:26 AM · +300 days · 2 short" with the job's full note as the tooltip
(including a seed error such as "cannot connect to IB", or "IB Gateway / TWS not reachable on
127.0.0.1:7496").

Routes: `_add_symbols` returns the `new` list (the import's JSON shape is unchanged - it pops the
key); `_first_read_in_background`, the `_first_reads` / `_first_reads_done` registry (per process,
20-minute expiry so a vanished thread never spins a card forever); `_card_context.reading`,
`_basket_context` items' `reading`; `_status_dict` adds `n_reading`, `reading_symbols`,
`backfill_note`, `backfill_when`, `backfill_rows`, `backfill_short`.

Tested: `tests/test_option_backfill.py` (new, 11: the copy + rank + stale marking + job row and its
note, idempotency, the seed off / skipped / run-for-the-short-only / failed paths, a missing
interpreter, the env switches, first_read's order / pacing / isolation), `test_option_nightly.py`
(+1: backfill on by default, scoped to the run, its job row closes before any chain is read;
`--no-backfill`), `test_options_page.py` (+3: an add starts the read for the new symbols only, the
in-flight states on card / basket / strip and the one-shot basket trigger, the strip's history line)
- **270 pass**. Verified in the browser on the dev server: 300 screener-style readings planted for
AMD, AMD added through the basket form -> "reading..." row, "Reading AMD now" card with the poll,
"reading 1 new ticker..." on the strip; ~8 s later the card had IV rank 67 on a full-year basis
(gauge SELL), the basket row "↗ 67", the strip "history 09:26 AM · +300 days", and the DB held the
`backfill` (300 rows) and `refresh` (6,092 chain rows) job rows; no Gateway on the laptop, so the
seed step was skipped with its reason recorded.

**Reviewed before the commit** by a four-lens adversarial panel (correctness, concurrency,
portability, UX; 16 findings, each re-checked by a skeptic). What it changed: the backfill job's
`source` is `hist+ibkr` / `iv_history` (the column is `String(12)`; Postgres enforces it, and
`job_runs.start` now truncates every caller); the IB port is **probed 4002, 4001, 7497, 7496 in turn**
when `TST_IBKR_PORT` is unset (Hermes runs the Gateway on 4002 - the earlier 7496 default would have
skipped the seed every night) and the skip reason names the ports tried; the interpreter is
**preflighted** (`import ib_insync, sqlalchemy, httpx, alembic, dotenv`: this app's own venv first -
`ib_insync` is now in `requirements.txt`, the venv is py -3.12 on Hermes - then `py -3.12`), so a box
that cannot run the seeder reports "unavailable" with the pip line instead of an error row every run;
one seed at a time per process (a lock) and **distinct IB client ids** (87 nightly, 88 web - recorded in
CLAUDE.md's table; the seeder gained `--client-id` and `--no-init`, so a basket add never runs the
Alembic upgrade under the live server, and `ib.RequestTimeout = 30` so a stalled farm cannot pin a
run); the seed's result is judged by the rows that actually landed (a symbol IB has no bars for reads
"no IB history for X", never "a year seeded", and is not retried for six hours); the seeder's output
is logged (warning on failure) so `/admin/log` shows why; `backfill_from_iv_history` commits **per
symbol** and survives a concurrent copy of the same days; `first_read` and the nightly recompute the
rank after the copy, so a chain read that then fails still leaves the stored rank consistent. On the
page: the "Reading now" card polls `GET /options/card/<sym>/reading` with `hx-swap="none"` - 204
while the read runs (the chart, the chip and the scroll position stay put), then once the finished
card retargeted into the pane; **a failed first read is said on the card** ("The first read of X
failed: ... Press Refresh to try again") and on the basket row ("read failed"), never a silent "No read
yet"; Refresh is disabled while a read is in flight and a Refresh request during one is turned away
with a note (no second concurrent read of the same symbol); the done markers are **per member**, so
another member's tab cannot drain them and leave the adder's basket row stuck on "reading..."; the
card's own "+ Add to basket" button now reloads the card into its "Reading now" state (the
basket-changed event carries the new symbols); the import toasts say "- reading them now"; the strip's
history item shows the date when the backfill is not today's, and falls back to the newest nightly's
step-1 summary (so a night where nothing could be copied still shows "+0 days · N short" with the probe
reason in the tooltip). Settings documented in `app/.env.example` and `DEPLOY.md`.

**On Hermes:** nothing to re-register. The deploy's `run_app.ps1` installs `ib_insync` into the venv
(requirements changed), and the seed finds the Gateway on 4002 by itself; if the Gateway is not up at
07:15 the step is skipped and the strip's history tooltip says which ports were tried.

### 2026-10-06 - v4.130: "What the system read" - the card's facts as one row each, not a paragraph

User: *"i need a separate panel for this and list down each of the data rather than in a long
paragraph, it is hard to read"*. The card's headline paragraph is replaced by a panel
(`_options_read.html`, included by `_options_card.html`) with one row per fact - the value, then a
short plain note - in three groups. **Chart:** trend with the EMA stack and its age, the three EMA
values, the weekly trend, swing structure, the setup found today with its level / touches / quality
(or "None - no bounce, rebound or breakout candle on the latest bar"), the bounce volume vs normal,
support, resistance, chart stop / target with the risk per share, price and ATR with "a normal day
moves about x%". **Options:** implied volatility, the stock's own movement over 20 / 60 sessions,
IV vs movement as a signed percent, IV rank with its basis and day count, IV percentile, term
structure front / back with what it means, put / call skew, the expected move in dollars and percent,
the premium verdict and why. **Dates:** earnings with days to go, when the data was read, and the
evidence lines. Every value comes straight from the stored signal (no new engine work, no schema
change); colours follow the house grammar (emerald good, amber caution, rose bad). The stored
one-sentence headline is kept as the panel's tooltip and remains what the basket row's tooltip and
the Telegram push say. Three columns on a laptop, stacked on a phone.

Tested: `tests/test_options_page.py` (20 pass) - the card test now checks a dozen of the panel's
rows by label and value and that the stored sentence still reaches the HTML as the tooltip.
Verified in the browser on the dev server with the nightly's DB (NVDA: provisional IV, no setup;
the rows read correctly and nothing else on the card moved).

### 2026-10-06 - v4.129: run the data job from the page, and refresh the whole basket

User: *"can user run it manually throught the interface?"* and *"i need a button that will refresh
the whole watchlist"*. Two buttons on the Options status strip (`_options_status.html`):

- **Refresh all (N)** - every member; re-reads today's delayed Cboe chain for EVERY basket ticker,
  one at a time (~2 s each) through the existing `POST /options/refresh/<sym>`, and rebuilds the
  basket when done. **Refresh stale (n)** stays, shown only when the stale set is smaller than the
  basket. (Before: only "Refresh all stale", and only while something was stale.)
- **Run the data job now** - administrators only; `POST /options/admin/run-nightly`
  (`options_page.py`) starts the FULL seven-step nightly (`option_nightly.run_nightly`: chains,
  metrics, engines per rule set, the Positions sweep, prune, Telegram push) in a background thread
  with its own session; the strip answers "Data job started" and re-polls itself every 10 s while
  `job_runs.running` is true, then shows the result like a scheduled run. A second press while one
  runs is refused with a notice. The scheduled task (`setup_options_nightly_task.ps1`) remains the
  one thing that needs Hermes, because a page cannot create a Windows scheduled task.

Tested: `tests/test_options_page.py` 20 passed - a member gets 403 on the admin route, an admin
starts it (the thread starter stubbed), the response carries the 10 s re-poll, the strip offers
"Refresh all (4)" with every ticker in its symbol list and no admin button for a member.

### 2026-10-06 - v4.128: the Options basket column is resizable, and sizes itself to the screen

User: *"the watchlist cannot be shown fully, i need the divider to be adjustible and the system
will auto apportion the screen size"* - on the live site with 30 tickers the 200 px basket column
squeezed every symbol to its first letter.

- **A drag handle** (`#optDivider`, `options.html`) now sits between the basket and the card on
  large screens: drag it to set the basket's width (210 px up to half the window); the width is
  remembered per browser (`localStorage th.options.basketW`); **double-click** the handle to go back
  to automatic. Hidden below the `lg` breakpoint, where the basket stacks above the card.
- **Automatic apportioning**: with no remembered width the basket takes 18% of the viewport,
  clamped to 220-360 px, and re-apportions on every window resize - so a narrower window never
  hides tickers. After a drag the page fires a `resize` so the chart re-measures its box.
- **The ticker column can no longer collapse** (`_options_basket.html`): the row grid's first
  column is `minmax(4.5rem, 1fr)` instead of `1fr`, so a symbol always has room before the trend,
  IV and idea columns take theirs.

Tested: `tests/test_options_page.py` 18 passed. Verified in the browser at 1400 px: the basket
opens at 252 px (18%) with no symbol clipped; a simulated drag to 372 px sticks and is stored;
double-click returns to 252 px and clears the stored value; the handle is `display: block` only at
`lg`; no console errors beyond the bridge refusing the dev origin.

### 2026-10-06 - v4.127: the Options page - step 1 of the Options module (credit spreads, the payoff chart, the nightly job)

User: *"ok replace the old option menu to the new one"*. Build step 1 of `OPTIONS_MODULE_DESIGN.md`
Part II: ONE page at **/options** (the "Options" item is back in the bar; IV Rank, Spread and
Positions stay reachable by URL until a later removal release) with a per-member **basket**, a
**ticker card** written overnight by the engines, the **payoff chart**, **My rules**, a **Positions**
tab and a **Telegram** opt-in. Nothing here places an order.

**What the member sees.** Left: the basket (typed / pasted / imported from My Watchlist, the IV Rank
list or scan, the TWS scanner, the spread screener, open positions; 60 max) - one row per ticker with
the trend arrow, the IV rank (amber = sell premium, teal = buy, `~62` dotted = not a full year of IV
history yet) and tonight's idea in a few words. Centre: the card - last price, ATR, earnings date, the
data's age (`as of Oct 5, 15:59 ET · delayed`), Refresh (Cboe, ~2 s) and Live (the member's TWS via
bridge 1.6, hidden on phones); the **headline sentence** ("Uptrend: EMA 20 above 50 above 200 for 2
days. No fresh setup today. IV 58% is close to the stock's own movement (56%) - provisional, 1 of 60
days of IV history."); the SELL / NEUTRAL / BUY gauge with its basis spelled out; the strategy chips
(recommended first, up to two near misses greyed with the reason, the rest behind "other
strategies"; an unbuilt strategy reads "· not available yet", never "step N"); "What has to happen";
the chart with EMA 20/50/200, the support and the strike lines; the strike table in *you collect /
you risk / chance of keeping it* words with the sizing line that always shows both figures ("2
contracts: about $242 if the stop fires, up to $1,580 (1.6% of your account) if the stock gaps past
it"); the payoff chart (expiry line, today's dashed line, both stops drawn, `$ | R`); the order
ticket for TWS and moomoo (no entry condition by default; the chart-stop exit is the one conditional
order it pushes, with "Trigger outside RTH: No" and the RTH sentence; moomoo closes the short leg
first); Track this. Bottom: My rules - five tabs (Shared · Credit spreads · Buy call/put · Iron
condor · Time spreads), every field with a one-line translation, house defaults, Reset, and the
Telegram handshake (chat id + the 6-digit code the bot sends).

**What runs without anyone present.** `deploy/options_nightly.py` as the Hermes task
`TST-Options-Nightly` (07:15 MYT, after the spread scan): for every basket ticker one Cboe chain
(all expiries, with greeks) -> `option_chain_snapshot`; HV20/60, IV30, IV per expiry, term ratio,
skew, IV rank / percentile from the accumulating `iv_daily`; the chart read ONCE (trend, setup via
the support-bounce detector, structure, earnings, the plan) -> the engines per distinct rule set ->
`option_signal`; the Positions sweep; prune; the Telegram push (guards: partial snapshot, provisional
IV, unknown earnings date, stale data; dedupe per symbol + strategy + expiry; five per message); the
job row behind the status strip ("job ✓ 07:22 AM · 5/5 tickers") and `/options/badge`.

**The engines** (`app/services/`, all pure, all ticker-relative, no LLM): `premium_gauge`
(verdict + four gates; a one-day IV history is "provisional" and the gates stay closed, so no
premium-selling idea can come off a one-day read), `chart_state`, `strategy_rules` (all ten
strategies as rows; only bull put and bear call are built in step 1), `strike_picker`
(credit verticals: enumerate, chart constraint, liquidity tiers, credit/(width-credit) x POP,
degenerate reasons), `option_sizing` (min of chart-stop, gap x2 and notional caps; 0 is an answer),
`order_ticket`, `option_exits` (50% / 20% / 21 DTE / delta 0.35-0.40 + the "earnings now inside"
row), `option_words` (every member sentence), `payoff` (expiry + T+0, breakevens, POP, both stops),
`option_engine` (the composer). Data: `option_data` (`ChainSource` with Cboe / Alpaca / bridge-payload
implementations behind `TST_OPTIONS_SOURCE`), `option_metrics`, `option_store`, `option_prefs`,
`opt_legs`, `opt_constants`, `clock`, `job_runs`, `telegram`, `telegram_push`, `option_nightly`.
Schema: migration `f4a5b6c7d8e9` (nine tables, chained off `e2f3a4b5c6d7`; open `option_spreads`
rows are copied into `option_trades`). Bridge 1.6 adds `/iv?series=1` (see `bridge/README.md`).

**Design method:** the module was designed by a four-designer / two-critic panel, reconciled under
one contract and verified field by field (2026-10-03/04 entries); built by two foundation agents,
four implementers on disjoint files and an integration pass; golden fixtures are captured from real
LRCX / ISRG chains (`tests/fixtures/options/`), never typed.

Tested: `py -m pytest tests -q` -> **246 passed** (`test_option_data`, `_prefs`, `_store`,
`_engines`, `_payoff`, `_nightly`, `_telegram_push`, `_options_page`; pytest is a dev-only
dependency, `requirements-dev.txt`); `alembic heads` = one head `f4a5b6c7d8e9`; upgrade / downgrade
/ upgrade clean on a fresh DB; `deploy\options_nightly.py NVDA LRCX MSFT KO ISRG -v --no-push`
against live Cboe: 5/5 ok, 13,014 chain rows, 5 signals, 17 s, and a same-day re-run leaves the
counts unchanged (job #2). Verified in the browser on a dev server with the nightly's DB: the
basket with five tickers and the job strip, the LRCX card (headline, gauge "provisional, 1 of 60
days", the LEAPS chip "not available yet", the honest "No strategy fits today" line, the chart),
the Positions tab's empty state, the rules drawer lazy-loading all five tabs with their translations
and the Telegram section; no console errors except the bridge refusing the dev origin (expected).
No ticker had a setup on the test night, so the strike table / payoff / ticket were exercised by the
page and engine tests on the captured fixtures rather than on screen. Two store tests written before
the engines existed were corrected (they now stub the lazy recompute).

### 2026-10-04 - Options module: full design reconciled (`OPTIONS_MODULE_DESIGN.md` Part II + `design/options/`) (design only, no code)

User: *"ok now we proceed with the full design?"* - and the ten open decisions were locked with the
recommended picks. A four-designer / two-critic panel drafted the buildable spec on 2026-10-03
(`design/options/part_A_data.md` data layer + nightly job, `part_B_engines.md` decision engines,
`part_C_chart_engines.md` trend lines / range / payoff, `part_D_ui.md` the page); the critics found
the parts contradicted each other where a member would be hurt (contracts sized two ways, three
positions stores, two payoff charts, three prefs schemas, three migrations off the same head). On
2026-10-04 one unified contract was written and four editors rewrote the parts against it; an
integrator then wrote **Part II** into `OPTIONS_MODULE_DESIGN.md`: the canonical contract (ONE
migration `f4a5b6c7d8e9` creating nine tables; `option_trades` + `option_trade_checks` as the one
positions store from step 1; `option_prefs.py` with seven blocks and a pick-relevant `prefs_hash`;
sizing = min(by chart stop, by max loss x GAP_MULT, by notional) with both figures always shown;
the order ticket with NO entry condition by default and the chart-stop exit as the one conditional
order; `option_signal` shapes; strategy keys; leg / pick / payoff / trend-line / range dicts; IV
units by source; Live never persisted; Telegram with per-member opt-in and guards; routes under
`verb/{symbol}`), the module map, the four-step build plan with tests and deploy notes, the
resolved decisions and the remaining risks. Integrator calls on the two critic disagreements:
generic positions store from step 1 (the alternative priced bear calls as puts); entry condition
off by default (an absent member's order must not fire on a gap through support). A name-level
consistency check (forbidden / required names across the five documents) passes; Part I's storage
table was aligned (`term_ratio`). A field-by-field verifier then found 55 contradictions between
Part II and the parts; thirteen integrator rulings and a second editor pass applied them and the
re-check verdict is "buildable as is". Golden fixtures are generated from real chain snapshots in
step 1, never typed; `e2f3a4b5c6d7` was verified to be the current Alembic head. Status: DESIGNED, nothing built; next = build step 1.

### 2026-10-03 - `OPTIONS_MODULE_DESIGN.md` (design only, no code)

User: *"can you put into .md file what we have discussed so far so you can remember across
machine"*. The whole Options-module discussion of 2026-10-03 written up so it resumes on any PC:
the vision in the user's words, the mindmap (basket / data / engines / UI / responsiveness),
what is automatic vs human (the system is the curator; the human approves and places the
order), the data sources ranked (Cboe delayed - exists; IBKR bridge - exists; Alpaca as the
contracted fallback), the storage tables and nightly cadence, the ten-strategy catalog the user
specified with the per-strategy greek rules and IV gates, the automatic trend-line engine, the
risk / reward payoff chart, the one-page UI layout that was mocked up, the exists-vs-new table,
a build order, and ten open decisions. Pointer added to `CLAUDE.md` (IN-PROGRESS DESIGN) so
every PC recalls it at session start. Status: DISCUSSION, not started.

### 2026-10-01 - v4.126: Macro, Company and the Options dropdown come off the nav

User: *"in the tradehunter, i want to disable the Company, macro, options"*. Same treatment as the
2026-09-15 removal of the Portfolio and Options menus (`app/menus.py`): the five keys - `macro`,
`company_analysis` and the Options dropdown's `ivscan` / `spreads` / `positions` - move from `MENUS`
to a new `OFF_NAV_KEYS` list that feeds `HIDDEN_KEYS`, so the bar now reads **Calendar · Sector &
Industry · Watchlist · Curated**. The pages are NOT deleted: they still answer at their URLs and
through in-page links (the chart's "Full company page", the Watchlist's Options tab, the calendar's
ticker links, the IV Rank page's "My positions"), and existing per-member grants still pass the
route guards (the keys stay in `ALL_KEYS`). The Positions exit-line badge in the nav goes with the
dropdown (it renders only for a `/portfolio` nav entry). The tuples are kept in the comment verbatim,
so restoring one is a cut-and-paste back into `MENUS`. `LABELS` still names the five keys so the
admin console's access list reads properly.

Verified: the rendered nav for an admin and for a member with no explicit grants shows the four
items and no Options dropdown; `/macro`, `/company-analysis`, `/ivscan`, `/spreads`, `/portfolio`
still return 200 by URL; `landing_for` still sends sign-ins to the Calendar.

### 2026-09-24 - v4.125: the support bounce counts the shelf, not just the spikes - and refuses fresh breakouts

Follow-up to v4.124 from the adversarial review it was owed (the two judge agents of the design
panel died on API overloads before shipping; re-run afterwards - a trader lens and an engineer lens,
each checking the SHIPPED `support_bounce.py` against the raw bars and against the three prototypes).
Both scored it 6.5-7.5 and agreed on the same defects, with evidence. What changed:

- **Touches were dominated by old resistance highs.** 641 of the 833 touches the module reported
  were "flip" (an old swing high), only 192 were support lows, and 234 of 345 bounces existed ONLY
  because of flips - which hold worse (10-session hold 40% vs 51% with a real support touch). Two
  causes: a 3-bar pivot test drops a SHELF (several sessions whose lows sit on the level while a spike
  a day away is deeper - WFC sat on 86.5 for 26 sessions and none counted, TGT's five lows at 131-133
  none), and the break rule was asymmetric (lows before a break were dropped, flips from before the
  same break kept). Now every bar whose low is within the zone and whose close did not fall through
  it is a touch candidate, not only the swings (the swings still SEED where levels are); each event
  must have arrived at the level (a low from >= 1 ATR above, a flip from >= 1 ATR below within 10
  bars) and left it; and invalidation / re-validation is the same for both kinds (a touch from before
  a lived-under spell counts again once price has closed back above the level). Result on the same
  16,000 candle-days: 623 lows / 295 flips, 29 all-flip bounces (was 224).
- **The wick test was a razor line at the cluster mean**, refusing real bounces by cents (CVX
  2025-10-01 by $0.02, WFC 2025-08-21 by $0.09; 33 bounces two or three prototypes agreed on). The
  test is now against the ZONE the touches span: the low no more than 0.25 ATR above the highest
  touch, no more than 0.5 ATR below the lowest, the close at or above the zone. Those now fire (CVX x9,
  WFC x4, TGT x4).
- **A flip counted as support after ONE close above it**, so the scan fired on 2-5-day-old breakouts
  (KO 2026-06-12, MA 2026-08-06 - both fell 2 ATR within days; 45 such bounces held 33%). Three gates
  on the 10 sessions before the pattern, all ATR-relative: at least 5 closes above the level
  (established), a high at least 1 ATR above it (price came DOWN to the level - a month sitting on it
  is not a bounce), and no close more than 0.5 ATR under it (a level broken and reclaimed last week is
  a reclaim, not a bounce off a held support - AXP 2026-07-28 had gapped 0.9 ATR through it two days
  before). Fresh-breakout bounces: 0 (was 45).
- **The chip says how many touches are R->S**: `support bounce 324.76 · x3 (2 R→S) · engulfing ·
  1.3x vol`. Levels are ranked by support touches first, then all touches, then distance. The setup
  dict carries `n_low` / `n_flip`.
- **"High volume" is now this ticker's own top 15%** of daily volume-to-20-day-mean ratios over the
  last year, with a 1.2x floor (design A's calibration, both judges' pick) - a fixed 1.5x fired on 4% of
  bounces and read the same for a name whose volume barely varies and a lumpy one. For an engulfing
  the larger of its two candles is read (the engulfed one is the one that tapped the level).
- Engineer's minors: tolerances are now multiples of the ATR as it stood BEFORE the bounce candle (a
  very wide pin bar was widening its own reach / pierce - probed: a 15-point range admitted a low a
  4-point range refused); a session under 25% run returns "not yet" (`None, None, projected`) instead
  of the raw partial ratio labelled projected; a None / missing price on ANY older bar and a NaN
  volume return None rather than raising or emitting `NaN` into JSON.

Harness (same 64 large caps x 250 sessions): 220 bounces (was 345), 184 of them with 2+ touches (was
201 of 345); the level held 10 sessions 48.6% (was 43.8%), 30 sessions 31.4% (was 28.1%). Still ~0.2
ms per ticker. Cases the judges named as good and the rewrite now refuses, each checked on the bars:
WFC 2026-08-03 (closed 1.2 ATR under the level five sessions earlier), LOW 2025-09-15 (had lived
1-2 ATR UNDER the level until six sessions earlier - a breakout retest), AXP 2026-07-28 (the gap),
NVDA 2026-06-09 (wick stopped 0.4 ATR short of the zone). Known and accepted: a pin bar followed by
an engulfing whose test low is the pin's reports the same bounce on both days (25 of 220) - on the
live page only today's candle is judged, so it reads as "still there", which it is.

Verified: the judges' own probe scripts re-run on the rewrite (flip / low mix, fresh-breakout count,
ATR self-inflation, reach / pierce / lookback / MIN_SEP boundaries to the cent and bar); my edge
probes (None / NaN volume, None or missing price on an old bar, session at 10% and 50%, zero-range
candle, non-numeric close) all None or the honest read; determinism; JSON-safe output. Live: the
2026-09-21 V and MA bounces still fire (V x4 with 2 R->S, MA x9 with 8 support touches - the July
shelf now counted), AAPL's flip-only near miss is gone; `/ivscan`, `/sector/chart?bounce=1`,
`/sector/basket`, `/curated` render.

### 2026-09-22 - v4.124: the support-bounce setup - a high-volume pin bar / engulfing candle at a horizontal support, for the bull put spread

User: *"in BPS I want to scan for setup which fulfill the following criteria: 1. EMA20 > EMA50 >
EMA200; 2. Bouncing off horizontal support, if the support coincide with daily EMA20 or EMA50 will
be added bonus; 3. if the daily support coincide with the weekly EMA20 or EMA50 is added advantage;
4. Bouncing off means bullish pin bar or bullish Engulfing candle (mark up bar) form at the support
level; 5. the horizontal support preferable with 2 and above previous touching point in the 1 year
... time frame; 6. The bouncing off candle record high volume so that the bouncing off has solid
participant the defend the support level. ... Next is the Option pair to trade BPS. I want IV Rank
above 30 trading with volume more than 200k and last price of the underlying above 50."*

**A new setup switch, "Support bounce" (`s1`)**, on the IV Rank page, Sector & Industry and the ETF
basket (the one shared `sym_conds` setting), in its own "Bounce" row like the weekly setup. All
three required: the daily EMA stack; the LATEST daily candle is a bullish pin bar (the app's rule)
or a bullish engulfing candle whose low tested a horizontal support with at least one previous touch
in the last year; and that candle traded on high volume for this ticker. A cyan chip leads the row -
`support bounce 365.23 · x3 · pin bar · 1.6x vol ≈ EMA50` - and the tooltip names every touch date.
A bounce that has everything but the volume is a NEAR MISS: a lighter cyan chip (`... light vol`),
listed, not qualified, so a setup can be watched while it forms. The switch starts ON (it costs no
extra fetch; the weekly setup stays OFF for its 10-year one).

**How a horizontal support is found** (`app/services/support_bounce.py`, new; pure arithmetic over
the live daily bars, every threshold a multiple of the ticker's own ATR(14) or of its own volume -
no dollars, no share counts):
- Touch candidates are the swing lows of the prior 252 sessions (tie-tolerant, so an equal-low double
  bottom keeps both) and the swing HIGHS an old resistance was made of, each a real reaction (price
  came at least 1 ATR into the point and left by 1 ATR within 10 bars); they end 5 bars before the
  bounce candle. Candidates within 0.35 ATR of each other are one level (a hand-drawn line has
  width); two candidates closer than 5 bars, or with no 1-ATR excursion away between them, are ONE
  touch; the last touch must be followed by a rally away before the bounce revisits the level.
- Invalidation: a level price then LIVED UNDER - three consecutive closes more than 0.5 ATR below
  it - is broken; that touch and every older support touch are dropped (one close under is a
  spring, still support). An old resistance counts only once price has closed back above it, and
  only as good as its latest breakout: this is the "R→S" (resistance turned support) touch, and the
  chart labels it so.
- The test: the bounce low (for an engulfing, the lower of its two lows - the engulfed candle is the
  one that tapped the level) got within 0.25 ATR of the level from above or speared at most 0.5 ATR
  through it, and the close held at or above it. Among levels the candle tested: most touches wins,
  then the nearest.
- "High volume" = at least 1.5x the mean of the 20 sessions before (roughly +1.5 sigma for a large
  cap's day-to-day scatter). "Coincides with" the daily EMA20/50 = within 0.4 ATR; the weekly
  EMA20/50 within 0.5 ATR. Bonuses on top of the setup's weight: +10 per touch past the first, +15
  for the daily EMA, +20 for the weekly EMA.
- **The user's "1 year 1 minute time frame"** is read as the 1-year DAILY chart: a year of 1-minute
  bars is not obtainable live (Yahoo caps 1-min at 7 days) and this is an operational view, which
  never reads parquet. If a 1-minute reading was really meant, say so - it would be a different tool.
- Bullish engulfing, which the app did not have (the user's "mark-up bar"): green candle, prior candle
  red or doji, open at or below the prior body's bottom AND close at or above its top - equal allowed
  (at two decimals an open exactly on the prior close is the norm) with a STRICTLY bigger body - and
  decisive: body at least half its own range and at least half an ATR.

**Design method.** Three independent prototypes were written to the same interface (pivot clusters;
bounce-anchored reaction counting; quality-scored levels with invalidation), run through a
walk-forward harness over 64 large caps x 250 sessions of live bars (~16,000 candle-days), and
inspected against the raw candles; the shipped module is a synthesis (tie-tolerant pivots with a
reaction requirement, ATR clustering, distinct-event and rally-away rules, lived-under invalidation
for both touch kinds, polarity flips). Sanity numbers from the harness (NOT a backtest - it only
asks "did the level then hold 10 / 30 sessions to within 0.5 ATR?"): with 2+ touches the level held
10 sessions 49% of the time vs 36% with one touch; with 2+ touches AND high volume, 70% (n=10) -
the direction the user's rules 5 and 6 expect. ~0.2 ms per ticker.

**The chart draws it** (user click on the ticker: `/sector/chart?symbol=X&bounce=1`, carried through
the D/W re-render): a solid cyan `Support` line at the level (`Support ≈ EMA50` when it coincides), a
circle under every counted touch (`touch 2/3`, `R→S 1/3`) and an arrow under the bounce candle
(`pin bar ×1.6 vol`). Read-only price line + markers, never a drawing, so the scanner's line cannot
land in the member's saved drawings. lightweight-charts v4 replaces ALL markers on every
`setMarkers`, so the structure pivots (HH/HL) and these are now merged into one sorted array
(`candleMarks`) - before, a second call would have wiped the first. On W a daily date is snapped to
the weekly candle that contains it.

**Volume is now in the live feed** (`services/prices.py`): each bar carries `volume` (Yahoo returns
it in the same response; the meta's `regularMarketVolume` fills the still-open session like the
price does), and the last bar carries `session_frac` (0..1, how much of the regular session had run
at `regularMarketTime`, from `currentTradingPeriod`) while its session is open - a bar holding
only a morning's volume must not be read as a light day. The bounce's volume is projected to a full
day from it once at least a quarter of the session has run; earlier the read is "not yet" (a near
miss saying so), never a verdict. `to_weekly` SUMS the days' volume (it copied the first day's dict,
which would have made a week's volume Monday's). The chart ignores the extra keys.

**The option-pair floors**: the price floor is now **50** (was 100) - `DEFAULT_CRITERIA`, the
`ScanIngest` default and the page's JS fallback. Every earlier scan saved the then-default 100 back
into `prefs.ivscan_criteria`, so a stored 100 is read as the old default and shown as 50; a member
who types something else keeps it. And the floors now apply on **My list** too - price and 20-day
average volume from the same live bars the setup was read from (`avg_vol20` on the setup dict) -
kept, faded and sorted below like a ticker under the IV-rank floor, with the reason in the row's
tooltip and a count in the header (`2 under price / volume floor`). The My-list bar gained the Price
and Volume inputs; `/ivscan/scan-universe` takes and saves them. (The v4.115 note that the floors
"do not apply" to a pre-listed name is superseded by today's statement of the option pair.)

Files: `app/services/support_bounce.py` (new), `app/services/ema_setup.py` (s1 key, labels, weight,
`sup` + `avg_vol20` on the setup, scoring + chips), `app/services/prices.py` (volume,
`session_frac`), `app/routes/ivscan.py` (price 50, list-mode floors), `app/routes/sector.py`
(`bounce=1` -> `_bounce_overlay`), `_price_chart.html` (BOUNCE overlay, merged markers),
`_sector_chart.html`, `_sector_conds.html` (Bounce row), `ivscan.html`, `_ivscan_list.html`,
`_sector_symbols.html`, `_sector_basket.html`, `_curated_list.html` (the `sup` / `supx` chip
colours), `base.html` (cyan-200 ink on the light theme).

Tested: the walk-forward harness above; edge probes (30-bar history, None volume, a still-open
session at 10% and 50%, a zero-range candle, a wick 3 ATR under the level, a close a cent under it,
non-numeric prices, tie / 1-cent-off engulfing opens) all return None or the honest read, never
raise. Verified in the browser (dev DB, 7 pre-listed tickers): the Bounce switch row, cyan chips on
MA and V (3 touches each, pin bar on the EMA50, light volume -> near miss), the V chart with the
`Support ≈ EMA50` line, `R→S 1/3`, `R→S 2/3`, `touch 3/3` and the `pin bar ×1.08 vol` marker, the
same on W, the Price / Volume boxes on My list, `/sector/chart` without `bounce=1` unchanged; no
console errors. `/curated`, `/sector/basket` and `/sector/symbols` render with the new key.

### 2026-09-20 - v4.123: the SL tag says how many ATRs away the stop is

User: *"in the setup the SL i need it to be shown whether is 1 ATR or if adjusted 0.x ATR"*. The SL
tag read `SL 170.25  -1R` - true of every stop by definition, so it said nothing. It now reads
`SL 82.83 · 1 ATR` for the stop the trade tool seeds and `SL 83.47 · 0.51 ATR` / `... 1.97 ATR`
once it has been dragged or typed (`atrMultiple()`: up to two decimals, trailing zeros dropped,
exactly "1 ATR" within +/-0.005; falls back to `-1R` when the chart has no ATR).

- The unit is THIS chart's latest DAILY ATR(14) - the number the tool sized the stop with and the
  legend shows (on W it is still the daily figure, see v4.119). A call made weeks ago therefore
  reads against today's volatility, not the day it was made; the editor's tooltip says so.
- The editor's summary line says the same thing from the same helper, so the two cannot disagree:
  `Long · risk 0.66/share = 0.51 ATR · 2.00R`.
- **Handles moved just OUTSIDE the box's right edge** (`tradeBox().hx`, shared by `paint()` and
  `corners()`). With a quantity on the Entry tag (v4.122) and an ATR multiple on the SL tag, the
  labels outgrew the 20-bar box and the grab circles sat on the end of the text
  (`SL 82.83 · 1 A●`). Outside, they cover nothing and are still where the hand goes.

Verified in the browser (KO): a new setup read "1 ATR" (stop distance / ATR = 1.000); dragging the
stop by its outside handle gave "0.51 ATR" on the tag and in the editor, PT following at 2.0R and
the quantity going 1542 -> 3028. Test drawing removed afterwards.

### 2026-09-20 - v4.122: drag the Entry, SL and PT on the chart - and "Save revision" wakes up when you do

User: *"in the chart i need to be able to move the Entry, SL and PT. move by entry will move the
whole setup. Move the SL will move the PT and the quantity. after moving the revise setup button
will be available to click."*

**Why it could not be done** (`_price_chart.html`) - two things, the first a bug:
- The grab handles were DRAWN at the right edge of the setup box but TESTED FOR at the right edge
  of the pane - left over from when the bands ran the full width (the box was shortened on
  2026-09-16). Clicking a circle therefore never grabbed it; the click fell through to the "body",
  which moved the level and re-seeded the stop. `tradeBox()` is now the ONE definition of the box,
  used by `paint()`, `corners()`, `hit()` and `hitPart()`.
- On the Curated page and on a Sector chart / pop-out of a curated ticker the setup was LOCKED
  (`chart_setup_locked`) - the user's own rule of 2026-09-10 ("the shaded line should be fixed and
  not movable by mouse"). Today's request reverses it, so the flag is gone. Its worry - a level
  nudged by accident while panning - is answered differently: **a setup is grabbed only ON one of
  its lines, never by its interior** (there is no 'body' part for a setup any more, so a pan across
  it cannot move it), and on those charts nothing a drag does is kept until "Save revision".

**What a drag does now**
- **Any of the three LINES can be grabbed, anywhere along it** inside the box (`hitPart` picks the
  nearest of SL / PT / Entry; the dashed level line counts as the entry). Cursor: `ns-resize`.
- **Entry -> the WHOLE SETUP moves**: level, entry, stop and target shift by the same amount, so
  risk per share, the R-multiple and the quantity are unchanged. (From 2026-09-08 a drag re-seeded
  the stop at 1xATR under the new entry. TYPING a new level in the editor still does that - there
  the level is being replaced and the risk starts over; a drag slides a finished setup.)
- **SL -> the PT rides along at the same R, and the QUANTITY changes** with the new risk per share.
  The quantity is now on the Entry tag (`Entry 180.50 · 195 sh`), because it is the number that
  moves while a stop is dragged and the editor may not be open to show it.
- **PT -> changes the R-multiple** (unchanged).
- **When a drag ends the editor opens beside it** (or just refreshes if already open), so the
  button is there to click: **⚑ Save revision** on a call's own setup, `⚑ Curate ...` on a new one.
- **Save revision is DISABLED until the levels differ** from what the call has on record (dragged
  or typed), with a tooltip saying so; a `data-busy` flag replaces `disabled` as the "request in
  flight" marker so the two states cannot be confused.

Verified with real mouse drags in the browser (NVDA call #1, Sector pop-out, the previously locked
chart): SL 170.25 -> 165.45 moved PT 205 -> 216.47 at the same 2.39R and quantity 195 -> 132,
editor opened, Save revision enabled; Entry drag moved entry / SL / PT by exactly +10.03 each with
risk 15.05, R 2.39 and quantity 132 unchanged; a fresh load showed Save revision disabled; a drag
through the box interior left the setup untouched and opened nothing; unsaved drags were discarded
on reload; Save revision wrote a `chart` revision of call #1 (same date, still one NVDA call).
Dev data restored afterwards.

### 2026-09-20 - v4.121: a separate WEEKLY SETUP - weekly pin bar at wEMA20/50 with the weekly trend stacked

User: *"in the sector and industry i want a separate setup for pin bar forming in the Weekly EMA 20
or EMA50 provided EMA20 > EMA50 > EMA200"*. The existing switches could not express it: `pin bar W`
(c7) is one ingredient, and the only trend test, `EMA 20>50>200` (c1), is the DAILY stack.

**`w1` "W setup"** (`services/ema_setup.py`) - not an eighth ingredient but a setup of its own, BOTH
halves required: WEEKLY EMA20 > EMA50 > EMA200, and the most recent weekly candle is a pin bar at
the weekly EMA20 or EMA50 (same hammer rule as c6/c7, latest candle only).
- **Stands alone.** It is judged on the weekly chart only, so a ticker that meets it qualifies by
  itself and is NOT subject to the daily "must" gate (a weekly hammer often prints while the daily
  stack is broken - that is the pullback). Weight 120, so it leads the list; its chip
  `W setup · pin bar wEMA20` (indigo, `wset`) leads the row and replaces the c7 chip for that
  candle. In the switch row it sits on its own line under a "Weekly" label, in its chip's colour.
- **History.** A weekly EMA200 is ~4 years of candles; the scan read 2. With w1 on (`needs_deep`)
  `setup_for(sym, deep=True)` reads ~10 years instead - ONE fetch, not an extra one: the daily
  conditions are computed on its last two years (`_last_two_years`, cut strictly after the two-year
  mark to match Yahoo's own "2y"; verified identical field-for-field on AAPL / JPM / KO / XOM).
  The weekly pin bar and the weekly setup read ONE weekly series, so they cannot disagree about the
  same candle, and it is the series the W chart draws. Cache is per (symbol, deep); a deep result
  also serves a shallow request. Cost measured: 61 tickers x 10y in 1.6 s cold; the 47-holding XLY
  basket re-ranked in 2.7 s.
- **Cannot be judged != passes.** Under `WEEKLY_200_MIN` (200) weekly candles `w_setup` is None,
  the condition is false, and `w_note` says why ("only 152 weekly candles ...").
- **Starts OFF** (`COND_DEFAULT["w1"] = False`): it changes what the scan downloads, so the member
  who wants it switches it on; saved with the other switches in `prefs.sym_conds`, so it applies on
  Sector & Industry (industry list AND ETF basket), Curated and IV Rank alike. Callers pass
  `deep=es.needs_deep(enabled)`: `routes/sector.py`, `services/etf_holdings.py`, `routes/curated.py`,
  `routes/ivscan.py`.
- New setup fields: `w_uptrend, w_setup, w_weeks, w_note, w_ema20, w_ema50, w_ema200`.

Also: **the ETF basket now fades every ticker that does not qualify**, like the industry list
(`_sector_basket.html`). It only faded tickers failing the daily "must", so a setup switched on as a
filter left all 47 holdings lit. Light-theme ink for the new indigo chip added to `base.html` in the
same change (the v4.112 lesson).

Tested: synthetic 10y series (stack + hammer -> hit; stack without hammer, hammer in a downtrend, 3y
history, long history not loaded -> no hit; daily gate bypassed only when the weekly setup is met).
Live, week of 2026-09-14: 39 of 61 large caps have the weekly stack; two print the setup - **AMZN**
(hammer at wEMA20 252.60) and **BLK** (at wEMA50 1061.79). In the browser: XLY basket with only
"must" + "W setup" on -> AMZN first with its chip, the other 46 holdings faded.

### 2026-09-19 - v4.120: a newly inserted setup is a NEW curated call, not a revision of the old one

User: *"if the existing setting is deleted and user insert a new setup, the system should record it
as new setup not revision"* (and earlier the same day: *"if i curate a new setup on saturday and it
has been curated before whether it will be a revision of the old curation?"* - it was).

**What was wrong.** The chart decided revision-vs-new by asking "does this TICKER have a call?",
never "is THIS SETUP the call?". Two paths produced a wrong revision:
- Watchlist / un-curated Sector chart: a setup is taken off the chart the moment it is curated (the
  ⚑ badge replaces it), so anything curated later was necessarily drawn afresh - and was still
  filed as a revision of the ticker's newest call.
- Sector chart / pop-out of a ticker that HAS a call (since 2026-09-15 it opens Curated-style with
  the call mounted as the setup): deleting that setup and inserting a new one was sent as a
  revision of the mounted call, because the page as a whole was "about" that row.
Either way the new idea was back-dated to the old call's `curated_on`, grouped into the old week
and judged from a day it was never made on.

**The rule now** (`_price_chart.html`):
- The setup the chart MOUNTS from a call carries that call's id (`seed.cid = CURATED_ROW`);
  `isTheCall(d)` is true only for it. A setup the member inserts with the ⚑ tool never has one.
- `curateSetup()` sends `row_id` (a revision) only when `isTheCall(d)`. Any other setup is sent
  without it -> a NEW call dated today, from any page, even a chart that is showing the old call.
- The editor's button is labelled per DRAWING: **⚑ Save revision** on the call's own setup;
  **⚑ Curate setup**, or **⚑ Curate as new call** when the ticker already has one, on an inserted
  setup - with a tooltip saying the earlier call "stays as it is and keeps being judged" and how to
  revise it instead.
- After a new call made from a chart that was showing the old one: the Curated page reloads pinned
  to the new row; a Sector chart / pop-out re-renders (`chart_refresh`) and now opens on the new
  call. `POST /curated/from-chart` returns the new call's `row_id` for that.
- `reanchorToCurated()` now moves only a stored setup whose entry / stop / target ARE the call's
  (`isCallsSetup`). It used to drag every stored setup to the call's date, which would mis-date a
  new, not-yet-curated idea on the next load.

This does not reopen the door the revision rule closed (re-dating a losing idea): the earlier call
is left exactly as it was, on its own date, still being judged - a second idea is a second row.

Verified in the browser on the dev DB (NVDA, call #1 of 2026-08-01, via the Sector pop-out): the
mounted setup's editor read "Save revision"; after Delete + a new ⚑ setup the editor read "Curate as
new call"; pressing it wrote call #4 dated 2026-09-19 with its own opening revision while #1 kept
its levels and its single revision; the window re-opened on #4. Test rows removed afterwards.

### 2026-09-19 - v4.119: the drawing tools work on the WEEKLY chart too

User: *"the sector and industry chart i do not see the tools already"*. v4.114 made W view-only (the
drawing layer was not mounted), and because the timeframe is remembered for EVERY chart, one look
at a weekly chart took the toolbar away on every page until D was pressed again. A trap, not a
feature. The tools are back on W - without giving up what made view-only the safe choice then.

**One language for a shape, on every timeframe.** A stored point is still `{daily date, offset in
DAILY bars, price}`, whichever timeframe it was drawn on, so a line drawn on W sits on the same
dates on D and nothing already saved changes meaning. On W the layer is handed the DAILY calendar
and translated only where it touches the chart's time axis.

- `routes/matp.py` - `/matp/<sym>/prices?tf=W` also returns `daily: {times, tail}`: the daily dates
  the weekly candles were built from, and the last 260 daily bars (for the daily ATR and last
  close). Same cached fetch as the weekly bars - no extra Yahoo call.
- `_price_chart.html` `weeklyAxis(weekBars, dayTimes)` - daily bar position <-> weekly chart
  position. A weekly candle's slot is split evenly among that week's sessions (Monday left, Friday
  right; 4 in a holiday week); the week in progress counts as 5, and the future continues at 5
  sessions per slot, the "weekdays" rule the editor's dates and the whitespace tail already use.
  Property-tested in Node on 10 years of real bars (522 weeks, 96 of them 4-session, plus an
  in-progress week with 2): exact round trips, strictly increasing, continuous at every boundary.
- `setupDrawing(..., axis)` - `bars` are always DAILY there now. Its seven touch points with the
  time axis go through two helpers, `c2l` / `l2c`; nothing else in the 1,500-line layer changed.
  The trade tool therefore still anchors on the last DAILY bar, runs 20 daily bars wide, and sizes
  its stop from the **daily** ATR - the on-chart tag on W reads "Weekly ATR (14) = 2.73 · daily
  1.30 (sizes ⚑ stops)" so the two numbers cannot be confused. `zoomToSetup` frames ~45 weekly
  candles on W.
- **Two lightweight-charts quirks found on the way** (both now handled in the helpers):
  `logicalToCoordinate()` returns **0 for a non-integer index** (measured 417 -> 0.06 px, 505.6 ->
  0) - on W nearly every daily position is fractional, so `l2c` interpolates between the two whole
  positions (exact: the scale is linear). This also fixes any D point with a fractional offset.
  And `coordinateToLogical()` **snaps to a whole candle** - fine on D, but a week on W, so every
  click became that week's Wednesday; `c2l` recovers the position inside the candle and snaps to
  the nearest DAILY bar, i.e. the same rule as D.
- The "weekly · view only" note survives only as a fallback, shown if `daily` did not arrive.
  `window.__thSetup()` gained `weekly, axis, atr, xOf, toPoint, idxOfTime, nBars`;
  `__chartInfo()` gained `barSpacing, xOfTime(t)`.

Verified in the browser (KO, pop-out window, then cleaned up): a trend line stored as
2026-06-01 -> 2026-09-17 renders on W with Monday at -0.40 of its weekly candle, Wednesday at 0,
Friday at +0.40, and a point 10 bars ahead 2.40 slots right of the last candle; pixel -> date ->
pixel is exact for every weekday, a holiday week and the future. The ⚑ tool clicked ON W produced a
setup anchored 2026-09-18, stop distance 1.297 = the daily ATR (weekly was 2.73), saved to the
server; switched to D, all three shapes sat exactly on their daily candles with identical levels.

### 2026-09-19 - v4.118: the chart's framing now STICKS - the latest candle is never left jammed on the right edge

User: *"can you check all the chart when loaded the latest candle is shown"*. Checked every page
that hosts `_price_chart.html`, in D and W, against the source's own latest bar (Yahoo: daily
2026-09-18, weekly = week of 2026-09-14, close = Friday's).

**Data: correct everywhere.** The newest bar in the chart equalled the source's newest bar on every
host and both timeframes - nothing is a day behind.

**Framing: one real bug.** The chart frames itself with a single `setVisibleLogicalRange()` right
after the prices arrive. That call is silently lost when the chart has NO WIDTH at that moment -
and a chart built inside a hidden tab has none. On the **Company page the chart is always built
inside the hidden "Chart" tab**; revealing it showed the whole 2 years squeezed together ("6M" lit
but ignored) with the newest candles pressed against the right edge, partly under the price label.
Same exposure for a Sector chart requested while "Relative Rotation" is the showing tab, and for
any tab the browser is not painting when the prices land. Reproduced on the committed template,
gone with this change.

- `frameTo(chart, host, from, to)` - the ONE way the chart is framed now (`showRange` and
  `zoomToSetup` both call it). It re-applies the range on a few timers and on every container
  resize (a ResizeObserver fires exactly when a hidden tab is revealed) until the chart REPORTS
  that range, then stops for good. It also stops the moment the member pans / zooms / touches the
  chart - their view wins - and a zoom button or a newly placed setup sets a fresh target.
- `#priceChart.__chartInfo()` - a read-only inspection handle (like `window.__thSetup`):
  `{symbol, tf, bars, firstBar, lastBar, lastClose, visibleFrom, visibleTo, lastVisible}`, so "is
  the latest candle shown?" can be checked from the console instead of eyeballed.

Verified in the browser (local harness, painting forced before each reading): Sector pane (XLF, V;
also built-while-hidden then revealed), Watchlist pane + its server-rendered first chart, MATP
detail, Sector pop-out window (frames the stored setup: last 45 bars + room), Company (hidden tab
-> reveal), Curated (setup framing), Portfolio, IV Rank - all D and W where applicable, every one
`lastVisible = true` with the range equal to its target. Not exercised: Studies and Spreads (no
rows in the dev DB) - same partial, visible container.

*Testing note for next time:* lightweight-charts applies a range on the next ANIMATION FRAME. The
desktop app's embedded browser pane runs at 0-2 fps while scripts execute, so
`getVisibleLogicalRange()` reads stale until something forces a paint - take a screenshot first.
That cost a false alarm here (three pages "stuck" at the library default that were simply unpainted).

### 2026-09-19 - v4.117: bull put spread - the bid/ask rule is the playbook's BAND, $0.40-0.50

User: *"bid ask spread should not be more than 0.40 to 0.50"* - the playbook's own wording
("bid/ask on each leg <= $0.40-0.50"). Only the top of that band existed (`MAX_LEG_SPREAD = 0.50`),
so a leg quoted $0.49 wide was graded exactly like one quoted $0.05 wide, and could be row 1.

`services/bull_put.py` - `IDEAL_LEG_SPREAD = 0.40` beside `MAX_LEG_SPREAD = 0.50`; each pair gets a
`ba_tier` from its WIDER leg (and `ba_widest`):

| Wider leg | Tier | Effect |
|---|---|---|
| <= $0.40 | `clean` | nothing to say |
| $0.40-0.50 | `limit` | **allowed** (it is inside the band) but flagged "bid/ask at the limit", and ranked below clean pairs |
| > $0.50 | `wide` | blocks, as before |

- Sort order is now: liquid -> short delta in band -> **clean before limit** -> credit/width. The
  delta band still outranks the bid/ask tier (it is a playbook rule; the tier only orders pairs
  that are both allowed).
- The check reads `Bid/ask <= $0.40-0.50 per leg`; at the limit it still PASSES and adds "work the
  order at the mid and do not chase it". No bid/ask at all (market closed) = no tier; the existing
  "Live bid/ask" warning covers it.
- `_options_analysis.html`: the pair table's Bid/ask cell is slate / **amber** (limit) / **rose**
  (wide) with a tooltip, and every strike's Bid/Ask in the put-side chain is coloured the same way
  with its width in the tooltip - so a wide strike is visible before it is ever part of a pair.

Tested on synthetic chains: boundaries 0.40 clean / 0.41 limit / 0.50 limit / 0.51 wide; a 0.45
long leg keeps its pair allowed but hands row 1 to a clean pair; an all-0.46 chain passes with the
advice; all-0.56 blocks; the v4.116 open-interest tests still pass. Rendered through
`/options/<sym>/analyze`.

### 2026-09-19 - v4.116: bull put spread - open interest and volume decide "liquid", not just the bid/ask

User: *"when select option trade, we need the open interest and volume so that it is liquid
enough, how do we ensure that?"* Until now "liquid" meant ONE thing: bid/ask <= $0.50 per leg
(the only liquidity rule the playbook states). The chain rows had an `oi` field that was always
empty (the bridge never asked TWS for it - see `bridge/README.md`, 1.4) and a `volume` the rules
never read. A tight quote on a strike nobody holds is a market maker's indicative price: it fills
one contract, and there is no one to trade with when the spread must be closed or rolled.

`services/bull_put.py` - three measurements per leg now, and the playbook is NOT the source of the
new two, so they are named defaults (`MIN_OPEN_INTEREST`, `OI_PER_CONTRACT`, `MIN_LEG_VOLUME`),
each overridable per call to `select()` / `rank_pairs()`:

| Measure | Rule | Fails -> |
|---|---|---|
| Bid/ask (playbook) | <= $0.50 on each leg | blocks |
| **Open interest** | each leg >= 500 **and** >= 10x the contracts being sold (never more than a tenth of what is open - `oi_needed()`) | **blocks** |
| **Day volume** | each leg traded >= 20 contracts today | warns only |

- Volume only WARNS on purpose: it is ~0 on every strike in the first minutes of a session and
  absent on a delayed feed, so it cannot be allowed to veto a pair that open interest clears.
- **Unknown is not thin.** A leg whose OI was not reported (old bridge, a feed without it) makes
  the check a non-blocking warning that says so and tells the member to read the OI column in
  TWS; only a KNOWN-thin leg blocks. Junk from the browser counts as unknown (`_count`).
- `rank_pairs()`: `liquid` = bid/ask OK **and** open interest not known-thin, and it is still the
  first sort key - so a pair on a thin strike sinks under every liquid pair and can no longer be
  row 1 / the recommendation. `why` says which: "bid/ask too wide", "open interest too thin",
  "barely traded today". Rows carry `short_oi/long_oi/oi_needed/oi_ok`, `short_volume/
  long_volume/vol_ok`, `ba_ok`; the candidate carries the four figures too.
- `_options_analysis.html`: **OI** and **Vol** columns (short / long) in the "Which legs" table -
  red OI = too thin, amber Vol = barely traded, grey dash = not reported - and an **OI** column in
  the put-side chain table (under 500 in rose), so every strike's depth is visible, not only the
  recommended pair's.

Tested on synthetic chains (the module is pure): deep chain passes; a thin long leg drops the
best-ratio pair out of row 1; an all-thin chain blocks with the numbers in the message; unknown
OI warns only; a 5M account's 1,162 contracts raise the need to 11,620; low volume warns only;
junk -> unknown. Rendered through the real `/options/<sym>/analyze` route. **Not yet seen with a
live TWS** - the first run after restarting the bridge is the real check that tick 101 arrives
on the member's data subscription.

### 2026-09-19 - v4.115: Options > IV Rank scans a PRE-LISTED set of tickers ("My list")

User: *"currently in the option we are scanning the whole market with IV Rank. I need the system
to be able to present a list of tickers where I will only scan the IV and setup within these
prelisted tickers."* Until now the only source was the member's TWS High-IV-Rank scanner over all
US stocks, and every scan replaced the list - there was no list of the member's own.

- **Source switch** on `/ivscan`: **My list | Whole market**, remembered per member
  (`prefs.ivscan_mode`; never chosen = "list" once a universe exists, else "market", so nobody's
  page changes until they add tickers). Whole market is the TWS scanner, unchanged.
- **My list** - the member pre-lists tickers (`prefs.ivscan_universe`): an editor that takes
  commas / spaces / new lines, cleans, de-duplicates and caps at 100 (IBKR paces the IV reads),
  plus **+ My Watchlist** to fold the starred tickers in. Saving scans straight away.
  **Scan my list** loads exactly those tickers (`POST /ivscan/scan-universe`), grades each against
  the setup switches server-side (live daily bars - needs no TWS), then the page reads each one's
  IV rank from the member's TWS through the bridge's `/iv`, as before. No market scanner runs and
  the price / volume floors do not apply - the member chose the names.
- **The IV-rank floor is applied by the app on My list** (TWS is not pre-filtering): a ticker whose
  rank has been read and is under the floor stays on the list but is faded, its figure turns rose,
  and it sorts below the rest in every sort order. Unread IV is "unknown", never "low". The stats
  line reads `N pre-listed · N at IV rank >= 30 · N qualify` (qualify = setup AND floor). The list
  re-sorts itself once the IV reads finish, since the floor cannot be judged before TWS answers.
- **Bridge down is a first-class outcome here**, because grading does not need it: the IV fill now
  stops at the first unreachable-bridge failure instead of timing out once per ticker, and says
  the tickers are listed and graded but IV is unread, with how to start the bridge.
- `routes/ivscan.py`: `_clean_symbols`, `_universe`, `_mode`, `_replace_items` (shared with the
  market ingest, which now also records mode = market), `POST /ivscan/mode`, `/universe`,
  `/scan-universe`. **No schema change**: the universe and the mode live in `User.prefs` (portable
  JSON), and both sources fill the same `iv_scan_items` rows - so the chart and the bull-put-spread
  tab do not care which produced the list, and a market scan can never wipe the universe.

Verified in the browser against the real app (local harness, no TWS): default unchanged for a
member with no list; switch -> paste `aapl, msft nvda\namzn; AAPL, $$bad, KO, JPM` -> 6 kept,
graded, bridge-down message after ONE failed read; simulated IV readings -> KO (12) faded and sunk,
"2 at IV rank >= 30 · 4 qualify"; market <-> list round trip keeps the universe; no console errors.

### 2026-09-19 - v4.114: the chart has a D / W switch - weekly candles on every chart

User: *"in the chart i need to be able to view the weekly chart"* (the follow-on to the weekly
pin-bar condition: a `pin bar W` chip is only useful if the weekly candle can be looked at).

- **`_price_chart.html`** - a `D` / `W` pair left of the zoom buttons. The choice is remembered
  per browser (`localStorage th.chart.tf`) and applies to EVERY chart, like a TradingView
  timeframe: pick W and the next ticker you click opens weekly too. On W the script asks
  `/matp/<sym>/prices?tf=W`, the zoom buttons become **1Y / 2Y / 5Y / 10Y** (default 2Y, about
  as many candles as 6M of dailies), EMA20/50/200 and ATR(14) are computed from the weekly
  candles (the on-chart tag reads "Weekly ATR"), the structure chip reads `W · ...` because the
  verdict and its swing markers now come from weekly candles, and the future-date whitespace
  tail (next earnings, spread expiry) steps by weeks instead of weekdays.
- **Switching re-renders the chart through the page's `chart_refresh` recipe** (HTMX pane) or a
  reload (full page / pop-out) - the mechanism a finished MATP run already uses - so a weekly
  chart is built by the same code path as a fresh daily one: nothing half torn down, no
  listener attached twice. `_portfolio_chart.html` and `_spreads_chart.html` gained a
  `chart_refresh` so the switch re-renders their pane instead of reloading the page and losing
  the selected row (their Run-MATP button now re-renders the pane on completion too).
- **Weekly is VIEW-ONLY.** The drawing layer is not mounted on W: every stored point is
  {daily date, offset in DAILY bars, price} and the trade tool sizes its stop from the daily
  ATR, so on weekly bars shapes would land a bar out, a setup would be sized ~2x too wide, and
  the first drag would save weekly coordinates over the member's daily drawings. A
  "weekly · view only" note beside the switch says so. Levels that are FACTS still draw on W:
  MATP / MBP, curator S / R, a spread's strikes + expiry, and a curated call's Entry / SL / PT
  (as static lines on the Curated page, where D mounts them as the editable setup).
- **`services/prices.py`** - `to_weekly()` (ISO-week resample; bar `time` = the week's first
  session, the last bar is the week in progress) and `fetch_weekly_ohlc()` = 10y of LIVE daily
  bars resampled, rather than Yahoo's 1wk interval, so the null-close fix in `_fetch` covers
  weekly too and the weekly EMA200 has room. Same week grouping as `ema_setup.to_weekly`, so
  the chart and the `pin bar W` condition look at the same candles.
- **`routes/matp.py`** - `/matp/<sym>/prices` takes `tf=W`; the structure is classified from
  the weekly rows and the response carries `tf`.

Live source as always (Yahoo) - an operational view, never parquet. Verified in the browser
against the real app: D -> W -> 10Y -> D on a full page (`/matp/AAPL`) and in an HTMX pane
(Sector), the W choice carrying over to another ticker, no console errors.

### 2026-09-19 - v4.113: pin bar D / W look at the most recent candle only

User: *"the pin bar d or w i want it to the last recent candle"*. v4.111 also accepted the bar
BEFORE the latest one (`PIN_BARS = 2`, chip suffix `-1`), which listed hammers that were
already a session / a week old - VRTX showed `pin bar D EMA50 -1` in the XLV basket.
`services/ema_setup.py`: `PIN_BARS = 1`, so c6 reads only the latest daily candle and c7 only
the latest weekly candle (this week's, in progress until Friday's close). The `-1` chip variant
is gone; the tooltip now names the candle ("candle of 2026-09-18" / "week starting
2026-09-14") instead of saying "still forming", which was wrong on a weekend. The v4.111 entry
below describes the two-bar behaviour this replaces.

### 2026-09-19 - v4.112: the pin-bar chip is readable in the light theme

User (screenshot of the XLV basket): *"the wording in the pink tag cannot be read"*. v4.111's
`pin` chip is `bg-fuchsia-500/20 text-fuchsia-200` - pale pink text on a pale pink pill once
the page is white. Same trap as the green pills on 2026-09-13: the light theme in `base.html`
remaps each pale `-200/-300` text utility to a dark ink, and fuchsia had no entry. Added
`.text-fuchsia-200, .text-fuchsia-300 { color:#a21caf }` inside the `html.light` block (about
4.9:1 on the pill). Dark theme unchanged. **Rule of thumb: a new chip colour needs its
`html.light` text mapping in `base.html` in the same change.**

### 2026-09-19 - v4.111: two pin-bar setup conditions - daily and weekly hammer at EMA20 / EMA50

User: *"in the sector ticker panel, i need another filter that will filter pin bar (bullish
hammer) forming in daily EMA20 EMA50. another one is for weekly EMA20 EMA50"*.

Two new switchable conditions in the shared Setup row (`_sector_conds.html`), next to c1-c5:

- **c6 `pin bar D`** - the latest DAILY bar, or the one before, is a bullish hammer whose tail
  tested the daily EMA20 (else EMA50) and whose close held at or above it.
- **c7 `pin bar W`** - the same on WEEKLY bars against the WEEKLY EMA20 / EMA50. Weekly bars
  are resampled from the same live 2y daily fetch by ISO week (`to_weekly`), so it costs no
  extra Yahoo call; the last weekly bar is the week in progress. Needs 60+ weeks of history.

`services/ema_setup.py`:
- `is_pin_bar()` - lower wick >= 60% of the bar's range, upper wick <= 20%, lower wick >= 2x the
  body. `pin_at_ema()` - "at the EMA" = the low reached it (it may stop up to 25% of the bar's
  range short) and the close is at or above it. Every threshold is a fraction of the bar's OWN
  range - no dollar / percent constants - so it reads the same on a $5 and a $500 ticker
  (CLAUDE.md normalisation rule). Checked on real bars: 1-8 daily hits per ticker-year across
  ten large caps, i.e. selective, not noise.
- "Forming" = the latest bar, still in progress during the session / the week. The previous bar
  counts too (`PIN_BARS = 2`) because the hammer that COMPLETED yesterday / last week is the one
  acted on next; the chip says which (`pin bar D EMA20` vs `pin bar D EMA20 -1`) and its tooltip
  gives the bar's date and tail size.
- Weights c6 35 / c7 40 (a rejection candle at the average outranks mere proximity; weekly is
  rarer). Both default ON; members with saved `sym_conds` prefs pick them up as ON through
  `clean_enabled`. To see ONLY pin bars, switch the other conditions off - everything that does
  not qualify fades, as before.
- `COND_KEYS` drives every consumer, so the two conditions also appear in the ETF basket, the
  curated list and the IV Rank watchlist with no route change. New chip kind `pin` (fuchsia) in
  `_sector_symbols.html`, `_sector_basket.html`, `_curated_list.html`, `_ivscan_list.html`.

Source stays LIVE daily bars (Yahoo), never parquet - this is a "now" view.

### 2026-09-18 - v4.110: bull put spread - which legs to sell/buy, and Positions back in the menu

User (two playbook slides, "Steps to Sell Put Spread (Bull)" and "Trade and Risk
Management"): *"i need the app to be able to recommend to me which strike leg is good"* and
*"if I am in the position i need to know if my position need to be managed"*.

Both slides were already mechanised (`services/bull_put.py`: `select` for entry, `monitor`
for open positions, the daily sweep and the nav badge) but neither was reachable from the new
IV Rank watchlist, and the Positions page had been off the menu since 2026-09-15.

**Which legs** (`services/bull_put.py`):
- `rank_pairs()` lists EVERY pair the rules allow in the expiry - each put with delta
  0.20-0.25 as the short (or the 2 nearest when none is in band), long 1 and 2 strikes below -
  priced at the mid, best first. Order = the playbook's own priorities: both legs inside the
  $0.50 bid/ask limit, then delta in band, then credit as a share of the width. Each row
  carries credit, credit/width, max loss, breakeven, room below the price, bid/ask, contracts
  by "20% of max loss < 2% of NLV", and a `why` ("most credit per $ of width", "most room
  below the price", "smallest max loss", or what disqualifies it).
- `select()` now takes its recommended pair from row 1 of that table, so the "Sell ..." card
  and the table can never disagree. New non-blocking checks: **Neutral / bullish chart** (slide
  step 1; `routes/options.py::_trend` from the daily EMAs - bullish = EMA20>50>200, neutral =
  close above EMA50 and EMA200) and **Live bid/ask** (outside market hours TWS has no quotes
  and the credit comes from last-trade prices - say so). The card also shows how far the short
  strike sits below the price and whether it is under EMA50 / EMA200.
- `_options_analysis.html`: the "Which legs" table with a **Use** button per row that refills
  the Track form (one delegated listener in `_options_tab.html`, because the panel arrives via
  innerHTML and inline scripts would not run). A puts-only chain table for the put-side view
  marks the sell / buy strikes and the delta band.
- "Track this trade" (`POST /options/track`) now also files both leg prices, both entry
  deltas and the entry IV - the same `OptionSpread` row the Positions page grades daily.

**Options > IV Rank** (`ivscan.html`): the right pane is now **Chart | Bull put spread**. The
spread tab loads `/options/<sym>?side=put` for the selected ticker, only when opened (a cold
chain is ~40 s and costs market-data lines); while it is showing, the row's chart request is
held back so no chart is drawn into a hidden box. Needs bridge 1.3 for the put-side chain
(`bridge/README.md`); an older bridge still answers with the symmetric chain.

**Positions is back** (`app/menus.py`, `base.html`): `/portfolio` is the third entry of the
Options dropdown. It already grades every open spread against the management slide - short
delta past the line, loss at 20% of max loss, ROLL with more than 30 days left else CLOSE,
plus the 50% profit and 21-day lines - daily, with the alert. The delta line is the member's
own setting (default 0.30, stricter than the slide's 0.35-0.40; change it on the page). The
exit-line badge now rides on the Options dropdown itself, since a count behind a closed menu
is a count nobody sees.

Verified: synthetic chain (illiquid strike skipped, candidate == row 1); then through the app
with a REAL put-side META chain captured from TWS - analyze 200, 6 ranked pairs, earnings
gate correctly failed (earnings 10-28 inside the 10-30 expiry), Track filed the row with leg
prices and deltas, it appears on `/portfolio`, nav shows Positions with exactly one badge
element. NOT verified in a browser: the tab switching and the Use button (scripts
syntax-checked only).

### 2026-09-18 - v4.109: IBKR bridge 1.2 - a restart now really replaces the running bridge

User (screenshot of Options > IV Rank after restarting the bridge): the page still said the
bridge was "an older version without the scanner". Cause and fix are in the bridge, see
`bridge/README.md` (bridge 1.2): on Windows several bridge copies could listen on port 9224
at once and the oldest answered everything. No app code changed; the version moves so the
release is traceable.

### 2026-09-18 - v4.108: Options is back in the nav - IV Rank watchlist from the member's TWS scanner

User (TWS "High IV Rank Scanner" screenshot: US Stocks, 52 Week IV Rank > 30, Price > 100,
Volume > 200K): *"I want scan option with 52 week IV rank above 30. It will list quite a
number of tickers. with this ticker need the app to be able to filter certain criteria for me
and show me the technical chart. So you will put back the option menu and then give me the
watchlist"*.

**Options dropdown restored** (`app/menus.py`): `IV Rank` (`/ivscan`, new) and `Spread`
(`/spreads`, the bull put screener, taken off the nav 2026-09-15). `spreads` left
`HIDDEN_KEYS`; Portfolio stays hidden.

**Options > IV Rank** (`app/routes/ivscan.py`, `ivscan.html`, `_ivscan_list.html`):
- **Scan TWS** runs the member's own scanner through the local IBKR bridge (`/scan`, bridge
  1.1 - see `bridge/README.md`). The server can never reach a member's TWS, so the browser
  calls the bridge and posts the symbols to `POST /ivscan/ingest` (cleaned, de-duplicated,
  capped at 100). The three criteria are editable and remembered per member
  (`prefs.ivscan_criteria`, defaults 30 / 100 / 200000).
- The list is stored per member (`iv_scan_items`, migration `e2f3a4b5c6d7`), so it is there
  the next day without TWS. A re-scan replaces it but keeps the IV readings of tickers that
  are still on it.
- The scanner returns tickers in rank order but not the figure, so the page then reads each
  ticker's **IV rank / IV percentile** from the bridge's existing `/iv` (one at a time - IBKR
  paces historical requests) and files it with `POST /ivscan/iv` (bounded 0-100). A reading
  younger than 20 h is not asked for again; "Read from TWS" fills any that are missing.
- **The filter**: every ticker is graded by the SAME setup switches as Sector & Industry
  (`services/ema_setup`, c1-c5, one stored setting `prefs.sym_conds`), best first,
  non-qualifiers faded. Sort by Setup / IV rank / TWS order.
- **The chart**: a click renders `/sector/chart` into the right pane (id `sectorChartBody`,
  so the partial's own refresh recipe works here too). Stars add to My Watchlist.
- A bridge older than 1.1 answers "unknown endpoint"; the page says to restart the bridge
  rather than showing a bare failure.

Bug caught in verification: `iv_at` comes back from SQLite as a naive datetime while
`_utcnow()` is aware, so the freshness check raised and `/ivscan/list` returned 500 as soon
as one reading existed. `_age_hours()` now normalises both sides to naive UTC.

Verified: scratch DB migrated to `e2f3a4b5c6d7`; through the app - nav shows the Options
group, ingest of the live scan (8 tickers) 200, IV post, `sort=iv` puts the read ticker
first, conds toggle, re-ingest keeps the IV reading, criteria saved, `/spreads` still 200.
Bridge `/scan` verified over HTTP against live TWS on a temporary second bridge (port 9225):
8 symbols, 403 for a foreign origin. NOT verified in a browser: the page's scan button flow
(inline script only syntax-checked with node).

### 2026-09-16 - v4.107: the chart re-renders itself when a MATP run lands

User: *"there is no analyst data for CNR but the chart still show MATP and MBP"* (screenshot:
MATP 105 / MBP 91.30 lines and legend, and the footer "No analyst / MATP data for CNR").

Not a wrong number: the run for CNR had finished (the run-status payload reads the
`MATPLevel` row the agent wrote), and the chart painted the new lines in place - but the
page around them was rendered BEFORE the run, so its footer still said there was no data and
the analyst band was absent. The button even said "Reload the page for the analyst band".

Now each chart partial passes a `chart_refresh` recipe (`_sector_chart.html` ->
`/sector/chart?symbol=` into `#sectorChartBody`; `_chart_pane.html` -> `/matp/chart?symbol=`
into `#chartPane`; `_curated_chart.html` -> `/curated/chart?row=` into `#curatedChartBody`;
the pop-out -> a page reload), and `_price_chart.html` re-renders the chart 1.5 s after a
run finishes with numbers, so the footer, the collapsed analyst band and the header all come
from the new row. Verified through the app: all four charts carry the right recipe. (Shipped
as two commits: the release commit carried only `_price_chart.html`; the partials and this
note followed.)

### 2026-09-16 - v4.106: Sector & Industry chart - the analyst range starts collapsed

User: *"in the sector and industry i need the analyst MATP and MBP to be collapsed"*

`_sector_chart.html` sets `chart_band_start_closed`, the flag the Curated page has used since
v4.79, so the MATP / MBP band below the chart opens as its one summary line (MBP · MATP ·
target count) and expands on click. Applies to the inline Sector & Industry chart and the
holdings pop-out, which render the same partial. Verified through the app: both carry
`START_CLOSED = true`.

### 2026-09-16 - v4.105: Curated cards simplified, revision history gone

User: *"This ticker list looks too many information. please simplify and do not show the
revision history"*

Each card now carries only: **ticker · date · Tgt · Qty** with the two controls; **status ·
exit/last · % · R** (the trigger date, days held and fill moved into the status chip's
tooltip); and the **setup chips** (the close / EMA figures and MBP moved into the line's
tooltip). R:R is gone (always the planned 2.0). The revision lines and their chevron are
removed from the list altogether - versions are still visible on the chart's revision header
and via `?rev=` charts. Verified through the app: six cards, no revision lines, no R:R, no
trig / fill words in the visible text.

### 2026-09-16 - v4.104: Curated - each call is one card: the call, its performance, its setup

User: *"the font size in the ticker list in curated make it bigger. the status, trigger, fill,
%, R put into a new row as it is performance. the rows of one ticker do not use line, make it
as one item when display and when selected it is a whole item"*

`_curated_list.html` drops the table. Each call is a rounded **card** (`.cur-item`) with three
lines and no rules between them:

1. **the call** - ticker (14px, bold), curated date, Tgt, R:R, Qty, then the TV-plot and delete
   controls at the right;
2. **performance** (12px) - status chip, triggered-on and days held (or days waiting), fill,
   exit / last, %, R;
3. **the setup findings** - the chips, last close vs EMA20 / EMA50, MBP.

The version lines (chevron) sit inside the card as small lines and chart their version.
Clicking anywhere on the card except the controls charts the call, and the **whole card**
carries `.cur-charted` (green tint + left bar, `curated.html`); charting a version marks the
card and the line. The MBP groups keep their headers. The list header row is gone - every
figure is labelled where it sits. The list-wide behaviours (week blocks, MBP groups, chevron
toggle, TV plot, delete) are unchanged; `data-rev-of` lookups no longer assume `<tr>`.

Verified in the browser: six cards with a performance and a setup line each, clicking a card
marks only that card, the chevron opens its three version lines, ticker at 14px.

### 2026-09-16 - v4.103: the latest session's candle no longer goes missing

User: *"the candles market data in the app is not up to date can you check"* - VEEV's chart
ended on 14 Sep on the morning of the 16th (Malaysia), after the 15 Sep session had closed.

Cause, measured against Yahoo's chart endpoint: for hours after the bell the most recent
session is listed with a **null close** (open / high / low / volume present) while Yahoo
finalises it, and the same response's `meta` already carries `regularMarketPrice`,
`regularMarketDayHigh` / `DayLow` and `regularMarketTime` for that session.
`prices._fetch` skipped any bar with a null, so the last candle vanished until the next
morning - and with it the last close for the EMA setups, the curated marks ("last") and the
structure monitor, all of which read these bars.

Fix in `services/prices.py`: when the LAST bar has a null and its date matches
`regularMarketTime`, fill the missing fields from meta (close from `regularMarketPrice`,
high / low from the day figures, open from `chartPreviousClose` as a last resort). Older
gaps stay gaps. Verified: VEEV now ends 2026-09-15 at 266.62 (o 260.80 h 272.39 l 258.01);
NVDA, SPY and BRK-B carry the 15 Sep bar too.

### 2026-09-16 - v4.102: a weekend curated date anchors on Friday's candle

User: *"i have VEEV which i curated on 13/9, the drawing of the setup start on 14/9"* - 13
September is a Sunday; there is no candle that day, and the lookup snapped FORWARD to
Monday's.

`_price_chart.html` `anchorIndexFor(date)`: the last candle ON OR BEFORE the curated date -
a call made on a Saturday or Sunday was made looking at Friday's candle, so that is where its
box starts. Used by both the Curated page's seed mount and `reanchorToCurated()`. Checked on
its own: 13/9 and 12/9 -> 11/9, 11/9 -> 11/9, 14/9 -> 14/9, a date past the last bar -> the
last bar.

### 2026-09-16 - v4.101: every chart anchors a curated ticker's setup on the curated day

User: *"the setup drawing still not start from the candle of the date the setup curated"* -
with v4.99/v4.100 already live (`/status` on Hermes said 4.100).

v4.99 fixed the CURATED page (the call mounted as a seed), and the Sector chart with a call
takes the same path. What still showed the old anchor was a **stored drawing** - the shape
saved when the setup was drawn on the Watchlist / Sector chart and then curated. Before
v4.97 such a drawing was anchored on whatever bar was clicked, and every chart that loads
stored shapes (Watchlist, the Sector chart for a ticker with no call, the holdings pop-out)
still painted it there.

`_price_chart.html` `reanchorToCurated()`: whenever a chart knows both its stored shapes and
the member's curated call on the ticker (`/curated/for-symbol`, either may arrive first),
every stored trade setup is moved, in memory, to the candle of `curated_on` with its right
edge 20 bars on. It is written back only if the member saves the drawing afterwards. A small
read-only `window.__thSetup()` debug handle exposes the drawings and the anchor.

Verified in the browser: a BAP drawing stored on 2026-08-03 loaded on the Watchlist chart
reads anchor `2026-09-08`, the call's curated date; the Curated page's seed already read the
same. Test shape removed afterwards.

### 2026-09-16 - v4.100: Curated list - no Entry / Stop columns, no pencil

User: *"in the ticker list in curated no need to show the entry stop. the edit button also no
need to show because user will edit from the chart control"*

`_curated_list.html`: the **Entry** and **Stop** columns are gone from the call rows and the
revision child rows (Target, R:R, Qty and the outcome columns stay - twelve columns now, the
group and setup lines span them), and the **pencil / inline level editor** is removed from the
actions cell. Levels are edited on the chart, where the setup editor saves a revision of the
call; the levels themselves are still one hover away on the row's TV-plot control. The `/curated/{id}/edit`
route stays for the chart's own save. Verified through the app: twelve headers, no Entry /
Stop, no edit form in the list.

### 2026-09-16 - v4.99: the setup box sits on the curated day's candle and stops short of the price axis

User: *"the setup drawing is to cover the candle of the date the setup was curated, not always
the recent candle"* and *"the setup line should not span to the price axis"*.

- **Anchor = the curated date.** A mounted call now starts its box on the candle of
  `curated_on` (`idxOfTime(CURATED_ON)`), falling back to the last candle when that date is not
  in the loaded bars. A call made today therefore still sits on the last candle; BAP, curated
  8 Sep, now starts on 8 Sep. New setups keep anchoring on the last candle - today is their
  curated date.
- **The box has a right edge.** It runs from the anchor to the setup's second point (anchor +
  20 bars, or 160px when that is off-screen), like TV's tool, instead of into the price axis;
  both edges are drawn. The Entry / SL / PT tags are centred between the two edges. The
  support / resistance LEVEL is a price, not part of the box, so it still runs the full pane
  width with its tag at the right.
- Also fixes a `lx is not defined` error introduced in v4.98's label change, which broke the
  paint of any setup carrying a level.

Verified in the browser on the Curated page: BAP's box starts on its 8 Sep candle, ends before
the axis with centred labels, and no errors are raised on load or click.

### 2026-09-16 - v4.98: setup labels in the middle of the box; the TV tool on the last bar with five stats

User: *"when plot in tv only show this"* (screenshot: Stats = TP price offset, TP percent offset,
Open/closed PL, SL price offset, SL percent offset; Price labels, Compact stats mode, Always
show stats ticked), *"the drawing is towards the right side end and not on the recent candle"*,
and *"in the app, the PT Entry and SL wordings put in the center of the drawing so that i will
not cover the candle"*.

- **App chart**: the Entry / SL / PT tags sit in the horizontal middle of the box, not at its
  left edge, so they never cover the anchor candle.
- **TV bridge 1.3.1**: the anchor is read from the chart's own series
  (`_chartWidget.model().mainSeries().bars()`, the path the vendored MCP's `data_get_ohlcv`
  uses) - v1.3.0 looked for a `_model()` that does not exist on the API object and fell back to
  the visible range's END, which is why the tool landed to the right of the last candle. The
  result now says `anchor_source` (`series` when it worked). The tool's stats are set to the
  five the user ticked, compact and always shown, by matching TV's per-stat boolean
  properties by name after creation; the keys found are echoed as `stat_keys` so the names
  can be corrected against a real TV build if they differ.

Bridge passes `node --check`; live behaviour needs the user's TV tab.

### 2026-09-16 - v4.97: the setup is drawn as TradingView's Long Position tool, on the last candle

User: *"in the chart when i curate a setup, the Entry PT and SL, do not use lines to represent,
use the Long Position like in TV. when Plot on TV, also use the Long Position tool. this is
to be drawn on the recent candle in both chart"*

- **App chart** (`_price_chart.html`): a trade setup is painted as a Long Position box - the
  green reward zone entry->target and the red risk zone entry->stop START at the anchor candle
  and run to the right edge, with the entry line between them, a left edge on the anchor, and
  the Entry / SL / PT labels at the box's left like TV's. Nothing is drawn to the left of the
  anchor any more. A new setup (click on the level) anchors on the **last candle** whatever bar
  was clicked - the click sets the price; a curated call mounts on the last candle too (it used
  to sit 30 bars back).
- **Plot on TV** (`resources/tradingview-mcp/bridge/tv_bridge.mjs` v1.3.0): a curated setup is
  sent as TradingView's own `long_position` / `short_position` shape on the last bar, with
  `profitLevel` / `stopLevel` in ticks from the entry (tick size read from the symbol's
  `minmov / pricescale`), instead of three horizontal lines. The old Entry / SL / PT lines are
  still purged on re-plot, and the bridge remembers the position tool it drew per symbol so a
  re-plot replaces rather than duplicates. MATP / MBP lines are unchanged. `/plot` reports
  `position`, `anchor` and `min_tick` in its result for checking.

Verified in the browser on the Curated page (IFF): the box now starts on the 11 Sep candle
and runs right, PT 86.79 / Entry 83.04 / SL 81.17 labelled at its left edge; no console
errors. The bridge passes `node --check`; its live behaviour needs a TV tab on this user's PC,
so please re-run `launch_tv_bridge.bat` and plot a call to confirm the tool appears.

### 2026-09-15 - v4.96: Curated - each week split into Below MBP and Above MBP

User: *"in the curated list, i need it to be separated by before MBP and above MBP"*

Inside every week block the calls are now grouped by where the ticker's latest price sits
against its **Max Buy Price** from the MATP board: **Below MBP** first (still inside the
buy zone), then **Above MBP**, then **No MBP yet** for tickers not on the board. Each group
has a one-line header with its count, and the setup line under a call shows the MBP figure,
green below / red above. `routes/curated._list_context` reads the on-screen tickers' MBP in
one query and grades the latest close (the entry when no bar has printed yet) against it;
the split is done in the template, so the week summary and the totals strip are unchanged.

Verified through the app on the All view: the group headers' counts add up to the number
of calls, and every call with an MBP carries the figure.

### 2026-09-15 - v4.95: Curated - a divider you can see, and width presets

User: *"in curated, i need the chart and the ticker panel can be adjusted in width"* - asked
again after v4.80 shipped the drag divider, which was a 2px hairline nobody could find.

- **The handle is visible now** (`_curated_list.html` `#curatedSplit`): 10px wide with a
  three-dot grip in the middle, lighting up green on hover, with a tooltip that says drag,
  double-click to reset, arrow keys to nudge. Drag range widened to 30-85% for the chart.
- **Width presets** in the list header (`chart 50% | 66% | 75%`), for a click instead of a
  drag; same remembered setting (`curated_split_pct`), so a preset and a drag are one control.

Verified in the browser at 1400px: dragging the handle moved the chart from 75% to 57% and
the value persisted; the 50% preset set it to 50% (chart 688px of 1376); the grip renders
between the columns.

### 2026-09-15 - v4.94: Curated - the setup findings under every call

User: *"in the Curated I need the setup findings to be shown"*

Every call in the Curated list now carries a chip line beneath it (`_curated_list.html`,
`cur-setup-row`) with the same findings the Sector & Industry ticker panel shows - EMA stack,
dip, rebound, below, round - graded against the member's same switched-on conditions
(`sym_conds`) from the same live daily bars, plus the last close against EMA20 / EMA50. A
call meeting nothing says so ("no setup condition met" / "not in EMA uptrend"). Clicking the
line charts the call like the row above it. `routes/curated._list_context` fetches one
concurrent batch for the symbols on screen (`ema_setup.setups_for_many`, cached 15 min), never
one fetch per row.

Verified through the app: the All view renders one setup line per call row with the chips
and the EMA figures.

### 2026-09-15 - v4.93: Sector & Industry - a sector click lists the whole sector, non-qualifiers faded

User: *"in sector and industry when click on a sector, all the stock under the filter will be
shown in the ticker panel, those not qualifying to the technical will be faded"*

- **A sector click fills the ticker panel with the whole sector.** The industry-headers
  fragment (`_sector_industry_headers.html`) now carries a lazy loader that fetches
  `/sector/symbols?sector=X` into `#symbolPanel` as soon as the tree paints, so the tree is
  instant and the ranking follows. `_symbols_context` with a blank industry unions every
  industry's tickers (de-duplicated, still under the member's Finviz filter, each row noting
  its industry). Clicking an industry narrows the list as before.
- **Non-qualifiers are faded** (`opacity-40`). `ema_setup.rank` gained a `qualifies` verdict:
  passes the EMA gate when it is on AND meets at least one of the other switched-on conditions
  (or none of the others are on). The header counts them: *77 symbols · 5 qualify*. The
  conditions row shows for a sector-wide list too, and re-sorts it.

Verified through the app on XLU: the industries fragment carries the loader; the sector-wide
list renders all 77 filtered tickers in 1.9 s, 5 qualifying and 72 faded, labelled "all
industries" with each row's industry; an industry click still narrows (Regulated Electric,
36 rows); toggling a condition with only the sector set keeps the 77-row list.

### 2026-09-15 - v4.92: the ETF basket sits two funds per row

User: *"in the ETF list, one line showing only 1 ETF"* - with the name on each button (v4.88)
the wrapped row in the narrow Pick-by column held one button per line, thirteen lines tall.

`sector.html`: the basket is a two-column grid with short names on the long ones (`Cons Disc`,
`Cons Staples`, `Comm Svcs`, `Nasdaq 100`; full name in the tooltip), buttons left-aligned and
truncating rather than wrapping, and the `sectors` / `index` captions spanning the row so the
client-side rotation re-order (which moves buttons before the first caption) is unchanged.
Seven rows instead of thirteen. Verified through the app: 13 buttons render in the grid with
the short names.

### 2026-09-15 - v4.91: Curated - a compact list that fits its quarter

User: *"in curated list the font size and the table has to be compact and display all"*
(screenshot: 13px rows with 6px padding wrapping the ticker cell and cutting the Qty column
off the right edge of the quarter-width column v4.77 gave the list).

`_curated_list.html`: the table is 11px with tight leading, every cell `px-1 py-0.5` (was
`px-2/3 py-1.5`), 9px headers without letter-spacing, shorter headers (**Date**, **Tgt**,
**Trig**, **Last**; full words in the tooltips), dates as `MM-DD` with the full date on hover,
a smaller status chip, the ticker cell no longer wraps, and the week header is a size down.
Roughly half the row height and a third less width, so all fourteen columns sit inside the
right-hand column at laptop widths; the horizontal scroll stays as the safety net.

Verified through the app: the September list renders at the new sizes with the short dates
and the renamed headers.

### 2026-09-15 - v4.90: the Sector chart shows a curated ticker as its call

User: *"if there is a curated chart i need it to focus on the curation and it will look like
this"* (screenshot: V on the Curated page - Entry / SL / PT bands, the view framed on them).

`_chart_ctx` (the context behind the inline Sector & Industry chart AND the pop-out) now
carries this member's newest curated call on the ticker (`curated.latest_for_symbol`), and
`_sector_chart.html` sets the same variables `_curated_chart.html` sets when one exists:
`chart_setup_seed` (mounts the levels and frames the view on them, Curated-style),
`chart_levels`, `chart_curated_row` / `chart_curated_on` (the setup editor saves a revision
of THIS call), `chart_setup_locked` (numbers, not mouse-drag), `chart_band_start_closed`.
A ticker with no call keeps the survey view. Verified through the app: with a V call
(365.18 / 359.18 / 377.19) `/sector/chart?symbol=V` carries that seed, the row id, locked
setup and a closed band; CSCO, with no call, carries none; the pop-out gets it too.

### 2026-09-15 - v4.89: the basket's sector buttons use the short name

v4.88 rendered the sector buttons with the route's full label (`XLF Financials — Financial
Select Sector SPDR Fund`). Now the short name on both groups (`XLF Financials`,
`SPY S&P 500`); the full name stays in the tooltip. Verified: all 13 buttons render without
the long suffix.

### 2026-09-15 - v4.88: the ETF basket buttons say which sector they are

User: *"in the ETF basket list now is by button. I want state the sector or the ETF name"*

The basket's fund buttons showed only the SPDR ticker (`XLF`, `XLK` ...), which assumes the
reader has the codes memorised. Each button now reads **ticker + name**: `XLF Financials`,
`XLV Health Care`, and for the index group the short name (`SPY S&P 500`, `QQQ Nasdaq 100`).
The full issuer name stays in the tooltip. Buttons keep `data-sym`, so the click handlers,
the rotation-order re-sort and the selected highlight are untouched; `whitespace-nowrap` keeps
a name from breaking mid-button in the wrapped row.

Verified through the app: `/sector` renders 13 buttons labelled `XLF Financials` ...
`SPY S&P 500`.

### 2026-09-15 - v4.87: Sector & Industry setup - a fifth switch, price just below the EMA

User: *"in the setup, i need also to see those tickers that do below EMA20 or EMA50 by 0.3%
to 1.5%. make it a setup to be able to enable and disable"*

- **New toggle `below 0.3-1.5%` (c5)** in `services/ema_setup.py`: the last close sits 0.3-1.5%
  BELOW EMA20 (else EMA50) - price testing the average from underneath, the mirror of the
  `rebound 0.3-2%` switch. Weight 25, on by default like the others, saved per member with
  the rest; a sky-blue chip `below -0.7% EMA20` on the row. `analyze` now records
  `below_ema` / `below_pct`; `conditions` / `rank` / `clean_enabled` pick the key up from
  `COND_KEYS`, and the toggle row and both chip renderers (`_sector_symbols.html`,
  `_sector_basket.html`) loop over the keys, so no route or layout change was needed.

Verified: unit cases (an uptrend closing 0.72% under EMA20 meets c5 and not c3, scores 125
with all on; 2.5% under is out of band; 0.8% above meets c3 and not c5); through the app on
XLF / Banks - Regional (21 tickers): the fifth toggle renders, 12 rows carry a below chip, and
with only c5 on the list re-sorts with nothing gated; prefs persisted and cleared afterwards.

### 2026-09-15 - v4.86: the Finviz filter has an On/Off switch, and the basket names its fund

User: *"in the ETF basket i need you to show the full name of the ETF"*

- The basket header now reads e.g. **XLF · Financial Select Sector SPDR Fund**, with the short
  label and provenance ("Financials holdings · as of … · State Street") on the line under it.
  The issuers' full names live in `services/etf.py::ETF_FULL_NAMES` (+ `etf_full_name()`),
  beside the short labels the panels and buttons keep using; the fund buttons' tooltips carry
  both. `components()` returns `etf_full_name`.


User: *"the filter user can turn it on or off"*

- With criteria saved, the Filter panel shows an **On / Off** switch beside the count. Off
  pauses the criteria without clearing them — both lists (industry symbols and counts, the
  ETF basket) go unfiltered — and On applies them again. New `POST /sector/filter/toggle`
  saves `User.prefs["sector_finviz_filter_on"]` (default on, so nothing changes for anyone
  who never touches it) and fires `sector-filter-changed`, so the list that is showing
  re-fetches at once. `_sector_extra_filters()` — the one function every list reads — returns
  no codes while the switch is off; `_sector_saved_codes()` still reports what is saved, for
  the control itself.
- The ☰ button now reads *Edit* once criteria are saved (it opens the URL form, where Clear
  still removes them), *Filter* before that.

Verified through the app with the login dependency overridden (dev DB): with a saved
`cap_large` filter, toggle off → the control shows Off and the industry list for XLF / Banks -
Regional grows from the filtered count to the full count; toggle on → back to the filtered
count; the response carries the `HX-Trigger`. Test prefs restored afterwards.

### 2026-09-15 - v4.85: Sector & Industry - four panels in three columns

User: *"make it 4 panel on screen: first left (Filter up and Pick by panel), second left
(ticker list), thirdly the chart"*

- `sector.html` re-laid out: **column 1** (18rem) holds the **Filter** panel and, under it, the
  **Pick by** panel — the toggle plus either the rotation tree or the fund buttons with the
  swing-structure strip; **column 2** (20rem) is the **Tickers** panel — the picked industry's
  symbols or the picked fund's holdings; **column 3** is the RRG / Chart tabs, the one chart.
  The "Pick by" toggle now switches both columns together (`modeSI`/`listSI` vs
  `modeETF`/`listETF`).
- The draggable divider between the tree and the symbol list (and its localStorage ratio) is
  gone — those are separate columns now, each scrolling on its own, so the tree no longer
  shares a column with the list it fills.
- Everything else (the shared setup conditions, the Finviz filter applying to both lists, the
  charted row staying marked, the ↗ pop-out) is unchanged.

Verified through the app with the login dependency overridden (dev DB) and in the browser at
1440×900: three columns at 288 / 320 / the rest, the picker and the list switching together
with the toggle, an industry click filling column 2, a fund click filling column 2 and the
chart, a ticker click charting in column 3.

### 2026-09-15 - v4.84: Sector & Industry - one chart, two ways to pick, one filter

User: *"I have to merge this into using only 1 Chart. So the screen will only see 1. RRG
2. Chart 3. Ticker panel where user can either use the sector and industry method to select
the ticker by click the industry wanted Or user can select by ETF basket of tickers where it
will be shortlisted based on the criteria given (here the technical setup will be adjustable
here) 4. We need a filter panel where can put in the filter to apply which ticker to be shown
(this finviz ticker)"*

**The "Sector ETFs" tab is gone; its pieces moved into the left column, and there is one
chart.** `sector.html` is now:

- **Filter panel** (top-left): the saved Finviz screener criteria (`_sector_filter.html`, as
  before) — now labelled as applying to BOTH ways of picking tickers, and it does: the
  industry list as before, and the ETF basket (below).
- **Ticker panel** with a **Pick by** toggle, remembered per browser (`sectorTickerMode`):
  - *Sector & Industry* — the rotation tree + the picked industry's symbols, unchanged.
  - *ETF basket* — the 11 sector SPDRs + SPY/QQQ (buttons, still re-sorted into the tree's
    rotation order) + the swing-structure strip, and below them the picked fund's holdings
    (`_sector_basket.html`, new `GET /sector/basket`). Clicking a fund charts it AND lists it.
- **Centre**: two tabs, RRG and Chart. Every ticker or fund clicked on the left loads into
  the one `#sectorChartBody`. Basket rows are `.wl-ticker` like the industry rows, so the same
  delegated handler charts them; each row keeps a small **↗** that opens the pop-out window
  (`/sector/chart-window`), which is otherwise no longer the default.

**The basket is shortlisted, not just listed.** `etf_holdings.components()` takes
`extra_filters` and `enabled`: with a filter, the Finviz performance walk for the index is
run WITH the member's criteria (its own 15-min cache key) and only holdings that walk returns
are kept (while a filtered walk is loading the panel shows "Applying your filter…" and polls,
rather than an unfiltered list); with any setup condition on, holdings are ranked by
`ema_setup.rank()` with the same chips and gating as the industry list, ties keeping the
chosen window's order. SPY's 500 names: only the 150 heaviest are ranked (`RANK_CAP`), and the
panel says so. The old "setup" sort pill is gone — the four conditions replaced it. The
conditions form is now one shared fragment, `_sector_conds.html`, posting to
`/sector/symbols/conds` or the new `/sector/basket/conds`; both save the same `sym_conds`
preference, so the technical setup is adjusted in one place for both lists.

Removed: the `/sector/etf-holdings` route and `_sector_etf_holdings.html` (the "clicked row
stays marked" localStorage mark went with them — the basket rows use the ticker highlight the
industry rows have, and the curated-today badge carried over).

Verified through the app with the login dependency overridden (dev DB): `/sector` renders the
filter panel, the Pick-by toggle, both modes and the two tabs; `/sector/basket?symbol=XLK`
renders ranked holdings with chips and the ↗ button; `/sector/symbols` still renders its
list with the shared conditions form; and in the browser the mode toggle, a fund click (chart
+ basket), a holding click (chart in place) and the ↗ pop-out all behave.

### 2026-09-15 - v4.83: Sector & Industry ticker panel - the setup chips get their own line

User: *"in the setup panel list each ticker will have multiple rows where the criteria pill will
be shown below the ticker name and last price"* (the message ended mid-sentence; this is the
part that was there).

- `_sector_symbols.html`: each ticker is now a two-line row. Line 1 is star · ticker · company
  · last price, as before; line 2 is the setup chips, full width under the ticker (a grid item
  spanning `2 / -1`, so it starts under the ticker rather than the star). They had been
  squeezed inside the name column, where two or three chips wrapped and pushed the price out
  of line with the name. Rows with chips get a touch more padding and a faint rule below, so
  the pairs read as units; with all four conditions off the list is the single-line list it was.
  The "· setup" hint in the Full Name header is gone — the chips have their own line now.

Verified by rendering `/sector/symbols` for a ranked industry through the app with the login
dependency overridden: each ticker `div` carries the name span, the price span and then the
`grid-column: 2 / -1` chip span, in that order.

### 2026-09-15 - v4.82: curating a call queues a MATP run when the ticker has no recent one

User: *"if i click curate and if the ticker do not have MBP and MATP recently calculated, it
will run the MATP"*

- `POST /curated/from-chart` (both a new call and a revision) now ends with
  `_ensure_recent_matp()`: if the ticker has no MATP on record, or its `as_of` is older than
  `MATP_FRESH_DAYS` (7), it queues the same ticker-scope request the chart's Run-MATP button
  queues, through `matp._enqueue`, so it never duplicates a run already open. The response
  carries `matp_run: {queued, reason}`; a queue failure is reported there, never fatal to the
  curate itself.
- In the setup editor the Curate button then reads `✓ Curated · MATP queued` (the tooltip
  gives the reason, e.g. "no MATP on record - run queued" or "MATP is 12 days old"), and it
  fires `tst:matp-queued`, which the chart's Run-MATP control listens for — so that control
  switches to `⌛ MATP queued` at once and redraws the MATP / MBP lines when the agent finishes,
  without a reload. A ticker calculated within the last 7 days queues nothing and the tooltip
  says how old the number is.

Verified through the app with the login dependency overridden (dev DB): curating KO (no MATP
on record) → `matp_run.queued = true`, one pending ticker request for KO; curating KO again →
"a run is already queued", still one request; curating IFF (MATP calculated today) → not
queued, reason "MATP calculated 0 days ago". Test rows removed afterwards.

### 2026-09-15 - v4.81: the holdings pop-out opens zoomed to the ticker's setup

User: *"when the ticker is clicked and the new window opened with the chart, the chart needs to
focus on the current candle, zoomed to the setup like this"* (screenshot: V, a stored
Entry / SL / PT, the window on the 6M view).

- New per-page flag `chart_focus_setup`, passed as `focus_setup` by `/sector/chart-window` and
  picked up by `_sector_chart.html` (the inline Sector & Industry chart keeps its 6M default).
  Once the ticker's stored drawings arrive, if one is a trade setup the chart selects the newest
  one, frames it with the existing `zoomToSetup` (last ~45 bars plus blank room on the right)
  and switches the price axis to candles + Entry / SL / PT — the same treatment the Curated
  chart got in v4.77. A ticker with no stored setup opens exactly as before.
- Mechanically: the Curated-only `SETUP_SEED` tests in the candle series' autoscale provider
  and the EMA line series became a live switch, `focusSetupOn` (on from the start on Curated,
  flipped on by `focusStoredSetup()` here), so an axis decision made at series creation can
  change once the drawings load. The EMA provider now defers to the library's own range
  (`orig()`) when the switch is off, so every other chart is unchanged.

Verified in the browser (dev DB, login dependency overridden) on `/sector/chart-window?symbol=V`
with a trade setup stored for V: the window opens on the last ~45 bars with room on the right,
the setup selected, and the price axis spanning the candles and the levels rather than
reaching the MATP line; `/sector/chart-window?symbol=IFF` (no stored setup) still opens on 6M.

### 2026-09-15 - v4.80: Curated - drag the divider to resize the chart and the list

User: *"i need the chart and the ticker penal to be adjustable in width"*

- A divider (`#curatedSplit`) between the chart column and the list column on large screens.
  **Drag** it to move the boundary (clamped 35–85% for the chart), **double-click** to reset to
  3/4; it is focusable, and the arrow keys nudge it by 2% (Home resets). The chart column's
  width is now the `--cur-split` CSS variable on `.curated-panel` (default 75%) instead of a
  fixed `lg:w-3/4`; the list still takes the rest.
- Remembered per browser (`curated_split_pct`) and re-applied after every HTMX swap of the
  panel, so a month change or a saved revision never snaps the columns back. The pointer code is
  delegated on `document` because the divider is re-rendered with the panel. While dragging,
  the two columns stop taking pointer events (the chart's canvases would otherwise swallow the
  move) and the body shows a column-resize cursor. The chart follows its new width by itself
  (`autoSize`).
- Stacked (small screens) the divider is hidden; nothing to divide.

Verified in the browser at 1440×900 (dev DB, login dependency overridden): dragging the divider
from 75% to about 55% widens the list and the chart re-lays out; a reload keeps the split;
double-click restores 3/4.

### 2026-09-15 - v4.79: Curated - the analyst band starts collapsed every time

User: *"by default in the analyst range to be collapsed in the Curated Page chart"*

- The band's open/closed memory (`chart_band_open` in localStorage) is ONE key shared by every
  chart, so a band left open on the Watchlist arrived open on Curated. New per-page flag
  `chart_band_start_closed`, set by `_curated_chart.html`: the band script in
  `_price_chart.html` then forces the `<details>` closed on every render and does not write the
  shared key when it is pulled up here — so opening it on Curated leaves the Watchlist's choice
  alone, and the next Curated chart is collapsed again. Other pages behave exactly as before.

Verified by rendering `/curated/chart` (dev DB, login dependency overridden): `#bandBox` has no
`open` attribute and the script carries `START_CLOSED = true`; `/matp` still renders
`START_CLOSED = false`.

### 2026-09-15 - v4.78: Curated - the analyst band is back, collapsed

User: *"in the curated chart need the collapsed Analyst target price so I can pull them up"*

- `_curated_chart.html` passes `chart_band = sel_band` again (it had been `none` since
  2026-09-10, when the band was always open and fought the setup's shading). The band is the
  v4.57 collapsible `<details>`: closed by default to one summary line (MBP / MATP / number of
  targets), opened with a click, the choice remembered per browser (`chart_band_open`). The
  Curated route already supplied `sel_band`; no server change.

Verified by rendering `/curated/chart` for a ticker with targets on record through the app with
the login dependency overridden (dev DB): the `#bandBox` details element renders below the
chart with the target list inside, and without an `open` attribute.

### 2026-09-15 - v4.77: Curated - the chart frames the setup, and takes the left three quarters

User: *"in the curated page, when the chart is shown, I need to focus on the present candle and
the setup"* and *"i need the chart windows to be on the left occupying 3/4 and is fixed whilst
the curated ticker window put it to the right side"*.

- **Price axis frames the call, not the reference lines.** The x-framing was already right
  (`zoomToSetup`: the last ~45 bars plus blank room on the right), but the price axis was being
  stretched by things that are not the setup: the MATP line (IFF: 94.50 against a PT of 86.79
  pushed the axis to 68–104) and the EMA200 running well under the candles. On the Curated
  page (`SETUP_SEED`) the candle series' `autoscaleInfoProvider` now leaves MATP / MBP /
  support / resistance out of the range, and the three EMA line series opt out of autoscale
  (`autoscaleInfoProvider: () => null`). All of them are still drawn; where one sits outside the
  framed range it is simply off-screen, and the legend still carries its number. The axis is
  now the visible candles plus Entry / SL / PT — the "focus on the present candle and the setup"
  view. Every other chart is unchanged.
- **Split layout on large screens.** `_curated_list.html` puts `#curatedChartWrap` first, as the
  LEFT three quarters (`lg:w-3/4`, fixed — it fills the viewport height and never scrolls away),
  and wraps the sizing form, month tabs and weekly tables in a new `#curatedSide` that is the
  RIGHT quarter and scrolls on its own (`lg:overflow-y-auto`). `curated.html` overrides
  `main_class` to full width / viewport height (as the Sector page does) and drops the
  `max-w-[1400px]` cap. On a phone it stacks and scrolls as before. The ⤢ expand still takes
  the whole window (the `.cur-max` rule resets the wrapper's flex sizing) and Esc restores.
- The weekly tables keep all their columns, so in the right quarter they scroll sideways inside
  their own box (the Ticker column is first). If that is too cramped, the next step is a compact
  column set for the side pane.

Verified in the browser at 1440×900 through the app with the login dependency overridden on the
dev DB (an IFF call seeded with the exact levels from the user's screenshot): chart column
1062px left, list 342px right, `<main>` does not scroll, the chart pane is 653px tall, expand →
full window → Esc restores; the price axis top no longer reaches the MATP line.

### 2026-09-15 - v4.76: Portfolio and Options leave the menu bar

User: *"remove the portfolio menu and also the option menu"*

- `app/menus.py`: the **Portfolio** item (`positions`, `/portfolio`) and the **Options**
  dropdown (its only entry, `spreads`, `/spreads`) moved from `MENUS` to `HIDDEN_KEYS` — the
  same treatment `company` / `studies` / `strategy` / `patterns` got. The pages, routes and
  per-user grants are untouched; both still open by URL. Re-adding either tuple to `MENUS`
  restores it. The nav's Portfolio exit-line badge (polling `/portfolio/badge` every 5 min from
  every page) lived inside the Portfolio item, so it goes with it.
- The admin console's menu-access checklist is built from `MENUS`, so the two no longer appear
  there either (as for the other hidden keys).

Verified through the app with the login dependency overridden (dev DB): the nav on `/sector`
shows Macro · Calendar · Sector & Industry · Company · Watchlist · Curated and no Portfolio /
Options; `/portfolio` and `/spreads` still return 200; `/portfolio/badge` is no longer requested.

### 2026-09-15 - v4.75: Sector & Industry ticker panel - four switchable setup conditions

User: *"in the sector and industry ticker panel. The conditions to be applied as follow: 1.
EMA20>EMA50>EMA200, this is a must. 2. price go below EMA20 or EMA50 by 1% - 2%. 3. price
rebound on EMA20 or EMA50 by 0.3% to 2%. 4. Price within the round number of 10, 50, 100. I
need these conditions to be enable and disabled by user and the ticker list will be resorted."*

**A "Sort by" row of four toggles above the industry's ticker list** (`_sector_symbols.html`),
saved per member (`User.prefs["sym_conds"]`, all on by default) and re-sorting the list on
every change (`POST /sector/symbols/conds`; the sector/industry ride along as hidden fields).
Scoring lives in `services/ema_setup.py` (`conditions`, `rank`, `clean_enabled`), on the same
live daily bars the Setup sort uses, cached 15 min:

| Toggle | Definition | Points |
|---|---|---|
| EMA 20>50>200 (must) | EMA20 above EMA50 above EMA200 on the last close. **A gate when on:** a ticker that fails it scores -1000 and sits below every ticker that passes, greyed, labelled "not in EMA uptrend". | 100 |
| dip 1-2% | within the last 5 sessions a low reached 1-2% below EMA20 (else EMA50) | 30 |
| rebound 0.3-2% | the last close sits 0.3-2% above EMA20 (else EMA50) | 30 |
| round 10/50/100 | the close is within 0.5% of a multiple of 10, 50 or 100 | 20 |

Each row shows chips for the conditions it meets (bold emerald rebound, amber dip, emerald
EMA stack, violet round); ties break towards the tighter rebound; the tooltip carries the EMA
values and the deepest dip. All four off = the plain alphabetical list as before.

Verified: unit cases (an uptrend that dipped 1.45% under EMA20 two sessions ago and closed
0.74% above it at 199.38 meets all four, scores 180; c2 alone scores 30; a downtrend is gated
at -1000); through the app on XLK / Communication Equipment: 8 tickers ranked in 0.8 s, 5
gated with condition 1 on, none gated after switching it off, prefs persisted and restored.

### 2026-09-13 - v4.74: the selected holding really stays selected

User: *"i need the ticker to be stayed selected when new window on the ticket is opened"* -
the v4.73 mark vanished moments after the click.

Cause: the holdings body is swapped with **outerHTML** (the sort pills, and the performance
poll that runs every 2.5 s while Finviz numbers load), and htmx fires `htmx:afterSwap` on the
OLD, detached node - it never bubbles to the page, so the v4.73 restore listener never ran. A
click during that loading window lost its mark at the next poll. **Now restored on
`htmx:load`**, which fires on the NEW content already in the DOM. Verified in the browser
with a click during the loading poll: the mark on AIG survived the poll (checked after 6 s)
and a re-sort by 1D.

### 2026-09-13 - v4.73: Sector ETFs holdings - the clicked row stays marked, and today's curated names say so

User: *"in the ticker list of Sector ETF, when a ticker is selected I need to know where I
have selected. Also if I have curated the ticker I need it to be shown that I have curated
(for today only)."*

- **Selected row.** Clicking a holding opens its chart in a new window, so the list itself
  never changed and the eye lost its place. The clicked row now carries a left accent and a
  tint (`.etf-selected`, `sector.html`), remembered per browser in `localStorage` and put
  back after every re-render of the panel - a sort pill, the performance poll, a page reload.
- **Curated today.** `/sector/etf-holdings` now queries this member's `CuratedTicker` rows
  dated today and passes their symbols; a matching holding gets a small emerald **curated**
  chip after its ticker (matched on the issuer's spelling or the chart spelling, so BRK.B /
  BRK-B both count). Today only, as asked: yesterday's calls do not mark the list.

Verified through the app on a scratch DB: JPM curated today shows the chip, BAC curated
yesterday does not; the Sector page carries the selected-row CSS and the remember/restore
script. Test rows removed afterwards.

### 2026-09-13 - v4.72: readable chips in the light theme

User: *"I cannot read the green pill wordings"* - the fresh-rebound chip on the Setup sort,
on the light theme.

`base.html`'s light-theme map recolours `text-emerald-300` / `-400` to the theme's green but
never the `-200` tints, which the bold chips use on a tinted pill (the Setup sort's fresh
rebound, Portfolio's `TAKE` state). On a white page that is pale green on pale green.
**Added `.text-emerald-200/-100`, `.text-rose-200`, `.text-amber-200`, `.text-sky-200` to the
light map**, so every such chip reads in both themes without per-template fixes.

### 2026-09-13 - v4.71: Sector ETFs holdings - a Setup sort (EMA stack, EMA rebound, round number)

User: *"in the Sector ETF, the Tickers i need an option to sort by the follow filters: 1.
Uptrend, EMA20>EMA50>EMA200. 2. Rebound on EMAs (either Rebound EMA20 or EMA50). 3. the
Rebound is only new where the rebound is 0.1% to 0.5% of the EMA. 4. If the Price coincide
with psychological round number like 5, 10 then it should be ranked higher."*

**New `Setup` pill on the holdings panel** (`services/ema_setup.py`, new; `etf_holdings.SORTS`).
The MATP "buy the dip in an uptrend" entry restated as a score so a fund's best-looking
setups float to the top:

| Rule | Definition | Weight |
|---|---|---|
| Uptrend | EMA20 > EMA50 > EMA200 on the last close (EMAs seeded like MATP `classify_trend`) | 100 |
| Fresh rebound | a bar in the last 3 sessions had its low reach EMA20 (else EMA50) and closed above it, and the latest close sits **0.1-0.5%** above that EMA | 50 |
| Held rebound | same touch, close 0.5-3% above the EMA (the bounce has run) | 25 |
| Watching | no touch yet, close within 1.5% above an EMA | 10 |
| Round number | close within 0.5% of a multiple of 5 / 10 / 50 / 100 (below $5 ignored) | 8 / 15 / 20 / 25 |

Ties break towards the tighter rebound. In Setup mode the panel's last two columns become
**Last** (close) and **Setup** (chips: emerald `EMA stack`, bold `EMA20 rebound +0.3%`, amber
`held`, sky `near EMA50`, violet `round 150`); the row tooltip carries the EMA values. Live
daily bars from Yahoo (`services.prices`, never parquet - operational view), one fetch per
holding in parallel, cached 15 min alongside the chart cache; the other pills are untouched
and stay instant.

Verified: unit cases for fresh / held / watching / downtrend / short history and the round
levels (149.6 -> 150 [50-step], 9.97 -> 10, 47.2 and 203.2 -> none); NVDA live = uptrend, no
rebound (close below EMA20); through the app `/sector/etf-holdings?symbol=XLV&sort=setup`
renders the chips for the fund's holdings, cold in a few seconds and warm instantly, and the
1M pill still works.

### 2026-09-13 - v4.70: the Sector panel reads the RRG's own feed, so it matches the chart

User: *"only industrials and Utilities in lagging but the left side penal show other sectors
in lagging"* - the panel said "quadrants from the RRG chart itself, as of 2026-09-04" while
the embed showed 11 September. The coordinates came from `rrg_seed.json` (hand-updated) or a
hand POST to `/api/rrg`, so they froze the moment the chart moved on; a week later four
sectors had crossed the 100 line.

**Traced how the embed gets its data** (browser network, 2026-09-13): `rrg.optuma.com` loads
a PUBLIC S3 listing (`.../list/statestreet.json`) mapping each universe and timeframe to a
CloudFront-signed JSON of `[date, rs_ratio, rs_momentum, ...]` per sector. No key, no login.

- **`services/rrg_feed.py`** (new): `fetch_points(timeframe)` reads that listing, follows the
  "SPDR S&P US Sectors ETF" link for weekly or daily, and returns the LAST point per sector,
  mapping the feed's `SXLC`-style codes to `XLC`. Cached 4 h, sanity-checked like `/api/rrg`,
  soft-fails to `{}`. `refresh_into_db()` upserts the points into `rrg_points` (never over a
  newer reading) so the panel keeps the last good values if the feed is down later.
- **`etf.real_rrg_points`** merges the live feed as a third source, newest wins, ahead of the
  seed and posted rows. Real Estate is not in Optuma's universe and keeps the estimate.
- **`deploy/spread_scan.py`** files the feed nightly as a ride-along before the scan.

Verified: feed returns 10 sectors as of 2026-09-11 (XLC 94.01 / 100.38); `/sector/returns`
now says "as of 2026-09-11" and its Lagging group is Industrials and Utilities (plus the
Real Estate estimate), matching the chart; `refresh_into_db` wrote 20 rows on a scratch DB.

### 2026-09-13 - v4.69: the pop-out chart's Analyst targets button works

User: *"in the pop out window of the sector industry of the ticker. When i click the analyst
target, there is nothing listed?"*

The button does `hx-get /matp/<sym>/targets` into `#atModalBody` and calls `atOpen()`, both
of which live in `_at_modal.html`. `sector.html` includes that partial; the pop-out
(`sector_chart_window.html`, v4.61) is a separate full page and never did, so HTMX had no
target and the click rendered nothing. **`sector_chart_window.html` now includes the modal.**
Curated / Portfolio / Spread charts are unaffected: they pass `chart_band = none`, so the
button is not rendered there at all.

Verified through the app: `/sector/chart-window?symbol=NVDA` now carries `#atModal`,
`#atModalBody` and `atOpen`, and `/matp/NVDA/targets` returns the targets fragment.

### 2026-09-13 - v4.68: Curated - grouped by trading week, Saturday to Friday

User: *"in the curated, I want to be group by Week of the month. By default Saturday to
Friday is one week, so during the weekend ticker can get to be curated for the coming week
market."*

- **`services/curated.by_week`** (new; `by_month` kept) groups the rows on screen into
  Saturday-to-Friday weeks, newest first, with the same per-group summary (decided-only win
  rate, R total). `week_start(d)` = the Saturday on or before `d`, so a call made on Saturday
  or Sunday sits under the week that opens on Monday rather than the one that just closed.
- **Labels are "Week N of Month"**, counted by the Friday the week ends on: the week Sat 29 Aug
  - Fri 4 Sep is *Week 1 of September*, the way a trader says "first week of the month". Each
  block shows its date range, and the week containing today carries a **this week** badge and
  an emerald border, so the weekend's homework visibly lands where Monday's market will read it.
- The year and Jan-Dec tabs are unchanged: they still slice by the date the call was made, and
  a week that straddles a month boundary shows its September calls under September.

Verified through the app on a scratch copy of the dev DB with calls dated Sat 12, Sun 13 and
Wed 9 Sep: September renders *Week 3 of September 2026 (Sat 12 Sep - Fri 18 Sep, this week)*
holding the weekend pair, then *Week 2*; the All view renders too. Unit-checked the week math
across a Saturday, Sunday, Monday and Friday and the Aug/Sep boundary.

### 2026-09-13 - v4.67: Options > Spread - the bull put spread screener

User: *"I want to build this into TradeHunter as Option sub menu Spread and then it will
come out with a result like barchart ... the scan will be based on the criteria in this"*
(Barchart's Bull Put Spread screen: IV percentile > 40, DTE 30-45 monthly, leg volume >= 100,
OI >= 500, moneyness -10..0, bid/ask >= 0.05, OTM probability > 75).

**New menu group `Options` with one entry, `Spread` (`/spreads`)**, menu key `spreads`.
Barchart's screen rebuilt on the platform's own data, one column per Barchart field, plus
the credit-to-width column Barchart lacks.

- **Nightly scan** (`services/spread_scan.py`, `deploy/spread_scan.py`, task
  `TST-Spread-Scan` at 06:30 MYT via `deploy/setup_spread_scan_task.ps1`). Universe = S&P 500
  (via the `resources_bridge` seam to the roof's stdlib `resources/sp500.py`) + every member's
  watchlist + the MATP board. Chains from Cboe's delayed feed, four in flight; the database is
  written from one thread. Stores every bull put spread with DTE 20-60, short put 0-25% below
  price, long leg = the next 5 listed strikes below - wider than the screen's defaults so the
  page can loosen a filter without waiting for tomorrow. Rows are replaced per scan day, last 3
  days kept.
- **Cboe pacing, found the hard way.** A first full-universe run with four fetches in flight
  drew **HTTP 429** after ~24 requests in 10 s, and 319 of the next 345 symbols failed. The
  scan is now **sequential, one chain every 1.5 s**, and `option_quotes.fetch_chain` gained
  `retries`/`backoff` for 429 (default 0 so a page request never sits through a backoff; the
  scan passes 3). Re-measured: **60 symbols in 197 s, zero errors**, so ~550 symbols is about
  30 minutes; the task's ceiling is 90. Candidate volume at that width is ~9,300 rows per 60
  symbols, ~85k per night, three nights kept.
- **`build_candidates` is pure** (chain in, rows out) and unit-tested on a synthetic chain:
  credit = short bid - long ask (what a limit at the market's prices collects), `credit_mid`
  alongside, `credit_pct` = credit / width, `max_loss` per contract, `otm_prob` =
  (1 - short delta) x 100, `monthly` = third Friday, `earnings_before_expiry` from the existing
  Yahoo earnings lookup.
- **IV percentile from the platform's own history** (`iv_history` table). No free feed serves
  a year of IV per day; Cboe gives today's `iv30` only. The scan files it nightly per symbol and
  the percentile is computed over the last 252 readings, shown once a symbol has 20. Until then
  the column is blank, the row count says "IV pct known for N of M", and the default filter's
  "incl. unknown IV" keeps those rows visible rather than silently dropping every symbol.
  **`deploy/iv_seed_ibkr.py`** backfills a year from IB Gateway on Hermes (`py -3.12`,
  clientId **87**, ~1 s per symbol) so the column is right on day one.
- **The page** (`routes/spreads.py`, `spreads.html`, `_spreads_list.html`, `_spreads_chart.html`):
  the filter bar field-for-field with Barchart's, saved per member in `User.prefs["spread_screen"]`
  (defaults = the user's Barchart settings; Reset restores them); sortable columns; the chart
  pane above the table with both strikes and breakeven drawn (same component as Portfolio);
  a freshness pill from `spread_scans`; **Rescan** one symbol live during the day; and
  **Track**, which turns a row into a Portfolio position with legs (short at bid, long at ask),
  credit and entry greeks prefilled, then redirects to Portfolio. Rows already tracked say so.
  Same on-page failure report as Portfolio if the fragment request dies.
- **Migration `d1e2f3a4b5c6`** (off `c0d1e2f3a4b5`): `iv_history`, `spread_scans`,
  `spread_candidates`, existence-guarded. Applies at the next app start.

Verified on a scratch copy of the dev DB with live Cboe chains: the synthetic-chain unit
checks (credit 1.60 on a 10 wide = 16%, max loss $840, OTM 74%, monthly detection, percentile
needs 20 obs); migration to head; a 3-symbol scan (NVDA + AAPL priced, a bogus ticker counted
as an error, 665 candidates in 2.5 s); the default filter returning 30 rows, a loosened saved
filter returning 130 NVDA rows; chart; Track creating the OptionSpread with legs 4.75/3.15,
credit 1.60, entry deltas 0.40/0.29, 6 contracts, and HX-Redirect to /portfolio; live Rescan of
MSFT and the error path on a bad symbol; Reset; /spreads/status. Then viewed in the browser on a
60-symbol scan: the Options dropdown in the nav, the chart with Short 205P / Long 200P / BE drawn,
the filter bar, and a 59-row table sorted by IV percentile. Test rows removed afterwards.

### 2026-09-12 - v4.66: tzdata on Windows, and the board says why it failed

User: *"still Checking your positions..."* after the v4.65 clean restart.

**Root cause found: `tzdata` was never in `requirements.txt`.** `spread_monitor.et_today()`
calls `ZoneInfo("America/New_York")` on EVERY Portfolio render (it keys the day's check on
the exchange date, even when there are no rows). Windows ships no system zone database, so
without the `tzdata` package `zoneinfo` raises `ZoneInfoNotFoundError` and the request dies
with a bare 500. Every laptop test passed because the laptop happens to have `tzdata`
installed as a transitive dependency of something else. v4.58's own verification never
rendered the page on Hermes.

- **`app/requirements.txt` gains `tzdata>=2024.1`.** `run_app.ps1` reinstalls when the
  file's hash changes, so the next Hermes restart pulls it with no manual step. This also
  covers the two other `ZoneInfo` callers (`routes/patterns.py`, `services/calendars.py`).
- **`spread_monitor._et_now()`** wraps the lookup with a rule-based fallback (US DST: second
  Sunday of March to first Sunday of November, 02:00 local) so the board can never be taken
  down by a missing zone file again. Tested at 2026-03-08 07:30Z (-4h), 2026-11-01 05:30Z
  (-4h) and 06:30Z (-5h).
- **`portfolio.html` now reports a failed board request on the page** - kind, HTTP status,
  the start of the response body, a link to `/admin/log` - and counts the seconds while it
  waits, so a slow chain fetch and a dead request look different. Four releases were spent
  guessing at a failure this loading line hid.

Verified locally: with `ZoneInfo` monkeypatched to raise, `et_today()` returns the same
date as with tzdata present; both DST edges give the expected offset.

### 2026-09-12 - v4.65: the launcher frees port 8000 before binding it

Diagnosis of the Portfolio board stuck on "Checking your positions..." on Hermes. The
v4.64 diagnostic reported the migration at head, every column present, zero spreads, and
`dashboard.log` showed NO exception across two restarts - while `/portfolio/list` opened
directly returned a bare `Internal Server Error`. A test under a real uvicorn process
confirmed the file log does capture request tracebacks, so the failing request was never
handled by the live process.

That is the orphaned-uvicorn problem already noted in CLAUDE.md, seen from the other side:
on Windows a second uvicorn can bind a port an orphan still holds, and connections are
then split between them. An orphan on v4.61 code reads the v4.62 `_portfolio_list.html`
from disk (Jinja auto-reloads templates) and fails on `prefs.profit_target_pct` /
`sn.lines`, fields its code never sets - a 500 that only ever reached the orphan's
console. The shell page and the admin pages happened to be served by the new process.

- **`deploy/run_app.ps1`** now kills every process listening on the app port before
  launching uvicorn (skipping itself), naming each one with its start time. A restart of
  the `TST-Dashboard-Web` task is therefore always a clean restart, whichever path
  restarted it (`update.ps1`, the autopull task, or by hand).

### 2026-09-12 - v4.64: the log and the Portfolio diagnostic, as admin pages

The Portfolio board was still parked on "Checking your positions..." on Hermes after v4.63,
and reading the evidence meant an RDP session. Per the dashboard-visibility rule, both
now open in the browser for an Administrator (`app/routes/admin.py`):

- **`/admin/log?lines=200`** - the tail of `dashboard.log` as plain text (10-5000 lines,
  reads only the last 400 KB of the file).
- **`/admin/portfolio-diag`** - runs `deploy/portfolio_diag.py` in a subprocess with the
  app's own interpreter and environment (so the same `TST_DATABASE_URL`), 120 s cap, and
  returns its output as plain text. Read-only, same as the script.

Verified locally through the app with the admin dependency overridden: `/admin/log`
returns the tail, `/admin/portfolio-diag` returns exit 0 with the migration state, the MSFT
fetch time and the per-member render.

### 2026-09-12 - v4.63: the app keeps a log file, and a Portfolio diagnostic

User: *"now in the portfolio page there is nothing to show only showing Checking your
positions..."* (on Hermes, right after the v4.62 deploy).

The board could not be debugged from the laptop: the shell loads and then asks for
`/portfolio/list`, and whatever that request did on Hermes - a 500, a slow Cboe fetch, a
migration that did not apply - wrote its evidence to a console the Scheduled Task never
shows. Locally, v4.62 renders every edge case tried (no credit, expired, unknown ticker,
prefs never set, the migration replayed from `b9c0d1e2f3a4`), so the cause is in Hermes'
state, not the page code, and this release makes that state readable.

- **`dashboard.log` next to the app** (`app/main.py` `_attach_file_log`, run first in the
  lifespan). A 5 MB x3 rotating file mirroring the root logger AND uvicorn's (which does not
  propagate), so request tracebacks, alembic output and startup warnings land on disk on
  Hermes. Path was already gitignored. Soft-fail if the directory is not writable.
- **`deploy/portfolio_diag.py`** (read-only, run on Hermes with the venv python). Prints the
  DB URL, the alembic stamp against the expected head, every column v4.62 relies on and
  which are missing, each open spread, how long each Cboe chain fetch takes, and then renders
  the board in memory per member - printing the full traceback if it fails. Exits 1 on a
  missing column with the one-line remedy. Same shape as `matp_diag.py`.

Verified locally: on a pre-migration copy of the dev DB the diag reports the stamp
`b9c0d1e2f3a4`, lists the 12 missing columns and stops cleanly; after `init_db()` it reports
head `c0d1e2f3a4b5`, fetches MSFT in 1.5 s and renders the member's board in 0.1 s. The file
log appears on first startup under `TestClient`.

### 2026-09-12 - v4.62: Portfolio - legs as filled, daily position greeks, take-profit and DTE lines, Discord alerts

User: *"if the user has enter a trade, i need a function to put the trade into portfolio and
the system will monitor it ... For option you build the BPS first in which you will want user
to capture the leg the entered and the price. and the system will update the daily greek and
user will be able to set a parameter to role the position or action on it."* Then: *"option
first"* (stock positions deferred to a later release).

Most of this existed since v4.58; this release closes the four gaps between that page and the
request.

- **Legs captured as filled** (`_portfolio_list.html` entry form, `routes/portfolio.py`
  `portfolio_add`). Two leg boxes, SELL short put @ price and BUY long put @ price, per share as
  the broker shows them. The net credit is **derived** (short minus long) and shown live with
  the dollar credit, max loss and breakeven while typing; the server recomputes it and does not
  trust the box. A plain net-credit box remains for a member who only knows the net. New
  columns `option_spreads.short_price` / `long_price`. Validation names the actual mistake:
  one leg price without the other, or a long put that cost more than the short sold for (a
  debit, not a bull put spread).
- **Entry greeks stored as the baseline** (`short_entry_delta`, `long_entry_delta`,
  `entry_iv`, taken from the Cboe chain at the moment the trade is recorded, best-effort).
  The drawer shows "at entry: sold 205P @ 4.04, bought 195P @ 2.19, Δ 0.26 / 0.15, IV 33.7%",
  so the walk from entry delta to today's delta is visible rather than remembered.
- **Fuller daily greeks** (`spread_monitor.snapshot`, `spread_checks` +5 columns). Every check
  now also records the long leg's delta and IV, the **net position delta in share-equivalents**
  (`(long_delta - short_delta) x 100 x contracts`, always positive for a bull put), **position
  theta in $/day**, and the **share of the credit captured**. Rows show `netΔ +65` and `Θ +14/d`;
  the totals line sums both across the book; the drawer's history table carries all of them.
  Verified on the user's live NVDA 205/195P x6: netΔ +65.4, Θ +$14.3/d, mark 1.975 against the
  1.85 credit = -$75, which is the exact P/L on their moomoo screen.
- **Two more exit lines, on the winning side** (`bull_put.monitor`, pure; `trade_prefs`;
  per-trade overrides `profit_target_pct` / `dte_floor`):
  - **take-profit** - a fraction of the credit captured, default **50%** -> new state **`TAKE`**
    (emerald, urgent, counted by the nav badge and the banner);
  - **DTE floor** - days left at which to close or roll regardless of P/L, default **21**
    -> `CLOSE` on time alone, even with no quote that day.
  Both have a member default (`spread_profit_target_pct`, `spread_dte_floor` in `User.prefs`)
  and a per-trade override; **0 switches a winning-side line off** for that member/trade, blank
  falls back to the default. Near-misses (80% of the target, within 3 days of the floor) render
  as WATCH like the defensive lines do. **The losing side wins ties**: a spread past both its
  delta line and its profit target is graded ROLL/CLOSE, never TAKE, because the defensive word
  is the safer one for a day the quotes are contradicting themselves. Existing rows pick up the
  defaults automatically - one pre-existing dev-DB spread flipped to TAKE at 58% captured, which
  is the rule working, not a regression.
- **The sweep now honours each member's own defaults** (`spread_monitor.sweep` groups rows by
  user and reads `trade_prefs` per member). Before, the nightly job graded everyone against the
  playbook constants while the page graded against the member's settings, so the 06:00 verdict
  and the one on screen could disagree.
- **Discord push** (`deploy/portfolio_daily_check.py` `_post_discord`, new; `--no-discord` to
  skip). When the nightly sweep finds anything at a line it posts ONE embed to the existing MATP
  webhook: defensive rows (CLOSE, then ROLL) before TAKE, each with DTE / Δ / P/L / % of credit
  or % of max loss and the verdict's instruction, coloured by the worst state, linking to
  `/portfolio`. Soft-fail; the sweep's exit code never depends on it. Nothing is posted on a
  quiet day - the absence of a message is the signal that nothing needs doing.
- **Migration `c0d1e2f3a4b5`** (chained off `b9c0d1e2f3a4`): 7 nullable columns on
  `option_spreads`, 5 on `spread_checks`, column-existence guarded like its predecessor so the
  Hermes DB upgrades idempotently at the next app start. No manual step on deploy.

Verified against a scratch copy of the dev DB with the login dependency overridden: migration
applies to head `c0d1e2f3a4b5`; the NVDA legs post derives credit 1.85 and stores live entry
greeks; the three validation paths and the net-credit-only path behave; the list renders the
new cells; prefs and per-trade lines round-trip (0 stored as off, blank clears); a real sweep
writes the fuller check row; the Discord embed builder orders ROLL before TAKE with the webhook
stubbed; the badge counts TAKE as urgent; the chart route still resolves. Test rows removed
afterwards.

### 2026-09-11 - v4.61: Run MATP on the fund chart, and a header-less pop-out

User: *"i did not see the calculate MATP and MBP in the chart in the sector ETFs. Also when i
click on the ticker with the new windows pop up, do no show the heading and menu"*

- **Sector ETFs fund chart now has `↻ Run MATP` too.** v4.60 hid it for a fund on the reasoning
  that a fund has no analyst targets; the user wants the button there regardless. Nothing else
  had to change: the agent already skips a ticker with zero post-earnings targets and the
  button already reports that as `✓ No MATP`, so the worst case is an honest "nothing found",
  not a hang. `_sector_chart.html` sets `chart_matp_run = true` unconditionally and
  `sector._chart_ctx` no longer computes `is_etf`.
- **The holdings pop-out window is chart-only** — no site header, no menu, no user dropdown.
  New `chromeless` context flag honoured by `base.html` (the header block is skipped, everything
  else — Plot-on-TV / watchlist handlers, scrollbar rules, chart library — stays), passed by
  `/sector/chart-window`. The chart box grows to `100vh - 1.5rem` to use the freed space.

Verified through the app with the login dependency overridden (dev DB): the pop-out renders
with no `<header>`/`<nav>`/Logout and with the Run MATP + Plot on TV controls; `/sector/chart`
for XLK now carries Run MATP; `/sector` itself still renders its header.

### 2026-09-11 - v4.60: Run MATP from the chart

User: *"in the chart, i want a button run to calculate MATP and MBP"*

**A `↻ Run MATP` button in the chart toolbar** (`↻ Recalc MATP` when the ticker already has
one). It cannot calculate anything itself — this app runs no LLM and fetches no analyst
targets — so it queues the same ticker request the Nous agent already works, and then
**watches it**: `⌛ MATP queued` → `⌛ MATP running 1/1` → `✓ MATP 412.50`. When the result lands,
the chart **redraws its MATP / MBP lines, legend numbers and Plot-on-TV levels in place**, no
reload (the analyst band is server-rendered and still needs one; the tooltip says so). The
agent polls about every 10 minutes, so "queued" is a real wait, and the tooltip says that too.

- Opt-in per page (`chart_matp_run`): Watchlist pane, Sector & Industry chart and the holdings
  pop-out window, Company, Curated, Portfolio. **Not** on the Sector ETFs tab — a fund has no
  analyst targets, so the agent could never finish the run (`sector._chart_ctx` decides
  `is_etf`) — and not on `/matp/<sym>`, which already has *Request refresh*.
- New `POST /matp/<sym>/run` and `GET /matp/<sym>/run-status` (JSON), open to any approved
  member exactly like the existing `/matp/run-ticker`. Both go through `_enqueue`, so clicks
  never duplicate: a second click, or a second member, joins the request already in flight.
- The chart checks the status on load, so a run someone else queued shows up without a click.
  Polling is calm (30s queued, 15s running) and stops on done, failed, the chart being swapped
  away, or a **stuck** run — pending 15+ min or running 8+ min without progress, the same rule
  the Watchlist runs panel uses — which shows `⚠ MATP stuck` and points at Agent status rather
  than polling an offline agent forever.
- No agent change: it already processes ticker-scope requests.

**Found in testing and fixed before shipping:** the status query picked "newest by
`created_at`", while de-duplication looks for any OPEN request. A re-queue rewrites
`created_at`, so a stuck request could hide behind an older finished run — the button said
"done" while clicks were (correctly) held on the open request. It now reports the open request
first, else the newest by id, so the button always describes the request a click would join.

Verified through the real app with login and the agent's API key overridden (dev DB only, test
rows removed afterwards): queue → de-dupe → bad symbols rejected → the agent's
`/api/refresh-queue` sees it → running 0/1 → `/api/matp` push + done returns MATP/MBP → a new
run after done queues again → a 20-min-old pending run is flagged stuck and not duplicated.
In the browser, on BAP (no MATP on record) with the agent simulated through its real endpoints:
`↻ Run MATP` → `⌛ MATP queued` → `⌛ MATP running 0/1` → `✓ MATP 400.00`, legend 400.00 / 347.83,
both lines drawn and Plot on TV relabelled, no reload. XLK renders no button. All 17 inline
scripts on the rendered pages pass `node --check`.

### 2026-09-11 - v4.59: Sector ETFs shows what each fund holds

User: *"in the sector ETF tab, i need to have a right panel to show the list of component
tickers in that ETF and sort by performance and when i click the tickers i will open into a
chart into a new window, same chart function."* (Also asked mid-turn for SPY and QQQ on the
tab — already there since v4.53.)

**Chart left, the fund's holdings right.** The Sector ETFs pane is now a row: the ETF chart,
and a panel listing that fund's holdings with weight and a performance column, sorted best
first by **1D / 1W / 1M / 3M / YTD**, or heaviest first by **Wt**. It follows whichever ETF is
charted (button, structure chip, or the rotation re-sort), and the sort last picked is kept per
browser so every fund is read on the same clock. The structure strip stays full-width above both.

- **Real holdings, from the issuer.** State Street's daily workbook for the eleven sector SPDRs
  and SPY; Invesco's JSON for QQQ. NOT inferred from a screener filter, which would have been one
  request: Finviz "Technology ∩ S&P 500" returns 86 names against XLK's 73 real holdings, so the
  panel would have listed stocks the fund doesn't own, with no weights. Parsed with the standard
  library (an .xlsx is a zip of XML) — `openpyxl` is not a platform dependency. 12h cache, and a
  blocked issuer serves the last good copy, marked as such, rather than an empty panel.
- **Performance, from Finviz**, one walk per index (S&P 500 covers every SPDR holding, Nasdaq-100
  covers QQQ), cached 15 min and shared by all thirteen funds. The S&P walk is ~25 pages, so on a
  cold cache it runs in a background thread: the panel shows holdings with weights immediately,
  polls every 2.5s, and swaps the numbers in when they land (~35-40s after a restart, then instant).
- **Clicking a holding opens its chart in a new window** — `/sector/chart-window`, a full page that
  renders `_sector_chart.html` itself, so it is the same chart: drawing tools, trade-setup editor
  with Curate setup, Plot on TV. One window per ticker, named after it, so re-clicking focuses the
  open window instead of stacking duplicates. Keyboard: Enter/Space on a focused row.
- New `app/services/etf_holdings.py`, `_sector_etf_holdings.html`, `sector_chart_window.html`;
  routes `GET /sector/etf-holdings` and `GET /sector/chart-window`, sharing one `_chart_ctx` with
  the inline Chart tab so the two can't drift.

**Found and fixed while testing, before shipping:**
- *QQQ listed a futures contract as a holding* (`NQU6`). Invesco's own security-type code is now
  allow-listed — COM, ADR, DRNY — which also keeps ASML, ARM and PDD. A common-stock-only filter
  would have silently dropped those three real Nasdaq-100 companies. Backstop in both parsers: a
  ticker ending in a digit is a contract, never a US equity.
- *SPY listed a phantom `2602335D`* — a zero-weight Hologic contra placeholder. Tickers not shaped
  like a US equity are skipped at the one choke point both parsers share.
- *BRK.B (XLF's largest holding, 11.5%) had no performance.* Finviz spells share classes `BRK-B`
  and the new parser only allowed dots (fixed in `resources/finviz_screener.py`). The chart links
  use `BRK-B` too, since that is how Yahoo spells it; the mapping lives in this service, not in the
  shared price fetch, because a dot on Yahoo can also be an exchange suffix (`RY.TO`).
- *A sort clicked while the panel was loading could be undone* by an in-flight poll landing after
  it (1D clicked, panel stayed on 1W). Pills now abort an in-flight poll and a poll is dropped
  while a pill request is out (`hx-sync`), so the click always wins.

Verified on a live-data harness (FastAPI `dependency_overrides` standing in for login, never
committed): all 13 funds parse (XLK 73 holdings / 99.93% weight, SPY 503, QQQ 102 — one-for-one
with Finviz's 102-row Nasdaq-100), XLF 76/76 and SPY 503/503 priced, sort persists across funds,
1D clicked mid-load stays 1D, and a row click calls `window.open('/sector/chart-window?symbol=NBIS',
'th_chart_NBIS', …)`, whose page renders the full chart.

### 2026-09-10 - v4.58: Portfolio - open spreads, on the Curated chart, checked daily

User: *"I need a portfolio menu ... monitor my trade ... the same chart in the curated,
per user ... capture my strike price and expiry so that it will mark in the chart ...
monitor if the delta has reached to 30 then i may want to roll it ... roll or exit if
I suffer 20% of my max loss ... monitor for me on daily basis."*

**New top-level menu `Portfolio` (`/portfolio`), per member.** A member records the bull
put spreads they already opened in their own broker; TradeHunter grades each one every
day against two independent exit lines and says what to do about it.

- **Two exit lines, not one** (`services/bull_put.py` `monitor()`, new and pure):
  - short-put **delta** reaching the roll line, default **0.30**;
  - unrealised loss reaching **20% of max loss**.
  They catch different failures. Delta fires early on a slow drift towards the strike;
  the loss line fires on a gap that blows through it before delta has had a day to
  register. Measured on live NVDA data during development: a 0.13-delta position was
  already down 21% of max loss - delta-only monitoring would have said "hold".
  Past a line the action still depends on time left: **>30 DTE -> ROLL**, else **CLOSE**.
  A near-miss renders as **WATCH** rather than silence, because the point of a daily
  check is to see it coming.
- **The 20% figure is the sizing rule restated.** `bull_put`'s entry rule already sizes
  so that 20% of max loss stays under 2% of net liquidation; stopping out there caps the
  trade's damage at that same 2%. One decision, expressed at entry as size and in flight
  as a stop.
- **Quotes come from Cboe's public delayed feed, SERVER-side** (`services/option_quotes.py`,
  new). It carries real greeks - `delta`, `iv`, bid/ask, open interest - per contract, with
  no key and no broker session. **This is what makes the daily check possible at all:**
  the existing TWS bridge lives on `127.0.0.1` and the server can never reach it, so a
  bridge-only monitor would only ever check on days somebody opened the page. Verified
  against a broker screen on 2026-09-10: MSFT spot 491.635 to the cent, 460P delta -0.0637.
  ~15 min delayed, which is irrelevant to a once-a-day management decision.
- **Per-trade and per-member thresholds.** Defaults live in `User.prefs` via
  `services/trade_prefs.py` (`spread_roll_delta`, `spread_loss_stop_pct`); a single trade
  can override both (`option_spreads.roll_delta` / `.loss_stop_pct`). The Options tab's
  `bull_put.review()` is deliberately UNCHANGED and still implements the playbook's
  0.35-0.40 - the member's 0.30 is a tighter choice, not a correction, and the page says so.
- **A daily history, not just a reading** (`spread_checks`, new table). One row per spread
  per trading day, keyed on the **ET** date because a Malaysian evening is already tomorrow
  in New York. Upserted, so opening the page ten times does not invent ten observations.
  "delta 0.28" means little; 0.11 -> 0.14 -> 0.19 -> 0.28 is a trade walking to its strike,
  and only the series shows it. Rendered as a sparkline on the row and a table in its drawer.
- **The chart is Curated's chart**, same component and same expand gesture. What it paints
  is different: **short strike** (rose, solid), **breakeven** (amber, dotted), **long
  strike** (slate, dashed), and the **expiry as an `EXP` badge on the date axis** next to
  the earnings `E`. Strikes are price lines, never a drawing - a position is a fact, so
  nothing on this chart can edit it. The autoscale was taught to keep the strikes in view
  (`spreadLevels`), since they usually sit well below the recent range.
- **Nav badge.** `Portfolio` carries a count from every page - rose for at-a-line, sky for
  approaching, plus an amber `!` when the sweep has not run today. An empty badge means
  "nothing to do", never "the check never ran". It reads stored rows, never live quotes.
- **The daily sweep is a scheduled task, not a thread** (`deploy/portfolio_daily_check.py`
  + `deploy/setup_portfolio_check_task.ps1`). A background task inside uvicorn dies with
  the worker, doubles up under multiple workers, and is invisible when it fails; a task has
  an exit code and a log. Runs 06:00 local on Hermes = 17:00-18:00 ET, after the close and
  still the same ET day, on both sides of the US DST switch.
- **Nothing here places, modifies or cancels an order.** Tracking only; the fill and the
  exit happen in the member's own broker, by their own hand.

Bugs found and fixed while building this:
- `onclick="event.stopPropagation()"` on a row's action buttons also stopped the event
  reaching the delegated document handler, so the drawer button silently did nothing.
  Replaced with an HTMX trigger filter (`click[!event.target.closest('.pf-actions')]`),
  which leaves the event intact.
- The light theme only remaps the bare `-300` text shades; the action banner had been
  written at `-100`/`-200` with opacity suffixes and fell through unremapped, rendering
  pale pink on pink in day mode.
- Alembic's `env.py` calls `fileConfig()`, which disables existing loggers and resets the
  root level - the sweep ran correctly and reported nothing.
- The check-history table's headers were off by one against its columns.

### 2026-09-10 - v4.57: the analyst band collapses, and the chips stop depending on it

User: *"I need MATP and MBP progress bar to be collapsed so that I have more space for
the chart."*

- **The band is now a `<details>`, closed by default**, on every chart that has one
  (Watchlist, Sector, Company). Closing it hands **101px** straight back to the
  candles — measured at 1280x800 on the Sector chart: **300px open, 401px closed**.
- **Collapsed, not removed.** The summary line keeps what you actually glance at —
  `Analyst range · MBP 591.30 · MATP 680.00 · 6 targets` — so the closed state still
  says where consensus sits, and the shaded bar with its per-analyst lines is one
  click away. The open/closed choice is remembered per browser, so anyone who wants
  it open keeps it open.
- **Toggling dispatches a `resize`.** The band shares a flex column with the chart,
  so its height goes back to the candles — but lightweight-charts only re-measures on
  a resize event, and without one the chart kept its old height and left a gap.
- **Fixes a regression from v4.56:** the pattern/trend chips and the *Analyst targets*
  button were nested inside the `chart_band` test, so turning the band off on Curated
  silently took the chips with it. They have nothing to do with analyst coverage. The
  chips now render whenever there are patterns, on every page; the *Analyst targets*
  button stays tied to the band, since that is what it opens.

Verified at 1280x800 on the Sector chart: closed by default at 33px with the numbers
on the summary and the shaded bar hidden; opening restores the bar and drops the
candles to 300px; closing returns them to 401px, and the choice round-trips through
localStorage both ways. Curated re-checked: chips present again, band and targets
button correctly absent, chart still 406px.

### 2026-09-10 - v4.56: Curated loses its chrome, and its levels stop moving by accident

Three asks on the Curated page, all in the same direction — the page is for reading a
call, so anything that isn't the call gets out of the way.

- **Heading and description removed** (*"remove the curated heading and
  description"*). The nav already says which page this is, and the paragraph was
  written for a first visit; on every visit after that it only pushed the chart down
  the page. Where a call comes from is still explained in the empty state, which is
  the one place it's actually needed.
- **The analyst band is gone from this chart** (*"remove MATP and MBP bar below the
  chart in the Curated chart"*) — `chart_band = none` in `_curated_chart.html`. That
  strip answers "where does the street think this goes?", a Watchlist/Company
  question; here it competed with the setup's own shading for the same glance. The
  MATP/MBP reference lines drawn on the chart itself are untouched, as is the band on
  every other page.
- **The setup is editable but no longer draggable** (*"the shaded line should be fixed
  and not movable by mouse, only changing the value in the box will move the shaded
  levels"*). New `chart_setup_locked`, set only by the Curated chart. `beginGrab()`
  refuses a grab on a `trade` drawing when it's on — body and handles alike — and
  returns false so the gesture falls through to the chart and the pane still pans.
  These levels are a recorded call: nudging one by a pixel while panning is easy to do
  by accident and impossible to do precisely, so typing the number is now the only way
  to move it. Double-click still opens the editor, and saving a revision is unchanged.
- **The lock removes the affordance too, not just the action.** The hover cursor no
  longer turns to `move`/`grab` over a locked setup — offering a grab cursor and then
  refusing the drag reads as a broken chart rather than a deliberate lock.

Verified in a browser at 1280x800: no `<h1>`, no description text, no "Shaded =
analyst low-high" strip, chart still 406px with live candles, and `SETUP_LOCKED` true.
Sweeping 441 hover points across the whole chart, the cursor never once offered
`move` or `grab` — the setup advertises no drag anywhere. Other pages are unaffected
by construction: the flag is false there, so both new branches are inert.

### 2026-09-10 - v4.55: the Curated chart gets its height back

User: *"in the curated page, I need the chart to be expanded. in a smaller screen, it
will be squeezed."*

Measured before touching anything: on a 1280x800 window the Curated pane gave the
candles about **110px**. The pane is a fixed height and carries more furniture than any
other chart here — revision header, drawing toolbar, zoom row, EMA/ATR legend, pattern
chips, analyst band — and the candles were the only part with nothing holding them up.

- **The real small-screen bug: the price area could not grow below `lg`.** It was
  `min-h-[240px] lg:flex-1`, so under 1024px it had a floor and *no flex-grow at all* —
  a taller pane made the furniture roomier and left the candles at exactly 240px
  forever. That is the "on a smaller screen it will be squeezed" report, and it is why
  making the pane taller alone would not have fixed it. `flex-1` now applies at every
  width (as does `min-h-0` on the two wrappers above it); the 240px floor still
  guarantees a usable chart when the pane really is short.
- **A floor under the candles on this page.** New optional `chart_price_min` on the
  chart component, set to `lg:min-h-[300px]` by the Curated chart only. Every other page
  keeps `lg:min-h-0` and is untouched.
- **The pane scrolls instead of clipping** (`overflow-y-auto`, was `overflow-hidden`) and
  is taller: `h-[68vh] min-h-[460px]`, was `h-[52vh] min-h-[340px]`. On a short screen
  the furniture scrolls; the chart keeps its height.
- **An expand control (⤢)** on the pane: the chart fills the window, Esc or a second
  click restores it. The choice is remembered, because the whole list re-renders on a
  month change or a saved revision and silently collapsing the pane you were working in
  would be worse than not having the button. It fires a `resize` so lightweight-charts
  re-measures — without that the candles keep the old width in the new box.

Measured after, on the same 1280x800 window: candles **405px** normal, **645px**
expanded (from ~110px). On a 373px-wide phone viewport: **271px** normal, **498px**
expanded — where before it was pinned at 240px no matter what. Sector ETFs tab
re-checked at 401px with its chart intact, so the shared component did not regress.

### 2026-09-10 - v4.54: the chart monitors swing structure (HH/HL vs LH/LL)

User: *"in the sector ETFs I need the system to be able to detect the chart formation.
I need the chart to always monitor — Higher High, Higher Low = Bullish Trend / Lower High
or Lower Low = Momentum Deceased."*

- **`services/structure.py`** — the rule, implemented once. `classify(bars)` finds
  confirmed daily swings via the existing `resources.patterns.find_pivots`
  (`left=right=5`, the daily setting its own docstring recommends), compares the last
  two swing highs and the last two swing lows, and returns the verdict plus the four
  pivots it was read from.
- **The two halves of the rule are not symmetric, and the code follows that.** Bullish
  is an AND (higher high *and* higher low); deceleration is an OR (*either* a lower high
  *or* a lower low). So a leg that prints a higher high but a lower low is NOT bullish —
  the lower low alone decides it. The classifier tests the OR first. Both asymmetric
  cases are covered in the verification below.
- **Kept separate from the EMA-stack `trend`** already on the boards
  (`Uptrend/Sideways/Downtrend`). They answer different questions and can disagree
  honestly — price above a rising EMA20 while printing a lower high is exactly the early
  warning this rule exists to catch, and collapsing them would hide it.
- **On the chart:** a verdict chip in the header (green *Bullish Trend* / amber
  *Momentum Decreased*), and a marker on each of the four swings — the two deciding
  swings coloured by verdict, the two prior ones grey as the reference. A label saying
  "lower high" is an assertion until you can see *which* high it means. The verdict
  rides along on `/matp/{sym}/prices`, computed from the bars that response already
  carries, so it costs **no extra network call** and can never disagree with the candles
  drawn beside it. Every chart on the platform gets this, not only the Sector tab.
- **On the Sector ETFs tab:** `/sector/etf-structure` monitors all thirteen symbols at
  once (11 sectors + SPY/QQQ), grouped bullish / decelerated / unclear rather than listed
  in sector order — the useful question is which names sit on each side of the line.
  Each chip carries its evidence in the tooltip (which swings, and what they moved from
  → to); clicking one charts that ETF as a pinned selection. The strip self-polls every
  5 min so the monitoring is continuous, as asked, and lives in its own element rather
  than painting badges onto the ETF buttons — those are re-ordered client-side by
  `syncEtfOrder()` and deliberately never rebuilt, so an HTMX-swapped monitor owning
  them would fight that.
- **Confirmation lag is surfaced, not hidden.** A swing high is only a swing high once
  5 later bars have printed lower highs, so the newest pivot lags a few days. The
  alternative repaints — today's high would read as "a higher high" until tomorrow
  undoes it. Both tooltips say so.
- Live daily bars throughout (`services.prices`, Yahoo), never parquet — this is an
  operational "now" view, per the CLAUDE.md scope rule.

Verified — the rule on synthetic zigzags where the answer is known: HH+HL → Bullish
Trend; LH+LL → Momentum Decreased; **HH but LL → Momentum Decreased**; **LH but HL →
Momentum Decreased**; too little history → Unclear. And on live data: SPY *lower high
and lower low* (779.37→775.30, 762.04→759.48), QQQ and XLK *lower high*, XLE and XLV
*higher high and higher low*. `/sector/etf-structure` renders 13 chips including SPY and
QQQ; `/matp/SPY/prices` carries the verdict with a timestamp on every pivot (the chart
markers need one).

### 2026-09-10 - v4.53: SPY and QQQ on the Sector ETFs tab

User: *"in the sector ETF i need QQQ and SPY to be listed."*

- **`services/etf.py::INDEX_ETFS`** — a new, separate list (`SPY` S&P 500, `QQQ`
  Nasdaq-100) rendered as a SECOND group of buttons on the tab, after the eleven
  sectors and after the `SPDR S&P US sectors` caption, which now reads as the divider
  between the two groups.
- **Deliberately NOT added to `ETF_UNIVERSE`**, even though that would have been the
  one-line change. That constant drives three things where an index is wrong rather
  than merely untidy: `rrg()` / `etf_leaders()` measure every row RELATIVE TO SPY, so
  SPY's own row would be a flat RS-Ratio of 100 forever and QQQ would rank as a 12th
  "sector" competing with the eleven it overlaps; `sector_returns()` and the left
  panel's quadrant grouping feed the tab's button ORDER (`panel_symbol_order`); and
  `services.industry.sector_industries()` is prewarmed per `ETF_UNIVERSE` symbol,
  where an index has no industry breakdown. Charting an index is a presentational
  need, so it got its own list.
- **The client-side re-sort leaves them alone by construction.** `syncEtfOrder()`
  keeps the sector buttons in the left panel's rotation order by moving each one
  *before the first `<span>`*; the index buttons live after that caption and are
  never in the panel's order list, so they stay put — there is no quadrant to sort
  an index by. `firstEtf()` (the tab's default selection) still returns a sector.
- Both chart through the existing `/sector/chart` endpoint with no special-casing —
  no MATP row simply means the price-only chart, exactly as for any uncovered ticker.

Verified: `/sector` lists 13 buttons (11 sectors in rotation order, then SPY, QQQ)
with the caption between the groups; `/sector/chart` returns 200 and a chart for SPY,
QQQ and XLK; `ETF_UNIVERSE` still has exactly 11 symbols and contains neither index.

### 2026-09-08 - v4.52: moving the level restarts the stop at 1xATR

User: *"when the level i change, the SL should be change based on entry - 1 ATR."*

This REVERSES the v4.47 rule that a stop, once set, was absolute and survived the level
moving. That was defensible — a stop belongs to chart structure — but it meant re-anchoring
a setup carried over a risk measured against a level you had just left.

- **Anything that moves the level re-seeds the stop** at `entry − 1×ATR(14)`: the Level
  field, the Offset, the Support/Resistance flip, and dragging the setup on the chart.
  `deriveTrade()` takes a `resetStop` option and every one of those callers passes it.
- **Typing a stop, or dragging its handle, still pins it** — and the target re-prices at
  your R multiple, as before. So the order of work is: put the level where you want it,
  then tune the stop.
- Body-drag no longer translates the stop along with the shape (v4.50 did). One rule for
  "the level moved" is easier to predict than two.
- `apply()` now knows WHICH field was touched, because after a level move the Stop box on
  screen holds a number measured against the old level. It is rewritten with the re-seeded
  stop — without that, the next edit to any other field read the stale value back and
  silently undid the reset. That bug was caught in testing, not shipped.

Verified on BAP (ATR 10.27): Level 345 → 350 moved Entry to 351.05 and the stop to 340.78
(= entry − 1 ATR) with the field following; nudging R to 3 left the stop alone; typing
344.00 pinned it at 7.05/share; the Support → Resistance flip put the stop 1 ATR *above*
the entry and flipped the readout to Short.

### 2026-09-08 - v4.51: revisions are child rows of the call

User: *"i need the revisions to be shown as child item and when clicked will be shown in
chart."*

The versions of a call were a panel of chips behind a `↻` button — a separate widget with
its own layout, so comparing three versions meant reading three little pills.

- **Each version is now a `<tr>` under its call**, indented and aligned to the same
  columns, so you read straight down Entry / Stop / Target to see how the plan moved.
  A chevron in the ticker cell shows and hides them, and only appears when there is more
  than the opening version — a lone child row repeating its parent is noise.
- **Clicking a child row charts that version** (`/curated/chart?rev=`), exactly as
  clicking the parent charts the current one (`?row=`). The row on the chart is marked
  with a sky rule down its left edge, because a table of near-identical versions
  otherwise cannot say which one you are looking at. Each child also gets its own
  TV-plot control, tagged `#n` for superseded versions.
- **Each version carries its own R:R and share count** — the point of reading them side
  by side is seeing what each one would have committed. The trailing columns (triggered /
  fill / exit / % / R) stay EMPTY on purpose: those are judged from the current levels
  against real bars, and a superseded version was never traded, so filling them in would
  invent a result that never happened.
- **No request on expand.** New `services.curated.revisions_for_many()` fetches every
  call's history in ONE grouped query with the list, rather than a query per row or a
  round trip per chevron. `GET /curated/{id}/revisions` and `_curated_revisions.html` are
  deleted with the chip panel they served.

### 2026-09-08 - v4.50: revise a call on the Curated chart itself

User: *"in the curated chart when i amend the SL and level it does not show the save
button and did not record the revisions."*

v4.49 put `Save revision` in the setup editor, but only where a setup could be DRAWN.
The Curated page painted its call as read-only price lines, so there was nothing to open
an editor on — the one page whose whole purpose is reconsidering a call was the one place
you could not.

- **The call now mounts as an editable trade setup** (`chart_setup_seed`). Double-click it
  and the usual editor opens on the stored levels — Level, Offset, Stop, `:R`, and the
  sizing block — with `⚑ Save revision` at the bottom. The read-only lines are dropped
  while the setup is up: two sets of Entry/SL/PT at the same prices, one of which moves as
  you drag and one of which does not, reads as a bug. The stored values stay in the header.
- **The seeded setup is ephemeral.** `chart_curated_row` puts the drawing layer in a mode
  that neither loads the symbol's drawings nor writes any — otherwise reading a call here
  would silently put its annotation back on the Watchlist and Sector charts, which
  deliberately show only a badge, and leave a copy that stops agreeing with the call the
  moment either is edited.
- **The save targets that row by id**, not "the newest call on this ticker" — the newest
  may be a different idea, and revising it would rewrite the wrong one. `curated_on` is
  untouched, as everywhere else.
- **The page re-renders around the call you edited.** The chart emits
  `tst:curated-revised`, `curated.html` re-requests the panel, and `GET /curated/list`
  gained a `row` parameter that pins the chart pane to that call instead of letting it
  jump back to the top of the list. Table, chart header and revision history update together.

Verified: amending Level 339.75 → 345.00 and SL 325.00 → 332.00 saved revision 3
(Entry 346.03 / SL 332.00 / PT 374.10, R:R held at 2.0, Qty 142), the header showed
`revision 3 · current`, the history kept all three, `/drawings/BAP` stayed empty, and the
Sector chart's badge picked up the new levels.

### 2026-09-08 - v4.49: a curated chart wears a badge, not an annotation

User: *"when a revision is made on a curated item, show the save button and the revision
will be saved and shown on the page of that item. when an item is curated and stored from
the Sector and Industry or the watchlist chart, do not display curated annotation on chart
of the page, only show a icon that the chart has been curated and when click the icon then
the latest version of the curated annotation will be shown on chart."*

- **The curated setup comes off the chart.** On a successful curate the trade-setup
  drawing is deleted and a **`⚑ Curated`** badge appears in the chart toolbar. The chart
  is for finding the next idea; a permanent annotation of the last one is in the way of
  that. Clicking the badge paints the latest curated levels as read-only price lines
  (`Entry ⚑ / SL ⚑ / PT ⚑`, same colours the setup used) and clicking it again hides
  them; its tooltip carries the levels, the date and the revision count. Price lines, not
  a drawing — a drawing would be editable and saved against the symbol, and would then
  drift away from the call it claims to show. The badge is present on load for any
  already-curated ticker, and the price axis opens to include the lines when shown.
- **The same button now saves revisions.** In the setup editor it reads `⚑ Curate setup`
  on a ticker with no call and **`⚑ Save revision`** on one that has, because a second
  call on the same ticker would compete with the first rather than replace it. A revision
  keeps the original `curated_on` — the call is still judged from the day it was actually
  made, and a new call would reset that clock and quietly launder a losing idea into a
  fresh one. It lands in that item's history on Curated as a `chart` revision.
- New `GET /curated/for-symbol/{symbol}` (newest call on a ticker, with its current
  levels and revision count) drives both the badge and the button label.
  `POST /curated/from-chart` takes an optional `row_id` and revises instead of adding;
  `services.curated.update()` takes a `source` so a chart-made revision is recorded as
  one; new `services.curated.latest_for_symbol()`.
- The drawing is deleted only on SUCCESS — a rejected call keeps the work that produced it.

### 2026-09-08 - v4.48: curate from the setup box; Curated becomes a chart page

User: *"the Curate Setup should be in the Trade Setup box not the chart left top. Also
remove the Curate first curate button. In the curated page i want to have the TV chart
on screen. when i click of the curated item, it will show up in the chart. By default
when the curated is open, it will be the default month selected. remove the first pane;
on the curated, all curation must be either from the Sector and industry chart or the
Watchlist chart."*

**Curating now has exactly one door, and it is on a chart.**

- **`Curate setup` moved into the trade-setup editor**, above `Delete`. It acts on one
  setup, so it belongs beside that setup's own numbers — and there it can never be
  pressed with nothing drawn, which is why the toolbar chip had to hide and show itself.
  The moderators' `📋 Curate → new study` button next to it was removed outright;
  `/studies/curate` still exists and is still reachable from `/studies`.
  `chart_curatable` is gone from every chart template as dead config.
- **The hand-typed "add a call" form on Curated is gone**, and `POST /curated/add` with
  it. Typing three numbers with no chart in front of you is how levels that never made
  sense got onto the list; every call now arrives through `/curated/from-chart`, so it
  carries a support/resistance level and an ATR-sized stop. Editing an existing call's
  levels is untouched — that is a correction, not a new call conjured from nothing.
- **Curated has a chart pane, always on screen.** Clicking any row puts that call on it
  (`GET /curated/chart?row=<id>`, resolving to the current revision); the revision chips
  still swap the same pane by `?rev=<id>`. The chart no longer mounts inside an expanded
  history row, which means only ONE can exist — `_price_chart.html` addresses `#priceChart`
  by fixed id, so two would have silently fought over it. The row's `hx-trigger` filters
  out `.cur-actions`, so the TV / history / edit / delete controls still do their own thing.
- **Opens on the current month** instead of "All", where today's calls land. An absent
  `month` now means "first open"; `All` says so explicitly with `month=0`.

**Bug found and fixed while testing this:** SQLite ignores `ON DELETE CASCADE` unless
`PRAGMA foreign_keys=ON`, and nothing set it — so deleting a curated call left its
revisions behind, and SQLite's rowid reuse then handed those orphans to the next call
created. A freshly curated BAP was showing three NVDA revisions in its history, and
clicking one charted NVDA's levels under BAP's name. `app/db.py` now sets the pragma on
every SQLite connection (Postgres has always enforced it), and migration
`a8b9c0d1e2f3` purges what the old behaviour left — both true orphans and the ones
already adopted, which are identifiable because a revision can never predate the call it
belongs to. Same latent fault covered `user_watchlist`, `chart_drawings` and
`curated_tickers` on user deletion.

### 2026-09-08 - v4.47: type your own stop, and get a share count

User: *"in the trade setup i need to be able to manually set the stop loss which will
auto set the PT based on 1:2 risk ... i need to be able to set user's NLV so that user
can set 1% or 2% of the NLV to use for the trade and once the entry and SL is set, the
windows will auto calculate the quantity to buy ... the NLV and the risk % is preset and
user can amend it in the windows and also can be edited in the curated."*

**The stop became an input, and the plan became a size.** Until now the trade-setup
editor derived all three prices from the level: the stop was always 1×ATR(14) and could
only be nudged by dragging its handle on the chart, and nothing anywhere said how many
shares to buy.

- **Stop is typed, target follows at your R multiple.** The editor gains a `Stop` price
  field next to an `:R` multiple (2 = the 1:2 default). Typing a stop re-prices the
  target at `entry ± R × |entry − stop|`, so a 1:2 setup stays 1:2 while you hunt for
  the right stop. The stop stays an ABSOLUTE price — it belongs to the swing it sits
  under, so moving the level re-prices the entry and target around it rather than
  dragging it off its structure. Sliding the whole shape still takes it along, and a
  level dragged past the stop re-seeds it at 1×ATR rather than leaving an impossible
  trade. Persisted as `sl` + `rr` (`slDist` was tried first and dropped: it made the
  Stop field lie about what it meant).
- **Position size.** A `Position size` block holds the member's account value (NLV) and
  risk %, and the readout gains `Quantity` plus a line spelling out
  `qty × entry = cost · risking <budget> (N% of account)`. Size is
  `NLV × risk% ÷ |entry − stop|`, floored to whole shares — rounding up would spend more
  of the risk budget than was allowed. No account value on file shows a dash, not a
  zero: "tell me the account" and "this trade is too big" are different answers.
- **One set of preferences, two surfaces.** New `app/services/trade_prefs.py` owns the
  offset / NLV / risk % triple (in `User.prefs`, so no migration) and the sizing maths.
  `/drawings/trade-offset` becomes `GET|PUT /drawings/trade-prefs` carrying all three.
  Curated gains a sizing strip and a `Qty` column reading the SAME service via new
  `POST /curated/prefs` — so the quantity on a drawing and on the call it became are one
  number by construction. Editing the account in either place moves both.
- Quantity is DERIVED per read, never stored on a curated row: raising the account
  re-sizes every open idea at once, which is the point of holding it as a preference.

### 2026-09-08 - v4.46: Curated pushes the setup to your own TradingView

User: *"in the curated i need the TV chart show the curated setup"*

**The TV button now carries the levels.** Until now "Plot on TV" only ever sent a
symbol plus MATP/MBP, so opening a curated call on TradingView showed the ticker but
none of the trade you had actually called — you re-drew Entry / SL / PT by hand every
time.

- `_price_chart.html` — when the pane is showing a curated revision (`chart_levels`),
  the `.tv-plot` control gains `data-entry` / `data-stop` / `data-target` / `data-tag`
  and relabels itself **"Plot setup on TV"**. Everywhere else it is unchanged. Levels
  go over at 4dp so the bridge, not the template, decides display rounding.
- `_curated_list.html` — every row gets its own small ▧ TV control with that row's three
  levels, so a call goes to TradingView without first expanding its revision history.
- `base.html` — `plotOnTV()` forwards the three levels (all-or-nothing: a setup is only
  ever sent as a complete trade) plus the optional revision tag, and the toast now says
  *"setup"* / *"setup + MATP/MBP"* so you can tell what actually got drawn.

Colours match what this app's own chart paints — entry sky, stop red, target green —
so the two charts read identically. Needs TV bridge **v1.2.0** (see
`resources/tradingview-mcp/bridge/README.md`); an older bridge ignores the new params
and still plots the symbol.

### 2026-09-08 - v4.45: a trade setup is built from a support / resistance level

User: *"when click trade setup, the window only show me the support level and the
entry stop and target will be adjusted based on the support level ... each user will
have its own entry from the support or resistance level ... default use 0.3% ... make
the trade setup window bigger ... remove the vertical lines only use the horizontal
PT, entry and SL with the colour shading ... the whole chart will auto zoom in."*

**One price in, three out.** The editor no longer takes an entry, a stop and a target
as three independent numbers. You give it the LEVEL that actually matters -- the
support you expect to hold or the resistance you expect to cap -- and it derives:

    entry  = level x (1 +/- offset%)      offset defaults to 0.3%
    stop   = entry -/+ 1 x ATR(14)        (the rule the tool already used)
    target = entry +/- 2 x ATR(14)        (2R)

Entry, Stop and Target are now shown as RESULTS, not inputs, so the editor can never
be left holding three numbers that disagree with the level they came from. Which side
it trades follows from where you clicked -- below price is support (long), above is
resistance (short) -- and a dropdown flips it when the guess is wrong.

**The offset is per-member**, stored in `User.prefs` and served by
`GET/PUT /drawings/trade-offset` (bounded 0-20%: past that "near the level" stops
meaning anything, and a fat-fingered 300 would put every future setup somewhere
absurd). Editing it in the panel saves it as your default for every setup after.
The route is declared BEFORE `/{symbol}` -- otherwise "trade-offset" is captured as a
ticker and the endpoint is unreachable.

**The shape now carries `lvl` / `kind` / `off`.** `drawings.py::_clean_shapes` DROPS
unknown keys, so these had to be whitelisted or the level would have been silently
lost on every save. All three are optional: a setup drawn before today has no level,
so the editor recovers one from its entry rather than breaking.

**Full-width bands, no vertical lines.** The box used to stop at a right edge, which
drew two verticals that mean nothing -- a stop is a price, not a date -- and gave you
a width you could drag by accident. The zones now run the whole chart like a price
line, the labels are 12px on 20px tags instead of 10 on 14, and the level itself is
drawn dashed. That level tag is right-aligned on purpose: the entry sits a fraction
of a percent from it, so a left-aligned label landed on top of the Entry tag at
almost every zoom.

**Hit-testing had to change with it.** The band spans the chart now, so treating its
interior as the shape would swallow every click aimed at anything underneath. A trade
setup is selected by clicking near one of its four lines.

**Auto-zoom on placing.** ~45 sessions of bars with about as much empty room to their
right, so roughly half the plot is the space the bands run through. The setup's
prices also feed the candle series' autoscale, so the price axis opens to include a
level rather than drawing it off-screen.

Verified in the browser: placing a setup stored `lvl 56.89 / kind support / off 0.3`
with entry 57.06 = level x 1.003; typing level 55 moved all three to 55.16 / 54.50 /
56.49; offset 1.5 moved the entry to 55.82 AND persisted (`{"pct": 1.5}`); switching
to Resistance flipped it to Short with the stop above and target below.

### 2026-09-08 - v4.44: curate from a chart, keep every revision, browse by month

User: *"I need it to be able to curate it from the watchlist chart or the sector and
industry chart ... the person of curate it will be able to edit the curation except
the date and all changes will be tracked as history ... when that revise history is
click the Entry, SL and PT will be shown in the chart ... I need a Jan to Dec tab."*

**Curate from a chart.** A `Curate setup` chip on the Watchlist and Sector charts
sends the trade setup you drew (entry, 1xATR stop, 2R target) straight to your
Curated list, dated TODAY. It stays HIDDEN until a trade setup exists: with no levels
there is nothing to send, and a button that does nothing teaches people to ignore it.
It is deliberately labelled "Curate setup", not "Curate" -- the chart already carries
a violet **Curate** that adds a symbol to STUDIES, and two buttons with one name on
one toolbar is a trap. `POST /curated/from-chart` reports back on the chip itself,
including WHY a save was refused; a silent no-op reads as a broken button.

Dating it today is a rule, not a shortcut: back-dating to wherever the setup happens
to sit on the chart would let a plan drawn over old bars be judged against a move
that had already happened.

**Every revision is kept** (`curated_revisions`, migration `e8f9a0b1c2d3`). Editing
used to overwrite the row, quietly rewriting what had actually been decided. The
opening version is written WITH the call, so history is complete from the start
rather than beginning at the first edit; existing calls are backfilled by the
migration for the same reason. Re-submitting identical levels writes nothing -- no
manufactured history.

**The curated DATE is now immutable** and has been removed from the edit form (it
shows with a lock instead). It anchors every trigger test; moving it re-judges the
call against a window it was never made in. This reverses v4.43, where the date was
editable and its re-judging was described as a feature.

**Clicking a revision replays it.** `GET /curated/chart?rev=` renders the shared
chart with that version's Entry / SL / PT as read-only price lines -- price lines and
not a trade drawing, because a drawing would be editable, would be saved against the
symbol, and would then drift away from the revision it is supposed to be showing. An
older version is labelled "showing an earlier version": status and P/L in the table
always come from the CURRENT levels.

**Jan-Dec tabs**, with a year selector when more than one year exists. All twelve
months always render, empty ones dimmed -- a variable list makes "nothing in March"
indistinguishable from "March scrolled off". Only the selected slice is priced (each
row costs a daily-bar fetch), and the totals strip describes what is ON SCREEN, so a
win rate cannot silently include rows the reader cannot see. Adding a call jumps to
the tab it belongs to.

**Bug found and fixed while verifying:** the revision chart failed on FIRST open
every time ("Couldn't load live price data"), then worked on the second. HTMX runs a
swapped-in fragment's inline script immediately while its external `<script src>` is
still loading, so `window.LightweightCharts` was undefined and the chart bailed. The
page now preloads the library once, exactly as the Sector page does.

Verified in the browser end to end: drew a setup on the XLF sector chart, pressed
Curate setup, and XLF appeared dated today at 54.87 / 54.21 / 56.19 (2.0 R:R); three
edits produced revisions #1-#3 with a repeat edit reporting "No change."; clicking #1
put Entry 230 / SL 215 / PT 270 back on the chart; month tabs filtered to a single
month and the 2025 call stayed out of the 2026 view.

### 2026-09-07 - v4.43: Curated replaces Portfolio

User: *"Change the Portfolio to Curated. I want a curated list by each individual
where user can have own curated list ... the ticker, the date when it was curated,
entry level, Stop Loss, Profit take level ... a date is to see if the curated ticker
is triggered and monitor the position when triggered ... auto calculate the
performance ... sorted by month."*

Portfolio was a 31-line under-construction stub, so this is net-new rather than a
migration. `/curated` is now a real page: **`curated_tickers`** (migration
`d7e8f9a0b1c2`) stores one row per call - symbol, `curated_on`, entry, stop, target,
optional note - scoped by `user_id` on every read and write, so a member can never
see or touch another's list.

**Nothing derived is stored.** Trigger date, status and P/L are recomputed from daily
bars on every read (`services/curated.py`), so they cannot drift out of sync with
prices, and correcting a level silently re-judges that call's whole history - proved
in the browser: raising a stop flipped a row from `open +2.02R` to `stopped -1.00R`
with a new trigger date.

**How a trigger is judged.** Only bars from `curated_on` forward count. Entry STYLE is
inferred rather than asked for: an entry above the price when you curated it is a
breakout (a resting buy-stop, triggering on the day's HIGH); below it is a pullback (a
buy-limit, triggering on the LOW). Shorts mirror both. This matters - the obvious rule
"the day's range contains the entry" silently never triggers on a gap THROUGH the
level, which is exactly the move a breakout is waiting for. Fills honour the gap too:
a stop order that gapped past its level fills at the open (worse), a limit order fills
at the open (better), and P/L is measured from that real fill, not the level written
down.

Direction is not a column - a stop below the entry is a long, above it a short. One
less field that can contradict the levels. Levels that don't describe a trade (target
on the losing side, stop == entry) are refused at input with a plain-English reason
rather than stored and rendered as "invalid" forever.

**Where daily bars can't answer, it says so.** A day whose range contains BOTH stop and
target counts as stopped and is flagged with a hover marker: intraday order is
unknowable from daily bars, and assuming the win would flatter every result that ever
gapped around. Win rate counts only DECIDED calls - an open trade has no outcome yet.

`evaluate()` is pure (bars in, verdict out) and covered by 12 hand-built cases:
breakout/pullback/short, gaps in both directions, same-bar stop+target, bars before
the curated date ignored, and both incoherent-plan rejections. All pass.

**Menu.** The nav key changed `portfolio` -> `curated`, which would have silently
revoked access for any member whose `menu_access` lists the old key, so
`LEGACY_KEYS` translates it on read - grants keep working with no data migration.
`strategy.html` stays: /strategy still renders it.

### 2026-09-07 - v4.42: the chart's drawing toolbar is legible

User: *"in the sector and industry or the watchlist chart, the toolset in the chart
icon make it bigger and clearly visible."*

It was 22px buttons with 12px glyphs sitting at **0.45 opacity** - styled like chrome
you were meant to ignore, and on a light chart the buttons all but disappeared into
the background.

- buttons **22 -> 30px**, glyphs **12 -> 16px**, 6px radius and a soft shadow so each
  one reads as a button against the candles
- resting opacity **0.45 -> 0.85**, and the idle border/text darkened
  (`#94a3b8 -> #cbd5e1` dark, `#475569 -> #334155` light)
- the ACTIVE tool now also gets a filled background, not just a green outline
- idle colours are defined once (`IDLE_BORDER` / `IDLE_FG`) instead of being repeated
  in the initial style and in `updateBtns()`, where they had already drifted apart -
  re-rendering a button reset it to the old low-contrast grey

The bar is wider, so everything that must stay clear of it moved with it: the
coordinate editor and the `ATR (14) =` tag now key off a single **`BAR_RIGHT`**
constant (40px) rather than two hard-coded 32s.

This lives in `_price_chart.html`, which every chart shares - so Watchlist, Company,
Studies, Sector ETFs and the MATP detail chart all get it, not just the two pages
named. Verified in-browser: 30x30px, 16px glyphs, bar opacity 0.85, all 7 tools
present.

### 2026-09-07 - v4.41: /today removed; the Calendar is the landing page

User: *"https://app.tradehunter.net/today remove this page. on login go to calendar
by default."*

The Today Overview and its six lazy card fragments are gone, along with everything
that existed only to feed them: `routes/today.py`, `today.html`, the six
`_today_*.html` fragments, **`services/market.py`** (fear & greed, market news,
company news - no other caller), and **`etf.correlation_matrix()` + `_pearson()`**
(the correlation card was its only consumer). Recover any of it from git at `779c9fd`
if it is wanted again. `etf_leaders()` stays - the Sector page still uses it.

**Landing.** The three redirect sites (`/`, password login, OAuth callback) used to
hard-code `/today` in three places. They now call **`menus.landing_for(user)`**, so
the destination is defined once: the Calendar (`LANDING = "calendar_month"`), or - if
that member has not been granted it - their first allowed menu. Resolving it there
rather than redirecting to a fixed URL means a restricted member lands on a page they
can actually open instead of bouncing off `require_menu`'s guard.

`"today"` also came out of `HIDDEN_KEYS` and out of `allowed_keys()`, which used to
force-grant it to every user as the un-revocable landing page.

Verified: `/today` returns 404; `/` redirects to `/calendar/month`; logged out, `/`
goes to `/login`; a real password login lands on `/calendar/month`.

### 2026-09-07 - v4.40: Sector ETFs tab follows the panel, and lands on a chart

User: *"in sector etf when the tab is selected always select the first ticker on the
list and the list is to follow the list in the panel."*

Two things were wrong with that tab. It opened on an empty "Pick a sector ETF above
to chart it" pane - a click wasted on every visit. And its buttons were in
`ETF_UNIVERSE` declaration order, which carries no meaning, sitting beside a panel
ordered by rotation; the two lists disagreed on sight.

- **`panel_symbol_order(timeframe)`** (services/etf.py) returns the panel's order -
  quadrant groups Leading / Weakening / Improving / Lagging, RS-Ratio within each -
  and the route builds the buttons from it. Soft-fails to the declared order, and
  appends any sector the panel dropped so the tab can never silently lose one.
- **Selecting the tab loads the first button's chart** instead of a prompt. An
  explicit pick is remembered, so leaving the tab and coming back keeps the sector
  you chose rather than snapping back to the top.
- **The order re-syncs when the panel does.** The Daily/Weekly toggle genuinely
  re-groups the sectors (5 of 11 change quadrant), and the server can only set the
  order the page was built with, so an `htmx:afterSwap` on the returns fragment
  re-sorts the buttons. Nodes are MOVED, not rebuilt, so listeners and the highlight
  survive. An auto-selection follows the new leader; a pinned one stays put.

Verified in the browser: page load panel and buttons identical (XLF XLV XLK XLE XLY
XLB XLI XLRE XLP XLC XLU); selecting the tab charts XLF with only XLF highlighted;
switching to Daily re-orders both to XLC-first and the chart follows; after clicking
XLU it survives both a re-order and a tab round-trip. No console errors.

### 2026-09-07 - v4.39: the chart's values now SHIP with the code

v4.38 built the mechanism and left the data outside it: the real coordinates had to
be POSTed to `/api/rrg` by hand, with an API key, on every machine. A deploy is a
`git pull`, so a pulled-but-unposted Hermes silently fell back to the estimate and
showed Energy in Weakening again - the exact symptom v4.38 set out to fix, still on
screen after the deploy. A feature that only works if someone remembers a second,
undocumented step is not shipped.

**`app/services/rrg_seed.json`** now carries the chart's own numbers in the repo, and
`real_rrg_points()` merges seed and table with **newest `as_of` wins**:

- pull only -> the seed is used, panel matches the chart, no key and no POST.
- POST a fresher reading -> it overrides the seed immediately, no deploy.
- deploy a newer seed -> it overrides a stale posted row.

The seed gets the same 50-150 sanity check as the ingest route, so a mistyped edit is
ignored rather than believed, and it is read-only (nothing is written at startup).

**Verified on an empty `rrg_points` table: 0 mismatches across all 10 sectors** -
Leading Financials/Health Care, Weakening Technology, Improving Energy/Cons
Disc/Materials, the rest Lagging.

**Mixed-source honesty.** With real points loaded the header claimed "quadrants from
the RRG chart itself" while Real Estate was still an estimate, and its borderline
diamond had lost its legend along with the estimate banner. The header now names the
exceptions ("Real Estate is not in that universe - still our own estimate") and the
per-row tooltip says which source that row used instead of claiming "our own
calculation" for all eleven.

**Also fixed: `init_db()` could refuse to boot.** It decided the DB was
migration-managed on the mere EXISTENCE of an `alembic_version` table. A table
holding no row means nothing is stamped, so it replayed from base against tables that
already existed and died on `table matp_history already exists` - the app then does
not start at all. It now decides on the stamped REVISION, so an empty version table
is treated as unmanaged, which is what it is. Hit locally on 2026-09-07; reachable in
production via an interrupted stamp, a downgrade, or a copied DB.

### 2026-09-07 - v4.38: the panel now shows the RRG chart's OWN numbers
User: *"Energy in Improving but in the list it shown in weakening. how do you refer the
chart RRG chart to the panel. Do not use the old calculation."*

The honest answer to "how do you refer the chart to the panel" was: **it didn't**. The
panel always computed its own JdK approximation, and JdK RS-Ratio/RS-Momentum is
proprietary to RRG Research, so an approximation can never be relied on to agree. On
2026-09-04 it put Energy at 101.89/99.27 (Weakening) where the chart had 98.02/101.34
(Improving) - a 3.9-point gap on the ratio axis, not a rounding difference.

**New: `rrg_points`** (migration `c6d7e8f9a0b1`) stores the chart's real coordinates, and
**`POST /api/rrg`** ingests them. `sector_returns()` now prefers a stored point over the
estimate, per sector, and reports which it used:

- real point -> quadrant recomputed from the chart's own x/y, panel header reads
  **"quadrants from the RRG chart itself - as of <date>"**, and no borderline markers are
  drawn (a real coordinate is the chart's answer however close to a line it sits).
- no stored point -> the estimate, with the v4.37 borderline markers and a header that
  says it is an estimate.

A stored point REPLACES the estimate rather than blending with it: averaging a real number
with a guess yields a third number that is neither.

**Verified with the chart's 2026-09-04 values loaded: 0 mismatches across all 10 sectors.**
Energy, Consumer Discretionary and Materials moved to Improving; Consumer Staples to
Lagging - exactly the four the user reported.

Ingest rejects impossible coordinates: an RRG point sits near 100 by construction, so
anything outside 50-150 is a unit or parsing error (verified: 9801.0 rejected by name).

**Two things worth knowing.** The SPDR S&P US Sectors universe has **10 sectors, not 11** -
Real Estate is not in it, which is why it carries no label on the chart. It therefore stays
on the estimate and is marked as such, rather than being given a placement the chart never
makes. And these values are a SNAPSHOT: they do not refresh themselves, so the header
carries the RRG's own date. When it goes stale, re-post.

### 2026-09-07 - v4.37: flag sectors sitting on a quadrant line
Follow-up to v4.36. With the timeframe fixed, Leading matched the user's chart
(Health Care + Financials) but four sectors still disagreed: Energy, Materials and
Consumer Discretionary read Improving on the chart, Consumer Staples read Lagging.

**Investigated properly rather than patched.** Two alternatives were built and scored
against the user's actual Optuma chart (weekly, 4-Sep-2026, 10 legible sectors as ground
truth):

| variant | quadrants correct | positional RMSE |
|---|---|---|
| current EMA (win 20, smooth 14, lag 13) | 6/10 | **2.30** |
| tuned EMA (win 20, smooth 8, lag 4) | **8/10** | 2.54 |
| textbook z-score normalisation | 5/10 | - |

**The tuned parameters were NOT shipped.** They win on quadrant labels at that one date
but are worse positionally and visibly less stable week to week - the signature of fitting
3 parameters to 10 observations at a single snapshot. Buying two borderline flips with a
jumpier indicator is a bad trade.

**What was shipped instead: make the uncertainty visible.** Every one of the four
disagreements was a sector within **0.75 of the RS-Momentum line** (Cons Disc 0.16, Cons
Staples 0.28, Materials 0.36, Energy 0.73). Sectors within 1.0 of either line now carry an
amber diamond with the RS values in its tooltip, plus a one-line legend. That converts "the
panel is wrong" into "this one is on the fence - check the chart", which is the truthful
statement.

**The honest limit.** JdK RS-Ratio / RS-Momentum is proprietary to RRG Research and
licensed by Optuma; the exact normalisation is unpublished, so this can only ever
approximate it. Right now 8 of 11 sectors fall inside the borderline band - our momentum
axis is less dispersed in the middle than the chart's, which is exactly where the
disagreements live. That is a real limitation of the approximation, not a bug to tune away.

### 2026-09-07 - v4.36: the quadrant panel defaulted to the WRONG timeframe
User: *"in the RRG chart, healthcare financials are in the leading quadrant but it is not
correctly shown in the left side panel, same goes to other."*

Real bug, and the report was precise. The panel's route defaulted to `tf="daily"` while
`services.etf.rrg()` itself defaults to weekly and an RRG is read on weekly. Measured
across the 11 SPDR sectors on 2026-09-07:

| | Leading quadrant |
|---|---|
| **Weekly** (the chart, and what the user saw) | **Financials, Health Care** |
| **Daily** (what the panel showed) | Communication Services, Financials |

**5 of 11 sectors sat in a different quadrant** depending on the timeframe - Health Care
was Leading weekly but Lagging daily; Communication Services the exact reverse. On daily
the RS-Ratio/RS-Momentum values also cluster tightly around 100 (99.0-101.2), so sectors
flip quadrant on noise.

The calculation was never wrong: our weekly output matches the user's chart sector for
sector. The **default** was wrong, and it came from a stated but false premise in the
template - "Defaults to Daily because that is the embed's own default". Both the default
and that comment are fixed. The Daily/Weekly toggle stays, because the Optuma embed's
timeframe is per-browser localStorage and cannot be read cross-origin, so the reader still
needs to be able to match whatever they have set.

### 2026-09-07 - v4.35: sector list in RRG rotation order + a Sector ETFs chart tab
User: *"the left hand upper list should follow the Leading Weakening Improving and Lagging
sector in the RRG chart ... and i need a tab for sector chart where the 11 sector ETF under
SPDR ETF will be shown in the TV chart, duplicate the same control as per the Chart."*

**Quadrant order.** The left panel already grouped by RRG quadrant, but in
Leading/Improving/Weakening/Lagging - *strength* order, which puts the two ENDS of the
cycle side by side. RRG rotation is clockwise: Leading -> Weakening -> Lagging ->
Improving. Listing the groups in that sequence means the panel walks the cycle in the same
direction as the chart, so a sector's position in the list tells you where it is in the
rotation. One constant, `QUADRANTS` in `services/etf.py`. The quadrant maths was already
correct (RS-Ratio/RS-Momentum vs SPY over the 11 SPDR ETFs) and is untouched.

**New "Sector ETFs" tab.** Buttons for the 11 SPDR sector ETFs, charting the selected one.
It **reuses `/sector/chart` verbatim** rather than reimplementing a chart, so every control
is identical by construction and the two tabs cannot drift apart - verified: 7 drawing
tools, ATR(14), all four zoom buttons, Plot-on-TV. The button list is built from
`ETF_UNIVERSE`, the same constant the RRG and returns panels use, so the tab can never list
a different set of sectors than the rest of the page.

**The subtle part: only ONE chart may be mounted at a time.** `_price_chart.html` addresses
its elements by fixed id (`#priceChart`, `#chartName`, ...). Two charts in the DOM - one in
a hidden pane - would mean a later script grabs the wrong one and the *visible* chart
silently stops updating. So switching tabs clears the inactive pane and the activated tab
reloads its own chart (~2s). Verified across Chart <-> Sector ETFs <-> RRG: never more than
one `#priceChart`, and returning to a tab restores its symbol.

### 2026-09-05 - v4.34: vault path corrected - HermesSync\Vault is the SECRETS folder
The v4.33 deploy note told the user to set TST_OBSIDIAN_DIR=C:\HermesSync\Vault. That is
**wrong and unsafe**: HermesSync\Vault holds alpaca.env, credentials.txt and
intraday-premarket.env - it is cfg["vault_dir"] from CLAUDE.md, the credentials store.
Company notes would have been written through a secrets directory.

Correct root: **HermesSync\MarketResearch\ObsidianVault** (an empty folder that already
existed for this purpose). Three reasons it is the right one:
- The Nous agent can only write inside MarketResearch - its cifs mount /mnt/hermes_sync
  IS //192.168.1.162/MarketResearch.
- HermesSync itself is the Obsidian vault root (.obsidian/ lives there), so notes under
  MarketResearch/ObsidianVault show up in the existing vault with no extra setup.
- It sits beside QuarterlyReport, so the corpus and the notes about it live together.

Fixed in services/vault.py (default), config.py (comment) and the agent SKILL.md, which
now also warns explicitly not to write to HermesSync/Vault.

### 2026-09-05 - v4.33: guidance knowledge base (server half)
User: *"i have quarterly report saved in .md file in a server folder ... I want one of the
tradehunter function is to get guidance and also save into md file ... use obsidian to keep
these notes ... then I have a continue knowledge base."* Chosen: **top 50 tickers per
sector** (~550 names), **company hub note + per-quarter notes**.

**The corpus cannot answer this.** The 737-ticker EDGAR corpus is 10-Q/10-K only, and a
10-Q never contains forward guidance (verified: NVDA 2026-Q1, 135 KB, zero guidance
sentences). Guidance lives in the **8-K item-2.02** press release, which was not being
ingested at all.

- **`services/guidance.py`** - deterministic half: rate-limited SEC client, ticker->CIK,
  item-2.02 discovery, exhibit ranking, HTML->text. Exhibits are ranked rather than
  name-matched because issuers name them anything (NVDA `q2fy27pr.htm`, HD
  `hd_exhibit991x08022026.htm`).
- **`models.CompanyGuidance`** + migration `b5c6d7e8f9a0` - one row per
  (symbol, period, metric, basis), each carrying the **verbatim sentence** and exhibit URL.
- **`GET /api/guidance/universe`** - top N per sector, from the same Finviz screens the
  Sector page uses, so the universe cannot drift from what members see.
- **`POST /api/guidance`** - ingest, upserted in portable ORM per the data-handling rule.
- **`services/vault.py`** - renders the shared Obsidian vault: `Companies/<T>.md` hub
  (guided vs actual per quarter) + `Companies/<T>/<period>.md` per quarter. New
  `TST_OBSIDIAN_DIR` setting.

**The ingest REJECTS untraceable figures.** An LLM writes these rows, so the endpoint
verifies each number against the sentence it claims to come from. The rule is not
all-verbatim, which would be wrong: issuers guide as "midpoint +/- tolerance", so
"$108.0 billion, plus or minus 2%" legitimately yields a DERIVED low/high of
105.84/110.16 that appear nowhere in the text. So a quoted midpoint is required, a bare
range needs both ends quoted, and a derived band must bracket its midpoint. Verified
against 9 cases including an invented midpoint, an invented range end and a
non-bracketing band - all rejected with a reason.

**Why an LLM at all** (measured, not assumed): a regex extractor over 15 tickers spanning
every sector scored **7/15 with false positives**, taking NVDA's operating-expense results
table for its outlook and WMT's actual revenue growth for guidance. Guidance and results
sit side by side in the same document in near-identical forms; separating them needs
semantics. This does not contradict the "quant -> deterministic" rule, which assumed
XBRL-tagged numbers - guidance is untagged prose.

**Not yet surfaced in the UI** (dashboard-visibility rule): no guidance panel on the
Company page yet, because no rows exist until the agent runs. Next turn.

### 2026-09-05 - v4.32: fix the mangled bridge-setup path shipped in v4.31
`BRIDGE_SETUP_PATH` reached the file as `dashboard_tstridge\install_bridge.ps1` - a
literal BACKSPACE where `` should have been. The shell heredoc used to write it collapsed
the escaped backslash, so Python saw `` inside what was no longer protecting it. The
panel would have shown a corrupted path to anyone whose bridge button failed. Now a plain
forward-slash string, which needs no escaping at all.

### 2026-08-23 - v4.31: a "Start the bridge" button, and auto-start on boot
User: *"i need to button to start bat file"* when the panel reports the bridge is
unreachable.

**A web page cannot launch a local program.** Browsers forbid it outright and no amount of
code works around that. What *can* be done is ask the OS: `bridge/install_bridge.ps1`
registers a custom URL protocol, **`tradehunter://start-bridge`**, the same mechanism Zoom
and Teams links use. The panel's button opens that URL, Windows runs the launcher, and
Chrome asks permission the first time - the machine deciding, not the page.

**Security:** the registered command is fixed and the URL argument (`%1`) is deliberately
NOT forwarded to the shell. Forwarding it would let any website put arbitrary text after
`tradehunter://` and have it reach a command line. The handler can only start this one
script, with no arguments.

The button then **polls `/health` for ~30s and loads the chain automatically** once the
bridge answers, so it behaves like a button rather than something that fires and leaves you
guessing. If the handler was never installed nothing happens - so after the timeout the
panel says so and shows the one-time setup command, instead of a dead control.

The same installer also drops a **Startup shortcut**, which is the better fix: every false
"bridge is down" report in this whole saga came down to the process not running. Both parts
are optional (`-SkipStartup`, `-SkipProtocol`) and reversible (`-Uninstall`); neither needs
admin.

**Bug fixed while testing:** the installer failed to parse at all. Windows PowerShell 5.1
reads a BOM-less `.ps1` as ANSI, so the em-dashes in my comments corrupted the file mid-
string. It is now ASCII-only *and* written with a BOM. Verified end to end: parses, installs
both parts, registry command correct with no `%1`, Startup shortcut present.

### 2026-08-23 - v4.30: bridge steps past a held clientId; ticker switching verified
Checked what happens when another ticker is clicked while the Options tab is open, since
the tab is swapped wholesale by HTMX on every watchlist click.

**Switching works.** Verified with three tickers in the dev watchlist: the active tab
persists across the swap (localStorage + re-apply), `#tabOptions` re-targets to the new
symbol, the shell re-runs against it, and the chart pane stays hidden. No stale symbol, no
silent fall-back to the Chart tab.

**What it exposed instead:** the bridge reporting *"clientId 86 may still be held by a
previous session"*. TWS keeps a client slot registered when a process dies without
disconnecting, and the v4.24 `atexit` handler cannot help there — a force-kill never runs
it. Telling the member to restart TWS to clear a slot is a bad trade, so the bridge now
**walks to the next free clientId** (up to 6) and remembers it. Verified by starting a
second bridge demanding an id the first was holding: TWS answered "clientId 86 already in
use" and it came up on 87 with live account data.

A genuinely unreachable TWS still fails on the first attempt with its real message
(connection refused), so the walk never masks the case that needs attention.

### 2026-08-23 - v4.29: the bridge allow-list was missing the site's actual hostname
The v4.28 diagnostics paid for themselves on their first run. Reported page origin:
**`https://app.tradehunter.net`**. The bridge's allow-list contained only the apex,
`https://tradehunter.net`, so every request from the real site was refused with a 403 that
carries no CORS headers — which the browser reports as `TypeError: Failed to fetch`,
indistinguishable from the bridge being down.

So all three reports had **one** cause, and it was a hardcoded hostname of mine. The PNA
header (v4.27) was necessary but not sufficient; the diagnostics (v4.28) were what actually
found it.

The allow-list now matches **any HTTPS host in `tradehunter.net`** rather than one exact
string, so a subdomain can never cause this again. Verified refused: `tradehunter.net.evil.com`,
`eviltradehunter.net`, and plain-HTTP `app.tradehunter.net`.

`CLAUDE.md` recorded the hosting as "tradehunter.net", which is what I built against —
corrected to `app.tradehunter.net`.

### 2026-08-23 - v4.28: report what the browser actually said, instead of guessing
Third report of "No IBKR bridge" while the bridge was demonstrably running and answering
`curl`. The first two fixes were guesses at the cause. They should not have been.

**The real defect was diagnostic, not functional.** Every failure of the loopback fetch —
bridge not running, Private Network Access, mixed content, an extension, a firewall —
arrives at the page as the same opaque `TypeError: Failed to fetch`, and the client
collapsed all of them into the single sentence "No IBKR bridge ... start it". That sentence
asserts a cause the page cannot possibly know, and it sent the investigation down the wrong
path twice.

Now the client captures `location.origin`, whether the page is HTTPS, the bridge URL and
the browser's own error name/message, logs them to the console, and passes them to the
panel, which renders a **Diagnostics** block. The prose no longer asserts a cause: on an
HTTPS page it says the call failed and names both possibilities. There is also a direct
link to `http://127.0.0.1:9224/health`, which splits the two cases in one click — JSON
means the bridge is up and the browser is refusing the cross-origin call.

Kept because it is still correct and necessary, just not sufficient: the v4.27 Private
Network Access header.

### 2026-08-23 - v4.27: bridge answers Chrome's Private Network Access preflight
Reported: the Options tab said "No IBKR bridge on http://127.0.0.1:9224" from
**tradehunter.net** while the bridge was running and answering `curl` perfectly.

**Cause: Chrome Private Network Access (104+).** A page on a PUBLIC origin
(`https://tradehunter.net`) reaching a PRIVATE address (`127.0.0.1`) is preflighted **even
for a simple GET**, and the browser silently drops the request unless the preflight response
carries `Access-Control-Allow-Private-Network: true`. The bridge sent correct CORS headers
but not that one, so every fetch died before it left the browser — indistinguishable, from
the page's side, from the bridge not running.

**Why my testing missed it:** I only ever drove the tab from `localhost:8011`, which is
**private-to-private** and never triggers PNA. The bug exists only on the real HTTPS site.
A reminder that "verified in dev" is not verified for anything whose behaviour depends on
the origin's public/private classification.

The bridge now echoes the header when the preflight asks for it (and only then). Verified
by replaying the exact preflight Chrome sends.

### 2026-08-23 - v4.26: options move to a per-member local bridge (server drops TWS)
User: *"the TWS is on the user PC not on the server. each user will use login their own TWS
to use this function."* That invalidates the server-as-IBKR-client design shipped in
v4.21-4.25, so the broker connection moved off the server entirely.

**Why the old design could not stand.** One server-side session means one account's chain,
one account's IV history and one account's balance for every member — and sizing is
"20% of max loss < 2% of NLV", so the wrong NLV silently yields the wrong contract count.
It also required exposing somebody's TWS to the LAN.

**New shape** — the same one "Plot on TV" already uses:

```
browser (tradehunter.net) --fetch--> 127.0.0.1:9224 --ib_insync--> that member's TWS
                          --POST---> server: rule evaluation + rendering only
```

Browsers allow an HTTPS page to fetch `http://127.0.0.1` (loopback is a trustworthy
origin), so this needs nothing exposed and no LAN configuration.

- **New `dashboard_tst/bridge/`** — `ibkr_bridge.py` (+ `.bat`, requirements, README) runs
  on the member's PC. Read-only, no order path. `/health`, `/chain`, `/iv`, `/account`.
  It carries over every fix earned against the live feed in v4.23/4.24: qualify strikes
  before quoting, one subscribe-wait-read window, sticky majority-based live/delayed probe,
  cache stamped at store time, disconnect on exit.
- **`app/services/ibkr_options.py` deleted**; `ib_insync` removed from the server's
  requirements. The server now has **no broker dependency at all** — verified by grep.
- `GET /options/{sym}` returns a shell; the browser gathers chain/IV/NLV from its own
  bridge and POSTs to **`POST /options/{sym}/analyze`**, which grades and renders. The
  payload is untrusted input and is re-validated by `bull_put.select`.
- Position monitoring follows the same route: rows carry their legs as `data-*`, the
  browser reads deltas from its own bridge and POSTs them to
  **`POST /options/positions/grade`**. Rows still render with DTE when the bridge is
  down — seeing what you hold must not depend on the feed.

**Security.** The bridge can read an account, so it answers only allow-listed origins
(tradehunter.net + localhost dev ports) and binds 127.0.0.1 only. Verified: a request with
`Origin: https://evil.example` is refused.

**Verified end to end on this PC** (bridge on 9224 -> live TWS on 7496): `/health`,
`/account` (real NLV **$51,047.57**), `/iv` (percentile **47%** from 251 days), `/chain`
(17 strikes, deltas 0.15-0.92, delayed mode). Through the browser: FN graded in ~1s from a
warm bridge — correctly rejected on IV percentile 32.3% and a $3.60/$8.00 bid/ask. With the
bridge stopped, the tab shows the calm "start the bridge" panel in ~2s. The server-side
`analyze` endpoint was also driven directly with a real bridge payload and produced the
full NVDA verdict (earnings inside the expiry -> correctly blocked).

**Every member must now run the bridge** on the PC where their TWS lives; see
`bridge/README.md`. The server needs no IBKR configuration whatsoever.

### 2026-08-23 - v4.25: manual net-liquidation override for position sizing
Reported from Hermes: `WinError 1225` on `127.0.0.1:7496`. Correct behaviour, not a bug —
TWS runs on the LAPTOP, the web app runs on Hermes, and nothing listens on 7496 there. The
fix is topology (point Hermes at the laptop, or use the IB Gateway Hermes already runs),
but either path exposes the same gap, so it is closed here.

**The gap:** sizing is "20% of max loss < 2% of NLV", and it must be measured against the
account actually being traded. If the connected session is a **paper** gateway — which is
what Hermes runs for ingest — the broker returns the *paper* balance, and the contract
count comes out silently wrong. Nothing about the number looks wrong; it is just not your
money.

`TST_NLV_OVERRIDE` now wins over the broker value when set, and the suggestion labels the
quantity **"(NLV set manually)"** so a pinned figure can never read as broker truth. It
does mean the number is only as current as you keep it — hence the label rather than a
silent substitution.

### 2026-08-23 - v4.24: 7496 is the default TWS port, and the clientId is handed back
User: *"can you use 7496 as the port"*. It is now the built-in default rather than a
per-PC `.env` line, so a deploy picks it up with no hand-editing — the redundant override
was removed from this laptop's `.env` and the default verified to connect on its own.

Defaulting to the **live** socket (7497 is TWS paper) is deliberate and safe here: this
module connects `readonly=True` and has no order path at all, and the 2%-of-net-liquidation
sizing rule has to be computed against the real account's NLV. TWS's own "Read-Only API"
setting is the second guarantee. The trading bot's separate `resources/ibkr_data.py` keeps
its paper-only guard — that one *can* place orders, and nothing here changes it.

**Bug found while testing this, worth more than the port change.** Connecting failed with
an empty error and the message blamed a missing TWS. The real cause: **clientId 86 was
still registered inside TWS** by an earlier test process that exited without disconnecting.
TWS holds the slot, and the next connection on that id dies in the handshake with nothing
to say. A restarted uvicorn on Hermes would hit exactly this and look like "TWS is off"
while TWS was plainly running. Two fixes:

- An `atexit` handler now disconnects the client on shutdown, handing the id back.
  Verified: two consecutive processes on the same clientId both connect (previously the
  second would hang).
- An empty exception message is now diagnosed rather than mistranslated — it names the
  held-clientId case and the TWS "Accept incoming connection attempt?" prompt, instead of
  telling the user to start software that is already running.

### 2026-08-23 - v4.23: live-TWS fixes (the options path, actually verified)
The user switched TWS on, so v4.21/4.22's untested path could finally be run. It was
broken in four ways that only a real feed exposes. All four are fixed and the whole chain
-> IV -> selection path is now verified end to end against a live account.

**1. The chain came back starved (the dangerous one).** `reqSecDefOptParams` returns the
UNION of strikes across every expiration, so most of them do not exist on a monthly - they
belong to weeklies. Slicing that union and quoting it meant contracts silently failed to
qualify and only ~5 strikes survived, **which changes which strike looks closest to the
target delta**: the finder picked a 0.34-delta short put believing it was the closest to
0.225. Now a generous slice is qualified first (free, no market data) and the
+/-STRIKE_WINDOW strikes that actually exist are quoted. Chain went 5 -> 17 strikes with
deltas running 0.15-0.92 monotonically, and the 0.20-0.25 band is populated again.

**2. `reqTickersAsync` waits for EVERY contract.** On a delayed feed some strikes never
populate, so it always burned its whole timeout; batching only serialised those timeouts
into minutes (a 45s budget blew past 57s). Replaced with: fire all subscriptions, wait ONE
window, read whatever arrived, cancel the lines. ~44s cold for a full chain.

**3. Entitlement detection latched on noise.** One `modelGreeks` out of 42 was enough to
conclude "live", leaving the rest of the chain permanently blank. Now it requires a
majority, and the result is sticky per process so the slow probe happens once instead of
on every request. The account has **no OPRA subscription** (IBKR error 354) and correctly
settles on delayed-frozen, which IBKR provides free.

**4. The cache could never hit.** Expiry was stamped `now + TTL` where `now` was captured
*before* the fetch — a 30s chain request was cached already-expired. Stamped at store time
now, TTL raised to 45s: repeat loads went 14.2s -> 0.00s.

Also: `chain_for_dte` used to fetch a full quoted chain just to read the expiry list, then
fetch again. It now lists expirations through a cheap definition-only call and quotes
exactly one expiry.

**Verified live (NVDA, real account):** IV percentile **47%** from 251 days of IBKR IV
history in 1.7s (current 39.2%, range 31.6-54.3) - the gate Yahoo could never supply;
net liquidation **$51,047.57**; expiry auto-picked at **54 DTE**; short put **195P delta
0.23** with long 195/190 at $0.15 bid/ask; sized to **13 contracts** ($1,001 <= 2% of NLV).
The trade was correctly **rejected** because NVDA earnings (2026-08-26) land inside the
Oct 16 expiry — the earnings gate doing exactly its job on real data.

And live in the UI on FN: rejected on two counts — IV percentile 32.3% (below 40) and a
$3.60/$8.00 bid/ask (far past $0.50) — with every passing rule still shown.

**Config:** TWS here listens on **7496** (live account, Read-Only API enabled in TWS, which
is a hard guarantee no API client can place an order). `app/.env` on this laptop now sets
`TST_IBKR_HOST/PORT/CLIENT_ID`; `.env` is gitignored, so Hermes needs the same three lines.

### 2026-08-23 - v4.22: bull put spread finder + management monitor
User handed over Khoo's credit-spread playbook and asked for it to "select the trade and
suggest the pair for me and then to continue monitoring the trade for me", off live TWS
data.

**It suggests and monitors. It never places an order** - the fill is the user's action in
TWS, and nothing in this code submits, modifies or cancels anything.

**`services/bull_put.py` is deliberately PURE** - chain snapshot + IV stats + NLV +
earnings date in, verdict out. No I/O, no knowledge of TWS. That is the only reason any of
it is verifiable while TWS is off, and it is: a synthetic-chain suite exercises every rule
(see the entry below for results).

Entry rules mechanised, each reported pass OR fail so a rejection explains itself:
| rule | behaviour |
|---|---|
| IV percentile >= 40 | **blocking** - and it is real, not a proxy (see below) |
| no earnings on/before expiry | **blocking** (unknown date warns instead) |
| 45-60 DTE | **warns only** - a near-miss expiry is still worth showing |
| short put delta 0.20-0.25 | blocking; picks the strike closest to 0.225, closest-available shown if the band is empty |
| long put 1-2 strikes below | evaluates both offsets and keeps the better credit/width, liquidity first |
| bid/ask <= $0.50 per leg | blocking - a wide market eats the credit on the fill |
| 20% of max loss < 2% of NLV | sets the contract count; blocking if not even one fits |

**IV percentile is genuine.** Yahoo cannot supply it, which is why v4.21 left the gate
blank. IBKR can: `reqHistoricalData(whatToShow='OPTION_IMPLIED_VOLATILITY')` returns a year
of daily IV, so percentile and rank are computed from real history on the first request -
no months of accumulation, no realised-vol stand-in.

Also shown: net credit, width, max loss, breakeven, ~win probability (1-delta), and a
**risk/return profile at expiry AND at 15 DTE** (the expiry row is arithmetic; the 15-DTE
row is Black-Scholes at each leg's own IV - the only place a model is used, since every
entry number comes from real quotes).

**An honest caveat is printed with the size.** "20% of max loss < 2% of NLV" only caps risk
at 2% *if the delta stop is actually honoured*. In the worked example 46 contracts sit at
$1,978 on that basis but carry a full max loss of $9,890 - about 10% of NLV. The panel says
so rather than letting the 2% read as a guarantee.

**Monitor.** New `option_spreads` table (migration `a4b5c6d7e8f9`) records what the user
opened. Every render re-reads the short-put delta from TWS and grades it: `OK` below 0.35;
`ADJUST` past the line with >30 DTE (with the roll-down steps spelled out); `CLOSE` past the
line with <=30 DTE. Rows are user-scoped on read and write.

**Bug caught in review:** the positions list first sat inside the `chain.ok` branch, so a
dead TWS hid the user's open trades - failing exactly when they most need to see what they
are holding. It now renders above the chain check, with DTE computed locally so the panel
stays useful with the feed down.

**Verified without TWS:** every rule and its failure mode (IV too low, no IV history,
earnings inside the trade, $2.00 bid/ask, account too small, no Greeks, DTE outside the
window); spread geometry (max profit = credit, max loss = width - credit, breakeven,
20%-of-max-loss); sizing maximal but under the 2% cap; P/L curves capped at both ends with
the 15-DTE curve inside the expiry curve; all seven delta/DTE management cases; track and
mark-closed round-trips; and cross-user scoping (another member cannot close your spread).
**Not verified:** anything requiring a live TWS session.

### 2026-08-23 - v4.21: Options tab on the Watchlist (chain + Greeks from TWS)
User: *"In the watchlist, I need a tab for option"* then *"i need the data to be obtained
from TWS where I will turn on"*. Scope agreed as **chain + Greeks** for v1.

**Tabs.** The watchlist's right pane gains a `Chart | Options` strip. Both panes live
inside the HTMX-swapped fragment, and the active tab is remembered in localStorage and
re-applied after each swap - so flipping through tickers doesn't bounce you back to the
chart. The chain is **lazy**: it is only requested when the tab is first opened, because
every quoted contract costs an IBKR market-data line.

**Data source: TWS / IB Gateway**, not Yahoo. Yahoo's chain endpoint does work (with the
crumb session) but carries no Greeks; IBKR returns its own option model, which is the same
surface it quotes against. `app/services/ibkr_options.py`:
- **A dedicated worker thread owns the asyncio loop and the single `IB` client.**
  `ib_insync` binds handlers at construction and blocks on its own futures, so driving it
  from uvicorn's loop is unsafe. Routes submit coroutines with
  `run_coroutine_threadsafe` and wait with a hard timeout, so an absent or wedged TWS can
  never pin a web worker.
- **`ib_insync` is imported lazily** - it pulls `eventkit`, which calls
  `asyncio.get_event_loop()` at import and therefore dies on Python 3.14 (CLAUDE.md's hard
  rule). The dashboard venv is 3.12; a machine without the package still serves every other
  page and only this tab degrades.
- **clientId 86** - a fresh slot. CLAUDE.md's table already spends 71/80/83/84/85/98/99 and
  IBKR refuses two sessions on one id.
- **A strike WINDOW, not the whole chain** (default +/-10 around spot, `TST_IBKR_STRIKE_WINDOW`).
  Accounts cap concurrent market-data lines (commonly 100); subscribing a full chain would
  blow it.
- Falls back to **delayed-frozen** (`reqMarketDataType(4)`) when the account has no live
  OPRA entitlement, and the header says which mode produced the numbers.

**TWS being off is a normal state**, not an error - the user starts it on demand. Every
entry point returns a structured result and the tab renders a calm panel naming the exact
remedy (port, clientId, the API checkbox) plus a Retry button. Verified: 2.3s to fail, and
the panel renders in ~300ms from cache.

Config (`app/.env`): `TST_IBKR_HOST` / `TST_IBKR_PORT` (7497 TWS paper by default) /
`TST_IBKR_CLIENT_ID` / `TST_IBKR_STRIKE_WINDOW` / timeouts.

**Bug caught in testing:** the route used the legacy `TemplateResponse(name, context)`
form; current Starlette reads arg 1 as the request, so the context dict landed where the
template name belonged and every call 500'd (`unhashable type: 'dict'`). HTMX does not swap
on a 500, so it presented as the tab hanging on "Loading..." rather than as an error. Now
request-first, matching the rest of the app.

**Not verified live.** The connect/failure path, routing, template and tab behaviour are
tested, but the populated chain needs TWS running - which only the user can switch on. Open
interest is not shown yet (separate generic tick), and ATM IV is the CURRENT level, clearly
labelled as such: IV percentile/rank needs an IV history nobody is recording yet.

### 2026-08-22 - v4.20: ATR(14) stated in words on the chart
User: *"i just need the wording ATR (14) = x to be shown on chart"*. v4.19 put the number in
the legend chip **below** the plot, which is easy to miss - the reading is now printed over
the candles as **`ATR (14) = 42.25`**.

Top-left of the plot area at `left:32px`, deliberately clear of the drawing toolbar (which
occupies x 4..26px), and `pointer-events:none` so the label can never swallow a click meant
for a shape underneath it. Amber to match the plotted line, on a translucent plate so it
stays readable over candles in both themes.

It shares the same `show()` path as the legend chip, so it tracks the crosshair (verified:
`ATR (14) = 41.83` on an older bar, back to `= 42.25` when the pointer leaves) and can
never disagree with the chip or with the stop distance the trade tool uses.

The plotted ATR line and the legend chip (which also carries ATR as a % of price) are
unchanged - the line is still toggleable by clicking the chip.

### 2026-08-22 — v4.19: ATR(14) shown on the chart
User: *"i need the ATR (14) to be shown on chart"* — v4.18 sized trade stops off ATR(14)
but never showed the number, so you had to trust it blind.

**Plotted.** ATR(14) is drawn as an amber line on its **own overlay price scale** pinned to
the bottom band (`scaleMargins: {top: 0.86}`). lightweight-charts v4 has no real multi-pane
support, so this is the way to get a sub-pane read without the indicator's scale
compressing the candles — the price series keeps its own autoscale untouched.

**Read out.** A legend chip shows the value **and ATR as a % of price** — the % is what
makes it comparable across tickers (FN reads `42.25 · 9.7%`, NVDA `6.26 · 2.9%` — the same
ticker-relative logic the stop sizing rests on). The chip **follows the crosshair**, so
hovering a past bar shows the ATR that applied there, and it reverts to the latest value
when the pointer leaves the chart. Click the chip to hide/show the line (it dims and the
swatch hollows out).

**One calculation, not two.** v4.18's ATR lived inside `setupDrawing` and returned only the
final value; the plotted series needed the whole history. Rather than keep two
implementations that could silently drift, `atrSeries()` now computes the full Wilder
series once in the outer scope and the latest value is **passed into** `setupDrawing`. The
number on the legend and the number the ⚑ tool sizes a stop with are the same number by
construction — verified: legend `42.25`, stop distance `42.2492`, and the earlier
independent hand-calculation agrees.

Verified on both surfaces (Watchlist and the Company page's Chart tab): line renders,
crosshair moves the readout (41.83 · 6.1% on an older bar vs 42.25 · 9.7% latest), toggle
works both ways, no console errors.

### 2026-08-22 — v4.18: ATR-sized trade setups on the chart
User: *"i want a control to place entry at mouse point price level and it will use ATR(14)
as stop loss and PT level at 2x … once placed it will show on chart and can be adjusted
with mouse move and then Entry SL and PT will be shown"*.

New **⚑ Trade setup** tool. Click a price and you get a TradingView-style position box:

- **Entry** at the clicked price.
- **Stop** one **ATR(14)** away (Wilder's smoothing, computed client-side off the loaded
  daily bars — verified against an independent calculation: ATR 42.2492 on FN, stop landed
  exactly `entry − ATR`).
- **Target** at **2R**.
- Rendered as a red risk zone entry→stop and a green reward zone entry→target, with the
  entry line between them and all three levels labelled — `Entry 534.24`, `SL 491.99 −1R`,
  `PT 618.74 2.0R`. The R-multiple in the target label is live, so a hand-adjusted box
  always states what it is actually worth.

Sizing the stop off ATR is the point: it keeps the setup **ticker-relative** per the
platform's normalisation rule, so the same click behaves sensibly on a $4 name and a $700
one with no retuning.

**Four drag handles**, each with a distinct job:

| handle | does |
|---|---|
| Entry (left edge) | moves entry only — stop and target hold their prices |
| Stop (right edge, lower) | moves the stop **and carries the target along at the same R-multiple** |
| Target (right edge, upper) | moves the target only, changing R freely |
| Right edge (middle) | widens/narrows the box |
| body | slides the whole setup, all three levels together |

The stop handle's behaviour is the deliberate one: moving a stop resizes R, and a trader
hunting for the right stop wants a 2R setup to *stay* 2R. Drag the target itself when the
multiple is what you mean to change. Verified: stop 491.99 → 436.67 pulled the target
618.74 → 729.38, holding exactly 2.000R; a body drag moved all three by an identical
72.273 and preserved the multiple; a target-only edit moved R freely to 0.674.

**Coordinate editor** (double-click the box) gains a trade layout — Date / Entry / Stop /
Target, plus a live `Long · risk 97.57 · 0.67R` readout. Editing the date slides the box
while preserving its width in bars.

Setups persist through the same server-side store as the other drawings, so they travel
with the account. `chart_drawings` needed no migration — the shape list is a JSON column —
but `routes/drawings.py` learned the new type: `trade` requires both anchor points **and**
finite `sl`/`pt`, so a partial or malformed setup is rejected rather than stored and
replayed as a broken box.

**Bug found and fixed while testing:** the editor wired its input listeners as
`f.price.addEventListener(...)`, which threw for a trade's field set (`entry`/`sl`/`pt`,
no `price`) and aborted the panel before it was ever attached — double-clicking a setup
did nothing. It now wires whichever inputs the shape actually has.

### 2026-08-22 — v4.17: drag drawings directly on the chart
User: *"for trend line i need to be able to adjust on the chart"*. Typing coordinates
(v4.16) is precise but slow; a trend line usually wants nudging by eye. With the cursor
tool, shapes are now **directly manipulable**:

- **Grab an endpoint** → that end follows the pointer (`grab` / `grabbing` cursor).
- **Grab the body** → the whole shape slides (`move` cursor).
- Hovering a shape reveals its handles, so it's discoverable without clicking first.
- Rectangles expose **all four corners**, including the two mixed ones, which move one
  axis from each stored point (verified: dragging the (a.x, b.y) corner changes a's date
  and b's price and leaves the other two alone).
- Horizontal lines drag vertically by their body.

**Why body drags snapshot the shape.** An endpoint drag re-derives the point from the
pointer, so it lands exactly where dropped. A body drag instead translates BOTH points by
the pointer's delta in (logical, price) space, measured against a snapshot taken at
mousedown — applying per-frame deltas would accumulate rounding drift over a long slide.
Verified: a vertical body drag moved both ends by an identical 57.818 and left the dates
untouched.

Handles beat panning: while a drag is live the chart's own scroll/scale are off, so the
candles don't slide out from under the shape, and pointermove/up are bound on `document`
so the drag survives the pointer leaving the chart. One save per drag (on release), not
one per frame. An open coordinate editor updates live as you drag — without clobbering
whichever field currently has focus. A completed drag is not mistaken for a selection
click.

**Also fixed:** a newly drawn shape now lands its far end on the **release** point rather
than on the last `pointermove`, so it no longer stops a few pixels short of where it was
dropped.

### 2026-08-22 — v4.16: numeric coordinate editor for chart drawings
User: *"the lines that I drawn on the chart i need to be able to set the coordinate like
tradingview"*. **Double-click any shape** with the cursor tool and a small editor opens on
the chart — TradingView's Coordinates tab, scaled to this chart:

- **Horizontal line** → one `Price` field.
- **Trend line / Rectangle** → `Point 1` and `Point 2`, each a **date picker + price**.
- A **Delete** button, `✕` / `Esc` to close.

Edits apply **live** on every keystroke (redraw + the usual debounced save), so the shape
tracks the numbers as you type. The price field's `step` is derived from the instrument's
own price (0.10 above $100, 0.05 above $10, else 0.01) so arrow-keying nudges sensibly on
both a $4 and a $700 name.

**Dates vs the stored anchor.** A point is stored as `{t, o, p}` — anchor date + fractional
bar offset — but the editor speaks plain calendar dates. `dateOfPoint` / `pointFromDate`
convert: inside the data range a date maps straight to a bar (and **snaps** to the nearest
one, since bars are discrete); past the last bar there are no bars to count, so the offset
is extrapolated in **weekdays** — the same rule the chart's own whitespace tail uses. That
keeps a point out in the blank space to the right editable. Verified lossless: typing
`2026-10-15` on a chart whose last bar is `2026-08-21` stores `{t: "2026-08-21", o: 39}`
and redisplays as `2026-10-15`.

**Interaction guards** — the fiddly part, all verified:
- Clicks inside the editor are stopped from reaching the chart, so the panel can't reselect
  a shape or start a drawing underneath itself.
- **`Backspace`/`Delete` while typing in a field no longer deletes the shape** — the keydown
  handler bails on `INPUT`/`TEXTAREA`/`SELECT` targets. (Without this, editing a price with
  the pointer over the chart would silently destroy the drawing.)
- `Esc` closes the editor first and only then falls through to resetting the tool.
- The editor follows the selection: clicking another shape retargets it, clicking empty
  space closes it, and erase / clear-all / picking a drawing tool all dismiss it.
- It is clamped inside the chart bounds and offset past the left toolbar.

**Verified** on the running dev app: drawn line reads back `2026-05-06 @ 446.31 →
2026-07-06 @ 561.94`; editing to `2026-04-15 @ 400 → 650` lands exactly those values on the
server; the hline panel shows a single number field and `555.55` persists; the panel's
Delete empties the row; Backspace in a field leaves the shape intact. `node --check` on the
rendered script passes; no new console errors.

### 2026-08-22 — v4.15: chart drawings move to the server and travel with the account
User: *"i want it to stored in server and it will travel"* — v4.14 shipped the drawing
tools persisting to browser `localStorage`, which stranded every shape on the PC that
drew it. They now live in the DB, scoped to the signed-in user, so they follow the member
to any PC or browser.

**Schema.** New `chart_drawings` table — **one row per (user, symbol)** holding the whole
shape list in a portable `JSON` column, with a unique constraint on `(user_id, symbol)`
and `ON DELETE CASCADE` from `users`. One row per *shape* was rejected: the client already
edits the list as a unit (draw / erase / clear-all rewrite the array) and nothing ever
queries an individual shape, so it would only add write churn and a join. Migration
`f3a4b5c6d7e8_chart_drawings` (down_revision `e4f5a6b7c8d9`) — applies itself on startup
via `init_db()`, so the Hermes deploy needs no manual step.

**API** — `app/routes/drawings.py`, registered with no per-menu gate (the chart appears on
Watchlist, Company, Studies and Sector), `require_user` + `user_id` scoping on every read
and write:
- `GET /drawings/{symbol}` → `{"shapes": [...]}`
- `PUT /drawings/{symbol}` → replaces that symbol's shapes; an empty list DELETES the row
  rather than storing `[]`, so clearing a chart leaves no residue.

The PUT body is **revalidated server-side** (`_clean_shapes`) rather than trusted — a JSON
column will swallow anything, and a malformed blob would come back and break that user's
chart on every load. Non-finite numbers, bools-as-numbers, strings, wrong-shaped points
and unknown `type` values are dropped; the list is capped at 200 shapes. Upsert is
query-then-update/insert in portable ORM (no SQLite-only `INSERT OR REPLACE`), per the
platform's data-handling rule.

**Client.** `localStorage` is demoted from the store to an **instant local mirror**: `save()`
writes it synchronously so a network hiccup can't lose work, then debounces the `PUT` by
400 ms (erase/clear fire `save()` in bursts). On load the chart reads the server; if the
server has nothing but this browser still holds a pre-v4.15 local set, it adopts and
uploads it once, so drawings made under v4.14 aren't stranded. A save-status pip on the
toolbar goes amber while the PUT is in flight and rose if it failed (tooltip: "on this
device only"), forcing the toolbar to full opacity so a failed save can't go unnoticed.

**Verified** on the running dev app: migration applied cleanly at startup; draw → server
holds `["hline","tline"]`; **`localStorage.clear()` + reload repainted the identical 3 397
px purely from the server** (the cross-PC proof) and rehydrated the local mirror; erase and
clear-all propagate (2 → 1 → 0, row deleted). Auth/input: no cookie → **401**, 40-char
symbol → **400**, lowercase `fn` normalises to `FN`, unknown symbol → empty list.
Isolation: a second user sees none of the first's shapes, both can hold an `FN` row, and a
duplicate `(user, symbol)` is rejected by the constraint. Validation fuzz: NaN, ±inf,
string, bool, missing/!string dates and non-list payloads all reject to 0 kept; 500 shapes
truncate to 200.

**Not done:** drawings are private to the member — they are not shared on a study or
visible to other users. Say the word if a study should carry its curator's markup.

### 2026-08-22 — v4.14: the crosshair follows the pointer, and both charts get drawing tools
User: *"in the chart in company and also watchlist, when mouse move in the chart the
horizontal line do not follow the candle level, make the price level according to the
mouse point. also in both chart add the drawing control"*.

Both surfaces render the **same** `_price_chart.html`, so one edit covers the Company
page's Chart tab and the Watchlist (MATP board) pane — and, for free, `matp_detail`,
`studies` and the Sector chart.

**Crosshair.** lightweight-charts defaults to `CrosshairMode.Magnet`, which snaps the
horizontal line *and its price label* to the nearest OHLC of the hovered candle — so the
price you read was the candle's, not where you pointed. Now `CrosshairMode.Normal`: the
line tracks the pointer exactly. Verified on FN — pointing well below the 07 May candle
reads **288.25** (the pointer's price), where magnet mode reported the candle's ~600.

**Drawing tools.** lightweight-charts ships no drawing primitives, so a `<canvas>` overlay
sits above the chart and paints the shapes. A 6-button toolbar rides the chart's left edge
(45% opacity until hovered / a tool is armed):

| | tool | how |
|---|---|---|
| ↖ | Cursor | pan/zoom; click a shape to select it, `Del` removes it |
| ─ | Horizontal line | click at a price — carries a price tag on the right edge |
| ╱ | Trend line | drag A → B |
| ▭ | Rectangle zone | drag a box (translucent fill) |
| ⌫ | Eraser | click a shape to delete it |
| ✕ | Delete all | clears the symbol's drawings (confirms first) |

Picking a tool draws **one** shape, then snaps back to Cursor; `Esc` cancels. While a
trend line or box is being dragged the chart's own scroll/scale are switched off so the
candles don't slide under the pointer.

**Why points are date-anchored.** A shape stores `{t, o, p}` — `t` = the DATE of the
nearest candle, `o` = a fractional offset in bar-units from it (so a point between bars,
or out in the blank space to the right, still round-trips), `p` = the price. Anchoring to
a date rather than a logical bar index means drawings stay glued to the same spot when
tomorrow's bar arrives or the history window slides. Drawings persist per-symbol in
`localStorage` (`tstDraw:<SYM>`) — device-local, no schema change, no server round-trip.

**Implementation notes.**
- The overlay is `pointer-events:none` and the handlers live on the chart container, so
  lightweight-charts keeps drawing its own crosshair while you draw.
- Redraw is rAF-throttled and hangs off `subscribeVisibleLogicalRangeChange`, a
  `ResizeObserver`, and `pointermove` — the last one because dragging the *price scale*
  rescales without firing a logical-range change.
- The `keydown` listener unbinds itself once its chart leaves the DOM: the MATP board
  swaps the whole pane in via HTMX on every ticker click.
- The Company page's Chart tab starts `display:none`; the ResizeObserver sizes and paints
  the overlay when the tab is first opened.

**Verified** on the running dev app (port 8011): 6 buttons present on both pages; hline /
trend line / rectangle each create + persist; the eraser removes only the shape under the
pointer (empty-space click deletes nothing); a click-without-drag never leaves a
zero-length line; shapes survive a reload and re-render (7 649 painted px at 6M →
3 006 at 2Y, i.e. they track the zoom). No JS console errors.

### 2026-08-20 — v4.13: earnings always show BMO / AMC / TBD, and the calendar reads bigger
User: *"in the calendar, the earnings list show BMO or AMC — and the font size enlarge it"*.

**Session marker.** The month grid only printed a marker when the source gave `pre` or
`post`; `tbd` rendered as an empty prefix, so the cell showed a bare ticker and you
couldn't tell whether the time was unknown or simply not shown. Nasdaq also drops the
time on PAST dates, which left most of the grid unmarked. Cells now always carry
**BMO / AMC / TBD**. The day panel's badges gained weight, padding and fuller tooltips
("Before the open — reports before the market opens").

**Type.** One consistent step up across the whole calendar surface, and the grid cells
grew with it (`min-h` 6.5rem → 8rem, measured 104px → 130px) so nothing clips:
- grid chips 10 → **12px**, date badges 11 → **13px** (today's filled badge 20 → 24px),
  per-cell counts 9 → **11px**, "+N more" 10 → **11px**, weekday strip 10 → **11px**
- month label `text-sm` → **`text-base`**; filter pills 11 → **12px**
- day panel: heading `text-sm` → **`text-base`**, release titles 12 → **13px**, tickers
  13 → **14px**, times/values/company names 11 → **12px**, impact dots 9 → **11px**,
  BMO/AMC/TBD badges 9 → **11px**, the watchlist star 13 → **15px**
- Verified rendered: chips read "TBD PLTR" at 12px, badges at 11px, tickers at 14px, and
  no day cell overflows its box.

### 2026-08-20 — v4.12: the Sector panel gets a Daily / Weekly rotation switch
User, reading the embedded chart: *"if we look at the leading quadrant in the RRG chart,
Technology / Healthcare / Material / Energy are leading"* — while our panel had Technology
and Energy in **Weakening** and Materials in **Lagging**.

**It was a timeframe mismatch, not a formula error.** The panel computed quadrants
**weekly**; the embedded Optuma chart defaults to **1 Day**. Recomputing on daily bars
moves Technology, Health Care and Energy into Leading — three of the four the user read
off the chart — so the two panels were describing different questions, not disagreeing
about the answer. A timeframe is not a cosmetic switch on an RRG: the same sector
genuinely occupies different quadrants daily vs weekly, and that is the point of it.

- **Daily / Weekly toggle** on the Sector & Industry panel (`/sector/returns?tf=`),
  defaulting to **Daily** because that is the embed's own default. The chart is
  cross-origin so we cannot detect which timeframe it is on — the switch, and the
  "match the chart" hint next to it, are how the two get lined up.
- `rrg()` and `sector_returns()` both take a `timeframe`, cached per timeframe.
  `_jdk()` now derives its warm-up from the window it is actually handed instead of the
  weekly constant, so daily parameters aren't silently held to a weekly minimum.
- Daily parameters (`RRG_DAILY`) are calibrated the same way the weekly ones were —
  against what the vendor's chart shows — and carry the same caveat: their daily
  settings are proprietary, so agreement is close, not exact. On our numbers Materials
  sits at (99.7, 99.4), just short of the Leading corner rather than inside it; our data
  also ends a day behind the live embed, which is enough to move a borderline sector.

### 2026-08-20 — v4.11: the Sector listing is grouped by RRG quadrant
User: *"the sector and industry listing panel does not follow the chart"* — after the RRG
tab became the Optuma embed, the left panel was still just a 1-month-return ranking with
nothing tying it to the rotation on screen.

**Constraint, stated up front:** the embed is cross-origin, so the panel *cannot* follow
the chart's own selection — we can neither read what Optuma has selected nor drive it.
So the panel mirrors the rotation using our own `rrg()` instead.

- The Sector & Industry list is now **grouped by quadrant** — Leading, Improving,
  Weakening, Lagging — each group ordered by RS-Ratio, with a coloured dot per row and a
  group header carrying the count and a plain-English gloss ("still strong, but fading").
  Colours match the quadrant bands on the chart.
- Row tooltips carry the sector's RS-Ratio / RS-Momentum **and say the numbers are ours**,
  so a sector sitting right on a 100 line that disagrees with the embed reads as a known
  limitation rather than a bug.
- Verified against the reference chart: all five unambiguously-labelled sectors group
  where the reference puts them (Health Care + Financials Leading, Technology Weakening,
  Industrials Improving, Communication Services Lagging).
- Grouping is soft-fail — if `rrg()` can't produce data the rows fall into one "Unranked"
  group and the panel keeps working. The industry drill-down is untouched.

### 2026-08-20 — v4.10: the Sector RRG panel embeds the official Optuma RRG
User: *"your formula is wrong — take Technology for example"*, then *"can you just put
this website to replace in the panel"* (https://rrg.optuma.com/).

**Technology was the proof.** Our heads were in the right quadrants, but the TAILS
travelled ~4x too far: XLK crossed 9.4 RS-Ratio points in 10 weeks where the reference
crosses 2.3. The cause was real data, not a bug — XLK genuinely swings ±3% against SPY
in a week — but it exposed that head accuracy and tail dynamics could not both be had
from a plain ratio-to-SMA: smoothing enough to calm the tail lagged the heads across the
100 lines (quadrant agreement 5/5 → 2/5).

**Panel now shows the vendor's own chart.** Optuma *is* the RRG vendor — JdK RS-Ratio and
RS-Momentum are licensed from RRG Research — so the panel embeds
`https://rrg.optuma.com/` in an iframe instead of our approximation of their indicator.
Verified before building: the site sends no `X-Frame-Options` and no CSP, and does not
frame-bust. Deliberately NOT sandboxed — without `allow-same-origin` it loses the
localStorage that remembers your settings.
- **One-time setup per browser:** it opens on *SPDR MSCI Europe Sectors*. Pick
  **SPDR S&P US Sectors ETF** and **1 Week** from its own menus once; it stores both in
  localStorage (`statestreet_symbol_list` / `statestreet_time_frame`) and remembers.
  There is no deep-link — their app parses no URL parameters, so this cannot be
  preset from our side.
- Cost of the swap, stated plainly: the scrubber, tail control, Play, per-sector
  show/hide, zoom/pan and the Leaders table were ours and do not exist in the embed.
  `/sector/rrg` and `_sector_rrg.html` are left in place, so reverting is a template edit.

**Our own RRG maths improved anyway** (still powering the Today Overview card):
- Construction changed from ratio-to-SMA to **`RS-Ratio = EMA(100 * RS / EMA(RS,20), 14)`**
  — the same shape the open-source TradingView script uses. EMA gives more noise reduction
  per unit of lag, and post-smoothing the *ratio* rather than the RS line keeps the head
  put. Against the reference: mean head error **5.5 → 1.5 points**, excess tail travel cut
  to about a third, still **5/5** quadrant agreement. XLK now reads 104.0/99.2 against the
  reference's 104.3/98.6.
- History deepened **2y → 5y** (105 → 262 weekly bars) so the EMA warm-up (3× the
  baseline) is discarded rather than plotted.
- **`prices._CACHE` is now keyed on (symbol, range)**, not symbol alone. It was a real
  bug: the RRG asking for 5y could be served the chart's cached 2y, silently shortening
  its own lookback.

### 2026-08-20 — v4.09: the RRG zooms and pans
User: *"the chart should be able to scroll in or scroll out and not a fixed chart"*.

The RRG's axes were auto-fit only — you saw whatever frame the visible tails implied
and could not get closer. Now (`_sector_rrg.html`):

- **Wheel zooms about the cursor.** The point under the pointer stays put (verified: 1px
  drift over four zoom steps), which is what makes zooming feel like a chart rather than
  a resize. `preventDefault` on a non-passive listener, so the panel behind it never
  scrolls out from under you.
- **Drag pans**, 1:1 with the cursor. Pointer capture, so a fast drag doesn't lose the
  chart.
- **Fit resets to auto-fit** — and the button is dimmed while auto-fitted, so it doubles
  as the "am I zoomed?" indicator. Double-clicking the chart does the same.
- Zoom/pan write a `zoom` window that `draw()` uses instead of the auto-fit range; every
  other control (tail length, Play, show/hide, the scrubber) keeps working inside it.
- **The quadrant cross is clamped to the plot.** Zoomed or panned far enough, 100/100
  leaves the frame; the coloured quadrant bands now collapse to zero width/height at the
  edge instead of overflowing (verified: no malformed rects when panned off-cross).
- Guard rails on the zoom range (half-width 0.05 to 400) so it can't be scrolled into a
  degenerate or meaningless frame.

### 2026-08-20 — v4.08: RRG axes are percentage deviations, calibrated to a reference
User: *"still not working correctly"*, with an Optuma weekly sector RRG for the same
date and — decisively — a tooltip reading **Health Care · 2026-06-12 · Ratio 92.918219 ·
Momentum 96.380097**. That single number settled it: **a z-score cannot produce 92.9.**

**The real defect (which v4.07 did not fix).** Both axes were a rolling z-score, which
is bounded at roughly ±2.5 by construction. Every sector therefore sat in a 97.5–102.5
blob no matter what the market did, while the reference runs 88–120 — because the real
axes are **percentage deviations**, which are unbounded. v4.07 smoothed the zigzag but
left the wrong measure underneath.

**Now:**
```
RS          = 100 * price / benchmark, smoothed  (SMA 6 weeks)
RS-Ratio    = 100 * RS / SMA(RS, 26 weeks)          -> "N% above/below its own norm"
RS-Momentum = 100 * RS-Ratio / RS-Ratio[-13 weeks]  -> the ratio's rate of change
```
- Windows were **calibrated** against the reference chart, scoring quadrant agreement
  and tail smoothness together. Result: **5 of 5** unambiguously-labelled sectors land in
  the same quadrant as the reference, and RS-Ratio matches within ~1.5 points on all five
  (XLK 105.2 vs 104.8, XLF 102.5 vs 101.2, XLC 91.3 vs 92.8). The chosen triple sits in a
  broad plateau (smooth 5–6, win 20–32, lag 10–13 all score 5/5), so it is not a
  knife-edge fit.
- **Why calibrated and not copied:** the JdK formula is licensed from RRG Research;
  StockCharts' ChartSchool page (which the user supplied) documents the semantics and
  deliberately omits the maths. The two things it does state, we match — normalisation
  around 100, and momentum being the rate of change *of* RS-Ratio. Its "~50 weekly bars
  before the indicator is valid" is the same order as our `RRG_MIN_WEEKS` (47).
- Exact coordinates were never reachable: the reference plots the **UCITS** share classes
  (SXLV et al) against a UCITS benchmark — a different price series from the US-listed
  SPDRs we fetch.
- **Smoothing stays, and stays on the RS line.** v4.07's momentum smoothing was dropped:
  it improved coordinate RMSE but pushed borderline sectors across the 100 line, costing
  quadrant agreement (5/5 → 3/5). Quadrant is what a reader acts on. Dropping the RS
  smoothing entirely was tried and reverted — the numerator is raw weekly RS, which
  genuinely moves several percent a week, and without it the tail turns 92° per segment.
- Dead z-score helpers (`_rolling_z100`, `_sma`) removed.

**Rendering:** axis half-widths now snap to a HALF tick instead of a whole one — with the
wider ranges, whole-tick snapping wasted up to 40% of the frame. Fill went 65% → 78% of
plot width while the axes stay stable under scrubbing.

### 2026-08-20 — v4.07: RRG rebuilt to behave like a real RRG
User: *"the real RRG chart look different from the one you have created"* (side-by-side
with an Optuma-powered SPDR sector RRG). It did, and the cause was measurable, not
cosmetic.

**The defect.** Our JdK series had no smoothing anywhere: RS-Ratio was a raw 12-week
rolling z-score of RS, and RS-Momentum was the **1-week difference** of that z-score,
re-normalised. Measured on live data, consecutive tail segments turned an average of
**119°** — the tail reversed direction almost every week, which is the zigzag the user
saw. Commercial RRGs draw slow arcs.

**The maths** (`services/etf.py`, new `_jdk()` shared by `rrg()` and `rrg_series()`):
- RS line smoothed (SMA 4) **before** normalising; the normalised output smoothed again.
- Momentum is now the rate of change of RS-Ratio over **4 weeks**, not 1, then
  normalised and smoothed the same way.
- Normalisation window 12 → **20 weeks**. Constants are named (`RRG_WIN`, `RRG_SMOOTH`,
  `RRG_MOM_LAG`) with the reasoning in a comment, since they are the whole character of
  the chart.
- Result: mean turn **119° → 25°**, still 54 weekly points of history for the scrubber.
  The cost is ~4 weeks of lag, which is the accepted trade for a rotation tool.

**The rendering** (`_sector_rrg.html`):
- Tails draw as a **Catmull-Rom spline** (cubic Béziers), like the commercial charts.
  The observation dots still sit on the real points, so the curve never implies data
  that isn't there. The head gets a ring so overlapping heads stay separable.
- **Numbered axes** — value gridlines + tick labels on both axes (they had none, so you
  couldn't read how far from 100 a sector actually was).
- **Axes auto-fit the visible tails** instead of the full 26-week history, so the chart
  fills its frame (measured 37% → 67% of plot width). Half-widths snap up to a whole
  tick so the axes don't twitch on every scrub frame, and both axes stay centred on 100.

### 2026-08-20 — v4.06: Calendar is month-view only; RRG scrubber shows its period
User asks: *"the calendar only use the month view. remove the economic calendar and the
earnings calendar"* and *"in the sector and industry. the bottom progress control i need
to show the period within the control"*.

**Calendar — one page.**
- **Removed `/calendar/economic` and `/calendar/earnings`** (pages + panels + the
  `_cal_economic.html` / `_cal_earnings.html` fragments). The month view already carries
  both feeds on one grid and its day panel gives the same per-release / per-reporter
  detail the tabs did, so the tabs were a second way to read the same data.
- **Nav collapses from a dropdown to a flat "Calendar" item** pointing at
  `/calendar/month`. The menu KEY stays `calendar_month` so per-user menu grants that
  already name it keep working; `calendar_economic` / `calendar_earnings` grants are
  simply ignored (a member granted ONLY one of those two loses calendar access and needs
  re-granting in `/admin`).
- Router guard narrows to `require_menu("calendar_month")`; the tab strip is gone from
  `calendar.html`; the Today card's "open the full calendar" link now points at the month.
- **Range machinery deleted with them** — `RANGES` / `_norm_range` / `_span`, the
  Day/Week/Month switch in `datenav`, and the `dayhead` macro (only the removed day
  tables used it). `_step` is month-only now.

**Sector & Industry — the scrubber states its own period.**
- The bottom range bar under the RRG now renders the **tail window INSIDE the control**
  ("24 Jul – 19 Aug", or a single date when tail = 1 wk), centred on the green segment
  when it fits and otherwise as a chip pinned beside the handle, clamped to the track.
- The **scrub range's own bounds** (first / last week) sit at the bar's edges, dropped
  automatically when the period label would collide with them.
- Bar grew 12px → 20px to fit 10px type. Label widths are approximated arithmetically
  rather than measured, so the drag stays layout-thrash-free.

### 2026-08-19 — v4.05: Month view — both calendars on one grid, today highlighted
User ask: *"the calendar i need it to be month view with today highlighted"*, then
*"i need the view to be like this [Google Calendar month view] with Economic and earnings
calendar in different colour, and with a panel to show today highlight in details"*.

- **New landing page `/calendar/month`** (`/calendar` redirects here; nav dropdown gains
  "Month View" as its first item). A Google-Calendar-style wall calendar: seven Mon-first
  columns, whole weeks, neighbouring months dimmed, weekends shaded.
- **Both feeds on ONE grid, colour-coded** — economic releases in **sky**, earnings in
  **amber**, as filled pills. That is the question a month view answers: what happens to
  the market on each day, not "what does source X have". A legend in the toolbar doubles as
  the month's totals.
- **Today** carries a filled blue date badge (the app's accent), so it reads at a glance
  and never gets confused with the **selected** day, which gets the ring instead.
- **Day panel on the right** — the selected day in full (today by default): every release
  with impact, country, actual / forecast / previous, and every reporter with BMO/AMC,
  market cap, consensus EPS and last year's EPS, each with the My-Watchlist star. Clicking
  any day re-renders the panel around it; the cached feeds make that instant.
- Filters live in one toolbar, each group labelled in **its own colour** since both own an
  "All": Econ = importance + country pills, Earn = market-cap floor + watchlist-only.
- The Economic and Earnings tabs keep their own **Day / Week / Month** switch and their
  deep tables; month is the default range there too.
- Nasdaq is one HTTP call per day, so multi-day ranges skip Sat/Sun — a month costs 22
  calls instead of 31, and those cells are empty either way. Cached, so paging back is free.
- Day-mode check on the way in: `text-white` is remapped by the light theme, so the white
  numeral on today's blue badge came out near-black. It uses `text-slate-50` (not remapped)
  and now reads correctly in both themes.

### 2026-08-19 — v4.04: Calendar menu (Economic + Earnings)
User ask: *"I want a calendar menu and Economic calendar and also earning calendar will be
shown."*

- **New nav group "Calendar"** (`menus.py`) with two pages: **Economic Calendar**
  (`/calendar/economic`) and **Earnings Calendar** (`/calendar/earnings`). It sits between
  Macro and Sector & Industry in the funnel. Both keys are grantable per-member in the
  admin console like every other menu.
- **`services/calendars.py`** (new) — live, key-less, cached, soft-fail:
  - economic rows from **TradingView's own economic-calendar feed** (the data behind the
    widget already embedded on Today). Taking the JSON instead of the iframe is the point:
    it lets us group by market day, filter by country + importance, and theme it like the
    rest of the app.
  - earnings rows from **Nasdaq's public calendar API**, one call per day (a week view
    fans its calls out concurrently).
  - 5-min / 30-min TTL caches; a dead source renders the empty state, never a 500.
- **Economic page** — time (viewer's timezone), importance dots, country, event (hover for
  TradingView's own description), actual / forecast / previous. Actual is tinted green
  above forecast and red below — labelled in the tooltip as DIRECTION only, because above
  forecast is bullish for payrolls and bearish for jobless claims. Filters: Day/Week,
  High-only / Medium+ / All, and eight country pills.
- **Earnings page** — BMO/AMC/TBD, symbol (links to Company Analysis), company, market cap,
  consensus EPS, number of estimates, last year's EPS, fiscal quarter. Sorted biggest-first
  (a full day is ~200 names). Filters: Day/Week, market-cap floor, and **My watchlist only**;
  every row carries the standard My-Watchlist star, and starred names are tinted.
- Days are grouped by **US market date (ET)**, clock times render in the viewer's timezone —
  the reader is in Malaysia, where the US session straddles local midnight.
- **`nav_for()` now returns MENUS order**, one flat list of items and groups, instead of
  (groups, singles). The old shape forced base.html to render every dropdown before every
  single item, which would have thrown "Calendar" to the front of the funnel.
- Today board's economic-calendar card now links to the full page.
- Verified in a real browser: both tabs, day + week, every filter, the star toggle, and
  light + dark. One day-mode bug caught and fixed on the way in — the sticky day header
  used `bg-slate-950/95`, an opacity the base.html skin layers don't remap, so it stayed
  near-black in light mode (the same failure class as v4.03). It is `bg-slate-950` now.

### 2026-08-19 — v4.03: day mode was still black (v4.02 regression)
- **Bug:** in day mode the page — and the watchlist, which shows the page through it —
  stayed black. v4.02 set `body { background-color: var(--tv-page) !important }`, and the
  light theme's `html.light body { background-color:#f1f5f9 }` had no `!important`, so the
  dark rule won regardless of specificity. Same for inputs and the tooltip.
- **Fix:** stop fighting on specificity. Every rule in the TV layer already reads a
  `--tv-*` token, so `html.light` now overrides the TOKENS with TradingView's light palette
  (`#ffffff` page, `#f8f9fd` panel, `#e0e3eb` border, `#131722` text, `#089981`/`#f23645`
  for up/down) and the whole skin flips by itself.
- The old light-theme remaps were retuned to the same tokens, so day mode looks like
  TradingView too rather than like a second app: flat white, no wallpaper, blue nav pill,
  day-mode form controls.
- `rounded-2xl`/`rounded-3xl` were missed in v4.02 and stayed 16px — now 6px like the rest.
- Verified in a real browser via computed styles, both modes: dark `#131722` page /
  `#1e222d` panel / `#d1d4dc` text; light `#ffffff` / `#f8f9fd` / `#131722`; 6px cards,
  4px controls, no wallpaper in either.

### 2026-08-19 — v4.02: TradingView-style skin across the whole app
User ask: *"the font style and size and appearance of the whole TradeHunter … apply the
same to make the whole app resemblance tradingview including its controls … including the
icon style and size."*

Implemented as a **token + utility-remap layer** in `base.html`, not by editing 25
templates. The pages are built from Tailwind utilities (`slate-*` surfaces, `rounded-lg/xl`,
`emerald-*` accents), so remapping those utilities restyles everything at once and leaves the
markup readable. Retune by editing the `--tv-*` tokens; nothing downstream hardcodes a colour.

- **Typography** — TradingView's stack (`-apple-system, BlinkMacSystemFont, "Trebuchet MS",
  Roboto, Ubuntu, …`), 14px UI / 12–13px secondary, tabular numerals everywhere so digits
  don't jitter between rows. `html{font-size:110%}` → **100%**: TV's UI is deliberately
  compact and the old 10% upscale fought that. One line to revert if it reads too small.
- **Surfaces** — the gradient + grid-paper wallpaper is gone. Flat neutral ramp: `#131722`
  page, `#1e222d` panel, `#2a2e39` border/hover, `#d1d4dc` text, `#787b86` muted.
- **Geometry** — 4px control radius, 6px panel radius (TV is square-ish, not pill-round);
  `rounded-full` is left alone so dots and progress tracks keep their shape.
- **Controls** — styled by ELEMENT (`button`, `input`, `select`, `textarea`, `summary`) so
  every form in the app inherits: compact, flat, 500-weight labels, solid blue primary,
  ghost hover, and a single accent hairline for focus instead of a glow.
- **Icons** — the app mixes inline `<svg>` with glyph characters (★ ↻ ⧉ ×). Both are
  normalised: `font-variant-emoji: text` so glyphs render monochrome rather than as colour
  emoji, one 16px size, `#b2b5be` muted → bright on hover, TV amber for a starred row, TV
  red for delete-on-hover.
- **Accents split by ROLE, deliberately.** `bg-emerald-*` (things you press) → TradingView
  blue `#2962ff`; `text-emerald-*` (values and trend readouts) → TradingView green `#26a69a`,
  with `text-rose-*` → `#ef5350`. Without that split the restyle would have destroyed the
  green-up/red-down meaning every board here depends on. Nav's active pill moves from orange
  to blue, as on TV.
- The layer is inserted **before** the light-theme block, so `html.light` still wins and the
  sun/moon toggle keeps working.

### 2026-08-18 — v4.01: the nav's "Watchlist" opens MY Watchlist
- A bare `/matp` — which is exactly what the nav's **Watchlist** link is — used to land on
  **All**, the union of every screener. That's the research universe, not the user's list;
  clicking "Watchlist" should show *your* watchlist. It now defaults to **mine**
  (`routes/matp.py::_default_wl`).
- **Falls back to All for a user who has starred nothing yet**, so a new member doesn't land
  on an empty board with no sense of what the platform holds. The fallback stops applying the
  moment they star one ticker.
- An explicit `?wl=` is still honoured everywhere (the selector, filter links, chart links) —
  this only decides the default. Still not remembered across visits: a fresh `/matp` always
  opens back on My Watchlist.
- The lazy `/matp/watchlist` fragment shares the same default, otherwise the panel would have
  rendered All underneath a page whose selector said "mine".

### 2026-08-18 — v4.00: charts open ~10x faster (they were never parquet)
Answering "are the charts reading parquet? it feels slow" — **no.** `/matp/{sym}/prices`
has always fetched live from the free Yahoo chart API (`services/prices.py`); the only
parquet reader in the app is the Pattern Trainer, which is the documented offline carve-out.
The slowness was round-trip structure, not the data source. Measured on the laptop:

| | before | after |
|---|---|---|
| first chart of the session | 5.4s | 1.6s |
| next new symbol (cold cache) | 3.0s | 0.3s |
| already-viewed symbol | 0.01s | 0.01s |

- **The three fetches now run concurrently.** `bars` + `next_earnings` + `quote` are
  independent but ran serially — ~1.1s + ~1.1s + ~0.8s of pure network. A 3-thread pool
  makes the endpoint cost its slowest single call. Threads (not async) because the calls
  are blocking `httpx` and each keeps its own soft-fail, so one dead call can't empty the chart.
- **One pooled `httpx.Client` for every Yahoo call** instead of a fresh `httpx.get` per
  call. Each bare call paid a full TLS handshake — that was most of the ~1s per call.
  With keep-alive only the first call of the process pays it, which is why the second
  cold symbol drops to 0.3s.
- **Hover pre-warm on the MATP watchlist rows**, matching what Sector & Industry already
  did: hovering a row warms the server's price cache, so the click renders from cache.
- No behaviour change, no new dependency, no API key. Parquet stays backtest/training-only
  per the CLAUDE.md scope rule.

### 2026-08-17 — v3.99: Plot on TV on the Sector & Industry chart
- The Chart tab on `/sector` now carries the **⧉ Plot on TV** control
  (`_sector_chart.html` sets `chart_tv_plot`). That chart is where you land after
  drilling sector → industry → ticker, so "put this on my TradingView" is the next
  move and previously meant retyping the symbol by hand.
- **The handler moved from `matp.html` to `base.html`.** It was page-local, so simply
  rendering the button anywhere else would have produced a control that silently did
  nothing. It now uses the shared `thToast` instead of its own private toast element,
  and every page inherits it (same delegation model as the ☆ star handler). `matp.html`
  keeps only its watchlist-delete handler.
- **Works without a MATP too.** The gate was `chart_tv_plot AND chart_matp is not none`,
  which would have hidden the button for most Sector tickers. The bridge treats null
  levels as "draw nothing" and still switches the chart to the symbol, so the button now
  shows either way and self-describes: **Plot on TV** with levels, **Open on TV** without.
  The MATP board's placeholder tickers (starred, not yet computed) gain the same.

### 2026-08-17 — v3.98: the MATP cycle can now actually finish
Five tickers (ADMA, FTI, HL, SSRM, YOU) stayed outstanding for more than a day while 76
others refreshed around them, and the banner read "Recalculation in progress" permanently.
Two independent defects, both fixed here:
- **`advance_filter_ids` was silently dropped.** `/api/matp-queue` returns it and the agent
  skill is told to echo it on the closing push, but `MatpIngest` had no such field — Pydantic
  ignores unknown keys, and only the singular `filter_id` advanced a schedule. On the
  deduplicated path (one merged universe covering several filters) **nothing** ever advanced
  `next_run_at`: filters stayed due forever, `progress.active` stayed true forever, and the
  10-minute cron re-ran the same 81-name union endlessly. The field now exists and every id
  in it is stamped (deduped against `filter_id`); the response echoes `advanced_filters` so a
  run can SEE whether the cycle closed instead of assuming it.
- **The queue had no priority.** It returned every ticker of every due filter in alphabetical
  order regardless of freshness, so a budget-limited poll spent itself on already-fresh names
  and the tail was never reached — and the next poll handed back the identical list from the
  top. `/api/matp-queue` now returns **neediest-first**: never computed → stalest → alphabetical.
  Deliberately ORDERED, not filtered: a closing push with `prune:true` marks same-filter
  tickers absent from the payload as `dropped`, so serving a partial universe would silently
  delete rows. Optional `stale_hours` tags each entry `stale` for an agent that wants to stop
  early; each entry also carries `as_of` + `never_computed`.
- Entries now include **`exchange`** (from the last known MATPLevel) so the agent builds the
  right MarketBeat URL instead of guessing NASDAQ vs NYSE — a wrong guess fails identically on
  every poll, which is one way a specific ticker can never complete.
- Pairs with `nous_hermes` `markets/matp` **v1.9.0** (work the list in the order given; check
  `advanced_filters`). The ordering fix needs no agent redeploy — it is server-side.

### 2026-08-17 — v3.97: My Watchlist gets a **+**, and adding computes MATP/MBP
- **`+` add box on My Watchlist** (`_watchlist.html`, shown only when `wl == "mine"`).
  My Watchlist is the one list a member fills themselves, so it's the only one that
  needs an add control — the others are screener containers. Same Yahoo typeahead as
  the board's Run box, bound by delegation (the input lives in an HTMX-swapped fragment
  and is rendered twice — desktop aside + mobile `<details>`).
- **Adding a ticker with no MATP queues its first calculation**
  (`routes/matp.py::_ensure_first_calc`). A starred ticker belongs to no screener, so
  nothing in the scheduled pipeline was obliged to compute it promptly and its MATP/MBP
  columns read "-" until some cycle happened to reach it. Now the add itself requests it,
  and the agent's next poll (~10 min) fills the row. Applies to **every** star path —
  the `+` box, the ☆ in the grid, and "Add to Watchlist" on Sector / Company — so the
  behaviour doesn't depend on which surface you used.
- Only for tickers with **no median on record**: one that already has a value refreshes
  on its normal cadence, and re-requesting on every star would burn a MarketBeat browse
  per click. `_enqueue` also refuses duplicate open requests, so repeated adds can't pile up.
- `/matp/my/quick-add` returns the **re-rendered panel** (not JSON) so the new row appears
  at once carrying its amber queued marker, plus `HX-Trigger: refreshRuns` to wake the runs
  panel above it — that panel stops polling while idle and would otherwise stay blank.
  The fragment is wrapped in `.wl-panel` and targeted with `closest .wl-panel`, because a
  shared id would let the mobile panel swap the desktop one.
- `/matp/my/add` + `/matp/my/toggle` now return `queued`, and `base.html` toasts
  "calculating MATP/MBP…" when it's true.

### 2026-08-17 — v3.96: `deploy/matp_diag.py` — why the recalculation never finishes
- New read-only diagnostic (`deploy/matp_diag.py`) for the question the MATP progress
  panel cannot answer: **the bar parks below 100% and the green "Recalculation in
  progress" banner never turns off.** Prints the progress numbers, every filter's
  `run_interval` / `last_run_at` / `next_run_at` + computed DUE flag, the agent
  heartbeat, open refresh requests, and a per-ticker deep-dive (queue membership,
  `matp_levels` row, history, past requests). Run on Hermes against the production
  `tst.db`; symbols optional (defaults to whatever the panel calls outstanding).
- **Why it was needed** — four very different causes look identical on the bar: never
  attempted (per-poll budget), attempted and skipped (no post-earnings coverage), has a
  value older than the 24h window, or the cycle never closes because no filter schedule
  advanced. Only the DB distinguishes them.
- Investigation notes (fixes not yet applied): `/api/matp-queue` returns
  `advance_filter_ids` and `nous_hermes` `matp/SKILL.md` tells the agent to echo it on the
  closing push, but `MatpIngest` has no such field — Pydantic drops it, and only the
  singular `filter_id` advances a schedule. On the deduplicated path nothing advances
  `next_run_at`, so filters stay due forever and the agent re-runs the same union every
  10 minutes. Separately the queue has no staleness/limit parameter, so a budget-limited
  poll re-does already-fresh tickers instead of draining the outstanding tail.

### 2026-08-16 — v3.95: Macro study Phase A — tracked indicator series
- `MACRO_STUDY_DESIGN.md` Phase A: every macro topic now shows a **trend**, not a snapshot.
- New `MacroIndicator` (definition) + `MacroReading` (observations) + migration
  `e4f5a6b7c8d9`. **Definitions live in the DB, seeded from `services/indicators.SEED`** —
  the indicator set is a trading judgement, so it must be revisable without a deploy. Seed
  runs once on an empty table and never overwrites a later edit.
- **21 indicators across all six topics**, including the three the research pass added:
  ACM-style rate decomposition inputs, Chicago Fed **NFCI** (the conditioning variable in
  *Vulnerable Growth*), and **Baker-Bloom-Davis EPU** — which gives Global & geopolitical the
  hard series the design doc had written off as unavailable.
- New FRED adapter + `TST_FRED_API_KEY` (free key). Yahoo history comes through
  `resources/yf_daily_bars` — **in-memory, never parquet**, per the two-path rule: this board
  is a live view, so only *historical study* may read the parquet store.
- **Raw levels are stored; YoY/MoM are derived on read.** The store stays source-of-truth, a
  transform can be corrected without re-fetching, and two indicators can share one series.
- Server-rendered **sparkline** (inline SVG polyline, no chart library) + latest value +
  change vs 12m/3m. Colour marks *direction only* — whether a rise is good depends on the
  indicator, so the UI doesn't imply it.
- Moderator **"Refresh series"** per section → `POST /macro/section/{key}/refresh`. Idempotent
  (fills gaps, appends, never duplicates). A missing FRED key or dead series is **reported per
  indicator**, not silently rendered as an empty chart.
- Verified: seed is idempotent; all 6 topics covered; re-refresh adds 0 rows; YoY computed on
  read while the store holds the raw level; sparkline emits 60 points inside its viewBox; an
  empty series returns None rather than throwing; unknown section rejected; missing FRED key
  surfaces an explicit error.

### 2026-08-16 — `MACRO_STUDY_DESIGN.md` (design only, no code)
- Blueprint for turning each `/macro` topic into a **continuous study**: tracked indicator
  series, framed scenarios, stated implications, and mechanical trigger monitoring.
- Two rules everything hangs off: **scenarios carry numeric triggers** tied to tracked
  indicators (otherwise the agent just re-decides weekly and calls the drift analysis), and
  **probabilities are measured from historical episodes or not shown** — an LLM-asserted
  "65%" renders as a measurement when it's an invention. Same refusal as the Intrinsic Value
  page declining to fake OracleValue™.
- Records the **two-path data rule**: "what is breadth today?" → live; "what was breadth
  2015-2026?" → parquet. Both are correct under the CLAUDE.md carve-out; written down so it
  isn't re-litigated next session.
- Sourcing settled: Yahoo (have it) + **FRED** (new adapter, free key, decades, ALFRED
  vintages) + parquet for computed history + CFTC COT later. Two gaps stated honestly —
  FedWatch implied cuts (proxy with `DGS2`, labelled) and consensus estimates (stay with the
  agent's web research).
- Four methodology traps designed against up front: overlapping windows aren't independent
  observations, macro data is revised (lookahead), the parquet universe is today's
  constituents (survivorship), and regimes change.
- Phases A–E, plus four open decisions left explicitly unanswered (thesis ownership,
  indicator set, cadence, sample window) rather than assumed.

### 2026-08-16 — v3.94: Macro board — two-pane, six canonical topics (Phase 1)
- User request: *"in the macro I want a tab on the left to show the topics and the right side
  will be the analysis of the relevant topic."* Confirmed with the user that the rail holds a
  **fixed taxonomy**, not user-created topics — this is a board you read the same way every
  morning. Free-form macro research stays on `/research?kind=macro`, linked from the board.
- **Macro nav now points at `/macro`** (was `/research?kind=macro`). New `routes/macro.py`,
  gated by `require_menu("macro")` like its siblings.
- **Left rail** = the six topics from the agreed mindmap (`MACRO_SECTIONS`): Monetary policy
  & rates · Growth & inflation · Market internals · Cross-asset signals · Global &
  geopolitical · Liquidity & positioning. Each shows a blurb, last-updated date, and a marker
  when nothing is written yet. Right pane swaps via HTMX, so switching topics never
  re-fetches another section's live tiles.
- **Each section = computed tiles + written analysis.** New `MacroAnalysis` model + migration
  `d3e4f5a6b7c8` (one row per section; same provenance/confidence shape as `CompanyAnalysis`,
  minus the symbol). Moderator-editable here, agent-pushable via **`POST /api/macro/{section}`**
  — which rejects an unknown section with 400 rather than silently creating a row.
- **The computed part is never stored.** The cross-asset strip (VIX, DXY, 10y, TLT, HYG, GLD,
  USO, SPX) is derived live on render, so a stale DB row can't masquerade as a current number,
  and the agent's push API deliberately cannot set it.
- **Data-source rule honoured:** the board is a live/operational view, so every number is
  fetched live (Yahoo via `services/prices`). It never touches the parquet store — including
  the future breadth gauge, which will use `resources/yf_daily_bars` (in-memory, no disk) for
  exactly that reason.
- The risk tally is labelled honestly as *"a tally, not a regime model"*, and excludes
  yields/gold/oil whose direction doesn't map to risk appetite without context.
- Phase 2 (not built): breadth gauge for Market internals, economic-calendar tile for Growth
  & inflation, agent-generated narratives for the judgement sections.
- Verified: all six topics render; an unknown section falls back rather than 500ing; moderator
  edit stores body/confidence/provenance; a **member can read but neither sees nor can POST**
  an edit; agent push tags `source_kind=agent` and rejects both an unknown section and a bad key.

### 2026-08-16 — v3.93: name the outstanding tickers (a bar parked at 94% isn't "stuck")
- Reported: the catch-up bar reached 76/81 and stopped. The agent was fine — but the panel
  gave no way to tell "stuck" from "finished as far as it can", which is a flaw in the
  metric I shipped in v3.92: **100% is not always attainable**, so a bar that implies it is
  will eventually read as broken.
- `progress()` now returns `remaining` (the outstanding symbols) and `never` (those with no
  MATP at all, vs merely stale). The panel lists them — up to 12, then `+N more` — with the
  never-calculated ones in amber.
- The explainer now states plainly that a few tickers **may never complete**: MarketBeat has
  no post-earnings analyst targets for thin-coverage names or recent IPOs, and the skill
  skips those rather than inventing a median. So the bar legitimately settling below 100%
  is an expected outcome, not a failure.
- Turns "why is it stuck at 94%?" into five ticker symbols you can look at and judge.

### 2026-08-16 — v3.92: MATP catch-up progress bar + the agent pill blinks on scheduled work
Both reported together, and both the same root cause: **"Recalculate all" marks filters DUE
rather than creating refresh requests**, and every existing progress surface (the `/agent`
"working now" panel, the nav pill's blink) only ever tracked *ticker-scope requests*. So the
agent could have a whole queue to work through while the UI sat perfectly still.
- **Progress bar** on MATP Tickers (`services/matp_queue.progress` + `_matp_progress.html`,
  `GET /finviz/queue/progress`). It measures the **outcome** — tickers whose MATP was
  recalculated in the last 24h, out of the queue total — not the process. That's deliberate:
  the agent drains the queue across several ~10-minute polls under a per-run API-call budget,
  so no single run has a percentage to report, but "N of M recalculated" stays true however
  many runs it takes. Shows the waiting-filter and queued-request counts alongside.
- **Self-polling**: every 15s while work is outstanding, 90s when idle, so the bar advances
  without a reload and doesn't hammer the server when there's nothing happening. Cheap —
  reuses `build_queue`'s caches, so it never re-scrapes Finviz.
- **Nav pill now blinks on scheduled work too**, not just on open ticker requests
  (`agent_pill` consults `matp_queue.progress(...)["active"]`, soft-failing so a Finviz
  hiccup can never break the nav).
- Verified on the exact reported case — a due filter with **zero** refresh requests: reads
  active, pill blinks, bar renders 2/4 at 50% naming the waiting filter, advances to 100% as
  tickers get fresh MATPs, and blink + fast-poll both stop when the work completes.

### 2026-08-16 — v3.91: Containers table shows Last run (proof a recalculate was picked up)
- User asked, after clicking Recalculate all: *"how do I know the cron is running?"* — a fair
  question, because there was **no answer in the dashboard**. That action mostly marks filters
  **due** rather than creating refresh requests, and the `/agent` "working now" panel only
  tracks ticker-scope requests — so it stays empty and the whole thing looks idle even when
  work is correctly queued. Answering required SSH-ing in for `hermes cron list`, which is
  exactly what the dashboard-visibility rule exists to prevent.
- Containers table gains a **Last run** column (`FinvizFilter.last_run_at`, viewer-local), and
  the due state now reads **"due · waiting for agent"** rather than a bare "due".
- Together they make the cycle legible without leaving the page: click → status flips to
  *due · waiting for agent* → the agent completes → Last run advances and status returns to
  *scheduled*. A Last run that never advances is now a visible symptom rather than silence.

### 2026-08-16 — v3.90: "Recalculate all" really means all + member-added tickers self-queue
Two gaps closed, both cases where a ticker could sit uncalculated forever:

- **Member-added tickers auto-calculate.** A ticker starred into My Watchlist from the
  Sector or Company page belongs to no screener and isn't a "selective" name, so nothing
  in the pipeline would ever compute it — its MATP/MBP read "not yet calculated"
  permanently. `matp_queue.watchlist_uncovered()` now pulls **starred tickers that have no
  MATP on record** into the queue **unconditionally** (not only when a filter is due):
  a ticker with no value at all can't wait on a screener schedule it isn't part of. The set
  is **self-limiting** — once a ticker has an MATP it drops out, so this only ever covers
  the first calculation. Shown as a ★ member watchlist chip and a header counter.
- **"Recalculate all" covered only *scheduled* filters.** Any ticker whose only container
  was a filter set to `off` was silently skipped, so "all" didn't mean all. It now does two
  passes: clear `next_run_at` on scheduled filters + selective (the bulk, deduplicated
  through `/api/matp-queue`), then enqueue individual requests for exactly the tickers the
  scheduled pass cannot reach. The two sets are disjoint by construction, so **nothing is
  computed twice** — verified by asserting an off-schedule ticker IS queued individually
  while a scheduled-path ticker is NOT.
- `off` filters keep their schedule — "recalculate now" must not silently switch a filter
  back on.
- The button is now JS-driven and reports what it actually did ("N tickers queued — 1
  filter(s) marked due, 2 ticker(s) requested individually"); a redirect discarded that.
- Verified end-to-end: a starred ticker with no MATP is queued even when nothing is
  scheduled and drops out once calculated; a starred ticker that already has MATP is not
  re-queued; every ticker in the list ends up covered exactly once.

### 2026-08-16 — v3.89: MATP Tickers — recalculate buttons (per ticker + whole queue)
- User request: a button to recalculate MATP/MBP from the MATP Tickers tab.
- **Per ticker** — a ↻ in each row → `POST /finviz/queue/recalc`, which reuses the existing
  `matp._enqueue` refresh-request queue the agent drains on its ~10-min poll. The dashboard
  computes nothing itself (no LLM, no scraping — unchanged). `_enqueue` refuses a duplicate
  while one is open, so a double-click is a no-op; `build_queue` now returns a `queued` flag
  so an already-queued ticker renders ⌛ instead of an inert button.
- **Whole queue** — "Recalculate all" → `POST /finviz/queue/recalc-all`. Deliberately does
  **NOT** enqueue one request per ticker: that would be ~81 rows and would **bypass the
  dedup this tab exists to provide**. Instead it clears `next_run_at` on every *scheduled*
  active filter (and the selective set), i.e. marks them due via the same mechanism the
  schedule uses — so the agent pulls `/api/matp-queue` and works the deduplicated union once.
  Filters set to `off` are left untouched. Confirm dialog states the ticker count, since this
  spends agent tokens.
- Renamed the sibling button **Re-resolve → "Re-scan filters"** with a tooltip, after the
  user asked what it meant. The two now read as clearly different actions: one re-reads
  Finviz membership (free, computes nothing), the other queues real MATP work.
- The row handler is delegated on `document` in `finviz.html`, not shipped inside the
  fragment — the panel is swapped via `innerHTML`, which does not execute embedded scripts,
  so a fragment-local handler would silently never bind.
- Verified: enqueues exactly one pending request; a second click doesn't duplicate; the
  queued flag renders; recalc-all marks scheduled filters + selective due, leaves `off`
  filters untouched, creates **zero** per-ticker requests, and the agent endpoint still
  returns a duplicate-free work list afterwards.

### 2026-08-16 — v3.88: the agent pill now reflects MEASURED health, not just liveness
- **Why:** the Nous agent was dead for ten days (2026-08-06 → 08-16) and the `/agent` pill
  stayed green the entire time. `heartbeat.sh` runs from system cron, decoupled from the
  LLM by design, so a landing beat only ever proved *"the Linux box is powered on."*
- `heartbeat.sh` now reports a **`health`** object — `agent_ok`/`agent_error`
  (`hermes --version`, the probe that would have caught it), `gateway`
  (`systemctl --user is-active`), `disk_pct`/`disk_free`. New `agent_heartbeats.health`
  JSON column, migration `c2d3e4f5a6b7`.
- New `routes/agent.py::health_view` → four states: **green** live beat *and* agent verified
  runnable · **amber** degraded (each reason named) or health-not-reported · **rose** stale ·
  **slate** never seen. The pill blinks when degraded, and the reasons ride in its tooltip;
  `/agent` gets a health card with the CLI/gateway/disk detail.
- **Amber-for-unreported is deliberate.** An agent on an older `heartbeat.sh` must never
  render as healthy — that false green *is* the bug. It self-resolves on redeploy.
- **Anti-false-alarm:** anything unmeasurable (`gateway: unknown`, `disk_pct: -1`) counts as
  *not a fault*. And the script now sets `PATH`+`XDG_RUNTIME_DIR`, without which cron's
  minimal environment made `hermes` "not found" and `systemctl --user` bus-less — every beat
  would have reported a false fault on a healthy box, which is worse than the original
  silence because nobody trusts a pill that cries wolf. (That also fixes the pre-existing
  `hermes cron list` call, silently empty under cron all along.)
- Verified by replaying the exact Aug-6 state — beat landing, `agent_ok:false`, gateway
  `activating`, disk 100% — which now reads **DEGRADED** naming all three causes; plus each
  fault degrading independently, unmeasurable values not alarming, and an old health-less
  beat rendering amber rather than green.
- **Requires redeploying `heartbeat.sh` on the agent box** (`bash nous_hermes/install.sh`).

### 2026-08-16 — v3.87: "MATP Tickers" tab — rename, column order, and a visible failure path
- Renamed the tab **All Tickers → MATP Tickers** (user).
- Column order now leads with what the tab is for: **Ticker · MATP · MBP · Calculated Date**,
  with the container info (In filters · Held by) after. "Calculated Date" renders date-only
  in the viewer's timezone; a ticker no run has covered reads **"not yet calculated"**
  instead of a bare "never".
- **Fixed a silent-failure trap.** The panel is fetched on first tab open, and htmx does
  **not** swap on an error response — so a 500 or a timeout left the "Resolving screener
  memberships…" placeholder up forever, indistinguishable from "still loading". (This is
  what the reported screenshot showed.) Swapped `htmx.ajax` for a plain `fetch` with an
  explicit `.catch`: a failure now renders the actual error, notes that the saved filters
  were not touched, and offers **Retry**.
- The loading copy now states why it can be slow (each Finviz screen walks at ~1 page/sec
  on a cold load, cached for an hour after), so a genuinely slow first load doesn't look
  like a hang either.

### 2026-08-16 — v3.86: fix — charting a My Watchlist ticker with no MATP row yet
- Reported: starring a ticker that no MATP run has covered, then opening it, showed
  *"No tickers yet — run a watchlist to populate."*
- Cause: v3.84 taught the watchlist **grid** to tolerate an uncovered ticker (via
  `PlaceholderLevel`) but not the **chart**. `matp_chart` looked the symbol up in
  `MATPLevel`, got `None`, and `_chart_pane.html` fell through to its no-selection empty
  state. `matp_home` had the same hole and was worse — with `?symbol=` set to an uncovered
  ticker it silently charted a *different* one.
- Fix: both now fall back to the same `PlaceholderLevel` the grid uses, so the ticker
  charts **price-only** with no MATP/MBP lines — exactly how the Company page already
  charts a ticker outside the MATP board.
- The empty state is preserved where it's actually correct (no symbol selected at all).
- Regression-tested: uncovered ticker charts via both the HTMX swap and the full board;
  a covered ticker is unchanged; a blank symbol still shows the empty state; the grid
  still lists the uncovered ticker.

### 2026-08-16 — v3.85: Data Ingest — "All Tickers" tab = the DEDUPLICATED MATP queue
- User request: screener filters overlap, so the same ticker was getting its MATP
  recomputed once per filter that held it — wasted token cost. *"add a tab for all the
  tickers … the Screener only as a container … MATP calculation will not run multiple
  times."*
- **Inverts who owns the ticker list.** New `services/matp_queue.py` resolves each active
  filter's Finviz URL to its membership (shared `resources.finviz_screener`, 1h disk cache
  + 15min in-process), unions them with the selective names, and dedupes to **one row per
  symbol**. A screener is now purely a container; the union is the work list.
- New **All Tickers** tab on Data Ingest: header counters (unique tickers · in >1 filter ·
  **duplicate runs avoided** out of raw rows), a Containers table showing what each filter
  contributes and whether it's due, and the queue itself — one row per ticker with the
  containers holding it (overlapping rows highlighted), last MATP/MBP and when it was last
  computed. Moderators get a "Re-resolve" button that bypasses both caches.
- New agent endpoint **`GET /api/matp-queue`** returning the deduped list, each entry
  carrying `filter_ids` so per-filter attribution and drift tracking still work, plus
  `advance_filter_ids` and `filter_errors`. `/api/filters` + `/api/due-filters` are
  untouched, so an agent still running the old skill keeps working.
- Agent skill `nous_hermes/markets/matp` → **v1.8.0**: Stage 1 now reads the queue endpoint
  and computes each ticker exactly once. The old skill only *suggested* deduping ("you MAY
  compute once per unique ticker") — advisory text an LLM routinely ignored; now the
  structure enforces it.
- **Tab loads lazily on first open**, not on page load — building the queue resolves every
  filter's Finviz membership, which must not run on every `/finviz` visit.
- A filter whose URL can't be resolved is reported (`unresolved` in the Containers table,
  `filter_errors` in the API) and contributes zero tickers, rather than breaking the queue.
- Verified offline with stubbed Finviz over 3 overlapping filters + 1 broken one: 11 raw
  rows → 8 unique (**3 duplicate MATP runs avoided**); NVDA appears once attributed to all
  3 containers; an off-schedule container is excluded under `due_only`; the endpoint never
  returns a duplicate symbol; bad API key rejected.

### 2026-08-16 — v3.84: My Watchlist (per-user starred tickers)
- User request: a **"My Watchlist"** on the Watchlist page, unique per user, with an
  **"Add to Watchlist"** control on Sector & Industry / Company.
- New `UserWatchlist` model + migration `b1c2d3e4f5a6` — `(user_id, symbol, note,
  created_at)`, unique `(user_id, symbol)`, FK cascade on user delete. Deliberately
  **symbols only**: a ticker's market data stays in the shared `MATPLevel`, so starring
  never duplicates market data.
- New `services/user_watchlist.py` — the single place per-user scoping is enforced
  (every read/write filters on `user_id`). Portable ORM only (query-then-write, no
  SQLite upsert) per the data-handling rule. `add`/`remove` are idempotent so a
  double-click can't 500.
- **Starring a ticker with no MATP row works**: `PlaceholderLevel` supplies the exact
  attribute surface the grid + `_chart_context` read, so a symbol starred straight off
  the Sector page renders with a live price and blank MATP/MBP until an MATP run covers
  it — instead of being silently dropped.
- `/matp?wl=mine` (+ the lazy `/matp/watchlist?wl=mine`) is the new board view; the
  selector gains **★ My Watchlist (n)**. Ordered newest-star-first so a just-added
  ticker lands where the user expects. Empty state points at where to add from.
- New `POST /matp/my/toggle` and `POST /matp/my/add`, declared **before** the `/{symbol}`
  routes so "my" isn't captured as a ticker by the catch-all.
- UI: a ★/☆ column in the watchlist grid and on every Sector & Industry symbol row, plus
  an **Add to Watchlist** button on the Company page header (pre-filled from the user's
  list). One delegated capture-phase handler in `base.html` drives all of them — capture
  phase because the star sits inside the row `<a>`, and without `stopPropagation` the
  click would also load the chart. Optimistic paint, reverted on failure; new shared
  `window.thToast`.
- Verified against a throwaway SQLite DB: migration chain applies and creates the table;
  the unique constraint is enforced at DB level; alice's and bob's lists stay disjoint
  (removing bob's star leaves alice's intact); placeholder vs real row both render;
  toggle/add round-trip; `?wl=mine` renders; **no cross-user leakage** in the rendered
  board.

### 2026-08-16 — v3.83: Overview + Financials — hover tooltips explaining every figure
- User request: *"in overview and financial, i need … when mouse hover … a tooltip to explain
  what is the meaning of each of the description … to give user a more easier understanding
  how to read the figure."*
- New `services/glossary.py`: ~120 plain-English definitions keyed by **normalised** label
  (lowercase, parentheticals + `%` stripped), so one entry serves every variant of a row —
  `Gross Profit Margin (TTM)`, `(5Y Avg)` and `Gross Profit Margin %` all resolve to the same
  text. House style is "what it is, then how to read it" (which direction is good, what a
  typical value looks like). `describe(label)` returns `None` for an unknown label and the
  template then renders it plainly — **a missing tooltip is correct, a wrong one is not**.
- New `templates/_tip.html` macro `T.tip(label)` + `gloss` registered as a Jinja global in
  `main.py` (same mechanism as `nav_for`), so any template can opt in with one call.
- `base.html`: a **single** floating `#thTip` element positioned `fixed` by a delegated
  hover/focus handler at the bottom of the file. Deliberately not an absolutely-positioned
  child of the label — the ratio and statement tables live inside `overflow-x-auto` wrappers,
  which would clip it. Delegation on `document` also means it works for the lazily HTMX-swapped
  tab bodies with no re-binding. Flips above/below and clamps to the viewport; hides on scroll,
  resize and Escape. Keyboard-accessible (`tabindex="0"` + `focusin`), theme-aware (dark +
  `html.light`), dotted-underline affordance so users know an explanation exists.
- Wired into **Overview** (all 9 section row labels) and **Financials** (chart panel titles,
  the Beta/WACC/Market-Cap strip, all four ratio tables, and all three statement tables).
- Verified: coverage script confirms **158/158** rendered labels resolve to a definition;
  all four templates compile; unknown labels render as plain text with no tooltip; app factory
  boots with 122 routes and the `gloss` global present on the route env.

### 2026-08-15 — v3.82: Company page — Intrinsic Value tab
- New **Intrinsic Value** tab: a **valuation bar chart** comparing several fair-value estimates
  against the current price (green = above price/undervalued, red = below; dashed price line), plus
  an **Other Valuation Ratios** grid (EV/Revenue, EV/EBIT, EV/FCF, earnings/FCF yield, mean-multiple
  values, Rule of 40).
- New `services/intrinsic.py`: a documented **2-stage DCF** (10y growth + 10y terminal, 12% discount,
  4% terminal growth, growth capped 20%) on EPS + FCF/share, **mean-multiple fair values** (avg
  historical PE/PS/PB × current per-share), and a **blended Fair Value**.
- **Honest scope:** these are TradeHunter's own estimates from SEC data — GuruFocus's proprietary
  **OracleValue™** and **"without-NRI"** figures are deliberately omitted (undisclosed methodology).
  Our conservative DCF runs lower than GuruFocus's aggressive-growth model by design.
- Tab order: Overview · Financial · **Intrinsic Value** · Chart · Earnings reports · Company analysis.

### 2026-08-15 — v3.81: Financials tab — detailed statements (Income / Balance / Cash Flow)
- New `services/statements.py`: the three financial statements as line items from SEC XBRL, with
  **Income Statement / Balance Sheet / Cash Flow sub-tabs**, an **Annual/Quarterly** toggle, and a
  **TTM** column. Reuses sec_xbrl's fetch + per-year/quarter merge; computes subtotals (Gross Profit,
  EBITDA, FCF) and per-share rows via direct 3-month extraction; EPS TTM = NI_ttm / diluted shares.
- Rendered below the trend charts + ratio tables in the Financials tab.
- Verified vs sample on AVGO: Revenue 35,819/51,574/63,887/75,465, Net Income TTM 29,317, EBITDA,
  Total Assets 72,861/165,645/171,092, OCF TTM 33,622, FCF TTM 32,762, EPS TTM 6.01, Shares 4,876 —
  all match. (Op-income / COGS differ slightly where the provider reclassifies intangible
  amortization — we show as-reported XBRL.)

### 2026-08-15 — v3.80: Company page — Overview tab (snapshot)
- New **Overview** tab (now the default), a company snapshot combining **SEC XBRL fundamentals +
  Yahoo profile/market data** (`services/overview.py`): Description + Sector/Industry, Key Statistics,
  Financial Snapshot (TTM), Growth, Financial Strength, Efficiency, Profitability, Valuation, Market
  Information, Dividends. Lazy-loaded, cached ~1h.
- Yahoo quoteSummary (via `prices._yahoo_session`) supplies profile/float/forward-PE/PEG/dividends;
  the rest computed by the SEC engine + valuation. Fixed net-income tag drift (`ProfitLoss` fallback
  — AVGO). Verified vs sample on AVGO: Revenue $75,465M, Net Income $29,317M, Net Margin 38.85%,
  Beta 1.47, Forward PE 20.12 — all match.
- Tab order: **Overview · Financial · Chart · Earnings reports · Company analysis**.

### 2026-08-15 — v3.79: Company page — price chart moved into a "Chart" tab
- The Watchlist-style price chart is no longer pinned at the top; it's now the **default "Chart"
  tab** on the Company page (tab order: Chart · Financials · Earnings reports · Company analysis).
  Chart is the default so lightweight-charts builds into a visible canvas; survives tab-switching.

### 2026-08-15 — v3.78: Financials — Price & Financial ratios (Beta, WACC, PE/PS/PB)
- New `services/valuation.py`: mixes SEC fundamentals with **live Yahoo prices** (free) →
  **Beta** (2y daily vs SPY), current + historical **PE / PS / PB**, a **WACC estimate**, and
  market cap. Historical ratios are **split-adjusted** (detects a stock split as a ~integer
  jump in share count — e.g. NVDA's 10:1 — and scales earlier years so price×shares stays
  consistent). `sec_xbrl` now also returns fiscal-year END dates for correct historical pricing.
- Financials tab: a **Price Ratios** table (PE/PS/PB, per-year + Current + 5Y/10Y) and a
  **Financial Ratios** strip (Market Cap, Price, Beta, WACC).
- Verified vs GuruFocus on NVDA: current PE 34.28 (34.50), PS 21.58 (21.66); historical PB
  2024=35.5/2026=28.99 (34.99/29.00). **Tier-3 honestly excluded** (marked in a note): Forward
  PE, PEG, "without-NRI". Beta (1.91 vs 2.22) & WACC (13.83% vs 18.01%) differ by lookback/assumptions.

### 2026-08-15 — v3.77: Financials — Annual/Quarterly toggle + TTM
- **Quarterly data + TTM.** New `sec_xbrl.quarterly_financials()`: single-quarter flows via YTD
  differencing (Q4 = FY − 9-month; derives the in-progress FY's start so the latest quarter shows),
  quarter-end balance-sheet values, rolling-TTM ROE/ROA/CCC, and a **TTM column** (flows = sum of
  last 4 quarters; stocks = latest).
- **Financials tab now has an Annual/Quarterly toggle** (alongside Line/Bar); every chart gets a
  **TTM point**, and the ratio tables' **"Current" column is now true TTM**.
- Verified vs GuruFocus on NVDA: quarterly revenue (Apr'26 $81.6B), **TTM revenue $253.5B, TTM net
  margin 62.97%, TTM ROE 114.29% — all exact**.

### 2026-08-15 — v3.76: Financials — per-year tag-drift merge (interest coverage now exact)
- `sec_xbrl.py` now **merges each metric across its candidate XBRL tags per fiscal year**
  (`_annual_merged`), so a company that switches the tag it uses for a line item mid-history is
  handled. Expanded short-term-investments + interest-expense candidate tags.
- Result on NVDA: **interest coverage now matches GuruFocus exactly** (128.30 / 329.77 / 503.42);
  cash ratio's newest year improved (still slightly low — NVDA splits FY26 ST-investments across
  debt-maturity tags). Fixed-asset turnover convention still to refine.

### 2026-08-15 — v3.75: Financials tab — ratio tables (Profitability / Debt & Liquidity / Efficiency)
- Below the trend charts, three **ratio tables** with per-fiscal-year columns + **Current + 5Y Avg
  + 10Y Avg** (horizontal-scroll, sticky ratio column): Profitability (gross/op/net margin, OCF/FCF
  margin, ROA/ROE/ROIC), Debt & Liquidity (cash/current ratio, interest coverage, debt/EBITDA),
  Efficiency (asset/fixed-asset/inventory/receivables turnover, DIO/DSO/DPO, CCC, capex ratios).
- Added ROIC + turnover ratios to `sec_xbrl.py`. Verified vs GuruFocus on NVDA: **current ratio,
  debt/EBITDA, inventory & receivables turnover, and 5Y/10Y averages match exactly** (margins /
  ROE / ROA already did).
- Known refinements (provider-specific conventions / XBRL tag drift): interest coverage, fixed-asset
  turnover, cash ratio for the newest year (short-term-investments tag), DPO/CCC (~few-day gap), and
  "Current" = latest FY until quarterly/TTM lands.

### 2026-08-15 — v3.74: Company page — Financials tab (SEC XBRL trend charts)
- New **"Financials" tab** on the Company page: 8 trend-chart panels from **SEC EDGAR XBRL**
  (free) — Revenue/Operating/Net Income · Cash Flow (OCF/FCF/NI/SBC) · Cash & Debt · Shares
  Outstanding · Cash Conversion Cycle · Revenue vs Net AR · Margins · Returns (ROE/ROA). **Line/Bar
  toggle** (Chart.js). Loaded on first tab activation; SEC fetch cached 12h.
- `services/sec_xbrl.py` (Phase A) feeds it; `GET /company-analysis/{symbol}/financials` shapes
  the panels. Verified vs GuruFocus on NVDA: revenue/NI/margins/ROE/ROA match; e.g. revenue
  FY22-26 = 26.9/27.0/60.9/130.5/215.9 B.
- **Still to come (phased):** Annual/Quarterly toggle + TTM (needs Q4 derivation), the ratio
  tables (Profitability/Debt/Efficiency), price/market ratios (Beta, PE/PS/PB), and share float
  (market data). ROIC deferred to the ratio phase.

### 2026-08-14 — v3.73: Earnings tab — render the HTML filing (proper formatting)
- The report viewer now prefers the **HTML filing** (real tables + formatting) over the plain
  Markdown. Served via new `GET /company-analysis/{symbol}/report.html` and shown in a
  **sandboxed `<iframe>`** (`sandbox=""`) under a **script-blocking CSP**
  (`script-src 'none'; object-src 'none'; base-uri 'none'`), so the untrusted SEC markup renders
  but can't execute or touch the app. An "open full ↗" link opens it in a new tab.
- Markdown is now the **fallback** (shown only when a filing has no HTML on file).
- `edgar_reports.py`: `read_report` → `filing_meta` + `read_file(kind)` (filename still resolved
  from the folder listing → no path traversal).

### 2026-08-14 — v3.72: Company page — Earnings-report tab (read the filing bodies)
- The Company page is now **tabbed: "Earnings reports" (default) | "Company analysis"**. The chart
  stays on top; the EDGAR inventory card + dossier sections split into the two tabs.
- The **Earnings reports** tab reads the **local EDGAR corpus** (`cfg.edgar_dir` /
  `TST_EDGAR_DIR`, default `C:\HermesSync\MarketResearch\QuarterlyReport`): a period list
  (10-Q/10-K, newest-first) with the **latest report auto-loaded** into an inline viewer; click any
  period to read its body (cleaned Markdown; raw HTML shown in a sandboxed iframe).
- New `services/edgar_reports.py` (`corpus_available`, `list_filings`, `read_report` — resolves
  (symbol, period) to a real file, so no path traversal) + `GET /company-analysis/{symbol}/report`.
  New `config.edgar_dir`. When the corpus isn't on the server, the tab falls back to the pushed
  inventory list with a note. **NOTE:** set `TST_EDGAR_DIR` in Hermes `app/.env` to the synced
  corpus path for the bodies to render.

### 2026-08-14 — v3.71: Chart tab — drop redundant title, move "Full company page" link
- Removed the `"<ticker> chart"` title row from `_sector_chart.html` — the chart's own header
  already shows the ticker + company name (was a double ticker). Moved the **"Full company page →"**
  link to the **bottom-right** of the pane.

### 2026-08-14 — v3.70: Sector page — Chart tab (inline, no new window) + faster chart load
- **Cancelled the new-window behaviour.** Symbol-panel ticker rows no longer open the Company page
  in a new tab (`target="_blank"` gone). The center column is now **two tabs — "Relative Rotation"
  and "Chart"**; clicking a ticker **switches to the Chart tab and loads that ticker's chart inline**
  (same lightweight-charts chart as the Watchlist: EMA20/50/200 + MATP/MBP lines + analyst band when
  on the board; price-only otherwise). A "Full company page →" link opens the full dossier.
- New `GET /sector/chart?symbol=X` → `_sector_chart.html` (reuses matp's `_chart_context`). The
  analyst-targets modal is included once on the page.
- **Faster chart load:** (1) the lightweight-charts library is **preloaded once** on the sector
  page (the old new-window path re-fetched it from the CDN every open); (2) **price cache is warmed
  on ticker hover** (`/matp/<sym>/prices`), so the chart's data is ready by click; (3) no full-page
  reload / EDGAR/company queries — just the chart fragment.
- Panes toggle via inline `display` (not the `hidden` class) — `hidden`+`flex` on one element
  conflicted and left the RRG 0-sized on tab-return; the RRG now re-fills correctly when reselected.

### 2026-08-14 — v3.69: Sector page — faster industry load (hover-prefetch + periodic re-warm)
- **Prefetch on hover:** hovering a sector row fires `/sector/industries` in the background so the
  cache is warm by the time you click — the click then returns from cache instantly (verified: a
  hover fires the request with no click; a second hover is deduped). Cleared on filter change
  (filtered = a different server cache key).
- **Instant "Loading…" feedback** in the industry-children and Symbol targets while a cold scrape
  runs (`htmx:beforeRequest`), so a cold click never looks frozen.
- **Periodic re-warm:** the startup pre-warm now loops every ~5h (was startup-only), keeping the 6h
  Finviz disk cache from ever expiring under a long-running server — the first click after 6h used
  to pay a ~6s cold scrape.

### 2026-08-13 — v3.68: Company page — list each downloaded EDGAR filing
- The Earnings-filings card now **lists every filing on file** (newest-first table): **period**
  (e.g. 2025-Q2), **form** (10-Q / 10-K badge), **file formats** (HTML · MD), and **when it was
  downloaded** — not just the aggregate summary.
- The reporter (`deploy/report_edgar_health.py` `_scan_ticker`) now rolls up a per-filing list
  (`filings: [{period, form, html, md, epoch}]`, capped 24, newest-first) alongside the existing
  aggregates; `edgar_health.ticker_status` passes it through with a human "downloaded N ago".
  **NOTE:** the list only populates after the EDGAR reporter is re-deployed + re-run on its host
  (AI-Hermes / Nous agent) so it pushes the new `filings` field; older reports fall back to the
  summary. Serving the filing *contents* still needs a separate path (files live on AI-Hermes).

### 2026-08-13 — v3.67: Company page — downloaded EDGAR earnings filings card
- The Company page (`/company-analysis?symbol=X`) now shows an **"Earnings filings · EDGAR"** card
  (above the analysis dossier) listing what the server has downloaded for the ticker: **status**
  (COMPLETE / GAPS / STUB badge), **latest period**, **quarters on file**, **10-K yes/no**,
  **HTML/MD file counts**, **newest-file freshness**, plus **missing quarters** and a stub-MD warning
  when applicable. Untracked tickers read "No earnings filings downloaded yet."
- Data comes from the pushed `EdgarIngestHealth` report (AI-Hermes scans the corpus and POSTs an
  inventory to `/api/ingest/edgar`; the files themselves live on that box). New
  `edgar_health.ticker_status(report, symbol, received_at)` returns one ticker's row (COMPLETE
  included, unlike `report_to_display` which lists only actionable rows); `company_analysis.py`
  looks up the latest report and passes it as `edgar`.

### 2026-08-13 — v3.66: Sector Symbol panel — Finviz criteria filter
- New **"☰ Filter"** control in the Symbol pane header (`_sector_filter.html`, loaded via
  `GET /sector/filter`). Paste a **Finviz screener URL**; its `f=` criteria codes are extracted +
  sanitized (`parse_finviz_filters` in `services/industry.py` — drops `sec_`/`ind_`, keeps only
  plain finviz tokens; we never fetch the pasted URL, only reuse its codes → no SSRF) and saved
  per-user in `prefs['sector_finviz_filter']`.
- `sector_industries(sector, extra_filters)` ANDs the criteria into the sector screener query
  (dropping the default `cap_midover` so the user's criteria fully govern; walks a few more pages
  since filtered sets are smaller). Both `/sector/industries` (header counts) and `/sector/symbols`
  (the ticker list) honour it, so **clicking an industry shows only tickers matching the criteria**.
- `POST /sector/filter` saves/clears the filter and fires `HX-Trigger: sector-filter-changed`; a
  listener in `sector.html` re-fetches the currently-selected industry's symbols so the list
  updates live. The Symbol-list header shows a **"· filtered"** badge; empty results read
  "No symbols match the filter". Verified: XLK Semiconductors 24 → 2 under `fa_pe_u25,ta_sma50_pa`.

### 2026-08-13 — v3.65: Sector symbol → new-window chart + company analysis
- Clicking a ticker in the Sector page's **Symbol** panel now opens the Company page in a
  **new window** (`target="_blank"` on the rows in `_sector_symbols.html`).
- The **Company page (`/company-analysis?symbol=X`) now shows the Watchlist chart at the top** —
  the same lightweight-charts candlestick with EMA20/50/200, **MATP & MBP** level lines, earnings
  badges, zoom controls, and (when available) the **analyst band + "Analyst targets →"** modal —
  followed by the company-analysis dossier sections below. `company_analysis.py` builds the chart
  context via matp's `_chart_context` (MATPLevel lookup + band), so it matches the Watchlist exactly.
- `_price_chart.html` guard relaxed from `chart_symbol and chart_matp is not none` → `chart_symbol`,
  so a ticker **not** on the MATP board still renders a **price-only** chart (MATP/MBP lines, the band,
  and "Plot on TV" stay conditional on their data). Safe for the other callers — `studies.html` and
  the MATP board already gate the include on `matp is not none` / `sel`.
- The quadrant SVG used a fixed `560×440` viewBox with `preserveAspectRatio="meet"`, so in a
  wide-but-short container it scaled to the *height* and letterboxed — small, centered. Now the
  viewBox is **measured from the container** each draw (`measure()`), drawn at the container's
  real px size with `preserveAspectRatio="none"` (aspect matches → no distortion), so it fills
  the whole panel (verified 878×306, 100% width & height).
- Added a **ResizeObserver** on the chart box (+ deferred first-paint redraws) so it re-fills on
  window/panel resize and when the Leaders panel expands/collapses — guarded against redraw loops
  (the box is flex-sized, not content-sized).

### 2026-08-13 — v3.63: Sector page — one resizable left panel, RRG fills window, StockCharts-style scrubber
- **Left column = ONE panel, 50:50, draggable divider.** The two cards (Sector & Industry,
  Symbol) merged into a single `#siPanel`; a `#siDivider` (`cursor-row-resize`) between the two
  panes adjusts their flex-grow ratio (default 50:50, clamped 15–85%). The ratio persists in
  `localStorage['sectorSiSplit']`. Each pane still scrolls internally.
- **RRG chart fits the panel window.** The fragment is now a flex column filling the card; the
  quadrant SVG is `flex-1` with `width/height 100%` + `preserveAspectRatio` (was a fixed `vh`
  cap), so it scales to the available space instead of overflowing/scrolling.
- **StockCharts-style scrubber replaces the plain slider.** Below the chart: a benchmark
  (SPY) **weekly sparkline** with the selected **tail window highlighted** (darker area +
  divider line), a **`$price  ·  N weeks ending <date>`** title, and a **blue→green range bar**
  (blue = weeks before the tail, green = the tail window, white handle at the end week).
  Click / drag anywhere on the sparkline or bar to move the tail's end week; Tail input + Play
  still work. `rrg_series()` now also returns the benchmark weekly closes (`bench`, `bench_name`)
  aligned to the week axis.

### 2026-08-13 — v3.62: Sector page — leader-ordered everywhere, fits the viewport
- **Left column 1/3 · 2/3 split.** The left `<aside>` is a fixed-height flex column: the
  **"Sector and Industry"** panel takes the top **1/3** (`lg:flex-[1]`) and the **"Symbol"**
  panel the bottom **2/3** (`lg:flex-[2]`), each scrolling internally (replaces the old
  `max-h-[52vh]` / `max-h-[40vh]` caps). Mobile keeps a `40vh` / `60vh` fallback.
- **Page heading dropped.** Removed the redundant **"Sector & Industry" `<h1>`** + description
  line — the nav menu already names the page — reclaiming that vertical space.
- **ETF leaders + Correlation cards removed.** The center column is now just the RRG, which
  fills the column height. The **ETF leaders table moved INTO the RRG card** as a collapsed
  `<details>` (click *"Leaders · relative strength vs SPY · ranked"* to expand) below the chart.
  `/sector/rrg` now also carries `etf_leaders()` rows; `/today/etf-leaders` + `/today/correlation`
  endpoints are untouched (still used by the Today page).
- **One leader ordering, everywhere.** New `etf.leader_order()` (rank = 1-month relative
  strength vs SPY, leaders-first) is the single source of truth: the **RRG list/legend**, the
  **Sector & Industry panel**, and the **collapsed leaders table** all sort by it, so they
  always agree. `sector_returns()` no longer sorts by raw 1M return; `rrg_series()` reorders
  its sectors to match.
- **Fits the viewport.** The page row is `lg:h-[calc(100vh-6rem)]` with `overflow-hidden` main
  — no page scroll; each panel (and the expanded leaders table) scrolls internally. RRG SVG
  capped at `50vh` so chart + controls + slider + axis fit without clipping.

### 2026-07-18 — v3.60: Sector & Industry — 3-level tree (Sector → Industry → Symbol)
- The left column is now a drill-down tree. **Top panel "Sector and Industry"**: click a sector
  → its **industry headers** (name + count) expand as **child rows right under it** (HTMX into a
  sibling `.sector-children`). **Bottom panel "Symbol"**: click an industry → its tickers
  (Ticker / Full Name / Last Price) list there.
- New `GET /sector/symbols?sector=&industry=` + `_sector_industry_headers.html` +
  `_sector_symbols.html`; `/sector/industries` now returns headers only. Sector *and* industry
  each keep a persistent selected highlight.

### 2026-07-18 — v3.59: faster industry load (cold ~20s → ~6s)
- The industry scrape now **sorts by market cap** (`o=-marketcap`), caps to the **top ~100
  names** (5 pages), and uses a **shorter courtesy sleep** (0.3s) via a new `page_sleep_s`
  arg on `fetch_ticker_industries`. Cold load drops from ~20s to ~6s; cached loads are instant
  (disk cache) — and the startup pre-warm now finishes in ~1 min, after which every click is
  instant (cache persists across restarts). Note: panel shows the top ~100 by market cap per
  sector (widen by raising `max_pages` in `services/industry.py`).

### 2026-07-18 — v3.58: Sector page speed + font-size control + RRG tail-only
- **Faster loads.** The Sector & Industry data is near-fixed but was re-fetched on every cold
  start. Now: (1) `finviz_screener.fetch_ticker_industries()` **persists to disk** (6h) so the
  ~18-page sector scrape survives restarts → industry panel loads instantly after the first
  fetch; (2) a **background pre-warm** on startup fills the ETF aligned-closes (Sector returns +
  RRG) and all 11 sector industry maps (disk-cache-aware), so users don't wait.
- **Font-size adjuster** top-right (A− / A / A+) — scales the whole rem-based UI via the root
  font-size; remembered in localStorage.
- **RRG shows only the tail** (per the Tail setting) — removed the faint full-history path/dots.
- **Industry list** drops the grey card background to match the Sector panel's clean style.

### 2026-07-18 — v3.57: RRG — remember each user's sector selection (server-side)
- The RRG sector **show/hide selection now persists per user** (survives reload + across
  devices). New `User.prefs` JSON column (Alembic `a0b1c2d3e4f5`) stores `{"rrg_sectors":[...]}`
  = the visible sector symbols.
- `GET /sector/rrg` seeds the legend/chart from the saved selection; `POST /sector/rrg/prefs`
  (debounced) saves it on every toggle. Default (no pref) = all sectors visible.

### 2026-07-18 — v3.56: RRG — full-name head labels + slanted per-week date axis
- RRG head labels now read **"Full Sector Name (TICKER)"** (e.g. "Technology (XLK)") instead of
  just the symbol.
- Under the slider, a **date label per week**, slanted (−55°) so all weeks fit — the progress bar
  reads as a dated time axis (MM-DD; full ISO date on hover).

### 2026-07-18 — v3.55: Sector & Industry — industry table + RRG show/hide + history dots
- **Industry drill-down is now a table** — columns **Ticker · Full Name · Last Price** — with the
  industry name **bold**. `fetch_ticker_industries()` also returns `company` (from
  `data-boxover-company`); surfaced per ticker.
- **Lighter hover** on sector + industry + ticker rows (emerald tint, not grey).
- **RRG sector show/hide** — a legend of "Name (SYM)" chips; click to toggle each sector on the chart.
- **RRG slider = time history** — a tick per week + first/last week dates under the slider.
- **RRG plots a dot at every history point** (faint full path up to the scrub position) with the
  recent tail emphasized.

### 2026-07-18 — v3.54: Sector & Industry left-column polish
- Panels renamed: **Sector performance → Sector**, **Industries → Industry**.
- Both panels are now **fixed-height and scroll internally** (`max-h` + `overflow-y-auto`);
  scrollbars are invisible-until-hover (inherited from `base.html`).
- **Clicked sector stays highlighted** (delegated selected-state; persists across the
  industry-panel swap).
- Sector rows use **full sector names** (Consumer Discretionary / Consumer Staples /
  Communication Services); `ETF_UNIVERSE` labels updated (also flows to ETF leaders/RRG).
- Industry drill-down lists tickers **with last price** — `fetch_ticker_industries()` now also
  returns `price` (from the Finviz TS block), surfaced per ticker in the collapsible industry list.

### 2026-07-18 — v3.53: Sector & Industry — industry drill-down (click a sector → tickers by industry)
- Clicking a sector in the left **Sector performance** panel now loads that sector's tickers
  **grouped by industry** into the **Industries** panel below it (HTMX) — instead of navigating
  to the Watchlist. Each ticker links to its Company Analysis.
- `resources/finviz_screener.fetch_ticker_industries()` — new (pure addition): parses the
  `data-boxover-industry` attribute from the Finviz v=111 overview, paginated + 1h cached →
  `[{symbol, industry}]`.
- `services/industry.sector_industries()`: SPDR→Finviz-sector map, groups tickers by industry
  (HTML-unescaped, sorted by count). `GET /sector/industries?sector=XLK` + `_sector_industries.html`.
- `_sector_returns.html` rows rewired from `/matp` link → HTMX into `#industryPanel`.

### 2026-07-18 — v3.52: Sector & Industry — native interactive RRG (scrubbable tail) + StockCharts link
- New **native interactive RRG** as the centerpiece of `/sector`: 11 sector SPDRs on the
  RS-Ratio/RS-Momentum quadrant (weekly), with a **movable tail** (default 5 weeks, 1–12) and a
  **week slider + ▶ play** so you can scrub through the rotation over time. Pure SVG + JS.
- StockCharts embedding is **blocked** by their headers (`X-Frame-Options: SAMEORIGIN`,
  `CSP frame-ancestors 'self'`), so instead there's an **"Open on StockCharts ↗"** link-out button
  on the RRG card.
- `services/etf.rrg_series()` (full weekly RS-Ratio/RS-Momentum series per sector, aligned to a
  common week axis, last 26 wks) + `GET /sector/rrg` + `_sector_rrg.html`.
- `sector.html` restructured: left column (sector returns + Industries stub), center RRG, ETF
  leaders + correlation below.

### 2026-07-18 — v3.51: Sector & Industry — left panel of sector returns (1/2/4/8 month)
- Added a **left panel** to the Sector & Industry page: a **sector-performance table** with
  each SPDR sector's total return over **1M / 2M / 4M / 8M** (color-coded, sorted by 1M
  desc, with an SPY benchmark row; rows link to the ticker on the Watchlist).
- New `services/etf.sector_returns()` (approx trading-day lookbacks 21/42/84/168; reuses the
  shared ~15-min-cached aligned closes) + `GET /sector/returns` fragment + `_sector_returns.html`.
- `sector.html` restructured to left panel + right rotation-cards grid.

### 2026-07-18 — v3.50: nav revamp — top-down funnel (Macro → Sector & Industry → Company → Watchlist → Portfolio)
- Reworked the top nav to **5 flat top-level menus**: **Macro** (`/research?kind=macro`),
  **Sector & Industry** (`/sector`, new), **Company** (`/company-analysis` — the dossier),
  **Watchlist** (`/matp`, renamed from MATP), **Portfolio** (`/portfolio`).
- New **`HIDDEN_KEYS`** in `menus.py`: Today (landing), Company-research (kind=company),
  Studies, Strategy, Patterns stay **granted + reachable by URL** but off the nav — kept in
  `ALL_KEYS` so their `require_menu()` guards still pass. Re-add to `MENUS` to resurface.
- New **Sector & Industry** page (`routes/sector.py` + `sector.html`): sector rotation
  reuses the existing `/today/*` cards (ETF rotation/RRG, ETF leaders, correlation) via HTMX;
  an Industry-KPI peer scorecard card is stubbed for Phase 2 (agent).
- `main.py`: register the sector router (+ menu guard + Jinja globals).

### 2026-07-18 — v3.49: HOTFIX — Company Analysis page 500'd (missing Jinja globals)
- `company_analysis_routes` was missing from `main.py`'s Jinja-globals loop, so its
  template env had no `nav_for`/`version` → the `/company-analysis` page 500'd on render.
  Added it to the loop. (The nav item itself is correct for admins/moderators; a member
  needs the `company_analysis` menu granted to see it.)

### 2026-07-18 — v3.48: Company Analysis page (Phase 1 scaffold)
- New **Investing → Company Analysis** page (`/company-analysis`): a per-ticker dossier with
  5 fixed sections — **Business Model, Business Segment, Competitive Analysis, Suppliers,
  Key Metrics (KPI)**. Full design: `COMPANY_ANALYSIS_DESIGN.md`.
- New `CompanyAnalysis` model (one row per symbol+section: `body`, structured `content`,
  `sources`, `source_kind`, `confidence`, `industry`, `as_of`). Table auto-created via
  `create_all` (Alembic still the open gap before prod data).
- Phase 1: page + nav (`company_analysis` menu key) + moderator-editable sections + ticker
  search (reuses MATP's search) + provenance/confidence badges. **Suppliers** is designed as a
  tiered value chain (tier-1 filing-cited / tier-2 industry-knowledge inference); **KPI** as an
  industry peer scorecard — both filled by the agent in Phase 2.
- Agent-push endpoint `POST /api/company-analysis/{symbol}/{section}` (X-API-Key) ready for the
  Nous agent to generate sections from EDGAR + industry knowledge (mirrors the MATP push pattern).
- Files: `models.py`, `routes/company_analysis.py`, `routes/api.py`, `menus.py`, `main.py`,
  `templates/company_analysis.html`.

### 2026-07-18 — v3.47: faster watchlist load + resizable watchlist/chart split
- **Watchlist load speedup.** The grid was re-deriving trend/signal by fetching
  **2 years of daily bars from Yahoo per ticker** + running pattern detectors on every
  load (dozens of heavy calls on the "All" board; in-memory cache cold-starts each
  deploy). New `_watchlist_signals_fast()` takes trend/signal from the **stored
  MATPLevel** values (the agent already computes them) and fetches only the
  **lightweight 1-day quote** for the current price. The qualified/disqualified split
  (price > MBP, downtrend) still works — it only needs price + trend. Each ticker goes
  from "2y history + 3 detectors" to one tiny quote call. (The old
  `_watchlist_signals`/`_ticker_analysis` stay for the single-ticker chart detail +
  Studies page.)
- **Resizable watchlist ↔ chart.** The MATP watchlist rail is no longer a fixed 20rem —
  drag the handle between it and the chart to widen it (so the full column set, incl.
  the new TV/delete buttons, is visible). Width persists in `localStorage`;
  double-click the handle to reset. Desktop only (`matp.html`).

### 2026-07-18 — v3.46: delete a ticker from the MATP watchlist (moderators)
- Each watchlist row now has a **`×` delete button** (moderators/admins only) to
  remove that ticker from the MATP board. New `POST /matp/{symbol}/delete`
  (`require_moderator`) hard-deletes the `MATPLevel` row and returns JSON; the
  front-end drops just that row (no list reload). `MATPHistory` is kept.
- A Finviz-filter ticker can reappear on the next filter run (manual removal, not a
  permanent block); a Selective/individual ticker stays gone until re-added.
- Templates: `_wl_macros.html` `ticker_grid` gains a `can_delete` arg → a trailing
  delete column + per-row `.wl-del` button; `_watchlist.html` passes
  `user.can_moderate`; `matp.html` adds a capture-phase `.wl-del` handler (confirm →
  POST → remove row) that preempts the row's HTMX chart-load, mirroring the TV button.

### 2026-07-18 — v3.45: FIX — MATP page hard-reloaded every 20s forever
- Removed the blunt full-page `setTimeout(location.reload, 20000)` in `matp.html`
  (gated on `open_reqs`). It had **no staleness check**, so a MATP refresh request
  stuck in `pending` (agent not polling the queue) hard-reloaded the whole page
  every 20s indefinitely.
- Auto-refresh is now solely the runs panel (`_runs_panel.html` / `_runs_context`),
  which was already staleness-aware: it polls only while a run is genuinely active
  (5–10s), reloads **just the board** once a run completes, and sets `poll_in=0`
  (STOP) when a run goes stale. Net: the board still updates when a run finishes,
  but a stuck request no longer refreshes the page in a loop.

### 2026-07-18 — v3.44: "Plot on TV" — draw MATP/MBP on the user's own TradingView
- New per-user action on `/matp`: click a ticker's **⧉** (per watchlist row) or the
  **▧ Plot on TV** button in the chart-pane toolbar → the ticker's **MATP + MBP**
  levels are drawn as two labelled horizontal lines on that user's **own**
  TradingView (web, in Chrome).
- **How it works (no server access to TV):** each user runs a tiny local **TV bridge**
  (`resources/tradingview-mcp/bridge/tv_bridge.mjs`, zero-dependency Node) on their
  own machine. The browser `fetch`es `http://127.0.0.1:9223/plot?symbol=…&matp=…&mbp=…`;
  the bridge drives that user's Chrome over CDP (reusing the TradingView MCP's chart
  API). The Hermes server never touches a TV — every user only ever plots on their own
  chart. Portable: the bridge + `launch_tv_bridge.bat` travel with the repo; nothing to
  `npm install`.
- **Idempotent:** the bridge tracks the line ids it created per symbol and removes its
  own previous MATP/MBP lines before redrawing — clicking again **refreshes** the two
  lines in place, never stacks duplicates, and never touches the user's manual drawings.
- Templates: `_wl_macros.html` (per-row `.tv-plot` span + 7th grid column),
  `_price_chart.html` (chart-pane `Plot on TV` button, gated on `chart_tv_plot`),
  `_chart_pane.html` (sets `chart_tv_plot`), `matp.html` (`window.plotOnTV` + a
  capture-phase click handler that preempts the row's HTMX navigation, plus a toast).
- Bridge setup + the "Chrome already running" gotcha: see
  `resources/tradingview-mcp/bridge/README.md`.

### 2026-06-18 — v3.43: Today Overview Phases 2 & 3 — ETF leaders + correlation + RRG (page complete)
- The last three placeholder cards are now **live**, completing the Today Overview:
  - **ETF leaders** (`/today/etf-leaders`) — 11 US sector SPDRs ranked by 1-month
    relative strength vs SPY, with 1w/1m/3m returns + a leading/lagging marker.
  - **Correlation** (`/today/correlation`) — 60-day daily-return Pearson heatmap across
    SPY + all sectors (12×12, green=together / red=inverse).
  - **ETF rotation (RRG)** (`/today/rrg`) — JdK-style RS-Ratio / RS-Momentum quadrant
    graph (Leading/Weakening/Lagging/Improving) with per-sector weekly tails, drawn as an
    auto-scaled client-side SVG.
- New `services/etf.py`: one parallel, ~15-min-cached **aligned daily-close fetch**
  (SPY + 11 ETFs, live via Yahoo) feeds `etf_leaders()`, `correlation_matrix()`, `rrg()`.
  **Pure Python** (Pearson, rolling z-scores, weekly resample) — no numpy/pandas, so
  **no new Hermes dependency**. Soft-fail to friendly messages.
- Verified live: 501 aligned dates fetched in ~1.5s; XLK leading; SPY–XLE corr −0.46;
  11 ETFs plotted with quadrants. RRG SVG script passes `node --check`; full page renders;
  app imports.
- **Today Overview is now feature-complete** (calendar + sentiment + 2 news feeds + ETF
  leaders + correlation + RRG). All data live; nothing reads parquet.

### 2026-06-18 — v3.42: Today Overview Phase 1 — sentiment + market news + company news
- Three placeholder cards are now **live**, each lazy-loaded via HTMX into its own
  endpoint so a slow source never blocks the page:
  - **Market sentiment** — CNN Fear & Greed gauge (score + rating + zone-coloured bar)
    + the VIX level (`/today/sentiment`).
  - **Market news** — broad-market headlines via Yahoo RSS (^GSPC) (`/today/news`).
  - **Company news** — per-ticker Yahoo RSS headlines for the active watchlist
    (signals first), merged newest-first (`/today/company-news`).
- New `services/market.py`: `fear_greed()`, `market_news()`, `company_news()` — all
  **live** (httpx + stdlib XML/email parsing, no new deps), 10-min TTL cache, soft-fail
  to None/[] so a dead feed shows a friendly message instead of 500. Company news uses a
  bounded thread pool, cached per symbol. VIX reuses `prices.fetch_quote("^VIX")`.
- Verified live: Fear & Greed + VIX + 12 market + 12 company headlines fetched and
  rendered; full page renders; compiles; app imports.
- Remaining: Phase 2 (ETF service → correlation → leaders), Phase 3 (RRG).

### 2026-06-18 — v3.41: HOTFIX — Today Overview 500'd on login
- v3.39's new `today` route module has its own `Jinja2Templates`, but it was **missing
  from the loop in `main.py` that injects the `nav_for`/`version` Jinja globals** into
  each route's env. Rendering `base.html` (which calls `nav_for(user)`) therefore raised
  → every login 500'd, because `/today` is now the landing. Added `today_routes` to that
  loop.
- Why earlier checks missed it: offline `get_template()` only **parses**, and
  `import app.main` doesn't **render** — the missing global only surfaces at render time.
  Now verified by rendering `/today` through the route's real env (nav_for present,
  full page renders).

### 2026-06-18 — v3.40: Selective tickers are schedulable (own refresh cadence)
- The ad-hoc **Selective tickers** set (active MATPLevels with `filter_id` NULL) now has
  its **own** scheduled MATP refresh, independent of any Finviz filter being due.
- **Data:** new singleton `SelectiveSchedule` (`models.py`, id=1, `run_interval` /
  `last_run_at` / `next_run_at`) + Alembic migration `e7f8a9b0c1d2` (head was
  `d6e7f8a9b0c1`); `get_selective_schedule()` lazily creates the row. Portable ORM only.
- **UI:** the Selective set moved from a card at the bottom to a **pinned card at the top
  of the Finviz Filter panel** with the same interval dropdown (off/daily/weekly/monthly/
  quarterly) + next/last (`finviz.html`); new `POST /finviz/selective/interval` route sets
  the cadence (due-now on change, like a filter).
- **Agent contract:** `/api/due-filters` now returns a `selective` object
  `{due, interval, tickers}`; `manual_tickers` is returned when a filter **or** the
  selective schedule is due. `MatpIngest` gained a `selective` flag — the agent's closing
  push with `selective:true`+`final:true` (no `filter_id`/`prune`) **advances the selective
  schedule**, mirroring filter runs. Contract documented in the matp `SKILL.md`.
- **Follow-up (Nous box):** the matp skill must act on `selective.due` — that's a separate
  agent deploy; until then the schedule is stored/shown but not auto-run.
- Verified: models/api/finviz compile, migration imports, finviz.html parses, app imports
  (create_all adds the table), and a singleton lifecycle test (create → due → advance →
  still one row) passes.

### 2026-06-18 — v3.39: Today Overview landing page (Phase 0 scaffold)
- New **Today Overview** page (`/today`, `routes/today.py` + `today.html`) — now the
  **post-login landing for all approved users** (flipped the redirects in `auth.py` ×2
  and the root route in `main.py` from `/matp` to `/today`).
- Added as the **first** nav item (`menus.py`); it's **always granted** (special-cased
  in `allowed_keys`) so the per-user menu ACL can't revoke the landing.
- Responsive card grid with 7 highlight cards. **Live now:** the embedded TradingView
  **economic calendar** (US, high/medium impact, themed to the dashboard's light/dark).
  The other six — market sentiment, market news, company news, ETF rotation (RRG), ETF
  leaders, correlation — are styled placeholders; their lazy endpoints land in later
  phases. All data will be fetched LIVE (Yahoo/httpx), never parquet.
- Roadmap: Phase 1 = news + sentiment (Fear&Greed/VIX) + company news; Phase 2 = ETF
  service → correlation heatmap → ETF leaders; Phase 3 = RRG quadrant graph (sector
  SPDRs vs SPY).
- Verified: routes/menus/auth compile, today.html parses, its script passes
  `node --check`, `today` stays granted for a restricted member, app imports clean.

### 2026-06-17 — v3.38: Agent-page run time shows local too
- The /agent "working now" panel (`_agent_runs.html`) rendered the run's `created_at`
  as raw UTC `%H:%M` ("… · Admin · 14:23"); now uses the localtime `time_only` macro so
  it shows the viewer's local clock. (The "online · 3m ago" + `next_run` strings are
  relative / agent-supplied, so they're unchanged.)
- Verified: template parses, app imports clean.

### 2026-06-17 — v3.37: Active-runs panel time shows local (+ time-only localtime mode)
- The active-runs panel ("waiting for the agent … · Admin · 14:23") rendered
  `r.created_at` as raw UTC `%H:%M`. Now uses the localtime macro so it shows the
  viewer's local clock (`_runs_panel.html`).
- Added a **`time_only=True`** mode to `_time.html` `localtime()` (emits
  `data-localtime`); `base.html` formats those as `{hour, minute}` local — for compact
  "today" timestamps with no date. (Full + `date_only` modes unchanged.)
- Verified: templates parse, the macro renders all three modes, base.html scripts pass
  `node --check`.

### 2026-06-17 — v3.36: Watchlist defaults to All on every fresh visit
- A bare `/matp` previously **restored the last-used filter from localStorage** (an
  early-paint redirect). Removed that — the board now always opens on **All** (server
  default `sel_wl="all"`). Picking a filter still works (adds `?wl=` for that view) but
  is no longer remembered across fresh visits (`matp.html`).
- Dropped the now-unused `localStorage('matp_wl')` write from the selector.
- Verified: matp.html parses; app unchanged server-side.

### 2026-06-17 — v3.35: Downtrend tickers are disqualified too (not just Price > MBP)
- The watchlist's **Disqualified** bucket (`matp.py` `matp_watchlist`) now holds a ticker
  if `price > MBP` **OR** it's in a **downtrend** (EMA20<EMA50<EMA200, from the live
  EMA-stack trend, falling back to the stored trend). No long setup either way.
- Section header relabelled **"Disqualified · Price > MBP or downtrend"**
  (`_watchlist.html`). The existing trend badge (▼ down) / red price already show which
  reason applies per row.
- Verified: matp.py compiles, template parses, app imports clean.

### 2026-06-17 — v3.34: Live trend uses the EMA-stack rule (strong uptrend tier)
- The watchlist's **live** trend badge previously came from `patterns.trend()` (an
  EMA20-**slope** rule). It now uses the new `patterns.ema_stack_trend()` (`resources/`)
  per the user's rule:
  - **strong uptrend** — EMA20 > EMA50 > EMA200 (badge `▲▲`, tooltip)
  - **uptrend** — EMA20 > EMA50 (badge `▲ up`)
  - **downtrend** — EMA20 < EMA50 < EMA200 (badge `▼ down`)
  - **sideways** — otherwise (`— flat`); **unknown** if < 200 daily bars
- `_ticker_analysis` (`matp.py`) routes through the stack rule; the bounce signal
  (HOT/WARM/WATCHING) now fires for both `up` and `strong_up`. `trend_badge`
  (`_wl_macros.html`) renders the new tiers and still maps the agent's stored labels
  (Uptrend/Downtrend/Sideways). The dashboard fetches 2y of daily bars, so EMA200 is
  well seeded.
- Note: the agent's stored trend (MATP skill `classify_trend`, runs on the Nous box)
  still uses its stricter close+slope rule and is only the fallback when live data is
  unavailable — align it separately if exact agreement on the fallback is wanted.
- Verified: `patterns.py` + `matp.py` compile, `ema_stack_trend` returns the right tier
  on synthetic series, `trend_badge` renders all runtime/stored values, app imports clean.

### 2026-06-17 — v3.33: Clicking a watchlist ticker swaps only the chart (no full reload)
- **Problem:** clicking a ticker did a full-page navigation to `/matp?symbol=…`, which
  re-lazy-loaded the whole watchlist and re-ran `_watchlist_signals()` (live trend/signal
  detection, Yahoo fetch per name) for **every** ticker — so every click reloaded the
  whole watchlist.
- **Fix:** ticker rows now HTMX-swap **only** the chart pane. New `GET /matp/chart`
  endpoint (`matp.py`) renders the new `_chart_pane.html` partial for one symbol, and the
  shared `_chart_context()` helper recomputes only the selected ticker's band/patterns
  (matp_home reuses it). Rows carry `hx-get` → `#chartPane` + `hx-push-url` (URL still
  updates; href kept as no-JS / middle-click fallback). Route declared before `/{symbol}`
  so it isn't shadowed.
- The watchlist DOM is left intact, so a small delegated script (`matp.html`) moves the
  "selected" highlight to the clicked row by toggling the same Tailwind classes the server
  renders (keeps the light/dark remap working).
- Result: selecting a ticker is now a single small request for that ticker's chart, not a
  whole-watchlist recompute. `_wl_macros.html` `ticker_grid` is used only by the MATP
  watchlist, so the change is scoped there.
- Verified: matp.py compiles, templates parse, `_chart_pane.html` renders a full chart
  pane (+ no-ticker fallback), all matp.html scripts pass `node --check`, app imports clean.

### 2026-06-17 — v3.32: Dashboard timestamps render in the viewer's local time
- Server stamps are UTC, but every user now reads dashboard times in **their own
  local timezone**. New reusable macro `_time.html` `localtime(dt, date_only=False)`
  emits `<time class="localtime" datetime="<ISO-UTC>">…UTC</time>` (trailing `Z` forces
  UTC parsing even when SQLite returns the datetime naive); a global script in
  `base.html` rewrites those elements to `toLocaleString()` in the browser and re-runs
  after HTMX swaps (lazy-loaded panels). JS-off fallback = the UTC text.
- Applied to the MATP-area timestamps: screener watchlist **Refreshed** (`_watchlist.html`),
  chart **calculated** (`_price_chart.html`), targets **Extracted** (`_targets_modal.html`),
  and the detail page **Updated** + MATP-history table (`matp_detail.html`). Hover shows
  the full local time + timezone.
- Other pages' timestamps (agent, research, studies chat) can adopt the same macro on
  request — the mechanism is global.

### 2026-06-17 — v3.31: Studies compact chart is 3/4 of the panel (S/R dock takes 1/4)
- On the Studies / curate page, the scroll-compact chart now shrinks to **75%** of the
  middle panel (was 50%), so the chart stays large when reduced and the trade-levels /
  support-resistance panel docks into the remaining **1/4** (`studies.html`
  `#studyMain.compact #chartHost { width: 75% }`).
- The docked trade-levels grid drops from **3-up to 2-up** so the numbers stay readable
  in the narrower 1/4 column (`#sideCol .lv-grid`).

### 2026-06-17 — v3.30: Watchlist "Refreshed" date + reliable filter last-run stamp
- **Screener watchlist now shows a "Refreshed <date> UTC" line** at the top of the
  grid (`_watchlist.html`), so a watchlist's freshness is visible without opening a
  chart. Source (`matp.py` `matp_watchlist`): for a Finviz-filter watchlist it's the
  filter's `last_run_at` (advanced when the scheduled MATP run completes); for All /
  Selective it falls back to the newest ticker `as_of` in the set.
- **`last_run_at` decoupled from the schedule gate** (`api.py` `/matp` finalize): it
  used to advance only when `RUN_INTERVALS.get(interval)` was truthy, so a finished run
  on an `off`/manual filter never stamped a date. Now **every** completed filter run
  (`final=True` + `filter_id`) sets `last_run_at = now`; `next_run_at` still only moves
  when the filter is on a schedule. Makes the watchlist date trustworthy regardless of
  interval.
- **Data Ingest page** (`finviz.html`) now shows the `last …` date even for `off`
  filters (it updates now), not just scheduled ones.
- Verified: api.py/matp.py compile, templates parse, `_watchlist.html` renders the date,
  app imports clean.

### 2026-06-17 — v3.29: Dark / light theme toggle (persisted, contrast-safe both ways)
- The whole dashboard can now switch between **dark and light** via a sun/moon
  **toggle button** in the header (between the Nous Hermes pill and the user menu).
  Choice persists in `localStorage` (`theme`), default **light** (no regression for
  existing users). `base.html` sets `<html class="light">` from a tiny `<head>`
  bootstrap **before paint** (no flash-of-wrong-theme).
- Reworked the theme CSS in `base.html`: **dark is now the default** (the app's native
  Tailwind classes), and the whole light remap is **scoped under `html.light { … }`**
  (CSS nesting) so the toggle flips the entire block at once. Restored the dark body
  gradient as default + `html.light body` for the light gradient. `<body>` no longer
  hard-codes `bg-white text-slate-900` — theme colour comes from the scoped CSS.
  Both modes keep contrasted fonts (dark = light text on dark; light = dark text on
  light, the existing `!important` remaps incl. hover variants).
- **Price chart follows the theme** (`_price_chart.html`): chart background/text pick
  white/`#334155` in light vs `#0b1220`/`#94a3b8` in dark at creation (was hard white),
  so a dark dashboard no longer shows a white chart. (Re-colour applies on next chart
  load after a toggle.)
- Also folded in the two watchlist tweaks: **ticker name fully shown** (`_wl_macros.html`
  sym col `minmax(3.8rem,1fr)` + `whitespace-nowrap`) and the **"Dropped from filter"
  list removed** (`_watchlist.html`).
- Verified: templates parse (jinja), both `base.html` scripts + the chart script pass
  `node --check`, `app/__init__.py` compiles.

### 2026-06-17 — v3.28: Chart header is one slim line (ticker · name · price · change)
- Replaced the 2-row TradingView single-quote widget with a **custom single-line
  header**: `ticker` (links to TradingView) · `company name` · `price` · `change%`,
  all inline at 2.5rem. Name/price/change are pulled live from Yahoo's chart meta via
  new `prices.fetch_quote()` (cached ~1 min, soft-fail), returned from `/matp/{sym}/
  prices` as `quote`, and filled by the chart script (bars fallback if no quote).
  Verified live (AAPL → "Apple Inc." 299.24 +0.95%); JS passes `node --check`.

### 2026-06-17 — v3.27: Watchlist font up; slimmer light chart header
- **Watchlist font increased** (`_wl_macros.html` `ticker_grid`): rows `text-[11px]`→
  `text-[13px]`, header `[9px]`→`[10px]`, trend `[10px]`→`[12px]`; widened the
  numeric columns so larger numbers still fit.
- **Chart header slimmer + light**: the TradingView single-quote header dropped from
  5.5rem → 3.5rem and switched `colorTheme` dark→light to match the white theme.
  (A true single-line custom header w/ company name would need a name-lookup — left
  as a follow-up.)

### 2026-06-17 — v3.26: Selective (ad-hoc) tickers listed + in the routine refresh
- The Finviz Filter tab now lists the **Selective tickers** — the ad-hoc 'individual'
  watchlist names (active `MATPLevel`s with no source filter) the user keyed in from the
  screener — as chips with a count.
- Those tickers are exposed to the routine refresh: `GET /api/filters` and
  `/api/due-filters` now return a **`manual_tickers`** list so the agent refreshes them
  alongside the screen filters. (Agent follow-up: the matp skill must read
  `manual_tickers` and refresh them directly — they have no screen URL.)

### 2026-06-17 — v3.25: Analyst targets show when each was extracted
- The MATP analyst-targets pop-out (`_targets_modal.html`) gains an **Extracted**
  column = `MATPTarget.as_of` (when our system first recorded/extracted the target),
  distinct from **Issued** (the analyst's `target_date`). Shows the date, with the
  full `YYYY-MM-DD HH:MM UTC` on hover; "-" when unknown. `_ticker_targets` now carries
  `as_of`.

### 2026-06-17 — v3.24: Data Ingest split into tabs
- Restructured the Data Ingest page into three tabs: **Finviz Filter** (the saved
  screener filters), **Market Data** (Price Data History + Ticker Profile, kept
  together), and **EDGAR Filings**. Client-side tab switching (deep-linkable via
  `#finviz/#market/#edgar`). Removed the **"Universe health by category"** block from
  Price Data History per request. Verified empty + populated branches render and the
  tab JS passes `node --check`.

### 2026-06-17 — v3.23: Data Ingest moved to an admin-only Settings menu
- "Data Ingest" (the `/finviz` filter manager) is now **admin-only**: removed from the
  Intraday menu, placed under a new admin-only **Settings ▾** dropdown in the nav (next
  to Admin), and the route is locked with `require_admin` (members/moderators get the
  standard 403). Dropped the `screener` key from the member-grantable menu registry
  (Intraday now = Strategy only). Verified: members can't see or reach it; admins can.

### 2026-06-17 — v3.22: Price chart goes light (match the white theme)
- The Lightweight-Charts price chart (`_price_chart.html`, MATP/Studies) now uses a
  **white background** + slate text + lighter grid/axis borders, to match the v3.19
  light theme (was `#0f172a` dark). Candle/EMA/MATP-MBP colours unchanged (all read
  fine on white). Also flipped the hidden Pattern Trainer chart for consistency.

### 2026-06-17 — v3.21: Nav dropdown fixes (close-on-click-away + light-theme hover)
- **Dropdowns now close** when you open another or click away (and on Escape). Native
  `<details>` stay open otherwise — added a capture-phase document click handler that
  closes any other open `header details[open]`.
- **Light-theme hover fixed**: the `hover:` variants (`hover:bg-slate-800`,
  `hover:text-slate-100/300`, accent `-300` hovers) weren't in the v3.19 remap, so on
  hover the background went dark and text dark → "black, can't read the words". Added
  the hover-state overrides (bg → light, text → dark / deep accent).

### 2026-06-17 — v3.20: Per-user menu access (admin-controlled)
- New **per-page menu access control**. The admin grants each member which menus they
  can use; ungranted menus are **hidden from the nav AND blocked at the URL** (303
  redirect to their first allowed page). Admins/moderators always see everything.
- `app/menus.py` is the single registry (key/label/group/href) + helpers:
  `allowed_keys(user)` (admin/mod → all; member `menu_access=None` → all for
  back-compat; else the stored list), `user_can`, `nav_for(user)` (the access-filtered
  grouped nav, registered as a Jinja global), and `require_menu(*keys)` (route-guard
  dependency).
- `base.html` renders the nav from `nav_for(user)`. Guards applied centrally via
  `include_router(dependencies=[Depends(menus.require_menu(...))])` on matp/studies/
  finviz(screener)/research(macro|company)/strategy/portfolio.
- DB: `users.menu_access` JSON list (Alembic `d6e7f8a9b0c1`, nullable, default-open).
  Admin console gains a **Menus** column — a per-member checkbox dropdown (`POST
  /admin/users/{id}/menus`) showing `granted/total`. Verified: migration up, access
  logic, nav filtering, and admin form all render.
- Flipped the dashboard from dark to a **white/light theme** via a **centralized remap
  in `base.html`** — one `<style>` block `!important`-overrides the ~30 dark utility
  classes the templates use (surfaces dark→white, text light→dark, borders, and the
  colored accent `-300` text → deeper shades for contrast on white). Body background +
  `<body>` class flipped to light too. No per-template edits — fully reversible by
  deleting that block. First pass; some accent/contrast spots may need tuning once seen.

### 2026-06-17 — v3.18: Fix — nav dropdowns were clipped by the nav's overflow-x
- The grouped-nav dropdown panels were invisible because the `<nav>` had
  `overflow-x-auto`, which forces a clipping box (when one overflow axis is `auto`
  the other can't stay `visible`), cutting off the absolutely-positioned panels.
  Removed the overflow (added `flex-wrap` for safety on narrow screens) — the few
  grouped items fit without horizontal scrolling and the dropdowns now show.

### 2026-06-17 — v3.17: Navigation regrouped into categories
- The flat top-nav is now **grouped dropdowns** by trading horizon (user IA):
  **Investing** (Macro / Company → `/research?kind=…`), **Swing & Trend**
  (MATP / Studies), **Intraday** (Screener=`/finviz` renamed / Strategy), and a
  top-level **My Portfolio**. Each group is a `<details>` dropdown; the active group
  highlights from the current path.
- New placeholder pages + routes: **`/strategy`** (Intraday — the Finviz→levels→Alpaca
  pipeline home) and **`/portfolio`** (Alpaca account view) — both "under construction"
  shells (`strategy.html`). Registered in `main.py` (+ version-globals).
- `research` route takes `?kind=macro|company` to filter the list (drives Macro/Company).
- Profile moved into the user dropdown (kept reachable). "Data Ingest" label → "Screener".
- Per user request: removed the **Patterns** entry from the nav menu (`base.html`) and
  **disabled the patterns router** (`main.py` `include_router` commented out → routes
  no longer registered, `/patterns*` 404s). The code, templates, models, and the
  `strategy/patterns` detector engine are **kept intact** — re-enable by uncommenting
  the one `include_router` line and restoring the nav entry.

### 2026-06-17 — v3.15: Pattern Trainer — draw spawns in the visible range
- "Draw ascending triangle" now places its handles inside the chart's **currently
  visible range** (`getVisibleLogicalRange`, at ~20%/70% across it), not the last ~30
  bars — so the triangle appears where you're looking even after scrolling back.
  Falls back to the recent window if the view is empty/too narrow.

### 2026-06-17 — v3.14: Pattern Trainer — Reset (start over) button
- New **`POST /patterns/{id}/reset`** + a **Reset (start over)** button in the
  calibration card: deletes ALL saved examples, clears the fitted calibration (back
  to seed thresholds), and sets status to `learning` — a blank slate to re-teach.
  Confirms first; the code/spec (`detect.py`, `pattern.md`) is untouched. UI clears
  the gallery, readiness, and threshold chips on success.

### 2026-06-17 — v3.13: Pattern Trainer — measured-move target + H at the base
- Matches the user's reference diagram: **H** is now defined as resistance − the
  **rising support at the LEFT base** (`sup.p0`), not ceiling − lowest-low — both the
  `_filter_min_height` rule and the overlay use this.
- The overlay now draws the **measured-move target** as a dashed grey level at
  **breakout + H** (with the price on the axis), completing the anatomy: flat
  resistance, ascending support, break ↑ marker, and the projected target. Cleared
  with the rest of the overlay. Verified H on real parquet (AAPL 232.9−190.9 = 42.0);
  rendered JS passes `node --check`.

### 2026-06-17 — v3.12: Pattern Trainer — volume / time-of-day / touches rules (spec gaps)
- Four new tickable+adjustable detection rules closing the gaps vs the canonical
  ascending-triangle spec (`strategy/patterns/ascending_triangle/pattern.md`):
  - **Volume contracts into apex** (`_filter_vol_contraction`): last-third mean
    volume ≤ first-third (the spring winding up).
  - **Breakout volume** ≥ N×20-bar avg (`_filter_breakout_volume`, default 1.5):
    the expansion that separates a real break from the thin-volume fakeout; drops
    matches that never broke out.
  - **Skip open/lunch/close** (`_filter_time_of_day`, intraday): drop breakouts in
    09:30–10:00 / 12:00–13:00 / 15:45–16:00 ET.
  - **Min touches/line** ≥ N (`_filter_min_touches`, default 3, **off** by default —
    3 is demanding and zeroes most symbols on seed thresholds).
- `pattern_detect` takes `vol_contract/breakout_vol/time_filter/min_touches`;
  `_apply_rules` + shared `_breakout_idx`/`_et_minutes` helpers. Verified each filter
  discriminates on real parquet; rendered JS passes `node --check`.

### 2026-06-16 — v3.11: Pattern Trainer — uptrend = EMA stack; draw-tool robustness
- **Uptrend gate is now the bullish EMA stack**: `fast > mid > slow` (intraday
  **EMA6>18>50**, daily **EMA20>50>200**) — an ascending triangle forms obviously in
  that regime. `_filter_uptrend` rewritten + `_ema_periods` returns (fast, mid, slow);
  falls back to mid>slow when fast can't be seeded. (NVDA 3m 18→8, AAPL daily 3→2.)
- **Draw tool** renamed **"Draw ascending triangle"** (horizontal resistance +
  ascending support; Save teaches it as the pattern), and `startDraw` now **auto-loads
  the typed ticker** if no chart is loaded — the most common "can't draw" cause was an
  empty chart silently no-op'ing. Clear status hint once handles appear.

### 2026-06-16 — v3.10: Pattern Trainer — resistance sits on the top wick (never cuts a body)
- The detector's horizontal resistance is now a strict level at the window's **highest
  high**, so the line **touches the top candle wick** instead of the least-squares
  average (which floated below the wicks). Fixed in `strategy/patterns/_features.py`
  `window_lines` (resistance p0==p1==max high); the min-height rule uses that level.
- The **drawn overlay** computes its ceiling from the **displayed** candles
  (`_maxHighIn` = max high over all loaded bars in the window, incl. extended hours),
  not the RTH-only backend value — because high ≥ open/close for every candle, the line
  is guaranteed to **never cut through a candle body** even when an extended-hours bar
  in the window spikes above the RTH high. `findBreakout` uses the same ceiling.
  Support unchanged (fitted ascending line).

### 2026-06-16 — v3.09: Pattern Trainer — on-screen detection rules (tick + adjust)
- New **Rules panel** in the detector card: each detection rule has a **checkbox to
  engage/disengage** it and, where relevant, an **adjustable value** — applied on
  Find. Rules: **RTH only**, **Uptrend (EMA)**, **No support breach**, **Min height
  ≥ N ×ATR** (default 0.2, editable), **Min score ≥ N** (off by default, overrides
  the fire cutoff). The Find request passes them as query params; the backend
  `pattern_detect` accepts `rth/trend/valid/min_height_atr/score_min` and runs them
  through `_apply_rules`.
- New `_filter_min_height` rule (resistance ceiling − lowest low, over window ATR;
  ticker-relative). Note: 0.2 ×ATR filters little (real triangles run 1–3 ×ATR tall)
  — the value is adjustable precisely so you can raise it until it bites.
- Backend `_geometry` imported for ATR. Verified: detect→rules chain runs on real
  parquet; rendered JS passes `node --check`.

### 2026-06-16 — v3.08: Pattern Trainer — RTH-only detection, triangle validity, apex tip
- **Detection now runs on regular-hours bars only** (`_rth_bars` + `_is_rth`,
  zoneinfo/DST): intraday Find/scan filter out pre-market + after-hours before
  detecting. Extended hours remain purely for the vertical session-separation lines.
- **Triangle validity gate** (`_filter_valid_triangle`): a match is dropped if price
  CLOSES below the rising support line anywhere in the window (0.2% tol) — that's a
  support breach / breakdown, not a valid ascending triangle. Applied in /detect +
  /scan, after the geometry detector, before the uptrend gate. (NVDA 3m: 18 raw → 12
  valid → 7 uptrend.)
- **Overlay converges to the tip:** the ascending support now rises to meet the
  horizontal resistance at the **apex (tip)**, and the break ↑ marker is the first
  **RTH** close above resistance **near the tip** (search bounded to the apex region,
  extended-hours bars skipped). Frontend `findBreakout`/`drawAnatomy` reworked.

### 2026-06-16 — v3.07: Pattern Trainer — extended-hours vertical session lines
- Replaced the extended-hours candle dimming with **vertical session lines** drawn as
  DOM overlays (Lightweight Charts has no native vertical line): green at the 09:30 ET
  open, red at the 16:00 ET close, so pre-market sits left of green and after-hours
  right of red. Repositioned on pan/zoom/resize. This frees candle colour entirely for
  the pattern highlight (per the earlier request). Daily has no session lines.
- Extended hours are now drawn as **vertical session lines** (the user's ask),
  replacing the candle-dimming: a **green dashed line at the 09:30 ET open** and a
  **red dashed line at the 16:00 ET close** of each day, so pre-market sits left of a
  green line and after-hours right of a red one. Implemented as thin DOM overlays on
  the chart (Lightweight Charts has no native vertical line) — same technique as the
  draw handles — repositioned on pan/zoom/resize. Intraday only.
- Dropped the extended-hours candle-dimming so candle colour is reserved purely for
  the pattern highlight (as originally requested). Legend updated. Frontend-only;
  rendered JS passes `node --check`.
- Dropped the **Teach/Test toggle**. One layout: a **big chart** (600px, now 3/4 width
  on a 4-col grid) with the **Detector / Find pattern panel moved to the upper-right**;
  teaching controls (Draw triangle → Save positive/counter) live inline in the toolbar.
- **Teaching is now adjust-the-lines**: the resistance is a **strict horizontal** line
  you drag up/down to set the flat break level; the **ascending support** is two
  handles snapping to the rising lows (the tightening range). Saved geometry has
  `resistance.p0 == p1` (horizontal). The draw handles were reworked accordingly
  (`addResHandle` = vertical price drag via `coordinateToPrice`; `addSupHandle` = snap
  to bar low).
- The detection overlay (`drawAnatomy`) now redraws the same anatomy: horizontal
  resistance (break level) + ascending support + break ↑ marker, with the matched
  candles highlighted and the rest greyed. Uptrend-only EMA gate (v3.04) unchanged.
- Frontend-only; rendered JS passes `node --check`. (Needs live testing on deploy.)
- Reworked the detection overlay around the user's feedback. Selecting a match now
  **highlights the pattern's candles in full colour and greys out every other bar**
  (`renderCandles` + `hiRange`) — the clearest "which portion is the pattern" signal —
  and the chart **zooms to it**. The overlay is now a **single horizontal resistance
  line** at the break-out ceiling (start → break candle) plus the `break ↑` marker;
  the **support line was dropped** per request. Extended-hours dimming remains the
  resting-state shading (when no match is selected); when a match is selected the
  highlight takes over. Uptrend-only EMA gate (v3.04) unchanged and still applied.
- Note: true vertical session lines / TV-style ETH background bands aren't natively
  supported by Lightweight Charts, so ETH stays candle-shaded at rest — a custom
  chart primitive would be needed for literal vertical lines (flagged, not built).

### 2026-06-16 — v3.04: Pattern Trainer — Find pattern is uptrend-only (EMA gate)
- An ascending triangle is a bullish continuation, so Find pattern (and the universe
  scan) now keep only matches whose window ends in an **uptrend**, judged by the same
  EMAs drawn on the chart (`_filter_uptrend`): last close above the slow EMA, mid EMA
  above slow EMA, and the slow EMA rising (daily 50/200, intraday 18/50). Falls back
  to the mid EMA when there isn't enough history to seed the slow one. `/detect` takes
  `?trend=up|any` (default `up`); the results header shows "uptrend only (EMA)" and how
  many off-trend matches were hidden. Geometry detector stays unchanged — this is a
  context gate at the application layer.

### 2026-06-16 — v3.03: Pattern Trainer — extended hours shown on intraday charts
- The 3m/5m parquet already includes pre-market (04:00–09:30 ET) + after-hours
  (16:00–20:00 ET), but those candles were indistinguishable from the regular
  session. Now extended-hours candles are **dimmed to muted slate** (lighter=up,
  darker=down) while regular hours stay vivid green/red, with an "ext hrs" swatch
  in the toolbar legend. RTH classified per-bar by ET time via `Intl`
  (`America/New_York`, DST-correct: regular = 09:30–16:00 ET). Daily unaffected.
  Frontend-only. (Verified the split on a real day: 110 pre / 130 RTH / 80 AH.)
- EMAs now draw on **daily too** and share one colour scheme by speed —
  **fast = red, mid = green, slow = purple** — with timeframe-specific periods:
  **daily = EMA20/50/200**, **intraday (3m/5m) = EMA6/18/50**. (Recolours the
  intraday EMAs from the v3.01 blue/red/green to red/green/purple.) Toolbar legend
  shows the active set. Still client-side, SMA-seeded, recomputed per load.

### 2026-06-16 — v3.01: Pattern Trainer — EMA overlays on intraday charts
- 3-min / 5-min charts now draw **EMA6 (blue), EMA18 (red), EMA50 (green)** with a
  colour legend in the toolbar. Computed client-side from the loaded closes, seeded
  with the SMA of the first `period` bars (TradingView convention) so the early tail
  isn't skewed. Drawn only on the intraday timeframes; cleared on daily and
  recomputed on every chart load. Frontend-only.

### 2026-06-16 — v3.00: Pattern Trainer — full triangle anatomy on a match (+ breakout)
- Clicking a detection now draws the three things a trader reads: (1) the
  **resistance** (flat top, amber), (2) the **ascending support** that tightens the
  range toward the apex (cyan), and (3) a **break ↑ marker** on the first candle
  that closes above the resistance line — found by extending resistance forward over
  the loaded history and scanning the apex region only. Frontend-only (reuses the
  `lines` the detector already returns in v2.99); the breakout is a post-hoc visual
  annotation over stored bars, so the detector itself stays no-lookahead.
- Resistance recoloured amber (was cyan) so the flat top and the rising support read
  as two distinct lines. Breakout marker clears with the rest of the overlay (Find-
  again / clear / reload / leaving Test).

### 2026-06-16 — v2.99: Pattern Trainer — Find pattern draws WHERE it matched
- Fixed: `Find pattern` listed flagged windows + zoomed, but never showed *which
  portion* of the chart or *what shape* the detector saw — so a hit was an opaque
  score. Now each match carries the detector's fitted trend-line endpoints and the
  chart **draws them as cyan dashed resistance/support lines** over the matched
  window (same renderer as your drawn triangle). The strongest match draws + zooms
  automatically on Find; clicking any row redraws + zooms to it. Lines clear on
  Find-again, clear, chart reload, and leaving Test mode.
- Backend: `strategy/patterns/_features.window_lines()` returns the fitted
  resistance/support endpoint prices (first/last bar, extrapolated from the same
  least-squares fit), and `ascending_triangle/detect.py` attaches a `lines`
  ({side:{t0,p0,t1,p1}}) field to every kept match (computed post-NMS, negligible
  cost). `/detect` passes it through. Verified on real parquet (AAPL daily: flat
  resistance 224→237, rising support 191→226 — a clean ascending triangle).

### 2026-06-16 — v2.98: Pattern Trainer — rebuilt around the calibration loop
- Reorganised the whole detail page from a button-pile into the **Teach → Calibrate
  → Test → Promote** loop (the page is a calibration loop, not a form). New layout:
  a **chart workspace** (2/3) beside a **brain sidebar** (1/3).
- **One mode switch** (`Teach` ⇄ `Test`) replaces the stacked toolbar. Teach shows
  draw-triangle + save positive/counter; Test shows Find pattern. Dropped the legacy
  click-to-`Mark region` primitive — drawing is the only label (its markers code is
  retained only to redraw older non-geometry examples).
- **Readiness sidebar**: example counts (✓/✗), validation suite pass-rate + bar, and
  a single next-step hint, all gated — `Recalibrate` unlocks at ≥3 ✓ and ≥2 ✗;
  `Promote → live` unlocks only when the suite passes ≥80%; `Run across universe`
  unlocks only once promoted.
- **Correction loop**: each detector hit in Test mode carries `✓ correct` / `✗ wrong`
  — one tap saves it as a positive/counter example and bumps readiness, so misfires
  feed the next calibration (active learning made literal). No new backend — it posts
  the detected window to the existing `examples.json`.
- New routes (`patterns.py`): `POST /calibrate` (fit thresholds from examples via the
  D4 engine + run the validation suite, store pass-rate), `POST /promote` /
  `POST /reopen` (gated status flips), `GET /scan` (capped universe sweep with the
  calibrated detector — honest about the cap; full queued scan is a later build).
  `/detect` now runs with the pattern's **calibrated** thresholds once it has them.
- DB: `patterns` gains `detector_thresholds` (JSON) + `detector_version` +
  `calib_pass_rate` + `calib_at` (Alembic `c5d6e7f8a9b0`, ORM-portable, up/down
  verified base→head). Verified end-to-end via TestClient on real parquet: calibrate
  fits + scores a suite, promote is correctly blocked below 80%, scan is blocked
  until ready.

### 2026-06-16 — v2.97: Pattern Trainer — remove the teaching chat (drawing is the label)
- Deleted the **Teaching chat** entirely (user: "why is the teach chat still
  there?"). Once the drag-to-label triangle tool (v2.95) made the *drawn geometry*
  the authoritative label — the calibrator derives slope/R²/touches from the shape,
  not from prose — the free-text chat was redundant and confusing. Removed: the
  `#chatpanel` section + chat JS from `pattern_detail.html`, the unused
  marked/DOMPurify CDN scripts + markdown CSS, the `/patterns/{id}/chat` and
  `/chat.json` routes + `_do_chat`/`_marked_context` helpers, and the
  `pattern_llm`/`PatternLesson`/`lessons`/`chat_ready` wiring in `patterns.py`.
- `patterns.html` intro + the "chat not configured" banner rewritten to describe the
  draw-to-label + **Find pattern** flow. (DB table `pattern_lessons` is left in
  place — harmless, no migration needed; can be dropped later if desired.)
- Verified: both templates parse, route file compiles, app imports v2.97, chat
  routes gone, `/detect` still present.

### 2026-06-16 — v2.96: Pattern Trainer — "Find pattern" detector overlay (D5)
- The Trainer now **runs the real geometric detector against the chart and draws
  what it found** — closing the loop from "teach" to "test". New **Find pattern**
  button calls `GET /patterns/{id}/detect?symbol&timeframe`, which loads the
  parquet window and runs the implemented `strategy/patterns/<slug>/detect.py`
  (D1–D4 engine: swings → line-fit → soft-scored geometric mean → NMS). Each
  match comes back with a **score + explainable `notes`** (slopes, R², touches,
  apex, contraction) and Lightweight-Charts times (epoch for intraday, ISO date
  for daily).
- A **results panel** under the chart lists every flagged window (score + window
  span); clicking a row **zooms the chart to that match's range**
  (`timeScale().setVisibleRange`). This is the visual-evaluation surface from
  `DETECTOR_DESIGN.md` — you eyeball whether the detector's geometry agrees with
  your own labels before trusting it, and mis-fires become new negative examples
  for the D4 calibration set.
- Backend detector resolution is **slug-driven** (`_detector_for(slug)` →
  `strategy.patterns.<slug>.detect` via `import_module`, falling back to
  `ascending_triangle`). Import uses `importlib.import_module` deliberately: the
  pattern package re-exports `detect()`, which shadows the submodule attribute,
  so a plain `import …detect as x` would bind the function — `import_module`
  returns the true module with `.detect`/`.__version__`.
- Verified end-to-end against parquet: NVDA 3min → 29 flags, AAPL daily → 3
  flags, each with valid scores + LWC times; route compiles, template parses.

### 2026-06-16 — v2.95: Pattern Trainer — drag-to-label triangle tool (zero text)
- The canonical labelling UX is now **direct manipulation, never typing** (user:
  "I need to drag from the chart… inputting text is confusing"). **Draw triangle**
  puts two trendlines on the chart — **resistance** (red) and **support** (green)
  — each with **draggable handles that snap to a candle's high/low**. The shape you
  draw IS the label; the calibrator derives slope/R²/touches FROM the geometry —
  you never type a threshold. **Save positive** (it's the pattern) / **Reject
  (negative)** (a near-miss) — both polarities feed calibration.
- Saved examples now carry **`kind`** (positive/negative, shown as a green/rose
  dot) + the drawn **`geometry`**; clicking one reloads the ticker and **redraws
  its trendlines**. (Migration `b4c5d6e7f8a9` adds `kind` + `geometry` JSON to
  `pattern_examples`; up/down verified, ORM round-trip verified.)
- Drag layer is custom (lightweight-charts has no native draggable lines): HTML
  handles positioned via `timeToCoordinate`/`priceToCoordinate`, pointer-drag →
  `nearestBarByX` snap → live `setData` redraw, repositioned on zoom/pan. The old
  2-click "Mark region" is hidden (kept for the chat path); "Save example" is
  replaced by the draw flow. Files: `models.py`, migration, `routes/patterns.py`
  (`save_example` takes `kind`+`geometry`, `_parse_geometry` validates), and
  `templates/pattern_detail.html`. Backs `strategy/patterns/DETECTOR_DESIGN.md`'s
  drag-to-label model. (NOTE: real mouse-drag feel needs a human eye — headless
  preview can't perform true drag gestures.)

### 2026-06-16 — v2.94: Pattern Trainer — saved-examples gallery + ROOT-CAUSE fix for the empty-`p` bug
- **New: saved-examples gallery** (user request — "save every example; when I load
  it again it shows up"). Mark a ticker+region, hit **★ Save example**, and it's
  stored as a reloadable artifact under the pattern. The page lists examples in a
  gallery; **clicking one reloads that ticker+timeframe and redraws the marked
  box** (A/B markers restored, ready to teach again). Delete removes it. Builds a
  per-pattern training set the Phase-2 detector generator will cite.
  - `models.py` `PatternExample` (pattern_id, symbol, timeframe, start_t, end_t,
    n_bars, label, note) + cascade off `Pattern.examples`; migration
    `a3b4c5d6e7f8_pattern_examples` (off head `f2a3b4c5d6e7`; up/down round-trip
    verified). `routes/patterns.py`: `POST /{id}/examples.json` (validates the
    region resolves to ≥1 parquet bar before saving), `POST /{id}/examples/{ex}/delete`,
    and `examples` passed to the detail page. `pattern_detail.html`: gallery panel +
    Save button (enabled only when a region is marked) + JS `applyMarkedRegion`
    (re-applies an example's ISO bounds onto the loaded bars).
- **ROOT-CAUSE fix for the Pattern-detail "empty fields" bug** (the real cause the
  v2.93 JS band-aid only worked around): `base.html` did `{% set p = request.url.path %}`
  as a nav-highlight helper. `pattern_detail.html` passes a **Pattern object as `p`** —
  so inside `{% block content %}`, base's `p` (the URL string) **shadowed** it, and
  every `{{ p.name }}` / `{{ p.chart_symbol }}` / `{{ p.id }}` / `{{ p.status }}`
  silently resolved against a string → **blank**. That's why the title, the chart
  ticker (so the chart never auto-reopened), the status badge, AND `data-pattern`
  (the v2.93 "empty pattern-id → /patterns//bars 404 → no bars" symptom) were all
  empty. The list page escaped it only because it uses a loop-scoped `{% for p in
  patterns %}`. Fix: rename base.html's helper `p` → `nav_path` (it's used only
  inside base.html's nav). Verified: detail page now renders name/ticker/status,
  the chart **auto-reopens on the saved ticker**, and nav highlighting still works.
  This makes the chart half of "load it again and it shows up" work too.

### 2026-06-15 — v2.93: Pattern Trainer — fix empty pattern-id in chart fetch (the real "no bars" cause)
- **THE root cause of every "no bars" on the chart:** the chart JS read the
  pattern id from the `data-pattern` attribute, which resolved **empty** at
  runtime, so every request went to `/patterns//bars` (double slash) → **404** →
  the frontend rendered that as "no bars" for *every* symbol/timeframe. The
  backend was always returning data; the request never reached it. Fix: derive
  the id from the page URL (`/patterns/<id>`) with the attribute as fallback
  (`pattern_detail.html`).
- Also hardened caching (found while diagnosing): the chart `fetch()` uses
  `cache:'no-store'` + a `_=<ts>` buster, and `/bars` sends `Cache-Control:
  no-store` (`routes/patterns.py`) so a stale empty response can't stick.
- Removed the temporary v2.92 `/bars` debug block.

### 2026-06-15 — v2.92: Pattern Trainer — daily back in dropdown + /bars diagnostic
- Re-added **Daily** to the timeframe dropdown → now **Daily / 3-min / 5-min**
  (`_TIMEFRAMES`, default chart timeframe back to daily).
- When `/patterns/{id}/bars` returns no bars, the JSON now includes a `debug`
  block (`root`, `path`, `path_exists`, `n_symbols_tf`) so a data-root / path
  mismatch can be diagnosed from the response itself. (Temporary aid while
  tracking down intraday "no bars" on Hermes.)

### 2026-06-15 — v2.91: Pattern Trainer timeframes → 3-min / 5-min
- Switched the Pattern Trainer chart timeframes to **3-min and 5-min** (both fully
  seeded at ~1,509 symbols), dropping daily and the mostly-empty 1-min (only ~58
  symbols seeded). `_TIMEFRAMES`, window/cap maps, the no-match fallback, and the
  dropdown labels updated. daily/1min defaults remain in the maps so either can be
  re-added by listing it in `_TIMEFRAMES`.

### 2026-06-15 — v2.90: Pattern Trainer intraday bars fix (no-stats parquet)
- `/patterns` chart returned "no bars" for **3min/1min** even though the files
  exist (daily worked). Cause: `_load_window` used `bars_store.available_range_fast`
  to find the default window, but that returns `None` for parquet written without
  `t` column statistics (the intraday seeds), so the route bailed. Now it reads
  the file and slices from the actual last bar (windowed by `_WINDOW_DAYS` + capped
  by `_MAX_BARS`), independent of column stats. Marked-region loads (explicit
  start+end) are unchanged.

### 2026-06-15 — v2.89: Pattern Trainer chart fix (explicit sizing)
- The Lightweight Charts candles weren't visible on `/patterns` even though the
  `/bars` endpoint returned valid data: `autoSize: true` was resolving the canvas
  to **0 height** in this layout, so the chart painted into nothing. Switched to
  **explicit `width`/`height`** at `createChart` + a `ResizeObserver`/`resize`
  width-sync (`pattern_detail.html`). No backend change.

### 2026-06-15 — v2.88: Pattern Trainer (Phase 1 — teach a pattern on a parquet chart)
- New members page **/patterns** (`routes/patterns.py`, `patterns.html`,
  `pattern_detail.html`, nav item, `Pattern`/`PatternLesson` models + Alembic
  migration `f2a3b4c5d6e7`): create a pattern, load a real chart, mark the region
  that shows it, and teach the assistant in chat.
- **Chart loads FROM PARQUET** (daily/3min/1min) via `resources.bars_store` —
  the first UI to do so on purpose. This is an OFFLINE training tool, so parquet
  is the right source; recorded as a **CARVE-OUT** in CLAUDE.md's "parquet =
  backtesting only" rule (live views still fetch live). Uses TradingView
  Lightweight Charts 4.2.0 (same lib as the MATP chart). New `GET
  /patterns/{id}/bars`.
- **Region marking:** click "Mark region" then two points on the chart (start/end);
  those bars are re-loaded from parquet and **injected into the teaching prompt**
  (`services/pattern_llm.py`, DeepSeek-direct, ticker-relative-threshold persona).
- **Same chatbot UX as Research** (async, markdown, thinking timer) pointed at the
  pattern endpoint, with a per-message "⌖ SYM · tf · N bars" badge when a region
  is attached. No-JS form fallback kept.
- Phase 2 (generate `pattern.md` + `detect.py`, committed to
  `strategy/patterns/<slug>/`) and Phase 3 (the "Find pattern" universe scan) are
  designed in `PATTERN_TRAINER_DESIGN.md`, not yet built.

### 2026-06-15 — v2.87: Research chat — real chatbot UX (async, markdown, thinking)
- Replaced the form-reload planning chat with a proper **async chatbot**
  (`research_detail.html` + new `POST /research/{id}/chat.json`): sending a message
  no longer reloads the page — the user bubble appears instantly, an animated
  **"Nous Hermes is thinking… Ns"** indicator runs while the agent works (with a
  *"reading the filings — up to a minute"* note in agent mode), and the reply is
  appended in place. Essential now that agent-grounded replies take 15–60s.
- **Markdown rendering** of assistant replies (marked + DOMPurify via CDN, same
  pattern as base.html's Tailwind/HTMX) — headings, lists, tables, code, bold now
  render instead of showing raw `**asterisks**`. Scoped `.md-body` styles match the
  console theme; inherits the global invisible-until-hover scrollbar rule.
- **Graceful degradation:** the form keeps `action=/research/{id}/chat` (the
  original redirect route), so with JS off it still works via full-page POST.
- Enter sends / Shift+Enter newline; textarea auto-grows; "Draft from chat"
  enables after the first message without a reload.

### 2026-06-15 — v2.86: Research chat — agent-grounded mode (reads the 10-Q corpus)
- The planning chat can now be **relayed to the Nous agent** instead of calling
  DeepSeek blind. When `TST_RESEARCH_RUNNER_URL` (+ `TST_RESEARCH_TOKEN`) are set,
  `services/research_llm.chat()` POSTs the conversation to the LAN-only
  `research-runner` shim on the Linux box, which runs the real Hermes agent
  (`hermes chat -q … -s research-planning`). That agent reads the EDGAR 10-Q
  corpus at `/mnt/hermes_sync/QuarterlyReport/<TICKER>/…` **on demand**, so the
  chat is grounded in the actual filings. (Agent-side pieces live in
  `nous_hermes/research_runner/` + the `markets/research-planning` skill.)
- **DeepSeek-direct is now the fallback**, not the only path: used when no runner
  is configured OR when the runner is unreachable/errors — so the page never
  breaks. `research_llm` refactored into `_chat_runner()` + `_chat_deepseek()`,
  with `runner_enabled()` / `chat_mode()` helpers.
- **Dashboard-visibility:** the planning-chat header shows a mode pill —
  *agent-grounded* (emerald) vs *DeepSeek (direct)* (slate) — so the user can see
  which brain is answering (`research_detail.html`, driven by `chat_mode`).
- DeepSeek-direct error messages now surface the API's real reason (e.g.
  *HTTP 401: Authentication Fails* / *402: Insufficient Balance*) instead of a
  bare code, and the key is `.strip()`-ed before use (a trailing space in `.env`
  had masqueraded as a bad key).
- New config (`config.py`): `TST_RESEARCH_RUNNER_URL`, `TST_RESEARCH_TOKEN`,
  `TST_RESEARCH_RUNNER_TIMEOUT` (default 150s). All optional — unset = prior
  DeepSeek-direct behaviour. Note: agent-grounded replies take **15–60s** (the
  agent runs a tool-calling loop); async UX is a deferred follow-up.

### 2026-06-13 — v2.85: Research page (Phase 1 — chat → plan → queue)
- New members-facing **/research** page (`routes/research.py`, `research.html`,
  `research_detail.html`, nav item): create a macro/company research topic, chat
  with the assistant to shape it, save the agreed **plan** (Markdown), and queue a
  run / set a per-topic cron. Owner-scoped (mods/admin see all).
- **Planning chat calls DeepSeek DIRECTLY** from the dashboard
  (`services/research_llm.py`, OpenAI-compatible) — because the Nous agent is
  outbound-only and can't serve a real-time chat. New config:
  `TST_DEEPSEEK_API_KEY` / `TST_DEEPSEEK_BASE_URL` (default `https://api.deepseek.com`)
  / `TST_DEEPSEEK_MODEL` (default `deepseek-chat`). Soft-fails with a clear notice
  if the key is unset. See `RESEARCH_DESIGN.md` (architecture correction).
- Models `ResearchTopic` / `ResearchMessage` / `ResearchRun` + Alembic migration
  `e1f2a3b4c5d6` (portable types, Postgres-ready). Migration auto-runs on startup.
- **Phase 2 (next):** the agent side — poll `/api/research/due`, execute against the
  corpus, write output md to AI-Hermes, POST results back; register the per-topic
  `hermes cron`. "Run now" currently queues a run for that agent loop.

### 2026-06-11 — v2.84: sticky header for the option strike analyser
- `_bs_calc.html`: the **Option strike analyser** heading + Call/Put toggle +
  parameter inputs (Spot/Target/Days/IV/Rate/Div) are now a **sticky header**
  (`lg:sticky lg:top-0`) pinned to the top of `#scrollZone` while the strike
  ladder scrolls underneath — so the inputs stay visible and editable as you read
  the table (user request). Negative margins span the card's `p-3` so the opaque
  band sits flush to the card edges + a bottom divider; lg-only because
  `#scrollZone` is only an overflow container on lg (mobile page-scrolls).

### 2026-06-11 — v2.83: status docks into the chart header + proportional ¼ compact
- User feedback on v2.82, same day. (1) The **status strip** (badge + status
  controls) is no longer a separate panel — on lg it **docks into the chart's
  top header next to the TradingView ticker quote** (`#chartStatusSlot` in
  `_price_chart.html`, opt-in via `chart_status_slot`; JS moves `#statusPanel`
  in). Mobile / no-chart keeps the card-in-flow style. (2) Compact mode now
  shrinks the chart **proportionally — half width × half height = ¼ area,
  keeping its shape** — instead of squashing it into a full-width 23vh ribbon
  (56vh full → 32vh half-width compact). The trade-levels panel docks into the
  freed width beside it; the TV quote header is no longer cropped (it carries
  the status now), the EMA legend row + status title/signal hide in compact so
  the half-width header fits without cropping. **Chart floor (user): never
  smaller than 12cm × 8cm** (`min-width: 12cm` on the compact chart,
  `min-height: 8cm` on the chart zone) — the 50%/32vh proportions apply only
  where they stay above the floor, so small laptop screens get 12×8cm and
  large monitors get the proportional ¼.
- `_bs_calc.html` footnote now states the **data sources** explicitly (user
  asked where the analyser's data comes from): spot + IV default from the live
  Yahoo daily feed (last close / 30-day realized vol), target from the trade
  plan, premiums/probabilities computed by Black-Scholes from the inputs — no
  live option-chain quotes; the strike list is a model ladder.

### 2026-06-11 — v2.82: Studies scroll-compact chart + Black-Scholes strike analyser
- **Studies middle column is now two zones**: the chart on top, a scrollable
  zone below (status panel, trade levels, and the new strike analyser).
  Scrolling the lower zone past ~48px animates the chart down to **~¼ height**
  (56vh → 23vh, with the TradingView quote header cropped away so the plot
  keeps its room) and **docks the status + trade-levels panels into a side
  column beside the chart** (JS reparents them; slide-in animation), freeing
  the column for analysis work. Scrolling back to the top restores the full
  chart. Hysteresis (enter 48px / exit 8px) + a compact-only spacer keep the
  toggle from oscillating; lg-only — mobile stacks and page-scrolls as before.
- **New: Black-Scholes option strike analyser** (`_bs_calc.html`) below the
  levels panel — finally wires the until-now-unused `services/black_scholes.py`
  (DESIGN.md phase 4) to a UI. Inputs: Call/Put, spot, target, DTE, IV, rate,
  dividend yield. Spot prefills from the chart's live price feed and **IV
  defaults to the ticker's 30-day realized volatility** (computed client-side
  from the same bars); Target seeds from the study's profit target. Renders a
  ±27.5% strike ladder (premium, delta, breakeven, risk-neutral P(ITM),
  P(profit beyond breakeven), P/L + ROI if the target is hit at expiry) with
  the ATM strike flagged and a **"best strike"** highlight ranked by
  ROI × P(profit) — so a lottery-ticket far-OTM strike can't win on ROI alone.
  The risk-neutral-vs-real-world caveat from the service docstring is surfaced
  in the UI as required.
- Files: `app/routes/studies.py` (`GET /studies/api/black-scholes` strike-grid
  endpoint + `_strike_step` spacing heuristic), `app/templates/studies.html`
  (zones + compact CSS/JS), `app/templates/_bs_calc.html` (new),
  `app/templates/_price_chart.html` (`tvq-header` class hook only — shared
  with MATP pages, no behaviour change there), `app/__init__.py` (v2.82).

### 2026-06-09 — Data Ingest §3: EDGAR filing-corpus completeness (folder-derived)
- New **§3 "EDGAR Earnings Filings"** card on the Data Ingest page (`/finviz`)
  showing whether each ticker's SEC 10-Q/10-K history is complete. The corpus is
  fetched by the Nous agent and stored on **AI-Hermes** (the Windows file server,
  192.168.1.162, `C:\HermesSync\MarketResearch\QuarterlyReport`). The web app
  can't read that box, so — like the parquet `IngestHealth` pattern — AI-Hermes
  **pushes** a per-ticker report.
- **Folder-derived, no DB of "what should exist"** (user, 2026-06-09: "we do not
  need a db to keep track what is not there… run the folder, you'll see which
  quarter is missing"). Each fiscal year has 3 ten-Q quarters + a ten-K, so the
  reporter reads the present quarters from the filenames and lists the **missing
  quarters** directly (handles non-calendar filers via each ticker's regular
  filing slots). Statuses: **COMPLETE / GAPS** (holes in the cadence — the
  missing `YYYY-Qn` are listed) **/ STUB** (filings present but no usable
  Markdown body — `.md` absent or an empty stub). Aggregate also surfaces "no
  10-K seeded".
- Files: `app/models.py` `EdgarIngestHealth` (+ migration
  `alembic/versions/d0e1f2a3b4c5_edgar_ingest_health.py`, off head `c9d0e1f2a3b4`),
  `app/routes/api.py` `POST /api/ingest/edgar` (API-key gated, upsert per host),
  `app/services/edgar_health.py` (COMPLETE/GAPS/STUB + aggregate; renders only
  the actionable rows so 700+ tickers stay usable), `app/routes/finviz.py`
  (fetch latest row → display), `app/templates/finviz.html` (the card; the old
  §3 Ticker Profile renumbered §4), and the AI-Hermes reporter
  `deploy/report_edgar_health.py` (stdlib-only folder scan — no network, no DB).
- Verified on the real corpus (735 tickers): **4 with genuine quarter gaps**
  (e.g. AMD missing 2017-Q1 & 2023-Q1 — confirmed absent on disk), **731 stub-MD**
  (the prototype's empty-`.md` bug), **735 with no 10-K** (the prototype fetched
  only 10-Qs). Classifier across all statuses; template renders (populated +
  empty); migration up/down/up round-trip; endpoint upsert + display integration.

### 2026-06-07 — Data Ingest §3 renamed "Nightly pipeline" → "Ticker Profile"
- The §3 section is now titled **Ticker Profile** (it builds the per-ticker
  swing/trend & intraday profiles), with a clearer subtitle and the action button
  relabelled **Run regen → Run update**. Empty-state + "started" banner reworded
  to "profile update". Pure copy/label change — the `/pipeline/regen` endpoint,
  manifests, and kinds (swing-first) are unchanged.

### 2026-06-07 — Price Data History: show the newest-bar DATE (not just "N ago")
- §2 "Last write" column → **"Last bar (date)"**, showing the actual date of the
  newest bar per timeframe (daily → `2026-06-05`; intraday → `2026-06-05 19:57
  ET`), with the relative age kept as a small secondary. Header relabelled
  "Last ingest write" → "Newest data". So freshness is read as a date, not a
  relative age the user has to translate.
- The date comes from the reporter's new per-timeframe `newest_bar` field
  (`report_ingest_health._newest_label`: daily uses the stored UTC date so a
  UTC-midnight daily stamp shows the right session day; intraday converts to ET).
  `report_to_display` passes it through; the file-mtime local read sends `None`
  (it can't know the bar date) and the column falls back to the age.

### 2026-06-06 — v2.81: Data Ingest freshness + universe health + swing-first pipeline
Release marker for today's Data Ingest batch (all detailed below): per-timeframe
DATA freshness via the Hermes reporter, the per-category Universe-health table,
correct 3min/5min/daily timeframes, and the swing-first nightly pipeline. Bumped
`app/__init__.py` 2.80 → 2.81 so `/status` confirms the deploy.

### 2026-06-06 — Price Data History: correct timeframes + true data freshness
- `services/ingest_health.py`: `_TIMEFRAMES` was `1min/5min/15min/daily` but the
  seed + supervisor only pull **3min/5min/daily**. So §2 showed alarming
  "1min never / 15min never" rows and hid the real 3min row. Fixed to
  `(3min, 5min, daily)`.
- The local read still only knows the **file write time** ("just now"), not how
  fresh the *data* is. The fix for that lives on the ingest side:
  `scripts/report_ingest_health.py` (new) reads the newest-bar epoch per
  timeframe on Hermes and POSTs it here; `report_to_display()` (already present)
  renders "newest <age> ago" per timeframe, and the Data Ingest route prefers
  that pushed row over the file-mtime read. No dashboard code change was needed
  for the freshness — only the reporter that feeds the existing pushed-report
  path. (Scope rule preserved: the dashboard never opens a parquet.)
- §2 now also renders a **Universe health by category** table — per index
  (S&P 500 / 400 / 600 / NASDAQ-100 / Other / All seeded): members, seeded,
  missing (completeness), and a per-timeframe fresh/stale cell (✓ or "N stale",
  tier-coloured, with worst-lag in the tooltip). Carried in the pushed report's
  new `universe_health` field (`report_to_display` passes it through; the local
  read sends `[]`). "Stale" is cohort-relative (lagging the freshest peer / no
  file) so a closed-market weekend flags nobody. Memberships overlap
  (NASDAQ-100 ⊂ S&P 500) — noted in the UI.
- §3 regen form now defaults to **swing** (this is the trend & swing site), and
  the supervisor's nightly regen runs `both` so manifests carry
  `profiles_swing` (not just `profiles_intraday`). `pipeline_kinds` reordered
  swing-first; `POST /pipeline/regen` default kind = swing.

### 2026-06-06 — pipeline report folded into the Data Ingest page

The standalone `/pipeline` page was removed; its report + regen triggers now live
as **§3 "Nightly pipeline"** on the **Data Ingest** (`/finviz`) page (the natural
home alongside the parquet-health §2). The `/finviz` route adds `pipeline_runs.
list_runs()` to its context; `POST /pipeline/regen` now redirects to `/finviz`;
`/api/pipeline-runs` + the `/profile` page/API are unchanged. `pipeline.html`
deleted, 'Pipeline' nav item removed.

### 2026-06-06 — `/profile` page: per-ticker Swing/Trend profile viewer

New **Profile** nav page — type a ticker, see its **swing/trend** profile (the
intraday one stays in `dashboard_intraday`). `services/profiles.py` reads
`<data_root>/swing_profile/<T>.json` (file-read, no resources import) and
`display_rows()` flattens it into cells so the template is a simple loop.
`routes/pipeline.py`: `GET /profile?ticker=` (page) + `GET /api/profile/{ticker}`
(JSON for the Nous agent). Shows daily+weekly trend badges, EMA structure, 52w
position, ATR, base/accum, pullback, momentum, RS percentile, + analyst/earnings
slots (from MATP later). NOTE: context var is `prof` not `p` — `base.html`
shadows `p`, which silently blanked every `p.*` access.

### 2026-06-06 — `/pipeline` page: nightly ingest→deep-check→profiles report + regen triggers

New **Pipeline** nav page surfacing the overnight work on Hermes so freshness is
checkable from the web (no Hermes login):
- `services/pipeline_runs.py` — reads the per-run manifests the ingest supervisor
  + regen runner write to `<data_root>/pipeline_runs/run_*.json` (file-read only,
  like `ingest_health`; data_root derived from `TST_PRICE_HISTORY_DIR`'s parent).
- `routes/pipeline.py` — `GET /pipeline` (page), `GET /api/pipeline-runs` (JSON for
  the Nous agent), `POST /pipeline/regen` (moderator). Each run renders as a card
  with per-phase badges (ingest bars/pairs, deep-check corrupt/flagged/stale,
  profiles +written/-skipped) coloured by status + freshness tier.
- **Regen triggers** (moderator-only panel): pick `intraday|swing|both`, blank
  tickers = full universe (~7 min / ~1 min) or list tickers for an **ad-hoc
  per-ticker** run. Spawns `scripts/regen_profiles.py … --manifest` DETACHED with
  the data-science `py -3.12` (not the uvicorn venv), so it never ties up the web
  worker; the run drops a manifest that appears on the same page.
- Wired in `main.py` (router + version global) + nav link in `base.html`.

### 2026-06-01 — v2.80: rename Data Ingest §2 → "Price Data History"

- Renamed the Data Ingest page's section 2 from "Parquet Ingest" to **"Price Data
  History"** (heading + subtitle); behaviour unchanged.

### 2026-06-01 — v2.79: delete is admin-only + study numbering surfaced

- **Delete study is now admin-only** (`require_admin`; moderators can't, button
  hidden for them) — confirm spells out it keeps the Discord thread.
- **Study number surfaced consistently**: the middle status panel leads with
  `SYMBOL #id` (e.g. `AMZN #5`); left cards already show `#id`; the Discord thread
  is `SYMBOL — study #id` — same number identifies a study everywhere.

### 2026-06-01 — v2.78: wider chatroom + smaller chat font

- Study chatroom (right panel) widened to **1/4 of the screen** (`lg:w-80` →
  `lg:w-1/4`); chat bubbles + composer dropped to **text-xs** for density.

### 2026-06-01 — v2.77: ingest health via a pushed report (reporter cron)

- The parquet-ingest health is now **pushed** by a Hermes-side reporter, not read
  over the network. New `deploy/report_ingest_health.py` (stdlib-only) stats the
  bars store + tails `ingest_log.jsonl` and POSTs a report to **`POST
  /api/ingest/health`** (X-API-Key); run it from a Windows scheduled task (the
  "cron"). New `IngestHealth` model + migration `c9d0e1f2a3b4`; the Data Ingest
  page shows the latest report (per-timeframe freshness + **"reported X ago"** so
  a dead reporter is obvious + a recent ingest-log tail). Falls back to the local
  filesystem read (v2.76) when no report has been received yet.

### 2026-06-01 — v2.76: "Finviz" → "Data Ingest" (filters + parquet health)

- Renamed the **Finviz** nav/page to **Data Ingest**, now two sections:
  **1 · Finviz Filters** (the existing saved-filter manager) and **2 · Parquet
  Ingest** — a read-only **health/freshness** view of the bars store (per
  timeframe: # symbols, last-write "X ago" with green/amber/red tiers, size; an
  overall freshness pill). The ingest itself still runs on Hermes (unchanged);
  this is just the daily eyeball. New `services/ingest_health.py` (stats **file
  metadata only** — no parquet content reads, per the backtest-only scope rule)
  + `TST_PRICE_HISTORY_DIR` config. (Route prefix stays `/finviz`.)

### 2026-06-01 — v2.75: members always see (read-only) trade levels

- The study trade-levels panel now **always renders for members** (was only shown
  when a level was set), as a read-only row (Support/Resist/Entry/Stop/Target/R:R,
  "—" for unset) with **no inputs** — members view the curator's plan but can't
  edit it. The editable form stays moderator-only.

### 2026-06-01 — v2.74: web → Discord (two-way chat bridge)

- Sending from the web chatroom now **posts into the study's Discord thread** via
  the bot (`Name: message`), so it shows in Discord / the phone app, and reads
  back into the web chat (no platform Comment stored → no duplicate). Falls back
  to a plain on-platform comment when there's no thread or the bot post fails, so
  nothing is lost. New `discord.post_thread_message()`. Requires the bot
  configured + a thread on the study + Send Messages in Threads.

### 2026-06-01 — v2.73: chat timestamps in the viewer's local time

- Chat times were shown in UTC (Discord + stored comments are UTC), so they read
  8h off in MYT. Each message now carries a UTC-marked ISO string and the browser
  renders it in the viewer's local time via `toLocaleTimeString` (falls back to
  the server UTC HH:MM with no JS).

### 2026-06-01 — v2.72: chatroom comment posts in-place (HTMX)

- A member's comment now appears in the chatroom **instantly**: the composer
  `hx-post`s and swaps the refreshed merged-chat fragment into `#chatbox`
  (input resets, auto-scrolls). Previously it did a full-page reload whose chat
  fragment could serve from browser cache, so the new comment didn't show.
  `add_comment` returns the chat fragment for HX requests (full-page redirect as
  the no-JS fallback); chat render refactored into `_render_chat`.

### 2026-06-01 — v2.71: Studies = 3-panel app (cards · chart+levels · chatroom)

- Redesigned Studies into a single-screen **3-panel** layout, replacing the
  separate list + detail pages: **left** = curated-ticker cards (symbol, #id,
  status dot, R:R, 💬 count; current highlighted; "+ Curate" inline), **middle**
  = chart (fills) + status controls + trade levels, **right** = a **chatroom**
  merging the study's **Discord thread + on-platform comments** (time-sorted
  bubbles, source-tagged, self-polling, auto-scroll, composer posts a web comment,
  "Reply in Discord ↗").
- **`/studies` now lands straight on a study's chart** (newest open one) — no
  list page. `/studies/{id}` selects a study; clicking a left card is a full page
  load (the chart re-inits cleanly). New `_page_ctx` helper + `GET
  /studies/{id}/chat` (merged feed). `study_detail.html` removed (its content
  folded into the 3-panel `studies.html`).

### 2026-06-01 — v2.70: crop the chart header gap (single-quote widget)

- The TradingView single-quote header rendered tall with empty space below the
  quote, leaving a big gap before the chart. Height-capped the header to ~5.5rem
  + overflow-hidden so the blank space is cropped, and trimmed the chart panel's
  top padding. Shared `_price_chart.html`, so it fixes the gap on **both** the
  MATP board chart and the Studies chart. (Height tunable if the price clips.)

### 2026-06-01 — v2.69: basket mini-card strip expands on hover

- The study page's curation-basket strip stays one compact row (extra cards
  clipped); **hovering expands the full list** as a wrapped floating overlay
  (absolute-positioned, so the chart below never shifts). Pure CSS (`group` +
  `group-hover`).

### 2026-06-01 — v2.68: study page — basket mini-cards, no title, half-screen split

- Added a **curation-basket mini-card strip** on top of the study page: small
  clickable cards of the other OPEN studies (symbol + Rn:R, current highlighted)
  for quick switching; route now passes a lightweight `basket`.
- **Removed the symbol/title header** (the chart's TradingView header already
  shows it); the study's descriptive title now sits small in the status panel.
- **Half-screen split:** chart (now ~26vh) → status → trade levels are the fixed
  top; the **Discord + platform discussion scroll in the bottom half**.

### 2026-06-01 — v2.67: Studies list = single-screen

- The Studies list page is now single-screen (desktop): header + the "Curate a
  ticker" form are a **fixed top**, and the **Curation basket + discussion cards
  scroll within one screen** (`main_class` override + `lg:overflow-hidden` outer
  / `lg:overflow-y-auto` inner). Mobile falls back to normal page scroll.

### 2026-06-01 — v2.66: study page = fixed chart/status/levels, scrolling messages

- Restructured the study detail page into a **single-screen layout** (desktop):
  a **fixed top zone** — slim header → **chart** → **status panel** (data summary
  + moderator status controls, merged) → **trade levels** — that does **not
  scroll**, with the **messages** (rationale + Discord discussion + on-platform
  discussion) in a **scrolling region** below. The chart is shortened
  (`lg:h-[32vh]`) so the fixed zone fits; mobile falls back to normal page scroll
  (`main_class` override + `lg:overflow-hidden` / inner `lg:overflow-y-auto`).

### 2026-06-01 — v2.65: Curation basket (watchlist) on the Studies page

- Added a **"Curation basket"** at the top of `/studies`: every OPEN (non-closed)
  study as a compact, scannable row — live **Price** (red if above MBP) + **Signal**,
  **MBP**, the trade plan (**Entry/Stop/Target**) and **R:R** (colour-coded), each
  row clicking through to the study. New `GET /studies/basket` HTMX fragment
  (`_studies_basket.html`), lazy-loaded so the live price fetch (reuses MATP's
  cached `_watchlist_signals`) never blocks the page. Declared before `/{sid}`
  so the literal route wins. The existing discussion cards remain below.

### 2026-06-01 — v2.64: render Discord embeds in the discussion panel

- The discussion panel showed "(embed / attachment)" for any message without
  plain-text content — including the bot's own opening study **embed**.
  `fetch_thread_messages` now flattens each message's embeds (title +
  description + fields) to text, and the panel renders that; genuine attachments
  show "(attachment)", and a truly-empty message hints to enable the Message
  Content intent (human text comes back blank without it).

### 2026-06-01 — v2.63: per-study Discord discussion shown on the study page

- **Discord discussion now appears on the study page.** Webhooks are write-only,
  so this adds a **bot** read path: on curate, a Discord **thread** is created per
  study (id stored on `Setup.discord_thread_id`, migration `b8c9d0e1f2a3`), and
  the study page reads that thread's messages via the bot API and renders them in
  a "Discord discussion" panel that self-polls (15s) so new replies appear. A
  "Reply in Discord ↗" deep-link shows when a guild id is set; moderators get a
  "Start Discord thread" button for studies curated before the bot existed.
- New `discord.bot_configured()` / `create_study_thread()` / `fetch_thread_messages()`
  / `thread_link()`; `GET /studies/{id}/discord` (fragment) + `POST
  /studies/{id}/discord-thread`. Config: `TST_DISCORD_BOT_TOKEN`,
  `TST_DISCORD_CHANNEL_ID`, optional `TST_DISCORD_GUILD_ID`. All soft-fail — with
  no bot set, the panel shows "not configured" and the webhook doorbell is
  unaffected.

### 2026-06-01 — v2.62: Curate from MATP + study trade levels (S/R, entry, stop, R:R)

- **"Curate" button on the MATP chart** (board + detail, moderators): one click
  on a tradable ticker creates (or reopens) a study and jumps to it. New
  `POST /studies/curate` (reuses any non-closed study for the symbol instead of
  duplicating). Gated by a `chart_curatable` flag so it shows on MATP but not on
  the study page itself.
- **Study = where the curator determines the trade.** Study detail now has an
  editable **Trade levels** form (moderators): **Support, Resistance, Entry,
  Stop, Target**, with **Risk:Reward** derived live = (target−entry)/(entry−stop),
  colour-coded (≥2 green / ≥1 amber / <1 red). Members see it read-only. New
  `support`/`resistance` columns on `Setup` (Alembic migration
  `a7b8c9d0e1f2`, auto-applied on startup) + `POST /studies/{id}/levels`.
- **Support/Resistance drawn on the study chart** as solid horizontal lines
  (S = sky, R = fuchsia), alongside the dashed MATP/MBP lines, and kept inside
  the autoscaled price range.

- The **/studies** page is now the **curate → discuss** surface. A moderator
  curates a ticker (symbol + title + rationale + optional entry/stop/target);
  it opens in **discussing** and members discuss via comments; status moves
  `draft → discussing → agreed → closed`. Reuses the existing `Setup`+`Comment`
  models — **no migration**. One study == one curated ticker.
- New routes: `GET /studies` (cards: symbol, MATP/MBP, status, comment count),
  `POST /studies` (curate, moderators), `GET /studies/{id}` (detail + the MATP
  price chart + curator thesis + discussion thread), `POST /studies/{id}/comment`
  (members), `POST /studies/{id}/status` + `/delete` (moderators).
- **Discord doorbell:** creating a study posts the rich ticker embed to the
  channel ("📋 New study · SYM", linked to `/studies/{id}`), soft-fail.
- Templates: rewrote `studies.html` (curate form + list), new `study_detail.html`
  (reuses `_price_chart.html` for the chart).

### 2026-06-01 — v2.60: Discord — rich embeds + manual "Share to Discord"

- **Richer Discord embeds.** New shared `discord.build_ticker_embed()` builds one
  consistent embed for a ticker — Price, MATP, MBP (with ✅ at/below or ⛔ above
  the live price), Signal, Next earnings (+ countdown), Last earnings — coloured
  by signal (HOT=rose, WARM=amber, else emerald), titled + linked to `/matp?symbol=`.
- **Manual "Share to Discord"** button on the ticker detail page (moderators,
  shown only when a webhook is configured): `POST /matp/{symbol}/share-discord`
  posts that pick on demand (HTMX result inline). Synchronous + soft-fail.
- **Auto MATP-refresh post upgraded** to the same rich embed, now run as a proper
  background task (`_notify_refresh_done`, own DB session) so the agent's status
  call returns immediately while price/earnings are fetched for the post.
- (Still queued: extra auto-triggers — agent stale/online, new signal.)

### 2026-06-01 — v2.59: earnings markers on the date axis + chart cleanup

- **Earnings "E" markers now anchor to the date axis.** Both past and upcoming
  earnings sit at the bottom (`belowBar`) as up-arrows pointing at their date on
  the time axis, instead of one floating `belowBar` circle + one `aboveBar`
  down-arrow in the price area.
- **Earnings legend wording** consolidated to `· earnings: last <date> · next
  <date> (… from now)` (was "last earnings …" + "next earnings …").
- **Removed the TradingView symbol-info header widget** from the chart panel —
  it forced an "Upcoming Earnings / EPS / Market Cap / P/E" row with no option to
  hide it; the chart panel now starts at the zoom toolbar. Dropped the now-unused
  `tv_symbol`.

### 2026-06-01 — v2.58: on-chart earnings "E" markers (overlay)

- Added earnings markers **on** the candle chart (lightweight-charts has no
  built-in earnings overlay like full TradingView): the **past** earnings shows
  a circle "E" below its bar; the **upcoming** earnings shows an "E" out in the
  right blank margin — the time axis is extended with whitespace points so the
  future date has a slot to pin the marker to. Wrapped in try/catch so a marker
  failure can never break the candles. `_price_chart.html` only.
- NOTE: needs an eyeball after deploy (the whitespace-extension + future marker
  can't be browser-verified from the laptop).

### 2026-06-01 — v2.57: next earnings on the chart (date + countdown)

- The price chart now shows the **next/upcoming earnings** in the legend:
  "· next earnings 2026-08-26 (~12 weeks from now)" (countdown is `today` /
  `tomorrow` / `N days from now` / `~M weeks from now`). The existing earnings
  label is relabelled **"last earnings"** for clarity.
- Source: **live Yahoo `calendarEvents`** via a new `fetch_next_earnings()` in
  `services/prices.py` — does Yahoo's cookie+crumb handshake (cached ~1h, reused
  across symbols), per-symbol result cached ~6h, and **soft-fails to None** so
  the chart just omits the line if unavailable. Returned from the existing
  `/matp/{symbol}/prices` endpoint (no extra round-trip) and rendered by the
  chart script. (On-chart vertical earnings marker is a possible follow-up.)

### 2026-06-01 — v2.56: /agent page — agent identity as heading, crons below

- Restructured the Nous Hermes `/agent` page: the **agent name + liveness is now
  the page heading** (with a blinking dot when online), the live "working now"
  panel sits right under it, and the **"Working crons" are listed below** —
  instead of a generic "Agent status" title with the agent buried in a card
  header. Single-agent-friendly; the working-now panel renders once (`loop.first`).

### 2026-06-01 — v2.55: Discord notifications (outbound webhook) — MATP refresh

- **First Discord integration: outbound webhook.** When a MATP refresh request
  completes (`POST /api/refresh-queue/{id}/status` → `done`), TradeHunter posts a
  summary embed to a Discord channel — ticker scope shows MATP/MBP + a link to
  `/matp?symbol=…`; filter scope shows the filter + names-updated count + a link
  to `/matp?wl=…`. Outbound-only (no bot, no inbound), fired via FastAPI
  `BackgroundTasks` so it never adds latency, and **soft-fail** (no webhook or a
  network error is logged, never breaks the request).
- New `app/services/discord.py` (`post_embed`, `configured`); config
  `TST_DISCORD_WEBHOOK_URL` + `TST_PUBLIC_URL` (for click-through links);
  documented in `app/.env.example`.
- **Admin → Integrations** card shows webhook status + a **"Send test post"**
  button (`POST /admin/discord-test`, HTMX) so an admin can verify the webhook
  without waiting for a real refresh.
- Off by default: with no `TST_DISCORD_WEBHOOK_URL` set, nothing is posted.

### 2026-06-01 — v2.54: remove redundant "open TradingView chart" link

- Removed the "· open TradingView chart →" link from the chart legend — clicking
  the ticker name in the TradingView header widget opens it anyway, so the extra
  link was redundant. `_price_chart.html` only.

### 2026-06-01 — v2.53: chart zoom presets 6M/1Y/1.5Y/2Y + right-third blank

- Price chart zoom replaced 7M/All with **6M · 1Y · 1.5Y · 2Y** presets (default
  **6M**). Each shows the lookback in the **left ~2/3** of the chart with the
  **right ~1/3 left blank** (room ahead of current price): we set the visible
  *logical* range from the lookback's first bar to `lastBar + dataBars/2`, so
  data = 2/3 and blank = 1/3 of the width (current candle lands at ~2/3).
  `_price_chart.html` only.

### 2026-06-01 — v2.52: watchlist gridview — aligned columns + smaller fonts

- **Header now aligns with the rows.** The watchlist header and every row share
  one inline `grid-template-columns` (fixed widths) in `ticker_grid`, so columns
  line up pixel-for-pixel — the old drift came from each being a separate `auto`
  grid that sized independently.
- **Smaller Sym/Trend/Sig fonts** (`text-[11px]` / `text-[10px]`; header
  `text-[9px]`; `signal_badge` shrunk to `text-[10px]` + tighter padding) to fit
  the six columns cleanly. Price/MATP/MBP stay at `text-[11px]`.
- **Watchlist sidebar widened** `w-72 → w-80` so the 6-column grid isn't cramped.

### 2026-06-01 — v2.51: members see Nous Hermes + watchlist MATP column

- **Nous Hermes is now visible to all approved members** (was moderator-only):
  the top-bar pill, the `/agent` page, and the live "working now" panel
  (`/agent`, `/agent/pill`, `/agent/active`) dropped from `require_moderator` to
  `require_user`, and the pill renders for every logged-in member. View-only —
  the matp-board retry control stays moderator-gated.
- **Watchlist shows Price · MATP · MBP, all 2-decimal.** Added a MATP column to
  `ticker_grid` (orange), and Price/MATP/MBP now format `%.2f` instead of whole
  numbers (MBP green, price white/red-if-above-MBP). "Dropped" list MBP also 2dp.

### 2026-06-01 — v2.50: exact MBP/MATP in the analyst band

- The analyst band's **MBP/MATP labels** now show the exact stored 2-decimal
  value (`%.0f` → `%.2f`). MBP is a max-buy threshold stored as
  `round(matp/1.15, 2)`; the old whole-number label rounded to nearest, so a true
  100.60 displayed as `101` — *above* the real cap. Now exact, consistent with
  the detail page + chart legend. (Watchlist grid/rail still show whole-number
  MBP — separate, not yet changed.)

### 2026-06-01 — v2.49: pill blink fix + band marker thickness

- **Pill now blinks on any live MATP run (queued OR running), not just
  `running`.** Keying on `status='running'` never lit up in practice — the
  agent's running-status POST is gated by the terminal-tool approval, so runs
  sit in `pending`. The pill now blinks as soon as a refresh is queued (and
  stops when it finishes or goes stale); idle poll trimmed 20s → 15s.
  `/agent/pill` reuses `_active_run_items` for the `working` flag.
- **Analyst-band MBP/MATP lines thickened to match the price line** (`w-px` →
  `w-0.5`), so all three markers read at the same weight.

### 2026-06-01 — v2.48: live "working now" panel + moving progress bar on /agent

- The **/agent** (Nous Hermes) page now shows what the agent is **processing
  right now**: each active MATP refresh request (pending/running) rendered with a
  **moving progress bar** (width = `progress_done/progress_total`, `transition-all`
  animates it as the count climbs). New `GET /agent/active` HTMX fragment +
  `_agent_runs.html`; `agent.html` loads it on open into `#agent-active`.
- **Refreshes periodically, never goes silent.** The fragment self-polls on an
  adaptive cadence — 4s while a run is *running* (so the bar visibly moves), 8s
  while merely *queued*, and a 15s idle heartbeat when nothing is running so a
  **newly-queued run appears without a manual page reload** (the prior matp-board
  panel went fully quiet when idle, which is why a fresh run looked frozen).
- Queued / not-yet-claimed runs show an indeterminate pulsing bar; stale runs
  (pending >15m, or running >8m with no progress) turn the bar red with a "the
  agent may be stuck/ not polling" note that links to the liveness above.
- Pairs with nous_hermes `matp_status.sh` (agent-side progress reporter) so the
  bar has real data to move with. Bump `app/__init__.py` 2.47 → 2.48.
- **MATP watchlist selection now persists.** Clicking a ticker used to drop the
  `?wl=` (the links were `/matp?symbol=X`), so picking "Selective Tickers" then a
  ticker bounced you back to "All". Ticker links (and the "dropped" link) now
  carry `wl`, the `ticker_grid`/`watchlist_rail` macros take a `wl` arg, and the
  selection is also saved to `localStorage` + restored on any `/matp` load that
  arrives without `?wl=` (redirects after a run, bare reloads). `matp_watchlist`
  now passes `sel_wl` to `_watchlist.html`.
- **Top-bar tweaks:** the **selected** nav item (MATP/Studies/Finviz/Admin) is
  now **orange** (`bg-orange-500/15 text-orange-300`) instead of green; removed
  the redundant **Agent** nav item (the Nous Hermes pill already links to
  `/agent`); the **"Nous Hermes"** pill label is now
  **white**, and its liveness dot **blinks while the agent has a live MATP run
  (queued OR running, not stale)**, static otherwise (`.th-blink` keyframe in
  base.html). Originally keyed on `status='running'` only, but that never lights
  up in practice — the agent's running-status POST is gated by the terminal-tool
  approval, so runs sit in `pending`; keying on any live open run makes the pill
  blink as soon as a refresh is requested. The pill self-polls adaptively — 5s
  working, 15s idle — replacing the old fixed 60s refresh; `/agent/pill` returns
  a `working` flag.
- **Analyst targets sorted relevant-and-high first.** `_ticker_targets` now
  orders the included (post-earnings, MATP-counting) targets first, then the
  dropped ones, each group by target price descending — so the targets table
  (modal + detail page) leads with the relevant, highest targets instead of
  newest-issue-date order.
- **Analyst band redesign — per-analyst lines instead of a heatmap.** The band
  bar is now ~half height, and each post-earnings analyst target is drawn as its
  own thin vertical line (positioned by price) rather than a coloured consensus
  heatmap — where lines bunch up you read the concentration directly. Each line
  has a wider transparent hover target; **mousing over shows the brokerage +
  price** (and brightens/thickens the line). `_build_band` now takes
  `analysts=[{brokerage, price}]` and emits `band["lines"]` (dropped `bins` /
  `consensus_*`); both callers pass the included targets with brokerage.
- **Price chart 7M / All zoom.** Added a **7M / All** toggle to the price chart.
  Default is **All** (`fitContent()`, full ~2y); **7M** zooms to the last ~7
  months so current price action fills the view — `setVisibleRange` computes a
  real calendar range off the `YYYY-MM-DD` bar times (clamped to the feed start).
  `_price_chart.html` only.

### 2026-06-01 — v2.47: "Nous Hermes" heartbeat pill in the top bar

- A **Nous Hermes** pill now sits in the top nav, just **left of the user
  icon** (moderators/admins): a liveness dot (green online / red stale / grey no
  heartbeat) + label, self-refreshing every 60s, click-through to `/agent`. New
  `GET /agent/pill` fragment + `_agent_pill.html`. base.html places it with
  `ml-auto` (user menu drops its own `ml-auto` when the pill is present).

### 2026-06-01 — v2.46: don't churn during a run; reload the board once when it finishes

- The runs panel no longer animates/flickers while a run is in progress. It
  shows a **calm static status** (no pulsing bar) and polls at a slower cadence
  (running 10s, pending 20s) **only to notice completion**.
- When a watched run **finishes**, the panel reloads the **watchlist board
  exactly once** (`#wlbox`) so the new MATP data appears — instead of the board
  never updating or the panel refreshing continuously. Mechanism: a `poll=1`
  flag distinguishes a self-poll from the initial load; an empty poll result =
  "a run just finished → reload the board", carrying `wl`/`sym` so the right
  watchlist is reloaded. Retry button forwards `wl`/`sym` too.

### 2026-06-01 — v2.45: active-runs panel moved onto the watchlist column

- The "Active MATP runs" panel no longer spans the full page width above the
  board. It now sits **on top of the watchlist column** (the narrow `w-72`
  aside), so it doesn't push into / overlap the chart section. Single `#runsbox`
  relocated inside the aside (desktop); self-poll/retry behaviour unchanged.

### 2026-06-01 — v2.44: /agent shows each cron's FULL prompt (not the truncated name)

- Heartbeat gains a structured `cron_jobs` array `[{id,schedule,skills,prompt,
  next_run,active}]` (new `AgentHeartbeat.cron_jobs` JSON column, migration
  `f6a7b8c9d0e1`). The `/agent` page now renders one card per cron — schedule +
  skill + next-run badges and the **full prompt the agent runs** — so you can see
  what each job actually does. Falls back to the raw `hermes cron list` text when
  the agent is on an older skill (no structured jobs).
- Pairs with agent skill **matp v1.7.0** (sends `cron_jobs`).

### 2026-06-01 — v2.43: adaptive run-panel polling (stop hammering when stale)

- The active-runs panel no longer polls `/matp/runs` every 5s **forever**. It
  now **self-polls adaptively**: 5s while a run is actively *running*, 10s while
  a fresh request is *pending*, and **stops entirely once everything is stale**
  (agent likely not polling — re-rendering forever is pointless and annoying).
  Header shows "· auto-refresh paused"; the manual ↻ refresh / ↻ ask-agent-to-retry
  buttons resume it (retry resets the wait clock, so polling restarts).
- Mechanism: outer `#runsbox` kicks off once (`hx-trigger="load"`); each returned
  fragment schedules the next poll via `hx-trigger="load delay:{poll_in}s"` only
  when `poll_in > 0`. Cadence computed in `_runs_context()`.

### 2026-06-01 — v2.42: "ask agent to retry" on stuck runs + price in band wording

- **Retry button** on the active-runs panel: when a request goes **stale**
  (pending >15m, or running >8m with no progress), moderators see "↻ ask agent
  to retry" → `POST /matp/runs/{rid}/retry` re-queues it (clears the claim +
  progress, resets the wait clock) so the agent re-claims it on its next poll.
  Honest by design — if *nothing* is polling, re-queueing can't help; the stale
  note now links to the **/agent** page to check the cron. (`_open_run_items`
  helper shared by the poll + retry routes.)
- **Band wording** now shows the actual values inline: "MBP 254.35 / MATP 292.50
  / price 268.10 shown to scale" (was just the labels).

### 2026-06-01 — v2.41: Agent status page (Nous Hermes liveness + crontab)

- New **Agent** top-nav item (moderators/admins) → `/agent`: shows whether the
  Nous Hermes agent is **online/stale**, its **version**, last check-in time,
  and the **literal crontab lines** it's running. Answers "what cron is the
  agent running?" from the web UI — no SSH.
- Architecture-preserving: the agent stays **outbound-only**. New machine
  endpoint `POST /api/agent/heartbeat` (X-API-Key) that the agent calls on each
  poll with `{agent, version, host, crons, polled_at}`; upserted one row per
  agent (`AgentHeartbeat` model, migration `e5f6a7b8c9d0`). The dashboard never
  reaches into the Linux box.
- New `routes/agent.py` (`require_moderator`), `templates/agent.html`; online if
  the last heartbeat is within 25 min (poll is ~10 min). Comment lines in the
  crontab are filtered from display.
- Pairs with agent skill **matp v1.6.0**, which now POSTs the heartbeat first
  thing on every poll (see `nous_hermes/`).

### 2026-05-31 — v2.40: brighten MBP chart line a shade

- MBP chart price line + legend swatch `#15803d` → `#16a34a` (green-600) — still
  dark green, more legible on the dark chart, distinct from the EMA50 green.

### 2026-05-31 — v2.39: colour tweaks (MATP orange, MBP dark green, white watchlist text)

- **MATP** is now **orange** (`#f97316`) — chart price line, band marker/label, legend.
- **MBP** is now **dark green** (`#15803d` / green-600) — chart price line, band marker/label, legend.
- **Watchlist text → white** (ticker symbol + price columns) for readability.

### 2026-05-31 — v2.38: watchlist All / Selective Tickers / Disqualified split; smaller chart heading

- **Watchlist selector** gains **All** (every ticker in the DB) and **Selective Tickers** (ad-hoc tickers with no Finviz filter), plus each filter. `?wl=all|individual|<id>`; default is **All**. The **Run** button only shows for a specific filter (not All/Selective).
- **Removed the watchlist group title** (the dropdown already names the selection); the list is the sorted ticker grid. Added a **Price** column (live).
- **Disqualified section** — tickers whose **live price > MBP** (you shouldn't buy above the max-buy price) drop into a collapsible **"Disqualified · Price > MBP"** section; the rest stay in the main (qualified) list.
- **Finviz schedule note:** clarified on the page that scheduling **never creates agent crons** — intervals live in the dashboard (updated in place), the agent runs one poll cron; shows the one-time cron command.
- **Chart heading (TradingView widget) scaled to ~60%** (fixed 5rem header) so the flex-fill price chart gets more height.

### 2026-05-31 — v2.37: runtime Trend/Signal (lazy, non-blocking) + band extends past range

- **Watchlist Trend/Signal are now RUNTIME-detected** (from `resources.patterns` on live daily bars), but **lazy-loaded so the dashboard never freezes**: the page renders instantly, then the watchlist grid loads via one HTMX request (`GET /matp/watchlist`) that computes signals in a **bounded thread pool (8) with a 15-min per-symbol cache**. Trend (up/down/sideways) + a bounce-style Signal (HOT/WARM/WATCHING) per ticker; falls back to the stored value if a live calc fails. Macros moved to `_wl_macros.html` + fragment `_watchlist.html`.
- **Analyst band extends past the analyst range** to include the current price: the bar's display range now spans `min(low,price,mbp) … max(high,price,matp)` (+pad), so an **out-of-range price is shown proportionately** (distance to scale) instead of clamped at the edge. The analyst low–high is a shaded sub-segment; bins/MBP/MATP/price are absolute-positioned within the display range. `_build_band` reworked; verified price-below / price-above / price-inside all position correctly.

### 2026-05-31 — v2.36: scale to 110% + hover-only scrollbars

- Dropped the global scale from 130% → **110%** (`html { font-size: 110% }`).
- **Scrollbars are now invisible by default and fade in on hover** of the scroll area (thin `scrollbar-width`, transparent thumb → visible on `:hover`, both WebKit and Firefox).

### 2026-05-31 — v2.35: per-Finviz-filter run schedule (agent runs due filters)

Each saved Finviz filter now has a **run schedule** — `off / daily / weekly / monthly / quarterly` — set by moderators on the `/finviz` page (a Schedule column with a dropdown + "next/last run" info). The interval lives in the dashboard; the **agent's poll cron just runs whatever's due**, so you don't manage per-filter crons on the agent.
- **Model:** `finviz_filters` gains `run_interval` / `last_run_at` / `next_run_at` (migration `d4e5f6a7b8c9`). `RUN_INTERVALS` maps interval→days.
- **API:** `GET /api/due-filters` returns active filters with `next_run_at <= now` (and interval ≠ off). The **finalizing `/api/matp` push advances** that filter's `last_run_at`/`next_run_at` from its interval — so completing a run (scheduled or manual) reschedules the next one. Setting an interval makes it due immediately (`next_run_at` cleared).
- **Route:** `POST /finviz/filters/{id}/interval`.
- Nous Hermes `matp` skill → v1.5.0: on each poll it also `GET /api/due-filters` and runs each due filter full-universe (`prune` + `final`), which advances the schedule.
- Verified: off→none due; set weekly→due now→run→advances +7d→not due; UI dropdown renders.

### 2026-05-31 — v2.34: pro band + current price + patterns + Trend column + individual-ticker group

- **Analyst band redesigned** (cleaner: taller `h-9` bar with a ring, low/high inside, MBP/MATP labels below) **+ a live current-price marker** (amber ▼ + line, positioned by % within the range). `_build_band` takes `current`; the route fetches the live close (cached) for the selected ticker.
- **Pattern recognition hooked in** (shared `resources.patterns` on live daily bars): the chart panel shows badges for **Trend (up/down/sideways)**, **Consolidation**, and **Bull flag** for the selected ticker. New `_ticker_analysis()` (soft-fail). 
- **Watchlist gains a Trend column** (Sym · Trend · Signal · MBP) via the new `ticker_grid` macro (uses the stored `MATPLevel.trend`).
- **Individual-ticker group**: ad-hoc ticker runs (no Finviz filter) now appear under an **"Individual tickers"** group in the watchlist (answers "how does a single-ticker run show up?" — previously they were invisible).
- Verified live: NVDA → current 211.14, trend/bull-flag badges; trend column, individual group, current marker all render.

### 2026-05-31 — v2.33: chart fills the screen + ETFs in search

- **Chart fits the screen.** The chart card now flex-fills the right panel (`chart_fill`): the TradingView header and the analyst band are fixed (`shrink-0`), and the **price-chart canvas takes the remaining height** (`lg:flex-1`, min-h fallback on mobile). No more fixed `vh` height that overflowed at the 130% scale; the watchlist column keeps its own internal scroll.
- **ETFs included** in the ticker search/autocomplete (`quoteType` now `EQUITY` *or* `ETF`; suggestions tagged `[ETF]`). Verified SPY/VOO show up.

### 2026-05-31 — v2.32: neon zone-only heatmap + fix Analyst-targets button overlap

- The band heatmap now **only colours the concentrated zone** (the densest contiguous run of buckets) — scattered outlier targets stay neutral — using **neon** colours (`hsl(h,100%,60%)`, blue→red, peak=red) with a CSS **glow** (`box-shadow`). Per-bin colour is `transparent` outside the zone. (`_build_band` computes the zone before colouring.)
- Fixed the **"Analyst targets" button overlap**: it's no longer absolutely positioned over the band — it sits in its own right-aligned row above the band (board + detail).
- The band already recomputes per ticker (each selection is a full reload with the new `sel`/`sel_band`).

### 2026-05-31 — v2.31: scale the whole UI ~30% bigger

Set `html { font-size: 130% }` in `base.html` — since Tailwind's sizes are rem-based, fonts, padding, widths and most spacing scale up ~30% together, so the whole app reads bigger. Added `lg:overflow-y-auto` to the right chart panel so the larger content scrolls within the panel instead of clipping under the no-scroll desktop layout.

### 2026-05-31 — v2.30: analyst band as a concentration heatmap; targets table removed

- **Band reworked into a thick heatmap bar** (`h-8`): each price bucket is coloured by how many analyst targets fall in it — **blue→red, red = most concentrated** (`_build_band` adds an HSL `color` per bin, hue 240→0). The **low/high labels now sit inside the bar**; MBP/MATP markers + labels above/below.
- **Removed the inline analyst-targets table** from the right panel; the **"Analyst targets"** button on the band still opens the full list in the pop-out modal.
- Verified: heatmap colours (densest bucket → red), low/high inside, table gone, modal button intact.

### 2026-05-31 — v2.29: top nav bar + ticker autocomplete; Feedback removed

- **Nav relocated to a top bar.** The left sidebar is gone; `base.html` is now a top header (logo + horizontal nav + user menu) over full-width content (no new panels added — the MATP watchlist/chart reclaim the freed width). Removed the mobile hamburger (nav fits the top bar).
- **Deleted "Feedback"** from the nav.
- **Ad-hoc ticker autocomplete** — the ticker box is now a typeahead over **US tickers + company names**: typing a symbol or a name fetches suggestions from `GET /matp/ticker-search` (Yahoo search, US-equities only) into a `<datalist>`; picking one fills the symbol. `run-ticker` validation now allows `-` (e.g. BRK-B). Verified live: "nvid"→NVDA, "apple"→AAPL.

### 2026-05-31 — v2.28: watchlist dropdown filters the shown tickers

The Run-panel **watchlist dropdown is now a view selector**: changing it filters the middle ticker list to that watchlist (navigates `?wl=<filter_id>`), auto-selects that watchlist's first ticker (chart updates), and the **Run** button runs the selected watchlist. The dropdown is visible to everyone (members can switch which watchlist they view); only mod/admin see the Run button. Board route takes `?wl`, computes `sel_wl` (default = first active filter) and `shown_watchlists`; the middle panel + mobile dropdown render only the selected watchlist. Verified switching Growth↔Value filters the list and auto-selects.

### 2026-05-31 — v2.27: TV link in the legend line + opaque chart background

- Moved the **"open TradingView chart →"** link out of the widget overlay into the **description/legend line** below the chart.
- Made the **chart background opaque** (`layout.background` `#0f172a`, panel `bg-slate-900`) so the page's grid-pattern background no longer bleeds through and clashes with the chart's own gridlines.

### 2026-05-31 — v2.26: connect the TradingView header, chart, and analyst band

The TradingView ticker header, the price chart, and the analyst consensus band are now **one connected panel** — a single rounded border with thin `border-b` dividers between the three sections (no gaps/separate boxes). `_band.html` is now "bare" (caller supplies the box); `_price_chart.html` takes an optional `chart_band` and renders the band as the panel's third section with the "Analyst targets" button. Board passes `chart_band=sel_band`; the detail page wraps the bare band in its own box. Verified the connected panel + detail page.

### 2026-05-31 — v2.25: fold MATP/MBP/calculated/earnings into the chart legend

Merged the separate "MATP … · MBP … · calculated … · earnings …" line into the **EMA legend** below the chart, so it reads as one description: `EMA20 · EMA50 · EMA200 · MATP <v> · MBP <v> · calculated <date> · earnings <date>`. `_price_chart.html` takes `chart_as_of` + `chart_earnings` (passed from board `sel` and detail `level`); the standalone calc line is removed.

### 2026-05-31 — v2.24: chart/analyst/watchlist polish

- Removed the **"Price vs MATP / MBP"** chart heading.
- Moved the **"Analyst targets"** button onto the **consensus band** (opens the targets modal); removed the redundant **"open full detail"** link/button (board + detail).
- The **TradingView widget** now has an **"open TradingView chart →"** link that opens the full TV chart for that ticker (`tradingview.com/chart/?symbol=<EXCH:SYM>`).
- **Watchlist is now a grid** — columns **Sym · Signal · MBP** (signal badge per ticker) with a small header row.
- Removed the per-watchlist **"Run MATP"** button from the rail (the Run panel above handles running).
- Verified all six on a throwaway DB.

### 2026-05-31 — v2.23: TradingView ticker-info widget above the chart

Added TradingView's **Symbol-Info** embed widget above the price chart (in `_price_chart.html`, so board + detail both get it) — shows the ticker's price/change/key stats that our chart can't. **Kept the lightweight chart** with MATP/MBP/EMA overlays (user choice: "keep ours + add TV info panel"), so nothing is lost. Symbol resolves with the exchange prefix when known (`NASDAQ:NVDA`), else the bare symbol; dark/transparent theme. `chart_exchange` passed from board (`sel.exchange`) and detail (`level.exchange`).

### 2026-05-31 — v2.22: Run panel — watchlist dropdown + ad-hoc ticker run + progress

A dedicated **Run panel** at the top of the MATP page (separate, full-width, visible on mobile):
- **Watchlist dropdown + Run** (moderators/admins) — pick an active Finviz filter and run it (`POST /matp/run-filter`).
- **Ad-hoc ticker + Run** (any approved member) — type a US ticker and run just that one (`POST /matp/run-ticker`, validates A–Z/`.`/≤6, dedup, redirects to the ticker). Members can run single tickers; full-filter runs stay mod/admin.
- **Live progress** (`#runsbox`, polls `/matp/runs`) moved here into its own panel (hidden when idle via `empty:hidden`); removed from the chart panel.
- Verified: dropdown shows for mod only; ticker form for all; member ticker run enqueues + dedups; invalid ticker rejected.

### 2026-05-31 — v2.21: Mobile-responsive shell + band guard fix

Made the app usable on a phone:
- **Left sidebar hidden < `lg`**, replaced by a **hamburger menu in the header** (logo + nav links + version). On desktop the sidebar is unchanged.
- The fixed **no-scroll single-screen** layout is now **`lg`-only**; on mobile the body/containers use `min-h-screen` and the page **scrolls naturally**. The MATP three-pane stacks vertically (watchlist dropdown → chart panel), the analyst table caps at `max-h-[60vh]` with its own scroll, and `main` is `overflow-y-auto lg:overflow-hidden`.
- **Bug fix:** the consensus zone guard used `is not none` on a possibly-*undefined* key — a ticker with **no post-earnings targets** crashed the band (board + detail). Now guarded with `band.n`. Verified the no-targets case renders.

### 2026-05-31 — v2.20: MATP page cleanup (band concentration, calc date, trimmed chrome)

Six requested tweaks to the MATP workspace:
1. **Band concentration** — dropped the histogram; the consensus is now a **shaded green zone on the bar** marking where the majority of analyst targets cluster (densest contiguous run of buckets), with the low/high/consensus labels kept.
2. Removed the **"MATP board"** heading and the **"Watchlists"** label (decluttered chrome).
3/4. Removed the **"Analyst summary"** heading; the **analyst targets table + "Open full detail →"** button now live together in the analyst (band) section.
5. Added a **"MATP … · MBP … · calculated <date> · earnings <date>"** line so you can see **when the MATP was computed** (`MATPLevel.as_of`).
6. Removed the **"Other"** (unfiled) group from the watchlist.

`_band.html` reworked (shared by board + detail); `_build_band` now returns the consensus zone as start/end percentages. Verified all six on a throwaway DB.

### 2026-05-31 — v2.19: "Ask the progress" — refresh button + agent narration

The runs panel gains a **↻ refresh** button (HTMX re-fetch of `/matp/runs` into `#runsbox`) so you can pull the latest status on demand instead of waiting for the 5s auto-poll, and it now shows the **agent's narration `note`** ("processing MSFT (12/61)") so you see exactly what it's doing. (The dashboard can't call the Linux agent directly — outbound-only — so progress stays pull-based: the agent reports via `/api/refresh-queue/{id}/status`, the panel displays it.) Nous Hermes `matp` skill v1.4.1 now posts a `note` alongside each progress update.

### 2026-05-31 — v2.18: Run observability (elapsed + stale warning)

The runs panel now shows **how long** each run has been queued/running (`queued 12m` / `running 5m`) and flags a **stale** run in red with guidance: a `pending` request sitting >15m warns "the research agent may not be polling (check its `matp` cron)"; a `running` request with no progress >8m warns it may be stuck. `/matp/runs` computes elapsed minutes + the stale flag server-side. This makes "is it working?" answerable at a glance instead of guessing. (Paired with Nous Hermes `matp` skill v1.4.1 — reads creds from `~/.hermes/.env` explicitly so it stops prompting.)

### 2026-05-31 — v2.17: MATP three-panel workspace (menu · watchlist · chart)

Reworked the MATP page into the working layout: **side menu (left, base nav) · watchlist (middle) · chart panel (right)**, all in one non-scrolling screen.
- **Middle = watchlist** (`lg:w-72`), groups expanded, scrolls internally, highlights the selected ticker; Dropped names tuck into a collapsible at the bottom. The big multi-column board table is **removed** (its per-ticker detail now lives in the right panel).
- **Right = chart panel**, stacked top→bottom and fixed (no page scroll): **MATP run** (live progress, pinned on top) → **price chart** (EMAs + MATP/MBP) → **analyst low–high band with the consensus histogram** → **analyst summary list**, with a **"Full detail →"** button that opens the analyst-targets pop-out modal.
- **First ticker auto-selected** on load (`?symbol=` overrides) so a chart shows immediately. Chart height parameterized (`chart_height_class`) so the composite fits; band factored into shared `_band.html` (used by board + detail).
- Verified: default selection renders chart/band/summary; run pinned on top; watchlist highlight; modal button; no board table; no-scroll shell; explicit `?symbol` works.

### 2026-05-31 — v2.16: Single-screen app-shell (no page scroll) + consensus histogram on the band

- **No-scroll, single-screen layout.** Converted the shell to a fixed-height app layout: `base.html` body is `h-screen overflow-hidden`, the content column is `overflow-hidden`, and `main` is height-controlled via a new `main_class` block (default still scrolls; other pages unchanged). The MATP page is now `h-full flex flex-col` with **panes that scroll internally** — the watchlist rail, the board table, and the chart each scroll on their own, so the **main frame never scrolls**. Trimmed the header/intro to a compact one-liner to save vertical space. Watchlist rail kept (collapsed = tickers-only, hover-expand overlay, pin, click swaps chart) and made full-height.
- **Consensus concentration on the analyst band.** `_build_band` now bins the post-earnings target prices into a **histogram** drawn above the low→high band — taller/green bars = where targets cluster. The densest bucket is surfaced as a **consensus N–M (k/total)** label, so you can see where analysts actually agree vs the full range.
- Verified: no-scroll shell classes + internal-scroll panes on board/detail; band histogram + consensus label render from the target distribution.

### 2026-05-31 — v2.15: Analyst targets open in a pop-out modal

Analyst targets now open in a **pop-out modal** instead of rendering inline on the page. An **"Analyst targets"** button sits in the chart header (so it's available on both the MATP board when a ticker is selected, and the detail page); clicking it HTMX-loads the targets into a centered overlay (close via ×, click-outside, or Esc).
- New `GET /matp/{symbol}/targets` returns the `_targets_modal.html` fragment (brokerage / issued / target / post-vs-pre); `_ticker_targets()` helper shared with the detail route. Reusable modal shell `_at_modal.html` (included once per page).
- The detail page's inline "Analyst targets" table is **removed** (replaced by the modal button); the "Run archive" section stays inline.
- Verified: button + modal shell on board and detail; fragment renders post/pre correctly; inline evidence table gone.

### 2026-05-31 — v2.14: MATP/MBP always visible · live table population · collapsible watchlist rail

Three things:
- **Chart shows MATP + MBP by default.** Added an `autoscaleInfoProvider` to the candlestick series so the visible price range always includes MATP and MBP — they're no longer clipped off-screen when far from the current price.
- **Table populates mid-run.** `/api/matp` gains a `final` flag: the agent now pushes processed tickers incrementally with `final:false` (upsert only, no prune, **not archived**) so they appear on the board as they're computed, then sends ONE closing push (`final:true` + `prune:true`) that prunes fallen-out names and is the archived run file. While a queue run is active the board auto-refreshes (20s) so the rows appear without a manual reload. Nous Hermes `matp` skill → v1.4.0 (incremental + closing push).
- **Collapsible watchlist rail.** The left watchlist is now a narrow rail showing **tickers only** when retracted; it **expands on hover** (as an overlay, so the board doesn't reflow) and can be **pinned** open (persisted in `localStorage`). Clicking a ticker swaps the chart (`?symbol=`). Mobile keeps the "Watchlists ▾" dropdown.
- Verified: incremental push writes no archive, finalizing push archives one file; rail/pin/hover markup + autoscale + active-run auto-refresh all present.

### 2026-05-31 — v2.13: MATP run archive (one JSON file per run) + per-ticker view

Every `/api/matp` run is now archived as **one JSON file per run** in the MATP folder (`<data_root>/MATP/run_<UTC>[_f<filter_id>].json`) — on Hermes set `TST_MATP_DIR=C:\HermesSync\MarketData\MATP` (Resilio-synced); defaults to `<TradeHunter>/data/MATP`. The file holds the run's full raw extraction (every ticker + its analyst targets/distribution). This is the durable "cream" archive; the live UI still reads `tst.db` (Postgres-portable), so the data-handling rule is intact.
- New `app/services/matp_archive.py` (`save_run`, `runs_for_symbol`); `config.matp_dir` (`TST_MATP_DIR`). Archiving is soft-fail — it never breaks ingest (`/api/matp` returns `archived: <filename>`).
- The dashboard writes the file (only Hermes has the MarketData path; the Linux agent just POSTs).
- **Detail page** gains a **"Run archive"** section: each archived run that included the ticker, expandable to the analyst summary extracted *that day* (brokerage / issued / target / post-vs-pre), so you can see exactly what each run captured.
- Verified: ingest writes the file (`run_…_f1.json`) with full payload; detail renders the run archive with correct post/pre status.

### 2026-05-31 — v2.12: EMA20/50/200 overlays on the price chart

Added three EMA overlays to the price chart: **EMA20 (red)**, **EMA50 (green)**, **EMA200 (purple)**, all at lineWidth 2. Computed client-side from the daily closes (standard EMA, SMA-seeded) and drawn as lightweight-charts line series; a small legend identifies each line alongside MATP/MBP. Bumped the live fetch window `1y → 2y` so EMA200 is meaningful (≈300 points instead of ≈50). Verified: NVDA 2y → 501 bars; all three EMA series + legend render.

### 2026-05-31 — v2.11: MATP three-pane layout — expanded watchlist, full-width, chart on the right

Reworked the MATP page into a left-aligned, full-width three-pane layout: **watchlist (left, all groups expanded)** · **board table (middle)** · **price chart (right, sticky, ~72vh)** when a ticker is selected. Previously the chart stacked above the table in a centered, capped column.
- `base.html` `main` width is now overridable via a `main_wrap` block; MATP overrides it to full-width/left-aligned (other pages keep the centered `max-w-5xl`).
- Watchlist `<details>` now default to **open** (all groups expanded), not just the first.
- Middle board column is `lg:flex-1`; the selected chart sits in a `lg:flex-1 lg:sticky` right column, so board + chart split the space beside the watchlist. On mobile everything stacks (watchlist dropdown → board → chart).
- Verified: MATP full-width vs admin centered; watchlist expanded; no chart unselected; chart in sticky right pane when `?symbol=` set.

### 2026-05-31 — v2.10: Build version shown at the sidebar logo

The hand-maintained build version now shows under the TradeHunter logo in the sidebar ("trade collaboration · v2.10") on every page — quick at-a-glance confirmation of what's deployed. Implemented by exposing `__version__` as a Jinja **global** (`version`) on every route module's templates env, set in one place in `main.py` (no per-route plumbing). `base.html` reads `{{ version }}`. Verified across /matp, /finviz, /feedback, /admin.

### 2026-05-31 — v2.9: Price chart inline on the MATP page (click a watchlist ticker)

The price chart (MATP/MBP candlestick) now shows **on the MATP board itself**, not only the detail page. Clicking a ticker in the watchlist rail goes to `/matp?symbol=SYM#chart`, and the board renders that ticker's chart inline at the top of the main column (with an "open full detail →" link). The chart markup+script was factored into a shared partial **`_price_chart.html`** (params `chart_symbol`/`chart_matp`/`chart_mbp`), now included by both the board and the detail page — single source, no duplication.
- `matp_home` accepts `?symbol=` and passes the matched level as `sel`.
- Rail ticker links (watchlist + Other) point at `?symbol=…#chart`; the main board table's ticker links still go to the full detail page.
- Verified: board without `?symbol` has no chart; `?symbol=NVDA` renders it (lib + MATP injected + detail link + fetch URL); detail page still renders via the partial.

### 2026-05-31 — v2.8: Watchlist second sidebar (responsive — collapses on mobile)

Added a **watchlist rail** to the MATP page: each active Finviz watchlist, expandable to its tickers (click → detail), with a per-watchlist **↻ Run MATP** button (mods/admins) and MBP shown per ticker. Tickers with no source filter fall under an **"Other"** group.
- **Responsive (the mobile concern):** on `lg+` it's a sticky **second sidebar** (`lg:w-64`) beside the board; on phones it **collapses to a "Watchlists ▾" dropdown** above the board (`<details>`, `lg:hidden` / `hidden lg:block` swap) so three columns never squeeze a narrow screen. Same rail markup via a `watchlist_rail()` macro, rendered in both containers.
- The standalone v2.1 filter selector is **replaced** by the rail's per-watchlist Run buttons (route `POST /matp/run-filter` unchanged; `_run_filter.html` now unused).
- Route groups active tickers by `filter_id` into `watchlists` + `unfiled`.
- Verified: desktop aside + mobile dropdown both render, grouping correct, Run forms + "Other" group present, board table intact.

### 2026-05-31 — v2.7: Run-MATP selector lives on the MATP page only

Removed the "Run MATP" filter selector from the `/admin` console (reverted the admin route's filter context); it now appears only on the MATP board, which is its natural home. Admin stays focused on user management + bot control.

### 2026-05-31 — v2.6: Live MATP-run progress bar + visible dedup

The MATP board now shows a live **"Active MATP runs"** panel (HTMX-polled every 5s, no full reload) for every pending/running request: a **progress bar** + **who triggered it** + when. The bar is **determinate** (done/total tickers) once the agent reports counts, **indeterminate** (animated) while queued/before counts. Replaces the old static "N queued" banner.
- **Model:** `matp_refresh_requests` gains `progress_done` / `progress_total` (migration `c3d4e5f6a7b8`).
- **API:** `POST /api/refresh-queue/{id}/status` accepts optional `progress_done` / `progress_total`; on `done` it snaps the bar to 100%.
- **New fragment endpoint:** `GET /matp/runs` → `_runs_panel.html` (defined before `/{symbol}` so it doesn't collide).
- **Dedup made visible** (answers "avoid another run"): enqueue already blocks a second open request for the same filter/ticker; the panel now shows it's already in flight (status + triggerer), and the selector still labels it "— queued". Verified: two clicks → one run.
- Nous Hermes `matp` skill → v1.3.0: queue-poll mode now posts `progress_total` on start and `progress_done` every ~5 tickers, driving the bar.
- Verified: panel renders queued (indeterminate) → running 30/61 (~49% determinate) → done (drops off, snapped to 61/61); dedup holds.

### 2026-05-31 — v2.5: Price chart fetches live (Yahoo) instead of parquet

Switched the price chart's data source from the stored parquet to a **live Yahoo Finance fetch** — so it works for any symbol immediately, with no dependency on bars being seeded / Resilio-synced / `data_root`-configured on the host. New `app/services/prices.py::fetch_daily_ohlc()` calls the Yahoo v8 chart API via `httpx` (already a dep — no API key, query1/query2 failover, ~10-min in-process TTL cache, browser UA), returns lightweight-charts shape, and yields `[]` on any failure (chart shows "Couldn't load live price data — try again shortly"). `GET /matp/{symbol}/prices` now calls this; the parquet path (`resources_bridge.daily_bars`) and the `pyarrow` requirement added in v2.3 are **reverted**. Verified live: NVDA → 251 daily bars, bogus symbol → [].

### 2026-05-31 — v2.4: Layout — left sidebar nav + user dropdown menu

Restructured the chrome in `base.html`. Nav links (MATP / Studies / Finviz / Admin) moved from the top bar into a **left sidebar** (`<aside>`, sticky, with active-link highlighting via `request.url.path`). The **name + Logout** moved into an **icon-triggered dropdown menu** in the top-right (avatar/initial + chevron → menu with name, role, email, Logout) — JS-free using `<details>`/`<summary>` (marker hidden via CSS). Logged-out pages (login) render full-width with **no sidebar**; the `content` block is defined once and referenced via `self.content()` so there's no duplicate-block error. Verified both states render correctly.

### 2026-05-31 — v2.3: Interactive price chart with MATP/MBP level lines

The in-app version of the MATP Pine indicator. On a ticker's detail page, a **"Price vs MATP / MBP"** candlestick chart now renders with **MATP** (light) and **MBP** (green) drawn as horizontal price lines — so you see where price sits vs the median target and the max-buy line. Flow: select a watchlist → click a ticker → chart.
- **Tech:** TradingView's free **lightweight-charts** (v4.2.0, CDN) + new endpoint `GET /matp/{symbol}/prices` (session-auth) returning daily OHLC in chart shape. `resources_bridge.daily_bars()` reads the **shared parquet** store (`resources.bars_store`, `timeframe="daily"`, last ~400 bars) — deterministic, self-contained, no external calls.
- **Graceful degradation:** if a symbol has no parquet (or pyarrow/data_root isn't set up), the endpoint returns `bars:[]` and the chart shows "No daily price bars yet" instead of erroring.
- `pyarrow` added to `app/requirements.txt` (the bars reader needs it). **Deploy dependency:** the chart only draws real candles where the daily parquet is present on Hermes (Resilio `MarketData` + `config.json` `data_root`); otherwise it shows the empty state until price history is synced.
- Verified: shape conversion (stubbed bars), endpoint serialization, and the detail page injecting the chart container + lib + correct MATP/MBP price-line values + fetch URL.

### 2026-05-31 — v2.2: MATP board shows Last earnings column

Re-added a **Last earnings** column to the MATP board (it was dropped in the v1.9 redesign; the data — `MATPLevel.last_earnings_date` — was always stored, just not surfaced). Added to the shared `row()` macro (after `n`) and both table headers (active + dropped), so a collaborator sees the post-earnings reference date that the MATP is computed against without opening the detail page.

### 2026-05-31 — v2.1: Finviz-filter run selector (MATP board + admin console)

Replaced the per-filter refresh buttons with a **filter selector**: a dropdown of active Finviz filters + a "↻ Run" button, available on **both** the MATP board and the `/admin` console (admins run from there too). Scales cleanly past one filter and reads as an intentional "run this screen" action.
- New shared partial `templates/_run_filter.html` (select + Run + queued indicator), included on `matp.html` (`run_next=/matp`) and `admin.html` (`run_next=/admin`).
- New route `POST /matp/run-filter` (`require_moderator`, Form `filter_id` + `next`): only **active** filters are runnable (inactive = no-op), enqueues via the existing dedup path, redirects to the internal `next`. Path chosen to avoid colliding with `/{symbol}/refresh`.
- `admin.py` now passes `active_filters` + `open_filter_ids`. Gating unchanged — **moderators + admins only** (per decision); members see results but no control.
- Verified: selector renders for mod/admin and is hidden from members; admin run → 303→/admin; member run → 403; dedup holds across users; inactive filter not enqueued.

### 2026-05-31 — v2.0: Collaborator-triggered ad-hoc MATP refresh (request queue)

Moderators/admins can now trigger a MATP refresh from the page — without breaking the LLM-free / outbound-only-agent separation. TradeHunter can't fetch and can't reach the agent, so a click **enqueues** rather than fetches; the agent polls and drains the queue (near-real-time, ~10 min, not synchronous).
- **New model `matp_refresh_requests`** (migration `b2c3d4e5f6a7`): `scope` (`ticker`/`filter`), `symbol`, `filter_id`, `status` (pending/running/done/failed), `note`, `requested_by`, `created_at`/`claimed_at`/`completed_at`.
- **UI (moderators/admins only):** detail page gets a "↻ Request refresh" button + a status banner (queued / in progress / completed at / failed: reason); board gets per-active-filter "↻ Refresh a whole filter" buttons, an "N refresh requests queued" banner, and a ↻ badge on rows with an open request. Enqueue **de-dupes** — an identical open request won't double-up (button flips to "queued").
- **API (agent, X-API-Key):** `GET /api/refresh-queue` (pending requests; filter scope includes `filter_url`/`filter_description`), `POST /api/refresh-queue/{id}/status` (`running`/`done`/`failed` + optional `note`, stamps claimed/completed).
- **Routes (session, moderator-gated):** `POST /matp/{symbol}/refresh`, `POST /matp/filter/{id}/refresh`.
- Nous Hermes `matp` skill → v1.2.0: documents the two run modes (scheduled full vs **queue poll**), the queue endpoints, the ticker-scope = no-prune / filter-scope = prune rule, and a `*/10 * * * *` poll cron.
- Verified end-to-end on a throwaway DB (all 3 migrations apply): member enqueue → 403, moderator ticker+filter enqueue → 303, de-dup holds (2 rows, not 3), agent queue GET + running→done transitions, board + detail render the controls/banners.

### 2026-05-31 — v1.9: MATP board redesign — Finviz-drift tracking + bounce signal

Reworked the MATP pages around the question the method actually answers ("is this a buy now, and how much room is left?") instead of a flat data dump.
- **Universe-drift tracking.** The Finviz screen is dynamic — names fall out / qualify each run. Added to `matp_levels`: `status` (`active`/`dropped`), `filter_id` (FK → `finviz_filters`), `last_seen_at`. A ticker that leaves the screen is marked **dropped** (its MATP history is *retained*, never deleted). `/api/matp` gained `filter_id` + `prune`: a full-universe run for one filter marks same-filter tickers absent from the batch as dropped (returns `dropped` count). Per-ticker ad-hoc runs omit both (no pruning).
- **Actionable bounce signal** on `matp_levels`: `signal` (HOT/WARM/WATCHING) + `signal_entry`/`signal_stop`/`signal_target`(= MATP)/`signal_rr`, mirroring `resources/MATP`'s `daily_bounce_alert.py`. Ingest only touches these when a payload includes a signal, so a MATP-only run never wipes a signal set by the separate daily bounce job (and vice-versa). Also added `n_targets` to the level (board low-confidence ⚠ when n≤2).
- **Board (`/matp`)**: columns Ticker · MATP · MBP(max buy) · Trend · Signal · n · Filter · Updated; **active sorted HOT→WARM→WATCHING→rest**; dropped names tucked behind a collapsible "Dropped from filter (N)" section.
- **Detail (`/matp/{symbol}`)**: added a **levels band** (MBP + MATP markers along the analyst low→high range) and a **Bounce setup** card (entry/stop/target/R:R) above the existing history chart + analyst-evidence table.
- Migration `a1b2c3d4e5f6_matp_drift_and_signal` (batch mode for SQLite). Nous Hermes `matp` skill bumped to v1.1.0 — pushes **per-filter** with `filter_id`+`prune`, optional `trend`; bounce `signal*` declared out of scope (price-bar work). Verified end-to-end on a throwaway DB: both migrations apply, two-run drift (AAPL dropped, NVDA history appended, targets de-duped), board + detail render with signal/band/dropped section.

### 2026-05-30 — v1.8: Alembic migrations (DB schema is now upgrade-safe)

Closed the `create_all` ALTER gap (which 500'd when a new column was added to an existing table). Added **Alembic** wired to the app's `Base` + `TST_DATABASE_URL` (so migrations target SQLite dev / Postgres prod identically), with `render_as_batch=True` for SQLite ALTERs. `alembic/versions/d555dc88d20b_baseline_schema.py` is the baseline (all current tables). `db.init_db()` now runs migrations on startup with **safe onboarding** for all three states: fresh DB → run all migrations; already-managed DB → apply pending; **legacy `create_all` DB (Hermes) → add any missing tables via `create_all`, then `stamp head`** so it becomes migration-managed without losing data. Verified on a fresh DB (8 tables + `alembic_version` created) AND a simulated Hermes DB (new MATP tables added, existing users/filters preserved, stamped). Going forward, every schema change is a tiny reversible migration — satisfies the "upgrade to hosted Postgres without a rewrite" rule. **Workflow:** after editing models, run `alembic revision --autogenerate -m "..."` from `dashboard_tst/`; the new migration auto-applies on the next app start / deploy.

### 2026-05-30 — v1.7: MATP evidence (A+B+C) — distribution + per-analyst targets

Extended the MATP data model from output-only to the full three layers (user decision):
- **B — distribution summary** on each `matp_history` row: `target_high`/`target_low`/`target_mean` (the spread of analyst disagreement around the median). Shown as a Range column on the detail history table.
- **C — `matp_targets`** (new model): every individual analyst target (`brokerage`, `target_price`, `target_date`), unique on `(symbol, brokerage, target_date, target_price)` so re-pushing the same list each run inserts nothing new. `included` (post-earnings?) is **computed on display** from `target_date` vs the current earnings date, so it never goes stale.
- `/api/matp` payload extended (`TargetIn` + distribution fields); ingest returns `targets_added`. `/matp/{symbol}` detail now shows the **Analyst targets evidence table** with post-earnings ✅ / pre-earnings (dropped) status. Nous Hermes `matp` skill Stage 4-5 updated to compute the distribution + push the full target list.
- Verified on a clean DB: 3 targets stored, re-push de-dupes to 0, detail renders evidence + status. **Note:** this exposed the `create_all` ALTER gap (a stale local table lacked the new columns) — reinforces the Alembic need for future column adds; new tables on Hermes create fresh.

### 2026-05-30 — v1.6: MATP hookup — machine API + history + board + chart

Wired the full MATP data flow with **no LLM in TradeHunter**. The faithful, web-research-heavy computation runs on the **Nous Hermes agent** (Linux, DeepSeek + browser; skill at `nous_hermes/skills/markets/matp/`); TradeHunter receives, stores **with history**, and displays.

- **Machine API** (`routes/api.py`, auth via shared `TST_INGEST_API_KEY` / `X-API-Key`, constant-time; 503 if unset, 401 on bad key): `GET /api/filters` (active Finviz filter URLs the agent screens) + `POST /api/matp` (push computed levels). No user session.
- **History kept.** `POST /api/matp` upserts the current snapshot (`MATPLevel`, one row/symbol) AND appends a **de-duped** `MATPHistory` row (new model) — only when the MATP value changes — so we track how each ticker's analyst target moved over time. Carries `n_targets` + `source` (provenance).
- **Board built** (`/matp` was a placeholder): lists current MATP/MBP/trend/last-earnings/updated per ticker; each ticker links to its detail.
- **Per-ticker history view** (`/matp/{symbol}`): a dependency-free **server-rendered SVG line chart** of MATP over time + the full history table.
- `config.py` gains `ingest_api_key`; `.env.example` documents `TST_INGEST_API_KEY`. Verified live: 401 without key; 3 distinct values → 3 de-duped history rows; board + detail chart render (200).

**Still open:** per-ticker on-demand refresh trigger from the UI; a `tst.db` backup (the platform's accumulated data — users/filters/MATP/history/setups — is a single un-backed-up SQLite file on Hermes).

### 2026-05-30 — v1.4: Finviz list shows decoded criteria, URL hidden in link

The Finviz filters list showed the raw screener URL (meaningless on screen). Replaced the "URL" column with "Filter criteria": `routes/finviz.parse_finviz_criteria(url)` decodes the screener's `f=` parameter (tokens like `cap_largeover`, `sh_avgvol_o500`, `ta_sma200_pa`) into readable chips (Market Cap, Avg Volume > 500, SMA200, P/E < 30, etc.), with the URL **embedded in the link** behind the chips (opens Finviz in a new tab). URLs without an `f=` fall back to "Open in Finviz ↗". Decoder covers the common category prefixes + over/under/range values; unknown tokens render as-is.

### 2026-05-30 — v1.3: harden update.ps1 restart (no more deploy hangs)

`deploy/update.ps1` could hang on deploy: it called `Stop-ScheduledTask` **before** freeing port 8000, and `Stop-ScheduledTask` can block waiting on the orphaned uvicorn child — so it never reached the port-free step. Reordered the restart to **free the port first** (kill the listener on 8000 directly, which also lets the task wrapper exit), then a **non-blocking** stop via `schtasks /End`, then start. Deploy is now reliably one command (`update.ps1`) with no manual port-killing.

### 2026-05-30 — v1.2: straight-to-login root + hand-maintained version

- **Root goes straight to the login page.** `GET /` now redirects: unauthenticated → `/login` (no marketing/hero landing), approved members → `/matp`, pending/disabled → the awaiting-approval page.
- **Build label is now a hand-maintained version.** `app/__init__.py __version__` (currently **`1.2`**) shows as `build v1.2` in the login footer — easier to track than a git SHA. The exact commit SHA still lives in `/status` (`build` field) for precise deploy verification. Convention: bump `__version__` on each meaningful change and note it here.

### 2026-05-30 — Build indicator + callback error-surfacing

Added a running-build indicator so you can tell at a glance whether a machine (esp. Hermes) is on the latest code after a deploy: `app/_build.py` reads the git commit SHA from `.git` at process start (no `git` on PATH needed); shown as `build <sha>` in the login-page footer and in `/status`. Also made the Google OAuth callback **surface its real error**: the handler now wraps the whole flow, logs the exception (`log.exception`), and — when `TST_DEBUG=1` — returns the traceback on the `/auth/callback` page instead of silently redirecting (was hiding the cause of login failures). Diagnostic aid for the Hermes login issue (root cause was a dead IPv6 route to `oauth2.googleapis.com` — see CLAUDE.md/Hermes notes).

### 2026-05-30 — MATP landing page + post-login routing

Added a **MATP** page (`/matp`, nav link) — the Median Analyst Target Price board, currently a themed "Under construction" placeholder (the real MATP/MBP board, driven by active Finviz filters, comes later). Post-login routing now matches the intended flow: **approved** users (Google callback or password login) redirect to **`/matp`**; **pending** users go to `/` and see the awaiting-approval message (`require_user` also blocks pending from `/matp`). New files: `routes/matp.py`, `templates/matp.html`. Verified: approved login → `Location: /matp`, page renders.

### 2026-05-30 — update.ps1: free port 8000 on restart (fix orphaned uvicorn)

Recurring deploy issue: `Stop-ScheduledTask` terminates the `run_app.ps1` wrapper but **orphans the child `uvicorn` process still holding port 8000**, so the fresh start can't bind and the stale/hung process keeps serving old code (symptoms: "site froze", "new pages don't appear after git pull", `/status` uptime never resets). Fixed `update.ps1` to explicitly kill whatever listens on the port (new `-Port`, default 8000) between stop and start, so every pull reliably runs the new code. Manual one-off recovery is the same kill-port-then-start sequence.

### 2026-05-30 — Finviz tab: saved-filter manager (no scan)

Added a **Finviz** tab (`/finviz`, nav link) to **manage a list of saved screener filters** — this page only curates the list, it does not run any scan (scanning is a later step that consumes the active filters). New `FinvizFilter` model (id, description, url, is_active, created_by, created_at). **Moderators+** add a filter (description + URL + Active checkbox), toggle Active/Inactive, and delete; **all approved members** view the list read-only (URL links out to Finviz in a new tab). New files: `routes/finviz.py` (CRUD), `templates/finviz.html`. Verified end-to-end in a throwaway run: add active + inactive → list renders with statuses → toggle works; member add → 403, member view → 200. (The `resources_bridge.screen_universe()` + `finviz_screener.py` Accept-header fix from earlier remain, ready for the future scan step.)

### 2026-05-30 — New sign-ins: pending + admin approval (role defaults to Member)

A first-time Google sign-in lands **`pending` with role `member`** and must be **approved by an admin** in the console before getting access; the admin can also change the role afterward. Added `TST_AUTO_APPROVE` (default **`0`** = approval required); set `=1` to auto-approve new users as active members instead. `auth_callback` sets `status=pending` for new users unless auto-approve is on (the bootstrap admin email always becomes an approved admin). The who-can-sign-in gate remains Google's test-user list / `TST_ALLOWED_EMAIL_DOMAINS`; this adds the per-user approval step on top. Verified: default `auto_approve=False`.

### 2026-05-30 — Three user roles: Administrator / Moderator / Member

Extended the two-role model (member/admin) to three tiers. `models.py` gains role constants (`ROLE_ADMIN`/`ROLE_MODERATOR`/`ROLE_MEMBER`), labels, and `is_moderator`/`can_moderate`/`role_label` helpers; `security.py` gains a `require_moderator` dependency (admins + moderators). Permissions: **Administrator** = full (user management, roles, bot control); **Moderator** = member powers + content moderation (cannot manage users); **Member** = post/collaborate. Made the moderator tier tangible now by gating **feedback deletion** behind `require_moderator` (member can post; moderator/admin can remove any — with a `×` button shown only to moderators). Admin console role dropdowns (member-row + create-user) now list all three; `set_role` validates against the allowed set and blocks an admin from changing their own role (lockout guard). Verified in a throwaway run: all three options render, moderator delete → 303, member delete → 403.

### 2026-05-30 — Admin console: user counts, Joined column, re-enable

Built out the admin console (`/admin`, admin-only) for managing users. Added a counts strip (Total / Pending / Active / Disabled), a **Joined** date column in the members table, and — fixing a real gap — an **Enable** action so a disabled user can be brought back (previously `disable` was one-way in the UI; the Enable button reuses the approve endpoint, which sets status back to APPROVED). The pending-approval queue (google mode) and role/disable controls are unchanged. Verified end-to-end in a throwaway password-mode run: login → create users → `/admin` 200 with all new elements → disable shows Enable + "disabled" status → re-enable clears it.

### 2026-05-30 — Branding finalize, login redesign, /auth/google flow, faster restarts

- **Branding:** dropped the placeholder "TST" and "trend & swing" everywhere — browser-tab titles now "… · TradeHunter", header/landing taglines now "trade collaboration" / "Collaborative trade research" (the platform isn't limited to one methodology).
- **Login redesign:** `login.html` is now a polished centered card (logo, heading, labeled inputs, styled error) for both password and Google modes.
- **`/auth/google` flow:** split "render the login page" from "start Google OAuth". `GET /login` now always renders the card (in google mode it shows a *Sign in with Google* button → `GET /auth/google` → OAuth redirect), instead of auto-redirecting. Better UX and lets the login card render in google mode.
- **`run_app.ps1` faster restarts:** install deps only when the venv is new or `requirements.txt` changed (SHA-256 hash check in `.venv\.reqhash`), instead of reinstalling on every launch. A cold reinstall at boot was delaying uvicorn by minutes; now the app comes back in seconds after a reboot/restart. Also dropped the cosmetic `pip install --upgrade pip` step.

### 2026-05-30 — Branding: TradeHunter logo + themed background

Added `app/static/logo.svg` — a vector mark (emerald crosshair + rising trend arrow = "hunt the trade"), wired into the header (mark + "TradeHunter · trend & swing" wordmark), the landing-page hero, and the favicon. Rebranded the site from the placeholder "TST" to **TradeHunter** throughout. Added a site-wide themed background in `base.html` (a `<style>` block): an emerald radial glow top-center + a faint cyan glow, a subtle chart-style grid, and a vertical depth gradient; plus a sticky translucent blurred header. (A candlestick-chart graphic overlay was trialed and reverted per user preference — kept the glow/grid only.) Pure CSS/SVG, no images or extra requests.

### 2026-05-30 — Access via Cloudflare Tunnel (public URL); auto-deploy loop

Collaborators won't install a VPN client, so the access model changed from Hamachi to a **public URL via Cloudflare Tunnel** on Hermes. `cloudflared` runs alongside uvicorn and dials out to Cloudflare (no inbound ports, no router changes), giving a free auto-HTTPS URL that proxies to `localhost:8000`. Auth stays password-mode; `TST_HTTPS_ONLY=1`. Added the auto-deploy loop: `deploy/update.ps1` (`git pull --ff-only` + restart the service — explicit restart, since `--reload` proved unreliable on synced drives during dev) and `deploy/setup_hermes_autopull_task.ps1` (polls every 5 min; webhook can't reach a tunnelled private box). Added `deploy/cloudflared-config.example.yml`. `run_app.ps1` now prefers `py -3.12`; the web-app task binds `127.0.0.1` (cloudflared reaches it locally — the app isn't directly exposed). `DEPLOY.md` rewritten around the Hermes + Cloudflare Tunnel runbook; DESIGN.md networking decision updated; root `.gitignore` ignores per-PC `.claude/launch.json`. All deploy scripts parse-clean.

### 2026-05-30 — Live preview verified + feedback board + two blocking-bug fixes

Stood up a real local preview (uvicorn on a 3.12 venv outside Dropbox) and verified the app end-to-end — which caught two bugs that compile checks missed: (1) the installed Starlette requires `TemplateResponse(request, name, context)` — the old `(name, context)` calls 500'd every page; fixed across all routes; (2) the app never loaded `app/.env` (config read `os.environ` but nothing populated it) — added `python-dotenv` loading (a real deployment fix). Then built the **Feedback board** (`/feedback`, `Feedback` model + route + template + nav link): any approved member posts a comment (optional topic + body), shown newest-first with author + UTC timestamp — the "collaborators comment on the development as it goes" surface. Verified live: login → post → thread renders. Also confirmed `--reload` does NOT fire on the Dropbox drive (informed the deploy loop's pull-and-restart design).

### 2026-05-30 — Status monitoring: `/status` endpoint + `status_check.ps1`

Added a way to watch the deployment "along the way." New unauthenticated `GET /status` returns non-sensitive operational state — `status`, `version`, `auth_mode`, `db_ok` (a `SELECT 1` connectivity probe), `uptime_seconds` (monotonic since process start). New `deploy/status_check.ps1` polls `/status` and the `TST-Dashboard-Web` scheduled-task state, printing `[UP]/[DOWN]` + a `healthy/problem` result (exit 0/1). Runnable on the server (localhost) or from the laptop when both machines share the LAN or the Hamachi VPN (`-Target http://<server-hamachi-ip>:8000`) — which also lets Claude check status on demand from the laptop once the laptop joins the VPN. `main.py` byte-compiles clean; the script parses clean.

### 2026-05-30 — Path B: VPN deploy + mode-switchable auth (password active)

User chose **Path B** — host on the server, members reach it over a **Hamachi VPN** (`http://<server-hamachi-ip>:8000`), no public internet / domain / TLS (the VPN tunnel is already encrypted; the VPN membership is the access gate). This collided with the prior Google-only auth (Google rejects bare/private IPs as OAuth redirect URIs), so auth is now **mode-switchable via `TST_AUTH_MODE`**: `password` (active — admin creates accounts, PBKDF2-hashed, approved on creation) or `google` (Path A, fully built and parked for when a domain+TLS exist). Changes: `config.py` adds `auth_mode` + re-adds `admin_password`; `models.User` re-adds nullable `password_hash` alongside `google_sub`; `security.py` re-adds PBKDF2 hash/verify; `routes/auth.py` branches on mode (Authlib lazy-imported so password mode needs no OAuth dep); `routes/admin.py` shows a create-user form (password) or the pending queue (google); `main.py` seeds the admin in password mode; `login.html`/`admin.html` branch on mode. Added the **deploy kit**: `deploy/run_app.ps1`, `deploy/setup_hermes_webapp_task.ps1` (both parse-clean), and a `DEPLOY.md` Path-B runbook (incl. firewall lock to the Hamachi subnet + the Path-A upgrade notes). All `app/*.py` byte-compile clean; config logic verified (defaults to password, switches to google, domain gate case-insensitive). DESIGN.md auth + networking items updated.

### 2026-05-30 — Auth refactor: Google OAuth (OIDC) + admin approval

Replaced the placeholder password/invite-only auth with **Google sign-in + admin approval** (user decision). Google authenticates (no passwords stored anywhere); a first-time user is created `status=pending` and is blocked from member areas (`require_user` enforces approved + not-disabled) until an admin approves them on the new **pending queue** in the admin page. `TST_ADMIN_EMAIL` is auto-promoted to admin+approved on first sign-in (bootstrap); optional `TST_ALLOWED_EMAIL_DOMAINS` restricts who can even create a pending request. Changes: `models.User` swapped `password_hash`/`is_active` → `google_sub`/`picture`/`status`(pending|approved|disabled)/`approved_at`; `security.py` dropped all password code; `routes/auth.py` now does `/login → Google → /auth/callback` via Authlib; `routes/admin.py` gained approve/disable/role actions (replacing manual user creation); new `templates/pending.html` + Google-button login + admin queue; `main.py` dropped the password bootstrap and warns if Google creds are unset. New deps: `authlib`, `httpx`. Verified: all `app/*.py` byte-compile clean. Google sign-in for `openid`/`email`/`profile` is free (no CASA assessment). DESIGN.md auth item flipped `[PROVISIONAL]` → `[DECIDED]`. Setup needs a Google Cloud OAuth client (redirect `…/auth/callback`); placeholders are in `.env.example`.

### 2026-05-30 — Phase 1 scaffold: `app/` collaboration platform (FastAPI)

Stood up the platform skeleton per DESIGN.md, separate from the legacy operational `server.py` fork (which stays untouched for now). Stack chosen from the DESIGN recommendations (the user dismissed the stack questions, so these are provisional defaults, overridable): **FastAPI + SQLAlchemy + Jinja2/HTMX**, DB via `TST_DATABASE_URL` (SQLite dev → Postgres prod, no code change), **invite-only** session auth (admin seeds accounts; no public signup), role-based (`member`/`admin`). Security posture baked in from line one: admin-only control plane, and **zero order-execution in this process** — the swing-bot control endpoints are explicit stubs that relay to the trusted-side execution plane (not wired). Included a working pure-stdlib `services/black_scholes.py` (verified: call=10.4506 on the textbook inputs, put-call parity exact) and a Phase-tagged `services/resources_bridge.py` import seam to the shared `resources/`/`review/` library. All `app/*.py` byte-compile clean; web deps are per-PC and not yet installed here. Root `.gitignore` gained `*.db`/`*.sqlite3`. No trading logic yet — Phases 2-6 (MATP board, setups/collaboration, Black-Scholes UI, backtest, swing-bot wiring) build on this shell.

### 2026-05-30 — DESIGN.md: review loop is shared with collaborators

Corrected the data-visibility model. The earlier draft kept the automated review loop (Layer 5) admin-only and gave collaborators only study-level data. Per user direction, the **review loop is shared with collaborators** — it's the feedback core of the collaboration (members co-develop the swing setups, so they see how those setups performed and what the review proposes). The "two tiers" split collapses to one shared analytics surface with a single hard carve-out: **broker credentials + the live order-execution session stay trusted-side, never exposed**. Added an [OPEN] presentation choice — whether to show absolute dollar figures or normalised metrics (R-multiples, win-rate %) — defaulting to normalised. Updated §5, §6.2, §8 phase 5, and §10 accordingly.

### 2026-05-29 — Added DESIGN.md product blueprint

Captured the agreed vision for `dashboard_tst` as a **product** (not just an observer fork): TradeHunter's trend & swing methodology surfaced as a members-only, internet-facing collaboration platform. The blueprint records the roof model (TradeHunter = umbrella + shared `resources/`; two products diverging in methodology/UI/exposure), the user funnel (Finviz → MATP/MBP quarterly → pattern study → collaborate on entry/SL/PT → Black-Scholes option win-rate → parquet backtest), a dedicated trend-swing bot with its own family/gating/clientId/state that reuses the shared journal (Layer 4) + review (Layer 5) for journaling/review/self-improvement, the two-review-loops + data-sensitivity tiers (live P&L = admin-only; collaborators see study data), and the hard security split for public hosting on the R720 (admin-only control plane vs trusted-side execution plane, TLS reverse proxy, isolation from the trading Vault). Several decisions remain **[OPEN]** in the doc (host isolation, web stack, auth model, swing family name, clientId, Black-Scholes definition + options data source, backtest success definition). No code yet — this is the blueprint to design against.

### 2026-05-29 — Created as independent copy of dashboard_intraday/ on port 8001

Forked `dashboard_intraday/` (server.py + web/index.html + launchers +
setup_launcher.py). Surgical changes from the copy:
- `server.py`: `PORT 8000 → 8001`; sys.path bootstrap `dashboard_intraday
  → dashboard_tst`; docstring + WEB_DIR comment rebranded; FastAPI
  `title` → "dashboard_tst (trend & swing)"; **`_auto_start_loop`
  removed from lifespan** so it never spawns the orchestrator (only the
  intraday dashboard does).
- `web/index.html`: `<title>` + `<h1>` rebranded to TST. API URLs are
  relative so no port edits needed in the frontend.
- `.bat` launchers: port 8000 → 8001, headers rebranded.
- `setup_launcher.py`: shortcut names → "TST Dashboard" / "TST Dashboard
  (stop)"; folder paths → `dashboard_tst/`.
- Did NOT copy `tray_status.py` (it's an ingest-pipeline heartbeat tray,
  not dashboard-specific; the single copy in `dashboard_intraday/`
  serves both).
