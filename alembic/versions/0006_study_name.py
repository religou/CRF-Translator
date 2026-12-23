"""研究名称分中文、英文；翻译任务记录封面标题没按研究名称翻译的原因；删除系统写入的封面标题术语（ADR 0006）

原来的研究名称改名为中文研究名称，长度上限从 255 放宽到 500。系统按版面写入项目术语库的“封面标题”术语
都是封面标题里的片段，现在只出现在封面标题里的术语不再写入，所以删掉这些记录（来源为全局或自动抽取的），
人工的和全局术语库里的不动。回退时不恢复删掉的术语。

Revision ID: 0006
Revises: 0005
Create Date: 2026-12-23 10:00:00.000000

"""
from typing import Sequence, Union

from alembic import op
import sqlalchemy as sa


# revision identifiers, used by Alembic.
revision: str = '0006'
down_revision: Union[str, Sequence[str], None] = '0005'
branch_labels: Union[str, Sequence[str], None] = None
depends_on: Union[str, Sequence[str], None] = None


def upgrade() -> None:
    """Upgrade schema."""
    op.alter_column('projects', 'name', new_column_name='name_zh',
                    existing_type=sa.String(length=255), type_=sa.String(length=500), existing_nullable=True)
    op.add_column('projects', sa.Column('name_en', sa.String(length=500), nullable=True))
    op.add_column('translation_jobs', sa.Column('cover_title_issue', sa.String(length=20), nullable=True))
    op.execute(
        "DELETE FROM terms WHERE project_id IS NOT NULL AND category = 'cover' AND origin IN ('global', 'auto')"
    )


def downgrade() -> None:
    """Downgrade schema. 中文研究名称超过 255 个字符的部分截掉；英文研究名称丢弃。"""
    op.drop_column('translation_jobs', 'cover_title_issue')
    op.drop_column('projects', 'name_en')
    op.execute("UPDATE projects SET name_zh = SUBSTRING(name_zh, 1, 255)")
    op.alter_column('projects', 'name_zh', new_column_name='name',
                    existing_type=sa.String(length=500), type_=sa.String(length=255), existing_nullable=True)
