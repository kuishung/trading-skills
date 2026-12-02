"""Discussions (v4.275, DISCUSSIONS_DESIGN.md): one thread per subject on Discord and / or Telegram,
the members' contributions read back and kept.

The user (2026-11-26): *"we moderator put up a topic or study in the chat either discord or telegram,
there will be a thread created for that topic or studies and user can contribute in the thread which
can be read in tradehunter"* - and: build the STRUCTURE first; which subjects open a discussion, and
when, is not decided. So this module knows nothing about studies, curated calls, macro topics or
companies beyond a ``(kind, ref)`` key and a link; whatever decides to open a discussion calls
:func:`open_discussion`, and every page that owns a subject can show its thread with
:func:`for_subject` + :func:`messages`.

Channels: Discord = a thread in the configured channel (the bot; the study threads' mechanism);
Telegram = a forum TOPIC in the group saved as ``telegram_group_id`` (Topics on, the bot an admin).
A channel that cannot be opened is recorded in words in ``channel_errors`` and never blocks the other.
The sync (``discussion_sync``) reads both chats and upserts :class:`Contribution` rows, deduplicated
per channel by the chat's message id; the bot's own messages (the opener, the mirrored app posts) are
skipped, so nothing is stored twice. An app post is mirrored as "Name: text" into both chats.
Soft-fail throughout: the chats are an extension of the page, never a dependency of it.
"""
from __future__ import annotations

import datetime as _dt
import html as _html
import threading
import logging
import re as _re
from pathlib import Path

from sqlalchemy.orm import Session

from ..config import settings
from ..models import DISCUSSION_KINDS, Contribution, Discussion, User
from . import discord, telegram

log = logging.getLogger(__name__)

KIND_LABELS = {"setup": "Study", "curated": "Curated setup", "macro": "Macro", "company": "Company", "topic": "Topic",
               "option": "Option setup"}   # option: v4.279, an OptionStudy shared from the Option Finder
CHANNELS = ("discord", "telegram")
SYNC_WINDOW_DAYS = 30          # discussions active within this many days are re-read by the sync
MAX_TEXT = 4000


MEDIA_DIR = Path(__file__).resolve().parents[2] / "state" / "discussion_media"   # v4.288: photos, never in git
MEDIA_EXT = {"image/jpeg": "jpg", "image/png": "png", "image/webp": "webp", "image/gif": "gif"}


def media_path(name: str) -> Path | None:
    """The file of a stored photo (``Contribution.media``), None for a name that is not one of ours."""
    if not name or not _re.fullmatch(r"[a-z0-9_]+\.(jpg|png|webp|gif)", name):
        return None
    return MEDIA_DIR / name


def media_url(name: str | None) -> str | None:
    return f"/discussions/media/{name}" if name and media_path(name) else None


def _save_media(data: bytes | None, ext: str, key: str) -> str | None:
    """Keep a photo as ``<key>.<ext>`` under MEDIA_DIR; the name, or None (nothing / cannot write)."""
    if not data or ext not in ("jpg", "png", "webp", "gif"):
        return None
    name = "%s.%s" % (_re.sub(r"[^a-z0-9_]", "_", str(key).lower())[:80], ext)
    try:
        MEDIA_DIR.mkdir(parents=True, exist_ok=True)
        (MEDIA_DIR / name).write_bytes(data)
    except OSError:
        return None
    return name


def _utcnow() -> _dt.datetime:
    return _dt.datetime.now(_dt.timezone.utc).replace(tzinfo=None)


def _name(user: User | None) -> str:
    if user is None:
        return "TradeHunter"
    return getattr(user, "display_name", None) or getattr(user, "email", None) or "member"


