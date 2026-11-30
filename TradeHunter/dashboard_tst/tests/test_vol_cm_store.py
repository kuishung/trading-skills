"""v4.281 - the STORED interpolated history (``app/services/vol_cm_store.py``): one day file read for
every ticker, every cell of the Interpolated grid kept per ticker as Parquet, a stored row = the live
series row, the own-history ranks for the tiles, and what is left to compute. The user: "it take long
time to load the history". Uses the surface tests' DB / Parquet fixtures. No network."""
from __future__ import annotations

import datetime as _dt

import pytest

from app import models
from app.services import opt_history, vol_cm_series, vol_cm_store
from tests.test_vol_surface import ON, SPOT, hist, sdb  # noqa: F401 - the DB / Parquet fixtures

DAYS = ["2026-10-05", "2026-10-06", ON.isoformat()]


def test_the_grid_the_store_keeps():
    assert vol_cm_store.HORIZONS == (30, 60, 90, 180, 270, 365, 456, 547, 638, 730)
    assert vol_cm_store.LEVELS[0] == 0.80 and vol_cm_store.LEVELS[-1] == 1.20 and len(vol_cm_store.LEVELS) == 11
    assert vol_cm_store.SIDES == ("otm", "call", "put", "mid")
    assert vol_cm_store.is_cell(90, 0.95, "otm") and vol_cm_store.is_cell("90", "0.95", None)
    assert not vol_cm_store.is_cell(45, 0.95, "otm") and not vol_cm_store.is_cell(90, 0.93, "otm")
    assert not vol_cm_store.is_cell(90, 0.95, "sideways")


def test_compute_day_reads_the_day_file_once_for_every_ticker(sdb, hist):  # noqa: F811
    out = vol_cm_store.compute_day(sdb, ON, ["AAPL", "SPX", "ZZZZ"], root=hist)
    assert set(out) == {"AAPL", "SPX", "ZZZZ"}
    rows = out["AAPL"]
    assert len(rows) == len(vol_cm_store.HORIZONS) * len(vol_cm_store.LEVELS) * len(vol_cm_store.SIDES)
    r = next(x for x in rows if x["h"] == 60 and abs(x["m"] - 1.0) < 1e-9 and x["side"] == "otm")
    # the fixture prices every contract at 30 % vol and lists 44- and 72-day expiries: the ATM 60-day cell is 30
    assert r["iv"] == pytest.approx(30.0, abs=0.2) and r["spot"] == SPOT and r["K"] == round(SPOT, 2) and r["on"] == ON.isoformat()
    assert r["lo"] and r["hi"] and r["w"] is not None and r["price"] and r["n"] > 0
    # a horizon the listed expiries do not bracket has no value, with the reason (nothing is extrapolated)
    for hz in (30, 90, 730):
        far = next(x for x in rows if x["h"] == hz and abs(x["m"] - 1.0) < 1e-9 and x["side"] == "otm")
        assert far["iv"] is None and "nothing is extrapolated" in far["why"], hz
    # an index has no option root; an unknown ticker has no close: both get rows that say so (the day counts as done)
    assert all(x["iv"] is None and x["why"] == "no option root (an index)" for x in out["SPX"])
    assert all(x["iv"] is None and x["why"] == "no stock close on file" for x in out["ZZZZ"])


def test_a_stored_row_is_the_live_series_row(sdb, hist):  # noqa: F811
    """The store calls vol_cm_point.point on the day's whole grid; the live series (day_point) narrows the
    contracts first - the same answer, by the series' own promise."""
    out = vol_cm_store.compute_day(sdb, ON, ["AAPL"], root=hist)
    arrays = vol_cm_series._root_rows("AAPL", DAYS, vol_cm_series.READ_CAP, hist)  # noqa: SLF001
    b, e = arrays["slices"][vol_cm_store.dnum(ON.isoformat())]
    rows_day = {kk: arrays[kk][b:e] for kk in ("expiry", "strike", "call", "close")}
    for h, m, side in ((60, 1.0, "otm"), (60, 0.95, "call"), (60, 1.05, "put"), (60, 1.0, "mid"), (30, 1.0, "otm")):
        live = vol_cm_series.day_point(ON, SPOT, rows_day, h, m=m, side=side)
        stored = next(x for x in out["AAPL"] if x["h"] == h and abs(x["m"] - m) < 1e-9 and x["side"] == side)
        assert (stored["iv"] is None) == (live["iv"] is None), (h, m, side, stored["why"], live["why"])
        if live["iv"] is not None:
            assert stored["iv"] == pytest.approx(live["iv"], abs=1e-6)
            assert stored["lo"]["date"] == live["lo"]["date"] and stored["w"] == pytest.approx(live["w"])


