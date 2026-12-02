"""Discord outbound notifications via an incoming webhook.

Outbound-only: TradeHunter POSTs a JSON embed to a Discord channel webhook
(``settings.discord_webhook_url``). No bot, no inbound ports — it fits the same
outbound-only posture as the rest of the platform. **Soft-fail by design**: a
missing webhook or any network error returns False and is logged, but never
raises, so it can't break the request that triggered it. Callers should schedule
``post_embed`` via FastAPI ``BackgroundTasks`` so it never adds request latency.
"""
from __future__ import annotations

import logging
import re

import httpx

from ..config import settings

log = logging.getLogger("tst.discord")

# Discord embed accent colours (decimal ints)
COLOR_EMERALD = 0x10B981
COLOR_AMBER = 0xF59E0B
COLOR_ROSE = 0xEF4444


_API = "https://discord.com/api/v10"


def _cfg(key: str) -> str | None:
    """v4.193: the value in force - saved on the Settings gear -> Integration page, else the
    environment (``app\\.env``), the same as before that page existed."""
    from . import app_settings  # noqa: PLC0415

    return app_settings.get(key, getattr(settings, key, None))


def configured() -> bool:
    """True when a webhook URL is set (so callers can skip building a payload)."""
    return bool(_cfg("discord_webhook_url"))


def bot_configured() -> bool:
    """True when a bot token + parent channel are set, so we can create a thread
    per study and READ its messages back (webhooks can't read)."""
    return bool(_cfg("discord_bot_token") and _cfg("discord_channel_id"))


def _bot_headers() -> dict:
    return {
        "Authorization": f"Bot {_cfg('discord_bot_token')}",
        "Content-Type": "application/json",
        "User-Agent": "TradeHunter (https://tradehunter.net, 1.0)",
    }


def post_thread_image(thread_id: str, embed: dict | None, image: bytes, filename: str = "snapshot.png") -> bool:
    """v4.279: one message into a thread with a PNG attached and shown inside the embed
    (``attachment://<filename>``) - the chart snapshot of a shared option setup. True on a 2xx."""
    if not (bot_configured() and thread_id and image):
        return False
    try:
        emb = dict(embed or {})
        emb["image"] = {"url": "attachment://" + filename}
        r = httpx.post(
            f"{_API}/channels/{thread_id}/messages", headers=_bot_headers(),
            data={"payload_json": json.dumps({"embeds": [emb]})},
            files={"files[0]": (filename, image, "image/png")}, timeout=15.0,
        )
        if r.status_code // 100 == 2:
            return True
        log.warning("discord thread image non-2xx: %s %s", r.status_code, (r.text or "")[:200])
        return False
    except Exception as e:  # noqa: BLE001
        log.warning("discord thread image error: %s", e)
        return False


def create_study_thread(name: str, embed: dict | None = None, image: bytes | None = None,
                        image_name: str = "snapshot.png") -> str | None:
    """Create a public thread in the configured channel for a study and post the
    opening embed into it. Returns the thread id (a string), or None on any
    failure (soft-fail — never raises). Needs the bot to have Create Public
    Threads + Send Messages in Threads. v4.279: ``image`` (PNG bytes) is attached to
    the opener and shown in the embed."""
    if not bot_configured():
        return None
    try:
        # type 11 = public thread; 10080 min = 7-day auto-archive
        r = httpx.post(
            f"{_API}/channels/{_cfg('discord_channel_id')}/threads",
            headers=_bot_headers(),
            json={"name": (name or "study")[:100], "type": 11, "auto_archive_duration": 10080},
            timeout=8.0,
        )
        if r.status_code // 100 != 2:
            log.warning("discord create-thread non-2xx: %s %s", r.status_code, (r.text or "")[:200])
            return None
        tid = str((r.json() or {}).get("id") or "")
        if not tid:
            return None
        if embed is not None and image:
            post_thread_image(tid, embed, image, image_name)
        elif embed is not None:
            try:
                httpx.post(
                    f"{_API}/channels/{tid}/messages",
                    headers=_bot_headers(), json={"embeds": [embed]}, timeout=8.0,
                )
            except Exception as e:  # noqa: BLE001 — opening message is best-effort
                log.warning("discord thread opener error: %s", e)
        return tid
    except Exception as e:  # noqa: BLE001 — soft-fail
        log.warning("discord create-thread error: %s", e)
        return None