def subject_url(kind: str, ref: str | None) -> str | None:
    """Where the subject lives in TradeHunter (None for a free topic)."""
    r = (ref or "").strip()
    if kind == "setup" and r:
        return f"/studies/{r}"
    if kind == "curated":
        return "/curated" + (f"?id={r}" if r else "")
    if kind == "macro":
        return "/macro" + (f"#{r}" if r else "")
    if kind == "company" and r:
        return f"/company-analysis?symbol={r.upper()}"
    if kind == "option" and r:
        return f"/setups/option/{r}"
    return None


def page_url(d: Discussion) -> str:
    return f"/discussions?id={d.id}"


def links(d: Discussion) -> dict:
    """The chat links for a discussion: ``{"discord": url | None, "telegram": url | None}``."""
    return {"discord": discord.thread_link(d.discord_thread_id) if d.discord_thread_id else None,
            "telegram": telegram.topic_link(d.telegram_chat_id, d.telegram_topic_id)}


def _opener_text(d: Discussion, by: str, page: str | None = None) -> str:
    base = (settings.public_url or "").rstrip("/")
    lines = [d.title.strip()]
    if d.body:
        lines.append(d.body.strip()[:1500])
    lines.append(f"opened by {by} on TradeHunter" + (f" - {base}{page or page_url(d)}" if base else ""))
    return "\n".join(lines)


# ─────────────────────────────────────── opening ───────────────────────────────────────

def open_discussion(db: Session, *, kind: str, ref: str | None, title: str, body: str | None, user: User | None,
                    channels=CHANNELS, discord_thread_id: str | None = None, image: bytes | None = None,
                    page: str | None = None) -> Discussion:
    """Create the discussion and open it on each asked-for channel that is configured. ``discord_thread_id``
    adopts a thread that already exists (a study's) instead of opening one. v4.279: ``image`` (PNG bytes) goes
    into both openers - the Discord embed's picture, a Telegram photo with the opener as its caption; ``page``
    is the TradeHunter page the openers link to (the discussion's own page when None)."""
    if kind not in DISCUSSION_KINDS:
        raise ValueError(f"unknown discussion kind {kind!r}")
    title = (title or "").strip()[:200] or f"{KIND_LABELS.get(kind, kind)} {ref or ''}".strip()
    d = Discussion(kind=kind, ref=(ref or "").strip()[:80] or None, title=title, body=(body or "").strip() or None,
                   created_by=getattr(user, "id", None), channel_errors={})
    db.add(d)
    db.flush()                                      # an id for the links
    by = _name(user)
    opener = _opener_text(d, by, page)
    errors: dict = {}
    wanted = set(channels or ())
    # Discord: a thread in the configured channel (the bot)
    if discord_thread_id:
        d.discord_thread_id = str(discord_thread_id)
        d.discord_channel_id = discord._cfg("discord_channel_id")  # noqa: SLF001
    elif "discord" in wanted:
        if not discord.bot_configured():
            errors["discord"] = "no Discord bot token / channel id saved (Settings → Integration)"
        else:
            try:
                base = (settings.public_url or "").rstrip("/")
                embed = {"title": title[:256], "description": ((d.body or "")[:1800] + f"\n\nopened by {by}").strip(),
                         "color": discord.COLOR_EMERALD}
                if base:
                    embed["url"] = base + (page or page_url(d))
                tid = discord.create_study_thread(name=title[:100], embed=embed, image=image)
                if tid:
                    d.discord_thread_id = str(tid)
                    d.discord_channel_id = discord._cfg("discord_channel_id")  # noqa: SLF001
                else:
                    errors["discord"] = "Discord refused to open the thread (see the server log: the bot's permissions in the channel)"
            except Exception as exc:  # noqa: BLE001
                errors["discord"] = f"{type(exc).__name__}: {exc}"[:300]
    # Telegram: a topic in the group with Topics on
    if "telegram" in wanted:
        gid = telegram.group_id()
        if not telegram.configured():
            errors["telegram"] = "no Telegram bot token saved (Settings → Integration)"
        elif not gid:
            errors["telegram"] = "no Telegram group id saved (Settings → Integration → Telegram group id)"
        else:
            try:
                topic = telegram.create_forum_topic(gid, title)
                d.telegram_chat_id = gid
                d.telegram_topic_id = topic
                try:
                    cap = _html.escape(opener)
                    if image:                                 # the picture first, the opener as its caption
                        telegram.send_photo(image, chat_id=gid, thread_id=topic, caption_html=cap[:1024])
                        if len(cap) > 1024:
                            telegram.send_message(cap, chat_id=gid, thread_id=topic)
                    else:
                        telegram.send_message(cap, chat_id=gid, thread_id=topic)
                except telegram.TelegramError as exc:
                    errors["telegram"] = f"topic opened, but the opener was not posted: {exc}"[:300]
            except telegram.TelegramError as exc:
                why = str(exc)
                if "not a forum" in why.lower() or "forum" in why.lower() and "not" in why.lower():
                    why += " - switch Topics on in the group's settings"
                elif "not enough rights" in why.lower() or "administrator" in why.lower():
                    why += " - make the bot an administrator with Manage Topics"
                elif "chat not found" in why.lower():
                    why += " - the group id is wrong, or the bot is not in that group"
                errors["telegram"] = why[:300]
    d.channel_errors = errors or None
    now = _utcnow()
    db.add(Contribution(discussion_id=d.id, channel="app", external_id=f"app:opener:{d.id}", author_name=by,
                        user_id=getattr(user, "id", None), text=opener, posted_at=now, is_opener=True))
    d.n_contributions = 1
    d.last_activity_at = now
    db.commit()
    db.refresh(d)
    return d


