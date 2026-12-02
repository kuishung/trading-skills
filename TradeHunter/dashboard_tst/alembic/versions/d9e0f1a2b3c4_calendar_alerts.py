"""calendar alerts: cal_subscriptions (what a member ticked on the Calendar page) + cal_alert_sends (what went out) (v4.304)

CALENDAR_ALERTS_DESIGN.md §2. The user (2026-12-02): a Macro Events topic and an Earnings topic in the group, each
member's own subscribed releases and tickers privately. Portable types only.

Revision ID: d9e0f1a2b3c4
Revises: c8d9e0f1a2b3
Create Date: 2026-12-02
"""
from __future__ import annotations

from alembic import op
import sqlalchemy as sa

revision = "d9e0f1a2b3c4"
down_revision = "c8d9e0f1a2b3"
branch_labels = None
depends_on = None


def upgrade() -> None:
    insp = sa.inspect(op.get_bind())
    names = set(insp.get_table_names())
    if "cal_subscriptions" not in names:
        op.create_table(
            "cal_subscriptions",
            sa.Column("id", sa.Integer(), primary_key=True),
            sa.Column("user_id", sa.Integer(), sa.ForeignKey("users.id", ondelete="CASCADE"), nullable=False, index=True),
            sa.Column("kind", sa.String(8), nullable=False),
            sa.Column("key", sa.String(120), nullable=False),
            sa.Column("created_at", sa.DateTime(), nullable=True),
            sa.UniqueConstraint("user_id", "kind", "key", name="uq_cal_sub_user_kind_key"),
        )
    if "cal_alert_sends" not in names:
        op.create_table(
            "cal_alert_sends",
            sa.Column("id", sa.Integer(), primary_key=True),
            sa.Column("key", sa.String(80), nullable=False, unique=True),
            sa.Column("day", sa.String(10), nullable=False, index=True),
            sa.Column("scope", sa.String(10), nullable=False),
            sa.Column("channel", sa.String(10), nullable=False),
            sa.Column("user_id", sa.Integer(), sa.ForeignKey("users.id", ondelete="CASCADE"), nullable=True),
            sa.Column("status", sa.String(10), nullable=False),
            sa.Column("error", sa.Text(), nullable=True),
            sa.Column("sent_at", sa.DateTime(), nullable=True),
        )


def downgrade() -> None:
    insp = sa.inspect(op.get_bind())
    names = set(insp.get_table_names())
    if "cal_alert_sends" in names:
        op.drop_table("cal_alert_sends")
    if "cal_subscriptions" in names:
        op.drop_table("cal_subscriptions")
