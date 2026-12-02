"""System-tray icon showing ingest status.

Runs on either laptop or Hermes (same code; reads cfg.data_root). The icon
color tells you at-a-glance whether the ingest is actively writing, paused,
stopped, or unknown.

Color states:
  GREEN   actively writing      (last ingest_log entry within 60s)
  YELLOW  idle / between symbols (last entry 60s - 10 min ago)
  RED     stopped / stale       (last entry > 10 min ago, or no process)
  GRAY    unknown               (no log file, can't determine)

The tooltip and the Show Status window also carry the Options collector
(dashboard_tst, task TST-Options-Collector - it reads Massive, formerly Polygon.io)
from its heartbeat file dashboard_tst/state/options_collector.json: state, pass,
last end-of-day date, heartbeat age - green running / idle / history / eod, amber
error (e.g. the Massive key missing or rejected) / stopped / no heartbeat for 5 min,
grey no file (the collector does not run on this PC).
They also carry the Options Screener collector (dashboard_tst, task
TST-Options-Screener - the whole US options market from Massive) from
dashboard_tst/state/screener_collector.json: state, the walk's page, the pass in
progress (percent + time left), the last pass time, universe size, stock days and IV
history to go, heartbeat age, plus the collector's own sentence on a second line -
green working; amber error / stopped / a warning / NOT RUNNING (no heartbeat for
5 min) / NEVER CHECKED IN (no state file, an error in its log); grey no file. A toast
fires when it goes into error or stops reporting, and once when the first market
pass finishes.
And the Option Calculator lane (dashboard_tst, task TST-Option-Calc - recomputes the
members' saved option setups after each Massive pass) from
dashboard_tst/state/option_calc_worker.json: idle / computing N setups, active setups,
last computed time (ET) and pass, setups that could not be computed, heartbeat age,
plus the lane's own sentence - green working; amber error / stopped / NOT RUNNING (no
heartbeat for 5 min); grey no file. A toast fires when it goes into error or stops
reporting.
And the Interpolated history lane (dashboard_tst, task TST-CM-History, v4.281 - keeps the
Interpolated surface's day-by-day history per ticker) from dashboard_tst/state/cm_history.json:
idle / working on a day (N of M days), tickers stored, newest converted session, heartbeat
age, plus the lane's own sentence - green working; amber error / stopped / NOT RUNNING (no
heartbeat for 5 min); grey no file. A toast fires when it goes into error or stops reporting.

Right-click menu:
  - Show Status        : popup notification with current symbol + progress
  - Open Log File      : opens ingest_log.jsonl in default editor
  - Open Watcher Log   : opens the most recent _ingest_*.log
  - Refresh Now        : force immediate poll
  - Quit               : exit the tray app

Polls ingest_log.jsonl every 30s. No IBKR or network calls — just file reads.

Launch:
    py -3.12 dashboard/tray_status.py

To auto-start at Windows login:
    Create a shortcut to this script in:
    %APPDATA%\\Microsoft\\Windows\\Start Menu\\Programs\\Startup\\

Dependencies: pystray + Pillow (added to requirements.txt).
"""
from __future__ import annotations

import json
import os
import re
import queue
import sys
import threading
import time
from datetime import datetime, timezone
from pathlib import Path

# --- TradeHunter bootstrap ---
_root = Path(__file__).resolve().parent
while _root != _root.parent and not (_root / "SKILL.md").exists():
    _root = _root.parent
SKILL_DIR = _root
for _p in [str(_root)] + [str(_root / s) for s in
        ("scripts", "resources", "strategy", "execution",
         "journal", "review", "dashboard")]:
    if _p not in sys.path:
        sys.path.insert(0, _p)
del _root, _p
# ---

try:
    import pystray  # type: ignore
    from PIL import Image, ImageDraw, ImageFont  # type: ignore
except ImportError as exc:
    sys.exit(
        f"Missing dependency: {exc}\n"
        "Install with: py -3.12 -m pip install pystray Pillow"
    )


def _load_bold_font(size_px: int):
    """Find a bold TrueType font for the percentage label.

    Tries Segoe UI Bold first (default on every modern Windows including
    Server 2019), then Arial Bold, falls back to PIL's bitmap font.
    The bitmap fallback won't scale, but at least the icon still renders."""
    for name in ("seguibd.ttf", "arialbd.ttf", "tahomabd.ttf"):
        try:
            return ImageFont.truetype(name, size_px)
        except Exception:
            continue
    return ImageFont.load_default()

from _common import get_data_root  # noqa: E402

# ---- Tuning ----

POLL_INTERVAL_SEC = 30        # how often to re-check ingest_log.jsonl
HEARTBEAT_INTERVAL_SEC = 1.0  # how fast the icon pulses when state == 'running'
RUNNING_THRESHOLD_SEC = 60    # last entry < 60s ago → actively writing
IDLE_THRESHOLD_SEC = 600      # last entry < 10 min → idle (between symbols)
                              # last entry > 10 min → stopped
# Liveness thresholds for an ACTIVE ingest run (used by the window's live line).
# Generous, because weekend items are ~68s apart and a big/slow IBKR request can
# take minutes — so a gap of a few minutes is NORMAL, not stalled. "Stalled" is
# reserved for genuinely frozen (no item for ~20 min while a run is active).
RUN_OK_SEC = 300              # < 5 min since last item → running (green)
RUN_SLOW_SEC = 1200           # 5–20 min → running but slow (amber); >20 → stalled (red)

# Milestone tracking — fire a Windows toast notification when these thresholds
# are crossed (only once per threshold, persisted in state/tray_milestone.json).
LOOKBACK_HOURS = 72           # window for counting "current run" symbols
COUNT_MILESTONES = [50, 100, 250, 500, 1000]   # symbols-done thresholds
MILESTONE_STATE_PATH = SKILL_DIR / "state" / "tray_milestone.json"


# ---- Progress + milestone tracking ----

def _load_milestone_state(iteration_key: str | None = None) -> dict:
    """Read which milestones have already been notified for the current
    iteration. State is keyed by `iteration_key` (the watcher log filename)
    so a supervisor restart -> new _ingest_*.log -> milestone state resets
    automatically and toasts re-fire as the new iteration crosses 50/100/...
    again.

    Schema on disk:
      {'iteration_key': '<filename>',
       'counts_fired': [50, 100, ...],
       'letters_done': ['A', 'B', ...]}

    If the on-disk key doesn't match the live iteration_key, treat as fresh
    state. Returns empty state if file missing/corrupt or key mismatch.
    """
    if MILESTONE_STATE_PATH.exists():
        try:
            state = json.loads(MILESTONE_STATE_PATH.read_text(encoding="utf-8"))
            if iteration_key is None or state.get("iteration_key") == iteration_key:
                return state
        except Exception:
            pass
    return {"iteration_key": iteration_key, "counts_fired": [], "letters_done": []}


def _save_milestone_state(state: dict) -> None:
    try:
        MILESTONE_STATE_PATH.parent.mkdir(parents=True, exist_ok=True)
        MILESTONE_STATE_PATH.write_text(json.dumps(state), encoding="utf-8")
    except Exception:
        pass


RUN_GAP_THRESHOLD_SEC = 3600   # legacy fallback: 1-hour gap = a different run.
                               # Only used when no _ingest_*.log is present to
                               # tell us the exact iteration boundary.

UNIVERSE_FALLBACK_PATH = SKILL_DIR / "resources" / "universe_full.txt"

# Filename format: _ingest_<tf_label>_<days>d_<YYYYMMDD>_<HHMMSS>.log
# (see scripts/wait_and_ingest.py — the watcher writes one of these per
# iteration, in local time per strftime).
_INGEST_LOG_TS_RE = re.compile(r'_(\d{8})_(\d{6})\.log$')


def _latest_iteration() -> tuple[str, datetime] | None:
    """Find the most-recent watcher iteration's identity + start time.

    Each iteration of `wait_and_ingest.py` creates a fresh `_ingest_*.log`
    file. We glob those, sort by the YYYYMMDD_HHMMSS embedded in the
    filename, return (filename, iteration_start_utc) for the latest.

    Why this matters: when the supervisor restarts (em-dash crash, OOM,
    Ctrl+C, etc.), the new iteration's progress should start from zero --
    NOT inherit the dead iteration's 90+ syms still sitting in the
    72-hour `ingest_log.jsonl` lookback window. The watcher log file is
    the cleanest signal of "this iteration began at T".

    Returns None if no _ingest_*.log files exist, in which case the
    caller falls back to the legacy 1-hour-gap rule.
    """
    try:
        candidates: list[tuple[str, str]] = []
        for p in get_data_root().glob("_ingest_*.log"):
            m = _INGEST_LOG_TS_RE.search(p.name)
            if m:
                candidates.append((m.group(1) + m.group(2), p.name))
        if not candidates:
            return None
        candidates.sort(reverse=True)
        stamp, fname = candidates[0]
        # Filename strftime is local time per wait_and_ingest.py; convert to
        # UTC via Python's naive->aware->UTC chain.
        local_naive = datetime.strptime(stamp, "%Y%m%d%H%M%S")
        local_aware = local_naive.astimezone()       # interpret as local tz
        utc_start = local_aware.astimezone(timezone.utc)
        return fname, utc_start
    except Exception:
        return None


def _target_universe_size() -> int:
    """Best estimate of the in-progress ingest's total universe size.

    Returns max(daily_parquet_count, universe_full_txt_line_count), so:
      * Fresh seed (daily=0..N still growing)         -> universe_full count wins
      * Post-complete (daily fully populated)         -> daily count wins
      * Partial-sync (daily=1 from Resilio crumb)     -> universe_full count wins
      * Both unavailable                              -> 1519 legacy floor

    Trade-off: a narrow `--universe journal` run (~50 syms) still gets the
    universe_full denominator, which under-reports % for that case. The
    proper fix is to have wait_and_ingest.py publish the exact target to
    state/ -- left for a follow-up if the narrow-universe view matters.
    """
    daily_n = 0
    try:
        import bars_store  # type: ignore
        daily_n = len(bars_store.list_symbols("daily"))
    except Exception:
        pass
    file_n = 0
    try:
        if UNIVERSE_FALLBACK_PATH.exists():
            file_n = sum(
                1 for line in UNIVERSE_FALLBACK_PATH.read_text(encoding="utf-8").splitlines()
                if line.strip() and not line.strip().startswith("#")
            )
    except Exception:
        pass
    return max(daily_n, file_n) or 1519


# Pre-flight denominator parser. The watcher log file emits a line like
#     [pre-flight] 47 unique symbols need work
# at the top of every iteration when bulk_update runs with skip_up_to_date.
# That count is the right "X / N" denominator for this iteration — much
# better than the full universe size, which makes "1 / 1518 (0.1%)" look
# like nothing has happened even when the pre-flight skipped 1471 already-
# deep symbols.
#
# Matched against the watcher log inside its data_root, NOT the supervisor
# log (which doesn't capture the watcher's stdout since 2026-05-26's
# log_callback refactor routed it back through the watcher's own log()).
_PREFLIGHT_SYMS_RE = re.compile(r"\[pre-flight\]\s+(\d+)\s+unique symbols need work")
_preflight_cache: dict[str, tuple[float, int | None]] = {}


def _work_symbols_from_iteration_log(log_name: str) -> int | None:
    """Read the watcher log file `log_name` (basename, inside data_root)
    and return the pre-flight `unique symbols need work` count, or None
    if the line isn't present yet (older log format, or pre-flight still
    running).

    Cached by (path, mtime) — only re-parses when the file has actually
    changed. The pre-flight summary lands once at the very start of an
    iteration, so a cache hit after first parse is the common case.
    """
    if not log_name:
        return None
    try:
        log_path = get_data_root() / log_name
        if not log_path.exists():
            return None
        mtime = log_path.stat().st_mtime
    except OSError:
        return None
    cached = _preflight_cache.get(log_name)
    if cached and cached[0] == mtime:
        return cached[1]
    # Parse first ~80 lines — pre-flight summary lands within the first few
    # lines of a new iteration's log; cap is a defensive bound.
    n_work_symbols: int | None = None
    try:
        with log_path.open("r", encoding="utf-8", errors="replace") as f:
            for i, line in enumerate(f):
                if i > 80:
                    break
                m = _PREFLIGHT_SYMS_RE.search(line)
                if m:
                    n_work_symbols = int(m.group(1))
                    break
    except OSError:
        pass
    _preflight_cache[log_name] = (mtime, n_work_symbols)
    return n_work_symbols


# Per-item progress from the watcher text log. Each work item logs a line like
#   [2026-06-07 07:20:29]   [450/563]  WRLD   3min   update(depth=249d ok)  +0 bars
# These exist for EVERY item regardless of whether bars were written — so they
# reflect real activity even on a weekend when every fetch is +0 (the case where
# get_progress(), which counts bars WRITTEN, sits at 0 and looks "stuck").
_ITEM_RE = re.compile(r"\[(\d+)/(\d+)\]\s+(\S+)\s+(\S+)\s+.*?\+(\d+)\s+bars")
_DONE_RE = re.compile(r"\bDONE:\s*(\d+)\s*bars written")
_item_cache: dict[str, tuple[float, dict | None]] = {}


def get_item_progress() -> dict | None:
    """Item-level progress for the current iteration's watcher log: items
    processed / total + NEW bars produced + finished flag. None if no log.

    Keys: items_done, items_total, new_bars, latest_sym, latest_tf, finished,
    mtime (epoch of last log write, for liveness)."""
    it = _latest_iteration()
    if it is None:
        return None
    log_name, _ = it
    try:
        p = get_data_root() / log_name
        mtime = p.stat().st_mtime
    except OSError:
        return None
    cached = _item_cache.get(log_name)
    if cached and cached[0] == mtime:
        return cached[1]
    done_i = total = new_bars = 0
    latest_sym = latest_tf = None
    finished = False
    try:
        with p.open("r", encoding="utf-8", errors="replace") as f:
            for line in f:
                m = _ITEM_RE.search(line)
                if m:
                    done_i = int(m.group(1)); total = int(m.group(2))
                    latest_sym = m.group(3); latest_tf = m.group(4)
                    nb = int(m.group(5))
                    if nb > 0:
                        new_bars += nb
                elif _DONE_RE.search(line):
                    finished = True
    except OSError:
        return None
    result = {
        "items_done": done_i, "items_total": total, "new_bars": new_bars,
        "latest_sym": latest_sym, "latest_tf": latest_tf,
        "finished": finished or (total > 0 and done_i >= total),
        "mtime": mtime,
    }
    _item_cache[log_name] = (mtime, result)
    return result


