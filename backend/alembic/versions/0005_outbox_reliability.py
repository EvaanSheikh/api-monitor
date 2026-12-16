"""outbox reliability lifecycle and tracking

Revision ID: 0005_outbox
Revises: 0004_response_sizes
Create Date: 2026-11-16
"""
import sqlalchemy as sa

from alembic import op

revision = "0005_outbox"
down_revision = "0004_response_sizes"
branch_labels = None
depends_on = None


def upgrade() -> None:
    op.add_column(
        "outbox_events",
        sa.Column("retry_count", sa.Integer(), nullable=False, server_default="0"),
    )
    op.add_column(
        "outbox_events",
        sa.Column("last_error", sa.String(length=255), nullable=True),
    )
    op.add_column(
        "outbox_events",
        sa.Column("delivered_at", sa.DateTime(timezone=True), nullable=True),
    )
    op.add_column(
        "outbox_events",
        sa.Column("claimed_at", sa.DateTime(timezone=True), nullable=True),
    )
    op.add_column(
        "outbox_events",
        sa.Column("claim_token", sa.String(length=64), nullable=True),
    )
    op.create_index(
        "ix_outbox_events_claimed_at",
        "outbox_events",
        ["claimed_at"],
    )


def downgrade() -> None:
    op.drop_index("ix_outbox_events_claimed_at", table_name="outbox_events")
    op.drop_column("outbox_events", "claim_token")
    op.drop_column("outbox_events", "claimed_at")
    op.drop_column("outbox_events", "delivered_at")
    op.drop_column("outbox_events", "last_error")
    op.drop_column("outbox_events", "retry_count")
