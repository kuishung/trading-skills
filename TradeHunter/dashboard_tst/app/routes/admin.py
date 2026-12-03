"""Admin control plane (admin-only).

Responsibilities:
  1. Authorization. In password mode (Path B) the admin *creates* member
     accounts directly (approved on creation). In google mode (Path A)
     users self-arrive as 'pending' and the admin approves them.
     Either mode: disable / set-role.
  2. The swing-bot CONTROL surface.

CRITICAL (DESIGN.md section 6): control plane only. It never holds broker
credentials and never submits orders. The swing-bot execution plane runs
trusted-side; these endpoints will relay an authenticated signal to it.
Until that relay is built, bot actions are explicit stubs.
"""
from __future__ import annotations

import datetime as _dt
import html as html_mod
from pathlib import Path
from urllib.parse import quote

from fastapi import APIRouter, Depends, Form, Request
from fastapi.responses import HTMLResponse, PlainTextResponse, RedirectResponse
from fastapi.templating import Jinja2Templates
from sqlalchemy.orm import Session

from ..config import settings
from ..db import get_db
from ..menus import ALL_KEYS, MENUS, allowed_keys
from ..models import APPROVED, DISABLED, PENDING, ROLE_MEMBER, ROLES, User
from ..security import hash_password, require_admin, require_moderator
from ..services import discord

router = APIRouter(prefix="/admin", tags=["admin"])
templates = Jinja2Templates(
    directory=str(Path(__file__).resolve().parent.parent / "templates")
)


@router.get("", response_class=HTMLResponse)
def admin_home(
    request: Request,
    admin: User = Depends(require_admin),
    db: Session = Depends(get_db),
):
    pending = db.query(User).filter(User.status == PENDING).order_by(User.created_at).all()
    members = (
        db.query(User).filter(User.status != PENDING).order_by(User.status, User.email).all()
    )
    counts = {
        "total": len(pending) + len(members),
        "pending": len(pending),
        "active": sum(1 for u in members if u.status == APPROVED),
        "disabled": sum(1 for u in members if u.status == DISABLED),
    }
    return templates.TemplateResponse(
        request,
        "admin.html",
        {
            "user": admin,
            "pending": pending,
            "members": members,
            "counts": counts,
            "auth_mode": settings.auth_mode,
            "is_google_auth": settings.is_google_auth,
            "discord_configured": discord.configured(),
            "menus": MENUS,                                  # (key,label,group,href)
            "menu_allowed": {u.id: allowed_keys(u) for u in members},  # per-user granted set
        },
    )


@router.get("/log", response_class=PlainTextResponse)
def app_log(lines: int = 200, admin: User = Depends(require_admin)):
    """The tail of ``dashboard.log`` (v4.63), in the browser.

    The app runs on Hermes under a Scheduled Task with no console; the log file
    is the only record of a request that failed. An admin should be able to read
    it without RDP - the same reason every other runtime state lives on a page
    (dashboard-visibility rule).
    """
    path = Path(__file__).resolve().parent.parent.parent / "dashboard.log"
    if not path.exists():
        return f"{path} does not exist yet (written on first startup of v4.63+)."
    n = max(10, min(int(lines), 5000))
    try:
        with path.open("rb") as f:
            f.seek(0, 2)
            size = f.tell()
            f.seek(max(0, size - 400_000))
            text = f.read().decode("utf-8", "replace")
    except OSError as exc:
        return f"cannot read {path}: {exc}"
    return "\n".join(text.splitlines()[-n:])


@router.get("/portfolio-diag", response_class=PlainTextResponse)
def portfolio_diag(admin: User = Depends(require_admin)):
    """Run ``deploy/portfolio_diag.py`` in a subprocess and show its output.

    Same interpreter as the app, same database URL (inherited environment), a
    hard 120 s cap. Read-only - the script SELECTs, renders in memory, and exits.
    """
    import subprocess
    import sys

    dash_root = Path(__file__).resolve().parent.parent.parent
    script = dash_root / "deploy" / "portfolio_diag.py"
    try:
        r = subprocess.run([sys.executable, str(script)], cwd=str(dash_root),
                           capture_output=True, text=True, timeout=120,
                           encoding="utf-8", errors="replace")
    except subprocess.TimeoutExpired as exc:
        return ("TIMED OUT after 120 s - the Cboe fetch or the render is hanging on this box.\n\n"
                + (exc.stdout or "") + "\n" + (exc.stderr or ""))
    return f"exit {r.returncode}\n\n{r.stdout}\n{r.stderr}"


