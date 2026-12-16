"""phase f3 user token version, workspace notifications, and execution history indexes

Revision ID: 0007_phase_f3
Revises: 0006_phase_b
Create Date: 2026-12-13
"""

import sqlalchemy as sa

from alembic import op

revision = "0007_phase_f3"
down_revision = "0006_phase_b"
branch_labels = None
depends_on = None


def upgrade() -> None:
    op.add_column(
        "users",
        sa.Column("token_version", sa.Integer(), nullable=False, server_default="1"),
    )
    op.add_column(
        "workspaces",
        sa.Column("notification_email", sa.String(length=320), nullable=True),
    )
    op.create_index(
        "ix_executions_monitor_scope_completed",
        "executions",
        ["monitor_id", "config_version", "lifecycle_version", "completed_at"],
    )
    op.create_index(
        "ix_executions_monitor_scheduled",
        "executions",
        ["monitor_id", "scheduled_at"],
    )


def downgrade() -> None:
    op.drop_index("ix_executions_monitor_scheduled", table_name="executions")
    op.drop_index("ix_executions_monitor_scope_completed", table_name="executions")
    op.drop_column("workspaces", "notification_email")
    op.drop_column("users", "token_version")
