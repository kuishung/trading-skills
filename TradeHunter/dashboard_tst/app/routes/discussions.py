"""Discussions (v4.275, DISCUSSIONS_DESIGN.md): the page that lists every discussion, opens one by hand
(moderators), and shows a discussion's contributions from Discord, Telegram and the app merged in time
order, with a composer that mirrors into the chats. The structure the user asked for first; which
subjects open a discussion automatically is left to decide (design §6).

  GET  /discussions?kind=&status=&id=   the page (list left, the picked discussion right)
  GET  /discussions/{id}/chat           the chat strip fragment (self-polls)
  POST /discussions/new                 moderators: kind, ref, title, body, which chats
  POST /discussions/{id}/post           a member's post (stored, mirrored)
  POST /discussions/{id}/close|reopen   moderators
  POST /discussions/{id}/sync           moderators: re-read the Discord thread now
  GET  /discussions/health              the Data Ingest card (the sync's state)
"""
from __future__ import annotations

from pathlib import Path

from fastapi import APIRouter, BackgroundTasks, Depends, Form, Request
from fastapi.responses import FileResponse, HTMLResponse, JSONResponse, RedirectResponse
from fastapi.templating import Jinja2Templates
from sqlalchemy.orm import Session

from ..db import get_db
from ..models import DISCUSSION_KINDS, Discussion, OptionStudy, User
from ..security import require_admin, require_moderator, require_user
from ..services import discord, discussions, telegram
from ..services import discussion_sync as sync_svc      # the route below is named discussion_sync
from ..services import option_studies as option_studies_svc

router = APIRouter(prefix="/discussions", tags=["discussions"])
templates = Jinja2Templates(directory=str(Path(__file__).resolve().parent.parent / "templates"))

STATUSES = ("open", "closed", "all")


def _chat_ctx(db: Session, user: User, d: Discussion | None, *, fresh: bool = True) -> dict:
    """The chat strip's context. v4.303: ``fresh`` no longer reads Discord INLINE (every click waited on that
    round trip); it asks for a background re-read (``discussions.poke_sync``) and answers from what is stored -
    the next 4-second poll shows what the re-read found."""
    msgs: list[dict] = []
    if d is not None:
        if fresh:
            discussions.poke_sync(d)
        msgs = discussions.messages(db, d, me=user)
    return {"user": user, "d": d, "messages": msgs,
            "links": discussions.links(d) if d else {}, "kind_labels": discussions.KIND_LABELS,
            "subject_url": discussions.subject_url(d.kind, d.ref) if d else None,
            "can_moderate": bool(getattr(user, "can_moderate", False)),
            "me": {"id": user.id, "name": discussions._name(user)}}                        # v4.288


def _bg(background: BackgroundTasks | None):
    """v4.303: the scheduler a post's mirror runs on - FastAPI's background tasks once the sync thread runs in
    this process (the mirror then has its own session), else None = mirrored inline, as before."""
    return background.add_task if (background is not None and sync_svc.is_running()) else None


def _me(user: User) -> dict:
    return {"id": user.id, "name": discussions._name(user)}


@router.get("", response_class=HTMLResponse)
def discussions_home(request: Request, kind: str = "", status: str = "open", id: int | None = None,
                     user: User = Depends(require_user), db: Session = Depends(get_db)):
    kind = kind if kind in DISCUSSION_KINDS else ""
    status = status if status in STATUSES else "open"
    q = db.query(Discussion)
    if kind:
        q = q.filter(Discussion.kind == kind)
    if status != "all":
        q = q.filter(Discussion.status == status)
    rows = q.order_by(Discussion.last_activity_at.desc().nullslast(), Discussion.id.desc()).limit(200).all()
    lasts = discussions.last_messages(db, rows)        # v4.303: one query for every preview, not one per row
    for r in rows:                                     # v4.288: the chat list's preview (the newest message)
        last = lasts.get(r.id)
        r.last_text = (last.text if last else "") or ""
        r.last_author = (last.author_name if last else "") or ""
        r.last_id = last.id if last else 0
        r.last_me = bool(last and last.user_id == user.id)      # my own last message is never "unread"
        r.last_at_iso = (last.posted_at.strftime("%Y-%m-%dT%H:%M:%SZ") if last and last.posted_at else "")
    sel = db.get(Discussion, id) if id else (rows[0] if rows else None)
    ctx = {
        "user": user, "rows": rows, "sel": sel, "kind": kind, "status": status,
        "setup_chart_url": _setup_chart_url(db, sel),
        "kinds": [(k, discussions.KIND_LABELS[k]) for k in DISCUSSION_KINDS], "kind_labels": discussions.KIND_LABELS,
        "statuses": STATUSES, "links_of": discussions.links, "subject_url_of": discussions.subject_url,
        "discord_ready": discord.bot_configured(), "telegram_ready": bool(telegram.configured() and telegram.group_id()),
        "telegram_token": telegram.configured(), "relay_on": discussions.relay_on(),      # v4.278
        "chat": _chat_ctx(db, user, sel),
    }
    return templates.TemplateResponse(request, "discussions.html", ctx)