def _relay_on() -> bool:
    try:
        from ..services import discussions

        return discussions.relay_on()
    except Exception:  # noqa: BLE001
        return False


def _seen_groups() -> list[dict]:
    """v4.275: the Telegram groups the discussions sync has seen the bot in (newest first)."""
    try:
        from ..services import discussion_sync

        return list(((discussion_sync.status() or {}).get("telegram") or {}).get("seen_groups") or [])
    except Exception:  # noqa: BLE001
        return []


@router.get("/integrations", response_class=HTMLResponse)
def integrations_page(
    request: Request,
    saved: str = "",
    error: str = "",
    calsent: str = "",
    admin: User = Depends(require_admin),
    db: Session = Depends(get_db),
):
    """v4.193 (the user: "Integration where discord and telegram will be set here"): the Settings
    gear -> Integration page - the Discord webhook / bot and the Telegram bot details, saved in
    the app (``app_settings``) over the environment, each with a test send."""
    from ..services import app_settings, telegram

    rows = app_settings.describe(db)
    by = {r["key"]: r for r in rows}
    return templates.TemplateResponse(
        request,
        "admin_integrations.html",
        {
            "user": admin,
            "rows": rows,
            "discord": [by[k] for k in ("discord_webhook_url", "discord_bot_token", "discord_channel_id", "discord_guild_id")],
            "telegram": [by[k] for k in ("telegram_bot_token", "telegram_chat_id", "telegram_group_id")],
            # v4.278: the Discussions card - relay replies between the two chats (an admin switch, off by default)
            "relay_on": _relay_on(),
            # v4.275: the groups the bot has seen (the discussions sync), so the group id can be picked
            "seen_groups": _seen_groups(),
            "discord_configured": discord.configured(),
            "discord_bot_configured": discord.bot_configured(),
            "telegram_configured": telegram.configured(),
            # v4.304: the Calendar alerts card (CALENDAR_ALERTS_DESIGN.md §7)
            "cal": _cal_card(db),
            "calsent": calsent,
            "saved": saved,
            "error": error,
        },
    )


@router.post("/integrations")
def integrations_save(
    request: Request,
    discord_webhook_url: str = Form(""),
    discord_bot_token: str = Form(""),
    discord_channel_id: str = Form(""),
    discord_guild_id: str = Form(""),
    telegram_bot_token: str = Form(""),
    telegram_chat_id: str = Form(""),
    telegram_group_id: str = Form(""),
    discussions_relay: str = Form(""),
    cal_alerts_on: str = Form(""),
    cal_alerts_time: str = Form(""),
    cal_alerts_tg_macro_topic: str = Form(""),
    cal_alerts_tg_earn_topic: str = Form(""),
    cal_alerts_dc_macro_channel: str = Form(""),
    cal_alerts_dc_earn_channel: str = Form(""),
    clear: list[str] = Form([]),
    admin: User = Depends(require_admin),
    db: Session = Depends(get_db),
):
    """Save the Integration page. A secret left blank keeps what is saved; ticking its
    "clear" box removes it (the environment stands in again); a non-secret field is saved
    as shown (blank clears it)."""
    from ..services import app_settings

    values: dict = {}
    form = {"discord_webhook_url": discord_webhook_url, "discord_bot_token": discord_bot_token,
            "discord_channel_id": discord_channel_id, "discord_guild_id": discord_guild_id,
            "telegram_bot_token": telegram_bot_token, "telegram_chat_id": telegram_chat_id,
            "telegram_group_id": telegram_group_id, "discussions_relay": discussions_relay,
            # v4.304: the Calendar alerts card ("the admin can select the time when it gets the events sent")
            "cal_alerts_on": "1" if cal_alerts_on else "", "cal_alerts_time": cal_alerts_time,
            "cal_alerts_tg_macro_topic": cal_alerts_tg_macro_topic, "cal_alerts_tg_earn_topic": cal_alerts_tg_earn_topic,
            "cal_alerts_dc_macro_channel": cal_alerts_dc_macro_channel,
            "cal_alerts_dc_earn_channel": cal_alerts_dc_earn_channel}
    bad_time = ""
    t = (cal_alerts_time or "").strip()
    if t:
        from ..services import cal_alerts

        if len(t) == 4 and t[1] == ":":
            t = "0" + t                    # 8:30 -> 08:30
        if cal_alerts.parse_time(t):
            form["cal_alerts_time"] = t
        else:
            bad_time = t
    for key, (_label, _env, secret) in app_settings.KEYS.items():
        v = (form.get(key) or "").strip()
        if key in (clear or []):
            values[key] = ""
        elif v or not secret:
            values[key] = v
    if bad_time:
        values.pop("cal_alerts_time", None)        # keep the saved time; say why
    changed = app_settings.set_many(db, admin, values)
    url = "/admin/integrations?saved=" + str(len(changed))
    if bad_time:
        url += "&error=" + quote("The calendar alerts time must be HH:MM (24-hour, MYT), e.g. 20:00 - got "
                                 + bad_time[:20] + "; the time was not changed.")
    return RedirectResponse(url=url, status_code=303)


