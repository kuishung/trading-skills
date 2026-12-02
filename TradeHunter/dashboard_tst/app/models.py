"""ORM models.

Auth model: **Google OAuth + admin approval**. Google authenticates the
user (no passwords stored); a new user lands in ``status='pending'`` and
cannot access member areas until an admin approves them.

Phase 1 (now): ``User`` + status/roles.
Phases 2-3 (stubbed here so the schema can evolve): ``MATPLevel`` (the
quarterly target board), ``Setup`` (a collaborative trade study with the
agreed entry/SL/PT), ``Comment`` (discussion).
"""
from __future__ import annotations

import datetime as _dt

from sqlalchemy import (Index, JSON,
    Boolean,
    Column,
    DateTime,
    Float,
    ForeignKey,
    Integer,
    String,
    Text,
    UniqueConstraint,
)
from sqlalchemy.orm import backref, relationship

from .db import Base

# status values
PENDING = "pending"
APPROVED = "approved"
DISABLED = "disabled"

# role values (administrator > moderator > member)
ROLE_ADMIN = "admin"
ROLE_MODERATOR = "moderator"
ROLE_MEMBER = "member"
ROLES = (ROLE_ADMIN, ROLE_MODERATOR, ROLE_MEMBER)
ROLE_LABELS = {
    ROLE_ADMIN: "Administrator",
    ROLE_MODERATOR: "Moderator",
    ROLE_MEMBER: "Member",
}


def _utcnow() -> _dt.datetime:
    return _dt.datetime.now(_dt.timezone.utc)


class User(Base):
    __tablename__ = "users"

    id = Column(Integer, primary_key=True)
    email = Column(String(255), unique=True, nullable=False, index=True)
    # password mode (Path B): PBKDF2 hash. google mode (Path A): OIDC subject.
    # A user has one or the other depending on TST_AUTH_MODE.
    password_hash = Column(String(255), nullable=True)
    google_sub = Column(String(64), unique=True, nullable=True, index=True)  # OIDC subject
    display_name = Column(String(120), nullable=False, default="")
    picture = Column(String(512), nullable=True)
    role = Column(String(20), nullable=False, default="member")   # member | admin
    status = Column(String(20), nullable=False, default=PENDING)  # pending | approved | disabled
    # per-user menu access — JSON list of menu keys (app/menus.py). NULL = all
    # (back-compat / default-open); admin sets an explicit subset to restrict.
    menu_access = Column(JSON, nullable=True)
    # per-user UI preferences (JSON blob), e.g. {"rrg_sectors": ["XLK","XLF"]}.
    prefs = Column(JSON, nullable=True)
    created_at = Column(DateTime, default=_utcnow)
    approved_at = Column(DateTime, nullable=True)

    @property
    def is_admin(self) -> bool:
        return self.role == ROLE_ADMIN

    @property
    def is_moderator(self) -> bool:
        return self.role == ROLE_MODERATOR

    @property
    def can_moderate(self) -> bool:
        """Moderators and admins can moderate content."""
        return self.role in (ROLE_ADMIN, ROLE_MODERATOR)

    @property
    def role_label(self) -> str:
        return ROLE_LABELS.get(self.role, self.role)

    @property
    def is_approved(self) -> bool:
        return self.status == APPROVED

    @property
    def is_pending(self) -> bool:
        return self.status == PENDING


class MATPLevel(Base):
    """Quarterly Median Analyst Target Price / Max Buy Price per ticker.
    Populated by the resources/MATP pipeline (Phase 2)."""

    __tablename__ = "matp_levels"

    id = Column(Integer, primary_key=True)
    symbol = Column(String(20), nullable=False, index=True)
    exchange = Column(String(20), nullable=True)
    last_earnings_date = Column(String(20), nullable=True)
    matp = Column(Float, nullable=True)
    mbp = Column(Float, nullable=True)
    n_targets = Column(Integer, nullable=True)  # post-earnings count behind the median
    trend = Column(String(20), nullable=True)  # from resources.trend_state
    # ---- universe membership / Finviz-filter drift tracking ----
    # The Finviz screen is dynamic: each run some names fall out and others
    # qualify. We never delete -- a ticker that leaves the screen is marked
    # 'dropped' (its MATP history is retained) so the board can default to
    # current candidates while keeping the time series.
    status = Column(String(12), nullable=False, default="active")  # active | dropped
    filter_id = Column(Integer, ForeignKey("finviz_filters.id"), nullable=True, index=True)
    last_seen_at = Column(DateTime, nullable=True)  # last run that included this ticker
    # ---- actionable bounce signal (daily_bounce_alert logic, pushed by agent) ----
    signal = Column(String(12), nullable=True)        # HOT | WARM | WATCHING
    signal_entry = Column(Float, nullable=True)       # last close
    signal_stop = Column(Float, nullable=True)        # last low
    signal_target = Column(Float, nullable=True)      # usually = MATP
    signal_rr = Column(Float, nullable=True)          # reward:risk to target
    as_of = Column(DateTime, default=_utcnow)  # quarterly refresh stamp


class MATPHistory(Base):
    """Append-only MATP/MBP observations over time, so the board can show how a
    ticker's analyst target evolved. De-duped on write: a new row is appended
    only when the MATP value actually changes (analysts update infrequently)."""

    __tablename__ = "matp_history"

    id = Column(Integer, primary_key=True)
    symbol = Column(String(20), nullable=False, index=True)
    matp = Column(Float, nullable=False)  # the median (the headline number)
    mbp = Column(Float, nullable=True)
    last_earnings_date = Column(String(20), nullable=True)
    n_targets = Column(Integer, nullable=True)
    # distribution summary of the post-earnings targets behind the median (B)
    target_high = Column(Float, nullable=True)
    target_low = Column(Float, nullable=True)
    target_mean = Column(Float, nullable=True)
    source = Column(String(40), nullable=True)  # e.g. "nous_hermes"
    as_of = Column(DateTime, default=_utcnow, index=True)


class MATPTarget(Base):
    """One analyst price target (the evidence behind a MATP). Stored once per
    unique (symbol, brokerage, target_date, target_price) -- re-pushing the same
    list each run does NOT duplicate. `included` (post-earnings?) is computed on
    display from target_date vs the current earnings date, so it never goes
    stale."""

    __tablename__ = "matp_targets"
    __table_args__ = (
        UniqueConstraint(
            "symbol", "brokerage", "target_date", "target_price", name="uq_matp_target"
        ),
    )

    id = Column(Integer, primary_key=True)
    symbol = Column(String(20), nullable=False, index=True)
    brokerage = Column(String(120), nullable=True)
    target_price = Column(Float, nullable=False)
    target_date = Column(String(20), nullable=True)  # YYYY-MM-DD, the issue date
    as_of = Column(DateTime, default=_utcnow)  # when first recorded


class MATPRefreshRequest(Base):
    """A collaborator-triggered ad-hoc MATP refresh. TradeHunter is LLM-free and
    can't fetch, and the Nous Hermes agent only calls outward -- so a click here
    just enqueues a 'pending' row. The agent polls /api/refresh-queue, runs the
    work, pushes results via /api/matp, and marks the row done. Near-real-time,
    not synchronous. Moderators/admins only (enforced in the route)."""

    __tablename__ = "matp_refresh_requests"

    id = Column(Integer, primary_key=True)
    scope = Column(String(10), nullable=False)  # 'ticker' | 'filter'
    symbol = Column(String(20), nullable=True, index=True)        # ticker scope
    filter_id = Column(Integer, ForeignKey("finviz_filters.id"), nullable=True)  # filter scope
    status = Column(String(12), nullable=False, default="pending", index=True)  # pending|running|done|failed
    note = Column(Text, nullable=True)  # agent's result / error message
    # live progress (agent reports as it works the universe; null until it starts)
    progress_done = Column(Integer, nullable=True)   # tickers processed so far
    progress_total = Column(Integer, nullable=True)  # tickers in this run
    requested_by = Column(Integer, ForeignKey("users.id"))
    created_at = Column(DateTime, default=_utcnow)
    claimed_at = Column(DateTime, nullable=True)     # when the agent started it
    completed_at = Column(DateTime, nullable=True)   # done / failed stamp
    # v4.291: the agent's last status post on this run (claim, progress, finish). A 'running' row
    # with no post for a while was abandoned (the agent's own turn died - a 402, a crash) and the
    # queue re-queues it on the agent's next poll; `requeues` counts those so it is not for ever.
    progress_at = Column(DateTime, nullable=True)
    requeues = Column(Integer, nullable=True)

    requester = relationship("User")
    filter = relationship("FinvizFilter")


class Setup(Base):
    """A collaborative trade study: the social core of the platform.
    Members converge on entry / stop-loss / profit-target."""

    __tablename__ = "setups"

    id = Column(Integer, primary_key=True)
    symbol = Column(String(20), nullable=False, index=True)
    title = Column(String(200), nullable=False)
    pattern = Column(String(80), nullable=True)        # from resources.patterns
    trend_state = Column(String(20), nullable=True)    # from resources.trend_state
    rationale = Column(Text, nullable=True)
    # The collaboratively-agreed trade decision
    entry = Column(Float, nullable=True)
    stop_loss = Column(Float, nullable=True)
    profit_target = Column(Float, nullable=True)
    # curator's marked horizontal levels (determined during the study)
    support = Column(Float, nullable=True)
    resistance = Column(Float, nullable=True)
    # per-study Discord thread (bot-created) whose messages we show on the page
    discord_thread_id = Column(String(40), nullable=True)
    status = Column(String(20), nullable=False, default="draft")  # draft|discussing|agreed|closed
    created_by = Column(Integer, ForeignKey("users.id"))
    created_at = Column(DateTime, default=_utcnow)

    author = relationship("User")
    comments = relationship(
        "Comment", back_populates="setup", cascade="all, delete-orphan"
    )


class Comment(Base):
    __tablename__ = "comments"

    id = Column(Integer, primary_key=True)
    setup_id = Column(Integer, ForeignKey("setups.id"), nullable=False)
    user_id = Column(Integer, ForeignKey("users.id"), nullable=False)
    body = Column(Text, nullable=False)
    created_at = Column(DateTime, default=_utcnow)

    setup = relationship("Setup", back_populates="comments")
    user = relationship("User")


# ───────────────────────── Discussions (v4.275, DISCUSSIONS_DESIGN.md) ─────────────────────────
# One thread per subject on Discord and / or Telegram, the members' contributions read back and kept.
# The subject is (kind, ref): a study, a curated call, a macro topic, a company, or a free topic.

DISCUSSION_KINDS = ("setup", "curated", "macro", "company", "topic", "option")   # option: v4.279, an OptionStudy


class Discussion(Base):
    __tablename__ = "discussions"

    id = Column(Integer, primary_key=True)
    kind = Column(String(20), nullable=False, index=True)          # one of DISCUSSION_KINDS
    ref = Column(String(80), nullable=True, index=True)            # the subject's key within its kind ("" for a free topic)
    title = Column(String(200), nullable=False)
    body = Column(Text, nullable=True)
    status = Column(String(20), nullable=False, default="open")    # open | closed
    created_by = Column(Integer, ForeignKey("users.id"), nullable=True)
    created_at = Column(DateTime, default=_utcnow)
    closed_at = Column(DateTime, nullable=True)
    discord_channel_id = Column(String(40), nullable=True)
    discord_thread_id = Column(String(40), nullable=True, index=True)
    telegram_chat_id = Column(String(40), nullable=True)
    telegram_topic_id = Column(String(40), nullable=True, index=True)
    last_activity_at = Column(DateTime, nullable=True)
    last_synced_at = Column(DateTime, nullable=True)
    n_contributions = Column(Integer, nullable=False, default=0)
    channel_errors = Column(JSON, nullable=True)                   # {"discord": "why", "telegram": "why"}

    creator = relationship("User", foreign_keys=[created_by])
    contributions = relationship("Contribution", back_populates="discussion", cascade="all, delete-orphan",
                                 order_by="Contribution.posted_at")


