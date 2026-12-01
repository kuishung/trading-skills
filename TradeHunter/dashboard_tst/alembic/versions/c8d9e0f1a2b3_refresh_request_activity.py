"""matp_refresh_requests: progress_at + requeues - the agent's last word on a run, and how often it was re-queued (v4.291)

The user (2026-12-01) found an NVDA refresh "working" for 266 minutes: the agent claimed it, then its
own LLM turn died on a DeepSeek 402, and the queue only ever hands out 'pending' rows - so the run sat
there until a moderator clicked retry. From v4.291 the agent's poll itself re-queues a 'running' row
that has had no status post for a while (``progress_at`` = the last status post; ``requeues`` = how
many times it was re-queued automatically, so a run that dies every time is given up, not retried for
ever). Portable types only; both columns nullable, so every existing row stays as it is.

Revision ID: c8d9e0f1a2b3
Revises: b7c8d9e0f1a2
Create Date: 2026-12-01
"""
from __future__ import annotations

from alembic import op
import sqlalchemy as sa

revision = "c8d9e0f1a2b3"
down_revision = "b7c8d9e0f1a2"
branch_labels = None
depends_on = None

TABLE = "matp_refresh_requests"


def upgrade() -> None:
    insp = sa.inspect(op.get_bind())
    if TABLE not in set(insp.get_table_names()):
        return
    cols = {c["name"] for c in insp.get_columns(TABLE)}
    if "progress_at" not in cols:
        op.add_column(TABLE, sa.Column("progress_at", sa.DateTime(), nullable=True))
    if "requeues" not in cols:
        op.add_column(TABLE, sa.Column("requeues", sa.Integer(), nullable=True))


def downgrade() -> None:
    insp = sa.inspect(op.get_bind())
    if TABLE not in set(insp.get_table_names()):
        return
    cols = {c["name"] for c in insp.get_columns(TABLE)}
    with op.batch_alter_table(TABLE) as b:
        if "requeues" in cols:
            b.drop_column("requeues")
        if "progress_at" in cols:
            b.drop_column("progress_at")