@router.post("/integrations/test/telegram", response_class=HTMLResponse)
def telegram_test(admin: User = Depends(require_admin)):
    """A test message to the default chat id with the bot in force (HTMX fragment)."""
    from ..services import telegram

    token, chat_id = telegram.creds()
    if not token:
        return HTMLResponse('<span class="text-rose-300">No Telegram bot token - save one above (or put it in the vault\'s telegram.env).</span>')
    if not chat_id:
        return HTMLResponse('<span class="text-rose-300">No default chat id - save one above.</span>')
    try:
        ok, why = telegram.send("TradeHunter test from %s. If you can read this, the Telegram integration works."
                                % (admin.display_name or admin.email), chat_id=chat_id)
    except Exception as exc:  # noqa: BLE001
        ok, why = False, type(exc).__name__
    if ok:
        return HTMLResponse('<span class="text-emerald-300">Sent &#10003; - check the Telegram chat.</span>')
    # v4.270: the reason escaped - a network error reads "<urlopen error ...>", which the browser took for a tag
    # and hid (the user, 2026-11-26: the card showed "Telegram send failed:" and nothing after it)
    why = html_mod.escape(str(why or "see the server log"))
    hint = ""
    if "urlopen" in why or "getaddrinfo" in why or "timed out" in why or "refused" in why:
        hint = " - the server could not reach api.telegram.org (DNS, firewall or proxy on Hermes)"
    return HTMLResponse('<span class="text-rose-300">Telegram send failed: ' + why + hint + '</span>')


@router.post("/discord-test", response_class=HTMLResponse)
def discord_test(admin: User = Depends(require_admin)):
    """Fire a test post to the configured Discord webhook (HTMX fragment result).
    Lets an admin confirm the integration without waiting for a real refresh."""
    if not discord.configured():
        return HTMLResponse(
            '<span class="text-rose-300">No webhook configured — save one on this page '
            '(or set <code>TST_DISCORD_WEBHOOK_URL</code> in app/.env and restart).</span>'
        )
    hook = discord._cfg("discord_webhook_url")  # noqa: SLF001
    shape = discord.webhook_shape_problem(hook)   # v4.273: a wrong kind of URL posts a bare 400 that says nothing
    if shape:
        return HTMLResponse('<span class="text-rose-300">The saved Discord webhook URL will not work: ' + html_mod.escape(shape) + '.</span>')
    embed = {"title": "🔔 TradeHunter · test", "color": discord.COLOR_EMERALD,
             "description": f"Test post from {admin.display_name or admin.email}. "
                            "If you can read this in your channel, the Discord integration works."}
    if settings.public_url:
        embed["url"] = settings.public_url
    ok, why = discord.post_embed_why(hook, embed)
    if ok:
        return HTMLResponse('<span class="text-emerald-300">Sent ✓ — check your Discord channel.</span>')
    # v4.272: the reason, escaped, with the likely fix (the user, 2026-11-26: the card read "Webhook POST
    # failed - see the server log" and nothing else)
    why = html_mod.escape(why or "see the server log")
    hint = ""
    if "404" in why or "Unknown Webhook" in why:
        hint = " - the webhook no longer exists or the URL is wrong: in Discord open the channel's settings → Integrations → Webhooks, make a new one, copy its URL and save it above"
    elif "401" in why or "403" in why:
        hint = " - Discord refused the URL: copy it again from the channel's Integrations → Webhooks"
    elif "429" in why:
        hint = " - rate limited; try again in a minute"
    elif "Connect" in why or "SSL" in why or "certificate" in why or "timed out" in why.lower():
        hint = " - the server could not reach discord.com (DNS, firewall, proxy or TLS on Hermes)"
    return HTMLResponse('<span class="text-rose-300">Webhook POST failed: ' + why + hint + '</span>')


