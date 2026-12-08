# Calendar alerts - the day's releases and earnings, into Telegram and Discord

**Status: BUILDING (v4.304, 2026-12-02).** The user: *"in telegram or discord i want to add channel to inform me
about the calendar event like FOMC meeting or earnings. The earning i want it to inform only my selected tickers."*
Decided in discussion (2026-12-02):

- **Two topics in the group, shared**: one for **Macro Events**, one for **Earnings**. The admin creates them (and the
  Discord channels) and enters their ids; *"all events stays within the same topic, not opening new topic each
  event"*. The bot never opens a topic.
- **Per member, privately**: each member links Telegram and/or Discord from their **profile page** and picks where
  their own alerts go. *"The earning i want it to inform only my selected tickers."*
- **Subscriptions on the Calendar page**: *"the user when in the calendar page can have an access to tick which
  event it want it to be sent (what subscribed)"*.
- **One daily digest** (no reminders before the event, no results after it), **at a time the admin picks**.
- The economic releases are the **Macro Insights set** (CPI, PCE, PPI, the Fed decision, unemployment, payrolls,
  GDP - `services/cal_events.is_macro`) for the shared topic.

## 1. Pieces

| Piece | Where | Owner of the files |
|---|---|---|
| Subscriptions (bells) on the Calendar page | `routes/calendar.py`, `templates/_cal_daydetail.html`, `_cal_controls.html`, `services/cal_subs.py` | A |
| Profile page: link Telegram / Discord, channel choice | `routes/me.py`, `templates/me.html`, `base.html` (user menu), `services/member_links.py`, `services/discussions.py` (the private-code hook) | B |
| The worker, the digests, the admin card, Data Ingest, tray | `services/cal_alerts.py`, `routes/admin.py`, `templates/admin_integrations.html`, `templates/finviz.html`, `main.py`, `dashboard_intraday/tray_status.py` | C |
| Model, migration, settings keys, `member_links` read/write, `discord.send_dm` | done first, shared | - |

## 2. Data

### 2.1 `cal_subscriptions` (migration `d9e0f1a2b3c4`)

One row per (member, kind, key): `kind` = `econ` (key = the release TITLE as the feed names it, e.g.
"Inflation Rate YoY" - a title covers every month's print, across the picked countries) or `earn` (key = the
TICKER, e.g. NVDA - covers every quarter). `services/cal_subs.py`: `keys(db, user, kind) -> set[str]`,
`toggle(db, user, kind, key, on) -> bool`, `all_earn_tickers(db) -> set[str]` (the union, for the shared
Earnings topic), `subscribers(db) -> list[User]` (members with any subscription).

### 2.2 `cal_alert_sends` (same migration)

What went out, so a restart never repeats: `key` (unique) = `"<day>:<scope>:<channel>:<user_id or 0>"`,
`day` (the US market date, `YYYY-MM-DD`), `scope` = `macro` | `earn` | `member`, `channel` = `telegram` |
`discord`, `user_id` (null for the shared digests), `status` = `sent` | `error` | `skipped`, `error`, `sent_at`.

### 2.3 The member's links and channel choice - `User.prefs["alerts"]`

```json
{"telegram_chat_id": "123456789", "telegram_name": "@kui", "discord_user_id": "9876543210",
 "channels": ["telegram", "discord"]}
```
`services/member_links.read(user) -> dict` (always the full shape, defaults empty / `[]`) and
`write(db, user, **fields)` (merge, reassign `user.prefs` so SQLAlchemy sees it - as `trade_prefs` does).
`channels` empty = the member's own alerts are off.

### 2.4 Admin settings (`services/app_settings.KEYS`)

| key | meaning |
|---|---|
| `cal_alerts_on` | `"1"` = the worker sends; anything else = off (default off) |
| `cal_alerts_time` | the send time, `HH:MM` **MYT** (Asia/Kuala_Lumpur, no DST); default `20:00` |
| `cal_alerts_tg_macro_topic` / `cal_alerts_tg_earn_topic` | the two topics' `message_thread_id` in the discussions group (`telegram_group_id`) |
| `cal_alerts_dc_macro_channel` / `cal_alerts_dc_earn_channel` | the two Discord channel ids (the bot posts with its token; a thread id works too) |