def _setup_chart_url(db: Session, sel: Discussion | None) -> str | None:
    """v4.302: an option-setup discussion gets a "Chart" button - the setup's chart in its own window."""
    if sel is not None and sel.kind == "option" and (sel.ref or "").isdigit():
        study = db.get(OptionStudy, int(sel.ref))
        if study is not None:
            return option_studies_svc.chart_url(study)
    return None


@router.get("/{did}/pane", response_class=HTMLResponse)
def discussion_pane(did: int, request: Request, kind: str = "", status: str = "open",
                    user: User = Depends(require_user), db: Session = Depends(get_db)):
    """v4.303 (user: "just like normal chat page"): the right-hand pane - the header, its menu and the chat window
    - for ONE discussion, swapped in by HTMX when a thread is picked in the list; the page no longer reloads."""
    d = db.get(Discussion, did)
    kind = kind if kind in DISCUSSION_KINDS else ""
    status = status if status in STATUSES else "open"
    ctx = {"user": user, "sel": d, "kind": kind, "status": status, "setup_chart_url": _setup_chart_url(db, d),
           "kind_labels": discussions.KIND_LABELS, "subject_url_of": discussions.subject_url,
           "chat": _chat_ctx(db, user, d)}
    return templates.TemplateResponse(request, "_discussion_pane.html", ctx)


@router.get("/{did}/chat", response_class=HTMLResponse)
def discussion_chat(did: int, request: Request, user: User = Depends(require_user), db: Session = Depends(get_db)):
    d = db.get(Discussion, did)
    return templates.TemplateResponse(request, "_discussion_chat.html", _chat_ctx(db, user, d))


@router.get("/{did}/messages")
def discussion_messages(did: int, after: int = 0, user: User = Depends(require_user), db: Session = Depends(get_db)):
    """v4.288 (user: "telegram-web style windows for discussion including its function"): the chat window's
    feed - every message oldest first, or with ``after=<id>`` only the ones past it (the 4-second poll). A
    Discord thread is re-read first when it is over 10 s old (as the strip did)."""
    d = db.get(Discussion, did)
    if d is None:
        return JSONResponse({"ok": False, "error": "no such discussion"}, status_code=404)
    discussions.poke_sync(d)                           # v4.303: the Discord re-read in the background, when due
    msgs = discussions.messages(db, d, me=user, after=after or None)
    last_id = msgs[-1]["id"] if msgs else (after or 0)
    if not msgs and not after:
        last_id = 0
    return JSONResponse({"ok": True, "did": d.id, "status": d.status, "title": d.title, "me": _me(user),
                         "messages": msgs, "last_id": last_id, "n": len(msgs)})


@router.get("/media/{name}")
def discussion_media(name: str, user: User = Depends(require_user)):
    """v4.288: a photo a member posted in Telegram or Discord, kept under state/discussion_media/."""
    p = discussions.media_path(name)
    if p is None or not p.is_file():
        return JSONResponse({"ok": False, "error": "no such photo"}, status_code=404)
    return FileResponse(str(p))


@router.post("/new")
def discussion_new(request: Request, kind: str = Form("topic"), ref: str = Form(""), title: str = Form(...),
                   body: str = Form(""), ch_discord: str = Form(""), ch_telegram: str = Form(""),
                   user: User = Depends(require_moderator), db: Session = Depends(get_db)):
    kind = kind if kind in DISCUSSION_KINDS else "topic"
    channels = tuple(c for c, on in (("discord", ch_discord), ("telegram", ch_telegram)) if on)
    d = discussions.open_discussion(db, kind=kind, ref=ref, title=title, body=body, user=user, channels=channels)
    return RedirectResponse(f"/discussions?id={d.id}&status=all", status_code=303)


