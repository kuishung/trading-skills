"""Agent status page — liveness + cron self-report from the Nous Hermes agent.

The agent is **outbound-only**: it polls us (/api/refresh-queue, /api/due-filters)
and pushes MATP; the dashboard never reaches into the Linux box. So this page
just shows whatever the agent last POSTed to /api/agent/heartbeat — its version,
the literal crontab it's running, and how long ago it checked in. That answers
"what cron is Nous Hermes running?" without any inbound access. Visible to any
approved member (read-only) — they can watch the agent + its running MATP task.
"""
from __future__ import annotations

import datetime as _dt
from pathlib import Path

from fastapi import APIRouter, Depends, Request
from fastapi.responses import HTMLResponse
from fastapi.templating import Jinja2Templates
from sqlalchemy.orm import Session

from ..db import get_db
from ..models import AgentHeartbeat, MATPRefreshRequest, User
from ..security import require_moderator, require_user

router = APIRouter(prefix="/agent", tags=["agent"])
templates = Jinja2Templates(
    directory=str(Path(__file__).resolve().parent.parent / "templates")
)

# The agent polls ~every 10 min; allow a couple of missed beats before "stale".
STALE_AFTER = _dt.timedelta(minutes=25)

# MATP refresh-request states that mean "the agent hasn't finished this yet".
_OPEN_STATES = ("pending", "running")

# Root-disk usage at which we call the box degraded. The 2026-08-06 outage began
# with the disk at 100%, and the cleanup that freed it deleted uv's managed
# Python out from under the agent's venv — so disk pressure IS an agent risk,
# not just a housekeeping note.
DISK_WARN_PCT = 90
# v4.285 (2026-12-01, the MATP queue sat 20 hours on DeepSeek's "Insufficient Balance"): the model credit the
# heartbeat reports - below CREDIT_LOW it is amber, at or under CREDIT_OUT (or the provider says not available)
# it is red and the verdict is degraded. In the provider's own currency (DeepSeek bills in CNY).
CREDIT_LOW = 20.0
CREDIT_OUT = 0.5
JOB_ERROR_FRESH = _dt.timedelta(hours=2)
_CURRENCY_SIGNS = {"CNY": "\u00a5", "RMB": "\u00a5", "USD": "$", "EUR": "\u20ac", "GBP": "\u00a3", "MYR": "RM"}


def credit_view(health: dict | None) -> dict | None:
    """The model credit for the pill and the Agent page: ``{provider, level (ok | low | out | unknown),
    text ("¥12.30"), balance, currency, sign, available, error, checked_at, reason}``; None when the
    heartbeat carries no credit object (an older heartbeat.sh)."""
    c = (health or {}).get("credit") if isinstance(health, dict) else None
    if not isinstance(c, dict):
        return None
    prov = str(c.get("provider") or "model provider")
    cur = str(c.get("currency") or "").upper()
    sign = _CURRENCY_SIGNS.get(cur, (cur + " ") if cur else "")
    bal = c.get("balance")
    try:
        bal = float(bal) if bal is not None else None
    except (TypeError, ValueError):
        bal = None
    out = {"provider": prov, "currency": cur, "sign": sign, "balance": bal, "available": c.get("available"),
           "error": c.get("error"), "checked_at": c.get("checked_at"), "reason": None}
    if not c.get("ok") or bal is None:
        out.update(level="unknown", text="credit ?",
                   reason="%s credit unknown: %s" % (prov, c.get("error") or "not reported"))
        return out
    text = "%s%.2f" % (sign, bal)
    if c.get("available") is False or bal <= CREDIT_OUT:
        out.update(level="out", text=text, reason="%s credit EXHAUSTED (%s) - every model call fails until it is topped up" % (prov, text))
    elif bal < CREDIT_LOW:
        out.update(level="low", text=text, reason="%s credit low (%s) - top up before it runs out" % (prov, text))
    else:
        out.update(level="ok", text=text)
    return out