class Contribution(Base):
    __tablename__ = "contributions"
    __table_args__ = (UniqueConstraint("discussion_id", "channel", "external_id", name="uq_contribution_message"),)

    id = Column(Integer, primary_key=True)
    discussion_id = Column(Integer, ForeignKey("discussions.id"), nullable=False, index=True)
    channel = Column(String(10), nullable=False)                   # app | discord | telegram
    external_id = Column(String(60), nullable=True)                # the chat's message id (an app post: "app:<id>")
    author_external_id = Column(String(60), nullable=True)
    author_name = Column(String(120), nullable=True)
    user_id = Column(Integer, ForeignKey("users.id"), nullable=True)
    text = Column(Text, nullable=False)
    posted_at = Column(DateTime, nullable=False, default=_utcnow)
    reply_to_external_id = Column(String(60), nullable=True)
    is_opener = Column(Boolean, nullable=False, default=False)
    mirrored = Column(JSON, nullable=True)                         # an app post's ids in each chat
    media = Column(String(200), nullable=True)                     # v4.288: a photo kept under state/discussion_media/
    edited_at = Column(DateTime, nullable=True)                    # v4.288: edited in Telegram

    discussion = relationship("Discussion", back_populates="contributions")
    user = relationship("User")


class OptionStudy(Base):
    """v4.279: an option SETUP shared from the Option Finder by a moderator - the call, the stock prices it was
    judged against, the finder's figures for it, a snapshot of the chart with the Entry / Target / Worst lines,
    and the discussion (kind ``option``, ref = this id) it opened on Discord / Telegram."""
    __tablename__ = "option_studies"

    id = Column(Integer, primary_key=True)
    symbol = Column(String(20), nullable=False, index=True)
    expiry = Column(String(10), nullable=False)                   # YYYY-MM-DD
    right = Column(String(1), nullable=False, default="C")
    strike = Column(Float, nullable=False)
    spot = Column(Float, nullable=True)                           # the stock price when shared
    entry = Column(Float, nullable=True)                          # the price the calls were priced from
    entry_src = Column(String(10), nullable=True)                 # last | user
    target = Column(Float, nullable=True)
    worst = Column(Float, nullable=True)
    mode = Column(String(10), nullable=True)                      # expiry | date
    valued_on = Column(String(10), nullable=True)
    figures = Column(JSON, nullable=True)                         # the finder row: iv, oi, cost, at_target, at_worst, breakeven, be_pct, rr, roi, prob, dte
    note = Column(Text, nullable=True)                            # the moderator's words
    snapshot = Column(String(200), nullable=True)                 # file name under state/snapshots/
    discussion_id = Column(Integer, ForeignKey("discussions.id"), nullable=True, index=True)
    created_by = Column(Integer, ForeignKey("users.id"), nullable=True)
    created_at = Column(DateTime, default=_utcnow)

    discussion = relationship("Discussion")
    creator = relationship("User", foreign_keys=[created_by])


class FinvizFilter(Base):
    """A saved Finviz screener: URL + description + active flag. Moderators
    manage the list; the tickers from *active* filters form the shared
    universe everyone studies. New table -> create_all adds it safely."""

    __tablename__ = "finviz_filters"

    id = Column(Integer, primary_key=True)
    description = Column(String(200), nullable=False)
    url = Column(Text, nullable=False)
    is_active = Column(Boolean, nullable=False, default=True)
    # scheduled MATP run: the agent's poll cron runs filters that are *due*.
    run_interval = Column(String(12), nullable=False, default="off")  # off|daily|weekly|monthly|quarterly
    last_run_at = Column(DateTime, nullable=True)
    next_run_at = Column(DateTime, nullable=True, index=True)
    created_by = Column(Integer, ForeignKey("users.id"))
    created_at = Column(DateTime, default=_utcnow)

    author = relationship("User")


class SelectiveSchedule(Base):
    """Singleton schedule for the 'Selective tickers' set — the ad-hoc MATPLevel
    rows with filter_id NULL (names keyed in by hand). Mirrors FinvizFilter's
    scheduling fields so the agent's poll can refresh the manual tickers on their
    OWN cadence, independent of whether any Finviz filter is due. Exactly one row
    (id=1; see get_selective_schedule). New table -> create_all adds it safely."""

    __tablename__ = "selective_schedule"

    id = Column(Integer, primary_key=True)
    run_interval = Column(String(12), nullable=False, default="off")  # off|daily|weekly|monthly|quarterly
    last_run_at = Column(DateTime, nullable=True)
    next_run_at = Column(DateTime, nullable=True, index=True)


# interval -> days; the agent runs a filter when next_run_at <= now.
RUN_INTERVALS = {"off": None, "daily": 1, "weekly": 7, "monthly": 30, "quarterly": 91}


def get_selective_schedule(db):
    """Fetch (or lazily create) the single Selective-tickers schedule row."""
    row = db.get(SelectiveSchedule, 1)
    if row is None:
        row = SelectiveSchedule(id=1, run_interval="off")
        db.add(row)
        db.commit()
    return row


class AgentHeartbeat(Base):
    """Liveness + cron self-report from the outbound-only Nous Hermes agent.

    The agent dials OUT (it polls /api/refresh-queue + /api/due-filters and
    pushes MATP); TradeHunter can't reach into the Linux box. So on each poll
    the agent POSTs a heartbeat here — its version, the literal ``crontab -l``
    lines it's running, and its own clock — and the dashboard's /agent page
    shows online/stale + the crons. One row per agent name (upserted)."""

    __tablename__ = "agent_heartbeats"

    id = Column(Integer, primary_key=True)
    agent = Column(String(60), unique=True, nullable=False, index=True)  # e.g. "nous_hermes"
    version = Column(String(40), nullable=True)   # agent / skill version string
    crons = Column(Text, nullable=True)           # raw `hermes cron list` text (fallback)
    # structured cron jobs incl. the FULL prompt each one runs, so the /agent
    # page can show what every cron actually does (not the truncated Name):
    #   [{"id","schedule","skills","prompt","next_run","active"}]
    cron_jobs = Column(JSON, nullable=True)
    host = Column(String(120), nullable=True)     # optional hostname
    # MEASURED health from heartbeat.sh (added 2026-08-16):
    #   {agent_ok, agent_error, agent_version, gateway, disk_pct, disk_free, disk_path}
    # A beat proves the BOX is up; this proves the AGENT can actually run. The
    # 2026-08-06 outage stayed invisible for ten days precisely because the beat
    # kept landing while the agent was dead. None = an older heartbeat.sh that
    # doesn't report health yet -> the UI shows "health not reported", never a
    # false green.
    health = Column(JSON, nullable=True)
    polled_at = Column(DateTime, nullable=True)   # agent's own clock at send
    received_at = Column(DateTime, default=_utcnow)  # server clock on receipt


class IngestHealth(Base):
    """Latest parquet-ingest health report, pushed by the Hermes-side reporter
    cron (POST /api/ingest/health). The dashboard doesn't read the bars store
    over the network — Hermes prepares the report and reports in, like the agent
    heartbeat. One row (upserted by host). ``report`` holds the raw payload:
    {timeframes:[{tf,symbols,mb,newest_epoch}], generated_epoch, log_tail:[...]}.
    """

    __tablename__ = "ingest_health"

    id = Column(Integer, primary_key=True)
    host = Column(String(120), unique=True, nullable=False, index=True)
    report = Column(JSON, nullable=True)
    received_at = Column(DateTime, default=_utcnow)  # server clock on receipt


class EdgarIngestHealth(Base):
    """Latest EDGAR earnings-filing ingest report, pushed by the AI-Hermes
    reporter (POST /api/ingest/edgar). The EDGAR corpus lives on AI-Hermes
    (the Windows file server, 192.168.1.162) — the web app can't read it over
    the network, so AI-Hermes scans the corpus + looks up each ticker's
    earnings dates and reports in, exactly like the parquet IngestHealth above.
    One row (upserted by host). ``report`` holds the raw payload:
    {host, generated_epoch, root, tickers:[{ticker, latest_period,
    newest_epoch, html, md, stub_md, last_earnings, next_earnings}],
    log_tail:[...]}.
    """

    __tablename__ = "edgar_ingest_health"

    id = Column(Integer, primary_key=True)
    host = Column(String(120), unique=True, nullable=False, index=True)
    report = Column(JSON, nullable=True)
    received_at = Column(DateTime, default=_utcnow)  # server clock on receipt


class Feedback(Base):
    """Development feedback board -- collaborators comment on the build as it
    goes (not tied to a specific setup). The lightweight 'react to each part
    as it ships' surface."""

    __tablename__ = "feedback"

    id = Column(Integer, primary_key=True)
    user_id = Column(Integer, ForeignKey("users.id"), nullable=False)
    topic = Column(String(120), nullable=True)  # optional free-text label
    body = Column(Text, nullable=False)
    created_at = Column(DateTime, default=_utcnow)

    user = relationship("User")


# ---------------------------------------------------------------------------
# Research — member co-designs a research topic with the LLM (DeepSeek, called
# DIRECTLY by the dashboard for the planning chat), records the agreed plan as
# Markdown, schedules it on a per-topic hermes cron, and the Nous agent runs it
# OUTBOUND-ONLY: it polls /api/research/due, executes with its corpus + cifs,
# writes the output md to AI-Hermes, and POSTs the result back. See
# RESEARCH_DESIGN.md. Portable column types only (Postgres-upgradeable).
# ---------------------------------------------------------------------------

# topic kinds
RESEARCH_MACRO = "macro"
RESEARCH_COMPANY = "company"

# topic status lifecycle
RT_DRAFT = "draft"          # being chatted/planned
RT_PLANNED = "planned"      # a PLAN.md has been agreed
RT_SCHEDULED = "scheduled"  # a cron is registered
RT_ARCHIVED = "archived"

# run status
RUN_QUEUED = "queued"
RUN_RUNNING = "running"
RUN_OK = "ok"
RUN_ERROR = "error"


class ResearchTopic(Base):
    """A unit of research the user co-designs with the LLM and schedules."""

    __tablename__ = "research_topics"

    id = Column(Integer, primary_key=True)
    owner_id = Column(Integer, ForeignKey("users.id"), nullable=False, index=True)
    title = Column(String(200), nullable=False)
    kind = Column(String(12), nullable=False, default=RESEARCH_COMPANY)  # macro | company
    subject = Column(String(120), nullable=True)   # ticker (company) or theme (macro)
    status = Column(String(12), nullable=False, default=RT_DRAFT)
    # which inputs the agent should pull when running (JSON list: edgar/matp/bars/web)
    sources = Column(JSON, nullable=True)
    # the agreed research plan, Markdown. DB is the source of truth; the agent
    # renders this to PLAN.md in the corpus when it runs.
    plan_md = Column(Text, nullable=True)
    # cron expression for the per-topic hermes cron (null = not scheduled)
    schedule_cron = Column(String(120), nullable=True)
    enabled = Column(Boolean, nullable=False, default=True)
    created_at = Column(DateTime, default=_utcnow)
    updated_at = Column(DateTime, default=_utcnow, onupdate=_utcnow)

    owner = relationship("User")
    messages = relationship(
        "ResearchMessage", back_populates="topic",
        cascade="all, delete-orphan", order_by="ResearchMessage.seq",
    )
    runs = relationship(
        "ResearchRun", back_populates="topic",
        cascade="all, delete-orphan", order_by="ResearchRun.id.desc()",
    )