def get_progress() -> dict:
    """Count symbols touched in the CURRENT iteration, identify the current
    letter, and compute approximate rate / ETA.

    Iteration boundary (preferred): the start timestamp of the latest
    `_ingest_*.log` file in data_root. Each call to wait_and_ingest.py
    creates a fresh one, so when the supervisor relaunches the watcher,
    the iteration boundary moves with it. Progress, rate, and ETA all
    reset cleanly per supervisor iteration.

    Iteration boundary (fallback): if no `_ingest_*.log` exists (e.g.,
    user ran ibkr_history.py directly without the supervisor), fall back
    to the legacy 1-hour-gap detection over a LOOKBACK_HOURS window.

    Returns:
      symbols_done   : int  — unique symbols touched in current iteration
      letters_done   : list[str]  — first-letter groups we've moved past
      current_letter : str | None
      latest_symbol  : str | None — actual chronologically-last ingest entry
      rate_per_hour  : float | None
      eta_hours      : float | None
      run_started_at : str | None — ISO UTC start of current iteration
      iteration_key  : str | None — filename of the watcher log (used to
                       key milestone state so restarts re-fire toasts)
      target         : int  — denominator (see _target_universe_size)
      progress_fraction : float in [0, 1]
      overshoot      : bool — True iff symbols_done > target (denominator
                       is wrong, UI shouldn't render 100% with confidence)
      last_write_at  : str | None — ISO UTC of chronologically-last ingest
                       entry, so the Tk window can show a live "Ns ago"
                       counter between refreshes
    """
    EMPTY = {
        "symbols_done": 0, "letters_done": [],
        "current_letter": None, "latest_symbol": None,
        "rate_per_hour": None, "eta_hours": None,
        "run_started_at": None, "iteration_key": None,
        "target": 0, "target_source": "universe",
        "progress_fraction": 0.0, "overshoot": False,
        "last_write_at": None,
    }
    log_path = get_data_root() / "ingest_log.jsonl"
    if not log_path.exists():
        return EMPTY

    iteration = _latest_iteration()
    if iteration is not None:
        iteration_key, iteration_start_utc = iteration
        cutoff = iteration_start_utc.timestamp()
    else:
        iteration_key = None
        cutoff = datetime.now(timezone.utc).timestamp() - LOOKBACK_HOURS * 3600

    raw: list[tuple[datetime, str]] = []   # (ts, symbol) chronological
    try:
        with log_path.open(encoding="utf-8") as f:
            for line in f:
                try:
                    e = json.loads(line)
                    ts = datetime.fromisoformat(e["ts"])
                    if ts.timestamp() < cutoff:
                        continue
                    raw.append((ts, e["symbol"]))
                except Exception:
                    continue
    except Exception:
        pass

    if not raw:
        return EMPTY

    # Bound to the current iteration:
    #   - watcher log found  -> raw is already filtered to entries since the
    #     iteration start; use it as-is
    #   - no watcher log     -> apply legacy 1-hour-gap rule as a fallback
    if iteration is None:
        run_start_idx = 0
        for i in range(len(raw) - 1, 0, -1):
            gap_sec = (raw[i][0] - raw[i - 1][0]).total_seconds()
            if gap_sec > RUN_GAP_THRESHOLD_SEC:
                run_start_idx = i
                break
        current_run = raw[run_start_idx:]
    else:
        current_run = raw

    # First-appearance order within the current iteration only
    seen: set[str] = set()
    syms_in_order: list[tuple[str, datetime]] = []
    for ts, sym in current_run:
        if sym not in seen:
            seen.add(sym)
            syms_in_order.append((sym, ts))

    if not syms_in_order:
        return EMPTY

    # Latest = chronologically-last ingest entry, NOT syms_in_order[-1]
    # (which would freeze whenever the latest entries are repeats of
    # already-seen symbols).
    latest_ts, latest_symbol = current_run[-1]
    current_letter = latest_symbol[0].upper() if latest_symbol else None
    letters_seen = sorted({s[0].upper() for s, _ in syms_in_order})
    letters_done = [L for L in letters_seen if current_letter and L < current_letter]

    first_ts = syms_in_order[0][1]
    elapsed_hours = (latest_ts - first_ts).total_seconds() / 3600
    rate_per_hour = (len(syms_in_order) / elapsed_hours) if elapsed_hours > 0.1 else None
    # Prefer the iteration's pre-flight work-symbol count as the denominator.
    # When skip_up_to_date is in effect (the watcher's default since
    # 2026-05-26), most symbols are skipped and the right denominator is
    # "unique symbols that still need a fetch", not the full universe size.
    # Falls back to the universe size when the pre-flight line isn't found
    # in the log (legacy iteration logs, or pre-flight still computing).
    target_source = "universe"
    target = None
    if iteration_key:
        n_work_syms = _work_symbols_from_iteration_log(iteration_key)
        if n_work_syms is not None and n_work_syms > 0:
            target = n_work_syms
            target_source = "pre-flight"
    if target is None:
        target = _target_universe_size()
    eta_hours = None
    if rate_per_hour and rate_per_hour > 0:
        remaining = max(0, target - len(syms_in_order))
        eta_hours = remaining / rate_per_hour

    raw_fraction = (len(syms_in_order) / target) if target > 0 else 0.0
    overshoot = len(syms_in_order) > target > 0
    progress_fraction = max(0.0, min(1.0, raw_fraction))

    return {
        "symbols_done": len(syms_in_order),
        "letters_done": letters_done,
        "current_letter": current_letter,
        "latest_symbol": latest_symbol,
        "rate_per_hour": rate_per_hour,
        "eta_hours": eta_hours,
        "run_started_at": first_ts.isoformat(),
        "iteration_key": iteration_key,
        "target": target,
        "target_source": target_source,
        "progress_fraction": progress_fraction,
        "overshoot": overshoot,
        "last_write_at": latest_ts.isoformat(),
    }


def _check_and_fire_milestones(icon, prog: dict) -> None:
    """Compare current progress against persisted milestone state.
    Fire ONE Windows notification per crossed milestone, persist what fired.

    Milestone state is keyed by iteration -- when the supervisor restarts
    and a new _ingest_*.log appears, prog['iteration_key'] changes,
    _load_milestone_state returns fresh state, and milestones re-fire as
    the new iteration crosses each threshold."""
    iteration_key = prog.get("iteration_key")
    state = _load_milestone_state(iteration_key)
    state["iteration_key"] = iteration_key   # persist the key even if no new fires
    fired_any = False

    # Count-based milestones
    counts_fired = set(state.get("counts_fired", []))
    for threshold in COUNT_MILESTONES:
        if prog["symbols_done"] >= threshold and threshold not in counts_fired:
            icon.notify(
                f"{prog['symbols_done']} symbols done — currently on "
                f"{prog['latest_symbol']} (letter {prog['current_letter']}).",
                title=f"Ingest milestone: {threshold} symbols",
            )
            counts_fired.add(threshold)
            fired_any = True
    state["counts_fired"] = sorted(counts_fired)

    # Letter-completion milestones
    letters_done_now = set(prog["letters_done"])
    letters_already_announced = set(state.get("letters_done", []))
    newly_done = letters_done_now - letters_already_announced
    for letter in sorted(newly_done):
        eta_msg = ""
        if prog.get("eta_hours") is not None:
            eta_msg = f" ETA {prog['eta_hours']:.0f}h."
        icon.notify(
            f"Letter {letter} done. Now on {prog['current_letter']}.{eta_msg}",
            title=f"Ingest milestone: letter {letter} complete",
        )
        fired_any = True
    state["letters_done"] = sorted(letters_done_now | letters_already_announced)

    if fired_any:
        _save_milestone_state(state)


def reset_milestone_state() -> None:
    """Clear persisted milestone state. Called via right-click menu when the
    user wants to re-announce milestones on the next thresholds crossed
    (e.g., after a manual rerun)."""
    try:
        if MILESTONE_STATE_PATH.exists():
            MILESTONE_STATE_PATH.unlink()
    except Exception:
        pass


# ---- Status snapshot ----

def get_ingest_status() -> dict:
    """Read ingest_log.jsonl and return current ingest state."""
    log_path = get_data_root() / "ingest_log.jsonl"
    if not log_path.exists():
        return {
            "state": "unknown",
            "msg": "no ingest log",
            "tooltip": "no ingest log file yet",
        }

    try:
        last_line = None
        with log_path.open(encoding="utf-8") as f:
            for line in f:
                if line.strip():
                    last_line = line
        if not last_line:
            return {
                "state": "unknown",
                "msg": "log empty",
                "tooltip": "ingest_log.jsonl is empty",
            }

        entry = json.loads(last_line)
        ts = datetime.fromisoformat(entry["ts"])
        age_sec = (datetime.now(timezone.utc) - ts).total_seconds()

        if age_sec < RUNNING_THRESHOLD_SEC:
            state = "running"
        elif age_sec < IDLE_THRESHOLD_SEC:
            state = "idle"
        else:
            state = "stopped"

        sym = entry.get("symbol", "?")
        bars = entry.get("bars_added", 0)
        err = entry.get("error", "")

        # Pull current-run progress (count + current letter) for the tooltip.
        # Cheap-ish — re-reads the same log we just scanned. Wrapped in try
        # so a glitch here doesn't break the basic status display.
        try:
            prog = get_progress()
            done = prog["symbols_done"]
            cur_letter = prog["current_letter"] or "?"
            n_letters_done = len(prog["letters_done"])
        except Exception:
            prog = None
            done = 0
            cur_letter = "?"
            n_letters_done = 0

        # Progress fraction for the tooltip — "X / N (Y%)" framing makes it
        # read as a progress bar rather than a raw counter.
        target = (prog or {}).get("target", 0)
        pct = int(100 * (prog or {}).get("progress_fraction", 0.0)) if prog else 0
        prog_str = f"{done}/{target} ({pct}%)" if target > 0 else f"{done} syms"

        # Tooltip — Windows truncates ~127 chars, keep compact
        if state == "running":
            tooltip = (
                f"{sym} | {prog_str} | letter {cur_letter} "
                f"({n_letters_done} done) | +{bars} bars"
            )
        elif state == "idle":
            tooltip = (
                f"{sym} | {prog_str} | letter {cur_letter} "
                f"| {age_sec/60:.0f}m idle"
            )
        else:
            tooltip = (
                f"{sym} | {prog_str} | stalled {age_sec/60:.0f}m"
            )
        if err:
            tooltip = f"ERR: {err[:50]}"

        return {
            "state": state,
            "msg": tooltip,
            "tooltip": tooltip,
            "last_symbol": sym,
            "last_ts": ts.isoformat(),
            "age_sec": age_sec,
            "bars_added": bars,
            "error": err,
            "progress": prog,
        }
    except Exception as exc:
        return {
            "state": "unknown",
            "msg": f"error: {exc}",
            "tooltip": f"status read failed: {exc}",
        }


def get_deepcheck_status() -> dict:
    """Parse the latest `_deepcheck_<ts>.txt` integrity report in data_root.

    The supervisor (ingest_supervisor.py) writes one after every top-up. The
    tray MUST surface this (tray-sync rule, 2026-06-03): a clean audit is
    healthy; any corruption / empty / schema problem / Tier-2 `flagged files`
    is a critical data-quality alert the user needs to SEE at a glance.

    Returns: {status: clean|issues|partial|none|unknown, summary, ts,
              issues, corrupt, flagged, stale, age_min}.
    """
    import re
    try:
        root = get_data_root()
        reports = sorted(root.glob("_deepcheck_*.txt"))
    except Exception as exc:
        return {"status": "unknown", "summary": f"read failed: {exc}", "ts": None}
    if not reports:
        return {"status": "none", "summary": "no deep-check yet", "ts": None}
    latest = reports[-1]   # filename ts sorts chronologically
    try:
        text = latest.read_text(encoding="utf-8", errors="replace")
    except Exception as exc:
        return {"status": "unknown", "summary": f"read failed: {exc}", "ts": None}

    ts = None; age_min = None
    m = re.search(r"_deepcheck_(\d{8})_(\d{6})", latest.name)
    if m:
        try:
            dt = datetime.strptime(m.group(1) + m.group(2), "%Y%m%d%H%M%S").replace(tzinfo=timezone.utc)
            ts = dt.strftime("%m-%d %H:%M")
            age_min = (datetime.now(timezone.utc) - dt).total_seconds() / 60.0
        except ValueError:
            pass

    def _sum(pat):
        return sum(int(x) for x in re.findall(pat, text))
    corrupt = _sum(r"corrupt=(\d+)")
    empty   = _sum(r"empty=(\d+)")
    schema  = _sum(r"bad_schema=(\d+)")
    flagged = _sum(r"flagged files:\s*(\d+)")
    stale   = _sum(r"stale=(\d+)")
    issues = corrupt + empty + schema + flagged
    done = "# done" in text

    if not done:
        status, summary = "partial", "deep-check incomplete / running"
    elif issues > 0:
        status = "issues"
        summary = f"corrupt={corrupt} empty={empty} schema={schema} flagged={flagged}"
    else:
        status, summary = "clean", f"clean, stale={stale}"
    return {"status": status, "summary": summary, "ts": ts, "age_min": age_min,
            "issues": issues, "corrupt": corrupt, "flagged": flagged, "stale": stale}


def get_deepcheck_progress() -> dict | None:
    """LIVE deep-check progress from `_deepcheck_progress.json` (written by
    check_bars_integrity every ~50 files). Returns {phase, done, total, frac} while
    a deep check is running, or None when none is running (file absent or stale)."""
    try:
        p = get_data_root() / "_deepcheck_progress.json"
        d = json.loads(p.read_text(encoding="utf-8"))
        ts = datetime.fromisoformat(d["ts"])
        if (datetime.now(timezone.utc) - ts).total_seconds() > 90:
            return None   # stale -> not running
        total = int(d.get("total") or 0)
        done = int(d.get("done") or 0)
        return {"phase": d.get("phase", "?"), "done": done, "total": total,
                "frac": (done / total) if total else 0.0}
    except Exception:
        return None


def get_completed_through() -> dict:
    """Date through which the daily ingest has completed — shown in the progress
    window + tooltip so the user knows the data's currency at a glance.

    Primary source: the supervisor's last fully-topped-up session
    (`state/ingest_supervisor_state.json` -> last_success_session). Fallback
    (pre-supervisor): the most recent `last_bar` recorded in ingest_log.jsonl.
    Returns {date: 'YYYY-MM-DD'|None, source: supervisor|data|none}.
    """
    import json
    try:
        sp = Path(__file__).resolve().parent.parent / "state" / "ingest_supervisor_state.json"
        if sp.exists():
            s = json.loads(sp.read_text(encoding="utf-8")).get("last_success_session")
            if s:
                return {"date": str(s)[:10], "source": "supervisor"}
    except Exception:
        pass
    try:
        log = get_data_root() / "ingest_log.jsonl"
        last_line = None
        if log.exists():
            with log.open(encoding="utf-8") as f:
                for line in f:
                    if line.strip():
                        last_line = line
        if last_line:
            lb = json.loads(last_line).get("last_bar")
            if lb:
                return {"date": str(lb)[:10], "source": "data"}
    except Exception:
        pass
    return {"date": None, "source": "none"}


_gw_cache = {"ts": 0.0, "result": None}

def get_gateway_status() -> dict:
    """Is the IB Gateway live? PASSIVE listener check via Get-NetTCPConnection
    (reads the OS TCP table) — it does NOT open a connection to the API port, so
    it never trips the Gateway's 'Client disconnected before version was sent'
    log spam that the old raw socket.connect() probe caused (every ~8s). Shown in
    the progress window + tooltip (tray-sync rule). Cached ~10s."""
    now = time.monotonic()
    if _gw_cache["result"] is not None and (now - _gw_cache["ts"]) < 10.0:
        return _gw_cache["result"]
    port = 4002
    try:
        from _common import load_config
        port = int(load_config().get("ibkr_port") or 4002)
    except Exception:
        pass
    up = False
    try:
        import subprocess
        out = subprocess.run(
            ["powershell", "-NoProfile", "-NonInteractive", "-Command",
             f"(Get-NetTCPConnection -LocalPort {port} -State Listen "
             f"-ErrorAction SilentlyContinue | Measure-Object).Count"],
            capture_output=True, text=True, timeout=5,
            creationflags=getattr(subprocess, "CREATE_NO_WINDOW", 0))
        up = out.stdout.strip().isdigit() and int(out.stdout.strip()) > 0
    except Exception:
        up = False
    result = {"up": up, "port": port}
    _gw_cache["ts"] = now
    _gw_cache["result"] = result
    return result


_sup_cache = {"ts": 0.0, "result": None}


def get_supervisor_status() -> dict:
    """Is the ingest SUPERVISOR process alive? It's what keeps the Gateway up and
    resurrects it after the daily auto-logout — so the tray must show its health
    (tray-sync rule). Liveness = a process check (authoritative even while the
    supervisor is blocked in a long top-up/deep-check, when its heartbeat file is
    momentarily stale); the last action comes from the heartbeat file. Cached ~8s.
    Returns {alive: bool, action: str|None}."""
    now = time.monotonic()
    if _sup_cache["result"] is not None and (now - _sup_cache["ts"]) < 8.0:
        return _sup_cache["result"]
    import subprocess
    alive = False
    try:
        out = subprocess.run(
            ["powershell", "-NoProfile", "-NonInteractive", "-Command",
             "(Get-CimInstance Win32_Process | Where-Object { $_.CommandLine "
             "-match 'ingest_supervisor' } | Measure-Object).Count"],
            capture_output=True, text=True, timeout=6,
            creationflags=getattr(subprocess, "CREATE_NO_WINDOW", 0))
        alive = out.stdout.strip().isdigit() and int(out.stdout.strip()) > 0
    except Exception:
        alive = False
    action = None
    try:
        hb = SKILL_DIR / "state" / "supervisor_heartbeat.json"
        d = json.loads(hb.read_text(encoding="utf-8"))
        action = d.get("action")
    except Exception:
        pass
    result = {"alive": alive, "action": action}
    _sup_cache["ts"] = now
    _sup_cache["result"] = result
    return result


# The Options collector on Hermes (dashboard_tst/deploy/options_collector.py, task
# TST-Options-Collector; data from Massive, formerly Polygon.io) heartbeats into this
# file every ~15 s (tray-sync rule).
OPTIONS_COLLECTOR_STATE_PATH = SKILL_DIR / "dashboard_tst" / "state" / "options_collector.json"
OPTIONS_COLLECTOR_STALE_SEC = 300   # no heartbeat for 5 min -> amber