def job_error_view(health: dict | None, now: _dt.datetime | None = None) -> dict | None:
    """The newest failed cron job the heartbeat reported, when it is fresh (``JOB_ERROR_FRESH``):
    ``{at, job, error, text, stale}``; None otherwise. ``stale`` (v4.290) is True when the error is
    the provider's "Insufficient Balance" but the same heartbeat reports the credit as fine: the
    credit was topped up after that poll (the heartbeat reads the log and the balance together, so
    the balance is always the newer fact) - a calm note, not a fault; the next poll runs on it."""
    e = (health or {}).get("last_job_error") if isinstance(health, dict) else None
    if not isinstance(e, dict) or not e.get("error"):
        return None
    at = str(e.get("at") or "")
    if now is not None and at:
        try:
            t = _dt.datetime.fromisoformat(at.replace(" ", "T"))
            # the agent's log time is its local clock (UTC+8 on the LAN box): allow that offset
            if now.replace(tzinfo=None) - t > JOB_ERROR_FRESH + _dt.timedelta(hours=8):
                return None
        except ValueError:
            pass
    err = str(e.get("error"))[:200]
    short = err
    hm = at[11:16] if len(at) >= 16 else at
    balance_err = "Insufficient Balance" in err or "insufficient_balance" in err
    if balance_err:
        cv = credit_view(health)
        if cv and cv["level"] == "ok":
            return {"at": at, "job": str(e.get("job") or "")[:80], "error": err, "stale": True,
                    "text": "the poll at %s failed on credit (HTTP 402 Insufficient Balance) - topped up since "
                            "(%s credit %s); the next poll runs on it" % (hm, cv["provider"], cv["text"])}
        short = "HTTP 402 Insufficient Balance - the model provider's credit is exhausted"
    return {"at": at, "job": str(e.get("job") or "")[:80], "error": err, "stale": False,
            "text": "the agent's last poll failed at %s: %s" % (hm, short)}


def agent_fault(db: Session) -> str | None:
    """v4.285: one sentence for the MATP run cards when a queued run stalls: why the agent is not working
    (the credit exhausted, the last poll's error, the agent unable to run), or None when nothing is known."""
    r = db.query(AgentHeartbeat).filter(AgentHeartbeat.agent == "nous_hermes").first()
    if r is None or not isinstance(r.health, dict):
        return None
    cv = credit_view(r.health)
    if cv and cv["level"] == "out":
        return cv["reason"]
    je = job_error_view(r.health, _dt.datetime.now(_dt.timezone.utc))
    if je:
        return je["text"]
    if cv and cv["level"] == "low":
        return cv["reason"]
    if r.health.get("agent_ok") is False:
        return "`hermes` cannot run on the agent box: " + (r.health.get("agent_error") or "unknown error")
    return None


def health_view(health: dict | None, online: bool) -> dict:
    """Turn a reported health object into a display verdict.

    Three states, and the distinction matters:
      ok        - beat is live AND the agent was measured able to run
      degraded  - beat is live but something is measurably wrong (agent can't
                  run, gateway not active, disk over the line)
      unknown   - beat is live but the agent is on an older heartbeat.sh that
                  reports no health. We deliberately do NOT show this as healthy:
                  that exact false-green hid a ten-day outage. It resolves as
                  soon as the new heartbeat.sh is deployed.
    """
    if not online:
        return {"state": "offline", "reasons": [], "reported": bool(health)}
    if not health:
        return {
            "state": "unknown",
            "reasons": ["health not reported — agent is on an older heartbeat.sh"],
            "reported": False,
        }
    reasons = []
    if health.get("agent_ok") is False:
        reasons.append("`hermes` cannot run: " + (health.get("agent_error") or "unknown error"))
    gw = (health.get("gateway") or "").strip()
    # "unknown" means the probe could not MEASURE the unit (e.g. no user bus in
    # a cron session), which is not evidence of a fault — treating it as one
    # would light the pill amber forever and train everyone to ignore it.
    if gw and gw not in ("active", "unknown"):
        # "activating" is the crash-loop signature — systemd restarting forever.
        reasons.append(
            f"gateway {gw}" + (" (crash-looping)" if gw == "activating" else "")
        )
    pct = health.get("disk_pct")
    if isinstance(pct, int) and pct >= DISK_WARN_PCT:
        reasons.append(f"disk {pct}% full")
    # v4.285: the model credit (out = degraded, low = degraded too: it will be out by the next session) and a
    # fresh failed cron job - a healthy box whose polls all die is not a healthy agent
    cv = credit_view(health)
    if cv and cv["reason"] and cv["level"] in ("out", "low"):
        reasons.append(cv["reason"])
    je = job_error_view(health, _dt.datetime.now(_dt.timezone.utc))
    if je and not je.get("stale"):                   # v4.290: a 402 from before a visible top-up is history
        reasons.append(je["text"])
    return {
        "state": "degraded" if reasons else "ok",
        "reasons": reasons,
        "reported": True,
    }


