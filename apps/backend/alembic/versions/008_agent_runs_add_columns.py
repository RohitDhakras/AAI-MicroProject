"""Add missing columns to agent_runs; agent_events is already correct.

Drift found between models/agent.py and migration 006_agent_models:

agent_runs — MISSING columns:
  - plan               JSON nullable  (serialised AgentStep list)
  - best_score_pct     FLOAT nullable (highest verify_match score)
  - applied_resume_version_id  VARCHAR(64) nullable (resume version from apply_suggestions)
  - finished_at        TIMESTAMPTZ nullable (set when run reaches terminal status)

agent_events — already has all columns (id, run_id, event_type, agent_name, source,
  summary, payload, created_at). No changes needed.

All other tables were covered by 007_reconcile_model_drift.

Revision ID: 008_agent_runs_add_columns
Revises: 007_reconcile_model_drift
"""

import sqlalchemy as sa
from alembic import op

revision = '008_agent_runs_add_columns'
down_revision = '007_reconcile_model_drift'
branch_labels = None
depends_on = None


def upgrade() -> None:
    op.add_column(
        'agent_runs',
        sa.Column(
            'plan',
            sa.JSON(),
            nullable=True,
            comment='Serialised list of AgentStep snapshots; updated after every step.',
        ),
    )
    op.add_column(
        'agent_runs',
        sa.Column(
            'best_score_pct',
            sa.Float(),
            nullable=True,
            comment='Highest verify_match score seen during the run.',
        ),
    )
    op.add_column(
        'agent_runs',
        sa.Column(
            'applied_resume_version_id',
            sa.String(length=64),
            nullable=True,
            comment='ID of the new resume version created by apply_suggestions.',
        ),
    )
    op.add_column(
        'agent_runs',
        sa.Column(
            'finished_at',
            sa.DateTime(timezone=True),
            nullable=True,
            comment='Set when the run reaches a terminal status.',
        ),
    )


def downgrade() -> None:
    op.drop_column('agent_runs', 'finished_at')
    op.drop_column('agent_runs', 'applied_resume_version_id')
    op.drop_column('agent_runs', 'best_score_pct')
    op.drop_column('agent_runs', 'plan')