class ResearchMessage(Base):
    """One turn of the planning conversation. Rendered into PLAN.md context."""

    __tablename__ = "research_messages"

    id = Column(Integer, primary_key=True)
    topic_id = Column(Integer, ForeignKey("research_topics.id"), nullable=False, index=True)
    seq = Column(Integer, nullable=False, default=0)   # order within the topic
    role = Column(String(12), nullable=False)          # user | assistant | system
    content = Column(Text, nullable=False)
    created_at = Column(DateTime, default=_utcnow)

    topic = relationship("ResearchTopic", back_populates="messages")


class ResearchRun(Base):
    """One execution of a topic's plan by the Nous agent (outbound-only)."""

    __tablename__ = "research_runs"

    id = Column(Integer, primary_key=True)
    topic_id = Column(Integer, ForeignKey("research_topics.id"), nullable=False, index=True)
    status = Column(String(12), nullable=False, default=RUN_QUEUED)
    trigger = Column(String(12), nullable=False, default="manual")  # manual | cron
    queued_at = Column(DateTime, default=_utcnow)
    started_at = Column(DateTime, nullable=True)
    finished_at = Column(DateTime, nullable=True)
    output_md_path = Column(String(512), nullable=True)  # path in the AI-Hermes corpus
    summary = Column(Text, nullable=True)
    tokens = Column(Integer, nullable=True)
    error = Column(Text, nullable=True)

    topic = relationship("ResearchTopic", back_populates="runs")


# --------------------------------------------------------------------------
# Pattern Trainer — teach a chart pattern by example, generate a detector.
# (see dashboard_tst/PATTERN_TRAINER_DESIGN.md)
# --------------------------------------------------------------------------
PT_LEARNING = "learning"   # being taught via chat
PT_READY = "ready"         # pattern.md + detect.py generated
PT_ARCHIVED = "archived"


class Pattern(Base):
    """A user-taught chart pattern. The teaching transcript (PatternLesson) is
    distilled into a Markdown spec (`pattern_md`) + a Python detector
    (`detect_py`); both are also committed to the repo under
    strategy/patterns/<slug>/. The DB is the source of truth; the files are a
    rendered projection (per the data-handling rule)."""

    __tablename__ = "patterns"

    id = Column(Integer, primary_key=True)
    owner_id = Column(Integer, ForeignKey("users.id"), nullable=False, index=True)
    name = Column(String(120), nullable=False)
    slug = Column(String(120), nullable=False, index=True)  # filesystem-safe id
    description = Column(String(400), nullable=True)
    status = Column(String(12), nullable=False, default=PT_LEARNING)
    # last chart the user was teaching on (so the page reopens where they left)
    chart_symbol = Column(String(20), nullable=True)
    chart_timeframe = Column(String(8), nullable=True)       # daily | 3min | 1min
    pattern_md = Column(Text, nullable=True)                 # learned spec
    detect_py = Column(Text, nullable=True)                  # generated detector
    md_path = Column(String(512), nullable=True)             # committed repo path
    script_path = Column(String(512), nullable=True)
    # ---- calibration state (the D4 loop, surfaced in the trainer readiness card)
    # `detector_thresholds` is the fitted thresholds dict (merge-compatible with the
    # detector's SEED_THRESHOLDS); the detector runs with it once calibrated. The
    # rest record how good/recent that calibration is so the page can gate Promote.
    detector_thresholds = Column(JSON, nullable=True)
    detector_version = Column(String(20), nullable=True)     # __version__ at calibration
    calib_pass_rate = Column(Float, nullable=True)           # last validation-suite pass (0..1)
    calib_at = Column(DateTime, nullable=True)               # when last calibrated
    created_at = Column(DateTime, default=_utcnow)
    updated_at = Column(DateTime, default=_utcnow, onupdate=_utcnow)

    owner = relationship("User")
    lessons = relationship(
        "PatternLesson", back_populates="pattern",
        cascade="all, delete-orphan", order_by="PatternLesson.seq",
    )
    examples = relationship(
        "PatternExample", back_populates="pattern",
        cascade="all, delete-orphan", order_by="PatternExample.created_at",
    )


class PatternExample(Base):
    """A saved teaching example for a pattern: a chart region the user DREW (or
    corrected) on the chart by direct manipulation — never typed. The canonical
    labelling UX is drag-to-label (DETECTOR_DESIGN.md): the user drags the
    resistance + support trendlines on the chart; the geometry is stored here and
    the numeric features are DERIVED from it (the user never types thresholds).

    `kind` is the label polarity (positive = is the pattern; negative = a rejected
    near-miss — both are needed to calibrate). `geometry` is the drawn shape
    (trendline endpoints) the calibrator reads features from."""

    __tablename__ = "pattern_examples"

    id = Column(Integer, primary_key=True)
    pattern_id = Column(Integer, ForeignKey("patterns.id"), nullable=False, index=True)
    symbol = Column(String(20), nullable=False)
    timeframe = Column(String(8), nullable=False)            # daily | 5min | 3min | 1min
    start_t = Column(String(32), nullable=False)             # ISO window bound
    end_t = Column(String(32), nullable=False)
    n_bars = Column(Integer, nullable=True)
    # label polarity — the calibration bridge (positives + rejected near-misses)
    kind = Column(String(10), nullable=False, default="positive")  # positive | negative
    # the drawn shape: {"resistance": {t0,p0,t1,p1}, "support": {t0,p0,t1,p1}}.
    # Features (slope/R²/touches/contraction) are computed FROM this, not typed.
    geometry = Column(JSON, nullable=True)
    label = Column(String(120), nullable=True)               # optional user label
    note = Column(Text, nullable=True)
    created_at = Column(DateTime, default=_utcnow)

    pattern = relationship("Pattern", back_populates="examples")


class PatternLesson(Base):
    """One turn of the teaching conversation. `marked` records which chart
    region (symbol/timeframe/time-range) the user was pointing at for that
    turn, so the bars can be re-loaded and injected as context."""

    __tablename__ = "pattern_lessons"

    id = Column(Integer, primary_key=True)
    pattern_id = Column(Integer, ForeignKey("patterns.id"), nullable=False, index=True)
    seq = Column(Integer, nullable=False, default=0)
    role = Column(String(12), nullable=False)               # user | assistant | system
    content = Column(Text, nullable=False)
    marked = Column(JSON, nullable=True)                    # {symbol, timeframe, start, end, n}
    created_at = Column(DateTime, default=_utcnow)

    pattern = relationship("Pattern", back_populates="lessons")


# ── Company Analysis (per-ticker dossier) ──────────────────────────────────────
# See dashboard_tst/COMPANY_ANALYSIS_DESIGN.md. One row per (symbol, section):
# a fixed-section, sourced, per-ticker analysis. Content is agent-generated (from
# EDGAR + industry knowledge) or moderator-edited; every section carries provenance.
CA_BUSINESS_MODEL = "business_model"
CA_SEGMENT = "segment"
CA_COMPETITIVE = "competitive"
CA_SUPPLIERS = "suppliers"
CA_KPI = "kpi"
CA_SECTIONS = (CA_BUSINESS_MODEL, CA_SEGMENT, CA_COMPETITIVE, CA_SUPPLIERS, CA_KPI)
CA_SECTION_LABELS = {
    CA_BUSINESS_MODEL: "Business Model",
    CA_SEGMENT: "Business Segment",
    CA_COMPETITIVE: "Competitive Analysis",
    CA_SUPPLIERS: "Suppliers",
    CA_KPI: "Key Metrics (KPI)",
}


class CompanyAnalysis(Base):
    __tablename__ = "company_analysis"

    id = Column(Integer, primary_key=True)
    symbol = Column(String(20), nullable=False, index=True)
    section = Column(String(32), nullable=False)   # one of CA_SECTIONS
    body = Column(Text, nullable=True)             # long-form prose (qualitative sections)
    content = Column(JSON, nullable=True)          # structured payload (tables/lists/tiers/scorecard)
    sources = Column(JSON, nullable=True)          # [{title, url, accession, kind}]
    source_kind = Column(String(16), nullable=False, default="manual")  # manual | agent | feed
    confidence = Column(String(16), nullable=True)  # high | medium | low (esp. inferred tier-2)
    industry = Column(String(80), nullable=True)   # classified industry (drives templates/peers)
    as_of = Column(DateTime, default=_utcnow)
    updated_by = Column(String(120), nullable=True)

    __table_args__ = (
        UniqueConstraint("symbol", "section", name="uq_company_analysis_symbol_section"),
    )


# Macro board sections — the fixed top-down taxonomy behind /macro. Ordered;
# the left rail renders them in this order and the keys are the URL segments.
MACRO_SECTIONS = (
    "policy_rates",
    "growth_inflation",
    "internals",
    "cross_asset",
    "global_geo",
    "liquidity",
)
MACRO_SECTION_LABELS = {
    "policy_rates": "Monetary policy & rates",
    "growth_inflation": "Growth & inflation data",
    "internals": "Market internals",
    "cross_asset": "Cross-asset signals",
    "global_geo": "Global & geopolitical",
    "liquidity": "Liquidity & positioning",
}
MACRO_SECTION_BLURBS = {
    "policy_rates": "FOMC path, the curve, real yields",
    "growth_inflation": "CPI/PCE, payrolls, ISM, GDP",
    "internals": "VIX, breadth, credit spreads",
    "cross_asset": "Dollar, bonds, commodities",
    "global_geo": "Overnight tape, central banks, policy risk",
    "liquidity": "Balance sheet, issuance, seasonality",
}


class MacroAnalysis(Base):
    """One row per macro SECTION — the written analysis behind the /macro board.

    Same shape and lifecycle as CompanyAnalysis (agent-pushed or
    moderator-edited, carrying provenance), minus the symbol: macro sections are
    a fixed global taxonomy, not per-ticker. The computed parts of a section (the
    cross-asset strip, breadth) are NOT stored here — they're derived live on
    render, so they can never go stale in the database.
    """

    __tablename__ = "macro_analysis"

    id = Column(Integer, primary_key=True)
    section = Column(String(32), unique=True, nullable=False, index=True)  # MACRO_SECTIONS
    body = Column(Text, nullable=True)             # long-form prose
    content = Column(JSON, nullable=True)          # structured payload (tables/lists)
    sources = Column(JSON, nullable=True)          # [{title, url, kind}]
    source_kind = Column(String(16), nullable=False, default="manual")  # manual | agent | feed
    confidence = Column(String(16), nullable=True)  # high | medium | low
    as_of = Column(DateTime, default=_utcnow)
    updated_by = Column(String(120), nullable=True)


class MacroIndicator(Base):
    """Definition of ONE tracked macro series — the "Track" step of the study loop.

    Definitions live in the DB (not code) so the indicator set is a trading
    judgement the user can revise without a deploy. See MACRO_STUDY_DESIGN.md.
    """

    __tablename__ = "macro_indicators"

    id = Column(Integer, primary_key=True)
    key = Column(String(40), unique=True, nullable=False, index=True)   # e.g. "t10y2y"
    section = Column(String(32), nullable=False, index=True)            # MACRO_SECTIONS
    label = Column(String(120), nullable=False)
    source = Column(String(12), nullable=False)        # fred | yahoo | computed
    source_ref = Column(String(60), nullable=True)     # FRED series id / Yahoo symbol
    unit = Column(String(20), nullable=True)           # %, index, $bn …
    # How to READ the stored level. Readings always hold the raw source value;
    # transforms are applied at read time so the store stays source-of-truth.
    transform = Column(String(10), nullable=False, default="level")     # level | yoy | mom
    higher_is = Column(String(12), nullable=True)      # risk_on | risk_off | neutral
    note = Column(Text, nullable=True)                 # provenance / caveat shown in the UI
    sort = Column(Integer, nullable=False, default=0)
    active = Column(Boolean, nullable=False, default=True)