def for_subject(db: Session, kind: str, ref: str | None, *, open_only: bool = True) -> Discussion | None:
    """The newest discussion of a subject (open ones first)."""
    q = db.query(Discussion).filter(Discussion.kind == kind, Discussion.ref == ((ref or "").strip() or None))
    if open_only:
        q = q.filter(Discussion.status == "open")
    return q.order_by(Discussion.id.desc()).first()


def close(db: Session, d: Discussion) -> None:
    d.status = "closed"
    d.closed_at = _utcnow()
    db.commit()


def reopen(db: Session, d: Discussion) -> None:
    d.status = "open"
    d.closed_at = None
    db.commit()


def delete(db: Session, d: Discussion) -> dict:
    """v4.302 (user: "admin can delete a thread"): the discussion and every contribution go, the photos kept for
    it are removed from disk, an option setup that pointed at it is unhooked (the setup itself stays), and the
    Discord thread and the Telegram topic are deleted as well - each soft-fail, reported in the result as
    ``{"discord": True | False | None, "telegram": ...}`` (None = nothing was tried)."""
    from ..models import OptionStudy  # noqa: PLC0415 - models import this module's neighbours

    out = {"discord": discord.delete_thread(d.discord_thread_id),
           "telegram": telegram.delete_forum_topic(d.telegram_chat_id, d.telegram_topic_id)}
    for c in list(d.contributions):
        if c.media:
            p = media_path(c.media)
            if p is not None:
                try:
                    p.unlink(missing_ok=True)
                except OSError:
                    pass
    for s in db.query(OptionStudy).filter(OptionStudy.discussion_id == d.id).all():
        s.discussion_id = None
    db.delete(d)
    db.commit()
    return out


# ─────────────────────────────────────── posting ───────────────────────────────────────

