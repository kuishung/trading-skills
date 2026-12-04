"""Calendar alerts (v4.304, CALENDAR_ALERTS_DESIGN.md §3-§4): one daily digest of the day's releases and
earnings, into the shared Telegram topics / Discord channels and to each member privately.

The user: *"in telegram or discord i want to add channel to inform me about the calendar event like FOMC
meeting or earnings. The earning i want it to inform only my selected tickers."* - and *"all events stays
within the same topic not opening new topic each event"*: the bot never opens a topic, it posts into the two
the admin entered (Settings -> Integration -> Calendar alerts). *"the admin can select the time when it gets
the events sent"*: ``cal_alerts_time`` (HH:MM MYT, default 20:00).

- **The day** = the US market date about to trade (``market_day``); a digest goes out at the first send time
  that is less than 24 h before that day's 09:30 ET open, so Monday's digest is not sent on Saturday.
- **Shared**: the Macro Insights releases (``cal_events.is_macro``) -> the macro topic / channel; the
  reporters among every member's subscribed tickers -> the earnings topic / channel.
- **Private**: each subscriber's own releases (by title) and tickers, to each channel they linked and ticked
  (``member_links.wants``).
- Every send is a ``CalAlertSend`` row keyed ``"<day>:<scope>:<channel>:<user_id or 0>"`` - a key already
  there is never sent again (a restart repeats nothing); ``force`` (the card's Send now) re-sends on purpose.
- A daemon thread in the web app checks every 30 s and writes ``state/cal_alerts.json`` for the Data Ingest
  card and the Hermes tray (the tray-sync rule). ``TST_CAL_ALERTS=0`` switches it off.
"""
from __future__ import annotations

import datetime as _dt
import html as _html
import json
import logging
import os
import threading
import time
from pathlib import Path

try:
    from zoneinfo import ZoneInfo
    _ET = ZoneInfo("America/New_York")
except Exception:  # noqa: BLE001 - no tz database: fixed EST (close enough for a label)
    _ET = _dt.timezone(_dt.timedelta(hours=-5))

log = logging.getLogger(__name__)

STATE_PATH = Path(__file__).resolve().parents[2] / "state" / "cal_alerts.json"
MYT = _dt.timezone(_dt.timedelta(hours=8))       # Asia/Kuala_Lumpur, no DST
DEFAULT_TIME = "20:00"
LOOP_S = 30
CLOSE = _dt.time(16, 0)
OPEN = _dt.time(9, 30)
CHANNELS = ("telegram", "discord")
_WHEN_WORDS = {"pre": "before the open", "post": "after the close", "tbd": "time not given"}
_DAYS = ("Mon", "Tue", "Wed", "Thu", "Fri", "Sat", "Sun")
_MONTHS = ("Jan", "Feb", "Mar", "Apr", "May", "Jun", "Jul", "Aug", "Sep", "Oct", "Nov", "Dec")

_lock = threading.Lock()
_started = False
_state: dict = {"running": False, "off": False, "on": False, "send_time": DEFAULT_TIME, "next_due": None,
                "last_run": None, "last_result": None, "last_error": None, "started_at": None, "checked_at": None}


def _utcnow() -> _dt.datetime:
    return _dt.datetime.now(_dt.timezone.utc)


def _aware(now: _dt.datetime | None) -> _dt.datetime:
    now = now or _utcnow()
    return now.replace(tzinfo=_dt.timezone.utc) if now.tzinfo is None else now


def _iso(d: _dt.datetime) -> str:
    return d.astimezone(_dt.timezone.utc).strftime("%Y-%m-%dT%H:%M:%SZ")


# ─────────────────────────── the day and the clock ───────────────────────────