class MacroReading(Base):
    """One observation of one indicator — the series behind the sparkline.

    Same shape as MATPHistory (the proven time-series pattern here). `vintage`
    carries the as-published date for revisable macro data so a future
    point-in-time backfill can avoid lookahead; null = final/unrevised.
    """

    __tablename__ = "macro_readings"

    id = Column(Integer, primary_key=True)
    indicator_key = Column(String(40), nullable=False, index=True)
    as_of = Column(DateTime, nullable=False, index=True)
    value = Column(Float, nullable=False)
    vintage = Column(DateTime, nullable=True)

    __table_args__ = (
        UniqueConstraint("indicator_key", "as_of", name="uq_macro_reading_key_asof"),
    )


class UserWatchlist(Base):
    """A ticker one user has starred — the per-user "My Watchlist".

    Deliberately just (user, symbol): the ticker's DATA (MATP/MBP, trend, signal)
    still lives in MATPLevel, shared by everyone. This table only records WHOSE
    list a symbol is on, so starring never duplicates market data and a symbol
    with no MATPLevel row yet can still be tracked (the board renders it with a
    live price and blank target columns until an MATP run fills it in).

    Scoping is by user_id on every read and write — one member can never see or
    modify another's list. Cascade-deletes with the user.
    """

    __tablename__ = "user_watchlist"

    id = Column(Integer, primary_key=True)
    user_id = Column(Integer, ForeignKey("users.id", ondelete="CASCADE"),
                     nullable=False, index=True)
    symbol = Column(String(20), nullable=False, index=True)
    note = Column(Text, nullable=True)          # optional "why I'm watching this"
    created_at = Column(DateTime, default=_utcnow)

    user = relationship("User")

    __table_args__ = (
        UniqueConstraint("user_id", "symbol", name="uq_user_watchlist_user_symbol"),
    )


class ChartDrawing(Base):
    """One user's chart drawings for one symbol — the shapes they drew on the
    price chart (horizontal lines, trend lines, rectangle zones).

    **One row per (user, symbol), holding the whole shape list as JSON.** The
    client already edits the list as a unit (draw / erase / clear-all rewrite the
    array), and nothing ever queries an individual shape, so a row-per-shape
    would only add write churn and a join for no query benefit. ``JSON`` is a
    portable column type — same code on SQLite and Postgres.

    Shape schema (validated server-side in routes/drawings.py):
      {"type": "hline", "p": <price>}
      {"type": "tline"|"rect", "a": {t, o, p}, "b": {t, o, p}}
      {"type": "trade", "a": {t, o, p=entry}, "b": {t, o, p}, "sl": <price>,
       "pt": <price>, "lvl": <price>, "kind": "support"|"resistance",
       "off": <pct>, "rr": <reward multiple>}
    A trade setup is DERIVED, not four loose prices: ``lvl`` is the support or
    resistance it hangs off, ``off`` how far the entry sits from it, and ``rr``
    the target's multiple of the stop distance. ``sl`` is an absolute price (a
    stop belongs to chart structure, not to the entry) and ``pt`` the resulting
    target, stored so a reader that does not re-derive still sees the plan.
    Everything but a/b is optional — setups saved before this recover it from the
    prices (routes/drawings.py, _price_chart.html).
    where a point is date-anchored: ``t`` = the nearest candle's date, ``o`` = a
    fractional offset in bar-units from it, ``p`` = the price. Anchoring to a
    DATE (not a logical bar index) keeps a shape glued to the same spot when
    tomorrow's bar arrives or the history window slides.

    Scoping is by user_id on every read and write — one member can never see or
    modify another's drawings. Cascade-deletes with the user.
    """

    __tablename__ = "chart_drawings"

    id = Column(Integer, primary_key=True)
    user_id = Column(Integer, ForeignKey("users.id", ondelete="CASCADE"),
                     nullable=False, index=True)
    symbol = Column(String(20), nullable=False, index=True)
    shapes = Column(JSON, nullable=False, default=list)
    updated_at = Column(DateTime, default=_utcnow, onupdate=_utcnow)

    user = relationship("User")

    __table_args__ = (
        UniqueConstraint("user_id", "symbol", name="uq_chart_drawing_user_symbol"),
    )


class CalSubscription(Base):
    """v4.304 (CALENDAR_ALERTS_DESIGN.md §2.1): what a member ticked on the Calendar page - a release by TITLE
    (``kind`` = econ, every month's print) or a ticker (``kind`` = earn, every quarter). One row per
    (member, kind, key)."""

    __tablename__ = "cal_subscriptions"

    id = Column(Integer, primary_key=True)
    user_id = Column(Integer, ForeignKey("users.id", ondelete="CASCADE"), nullable=False, index=True)
    kind = Column(String(8), nullable=False)                       # econ | earn
    key = Column(String(120), nullable=False)                      # the release title | the ticker
    created_at = Column(DateTime, default=_utcnow)

    user = relationship("User")

    __table_args__ = (UniqueConstraint("user_id", "kind", "key", name="uq_cal_sub_user_kind_key"),)


class CalAlertSend(Base):
    """v4.304 (CALENDAR_ALERTS_DESIGN.md §2.2): one row per digest that went out (or failed, or had nothing to
    say), keyed ``"<day>:<scope>:<channel>:<user_id or 0>"`` so a restart never repeats a day's digest."""

    __tablename__ = "cal_alert_sends"

    id = Column(Integer, primary_key=True)
    key = Column(String(80), nullable=False, unique=True)
    day = Column(String(10), nullable=False, index=True)           # the US market date
    scope = Column(String(10), nullable=False)                     # macro | earn | member
    channel = Column(String(10), nullable=False)                   # telegram | discord
    user_id = Column(Integer, ForeignKey("users.id", ondelete="CASCADE"), nullable=True)
    status = Column(String(10), nullable=False)                    # sent | error | skipped
    error = Column(Text, nullable=True)
    sent_at = Column(DateTime, nullable=True)


class OptionSpread(Base):
    """A vertical option spread the member is tracking, so the platform can grade
    it against the management rule every time they look.

    Scope: **tracking, not execution.** Nothing here places, modifies or cancels an
    order — the fill happens in TWS by the user's own hand. These rows record what
    they say they opened so the delta line can be watched against it.

    Legs are stored as plain numbers rather than IBKR conIds because the contract
    is re-resolved from (symbol, expiry, strike) on each refresh anyway, and that
    keeps a tracked trade readable if TWS is off or the account changes.
    """

    __tablename__ = "option_spreads"

    id = Column(Integer, primary_key=True)
    user_id = Column(Integer, ForeignKey("users.id", ondelete="CASCADE"),
                     nullable=False, index=True)
    symbol = Column(String(20), nullable=False, index=True)
    strategy = Column(String(24), nullable=False, default="bull_put")
    expiry = Column(String(10), nullable=False)          # YYYY-MM-DD
    short_strike = Column(Float, nullable=False)
    long_strike = Column(Float, nullable=False)
    credit = Column(Float, nullable=True)                # per share, at entry
    contracts = Column(Integer, nullable=False, default=1)
    entry_delta = Column(Float, nullable=True)           # short-put delta at entry
    opened_at = Column(DateTime, default=_utcnow)
    status = Column(String(12), nullable=False, default="open")   # open | closed
    closed_at = Column(DateTime, nullable=True)
    note = Column(Text, nullable=True)

    # Per-trade overrides of the member's own exit lines (NULL = use their
    # default from User.prefs, which itself falls back to the playbook).
    # Per-trade because the line is a function of the trade, not only of the
    # trader: a name held through an earnings print earns a tighter delta than
    # the same member's quiet index spread, and forcing one number on both
    # guarantees the tighter one gets loosened rather than the loose one tightened.
    roll_delta = Column(Float, nullable=True)        # e.g. 0.30
    loss_stop_pct = Column(Float, nullable=True)     # PERCENT of max loss, e.g. 20.0
    # Two more lines (v4.62), same NULL-means-default convention:
    #   profit_target_pct — close once this PERCENT of the credit is captured
    #   dte_floor         — close/roll at this many days left regardless of P/L
    profit_target_pct = Column(Float, nullable=True)   # e.g. 50.0
    dte_floor = Column(Integer, nullable=True)         # e.g. 21

    # Per-leg entry capture (v4.62). The member fills each leg at its own price
    # in the broker; storing both makes the credit a DERIVED number (short minus
    # long) instead of a typed one, and keeps the fill legible later ("sold the
    # 205 at 4.04, bought the 195 at 2.19") when the trade is reviewed.
    short_price = Column(Float, nullable=True)         # per share, what the short leg sold for
    long_price = Column(Float, nullable=True)          # per share, what the long leg cost
    # Greeks at entry, taken from the chain when the trade is recorded — the
    # baseline every later daily check is read against. ``entry_delta`` above is
    # the older Options-tab field for the short leg; kept for that path.
    short_entry_delta = Column(Float, nullable=True)   # absolute
    long_entry_delta = Column(Float, nullable=True)    # absolute
    entry_iv = Column(Float, nullable=True)            # short leg IV at entry

    user = relationship("User")
    checks = relationship("SpreadCheck", back_populates="spread",
                          cascade="all, delete-orphan",
                          order_by="SpreadCheck.checked_on")


class SpreadCheck(Base):
    """One day's monitoring snapshot of one tracked spread.

    Written by the daily sweep (and by any manual refresh) so the Portfolio page
    can show a HISTORY rather than only a current state. That history is the
    point: "delta 0.28" means very little on its own and a great deal next to
    0.11, 0.14, 0.19, 0.28 — the second is a trade walking towards its strike,
    and only the series shows it.

    Quotes are stored as taken, never recomputed on read, so a row always says
    what was actually seen that day even after the rules change underneath it.

    One row per (spread, day): a re-check on the same day UPDATES rather than
    appends, so opening the page ten times does not manufacture ten data points.
    """

    __tablename__ = "spread_checks"
    __table_args__ = (UniqueConstraint("spread_id", "checked_on",
                                       name="uq_spread_check_day"),)

    id = Column(Integer, primary_key=True)
    spread_id = Column(Integer, ForeignKey("option_spreads.id", ondelete="CASCADE"),
                       nullable=False, index=True)
    checked_on = Column(String(10), nullable=False, index=True)   # YYYY-MM-DD (ET)

    spot = Column(Float, nullable=True)
    short_delta = Column(Float, nullable=True)      # absolute value
    short_iv = Column(Float, nullable=True)
    mark = Column(Float, nullable=True)             # cost to close, per share, at mid
    pl = Column(Float, nullable=True)               # unrealised $, negative = losing
    loss_pct = Column(Float, nullable=True)         # fraction of MAX loss used, 0..n
    dte = Column(Integer, nullable=True)
    # Fuller daily greeks (v4.62). Short delta above stays the graded number;
    # these give the position's whole shape for the day.
    long_delta = Column(Float, nullable=True)       # absolute
    net_delta = Column(Float, nullable=True)        # position delta in SHARES (+ = long the stock)
    theta = Column(Float, nullable=True)            # position theta, $ per day (+ = earning)
    long_iv = Column(Float, nullable=True)
    profit_pct = Column(Float, nullable=True)       # fraction of the credit captured, can be < 0

    state = Column(String(10), nullable=False, default="UNKNOWN")  # OK|WATCH|ROLL|CLOSE|TAKE|UNKNOWN|EXPIRED
    action = Column(Text, nullable=True)
    # "cboe" (server sweep) or "bridge" (the member's own TWS). Kept because the
    # two can legitimately disagree by a hair and a row that cannot say where its
    # delta came from is a row you cannot argue with.
    source = Column(String(12), nullable=False, default="cboe")
    error = Column(Text, nullable=True)
    created_at = Column(DateTime, default=_utcnow)

    spread = relationship("OptionSpread", back_populates="checks")