def post(db: Session, d: Discussion, text: str, user: User | None, *, reply_to: int | None = None,
         background=None) -> Contribution | None:
    """An app post: stored, then mirrored as "Name: text" into every chat the discussion has. v4.288:
    ``reply_to`` = the id of a stored contribution the post answers - kept as the reply link and mirrored
    as a REPLY in the chat that message lives in (or was mirrored into).

    v4.303 (user: "the discussion page when a button is click, it seems slow ... just like normal chat page"):
    the mirror is the slow part (two chat round trips), so with ``background`` (a scheduler such as
    FastAPI's ``BackgroundTasks.add_task``) the post is stored and ANSWERED first and mirrored after, in its
    own session; without one it is mirrored inline, as before (the tests, a PC without the sync thread)."""
    text = (text or "").strip()[:MAX_TEXT]
    if not text:
        return None
    by = _name(user)
    ref = None
    if reply_to:
        ref = db.get(Contribution, int(reply_to))
        if ref is not None and ref.discussion_id != d.id:
            ref = None
    c = Contribution(discussion_id=d.id, channel="app", author_name=by, user_id=getattr(user, "id", None),
                     text=text, posted_at=_utcnow(), mirrored={}, reply_to_external_id=(ref.external_id if ref else None))
    db.add(c)
    db.flush()
    c.external_id = f"app:{c.id}"
    c.mirrored = None
    d.n_contributions = (d.n_contributions or 0) + 1
    d.last_activity_at = c.posted_at
    db.commit()
    ref_d, ref_t = _chat_id_of(ref, "discord"), _chat_id_of(ref, "telegram")
    if background is not None:
        background(mirror_app_post_bg, c.id, ref_d, ref_t)
    else:
        mirror_app_post(db, c.id, ref_d, ref_t)
    return c


def mirror_app_post(db: Session, cid: int, ref_discord: str | None = None, ref_telegram: str | None = None) -> dict:
    """v4.303: copy a stored app post into the discussion's chats as "Name: text" (a reply where the answered
    message lives); what was done is kept on the contribution's ``mirrored`` map. Never raises."""
    c = db.get(Contribution, cid)
    d = db.get(Discussion, c.discussion_id) if c is not None else None
    if c is None or d is None:
        return {}
    mirrored: dict = {}
    line = f"{c.author_name or 'member'}: {c.text}"
    if d.discord_thread_id and discord.bot_configured():
        try:
            mirrored["discord"] = bool(discord.post_thread_message(d.discord_thread_id, line[:1900], reply_to=ref_discord))
        except Exception as exc:  # noqa: BLE001
            mirrored["discord"] = f"error: {exc}"[:200]
    if d.telegram_chat_id and d.telegram_topic_id and telegram.configured():
        try:
            m = telegram.send_message(_html.escape(line), chat_id=d.telegram_chat_id, thread_id=d.telegram_topic_id,
                                      reply_to=ref_telegram)
            mirrored["telegram"] = str(m.get("message_id") or True)
        except telegram.TelegramError as exc:
            mirrored["telegram"] = f"error: {exc}"[:200]
    c.mirrored = mirrored or None
    db.commit()
    return mirrored


def mirror_app_post_bg(cid: int, ref_discord: str | None = None, ref_telegram: str | None = None) -> None:
    """The background form of ``mirror_app_post``: its own session, after the response went out."""
    from ..db import SessionLocal  # noqa: PLC0415

    db = SessionLocal()
    try:
        mirror_app_post(db, cid, ref_discord, ref_telegram)
    except Exception as exc:  # noqa: BLE001 - the post is stored; the mirror is best-effort
        log.warning("mirror of app post %s failed: %s", cid, exc)
    finally:
        db.close()


_POKED: set = set()
_POKE_LOCK = threading.Lock()


def poke_sync(d: Discussion, *, min_age_s: float = 10.0) -> bool:
    """v4.303: ask for a Discord re-read of ``d`` WITHOUT waiting for it - a daemon thread with its own session,
    one at a time per discussion - when the thread was last read over ``min_age_s`` ago. Only once the sync
    thread runs in this process (``discussion_sync.is_running``); the next 4-second poll shows what it read.
    Before this the page, the chat strip and every poll read Discord inline, and each click waited on it."""
    from . import discussion_sync as _sync_mod  # noqa: PLC0415

    if not (d is not None and d.discord_thread_id and discord.bot_configured() and _sync_mod.is_running()):
        return False
    age = (_utcnow() - d.last_synced_at).total_seconds() if d.last_synced_at else 1e9
    if age <= min_age_s:
        return False
    did = d.id
    with _POKE_LOCK:
        if did in _POKED:
            return False
        _POKED.add(did)

    def run():
        from ..db import SessionLocal  # noqa: PLC0415

        db = SessionLocal()
        try:
            row = db.get(Discussion, did)
            if row is not None:
                sync_discord(db, row)
        except Exception as exc:  # noqa: BLE001
            log.warning("background Discord read of discussion %s failed: %s", did, exc)
        finally:
            db.close()
            with _POKE_LOCK:
                _POKED.discard(did)

    threading.Thread(target=run, daemon=True, name=f"discussion-poke-{did}").start()
    return True