def market_day(now_utc: _dt.datetime | None = None) -> _dt.date:
    """The US market date the digest is about: today ET, or the next weekday once ET is past 16:00 (or on a
    weekend). US holidays are not known here - a holiday's digest simply has nothing due."""
    et = _aware(now_utc).astimezone(_ET)
    d = et.date()
    if et.time() >= CLOSE:
        d += _dt.timedelta(days=1)
    while d.weekday() >= 5:
        d += _dt.timedelta(days=1)
    return d


def _open_utc(day: _dt.date) -> _dt.datetime:
    return _dt.datetime.combine(day, OPEN, tzinfo=_ET).astimezone(_dt.timezone.utc)


def _within_a_day(now: _dt.datetime) -> bool:
    """True when the market day's open is less than 24 h away (or already passed) - the day to send."""
    return (_open_utc(market_day(now)) - now).total_seconds() < 24 * 3600


def parse_time(s: str | None) -> tuple[int, int] | None:
    """``"HH:MM"`` -> (h, m); None when not a valid 24-hour time."""
    try:
        h, m = (s or "").strip().split(":")
        h, m = int(h), int(m)
    except (ValueError, AttributeError):
        return None
    return (h, m) if 0 <= h <= 23 and 0 <= m <= 59 and len((s or "").strip()) == 5 else None


def send_time() -> str:
    from . import app_settings

    v = (app_settings.get("cal_alerts_time", DEFAULT_TIME) or DEFAULT_TIME).strip()
    return v if parse_time(v) else DEFAULT_TIME


def is_on() -> bool:
    from . import app_settings

    return (app_settings.get("cal_alerts_on", "") or "").strip() == "1"


def _at(now: _dt.datetime, hhmm: str) -> _dt.datetime:
    """Today's (MYT) send time as an aware datetime."""
    h, m = parse_time(hhmm) or (20, 0)
    return now.astimezone(MYT).replace(hour=h, minute=m, second=0, microsecond=0)


def next_due(now: _dt.datetime | None = None, *, done_today: bool = False, hhmm: str | None = None) -> _dt.datetime:
    """The next send time (MYT) at which a digest would go out."""
    now = _aware(now)
    hhmm = hhmm or send_time()
    c = _at(now, hhmm)
    if c <= now and done_today:
        c += _dt.timedelta(days=1)
    elif c < now and not _within_a_day(now):
        c += _dt.timedelta(days=1)
    for _ in range(8):
        if _within_a_day(max(c, now)):
            return c
        c += _dt.timedelta(days=1)
    return c


# ─────────────────────────── the feeds ───────────────────────────

def _econ_day(day: _dt.date) -> list[dict]:
    from . import calendars

    try:
        return list(calendars.economic_events(day, day, ("US",)) or [])
    except Exception as exc:  # noqa: BLE001
        log.warning("cal alerts: economic calendar unreadable: %s", exc)
        return []


def _when(e: dict) -> _dt.datetime | None:
    w = e.get("when")
    if isinstance(w, str):
        try:
            w = _dt.datetime.fromisoformat(w.replace("Z", "+00:00"))
        except ValueError:
            return None
    if not isinstance(w, _dt.datetime):
        return None
    return w.replace(tzinfo=_dt.timezone.utc) if w.tzinfo is None else w


def _by_time(rows: list[dict]) -> list[dict]:
    far = _dt.datetime.max.replace(tzinfo=_dt.timezone.utc)
    return sorted(rows, key=lambda e: (_when(e) or far, e.get("title") or ""))


def build_macro(day: _dt.date) -> list[dict]:
    """The day's US releases of the Macro Insights set, by time."""
    from . import cal_events

    return _by_time([e for e in _econ_day(day) if cal_events.is_macro(e.get("title") or "")])


def build_econ(day: _dt.date, titles: set[str]) -> list[dict]:
    """The day's US releases whose title a member subscribed to."""
    want = {t.strip().lower() for t in (titles or set()) if t}
    if not want:
        return []
    return _by_time([e for e in _econ_day(day) if (e.get("title") or "").strip().lower() in want])


