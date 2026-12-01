"""Per-user chart drawings — the shapes a member draws on a price chart.

The drawing overlay in ``_price_chart.html`` used to persist to browser
localStorage, which meant the shapes were stranded on whichever PC drew them.
These two endpoints move them to the DB so they travel with the account.

  GET  /drawings/{symbol}?tf=  -> {"shapes": [...]}
  PUT  /drawings/{symbol}?tf=  -> replace this symbol's shapes, returns the stored list
  GET  /drawings/{symbol}/others?tf= -> other members' shapes on this key, read-only (v4.295)
  GET/PUT /drawings/trade-prefs -> this member's entry offset, account value, risk %

All are session-authenticated (``require_user``) and every WRITE is scoped by
``user_id`` — one member can never modify another's drawings. Reads of others'
drawings (v4.295, CHART_DRAWINGS_DESIGN.md §2.3) are explicit, by the ``/others``
route, and carry the owner's name.

v4.295: the key is the symbol for daily bars (every existing drawing is found) and
``SYM@TF`` for an intraday chart (``tf`` = 5min / 3min / 1min); the new shape
types ray / xline / vline / fib / text and an optional style ``{c, w, s}`` on any
shape (CHART_DRAWINGS_DESIGN.md §2.2).

The PUT body is REVALIDATED here rather than trusted: the client is the only
writer today, but a JSON column will happily swallow anything, and a malformed
or oversized blob would come back to break the chart for that user on every
page load. ``_clean_shapes`` keeps only well-formed shapes and caps the count.
"""
from __future__ import annotations

import re

from fastapi import APIRouter, Body, Depends, HTTPException, Query, status
from sqlalchemy.orm import Session

from ..db import get_db
from ..models import ChartDrawing, User, _utcnow
from ..security import require_user
from ..services import trade_prefs as tp

router = APIRouter(prefix="/drawings", tags=["drawings"])

SHAPE_TYPES = ("hline", "tline", "rect", "trade",
               "ray", "xline", "vline", "fib", "text")      # v4.295: the TradingView set
TWO_POINT = ("tline", "rect", "ray", "xline", "fib")
MAX_SHAPES = 200          # a chart past this is noise, not analysis
MAX_SYMBOL_LEN = 20
MAX_TEXT_LEN = 200
_COLOUR = re.compile(r"^#[0-9a-fA-F]{6}$")
_TF = re.compile(r"^[a-z0-9]{1,8}$")
STYLES = ("solid", "dash")


def _num(v) -> float | None:
    """Accept only real, finite numbers (JSON gives us bool-as-int otherwise)."""
    if isinstance(v, bool) or not isinstance(v, (int, float)):
        return None
    f = float(v)
    if f != f or f in (float("inf"), float("-inf")):   # NaN / +-inf
        return None
    return f


def _clean_point(pt) -> dict | None:
    """A date-anchored point: {t: 'YYYY-MM-DD', o: <bar offset>, p: <price>}."""
    if not isinstance(pt, dict):
        return None
    t = pt.get("t")
    if not isinstance(t, str) or not (8 <= len(t) <= 32):
        return None
    o, p = _num(pt.get("o", 0)), _num(pt.get("p"))
    if p is None:
        return None
    return {"t": t, "o": o if o is not None else 0.0, "p": p}


def _clean_style(s: dict) -> dict:
    """v4.295: the optional style of any shape - colour ``c`` (#rrggbb), width ``w`` (1-4), line style ``s``
    (solid | dash). Anything else is dropped; a missing key means the layer's default."""
    out: dict = {}
    c = s.get("c")
    if isinstance(c, str) and _COLOUR.match(c):
        out["c"] = c.lower()
    w = _num(s.get("w"))
    if w is not None and 1 <= w <= 4:
        out["w"] = w
    if s.get("s") in STYLES:
        out["s"] = s["s"]
    return out


