"""Index unpublished exchange outbox rows for batched relay.

The exchange relay publishes only unpublished rows in its hot path. Stale published
rows are handled by the slower recovery sweep, so this partial index covers the hot query.
"""
import sqlalchemy as sa
from alembic import op

revision = "0040_stream_unpublished_index"
down_revision = "0039_ops_alert_changed_at"
branch_labels = None
depends_on = None


def upgrade():
    op.create_index(
        "ix_candle_outbox_unpublished",
        "candle_outbox",
        ["exchange", "market", "open_ts", "id"],
        postgresql_where=sa.text("published_at IS NULL"),
    )


def downgrade():
    op.drop_index("ix_candle_outbox_unpublished", table_name="candle_outbox")