# ─────────────────────────────────────── reading ───────────────────────────────────────

def _chat_id_of(c: Contribution | None, chat: str) -> str | None:
    """The id a stored contribution has IN ``chat`` (its own id there, or the id our mirror got), for a reply."""
    if c is None:
        return None
    if c.channel == chat and c.external_id:
        return c.external_id
    m = c.mirrored if isinstance(c.mirrored, dict) else {}
    v = m.get(chat)
    return str(v) if v and not isinstance(v, bool) and not str(v).startswith("error") else None


def message_dict(c: Contribution, *, my_id: int | None, by_ext: dict | None = None) -> dict:
    """v4.288: one contribution as the chat window reads it (``routes/discussions.py`` messages API)."""
    ts = c.posted_at.strftime("%Y-%m-%d %H:%M:%S") if c.posted_at else ""
    reply = None
    if c.reply_to_external_id and by_ext:
        r = by_ext.get((c.channel, c.reply_to_external_id)) or by_ext.get(("any", c.reply_to_external_id))
        if r is not None:
            reply = {"id": r.id, "author": r.author_name or "member", "excerpt": (r.text or "")[:120]}
    return {"id": c.id, "author": c.author_name or "member",
            "author_key": (f"u{c.user_id}" if c.user_id else f"{c.channel}:{c.author_external_id or c.author_name or ''}"),
            "text": c.text, "ts": ts, "ts_iso": (ts.replace(" ", "T") + "Z") if ts else "", "channel": c.channel,
            "source": "web" if c.channel == "app" else c.channel,
            "me": bool(my_id and c.user_id == my_id), "is_opener": bool(c.is_opener),
            "edited": bool(c.edited_at), "reply": reply, "photo": media_url(c.media)}


def _by_ext(rows: list) -> dict:
    out = {}
    for c in rows:
        if c.external_id:
            out[(c.channel, c.external_id)] = c
            out[("any", c.external_id)] = c
        m = c.mirrored if isinstance(c.mirrored, dict) else {}
        for chat, v in m.items():                      # a chat reply to OUR mirrored copy points at the app post
            if v and not isinstance(v, bool) and not str(v).startswith("error"):
                out[(chat, str(v))] = c
    return out


def messages(db: Session, d: Discussion, *, me: User | None = None, after: int | None = None) -> list[dict]:
    """Every contribution, oldest first, shaped for the chat window (``after`` = only ids past it)."""
    my_id = getattr(me, "id", None)
    rows = db.query(Contribution).filter(Contribution.discussion_id == d.id).order_by(Contribution.posted_at, Contribution.id).all()
    by_ext = _by_ext(rows)
    return [message_dict(c, my_id=my_id, by_ext=by_ext) for c in rows if not after or c.id > int(after)]


def last_message(db: Session, d: Discussion) -> Contribution | None:
    """The newest contribution (the Discussions page's chat list preview)."""
    return (db.query(Contribution).filter(Contribution.discussion_id == d.id)
            .order_by(Contribution.posted_at.desc(), Contribution.id.desc()).first())