def _clean_shapes(raw) -> list[dict]:
    """Drop anything malformed; keep at most MAX_SHAPES. Never raises."""
    if not isinstance(raw, list):
        return []
    out: list[dict] = []
    for s in raw[:MAX_SHAPES]:
        if not isinstance(s, dict) or s.get("type") not in SHAPE_TYPES:
            continue
        style = _clean_style(s)
        if s["type"] == "hline":
            p = _num(s.get("p"))
            if p is not None:
                out.append({"type": "hline", "p": p, **style})
            continue
        a, b = _clean_point(s.get("a")), _clean_point(s.get("b"))
        if s["type"] == "vline":                      # v4.295: one point, the bar matters, the price is kept
            if a:
                out.append({"type": "vline", "a": a, **style})
            continue
        if s["type"] == "text":                       # v4.295: a note at a point
            txt = s.get("text")
            if a and isinstance(txt, str) and txt.strip():
                out.append({"type": "text", "a": a, "text": txt.strip()[:MAX_TEXT_LEN], **style})
            continue
        if s["type"] == "trade":
            # a = entry anchor (a.p IS the entry price), b = the box's right edge;
            # sl / pt are plain prices. All four must be present to be usable.
            sl, pt = _num(s.get("sl")), _num(s.get("pt"))
            if a and b and sl is not None and pt is not None:
                keep = {"type": "trade", "a": a, "b": b, "sl": sl, "pt": pt}
                # A setup is now DERIVED from a support/resistance level: lvl is the
                # level itself, off the percentage the entry sits away from it, kind
                # which side of price it is. Optional so setups saved before this
                # existed still load — the editor re-derives lvl from the entry when
                # it is missing. This whitelist DROPS unknown keys, so anything the
                # chart wants to persist has to be named here.
                lvl, off = _num(s.get("lvl")), _num(s.get("off"))
                if lvl is not None:
                    keep["lvl"] = lvl
                if off is not None and 0 <= off <= 20:
                    keep["off"] = off
                if s.get("kind") in ("support", "resistance"):
                    keep["kind"] = s["kind"]
                # The target is an R-MULTIPLE of the stop distance, not a loose
                # price — that is what keeps a 1:2 setup at 1:2 when the stop is
                # retuned. ``pt`` above is the resulting price, kept so a reader
                # that doesn't re-derive still sees the plan.
                rr = _num(s.get("rr"))
                if rr is not None and 0 < rr <= 100:
                    keep["rr"] = rr
                out.append(keep)
            continue
        if a and b and s["type"] in TWO_POINT:
            out.append({"type": s["type"], "a": a, "b": b, **style})
    return out


def _norm_symbol(symbol: str) -> str:
    sym = (symbol or "").strip().upper()
    if not sym or len(sym) > MAX_SYMBOL_LEN or "@" in sym:
        raise HTTPException(status.HTTP_400_BAD_REQUEST, "Bad symbol")
    return sym


def store_key(symbol: str, tf: str | None) -> str:
    """v4.295: the row's key - the symbol alone for daily bars (so every drawing made before the intraday charts
    is found), ``SYM@TF`` for an intraday timeframe (its shapes are anchored to those bars and belong nowhere
    else). The key must still fit the symbol column (20)."""
    sym = _norm_symbol(symbol)
    tf = (tf or "").strip().lower()
    if tf in ("", "daily", "d", "1d"):
        return sym
    if not _TF.match(tf):
        raise HTTPException(status.HTTP_400_BAD_REQUEST, "Bad timeframe")
    key = sym + "@" + tf.upper()
    if len(key) > MAX_SYMBOL_LEN:
        raise HTTPException(status.HTTP_400_BAD_REQUEST, "Bad symbol")
    return key


def _member_name(u: User | None) -> str:
    if u is None:
        return "a member"
    return (u.display_name or "").strip() or (u.email or "").split("@")[0] or "a member"


# Declared BEFORE /{symbol}: otherwise "trade-prefs" is captured as a ticker and
# this route is unreachable. (Same ordering trap as matp's /my routes.)


