"""Students added in batch mode belong to the placement officer who added them.

Revision ID: 011_user_managed_by
Revises: 010_embeddings_table
"""

import sqlalchemy as sa
from alembic import op

revision = "011_user_managed_by"
down_revision = "010_embeddings_table"
branch_labels = None
depends_on = None

DEFAULT_USER_ID = "00000000-0000-0000-0000-000000000001"


def upgrade() -> None:
    op.add_column("users", sa.Column("managed_by", sa.Uuid(), nullable=True))
    op.create_foreign_key("fk_users_managed_by", "users", "users", ["managed_by"], ["id"], ondelete="SET NULL")
    op.create_index("ix_users_managed_by", "users", ["managed_by"])
    # students created by the earlier batch screen belonged to the local demo user
    op.execute(
        f"UPDATE users SET managed_by = '{DEFAULT_USER_ID}' "
        f"WHERE email LIKE '%@placement.local' AND id <> '{DEFAULT_USER_ID}'"
    )


def downgrade() -> None:
    op.drop_index("ix_users_managed_by", table_name="users")
    op.drop_constraint("fk_users_managed_by", "users", type_="foreignkey")
    op.drop_column("users", "managed_by")