def post_channel_message(channel_id: str | None, content: str) -> bool:
    """v4.304: a plain message from the bot into any channel (or thread) by id - the calendar digests' topics.
    False when not configured or refused. Never raises."""
    if not (bot_configured() and channel_id and content):
        return False
    try:
        r = httpx.post(f"{_API}/channels/{channel_id}/messages", headers=_bot_headers(),
                       json={"content": content[:1990]}, timeout=8.0)
        if r.status_code // 100 != 2:
            log.warning("discord channel message non-2xx: %s %s", r.status_code, (r.text or "")[:200])
            return False
        return True
    except Exception as e:  # noqa: BLE001
        log.warning("discord channel message error: %s", e)
        return False


def send_dm(user_id: str | None, content: str) -> tuple[bool, str]:
    """v4.304 (CALENDAR_ALERTS_DESIGN.md §5): a private message from the bot to a member by their Discord user
    id - ``POST /users/@me/channels`` opens (or finds) the DM channel, then a message into it. The member must
    share a server with the bot and allow DMs from its members. Returns ``(ok, why)``; never raises."""
    if not bot_configured():
        return False, "the Discord bot is not configured"
    if not user_id or not str(user_id).strip().isdigit():
        return False, "no Discord user id"
    try:
        r = httpx.post(f"{_API}/users/@me/channels", headers=_bot_headers(),
                       json={"recipient_id": str(user_id).strip()}, timeout=8.0)
        if r.status_code // 100 != 2:
            return False, f"Discord refused to open the chat (HTTP {r.status_code}): {(r.text or '')[:160]}"
        ch = str((r.json() or {}).get("id") or "")
        if not ch:
            return False, "Discord gave no chat id"
        r2 = httpx.post(f"{_API}/channels/{ch}/messages", headers=_bot_headers(),
                        json={"content": content[:1990]}, timeout=8.0)
        if r2.status_code // 100 != 2:
            return False, f"Discord refused the message (HTTP {r2.status_code}): {(r2.text or '')[:160]}"
        return True, ""
    except Exception as e:  # noqa: BLE001
        return False, f"Discord could not be reached: {e}"


def delete_thread(thread_id: str | None) -> bool | None:
    """v4.302 (an admin deletes a discussion): delete the thread on Discord too (``DELETE /channels/{id}``; the bot
    needs Manage Threads). True when Discord answered 2xx, False when it refused, None when nothing was tried (no
    bot, no id). Never raises."""
    if not (bot_configured() and thread_id):
        return None
    try:
        r = httpx.delete(f"{_API}/channels/{thread_id}", headers=_bot_headers(), timeout=8.0)
        if r.status_code // 100 != 2:
            log.warning("discord delete-thread non-2xx: %s %s", r.status_code, (r.text or "")[:200])
            return False
        return True
    except Exception as e:  # noqa: BLE001 — soft-fail
        log.warning("discord delete-thread error: %s", e)
        return False


def post_thread_message(thread_id: str, content: str, reply_to: str | None = None) -> bool:
    """Post a plain message into a thread (the bot speaks on a member's behalf,
    so web chat mirrors into Discord). Returns True on a 2xx. Needs Send Messages
    in Threads. Soft-fail. v4.288: ``reply_to`` = a message id the post answers (a Discord reply)."""
    if not (bot_configured() and thread_id and content):
        return False
    try:
        body: dict = {"content": content[:2000]}
        if reply_to:
            body["message_reference"] = {"message_id": str(reply_to), "fail_if_not_exists": False}
        r = httpx.post(
            f"{_API}/channels/{thread_id}/messages",
            headers=_bot_headers(), json=body, timeout=8.0,
        )
        if r.status_code // 100 == 2:
            return True
        log.warning("discord post-message non-2xx: %s %s", r.status_code, (r.text or "")[:200])
        return False
    except Exception as e:  # noqa: BLE001 — soft-fail
        log.warning("discord post-message error: %s", e)
        return False


def fetch_attachment(url: str, *, max_bytes: int = 8 * 1024 * 1024) -> bytes | None:
    """v4.288: the bytes of a message attachment (the CDN URL the read gave); None when it cannot be read
    or is over ``max_bytes``. Never raises."""
    if not url:
        return None
    try:
        r = httpx.get(url, timeout=15.0, follow_redirects=True)
        if r.status_code // 100 != 2 or len(r.content) > max_bytes:
            return None
        return r.content
    except Exception:  # noqa: BLE001 - soft-fail
        return None


