"""去掉候选术语；术语记录来源和写入它的翻译任务（ADR 0004）

未审核的候选术语直接删除。已有术语的来源一律记为人工。

Revision ID: 0004
Revises: 0003
Create Date: 2026-12-16 15:00:00.000000

"""
from typing import Sequence, Union

from alembic import op
import sqlalchemy as sa


# revision identifiers, used by Alembic.
revision: str = '0004'
down_revision: Union[str, Sequence[str], None] = '0003'
branch_labels: Union[str, Sequence[str], None] = None
depends_on: Union[str, Sequence[str], None] = None


def upgrade() -> None:
    """Upgrade schema."""
    op.drop_table('candidate_terms')
    op.add_column('terms', sa.Column('origin', sa.String(length=20), nullable=False, server_default='manual'))
    op.add_column('terms', sa.Column('source_job_id', sa.Integer(), nullable=True))
    op.create_foreign_key('fk_terms_source_job_id', 'terms', 'translation_jobs',
                          ['source_job_id'], ['id'], ondelete='SET NULL')


def downgrade() -> None:
    """Downgrade schema. 候选术语表重建为空表。"""
    op.drop_constraint('fk_terms_source_job_id', 'terms', type_='foreignkey')
    op.drop_column('terms', 'source_job_id')
    op.drop_column('terms', 'origin')
    op.create_table('candidate_terms',
    sa.Column('id', sa.Integer(), autoincrement=True, nullable=False),
    sa.Column('project_id', sa.Integer(), nullable=False),
    sa.Column('zh', sa.String(length=500), nullable=False),
    sa.Column('en', sa.String(length=500), nullable=False),
    sa.Column('zh_key', sa.String(length=500), nullable=False),
    sa.Column('en_key', sa.String(length=500), nullable=False),
    sa.Column('source_job_id', sa.Integer(), nullable=True),
    sa.Column('created_at', sa.DateTime(), nullable=False),
    sa.ForeignKeyConstraint(['source_job_id'], ['translation_jobs.id'], ondelete='SET NULL'),
    sa.ForeignKeyConstraint(['project_id'], ['projects.id'], name='fk_candidate_terms_project_id', ondelete='CASCADE'),
    sa.PrimaryKeyConstraint('id'),
    mysql_charset='utf8mb4'
    )
    op.create_index(op.f('ix_candidate_terms_en_key'), 'candidate_terms', ['en_key'], unique=False)
    op.create_index(op.f('ix_candidate_terms_zh_key'), 'candidate_terms', ['zh_key'], unique=False)
    op.create_index(op.f('ix_candidate_terms_project_id'), 'candidate_terms', ['project_id'], unique=False)
