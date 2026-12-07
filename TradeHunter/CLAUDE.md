# TradeHunter — strict rules + cross-PC workflow

**Read this first. This file is the ONLY portable source of truth.**

Memory files at `~/.claude/projects/.../memory/` are LOCAL to whichever
PC built them — they do NOT sync via Dropbox. **CLAUDE.md syncs**.
Everything that must travel across the user's PCs lives here.

**Meta-rule for "remember this" requests (user rule, set 2026-05-29):**
- **EVERY time the user says "remember" / "memorise" / "don't make me
  remind you again", the memory MUST be made cross-PC** — i.e. written
  to a Dropbox-synced location, never a local-only memory file alone.
  The user works across multiple PCs and expects whatever they ask me to
  remember to be recalled on ALL of them.
- Default cross-PC home = **CLAUDE.md** (this file): it both syncs via
  Dropbox AND is auto-loaded into context at every session start, so it
  guarantees recall on any PC. Use a folder README (also synced) for
  project-doc-shaped detail, but always leave at least a pointer here so
  it's auto-recalled.
- A local per-PC memory file is allowed only as an *additional*
  convenience copy on the current PC — never as the sole store. If the
  two drift, CLAUDE.md wins.
- If unsure where something belongs — assume cross-PC, write here.

## Cross-PC sync workflow (critical)

The user works on multiple PCs. The `TradeHunter/` folder syncs via
Dropbox. Workflow:

  - On PC A: start session pointing at TradeHunter/, work, **commit
    + push** before leaving.
  - Dropbox propagates the folder (source + state) to PC B.
  - On PC B: start session pointing at the same folder, pull, continue.

**Your responsibilities every session:**

1. **At session start**, before any code work:
   - **`git pull --ff-only` first** — user rule 2026-05-27: *"whenever
     i develop in this laptop, always gitpull here so that the changes
     are automatically made to this laptop"*. The other PC (Hermes)
     may have pushed commits via RDP between laptop sessions (config
     tweaks, IBC bundle edits, hot-fix patches). Skipping the pull
     risks immediate merge conflicts on the first laptop commit. The
     `--ff-only` flag aborts cleanly if a non-trivial merge would be
     needed, so this can never silently create a mess. If the pull
     finds a divergent history, stop and surface that to the user
     before any code work.
   - `git status` to confirm the working tree is clean.
   - `git log --oneline -5` to confirm the most recent commit matches
     what the user expects.
   - If there are uncommitted local changes that look like leftovers
     from another PC, surface them before doing anything else.
   - Verify per-machine tools (Python, pip, ib_insync etc.) are usable
     with a one-line import probe IF the user is starting trade work.

2. **Before the user signs off** (proactively remind them):
   - Run the smoke check: `py execution/orchestrator.py --dry-run
     --fake-now 09:36` ends without an exception.
   - `git status` shows no unintended changes.
   - **Commit + push** any code/doc changes — the next PC won't see
     them otherwise.
   - If config.json or any .env was edited, remind: "config.json is
     gitignored; that edit lives ONLY on this PC. Mirror it on your
     other PC manually, or move the change into config.example.json
     so it travels with the repo."

3. **During a session** (auto-commit rule — user, set 2026-08-13:
   *"always commit and push no need to ask"*):
   - **Auto-commit + push after completing a piece of work.** Once a change
     is done and verified, run the full sequence yourself —
     smoke/verify → `git status` → stage the files you changed → `git commit`
     → `git push` — WITHOUT waiting for the user to say "commit". This
     REVERSES the old "never auto-commit" rule.
   - Stage only the files you actually changed (never blanket `git add -A`;
     the working tree carries untracked cruft — `*.tmp.*`, loose `.jpg`s —
     that must NOT be committed).
   - Still confirm the working tree state before staging, and still update
     the relevant folder README changelog in the same commit.
   - config.json / .env edits are gitignored — remind the user those live
     only on this PC (mirror manually or move to `*.example.json`).

Trigger phrases that activate session-start handoff verification:
  "i continue here", "continue from where we left off", "sync the
  branch", "what's the state", "where did we leave off".

Trigger phrases that activate sign-off prompting:
  "i'm done for today", "ending session", "signing off", "wrap up",
  "going to bed", "see you tomorrow", "switching PCs".

## Per-folder README convention (read carefully)

**Every folder under TradeHunter/ has its own README.md.** Each README has:

1. A one-line role description (what is this folder for?)
2. A "Contents" section listing the files with one-liners
3. A "Changelog" section — folder-scoped history, dated entries

**Every code change must update the relevant folder's README changelog section** as part of the same commit. Treat the README as documentation promoted to first-class source.

**Folder-scoped only.** A README's Changelog records ONLY changes that happened TO files in that folder. If a single piece of work touches multiple folders, EACH folder's README gets its own entry written from THAT folder's perspective:

- File moved from A to B: A's README says "Removed X (moved to B)"; B's README says "Added X (moved from A)".
- A feature that touches `journal/writer.py` AND `execution/orchestrator.py`: journal/README writes about writer.py; execution/README writes about orchestrator.py.
- Never write a single sprawling entry in one README about changes that span multiple folders.

When you edit anything in `<folder>/`:
- Add a dated entry to `<folder>/README.md` → Changelog explaining what changed and **why**.
- Cross-reference SKILL.md only if the change is large enough to warrant a SKILL.md changelog bump too.

Setup folders (`strategy/<FAMILY>/<setup_name>/`) merge their per-strategy versioning into the same README — they don't carry a separate `changelog.md`. The setup README's Changelog section **is** the version history that journal events reference via `__version__`.

The folders that should have a README: `resources/`, `strategy/`, `strategy/<FAMILY>/`, `strategy/<FAMILY>/<setup>/`, `execution/`, `journal/`, `review/`, `data/`, `dashboard_intraday/`, `dashboard_tst/`, `scripts/`. Skip `ibc/`, `state/`, `__pycache__/`.

The TradeHunter/ root uses SKILL.md (skill manifest) + this CLAUDE.md instead of a README.

## Architecture (9 top-level folders)

Every change must map cleanly to one of these:

| Folder | Role | What lives here |
|---|---|---|
| `resources/` | Layer 1 — data sources | IBKR adapter, yfinance float/news, pattern primitives, ticker profiles, `bars_store.py` (parquet read/write), vendored TradingView MCP. Stateless. |
| `strategy/` | Layer 2 — analysis | Per-family subfolders (`GUNS/`, future `ORB/`, ...). Each strategy is its own folder with `impl.py` + `__init__.py` + `changelog.md`. |
| `execution/` | Layer 3 — Alpaca | Submits, manages positions with strategy-aware exit policies. |
| `journal/` | Layer 4 — logs | `writer.py` (decisions), `events.py` (event stream). Writes JSONL to `data/journal/`. |
| `review/` | Layer 5 — self-improvement | Reads `data/journal/`, proposes strategy edits with version bumps. Writes snapshots to `data/review/`. |
| `data/` | **the cream — accumulated artifacts** | Historical bars (`data/price_history/{1min,5min,15min,daily}/<SYM>.parquet`), decision journals (`data/journal/journal_<date>.jsonl`), review snapshots (`data/review/`), pattern fixtures (`data/fixtures/`). Bars are gitignored (bulk binary, regeneratable, Dropbox-synced); journals + review + fixtures are **committed**. |
| `dashboard_intraday/` | operational UI (intraday) | `server.py` (port 8000) + `web/index.html` + the `*.bat` launchers + `setup_launcher.py`. Real-time observer + ON/OFF + ARM control for the intraday bot (DITP / GUNS). Renamed from `dashboard/` on 2026-05-29. |
| `dashboard_tst/` | operational UI (trend & swing) | `server.py` (port 8001) + `web/index.html` + launchers. Independent copy of the intraday dashboard, repurposed for trend & swing trading (trend-state classifier + future swing setups). Runs as a separate process alongside the intraday dashboard. Added 2026-05-29. |
| `scripts/` | operational glue | `_common.py` (config + env + ET clock + data dispatch), `_gating.py`, `setup_*.py`. |

**`data/` vs `state/`** — `state/` is *session-ephemeral* (flags, today's
watchlist, caches, today's fills/equity snapshots; mostly gitignored,
regenerated every session). `data/` is the *long-term memory* — decision
journals, ingested historical bars, review reports, test fixtures. If
the bot's "self-improvement loop" needs to read it weeks later, it lives
in `data/`. If it's just session bookkeeping that the next run can
rebuild, it lives in `state/`.

## Bars storage = Parquet (locked decision)

**SCOPE RULE — Parquet is for BACKTESTING ONLY (user, set 2026-05-31,
"remember remember this").** The stored Parquet bars exist solely for
**backtesting / offline historical analysis** (`review/backtest.py` and
similar batch jobs). They are **NOT** the data source for any live or
operational UI. In particular, the `dashboard_tst` MATP **price chart fetches
prices LIVE** (Yahoo via `httpx`; `yfinance` is the other approved live
source) — never from `bars_store`/parquet. Do **not** wire live UI/chart
features to the parquet store; reserve parquet reads for backtests and batch
analysis. If a live feature needs prices, fetch them live.

**CARVE-OUT — offline analysis/training UIs MAY read parquet (user, set
2026-06-15).** The rule above forbids parquet for *live/operational* UIs. It does
**not** forbid parquet for **offline historical-analysis / training** UIs, which
are the same "backtesting / offline" purpose parquet exists for — just surfaced in
a browser instead of a batch script. Concretely: the **Pattern Trainer** page
(`dashboard_tst` `/patterns`) loads its chart **from parquet** (daily/3m/1m via
`bars_store`) on purpose — you teach patterns on stored history, and the
pattern-finder scans stored history. That is allowed. The line stays bright:
- **Live/operational views** (anything reflecting *now* — the MATP price chart,
  live quotes, an intraday tape) → **fetch live** (Yahoo/yfinance). Never parquet.
- **Offline analysis/training views** (Pattern Trainer, future backtest viewers /
  replay tools) → **parquet is the correct source**. Don't force these to live
  feeds (live sources cap intraday history at 7–60d, which would cripple training
  on older charts).
If unsure which a new feature is: does it show/act on *the present*? → live. Does
it study *stored history*? → parquet.

**Historical OHLCV bars are stored as Parquet, full stop.** Don't
re-evaluate CSV / JSONL / SQLite / DuckDB / W&B / MLflow as alternatives
— that conversation already happened, Parquet won. Reasons:

