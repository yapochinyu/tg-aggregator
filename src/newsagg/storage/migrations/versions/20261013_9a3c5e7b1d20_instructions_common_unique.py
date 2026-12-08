"""уникальность версии общей инструкции (instructions.area_id IS NULL)

Revision ID: 9a3c5e7b1d20
Revises: 7d2f4b8a1c63
Create Date: 2026-10-13 12:00:00
"""
from collections.abc import Sequence

import sqlalchemy as sa
from alembic import op


revision: str = '9a3c5e7b1d20'
down_revision: str | None = '7d2f4b8a1c63'
branch_labels: str | Sequence[str] | None = None
depends_on: str | Sequence[str] | None = None


def upgrade() -> None:
    # Дубли общей инструкции: по каждой версии оставляем запись с наибольшим id.
    op.execute(
        "DELETE FROM instructions WHERE area_id IS NULL AND id NOT IN "
        "(SELECT MAX(id) FROM instructions WHERE area_id IS NULL GROUP BY version)"
    )
    op.create_index(
        'uq_instructions_common_version',
        'instructions',
        ['version'],
        unique=True,
        sqlite_where=sa.text('area_id IS NULL'),
    )


def downgrade() -> None:
    # Удалённые в upgrade дубли не восстанавливаются.
    op.drop_index(
        'uq_instructions_common_version',
        table_name='instructions',
        sqlite_where=sa.text('area_id IS NULL'),
    )