def test_write_read_coverage_and_pending(sdb, hist, tmp_path):  # noqa: F811
    root = hist
    assert vol_cm_store.stored_symbols(root) == [] and vol_cm_store.coverage("AAPL", root)["days"] == 0
    assert vol_cm_store.read("AAPL", h=60, m=1.0, root=root) is None                 # no file yet
    # everything is pending, newest day first
    pend = vol_cm_store.pending(sdb, ["AAPL", "aapl", ""], root=root)
    assert [d for d, _ in pend] == list(reversed(DAYS)) and all(s == ["AAPL"] for _, s in pend)
    # two days written, the third still pending
    for d in DAYS[:2]:
        out = vol_cm_store.compute_day(sdb, d, ["AAPL"], root=root)
        w = vol_cm_store.write("AAPL", out["AAPL"], root=root)
        assert w["path"].endswith("AAPL.parquet") and vol_cm_store.path_of("AAPL", root) == vol_cm_store.store_root(root) / "AAPL.parquet"
    assert vol_cm_store.stored_symbols(root) == ["AAPL"]
    assert vol_cm_store.coverage("AAPL", root) == {"days": 2, "first": DAYS[0], "last": DAYS[1], "rows": 2 * 440}
    assert vol_cm_store.pending(sdb, ["AAPL"], root=root) == [(DAYS[2], ["AAPL"])]
    # a day written again REPLACES its rows (no duplicates)
    out = vol_cm_store.compute_day(sdb, DAYS[1], ["AAPL"], root=root)
    vol_cm_store.write("AAPL", out["AAPL"], root=root)
    assert vol_cm_store.coverage("AAPL", root)["rows"] == 2 * 440
    # the cell read, newest first, in the series row's shape
    rows = vol_cm_store.read("AAPL", h=60, m=1.0, side="otm", root=root)
    assert [r["on"] for r in rows] == [DAYS[1], DAYS[0]]
    assert rows[0]["iv"] == pytest.approx(30.0, abs=0.2) and rows[0]["lo"]["date"] == "2026-11-20" and rows[0]["k_lo"]["strike"] == 95.0   # spot 99 that day: legs 95 and 100
    assert set(rows[0]) >= {"on", "spot", "K", "iv", "lo", "hi", "w", "k_lo", "k_hi", "wk", "price", "n", "why", "exact"}
    assert vol_cm_store.read("AAPL", h=60, m=1.0, side="otm", start=DAYS[0], root=root) == rows[:1]
    assert vol_cm_store.read("AAPL", h=60, m=1.0, side="otm", end=DAYS[0], root=root) == rows[1:]
    assert vol_cm_store.read("AAPL", h=45, m=1.0, root=root) == []                 # not a stored cell
    # thinning: a row older than KEEP_DAYS before the newest goes
    old = [dict(r, on="2020-01-02") for r in out["AAPL"][:3]]
    vol_cm_store.write("AAPL", old, root=root)
    assert vol_cm_store.days_stored("AAPL", root) == DAYS[:2]
    assert vol_cm_store.remove("AAPL", root) and not vol_cm_store.remove("AAPL", root)
    assert vol_cm_store.stored_symbols(root) == []


