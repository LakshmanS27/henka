"""Application-owned LangGraph checkpoints, pending writes and cumulative budgets."""

import sqlalchemy as sa
from alembic import op
from sqlalchemy.dialects.postgresql import JSONB

revision = "0002"
down_revision = "0001"
branch_labels = None
depends_on = None


def upgrade() -> None:
    op.create_table(
        "ai_runs",
        sa.Column(
            "investigation_id",
            sa.String(36),
            sa.ForeignKey("investigations.id", ondelete="CASCADE"),
            primary_key=True,
        ),
        sa.Column("identity", sa.String(64), nullable=False),
        sa.Column("budget", JSONB),
        sa.Column("created_at", sa.DateTime(timezone=True), nullable=False),
        sa.Column("updated_at", sa.DateTime(timezone=True), nullable=False),
    )
    op.create_table(
        "ai_checkpoints",
        sa.Column(
            "investigation_id",
            sa.String(36),
            sa.ForeignKey("ai_runs.investigation_id", ondelete="CASCADE"),
            primary_key=True,
        ),
        sa.Column("namespace", sa.String(256), primary_key=True),
        sa.Column("checkpoint_id", sa.String(64), primary_key=True),
        sa.Column("parent_checkpoint_id", sa.String(64)),
        sa.Column("checkpoint", JSONB, nullable=False),
        sa.Column("checkpoint_metadata", JSONB, nullable=False),
    )
    op.create_table(
        "ai_checkpoint_writes",
        sa.Column(
            "investigation_id",
            sa.String(36),
            sa.ForeignKey("ai_runs.investigation_id", ondelete="CASCADE"),
            primary_key=True,
        ),
        sa.Column("namespace", sa.String(256), primary_key=True),
        sa.Column("checkpoint_id", sa.String(64), primary_key=True),
        sa.Column("task_id", sa.String(64), primary_key=True),
        sa.Column("index", sa.Integer, primary_key=True),
        sa.Column("task_path", sa.Text, nullable=False),
        sa.Column("channel", sa.Text, nullable=False),
        sa.Column("value", JSONB, nullable=False),
    )


def downgrade() -> None:
    op.drop_table("ai_checkpoint_writes")
    op.drop_table("ai_checkpoints")
    op.drop_table("ai_runs")
