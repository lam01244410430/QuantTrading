"""Remember the Redis Stream id assigned to each exchange outbox publication.

The id lets recovery distinguish a slow consumer (the entry still exists and is pending or
not yet delivered) from Redis/group loss (the entry is gone or the group passed it without a
pending delivery). Existing rows keep NULL and use the conservative legacy fallback.
"""
import sqlalchemy as sa
from alembic import op

revision = "0041_candle_outbox_stream_id"
down_revision = "0040_stream_unpublished_index"
branch_labels = None
depends_on = None


def upgrade():
    op.add_column("candle_outbox", sa.Column("stream_message_id", sa.String(length=64)))


def downgrade():
    op.drop_column("candle_outbox", "stream_message_id")
