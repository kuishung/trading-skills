"""The Interpolated history lane (v4.281): ``app/services/cm_history_worker.py`` with a fake store
(pending -> compute -> write, the state file, idle / working / error / stopped, a day that cannot
be read, stop between days, the universe soft-fail) and its Hermes CLI ``deploy/cm_history_worker.py``
(``--once``, ``--symbols``, the lock, the crash state)."""
from __future__ import annotations

import datetime as _dt
import importlib.util
import json
import sys
from pathlib import Path

import pytest

from app.services import cm_history_worker as chw

DASH_ROOT = Path(__file__).resolve().parent.parent
CLI = DASH_ROOT / "deploy" / "cm_history_worker.py"
NOW = _dt.datetime(2026, 11, 30, 2, 0, tzinfo=_dt.timezone.utc)


class FakeStoreError(Exception):
    pass


class _OH:
    def __init__(self, days):
        self.days = days

    def converted_days(self, root=None):
        return list(self.days)


class FakeStore:
    """vol_cm_store's surface: the tickers' stored days in memory."""

    FORMAT = 1
    BACKFILL_DAYS = 400
    StoreError = FakeStoreError

    def __init__(self, days=("2026-11-25", "2026-11-26", "2026-11-27"), universe=("AAPL", "NVDA"),
                 have=None, bad_days=(), folder=None):
        self.opt_history = _OH(days)
        self.uni = list(universe)
        self.have = {s: set(v) for s, v in (have or {}).items()}
        self.bad_days = set(bad_days)
        self.computed, self.written = [], []
        self.folder = folder
        self.on_compute = None

    def universe(self, db):
        if db == "broken":
            raise RuntimeError("no such table: option_basket")
        return list(self.uni)

    def pending(self, sdb, symbols, *, root=None, days_back=400):
        out = []
        for d in reversed(self.opt_history.days):
            todo = [s for s in symbols if d not in self.have.get(s, set())]
            if todo:
                out.append((d, todo))
        return out

    def compute_day(self, sdb, day, symbols, *, root=None):
        if self.on_compute:
            self.on_compute(day)
        if day in self.bad_days:
            raise FakeStoreError("the day file %s.parquet cannot be read (ArrowInvalid: bad)" % day)
        self.computed.append((day, list(symbols)))
        return {s: [{"on": day, "h": 30, "m": 1.0, "side": "otm", "iv": 30.0}] for s in symbols}

    def write(self, symbol, rows, *, root=None):
        self.written.append((symbol, rows[0]["on"]))
        self.have.setdefault(symbol, set()).update(r["on"] for r in rows)
        return {"days": len(self.have[symbol]), "rows": len(rows), "path": "x"}

    def stored_symbols(self, root=None):
        return sorted(s for s, v in self.have.items() if v)

    def store_root(self, root=None):
        return self.folder

    def remove(self, symbol, root=None):
        return bool(self.have.pop(symbol, None))


def _worker(tmp_path, store, **kw):
    kw.setdefault("app_session_factory", lambda: "db")
    return chw.Worker(session_factory=lambda: None, store=store, state_path=tmp_path / "state" / "cm_history.json",
                      now=lambda: NOW, sleep=lambda s: None, beat_s=0, **kw)


def _state(tmp_path):
    return json.loads((tmp_path / "state" / "cm_history.json").read_text(encoding="utf-8"))


def test_one_look_computes_every_pending_day_newest_first(tmp_path):
    st = FakeStore(have={"AAPL": {"2026-11-25"}})
    w = _worker(tmp_path, st)
    out = w.run_once()
    assert out == {"universe": 2, "pending_days": 3, "pending_pairs": 5, "done_days": 3, "done_pairs": 5,
                   "failed_days": 0, "error": None}
    assert [d for d, _ in st.computed] == ["2026-11-27", "2026-11-26", "2026-11-25"]
    assert st.computed[-1] == ("2026-11-25", ["NVDA"])                 # one read of a day for all the tickers needing it
    assert ("AAPL", "2026-11-27") in st.written and ("NVDA", "2026-11-25") in st.written
    doc = _state(tmp_path)
    assert set(doc) == set(chw.STATE_KEYS)
    assert doc["state"] == "idle" and doc["day"] is None and doc["format"] == 1
    assert (doc["universe_n"], doc["stored_n"], doc["done_days"], doc["done_pairs"]) == (2, 2, 3, 5)
    assert (doc["pending_days"], doc["pending_pairs"]) == (0, 0)
    assert doc["last_day"] == "2026-11-27" and doc["last_done_at"] == "2026-11-30T02:00:00+00:00"
    assert doc["heartbeat"] == "2026-11-30T02:00:00+00:00" and doc["written_by"] == "cm_history_worker"
    assert doc["detail"].startswith("3 days computed (5 ticker-days) in ") and doc["detail"].endswith("- 2 tickers stored")
    assert doc["last_error"] is None and doc["state"] in chw.STATES


