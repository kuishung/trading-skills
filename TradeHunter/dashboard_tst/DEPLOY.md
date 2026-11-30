# dashboard_tst — Deployment runbook (Hermes + Cloudflare Tunnel)

How to host the collaboration platform on **Hermes (Windows Server 2019)**
and give collaborators a plain **URL** (no client install) via **Cloudflare
Tunnel**.

## The model

```
collaborator browser
  https://study.<your-domain>  ──►  Cloudflare  ──(outbound tunnel)──►  cloudflared ─► uvicorn 127.0.0.1:8000
                                                          (on Hermes)        (on Hermes, the app)

laptop:  edit → commit → push          Hermes:  git pull + restart service  (auto-update task, every 5 min)
```

Everything collaborators touch runs on **Hermes**: uvicorn (the app) + the
cloudflared agent. The agent dials **out** to Cloudflare, so **no inbound
ports are opened** on your network. Auth stays password-mode (admin creates
accounts); the public URL just lands on the login page.

| | This deploy |
|---|---|
| Host | Hermes (Win Server 2019) |
| Public access | Cloudflare Tunnel (free, auto-HTTPS, no port-forward) |
| Auth | `TST_AUTH_MODE=password` (admin-created accounts) |
| TLS | terminated by Cloudflare; set `TST_HTTPS_ONLY=1` |
| Refresh-on-push | `git pull` + restart service (autopull task) |

Cost: Cloudflare Tunnel + account are **free**; the only cost is a domain
(~$10/yr) for a stable URL. (A throwaway `trycloudflare.com` URL needs no
domain but **changes every restart** — fine for a smoke test, not for
collaborators.)

---

## A. App service on Hermes

Requirements: **Python 3.12**, **git** (and later **cloudflared**). The web app
never touches IBKR, and since v4.134 neither does the **options collector** (section G —
it reads Massive over HTTPS from the same venv). Still build the venv with `py -3.12`
(`run_app.ps1` prefers it), never 3.14: `requirements.txt` keeps `ib_insync` for the
legacy by-hand seeder `deploy\iv_seed_ibkr.py`, and `ib_insync` cannot import on 3.14.

```powershell
# 1. Clone (first time)
git clone <repo-url> C:\TradeHunter-checkout
cd C:\TradeHunter-checkout\TradeHunter\dashboard_tst

# 2. Configure
copy app\.env.example app\.env
#   In app\.env set:
#     TST_SECRET_KEY  -> py -c "import secrets; print(secrets.token_hex(32))"
#     TST_AUTH_MODE=password
#     TST_ADMIN_EMAIL / TST_ADMIN_PASSWORD   (seeds your admin on first run)
#     TST_HTTPS_ONLY=1                        (served over Cloudflare HTTPS)
#   Options page (v4.134): the data comes from Massive (formerly Polygon.io) - section G.
#     TST_MASSIVE_API_KEY=<your key>   (Hermes only; app\.env is gitignored - never commit it)
#     TST_MASSIVE_QUOTES=0             (Options Starter has no bid/ask; 1 only on a plan with quotes)
#     TST_OPTIONS_CYCLE_MIN=15         (optional: minutes between the collector's passes in the session)
#   (TST_IBKR_PORT / TST_OPTIONS_COLLECTOR_CLIENT_ID / TST_OPTIONS_MAX_LINES are gone since v4.134,
#    TST_OPTIONS_SOURCE / _FALLBACK / TST_ALPACA_FEED / TST_IV_SEED_IBKR / TST_IBKR_PYTHON since
#    v4.133 - delete them from an older app\.env.)

# 3. First run (foreground sanity check) -> http://localhost:8000/health
powershell -ExecutionPolicy Bypass -File deploy\run_app.ps1

# 4. Run as a service (survives reboot/RDP); binds 127.0.0.1
powershell -ExecutionPolicy Bypass -File deploy\setup_hermes_webapp_task.ps1 -StartNow
```

`.env` and the SQLite DB are gitignored (per-PC). The app is bound to
**127.0.0.1** — only cloudflared (same host) reaches it.

---

## B. Public URL with Cloudflare Tunnel

