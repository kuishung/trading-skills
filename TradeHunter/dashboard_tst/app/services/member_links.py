"""A member's chat links and channel choice for their own calendar alerts (CALENDAR_ALERTS_DESIGN.md §2.3, §5).

Kept in ``User.prefs["alerts"]`` - a JSON column, portable, no migration:

    {"telegram_chat_id": "123456789", "telegram_name": "@kui", "discord_user_id": "9876543210",
     "channels": ["telegram", "discord"]}

``read`` always answers the full shape; ``write`` merges and REASSIGNS ``user.prefs`` so SQLAlchemy sees the
change (an in-place mutation of a JSON column is invisible to it - the same rule ``trade_prefs`` follows).
The link-up itself (the six-digit Telegram code, the Discord test) lives here too, used by the profile page
(``routes/me.py``) and by the discussions poller for the private message that carries the code.
"""
from __future__ import annotations

import datetime as _dt
import secrets
import threading

PREF_KEY = "alerts"
CHANNELS = ("telegram", "discord")
CODE_TTL_S = 600                       # a code is good for ten minutes

# the codes handed out and not yet used: code -> (user_id, expires_at); in-process, the poller runs here too
PENDING: dict[str, tuple[int, _dt.datetime]] = {}
_lock = threading.Lock()


def _utcnow() -> _dt.datetime:
    return _dt.datetime.now(_dt.timezone.utc).replace(tzinfo=None)


def read(user) -> dict:
    prefs = getattr(user, "prefs", None) or {}
    a = prefs.get(PREF_KEY) if isinstance(prefs, dict) else None
    a = a if isinstance(a, dict) else {}
    chans = [c for c in (a.get("channels") or []) if c in CHANNELS]
    return {"telegram_chat_id": str(a.get("telegram_chat_id") or "") or None,
            "telegram_name": str(a.get("telegram_name") or "") or None,
            "discord_user_id": str(a.get("discord_user_id") or "") or None,
            "channels": chans}


def write(db, user, **fields) -> dict:
    """Merge ``fields`` into the member's alert settings (``None`` clears a field). Returns the new shape."""
    cur = read(user)
    for k, v in fields.items():
        if k == "channels":
            cur["channels"] = [c for c in (v or []) if c in CHANNELS]
        elif k in cur:
            cur[k] = (str(v).strip() or None) if v is not None else None
    prefs = dict(getattr(user, "prefs", None) or {})
    prefs[PREF_KEY] = {k: v for k, v in cur.items() if v not in (None, [])}
    user.prefs = prefs                 # reassign: SQLAlchemy won't see an in-place mutation
    db.commit()
    return read(user)


def wants(user, channel: str) -> bool:
    """True when the member turned ``channel`` on AND linked it."""
    a = read(user)
    if channel not in a["channels"]:
        return False
    return bool(a["telegram_chat_id"] if channel == "telegram" else a["discord_user_id"])


def new_code(user_id: int) -> str:
    """A fresh six-digit code for ``user_id`` (an older pending code of the same member is dropped)."""
    with _lock:
        for c, (uid, _exp) in list(PENDING.items()):
            if uid == user_id:
                PENDING.pop(c, None)
        while True:
            code = f"{secrets.randbelow(1_000_000):06d}"
            if code not in PENDING:
                break
        PENDING[code] = (user_id, _utcnow() + _dt.timedelta(seconds=CODE_TTL_S))
    return code


def take_code(code: str) -> int | None:
    """The member a valid pending code belongs to (the code is consumed); None when unknown or expired."""
    code = (code or "").strip()
    with _lock:
        for c, (_uid, exp) in list(PENDING.items()):
            if exp < _utcnow():
                PENDING.pop(c, None)
        hit = PENDING.pop(code, None)
    return hit[0] if hit else None


def pending_for(user_id: int) -> str | None:
    """The member's live code, if any (the profile page shows it again on reload)."""
    with _lock:
        for c, (uid, exp) in PENDING.items():
            if uid == user_id and exp >= _utcnow():
                return c
    return None