class IVScanItem(Base):
    """One ticker on a member's IV Rank watchlist (Options > IV Rank).

    The list is the member's own TWS scanner output - US stocks sorted by 52-week
    IV rank above a threshold, with price and volume floors - pulled through the
    local IBKR bridge by the member's browser and posted here. Per member, because
    the scan, the criteria and the broker are theirs. ``pos`` is the order TWS
    returned (highest IV rank first). The IV figures are read afterwards, one
    ticker at a time, from a year of daily implied volatility in the same TWS.
    """

    __tablename__ = "iv_scan_items"
    __table_args__ = (UniqueConstraint("user_id", "symbol", name="uq_iv_scan_user_symbol"),)

    id = Column(Integer, primary_key=True)
    user_id = Column(Integer, ForeignKey("users.id", ondelete="CASCADE"),
                     nullable=False, index=True)
    symbol = Column(String(20), nullable=False, index=True)
    pos = Column(Integer, nullable=False, default=0)
    scanned_at = Column(DateTime, nullable=True)
    iv_rank = Column(Float, nullable=True)        # 0..100
    iv_pct = Column(Float, nullable=True)         # percentile, 0..100
    iv_current = Column(Float, nullable=True)     # percent
    iv_at = Column(DateTime, nullable=True)       # when the IV figures were read


class IVHistory(Base):
    """One day's 30-day implied volatility for one underlying, in PERCENT.

    The spread screener's IV-percentile column needs a year of these per symbol,
    and nobody serves that for free per day - Cboe gives today's ``iv30`` only.
    So the nightly scan files today's reading here for every symbol it touches,
    and the percentile is computed from this table. ``source`` records where a
    row came from: ``cboe`` (the nightly scan) or ``ibkr`` (the one-off seeder in
    deploy/iv_seed_ibkr.py, which backfills a year from IB Gateway on Hermes so
    the column is right from day one instead of after a year of accumulation).
    """

    __tablename__ = "iv_history"
    __table_args__ = (UniqueConstraint("symbol", "on", name="uq_iv_history_day"),)

    id = Column(Integer, primary_key=True)
    symbol = Column(String(20), nullable=False, index=True)
    on = Column(String(10), nullable=False, index=True)       # YYYY-MM-DD (ET)
    iv30 = Column(Float, nullable=False)                      # percent, e.g. 33.7
    spot = Column(Float, nullable=True)
    source = Column(String(12), nullable=False, default="cboe")
    created_at = Column(DateTime, default=_utcnow)


class SpreadScan(Base):
    """One run of the nightly bull-put-spread scan: when, how wide, how it went.
    The page shows the latest row as its freshness pill."""

    __tablename__ = "spread_scans"

    id = Column(Integer, primary_key=True)
    scan_on = Column(String(10), nullable=False, index=True)  # ET date the chains describe
    started_at = Column(DateTime, default=_utcnow)
    finished_at = Column(DateTime, nullable=True)
    symbols = Column(Integer, nullable=False, default=0)
    priced = Column(Integer, nullable=False, default=0)       # symbols with a usable chain
    candidates = Column(Integer, nullable=False, default=0)
    errors = Column(Integer, nullable=False, default=0)
    note = Column(Text, nullable=True)


class SpreadCandidate(Base):
    """One bull put spread the nightly scan found on one underlying.

    Every Barchart "Bull Put Spread" screen column is here as a column, so the
    page filters with plain WHERE clauses instead of re-deriving numbers, and
    a candidate reads the same whichever filter found it. Leg 1 is the SHORT
    put (the one Barchart's Volume/OI/Moneyness "Leg 1" refer to), leg 2 the
    LONG put below it. Rows are replaced per ``scan_on``; only the last few
    days are kept.
    """

    __tablename__ = "spread_candidates"
    __table_args__ = (
        Index("ix_spread_cand_scan_symbol", "scan_on", "symbol"),
    )

    id = Column(Integer, primary_key=True)
    scan_on = Column(String(10), nullable=False, index=True)
    symbol = Column(String(20), nullable=False)
    spot = Column(Float, nullable=False)
    expiry = Column(String(10), nullable=False)
    dte = Column(Integer, nullable=False)
    monthly = Column(Boolean, nullable=False, default=False)  # third-Friday expiry
    iv30 = Column(Float, nullable=True)                       # percent
    iv_pct = Column(Float, nullable=True)                     # percentile 0..100, None = not enough history
    iv_n = Column(Integer, nullable=True)                     # observations behind iv_pct

    short_strike = Column(Float, nullable=False)
    long_strike = Column(Float, nullable=False)
    width = Column(Float, nullable=False)
    moneyness = Column(Float, nullable=False)     # (strike - spot) / spot * 100, negative = OTM put
    short_bid = Column(Float, nullable=True)
    short_ask = Column(Float, nullable=True)
    long_bid = Column(Float, nullable=True)
    long_ask = Column(Float, nullable=True)
    credit = Column(Float, nullable=True)         # short_bid - long_ask: what you can actually get
    credit_mid = Column(Float, nullable=True)     # mid - mid
    credit_pct = Column(Float, nullable=True)     # credit / width * 100
    max_loss = Column(Float, nullable=True)       # per contract, $
    short_delta = Column(Float, nullable=True)    # absolute
    long_delta = Column(Float, nullable=True)     # absolute
    otm_prob = Column(Float, nullable=True)       # (1 - short_delta) * 100
    short_iv = Column(Float, nullable=True)       # fraction as the chain gives it
    short_vol = Column(Integer, nullable=True)
    short_oi = Column(Integer, nullable=True)
    long_vol = Column(Integer, nullable=True)
    long_oi = Column(Integer, nullable=True)
    earnings = Column(String(10), nullable=True)  # next earnings date if known
    earnings_before_expiry = Column(Boolean, nullable=False, default=False)
    created_at = Column(DateTime, default=_utcnow)


class CompanyGuidance(Base):
    """One forward-guidance figure a company issued, as stated in an SEC filing.

    Rows are pushed by the Nous agent's ``guidance`` skill, which reads the 8-K
    item-2.02 press release and separates guidance from results -- a judgement a
    regex cannot make, since "revenue grew 5.9%" and "we expect revenue growth of
    5.9%" are lexically near-identical (measured: a regex extractor scored 7/15
    with false positives on NVDA's and WMT's results tables).

    ``sentence`` and ``source_url`` are NOT decoration: every number must be
    traceable to the exact wording in the filing it came from, so a figure can be
    audited -- and so an LLM can never quietly invent one. A row whose value does
    not appear in its own sentence is a bug, not a rounding difference.

    Grain: one row per (symbol, period, metric, basis). "period" is the fiscal
    period being GUIDED (e.g. FY2027-Q3), not the period being reported.
    """

    __tablename__ = "company_guidance"

    id = Column(Integer, primary_key=True)
    symbol = Column(String(20), nullable=False, index=True)
    period = Column(String(20), nullable=False)        # guided period, e.g. "FY2027-Q3"
    filed = Column(String(10), nullable=True)          # filing date, ISO
    metric = Column(String(40), nullable=False)        # revenue | gross_margin | eps | ...
    basis = Column(String(20), nullable=True)          # GAAP | non-GAAP | None
    unit = Column(String(20), nullable=True)           # USD_B | percent | USD_per_share
    low = Column(Float, nullable=True)
    mid = Column(Float, nullable=True)
    high = Column(Float, nullable=True)
    sentence = Column(Text, nullable=True)             # verbatim source wording
    source_url = Column(Text, nullable=True)           # exact exhibit URL
    accession = Column(String(30), nullable=True)      # SEC accession number
    created_at = Column(DateTime, default=_utcnow)
    updated_at = Column(DateTime, default=_utcnow, onupdate=_utcnow)

    __table_args__ = (
        UniqueConstraint("symbol", "period", "metric", "basis",
                         name="uq_company_guidance_row"),
    )


class RRGPoint(Base):
    """One sector's REAL RRG coordinate, as published by the RRG chart itself.

    The panel used to always compute its own JdK approximation, and an
    approximation cannot be relied on to agree with the licensed indicator: on
    2026-09-04 Energy read Weakening here (101.89 / 99.27) while the chart said
    Improving (98.02 / 101.34). JdK RS-Ratio / RS-Momentum is proprietary to RRG
    Research, so the gap is structural, not a tuning problem.

    When a fresh row exists for (symbol, timeframe) the panel uses it and says so;
    otherwise it falls back to the computed approximation and says THAT. Either
    way the panel is honest about which number the reader is looking at.

    ``as_of`` is the date the RRG itself is stamped with, not when we stored it --
    staleness is a property of the data, not of the fetch.
    """

    __tablename__ = "rrg_points"

    id = Column(Integer, primary_key=True)
    symbol = Column(String(20), nullable=False, index=True)   # our ETF ticker, e.g. XLE
    timeframe = Column(String(10), nullable=False)            # daily | weekly
    as_of = Column(String(10), nullable=False)                # the RRG's own date, ISO
    rs_ratio = Column(Float, nullable=False)
    rs_momentum = Column(Float, nullable=False)
    source = Column(String(20), nullable=False, default="optuma")
    updated_at = Column(DateTime, default=_utcnow, onupdate=_utcnow)

    __table_args__ = (
        UniqueConstraint("symbol", "timeframe", name="uq_rrg_point_symbol_tf"),
    )


class CuratedTicker(Base):
    """One ticker a member has curated: a dated plan with entry, stop and target.

    This is a WATCH-AND-JUDGE record, not a position. It stores only what the
    member decided and when -- nothing about what the market subsequently did. The
    trigger date, whether it is still running, and the P/L are all recomputed from
    daily bars on every read (``services.curated``), so they can never drift out of
    sync with prices the way a cached outcome column would, and correcting a level
    silently re-judges the whole history of that idea.

    ``curated_on`` is the date the call was made and is the anchor for everything:
    only bars from that day forward can trigger it. Storing it as a string keeps
    the date arithmetic identical across SQLite and Postgres (the house convention
    for ISO dates elsewhere in this file).

    Direction is not a column -- it is implied by the levels. A stop below the
    entry is a long, above it a short. One less field to contradict itself.

    Scoped by user_id on every read and write; cascade-deletes with the user.
    """

    __tablename__ = "curated_tickers"

    id = Column(Integer, primary_key=True)
    user_id = Column(Integer, ForeignKey("users.id", ondelete="CASCADE"),
                     nullable=False, index=True)
    symbol = Column(String(20), nullable=False, index=True)
    curated_on = Column(String(10), nullable=False)   # ISO date the call was made
    entry = Column(Float, nullable=False)
    stop = Column(Float, nullable=False)
    target = Column(Float, nullable=False)
    note = Column(Text, nullable=True)                # optional "why this one"
    created_at = Column(DateTime, default=_utcnow)
    updated_at = Column(DateTime, default=_utcnow, onupdate=_utcnow)

    user = relationship("User")


