"""Initial investigation, repository, audit and webhook records."""

import sqlalchemy as sa
from alembic import op
from sqlalchemy.dialects.postgresql import JSONB

revision = "0001"
down_revision = None
branch_labels = None
depends_on = None


def upgrade() -> None:
    op.create_table(
        "repositories",
        sa.Column("id", sa.String(36), primary_key=True),
        sa.Column("name", sa.String(120), nullable=False),
        sa.Column("path", sa.Text, nullable=False, unique=True),
        sa.Column("data_policy", sa.String(24), nullable=False),
        sa.Column("created_at", sa.DateTime(timezone=True), nullable=False),
    )
    op.create_table(
        "investigations",
        sa.Column("id", sa.String(36), primary_key=True),
        sa.Column("repository_id", sa.String(36), sa.ForeignKey("repositories.id"), nullable=False),
        sa.Column("request", JSONB, nullable=False),
        sa.Column("request_hash", sa.String(64), nullable=False),
        sa.Column("idempotency_key", sa.String(160), unique=True),
        sa.Column("status", sa.String(24), nullable=False),
        sa.Column("stage", sa.String(32), nullable=False),
        sa.Column("generation", sa.Integer, nullable=False),
        sa.Column("attempt_id", sa.String(36)),
        sa.Column("attempts", sa.Integer, nullable=False),
        sa.Column("job_id", sa.Integer),
        sa.Column("error", sa.Text),
        sa.Column("deterministic_report", JSONB),
        sa.Column("report", JSONB),
        sa.Column("artifact_manifest", JSONB),
        sa.Column("finding_count", sa.Integer, nullable=False),
        sa.Column("risk_band", sa.String(24)),
        sa.Column("created_at", sa.DateTime(timezone=True), nullable=False),
        sa.Column("updated_at", sa.DateTime(timezone=True), nullable=False),
        sa.Column("heartbeat_at", sa.DateTime(timezone=True)),
        sa.Column("completed_at", sa.DateTime(timezone=True)),
    )
    op.create_index("ix_investigations_repository_id", "investigations", ["repository_id"])
    op.create_index("ix_investigations_status", "investigations", ["status"])
    op.create_index("ix_investigation_created_id", "investigations", ["created_at", "id"])
    op.create_table(
        "audit_events",
        sa.Column("id", sa.Integer, primary_key=True, autoincrement=True),
        sa.Column(
            "investigation_id", sa.String(36), sa.ForeignKey("investigations.id"), nullable=False
        ),
        sa.Column("event", sa.String(64), nullable=False),
        sa.Column("details", JSONB, nullable=False),
        sa.Column("created_at", sa.DateTime(timezone=True), nullable=False),
    )
    op.create_index("ix_audit_events_investigation_id", "audit_events", ["investigation_id"])
    op.create_table(
        "webhook_deliveries",
        sa.Column("id", sa.String(160), primary_key=True),
        sa.Column("investigation_id", sa.String(36), sa.ForeignKey("investigations.id")),
        sa.Column("received_at", sa.DateTime(timezone=True), nullable=False),
    )


def downgrade() -> None:
    op.drop_table("webhook_deliveries")
    op.drop_table("audit_events")
    op.drop_table("investigations")
    op.drop_table("repositories")
