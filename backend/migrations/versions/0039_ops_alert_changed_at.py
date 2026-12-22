"""When an ops alert last opened, reopened or resolved, so Telegram can forward each change once.

`last_seen_at` moves on every failing sweep and `opened_at` keeps the first opening of a
reopened incident, so neither marks a state change.
"""
import sqlalchemy as sa
from alembic import op

revision = "0039_ops_alert_changed_at"
down_revision = "0038_paper_bot_capital"
branch_labels = None
depends_on = None


def upgrade():
    op.add_column("ops_alerts", sa.Column("changed_at", sa.DateTime(timezone=True)))
    op.execute("UPDATE ops_alerts SET changed_at = COALESCE(resolved_at, last_seen_at)")
    op.alter_column("ops_alerts", "changed_at", nullable=False)


def downgrade():
    op.drop_column("ops_alerts", "changed_at")
