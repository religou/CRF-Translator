"""术语增加分类（ADR 0005）

已有术语一律记为“其他”。

Revision ID: 0005
Revises: 0004
Create Date: 2026-12-17 16:00:00.000000

"""
from typing import Sequence, Union

from alembic import op
import sqlalchemy as sa


# revision identifiers, used by Alembic.
revision: str = '0005'
down_revision: Union[str, Sequence[str], None] = '0004'
branch_labels: Union[str, Sequence[str], None] = None
depends_on: Union[str, Sequence[str], None] = None


def upgrade() -> None:
    """Upgrade schema."""
    op.add_column('terms', sa.Column('category', sa.String(length=20), nullable=False, server_default='other'))


def downgrade() -> None:
    """Downgrade schema. 同一中英文按分类存的多条记录只保留 id 最小的一条，否则回退后违反原文唯一。"""
    op.execute(
        'DELETE FROM terms WHERE id NOT IN ('
        ' SELECT keep_id FROM (SELECT MIN(id) AS keep_id FROM terms'
        ' GROUP BY project_id, zh_key, en_key, applicable_direction) AS keep)'
    )
    op.drop_column('terms', 'category')