class CuratedRevision(Base):
    """One recorded state of a curated call — the audit trail behind the levels.

    A curated call is a judgement, and judgements get revised: the stop is tightened,
    the target is moved. Overwriting the row would quietly rewrite what was actually
    decided, so every version is kept and the CuratedTicker row simply carries the
    current one. The first revision is written when the call is created, so the
    history is complete from the start rather than beginning at the first edit.

    ``curated_on`` is deliberately NOT here: the date is the anchor every trigger
    test is measured from and cannot be revised, so it belongs to the call, not to a
    version of it. The symbol is stored per revision because a typo in the ticker is
    a legitimate correction, and the history has to say what it used to read.

    Clicking a revision replays its three levels on the chart, so these rows must
    keep the numbers as entered, never rounded or normalised.
    """

    __tablename__ = "curated_revisions"

    id = Column(Integer, primary_key=True)
    curated_id = Column(Integer, ForeignKey("curated_tickers.id", ondelete="CASCADE"),
                        nullable=False, index=True)
    symbol = Column(String(20), nullable=False)
    entry = Column(Float, nullable=False)
    stop = Column(Float, nullable=False)
    target = Column(Float, nullable=False)
    note = Column(Text, nullable=True)
    source = Column(String(20), nullable=False, default="edit")  # created | edit | chart
    created_at = Column(DateTime, default=_utcnow)


# ───────────────────────── Options module (OPTIONS_MODULE_DESIGN.md Part II) ─────────────────────────
# Nine tables created by ONE migration (alembic/versions/f4a5b6c7d8e9_options_module.py).
# Read and written only through services/option_store.py (signal / snapshot / iv_daily),
# services/job_runs.py (option_jobs) and the Positions and Telegram services. Units, once:
# per-contract ``iv`` is a FRACTION (0.3585); per-day vol statistics are PERCENT (35.85);
# every day key is an ET trading date string (spread_monitor.et_today()).


class OptionBasket(Base):
    """A ticker one member (or the system) studies on the Options page.

    Separate from ``user_watchlist``: a different cadence (a nightly chain snapshot,
    1.5 s of Cboe pacing each) and a different cost, so adding a name here is a
    deliberate act. ``owner_key`` is ``f"u{user_id}"`` or ``"system"`` so the unique
    constraint works without a NULL ``user_id`` (NULLs are distinct in a UNIQUE on
    both SQLite and Postgres). A member's basket caps at ``MAX_BASKET = 60``.
    """

    __tablename__ = "option_basket"
    __table_args__ = (UniqueConstraint("owner_key", "symbol",
                                       name="uq_option_basket_owner_symbol"),)

    id = Column(Integer, primary_key=True)
    user_id = Column(Integer, ForeignKey("users.id", ondelete="CASCADE"),
                     nullable=True, index=True)
    owner_key = Column(String(16), nullable=False, index=True)      # "u<id>" | "system"
    symbol = Column(String(20), nullable=False, index=True)
    source = Column(String(12), nullable=False, default="typed")
    #   typed | paste | watchlist | ivscan_list | ivscan_scan | scanner | screener | sector | positions | system
    note = Column(Text, nullable=True)
    active = Column(Boolean, nullable=False, default=True)         # off = kept, not fetched
    added_on = Column(String(10), nullable=False)                   # ET date (YYYY-MM-DD)
    pos = Column(Integer, nullable=False, default=0)                # the member's display order
    created_at = Column(DateTime, default=_utcnow)

    user = relationship("User")


class OptionChainSnapshot(Base):
    """One contract's quote and greeks as seen at one snapshot.

    The per-symbol-day header (spot, iv30, as_of, source, counts) lives in
    ``iv_daily``, so this table is pure contract rows. Rows are replaced per
    ``(symbol, snap_on, kind)``. ``kind`` is ``eod`` or ``intraday`` ONLY: a live
    (bridge) chain is graded in-request and never written here. ``iv`` is a
    FRACTION; ``oi`` / ``volume`` None means the feed did not say (never 0).
    """

    __tablename__ = "option_chain_snapshot"
    __table_args__ = (
        Index("ix_ocs_symbol_day_kind", "symbol", "snap_on", "kind"),
        Index("ix_ocs_lookup", "symbol", "snap_on", "expiry", "right", "strike"),
        Index("ix_ocs_snap_on", "snap_on"),
    )

    id = Column(Integer, primary_key=True)
    symbol = Column(String(20), nullable=False)
    snap_on = Column(String(10), nullable=False)        # ET date the chain describes
    kind = Column(String(10), nullable=False, default="eod")    # eod | intraday
    source = Column(String(12), nullable=False, default="cboe")
    expiry = Column(String(10), nullable=False)
    dte = Column(Integer, nullable=False)
    right = Column(String(1), nullable=False)           # C | P
    strike = Column(Float, nullable=False)
    bid = Column(Float, nullable=True)
    ask = Column(Float, nullable=True)
    mid = Column(Float, nullable=True)
    last = Column(Float, nullable=True)
    bid_size = Column(Integer, nullable=True)
    ask_size = Column(Integer, nullable=True)
    iv = Column(Float, nullable=True)                   # FRACTION
    delta = Column(Float, nullable=True)
    gamma = Column(Float, nullable=True)
    theta = Column(Float, nullable=True)
    vega = Column(Float, nullable=True)
    rho = Column(Float, nullable=True)
    theo = Column(Float, nullable=True)
    oi = Column(Integer, nullable=True)
    volume = Column(Integer, nullable=True)
    prev_close = Column(Float, nullable=True)


class IVDaily(Base):
    """One underlying, one ET day: the chain header plus every derived vol statistic.

    Grows from ``iv_history`` (the backfill) and from every nightly snapshot; the
    IBKR "Live" bootstrap fills a year of past days (``source='ibkr'``) without
    overwriting a day the server read itself. Per-day statistics are PERCENT (the
    ``iv_history`` unit). Column names match the keys of ``signal.iv`` so the engine
    copies, not maps.
    """

    __tablename__ = "iv_daily"
    __table_args__ = (UniqueConstraint("symbol", "on", name="uq_iv_daily_day"),
                      Index("ix_iv_daily_symbol_on", "symbol", "on"))

    id = Column(Integer, primary_key=True)
    symbol = Column(String(20), nullable=False, index=True)
    on = Column(String(10), nullable=False, index=True)
    kind = Column(String(10), nullable=False, default="eod")     # eod | intraday | history
    source = Column(String(12), nullable=False, default="cboe")  # cboe | alpaca | ibkr | iv_history
    as_of = Column(DateTime, nullable=True)                      # feed timestamp, naive UTC
    spot = Column(Float, nullable=True)
    iv30 = Column(Float, nullable=True)          # the series the rank is computed on (pct)
    iv30_src = Column(String(8), nullable=True)  # cboe | atm | ibkr - which figure iv30 holds
    atm_iv30 = Column(Float, nullable=True)      # our own constant-maturity ATM IV (pct)
    hv20 = Column(Float, nullable=True)          # pct
    hv60 = Column(Float, nullable=True)          # pct
    iv_hv_premium = Column(Float, nullable=True)   # iv30 / hv20, a unitless RATIO, never vol points
    iv_rank = Column(Float, nullable=True)       # 0..100
    iv_pct = Column(Float, nullable=True)        # 0..100
    iv_n = Column(Integer, nullable=True)        # observations behind rank / pct
    iv_state = Column(String(8), nullable=True)  # none | forming | pct_only | rank_ok | ok
    iv_lo = Column(Float, nullable=True)         # window min (pct)
    iv_hi = Column(Float, nullable=True)         # window max (pct)
    iv_by_expiry = Column(JSON, nullable=True)   # {expiry: {dte, atm_iv, n_legs, em_1sd}}
    iv_front = Column(Float, nullable=True)      # pct
    iv_back = Column(Float, nullable=True)       # pct
    term_ratio = Column(Float, nullable=True)    # iv_front / iv_back; the only term figure
    skew25 = Column(Float, nullable=True)        # put25 - call25, vol points
    skew_norm = Column(Float, nullable=True)     # skew25 / atm iv of that expiry
    expected_move = Column(Float, nullable=True) # 1-sigma expected move, $, 30 calendar days
    earnings_date = Column(String(10), nullable=True)
    earnings_days = Column(Integer, nullable=True)
    n_contracts = Column(Integer, nullable=True)
    n_expiries = Column(Integer, nullable=True)
    partial = Column(Boolean, nullable=False, default=False)
    created_at = Column(DateTime, default=_utcnow)
    updated_at = Column(DateTime, default=_utcnow, onupdate=_utcnow)


class OptionSignal(Base):
    """The cache the page reads: one ticker's full card for one snapshot under one
    set of rules (``prefs_hash``).

    The nightly job writes one row per DISTINCT prefs hash in use (the house hash
    plus every saved override set); a member whose rules changed after the run gets
    their row lazily on the first card open. Read ONLY through
    ``option_store.card_for`` / ``option_store.basket_rows_for``. The JSON shapes are
    the contract in OPTIONS_MODULE_DESIGN.md II.2.6. No payoff / ticket columns: both
    are derived on request from the stored picks.
    """

    __tablename__ = "option_signal"
    __table_args__ = (UniqueConstraint("symbol", "snap_on", "kind", "prefs_hash",
                                       name="uq_option_signal_key"),
                      Index("ix_option_signal_hash_day", "prefs_hash", "snap_on"),
                      Index("ix_option_signal_symbol_day", "symbol", "snap_on"))

    id = Column(Integer, primary_key=True)
    symbol = Column(String(20), nullable=False)
    snap_on = Column(String(10), nullable=False)
    kind = Column(String(10), nullable=False, default="eod")
    as_of = Column(DateTime, nullable=True)
    prefs_hash = Column(String(16), nullable=False)      # first 12 hex of the merged prefs
    engine_version = Column(String(12), nullable=False)
    # Informational only (NULL = written by the job; else the member whose card open
    # caused the lazy compute). The lookup key is prefs_hash, never user_id.
    user_id = Column(Integer, ForeignKey("users.id", ondelete="CASCADE"),
                     nullable=True, index=True)
    status = Column(String(12), nullable=False, default="ok")  # ok | no_setup | no_chain | no_iv | stale_iv | error
    trend = Column(String(12), nullable=True)                  # up | down | sideways | unclear (a STRING)
    headline = Column(Text, nullable=True)                     # composed at WRITE time
    setup = Column(JSON, nullable=True)
    iv = Column(JSON, nullable=True)
    strategies = Column(JSON, nullable=True)
    picks = Column(JSON, nullable=True)
    error = Column(Text, nullable=True)
    computed_ms = Column(Integer, nullable=True)
    created_at = Column(DateTime, default=_utcnow)


class UserOptionPrefs(Base):
    """A member's option rule overrides, SPARSE: only the fields they changed,
    merged over the ``opt_rules`` defaults on read (like ``ema_setup.clean_enabled``
    over ``COND_DEFAULT``). UNUSED since v4.135, which removed the Options page and
    ``opt_rules``; the table is kept.

    ``prefs_hash`` is the hash of the MERGED result over the pick-relevant fields
    only, stored so the signal lookup is one indexed read and so the nightly job can
    enumerate the distinct hashes in use. The Telegram settings live inside
    ``prefs["telegram"]`` - their own key, never a schema block, never hashed.
    """

    __tablename__ = "user_option_prefs"
    __table_args__ = (UniqueConstraint("user_id", name="uq_user_option_prefs_user"),)

    id = Column(Integer, primary_key=True)
    user_id = Column(Integer, ForeignKey("users.id", ondelete="CASCADE"), nullable=False)
    prefs = Column(JSON, nullable=False, default=dict)
    prefs_hash = Column(String(16), nullable=False, index=True)
    schema_version = Column(Integer, nullable=False, default=1)
    updated_at = Column(DateTime, default=_utcnow, onupdate=_utcnow)

    # One-to-one: User.option_prefs <-> UserOptionPrefs.user. The ORM cascade mirrors
    # the DB-level ON DELETE CASCADE so deleting a User through the session never
    # tries to NULL a NOT NULL foreign key.
    user = relationship("User",
                        backref=backref("option_prefs", uselist=False,
                                        cascade="all, delete-orphan",
                                        passive_deletes=True))