Install cloudflared on Hermes (`winget install Cloudflare.cloudflared`, or
the `.msi` from Cloudflare's GitHub releases).

### Smoke test today (no domain, ephemeral URL)
```powershell
cloudflared tunnel --url http://localhost:8000
```
Prints a `https://<random>.trycloudflare.com` that proxies to the app. Open
it, confirm collaborators can reach the login page. The URL changes each run.

### Stable URL for collaborators (named tunnel — needs a domain on Cloudflare)
```powershell
cloudflared tunnel login                       # browser auth, one time
cloudflared tunnel create tst                  # creates tunnel + creds .json
cloudflared tunnel route dns tst study.<your-domain>
# create the config from the template:
#   copy deploy\cloudflared-config.example.yml  %USERPROFILE%\.cloudflared\config.yml
#   fill in <TUNNEL-ID>, creds path, hostname
cloudflared tunnel run tst                     # test in foreground
cloudflared service install                    # then run on boot as a service
```
Collaborators open `https://study.<your-domain>` — permanent, HTTPS, nothing
to install. Cloudflare's edge also absorbs bots/DDoS in front of the login.

---

## C. The "push from laptop → Hermes refreshes" loop

`uvicorn --reload` proved unreliable on synced/networked drives, so the
refresh step **restarts the service** instead.

```powershell
# Manual refresh after a push:
powershell -ExecutionPolicy Bypass -File deploy\update.ps1     # git pull --ff-only + restart

# Hands-off: poll + auto-refresh every 5 min
powershell -ExecutionPolicy Bypass -File deploy\setup_hermes_autopull_task.ps1 -StartNow
```
`update.ps1` pulls, reinstalls deps only if `requirements.txt` changed, and
restarts `TST-Dashboard-Web`. With the autopull task, you just push from the
laptop and Hermes reflects it within a few minutes.

> Polling, not a webhook: a tunnelled private server isn't reachable inbound
> by GitHub, so we poll `git pull`.

---

## D. Members

You (admin) log in at the URL and create accounts: **Admin → Create member**
(email + initial password). Share those; collaborators log in and use the
**Feedback** board to comment on the build as it goes.

---

## E. Checking status

`GET /status` (unauthenticated, non-sensitive): `{status, version, auth_mode,
db_ok, uptime_seconds}`.

```powershell
# on the server:
powershell -ExecutionPolicy Bypass -File deploy\status_check.ps1
# remotely, if reachable:
powershell -ExecutionPolicy Bypass -File deploy\status_check.ps1 -Target https://study.<your-domain>
```

---

## F. EDGAR earnings-filing reporter (on AI-Hermes, 192.168.1.162)

The EDGAR corpus (SEC 10-Q/10-K) is fetched by the Nous agent and stored on
**AI-Hermes** (the Windows file server), NOT on the Hermes web host. The web app
can't read that box, so AI-Hermes runs `deploy/report_edgar_health.py` (stdlib
only) which **folder-scans** the corpus — deriving each ticker's missing quarters
+ stub/absent MDs straight from the filenames (no DB, no network) — and POSTs to
`/api/ingest/edgar`. The Data Ingest page §3 then shows COMPLETE/GAPS/STUB.

Run ON **AI-Hermes** (PowerShell). The repo arrives via the same `git pull` /
Dropbox sync as the rest of TradeHunter.

```powershell
# 1. Configure — in app\.env (or as TST_ env vars) set:
#     TST_EDGAR_DIR=C:\HermesSync\MarketResearch\QuarterlyReport   (default if unset)
#     TST_INGEST_API_KEY=<same key the dashboard uses>
#     TST_DASHBOARD_URL=https://study.<your-domain>                (or the tunnel/LAN URL)

# 2. Smoke test (no POST) — confirms the folder scan works:
py dashboard_tst\deploy\report_edgar_health.py --dry-run --limit 20

# 3. One real push:
py dashboard_tst\deploy\report_edgar_health.py

# 4. Schedule it (a pure folder scan — run it after each seed/update run):
schtasks /Create /TN "TST-Edgar-Report" /TR ^
  "py C:\trading-skills\TradeHunter\dashboard_tst\deploy\report_edgar_health.py" ^
  /SC DAILY /ST 13:00 /F
```

The scan is local-only (no network, no DB, ~735 tickers in seconds) and soft-fail
throughout — an unreadable ticker folder is skipped, never breaks the push.

---

## G. Options data from Massive (on Hermes, v4.134 — Options v2)

> **v4.135 (2026-10-10): the Options page is BLANK** (to be rebuilt) and only this data
> pipeline stays. There is no "Refresh now", no status strip and no basket editor any more:
> the collector is the ONE reader of Massive, its universe is the tickers already in
> `option_basket`, and it is watched on the **Hermes tray** and in `state\options_collector.json`
> / `logs\options_collector.log`. The first start after the v4.135 deploy **rebuilds every
> basket ticker's history from Massive** (migration `7c1e5a9d2b40` purged the IBKR-era rows and
> reset `history_done`) — expect "reading history" for 30-50 min. The page-strip text below
> is history.

Since v4.134 every option and stock figure on the Options page comes from **Massive**
(formerly Polygon.io) — the user's decision of 2026-10-10 (`OPTIONS_V2_DESIGN.md` §13).
TradeHunter only FINDS the trade; the live price is checked and the order entered in IBKR
TWS. The earnings date stays on the free source (Yahoo). Nothing in the Options data path
touches IBKR any more: no IB Gateway, no weekday blackout, no clientId (89 is retired).