def build_earnings(day: _dt.date, tickers: set[str]) -> list[dict]:
    """The day's reporters among ``tickers`` (the feed's order: biggest first)."""
    from . import calendars

    want = {t.strip().upper() for t in (tickers or set()) if t}
    if not want:
        return []
    try:
        rows = calendars.earnings_for(day) or []
    except Exception as exc:  # noqa: BLE001
        log.warning("cal alerts: earnings calendar unreadable: %s", exc)
        return []
    return [r for r in rows if (r.get("symbol") or "").upper() in want]


# ─────────────────────────── the words ───────────────────────────

def day_words(day: _dt.date) -> str:
    return f"{_DAYS[day.weekday()]} {day.day} {_MONTHS[day.month - 1]} {day.year}"


def time_words(e: dict) -> str:
    """``08:30 ET (21:30 MYT)``; ``time not given`` when the row has none."""
    w = _when(e)
    if w is None:
        return "time not given"
    return f"{w.astimezone(_ET):%H:%M} ET ({w.astimezone(MYT):%H:%M} MYT)"


def _macro_parts(e: dict) -> list[str]:
    parts = [time_words(e), (e.get("title") or "").strip() or "release"]
    if e.get("forecast"):
        parts.append(f"forecast {e['forecast']}")
    prior = e.get("previous") or e.get("prior")
    if prior:
        parts.append(f"prior {prior}")
    return parts


def _earn_parts(r: dict) -> list[str]:
    parts = [(r.get("symbol") or "").upper()]
    w = _WHEN_WORDS.get(r.get("when") or "")
    if w:
        parts.append(w)
    elif r.get("when_label"):
        parts.append(str(r["when_label"]).lower())
    eps = r.get("eps_forecast") or r.get("eps_estimate")
    if eps:
        parts.append(f"EPS est {eps}")
    return parts


def _section(title: str, lines: list) -> tuple[str, str]:
    """A line is a list of parts, or (parts, html_tail, text_tail) - v4.306: the release lines carry their links
    (already-safe HTML, and text with the URLs) after the escaped parts."""
    esc = _html.escape
    hs, ts = [], []
    for ln in lines:
        parts, ht, tt = (ln if isinstance(ln, tuple) else (ln, "", ""))
        hs.append(esc(" · ".join(parts)) + (" · " + ht if ht else ""))
        ts.append(" · ".join(parts) + (" · " + tt if tt else ""))
    html = f"<b>{esc(title)}</b>\n" + "\n".join(hs)
    text = f"**{title}**\n" + "\n".join(ts)
    return html, text


def _macro_line(e: dict, day: _dt.date) -> tuple:
    """v4.306 (user: "they need to see exactly what happen to market sentiment when it is announced ... i need the
    link for user to go to monitor the announcement in realtime"): the parts plus the live / source / stream links."""
    from . import event_links

    ht, tt = event_links.tails(e.get("title") or "", day)
    return _macro_parts(e), ht, tt


def words_macro(rows: list[dict], day: _dt.date) -> tuple[str, str]:
    """(Telegram HTML, Discord text) of the Macro Events digest."""
    return _section(f"Macro Events · {day_words(day)}", [_macro_line(e, day) for e in rows])


def words_earnings(rows: list[dict], day: _dt.date) -> tuple[str, str]:
    """(Telegram HTML, Discord text) of the Earnings digest."""
    return _section(f"Earnings · {day_words(day)}", [_earn_parts(r) for r in rows])


def words_member(econ: list[dict], earn: list[dict], day: _dt.date) -> tuple[str, str]:
    """A member's private digest: their releases, then their tickers (an empty section is left out)."""
    h, t = [f"<b>Your calendar · {_html.escape(day_words(day))}</b>"], [f"**Your calendar · {day_words(day)}**"]
    if econ:
        a, b = _section("Releases", [_macro_line(e, day) for e in econ])
        h.append(a)
        t.append(b)
    if earn:
        a, b = _section("Earnings", [_earn_parts(r) for r in earn])
        h.append(a)
        t.append(b)
    return "\n\n".join(h), "\n\n".join(t)