class OptionJob(Base):
    """One run of the nightly job / a refresh / a bootstrap / a backfill / a
    Telegram poll: the freshness pill and the operator's answer to "did it run?".

    Same role as ``SpreadScan``. Written through ``services/job_runs.py``
    (``start / finish / latest / missed``); this is the ONE job table of the module.
    ``started_at`` set with ``finished_at`` NULL means "started, never finished".
    """

    __tablename__ = "option_jobs"

    id = Column(Integer, primary_key=True)
    job = Column(String(12), nullable=False, default="nightly")
    #   nightly | refresh | bootstrap | backfill | telegram_poll
    run_on = Column(String(10), nullable=False, index=True)      # ET date the run describes
    source = Column(String(12), nullable=True)                   # cboe | alpaca | ibkr | ...
    started_at = Column(DateTime, default=_utcnow)
    finished_at = Column(DateTime, nullable=True)
    symbols = Column(Integer, nullable=False, default=0)
    ok = Column(Integer, nullable=False, default=0)
    errors = Column(Integer, nullable=False, default=0)
    rows = Column(Integer, nullable=False, default=0)
    pushed = Column(Integer, nullable=False, default=0)          # Telegram ideas sent by step 6
    detail = Column(JSON, nullable=True)   # {sym: {"status": "ok|error|partial", "ms": int, "n": int, "err": str|None}}
    note = Column(Text, nullable=True)


class OptionTrade(Base):
    """THE positions store for EVERY option strategy from step 1: generic legs.

    ``OptionSpread`` holds exactly two put legs and ``spread_monitor.snapshot`` is
    hard-wired to puts, so even a bear call cannot live there. Every tracked
    position of every family lives here and is graded by ``services/option_exits``;
    ``option_spreads`` stays read-only for the legacy ``/portfolio`` page.

    Scope is still **tracking, not execution**: nothing here places, modifies or
    cancels an order. ``legs`` is the stored Leg shape plus ``entry_price``,
    ``entry_delta``, ``entry_iv`` per leg; ``net_entry`` is per share, negative =
    credit received. The per-trade override columns keep the ``OptionSpread``
    convention: NULL = the member's default. ``meta`` is a portable JSON column for
    whatever the exit rules need at entry and nothing else has a column for (a
    calendar's entry breakevens, a condor's range edges); ``{}`` for a credit vertical.
    """

    __tablename__ = "option_trades"

    id = Column(Integer, primary_key=True)
    user_id = Column(Integer, ForeignKey("users.id", ondelete="CASCADE"),
                     nullable=False, index=True)
    symbol = Column(String(20), nullable=False, index=True)
    strategy = Column(String(24), nullable=False)        # the StrategyRule.key
    family = Column(String(24), nullable=False)          # credit_vertical | debit_vertical | long | leaps | condor | time
    legs = Column(JSON, nullable=False)
    #   [{expiry, right, strike, side, qty, price, bid, ask, iv, delta, oi, volume,
    #     entry_price, entry_delta, entry_iv}, ...]
    front_expiry = Column(String(10), nullable=False, index=True)   # earliest leg expiry
    back_expiry = Column(String(10), nullable=True)                 # latest leg expiry when they differ
    net_entry = Column(Float, nullable=False)            # per share: negative = credit, positive = debit
    contracts = Column(Integer, nullable=False, default=1)
    max_loss = Column(Float, nullable=True)              # per contract $, positive; None = the premium (long-only)
    chart_stop = Column(Float, nullable=True)            # stock level (plan.stop)
    chart_target = Column(Float, nullable=True)          # stock level (debit trades)
    roll_dte = Column(Integer, nullable=True)            # LEAPS / diagonal long-leg roll date
    paper = Column(Boolean, nullable=False, default=False)   # the auto-tracked system idea (reserved)
    signal_id = Column(Integer, nullable=True)           # the option_signal row it came from
    earnings_date_at_entry = Column(String(10), nullable=True)   # what was known when it was opened
    # Per-trade overrides of the member's exit lines (NULL = the member's default).
    roll_delta = Column(Float, nullable=True)
    loss_stop_pct = Column(Float, nullable=True)         # PERCENT of max loss
    profit_target_pct = Column(Float, nullable=True)     # PERCENT of the credit
    dte_floor = Column(Integer, nullable=True)
    meta = Column(JSON, nullable=True)                   # written once at entry; read by option_exits.grade
    opened_at = Column(DateTime, default=_utcnow)
    status = Column(String(12), nullable=False, default="open")    # open | closed
    closed_at = Column(DateTime, nullable=True)
    close_reason = Column(String(24), nullable=True)
    note = Column(Text, nullable=True)                   # carries the rejection sentence when tracked against the recommender

    user = relationship("User")
    checks = relationship("OptionTradeCheck", back_populates="trade",
                          cascade="all, delete-orphan",
                          order_by="OptionTradeCheck.checked_on")


class OptionTradeCheck(Base):
    """One day's grading of one tracked option trade - ``SpreadCheck`` generalised.

    One row per (trade, ET day): a re-check on the same day UPDATES rather than
    appends, so opening the page ten times does not manufacture ten data points.
    Quotes are stored as taken and never recomputed on read. ``legs`` holds the
    per-leg ``{mid, delta, iv}`` seen that day; ``state`` follows the
    ``bull_put.monitor`` contract.
    """

    __tablename__ = "option_trade_checks"
    __table_args__ = (UniqueConstraint("trade_id", "checked_on",
                                       name="uq_option_trade_check_day"),)

    id = Column(Integer, primary_key=True)
    trade_id = Column(Integer, ForeignKey("option_trades.id", ondelete="CASCADE"),
                      nullable=False, index=True)
    checked_on = Column(String(10), nullable=False, index=True)   # YYYY-MM-DD (ET)

    spot = Column(Float, nullable=True)
    mark = Column(Float, nullable=True)             # per-share value / cost to close
    pl = Column(Float, nullable=True)               # unrealised $, negative = losing
    loss_pct = Column(Float, nullable=True)         # fraction of max loss used
    profit_pct = Column(Float, nullable=True)       # fraction of the credit / target captured
    dte = Column(Integer, nullable=True)            # front expiry
    back_dte = Column(Integer, nullable=True)
    net_delta = Column(Float, nullable=True)        # position delta in SHARES
    theta = Column(Float, nullable=True)            # $ per day
    vega = Column(Float, nullable=True)             # $ per vol point
    legs = Column(JSON, nullable=True)              # [{mid, delta, iv}, ...] per leg, as seen that day

    state = Column(String(10), nullable=False, default="UNKNOWN")  # OK|WATCH|ROLL|CLOSE|TAKE|UNKNOWN|EXPIRED
    action = Column(Text, nullable=True)
    reasons = Column(JSON, nullable=True)
    urgent = Column(Boolean, nullable=False, default=False)
    source = Column(String(12), nullable=False, default="cboe")    # cboe | alpaca | bridge
    error = Column(Text, nullable=True)
    created_at = Column(DateTime, default=_utcnow)

    trade = relationship("OptionTrade", back_populates="checks")


class OptionIdeaPush(Base):
    """One Telegram push per (member, idea) - the dedupe / opt-in record.

    ``idea_key`` is ``"SYM|strategy|front_expiry"``, which is what makes "once per
    new idea" mean something; ``short_strike`` / ``atr`` let the push re-send ONLY
    when the short strike moved by more than one ATR, by updating this row rather
    than inserting a second one. ``error`` is ``'dry-run'`` on a dry run so the
    second run still dedupes.
    """

    __tablename__ = "option_idea_push"
    __table_args__ = (UniqueConstraint("user_id", "idea_key", name="uq_option_idea_push"),)

    id = Column(Integer, primary_key=True)
    user_id = Column(Integer, ForeignKey("users.id", ondelete="CASCADE"),
                     nullable=False, index=True)
    symbol = Column(String(20), nullable=False, index=True)
    idea_key = Column(String(80), nullable=False)
    short_strike = Column(Float, nullable=True)
    atr = Column(Float, nullable=True)
    score = Column(Float, nullable=True)
    sent_at = Column(DateTime, default=_utcnow)
    ok = Column(Boolean, nullable=False, default=True)
    error = Column(Text, nullable=True)

    user = relationship("User")


# ═══════════════════════════════ Options v2 (OPTIONS_V2_DESIGN.md §2.2) ═══════════════════════════════
# Option and stock data shared by every member. Read and written only through
# services/opt_store.py. Every figure carries as_of (naive UTC), source and mdt.
# Since v4.134 (OPTIONS_V2_DESIGN.md §13) the only writer is Massive (formerly
# Polygon.io): source "massive", mdt "delayed" (Options Starter, 15 min) | "live" (a
# real-time plan) | "eod" (a closing value). Rows the v4.133 IBKR build wrote (source
# hermes | member, source_user_id, mdt frozen | delayed_frozen) are still read until
# opt_store.prune_v2's 7-day rule removes them. Per-contract iv is a FRACTION;
# per-day vol figures are PERCENT.


def _utcnow_naive() -> _dt.datetime:
    """UTC now without tzinfo - the value the Options v2 tables store, so a value
    read back compares with one just written on SQLite and Postgres alike."""
    return _dt.datetime.now(_dt.timezone.utc).replace(tzinfo=None)


class OptQuote(Base):
    """The latest known quote per option contract - the shared pool.

    One row per (symbol, expiry, right, strike). A write replaces a row only when
    its ``as_of`` is newer (equal time: live beats delayed), so the freshest read
    (the Hermes collector's, or a member's "Refresh now" - both from Massive since
    v4.134) is what every member sees.
    """

    __tablename__ = "opt_quote"
    __table_args__ = (
        UniqueConstraint("symbol", "expiry", "right", "strike", name="uq_opt_quote_contract"),
        Index("ix_opt_quote_symbol_expiry", "symbol", "expiry"),
        Index("ix_opt_quote_as_of", "as_of"),
    )

    id = Column(Integer, primary_key=True)
    symbol = Column(String(20), nullable=False)
    expiry = Column(String(10), nullable=False)          # YYYY-MM-DD
    right = Column(String(1), nullable=False)            # C | P
    strike = Column(Float, nullable=False)
    bid = Column(Float, nullable=True)
    ask = Column(Float, nullable=True)
    mid = Column(Float, nullable=True)
    last = Column(Float, nullable=True)
    bid_size = Column(Integer, nullable=True)
    ask_size = Column(Integer, nullable=True)
    volume = Column(Integer, nullable=True)
    oi = Column(Integer, nullable=True)
    iv = Column(Float, nullable=True)                    # FRACTION
    delta = Column(Float, nullable=True)                 # signed (puts negative)
    gamma = Column(Float, nullable=True)
    theta = Column(Float, nullable=True)
    vega = Column(Float, nullable=True)
    und_price = Column(Float, nullable=True)             # spot when quoted
    as_of = Column(DateTime, nullable=False)             # naive UTC; the read time - 15 min (a quote's own time on a quotes plan) (v4.134)
    source = Column(String(8), nullable=False)           # massive (v4.134); legacy hermes | member
    source_user_id = Column(Integer, ForeignKey("users.id", ondelete="SET NULL"), nullable=True)  # legacy member rows only
    mdt = Column(String(14), nullable=False)             # delayed | live | eod; legacy frozen | delayed_frozen
    updated_at = Column(DateTime, default=_utcnow_naive)


