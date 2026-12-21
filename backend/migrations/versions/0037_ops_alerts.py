import sqlalchemy as sa
from alembic import op
from sqlalchemy.dialects import postgresql

revision = "0037_ops_alerts"
down_revision = "0036_paper_hedge_account_cap"
branch_labels = None
depends_on = None


def upgrade():
    op.create_table(
        "ops_alerts",
        sa.Column("key", sa.String(96), primary_key=True),
        sa.Column("kind", sa.String(12), nullable=False),
        sa.Column("severity", sa.String(8), nullable=False),
        sa.Column("status", sa.String(8), nullable=False),
        sa.Column("detail", postgresql.JSONB(), nullable=False),
        sa.Column("opened_at", sa.DateTime(timezone=True), nullable=False),
        sa.Column("last_seen_at", sa.DateTime(timezone=True), nullable=False),
        sa.Column("resolved_at", sa.DateTime(timezone=True)),
        sa.Column("reopen_count", sa.Integer(), nullable=False, server_default="0"),
        sa.CheckConstraint("kind IN ('telemetry', 'data', 'process', 'decisions')", name="ck_ops_alerts_kind"),
        sa.CheckConstraint("severity IN ('warning', 'critical')", name="ck_ops_alerts_severity"),
        sa.CheckConstraint(
            "(status = 'open' AND resolved_at IS NULL) OR (status = 'resolved' AND resolved_at IS NOT NULL)",
            name="ck_ops_alerts_status",
        ),
    )


def downgrade():
    op.drop_table("ops_alerts")
