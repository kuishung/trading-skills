"""v4.304 - My profile (CALENDAR_ALERTS_DESIGN.md §5): where a member's own calendar alerts go.

The user: "for each user it can select whether user want to have these sent to his telegram or discord by going
to its user profile page and then to link their telegram private profile". Telegram links with a six-digit code
sent to the bot in a private chat (the discussions poller matches it, ``discussions.route_telegram_update``);
Discord takes the member's user id. Plain forms, each answering a 303 back to /me with a flash.
"""
from __future__ import annotations

import re
import time
from pathlib import Path
from urllib.parse import quote

from fastapi import APIRouter, Depends, Form, Request
from fastapi.responses import HTMLResponse, JSONResponse, RedirectResponse
from fastapi.templating import Jinja2Templates
from sqlalchemy.orm import Session

from ..db import get_db
from ..models import User
from ..security import require_user
from ..services import discord, member_links, telegram

router = APIRouter(prefix="/me", tags=["me"])
templates = Jinja2Templates(directory=str(Path(__file__).resolve().parent.parent / "templates"))

_BOT = {"name": None, "at": 0.0}      # the bot's @username from getMe, kept 10 minutes


def _bot_name() -> str | None:
    """The Telegram bot's username, or None when the bot is not set up / getMe fails (soft)."""
    if _BOT["name"] and time.time() - _BOT["at"] < 600:
        return _BOT["name"]
    try:
        if not telegram.configured():
            return None
        res = telegram._api("getMe", {}) or {}
        name = ((res.get("result") or {}) if isinstance(res, dict) else {}).get("username")
        if name:
            _BOT.update(name=str(name), at=time.time())
        return name or None
    except Exception:  # noqa: BLE001
        return None


def _back(ok: str | None = None, err: str | None = None) -> RedirectResponse:
    q = ("?ok=" + quote(ok)) if ok else (("?err=" + quote(err)) if err else "")
    return RedirectResponse("/me" + q, status_code=303)


def _counts(db: Session, user: User) -> dict | None:
    try:                                # cal_subs is built alongside; the page works without it
        from ..services import cal_subs
        return cal_subs.counts(db, user)
    except Exception:  # noqa: BLE001
        return None


@router.get("", response_class=HTMLResponse)
def me_page(request: Request, user: User = Depends(require_user), db: Session = Depends(get_db)):
    links = member_links.read(user)
    ctx = {"user": user, "links": links, "code": member_links.pending_for(user.id),
           "bot": _bot_name(), "tg_ready": telegram.configured(), "counts": _counts(db, user),
           "ok": request.query_params.get("ok"), "err": request.query_params.get("err")}
    return templates.TemplateResponse(request, "me.html", ctx)


@router.get("/link-status")
def link_status(user: User = Depends(require_user), db: Session = Depends(get_db)):
    db.refresh(user)                    # the poller links in another session
    a = member_links.read(user)
    return JSONResponse({"linked": bool(a["telegram_chat_id"]),
                         "name": a["telegram_name"] or a["telegram_chat_id"]})


@router.post("/telegram/code")
def telegram_code(user: User = Depends(require_user)):
    member_links.new_code(user.id)
    return _back(ok="Your code is ready - send it to the bot in a private chat.")


@router.post("/telegram/test")
def telegram_test(user: User = Depends(require_user)):
    chat = member_links.read(user)["telegram_chat_id"]
    if not chat:
        return _back(err="Telegram is not linked yet.")
    ok, why = telegram.send("TradeHunter test - your calendar alerts will come here.", chat_id=chat)
    return _back(ok="Test sent to your Telegram.") if ok else _back(err="Telegram did not take it: %s" % why)


@router.post("/telegram/unlink")
def telegram_unlink(user: User = Depends(require_user), db: Session = Depends(get_db)):
    chans = [c for c in member_links.read(user)["channels"] if c != "telegram"]
    member_links.write(db, user, telegram_chat_id=None, telegram_name=None, channels=chans)
    return _back(ok="Telegram unlinked.")


@router.post("/discord")
def discord_save(user: User = Depends(require_user), db: Session = Depends(get_db), discord_user_id: str = Form("")):
    uid = (discord_user_id or "").strip()
    if not re.fullmatch(r"\d{5,25}", uid):
        return _back(err="A Discord user id is digits only (Developer Mode -> right-click your name -> Copy User ID).")
    member_links.write(db, user, discord_user_id=uid)
    return _back(ok="Discord user id saved. Press \"Send me a test\" to check the bot can reach you.")


@router.post("/discord/test")
def discord_test(user: User = Depends(require_user)):
    uid = member_links.read(user)["discord_user_id"]
    if not uid:
        return _back(err="Save your Discord user id first.")
    ok, why = discord.send_dm(uid, "TradeHunter test - your calendar alerts will come here.")
    return _back(ok="Test sent to your Discord DMs.") if ok else _back(err="Discord did not take it: %s" % why)


@router.post("/discord/unlink")
def discord_unlink(user: User = Depends(require_user), db: Session = Depends(get_db)):
    chans = [c for c in member_links.read(user)["channels"] if c != "discord"]
    member_links.write(db, user, discord_user_id=None, channels=chans)
    return _back(ok="Discord unlinked.")


@router.post("/channels")
async def channels(request: Request, user: User = Depends(require_user), db: Session = Depends(get_db)):
    form = await request.form()
    picked = [c for c in form.getlist("channels") if c in member_links.CHANNELS]
    a = member_links.read(user)
    linked = {"telegram": bool(a["telegram_chat_id"]), "discord": bool(a["discord_user_id"])}
    keep = [c for c in picked if linked[c]]
    member_links.write(db, user, channels=keep)
    dropped = [c for c in picked if not linked[c]]
    if dropped:
        return _back(err="Link %s first - it was not ticked." % " and ".join(c.capitalize() for c in dropped))
    return _back(ok=("Alerts go to: %s." % ", ".join(c.capitalize() for c in keep)) if keep
                 else "Your own alerts are off.")
