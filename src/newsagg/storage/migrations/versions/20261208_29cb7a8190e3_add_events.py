"""MODULE_CONTRACT: storage/migrations/versions/20261208_29cb7a8190e3_add_events.py
PURPOSE: add the event catalog, sources and per-post extraction status (DESIGN §9.12).

Revision ID: 29cb7a8190e3
Revises: 9a3c5e7b1d20
Create Date: 2026-12-08 19:51:54.791760
"""

from collections.abc import Sequence

import sqlalchemy as sa
from alembic import op


revision: str = "29cb7a8190e3"
down_revision: str | None = "9a3c5e7b1d20"
branch_labels: str | Sequence[str] | None = None
depends_on: str | Sequence[str] | None = None


def upgrade() -> None:
    """PURPOSE: create event tables without altering existing posts and stages."""
    op.create_table(
        "events",
        sa.Column("id", sa.Integer(), nullable=False),
        sa.Column(
            "kind",
            sa.Enum("hackathon", "event", "competition", name="eventkind", native_enum=False, length=32),
            nullable=False,
        ),
        sa.Column("title", sa.String(length=300), nullable=False),
        sa.Column("title_key", sa.String(length=300), nullable=False),
        sa.Column("starts_on", sa.Date(), nullable=True),
        sa.Column("registration_until", sa.Date(), nullable=True),
        sa.Column("url", sa.Text(), nullable=True),
        sa.Column("url_key", sa.Text(), nullable=True),
        sa.Column("first_seen_at", sa.DateTime(), nullable=False),
        sa.Column("starred", sa.Boolean(), server_default=sa.text("0"), nullable=False),
        sa.Column("reaction", sa.Integer(), server_default=sa.text("0"), nullable=False),
        sa.PrimaryKeyConstraint("id", name=op.f("pk_events")),
    )
    with op.batch_alter_table("events", schema=None) as batch_op:
        batch_op.create_index(batch_op.f("ix_events_first_seen_at"), ["first_seen_at"], unique=False)
        batch_op.create_index("ix_events_kind_title_key", ["kind", "title_key"], unique=False)

    op.create_table(
        "event_posts",
        sa.Column("post_id", sa.Integer(), nullable=False),
        sa.ForeignKeyConstraint(
            ["post_id"], ["posts.id"], name=op.f("fk_event_posts_post_id_posts"), ondelete="CASCADE"
        ),
        sa.PrimaryKeyConstraint("post_id", name=op.f("pk_event_posts")),
    )
    op.create_table(
        "event_sources",
        sa.Column("event_id", sa.Integer(), nullable=False),
        sa.Column("post_id", sa.Integer(), nullable=False),
        sa.ForeignKeyConstraint(
            ["event_id"], ["events.id"], name=op.f("fk_event_sources_event_id_events"), ondelete="CASCADE"
        ),
        sa.ForeignKeyConstraint(
            ["post_id"], ["posts.id"], name=op.f("fk_event_sources_post_id_posts"), ondelete="CASCADE"
        ),
        sa.PrimaryKeyConstraint("event_id", "post_id", name=op.f("pk_event_sources")),
    )


def downgrade() -> None:
    """PURPOSE: drop the event catalog and its dependent tables."""
    op.drop_table("event_sources")
    op.drop_table("event_posts")
    with op.batch_alter_table("events", schema=None) as batch_op:
        batch_op.drop_index("ix_events_kind_title_key")
        batch_op.drop_index(batch_op.f("ix_events_first_seen_at"))

    op.drop_table("events")