class OptUnderlying(Base):
    """One row per symbol: the latest stock facts behind the screeners (spot, ATR,
    HV, average volume, the 30-day IV and its rank, the earnings date). Since v4.134
    the IV30 is computed from Massive's chain (today) and rebuilt from option daily
    bars (history) - see opt_massive."""

    __tablename__ = "opt_underlying"
    __table_args__ = (UniqueConstraint("symbol", name="uq_opt_underlying_symbol"),)

    id = Column(Integer, primary_key=True)
    symbol = Column(String(20), nullable=False)
    spot = Column(Float, nullable=True)
    spot_as_of = Column(DateTime, nullable=True)
    spot_source = Column(String(8), nullable=True)
    spot_user_id = Column(Integer, nullable=True)
    spot_mdt = Column(String(14), nullable=True)
    atr14 = Column(Float, nullable=True)                 # Wilder, $
    hv20 = Column(Float, nullable=True)                  # PERCENT
    hv60 = Column(Float, nullable=True)                  # PERCENT
    avg_vol20 = Column(Float, nullable=True)             # shares
    bars_as_of = Column(DateTime, nullable=True)
    iv30 = Column(Float, nullable=True)                  # PERCENT, the 30-day IV, last value
    iv_rank = Column(Float, nullable=True)               # 0..100
    iv_pct = Column(Float, nullable=True)                # 0..100
    iv_n = Column(Integer, nullable=True)
    iv_lo = Column(Float, nullable=True)                 # PERCENT
    iv_hi = Column(Float, nullable=True)                 # PERCENT
    iv_as_of = Column(DateTime, nullable=True)
    earnings_date = Column(String(10), nullable=True)
    earnings_src = Column(String(8), nullable=True)      # "yahoo" - the one figure not from the data vendor
    earnings_as_of = Column(DateTime, nullable=True)
    first_seen = Column(DateTime, default=_utcnow_naive)
    history_done = Column(Boolean, nullable=False, default=False)   # 1y IV + 2y bars pulled
    updated_at = Column(DateTime, default=_utcnow_naive)


class OptUnderlyingDaily(Base):
    """The daily history behind IV rank, HV and ATR: daily stock bars and a daily
    30-day IV (PERCENT). Since v4.134: Massive Stocks Basic bars and the IV30 rebuilt
    from option daily bars / today's chain (opt_massive); v4.133 rows came from IBKR
    (TRADES bars, OPTION_IMPLIED_VOLATILITY). A later value for the same day replaces
    the earlier one, field by field."""

    __tablename__ = "opt_underlying_daily"
    __table_args__ = (UniqueConstraint("symbol", "on", name="uq_opt_und_daily"),)

    id = Column(Integer, primary_key=True)
    symbol = Column(String(20), nullable=False)
    on = Column(String(10), nullable=False)              # YYYY-MM-DD
    close = Column(Float, nullable=True)
    high = Column(Float, nullable=True)
    low = Column(Float, nullable=True)
    volume = Column(Float, nullable=True)
    iv30 = Column(Float, nullable=True)                  # PERCENT
    source = Column(String(8), nullable=False)           # massive (v4.134); legacy hermes | member
    as_of = Column(DateTime, nullable=True)


class OptRefreshLog(Base):
    """One row per fetch that wrote quotes: the audit trail, and what the
    freshness badges read. Pruned to 30 days."""

    __tablename__ = "opt_refresh_log"
    __table_args__ = (Index("ix_opt_refresh_log_symbol_as_of", "symbol", "as_of"),)

    id = Column(Integer, primary_key=True)
    symbol = Column(String(20), nullable=False)
    as_of = Column(DateTime, nullable=False)
    source = Column(String(8), nullable=False)
    source_user_id = Column(Integer, nullable=True)
    mdt = Column(String(14), nullable=True)
    kind = Column(String(10), nullable=False, default="cycle")   # history | cycle | eod | manual; legacy member | trade
    n_contracts = Column(Integer, nullable=False, default=0)
    n_expiries = Column(Integer, nullable=False, default=0)
    ms = Column(Integer, nullable=True)
    error = Column(Text, nullable=True)


class OptCollectorStatus(Base):
    """The Hermes options collector's heartbeat: a single row, ``id = 1``."""

    __tablename__ = "opt_collector_status"

    id = Column(Integer, primary_key=True)
    state = Column(String(12), nullable=True)            # starting | history | cycle | eod | idle | error | stopped
    phase_detail = Column(Text, nullable=True)
    gateway = Column(String(40), nullable=True)          # v4.134: the data host, e.g. api.massive.com (v4.133: 127.0.0.1:4002)
    gateway_ok = Column(Boolean, nullable=True)          # v4.134: did the last Massive request work
    mdt = Column(String(14), nullable=True)
    cycle_n = Column(Integer, nullable=True)
    cycle_started = Column(DateTime, nullable=True)
    cycle_finished = Column(DateTime, nullable=True)
    symbols_total = Column(Integer, nullable=True)
    symbols_done = Column(Integer, nullable=True)
    last_eod_on = Column(String(10), nullable=True)
    last_error = Column(Text, nullable=True)
    heartbeat = Column(DateTime, nullable=True)
    pid = Column(Integer, nullable=True)
    version = Column(String(16), nullable=True)


class OptionScreen(Base):
    """A member's saved Options Screener (OPTIONS_SCREENER_DESIGN.md §7): the filter
    cards, sort, view and earnings flag of one screen (``screen_key``, e.g.
    ``bull-put-spread``) under a name the member chose. ``payload`` is the §5 payload,
    validated by ``routes/options_page.py`` before it is stored. At most one row per
    (member, screen) carries ``is_default`` - it loads when the member opens that screen.

    Scoping is by user_id on every read and write - a member never sees or changes
    another member's screeners. Cascade-deletes with the user (DB-level FK).
    """

    __tablename__ = "option_screens"
    __table_args__ = (
        UniqueConstraint("user_id", "screen_key", "name", name="uq_option_screens_user_screen_name"),
        Index("ix_option_screens_user_screen", "user_id", "screen_key"),
    )

    id = Column(Integer, primary_key=True)
    user_id = Column(Integer, ForeignKey("users.id", ondelete="CASCADE"), nullable=False)
    screen_key = Column(String(40), nullable=False)
    name = Column(String(80), nullable=False)
    payload = Column(JSON, nullable=False, default=dict)
    is_default = Column(Boolean, nullable=False, default=False)
    created_at = Column(DateTime, default=_utcnow_naive)
    updated_at = Column(DateTime, default=_utcnow_naive, onupdate=_utcnow_naive)


class OptionCalcRequest(Base):
    """A member's saved option-calculator setup (OPTION_CALCULATOR_DESIGN.md step 2 / 3).

    ``kind`` = ``manual`` (the member picked the legs: ``legs`` is a list of
    ``{right, strike, expiry, qty}``) or ``pair`` (no legs - the Hermes lane finds them
    inside the window the two prices and the horizon define). The scenario is the two
    numbers the user types, ``target`` and ``worst``; ``horizon_days`` NULL means the
    member's default (``calc_store.read_prefs``); ``criteria`` NULL means their defaults.
    The lane recomputes every ``active`` request after each Massive pass and stamps
    ``last_pass_id`` / ``last_computed_at`` (or ``last_error``) here; the figures go to
    ``option_calc_results``. Scoped by user_id on every read and write.
    """

    __tablename__ = "option_calc_requests"
    __table_args__ = (Index("ix_option_calc_requests_user_active", "user_id", "active"),)

    id = Column(Integer, primary_key=True)
    user_id = Column(Integer, ForeignKey("users.id", ondelete="CASCADE"), nullable=False)
    symbol = Column(String(20), nullable=False, index=True)
    kind = Column(String(8), nullable=False, default="manual")      # manual | pair
    name = Column(String(80), nullable=True)
    target = Column(Float, nullable=False)                          # the expected price
    worst = Column(Float, nullable=False)                           # the worst-case price
    horizon_days = Column(Integer, nullable=True)                   # NULL = the member's default
    sets = Column(Integer, nullable=False, default=1)
    legs = Column(JSON, nullable=True)                              # manual: [{right, strike, expiry, qty}]
    criteria = Column(JSON, nullable=True)                          # pair: overrides of the member's criteria
    iv_shift = Column(Float, nullable=True)                         # v4.217 manual: vol points added to every leg's IV on the target date
    active = Column(Boolean, nullable=False, default=True)
    last_pass_id = Column(Integer, nullable=True)
    last_computed_at = Column(DateTime, nullable=True)
    last_error = Column(Text, nullable=True)
    created_at = Column(DateTime, default=_utcnow_naive)
    updated_at = Column(DateTime, default=_utcnow_naive, onupdate=_utcnow_naive)

    user = relationship("User")


class OptionCalcResult(Base):
    """What the lane computed for one request on one Massive pass.

    A ``manual`` request writes ONE row per pass (``family`` = ``manual``, ``rank`` 1). A
    ``pair`` request writes one row per strategy family it kept, ``rank`` 1 being that
    family's best leg set, 2.. its alternatives. ``legs`` are the RESOLVED legs (with
    dte, iv, oi as read on that pass), ``figures`` the engine's indicators
    (``option_calc.Result`` without the curves), ``curves`` the payoff curves (kept for
    rank 1 only - the alternatives are recomputed on demand). Every figure carries its
    pass (``pass_id``, ``session``, ``as_of``, ``spot``) so the page can say when and from
    what it was computed.
    """

    __tablename__ = "option_calc_results"
    __table_args__ = (Index("ix_option_calc_results_req_pass", "request_id", "pass_id"),
                      Index("ix_option_calc_results_req_created", "request_id", "created_at"))

    id = Column(Integer, primary_key=True)
    request_id = Column(Integer, ForeignKey("option_calc_requests.id", ondelete="CASCADE"),
                        nullable=False)
    pass_id = Column(Integer, nullable=True)                        # scr_pass.id (NULL: computed by hand)
    session = Column(String(10), nullable=True)                     # ET session of the chain
    as_of = Column(DateTime, nullable=True)                         # the chain's read time
    spot = Column(Float, nullable=True)
    family = Column(String(24), nullable=False, default="manual")
    rank = Column(Integer, nullable=False, default=1)
    horizon_days = Column(Integer, nullable=True)
    target_date = Column(String(10), nullable=True)
    legs = Column(JSON, nullable=False, default=list)
    figures = Column(JSON, nullable=False, default=dict)
    curves = Column(JSON, nullable=True)
    score = Column(Float, nullable=True)
    created_at = Column(DateTime, default=_utcnow_naive)

    request = relationship("OptionCalcRequest",
                           backref=backref("results", cascade="all, delete-orphan",
                                           passive_deletes=True))


class AppSetting(Base):
    """v4.193: a setting an administrator edits in the app (the Settings gear -> Integration
    page): the Discord webhook / bot and the Telegram bot details, by key. A saved value wins
    over the environment variable it stands in for; a blank row means "use the environment"
    (``services/app_settings.py``). Secrets are stored as typed - shown masked on the page."""

    __tablename__ = "app_settings"

    key = Column(String(64), primary_key=True)
    value = Column(Text, nullable=True)
    updated_by = Column(String(255), nullable=True)
    updated_at = Column(DateTime, nullable=True)