# ─────────────────────────── subscriptions (services/cal_subs, with a fallback) ───────────────────────────

def _sub_keys(db, user, kind: str) -> set[str]:
    try:
        from . import cal_subs
        return set(cal_subs.keys(db, user, kind))
    except ImportError:
        from ..models import CalSubscription
        return {r.key for r in db.query(CalSubscription).filter_by(user_id=user.id, kind=kind)}


def _all_earn(db) -> set[str]:
    try:
        from . import cal_subs
        return set(cal_subs.all_earn_tickers(db))
    except ImportError:
        from ..models import CalSubscription
        return {r.key.upper() for r in db.query(CalSubscription).filter_by(kind="earn")}


def _subscribers(db) -> list:
    try:
        from . import cal_subs
        return list(cal_subs.subscribers(db))
    except ImportError:
        from ..models import CalSubscription, User
        ids = {r.user_id for r in db.query(CalSubscription.user_id).distinct()}
        return db.query(User).filter(User.id.in_(ids)).order_by(User.id).all() if ids else []


# ─────────────────────────── one pass ───────────────────────────

def _send_one(db, summary: dict, *, day: _dt.date, scope: str, channel: str, user_id: int | None,
              force: bool, has_words: bool, ready: str | None, send, why_empty: str = "nothing due") -> None:
    """Send (or skip) one digest and record it by key. ``ready`` = why the destination cannot be used (None =
    configured); ``send()`` -> (ok, why); ``why_empty`` = the skip's words when there is nothing to say (v4.305:
    "no Macro Insights release today", "no subscribed tickers" - the user pressed Send now, read "skipped 4" and
    could not tell why). Never raises."""
    from ..models import CalAlertSend

    key = f"{day.isoformat()}:{scope}:{channel}:{user_id or 0}"
    try:
        row = db.query(CalAlertSend).filter_by(key=key).first()
        if row is not None and not force:
            summary["repeats"] += 1
            return
        if not has_words:
            status, err = "skipped", why_empty or "nothing due"
        elif ready:
            status, err = "skipped", ready
        else:
            try:
                ok, why = send()
            except Exception as exc:  # noqa: BLE001 - one bad send must not stop the rest
                ok, why = False, f"{type(exc).__name__}: {exc}"
            status, err = ("sent", None) if ok else ("error", (str(why or "refused") or "refused")[:500])
        if row is None:
            row = CalAlertSend(key=key, day=day.isoformat(), scope=scope, channel=channel, user_id=user_id)
            db.add(row)
        row.status, row.error = status, err
        row.sent_at = _utcnow().replace(tzinfo=None)
        db.commit()
        summary[{"sent": "sent", "error": "errors", "skipped": "skipped"}[status]] += 1
        if status == "skipped":                       # v4.305: the reasons, counted, for the card's flash
            skips = summary.setdefault("skips", {})
            skips[err] = skips.get(err, 0) + 1
        if status == "error" and not summary.get("first_error"):
            summary["first_error"] = f"{scope} {channel}: {err}"[:200]
    except Exception as exc:  # noqa: BLE001
        try:
            db.rollback()
        except Exception:  # noqa: BLE001
            pass
        summary["errors"] += 1
        summary.setdefault("first_error", f"{scope} {channel}: {exc}"[:200])
        log.warning("cal alerts: %s not recorded: %s", key, exc)


def _tg_topic(html: str, topic: str | None):
    from . import telegram

    def go():
        telegram.send_message(html, chat_id=telegram.group_id(), thread_id=topic)
        return True, ""
    return go


def _tg_topic_ready(topic: str | None) -> str | None:
    from . import telegram

    if not telegram.configured():
        return "the Telegram bot is not configured"
    if not telegram.group_id():
        return "no Telegram group id"
    if not topic:
        return "no Telegram topic id"
    return None


