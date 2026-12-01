"""Repository/policy-scoped immutable AI payloads and validated review cache."""

import sqlalchemy as sa
from alembic import op
from sqlalchemy.dialects.postgresql import JSONB

revision = "0003"
down_revision = "0002"
branch_labels = None
depends_on = None


def upgrade() -> None:
    for table in ("ai_review_cache", "ai_payloads"):
        op.create_table(
            table,
            sa.Column(
                "repository_id",
                sa.String(36),
                sa.ForeignKey("repositories.id", ondelete="CASCADE"),
                primary_key=True,
            ),
            sa.Column("scope", sa.String(64), primary_key=True),
            sa.Column("key", sa.String(64), primary_key=True),
            sa.Column("document", JSONB, nullable=False),
            sa.Column("created_at", sa.DateTime(timezone=True), nullable=False),
        )


def downgrade() -> None:
    op.drop_table("ai_payloads")
    op.drop_table("ai_review_cache")