def last_messages(db: Session, rows: list) -> dict:
    """v4.303: the newest contribution of EVERY listed discussion in one query (the chat list used one per row):
    ``{discussion_id: Contribution}``."""
    from sqlalchemy import func  # noqa: PLC0415

    ids = [d.id for d in rows]
    if not ids:
        return {}
    sub = (db.query(Contribution.discussion_id.label("did"), func.max(Contribution.id).label("cid"))
             .filter(Contribution.discussion_id.in_(ids)).group_by(Contribution.discussion_id).subquery())
    out = {}
    for c in db.query(Contribution).join(sub, Contribution.id == sub.c.cid).all():
        out[c.discussion_id] = c
    return out


def recent_for_sync(db: Session, *, days: int = SYNC_WINDOW_DAYS) -> list[Discussion]:
    """Open discussions with a Discord thread, active (or opened) within the window - newest first."""
    since = _utcnow() - _dt.timedelta(days=days)
    rows = (db.query(Discussion).filter(Discussion.status == "open", Discussion.discord_thread_id.isnot(None)).all())
    rows = [d for d in rows if (d.last_activity_at or d.created_at or since) >= since]
    rows.sort(key=lambda d: d.last_activity_at or d.created_at or since, reverse=True)
    return rows


def relay_on() -> bool:
    """v4.278 (user: "make it an optional setting by admin, if admin turn on the feature, then both discord and
    telegram message will be relayed"): Settings → Integration → "Relay replies between Discord and Telegram"."""
    from . import app_settings  # noqa: PLC0415

    return str(app_settings.get("discussions_relay", "") or "").strip().lower() in ("1", "true", "on", "yes")


def _relay(d: Discussion, c: Contribution) -> dict:
    """Copy a chat reply into the OTHER chat as "Name (Telegram): text" / "Name (Discord): text". The copy is
    posted by the bot, and the sync skips the bot's own messages, so it is never read back (no loop). Returns
    what was done, kept on the contribution's ``mirrored`` map."""
    out: dict = {}
    line = f"{c.author_name or 'member'} ({'Telegram' if c.channel == 'telegram' else 'Discord'}): {c.text}"
    if c.channel == "telegram" and d.discord_thread_id and discord.bot_configured():
        try:
            out["discord"] = bool(discord.post_thread_message(d.discord_thread_id, line[:1900]))
        except Exception as exc:  # noqa: BLE001
            out["discord"] = f"error: {exc}"[:200]
    elif c.channel == "discord" and d.telegram_chat_id and d.telegram_topic_id and telegram.configured():
        try:
            m = telegram.send_message(_html.escape(line), chat_id=d.telegram_chat_id, thread_id=d.telegram_topic_id)
            out["telegram"] = str(m.get("message_id") or True)
        except telegram.TelegramError as exc:
            out["telegram"] = f"error: {exc}"[:200]
    return out


def _store(db: Session, d: Discussion, *, channel: str, external_id: str, author_id: str | None, author_name: str,
           text: str, posted_at: _dt.datetime, reply_to: str | None, media: str | None = None) -> bool:
    """Upsert one chat message; True when it was new. With the relay on, a new reply is copied into the other chat."""
    if not external_id:
        return False
    exists = db.query(Contribution.id).filter(Contribution.discussion_id == d.id, Contribution.channel == channel,
                                               Contribution.external_id == external_id).first()
    if exists:
        return False
    c = Contribution(discussion_id=d.id, channel=channel, external_id=external_id, author_external_id=author_id,
                     author_name=(author_name or "member")[:120], text=(text or "")[:MAX_TEXT] or "(no text)",
                     posted_at=posted_at, reply_to_external_id=reply_to, media=media)
    db.add(c)
    d.n_contributions = (d.n_contributions or 0) + 1
    if d.last_activity_at is None or posted_at > d.last_activity_at:
        d.last_activity_at = posted_at
    if relay_on():
        c.mirrored = _relay(d, c) or None
    return True


