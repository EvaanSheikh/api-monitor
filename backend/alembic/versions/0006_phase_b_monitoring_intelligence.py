"""phase b config versioning, lease fencing, and anomaly snapshots

Revision ID: 0006_phase_b
Revises: 0005_outbox
Create Date: 2026-11-27
"""
import sqlalchemy as sa
from sqlalchemy.dialects import postgresql

from alembic import op

revision = "0006_phase_b"
down_revision = "0005_outbox"
branch_labels = None
depends_on = None


def upgrade() -> None:
    op.add_column(
        "monitors",
        sa.Column("config_version", sa.Integer(), nullable=False, server_default="1"),
    )
    op.add_column(
        "monitors",
        sa.Column("lifecycle_version", sa.Integer(), nullable=False, server_default="1"),
    )
    op.add_column(
        "monitors",
        sa.Column("lease_token", sa.String(length=64), nullable=True),
    )
    op.add_column(
        "monitors",
        sa.Column("adaptive_interval_seconds", sa.Integer(), nullable=True),
    )

    op.add_column(
        "executions",
        sa.Column("config_version", sa.Integer(), nullable=False, server_default="1"),
    )
    op.add_column(
        "executions",
        sa.Column("lifecycle_version", sa.Integer(), nullable=False, server_default="1"),
    )
    op.add_column(
        "executions",
        sa.Column("lease_token", sa.String(length=64), nullable=True),
    )
    op.create_index(
        "ix_executions_monitor_config",
        "executions",
        ["monitor_id", "config_version", "lifecycle_version"],
    )

    op.add_column(
        "incidents",
        sa.Column("config_version", sa.Integer(), nullable=False, server_default="1"),
    )
    op.add_column(
        "incidents",
        sa.Column("resolution_reason", sa.String(length=64), nullable=True),
    )

    op.create_table(
        "anomaly_snapshots",
        sa.Column("id", postgresql.UUID(as_uuid=True), primary_key=True),
        sa.Column("workspace_id", postgresql.UUID(as_uuid=True), nullable=False),
        sa.Column("monitor_id", postgresql.UUID(as_uuid=True), nullable=False),
        sa.Column("config_version", sa.Integer(), nullable=False, server_default="1"),
        sa.Column("status", sa.String(length=30), nullable=False),
        sa.Column("is_anomaly", sa.Boolean(), nullable=False, server_default=sa.text("false")),
        sa.Column("score", sa.Float(), nullable=False, server_default="0"),
        sa.Column("label", sa.String(length=40), nullable=False),
        sa.Column("reason", sa.String(length=500), nullable=False),
        sa.Column("model_version", sa.String(length=40), nullable=False),
        sa.Column("sample_count", sa.Integer(), nullable=False, server_default="0"),
        sa.Column("last_execution_id", postgresql.UUID(as_uuid=True), nullable=True),
        sa.Column("trained_at", sa.DateTime(timezone=True), nullable=True),
        sa.Column("expires_at", sa.DateTime(timezone=True), nullable=True),
        sa.Column("last_error", sa.String(length=255), nullable=True),
        sa.Column(
            "updated_at",
            sa.DateTime(timezone=True),
            server_default=sa.text("now()"),
            nullable=False,
        ),
        sa.ForeignKeyConstraint(["workspace_id"], ["workspaces.id"], ondelete="CASCADE"),
        sa.ForeignKeyConstraint(["monitor_id"], ["monitors.id"], ondelete="CASCADE"),
        sa.UniqueConstraint(
            "monitor_id",
            "config_version",
            name="uq_anomaly_snapshot_monitor_config",
        ),
    )
    op.create_index("ix_anomaly_snapshots_workspace_id", "anomaly_snapshots", ["workspace_id"])
    op.create_index("ix_anomaly_snapshots_monitor_id", "anomaly_snapshots", ["monitor_id"])


def downgrade() -> None:
    op.drop_index("ix_anomaly_snapshots_monitor_id", table_name="anomaly_snapshots")
    op.drop_index("ix_anomaly_snapshots_workspace_id", table_name="anomaly_snapshots")
    op.drop_table("anomaly_snapshots")

    op.drop_column("incidents", "resolution_reason")
    op.drop_column("incidents", "config_version")

    op.drop_index("ix_executions_monitor_config", table_name="executions")
    op.drop_column("executions", "lease_token")
    op.drop_column("executions", "lifecycle_version")
    op.drop_column("executions", "config_version")

    op.drop_column("monitors", "adaptive_interval_seconds")
    op.drop_column("monitors", "lease_token")
    op.drop_column("monitors", "lifecycle_version")
    op.drop_column("monitors", "config_version")
