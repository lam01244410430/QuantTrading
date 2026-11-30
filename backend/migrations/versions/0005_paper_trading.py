import sqlalchemy as sa
from alembic import op

revision = "0005_paper_trading"
down_revision = "0004_paper_fill_fee"
branch_labels = None
depends_on = None


def upgrade():
    op.create_table(
        "paper_balances",
        sa.Column(
            "username",
            sa.String(128),
            sa.ForeignKey("admins.username", ondelete="CASCADE"),
            primary_key=True,
        ),
        sa.Column("asset", sa.String(16), primary_key=True),
        sa.Column("free", sa.Numeric, server_default="0", nullable=False),
        sa.Column("locked", sa.Numeric, server_default="0", nullable=False),
        sa.CheckConstraint("free >= 0", name="ck_paper_balances_free_nonnegative"),
        sa.CheckConstraint("locked >= 0", name="ck_paper_balances_locked_nonnegative"),
    )
    op.create_table(
        "paper_trade_orders",
        sa.Column("id", sa.UUID, primary_key=True),
        sa.Column(
            "username",
            sa.String(128),
            sa.ForeignKey("admins.username", ondelete="CASCADE"),
            nullable=False,
        ),
        sa.Column("symbol", sa.String(16), nullable=False),
        sa.Column("side", sa.String(4), nullable=False),
        sa.Column("type", sa.String(8), nullable=False),
        sa.Column("quantity", sa.Numeric, nullable=False),
        sa.Column("limit_price", sa.Numeric),
        sa.Column("reserved", sa.Numeric, server_default="0", nullable=False),
        sa.Column("status", sa.String(12), nullable=False),
        sa.Column("created_at", sa.DateTime(timezone=True), server_default=sa.func.now(), nullable=False),
        sa.Column("updated_at", sa.DateTime(timezone=True), server_default=sa.func.now(), nullable=False),
        sa.Column("fill_price", sa.Numeric),
        sa.Column("fee", sa.Numeric),
        sa.Column("filled_at", sa.DateTime(timezone=True)),
        sa.CheckConstraint("side IN ('BUY', 'SELL')", name="ck_paper_trade_orders_side"),
        sa.CheckConstraint("type IN ('MARKET', 'LIMIT')", name="ck_paper_trade_orders_type"),
        sa.CheckConstraint("quantity > 0", name="ck_paper_trade_orders_quantity_positive"),
        sa.CheckConstraint("limit_price IS NULL OR limit_price > 0", name="ck_paper_trade_orders_limit_positive"),
        sa.CheckConstraint(
            "(type = 'LIMIT' AND limit_price IS NOT NULL) OR (type = 'MARKET' AND limit_price IS NULL)",
            name="ck_paper_trade_orders_limit_required_for_limit",
        ),
        sa.CheckConstraint("reserved >= 0", name="ck_paper_trade_orders_reserved_nonnegative"),
        sa.CheckConstraint(
            "status IN ('open', 'filled', 'cancelled')",
            name="ck_paper_trade_orders_status",
        ),
    )
    op.create_index(
        "ix_paper_trade_orders_owner_created",
        "paper_trade_orders",
        ["username", sa.text("created_at DESC"), "id"],
    )


def downgrade():
    op.drop_index("ix_paper_trade_orders_owner_created", table_name="paper_trade_orders")
    op.drop_table("paper_trade_orders")
    op.drop_table("paper_balances")