def test_ranks_place_each_cell_in_its_own_window(sdb, hist, monkeypatch):  # noqa: F811
    monkeypatch.setattr(vol_cm_store.vol_history, "MIN_HISTORY", 2)
    for d in DAYS:
        vol_cm_store.write("AAPL", vol_cm_store.compute_day(sdb, d, ["AAPL"], root=hist)["AAPL"], root=hist)
    assert vol_cm_store.ranks("AAPL", day="2026-10-01", window_days=365, root=hist) is None     # not a stored day
    assert vol_cm_store.ranks("NVDA", day=ON, window_days=365, root=hist) is None              # no file
    rk = vol_cm_store.ranks("AAPL", day=ON, window_days=365, side="otm", root=hist)
    assert rk["day"] == ON.isoformat() and rk["window_days"] == 365 and rk["first"] == DAYS[0] and rk["last"] == DAYS[2]
    cell = rk["cells"][(60, 1.0)]
    assert cell["n"] == 3 and cell["lo"] <= cell["iv"] <= cell["hi"] and 0.0 <= cell["pct"] <= 1.0
    assert cell["rank"] is None or 0.0 <= cell["rank"] <= 1.0
    assert (730, 1.0) not in rk["cells"] and (30, 1.0) not in rk["cells"]                     # never had a value
    # a one-day window has too few sessions for any cell
    assert vol_cm_store.ranks("AAPL", day=ON, window_days=1, root=hist)["cells"] == {}


def test_the_universe_is_the_baskets_and_the_watchlists(db):
    u = models.User(email="m@local.test", display_name="M", role=models.ROLE_MEMBER, status=models.APPROVED)
    db.add(u)
    db.commit()
    db.add_all([models.OptionBasket(user_id=u.id, owner_key="u%d" % u.id, symbol="nvda", added_on="2026-11-01", active=True),
                models.OptionBasket(user_id=None, owner_key="system", symbol="AAPL", added_on="2026-11-01", active=True),
                models.OptionBasket(user_id=u.id, owner_key="u%d" % u.id, symbol="OFF", added_on="2026-11-01", active=False),
                models.UserWatchlist(user_id=u.id, symbol="brk-b")])
    db.commit()
    assert vol_cm_store.universe(db) == ["AAPL", "BRK-B", "NVDA"]


def test_a_missing_day_file_gives_no_rows(sdb, tmp_path):  # noqa: F811
    (tmp_path / "pq").mkdir()
    out = vol_cm_store.compute_day(sdb, ON, ["AAPL"], root=tmp_path / "pq")
    assert all(r["iv"] is None and r["why"] == "no trade" for r in out["AAPL"])
    assert vol_cm_store.pending(sdb, ["AAPL"], root=tmp_path / "pq") == []


def test_a_recent_day_stored_with_no_value_is_computed_again(sdb, hist):  # noqa: F811
    """The close is filed by the stock lane in the evening: a day computed before that has no value anywhere and
    stays pending while it is one of the newest RETRY_RECENT sessions; an older empty day is taken as empty."""
    out = vol_cm_store.compute_day(sdb, ON, ["AAPL"], root=hist)
    empty = [dict(r, iv=None, why="no stock close on file") for r in out["AAPL"]]
    vol_cm_store.write("AAPL", empty, root=hist)                                   # the newest day, empty
    vol_cm_store.write("AAPL", [dict(r, on=DAYS[0]) for r in empty], root=hist)   # the oldest of the 3, empty too
    assert vol_cm_store.day_flags("AAPL", hist) == {ON.isoformat(): False, DAYS[0]: False}
    pend = dict(vol_cm_store.pending(sdb, ["AAPL"], root=hist))
    assert ON.isoformat() in pend and DAYS[1] in pend and DAYS[0] in pend          # all 3 are among the newest 3
    old_days = [vol_cm_store.compute_day(sdb, d, ["AAPL"], root=hist)["AAPL"] for d in DAYS]
    for rows in old_days:
        vol_cm_store.write("AAPL", rows, root=hist)
    assert vol_cm_store.pending(sdb, ["AAPL"], root=hist) == []
    # an empty day older than the newest RETRY_RECENT sessions is left alone
    vol_cm_store.write("AAPL", [dict(r, on="2026-09-01", iv=None) for r in empty], root=hist)
    assert vol_cm_store.pending(sdb, ["AAPL"], root=hist) == []


