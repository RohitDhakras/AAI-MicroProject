"""Add cluster_tasks (scheduling records for the distributed agent cluster).

Revision ID: 009_cluster_tasks
Revises: 008_agent_runs_add_columns
"""

import sqlalchemy as sa
from alembic import op

revision = "009_cluster_tasks"
down_revision = "008_agent_runs_add_columns"
branch_labels = None
depends_on = None


def upgrade() -> None:
    bind = op.get_bind()
    if sa.inspect(bind).has_table("cluster_tasks"):
        return
    op.create_table(
        "cluster_tasks",
        sa.Column("id", sa.Uuid(as_uuid=True), primary_key=True),
        sa.Column("run_id", sa.Uuid(as_uuid=True), nullable=False),
        sa.Column("batch_id", sa.String(40), nullable=False),
        sa.Column("strategy", sa.String(30), nullable=False),
        sa.Column("load_kind", sa.String(10), nullable=False, server_default="light"),
        sa.Column("extra_seconds", sa.Float(), nullable=False, server_default="0"),
        sa.Column("status", sa.String(20), nullable=False, server_default="queued"),
        sa.Column("worker_id", sa.String(80), nullable=True),
        sa.Column("attempts", sa.Integer(), nullable=False, server_default="0"),
        sa.Column("note", sa.String(200), nullable=True),
        sa.Column("queued_at", sa.DateTime(timezone=True), nullable=False),
        sa.Column("assigned_at", sa.DateTime(timezone=True), nullable=True),
        sa.Column("started_at", sa.DateTime(timezone=True), nullable=True),
        sa.Column("finished_at", sa.DateTime(timezone=True), nullable=True),
    )
    op.create_index("ix_cluster_tasks_run_id", "cluster_tasks", ["run_id"], unique=True)
    op.create_index("ix_cluster_tasks_batch_id", "cluster_tasks", ["batch_id"])
    op.create_index("ix_cluster_tasks_status", "cluster_tasks", ["status"])


def downgrade() -> None:
    op.drop_table("cluster_tasks")