- ~10× smaller than CSV / JSONL, columnar, native to pandas + DuckDB,
  no server to run.
- Immutable once written (past months never change) → safe under
  Dropbox sync (no concurrent-write hazard like SQLite has).
- Append-friendly: a new symbol-month is a new file; old files never
  rewritten.

Read/write happens **only** through `resources/bars_store.py`. Strategy
code, `patterns.py`, `ticker_profile.py`, future `review/backtest.py`
all go through that module so the parquet detail stays in one place.
Bar dict shape is `{t, o, h, l, c, v}` everywhere — the same shape
`patterns.py` consumes.

Layout (one file per symbol per timeframe):

```
data/price_history/1min/<SYM>.parquet      full history per symbol
data/price_history/5min/<SYM>.parquet
data/price_history/15min/<SYM>.parquet
data/price_history/daily/<SYM>.parquet
```

**One-file-per-symbol tradeoff**: Parquet files are immutable, so
"appending" a new bar means read + concat + rewrite the whole file.
At ~3-5 MB per symbol-year that's ~50ms per write — fine. Only revisit
(go back to month-partitioning) if we ever ingest tick-level data or
push past ~10 years × 100+ symbols. The simplicity of `AAPL.parquet IS
AAPL's full history` is worth the rewrite cost at our scale.

`pyarrow` is in `requirements.txt`. It's lazy-imported inside
`bars_store.py` so modules that don't touch bars never pay the import
cost; only the actual read/write functions trigger it.

**First-run bulk seed** (`resources/yfinance_history.py` + `resources/sp500.py`):
- yfinance is the right tool for the INITIAL bulk seed because IBKR's
  60-per-600s pacing cap makes a 500-symbol fetch take ~9 hours.
  yfinance does it in ~93 seconds for 2 years of daily.
- Yahoo lookback caps per interval: **1min = 7d, 5min = 60d,
  15min = 60d, daily = unlimited**. Intraday pulls include pre-market +
  after-hours (`prepost=True`) so GUNS strategies have the data.
- `py resources/yfinance_history.py seed-sp500 --years 2`
  → 503 symbols × ~500 daily bars × Parquet = **~12 MB on disk**.
- Add `--include-5min --include-15min` for 60 days of intraday at
  those timeframes (each ~2-3 min, ~150 MB combined).
- Add `--include-1min` for 7 days of 1-min (~1-2 min, ~250 MB).
- `--include-all-intraday` is the shortcut for all three.
- `sp500.py` scrapes Wikipedia (`List_of_S%26P_500_companies`),
  7-day cache. The ingest auto-maps share classes (BRK.B <-> BRK-B).
- Resume-by-default: re-running `seed-sp500` only fetches symbols that
  aren't already in `bars_store`. `--force` overrides.

**Ongoing ingest pipeline** (`resources/ibkr_history.py`):
- Pulls OHLCV from IB Gateway / TWS via `ib_insync`, writes through
  `bars_store.write_bars()`. Two flows: SEED (one-shot bulk lookback)
  and UPDATE (incremental, only bars after the last stored timestamp).