def fetch_thread_messages(thread_id: str, limit: int = 50) -> list[dict] | None:
    """Read a thread's recent messages (chronological). Returns a list of
    ``{author, content, ts, bot}`` dicts, or None on failure. Needs the bot to
    have Read Message History (+ the Message Content intent for full content)."""
    if not (bot_configured() and thread_id):
        return None
    try:
        r = httpx.get(
            f"{_API}/channels/{thread_id}/messages",
            headers=_bot_headers(), params={"limit": max(1, min(100, limit))}, timeout=8.0,
        )
        if r.status_code // 100 != 2:
            log.warning("discord read-messages non-2xx: %s %s", r.status_code, (r.text or "")[:200])
            return None
        out = []
        for m in (r.json() or []):
            a = m.get("author") or {}
            # flatten any embeds (e.g. the bot's opening study card) to text, so
            # the panel shows something meaningful instead of "(embed)".
            parts = []
            for e in (m.get("embeds") or []):
                if e.get("title"):
                    parts.append(str(e["title"]))
                if e.get("description"):
                    parts.append(str(e["description"]))
                for f in (e.get("fields") or []):
                    parts.append(f"{f.get('name', '')}: {f.get('value', '')}".strip(": "))
            out.append({
                "id": str(m.get("id") or ""),                          # v4.275: for the discussions' dedupe
                "author_id": str(a.get("id") or ""),
                "reply_to": str(((m.get("message_reference") or {}).get("message_id")) or "") or None,
                "author": a.get("global_name") or a.get("username") or "member",
                "content": m.get("content") or "",
                "embed_text": "\n".join(p for p in parts if p),
                "has_attach": bool(m.get("attachments")),
                # v4.288: the attachments themselves (a photo is shown in the chat window)
                "attachments": [{"url": at.get("url"), "content_type": at.get("content_type") or "", "filename": at.get("filename") or ""}
                                for at in (m.get("attachments") or []) if at.get("url")],
                "ts": (m.get("timestamp") or "")[:19].replace("T", " "),
                "bot": bool(a.get("bot")),
            })
        out.reverse()  # API returns newest-first; show oldest-first
        return out
    except Exception as e:  # noqa: BLE001 — soft-fail
        log.warning("discord read-messages error: %s", e)
        return None


def thread_link(thread_id: str | None) -> str | None:
    """Deep-link to a thread in the Discord client, if the guild id is set."""
    if thread_id and _cfg("discord_guild_id"):
        return f"https://discord.com/channels/{_cfg('discord_guild_id')}/{thread_id}"
    return None


def build_ticker_embed(
    *,
    symbol: str,
    matp: float | None = None,
    mbp: float | None = None,
    signal: str | None = None,
    price: float | None = None,
    next_earnings: dict | None = None,
    last_earnings: str | None = None,
    note: str | None = None,
    title_prefix: str = "MATP",
    public_url: str = "https://tradehunter.net",
    url: str | None = None,
) -> dict:
    """Build rich embed kwargs for a single ticker (used by the auto MATP-refresh
    post AND the manual 'Share to Discord' button, so both look identical).
    Colour follows the signal (HOT=rose, WARM=amber, else emerald). Pass the
    result straight to ``post_embed(**...)``."""
    sig = (signal or "").upper()
    color = COLOR_ROSE if sig == "HOT" else COLOR_AMBER if sig == "WARM" else COLOR_EMERALD

    fields: list[dict] = []
    if price is not None:
        fields.append({"name": "Price", "value": f"{price:.2f}", "inline": True})
    if matp is not None:
        fields.append({"name": "MATP", "value": f"{matp:.2f}", "inline": True})
    if mbp is not None:
        # flag whether the live price is within the max-buy price
        tag = ("  ✅ at/below" if price <= mbp else "  ⛔ above") if price is not None else ""
        fields.append({"name": "MBP (max buy)", "value": f"{mbp:.2f}{tag}", "inline": True})
    if sig in ("HOT", "WARM", "WATCHING"):
        fields.append({"name": "Signal", "value": sig, "inline": True})
    if next_earnings and next_earnings.get("date"):
        days = next_earnings.get("days")
        when = ""
        if days is not None:
            when = (" (today)" if days <= 0 else " (tomorrow)" if days == 1
                    else f" ({days} days)" if days < 14 else f" (~{round(days / 7)} wks)")
        fields.append({"name": "Next earnings", "value": f"{next_earnings['date']}{when}", "inline": True})
    if last_earnings:
        fields.append({"name": "Last earnings", "value": str(last_earnings), "inline": True})

    return {
        "title": f"{title_prefix} · {symbol}",
        "description": note or None,
        "url": url or f"{public_url}/matp?symbol={symbol}",
        "color": color,
        "fields": fields or None,
    }