# ─────────────────────────── v4.304: Calendar alerts (CALENDAR_ALERTS_DESIGN.md §7) ───────────────────────────

def _cal_members(db: Session) -> list[dict]:
    """The members with a chat linked or a subscription: name, channels, subscription counts."""
    from ..models import CalSubscription
    from ..services import member_links

    counts: dict[int, dict[str, int]] = {}
    try:
        for uid, kind in db.query(CalSubscription.user_id, CalSubscription.kind):
            c = counts.setdefault(uid, {"econ": 0, "earn": 0})
            c[kind] = c.get(kind, 0) + 1
    except Exception:  # noqa: BLE001
        db.rollback()
    out = []
    for u in db.query(User).filter(User.status == APPROVED).order_by(User.id):
        a = member_links.read(u)
        c = counts.get(u.id, {"econ": 0, "earn": 0})
        linked = [ch for ch in ("telegram", "discord")
                  if (a["telegram_chat_id"] if ch == "telegram" else a["discord_user_id"])]
        if not (linked or c["econ"] or c["earn"]):
            continue
        out.append({"name": u.display_name or u.email, "linked": linked,
                    "channels": [ch for ch in a["channels"] if member_links.wants(u, ch)],
                    "econ": c["econ"], "earn": c["earn"]})
    return out


def _cal_card(db: Session) -> dict:
    """The Integration card's view: the six settings, the worker's state, the linked members."""
    from ..services import app_settings, cal_alerts

    try:
        st = cal_alerts.status() or {}
    except Exception:  # noqa: BLE001
        st = {"absent": True}
    get = app_settings.get
    lr = st.get("last_result")
    return {"on": cal_alerts.is_on(), "time": cal_alerts.send_time(),
            "tg_macro": get("cal_alerts_tg_macro_topic") or "", "tg_earn": get("cal_alerts_tg_earn_topic") or "",
            "dc_macro": get("cal_alerts_dc_macro_channel") or "", "dc_earn": get("cal_alerts_dc_earn_channel") or "",
            "state": st, "last_run": _ts_words(st.get("last_run")), "next_due": _ts_words(st.get("next_due")),
            "last": cal_alerts.summary_words({**lr, "ran": True}) if lr else None,
            "members": _cal_members(db)}


@router.post("/cal-alerts/send-now")
def cal_alerts_send_now(admin: User = Depends(require_admin), db: Session = Depends(get_db)):
    """The card's Send now: today's digests at once, ignoring the clock and what was already sent."""
    from ..services import cal_alerts

    try:
        words = "Send now - " + cal_alerts.summary_words(cal_alerts.send_now(db))
    except Exception as exc:  # noqa: BLE001
        words = f"Send now failed: {type(exc).__name__}: {exc}"
    return RedirectResponse(url="/admin/integrations?calsent=" + quote(words[:500]), status_code=303)


@router.post("/cal-alerts/send-test")
def cal_alerts_send_test(admin: User = Depends(require_admin), db: Session = Depends(get_db)):
    """v4.305: the card's "Send a test message" - one line into each configured destination and the admin's own
    linked chats, so the ids and the bots are checked without waiting for a day with something due."""
    from ..services import cal_alerts

    try:
        db._th_test_admin = admin                     # the admin's own linked chats get the line too
        words = cal_alerts.test_words(cal_alerts.send_test(db, by=admin.display_name or admin.email or "an administrator"))
    except Exception as exc:  # noqa: BLE001
        words = f"Test failed: {type(exc).__name__}: {exc}"
    return RedirectResponse(url="/admin/integrations?calsent=" + quote(words[:500]), status_code=303)