- Pacing: 7s between requests by default (under IB's 60-per-600s cap).
- Universe = symbols seen in `data/journal/` last 30d + today's GUNS
  watchlist + `cfg.history_universe` manual additions.
- **Auto-runs post-EOD** when `cfg.eod_history_ingest=true` (default).
  After the 15:58 close-all sweep, the orchestrator updates today's
  universe so tomorrow's review/backtest sees fresh bars without
  manual action. Soft-fail by design — bot success doesn't depend on
  IBKR being up. User can always rerun manually:
  `py resources/ibkr_history.py update --universe`.
- One-shot seed for a fresh PC: `py resources/ibkr_history.py ingest
  NVDA MSFT TSLA --timeframes 1min,daily --days 60`.
- clientId 83 (non-collision with: 71 live bot, 80 observer, 82 GUNS
  scanner, 98 probe, 99 dashboard).

## Self-contained portability

**Every dependency lives inside TradeHunter/.** NO sibling-folder
reads (no `../alpaca-trader-paper/.env`, no `../MATP/.env`).

Credential resolution order (in `scripts/_common.py::_vault_root()` + `_env_lookup()`):

1. `$INTRADAY_ENV_DIR/<vendor>.env` — manual override via environment variable
2. `TradeHunter/.env` — in-folder fallback
3. `cfg["vault_dir"]/<vendor>.env` — per-PC absolute path from config.json (added 2026-05-24)
4. `<auto-discovered VAULT/Claude Credential>/<vendor>.env` — walk up from SKILL_DIR (back-compat)

The `cfg["vault_dir"]` setting (added 2026-05-24) mirrors `cfg["data_root"]` — per-PC absolute path supporting Resilio-synced credentials. Current usage:
- Laptop: `vault_dir = "D:\\HermesSync\\Vault"` (Resilio root)
- Hermes: `vault_dir = "C:\\HermesSync\\Vault"` (Resilio peer)

This lets credentials sync peer-to-peer via Resilio (encrypted LAN) instead of via Dropbox cloud, mirroring the data-folder architecture. Both files (`alpaca.env`, `intraday-premarket.env`) are tiny so the bandwidth concern was minor; the real motivation was removing the Dropbox dependency on Hermes (device-limit constraints) while keeping cross-PC credential availability.

`ibkr_secrets_path` is configured SEPARATELY because IBC (the IBKR Gateway controller) reads it as a direct file path, not via the bot's `_env_lookup()` mechanism. Set it to wherever your IBC creds file lives — typically alongside the bot's other secrets in HermesSync/Vault/.

On a new PC: clone the repo (or sync via Dropbox if device slots permit), connect to Resilio share, set `cfg["vault_dir"]` + `cfg["data_root"]` to local Resilio paths. Done.

## Per-strategy gating (two independent live flags)

Each strategy has TWO independent filesystem flags in
`scripts/_gating.py`:

  - `state/enabled_<name>.flag` — **ON/OFF** (does the pipeline run?)
  - `state/armed_<name>.flag` — **ARM** (do plans submit?)

Three states:
- **OFF** — nothing runs; one `strategy_off_skipped` journal entry per scheduled fire
- **ON + DISARMED** — full pipeline + journal, no orders (paper-eval)
- **ON + ARMED** — full pipeline AND orders submit

`is_enabled()` is checked at TOP of `_fire_strategy_entries` (cheap skip). `is_armed()` is checked at the submit site (toggling takes effect on next entry). `--dry-run` CLI flag overrides ARM globally.

`cfg.strategies.<name>.enabled` is a FIRST-RUN seed only.

## Normalized strategy parameters (Option A — ticker-relative thresholds)

**No absolute dollar / share / percent thresholds in strategy code.** Every numeric threshold must be ticker-relative — ATR multiples, volume z-scores, R-multiples — so the same code adapts to NVDA's $4 ATR and HIMS's $1.50 ATR without hand-tuning.

| Forbidden | Required |
|---|---|
| "Stop 1% below entry" | "Stop 0.3 × ATR below entry" |
| "Volume > 3M shares" | "Volume > 2σ above this ticker's typical 1-min volume" |
| "Gap > 2%" | "Gap > 0.7 × ATR%" |
| "Target = +$3" | "Target = entry + N × R (R = stop distance)" |
| "Reject if extended > $5" | "Reject if extended > 0.5 × ATR past trigger" |

Per-ticker behavioral baselines live in a cached JSON profile per ticker (e.g. `strategy/<FAMILY>/profiles/<TICKER>.json`) refreshed pre-market daily. Fields the brain reads: `atr_14d`, `atr_pct`, `avg_minute_vol_rth`, `minute_vol_stddev`, `premkt_range_avg`, `prev_close`, `daily_trend`.

**Two-profile convention (set 2026-06-06):** per-ticker profiles are **two separate products by trading style**, not one — because intraday and swing/trend care about different timeframes, lookback windows, cadences, fields, and consumers:
- **Intraday** → `resources/ticker_profile.py` → `data/ticker_profile/<T>.json` — 3/5min + daily, recency window, **nightly** regen, consumed by GUNS/DITP + `dashboard_intraday`.
- **Swing/Trend** → `resources/swing_profile.py` → `data/swing_profile/<T>.json` — daily 2yr + weekly resample, long lookback, **weekly** regen + earnings-driven, consumed by MATP / swing setups + `dashboard_tst`. Reuses MATP's `classify_trend` rule so trend states agree.

Don't merge them into one file; keep the cadences/consumers separate.

Violation = strategy works on the ticker it was tuned for, fails everywhere else. This is the trap that kills most retail intraday systems.

Per-ticker performance tracking still happens — the journal accumulates per-ticker stats (win-rate, avg R, total R) so the user can prune low-edge names from each strategy's whitelist over time. Normalization removes hand-tuning, it does NOT guarantee universal applicability.

## Strategy reference docs convention (`strategies-reference/`)

When the user shares a new trading strategy (PDF / video / chat):

1. **Save the reference doc** as `strategies-reference/<NAME>.md` at the worktree root (the parent of `TradeHunter/`, since multiple skills could reference the same doc). Use the framework's canonical name (`DITP.md`, `GUNS.md`) — not `dynamic_intraday_trading.md`.
2. **Structure consistently** so every framework doc is navigable the same way:
   - Source attribution (path / URL / who taught it)
   - Methodology type (mechanical / discretionary / hybrid)
   - Top-level rules
   - Pattern / setup catalog
   - Key level hierarchy
   - Entry / exit rules per pattern
   - Stock screening criteria
   - Catalyst guidance
   - Risk + sizing
   - What's DISCRETIONARY (resists mechanization)
   - Implementation status table
   - Glossary of framework-specific jargon
3. **Strategy code MUST cite the source doc** in its `impl.py` top docstring: `"""Source: strategies-reference/GUNS.md, Setup 1"""`.
4. **Never blend rules** from multiple frameworks into one strategy file. Hybrids must explicitly cite both sources and annotate each rule's origin.

Why: trading frameworks reuse overlapping terminology with different meanings ("rebound on EMA20" means different things in different methods). Strict separation prevents cross-contamination under time pressure.

## Per-strategy versioning

Every `strategy/<family>/<name>/impl.py` declares `__version__`. Every rule edit bumps the version and adds a `changelog.md` entry. Journal events carry the version so post-trade analytics can attribute outcomes.

Bump rules: **MAJOR** = plan-dict shape change. **MINOR** = new gating filter or condition. **PATCH** = retuning, bug fixes.

## Per-family scanner

NO shared/continuous scanner. Each strategy family has its own pre-market scanner CLI that writes its own watchlist file:

- `strategy/GUNS/scanner.py` → `state/watchlist_guns_<date>.txt`
- (future) `strategy/ORB/scanner.py` → `state/watchlist_orb_<date>.txt`

## Strict risk rules (orchestrator startup gate)

```
- risk_per_trade_pct ≤ 1% of NLV     (global, never override)
- max_position_pct  = 10% of NLV     (global notional cap)
- At least one strategy WIRED        (config block + importable module)
- Each wired strategy: take_profit_R > 0 and max_concurrent > 0
```

All-OFF runtime state is allowed — bot starts, journals `strategy_off_skipped` per scheduled fire.

## When adding a new strategy

User teaches strategies one at a time. When that happens:

1. Save the doc as `strategies-reference/<NAME>.md`.
2. If new family: `mkdir strategy/<FAMILY>/`, add `_helpers.py`, add `scanner.py` if the family needs a universe builder.
3. `mkdir strategy/<FAMILY>/<setup_name>/` with:
   - `__init__.py`: `from .impl import build, __version__`
   - `impl.py`: `__version__ = "1.0.0"`, `build(cfg)`, `evaluate`, `pick_universe`, `fetch_bars`
   - `changelog.md`: seed with v1.0.0 entry
4. Add the leaf name to `KNOWN_STRATEGIES` in `strategy/__init__.py` AND add the dotted-path mapping to `_STRATEGY_IMPORT_PATHS`.
5. Add a config block under `cfg.strategies.<name>`.
6. Ask the user: **which RESOURCES** does this need? **Which EXIT POLICY**? **What SHORTLIST CONVICTION** should be journaled?
7. Smoke-test before declaring done.
8. **Verify dashboard visibility** per the "Dashboard visibility rule" above. The family tab auto-appears once journal events flow, but check: (a) is there a watchlist-style view needed if the strategy produces a scanner output, (b) does the Gating drawer show the new strategy's ON/ARM controls, (c) is there any state the user needs to see that isn't yet visible. Add UI in the same turn if needed.

## When asked to change an existing strategy

Bump `__version__`. Add a `changelog.md` entry explaining what changed and **why**. Commit the changelog edit alongside the rule edit.

## User context (relevant to bot behavior + scheduling)

The user is a self-directed intraday US-equities trader operating from **Malaysia (UTC+8)**. The bot runs against US market hours; the user typically works on the system during Malaysia daytime and live trading happens in their evening.

**Time-zone arithmetic** (anchor schedules to these):
- US market open (09:30 ET) = **21:30 MYT** during US EDT (Mar–Nov) / **22:30 MYT** during US EST (Nov–Mar).
- The bot's auto-start (08:30 ET, T-60 BMO) = **20:30 MYT** EDT / **21:30 MYT** EST.
- EOD close (15:58 ET) = **03:58 MYT** EDT / **04:58 MYT** EST — the user is usually asleep.
- DST transitions shift the entire schedule by 1 hour twice a year; call this out when proposing schedules.

**Traps the user has flagged as hard exclusions** (already enforced by the GUNS scanner; replicate for any new family):
- **M&A names** are dropped from intraday lists — an announced deal anchors price, no R:R left.
- **Post-extended gappers (>4–5%)** are usually consumed catalysts where profit-taking dominates. Penalize, don't favor.
- **Convertible-note offerings / secondaries / dilution events** drift to the offering reference price all morning. Drop.

**Workflow preferences:**
- Prefers ritualized, twice-daily confirmation patterns over single-shot analysis.
- Delivers alerts to himself via Telegram (creds resolved via VAULT lookup, see above).
- Uses TradingView Desktop with paid sub for chart analysis alongside the bot.
- Auto-commit + push after completing work — no need to ask (user, 2026-08-13). See the session-workflow auto-commit rule above.

## Vendored MCP servers and tools

**The day-one rule wins**: every dependency, including MCP servers, lives **inside `TradeHunter/`**. No "I'll put it in `~/mcp-servers/` because it's a dev tool" exceptions — that breaks the cross-PC sync invariant and the user has rejected it explicitly.

### TradingView MCP — `resources/tradingview-mcp/`

Vendored from https://github.com/tradesdontlie/tradingview-mcp. Original `.git` stripped; current upstream commit recorded in `resources/tradingview-mcp/_UPSTREAM.md`. Updates are manual re-vendoring (see that file for the procedure).

**Purpose**: AI-assisted TradingView Desktop chart access via Chrome DevTools Protocol. Lets me read chart state, navigate symbols/timeframes, draw levels, manage alerts, run Pine Script, stream tick data — all from the user's locally running TradingView Desktop, which they pay for separately.

**Requires**: TradingView Desktop launched with `--remote-debugging-port=9222`. The MCP has a `tv_launch` tool that auto-relaunches with the flag.

### Per-PC install steps (after fresh Dropbox sync)

```bash
cd TradeHunter/resources/tradingview-mcp
npm install
```

`node_modules/` and `package-lock.json` are gitignored — per-OS, per-PC.

Then register the MCP with Claude Code by writing `%USERPROFILE%\.claude\.mcp.json` (per-PC paths — Dropbox path differs by drive letter):

```json
{
  "mcpServers": {
    "tradingview": {
      "command": "node",
      "args": ["<dropbox root>\\Claude\\claude-skills\\trading-skills\\TradeHunter\\resources\\tradingview-mcp\\src\\server.js"]
    }
  }
}
```

Restart Claude Code → `mcp__tradingview__*` tools become available.

## Tray-sync rule (HARD RULE — set 2026-06-03)

**The Hermes tray icon (`dashboard_intraday/tray_status.py`) is the user's at-a-glance health signal, and it MUST stay in sync with the code. Whenever any code change alters observable runtime state — ingest behaviour, the deep-check/integrity result, Gateway lifecycle, the supervisor's phase, etc. — the SAME change MUST also update the tray so the icon/tooltip/detail-window reflects it. Updating the tray is part of "done", never a follow-up.**

The user set this on 2026-06-03: *"i need the tray icon to actually update the deep checking result. when we update any code, the tray icon must also be updated, remember this."*

Concretely:
- The tray must surface the **latest deep-check result** (clean vs issues + when), not just ingest progress. A clean integrity audit shows healthy; any corruption / `flagged files > 0` / schema problem must be visible (distinct colour/badge + tooltip + detail line).
- New runtime signals (supervisor phase RUN/BLACKOUT, Gateway up/down, last top-up session, deadline aborts) should be added to the tray as they're introduced.
- This is the **tray analogue of the Dashboard-visibility rule below** — same spirit (don't leave observable state CLI-only), different surface (the Hermes system-tray icon, which is what's actually watched on the autonomous box).
- The canonical tray lives in the current copy (`C:\trading-skills\TradeHunter\dashboard_intraday\tray_status.py`); the `IntradayBot-Tray` task must point there (not the legacy `C:\ClaudeSkills\…\intraday-bot` copy) for tray edits to take effect.

## Dashboard visibility rule (HARD RULE — set 2026-05-23)

**Anything with observable runtime state that the user might want to watch MUST be surfaced in the dashboard before the feature is considered complete.** The bot is operated through the dashboard — if a new piece of work only lives at the CLI, the user can't see it, can't trust it, can't act on it without context-switching.

The user explicitly asked for this rule on 2026-05-23: *"after you have build anything which ought to be reflected in the dashboard please do so so that is can be visualized. make it a rule and memorise it"*.

### What qualifies as needing dashboard reflection

| Category | Examples | Dashboard surface required |
|---|---|---|
| **New strategy / setup** | OS Breakout, DITP P2, GUNS Setup 1 | Auto: family-tab in Strategy Analysis panel (driven by journal events) + Gating drawer (driven by `/bot/status`) |
| **New scanner / watchlist producer** | `strategy/OS/scanner.py`, `strategy/DITP/scanner.py` | Watchlist view in the strategy panel's family tab, OR per-symbol decision rows |
| **New data source / ingest** | `resources/sp_smallcap600.py`, ibkr 1m ingest | Health pill (`/data/health`) + audit trail via `data/ingest_log.jsonl` |
| **New scoring / ranking dimension** | DITP universes filter, tier/score columns | Inline UI control in the relevant tab (filter pills, columns in the table) |
| **New integration** | TradingView chart, IBKR movers, future TV-Desktop CDP | Visible pill / panel / drawer reflecting connection state + data freshness |
| **New runtime indicator** | "data fresh", "TWS connected", "scanner ran at HH:MM" | Pill in status bar, with click-through to a details modal where useful |
| **CLI-only utilities** (genuinely one-shot dev tools, no recurring state) | Migration scripts, one-off backfills, smoke tests | Exempt — no UI required |

### Definition of done

A feature isn't complete until **the user can see its state in the dashboard without dropping to the CLI**. If the dashboard work lags the backend by a turn (e.g., the backend lands first, the UI catches up next turn), the next turn MUST close the gap before moving to the next feature.

### Auto-surfaces already wired (use these by default)

- **Strategy family tabs** (Strategy Analysis panel) — auto-appear when `strategy.<name>.<event>` journal events flow. `name.split('_')[0].toUpperCase()` becomes the tab label. GUNS, DITP, OS all picked up automatically.
- **Gating drawer** (left sidebar) — auto-lists every `KNOWN_STRATEGIES` entry with ON/OFF + ARM/DISARM controls.
- **Event log + Bot log drawers** (left sidebar) — tail `state/events_<today>.jsonl` and `state/bot_<today>.log`.
- **Status-bar health pills** — IBKR, Alpaca, Bot, **Historical price data health**, gating summary, auto-start hint.

### When a new auto-surface is needed

If the existing auto-surfaces don't cover the new feature, add a dedicated UI piece in the same turn:
- New `/strategy/<family>/watchlist` endpoint + tab content (DITP pattern)
- New `/data/<thing>` endpoint + pill or drawer
- New CSS + JS that fits the console aesthetic (44px sidebar, drawers from the left, click-outside-to-close)

Server-side endpoints land in `dashboard_intraday/server.py` (intraday) or `dashboard_tst/server.py` (trend & swing); frontend renders + handlers in the corresponding `web/index.html`. Both files' READMEs get a changelog entry per the per-folder convention.

### Cost of skipping this rule

The user has explicitly stated they don't want to learn CLI commands to operate their own bot. CLI-only features quietly degrade trust in the system because they can't be observed in the daily workflow. **Skip the rule once → the user has to remember "oh, that lives in a CLI", and the cognitive overhead of running the bot grows. Don't.**

## Hermes — autonomous worker VM (Hyper-V on R720)

Set 2026-05-24 as a hard architectural decision. The user owns a Dell R720 office server running Windows Server 2019 with Hyper-V role. A dedicated VM named **Hermes** runs there for jobs that are too long to tie up the laptop.

### Division of labor

| Job | Hermes | Laptop |
|---|---|---|
| Continuous data ingest (3min / 1min / daily) | ✅ | ❌ |
| Long backtest runs (parameter sweeps, multi-day windows) | ✅ | ❌ |
| Quick backtest iterations | Either | ✅ preferred (fast feedback) |
| Strategy code editing | ❌ | ✅ |
| Dashboard during US market hours | ✅ (recommended) or laptop | Either |
| Live trading bot (when it goes live) | ✅ (future, post-v0.2.0 of any setup) | ❌ |
| TradingView Desktop chart review | ❌ | ✅ |

**Mental model:** Hermes = autonomous worker. Laptop = developer cockpit.

### Setup reference

Step-by-step install + verification lives in **`TradeHunter/HERMES_SETUP.md`** at the repo root — follow that file when standing Hermes up from a fresh Server 2019 install. Don't duplicate setup instructions in folder READMEs.

VM specs: Windows Server 2019 Standard (Desktop Experience), 16 GB static RAM, 4 vCPU, 200 GB dynamic VHDX, external switch, Gen 2, auto-start with host (60s delay), production checkpoints.

### IBKR clientId allocation (CRITICAL — don't collide)

Each component needs a unique clientId per concurrent IBKR session. The full allocation across all machines:

| ClientId | Used by | Where |
|---|---|---|
| 71 | Live trading bot | Laptop (current) → Hermes (future) |
| 80 | Observer / dashboard streamer | Laptop |
| 83 | Ingest (legacy / current laptop-based) | Laptop |
| **84** | **Ingest (production target)** | **Hermes** |
| **85** | **Hermes health-check probes** | **Hermes** |
| **86** | **Options chain feed (`dashboard_tst` Options tab)** | **wherever the web app runs** |
| **87** | **IV-history seeder (`dashboard_tst/deploy/iv_seed_ibkr.py`) when run by the Options nightly job or by hand** | **Hermes** |
| **88** | **The same seeder when the `dashboard_tst` web app starts it for a freshly added basket ticker (first-time read, v4.131)** | **Hermes** |
| 89 | Options collector (dashboard_tst/deploy/options_collector.py, TST-Options-Collector) **(retired v4.134 — the collector reads Massive now, no IBKR session; keep the number unused)** | Hermes |
| **90** | **IV cross-check snapshot (`dashboard_tst/deploy/ibkr_iv_snapshot.py`, v4.139): READ-ONLY market data (no orders, no account sync) from the user's TWS, compared with Massive on Hermes by `check_vol_surface.py --ibkr`** | **Laptop (TWS 7496)** |
| 98 | Probe / handshake test | Either |
| 99 | Dashboard probe | Laptop |

Don't reuse these. Append next available number for any new component.

### Cross-machine sync — Dropbox for code, Resilio for data (set 2026-05-24)

**Two separate sync mechanisms** for two very different kinds of data:

| Layer | Mechanism | Location | Why this mechanism |
|---|---|---|---|
| Code, READMEs, configs | **Dropbox + git** | `TradeHunter/` inside Dropbox | Small, low-conflict, want git history. Dropbox makes cross-PC reads instant. |
| Bulk data (parquets, journals, reviews, ticker profiles, ingest logs) | **Resilio Sync (P2P over LAN)** | `D:\HermesSync\MarketData\` on laptop / `C:\HermesSync\MarketData\` on Hermes | ~10GB+ and growing — too heavy for Dropbox bandwidth + cloud-storage cost. Resilio = LAN-speed P2P, no cloud middleman. Both peers writable. |

Bot code resolves the data location through `scripts._common.get_data_root()`, which reads `cfg["data_root"]` from `config.json`. Per-PC config sets the local Resilio path:

```jsonc
// Laptop config.json
"data_root": "D:\\HermesSync\\MarketData"

// Hermes config.json
"data_root": "C:\\HermesSync\\MarketData"
```

Resilio sync of `D:\HermesSync\` ↔ `C:\HermesSync\` handles the actual file transfer. Inside HermesSync, `MarketData/` is the TradeHunter's data; other projects can use sibling folders.

**Implications for code:**
- All file I/O for data uses `get_data_root() / "<subfolder>"` — never hardcoded `SKILL_DIR / "data" / ...`
- `bars_store.PRICE_HISTORY_ROOT`, `journal.writer.JOURNAL_DIR`, `review.stats.JOURNAL_DIR / REVIEW_DIR`, `ticker_profile.profile_path()`, `bars_store.INGEST_LOG_PATH`, `review.backtest` output, `scripts.wait_and_ingest` log dir — all honour the cfg override
- Default (when `data_root` is empty / not set) is `SKILL_DIR / "data"` — preserves the self-contained behaviour for any fresh PC that hasn't customised
- `state/` is unchanged — still per-PC ephemeral session bookkeeping

**Sync targets summary:**
- **Dropbox-synced** (per existing Dropbox folder): all of `TradeHunter/` EXCEPT data/. The `data/` folder is no longer Dropbox-synced (excluded via Selective Sync on every PC).
- **Resilio-synced** (peer-to-peer): the entire `HermesSync/MarketData/` tree, including `price_history/`, `journal/`, `review/`, `ticker_profile/`, `fixtures/`, `ingest_log.jsonl`, ingest log files.
- **Not synced** (per-PC only): `state/*.flag`, `state/watchlist_*.{txt,json}`, `state/cache/`, `config.json`. **Never run the orchestrator on both Hermes and laptop simultaneously** — they would compete for the same flags + watchlists.

**Git tracking note:** Before 2026-05-24, `data/journal/*.jsonl`, `data/review/*.json`, `data/fixtures/`, `data/ingest_log.jsonl` were committed to git. Post-move, they live at `HermesSync/MarketData/` which is NOT git-tracked. Historical commits preserve the pre-move state; ongoing journal/review writes are now sync-only via Resilio. If we ever want long-term archival back in git, we'd need to copy/symlink specific journal files back into the bot folder.

### Python version — `py -3.12` for ALL IBKR workloads (hard rule)

`ib_insync` depends on `eventkit` which calls `asyncio.get_event_loop()` at import time. **Python 3.14 removed the implicit event-loop creation**, so `import ib_insync` raises `RuntimeError: There is no current event loop in thread 'MainThread'` and the module cannot be loaded at all. We discovered this on 2026-05-24 when a watcher launched via the default `py` (which resolved to 3.14) was about to crash the 180-day re-seed.

**Rule:** any script that touches IBKR (`resources/ibkr_history.py`, `resources/ibkr_data.py`, `resources/ibkr_smoke.py`, `scripts/wait_and_ingest.py`, `execution/orchestrator.py` when configured for IBKR) MUST be invoked with `py -3.12` explicitly. Don't rely on the default `py` launcher — different machines have different defaults, and a user upgrading to 3.14 silently breaks everything IBKR-related.

Non-IBKR code (`strategy/`, `review/backtest.py`, `dashboard_intraday/`, `dashboard_tst/`) runs fine on either Python version.

`scripts/hermes_health.py` detects this specific failure mode and emits a WARN with the remedy. Run it before any long IBKR job as the pre-flight gate.

### Operational rules

- **Don't manually run TWS / IB Gateway on Hermes.** IBC manages it. Manual launches break IBC's lifecycle assumptions.
- **Long ingests on Hermes go through `scripts/wait_and_ingest.py`** (gives auto-reconnect + log file) OR Task Scheduler. Never naked `py resources/ibkr_history.py ...` inside an interactive RDP session — RDP disconnect kills it.
- **Only one machine runs the live orchestrator at a time.** The state flags don't coordinate across machines. Either Hermes OR laptop, not both.
- **Dropbox conflict files** (`*.conflicted.*`) on parquets mean both machines wrote the same parquet near-simultaneously. If you ever see one, investigate — shouldn't happen with our architecture but is a red flag if it does.
- **Don't push to git from Hermes** unless you've already committed all laptop work. Hermes can pull/clone freely; commits should originate from wherever you actually authored the change.
- **Patch Hermes host conservatively.** User explicitly flagged the concern (2026-05-24): they don't want to update the R720 host because it might break existing infra. Server 2019 guest VM means we don't need to update the host either. Status quo holds.

### When to RDP into Hermes

Routine: never. Hermes runs autonomously.

Reasons to RDP in:
- IBC reports "not connected" in a smoke test
- Disk space approaching limit (>180 GB used)
- Need to check why a specific ingest log shows errors
- Quarterly hygiene: Windows Update review (with the host-patch caveat above), Dropbox sync health, disk cleanup

Never RDP in JUST to "check on things." If something needs checking, it should be visible from the laptop dashboard or via the parquet sync.

## Nous Hermes agent — Linux server (SSH access)

The Nous Research Hermes agent (project folder `nous_hermes/`) runs on a
Linux box on the user's LAN — **unrelated** to the R720 Windows "Hermes"
Hyper-V VM above. The user SSHes in from whichever dev PC they're on, and
wants the first-login command surfaced immediately whenever they mention
accessing/deploying to it (no need to re-ask):

```bash
ssh administrator@192.168.1.163
```

- Host `192.168.1.163` (same LAN) · user `administrator` · port 22 ·
  **password-based** (prompts; password is NOT stored in the repo).

**Rule (user, set 2026-05-31): whenever you hand the user commands to run on
this agent box, ALWAYS prepend the SSH login line** (`ssh administrator@192.168.1.163`)
as the first line, so it's one copy-paste sequence and they never have to
recall/look up the host. The password is entered interactively (not scripted).
Same spirit as the Hermes deploy-script rule — give the full ordered sequence,
login included, every time.

**Rule (user, set 2026-06-01; REINFORCED 2026-06-09 — "where to run these code,
always let me know and remember"): EVERY script/command I hand over MUST state
WHICH MACHINE + which terminal it runs in — every time, no exceptions, and the
label goes on EVERY code block (not just a section header above several blocks).**
The user develops across **multiple machines** and it's easy to paste a command
into the wrong one. Always label the target immediately before each fenced block.
The machines:

| Machine | OS / shell | What runs there | How to get a prompt |
|---|---|---|---|
| **Laptop** (dev cockpit) | Windows / PowerShell | code edits, `git commit`/`push` | local terminal (this is where Claude works) |
| **Hermes** (R720 Hyper-V VM) | Windows Server 2019 / PowerShell | the `dashboard_tst` web app (tradehunter.net), git pull + deploy | RDP / console → `PS C:\…>` |
| **Nous agent** | Ubuntu Linux / bash | the `matp` skill, `hermes cron`, heartbeats, the EDGAR seeder/rebuilder | `ssh administrator@192.168.1.163` → `administrator@nous-agent:~$` |
| **AI-Hermes** (192.168.1.162) | Windows file server | stores `C:\HermesSync\MarketResearch\…` incl. the **EDGAR corpus** (`QuarterlyReport`) + other HermesSync data | rarely driven directly — the Nous agent reads/writes its share over **cifs at `/mnt/hermes_sync`** (`//192.168.1.162/MarketResearch`) |

So: a `git pull`/deploy PowerShell block → **Hermes**; a `python3`/`hermes`/`curl
~/.hermes`/EDGAR-seeder bash block (incl. anything under `/mnt/hermes_sync`) →
**Nous agent** (prepend the ssh login line); a `git commit`/code task →
**Laptop**. The EDGAR corpus physically lives on **AI-Hermes** but is operated
from the **Nous agent** via the cifs mount. Name the machine before the code
block, always.

Canonical detail + deploy steps live in `nous_hermes/README.md`. This
note lives in CLAUDE.md (not just a memory file) so every dev PC recalls
it — memory files don't sync across PCs.

## TradeHunter collaboration platform (`dashboard_tst`) — deploy on Hermes

`dashboard_tst/` is no longer just the trend-&-swing dashboard — it became
**TradeHunter**, a members-only, internet-facing **trade-collaboration web
platform**. Full blueprint: `dashboard_tst/DESIGN.md`; deploy runbook:
`dashboard_tst/DEPLOY.md`. Key facts (so any session/PC recalls them):

- **Sector Rotation = TWO SIDE TABS since v4.250 (2026-11-09): "RRG Chart" (Optuma's embed) | "Sector Chart"**
  (`routes/sector.py`, `templates/sector.html`, `services/sector_chart.py`): the ETF history chart with a tick box
  per fund (11 SPDR sectors + SPY/QQQ, lines rebased to 0% over the range), the Performance table over 26 periods
  (1d-10d, 1w-10w, 1m-6m in TRADING days) with sparklines - **since v4.251 a Show selector (All days | All weeks |
  All months) makes every period of the group a tinted column in BOTH tables, a column heading sorts** (user: "shown
  all day, all week, or all month") - and the picked fund's Holdings (issuer book + Finviz
  sector/industry map + each holding's returns from Yahoo closes, heaviest 120 priced). `/sector/api/etfs`,
  `/sector/api/holdings?symbol=`. The old three-column page (Finviz filter, Sector & Industry drill-down, ticker
  list, inline chart) is gone from the page; its fragment routes still exist in `routes/sector.py`.
- **Insights → Macro = the course's SEVEN TOPICS — BUILT v4.243 (2026-11-07).** Source material: the user's
  Beyond Insights "Macro Insights" course, in `trading-skills/BI Materials/` (Section 1 slides + "Key Data Source
  Links v1.20"). The user: *"I do not want to be like reading the same materials. I want to wire a macro dashboard"*,
  *"the 7 topics ... on a side menu tab ... interactive historical data ... based on the materials which give
  interpretation"*, *"make it more graphical"*, *"put the data link to each of the page which is relevant"* (NO
  separate sources tab). `/macro` (`routes/macro.py`, `templates/macro.html`, `services/macro_topics.py` = topics +
  bands + readers + gauges + glance cards, `services/macro_links.py` = the sheet's 108 links tagged per topic): a rail
  of Inflation / Fed Funds Rate / Exchange Rates / Unemployment / Economic Cycles / Economic Growth / US National Debt;
  per topic a gauge on the course's zone, a 25-year interactive history chart (lightweight-charts), the reading, the
  next release, glance cards and "Where to look it up". Inflation = CPI | PCE | PPI TABS, each with its own reading;
  the 2-4% zone is CPI/PCE only (the course gives PPI no band). Data: FRED via the public `fredgraph.csv` (NO API key
  needed) + Yahoo DXY, stored in `macro_readings`, refreshed daily INSIDE the web app (`services/macro_refresh.py`;
  Settings → Data Ingest → Macro Series; tray "Macro series" line). The old six-section study board (`/macro/study`)
  was REMOVED in v4.249 (2026-11-08, user: "remove the micro study page"); its `macro_analysis` table and
  `POST /api/macro/{section}` stay. Honest proxies, labelled: the market's rate lean = 2y yield vs EFFR (no free FedWatch); the cycle
  stage is ESTIMATED from GDP/jobs/inflation/curve (no Fidelity feed). Next ideas the user has not asked for yet:
  the Industry and Company pages of the Insights revamp.
- **Option CALCULATOR + setup pairing — BUILT v4.150-4.157 (2026-10-17/19):
  `dashboard_tst/OPTION_CALCULATOR_DESIGN.md` is the contract** (§10 = where everything lives;
  `design/option_calculator_flow.svg` = the flow the user checked). Born from the user's Excel strategy
  calculator (`strategies-reference/OPTION_PRICING_CALCULATOR.md`, its flaws PARKED at the user's
  request). Three steps, one engine: (1) `app/services/option_calc.py` = the sheet's math as
  `evaluate(legs, scenario)`, proven against the workbook; (2) the **Calculator page `/calc`**
  (nav: Options ▾ → Calculator) - the **Sheet view** is the default: the Excel layout where **each leg
  is picked by clicking a cell of the volatility surface** (click = buy, again = sell, again = remove),
  recomputed at once via `POST /calc/api/preview`; "Setups" keeps saved setups that the **Hermes lane
  `TST-Option-Calc`** (`deploy/option_calc_worker.py`, `deploy/setup_option_calc_task.ps1`, DEPLOY.md
  section I, a tray line + Settings → Data Ingest card) recomputes after every Massive pass; (3)
  **setup pairing** (`calc_pair.py`): the member types ONLY an expected price and a worst-case price
  (decision 6), the direction picks the strategy families, horizons = the first monthlies (or the
  member's days), the window = the two prices ± one expected move, every leg set scored with numpy,
  filtered by the member's criteria (defaults in `User.prefs`), ranked. Earnings inside a horizon FLAG
  a result, never empty it (v4.157). **v4.217 (2026-10-25): an IV change on the target date (vol points, Sheet
  view + saved manual setups, IV-unchanged figures beside; the workbook itself holds IV constant).** Range trades
  (two worst prices) and chart-drawn levels are the open next steps. **Subagents for this work ran on Opus at the user's request (2026-10-17).**
  **v4.218 (2026-10-25): the Calculator PAGE was REMOVED** (user: *"the current interface of the calculator is too
  difficult to understand. remove the interface."*) - `calc.html`, the Options ▾ → Calculator entry and the
  Watchlist's "Calculator ↗" button are gone, `/calc` forwards to `/options`. KEPT for a simpler replacement page:
  the engine, pairing, store, `/calc/api/*` (menu key `calc` now in `HIDDEN_KEYS`), saved setups, the Hermes lane.
  **v4.219 (2026-10-25): the OPTION FINDER** - a third tab on the Volatility Surface page (`?tab=find`,
  `services/opt_finder.py`, `/options/api/finder`): the user's Excel calculator over every call (target, worst case,
  time decay = each call's own expiry OR a picked date), ranked by reward/risk, ROI, breakeven closest to today, or
  the model's chance above breakeven; the surface below coloured by that rank. Strategy dropdown: Buy a call built,
  buy a put / bull call / bear put spreads / condors "coming soon" - the next steps. **v4.223**: the finder's
  "Show this ranking on the volatility surface" button opens the surface in a NEW WINDOW (`?rank=...&target=&worst=`)
  with every ranked call's cell badged #n, tinted by rank, the best ringed, a Rank-by bar and a finder panel in the
  hover card. **v4.224**: plus a RANKING LIST in that window's left panel - a click shows only the picked
  call(s) on the surface, scrolled to with the hover card open; "Show all" returns to the whole ranking.
  **v4.225 (2026-10-27): MASSIVE'S CLOSING IV KEPT DAILY** (user: *"our definition of close is the quoted price at the
  end of the day"*): Massive's daily option files hold TRADES only (no IV, no quotes), so after each EOD pass the
  screener collector saves that pass's contracts (the day bar OHLCV + VWAP AND Massive's quote-based IV + greeks,
  one read = one moment; user: "time consistency ... rather than rely on separate data source") as Parquet,
  `option_history\snapshot\YYYY\YYYY-MM-DD.parquet` (`services/opt_snapshot.py`). Past days on the surface use it;
  **a past day WITHOUT a snapshot is BLANK** (user: *"left blank when no snapshot exists"*) - never the IV solved from
  the last trade. The cell colours / sparkline / interpolated history still solve from the last trade (not changed).
  After a pull touching it: restart `TST-Options-Screener` (`setup_screener_task.ps1 -StartNow`) + `IntradayBot-Tray`.
  **v4.226**: Settings -> Data Ingest -> Option History lists each recent trading day's snapshot (collected / due
  tonight / missed / not kept yet) and the next close to be read.
  **v4.220 (2026-10-25): the STOCK PRICE** is the official close once a session has closed (`scr_store.settle_spots`,
  run by the screener collector) and the option-implied estimate (put-call parity) only during market hours and until
  Stocks Basic publishes the close (around 20:00 ET; read from 20:10 ET since v4.289, when a 20:01 read refused
  "before end of day" raised a false subscription alarm); the surface and the finder say which ("official close",
  "estimated from options"). After a pull touching `scr_store.py` / `scr_collector.py`, restart the
  `TST-Options-Screener` task (`setup_screener_task.ps1 -StartNow`).
  **v4.221 (2026-10-25): TICKER LOGOS everywhere a ticker is shown** (user: *"I will want the logo of the ticker in
  wherever it is shown"*) - `services/logos.py` (Financial Modeling Prep, else Parqet; public, no key; fetched once,
  kept in `state/logos/`; never Massive, to spare the collector's allowance), `GET /logo/<SYM>` (letters badge when
  none), `{{ ticker_logo(sym, px) }}` in templates and `window.tkLogo(sym, px)` in scripts - use these for any NEW
  place that shows a ticker. **v4.222: downloaded AHEAD of time** by a background worker in the web app (watchlists
  first, then the whole options universe; Data Ingest -> Ticker Logos shows it); `/logo/<SYM>` never waits - the
  letters badge until the logo is stored.
- **Options page = the Volatility surface ONLY since v4.159 (2026-10-20, user: "We only have the
  Volatility Surface")**: nav Options ▾ → **Volatility Surface** (`/options`) (+ Calculator until v4.218). A surface
  cell click opens `/options/history?symbol=&expiry=&right=&strike=&day=` (the contract's daily bars +
  IV) in a new window. The Set filters / Results tabs and the Go-to picker are gone from the page; the
  screener ENGINE, `/options/api/*`, saved screeners, the collectors and the Parquet lane stay (the
  surface reads from them). The bullet below describes the engine; its page parts are history.
  v4.160-4.170 (same day): the Show / Strikes / Expiries / Common controls are back (defaults ±20 %,
  monthly), a LEFT panel (watchlist pane over the controls, adjustable split) + the table on the right,
  centred; **configurable tiles** (D G T V greeks two per row on top, IV in the middle, last price below,
  Tile block in the controls); the screener's "loading" banner removed.
  **v4.171: a second tab, "Interpolated Volatility Surface"** (`app/services/vol_cm.py`,
  `GET /options/api/surface/cm`): fixed horizons 30/60/90/180/270/365 d as columns, each strike's IV
  derived by linear interpolation in TOTAL VARIANCE between the two listed expiries around the horizon
  (legs ≥ 7 DTE, no extrapolation, exact matches marked; hover shows the working; click opens the nearer
  leg's history). **Phase 2 NOT built**: a constant-maturity history per ticker/day at ATM and 25-delta
  (from the Parquet history, a Hermes job) to give that tab a rank tint, percentile and z-score - the
  user's pasted note (VIX-style, fix moneyness before tenor) is the spec for it.
  **v4.281 (2026-11-30): the STORED interpolated history** (user: *"it take long time to load the history"*):
  `services/vol_cm_store.py` keeps every cell of the Interpolated grid (10 horizons x 11 moneyness levels x 4 sides)
  per session for every basket / watchlist ticker as `<option history root>\cm\<SYM>.parquet`, written by the Hermes
  lane **`TST-CM-History`** (`deploy/cm_history_worker.py`, `setup_cm_history_task.ps1`, state `state\cm_history.json`,
  Data Ingest card + tray line, DEPLOY.md section J; one day-file read covers all tickers; no Massive call). The hover's
  history (`vol_cm_series.series`) reads the store first and rebuilds live only what it lacks; the Interpolated tiles are
  coloured against each cell's OWN past window when the ticker is stored (`/options/api/surface/cm` `ranks` +
  `rank_meta`, `window=`), else within the surface as before; a store-less ticker's root read is pre-warmed on load.
  The v4.280 hover card (2026-11-30) dropped the within-surface bar at the user's request. After a pull touching the
  lane: `deploy\setup_cm_history_task.ps1 -StartNow` + restart `IntradayBot-Tray`.
  **v4.175-4.181 (2026-10-20/21):** the Interpolated tab runs out to 2 years at fixed moneyness with a level
  bar per cell; the listed tab has a rank-window radio (30-365 calendar days), the ticker as the grid's
  heading (details in its tooltip), the next-pass countdown on the tab row, a coloured position bar in the
  hover card and - **v4.181 - a LIQUIDITY indicator** (`vol_surface.liquidity_ranks`: open interest +
  today's volume on a log scale, ranked within the stock's whole chain; a 1.5 px soft-slate bar on each
  tile's right edge, the thinnest quarter faded, a "Show liquidity" tick, the figures in the hover card;
  latest pass only, listed tab only - the user chose none on the Interpolated tab). **v4.186: an
  option-liquidity VERDICT per ticker on the Watchlist page ("Opt liq" column) and the surface's watchlist
  pane** (`app/services/opt_liquidity.py`): Liquid / Fair / Thin against fixed, member-editable lines
  (near-the-money OI - **SUMMED since v4.214**, it was the median - near-the-money volume, chain OI; the band
  (default ±10 % of the price) and the number of monthlies (default 2) are **the member's own settings since
  v4.214**, in the "Option liquidity settings" box under the Watchlist) -
  the user: *"I do not want to compare against each other on the watchlist. I want to know the ticker is
  liquid enough."* - never a rank across names. **v4.209 (2026-10-24): the INTERPOLATION PAGE**
  (`/options/interpolation`, `options_interp.html`, services `vol_cm_point.py` + `vol_cm_series.py`): a click on
  an Interpolated-tab cell opens it in a new window - three tabs: **the surface as a MAP (v4.212: expiries across on
  a log scale, strikes up, tiles coloured by IV, the horizon and level lines, the legs ringed, the cell at the cross;
  it replaced the contract table at the user's request)** with the working tables under it, the term-structure and
  smile charts (v4.211/4.213: smaller, each zoomable with +/-/Legs/All, wheel and drag, the smile opening
  on the strikes within 30 % of the price, labels that never collide), and the cell's day-by-day interpolated history over the rank window (the phase-2 constant-maturity
  history, computed on demand per cell from the Parquet closes, cached 10 min; **since v4.215 a background job - the
  API answers `pending` and the page polls, one shared read per stock - because a long request hit Cloudflare's
  ~100 s limit ("The server did not answer"); no Massive API call is involved**). **v4.210 (2026-10-24): the
  Interpolated tab's HOVER CARD has the listed tab's three panels - Greeks / Volatility (the two-line working,
  the within-surface bar, then the cell's OWN past-N-days range, rank and sparkline with E lines, from
  `/options/api/cm/series`, fetched on first hover, `end=` for a past day) / Model price (Black-Scholes at the
  interpolated inputs)**; `vol_cm_series` reads the root's window ONCE into numpy (`_root_rows`) so a cell's
  365-day history takes ~2 s; the page's `normCdf` was wrong (|z| fed to the erf approximation) and is fixed on
  both tabs. The tile gauge of v4.181-4.185 was removed in v4.200 at the user's request.
- **Options SCREENER — BUILT in v4.136 (2026-10-10): `dashboard_tst/OPTIONS_SCREENER_DESIGN.md`
  is the contract.** The user asked for *"exactly"* Barchart's options screener
  (barchart.com/options/options-screener) with each member's own settings: `/options` is now a
  Barchart-style screener over the **whole US options market Massive covers** (the user:
  "based on what massive API available"), the Options Screener + **all 32 strategy screeners**
  (verticals, straddles/strangles, calendars/diagonals, butterflies, condors, covered call,
  naked put, married put, collar), Set Filters / Results tabs, saved screeners per member
  (`option_screens`), CSV, P/L chart. **No bid/ask anywhere** (the user: "ignore the bid ask in
  the filter") - prices are estimated from IV. Data: a SECOND Hermes collector, task
  **`TST-Options-Screener`** (`deploy\screener_collector.py`, Massive only, no clientId) writes
  its OWN DB **`screener.db`** (`TST_SCREENER_DATABASE_URL`, migrations in
  `dashboard_tst/alembic_screener/`, version table `alembic_version_screener`); the engine
  (`app/services/screener/`) needs **numpy** (`pip install -r app\requirements.txt` on Hermes).
  **After a pull touching `scr_collector.py`, `scr_store.py`, `massive.py`, `opt_massive.py`,
  `screener_models.py`, `screener_db.py`, `alembic_screener\` or `deploy\screener_collector.py`,
  re-run on Hermes `powershell -ExecutionPolicy Bypass -File deploy\setup_screener_task.ps1
  -StartNow`** (from `C:\trading-skills\TradeHunter\dashboard_tst`). Tray: an "Options
  screener" line. Runbook: `dashboard_tst/DEPLOY.md` section H. **v4.137 (2026-10-11) first-run
  fixes** (design §12): the first start streams the stock list and shows data within minutes; the
  page and tray always say which step runs, with progress and errors in plain words. Since v4.137
  both collectors hold a single-instance lock (`state\*_collector.lock`) - a by-hand run must
  Disable + End the task first (DEPLOY.md H "By hand"); **after a pull that changes
  `dashboard_intraday\tray_status.py`, restart the `IntradayBot-Tray` task too** (commands in
  DEPLOY.md H). **v4.138 (2026-10-12): IV Rank / IV Percentile are built from Massive FLAT FILES**
  (S3 options day files, in Options Starter; ~2 years in under an hour) - a SEPARATE key pair
  `TST_MASSIVE_S3_KEY_ID` / `TST_MASSIVE_S3_SECRET` in `app\.env` on Hermes (never in the repo or
  a chat), boto3 in requirements, files kept in `dashboard_tst\state\flatfiles\` (design §13,
  DEPLOY.md H "IV history from Massive's daily files"). Massive itself has no IV Rank / IV
  Percentile / HV - TradeHunter computes them. **v4.139 (2026-10-13): the CONTRACT HISTORY** - the
  collector's "parquet" lane converts every day file into Parquet (`app/services/opt_history.py`,
  one file per session in `TST_OPTION_HISTORY_DIR`, default `MarketData\option_history` beside
  `TST_PRICE_HISTORY_DIR`; pyarrow in requirements) = queryable history of every contract (stored
  history -> Parquet per the carve-out; the live screener never reads it). `/options` gained two
  tabs: **Volatility surface** (one underlying, strikes down x expiries across, IV per cell; latest
  pass = Massive's IV, a past day = IV solved from closes; user ask: financetrainingcourse.com's
  vol-surface data set) and **Contract history** (one contract's daily bars + IV). **Settings ->
  Data Ingest -> Option History** shows the download, the IV filing and the conversion (design
  §14, DEPLOY.md H "Contract history as Parquet").
- **Options — the v4.135 reset (history):** the v2 page was deleted and its IBKR-era rows purged. The
  user: *"delete everything except the massive data"*: `/options` rendered an empty page (rebuilt
  as the screener in v4.136); the v2 screener (`opt_rules`, `opt_screen`, `payoff`, `opt_legs`) and every `_opt_*`
  fragment are deleted; IBKR-era option rows were purged (migration `7c1e5a9d2b40`) and the
  history is rebuilt from Massive by the collector. The collector (below) is now the ONE reader
  of Massive; its universe is the tickers already in `option_basket`. History of the page:
- **Options v2 — BUILT in v4.133 (2026-10-09); data from MASSIVE (formerly Polygon.io) since
  v4.134 (2026-10-10):**
  `dashboard_tst/OPTIONS_V2_DESIGN.md` is the contract — **§13 first** (the Massive data path; it
  supersedes the IBKR data path of §2.3-§6; §13.8 = what the v4.134 build changed), §12 = what the
  v4.133 build changed. The user asked to REMOVE the auto-setup Options page (ideas, positions,
  chart, options & dates) and rebuild it as: members BROWSE trades that pass their own rules (one
  strategy at a time from a dropdown, rules always visible), every figure stamped with its time and
  source. v4.133 took every figure from IBKR; on 2026-10-10 the user decided *"ok i will build it
  with polygon API for the data"*: **Massive Options Starter ($29/mo — whole-chain snapshot with
  greeks / IV / OI, 15 min delayed, NO bid/ask, so prices are estimated from IV) + Stocks Basic
  (free, end-of-day bars, ~5 requests/min)**; earnings dates stay on Yahoo. TradeHunter only FINDS
  the trade — the user checks the live price and enters in IBKR TWS. The always-on Hermes collector
  (task `TST-Options-Collector`, venv python) now reads Massive over HTTPS and **no longer touches
  IBKR** (no Gateway, no blackout, clientId 89 retired); members' connector download, the pill and
  the data-sharing protocol are gone (each basket row has a server-side "Refresh now"). The key is
  `TST_MASSIVE_API_KEY` — it lives ONLY in `app\.env` on Hermes (gitignored), never in the repo, a
  URL, a log or a chat. **After a pull that touches the collector (`opt_collector.py`,
  `opt_massive.py`, `massive.py`, `opt_store.py`, `deploy\options_collector.py`), re-run on Hermes:
  `powershell -ExecutionPolicy Bypass -File deploy\setup_options_collector_task.ps1 -StartNow`**
  (from `C:\trading-skills\TradeHunter\dashboard_tst`) — the canonical web-app restart does not
  restart the collector. Runbook: `dashboard_tst/DEPLOY.md` section G.

- **SUPERSEDED DESIGN (history only):** `dashboard_tst/OPTIONS_MODULE_DESIGN.md`
  — the Options module: a per-member basket of tickers, option data (chain + greeks,
  HV, IV, IV rank) stored in the TradeHunter DB and refreshed nightly on Hermes, and three
  engines that recommend (1) the strategy that fits the chart setup + IV regime, (2) the
  strikes under each member's own greek rules, (3) whether it is a time to sell premium -
  plus automatic trend lines and a risk/reward payoff chart, on ONE non-technical page that
  replaces IV Rank / Spread / Positions. Status: BUILDING - step 1 shipped in v4.127 on
  2026-10-06 (the page at /options, credit spreads, the payoff chart, the nightly Hermes job
  `TST-Options-Nightly`, Telegram push); steps 2-4 (debit family + trend lines, iron condor,
  calendar / diagonal / LEAPS) not started. Part II of that doc is the contract and the build
  plan; `design/options/` holds the four detailed parts. Read Part II §II.4 to continue.

- **IN-PROGRESS DESIGN (resume across PCs):** `dashboard_tst/COMPANY_INTELLIGENCE_DESIGN.md`
  — Obsidian-backed per-company analysis + per-quarter metric alerts (e.g. NVDA FCF
  depleting → in-app alert). Status: DISCUSSION, not started. Decisions locked so far:
  separate Obsidian vault · metrics from FREE market data (SEC companyfacts / yfinance,
  no LLM for the numbers) · in-app alerts only. Two OPEN questions before building:
  (1) where the vault lives + who writes it (synced-to-Hermes vs laptop-only),
  (2) LLM narrative in the note yes/no. Read that doc to continue.

- **Stack:** FastAPI app under `dashboard_tst/app/` (uvicorn), SQLAlchemy →
  **SQLite file `tst.db`** (no DB server; swap to Postgres later via
  `TST_DATABASE_URL`). Config via `app/.env` (gitignored, per-PC), loaded by
  python-dotenv. Tailwind/HTMX templates. Branded "TradeHunter · trade
  collaboration" (logo `app/static/logo.svg`).
- **DATA-HANDLING RULE (user, set 2026-05-30 — applies to ALL platform data
  work, every session):** everything must be built so it can **scale and
  upgrade to a hosted database (Postgres) with minimal effort** — never a
  rewrite. Concretely: (1) **SQLAlchemy ORM only** — no raw SQL, no
  SQLite-specific syntax/pragmas, no SQLite-only `INSERT OR REPLACE`; do
  upserts in portable ORM (query-then-update/insert, as `/api/matp` does).
  (2) The engine is chosen solely by `TST_DATABASE_URL` (SQLite dev → Postgres
  prod), so the swap is a config change + a one-time data copy. (3) Use
  **portable column types** (Integer/Float/String/Text/DateTime/Boolean/JSON);
  avoid SQLite-only behaviours. (4) **Schema changes go through migrations
  (Alembic)** — not just `create_all` — so upgrading a live Postgres DB is
  low-effort and reversible. (Alembic IS wired up — verified
  2026-08-22: `dashboard_tst/alembic.ini` + `alembic/versions/`, chained off the
  `d555dc88d20b` baseline. `app/db.py::init_db()` runs `upgrade head` at startup and
  handles all three states: fresh DB, already-managed DB, and the legacy `create_all`
  DB on Hermes (creates missing tables, then stamps the baseline). **So a schema change
  = a new migration file** chained off the current head — the Hermes deploy then needs
  no manual migration step.)
- **Auth:** mode-switchable `TST_AUTH_MODE` — **`google`** (OAuth, prod) or
  `password` (dev/local). New sign-in → **pending**, role **member**; an
  admin **approves** before access (`TST_AUTO_APPROVE=0` default; `=1`
  auto-member). `TST_ADMIN_EMAIL` auto-becomes admin on first sign-in.
- **Roles:** Administrator / Moderator / Member (admin = user mgmt + all;
  moderator = content moderation, e.g. Finviz filters + delete feedback;
  member = collaborate). Managed in the `/admin` console.
- **Telegram (linked 2026-11-26):** the platform's bot is `@Tradehuntersetupbot`; its token and the admin's chat
  id are saved on Settings → Integration (the `app_settings` table on Hermes), NOT in the vault - the vault has
  no `telegram.env` on any PC, so the intraday bot's Telegram alerts are not configured. The only live sender is
  the card's "Send test message"; the per-member `/start` + 6-digit-code handshake in `services/telegram.py` is
  written but nothing calls it. Hermes needed its Windows root store refreshed before any HTTPS to Telegram
  verified (`certutil -generateSSTFromWU` + `certutil -addstore -f Root`; `deploy/tls_peek.py <host>` is the
  diagnostic) - see README v4.271. Deciding what to push (and when) is the open next step.
- **Discord (re-linked 2026-11-26):** the webhook URL and the bot token are now SAVED ON THE CARD (Settings →
  Integration) and override the `app\.env` values on Hermes, which were placeholders
  (`https://discord.com/api/webhooks/XXXX/YYYY`, a token ending 5YC0) - treat those file values as dead. The bot
  application "TradeHunter" lives in the user's Discord Developer Portal; it is invited into the "tradehunter"
  server (channel id / server id saved on the card). The card's test post goes through. v4.272-4.274 made the
  card say WHY a post fails (Discord's own message, the URL's shape checked first, the saved URL shown masked).
- **Discussions — STRUCTURE BUILT v4.275 (2026-11-26): `dashboard_tst/DISCUSSIONS_DESIGN.md` is the contract.**
  The user: *"we moderator put up a topic or study in the chat either discord or telegram, there will be a thread
  created for that topic or studies and user can contribute in the thread which can be read in tradehunter"* -
  and *"build the structure first"*: which subjects open a discussion (a curated setup, a macro study, a company
  insight, a study, a free topic) and WHEN is NOT decided (design §6). What exists: `Discussion` (kind + ref) and
  `Contribution` tables (migration `f5a6b7c8d9e0`), `services/discussions.py` (open on Discord = a thread via
  the bot, on Telegram = a forum TOPIC in the group saved as `telegram_group_id`; post + mirror; sync),
  `services/discussion_sync.py` (a thread in the web app: the ONE Telegram `getUpdates` long-poller + Discord
  passes; state `state/discussions_sync.json`, tray line "Discussions:", Data Ingest → Discussions), the nav page
  `/discussions` (menu key `discussions`; moderators open one by hand), Studies read through it. Telegram
  prerequisite (design §7): a GROUP with Topics on, the bot an admin with Manage Topics, its id on Settings →
  Integration (picked from "groups the bot has seen").
  **v4.279 (2026-11-27): the first subject that opens a discussion automatically = a SHARED OPTION SETUP.** In the
  Option Finder a right-click on a tile / table row gives moderators and admins "Share this setup to Discord &
  Telegram": the finder chart's picture (Entry / Target / Worst lines) + the call's figures go out as the openers
  (Discord embed image, Telegram photo + caption) with a link to `/setups/option/<id>` (`OptionStudy` table,
  `services/option_studies.py`, `routes/option_studies.py`; snapshots in `dashboard_tst/state/snapshots/`, not in
  git). The Curated page has an Option setups panel (`/setups/panel`) with the picked setup's discussion strip.
  **v4.288 (2026-12-01): the chat window is Telegram Web's** (user: *"exactly like telegram web ... including its
  function"*): `static/chat.js` + `_discussion_chat.html` (bubbles, avatars, day pills, reply quotes, photos, Enter
  sends, unread line, live every 4 s over `GET /discussions/<id>/messages?after=`), `/discussions` as two panes;
  replies from the window mirror as replies; Telegram photos / edits and Discord images are kept
  (`state/discussion_media/`, migration `b7c8d9e0f1a2`). No Telegram plugin exists for a private group's topics and
  Telegram Web cannot be embedded - do not look for one again. DISCUSSIONS_DESIGN.md §9.
- **Pages:** `/matp` (approved-user landing, "under construction" board),
  `/studies`, `/finviz` (moderator-curated saved-filter list — no scan
  here), `/feedback`, `/admin`. **Settings (v4.193, 2026-10-21): a GEAR icon beside the
  dark / light toggle (admin-only) holds User Management (`/admin`), Integration
  (`/admin/integrations`: Discord webhook / bot + Telegram bot, saved in the app over `app\.env`
  via `services/app_settings.py`, table `app_settings`) and Data Ingest (`/finviz`)** - the old
  "Settings" dropdown and "Admin" link are gone from the menu bar.
- **Hosting:** **Hermes (Win Server 2019)**. The app is served at
  **`https://app.tradehunter.net`** (the `app.` subdomain, NOT the apex — recording it
  loosely as "tradehunter.net" cost a debugging round on 2026-08-23, when the IBKR
  bridge's origin allow-list held only the apex and refused the real page), via
  **Cloudflare Tunnel** (`cloudflared` dials out; no inbound ports). App runs
  as the **`TST-Dashboard-Web`** scheduled task; code arrives via **git
  pull** (Hermes has NO Dropbox). `.env`/`tst.db` are per-PC and survive
  pulls. Google OAuth redirect: `https://tradehunter.net/auth/callback`.
- **Restart caveat:** `Stop-ScheduledTask` orphans the uvicorn child on port
  8000 — `deploy/update.ps1` now frees the port before restart. If a deploy
  "freezes"/old code persists, kill the PID on :8000 then start the task.
- **UI RULE — scrollbars always invisible-until-hover (user, set 2026-05-31,
  "make it permanent and remember always"):** EVERY scroll area on EVERY page
  (`/matp`, `/studies`, `/finviz`, `/admin`, modals, panels — all of them) must
  have its scrollbar **hidden by default and fade in only on hover** of that
  scroll area. This is implemented globally in
  `dashboard_tst/app/templates/base.html` (`*` `scrollbar-color: transparent`
  + `scrollbar-width: thin`, and the `*::-webkit-scrollbar*` rules that go
  transparent → `rgba(148,163,184,0.35)` on `:hover`). Because it's wildcard
  CSS in `base.html`, any page that `{% extends "base.html" %}` inherits it for
  free — so the rule is: **never override it back to a permanent visible
  scrollbar**, and any new standalone HTML/widget must carry the same
  invisible-until-hover scrollbar styling. Do not remove these `base.html`
  rules.

**Post-push rule (user, set 2026-05-30; reinforced 2026-06-01, 2026-08-15 and 2026-10-20 — *"always
give me the script to update"*; a bare "give me the code" / "give me the powershell script" after a
push means this script, in full). PLACEMENT (2026-10-20, *"where is the script you have forgotten
always"*): the script MUST be in the LAST message of the turn — the closing text written AFTER the
final tool call (wrap_up) — never only in text that precedes a tool call: on the phone (Remote
Control) the user sees only that final message, so a script placed earlier in the turn is invisible
to them. When in doubt, repeat the script in the closing message.**
EVERY time a push happens, ALSO give the user the **complete, in-order, copy-paste
deploy script(s)** — the whole thing, every time, so they never have to reassemble
it or trial-and-error it. **This includes bare "push" confirmations where the
commit already happened, and any turn where `git push` runs — no exceptions.**
The user reinforced 2026-08-15: *"always give me the powershell script after push"*. **Every script MUST be labelled with WHICH MACHINE +
which terminal it runs in** (Laptop / Hermes / Nous agent — see the three-machine
table above), and **if it runs on a machine reached via SSH (the Nous agent),
the script MUST begin with the SSH login line** (`ssh administrator@192.168.1.163`)
so it's one copy-paste sequence, login included. Give the deploy script for EVERY
machine the push touches:
- changes under `dashboard_tst/` → the **Hermes** web-deploy script (below).
- changes under `nous_hermes/` → the **Nous agent** deploy (prepend the SSH login
  line, then `git pull`/`install.sh`/etc.).
- if a push spans both, give BOTH scripts, each clearly machine-labelled.

The Hermes script must be **PowerShell 5.1 compatible — no `&&`** (separate lines
or `;`). **A Hermes pull is ALWAYS paired with a restart** — a bare `git pull`
only updates files; the running uvicorn keeps serving OLD code until restarted
(no prod auto-reload). NEVER hand Hermes a plain `git pull` alone.

**Canonical Hermes deploy script (give this in full after every push) — SHORT FORM since
2026-10-20:**

```powershell
cd C:\trading-skills\TradeHunter\dashboard_tst
powershell -ExecutionPolicy Bypass -File deploy\update.ps1
Start-Sleep 15
Invoke-RestMethod http://localhost:8000/status
```

`deploy\update.ps1` does the whole sequence in one short command: pull → free port 8000
(kill the orphaned uvicorn) → non-blocking task stop (`schtasks /End`, NOT
`Stop-ScheduledTask`, which can hang on the orphan) → start. The last line must say the
new version. **Why the short form (2026-10-20):** the long multi-line `Get-NetTCPConnection
… | ForEach-Object { … }` block was being CUT when pasted over RDP - three deploys in a row
lost their restart lines, and once the kill ran while the restart did not, which took the
site down (502) until `run_app.ps1` was started by hand. Keep every line short; never hand
the user a multi-line pipeline again. If `update.ps1` says "No new commits. Nothing to do."
but a restart is still wanted, use: `schtasks /End /TN TST-Dashboard-Web`, `Start-Sleep 2`,
`Start-ScheduledTask -TaskName TST-Dashboard-Web`. If the site is down and the task shows
State = Ready (not Running), `Start-ScheduledTask -TaskName TST-Dashboard-Web` brings it
back; to see a startup error run `powershell -ExecutionPolicy Bypass -File deploy\run_app.ps1`
in the foreground. Git on Hermes has `gc.auto 0`, `maintenance.auto false` and
`GIT_ASK_YESNO=false` (machine env) since 2026-10-20, so a pull never stops on the
"Unlink of file … (y/n)" question again. (The autopull task also pulls + restarts every
~5 min once installed.)

## Subagents run on Opus (user rule, set 2026-10-20; supersedes the Sonnet rule of 2026-10-12)

The user, 2026-10-17: *"subagent use opus"*; 2026-10-20: *"for all subagent work you will use opus"*.
**Every subagent / helper agent / workflow agent runs on Opus**: pass `model: "opus"` on Agent-tool
calls and `{model: 'opus'}` on workflow `agent()` calls (or set the phase's `model`). The earlier
Sonnet default (2026-10-12, set to cut the cost of the big workflows) is withdrawn. Use a different
model only when the user asks for it on a task (Fable for the hardest review work; Haiku only for
plain lookups with their agreement).
- Per-PC default: `C:\Users\kswong\.claude\settings.json` -> `"env": { "CLAUDE_CODE_SUBAGENT_MODEL":
  "opus" }` (set on the laptop 2026-10-20; this file does NOT sync - set the same on each other PC).
  Not forced (`CLAUDE_CODE_SUBAGENT_MODEL_FORCE` unset), so an explicit model still wins.
- This CLAUDE.md note is the cross-PC copy: on a PC without the env var, still pass Opus explicitly.

## Mobile + desktop rule (HARD RULE - user, set 2026-12-08)

**Every `dashboard_tst` page and every change to one must be usable on a phone AND on a desktop.** The user
(2026-12-08): *"when i view tradehunter in a handphone, the layout is for desktop, user hardly can use tradehunter
in a mobile phone browser ... for future development, make sure you ship this also usable for desktop and mobile."*

- Layouts adapt by SCREEN WIDTH (Tailwind's `sm` / `md` / `lg` breakpoints), never by browser sniffing: one
  codebase, one URL, a phone turned sideways or a small laptop window gets the fitting layout too.
- The contract and the patterns (the header drawer, side panes as tabs, dropdowns as bottom sheets, tables that
  scroll inside the page, charts full width with the drawing rail wrapped, touch-sized controls) live in
  **`dashboard_tst/MOBILE_DESIGN.md`**. Read it before touching a template.
- **Definition of done for any template change: checked at phone width (375 px, the built-in browser's "mobile"
  preset) AND at desktop width before it ships.** A page that only works wide is not finished.
- The 2026-12-08 mobile pass itself was built on the `mobile` branch and merged as one change (user: "All pages
  before any deploy").

## What NOT to do

- Don't add sibling-folder dependencies.
- Don't reintroduce a single global ARM flag.
- Don't merge ON/OFF and ARM back into one gate.
- Don't reintroduce `scanner_observe.py` or any ambient scanner.
- Don't put strategy-specific logic in `resources/` or `execution/`.
- Don't put global risk numbers in a strategy module.
- Don't skip the `strategy_off_skipped` journal event.
- **Auto-commit + push after completing work — no need to ask (user, set 2026-08-13: *"always commit and push no need to ask"*).** This SUPERSEDES the earlier "don't auto-commit / wait for an explicit commit" rule. Once a change is done and verified, run the full sequence yourself: smoke/verify → `git status` → stage ONLY the files you changed (never blanket `git add -A` — untracked cruft like `*.tmp.*` and loose `.jpg`s must stay out) → `git commit` → `git push`, as ONE bundled operation. Commit + push are always bundled — never stop at commit. Still update the relevant folder README changelog in the same commit (per the per-folder convention). The 2026-05-23 rule (*"after i confirm and commit you to perform certain things, always push to git after you have done so"*) still holds — push always follows commit — it's just now unconditional rather than gated on an explicit request.
- Don't break the cross-PC sync invariant: if you put a file outside `TradeHunter/`, the user's other PCs won't see it.
- **Don't carve "external tools" exceptions to the day-one rule.** MCP servers, helper utilities, third-party libraries — they all go inside `TradeHunter/` (typically vendored into `resources/`). If a fresh clone needs `npm install` or `pip install`, that's fine — those are per-PC artifacts and gitignored. But the SOURCE must travel with the folder. (Mistake made + corrected on 2026-05-21: TradingView MCP was first cloned to `~/Dropbox/Claude/mcp-servers/`; user rejected the location and the code was moved to `resources/tradingview-mcp/`.)