| Massive plan | Cost | What it gives | Used for |
|---|---|---|---|
| **Options Starter** | $29 / month | the whole-chain snapshot with greeks, IV, open interest and the day bar; **15 min delayed; NO bid/ask**; unlimited requests; daily bars of option contracts (expired ones too), 2 years | every chain read (so prices are estimated from each contract's IV); the IV30 history behind IV rank, rebuilt from option daily bars |
| **Stocks Basic** | free | end-of-day daily stock bars, 2 years, ~5 requests a minute | ATR, HV, 20-day volume, the stock price when the chain cannot give one |

(The free Options Basic plan cannot run the screener: no chain snapshot, no greeks / IV,
5 requests a minute.)

Two things read Massive, both server-side with the one key:

- **`TST-Options-Collector`** — `deploy\options_collector.py --forever`, the dashboard venv
  python, HTTPS to `api.massive.com`. Each 15 s tick: the **first-time history** of a new
  basket ticker first (2 years of Stocks Basic bars + about a year of IV30 rebuilt from
  option daily bars — 150-300 requests per ticker); then **session passes** — 09:30-16:00 ET
  on trading days, every `TST_OPTIONS_CYCLE_MIN` minutes (default 15), every basket ticker's
  chain (most-held first); then **one end-of-day pass** after 16:20 ET (the chain, the day's
  record into `option_chain_snapshot`, the Stocks Basic bars, the earnings date, the
  retention prune — a missed evening is caught up before the next open). It writes
  `opt_quote` / `opt_underlying` / `opt_underlying_daily` / `opt_refresh_log`, a heartbeat
  row (`opt_collector_status`) and `state\options_collector.json` (the Hermes tray reads it).
- **"Refresh now"** on a basket row (and in an opened trade) — the web app reads that one
  ticker at once (a few seconds), at most once per ticker per member per minute.
  *(Removed in v4.135 with the page.)*

### First install (Hermes, PowerShell, elevated)

1. Subscribe at massive.com to **Options Starter** and **Stocks Basic**, and copy the API
   key from the Massive dashboard.
2. Put the key in `app\.env` on Hermes — the whole line, no quotes:
   `TST_MASSIVE_API_KEY=<your key>`. `app\.env` is gitignored: the key lives only there —
   never in the repo, a URL, a script you paste elsewhere, or a chat. While there, delete
   the dead IBKR lines `TST_IBKR_PORT`, `TST_OPTIONS_COLLECTOR_CLIENT_ID`,
   `TST_OPTIONS_MAX_LINES` if present. `TST_MASSIVE_QUOTES=0` (the default) is right for
   Options Starter.
3. Run:

```powershell
cd C:\trading-skills\TradeHunter\dashboard_tst
notepad app\.env                                                     # add TST_MASSIVE_API_KEY=<your key>, save, close
.\.venv\Scripts\python.exe -m pip install -r app\requirements.txt    # nothing new for Massive (httpx is already in); keeps the venv in step
powershell -ExecutionPolicy Bypass -File deploy\setup_options_collector_task.ps1 -StartNow
Get-Content state\options_collector.json                             # state, pass, api_ok, history_pending, heartbeat
```

4. Restart the web app with the canonical deploy script (CLAUDE.md / section C): the web
   app reads `app\.env` only when it starts, so "Refresh now" and the admin's
   "TST_MASSIVE_API_KEY is not set on the server" badge see the key only after a restart.

The setup script warns (without printing it) when `TST_MASSIVE_API_KEY` is missing from
`app\.env`; the collector then runs, reports "TST_MASSIVE_API_KEY is not set on this PC"
on the strip and the tray, and looks again every 5 min. A key **replaced** in `app\.env`
needs the collector restarted (re-run the setup script with `-StartNow`). The task starts
at boot (1 min delay) and daily at 07:00 local (revives a dead copy only), restarts on
failure, no time limit; the collector writes `logs\options_collector.log` itself, rotated
at 5 MB with 5 old files kept. If the v4.127 Cboe nightly is still registered, disable it:
`schtasks /Change /TN TST-Options-Nightly /DISABLE`.

**The first run takes a while.** History comes first, so on the first deploy (~100 basket
tickers x 150-300 option-bar requests, plus Stocks Basic at 5 requests a minute) the
session passes wait roughly 30-50 min while the backfills run; the strip says "reading
history" meanwhile.

### After a pull

The canonical web-app restart (section C / CLAUDE.md) does NOT restart the collector — it is
a separate long-running task. **Re-run the setup script with `-StartNow` after any pull that
changes `app\services\opt_collector.py`, `opt_massive.py`, `massive.py`, `opt_store.py`,
`app\models.py` or `deploy\options_collector.py`**: it stops the running copy (and an
orphaned python child) and starts the new code.

```powershell
cd C:\trading-skills\TradeHunter\dashboard_tst
powershell -ExecutionPolicy Bypass -File deploy\setup_options_collector_task.ps1 -StartNow
```

### Watching it

**The Options page strip** (top of `/options`; v4.134 only — removed with the page in
v4.135, watch the tray below):

| Strip | Meaning |
|---|---|
| "Massive: running · pass 12 · 40/98 tickers · data 15 min delayed" (green) | a session pass is reading the baskets |
| "Massive: reading history · 3/98 tickers" (green) | first-time history of new tickers |
| "Massive: end-of-day pass · 60/98 tickers · data 15 min delayed" (green) | after 16:20 ET |
| "Massive: idle · pass 26 done · data 15 min delayed" (grey) | between passes, or the market is closed |
| "Collector error: TST_MASSIVE_API_KEY is not set on this PC" / "Collector error: Massive rejected the API key (HTTP 401)" / "Collector error: your Massive plan does not include ... (HTTP 403)" (red) | the collector cannot read Massive; the tray line also says what is paused and when it tries again |
| "Massive collector: no heartbeat for 9 min" (amber) | the task died or hangs |

Below it, always on Options Starter: *"prices are estimated from IV (no bid/ask on this
plan) - check live in TWS before entering"*; the two bid/ask rules are greyed out. An
administrator also sees "TST_MASSIVE_API_KEY is not set on the server" when the web app has
no key. The basket's Data column reads "16 min · Massive (delayed)".

