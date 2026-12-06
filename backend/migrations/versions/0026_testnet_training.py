import sqlalchemy as sa
from alembic import op
from sqlalchemy.dialects.postgresql import JSONB

revision = "0026_testnet_training"
down_revision = "0025_telegram_state"
branch_labels = None
depends_on = None


def upgrade():
    op.create_table(
        "training_trades",
        sa.Column("id", sa.UUID, primary_key=True),
        sa.Column("sandbox", sa.String(8), nullable=False),
        sa.Column("account", sa.String(64), nullable=False),
        sa.Column("symbol", sa.String(32), nullable=False),
        sa.Column("setup", sa.String(32), nullable=False),
        sa.Column("state", sa.String(12), nullable=False),
        sa.Column("details", JSONB, nullable=False),
        sa.Column("created_at", sa.DateTime(timezone=True), nullable=False),
        sa.Column("closed_at", sa.DateTime(timezone=True)),
        sa.CheckConstraint("sandbox IN ('testnet', 'demo')", name="ck_training_trade_sandbox"),
        sa.CheckConstraint("state IN ('opening', 'open', 'closed', 'unfilled')", name="ck_training_trade_state"),
    )
    op.create_index("ix_training_trade_closed", "training_trades", ["sandbox", "account", "closed_at"])
    op.create_index(
        "ux_training_active_symbol", "training_trades", ["sandbox", "account", "symbol"], unique=True,
        postgresql_where=sa.text("state IN ('opening', 'open')"),
    )
    op.create_table(
        "training_orders",
        sa.Column("id", sa.UUID, primary_key=True),
        sa.Column("trade_id", sa.UUID, sa.ForeignKey("training_trades.id"), nullable=False),
        sa.Column("side", sa.String(4), nullable=False),
        sa.Column("reason", sa.String(32), nullable=False),
        sa.Column("state", sa.String(12), nullable=False),
        sa.Column("created_at", sa.DateTime(timezone=True), nullable=False),
        sa.CheckConstraint("side IN ('BUY', 'SELL')", name="ck_training_order_side"),
        sa.CheckConstraint("state IN ('pending', 'settled', 'unfilled')", name="ck_training_order_state"),
    )
    op.create_index("ix_training_order_trade_id", "training_orders", ["trade_id"])
    op.create_index(
        "ux_training_pending_order", "training_orders", ["trade_id"], unique=True,
        postgresql_where=sa.text("state = 'pending'"),
    )
    op.create_table(
        "training_state",
        sa.Column("sandbox", sa.String(8), primary_key=True),
        sa.Column("account", sa.String(64), nullable=False),
        sa.Column("status", sa.String(32), nullable=False),
        sa.Column("updated_at", sa.DateTime(timezone=True), nullable=False),
        sa.Column("universe", JSONB, nullable=False),
    )
    op.create_table(
        "training_news",
        sa.Column("sandbox", sa.String(8), primary_key=True),
        sa.Column("observed_at", sa.DateTime(timezone=True), nullable=False),
        sa.Column("sentiment", JSONB, nullable=False),
    )


def downgrade():
    for table in ("training_news", "training_state", "training_orders", "training_trades"):
        op.drop_table(table)