## 3. What a digest says

**The day** = the US market date that is about to trade when the digest goes out (20:00 MYT = 07:00 / 08:00 ET
of the same date, so `calendars.today_et()` at send time; if the send time is after the US close, the next
market day). Times are given in **ET and MYT**.

- **Macro Events (shared)**: the day's US releases of the Macro Insights set, by time: `08:30 ET (21:30 MYT) ·
  Inflation Rate YoY · forecast 2.9% · prior 3.0%`. Nothing due = no message that day.
- **Earnings (shared)**: the day's reporters among the UNION of every member's subscribed tickers: `NVDA · after
  the close · EPS est 1.02` / `before the open`. Nothing due = no message.
- **A member's private digest**: the same two sections, limited to the releases they subscribed (by title) and
  the tickers they subscribed; sent to each channel in `channels` they linked. Nothing due = nothing sent.

Telegram: HTML, `telegram.send_message(html, chat_id=group, thread_id=topic)` for the topics,
`telegram.send(html, chat_id=member's chat)` privately. Discord: `discord.post_channel_message(channel_id, text)`
(the bot, same as a thread message) for the channels, `discord.send_dm(user_id, text)` privately.

## 4. The worker (`services/cal_alerts.py`)

A daemon thread started with the others in `main.py` (`start_background`, honouring `TST_CAL_ALERTS=0`). Every
30 s: if `cal_alerts_on` and the MYT clock is at or past `cal_alerts_time` and today's sends (by `key`) are not
recorded, build and send the digests, recording each in `cal_alert_sends` (sent / error with the words / skipped
when nothing was due). State file `state/cal_alerts.json` (`last_run`, `next_due`, `last_error`, counts) for the
card, Data Ingest and the tray. `send_now(db)` = the same pass, ignoring the time and the day's records (the
card's button; re-sends are allowed on purpose there).

## 5. The profile page (`/me`, "My profile" in the user menu)

- **Telegram**: "Link Telegram" shows a six-digit code (10 minutes) and the bot's name; the member sends the
  code to the bot in a private chat; the discussions poller (`discussions.route_telegram_update`, private
  messages) matches it to the pending code (`member_links.PENDING`, in-process) and stores the chat id; the bot
  answers "Linked to <name>". Unlink = clears it.
- **Discord**: the member pastes their user id (Discord → Settings → Advanced → Developer Mode → right-click
  their name → Copy User ID); "Send me a test" proves it (the bot DMs through `POST /users/@me/channels`).
- **Channels**: tick Telegram / Discord. The page also lists the member's subscriptions with a link to the
  Calendar page.

## 6. The Calendar page

A bell on every economic release and every earnings row of the day panel (`_cal_daydetail.html`), on when
subscribed; a click toggles it (`POST /calendar/subscribe`, `{kind, key, on}`, JSON, the bell re-renders
itself). A "Subscribed" button among the controls (`subs=1`) narrows the grid and the panel to the subscribed
releases and tickers. A note under the panel says where the alerts go ("sent daily at 20:00 MYT to your
Telegram" or "link a chat on your profile to receive these").

### 6.1 The bell's real state (v4.310)

The user: *"i need the a bell sign to show that the event is actually will be alerted in telegram"*. The page makes
the worker's three checks (`_alert_state`): the admin's switch, the member's linked channel, the bot. A ticked bell
is emerald with the channel tag (TG / DC) when the private digest goes out, amber with "!" and the reason when it
does not; a strip under the date says it in words; a grid cell with a belled event carries a bell of the same
colour; a "group" chip marks an event that also posts to a shared topic (a Macro Insights release when the Macro
Events topic is set; a ticker anyone belled when the Earnings topic is set).

## 7. Visibility (the dashboard and tray rules)

Settings → Integration gets a **Calendar alerts** card: on/off, the time, the four ids, the last run and its
result, the members linked (name, channels, subscription counts), **Send now**. Data Ingest gets a line (the
worker's state file). The Hermes tray gets a "Calendar alerts:" line from the same state file.

## 8. Not in this build

Reminders a set time before an event; the actual figure after a print; per-member Discord via a code (needs
the gateway); a per-topic send time (one time for everything, the admin's).