@router.post("/{did}/post", response_class=HTMLResponse)
async def discussion_post(did: int, request: Request, background: BackgroundTasks,
                          user: User = Depends(require_user), db: Session = Depends(get_db)):
    """A post from the web app. v4.288: a JSON body ``{body, reply_to}`` answers JSON ``{ok, message}`` (the chat
    window); the form body (``body=``) keeps answering the fragment (HTMX) or a redirect, as before."""
    d = db.get(Discussion, did)
    ctype = (request.headers.get("content-type") or "").lower()
    if "application/json" in ctype:
        try:
            data = await request.json()
        except Exception:  # noqa: BLE001
            return JSONResponse({"ok": False, "error": "bad JSON"}, status_code=400)
        if d is None:
            return JSONResponse({"ok": False, "error": "no such discussion"}, status_code=404)
        if d.status != "open":
            return JSONResponse({"ok": False, "error": "this discussion is closed"}, status_code=409)
        try:
            reply_to = int(data.get("reply_to") or 0) or None
        except (TypeError, ValueError):
            reply_to = None
        c = discussions.post(db, d, str(data.get("body") or ""), user, reply_to=reply_to,
                             background=_bg(background))
        if c is None:
            return JSONResponse({"ok": False, "error": "nothing to send"}, status_code=400)
        rows = db.query(discussions.Contribution).filter(discussions.Contribution.discussion_id == d.id).all()
        return JSONResponse({"ok": True, "message": discussions.message_dict(c, my_id=user.id, by_ext=discussions._by_ext(rows))})
    form = await request.form()
    body = str(form.get("body") or "")
    if d is not None and d.status == "open":
        discussions.post(db, d, body, user, background=_bg(background))
    if request.headers.get("HX-Request"):
        return templates.TemplateResponse(request, "_discussion_chat.html", _chat_ctx(db, user, d, fresh=False))
    return RedirectResponse(f"/discussions?id={did}", status_code=303)


@router.post("/{did}/close")
def discussion_close(did: int, user: User = Depends(require_moderator), db: Session = Depends(get_db)):
    d = db.get(Discussion, did)
    if d is not None:
        discussions.close(db, d)
    return RedirectResponse(f"/discussions?id={did}&status=all", status_code=303)


@router.post("/{did}/reopen")
def discussion_reopen(did: int, user: User = Depends(require_moderator), db: Session = Depends(get_db)):
    d = db.get(Discussion, did)
    if d is not None:
        discussions.reopen(db, d)
    return RedirectResponse(f"/discussions?id={did}", status_code=303)


@router.post("/{did}/delete")
def discussion_delete(did: int, user: User = Depends(require_admin), db: Session = Depends(get_db)):
    """v4.302 (user: "admin can delete a thread"): administrators only. The discussion, its messages and photos go;
    the Discord thread and the Telegram topic are deleted too when the bots can (soft-fail)."""
    d = db.get(Discussion, did)
    if d is not None:
        discussions.delete(db, d)
    return RedirectResponse("/discussions?status=all", status_code=303)


@router.post("/{did}/sync", response_class=HTMLResponse)
def discussion_sync(did: int, request: Request, user: User = Depends(require_moderator), db: Session = Depends(get_db)):
    d = db.get(Discussion, did)
    if d is not None:
        try:
            discussions.sync_discord(db, d)
        except Exception:  # noqa: BLE001
            pass
    return templates.TemplateResponse(request, "_discussion_chat.html", _chat_ctx(db, user, d, fresh=False))


@router.get("/health", response_class=HTMLResponse)
def discussions_health(request: Request, user: User = Depends(require_user), db: Session = Depends(get_db)):
    """The Data Ingest card: the sync thread's state (Telegram poll, Discord passes, groups seen)."""
    from ..services import discussion_sync

    st = discussion_sync.status()
    n_open = db.query(Discussion).filter(Discussion.status == "open").count()
    return templates.TemplateResponse(request, "_discussions_health.html",
                                      {"user": user, "st": st, "n_open": n_open,
                                       "telegram_token": telegram.configured(), "telegram_group": telegram.group_id(),
                                       "discord_bot": discord.bot_configured(), "relay_on": discussions.relay_on()})
