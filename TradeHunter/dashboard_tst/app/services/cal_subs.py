"""What a member ticked on the Calendar page - v4.304 (CALENDAR_ALERTS_DESIGN.md §2.1, §6).

The user: *"the user when in the calendar page can have an access to tick which event it want it to be sent
(what subsribed)"*. One ``cal_subscriptions`` row per (member, kind, key):

  * ``econ`` - key = the release TITLE as the feed names it ("Inflation Rate YoY"): every month's print.
  * ``earn`` - key = the TICKER, upper-cased ("NVDA"): every quarter.

Portable ORM only (query-then-insert / delete, no SQLite-only upsert), per the platform's data-handling rule.
The daily digest worker (``services/cal_alerts.py``) reads ``all_earn_tickers`` for the shared Earnings topic
and ``subscribers`` + ``keys`` for each member's private digest.
"""
from __future__ import annotations

from sqlalchemy import func

from ..models import CalSubscription, User

KINDS = ("econ", "earn")
MAX_KEY = 120                          # the column's width


def _norm(kind: str, key) -> str | None:
    """The stored form of ``key`` for ``kind``, or None when it is unusable."""
    if kind not in KINDS:
        return None
    k = " ".join(str(key or "").split())       # one space between words; a title is matched as the feed names it
    if kind == "earn":
        k = k.upper()
    if not k or len(k) > MAX_KEY:
        return None
    return k


def keys(db, user, kind: str) -> set[str]:
    """The member's keys of one kind (titles for ``econ``, tickers for ``earn``)."""
    if user is None or kind not in KINDS:
        return set()
    rows = (db.query(CalSubscription.key)
            .filter(CalSubscription.user_id == user.id, CalSubscription.kind == kind).all())
    return {r[0] for r in rows}


def toggle(db, user, kind: str, key, on: bool) -> bool:
    """Subscribe (``on``) or unsubscribe one release / ticker. Idempotent. Returns the new state.
    Raises ``ValueError`` on a kind other than econ/earn or an empty / overlong key."""
    k = _norm(kind, key)
    if k is None:
        raise ValueError("bad kind or key")
    row = (db.query(CalSubscription)
           .filter(CalSubscription.user_id == user.id, CalSubscription.kind == kind, CalSubscription.key == k)
           .first())
    if on and row is None:
        db.add(CalSubscription(user_id=user.id, kind=kind, key=k))
        db.commit()
    elif not on and row is not None:
        db.delete(row)
        db.commit()
    return bool(on)


def all_earn_tickers(db) -> set[str]:
    """The union of every member's subscribed tickers - what the shared Earnings topic reports on."""
    rows = db.query(CalSubscription.key).filter(CalSubscription.kind == "earn").distinct().all()
    return {r[0] for r in rows}


def subscribers(db) -> list[User]:
    """Members with at least one subscription (distinct), in id order."""
    ids = db.query(CalSubscription.user_id).distinct().subquery()
    return db.query(User).filter(User.id.in_(db.query(ids.c.user_id))).order_by(User.id).all()


def counts(db, user) -> dict:
    """{"econ": n, "earn": n} for the member."""
    out = {k: 0 for k in KINDS}
    if user is None:
        return out
    rows = (db.query(CalSubscription.kind, func.count(CalSubscription.id))
            .filter(CalSubscription.user_id == user.id).group_by(CalSubscription.kind).all())
    for kind, n in rows:
        if kind in out:
            out[kind] = int(n)
    return out