def post_embed(
    title: str,
    description: str | None = None,
    url: str | None = None,
    color: int = COLOR_EMERALD,
    fields: list[dict] | None = None,
) -> bool:
    """POST one embed to the configured Discord webhook. Returns True on a 2xx,
    False otherwise (logged). Never raises. ``fields`` = list of
    ``{"name", "value", "inline"}`` dicts (Discord caps: 25 fields, name 256,
    value 1024, title 256, description 4096)."""
    hook = _cfg("discord_webhook_url")
    if not hook:
        return False
    embed: dict = {"title": (title or "")[:256], "color": color}
    if description:
        embed["description"] = description[:4096]
    if url:
        embed["url"] = url
    if fields:
        embed["fields"] = [
            {
                "name": str(f.get("name", ""))[:256] or "​",
                "value": str(f.get("value", ""))[:1024] or "​",
                "inline": bool(f.get("inline", True)),
            }
            for f in fields[:25]
        ]
    ok, _why = post_embed_why(hook, embed)
    return ok


# v4.274: every form Discord hands out - discord.com / discordapp.com, the ptb / canary hosts, an /api/vN/ prefix,
# a trailing slash, a ?thread_id= or ?wait= query; the id is 17-20 digits, the token 60-odd url-safe characters
WEBHOOK_SHAPE = re.compile(r"^https://(?:[a-z]+\.)?discord(?:app)?\.com/api/(?:v\d+/)?webhooks/\d{10,25}/[A-Za-z0-9_\-]{20,}/?(?:\?.*)?$")


def masked_webhook(url: str | None) -> str:
    """The saved URL with its token hidden, for the Settings card: host + path, every path piece
    longer than 20 characters (the token) shown as <…>, a query as ?…"""
    u = (url or "").strip()
    if not u:
        return "(empty)"
    body = u.split("://", 1)[-1]
    body, _, query = body.partition("?")
    host, _, path = body.partition("/")
    pieces = [("<…>" if len(p) > 20 else p) for p in path.split("/")]
    return ("https://" if u.startswith("https://") else "http://" if u.startswith("http://") else "") + host + "/" + "/".join(pieces) + ("?…" if query else "")


def webhook_shape_problem(url: str | None) -> str | None:
    """v4.273: what is wrong with a saved webhook URL, in words - or None when it looks right.
    A webhook URL is ``https://discord.com/api/webhooks/<id>/<token>`` (from the channel's
    Integrations → Webhooks → Copy Webhook URL); a channel link, a bot token or a URL with
    spaces posts a bare 400 that says nothing."""
    u = (url or "").strip()
    if not u:
        return "no webhook URL saved"
    if u != (url or ""):
        return "the URL has spaces or line breaks around it - paste it again without them"
    if "discord.com/channels/" in u or "discordapp.com/channels/" in u:
        return ("that is a channel link, not a webhook: in Discord open the channel's settings → Integrations → "
                "Webhooks → New Webhook → Copy Webhook URL")
    if not u.startswith("https://"):
        return "the URL must start with https://discord.com/api/webhooks/"
    if not WEBHOOK_SHAPE.match(u):
        return ("not the shape of a webhook URL (https://discord.com/api/webhooks/<numbers>/<token>) - saved: "
                + masked_webhook(u) + " - copy it again with Copy Webhook URL in the channel's Integrations → Webhooks")
    return None


def post_embed_why(hook: str, embed: dict) -> tuple[bool, str]:
    """v4.272: the POST itself, answering ``(ok, why)`` so the Settings test can SAY what went
    wrong (the card used to read "Webhook POST failed - see the server log" and nothing else).
    ``why`` is Discord's status and message ("404 Unknown Webhook" = the webhook was deleted or
    the URL is wrong) or the network error. Never raises."""
    try:
        r = httpx.post(hook, json={"embeds": [embed]}, timeout=8.0)
        if r.status_code // 100 == 2:
            return True, ""
        detail = ""
        try:
            j = r.json()
            detail = str(j.get("message") or j.get("error") or "")[:200]
            errs = j.get("errors") if isinstance(j, dict) else None
            if errs:
                detail = (detail + " " + str(errs)[:200]).strip()        # Discord's field-level detail ("embeds.0.url ...")
        except Exception:  # noqa: BLE001
            pass
        if not detail:
            detail = (r.text or "").strip()[:200] or "(no message in the reply)"
        why = f"HTTP {r.status_code} {detail}".strip()
        log.warning("discord webhook non-2xx: %s", why)
        return False, why
    except Exception as e:  # noqa: BLE001 — soft-fail, must never break the caller
        why = f"{type(e).__name__}: {e}"[:300]
        log.warning("discord webhook error: %s", why)
        return False, why
