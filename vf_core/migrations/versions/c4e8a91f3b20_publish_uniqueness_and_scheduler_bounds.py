"""Add channel+content_version+schedule_occurrence_utc uniqueness to publish_intents.

Revision ID: c4e8a91f3b20
Revises: 8d0ecff0e414
Create Date: 2026-12-07 12:08:00.000000
"""

from __future__ import annotations

from typing import Sequence, Union

import sqlalchemy as sa
from alembic import op

revision: str = "c4e8a91f3b20"
down_revision: Union[str, Sequence[str], None] = "8d0ecff0e414"
branch_labels: Union[str, Sequence[str], None] = None
depends_on: Union[str, Sequence[str], None] = None


def upgrade() -> None:
    op.add_column("publish_intents", sa.Column("channel_id", sa.String(length=36), nullable=True))
    op.add_column(
        "publish_intents",
        sa.Column("content_version", sa.Integer(), nullable=False, server_default=sa.text("1")),
    )
    op.add_column("publish_intents", sa.Column("schedule_occurrence_utc", sa.DateTime(timezone=True), nullable=True))
    op.create_foreign_key(
        "fk_publish_intents_channel_id",
        "publish_intents",
        "channel_profiles",
        ["channel_id"],
        ["id"],
        ondelete="SET NULL",
    )
    op.create_index("ix_publish_intents_channel_id", "publish_intents", ["channel_id"])
    op.create_unique_constraint(
        "uq_publish_channel_version_occurrence",
        "publish_intents",
        ["channel_id", "content_version", "schedule_occurrence_utc"],
    )


def downgrade() -> None:
    op.drop_constraint("uq_publish_channel_version_occurrence", "publish_intents", type_="unique")
    op.drop_index("ix_publish_intents_channel_id", table_name="publish_intents")
    op.drop_constraint("fk_publish_intents_channel_id", "publish_intents", type_="foreignkey")
    op.drop_column("publish_intents", "schedule_occurrence_utc")
    op.drop_column("publish_intents", "content_version")
    op.drop_column("publish_intents", "channel_id")
