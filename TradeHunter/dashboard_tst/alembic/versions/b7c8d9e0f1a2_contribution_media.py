"""contributions: media (a photo from Telegram / Discord kept as a file) and edited_at (v4.288)

The user (2026-12-01): *"yes telegram-web style windows for discussion including its function"* - the chat
window shows the photos members post in Telegram or Discord and marks a message edited in Telegram.
Portable types only; both columns nullable, so every existing row stays as it is.

Revision ID: b7c8d9e0f1a2
Revises: a6b7c8d9e0f1
Create Date: 2026-12-01
"""
from __future__ import annotations

from alembic import op
import sqlalchemy as sa

revision = "b7c8d9e0f1a2"
down_revision = "a6b7c8d9e0f1"
branch_labels = None
depends_on = None


def upgrade() -> None:
    insp = sa.inspect(op.get_bind())
    if "contributions" not in set(insp.get_table_names()):
        return
    cols = {c["name"] for c in insp.get_columns("contributions")}
    if "media" not in cols:
        op.add_column("contributions", sa.Column("media", sa.String(200), nullable=True))
    if "edited_at" not in cols:
        op.add_column("contributions", sa.Column("edited_at", sa.DateTime(), nullable=True))


def downgrade() -> None:
    insp = sa.inspect(op.get_bind())
    if "contributions" not in set(insp.get_table_names()):
        return
    cols = {c["name"] for c in insp.get_columns("contributions")}
    with op.batch_alter_table("contributions") as b:
        if "edited_at" in cols:
            b.drop_column("edited_at")
        if "media" in cols:
            b.drop_column("media")