def get_options_collector_status(path=None, now=None) -> dict:
    """The Hermes options collector from its heartbeat file
    (dashboard_tst/state/options_collector.json): state, pass, tickers done, last
    end-of-day date, heartbeat age - one detail line + a tooltip fragment.

    ``state`` (what the line says) is one of:
      running  - a session pass is reading Massive (the collector writes "cycle");
      idle     - between passes, out of hours, or the end-of-day pass done;
      history  - reading a new ticker's 2 years of bars + IV history;
      eod      - the end-of-day pass;
      error    - the collector reports an error (the reason follows: e.g.
                 "TST_MASSIVE_API_KEY is not set on this PC", "Massive rejected the
                 API key", a plan without an endpoint, Massive not reachable), or the
                 state file is unreadable;
      stopped  - the collector was stopped (Ctrl+C, or a one-off run finished);
      stale    - no heartbeat for 5 min (the task died or hangs);
      absent   - no state file (the collector does not run on this PC, e.g. the laptop).
    Colour: green = running / idle / history / eod; amber = error / stopped / stale;
    grey = absent. A line ends with "history pending (N)" while N basket tickers still
    wait for their history.
    Returns {level: ok|warn|absent, color: green|amber|grey, state, line, tip, age_sec,
             cycle_n, last_eod_on, api_ok}. File reads only."""
    def _age_text(sec):
        if sec is None:
            return "?"
        sec = max(0.0, sec)
        if sec < 90:
            return f"{sec:.0f}s"
        if sec < 5400:
            return f"{sec / 60:.0f}m"
        return f"{sec / 3600:.1f}h"

    p = Path(path) if path is not None else OPTIONS_COLLECTOR_STATE_PATH
    out = {"level": "absent", "color": "grey", "state": "absent", "age_sec": None,
           "cycle_n": None, "last_eod_on": None, "api_ok": None}
    if not p.exists():
        out.update(line="Options collector: not running on this PC (no state file)", tip="Opt -")
        return out
    try:
        d = json.loads(p.read_text(encoding="utf-8"))
        if not isinstance(d, dict):
            raise ValueError("not a JSON object")
    except Exception as exc:
        out.update(level="warn", color="amber", state="error", tip="Opt ?",
                   line=f"Options collector: state file unreadable ({exc})"[:160])
        return out

    now = now or datetime.now(timezone.utc)
    if now.tzinfo is None:
        now = now.replace(tzinfo=timezone.utc)
    hb = None
    try:
        hb = datetime.fromisoformat(str(d.get("heartbeat") or "").replace("Z", "+00:00"))
        if hb.tzinfo is None:
            hb = hb.replace(tzinfo=timezone.utc)
    except Exception:
        hb = None
    age = (now - hb).total_seconds() if hb is not None else None
    raw = str(d.get("state") or "?").strip().lower()
    state = {"cycle": "running", "running": "running", "starting": "running",
             "history": "history", "eod": "eod", "error": "error",
             "stopped": "stopped"}.get(raw, "idle")
    cyc, eod, api_ok = d.get("cycle_n"), d.get("last_eod_on"), d.get("api_ok")
    done, total = d.get("symbols_done"), d.get("symbols_total")
    out.update(state=state, age_sec=age, cycle_n=cyc, last_eod_on=eod, api_ok=api_ok)

    parts = [state.upper() if state in ("error", "stopped") else state]
    if cyc:
        parts.append(f"pass {cyc}")
    if total and state in ("running", "history", "eod"):
        parts.append(f"{done or 0}/{total}")
    if api_ok is False:
        parts.append("Massive failing")
    else:
        parts.append("Massive " + str(d.get("mdt") or "delayed"))
    parts.append(f"EOD {eod}" if eod else "EOD -")
    try:
        hist_pending = int(d.get("history_pending") or 0)
    except (TypeError, ValueError):
        hist_pending = 0
    if hist_pending > 0 and state != "history":
        parts.append(f"history pending ({hist_pending})")
    parts.append(f"hb {_age_text(age)} ago")
    line = "Options collector: " + " · ".join(parts)

    if age is None or age > OPTIONS_COLLECTOR_STALE_SEC:
        out.update(level="warn", color="amber", state="stale", tip=f"Opt stale {_age_text(age)}",
                   line=f"Options collector: NO HEARTBEAT for {_age_text(age)} "
                        f"(last: {raw}) - is TST-Options-Collector running?")
    elif state in ("error", "stopped"):
        why = d.get("phase_detail") or d.get("last_error") or ""
        out.update(level="warn", color="amber",
                   tip="Opt ERR" if state == "error" else "Opt stopped",
                   line=(line + (f" - {why}" if why else ""))[:200])
    else:
        out.update(level="ok", color="green",
                   tip=f"Opt p{cyc}" if (cyc and state == "running") else f"Opt {state}",
                   line=line)
    return out


# The Options Screener collector on Hermes (dashboard_tst/deploy/screener_collector.py,
# task TST-Options-Screener; the whole US options market from Massive) heartbeats into
# this file every ~15 s (tray-sync rule). When it could not start, the CLI writes the
# same file with state "error" (and keeps its heartbeat fresh in --forever); when even
# that never happened, the tray reads the last error from the collector's own log.
OPTIONS_SCREENER_STATE_PATH = SKILL_DIR / "dashboard_tst" / "state" / "screener_collector.json"
OPTIONS_SCREENER_LOG_PATH = SKILL_DIR / "dashboard_tst" / "logs" / "screener_collector.log"
OPTIONS_SCREENER_STALE_SEC = 300    # no heartbeat for 5 min -> amber
OPTIONS_SCREENER_DETAIL_MAX = 220   # the collector's sentence (and a warning) cut to this
OPTIONS_SCREENER_LOG_TAIL = 65536   # NEVER CHECKED IN reads only the log's last 64 KB


def _screener_log_error(path, tail: int = OPTIONS_SCREENER_LOG_TAIL):
    """The last error in the screener collector's log (only its last ``tail`` bytes are
    read): the exception line of the last traceback, else the message of the last ERROR /
    CRITICAL line, else "none found". None when there is no log file."""
    p = Path(path)
    try:
        size = p.stat().st_size
    except OSError:
        return None
    try:
        with open(p, "rb") as fh:
            if size > tail:
                fh.seek(size - tail)
            text = fh.read().decode("utf-8", "replace")
    except OSError as exc:
        return f"the log could not be read ({exc})"
    lines = text.splitlines()
    if size > tail and lines:
        lines = lines[1:]                  # the first line was cut by the seek
    start = None
    for i in range(len(lines) - 1, -1, -1):
        if lines[i].startswith("Traceback (most recent call last)"):
            start = i
            break
    if start is not None:
        for ln in lines[start + 1:]:
            if ln.strip() and not ln[:1].isspace():
                return ln.strip()
    for ln in reversed(lines):
        m = re.search(r"\s(?:ERROR|CRITICAL)\s+(.+)$", ln)
        if m:
            return m.group(1).strip()
    return "none found"


def get_screener_collector_status(path=None, now=None, log_path=None) -> dict:
    """The Hermes Options Screener collector from its heartbeat file
    (dashboard_tst/state/screener_collector.json): state, the walk's page, the pass in
    progress (percent + time left), the last finished pass, universe size, stock days and
    IV history to go, the IV history built from Massive's daily option files (v4.138:
    "IV files 187/252 days, about 6 min" - waiting for stock prices / retrying / off with
    its reason), the contract history those files are converted into (v4.139: "Parquet
    120/497 days, about 6 min" while it converts, "Parquet 497/497 days" once done), the
    closing IV snapshot (v4.225: "close IV 2026-10-27 saved" / "close IV saving"; a snapshot that
    could not be written - ``progress.snap_state`` error - is a WARN "Closing IV snapshot not saved"),
    heartbeat age - one line + a tooltip fragment, and the collector's
    own sentence (``detail``: what it is doing, or the whole error / stop reason, cut to
    220 characters) for the second line of the Show Status window.

    ``state`` (what the line says) is one of:
      starting / pass / universe / stocks / history / idle - the collector is working
                 (a market pass, the list of optionable stocks, stock bars / names /
                 earnings / technicals, the IV history, or waiting for the next pass);
      error    - the collector reports an error (the reason follows: the Massive key
                 missing or rejected, a plan without an endpoint, Massive not reachable,
                 or "could not start" from the CLI), or the state file is unreadable;
      stopped  - the collector was stopped (Ctrl+C, or a one-off run finished);
      stale    - no heartbeat for 5 min (NOT RUNNING when its last state was error), or
                 no state file but a log (NEVER CHECKED IN: the last error in the log);
      absent   - no state file and no log (the collector does not run on this PC).
    Colour: green = working; amber = error / stopped / stale, or a working collector with
    a warning (a failed list refresh, a last pass that stored no contracts, no list of
    optionable stocks after a failure - never during the walk or at start: the first walk
    legitimately has no list yet; the IV history from Massive's daily option files not
    working - ``progress.flat_state`` error: refused, the Flat Files keys or the plan
    (``flat_kind`` auth / plan, "is paused"), or failing again and again for another reason
    (network / http / missing / a bug, "keeps failing" - the REST reads took over); or
    ``flat_state`` off WITH a ``flat_error``: the keys are set but the lane cannot run on
    this PC (boto3, the clock, the bucket, the disk - "is not running"); the Parquet
    conversion failing (``progress.pq_state`` error - the folder, the disk, pyarrow:
    "Contract history (Parquet) is not being updated") or off WITH a ``pq_error`` (pyarrow
    missing - "is not running"); tip "Scr WARN");
    grey = absent. The day-file lane off WITHOUT a reason (no keys) stays green and silent.
    Returns {level: ok|warn|absent, color: green|amber|grey, state, line, tip, detail,
             reason, age_sec, pass_id, last_pass_et, last_pass_id, last_pass_contracts,
             last_pass_n, universe_n, history_done_n, history_total, api_ok, error_kind,
             warn}. File reads only; ``log_path`` defaults to logs/screener_collector.log
    beside the state folder."""
    def _age_text(sec):
        if sec is None:
            return "?"
        sec = max(0.0, sec)
        if sec < 90:
            return f"{sec:.0f}s"
        if sec < 5400:
            return f"{sec / 60:.0f}m"
        return f"{sec / 3600:.1f}h"

    def _dur(sec):                      # a time left: 45s / 14 min / 2.5 h
        try:
            sec = float(sec)
        except (TypeError, ValueError):
            return None
        if sec != sec or sec < 0:
            return None
        if sec < 90:
            return f"{sec:.0f}s"
        if sec < 5400:
            return f"{sec / 60:.0f} min"
        return f"{sec / 3600:.1f} h"

    def _n(v):
        try:
            return int(v)
        except (TypeError, ValueError):
            return None

    def _f(v):
        try:
            v = float(v)
        except (TypeError, ValueError):
            return None
        return v if v == v else None

    def _text(v):
        v = " ".join(str(v or "").split())
        return v or None

    p = Path(path) if path is not None else OPTIONS_SCREENER_STATE_PATH
    if log_path is None:
        log_path = (OPTIONS_SCREENER_LOG_PATH if path is None
                    else p.parent.parent / "logs" / "screener_collector.log")
    cap = OPTIONS_SCREENER_DETAIL_MAX
    out = {"level": "absent", "color": "grey", "state": "absent", "age_sec": None, "pass_id": None,
           "last_pass_et": None, "last_pass_id": None, "last_pass_contracts": None, "last_pass_n": None,
           "universe_n": None, "history_done_n": None, "history_total": None, "api_ok": None,
           "detail": None, "reason": None, "error_kind": None, "warn": None}
    if not p.exists():
        err = _screener_log_error(log_path)
        if err is not None:                 # it has a log, so it was meant to run here
            out.update(level="warn", color="amber", state="stale", tip="Scr NEVER", reason=err[:160],
                       line=f"Options screener: NEVER CHECKED IN - last log error: {err[:160]}")
            return out
        out.update(line="Options screener: not running on this PC (no state file)", tip="Scr -")
        return out
    try:
        d = json.loads(p.read_text(encoding="utf-8"))
        if not isinstance(d, dict):
            raise ValueError("not a JSON object")
    except Exception as exc:
        out.update(level="warn", color="amber", state="error", tip="Scr ?",
                   line=f"Options screener: state file unreadable ({exc})"[:160])
        return out

    now = now or datetime.now(timezone.utc)
    if now.tzinfo is None:
        now = now.replace(tzinfo=timezone.utc)
    try:
        hb = datetime.fromisoformat(str(d.get("heartbeat") or "").replace("Z", "+00:00"))
        if hb.tzinfo is None:
            hb = hb.replace(tzinfo=timezone.utc)
    except Exception:
        hb = None
    age = (now - hb).total_seconds() if hb is not None else None
    raw = str(d.get("state") or "?").strip().lower()
    state = raw if raw in ("starting", "pass", "universe", "stocks", "history", "idle", "error",
                           "stopped") else "idle"
    prog = d.get("progress") if isinstance(d.get("progress"), dict) else {}
    pid = _n(d.get("pass_id"))
    kind = d.get("pass_kind") or prog.get("pass_kind")
    done, total = _n(d.get("symbols_done")), _n(d.get("symbols_total"))
    uni = _n(d.get("universe_n"))
    h_done, h_total = _n(d.get("history_done_n")), _n(d.get("history_total"))
    last_et, api_ok = d.get("last_pass_et"), d.get("api_ok")
    lp_id, lp_n = _n(d.get("last_pass_id")), _n(d.get("last_pass_contracts"))
    detail, last_error, warn = _text(d.get("detail")), _text(d.get("last_error")), _text(d.get("warn"))
    out.update(state=state, age_sec=age, pass_id=pid, last_pass_et=last_et, last_pass_id=lp_id,
               last_pass_contracts=lp_n, last_pass_n=(total if state != "pass" else None),
               universe_n=uni, history_done_n=h_done, history_total=h_total, api_ok=api_ok,
               error_kind=d.get("error_kind"), warn=warn)

    parts = [state.upper() if state in ("error", "stopped") else state]
    pct = _f(prog.get("pass_pct")) if state == "pass" else None
    if state == "universe":
        pages, seen = _n(prog.get("universe_pages")), _n(prog.get("universe_symbols"))
        if pages:
            parts.append(f"page {pages:,} ({seen or 0:,} so far)")
    if state == "pass" and total:
        seg = f"{kind or 'market'} pass {pid or '?'} {done or 0:,}/{total:,}"
        if pct is not None:
            seg += f" {pct:.1f}%"
        parts.append(seg)
        if prog.get("pass_paused_at"):
            parts.append("paused")
        elif _dur(prog.get("pass_eta_s")):
            parts.append(f"about {_dur(prog.get('pass_eta_s'))} left")
    if last_et:
        parts.append(f"last pass {last_et}")
    elif state == "pass":
        parts.append("first pass running")
    elif state not in ("universe", "starting"):
        parts.append("no pass yet")
    if uni and not (state == "universe" and not d.get("universe_done")):
        parts.append(f"universe {uni:,}")      # (the first walk's count is its page's "so far")
    pend = _n(prog.get("stock_days_pending"))
    if pend is None:
        pend = _n(d.get("stock_days_pending"))
    if pend:
        seg = f"stock days to go {pend:,}"
        if _dur(prog.get("stock_eta_s")):
            seg += f" (at least {_dur(prog.get('stock_eta_s'))})"
        parts.append(seg)
    if h_total:
        seg = f"IV history {h_done or 0:,}/{h_total:,}"
        left, eta = _n(prog.get("history_left")), _dur(prog.get("history_eta_s"))
        if left:
            seg += f" ({left:,} left" + (f", about {eta}" if eta else "") + ")"
        parts.append(seg)
    # the IV history from Massive's daily option files (v4.138, the collector's flat lane)
    f_state = str(prog.get("flat_state") or "").strip().lower()
    f_done, f_total = _n(prog.get("flat_days_done")), _n(prog.get("flat_days_total"))
    f_err = _text(prog.get("flat_error"))
    f_kind = str(prog.get("flat_kind") or "").strip().lower()
    if f_state in ("building", "waiting", "ready", "retry") and f_total:
        seg = f"IV files {f_done or 0:,}/{f_total:,} days"
        if f_state == "building" and _dur(prog.get("flat_eta_s")):
            seg += f", about {_dur(prog.get('flat_eta_s'))}"
        elif f_state == "waiting":
            seg += " (waiting for stock prices)"
        elif f_state == "retry":
            seg += " (retrying)"
        parts.append(seg)
    elif f_state == "retry":
        parts.append("IV files retrying")
    elif f_state == "off" and f_err:
        parts.append("IV files off")              # (the WARN line carries the whole reason)
    elif f_state == "error":
        parts.append("IV files paused")
    # the contract history: the day files converted to Parquet (v4.139, the collector's parquet lane)
    q_state = str(prog.get("pq_state") or "").strip().lower()
    q_done, q_total = _n(prog.get("pq_days_done")), _n(prog.get("pq_days_total"))
    q_err = _text(prog.get("pq_error"))
    if q_state in ("building", "ready") and q_total:
        seg = f"Parquet {q_done or 0:,}/{q_total:,} days"
        if q_state == "building" and _dur(prog.get("pq_eta_s")):
            seg += f", about {_dur(prog.get('pq_eta_s'))}"
        parts.append(seg)
    elif q_state == "error":
        parts.append("Parquet paused")
    elif q_state == "off" and q_err:
        parts.append("Parquet off")
    # v4.225: the closing IV snapshot (Massive's quote-based IV of every contract at the close)
    s_state = str(prog.get("snap_state") or "").strip().lower()
    s_ses, s_err = _text(prog.get("snap_session")), _text(prog.get("snap_error"))
    if s_state == "saving":
        parts.append("close IV saving")
    elif s_state == "saved" and s_ses:
        parts.append(f"close IV {s_ses} saved")
    elif s_state == "skipped":
        parts.append("close IV skipped")
    elif s_state == "error":
        parts.append("close IV failed")
    eh_left = _n(prog.get("earnings_history_left"))        # v4.143: the past year's earnings dates being read
    if eh_left:
        parts.append(f"earnings history {eh_left:,} days to go")
    if api_ok is False:
        parts.append("Massive failing")
    parts.append(f"hb {_age_text(age)} ago")
    line = "Options screener: " + " · ".join(parts)

    warn_why = None
    if state not in ("universe", "starting", "error", "stopped"):
        if warn:
            warn_why = warn
        elif lp_n == 0:
            warn_why = last_error or (f"the last market pass ({d.get('last_pass_kind') or 'pass'} "
                                      f"{d.get('last_pass_session') or '?'}) stored no contracts")
        elif state == "idle" and not uni and last_error:
            warn_why = last_error
    if warn_why is None and state not in ("error", "stopped"):
        if f_state == "error" and f_kind in ("", "auth", "plan"):
            warn_why = ("IV history from Massive's daily files is paused: "
                        + (f_err or "Massive refused the daily option files (the Flat Files keys or the plan)"))
        elif f_state == "error":
            warn_why = ("IV history from Massive's daily files keeps failing (the REST reads build it meanwhile): "
                        + (f_err or f"the daily-file job failed ({f_kind})"))
        elif f_state == "off" and f_err:
            warn_why = "IV history from Massive's daily files is not running: " + f_err
        elif q_state == "error":
            warn_why = ("Contract history (Parquet) is not being updated: "
                        + (q_err or "converting the daily option files failed"))
        elif q_state == "off" and q_err:
            warn_why = "Contract history (Parquet) is not running: " + q_err
        elif s_state == "error":
            warn_why = ("Closing IV snapshot not saved (tried again every 10 min): "
                        + (s_err or "writing the snapshot failed"))

    if age is None or age > OPTIONS_SCREENER_STALE_SEC:
        if raw == "error":
            why = (detail or last_error or "error")[:160]
            out.update(reason=why,
                       line=f"Options screener: NOT RUNNING - {why} ({_age_text(age)} ago) - "
                            f"is TST-Options-Screener running?")
        else:
            out.update(line=f"Options screener: NO HEARTBEAT for {_age_text(age)} "
                            f"(last: {raw}) - is TST-Options-Screener running?")
        out.update(level="warn", color="amber", state="stale", tip=f"Scr stale {_age_text(age)}")
    elif state in ("error", "stopped"):
        why = detail or last_error or ""
        out.update(level="warn", color="amber", reason=why or None, detail=why[:cap] or None,
                   tip="Scr ERR" if state == "error" else "Scr stopped",
                   line=(line + (f" - {why}" if why else ""))[:cap])
    elif warn_why:
        out.update(level="warn", color="amber", tip="Scr WARN", reason=warn_why[:cap],
                   detail=detail[:cap] if detail else None,
                   line=f"Options screener: WARN - {warn_why[:cap]}")
    else:
        tip = f"Scr {state}"
        if pid and state == "pass":
            tip = f"Scr p{pid}" + (f" {pct:.0f}%" if pct is not None else "")
        out.update(level="ok", color="green", tip=tip, line=line, detail=detail[:cap] if detail else None)
    return out