def _ts_words(iso: str | None) -> str:
    """``2026-12-02 20:00 MYT`` from a UTC or MYT ISO stamp; ``-`` for none."""
    if not iso:
        return "-"
    try:
        d = _dt.datetime.fromisoformat(str(iso).replace("Z", "+00:00"))
        if d.tzinfo is None:
            d = d.replace(tzinfo=_dt.timezone.utc)
        return d.astimezone(_dt.timezone(_dt.timedelta(hours=8))).strftime("%Y-%m-%d %H:%M MYT")
    except ValueError:
        return str(iso)


@router.get("/cal-alerts/health", response_class=HTMLResponse)
def cal_alerts_health(user: User = Depends(require_moderator), db: Session = Depends(get_db)):
    """The Data Ingest card: the worker's state, the last 10 sends, the linked members (HTML fragment)."""
    from ..models import CalAlertSend
    from ..services import cal_alerts

    e = html_mod.escape
    st = cal_alerts.status() or {}
    on = cal_alerts.is_on()
    if st.get("off"):
        head, tone = "Worker switched off on this server (TST_CAL_ALERTS=0).", "text-slate-400"
    elif not on:
        head, tone = "Off - switch it on in Settings → Integration → Calendar alerts.", "text-slate-400"
    elif st.get("absent"):
        head, tone = "On - no worker state yet (it starts with the web app).", "text-slate-400"
    elif st.get("last_error"):
        head, tone = "On - the last run had an error: " + str(st.get("last_error")), "text-amber-300"
    else:
        head, tone = "On.", "text-emerald-300"
    lr = st.get("last_result") or {}
    parts = ['<div class="rounded-lg border border-slate-800 bg-slate-900/40 px-4 py-3 text-xs space-y-1">',
             f'<p class="{tone} font-medium">{e(head)}</p>',
             f'<p class="text-slate-400">Send time <b class="text-slate-200">{e(cal_alerts.send_time())} MYT</b>'
             f' · next {e(_ts_words(st.get("next_due")))} · last run {e(_ts_words(st.get("last_run")))}'
             + (f' · {e(cal_alerts.summary_words({**lr, "ran": True}))}' if lr else "") + '</p>',
             f'<p class="text-slate-500">Worker {"running" if st.get("running") else "not running"}'
             f' · last check {e(_ts_words(st.get("checked_at")))}</p></div>']
    try:
        rows = db.query(CalAlertSend).order_by(CalAlertSend.id.desc()).limit(10).all()
    except Exception:  # noqa: BLE001
        db.rollback()
        rows = []
    ids = {r.user_id for r in rows if r.user_id}
    names = {u.id: (u.display_name or u.email) for u in db.query(User).filter(User.id.in_(ids))} if ids else {}
    parts.append('<h3 class="mt-4 mb-1 text-sm font-semibold text-slate-200">Last sends</h3>')
    if rows:
        parts.append('<table class="w-full text-xs"><thead><tr class="text-left text-slate-500">'
                     '<th class="py-1 pr-3">Day</th><th class="pr-3">Digest</th><th class="pr-3">Channel</th>'
                     '<th class="pr-3">Status</th><th class="pr-3">At</th><th>Note</th></tr></thead><tbody>')
        for r in rows:
            who = "shared" if not r.user_id else names.get(r.user_id, f"member {r.user_id}")
            col = {"sent": "text-emerald-300", "error": "text-rose-300"}.get(r.status, "text-slate-400")
            at = _ts_words(r.sent_at.isoformat() if r.sent_at else None)
            parts.append(f'<tr class="border-t border-slate-800"><td class="py-1 pr-3">{e(r.day)}</td>'
                         f'<td class="pr-3">{e(r.scope)} · {e(who)}</td><td class="pr-3">{e(r.channel)}</td>'
                         f'<td class="pr-3 {col}">{e(r.status)}</td><td class="pr-3">{e(at)}</td>'
                         f'<td class="text-slate-500">{e(r.error or "")}</td></tr>')
        parts.append('</tbody></table>')
    else:
        parts.append('<p class="text-xs text-slate-500">Nothing sent yet.</p>')
    members = _cal_members(db)
    parts.append('<h3 class="mt-4 mb-1 text-sm font-semibold text-slate-200">Members</h3>')
    if members:
        parts.append('<ul class="text-xs space-y-0.5">')
        for m in members:
            parts.append(f'<li><b class="text-slate-200">{e(m["name"])}</b> · alerts to '
                         f'{e(", ".join(m["channels"]) or "nowhere")} · linked {e(", ".join(m["linked"]) or "-")}'
                         f' · {m["econ"]} release{"s" if m["econ"] != 1 else ""},'
                         f' {m["earn"]} ticker{"s" if m["earn"] != 1 else ""}</li>')
        parts.append('</ul>')
    else:
        parts.append('<p class="text-xs text-slate-500">No member has linked a chat or subscribed yet.</p>')
    return HTMLResponse("".join(parts))