def _dc_channel(text: str, channel_id: str | None):
    from . import discord

    def go():
        ok = discord.post_channel_message(channel_id, text)
        return ok, "" if ok else "Discord refused the message (see the server log)"
    return go


def _dc_channel_ready(channel_id: str | None) -> str | None:
    from . import discord

    if not discord.bot_configured():
        return "the Discord bot is not configured"
    return None if channel_id else "no Discord channel id"


def run_once(db, *, force: bool = False, now: _dt.datetime | None = None) -> dict:
    """One pass: when on and the MYT clock is at/after the send time (or ``force``), send the day's digests.
    Returns ``{day, ran, reason, sent, errors, skipped, repeats, members}``. Never raises."""
    from . import app_settings, member_links, telegram, discord

    now = _aware(now)
    day = market_day(now)
    summary = {"day": day.isoformat(), "ran": False, "reason": None, "sent": 0, "errors": 0, "skipped": 0,
               "repeats": 0, "members": 0, "forced": bool(force)}
    try:
        if not force:
            if not is_on():
                summary["reason"] = "off"
                return summary
            if now < _at(now, send_time()):
                summary["reason"] = "not yet"
                return summary
            if not _within_a_day(now):
                summary["reason"] = "no session within a day"
                return summary
        summary["ran"] = True
        get = app_settings.get
        tg_macro, tg_earn = get("cal_alerts_tg_macro_topic"), get("cal_alerts_tg_earn_topic")
        dc_macro, dc_earn = get("cal_alerts_dc_macro_channel"), get("cal_alerts_dc_earn_channel")

        # the shared digests - "all events stays within the same topic not opening new topic each event"
        macro = build_macro(day)
        mh, mt = words_macro(macro, day)
        no_macro = "no Macro Insights release today"
        _send_one(db, summary, day=day, scope="macro", channel="telegram", user_id=None, force=force,
                  has_words=bool(macro), ready=_tg_topic_ready(tg_macro), send=_tg_topic(mh, tg_macro), why_empty=no_macro)
        _send_one(db, summary, day=day, scope="macro", channel="discord", user_id=None, force=force,
                  has_words=bool(macro), ready=_dc_channel_ready(dc_macro), send=_dc_channel(mt, dc_macro), why_empty=no_macro)
        tickers = _all_earn(db)
        earn_all = build_earnings(day, tickers)
        eh, et = words_earnings(earn_all, day)
        no_earn = "no subscribed tickers" if not tickers else "none of the subscribed tickers reports today"
        _send_one(db, summary, day=day, scope="earn", channel="telegram", user_id=None, force=force,
                  has_words=bool(earn_all), ready=_tg_topic_ready(tg_earn), send=_tg_topic(eh, tg_earn), why_empty=no_earn)
        _send_one(db, summary, day=day, scope="earn", channel="discord", user_id=None, force=force,
                  has_words=bool(earn_all), ready=_dc_channel_ready(dc_earn), send=_dc_channel(et, dc_earn), why_empty=no_earn)

        # each subscriber privately - "The earning i want it to inform only my selected tickers."
        for u in _subscribers(db):
            if not getattr(u, "is_approved", True):
                continue
            chans = [c for c in CHANNELS if member_links.wants(u, c)]
            if not chans:
                continue
            summary["members"] += 1
            econ = build_econ(day, _sub_keys(db, u, "econ"))
            earn = build_earnings(day, _sub_keys(db, u, "earn"))
            h, t = words_member(econ, earn, day)
            links = member_links.read(u)
            for c in chans:
                if c == "telegram":
                    def go(h=h, chat=links["telegram_chat_id"]):
                        return telegram.send(h, chat_id=chat)
                    ready = None if telegram.configured() else "the Telegram bot is not configured"
                else:
                    def go(t=t, uid=links["discord_user_id"]):
                        return discord.send_dm(uid, t)
                    ready = None if discord.bot_configured() else "the Discord bot is not configured"
                _send_one(db, summary, day=day, scope="member", channel=c, user_id=u.id, force=force,
                          has_words=bool(econ or earn), ready=ready, send=go, why_empty="nothing due for the member's picks")
    except Exception as exc:  # noqa: BLE001 - never raise out of a pass
        log.warning("cal alerts pass failed: %s", exc)
        summary["errors"] += 1
        summary["first_error"] = str(exc)[:200]
        try:
            db.rollback()
        except Exception:  # noqa: BLE001
            pass
    return summary