def test_the_state_says_working_while_a_day_is_computed(tmp_path):
    st = FakeStore()
    w = _worker(tmp_path, st)
    seen = []
    st.on_compute = lambda day: seen.append(_state(tmp_path))
    w.run_once()
    first, second = seen[0], seen[1]
    assert first["state"] == "working" and first["day"] == "2026-11-27"
    assert first["detail"] == "computing 2026-11-27 for 2 tickers (1 of 3 days)"
    assert (first["pending_days"], first["pending_pairs"], first["done_days"]) == (3, 6, 0)
    assert second["day"] == "2026-11-26" and second["done_days"] == 1 and second["done_pairs"] == 2


def test_idle_when_nothing_is_pending(tmp_path):
    days = ("2026-11-26", "2026-11-27")
    st = FakeStore(days=days, have={"AAPL": set(days), "NVDA": set(days)})
    w = _worker(tmp_path, st)
    out = w.run_once()
    assert out["pending_days"] == 0 and st.computed == []
    doc = _state(tmp_path)
    assert doc["state"] == "idle" and doc["detail"] == "up to date - 2 tickers stored, newest session 2026-11-27"
    assert (doc["universe_n"], doc["stored_n"], doc["last_day"]) == (2, 2, "2026-11-27")

    w = _worker(tmp_path, FakeStore(universe=()))
    w.run_once()
    assert _state(tmp_path)["detail"].startswith("no tickers to keep yet")


def test_a_day_that_cannot_be_read_is_skipped_and_the_rest_go_on(tmp_path):
    st = FakeStore(bad_days={"2026-11-26"})
    w = _worker(tmp_path, st)
    out = w.run_once()
    assert out["done_days"] == 2 and out["failed_days"] == 1 and out["error"] is None
    doc = _state(tmp_path)
    assert doc["state"] == "idle" and "1 day skipped" in doc["detail"]
    assert doc["last_error"].startswith("2026-11-26: the day file 2026-11-26.parquet cannot be read")
    out = w.run_once()                                   # skipped for 5 min: not tried again at once
    assert out["pending_days"] == 0 and _state(tmp_path)["last_error"]


def test_an_unexpected_error_puts_the_lane_in_error_and_it_retries_later(tmp_path):
    st = FakeStore()

    def boom(sdb, symbols, **kw):
        raise RuntimeError("database is locked")
    st.pending = boom
    w = _worker(tmp_path, st)
    out = w.run_once()
    assert out["error"] == "RuntimeError: database is locked"
    doc = _state(tmp_path)
    assert doc["state"] == "error" and doc["last_error"] == "RuntimeError: database is locked"
    assert doc["detail"] == "the look failed; again in 5 min"

    waits = []
    w = chw.Worker(session_factory=lambda: None, app_session_factory=lambda: "db", store=st,
                   state_path=tmp_path / "state" / "cm_history.json", now=lambda: NOW, beat_s=0,
                   sleep=lambda s: (waits.append(s), w.stop()))
    w.run_forever()
    assert waits == [chw.ERROR_RETRY_S]
    assert _state(tmp_path)["state"] == "stopped"


def test_stop_ends_the_look_between_days(tmp_path):
    st = FakeStore()
    w = _worker(tmp_path, st)
    st.on_compute = lambda day: w.stop() if day == "2026-11-27" else None
    out = w.run_once()
    assert out["done_days"] == 1 and [d for d, _ in st.computed] == ["2026-11-27"]
    doc = _state(tmp_path)
    assert doc["detail"].startswith("stopping - 1 day computed") and doc["pending_days"] == 2


def test_the_universe_soft_fails_to_the_last_one(tmp_path):
    st = FakeStore()
    calls = iter(["db", "broken"])
    w = _worker(tmp_path, st, app_session_factory=lambda: next(calls))
    assert w.run_once()["universe"] == 2
    assert w.run_once()["universe"] == 2                              # the app DB failed: the last list kept
    assert _state(tmp_path)["state"] == "idle"

    w = _worker(tmp_path, FakeStore(), app_session_factory=lambda: "broken")
    out = w.run_once()                                                # no list known yet: an error
    assert out["error"].startswith("RuntimeError: no such table") and _state(tmp_path)["state"] == "error"


def test_fixed_symbols_skip_the_universe(tmp_path):
    st = FakeStore()
    w = chw.Worker(session_factory=lambda: None, store=st, state_path=tmp_path / "s.json", now=lambda: NOW,
                   sleep=lambda s: None, beat_s=0, symbols=["nvda"])
    assert w.app_session_factory is None
    w.run_once()
    assert all(s == ["NVDA"] for _, s in st.computed)


def test_a_format_bump_drops_the_stored_files(tmp_path):
    folder = tmp_path / "cm"
    folder.mkdir()
    (folder / chw.FORMAT_MARK).write_text(json.dumps({"format": 0}), encoding="utf-8")
    days = ("2026-11-27",)
    st = FakeStore(days=days, have={"AAPL": set(days), "NVDA": set(days)}, folder=folder)
    w = _worker(tmp_path, st)
    out = w.run_once()
    assert out["done_pairs"] == 2                                     # both computed again
    assert json.loads((folder / chw.FORMAT_MARK).read_text(encoding="utf-8")) == {"format": 1}
    st.computed.clear()
    w.run_once()
    assert st.computed == []                                          # the mark now matches: nothing dropped