@router.get("/trade-prefs")
def get_trade_prefs(user: User = Depends(require_user)):
    """This member's trade-sizing preferences — entry offset, account value, risk %.

    Per-user because they are a style and an account fact, not market data: one
    trader wants to be filled 0.1% off the level and risk 0.5%, another gives half
    a percent of room and risks 2%. See services/trade_prefs.py for why they live
    in User.prefs and why position size is derived from them rather than stored.

    The Curated page reads the same three through the same service, so a quantity
    shown on a drawing and the quantity shown against the call it became agree by
    construction.
    """
    return {"ok": True, **tp.read(user),
            "defaults": {"offset_pct": tp.DEFAULT_ENTRY_OFFSET_PCT,
                         "nlv": tp.DEFAULT_NLV,
                         "risk_pct": tp.DEFAULT_RISK_PCT}}


@router.put("/trade-prefs")
def put_trade_prefs(payload: dict = Body(...),
                    user: User = Depends(require_user),
                    db: Session = Depends(get_db)):
    """Remember whichever of the three were sent. Omitted keys are left alone, so
    the chart editor can save an offset without having to echo back an account
    value it never showed."""
    prefs, err = tp.write(db, user,
                          offset_pct=payload.get("offset_pct"),
                          nlv=payload.get("nlv"),
                          risk_pct=payload.get("risk_pct"))
    return {"ok": not err, "error": err, **prefs}


@router.get("/{symbol}/others")
def get_others_drawings(symbol: str,
                        tf: str | None = Query(None),
                        user: User = Depends(require_user),
                        db: Session = Depends(get_db)) -> dict:
    """v4.295: every OTHER member's shapes on this key, read-only, with the owner's name - for the toolbar's
    "others" toggle (CHART_DRAWINGS_DESIGN.md §2.3). The member's own list is never in here; nothing in this
    route writes."""
    key = store_key(symbol, tf)
    rows = (db.query(ChartDrawing)
              .filter(ChartDrawing.symbol == key, ChartDrawing.user_id != user.id)
              .all())
    members = []
    for r in rows:
        shapes = [s for s in (r.shapes or []) if isinstance(s, dict) and s.get("type") != "trade"]
        if shapes:
            members.append({"id": r.user_id, "name": _member_name(r.user), "shapes": shapes})
    members.sort(key=lambda m: (m["name"].lower(), m["id"]))
    return {"symbol": key, "members": members}


@router.get("/{symbol}")
def get_drawings(symbol: str,
                 tf: str | None = Query(None),
                 user: User = Depends(require_user),
                 db: Session = Depends(get_db)) -> dict:
    key = store_key(symbol, tf)
    row = (db.query(ChartDrawing)
             .filter(ChartDrawing.user_id == user.id, ChartDrawing.symbol == key)
             .one_or_none())
    return {"symbol": key, "shapes": (row.shapes if row else []) or []}


@router.put("/{symbol}")
def put_drawings(symbol: str,
                 payload: dict = Body(...),
                 tf: str | None = Query(None),
                 user: User = Depends(require_user),
                 db: Session = Depends(get_db)) -> dict:
    """Replace this symbol's shapes for this user.

    Upsert is done query-then-update/insert in portable ORM (no SQLite-only
    INSERT OR REPLACE), per the platform's data-handling rule — the same code
    has to run unchanged against Postgres.
    """
    sym = store_key(symbol, tf)
    shapes = _clean_shapes(payload.get("shapes"))
    row = (db.query(ChartDrawing)
             .filter(ChartDrawing.user_id == user.id, ChartDrawing.symbol == sym)
             .one_or_none())
    if row is None:
        # nothing to store and nothing stored -> don't create an empty row
        if not shapes:
            return {"symbol": sym, "shapes": []}
        row = ChartDrawing(user_id=user.id, symbol=sym, shapes=shapes)
        db.add(row)
    elif shapes:
        row.shapes = shapes
        row.updated_at = _utcnow()
    else:
        db.delete(row)          # cleared the chart -> drop the row
        db.commit()
        return {"symbol": sym, "shapes": []}
    db.commit()
    return {"symbol": sym, "shapes": shapes}
