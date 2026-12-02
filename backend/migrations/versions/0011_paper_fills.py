import sqlalchemy as sa
from alembic import op

revision = "0011_paper_fills"
down_revision = "0010_market_streams"
branch_labels = None
depends_on = None


def upgrade():
    op.add_column("paper_trade_orders", sa.Column(
        "filled_quantity", sa.Numeric, nullable=False, server_default="0",
    ))
    op.execute("UPDATE paper_trade_orders SET filled_quantity = quantity WHERE status = 'filled'")
    op.alter_column("paper_trade_orders", "status", type_=sa.String(16))
    op.drop_constraint("ck_paper_trade_orders_status", "paper_trade_orders", type_="check")
    op.create_check_constraint(
        "ck_paper_trade_orders_status", "paper_trade_orders",
        "status IN ('open', 'partially_filled', 'filled', 'cancelled')",
    )
    op.create_check_constraint(
        "ck_paper_trade_orders_filled_quantity", "paper_trade_orders",
        "filled_quantity >= 0 AND filled_quantity <= quantity",
    )
    op.create_table(
        "paper_trade_fills",
        sa.Column("order_id", sa.UUID, sa.ForeignKey("paper_trade_orders.id", ondelete="CASCADE"),
                  primary_key=True),
        sa.Column("seq", sa.Integer, primary_key=True),
        sa.Column("price", sa.Numeric, nullable=False),
        sa.Column("quantity", sa.Numeric, nullable=False),
        sa.Column("fee", sa.Numeric, nullable=False),
        sa.Column("liquidity", sa.String(5), nullable=False),
        sa.Column("filled_at", sa.DateTime(timezone=True), nullable=False),
        sa.CheckConstraint("price > 0 AND quantity > 0 AND fee >= 0"),
        sa.CheckConstraint("liquidity IN ('maker', 'taker')"),
    )
    op.execute(
        "INSERT INTO paper_trade_fills (order_id, seq, price, quantity, fee, liquidity, filled_at) "
        "SELECT id, 1, fill_price, quantity, COALESCE(fee, 0), "
        "CASE WHEN type = 'MARKET' THEN 'taker' ELSE 'maker' END, filled_at "
        "FROM paper_trade_orders WHERE status = 'filled' AND fill_price > 0 AND filled_at IS NOT NULL"
    )


def downgrade():
    op.drop_table("paper_trade_fills")
    # The old schema cannot hold a partial fill: cancel the rest and unlock its reservation.
    op.execute(
        "UPDATE paper_balances AS balance "
        "SET free = balance.free + held.amount, locked = balance.locked - held.amount "
        "FROM (SELECT username, "
        "CASE WHEN side = 'BUY' THEN 'USDT' ELSE left(symbol, length(symbol) - 4) END AS asset, "
        "sum(reserved) AS amount FROM paper_trade_orders "
        "WHERE status = 'partially_filled' GROUP BY 1, 2) AS held "
        "WHERE balance.username = held.username AND balance.asset = held.asset"
    )
    op.execute(
        "UPDATE paper_trade_orders SET status = 'cancelled', reserved = 0 "
        "WHERE status = 'partially_filled'"
    )
    op.drop_constraint("ck_paper_trade_orders_filled_quantity", "paper_trade_orders", type_="check")
    op.drop_constraint("ck_paper_trade_orders_status", "paper_trade_orders", type_="check")
    op.create_check_constraint(
        "ck_paper_trade_orders_status", "paper_trade_orders",
        "status IN ('open', 'filled', 'cancelled')",
    )
    op.alter_column("paper_trade_orders", "status", type_=sa.String(12))
    op.drop_column("paper_trade_orders", "filled_quantity")