def summary_words(s: dict) -> str:
    """``2026-12-02: sent 3, errors 0, skipped 1 · 2 members`` (the card's flash)."""
    if not s.get("ran"):
        return f"{s.get('day')}: nothing sent ({s.get('reason') or 'not due'})"
    out = f"{s.get('day')}: sent {s.get('sent', 0)}, errors {s.get('errors', 0)}, skipped {s.get('skipped', 0)}"
    if s.get("skips"):                               # v4.305: why - "skipped 4 (no Macro Insights release today x2, ...)"
        out += " (" + ", ".join(f"{why} x{n}" if n > 1 else why for why, n in s["skips"].items()) + ")"
    if s.get("repeats"):
        out += f", already sent {s['repeats']}"
    out += f" · {s.get('members', 0)} member{'s' if s.get('members') != 1 else ''}"
    if s.get("first_error"):
        out += f" · {s['first_error']}"
    return out


# ─────────────────────────── the state file + the worker ───────────────────────────

def _done_today(db, day: _dt.date) -> bool:
    from ..models import CalAlertSend

    try:
        return db.query(CalAlertSend).filter_by(day=day.isoformat()).first() is not None
    except Exception:  # noqa: BLE001
        return False


def _note(result: dict | None, db=None, error: str | None = None, now: _dt.datetime | None = None) -> None:
    now = _aware(now)
    hhmm = send_time()
    done = _done_today(db, market_day(now)) if db is not None else False
    with _lock:
        _state["on"] = is_on()
        _state["send_time"] = hhmm
        _state["checked_at"] = _iso(now)
        try:
            _state["next_due"] = next_due(now, done_today=done, hhmm=hhmm).astimezone(MYT).isoformat()
        except Exception:  # noqa: BLE001
            _state["next_due"] = None
        if result and result.get("ran"):
            _state["last_run"] = _iso(now)
            _state["last_result"] = {k: result.get(k) for k in
                                     ("day", "sent", "errors", "skipped", "repeats", "members", "forced")}
            _state["last_error"] = result.get("first_error")
        if error:
            _state["last_error"] = error[:200]


def _write_state(path: Path | None = None) -> None:
    p = path or STATE_PATH
    try:
        p.parent.mkdir(parents=True, exist_ok=True)
        with _lock:
            doc = json.loads(json.dumps(_state))
        p.write_text(json.dumps(doc, indent=1), encoding="utf-8")
    except Exception as exc:  # noqa: BLE001 - a state file must never stop the worker
        log.debug("cal alerts state not written: %s", exc)


def status(path: Path | None = None) -> dict:
    """The state for the card / Data Ingest (the live dict while this process runs the worker, else the file)."""
    if _started:
        with _lock:
            return json.loads(json.dumps(_state))
    p = path or STATE_PATH
    try:
        return json.loads(p.read_text(encoding="utf-8"))
    except Exception:  # noqa: BLE001
        return {"running": False, "absent": True}