def sync_discord(db: Session, d: Discussion) -> int:
    """Read the discussion's Discord thread and store what is new. Returns the number stored;
    -1 when the thread could not be read."""
    if not d.discord_thread_id:
        return 0
    msgs = discord.fetch_thread_messages(d.discord_thread_id, limit=100)
    if msgs is None:
        return -1
    n = 0
    for m in msgs:
        if m.get("bot"):
            continue                                   # the opener embed and our mirrored posts
        text = m.get("content") or m.get("embed_text") or ("(attachment)" if m.get("has_attach") else "")
        try:
            when = _dt.datetime.strptime(m.get("ts") or "", "%Y-%m-%d %H:%M:%S")
        except ValueError:
            when = _utcnow()
        media = None
        if m.get("id") and not db.query(Contribution.id).filter(Contribution.discussion_id == d.id, Contribution.channel == "discord",
                                                                 Contribution.external_id == str(m["id"])).first():
            for at in m.get("attachments") or []:      # v4.288: the first image attachment is kept as the photo
                ext = MEDIA_EXT.get(str(at.get("content_type") or "").split(";")[0].strip().lower())
                if ext:
                    media = _save_media(discord.fetch_attachment(at["url"]), ext, "dc_%s" % m["id"])
                    if media and text == "(attachment)":
                        text = ""
                    break
        if _store(db, d, channel="discord", external_id=m.get("id") or "", author_id=m.get("author_id"),
                  author_name=m.get("author") or "member", text=text or ("(photo)" if media else ""), posted_at=when,
                  reply_to=m.get("reply_to"), media=media):
            n += 1
    d.last_synced_at = _utcnow()
    db.commit()
    return n


def _apply_edit(db: Session, msg: dict) -> bool:
    """v4.288: a Telegram ``edited_message`` - the stored contribution's text follows, ``edited_at`` is stamped.
    True when a stored message changed."""
    chat = msg.get("chat") or {}
    thread_id = msg.get("message_thread_id")
    mid = str(msg.get("message_id") or "")
    if not (thread_id and mid):
        return False
    d = (db.query(Discussion).filter(Discussion.telegram_chat_id == str(chat.get("id")),
                                     Discussion.telegram_topic_id == str(thread_id)).order_by(Discussion.id.desc()).first())
    if d is None:
        return False
    c = db.query(Contribution).filter(Contribution.discussion_id == d.id, Contribution.channel == "telegram",
                                      Contribution.external_id == mid).first()
    if c is None:
        return False
    text = (msg.get("text") or msg.get("caption") or "").strip()[:MAX_TEXT]
    if not text or text == c.text:
        return False
    c.text = text
    c.edited_at = _dt.datetime.utcfromtimestamp(int(msg.get("edit_date") or 0)) if msg.get("edit_date") else _utcnow()
    db.commit()
    return True


def _link_member(db: Session, code: str, chat: dict, frm: dict) -> bool:
    """v4.304: a private message carrying a My-profile code links that chat to the member (calendar alerts).
    Soft-fails: the poller must never die here."""
    chat_id = str(chat.get("id"))
    try:
        from . import member_links
        uid = member_links.take_code(code)
        user = db.get(User, uid) if uid else None
        if user is None:
            telegram.send("That code is unknown or expired - open My profile in TradeHunter and press "
                          "Link Telegram again.", chat_id=chat_id)
            return False
        name = ("@" + frm["username"]) if frm.get("username") else (frm.get("first_name") or chat_id)
        chans = member_links.read(user)["channels"]
        if "telegram" not in chans:
            chans = chans + ["telegram"]
        member_links.write(db, user, telegram_chat_id=chat_id, telegram_name=name, channels=chans)
        who = user.display_name or user.email or "a member"
        try:
            telegram.send("Linked to TradeHunter as %s. Your calendar alerts will come here." % _html.escape(str(who)),
                          chat_id=chat_id)
        except Exception:  # noqa: BLE001
            pass
        return True
    except Exception:  # noqa: BLE001
        try:
            db.rollback()
        except Exception:  # noqa: BLE001
            pass
        return False


