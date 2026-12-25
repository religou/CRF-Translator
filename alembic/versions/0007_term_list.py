"""翻译任务记录术语清单的位置（按术语翻译，ADR 0007）

Revision ID: 0007
Revises: 0006
Create Date: 2026-12-24 10:00:00.000000

"""
from typing import Sequence, Union

from alembic import op
import sqlalchemy as sa


# revision identifiers, used by Alembic.
revision: str = '0007'
down_revision: Union[str, Sequence[str], None] = '0006'
branch_labels: Union[str, Sequence[str], None] = None
depends_on: Union[str, Sequence[str], None] = None


def upgrade() -> None:
    """Upgrade schema."""
    op.add_column('translation_jobs', sa.Column('term_list_path', sa.String(length=500), nullable=True))


def downgrade() -> None:
    """Downgrade schema. 术语清单文件留在 data/snapshots 下，只是不再关联到任务。"""
    op.drop_column('translation_jobs', 'term_list_path')
