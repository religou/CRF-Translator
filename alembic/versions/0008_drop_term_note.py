"""术语去掉备注字段

去掉时全部 6703 条术语都没有备注，不丢数据。回退时把字段加回来，内容为空。

Revision ID: 0008
Revises: 0007
Create Date: 2026-12-25 10:00:00.000000

"""
from typing import Sequence, Union

from alembic import op
import sqlalchemy as sa


# revision identifiers, used by Alembic.
revision: str = '0008'
down_revision: Union[str, Sequence[str], None] = '0007'
branch_labels: Union[str, Sequence[str], None] = None
depends_on: Union[str, Sequence[str], None] = None


def upgrade() -> None:
    """Upgrade schema."""
    op.drop_column('terms', 'note')


def downgrade() -> None:
    """Downgrade schema."""
    op.add_column('terms', sa.Column('note', sa.String(length=1000), nullable=True))
