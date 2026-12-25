"""术语记录创建时间

以前只记修改时间；已有术语的创建时间用当时的修改时间填（没改过的术语两者相同）。回退时删掉这个字段。

Revision ID: 0009
Revises: 0008
Create Date: 2026-12-25 11:00:00.000000

"""
from typing import Sequence, Union

from alembic import op
import sqlalchemy as sa


# revision identifiers, used by Alembic.
revision: str = '0009'
down_revision: Union[str, Sequence[str], None] = '0008'
branch_labels: Union[str, Sequence[str], None] = None
depends_on: Union[str, Sequence[str], None] = None


def upgrade() -> None:
    """Upgrade schema."""
    op.add_column('terms', sa.Column('created_at', sa.DateTime(), nullable=True))
    op.execute("UPDATE terms SET created_at = updated_at")
    op.alter_column('terms', 'created_at', existing_type=sa.DateTime(), nullable=False)


def downgrade() -> None:
    """Downgrade schema."""
    op.drop_column('terms', 'created_at')
