import sqlalchemy as sa
from alembic import op
from sqlalchemy.dialects.postgresql import JSONB

revision = "0013_live_trading"
down_revision = "0012_paper_bot_intents"
branch_labels = None
depends_on = None


def _now():
    return sa.Column("created_at", sa.DateTime(timezone=True), server_default=sa.func.now(), nullable=False)


def upgrade():
    owner = lambda **kw: sa.Column(  # noqa: E731
        "username", sa.String(128), sa.ForeignKey("admins.username", ondelete="CASCADE"), **kw)
    op.create_table(
        "live_risk_settings",
        owner(primary_key=True),
        sa.Column("live_enabled", sa.Boolean, nullable=False, server_default="false"),
        sa.Column("max_order_notional_usdt", sa.Numeric, nullable=False, server_default="50"),
        sa.Column("max_position_notional_usdt", sa.Numeric, nullable=False, server_default="200"),
        sa.Column("max_total_exposure_usdt", sa.Numeric, nullable=False, server_default="500"),
        sa.Column("max_open_orders", sa.Integer, nullable=False, server_default="5"),
        sa.Column("daily_loss_limit_usdt", sa.Numeric, nullable=False, server_default="50"),
        sa.Column("halted", sa.Boolean, nullable=False, server_default="false"),
        sa.Column("halted_at", sa.DateTime(timezone=True)),
        sa.Column("halt_reason", sa.String(64)),
        sa.Column("updated_at", sa.DateTime(timezone=True), server_default=sa.func.now(), nullable=False),
        sa.CheckConstraint(
            "max_order_notional_usdt > 0 AND max_position_notional_usdt > 0 AND "
            "max_total_exposure_usdt > 0 AND max_open_orders > 0 AND daily_loss_limit_usdt > 0",
            name="ck_live_risk_settings_positive",
        ),
    )
    op.create_table(
        "live_equity_snapshots",
        owner(primary_key=True),
        sa.Column("day", sa.Date, primary_key=True),
        sa.Column("equity_usdt", sa.Numeric, nullable=False),
        _now(),
    )
    controls = op.create_table(
        "trading_controls",
        sa.Column("id", sa.SmallInteger, primary_key=True),
        sa.Column("global_halt", sa.Boolean, nullable=False, server_default="false"),
        sa.Column("reason", sa.String(64)),
        sa.Column("set_by", sa.String(128)),
        sa.Column("set_at", sa.DateTime(timezone=True)),
        sa.Column("adapter_failures", sa.Integer, nullable=False, server_default="0"),
        sa.Column("reconciled_at", sa.DateTime(timezone=True)),
        sa.CheckConstraint("id = 1", name="ck_trading_controls_single_row"),
    )
    op.bulk_insert(controls, [{"id": 1}])
    op.create_table(
        "live_orders",
        sa.Column("id", sa.UUID, primary_key=True),
        owner(nullable=False),
        sa.Column("mode", sa.String(8), nullable=False),
        sa.Column("client_order_id", sa.String(36), nullable=False, unique=True),
        sa.Column("exchange_order_id", sa.BigInteger),
        sa.Column("symbol", sa.String(16), nullable=False),
        sa.Column("side", sa.String(4), nullable=False),
        sa.Column("type", sa.String(8), nullable=False),
        sa.Column("quantity", sa.Numeric, nullable=False),
        sa.Column("limit_price", sa.Numeric),
        sa.Column("status", sa.String(16), nullable=False),
        sa.Column("filled_quantity", sa.Numeric, nullable=False, server_default="0"),
        sa.Column("quote_quantity", sa.Numeric, nullable=False, server_default="0"),
        sa.Column("reject_reason", sa.String(64)),
        _now(),
        sa.Column("updated_at", sa.DateTime(timezone=True), server_default=sa.func.now(), nullable=False),
        sa.CheckConstraint("mode IN ('testnet', 'live')", name="ck_live_orders_mode"),
        sa.CheckConstraint("side IN ('BUY', 'SELL')", name="ck_live_orders_side"),
        sa.CheckConstraint("type IN ('MARKET', 'LIMIT')", name="ck_live_orders_type"),
        sa.CheckConstraint(
            "status IN ('pending_submit', 'new', 'partially_filled', 'filled', 'cancelled', "
            "'rejected', 'expired', 'unknown')",
            name="ck_live_orders_status",
        ),
        sa.CheckConstraint("quantity > 0 AND filled_quantity >= 0", name="ck_live_orders_quantity"),
    )
    op.create_index("ix_live_orders_owner_created", "live_orders", ["username", "created_at"])
    op.create_table(
        "live_fills",
        sa.Column("symbol", sa.String(16), primary_key=True),
        sa.Column("trade_id", sa.BigInteger, primary_key=True),
        sa.Column("order_id", sa.UUID, sa.ForeignKey("live_orders.id", ondelete="CASCADE"), nullable=False),
        sa.Column("price", sa.Numeric, nullable=False),
        sa.Column("quantity", sa.Numeric, nullable=False),
        sa.Column("fee", sa.Numeric, nullable=False),
        sa.Column("fee_asset", sa.String(16), nullable=False),
        sa.Column("liquidity", sa.String(5), nullable=False),
        sa.Column("traded_at", sa.DateTime(timezone=True), nullable=False),
    )
    op.create_index("ix_live_fills_order_id", "live_fills", ["order_id"])
    op.create_table(
        "reconciliation_breaks",
        sa.Column("id", sa.UUID, primary_key=True),
        sa.Column("username", sa.String(128)),
        sa.Column("kind", sa.String(32), nullable=False),
        sa.Column("ref", sa.String(64), nullable=False),
        sa.Column("detail", JSONB, nullable=False),
        _now(),
        sa.Column("resolved_at", sa.DateTime(timezone=True)),
    )
    op.create_index(
        "uq_reconciliation_breaks_open", "reconciliation_breaks", ["kind", "ref"],
        unique=True, postgresql_where=sa.text("resolved_at IS NULL"),
    )
    op.create_table(
        "audit_log",
        sa.Column("id", sa.BigInteger, primary_key=True, autoincrement=True),
        sa.Column("username", sa.String(128), nullable=False),
        sa.Column("action", sa.String(48), nullable=False),
        sa.Column("detail", JSONB, nullable=False),
        _now(),
    )


def downgrade():
    for table in (
        "audit_log", "reconciliation_breaks", "live_fills", "live_orders",
        "trading_controls", "live_equity_snapshots", "live_risk_settings",
    ):
        op.drop_table(table)