def _fmt_ago(ts: _dt.datetime | None, now: _dt.datetime) -> str:
    if ts is None:
        return "never"
    if ts.tzinfo is None:
        ts = ts.replace(tzinfo=_dt.timezone.utc)
    secs = (now - ts).total_seconds()
    if secs < 60:
        return "just now"
    mins = int(secs // 60)
    if mins < 60:
        return f"{mins} min ago"
    hrs = mins // 60
    if hrs < 24:
        return f"{hrs}h {mins % 60}m ago"
    days = hrs // 24
    return f"{days}d {hrs % 24}h ago"


@router.get("", response_class=HTMLResponse)
def agent_status(
    request: Request,
    user: User = Depends(require_user),
    db: Session = Depends(get_db),
):
    now = _dt.datetime.now(_dt.timezone.utc)
    rows = db.query(AgentHeartbeat).order_by(AgentHeartbeat.agent).all()
    agents = []
    for r in rows:
        recv = r.received_at
        if recv is not None and recv.tzinfo is None:
            recv = recv.replace(tzinfo=_dt.timezone.utc)
        online = recv is not None and (now - recv) <= STALE_AFTER
        # structured jobs (full prompt per cron) when the agent sent them;
        # else fall back to the raw `hermes cron list` text lines.
        jobs = r.cron_jobs if isinstance(r.cron_jobs, list) else []
        cron_lines = [
            ln for ln in (r.crons or "").splitlines()
            if ln.strip() and not ln.strip().startswith("#")
        ]
        h = r.health if isinstance(r.health, dict) else None
        agents.append({
            "agent": r.agent,
            "version": r.version,
            "host": r.host,
            "online": online,
            "seen_ago": _fmt_ago(recv, now),
            "jobs": jobs,
            "cron_lines": cron_lines,
            "health": h,
            "verdict": health_view(h, online),
            "credit": credit_view(h),                       # v4.285
            "job_error": job_error_view(h, now),
        })
    return templates.TemplateResponse(
        request, "agent.html", {"user": user, "agents": agents}
    )


def _pill_context(db: Session) -> dict:
    """The nav pill's figures (v4.299: shared with the dropdown, /agent/menu): the beat, online, the status words,
    whether a MATP run is live, the poll cadence, the health verdict and the model credit."""
    now = _dt.datetime.now(_dt.timezone.utc)
    r = (
        db.query(AgentHeartbeat).filter(AgentHeartbeat.agent == "nous_hermes").first()
        or db.query(AgentHeartbeat).order_by(AgentHeartbeat.received_at.desc()).first()
    )
    recv = r.received_at if r else None
    if recv is not None and recv.tzinfo is None:
        recv = recv.replace(tzinfo=_dt.timezone.utc)
    online = recv is not None and (now - recv) <= STALE_AFTER
    verdict = health_view(
        r.health if (r is not None and isinstance(r.health, dict)) else None, online
    )
    if r is None:
        status_text = "no heartbeat yet"
    else:
        status_text = ("online" if online else "stale") + " · " + _fmt_ago(recv, now)
        # A live beat is NOT the same as a working agent — say which.
        if verdict["state"] == "degraded":
            status_text += " · DEGRADED: " + "; ".join(verdict["reasons"])
        elif verdict["state"] == "unknown":
            status_text += " · health not reported"
    # Does the agent have a LIVE MATP run (queued OR running, not stale)? The
    # pill blinks while this is true. We deliberately include 'pending' — not
    # just 'running' — because the agent's running-status report can lag or fail
    # (it goes through the terminal-tool approval gate), so a requested refresh
    # should blink as soon as it's queued and stop when it finishes or goes
    # stale. Reuses _active_run_items' staleness so a stuck run stops blinking.
    working = any(not it["stale"] for it in _active_run_items(db))
    # ALSO blink when SCHEDULED MATP work is outstanding. "Recalculate all" (and
    # the ordinary schedule) marks filters DUE rather than creating refresh
    # requests, so the check above sees nothing and the pill sat still while the
    # agent had a whole queue to work through — the user reported exactly that.
    # Soft-fail: a Finviz resolve hiccup must never break the nav pill.
    try:
        from ..services.matp_queue import progress as _queue_progress

        if _queue_progress(db)["active"]:
            working = True
    except Exception:  # noqa: BLE001
        pass
    # Poll faster while working so the blink starts/stops promptly; calm idle.
    poll_in = 5 if working else 15
    # v4.285 (user: "can tradehunter has a indicator next to nous hermes to show the credit?"): the model
    # credit beside the name, from the heartbeat; None (no badge) while the agent is on an older heartbeat.sh
    credit = credit_view(r.health if (r is not None and isinstance(r.health, dict)) else None) if online else None
    return {
        "has_beat": r is not None, "online": online, "status_text": status_text,
        "working": working, "poll_in": poll_in, "verdict": verdict, "credit": credit,
    }


@router.get("/pill", response_class=HTMLResponse)
def agent_pill(
    request: Request,
    user: User = Depends(require_user),
    db: Session = Depends(get_db),
):
    """Tiny nav-bar pill fragment: Nous Hermes liveness dot + label, HTMX-polled
    on every page. Since v4.299 it is the summary of the Nous Hermes dropdown."""
    return templates.TemplateResponse(request, "_agent_pill.html", _pill_context(db))


def _menu(request: Request, user: User, db: Session):
    ctx = _pill_context(db)
    ctx.update(_active_context(db))
    ctx["user"] = user
    return templates.TemplateResponse(request, "_agent_menu.html", ctx)


@router.get("/menu", response_class=HTMLResponse)
def agent_menu(
    request: Request,
    user: User = Depends(require_user),
    db: Session = Depends(get_db),
):
    """v4.299: the Nous Hermes dropdown's body - the status line, the model credit and the jobs in the queue
    (pending / running MATP refresh requests) with retry / delete for moderators. Loaded when the dropdown opens
    and every 8 s while it is open (the trigger is on the panel in base.html)."""
    return _menu(request, user, db)


@router.post("/runs/{rid}/retry", response_class=HTMLResponse)
def agent_run_retry(
    rid: int,
    request: Request,
    user: User = Depends(require_moderator),
    db: Session = Depends(get_db),
):
    """v4.299: the dropdown's retry - the same re-queue as the Watchlist's (routes/matp.retry_run)."""
    from ..services.matp_queue import requeue  # noqa: PLC0415

    r = db.get(MATPRefreshRequest, rid)
    if r is not None and r.status in _OPEN_STATES:
        requeue(r, _dt.datetime.now(_dt.timezone.utc), "re-queued by " + (user.display_name or user.email or "a moderator"))
        r.requeues = 0
        db.commit()
    return _menu(request, user, db)


@router.post("/runs/{rid}/delete", response_class=HTMLResponse)
def agent_run_delete(
    rid: int,
    request: Request,
    user: User = Depends(require_moderator),
    db: Session = Depends(get_db),
):
    """v4.299 (user: "I also need to be able to delete jobs in the queue"): a moderator removes an open request
    outright - the agent's next poll no longer sees it, and a status it still posts for the id answers 404."""
    r = db.get(MATPRefreshRequest, rid)
    if r is not None and r.status in _OPEN_STATES:
        db.delete(r)
        db.commit()
    return _menu(request, user, db)


# ---------------------------------------------------------------------------
# Live "working now" panel — what the agent is processing right now, with a
# moving progress bar. The agent reports progress via
# POST /api/refresh-queue/{id}/status (progress_done/progress_total); this just
# renders the latest snapshot and self-polls so the bar animates.
# ---------------------------------------------------------------------------
def _active_run_items(db: Session):
    """Active MATP refresh requests (pending/running), newest first — each with
    a progress %, a display label, and a staleness flag, so the /agent page can
    show a live bar of what the agent is working on."""
    runs = (
        db.query(MATPRefreshRequest)
        .filter(MATPRefreshRequest.status.in_(_OPEN_STATES))
        .order_by(MATPRefreshRequest.created_at.desc())
        .all()
    )
    now = _dt.datetime.now(_dt.timezone.utc)

    def _mins(ts):
        if ts is None:
            return None
        if ts.tzinfo is None:
            ts = ts.replace(tzinfo=_dt.timezone.utc)
        return max(0, int((now - ts).total_seconds() // 60))

    items = []
    for r in runs:
        total = r.progress_total or 0
        done = r.progress_done or 0
        pct = max(0, min(100, int(round(done * 100 / total)))) if total else None
        waited = _mins(r.created_at)
        ran = _mins(r.claimed_at)
        idle = _mins(r.progress_at or r.claimed_at)      # v4.291: since the agent's last status post
        # 'pending' too long, or 'running' with no word from the agent for a while = stuck.
        stale = (
            (r.status == "pending" and waited is not None and waited >= 15)
            or (r.status == "running" and idle is not None and idle >= 8)
        )
        label = (
            (r.filter.description if r.filter else "filter #%s" % r.filter_id)
            if r.scope == "filter"
            else (r.symbol or "?")
        )
        items.append(
            {"r": r, "pct": pct, "label": label, "waited": waited, "ran": ran, "idle": idle, "stale": stale}
        )
    return items


def _active_context(db: Session) -> dict:
    """Context for the live fragment, with an adaptive self-poll cadence:
      - a run actively *running* → 4s, so the progress bar visibly moves
      - a fresh *pending* run     → 8s, waiting for the agent to claim it
      - nothing running           → 15s idle heartbeat, so a newly-queued run
        still appears without a manual page reload (the user's ask: the panel
        must refresh periodically, never go fully silent)."""
    items = _active_run_items(db)
    running_live = any(it["r"].status == "running" and not it["stale"] for it in items)
    pending_live = any(it["r"].status == "pending" and not it["stale"] for it in items)
    poll_in = 4 if running_live else (8 if pending_live else 15)
    # v4.285: a stalled run says WHY when the heartbeat knows (the credit, the last poll's error)
    fault = agent_fault(db) if any(it["stale"] for it in items) else None
    return {"items": items, "poll_in": poll_in, "agent_fault": fault}


@router.get("/active", response_class=HTMLResponse)
def agent_active(
    request: Request,
    user: User = Depends(require_user),
    db: Session = Depends(get_db),
):
    """HTMX fragment: the agent's live 'working now' panel — active MATP runs
    with a moving progress bar. Self-polls (see _active_context) so the bar
    animates as the agent reports progress and a newly-queued run shows up
    without reloading the page."""
    ctx = _active_context(db)
    ctx["user"] = user
    return templates.TemplateResponse(request, "_agent_runs.html", ctx)