**The Hermes tray** carries the same collector: e.g. `Options collector: running · pass 12 ·
40/98 · Massive delayed · EOD 2026-10-09 · hb 10s ago` — **green** running / idle /
history / eod; **amber** ERROR with the reason, stopped, or NO HEARTBEAT; tooltip `Opt p12`,
`Opt idle`, `Opt ERR`, `Opt stale 9m`.

**What the collector does with an error.** No key or a rejected key: everything waits,
looked at again every 5 min. A plan without an endpoint (HTTP 403): only that part pauses
(chain reads, history reads, or the end-of-day stock bars), the rest carries on, retried
every 5 min. Massive not reachable: everything waits, retried after 60 s doubling to 5 min.
One ticker failing: logged in `opt_refresh_log`, the loop moves on. A history with too
little data (a young listing, a ticker with no options) is retried after 30 min, doubling
to 6 h.

By hand - the venv python, no `py -3.12` needed: `.\.venv\Scripts\python.exe
deploy\options_collector.py --once -v`, `--history NVDA LRCX`, `--eod-now`. Since v4.137 the
collector holds a single-instance lock (`state\options_collector.lock`): a by-hand run exits 1 while
the task's copy holds it, so stop the task the same way as for the screener collector (section H,
"By hand") with `TST-Options-Collector` / `options_collector.py` in place of `TST-Options-Screener` /
`screener_collector.py`. Exit code 2 = Massive not usable for a one-off run (no key, the key
rejected, the plan lacks an endpoint, or Massive not reachable). A key corrected in `app\.env` is
picked up within 5 min without a restart (v4.137).

**First checks once the key is in** (none of this could be run on the laptop — there is no
key there):
1. The strip goes "reading history" -> "running" (US session) or "idle"; the tray line is green.
2. "Refresh now" on one ticker says "read from Massive: N contracts".
3. In the session, the Data column reads about "15-30 min · Massive (delayed)": every row of
   a snapshot is stamped with the read time minus the 15-min delay (not the contract's own
   last-trade time), so thinly traded strikes do not look stale.
4. After 16:20 ET the tray line shows `EOD <today>`.

## H. The Options Screener collector (on Hermes, v4.136)

The Options page (`/options`) is a Barchart-style screener over the **whole US options market**
Massive covers (`OPTIONS_SCREENER_DESIGN.md`). Its data comes from a second always-on Massive
collector, **`TST-Options-Screener`** (`deploy\screener_collector.py --forever`, the venv
python, the same `TST_MASSIVE_API_KEY` in `app\.env`, no IBKR, no clientId). It writes its own
database, `screener.db` beside `tst.db` (gitignored; `TST_SCREENER_DATABASE_URL` overrides it),
`state\screener_collector.json` (the tray's **Options screener** line) and
`logs\screener_collector.log` (5 MB x 5). The basket collector of section G keeps running beside
it, unchanged.

What it does: the universe each morning from 07:30 ET (Massive's option contracts within 60
days -> every optionable underlying); a **market pass** every `TST_SCREENER_CYCLE_MIN` (30) min
from 09:45 to 16:00 ET and one after 16:20 ET (every underlying's whole chain,
`TST_SCREENER_WORKERS` 8 threads, <= `TST_SCREENER_MAX_RPS` 40 requests/s); after 20:00 ET the
day's stock bars (Stocks Basic grouped daily) and the technicals; weekly the names / types /
exchanges; daily the earnings dates (Nasdaq); between passes the IV history of underlyings that
do not have it yet.

### First install (Hermes, PowerShell)

```powershell
cd C:\trading-skills\TradeHunter\dashboard_tst
.\.venv\Scripts\python.exe -m pip install -r app\requirements.txt     # numpy (new in v4.136)
powershell -ExecutionPolicy Bypass -File deploy\setup_screener_task.ps1 -StartNow
Start-Sleep 30
Get-Content state\screener_collector.json                               # state, pass, universe, history
```

Then restart the web app (the canonical script, section C) - it migrates `screener.db` and
loads the market in the background (~8 s per 1M contracts; a single uvicorn worker, ~400 MB
per 1M contracts, about double during a reload).

**The first day (v4.137).** Step 1 reads Massive's list of optionable stocks (~300-400 pages of
call contracts; the page shows "Step 1 of 2 ... page N (M stocks so far)"), and the stocks it finds
are filed as it goes; step 2 - the first market pass - starts with the first stocks found and grows
as the list grows, so **results appear within a few minutes** of a fresh start and fill in as the
pass goes. A failed page resumes where it stopped. The stock history (2 years of grouped daily bars
at 5 requests/min) takes ~3.5 h in the background, newest sessions first; the technicals fill in
hourly once the newest 260 sessions are in; the IV history of the whole market (~150-300
option-bar requests per underlying) takes ~12-20 h - IV rank reads "-" for an underlying until its
history is in. The Options page's data line and the tray show all of it, with time left.