def send_test(db, by: str = "an administrator", now: _dt.datetime | None = None) -> list[dict]:
    """v4.305 (the user pressed Send now on a day with nothing due and saw "skipped 4"): one short test line into
    each of the four shared destinations, and into the chats the pressing admin linked, so the ids and the bots
    can be checked at once. Nothing is recorded as a digest. Returns ``[{dest, ok, why}]``; never raises."""
    from . import app_settings, discord, member_links, telegram

    now = now or _utcnow()
    when = now.astimezone(MYT).strftime("%Y-%m-%d %H:%M MYT")
    text = f"TradeHunter calendar alerts - test message from {by} at {when}. The daily digests will arrive here."
    html = _html.escape(text)
    get = app_settings.get
    out: list[dict] = []

    def one(dest: str, ready: str | None, send) -> None:
        if ready:
            out.append({"dest": dest, "ok": False, "why": ready})
            return
        try:
            ok, why = send()
        except Exception as exc:  # noqa: BLE001
            ok, why = False, f"{type(exc).__name__}: {exc}"
        out.append({"dest": dest, "ok": bool(ok), "why": ("" if ok else (str(why or "refused")))[:200]})

    tg_macro, tg_earn = get("cal_alerts_tg_macro_topic"), get("cal_alerts_tg_earn_topic")
    dc_macro, dc_earn = get("cal_alerts_dc_macro_channel"), get("cal_alerts_dc_earn_channel")
    one("Telegram Macro Events topic", _tg_topic_ready(tg_macro), _tg_topic(html, tg_macro))
    one("Telegram Earnings topic", _tg_topic_ready(tg_earn), _tg_topic(html, tg_earn))
    one("Discord Macro Events channel", _dc_channel_ready(dc_macro), _dc_channel(text, dc_macro))
    one("Discord Earnings channel", _dc_channel_ready(dc_earn), _dc_channel(text, dc_earn))
    admin = getattr(db, "_th_test_admin", None)
    if admin is not None:
        links = member_links.read(admin)
        if links["telegram_chat_id"]:
            one("your Telegram", None if telegram.configured() else "the Telegram bot is not configured",
                lambda: telegram.send(html, chat_id=links["telegram_chat_id"]))
        if links["discord_user_id"]:
            one("your Discord", None if discord.bot_configured() else "the Discord bot is not configured",
                lambda: discord.send_dm(links["discord_user_id"], text))
    return out


def test_words(res: list[dict]) -> str:
    """``Test - Telegram Macro Events topic: sent · Discord Earnings channel: no Discord channel id`` (the flash)."""
    return "Test - " + " · ".join(f"{r['dest']}: {'sent' if r['ok'] else r['why']}" for r in res)


def send_now(db) -> dict:
    """The card's Send now: the same pass, ignoring the clock and the day's records (re-sends on purpose)."""
    res = run_once(db, force=True)
    _note(res, db)
    _write_state()
    return res


def _loop() -> None:
    from ..db import SessionLocal

    try:
        prev = json.loads(STATE_PATH.read_text(encoding="utf-8"))
        with _lock:
            for k in ("last_run", "last_result", "last_error"):
                _state[k] = prev.get(k)
    except Exception:  # noqa: BLE001
        pass
    with _lock:
        _state["running"] = True
        _state["started_at"] = _iso(_utcnow())
    while True:
        db = None
        try:
            db = SessionLocal()
            _note(run_once(db), db)
        except Exception as exc:  # noqa: BLE001 - the loop never dies
            log.warning("cal alerts: %s", exc)
            _note(None, None, error=str(exc))
        finally:
            if db is not None:
                db.close()
        _write_state()
        time.sleep(LOOP_S)


def start_background() -> bool:
    """Start the worker once per process. False when switched off (``TST_CAL_ALERTS=0``) or already running."""
    global _started
    if _started:
        return False
    if os.environ.get("TST_CAL_ALERTS", "1").strip().lower() in ("0", "false", "off", "no"):
        with _lock:
            _state["off"] = True
        _write_state()
        return False
    _started = True
    threading.Thread(target=_loop, daemon=True, name="cal-alerts").start()
    return True