def screener_toast(prev, cur):
    """The toast for a change in the Options Screener collector between two tray polls
    (``get_screener_collector_status`` results), or None. Edge-triggered, so a state that
    lasts fires once: going into error or stale from any other state (T-74: the reason
    for an error or a NEVER CHECKED IN, "no heartbeat for 5 min" for a collector that
    stopped reporting), and the first market pass finishing - no finished pass in the
    previous heartbeat, one now (T-75). Nothing on the first poll after the tray starts
    (``prev`` None), and no "first pass" when the previous poll read no heartbeat (no
    file, an unreadable one)."""
    if not prev or not cur:
        return None
    bad = ("error", "stale")
    if cur.get("state") in bad and prev.get("state") not in bad:
        if cur.get("state") == "error" or cur.get("tip") == "Scr NEVER":
            return f"Options screener: ERROR - {cur.get('reason') or 'see the tray status'}"
        return "Options screener: no heartbeat for 5 min"
    if (prev.get("age_sec") is not None and prev.get("last_pass_id") is None and not prev.get("last_pass_et")
            and (cur.get("last_pass_id") is not None or cur.get("last_pass_et"))):
        n = cur.get("last_pass_n") or cur.get("universe_n") or 0
        m = cur.get("last_pass_contracts") or 0
        return f"Options screener: first market pass done - {n:,} underlyings, {m:,} contracts"
    return None


# The Option Calculator lane on Hermes (dashboard_tst/deploy/option_calc_worker.py, task
# TST-Option-Calc; dashboard_tst/app/services/calc_worker.py) writes this file on every look
# (about once a minute): after each Massive market pass it recomputes every member's saved
# option-calculator setups (tray-sync rule).
OPTION_CALC_STATE_PATH = SKILL_DIR / "dashboard_tst" / "state" / "option_calc_worker.json"
OPTION_CALC_STALE_SEC = 300         # no heartbeat for 5 min -> amber
OPTION_CALC_DETAIL_MAX = 220        # the lane's sentence (and an error) cut to this


def _option_calc_et(value, now=None):
    """An ISO stamp (offset / ``Z`` / naive = UTC) as ``14:32 ET`` - with the weekday
    (``Thu 14:32 ET``) when it is not today in New York. None when it cannot be read.
    US Eastern from the zone database, else by rule (DST from the second Sunday of March
    to the first Sunday of November, as dashboard_tst's clock does)."""
    from datetime import date, time as _time, timedelta

    def _to_et(t):
        try:
            from zoneinfo import ZoneInfo
            return t.astimezone(ZoneInfo("America/New_York"))
        except Exception:
            def _sunday(year, month, n):
                d = date(year, month, 1)
                d += timedelta(days=(6 - d.weekday()) % 7)
                return d + timedelta(weeks=n - 1)
            y = t.year
            start = datetime.combine(_sunday(y, 3, 2), _time(7), timezone.utc)
            end = datetime.combine(_sunday(y, 11, 1), _time(6), timezone.utc)
            return t.astimezone(timezone(timedelta(hours=-4 if start <= t < end else -5)))

    try:
        t = datetime.fromisoformat(str(value or "").strip().replace("Z", "+00:00"))
    except Exception:
        return None
    if t.tzinfo is None:
        t = t.replace(tzinfo=timezone.utc)
    et = _to_et(t.astimezone(timezone.utc))
    now = now or datetime.now(timezone.utc)
    if now.tzinfo is None:
        now = now.replace(tzinfo=timezone.utc)
    same_day = _to_et(now.astimezone(timezone.utc)).date() == et.date()
    return et.strftime("%H:%M ET" if same_day else "%a %H:%M ET")


def get_option_calc_status(path=None, now=None) -> dict:
    """The Hermes Option Calculator lane from its state file
    (dashboard_tst/state/option_calc_worker.json, written on every look - about once a
    minute): what it is doing, how many saved setups it keeps up to date, when it last
    computed and on which market pass, setups that could not be computed, heartbeat age -
    one line + a tooltip fragment, and the lane's own sentence (``detail``) for the second
    line of the Show Status window.

    The line reads ``Option calculator: idle · 7 setups · last computed 14:32 ET on pass 812
    · hb 20s ago``; while it works: ``computing 3 setups (of 7)``; when setups on the last
    run could not be computed: ``· 1 setup could not be computed`` (the members see why on
    their setups). ``state`` is one of:
      starting / idle / computing - the lane is working (green);
      error    - the last look failed (the reason follows), or the file is unreadable;
      stopped  - the lane was stopped (Ctrl+C, or a one-off --once run finished);
      stale    - no heartbeat for 5 min (NOT RUNNING when its last state was error);
      absent   - no state file (the lane does not run on this PC, e.g. the laptop).
    Colour: green = working; amber = error / stopped / stale; grey = absent.
    Returns {level: ok|warn|absent, color: green|amber|grey, state, line, tip, detail,
             reason, age_sec, last_pass_id, requests_active, done, failed, computed_at}.
    File reads only."""
    def _age_text(sec):
        if sec is None:
            return "?"
        sec = max(0.0, sec)
        if sec < 90:
            return f"{sec:.0f}s"
        if sec < 5400:
            return f"{sec / 60:.0f}m"
        return f"{sec / 3600:.1f}h"

    def _n(v):
        try:
            return int(v)
        except (TypeError, ValueError):
            return None

    def _text(v):
        v = " ".join(str(v or "").split())
        return v or None

    def _setups(n):
        return f"{n} setup" + ("" if n == 1 else "s")

    p = Path(path) if path is not None else OPTION_CALC_STATE_PATH
    cap = OPTION_CALC_DETAIL_MAX
    out = {"level": "absent", "color": "grey", "state": "absent", "age_sec": None, "detail": None,
           "reason": None, "last_pass_id": None, "requests_active": None, "done": None, "failed": None,
           "computed_at": None}
    if not p.exists():
        out.update(line="Option calculator: not running on this PC (no state file)", tip="Calc -")
        return out
    try:
        d = json.loads(p.read_text(encoding="utf-8"))
        if not isinstance(d, dict):
            raise ValueError("not a JSON object")
    except Exception as exc:
        out.update(level="warn", color="amber", state="error", tip="Calc ?",
                   line=f"Option calculator: state file unreadable ({exc})"[:160])
        return out

    now = now or datetime.now(timezone.utc)
    if now.tzinfo is None:
        now = now.replace(tzinfo=timezone.utc)
    try:
        hb = datetime.fromisoformat(str(d.get("heartbeat") or "").replace("Z", "+00:00"))
        if hb.tzinfo is None:
            hb = hb.replace(tzinfo=timezone.utc)
    except Exception:
        hb = None
    age = (now - hb).total_seconds() if hb is not None else None
    raw = str(d.get("state") or "?").strip().lower()
    state = raw if raw in ("starting", "idle", "computing", "error", "stopped") else "idle"
    pass_id, active = _n(d.get("last_pass_id")), _n(d.get("requests_active"))
    due, done, failed = _n(d.get("requests_due")), _n(d.get("done")), _n(d.get("failed"))
    detail, last_error = _text(d.get("detail")), _text(d.get("last_error"))
    out.update(state=state, age_sec=age, last_pass_id=pass_id, requests_active=active, done=done,
               failed=failed, computed_at=d.get("computed_at"))

    # setups the LAST run could not compute: the lane's sentence says "pass N: 5 computed, 1 not";
    # the cumulative ``failed`` is used only when that sentence is not there. ``last_error`` is
    # set only when the last run had failures.
    failed_last = 0
    if last_error and state not in ("error", "stopped"):
        m = re.search(r"\d+ computed, (\d+) not", detail or "")
        failed_last = int(m.group(1)) if m else (failed or 0)

    if state == "computing" and due:
        parts = [f"computing {_setups(due)}" + (f" (of {active})" if active else "")]
    else:
        parts = [state.upper() if state in ("error", "stopped") else state]
        if active is not None:
            parts.append(_setups(active) if active else "no setups")
    when = _option_calc_et(d.get("computed_at"), now) if d.get("computed_at") else None
    if when:
        parts.append(f"last computed {when}" + (f" on pass {pass_id}" if pass_id else ""))
    elif pass_id:
        parts.append(f"nothing computed yet · pass {pass_id}")
    elif state not in ("error", "stopped"):
        parts.append("waiting for the first market pass")
    if failed_last:
        parts.append(f"{_setups(failed_last)} could not be computed")
    parts.append(f"hb {_age_text(age)} ago")
    line = "Option calculator: " + " · ".join(parts)

    if age is None or age > OPTION_CALC_STALE_SEC:
        if raw == "error":
            why = (last_error or detail or "error")[:160]
            out.update(reason=why,
                       line=f"Option calculator: NOT RUNNING - {why} ({_age_text(age)} ago) - "
                            f"is TST-Option-Calc running?")
        else:
            out.update(line=f"Option calculator: NO HEARTBEAT for {_age_text(age)} "
                            f"(last: {raw}) - is TST-Option-Calc running?")
        out.update(level="warn", color="amber", state="stale", tip=f"Calc stale {_age_text(age)}")
    elif state in ("error", "stopped"):
        why = (last_error or detail or "") if state == "error" else (detail or "")
        if why.strip().lower() == state:          # the lane's own "stopped" adds nothing
            why = ""
        out.update(level="warn", color="amber", reason=why or None,
                   detail=(detail[:cap] if detail and detail != why and detail.lower() != state else None),
                   tip="Calc ERR" if state == "error" else "Calc stopped",
                   line=(line + (f" - {why}" if why else ""))[:cap])
    else:
        tip = f"Calc {due} due" if (state == "computing" and due) else f"Calc {state}"
        out.update(level="ok", color="green", tip=tip, line=line,
                   reason=last_error[:cap] if failed_last and last_error else None,
                   detail=detail[:cap] if detail else None)
    return out


# The Interpolated history lane on Hermes (dashboard_tst/deploy/cm_history_worker.py, task
# TST-CM-History; dashboard_tst/app/services/cm_history_worker.py, v4.281) writes this file at
# every step and at least every minute: it keeps the Interpolated surface's day-by-day history per
# ticker (tray-sync rule).
CM_HISTORY_STATE_PATH = SKILL_DIR / "dashboard_tst" / "state" / "cm_history.json"
CM_HISTORY_STALE_SEC = 300          # no heartbeat for 5 min -> amber
CM_HISTORY_DETAIL_MAX = 220         # the lane's sentence (and an error) cut to this


def get_cm_history_status(path=None, now=None) -> dict:
    """The Hermes Interpolated history lane from its state file
    (dashboard_tst/state/cm_history.json): what it is doing, how many tickers are stored, the
    newest converted session, heartbeat age - one line + a tooltip fragment, and the lane's own
    sentence (``detail``) for the second line of the Show Status window.

    The line reads ``Interpolated history: idle · 48 tickers stored · newest 2026-11-27 · hb 20s
    ago``; while it works: ``working on 2026-11-20 (12 of 180 days)``. ``state`` is one of:
      starting / idle / working - the lane is working (green);
      error    - the last look failed (the reason follows), or the file is unreadable;
      stopped  - the lane was stopped (Ctrl+C, or a one-off --once run finished);
      stale    - no heartbeat for 5 min (NOT RUNNING when its last state was error);
      absent   - no state file (the lane does not run on this PC, e.g. the laptop).
    Colour: green = working; amber = error / stopped / stale; grey = absent.
    Returns {level: ok|warn|absent, color: green|amber|grey, state, line, tip, detail,
             reason, age_sec, stored_n, universe_n, pending_days, last_day}.
    File reads only."""
    def _age_text(sec):
        if sec is None:
            return "?"
        sec = max(0.0, sec)
        if sec < 90:
            return f"{sec:.0f}s"
        if sec < 5400:
            return f"{sec / 60:.0f}m"
        return f"{sec / 3600:.1f}h"

    def _n(v):
        try:
            return int(v)
        except (TypeError, ValueError):
            return None

    def _text(v):
        v = " ".join(str(v or "").split())
        return v or None

    p = Path(path) if path is not None else CM_HISTORY_STATE_PATH
    cap = CM_HISTORY_DETAIL_MAX
    out = {"level": "absent", "color": "grey", "state": "absent", "age_sec": None, "detail": None,
           "reason": None, "stored_n": None, "universe_n": None, "pending_days": None, "last_day": None}
    if not p.exists():
        out.update(line="Interpolated history: not running on this PC (no state file)", tip="CM -")
        return out
    try:
        d = json.loads(p.read_text(encoding="utf-8"))
        if not isinstance(d, dict):
            raise ValueError("not a JSON object")
    except Exception as exc:
        out.update(level="warn", color="amber", state="error", tip="CM ?",
                   line=f"Interpolated history: state file unreadable ({exc})"[:160])
        return out

    now = now or datetime.now(timezone.utc)
    if now.tzinfo is None:
        now = now.replace(tzinfo=timezone.utc)
    try:
        hb = datetime.fromisoformat(str(d.get("heartbeat") or "").replace("Z", "+00:00"))
        if hb.tzinfo is None:
            hb = hb.replace(tzinfo=timezone.utc)
    except Exception:
        hb = None
    age = (now - hb).total_seconds() if hb is not None else None
    raw = str(d.get("state") or "?").strip().lower()
    state = raw if raw in ("starting", "idle", "working", "error", "stopped") else "idle"
    stored, uni = _n(d.get("stored_n")), _n(d.get("universe_n"))
    pend, done = _n(d.get("pending_days")), _n(d.get("done_days")) or 0
    day, last_day = _text(d.get("day")), _text(d.get("last_day"))
    detail, last_error = _text(d.get("detail")), _text(d.get("last_error"))
    out.update(state=state, age_sec=age, stored_n=stored, universe_n=uni, pending_days=pend, last_day=last_day)

    if state == "working" and day:
        parts = [f"working on {day}" + (f" ({min(done + 1, pend)} of {pend} days)" if pend else "")]
    else:
        parts = [state.upper() if state in ("error", "stopped") else state]
    if stored is not None:
        parts.append(f"{stored} ticker{'' if stored == 1 else 's'} stored"
                     + (f" of {uni}" if uni is not None and uni != stored else ""))
    if last_day:
        parts.append(f"newest {last_day}")
    parts.append(f"hb {_age_text(age)} ago")
    line = "Interpolated history: " + " · ".join(parts)

    if age is None or age > CM_HISTORY_STALE_SEC:
        if raw == "error":
            why = (last_error or detail or "error")[:160]
            out.update(reason=why,
                       line=f"Interpolated history: NOT RUNNING - {why} ({_age_text(age)} ago) - "
                            f"is TST-CM-History running?")
        else:
            out.update(line=f"Interpolated history: NO HEARTBEAT for {_age_text(age)} "
                            f"(last: {raw}) - is TST-CM-History running?")
        out.update(level="warn", color="amber", state="stale", tip=f"CM stale {_age_text(age)}")
    elif state in ("error", "stopped"):
        why = (last_error or detail or "") if state == "error" else (detail or "")
        if why.strip().lower() == state:          # the lane's own "stopped" adds nothing
            why = ""
        out.update(level="warn", color="amber", reason=why or None,
                   detail=(detail[:cap] if detail and detail != why and detail.lower() != state else None),
                   tip="CM ERR" if state == "error" else "CM stopped",
                   line=(line + (f" - {why}" if why else ""))[:cap])
    else:
        tip = f"CM {min(done + 1, pend)}/{pend}" if (state == "working" and pend) else f"CM {state}"
        out.update(level="ok", color="green", tip=tip, line=line,
                   reason=last_error[:cap] if last_error else None,
                   detail=detail[:cap] if detail else None)
    return out


