"""新增项目：翻译任务、候选术语归属项目，术语可属于项目术语库，任务存档自动抽取术语表

已有的翻译任务或候选术语不属于任何项目时，建项目 SHR-A1811-310 并把它们放进去；
没有这类数据时不建任何项目。

Revision ID: 0003
Revises: 0002
Create Date: 2026-12-15 15:00:00.000000

"""
from datetime import UTC, datetime
from typing import Sequence, Union

from alembic import op
import sqlalchemy as sa


# revision identifiers, used by Alembic.
revision: str = '0003'
down_revision: Union[str, Sequence[str], None] = '0002'
branch_labels: Union[str, Sequence[str], None] = None
depends_on: Union[str, Sequence[str], None] = None

LEGACY_PROJECT_CODE = 'SHR-A1811-310'


def upgrade() -> None:
    """Upgrade schema."""
    op.create_table('projects',
    sa.Column('id', sa.Integer(), autoincrement=True, nullable=False),
    sa.Column('code', sa.String(length=100), nullable=False),
    sa.Column('code_key', sa.String(length=100), nullable=False),
    sa.Column('name', sa.String(length=255), nullable=True),
    sa.Column('created_at', sa.DateTime(), nullable=False),
    sa.Column('updated_at', sa.DateTime(), nullable=False),
    sa.PrimaryKeyConstraint('id'),
    sa.UniqueConstraint('code_key'),
    mysql_charset='utf8mb4'
    )
    op.add_column('terms', sa.Column('project_id', sa.Integer(), nullable=True))
    op.create_index(op.f('ix_terms_project_id'), 'terms', ['project_id'], unique=False)
    op.create_foreign_key('fk_terms_project_id', 'terms', 'projects', ['project_id'], ['id'], ondelete='CASCADE')

    op.add_column('translation_jobs', sa.Column('project_id', sa.Integer(), nullable=True))
    op.add_column('translation_jobs', sa.Column('auto_terms_path', sa.String(length=500), nullable=True))
    op.add_column('candidate_terms', sa.Column('project_id', sa.Integer(), nullable=True))

    bind = op.get_bind()
    orphans = bind.execute(sa.text(
        'SELECT (SELECT COUNT(*) FROM translation_jobs WHERE project_id IS NULL)'
        ' + (SELECT COUNT(*) FROM candidate_terms WHERE project_id IS NULL)'
    )).scalar()
    if orphans:
        now = datetime.now(UTC).replace(tzinfo=None)
        bind.execute(
            sa.text('INSERT INTO projects (code, code_key, name, created_at, updated_at)'
                    ' VALUES (:code, :key, NULL, :now, :now)'),
            {'code': LEGACY_PROJECT_CODE, 'key': LEGACY_PROJECT_CODE.lower(), 'now': now},
        )
        project_id = bind.execute(
            sa.text('SELECT id FROM projects WHERE code_key = :key'), {'key': LEGACY_PROJECT_CODE.lower()}
        ).scalar()
        bind.execute(sa.text('UPDATE translation_jobs SET project_id = :id WHERE project_id IS NULL'),
                     {'id': project_id})
        bind.execute(sa.text('UPDATE candidate_terms SET project_id = :id WHERE project_id IS NULL'),
                     {'id': project_id})

    op.alter_column('translation_jobs', 'project_id', existing_type=sa.Integer(), nullable=False)
    op.create_index(op.f('ix_translation_jobs_project_id'), 'translation_jobs', ['project_id'], unique=False)
    op.create_foreign_key('fk_translation_jobs_project_id', 'translation_jobs', 'projects',
                          ['project_id'], ['id'], ondelete='RESTRICT')
    op.alter_column('candidate_terms', 'project_id', existing_type=sa.Integer(), nullable=False)
    op.create_index(op.f('ix_candidate_terms_project_id'), 'candidate_terms', ['project_id'], unique=False)
    op.create_foreign_key('fk_candidate_terms_project_id', 'candidate_terms', 'projects',
                          ['project_id'], ['id'], ondelete='CASCADE')


def downgrade() -> None:
    """Downgrade schema. 项目术语库里的术语会被删除。"""
    op.drop_constraint('fk_candidate_terms_project_id', 'candidate_terms', type_='foreignkey')
    op.drop_index(op.f('ix_candidate_terms_project_id'), table_name='candidate_terms')
    op.drop_column('candidate_terms', 'project_id')
    op.drop_constraint('fk_translation_jobs_project_id', 'translation_jobs', type_='foreignkey')
    op.drop_index(op.f('ix_translation_jobs_project_id'), table_name='translation_jobs')
    op.drop_column('translation_jobs', 'auto_terms_path')
    op.drop_column('translation_jobs', 'project_id')
    op.execute('DELETE FROM terms WHERE project_id IS NOT NULL')
    op.drop_constraint('fk_terms_project_id', 'terms', type_='foreignkey')
    op.drop_index(op.f('ix_terms_project_id'), table_name='terms')
    op.drop_column('terms', 'project_id')
    op.drop_table('projects')
