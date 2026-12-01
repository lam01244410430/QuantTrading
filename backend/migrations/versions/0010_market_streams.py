import sqlalchemy as sa
from alembic import op

revision = "0010_market_streams"
down_revision = "0009_knowledge"
branch_labels = None
depends_on = None

GROUP = "paper-strategy"


def upgrade():
    op.create_table(
        "market_series_state",
        sa.Column("exchange", sa.String(32), primary_key=True),
        sa.Column("market", sa.String(32), primary_key=True),
        sa.Column("symbol", sa.String(16), primary_key=True),
        sa.Column("timeframe", sa.String(8), primary_key=True),
        sa.Column("status", sa.String(12), nullable=False),
        sa.Column("last_closed_open_ts", sa.DateTime(timezone=True)),
        sa.Column("updated_at", sa.DateTime(timezone=True), server_default=sa.func.now(), nullable=False),
        sa.CheckConstraint("status IN ('backfilling', 'live', 'gap')"),
    )
    op.add_column("candle_outbox", sa.Column(
        "created_at", sa.DateTime(timezone=True), server_default=sa.func.now(), nullable=False,
    ))
    op.add_column("processed_candle_events", sa.Column(
        "consumer_group", sa.String(64), server_default=GROUP, nullable=False,
    ))
    op.add_column("processed_candle_events", sa.Column(
        "processed_at", sa.DateTime(timezone=True), server_default=sa.func.now(), nullable=False,
    ))
    op.drop_constraint("processed_candle_events_pkey", "processed_candle_events", type_="primary")
    op.create_primary_key("processed_candle_events_pkey", "processed_candle_events", ["event_id", "consumer_group"])
    op.add_column("candle_dead_letters", sa.Column(
        "consumer_group", sa.String(64), server_default=GROUP, nullable=False,
    ))
    op.drop_constraint("candle_dead_letters_pkey", "candle_dead_letters", type_="primary")
    op.create_primary_key(
        "candle_dead_letters_pkey", "candle_dead_letters", ["stream", "consumer_group", "message_id"],
    )


def downgrade():
    op.execute(sa.text("DELETE FROM candle_dead_letters WHERE consumer_group <> :g").bindparams(g=GROUP))
    op.drop_constraint("candle_dead_letters_pkey", "candle_dead_letters", type_="primary")
    op.drop_column("candle_dead_letters", "consumer_group")
    op.create_primary_key("candle_dead_letters_pkey", "candle_dead_letters", ["stream", "message_id"])
    op.execute(sa.text("DELETE FROM processed_candle_events WHERE consumer_group <> :g").bindparams(g=GROUP))
    op.drop_constraint("processed_candle_events_pkey", "processed_candle_events", type_="primary")
    op.drop_column("processed_candle_events", "processed_at")
    op.drop_column("processed_candle_events", "consumer_group")
    op.create_primary_key("processed_candle_events_pkey", "processed_candle_events", ["event_id"])
    op.drop_column("candle_outbox", "created_at")
    op.drop_table("market_series_state")
