"""закладки и оценки, посты-вакансии, интерес по шкале 1–10

Revision ID: 3c1e7a9b52d4
Revises: fbd04d95f9d7
Create Date: 2026-10-02 17:00:00
"""
from collections.abc import Sequence

import sqlalchemy as sa
from alembic import op


revision: str = '3c1e7a9b52d4'
down_revision: str | None = 'fbd04d95f9d7'
branch_labels: str | Sequence[str] | None = None
depends_on: str | Sequence[str] | None = None


def upgrade() -> None:
    op.add_column('page_marks', sa.Column('reaction', sa.Integer(), server_default='0', nullable=False))
    op.add_column('post_marks', sa.Column('reaction', sa.Integer(), server_default='0', nullable=False))
    op.add_column('pages', sa.Column('interest_kind', sa.String(length=16), nullable=True))
    op.create_table('vacancy_posts',
    sa.Column('post_id', sa.Integer(), nullable=False),
    sa.Column('kind', sa.Enum('vacancy', 'internship', 'internship_info', 'digest', 'other', name='vacancykind', native_enum=False, length=32), nullable=False),
    sa.Column('title', sa.String(length=300), nullable=False),
    sa.Column('company', sa.String(length=256), nullable=True),
    sa.Column('is_ds', sa.Boolean(), nullable=False),
    sa.Column('levels', sa.JSON(), nullable=False),
    sa.Column('model', sa.String(length=128), nullable=True),
    sa.Column('prompt_version', sa.String(length=16), nullable=True),
    sa.Column('created_at', sa.DateTime(), nullable=False),
    sa.ForeignKeyConstraint(['post_id'], ['posts.id'], name=op.f('fk_vacancy_posts_post_id_posts'), ondelete='CASCADE'),
    sa.PrimaryKeyConstraint('post_id', name=op.f('pk_vacancy_posts'))
    )
    # Шкала интереса была 1–5, стала 1–10: старые оценки переводятся умножением на 2.
    # Отметка «интересно» не меняется: прежний порог 4 соответствует 8, новый порог — 7.
    op.execute("UPDATE pages SET interest_score = interest_score * 2 WHERE interest_score IS NOT NULL")
    # Стадия вакансий была заглушкой и отмечала дни выполненными — сбрасываем, чтобы
    # следующий запуск разобрал вакансии уже загруженных дней.
    op.execute("DELETE FROM day_stages WHERE stage = 'vacancies'")


def downgrade() -> None:
    op.execute("UPDATE pages SET interest_score = (interest_score + 1) / 2 WHERE interest_score IS NOT NULL")
    op.drop_table('vacancy_posts')
    with op.batch_alter_table('pages') as batch:
        batch.drop_column('interest_kind')
    with op.batch_alter_table('post_marks') as batch:
        batch.drop_column('reaction')
    with op.batch_alter_table('page_marks') as batch:
        batch.drop_column('reaction')
