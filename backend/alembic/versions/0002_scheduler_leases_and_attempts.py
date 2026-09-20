"""scheduler leases and execution attempts

Revision ID: 0002_scheduler
Revises: 0001_initial
Create Date: 2026-08-16
"""
import sqlalchemy as sa
from sqlalchemy.dialects import postgresql

from alembic import op

revision = "0002_scheduler"
down_revision = "0001_initial"
branch_labels = None
depends_on = None


def upgrade() -> None:
    op.add_column("monitors", sa.Column("lease_owner", sa.String(length=120)))
    op.add_column("monitors", sa.Column("lease_expires_at", sa.DateTime(timezone=True)))
    op.create_index("ix_monitors_lease_expires_at", "monitors", ["lease_expires_at"])
    op.create_table(
        "execution_attempts",
        sa.Column("id", postgresql.UUID(as_uuid=True), primary_key=True),
        sa.Column("execution_id", postgresql.UUID(as_uuid=True), nullable=False),
        sa.Column("attempt_number", sa.Integer(), nullable=False),
        sa.Column("started_at", sa.DateTime(timezone=True), server_default=sa.text("now()"), nullable=False),
        sa.Column("completed_at", sa.DateTime(timezone=True)),
        sa.Column("status", sa.String(length=30), nullable=False),
        sa.Column("status_code", sa.Integer()),
        sa.Column("response_time_ms", sa.Integer()),
        sa.Column("failure_code", sa.String(length=50)),
        sa.ForeignKeyConstraint(["execution_id"], ["executions.id"], ondelete="CASCADE"),
        sa.UniqueConstraint("execution_id", "attempt_number", name="uq_execution_attempt_number"),
    )
    op.create_index("ix_execution_attempts_execution_id", "execution_attempts", ["execution_id"])


def downgrade() -> None:
    op.drop_table("execution_attempts")
    op.drop_index("ix_monitors_lease_expires_at", table_name="monitors")
    op.drop_column("monitors", "lease_expires_at")
    op.drop_column("monitors", "lease_owner")