def cm_history_toast(prev, cur):
    """The toast for a change in the Interpolated history lane between two tray polls
    (``get_cm_history_status`` results), or None. Edge-triggered like ``option_calc_toast``:
    going into error or stale fires once; the first poll and recovering are quiet."""
    if not prev or not cur:
        return None
    bad = ("error", "stale")
    if cur.get("state") in bad and prev.get("state") not in bad:
        if cur.get("state") == "error" or cur.get("reason"):
            return f"Interpolated history: ERROR - {cur.get('reason') or 'see the tray status'}"
        return "Interpolated history: no heartbeat for 5 min"
    return None


# The Macro topics' series refresh (dashboard_tst/app/services/macro_refresh.py, v4.243): the
# web app fetches the seven topics' FRED / Yahoo series once a day and mirrors its state here
# (tray-sync rule). Not a lane: no heartbeat; the file says when it last ran and what failed.
MACRO_REFRESH_STATE_PATH = SKILL_DIR / "dashboard_tst" / "state" / "macro_refresh.json"
# The discussions sync (dashboard_tst/app/services/discussion_sync.py, v4.275): the Telegram long poll and
# the Discord thread re-reads that bring the members' contributions back into TradeHunter - tray-sync rule.
DISCUSSIONS_STATE_PATH = SKILL_DIR / "dashboard_tst" / "state" / "discussions_sync.json"
DISCUSSIONS_STALE_SEC = 5 * 60    # a Telegram poll older than 5 min while a token is saved -> amber


def get_discussions_status(path=None, now=None) -> dict:
    """The discussions sync from its state file. Line: ``Discussions: polling Telegram · last poll 09:12 ET ·
    4 stored · Discord 2 threads``; ``tip``: ``Disc OK`` / ``Disc stale`` / ``Disc err`` / ``Disc -``.
    Green = running and the Telegram poll (when polling) is fresh; amber = an error or a stale poll;
    grey = no file / switched off. File reads only."""
    p = Path(path) if path is not None else DISCUSSIONS_STATE_PATH
    out = {"level": "absent", "color": "grey", "state": "absent", "line": "Discussions: no sync on this PC (no state file)", "tip": "Disc -"}
    if not p.exists():
        return out
    try:
        d = json.loads(p.read_text(encoding="utf-8"))
        if not isinstance(d, dict):
            raise ValueError("not a JSON object")
    except Exception as exc:
        out.update(level="warn", color="amber", state="error", tip="Disc ?", line=f"Discussions: state file unreadable ({exc})"[:160])
        return out
    if d.get("off"):
        out.update(state="off", tip="Disc off", line="Discussions: sync switched off (TST_DISCUSSIONS_SYNC=0)")
        return out
    now = now or datetime.now(timezone.utc)
    if now.tzinfo is None:
        now = now.replace(tzinfo=timezone.utc)
    tg = d.get("telegram") or {}
    dc = d.get("discord") or {}
    parts = []
    stale = False
    if tg.get("polling"):
        lp = tg.get("last_poll")
        when = _option_calc_et(lp, now) if lp else None
        parts.append("polling Telegram" + (f" · last poll {when or lp}" if lp else ""))
        try:
            age = (now - datetime.strptime(lp, "%Y-%m-%dT%H:%M:%SZ").replace(tzinfo=timezone.utc)).total_seconds() if lp else None
        except ValueError:
            age = None
        stale = age is not None and age > DISCUSSIONS_STALE_SEC
    else:
        parts.append("Telegram not polled")
    parts.append(f"{int(tg.get('stored_total') or 0) + int(dc.get('stored_total') or 0)} stored")
    if dc.get("last_pass"):
        parts.append(f"Discord {dc.get('threads', 0)} threads")
    err = tg.get("last_error") or dc.get("last_error") or d.get("last_error")
    if err:
        parts.append(f"error: {err}"[:80])
    line = "Discussions: " + " · ".join(parts)
    if not d.get("running"):
        out.update(level="warn", color="amber", state="stopped", tip="Disc stop", line="Discussions: sync not running" + (f" (last: {line[13:]})" if parts else ""))
    elif err:
        out.update(level="warn", color="amber", state="error", tip="Disc err", line=line)
    elif stale:
        out.update(level="warn", color="amber", state="stale", tip="Disc stale", line=line)
    else:
        out.update(level="ok", color="green", state="ok", tip="Disc OK", line=line)
    return out
# The calendar alerts (dashboard_tst/app/services/cal_alerts.py, v4.304): the web app sends one daily digest of
# the day's releases and earnings into Telegram / Discord and writes its state here - tray-sync rule.
CAL_ALERTS_STATE_PATH = SKILL_DIR / "dashboard_tst" / "state" / "cal_alerts.json"


def get_cal_alerts_status(path=None, now=None) -> dict:
    """The calendar alerts worker from its state file. Line: ``Calendar alerts: on · next 20:00 MYT · last
    2026-12-02 sent 2 / err 0``; ``tip``: ``Cal OK`` / ``Cal err`` / ``Cal off`` / ``Cal -``. Green = on and the
    last run had no error; amber = an error (or on but the worker stopped); grey = no file / off. File reads only."""
    from datetime import timedelta
    p = Path(path) if path is not None else CAL_ALERTS_STATE_PATH
    out = {"level": "absent", "color": "grey", "state": "absent", "line": "Calendar alerts: no worker on this PC (no state file)", "tip": "Cal -"}
    if not p.exists():
        return out
    try:
        d = json.loads(p.read_text(encoding="utf-8"))
        if not isinstance(d, dict):
            raise ValueError("not a JSON object")
    except Exception as exc:
        out.update(level="warn", color="amber", state="error", tip="Cal ?", line=f"Calendar alerts: state file unreadable ({exc})"[:160])
        return out
    if d.get("off"):
        out.update(state="off", tip="Cal off", line="Calendar alerts: worker switched off (TST_CAL_ALERTS=0)")
        return out
    parts = ["on" if d.get("on") else "off"]
    nd = d.get("next_due")
    if d.get("on") and nd:
        try:
            nxt = datetime.fromisoformat(str(nd).replace("Z", "+00:00"))
            if nxt.tzinfo is None:
                nxt = nxt.replace(tzinfo=timezone.utc)
            nxt = nxt.astimezone(timezone(timedelta(hours=8)))
            today = (now or datetime.now(timezone.utc)).astimezone(timezone(timedelta(hours=8))).date()
            parts.append("next " + (f"{nxt:%H:%M} MYT" if nxt.date() <= today else f"{nxt:%a %H:%M} MYT"))
        except ValueError:
            parts.append(f"next {nd}")
    lr = d.get("last_result") or {}
    errs = int(lr.get("errors") or 0)
    if lr:
        parts.append(f"last {lr.get('day') or '?'} sent {int(lr.get('sent') or 0)} / err {errs}")
    err = d.get("last_error")
    if err:
        parts.append(f"error: {err}"[:80])
    line = "Calendar alerts: " + " · ".join(parts)
    if not d.get("on"):
        out.update(state="off", tip="Cal off", line=line)
    elif not d.get("running"):
        out.update(level="warn", color="amber", state="stopped", tip="Cal stop", line=line + " · worker not running")
    elif errs or err:
        out.update(level="warn", color="amber", state="error", tip="Cal err", line=line)
    else:
        out.update(level="ok", color="green", state="ok", tip="Cal OK", line=line)
    return out


MACRO_REFRESH_STALE_SEC = 36 * 3600   # a daily run older than 36 h -> amber


def get_macro_series_status(path=None, now=None) -> dict:
    """The Macro page's daily series refresh from its state file: when it last ran, how many
    series, how many failed. Line: ``Macro series: 35 series · last refresh 07:05 ET ·
    2 failed``; ``tip``: ``Macro OK`` / ``Macro 2 fail`` / ``Macro stale`` / ``Macro -``.
    Colour: green = ran within 36 h with nothing failed; amber = failures, an error or a
    stale run; grey = no file (the web app does not run on this PC). File reads only."""
    p = Path(path) if path is not None else MACRO_REFRESH_STATE_PATH
    out = {"level": "absent", "color": "grey", "state": "absent", "age_sec": None, "failed": 0,
           "indicators": None, "line": "Macro series: no refresh on this PC (no state file)", "tip": "Macro -"}
    if not p.exists():
        return out
    try:
        d = json.loads(p.read_text(encoding="utf-8"))
        if not isinstance(d, dict):
            raise ValueError("not a JSON object")
    except Exception as exc:
        out.update(level="warn", color="amber", state="error", tip="Macro ?",
                   line=f"Macro series: state file unreadable ({exc})"[:160])
        return out
    now = now or datetime.now(timezone.utc)
    if now.tzinfo is None:
        now = now.replace(tzinfo=timezone.utc)
    if d.get("off"):
        out.update(state="off", tip="Macro off", line="Macro series: daily refresh switched off (TST_MACRO_REFRESH=0)")
        return out
    fin = d.get("last_finished")
    failed = d.get("failed") or []
    n = d.get("indicators")
    out.update(failed=len(failed), indicators=n)
    if d.get("running"):
        out.update(level="ok", color="green", state="running", tip="Macro run",
                   line="Macro series: refreshing now" + (f" ({n} series)" if n else ""))
        return out
    if not fin:
        nxt = d.get("next_at") or ""
        out.update(level="ok", color="green", state="waiting", tip="Macro wait",
                   line="Macro series: not refreshed yet since the web app started"
                        + (f" · next {_option_calc_et(nxt, now) or nxt}" if nxt else ""))
        return out
    try:
        fin_dt = datetime.strptime(fin, "%Y-%m-%dT%H:%M:%SZ").replace(tzinfo=timezone.utc)
        age = (now - fin_dt).total_seconds()
    except ValueError:
        age = None
    out["age_sec"] = age
    when = _option_calc_et(fin, now) or fin
    parts = [f"{n} series" if n is not None else "? series", f"last refresh {when}"]
    if d.get("added"):
        parts.append(f"{d['added']} new")
    if failed:
        parts.append(f"{len(failed)} failed ({', '.join(str(f.get('key')) for f in failed[:3])})")
    if d.get("last_error"):
        parts.append(f"error: {d['last_error']}"[:80])
    line = "Macro series: " + " · ".join(parts)
    if d.get("last_error") or failed:
        out.update(level="warn", color="amber", state="error", tip=f"Macro {len(failed) or 1} fail", line=line)
    elif age is not None and age > MACRO_REFRESH_STALE_SEC:
        out.update(level="warn", color="amber", state="stale", tip="Macro stale", line=line + " · STALE")
    else:
        out.update(level="ok", color="green", state="ok", tip="Macro OK", line=line)
    return out


def option_calc_toast(prev, cur):
    """The toast for a change in the Option Calculator lane between two tray polls
    (``get_option_calc_status`` results), or None. Edge-triggered, so a state that lasts
    fires once: going into error (the reason) or stale ("no heartbeat for 5 min") from any
    other state. Nothing on the first poll after the tray starts (``prev`` None), and
    recovering is quiet."""
    if not prev or not cur:
        return None
    bad = ("error", "stale")
    if cur.get("state") in bad and prev.get("state") not in bad:
        if cur.get("state") == "error" or cur.get("reason"):
            return f"Option calculator: ERROR - {cur.get('reason') or 'see the tray status'}"
        return "Option calculator: no heartbeat for 5 min"
    return None


# ---- Icon generation (no .ico files needed — drawn at startup) ----

def _make_circle_icon(color: tuple, size: int = 64,
                      progress: float = 0.0,
                      heartbeat_phase: int = 0,
                      alert: bool = False) -> Image.Image:
    """64×64 PNG circle in the given RGBA color. Black 2px outline.

    Composes up to FOUR visible signals into one icon:

    - **Fill color** = ingest state (green/yellow/red/gray)
    - **Outer white arc** = progress fraction (0.0 → 1.0 fills the ring
      clockwise from 12 o'clock). Sits just inside the black outline.
    - **Centered percentage text** ("22%" / "100%") = numeric progress, drawn
      bold white with black outline for legibility on any background.
    - **Subtle fill brightening on heartbeat_phase=1** = proof-of-life pulse.
      Alternating phases create a visible breath; the colored circle is the
      pulse surface, since the percentage text replaced the old inner dot."""
    img = Image.new("RGBA", (size, size), (0, 0, 0, 0))
    draw = ImageDraw.Draw(img)
    pad = 4

    # Heartbeat pulse: lighten the fill ~12% on the "beat" phase.
    fill = color
    if heartbeat_phase > 0:
        r, g, b, a = color
        fill = (min(255, r + 30), min(255, g + 30), min(255, b + 30), a)

    # Alert outline: a thick RED ring when the latest deep check found data
    # integrity issues (corruption / empty / schema / Tier-2 flagged). This
    # rides ON TOP of the ingest-state fill colour so the user sees BOTH the
    # ingest state and a clear "data is bad" alarm at a glance (tray-sync rule).
    _outline = (239, 68, 68, 255) if alert else (0, 0, 0, 255)
    draw.ellipse(
        [pad, pad, size - pad, size - pad],
        fill=fill,
        outline=_outline,
        width=5 if alert else 2,
    )

    # Outer progress arc — sits inside the black outline so it reads as a
    # "ring around the icon". White for max contrast against any state color.
    if progress > 0.0:
        progress = max(0.0, min(1.0, progress))
        arc_inset = pad + 3
        # PIL angles: 0° = 3 o'clock, clockwise. We want 12 o'clock start.
        start = -90
        end = -90 + (360 * progress)
        draw.arc(
            [arc_inset, arc_inset, size - arc_inset, size - arc_inset],
            start=start, end=end,
            fill=(255, 255, 255, 255),
            width=4,
        )

    # Percentage text — only draw when progress rounds to >= 1%. Below that,
    # showing "0%" would be misleading (it's NOT zero, just very small).
    if progress >= 0.005:
        pct = int(round(progress * 100))
        text = f"{pct}%"
        # Auto-shrink font for 100% (4 chars) so it doesn't bleed off the
        # icon. 22px works for 1-99%; bumps down to 18px once we hit 100%.
        font = _load_bold_font(18 if pct >= 100 else 22)

        # Centre using textbbox (Pillow ≥ 10.0)
        try:
            bbox = draw.textbbox((0, 0), text, font=font)
            text_w = bbox[2] - bbox[0]
            text_h = bbox[3] - bbox[1]
            x = (size - text_w) // 2 - bbox[0]
            y = (size - text_h) // 2 - bbox[1]
        except AttributeError:
            # Pillow < 10 fallback — coarse centering
            text_w, text_h = draw.textsize(text, font=font)  # type: ignore[attr-defined]
            x = (size - text_w) // 2
            y = (size - text_h) // 2

        # Black halo for legibility against any state color, then white fill
        for dx in (-1, 0, 1):
            for dy in (-1, 0, 1):
                if dx == 0 and dy == 0:
                    continue
                draw.text((x + dx, y + dy), text, font=font, fill=(0, 0, 0, 255))
        draw.text((x, y), text, font=font, fill=(255, 255, 255, 255))

    return img


# State colors (RGBA)
_GREEN  = (34, 197, 94, 255)    # green-500
_YELLOW = (250, 204, 21, 255)   # yellow-400
_RED    = (239, 68, 68, 255)    # red-500
_GRAY   = (156, 163, 175, 255)  # gray-400

_STATE_COLORS = {
    "running": _GREEN,
    "idle":    _YELLOW,
    "stopped": _RED,
    "unknown": _GRAY,
}


