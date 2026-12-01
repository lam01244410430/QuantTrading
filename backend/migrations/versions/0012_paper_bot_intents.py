import sqlalchemy as sa
from alembic import op

revision = "0012_paper_bot_intents"
down_revision = "0011_paper_fills"
branch_labels = None
depends_on = None


def upgrade():
    op.create_table(
        "paper_bot_intents",
        sa.Column("id", sa.UUID, primary_key=True),
        sa.Column("bot_id", sa.UUID, sa.ForeignKey("paper_bots.id", ondelete="CASCADE"), nullable=False),
        sa.Column("exchange", sa.String(32), nullable=False),
        sa.Column("market", sa.String(32), nullable=False),
        sa.Column("symbol", sa.String(32), nullable=False),
        sa.Column("timeframe", sa.String(8), nullable=False),
        sa.Column("open_ts", sa.DateTime(timezone=True), nullable=False),
        sa.Column("action", sa.String(4), nullable=False),
        sa.Column("status", sa.String(12), nullable=False, server_default="pending"),
        sa.Column("order_id", sa.UUID, sa.ForeignKey("paper_trade_orders.id", ondelete="SET NULL")),
        sa.Column("detail", sa.String(64)),
        sa.Column("created_at", sa.DateTime(timezone=True), server_default=sa.func.now(), nullable=False),
        sa.Column("executed_at", sa.DateTime(timezone=True)),
        sa.CheckConstraint("action IN ('BUY', 'SELL')", name="ck_paper_bot_intents_action"),
        sa.CheckConstraint(
            "status IN ('pending', 'placed', 'rejected', 'expired', 'cancelled')",
            name="ck_paper_bot_intents_status",
        ),
        sa.UniqueConstraint(
            "bot_id", "exchange", "market", "symbol", "timeframe", "open_ts", "action",
            name="uq_paper_bot_intents_identity",
        ),
    )
    op.create_index(
        "ix_paper_bot_intents_pending", "paper_bot_intents", ["created_at"],
        postgresql_where=sa.text("status = 'pending'"),
    )


def downgrade():
    op.drop_index("ix_paper_bot_intents_pending", table_name="paper_bot_intents")
    op.drop_table("paper_bot_intents")