def test_the_spot_falls_back_to_the_closing_snapshot(sdb, hist, monkeypatch):  # noqa: F811
    from app.services import opt_snapshot

    class T:
        num_rows = 1

        def __getitem__(self, k):
            class C:
                def to_pylist(self):
                    return [None, 101.5]
            return C()

    monkeypatch.setattr(vol_surface_mod := vol_cm_store.vol_surface, "raw_closes", lambda sdb, s, days: {})
    monkeypatch.setattr(opt_snapshot, "chain", lambda symbol, day, root=None, columns=None: T())
    out = vol_cm_store.compute_day(sdb, ON, ["AAPL"], root=hist)
    assert out["AAPL"][0]["spot"] == 101.5 and vol_surface_mod is vol_cm_store.vol_surface
    monkeypatch.setattr(opt_snapshot, "chain", lambda symbol, day, root=None, columns=None: None)
    out = vol_cm_store.compute_day(sdb, ON, ["AAPL"], root=hist)
    assert all(r["why"] == "no stock close on file" for r in out["AAPL"])


def test_ranks_take_the_surfaces_own_figures(sdb, hist, monkeypatch):  # noqa: F811
    """The latest pass is not stored until its day file arrives: the route hands the grid's figures to rank."""
    monkeypatch.setattr(vol_cm_store.vol_history, "MIN_HISTORY", 2)
    for d in DAYS[:2]:
        vol_cm_store.write("AAPL", vol_cm_store.compute_day(sdb, d, ["AAPL"], root=hist)["AAPL"], root=hist)
    # the day itself is not stored: without figures there is nothing to rank ...
    assert vol_cm_store.ranks("AAPL", day=ON, window_days=365, root=hist) is None
    # ... with the surface's figures, each is placed in the cell's stored range (clamped, as the listed tab)
    rk = vol_cm_store.ranks("AAPL", day=ON, window_days=365, root=hist, values={(60, 1.0): 60.0, (60, 0.95): 0.0, (30, 1.0): 20.0})
    c = rk["cells"][(60, 1.0)]
    assert c["n"] == 2 and c["rank"] in (1.0, None) and c["pct"] == 1.0 and c["iv"] == 60.0
    assert rk["cells"][(60, 0.95)]["pct"] == 0.0 and (30, 1.0) not in rk["cells"]      # 30d never had a value
    assert (60, 1.05) not in rk["cells"]                                                # no figure given for it


def test_the_series_reads_the_store_first(sdb, hist, monkeypatch):  # noqa: F811
    """vol_cm_series.series: a stored cell is a file read (src store); a cell the store lacks is rebuilt live."""
    vol_cm_series.clear_cache()
    live = vol_cm_series.series(sdb, "AAPL", 60, m=1.0, side="otm", window_days=365, root=hist)
    assert live["src"] == "live" and live["days"] == 3 and live["stats"]["n"] == 3
    for d in DAYS:
        vol_cm_store.write("AAPL", vol_cm_store.compute_day(sdb, d, ["AAPL"], root=hist)["AAPL"], root=hist)
    vol_cm_series.clear_cache()

    def no_scan(*a, **k):
        raise AssertionError("the day files must not be scanned for a stored cell")

    monkeypatch.setattr(vol_cm_series, "_root_rows", no_scan)
    st = vol_cm_series.series(sdb, "AAPL", 60, m=1.0, side="otm", window_days=365, root=hist)
    assert st["src"] == "store" and st["days"] == 3 and [r["on"] for r in st["rows"]] == list(reversed(DAYS))
    assert st["stats"]["n"] == 3 and st["stats"]["lo"] == live["stats"]["lo"] and st["stats"]["hi"] == live["stats"]["hi"]
    assert st["rows"][0]["iv"] == pytest.approx(live["rows"][0]["iv"], abs=1e-6)
    assert st["series"] == live["series"] and st["window"] == live["window"]
    # a past-day request reads up to that day only
    vol_cm_series.clear_cache()
    past = vol_cm_series.series(sdb, "AAPL", 60, m=1.0, side="otm", window_days=365, root=hist, end=DAYS[1])
    assert past["src"] == "store" and [r["on"] for r in past["rows"]] == [DAYS[1], DAYS[0]]
    # a level the store does not keep is rebuilt live (the scan)
    monkeypatch.undo()
    vol_cm_series.clear_cache()
    assert vol_cm_series.series(sdb, "AAPL", 60, m=0.93, side="otm", window_days=365, root=hist)["src"] == "live"
    vol_cm_series.clear_cache()