def _icon_for(state: str, frame_index: int, progress: float,
              alert: bool = False) -> Image.Image:
    """Build the tray icon for the current (state, heartbeat phase, progress).

    Four visible signals composed in one icon:
      - **Color** = ingest state (green/yellow/red/gray)
      - **Centered % text** = numeric progress (1% – 100%)
      - **Outer arc** = same progress as a visual gauge
      - **Background pulse** (running only) = tray script is alive (heartbeat)
        — the fill brightens slightly every other frame

    Why compose dynamically instead of pre-rendering: progress changes every
    poll, so we can't cache the full icon set. PIL renders a 64×64 image in
    ~1-2ms — cheap enough to redo on every heartbeat tick (1Hz) or status
    poll (every 30s for static states)."""
    color = _STATE_COLORS.get(state, _GRAY)
    # Background brightness pulse: only when running. Other states are static
    # — no point pulsing when nothing's being written.
    heartbeat_phase = (frame_index % 2) if state == "running" else 0
    return _make_circle_icon(color, progress=progress,
                             heartbeat_phase=heartbeat_phase, alert=alert)


# ---- Menu actions ----
#
# Architecture (2026-05-27, after the subprocess approach proved to kill the
# parent tray process on Windows):
#
#   - The Tk root + progress window are created ONCE by main() on the
#     interpreter's real main thread, then immediately withdrawn (hidden).
#   - pystray runs in a daemon thread (its Show Status / Quit callbacks
#     fire on that thread).
#   - Cross-thread communication uses a Queue + a periodic Tk-side poll
#     (root.after(100, ...)). Tk widgets are NEVER touched from the
#     pystray thread -- only the queue is.
#   - "Show Status" enqueues 'show'; the Tk poll deiconifies + lifts.
#   - "Close" / Esc / WM_DELETE withdraws (hides) the window, NOT
#     destroys -- so subsequent Show Status clicks reuse the same
#     persistent window.
#   - "Quit" enqueues 'quit'; the Tk poll calls icon.stop() then
#     root.quit() which ends mainloop and exits cleanly.
#
# Why this replaces the previous subprocess approach:
#   The previous code (3a7bcf2) spawned a fresh Python process per click
#   to dodge the "main thread is not in main loop" tkinter error. That
#   worked the first click but on Windows the spawn somehow caused the
#   PARENT tray process to die, so the tray icon disappeared after the
#   first window-open. Confirmed 2026-05-27 via process queries:
#   Get-CimInstance returned no python.exe with tray_status.py after the
#   first click. The proper fix is the Tk-on-main-thread pattern --
#   single process, persistent window, no spawn churn.

_command_queue: "queue.Queue[str]" = queue.Queue()