def route_telegram_update(db: Session, upd: dict) -> dict:
    """One update from ``getUpdates``. Returns ``{"stored": bool, "chat": {...} | None, "start": bool}`` -
    ``chat`` is any group the bot saw (for the Integration card's "groups the bot has seen"), ``start`` a
    ``/start`` in a private chat that was answered with the chat id (the link-up handshake's first half),
    ``linked`` a six-digit code from My profile that linked a member's private chat (v4.304)."""
    out = {"stored": False, "chat": None, "start": False, "edited": False, "linked": False}
    edited = upd.get("edited_message")
    if edited and not upd.get("message"):               # v4.288: a message edited in Telegram
        out["edited"] = _apply_edit(db, edited)
        return out
    msg = upd.get("message") or upd.get("channel_post")
    if not msg and upd.get("my_chat_member"):
        chat = (upd["my_chat_member"].get("chat") or {})
        if chat.get("type") in ("group", "supergroup"):
            out["chat"] = {"id": str(chat.get("id")), "title": chat.get("title") or "", "is_forum": bool(chat.get("is_forum"))}
        return out
    if not msg:
        return out
    chat = msg.get("chat") or {}
    if chat.get("type") in ("group", "supergroup"):
        out["chat"] = {"id": str(chat.get("id")), "title": chat.get("title") or "", "is_forum": bool(chat.get("is_forum"))}
    frm = msg.get("from") or {}
    text = msg.get("text") or msg.get("caption") or ""
    if chat.get("type") == "private" and text.strip().lower().startswith("/start"):
        try:
            telegram.send(telegram.START_REPLY.format(chat_id=chat.get("id")), chat_id=str(chat.get("id")))
            out["start"] = True
        except Exception:  # noqa: BLE001
            pass
        return out
    if chat.get("type") == "private" and text.strip().isdigit() and len(text.strip()) == 6:
        out["linked"] = _link_member(db, text.strip(), chat, frm)   # v4.304: the code from My profile
        return out
    thread_id = msg.get("message_thread_id")
    if not thread_id or frm.get("is_bot"):
        return out                                      # not in a topic, or the bot's own (opener, mirrored posts)
    d = (db.query(Discussion).filter(Discussion.telegram_chat_id == str(chat.get("id")),
                                     Discussion.telegram_topic_id == str(thread_id)).order_by(Discussion.id.desc()).first())
    if d is None:
        return out
    media = None
    photos = msg.get("photo") or []                     # v4.288: the largest size of a photo is kept and shown
    if photos and msg.get("message_id"):
        mid = str(msg["message_id"])
        if not db.query(Contribution.id).filter(Contribution.discussion_id == d.id, Contribution.channel == "telegram",
                                                 Contribution.external_id == mid).first():
            best = max(photos, key=lambda p: int(p.get("file_size") or 0) or int(p.get("width") or 0))
            media = _save_media(telegram.download_file(best.get("file_id") or ""), "jpg", "tg_%s_%s" % (chat.get("id"), mid))
    if not text:
        text = "(photo)" if media else ("(attachment)" if any(k in msg for k in ("photo", "document", "video", "voice", "sticker", "audio")) else "")
    if not text:
        return out                                      # a service message (topic created, member joined)
    name = " ".join(x for x in (frm.get("first_name"), frm.get("last_name")) if x) or frm.get("username") or "member"
    reply = (msg.get("reply_to_message") or {}).get("message_id")
    reply = None if reply is None or str(reply) == str(thread_id) else str(reply)   # every topic message "replies" to the topic
    when = _dt.datetime.utcfromtimestamp(int(msg.get("date") or 0)) if msg.get("date") else _utcnow()
    out["stored"] = _store(db, d, channel="telegram", external_id=str(msg.get("message_id") or ""),
                           author_id=str(frm.get("id") or "") or None, author_name=name, text=text, posted_at=when,
                           reply_to=reply, media=media)
    d.last_synced_at = _utcnow()
    db.commit()
    return out