def test_read_state(tmp_path):
    assert chw.read_state(tmp_path / "none.json") is None
    p = tmp_path / "bad.json"
    p.write_text("[1]", encoding="utf-8")
    assert chw.read_state(p) is None
    assert chw.STATE_PATH.relative_to(DASH_ROOT).as_posix() == "state/cm_history.json"


# ───────────────────────────────────────── the CLI ─────────────────────────────────────────

@pytest.fixture
def cli(monkeypatch):
    spec = importlib.util.spec_from_file_location("cm_history_worker_cli", CLI)
    mod = importlib.util.module_from_spec(spec)
    sys.modules[spec.name] = mod
    spec.loader.exec_module(mod)
    monkeypatch.setattr(mod, "_sleep", lambda s: None)
    yield mod
    sys.modules.pop(spec.name, None)


def test_cli_args_and_tick(cli, monkeypatch):
    a = cli.parse_args([])
    assert not a.once and a.symbols is None and a.log_file is None
    assert cli._symbols(cli.parse_args(["--symbols", "aapl, NVDA,,aapl"])) == ["AAPL", "NVDA"]
    assert cli._tick(cli.parse_args(["--tick", "5"])) == 10.0
    monkeypatch.setenv("TST_CM_TICK_S", "120")
    assert cli._tick(cli.parse_args([])) == 120.0


def test_cli_once_with_the_fake_store(cli, monkeypatch, tmp_path):
    st = FakeStore()
    state = tmp_path / "state" / "cm_history.json"
    built = {}

    def setup(args):
        built["symbols"] = cli._symbols(args)
        return chw.Worker(session_factory=lambda: None, app_session_factory=lambda: "db", store=st, state_path=state,
                          now=lambda: NOW, sleep=lambda s: None, beat_s=0, symbols=cli._symbols(args))
    monkeypatch.setattr(cli, "_setup", setup)
    assert cli.main(["--once", "--symbols", "NVDA", "--state-file", str(state)]) == cli.EXIT_OK
    assert built["symbols"] == ["NVDA"] and [s for s, _ in st.written] == ["NVDA"] * 3
    assert json.loads(state.read_text(encoding="utf-8"))["state"] == "idle"
    assert (tmp_path / "state" / ".gitignore").exists()


def test_cli_second_instance_is_refused(cli, monkeypatch, tmp_path):
    monkeypatch.setattr(cli, "_setup", lambda args: _worker(tmp_path, FakeStore()))
    state = tmp_path / "state" / "cm_history.json"
    held = cli.InstanceLock(state.with_name(cli.LOCK_NAME))
    assert held.acquire()
    try:
        assert cli.main(["--once", "--state-file", str(state)]) == cli.EXIT_BUSY
        assert cli.main(["--forever", "--state-file", str(state)], max_lock_waits=2) == cli.EXIT_BUSY
    finally:
        held.release()
    assert cli.main(["--once", "--state-file", str(state)]) == cli.EXIT_OK


def test_cli_setup_failure_writes_the_crash_state(cli, monkeypatch, tmp_path):
    def boom(args):
        raise RuntimeError("no such table: users")
    monkeypatch.setattr(cli, "_setup", boom)
    state = tmp_path / "state" / "cm_history.json"
    assert cli.main(["--once", "--state-file", str(state)]) == cli.EXIT_SETUP
    doc = json.loads(state.read_text(encoding="utf-8"))
    assert doc["state"] == "error" and "no such table" in doc["last_error"]
    assert doc["detail"].startswith("The interpolated history lane could not start on the server: ")
    assert doc["written_by"].endswith("cm_history_worker.py") and doc["heartbeat"]


def test_cli_forever_stops_cleanly_on_ctrl_c(cli, monkeypatch, tmp_path):
    class W:
        stopped = False

        def run_forever(self):
            raise KeyboardInterrupt

        def stop(self):
            W.stopped = True
    monkeypatch.setattr(cli, "_setup", lambda args: W())
    assert cli.main(["--forever", "--state-file", str(tmp_path / "state" / "cm_history.json")]) == cli.EXIT_OK
    assert W.stopped


def test_the_task_script_registers_the_lane():
    src = (DASH_ROOT / "deploy" / "setup_cm_history_task.ps1").read_text(encoding="utf-8")
    assert '"TST-CM-History"' in src and "cm_history_worker.py" in src and "cm_history_worker.log" in src
    assert "-LogonType S4U -RunLevel Highest" in src and "[TimeSpan]::Zero" in src and '"PT1M"' in src
    assert "-Minutes 15" in src and "-MultipleInstances IgnoreNew" in src and "&&" not in src
    src.encode("ascii")                                               # PS 5.1: ASCII only
