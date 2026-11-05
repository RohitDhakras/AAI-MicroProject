"""Create the embeddings cache table (it was missing from earlier migrations).

Revision ID: 010_embeddings_table
Revises: 009_cluster_tasks
"""

import sqlalchemy as sa
from alembic import op
from pgvector.sqlalchemy import Vector

revision = "010_embeddings_table"
down_revision = "009_cluster_tasks"
branch_labels = None
depends_on = None


def upgrade() -> None:
    bind = op.get_bind()
    if sa.inspect(bind).has_table("embeddings"):
        return
    op.execute("CREATE EXTENSION IF NOT EXISTS vector")
    op.create_table(
        "embeddings",
        sa.Column("id", sa.Uuid(as_uuid=True), primary_key=True),
        sa.Column("source_type", sa.String(50), nullable=False),
        sa.Column("source_id", sa.String(255), nullable=False),
        sa.Column("chunk_text", sa.Text(), nullable=False),
        sa.Column("text_hash", sa.String(64), nullable=False),
        sa.Column("embedding", Vector(768), nullable=False),
        sa.Column("model_name", sa.String(100), nullable=False, server_default="nomic-embed-text"),
        sa.Column("embedding_dim", sa.Integer(), nullable=False, server_default="768"),
        sa.Column("metadata_json", sa.JSON(), nullable=True),
        sa.Column("created_at", sa.DateTime(timezone=True), nullable=False, server_default=sa.func.now()),
    )
    op.create_index("ix_embeddings_source_type", "embeddings", ["source_type"])
    op.create_index("ix_embeddings_source_id", "embeddings", ["source_id"])
    op.create_index("ix_embeddings_text_hash", "embeddings", ["text_hash"])
    op.create_index("ix_embeddings_source_hash", "embeddings", ["source_type", "text_hash"])
    op.create_index("ix_embeddings_model_hash", "embeddings", ["model_name", "text_hash"])


def downgrade() -> None:
    op.drop_table("embeddings")