### IV history from Massive's daily files (v4.138)

IV Rank and IV Percentile need each underlying's daily 30-day IV for the past year; Massive does
not store it. With the **Flat Files** key pair set, the collector builds it from Massive's options
day files (one file per trading day, the whole market, ~4 MB) - **about 2 years (~500 files,
~2 GB) in roughly 30-60 minutes**, newest first, then one file a day (out ~11:00 ET the next day;
taken from 11:15 ET). The files stay in `state\flatfiles\` (not in git): Starter serves a rolling
2 years, so a day once downloaded is kept for good. Without the keys the collector falls back to
the slow per-stock method (12-20 h for the market).

1. Massive website: Dashboard -> **Keys** -> the **Flat Files / S3** section -> Access Key ID and
   Secret Access Key (a separate pair from the API key).
2. On Hermes, `notepad app\.env` and add (no quotes, never anywhere else):
   `TST_MASSIVE_S3_KEY_ID=...` and `TST_MASSIVE_S3_SECRET=...`
3. `.\.venv\Scripts\python.exe -m pip install -r app\requirements.txt` (boto3), then restart the
   screener collector (`setup_screener_task.ps1 -StartNow`). A key added or changed later is
   re-read within 5 min.

Watch it on the Options page ("IV rank: building from daily files (187 / 500 days)") and on the
tray ("IV files 187/500 days, about 6 min"). It starts once the stock prices of those days are on
file (the stock lane, section H "The first day"). A by-hand one-off: the "By hand" sequence below
with `--flat-iv` in place of `--eod-now`.

### Contract history as Parquet (v4.139)

The collector also converts every day file into **Parquet** - one file per trading day, every
contract's daily open / high / low / close / volume / trades - for the Options page's **Contract
history** and the past dates of its **Volatility surface**. It needs no key and no Massive request:
only `pyarrow` (in `app\requirements.txt`; the web-app restart installs it into the venv) and the
day files already on Hermes. The ~500 files take about 10 minutes the first time, newest first; a
new day file is converted within a minute of its download. The folder: `TST_OPTION_HISTORY_DIR`,
else `option_history` beside `TST_PRICE_HISTORY_DIR` (`C:\HermesSync\MarketData\option_history`,
~1.5-3 GB for 2 years; Resilio carries it to the laptop for backtests), else
`dashboard_tst\state\option_history`. Watch it in **Settings -> Data Ingest -> Option History**
(download, IV filing and conversion, by month and by day) and on the tray ("Parquet 120/497 days,
about 6 min"). A read-only check on Hermes:

```powershell
cd C:\trading-skills\TradeHunter\dashboard_tst
.\.venv\Scripts\python.exe -m app.services.opt_history status
```

### Checking the volatility surface (v4.139)

A read-only check of the Options page's Volatility surface against its sources - run it any time
(Hermes, PowerShell; it writes nothing and needs no task stopped):

```powershell
cd C:\trading-skills\TradeHunter\dashboard_tst
.\.venv\Scripts\python.exe deploy\check_vol_surface.py AAPL MSFT SPY
```

Per symbol: 1 DISPLAY (the grid = the stored Massive IVs, PASS / FAIL), 2 MASSIVE/PRICE (Massive's IV
vs the IV solved from each contract's last trade - AGREES when 90 % of liquid near-the-money
contracts are within 2 points), 3 CALL/PUT (the call-minus-put gap by expiry bucket), 4 SAME
SESSION (Massive's end-of-day IV vs the IV solved from that session's daily file - PENDING until
the file is converted the next day ~11:15 ET), 5 PAST DAY (a past day's grid vs an independent
solve, PASS / FAIL), and a few contracts to compare with TWS's Implied Vol column. Exit 1 only when
1 or 5 fails.

**Against IBKR (check 6).** On the laptop, with TWS logged in (API enabled, port 7496), take a
read-only snapshot of IBKR's own implied volatility - market data only, clientId 90, no orders:

```powershell
cd D:\Dropbox\Claude\claude-skills\trading-skills\TradeHunter
py -3.12 dashboard_tst\deploy\ibkr_iv_snapshot.py AAPL MSFT SPY
```

It lands in `D:\HermesSync\MarketData\iv_check\` and Resilio carries it to Hermes; then on Hermes
add `--ibkr` (the newest snapshot) to the check above. Best within ~30 min of a Massive market pass
(the check prints the time gap: Massive reads are 15 min delayed, a pass every 30 min).

### After a pull

Re-run the setup script with `-StartNow` after any pull that changes
`app\services\scr_collector.py`, `scr_store.py`, `massive.py`, `opt_massive.py`, `flat_files.py`,
`scr_flativ.py`, `opt_history.py`, `app\screener_models.py`, `app\screener_db.py`,
`alembic_screener\` or `deploy\screener_collector.py` (the web-app restart does not restart this
collector; restart the web app FIRST when `app\requirements.txt` changed, so the venv has the new
packages):

```powershell
cd C:\trading-skills\TradeHunter\dashboard_tst
powershell -ExecutionPolicy Bypass -File deploy\setup_screener_task.ps1 -StartNow
```

The setup script registers three triggers: at boot (+1 min), daily 07:00 (revive) and, since v4.137,
every 15 min (revive a dead copy; a no-op while it runs). A start that fails (an import error, the
screener DB migration) writes a crash state that the page and the tray show, and `--forever` keeps
retrying every 5 min instead of exiting.

**After a pull that changes `dashboard_intraday\tray_status.py`**, restart the tray too (Hermes,
PowerShell in the RDP session, as Administrator):

```powershell
(Get-ScheduledTask -TaskName IntradayBot-Tray).Actions | Select-Object Execute, Arguments   # must show C:\trading-skills\TradeHunter\dashboard_intraday\tray_status.py
Get-CimInstance Win32_Process | Where-Object { ($_.Name -eq 'pythonw.exe' -or $_.Name -eq 'python.exe') -and $_.CommandLine -like '*tray_status.py*' } | ForEach-Object { Stop-Process -Id $_.ProcessId -Force -EA SilentlyContinue }
schtasks /End /TN IntradayBot-Tray
Start-Sleep 2
Start-ScheduledTask -TaskName IntradayBot-Tray
```

**By hand.** The collector holds a single-instance lock (`state\screener_collector.lock`, v4.137): a
by-hand run exits 1 while the task's copy holds it. Disable and stop the task, run, then re-enable
(Hermes, elevated PowerShell):

```powershell
cd C:\trading-skills\TradeHunter\dashboard_tst
Disable-ScheduledTask -TaskName TST-Options-Screener
schtasks /End /TN TST-Options-Screener
Get-CimInstance Win32_Process | Where-Object { $_.CommandLine -match 'screener_collector\.py' } | ForEach-Object { Stop-Process -Id $_.ProcessId -Force }
.\.venv\Scripts\python.exe deploy\screener_collector.py --eod-now -v
Enable-ScheduledTask -TaskName TST-Options-Screener
Start-ScheduledTask -TaskName TST-Options-Screener
```

Other one-off modes: `--once -v`, `--universe-now`, `--history NVDA LRCX`. Exit codes: 2 = Massive
not usable for a one-off run; 3 = `--history` had nothing it could read (the stock bars are not in
yet).

### Watching it

- **The Options page data line** (v4.137): the collector's live step in plain words with its
  progress and time left; green dot = working / idle; **amber** = no heartbeat for 5 min (any hour),
  stopped, a warning (e.g. a universe refresh failed - yesterday's list in use), or one part paused;
  **rose** = error, shown in a box in member words with the next retry time (admins also see the
  detail and what to do on Hermes). While there is nothing to screen, the results area explains which
  step is running.
- **The Hermes tray**: `Options screener: pass · cycle pass 12 1,234/4,512 · last pass 09:45 ET
  · universe 4,512 · IV history 1,204/4,512 · hb 20s ago` plus the collector's detail and time
  left - green working; amber error / stopped / no heartbeat for 5 min / `Scr WARN` (a warning, a
  pass that stored nothing); NOT RUNNING when it could not start; a pop-up notice on error and when
  the first pass finishes.
- Errors: no key or a rejected key -> state `error`, the key re-read from `app\.env` every 5 min;
  Massive not reachable -> paused, retried after 60 s doubling to 5 min; one underlying refused or
  failing is counted and skipped (a refused one is retried the next day) - only 25 refusals with no
  success pause the passes as a plan problem; a pass that stores nothing is not finished and is
  retried after 10 min doubling to 2 h; a pass cut short by a pause is not counted as finished and
  resumes.

---

## I. The Option Calculator lane (on Hermes, v4.151)

The Option Calculator page (`/calc`, `OPTION_CALCULATOR_DESIGN.md`) lets members save option
setups - their own legs, or just a target price and a worst-case price for TradeHunter to find the
legs. A third always-on process on Hermes, **`TST-Option-Calc`** (`deploy\option_calc_worker.py
--forever`, the venv python), keeps them current: once a minute it looks for the screener
collector's newest finished Massive market pass (section H) and recomputes every member's active
setups on it, writing the results to `tst.db` - so after each pass (every 30 min in market hours)
every saved setup shows fresh figures, stamped with the pass they came from. It needs no API key
and makes no Massive request (it reads only what the screener collector stored in `screener.db`),
no IBKR, no clientId. A setup it cannot compute (a leg no longer listed, no IV, an unknown ticker)
keeps the reason on the member's page and is tried again on the next pass. It writes
`state\option_calc_worker.json` (the tray's **Option calculator** line and Settings -> Data
Ingest -> Option Calculator read it) and `logs\option_calc_worker.log` (5 MB x 5). The two
collectors of sections G and H keep running beside it, unchanged.

### First install (Hermes, PowerShell, elevated)

Restart the web app first (the canonical script, section C) - its start runs the `alembic\`
migrations that create the option-calculator tables in `tst.db`. Then:

```powershell
cd C:\trading-skills\TradeHunter\dashboard_tst
powershell -ExecutionPolicy Bypass -File deploy\setup_option_calc_task.ps1 -StartNow
Start-Sleep 30
Get-Content state\option_calc_worker.json                               # state, last pass, setups
```

The setup script registers three triggers like section H's: at boot (+1 min), daily 07:00 (revive)
and every 15 min (revive a dead copy; a no-op while it runs). Restart on failure 3 times, 5 min
apart; no time limit.

### After a pull

The web-app restart does **not** restart this lane. Re-run the setup script with `-StartNow` after
any pull that changes `app\services\calc_*.py` (`calc_worker.py`, `calc_store.py`, `calc_chain.py`,
`calc_pair.py`), `app\services\option_calc.py` or `deploy\option_calc_worker.py`. When the same pull
brings `alembic\` migrations (new or changed option-calculator tables), restart the web app FIRST -
its start migrates `tst.db` - then the lane:

```powershell
cd C:\trading-skills\TradeHunter\dashboard_tst
powershell -ExecutionPolicy Bypass -File deploy\setup_option_calc_task.ps1 -StartNow
```

`-StartNow` ends the task, stops any leftover `option_calc_worker.py` python process and starts the
new code.

**After a pull that changes `dashboard_intraday\tray_status.py`**, restart the tray too (Hermes,
PowerShell in the RDP session, as Administrator) - the same commands as section H:

```powershell
(Get-ScheduledTask -TaskName IntradayBot-Tray).Actions | Select-Object Execute, Arguments   # must show C:\trading-skills\TradeHunter\dashboard_intraday\tray_status.py
Get-CimInstance Win32_Process | Where-Object { ($_.Name -eq 'pythonw.exe' -or $_.Name -eq 'python.exe') -and $_.CommandLine -like '*tray_status.py*' } | ForEach-Object { Stop-Process -Id $_.ProcessId -Force -EA SilentlyContinue }
schtasks /End /TN IntradayBot-Tray
Start-Sleep 2
Start-ScheduledTask -TaskName IntradayBot-Tray
```

**By hand.** The lane holds a single-instance lock (`state\option_calc_worker.lock`): a by-hand run
exits 1 while the task's copy holds it, and the 15-min trigger would restart the task. Disable and
stop the task, run one look, then re-enable (Hermes, elevated PowerShell):

```powershell
cd C:\trading-skills\TradeHunter\dashboard_tst
Disable-ScheduledTask -TaskName TST-Option-Calc
schtasks /End /TN TST-Option-Calc
Get-CimInstance Win32_Process | Where-Object { $_.CommandLine -match 'option_calc_worker\.py' } | ForEach-Object { Stop-Process -Id $_.ProcessId -Force }
.\.venv\Scripts\python.exe deploy\option_calc_worker.py --once -v     # one look, then exit
Enable-ScheduledTask -TaskName TST-Option-Calc
Start-ScheduledTask -TaskName TST-Option-Calc
```

### Watching it

- **The Hermes tray**: `Option calculator: idle · 7 setups · last computed 14:32 ET on pass 812
  · hb 20s ago` (while it works: `computing 3 setups (of 7)`; when some setups on the last run
  could not be computed: `· 1 setup could not be computed`), plus the lane's own sentence on a second
  line - green working; amber `ERROR` (the reason follows), `STOPPED`, or `NO HEARTBEAT for 7m ... is
  TST-Option-Calc running?` (no word from it for 5 min; `NOT RUNNING - <reason>` when its last word
  was an error); grey when it does not run on this PC (the laptop). Tooltip: `Calc idle`,
  `Calc 3 due`, `Calc ERR`, `Calc stale 7m`. A pop-up notice when it goes into error or stops
  reporting.
- **Settings -> Data Ingest -> Option Calculator** (admins): state and the lane's sentence, setups
  kept up to date, setups with a problem, results in the last 24 h, the market pass and when it was
  last computed, the last error in red, and how to start it when it is not running. Refreshes every
  30 s while the tab is open.
- The state file: `Get-Content state\option_calc_worker.json`.
- The log: `Get-Content logs\option_calc_worker.log -Tail 40 -Wait`.
- "Waiting for the screener collector's first market pass" means section H has not finished a pass
  yet - look there first.

---

## J. Interpolated history (TST-CM-History) (on Hermes, v4.281)

The Interpolated surface (`/options`, second tab) shows each cell's day-by-day history on hover.
Built on demand, that history scans every day file of the window (~250 files) the first time a stock
is looked at - slow. A fourth always-on process on Hermes, **`TST-CM-History`**
(`deploy\cm_history_worker.py --forever`, the venv python), computes it AHEAD: for every ticker in
an option basket or a watchlist it keeps every cell of the Interpolated grid, for every converted
session of about the last 400 days, in one Parquet file per ticker under
`<option history root>\cm\<SYM>.parquet` (`app\services\vol_cm_store.py`). A hover then reads the
stored rows at once, and the tiles colour against their own past. Once a minute it looks for
sessions a ticker's file lacks - a ticker newly added (backfilled, newest day first) or the session
the screener collector converted overnight (section H) - and computes each such day ONCE for all
the tickers that need it. It makes **no Massive request**, needs no API key, no IBKR, no clientId:
it reads only the converted day files and the stock closes in `screener.db`. It writes
`state\cm_history.json` (the tray's **Interpolated history** line and Settings -> Data Ingest ->
Interpolated history read it) and `logs\cm_history_worker.log` (5 MB x 5). The first backfill of
many tickers takes a while (seconds per ticker-day); the card shows how many days are left.

### First install (Hermes, PowerShell, elevated)

```powershell
cd C:\trading-skills\TradeHunter\dashboard_tst
powershell -ExecutionPolicy Bypass -File deploy\setup_cm_history_task.ps1 -StartNow
Start-Sleep 30
Get-Content state\cm_history.json
```

The setup script registers two triggers: at boot (+1 min) and every 15 min (revive a dead copy; a
no-op while it runs). Restart on failure 3 times, 5 min apart; no time limit.

### After a pull

The web-app restart does **not** restart this lane. Re-run the setup script with `-StartNow` after
any pull that changes `app\services\cm_history_worker.py`, `app\services\vol_cm_store.py`,
`app\services\vol_cm*.py`, `app\services\vol_surface.py` or `deploy\cm_history_worker.py`:

```powershell
cd C:\trading-skills\TradeHunter\dashboard_tst
powershell -ExecutionPolicy Bypass -File deploy\setup_cm_history_task.ps1 -StartNow
```

`-StartNow` ends the task, stops any leftover `cm_history_worker.py` python process and starts the
new code. A pull that changes `dashboard_intraday\tray_status.py` needs the tray restarted too
(section I, "After a pull").

**By hand.** The lane holds a single-instance lock (`state\cm_history_worker.lock`): a by-hand run
exits 2 while the task's copy holds it, and the 15-min trigger would restart the task. Disable and
stop the task, run once (here for two tickers only), then re-enable (Hermes, elevated PowerShell):

```powershell
cd C:\trading-skills\TradeHunter\dashboard_tst
Disable-ScheduledTask -TaskName TST-CM-History
schtasks /End /TN TST-CM-History
.\.venv\Scripts\python.exe deploy\cm_history_worker.py --once --symbols AAPL,NVDA -v
Enable-ScheduledTask -TaskName TST-CM-History
Start-ScheduledTask -TaskName TST-CM-History
```

Without `--symbols`, `--once` computes everything pending for the baskets and watchlists, then exits.

### Watching it

- **The Hermes tray**: `Interpolated history: idle · 48 tickers stored · newest 2026-11-27 · hb 20s
  ago` (while it works: `working on 2026-11-20 (12 of 180 days)`), plus the lane's own sentence on a
  second line - green working; amber `ERROR` (the reason follows), `STOPPED`, or `NO HEARTBEAT for
  7m ... is TST-CM-History running?`; grey when it does not run on this PC (the laptop). Tooltip:
  `CM idle`, `CM 12/180`, `CM ERR`, `CM stale 7m`. A pop-up notice when it goes into error or stops
  reporting.
- **Settings -> Data Ingest -> Interpolated history** (admins): state and the lane's sentence, the
  tickers to keep and stored, the days still to compute, the newest converted session and the
  newest stored day, each ticker's days / first / last ("not stored yet" for a new one), the last
  error in red, and how to start it when it is not running. Refreshes every 30 s while the tab is
  open.
- The state file: `Get-Content state\cm_history.json`.
- The log: `Get-Content logs\cm_history_worker.log -Tail 40 -Wait`.
- A day whose file cannot be read is skipped for 5 min (the reason in the log and the card) and the
  other days go on.

---

## Notes / guardrails

- **Isolation:** the app is genuinely public now (auth-gated). It holds no
  broker credentials and opens no IBKR session (its one vendor secret is the Massive
  data key in `app\.env`, v4.134), but running it on a **separate
  VM** from the trading "Hermes" VM is the cleaner choice (DESIGN.md).
- **Google login (Path A):** now that there's a real HTTPS domain, you could
  switch `TST_AUTH_MODE=google`. Password mode is fine; your call.

## Troubleshooting
- **`/health` works locally but the public URL 502s** — cloudflared can't
  reach the app: confirm the web-app task is Running and bound to `:8000`.
- **trycloudflare URL keeps changing** — expected; use a named tunnel.
- **Admin login fails** — admin is seeded only on first startup when
  `TST_ADMIN_EMAIL`+`TST_ADMIN_PASSWORD` are set and no such user exists; set
  them, delete an empty `tst.db`, restart.