def _build_progress_window(root):
    """Build the progress-window widgets on `root` and wire up the periodic
    refresh + animation callbacks. The window starts hidden (root.withdraw
    is called by main BEFORE this builds); `_command_queue` 'show' commands
    deiconify it.

    Called ONCE at startup. The widgets, refresh_data + animate scheduling,
    and close-handler are all permanent for the process lifetime. Closing
    the window via the X / Close button / Escape calls root.withdraw() so
    the next Show Status click can re-show without rebuilding anything.
    """
    import tkinter as tk
    from tkinter import ttk

    win = root   # use the root window directly as the progress window
    win.title("Ingest Progress")
    # Sized to fit all lines (pct, progress, count, completed-through, gateway,
    # deep-check, live, detail, eta) PLUS the operator buttons + action line +
    # Close. Height grew when those were added; allow vertical resize so future
    # additions can never cover the Close button again.
    win.geometry("460x840")
    win.minsize(460, 750)
    win.resizable(False, True)
    win.attributes('-topmost', True)
    win.configure(bg='#1a1a1a')

    # Dark theme for ttk widgets (defaults look like Windows 95)
    style = ttk.Style(win)
    try:
        style.theme_use('clam')   # 'clam' respects custom colors better than 'vista'
    except Exception:
        pass
    style.configure(
        'Ingest.Horizontal.TProgressbar',
        background='#5fd97a',
        troughcolor='#262626',
        bordercolor='#1a1a1a',
        lightcolor='#5fd97a',
        darkcolor='#3fb55c',
        thickness=22,
    )
    # Purple bar for the deep-check section (matches the 'Deep check' button).
    style.configure(
        'Deep.Horizontal.TProgressbar',
        background='#a78bfa',
        troughcolor='#262626',
        bordercolor='#1a1a1a',
        lightcolor='#a78bfa',
        darkcolor='#7c5cd6',
        thickness=14,
    )

    # ── NOW banner ─────────────────────────────────────────────────────────
    # The single most-important line: a plain-language statement of WHAT is
    # running right now (deep check / ingest / idle), so the user never has to
    # decode the dials below. refresh_data() rewrites it every 3s.
    now_var = tk.StringVar(value='NOW:  starting…')
    now_lbl = tk.Label(
        win, textvariable=now_var, font=('Segoe UI', 12, 'bold'),
        bg='#10243a', fg='#cfe6ff', wraplength=430, justify='center',
        padx=10, pady=7,
    )
    now_lbl.pack(fill='x', padx=10, pady=(10, 6))

    # ── INGEST section ─────────────────────────────────────────────────────
    tk.Label(win, text='INGEST', font=('Segoe UI', 8, 'bold'),
             bg='#1a1a1a', fg='#5f7fa6').pack(pady=(2, 0))

    # Big centered percentage
    pct_var = tk.StringVar(value='—')
    pct_lbl = tk.Label(
        win, textvariable=pct_var,
        font=('Segoe UI', 44, 'bold'),
        bg='#1a1a1a', fg='#5fd97a',
    )
    pct_lbl.pack(pady=(2, 6))

    # Visual progress bar
    pb_var = tk.DoubleVar(value=0)
    ttk.Progressbar(
        win, length=380, mode='determinate', maximum=100,
        variable=pb_var,
        style='Ingest.Horizontal.TProgressbar',
    ).pack(padx=20, pady=(0, 12))

    # "X / N symbols" line
    count_var = tk.StringVar(value='-')
    tk.Label(
        win, textvariable=count_var, font=('Segoe UI', 12, 'bold'),
        bg='#1a1a1a', fg='#cccccc',
    ).pack(pady=(0, 2))

    # Current letter + latest symbol
    detail_var = tk.StringVar(value='-')
    tk.Label(
        win, textvariable=detail_var, font=('Segoe UI', 10),
        bg='#1a1a1a', fg='#888888',
    ).pack(pady=1)

    # Rate + ETA
    eta_var = tk.StringVar(value='-')
    tk.Label(
        win, textvariable=eta_var, font=('Segoe UI', 10),
        bg='#1a1a1a', fg='#888888',
    ).pack(pady=1)

    # Live indicator: spinner glyph + colored status dot + "Ns ago" counter.
    # Updates every 150ms (animate()) independently of the 3s data refresh,
    # so the user sees continuous motion as long as the script is alive --
    # AND a green-vs-red dot for whether the watcher itself is alive.
    live_var = tk.StringVar(value='- waiting...')
    live_lbl = tk.Label(
        win, textvariable=live_var, font=('Consolas', 10),
        bg='#1a1a1a', fg='#888888',
    )
    live_lbl.pack(pady=(1, 4))

    # "Data complete through: YYYY-MM-DD" — the ingest currency the user asked for
    through_var = tk.StringVar(value='Completed through: -')
    tk.Label(
        win, textvariable=through_var, font=('Segoe UI', 12, 'bold'),
        bg='#1a1a1a', fg='#5fd97a',
    ).pack(pady=(0, 2))

    # ── SERVICES section ───────────────────────────────────────────────────
    tk.Label(win, text='SERVICES', font=('Segoe UI', 8, 'bold'),
             bg='#1a1a1a', fg='#5f7fa6').pack(pady=(8, 0))

    # Supervisor live/down indicator (tray-sync rule) — it's what keeps the
    # Gateway up + resurrects it, so its health is the most important signal.
    sup_var = tk.StringVar(value='Supervisor: -')
    sup_lbl = tk.Label(
        win, textvariable=sup_var, font=('Segoe UI', 11, 'bold'),
        bg='#1a1a1a', fg='#888888',
    )
    sup_lbl.pack(pady=(0, 2))

    # IB Gateway live/down indicator (tray-sync rule)
    gw_var = tk.StringVar(value='Gateway: -')
    gw_lbl = tk.Label(
        win, textvariable=gw_var, font=('Segoe UI', 11, 'bold'),
        bg='#1a1a1a', fg='#888888',
    )
    gw_lbl.pack(pady=(0, 2))

    # Designed Gateway on/off schedule (static — mirrors ingest_supervisor:
    # nightly run 20:10–08:00 ET, weekday blackout 08:00–20:10 ET for the user's
    # manual trading, Gateway kept ON all weekend Sat 00:00 → Mon 08:00 ET for
    # seeding/backfill). So the user knows when it's up/down by design.
    tk.Label(
        win,
        text=("By design — ON nightly 20:10–08:00 ET  ·  "
              "ON all weekend (Sat→Mon 08:00 ET) for seeding  ·  "
              "OFF Mon–Fri 08:00–20:10 ET (your trading)"),
        font=('Segoe UI', 8), bg='#1a1a1a', fg='#6b7280',
        wraplength=430, justify='center',
    ).pack(pady=(0, 4))

    # Options v2 collector (dashboard_tst, task TST-Options-Collector) - tray-sync
    # rule. Green running / amber error or no heartbeat for 5 min / grey no file.
    opt_var = tk.StringVar(value='Options collector: -')
    opt_lbl = tk.Label(
        win, textvariable=opt_var, font=('Segoe UI', 10),
        bg='#1a1a1a', fg='#888888', wraplength=430, justify='center',
    )
    opt_lbl.pack(pady=(0, 4))

    # Options Screener collector (dashboard_tst, task TST-Options-Screener) - tray-sync
    # rule. Green working / amber error, a warning or no heartbeat for 5 min / grey no
    # file. The second line is the collector's own sentence (what it is doing now); it is
    # packed only while there is one.
    scr_var = tk.StringVar(value='Options screener: -')
    scr_lbl = tk.Label(
        win, textvariable=scr_var, font=('Segoe UI', 10),
        bg='#1a1a1a', fg='#888888', wraplength=430, justify='center',
    )
    scr_lbl.pack(pady=(0, 4))
    scr_detail_var = tk.StringVar(value='')
    scr_detail_lbl = tk.Label(
        win, textvariable=scr_detail_var, font=('Segoe UI', 9),
        bg='#1a1a1a', fg='#9ca3af', wraplength=430, justify='center',
    )

    # Option Calculator lane (dashboard_tst, task TST-Option-Calc) - tray-sync rule.
    # Green working / amber error, stopped or no heartbeat for 5 min / grey no file. The
    # second line is the lane's own sentence; it is packed only while there is one.
    calc_var = tk.StringVar(value='Option calculator: -')
    calc_lbl = tk.Label(
        win, textvariable=calc_var, font=('Segoe UI', 10),
        bg='#1a1a1a', fg='#888888', wraplength=430, justify='center',
    )
    calc_lbl.pack(pady=(0, 4))
    calc_detail_var = tk.StringVar(value='')
    calc_detail_lbl = tk.Label(
        win, textvariable=calc_detail_var, font=('Segoe UI', 9),
        bg='#1a1a1a', fg='#9ca3af', wraplength=430, justify='center',
    )
    # Interpolated history lane (dashboard_tst, task TST-CM-History, v4.281) - tray-sync rule.
    # Green working / amber error, stopped or no heartbeat for 5 min / grey no file. The
    # second line is the lane's own sentence; it is packed only while there is one.
    cmh_var = tk.StringVar(value='Interpolated history: -')
    cmh_lbl = tk.Label(
        win, textvariable=cmh_var, font=('Segoe UI', 10),
        bg='#1a1a1a', fg='#888888', wraplength=430, justify='center',
    )
    cmh_lbl.pack(pady=(0, 4))
    cmh_detail_var = tk.StringVar(value='')
    cmh_detail_lbl = tk.Label(
        win, textvariable=cmh_detail_var, font=('Segoe UI', 9),
        bg='#1a1a1a', fg='#9ca3af', wraplength=430, justify='center',
    )
    # Macro topics' daily series refresh (dashboard_tst web app, v4.243) - tray-sync rule.
    macro_var = tk.StringVar(value='Macro series: -')
    macro_lbl = tk.Label(
        win, textvariable=macro_var, font=('Segoe UI', 10),
        bg='#1a1a1a', fg='#888888', wraplength=430, justify='center',
    )
    macro_lbl.pack(pady=(0, 4))
    # Discussions sync (dashboard_tst web app, v4.275) - tray-sync rule.
    disc_var = tk.StringVar(value='Discussions: -')
    disc_lbl = tk.Label(
        win, textvariable=disc_var, font=('Segoe UI', 10),
        bg='#1a1a1a', fg='#888888', wraplength=430, justify='center',
    )
    disc_lbl.pack(pady=(0, 4))
    # Calendar alerts (dashboard_tst web app, v4.304) - tray-sync rule.
    cal_var = tk.StringVar(value='Calendar alerts: -')
    cal_lbl = tk.Label(
        win, textvariable=cal_var, font=('Segoe UI', 10),
        bg='#1a1a1a', fg='#888888', wraplength=430, justify='center',
    )
    cal_lbl.pack(pady=(0, 4))

    # ── DEEP CHECK section ─────────────────────────────────────────────────
    tk.Label(win, text='DEEP CHECK', font=('Segoe UI', 8, 'bold'),
             bg='#1a1a1a', fg='#8b7fb6').pack(pady=(6, 0))

    # Latest deep-check / integrity result (tray-sync rule)
    deepcheck_var = tk.StringVar(value='Deep check: -')
    deepcheck_lbl = tk.Label(
        win, textvariable=deepcheck_var, font=('Segoe UI', 10),
        bg='#1a1a1a', fg='#888888', wraplength=430, justify='center',
    )
    deepcheck_lbl.pack(pady=(0, 2))

    # Live deep-check progress bar — only meaningful while a deep check runs
    # (fed by _deepcheck_progress.json via get_deepcheck_progress()). Sits at 0
    # when idle; the result line above shows the last outcome.
    deep_pb_var = tk.DoubleVar(value=0)
    ttk.Progressbar(
        win, length=380, mode='determinate', maximum=100,
        variable=deep_pb_var, style='Deep.Horizontal.TProgressbar',
    ).pack(padx=20, pady=(0, 2))
    deepprog_var = tk.StringVar(value='idle')
    deepprog_lbl = tk.Label(
        win, textvariable=deepprog_var, font=('Consolas', 9),
        bg='#1a1a1a', fg='#888888',
    )
    deepprog_lbl.pack(pady=(0, 4))

    # ---- Operator controls: Start Gateway / Run ad-hoc ingest -------------
    # User wants manual Gateway + ingest control from the tray (no RDP needed).
    # Both launch in a NEW CONSOLE so progress is visible, and both reuse the
    # SAME scripts/config the supervisor uses (DRY) — wait_and_ingest.py resolves
    # data_root / clientId / secrets via scripts/_common, i.e. "reads the env".
    import shutil as _shutil
    import subprocess as _subprocess
    import threading as _threading
    import time as _time
    from tkinter import messagebox as _msg

    def _spawn_console(cmd, cwd):
        flags = getattr(_subprocess, "CREATE_NEW_CONSOLE", 0)
        return _subprocess.Popen(cmd, cwd=str(cwd), creationflags=flags)

    action_var = tk.StringVar(value='')

    def _ingest_cmd():
        py = _shutil.which("py") or r"C:\Windows\py.exe"
        # mirror ingest_supervisor's top-up (symbols file + timeframes)
        try:
            from ingest_supervisor import SYMBOLS_FILE as _SF, TOPUP_TIMEFRAMES as _TT
        except Exception:
            _SF, _TT = "resources/universe_full.txt", "daily:730,5min:180,3min:180"
        cmd = [py, "-3.12", str(SKILL_DIR / "scripts" / "wait_and_ingest.py"),
               "--symbols-file", str(SKILL_DIR / _SF),
               "--timeframes", _TT, "--topup"]
        # Recency-skip cutoff = the last TRADING day, NOT today's calendar date.
        # On a weekend "today" (Sat/Sun) is a non-trading day, so nothing is
        # "fresh through" it and --topup re-fetches the ENTIRE universe at full
        # tail depth (~85h of +0-bar fetches — the 2026-06-07 weekend stall).
        # Stepping back to the last weekday skips everything already current and
        # fetches only genuine gaps (minutes). Holidays ignored (harmless).
        try:
            from _common import et_now
            import datetime as _dt
            d = et_now().date()
            while d.weekday() >= 5:          # Sat/Sun -> back to Friday
                d -= _dt.timedelta(days=1)
            cmd += ["--fresh-through", d.isoformat()]
        except Exception:
            pass
        return cmd

    def _ui(msg):
        """Set the action line from a worker thread (marshal onto the Tk loop)."""
        try:
            win.after(0, lambda: action_var.set(msg))
        except Exception:
            pass

    def _kill_procs(pattern):
        """Force-kill any process whose command line matches `pattern` (regex).
        Shells to PowerShell (reliable on Server 2019, no psutil dependency).
        Idempotent: starting Gateway/ingest first clears existing instances so a
        new one can't collide (duplicate Gateway session / clientId-84 overlap ->
        'qualify_failed: Socket disconnect')."""
        ps = ("Get-CimInstance Win32_Process | Where-Object { $_.CommandLine "
              f"-match '{pattern}' }} | ForEach-Object {{ Stop-Process -Id "
              "$_.ProcessId -Force -EA SilentlyContinue }")
        try:
            _subprocess.run(["powershell", "-NoProfile", "-NonInteractive",
                             "-Command", ps], timeout=30,
                            creationflags=getattr(_subprocess, "CREATE_NO_WINDOW", 0))
        except Exception:
            pass

    def start_gateway():
        try:
            if get_gateway_status().get('up'):
                action_var.set("Gateway already LIVE")
                return
        except Exception:
            pass
        if not _msg.askyesno("Start IB Gateway",
                "Launch IB Gateway (IBC) now?\n\nDon't do this while you are "
                "trading manually on the same IBKR account — two sessions "
                "collide and IBKR kicks one."):
            return

        def worker():
            # Port wasn't up -> clear any half-dead Gateway so we start exactly
            # one clean session (a duplicate gets kicked by IBKR).
            _ui("Clearing any stale Gateway…")
            _kill_procs("ibgateway")
            _time.sleep(2)
            bat = SKILL_DIR / "ibc" / "StartIBC-intraday.bat"
            try:
                _spawn_console(["cmd.exe", "/c", str(bat)], bat.parent)
                _ui("Gateway start requested - watch for LIVE (~30-60s)")
            except Exception as exc:
                _ui(f"Gateway start failed: {exc}")
        _threading.Thread(target=worker, daemon=True).start()

    def run_ingest():
        if not _msg.askyesno("Run ingest now",
                "Launch an ad-hoc top-up ingest now?\n\nAny running ingest is "
                "stopped first, then a fresh one starts (needs IB Gateway LIVE)."):
            return

        def worker():
            # Idempotent start: kill any existing ingest, then WAIT for IBKR to
            # release clientId 84 before reconnecting — otherwise the new session
            # overlaps the old one and IBKR drops it (qualify_failed: Socket
            # disconnect). Done off the Tk thread so the wait doesn't freeze the UI.
            _ui("Stopping any running ingest…")
            _kill_procs("wait_and_ingest|ibkr_history")
            for i in range(15, 0, -1):
                _ui(f"Waiting {i}s for IBKR to release clientId 84…")
                _time.sleep(1)
            try:
                proc = _spawn_console(_ingest_cmd(), SKILL_DIR)
                up = False
                try:
                    up = get_gateway_status().get('up', False)
                except Exception:
                    pass
                tail = "" if up else "  (Gateway down - it will wait)"
                _ui(f"Ingest launched (PID {proc.pid}){tail}")
            except Exception as exc:
                _ui(f"Ingest launch failed: {exc}")
        _threading.Thread(target=worker, daemon=True).start()

    def run_deepcheck():
        if not _msg.askyesno("Run deep check",
                "Run a FULL parquet integrity deep-check now?\n\nReads every bar "
                "file (~10-15 min). Read-only — no Gateway needed, safe anytime. "
                "The result appears on the 'Deep check' line when done."):
            return

        def worker():
            from _common import get_data_root
            try:
                from _common import et_now
                ts = et_now().strftime("%Y%m%d_%H%M%S")
            except Exception:
                import datetime as _d
                ts = _d.datetime.now().strftime("%Y%m%d_%H%M%S")
            report = get_data_root() / f"_deepcheck_{ts}.txt"
            py = _shutil.which("py") or r"C:\Windows\py.exe"
            script = SKILL_DIR / "scripts" / "check_bars_integrity.py"
            # Tee-Object: show progress in the console AND write the report file,
            # so the tray's "Deep check" line (get_deepcheck_status) updates when
            # it finishes — same report the supervisor writes.
            cmd = ["powershell", "-NoProfile", "-Command",
                   f"& '{py}' -3.12 '{script}' --deep | Tee-Object -FilePath '{report}'"]
            try:
                _spawn_console(cmd, SKILL_DIR)
                _ui("Deep check started (~10-15 min) — result shows on the Deep check line")
            except Exception as exc:
                _ui(f"Deep check launch failed: {exc}")
        _threading.Thread(target=worker, daemon=True).start()

    def run_sidedoor_ingest():
        """Ad-hoc 'side door' ingest that works DURING the weekday blackout /
        market hours. Runs scripts/manual_ingest.ps1, which arms a timed manual
        override (so the supervisor won't shut the Gateway), starts the Gateway,
        runs a universe top-up, then disarms — the nightly schedule is untouched."""
        if not _msg.askyesno("Side-door ad-hoc ingest",
                "Open the IB Gateway and run an ad-hoc ingest NOW — even during the "
                "weekday blackout / market hours?\n\n"
                "This arms a TIMED manual override (4h, auto-expiring) so the "
                "supervisor won't shut the Gateway, runs a universe top-up, then "
                "disarms. The nightly schedule is NOT changed.\n\n"
                "ONLY do this when you are NOT trading manually on the same IBKR "
                "account — a second session can collide with your trading login."):
            return

        def worker():
            ps1 = SKILL_DIR / "scripts" / "manual_ingest.ps1"
            cmd = ["powershell", "-NoProfile", "-ExecutionPolicy", "Bypass",
                   "-File", str(ps1)]
            try:
                _spawn_console(cmd, SKILL_DIR)
                _ui("Side-door ingest launched (new window): arm override → start "
                    "Gateway → top-up → disarm")
            except Exception as exc:
                _ui(f"Side-door ingest launch failed: {exc}")
        _threading.Thread(target=worker, daemon=True).start()

    btn_row = tk.Frame(win, bg='#1a1a1a')
    btn_row.pack(pady=(8, 0))
    tk.Button(btn_row, text='Start Gateway', command=start_gateway,
              bg='#1f6f3f', fg='#ffffff', activebackground='#2a8a4f',
              activeforeground='#ffffff', relief='flat', font=('Segoe UI', 9),
              padx=12, pady=3, borderwidth=0).pack(side='left', padx=(0, 6))
    tk.Button(btn_row, text='Run ingest now', command=run_ingest,
              bg='#2a4a6f', fg='#ffffff', activebackground='#36608f',
              activeforeground='#ffffff', relief='flat', font=('Segoe UI', 9),
              padx=12, pady=3, borderwidth=0).pack(side='left', padx=(0, 6))
    tk.Button(btn_row, text='Deep check', command=run_deepcheck,
              bg='#5a3a6f', fg='#ffffff', activebackground='#6f4a8a',
              activeforeground='#ffffff', relief='flat', font=('Segoe UI', 9),
              padx=12, pady=3, borderwidth=0).pack(side='left')

    # Second row: the ad-hoc "side door" — opens the Gateway + ingests during the
    # blackout / market hours via a timed override, without touching the nightly
    # structure. Amber = caution (only when you're not trading).
    btn_row2 = tk.Frame(win, bg='#1a1a1a')
    btn_row2.pack(pady=(6, 0))
    tk.Button(btn_row2, text='⤵ Side-door ingest (ad-hoc, override)',
              command=run_sidedoor_ingest,
              bg='#8a5a1f', fg='#ffffff', activebackground='#a86f2a',
              activeforeground='#ffffff', relief='flat', font=('Segoe UI', 9),
              padx=12, pady=3, borderwidth=0).pack(side='left')

    tk.Label(win, textvariable=action_var, font=('Segoe UI', 9),
             bg='#1a1a1a', fg='#9bbcd6').pack(pady=(4, 0))

    # Close button
    # HIDE (withdraw), don't DESTROY -- destroy would kill the Tk root which
    # holds the whole tray process together. Subsequent Show Status clicks
    # just deiconify this same persistent window.
    def close():
        try:
            win.withdraw()
        except Exception:
            pass

    tk.Button(
        win, text='Close', command=close,
        bg='#333333', fg='#cccccc',
        activebackground='#555555', activeforeground='#ffffff',
        relief='flat', font=('Segoe UI', 9),
        padx=14, pady=2, borderwidth=0,
    ).pack(pady=(10, 0))

    # Shared state between the slow data refresh and the fast animation tick.
    # Closure over a single dict so animate() can read fields that
    # refresh_data() writes (last_write_dt, state) without re-reading the log.
    live_state: dict = {
        "spinner_idx": 0,
        "last_write_dt": None,    # datetime | None — when the watcher last wrote
        "have_data": False,       # bool — have we ever populated yet?
        "ingest_active": False,   # bool — an ingest run is in progress
        "ingest_finished": False, # bool — the current/last run completed (DONE)
    }

    # Braille spinner glyphs — 10 frames, animate by cycling the index every
    # 150ms. Renders fine in Consolas/Segoe UI on Windows 10+ / Server 2019.
    SPINNER = "⠋⠙⠹⠸⠼⠴⠦⠧⠇⠏"

    def refresh_data():
        """Heavy refresh: re-reads ingest_log via get_progress(). Every 3s."""
        try:
            if not win.winfo_exists():
                return
        except Exception:
            return
        try:
            ip = get_item_progress()
            if ip and ip.get("items_total"):
                # ITEM progress (preferred) — reflects real activity even when
                # every fetch is +0 (weekend top-ups), so a no-op pass reads as
                # "451/563 checked · +0 new · up to date", never "stuck".
                di = ip["items_done"]; tt = ip["items_total"]; nb = ip["new_bars"]
                frac = (di / tt * 100) if tt else 0.0
                pct_var.set(f"{frac:.0f}%")
                pb_var.set(frac)
                pct_lbl.configure(fg='#5fd97a' if frac >= 99.9 else '#888')
                newtxt = f"+{nb:,} new" if nb else "+0 new"
                count_var.set(f"{di:,} / {tt:,} checked   ·   {newtxt}")
                detail_var.set(
                    f"Latest: {ip['latest_sym']} {ip['latest_tf']}"
                    if ip.get("latest_sym") else "-"
                )
                if ip.get("finished"):
                    eta_var.set(("up to date" if nb == 0 else f"done — {newtxt}")
                                + f"   ({di:,}/{tt:,} checked)")
                else:
                    eta_var.set(f"checking…   {newtxt}")
                try:
                    live_state['last_write_dt'] = datetime.fromtimestamp(
                        ip["mtime"], tz=timezone.utc)
                except Exception:
                    pass
                live_state['have_data'] = di > 0
                live_state['ingest_finished'] = bool(ip.get("finished"))
                live_state['ingest_active'] = not bool(ip.get("finished"))
            else:
                # Fallback: bars-written progress from ingest_log.jsonl.
                p = get_progress()
                pct = (p.get('progress_fraction') or 0.0) * 100
                target = p.get('target') or 0
                done = p.get('symbols_done', 0)
                overshoot = p.get('overshoot', False)
                if overshoot:
                    pct_var.set("?")
                    pb_var.set(0)
                    pct_lbl.configure(fg='#facc15')   # amber
                else:
                    pct_var.set(f"{pct:.1f}%")
                    pb_var.set(pct)
                    pct_lbl.configure(fg='#888' if pct < 0.5 else '#5fd97a')
                tsrc = p.get('target_source') or 'universe'
                label = "to fetch" if tsrc == 'pre-flight' else "symbols"
                count_var.set(f"{done} / {target} {label}")
                cur_letter = p.get('current_letter') or '?'
                n_done = len(p.get('letters_done') or [])
                latest = p.get('latest_symbol') or '-'
                detail_var.set(
                    f"Letter {cur_letter} ({n_done} groups past)   -   Latest: {latest}"
                )
                eta_h = p.get('eta_hours')
                rate = p.get('rate_per_hour')
                if eta_h is not None and rate:
                    eta_var.set(
                        f"ETA: {eta_h:.1f}h ({eta_h/24:.1f}d)   -   "
                        f"Rate: {rate:.0f} syms/hr"
                    )
                else:
                    eta_var.set('ETA: gathering data...')
                last_iso = p.get('last_write_at')
                if last_iso:
                    try:
                        live_state['last_write_dt'] = datetime.fromisoformat(last_iso)
                    except Exception:
                        pass
                live_state['have_data'] = done > 0
                live_state['ingest_finished'] = False
                # No watcher item-log this iteration -> treat bars-written as
                # "active" only if it's recent (a direct ibkr_history run);
                # otherwise idle, so an old bars timestamp never reads as stalled.
                live_state['ingest_active'] = bool(
                    last_iso and (datetime.now(timezone.utc)
                                  - live_state['last_write_dt']).total_seconds() < RUN_OK_SEC
                ) if last_iso else False

            # Supervisor live/down (the resurrector — most important signal)
            try:
                sup = get_supervisor_status()
                if sup.get('alive'):
                    act = sup.get('action')
                    sup_var.set(f"Supervisor: LIVE" + (f"  ·  {act}" if act else ""))
                    sup_lbl.configure(fg='#5fd97a')   # green
                else:
                    sup_var.set("Supervisor: DOWN  (not running — install/start the task)")
                    sup_lbl.configure(fg='#ef4444')   # red — nothing will resurrect the Gateway
            except Exception:
                sup_var.set("Supervisor: ?")

            # IB Gateway live/down
            try:
                gw = get_gateway_status()
                if gw.get('up'):
                    gw_var.set(f"Gateway: LIVE  (port {gw['port']})")
                    gw_lbl.configure(fg='#5fd97a')   # green
                else:
                    gw_var.set(f"Gateway: down  (port {gw['port']})")
                    gw_lbl.configure(fg='#888888')   # gray (normal when idle/blackout)
            except Exception:
                gw_var.set("Gateway: ?")

            # Options v2 collector heartbeat (green / amber / grey)
            try:
                oc = get_options_collector_status()
                opt_var.set(oc.get('line') or "Options collector: ?")
                opt_lbl.configure(fg={'green': '#5fd97a', 'amber': '#facc15'}.get(
                    oc.get('color'), '#888888'))
            except Exception:
                opt_var.set("Options collector: ?")
                opt_lbl.configure(fg='#888888')

            # Options Screener collector heartbeat (green / amber / grey) + its sentence
            sc_detail = ''
            try:
                sc = get_screener_collector_status()
                scr_var.set(sc.get('line') or "Options screener: ?")
                scr_lbl.configure(fg={'green': '#5fd97a', 'amber': '#facc15'}.get(
                    sc.get('color'), '#888888'))
                sc_detail = sc.get('detail') or ''
            except Exception:
                scr_var.set("Options screener: ?")
                scr_lbl.configure(fg='#888888')
            try:
                scr_detail_var.set(sc_detail)
                if sc_detail and not scr_detail_lbl.winfo_manager():
                    scr_detail_lbl.pack(after=scr_lbl, pady=(0, 4))
                elif not sc_detail and scr_detail_lbl.winfo_manager():
                    scr_detail_lbl.pack_forget()
            except Exception:
                pass

            # Option Calculator lane heartbeat (green / amber / grey) + its sentence
            oc_detail = ''
            try:
                ocs = get_option_calc_status()
                calc_var.set(ocs.get('line') or "Option calculator: ?")
                calc_lbl.configure(fg={'green': '#5fd97a', 'amber': '#facc15'}.get(
                    ocs.get('color'), '#888888'))
                oc_detail = ocs.get('detail') or ''
            except Exception:
                calc_var.set("Option calculator: ?")
                calc_lbl.configure(fg='#888888')
            try:
                calc_detail_var.set(oc_detail)
                if oc_detail and not calc_detail_lbl.winfo_manager():
                    calc_detail_lbl.pack(after=calc_lbl, pady=(0, 4))
                elif not oc_detail and calc_detail_lbl.winfo_manager():
                    calc_detail_lbl.pack_forget()
            except Exception:
                pass

            # Interpolated history lane heartbeat (green / amber / grey) + its sentence
            ch_detail = ''
            try:
                chs = get_cm_history_status()
                cmh_var.set(chs.get('line') or "Interpolated history: ?")
                cmh_lbl.configure(fg={'green': '#5fd97a', 'amber': '#facc15'}.get(
                    chs.get('color'), '#888888'))
                ch_detail = chs.get('detail') or ''
            except Exception:
                cmh_var.set("Interpolated history: ?")
                cmh_lbl.configure(fg='#888888')
            try:
                cmh_detail_var.set(ch_detail)
                if ch_detail and not cmh_detail_lbl.winfo_manager():
                    cmh_detail_lbl.pack(after=cmh_lbl, pady=(0, 4))
                elif not ch_detail and cmh_detail_lbl.winfo_manager():
                    cmh_detail_lbl.pack_forget()
            except Exception:
                pass

            # Macro series daily refresh (green / amber / grey)
            try:
                ms = get_macro_series_status()
                macro_var.set(ms.get('line') or "Macro series: ?")
                macro_lbl.configure(fg={'green': '#5fd97a', 'amber': '#facc15'}.get(
                    ms.get('color'), '#888888'))
            except Exception:
                macro_var.set("Macro series: ?")
                macro_lbl.configure(fg='#888888')

            # Discussions sync (green / amber / grey)
            try:
                ds = get_discussions_status()
                disc_var.set(ds.get('line') or "Discussions: ?")
                disc_lbl.configure(fg={'green': '#5fd97a', 'amber': '#facc15'}.get(
                    ds.get('color'), '#888888'))
            except Exception:
                disc_var.set("Discussions: ?")
                disc_lbl.configure(fg='#888888')

            # Calendar alerts (green / amber / grey)
            try:
                cs = get_cal_alerts_status()
                cal_var.set(cs.get('line') or "Calendar alerts: ?")
                cal_lbl.configure(fg={'green': '#5fd97a', 'amber': '#facc15'}.get(
                    cs.get('color'), '#888888'))
            except Exception:
                cal_var.set("Calendar alerts: ?")
                cal_lbl.configure(fg='#888888')

            # "Completed through" date (ingest currency)
            try:
                ct = get_completed_through()
                if ct.get('date'):
                    through_var.set(f"Completed through: {ct['date']}  ({ct['source']})")
                else:
                    through_var.set("Completed through: (no data yet)")
            except Exception:
                through_var.set("Completed through: -")

            # Deep-check result line (clean / issues / partial) + live progress bar
            dc_running = None
            try:
                dc = get_deepcheck_status()
                st = dc.get('status', '?')
                ts = f"  {dc['ts']}" if dc.get('ts') else ""
                deepcheck_var.set(f"Deep check: {st.upper()} - {dc.get('summary','')}{ts}")
                deepcheck_lbl.configure(fg='#ef4444' if st == 'issues'
                                        else ('#5fd97a' if st == 'clean' else '#888888'))
            except Exception:
                deepcheck_var.set("Deep check: -")
            try:
                dc_running = get_deepcheck_progress()
                if dc_running:
                    f = dc_running['frac'] * 100
                    deep_pb_var.set(f)
                    ph = dc_running['phase']
                    phlabel = {"tier1": "metadata pass", "tier2": "full-read pass"}.get(ph, ph)
                    deepprog_var.set(
                        f"running · {phlabel} · "
                        f"{dc_running['done']:,}/{dc_running['total']:,} files ({f:.0f}%)")
                    deepprog_lbl.configure(fg='#a78bfa')
                else:
                    deep_pb_var.set(0)
                    deepprog_var.set('idle')
                    deepprog_lbl.configure(fg='#888888')
            except Exception:
                deep_pb_var.set(0)
                deepprog_var.set('idle')

            # ── NOW banner: one plain-language line for what's running now ──
            try:
                if dc_running:
                    f = dc_running['frac'] * 100
                    now_var.set(f"NOW:  \U0001F50D deep check running — "
                                f"{dc_running['done']:,}/{dc_running['total']:,} files ({f:.0f}%)")
                    now_lbl.configure(bg='#2a1a3a', fg='#d8c7ff')
                elif live_state.get('ingest_active'):
                    now_var.set("NOW:  ⬇ ingest running — " + count_var.get())
                    now_lbl.configure(bg='#10243a', fg='#cfe6ff')
                elif live_state.get('ingest_finished'):
                    now_var.set("NOW:  ✓ ingest complete — " + eta_var.get())
                    now_lbl.configure(bg='#102a1c', fg='#bdf0cf')
                else:
                    now_var.set("NOW:  ✓ idle — nothing running")
                    now_lbl.configure(bg='#1f2937', fg='#cbd5e1')
            except Exception:
                pass
        except Exception as exc:
            pct_var.set('error')
            count_var.set(str(exc)[:60])

        try:
            win.after(3000, refresh_data)
        except Exception:
            pass

    def animate():
        """Light tick: advances spinner + recomputes 'Ns ago' from cached
        last_write_dt. Every 150ms. No file I/O."""
        try:
            if not win.winfo_exists():
                return
        except Exception:
            return
        try:
            i = live_state['spinner_idx'] % len(SPINNER)
            glyph = SPINNER[i]
            live_state['spinner_idx'] = i + 1

            # Liveness states (no longer "stalled" just because no NEW bars):
            #   finished      -> up to date (green)          run done, nothing new
            #   not active    -> idle (gray)                 no ingest running now
            #   active+recent -> running (green)             items advancing (+0 is fine)
            #   active+slow   -> running, slow (amber)       big/slow IBKR request
            #   active+frozen -> stalled (red)               no item ~20 min while active
            last_dt = live_state['last_write_dt']
            if live_state.get('ingest_finished'):
                live_var.set(f"{glyph}  ✓ up to date  ·  nothing new to ingest")
                live_lbl.configure(fg='#5fd97a')   # green
            elif not live_state.get('ingest_active'):
                live_var.set(f"{glyph}  ○ idle  ·  no ingest running")
                live_lbl.configure(fg='#888888')   # gray (not alarming)
            elif last_dt is None:
                live_var.set(f"{glyph}  starting…")
                live_lbl.configure(fg='#888888')
            else:
                age = max(0.0, (datetime.now(timezone.utc) - last_dt).total_seconds())
                if age < RUN_OK_SEC:
                    dot, dot_fg, word = '●', '#5fd97a', 'running'           # green
                elif age < RUN_SLOW_SEC:
                    dot, dot_fg, word = '●', '#facc15', 'running (slow)'    # amber
                else:
                    dot, dot_fg, word = '●', '#ef4444', 'stalled'          # red
                if age < 60:
                    age_str = f"{age:.0f}s ago"
                elif age < 3600:
                    age_str = f"{age/60:.0f}m ago"
                else:
                    age_str = f"{age/3600:.1f}h ago"
                live_var.set(f"{glyph}  {dot} {word}  ·  last item {age_str}")
                live_lbl.configure(fg=dot_fg)
        except Exception:
            pass

        try:
            win.after(150, animate)
        except Exception:
            pass

    refresh_data()
    animate()
    win.bind('<Escape>', lambda e: close())
    # WM_DELETE_WINDOW = the X button. Hide instead of destroy (see close()).
    win.protocol("WM_DELETE_WINDOW", close)
    # NB: mainloop is started by main() on the root, not here. _build is
    # purely setup; the actual event loop runs once for the whole process.


