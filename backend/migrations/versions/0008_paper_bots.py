import sqlalchemy as sa
from alembic import op
from sqlalchemy.dialects.postgresql import JSONB

revision = "0008_paper_bots"
down_revision = "0007_paper_risk"
branch_labels = None
depends_on = None


def upgrade():
    op.create_table(
        "paper_bots",
        sa.Column("id", sa.UUID, primary_key=True),
        sa.Column(
            "username",
            sa.String(128),
            sa.ForeignKey("admins.username", ondelete="CASCADE"),
            nullable=False,
        ),
        sa.Column("name", sa.String(64), nullable=False),
        sa.Column("symbol", sa.String(16), nullable=False),
        sa.Column("interval", sa.String(8), nullable=False),
        sa.Column("strategy", sa.String(32), nullable=False),
        sa.Column("params", JSONB, nullable=False),
        sa.Column("order_notional_usdt", sa.Numeric, nullable=False),
        sa.Column("status", sa.String(12), nullable=False),
        sa.Column("position_qty", sa.Numeric, server_default="0", nullable=False),
        sa.Column("last_candle_open_ts", sa.DateTime(timezone=True)),
        sa.Column("created_at", sa.DateTime(timezone=True), server_default=sa.func.now(), nullable=False),
        sa.Column("updated_at", sa.DateTime(timezone=True), server_default=sa.func.now(), nullable=False),
        sa.CheckConstraint("interval IN ('15m', '1h', '4h', '1d')", name="ck_paper_bots_interval"),
        sa.CheckConstraint("strategy IN ('sma_cross', 'rsi_reversion')", name="ck_paper_bots_strategy"),
        sa.CheckConstraint("order_notional_usdt > 0", name="ck_paper_bots_order_notional_positive"),
        sa.CheckConstraint("status IN ('running', 'stopped')", name="ck_paper_bots_status"),
        sa.CheckConstraint("position_qty >= 0", name="ck_paper_bots_position_nonnegative"),
    )
    op.create_index("ix_paper_bots_owner_created", "paper_bots", ["username", "created_at"])
    op.add_column(
        "paper_trade_orders",
        sa.Column("bot_id", sa.UUID, sa.ForeignKey("paper_bots.id", ondelete="SET NULL")),
    )
    op.create_table(
        "paper_bot_events",
        sa.Column("id", sa.UUID, primary_key=True),
        sa.Column(
            "bot_id", sa.UUID, sa.ForeignKey("paper_bots.id", ondelete="CASCADE"), nullable=False,
        ),
        sa.Column("candle_open_ts", sa.DateTime(timezone=True), nullable=False),
        sa.Column("action", sa.String(12), nullable=False),
        sa.Column(
            "order_id", sa.UUID, sa.ForeignKey("paper_trade_orders.id", ondelete="SET NULL"),
        ),
        sa.Column("detail", sa.String(64)),
        sa.Column("created_at", sa.DateTime(timezone=True), server_default=sa.func.now(), nullable=False),
        sa.CheckConstraint("action IN ('BUY', 'SELL', 'REJECTED')", name="ck_paper_bot_events_action"),
        sa.UniqueConstraint("bot_id", "candle_open_ts", name="uq_paper_bot_events_candle"),
    )


def downgrade():
    op.drop_table("paper_bot_events")
    op.drop_column("paper_trade_orders", "bot_id")
    op.drop_index("ix_paper_bots_owner_created", table_name="paper_bots")
    op.drop_table("paper_bots")