def _get(db: Session, uid: int) -> User | None:
    return db.get(User, uid)


@router.post("/users")
def create_user(
    request: Request,
    email: str = Form(...),
    display_name: str = Form(""),
    password: str = Form(...),
    role: str = Form("member"),
    admin: User = Depends(require_admin),
    db: Session = Depends(get_db),
):
    """Password-mode account creation (approved immediately). No-op in google
    mode, where users self-arrive via OAuth and are approved instead."""
    if settings.is_google_auth:
        return RedirectResponse(url="/admin", status_code=303)
    email = email.strip().lower()
    if db.query(User).filter(User.email == email).first() is None:
        db.add(
            User(
                email=email,
                display_name=display_name or email,
                password_hash=hash_password(password),
                role=role if role in ROLES else ROLE_MEMBER,
                status=APPROVED,
                approved_at=_dt.datetime.now(_dt.timezone.utc),
            )
        )
        db.commit()
    return RedirectResponse(url="/admin", status_code=303)


@router.post("/users/{uid}/approve")
def approve_user(uid: int, admin: User = Depends(require_admin), db: Session = Depends(get_db)):
    u = _get(db, uid)
    if u and u.status != APPROVED:
        u.status = APPROVED
        u.approved_at = _dt.datetime.now(_dt.timezone.utc)
        db.commit()
    return RedirectResponse(url="/admin", status_code=303)


@router.post("/users/{uid}/disable")
def disable_user(uid: int, admin: User = Depends(require_admin), db: Session = Depends(get_db)):
    u = _get(db, uid)
    if u and u.id != admin.id:  # don't let an admin lock themselves out
        u.status = DISABLED
        db.commit()
    return RedirectResponse(url="/admin", status_code=303)


@router.post("/users/{uid}/role")
def set_role(
    uid: int,
    role: str = Form(...),
    admin: User = Depends(require_admin),
    db: Session = Depends(get_db),
):
    u = _get(db, uid)
    # validate role; don't let an admin change their own role (lockout guard)
    if u and u.id != admin.id and role in ROLES:
        u.role = role
        db.commit()
    return RedirectResponse(url="/admin", status_code=303)


@router.post("/users/{uid}/menus")
def set_menus(
    uid: int,
    keys: list[str] = Form(default=[]),    # checked menu keys (unchecked = absent)
    admin: User = Depends(require_admin),
    db: Session = Depends(get_db),
):
    """Set a user's per-page menu access (app/menus.py keys). An explicit empty list
    = no access; the granted subset hides everything else + blocks the URLs. Has no
    effect on admins/moderators (they always see all). Members only."""
    u = _get(db, uid)
    if u is not None:
        u.menu_access = [k for k in keys if k in ALL_KEYS]
        db.commit()
    return RedirectResponse(url="/admin", status_code=303)


# ---- swing-bot control plane (admin-only; NO execution in this process) ----

_ALLOWED_BOT_ACTIONS = {"enable", "disable", "arm", "disarm", "status"}


@router.post("/bot/{action}")
def bot_control(action: str, admin: User = Depends(require_admin)):
    if action not in _ALLOWED_BOT_ACTIONS:
        return {"ok": False, "detail": f"unknown action {action!r}"}
    # TODO Phase 6: relay an authenticated signal to the trusted-side swing
    # orchestrator (enable/disable -> state/enabled_<swing>.flag, arm/disarm
    # -> state/armed_<swing>.flag). This process MUST NOT hold broker creds
    # or open an IBKR session.
    return {
        "ok": False,
        "action": action,
        "detail": "control-plane stub -- execution plane is trusted-side and not wired yet",
    }
