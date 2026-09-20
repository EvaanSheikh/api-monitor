"""persist response sizes

Revision ID: 0004_response_sizes
Revises: 0003_incidents
Create Date: 2026-08-16
"""
import sqlalchemy as sa

from alembic import op

revision = "0004_response_sizes"
down_revision = "0003_incidents"
branch_labels = None
depends_on = None


def upgrade() -> None:
    op.add_column("executions", sa.Column("response_size_bytes", sa.Integer()))
    op.add_column("execution_attempts", sa.Column("response_size_bytes", sa.Integer()))


def downgrade() -> None:
    op.drop_column("execution_attempts", "response_size_bytes")
    op.drop_column("executions", "response_size_bytes")
