"""вакансии как отдельные записи со ссылкой; тексты ссылок у постов

Revision ID: 7d2f4b8a1c63
Revises: 3c1e7a9b52d4
Create Date: 2026-10-02 21:00:00
"""
from collections.abc import Sequence

import sqlalchemy as sa
from alembic import op


revision: str = '7d2f4b8a1c63'
down_revision: str | None = '3c1e7a9b52d4'
branch_labels: str | Sequence[str] | None = None
depends_on: str | Sequence[str] | None = None


def upgrade() -> None:
    op.add_column('posts', sa.Column('link_anchors', sa.JSON(), nullable=True))
    op.add_column('vacancies', sa.Column('kind', sa.String(length=32), server_default='vacancy', nullable=False))
    op.add_column('vacancies', sa.Column('url', sa.String(length=1024), nullable=True))
    op.add_column('vacancies', sa.Column('is_ds', sa.Boolean(), server_default='0', nullable=False))
    op.add_column('vacancies', sa.Column('levels', sa.JSON(), server_default='[]', nullable=False))
    op.add_column('vacancies', sa.Column('name_key', sa.String(length=512), nullable=True))
    op.add_column('vacancies', sa.Column('first_seen_at', sa.DateTime(), nullable=True))
    op.add_column('vacancies', sa.Column('starred', sa.Boolean(), server_default='0', nullable=False))
    op.add_column('vacancies', sa.Column('reaction', sa.Integer(), server_default='0', nullable=False))
    op.create_index(op.f('ix_vacancies_name_key'), 'vacancies', ['name_key'], unique=False)
    # Стадия вакансий теперь выделяет из постов отдельные вакансии со ссылками — прежний разбор
    # «пост = строка» сбрасываем, следующий запуск разберёт уже загруженные посты заново.
    op.execute("DELETE FROM vacancy_sources")
    op.execute("DELETE FROM vacancies")
    op.execute("DELETE FROM vacancy_posts")
    op.execute("DELETE FROM day_stages WHERE stage = 'vacancies'")


def downgrade() -> None:
    op.drop_index(op.f('ix_vacancies_name_key'), table_name='vacancies')
    with op.batch_alter_table('vacancies') as batch:
        for column in ('reaction', 'starred', 'first_seen_at', 'name_key', 'levels', 'is_ds', 'url', 'kind'):
            batch.drop_column(column)
    with op.batch_alter_table('posts') as batch:
        batch.drop_column('link_anchors')