def _on_show_status(icon, item):
    """Default tray action (left-click) -- enqueue a 'show' command.

    Called from pystray's daemon thread. We MUST NOT touch Tk widgets
    from this thread (see the architecture comment at the top of the
    'Menu actions' section). The main thread polls _command_queue every
    100ms via root.after(...) and handles the actual deiconify.
    """
    _command_queue.put('show')


def _on_open_log(icon, item):
    """Open ingest_log.jsonl in the default app (usually Notepad on Win)."""
    log_path = get_data_root() / "ingest_log.jsonl"
    if log_path.exists():
        os.startfile(str(log_path))  # noqa: SIM115 (Windows-only)
    else:
        icon.notify(f"Log not found: {log_path}", title="Open Log Failed")


def _on_open_watcher_log(icon, item):
    """Open the most recent _ingest_*.log (watcher stdout)."""
    data_dir = get_data_root()
    candidates = sorted(
        data_dir.glob("_ingest_*.log"),
        key=lambda p: p.stat().st_mtime,
        reverse=True,
    )
    if candidates:
        os.startfile(str(candidates[0]))
    else:
        icon.notify("No watcher log files found.", title="Open Log Failed")


_force_refresh = threading.Event()


def _on_refresh_now(icon, item):
    """Trigger an immediate poll cycle (vs waiting for next 30s tick)."""
    _force_refresh.set()


def _on_reset_milestones(icon, item):
    """Clear which milestones have already fired. Useful after a manual run
    or when you want to re-test the toast notifications."""
    reset_milestone_state()
    icon.notify("Milestone history cleared — next thresholds will fire fresh.",
                title="Milestones reset")


def _on_quit(icon, item):
    """Enqueue 'quit'; main thread will call icon.stop() + root.quit()."""
    _command_queue.put('quit')


# ---- Main loop ----

def _update_loop(icon: "pystray.Icon"):
    """Background thread: poll status periodically, animate icon continuously.

    Two cadences in one loop:
      - Status poll every POLL_INTERVAL_SEC (~30s): re-reads ingest_log.jsonl,
        recomputes progress fraction
      - Heartbeat tick every HEARTBEAT_INTERVAL_SEC (~1s): advances frame
        index and redraws icon (heartbeat phase changes)

    The icon redraws each tick with the latest (state, frame_index, progress)
    so the outer progress arc reflects the most recent symbols_done/target
    ratio. Arc grows monotonically over the course of a run."""
    current_state = "unknown"
    current_progress = 0.0
    current_alert = False
    frame_index = 0
    last_poll = 0.0
    prev_scr = None        # the screener collector at the last poll (its toasts are edge-triggered)
    prev_calc = None       # the option calculator lane at the last poll (same)
    prev_cmh = None        # the interpolated history lane at the last poll (same)

    while True:
        try:
            now = time.monotonic()
            # Periodic status refresh (less frequent than animation)
            if now - last_poll >= POLL_INTERVAL_SEC or _force_refresh.is_set():
                status = get_ingest_status()
                new_state = status.get("state", "unknown")
                # Deep-check result — surfaced on the tray per the tray-sync rule.
                # A red alert ring + tooltip line whenever the latest integrity
                # audit found issues (corruption / schema / Tier-2 flagged).
                try:
                    dc = get_deepcheck_status()
                except Exception:
                    dc = {"status": "unknown", "summary": "deep-check read error", "ts": None}
                current_alert = (dc.get("status") == "issues")
                dc_ts = f" {dc['ts']}" if dc.get("ts") else ""
                dc_str = f"deepcheck: {dc.get('status', '?').upper()} ({dc.get('summary', '')}){dc_ts}"
                try:
                    ct = get_completed_through()
                    through_str = f"through {ct['date']}" if ct.get("date") else "through -"
                except Exception:
                    through_str = "through -"
                try:
                    gw = get_gateway_status()
                    gw_str = "GW LIVE" if gw.get("up") else "GW down"
                except Exception:
                    gw_str = "GW ?"
                try:
                    opt_str = get_options_collector_status().get("tip") or "Opt ?"
                except Exception:
                    opt_str = "Opt ?"
                try:
                    scr = get_screener_collector_status()
                    scr_str = scr.get("tip") or "Scr ?"
                    # A toast on going into error / no heartbeat, and once when the first
                    # market pass finishes. The red alert ring stays the deep check's.
                    try:
                        toast = screener_toast(prev_scr, scr)
                        if toast:
                            icon.notify(_clamp_title(toast, 255), title="Options screener")
                    except Exception:
                        pass   # a toast must never stop the tray
                    prev_scr = scr
                except Exception:
                    scr_str = "Scr ?"
                try:
                    ocalc = get_option_calc_status()
                    calc_str = ocalc.get("tip") or "Calc ?"
                    # A toast on going into error / no heartbeat (edge-triggered).
                    try:
                        toast = option_calc_toast(prev_calc, ocalc)
                        if toast:
                            icon.notify(_clamp_title(toast, 255), title="Option calculator")
                    except Exception:
                        pass   # a toast must never stop the tray
                    prev_calc = ocalc
                except Exception:
                    calc_str = "Calc ?"
                try:
                    cmh = get_cm_history_status()
                    cmh_str = cmh.get("tip") or "CM ?"
                    # A toast on going into error / no heartbeat (edge-triggered).
                    try:
                        toast = cm_history_toast(prev_cmh, cmh)
                        if toast:
                            icon.notify(_clamp_title(toast, 255), title="Interpolated history")
                    except Exception:
                        pass   # a toast must never stop the tray
                    prev_cmh = cmh
                except Exception:
                    cmh_str = "CM ?"
                try:
                    macro_str = get_macro_series_status().get("tip") or "Macro ?"
                except Exception:
                    macro_str = "Macro ?"
                try:
                    disc_str = get_discussions_status().get("tip") or "Disc ?"
                except Exception:
                    disc_str = "Disc ?"
                try:
                    cal_str = get_cal_alerts_status().get("tip") or "Cal ?"
                except Exception:
                    cal_str = "Cal ?"
                # Windows tray tooltips cap at 128 chars; put the critical
                # signals (state, deep-check, gateway, options collector,
                # options screener, option calculator, through) FIRST so they
                # survive, and let the verbose status tooltip trail + be trimmed.
                icon.title = _clamp_title(
                    f"Ingest: {new_state} | {dc_str} | {gw_str} | {opt_str} | {scr_str} | {calc_str} | {cmh_str} | {macro_str} | {disc_str} | {cal_str} | {through_str} — {status['tooltip']}"
                )
                if new_state != current_state:
                    current_state = new_state
                    frame_index = 0   # reset animation phase on state change
                # Progress fraction drives the outer arc
                prog = status.get("progress")
                if prog:
                    current_progress = prog.get("progress_fraction", 0.0)
                # Fire milestone toast(s) if we just crossed a threshold
                if prog and prog.get("symbols_done", 0) > 0:
                    try:
                        _check_and_fire_milestones(icon, prog)
                    except Exception:
                        pass  # never let milestone errors kill the tray
                last_poll = now
                _force_refresh.clear()

            # Render current icon — incorporates state color, heartbeat phase,
            # AND progress arc in one composed image
            icon.icon = _icon_for(current_state, frame_index, current_progress,
                                  alert=current_alert)
            frame_index += 1

            # Static states sleep longer (no heartbeat to animate) — only
            # re-tick when the next status poll is due. Running state ticks
            # at the heartbeat cadence so the pulse stays visible.
            if current_state == "running":
                time.sleep(HEARTBEAT_INTERVAL_SEC)
            else:
                _force_refresh.wait(timeout=POLL_INTERVAL_SEC)
        except Exception as exc:
            icon.title = _clamp_title(f"Ingest tray error: {exc}")
            time.sleep(POLL_INTERVAL_SEC)


def _clamp_title(s: str, limit: int = 128) -> str:
    """Clamp a tray tooltip to Windows' limit. pystray's ``icon.title`` maps to
    NOTIFYICONDATA.szTip, capped at 128 chars — assigning a longer string raises
    'string too long (N, maximum length 128)' and breaks the tooltip. Truncate
    with an ellipsis so a verbose ingest/deep-check status degrades gracefully
    instead of erroring."""
    s = str(s)
    return s if len(s) <= limit else s[: limit - 1] + "…"


def main() -> int:
    # ---- Tk root on the actual main thread ----
    # tkinter REQUIRES its operations to happen on the interpreter's main
    # thread (this is exactly the constraint that broke the previous
    # subprocess-based attempt). The root is created here, the progress
    # window is built on it, then it's withdrawn (hidden) until the user
    # clicks Show Status.
    try:
        import tkinter as tk
    except ImportError:
        sys.stderr.write("[tray_status] tkinter not available; cannot show progress window.\n")
        return 1

    root = tk.Tk()
    root.withdraw()   # start hidden — Show Status click will deiconify
    try:
        _build_progress_window(root)
    except Exception as exc:
        import traceback
        sys.stderr.write(
            f"[tray_status] _build_progress_window failed: "
            f"{type(exc).__name__}: {exc}\n"
        )
        traceback.print_exc(file=sys.stderr)
        sys.stderr.flush()
        return 1

    # ---- pystray on a daemon thread ----
    menu = pystray.Menu(
        pystray.MenuItem("Show Status", _on_show_status, default=True),
        pystray.MenuItem("Refresh Now", _on_refresh_now),
        pystray.MenuItem("Reset Milestones", _on_reset_milestones),
        pystray.Menu.SEPARATOR,
        pystray.MenuItem("Open Log File", _on_open_log),
        pystray.MenuItem("Open Watcher Log", _on_open_watcher_log),
        pystray.Menu.SEPARATOR,
        pystray.MenuItem("Quit", _on_quit),
    )

    icon = pystray.Icon(
        "ingest_status",
        _icon_for("unknown", 0, 0.0),
        title="Ingest status (loading...)",
        menu=menu,
    )

    # Icon + update loop both go on daemon threads so they don't block the
    # Tk mainloop on the main thread.
    threading.Thread(target=icon.run, daemon=True).start()
    threading.Thread(target=_update_loop, args=(icon,), daemon=True).start()

    # ---- Cross-thread command poll ----
    # pystray callbacks (Show Status / Quit) put strings here; the Tk-side
    # poller reads + acts. 100ms latency between click and window-show is
    # imperceptible.
    def process_commands():
        try:
            while True:
                cmd = _command_queue.get_nowait()
                if cmd == 'show':
                    try:
                        root.deiconify()
                        root.lift()
                        # Windows anti-focus-stealing: re-assert topmost
                        # briefly so the window actually pops to front,
                        # then leave it set (the window's permanent
                        # behaviour is topmost anyway).
                        root.attributes('-topmost', True)
                        root.focus_force()
                    except Exception as exc:
                        sys.stderr.write(
                            f"[tray_status] deiconify failed: {type(exc).__name__}: {exc}\n"
                        )
                elif cmd == 'quit':
                    try:
                        icon.stop()
                    except Exception:
                        pass
                    root.quit()
                    return   # stop polling — mainloop is about to exit
        except queue.Empty:
            pass
        root.after(100, process_commands)

    root.after(100, process_commands)

    # ---- Run Tk mainloop on the main thread (blocks until root.quit()) ----
    try:
        root.mainloop()
    except KeyboardInterrupt:
        pass
    finally:
        try:
            icon.stop()
        except Exception:
            pass
    return 0


if __name__ == "__main__":
    sys.exit(main())
