import sqlalchemy as sa
from alembic import op

revision = "0006_stop_limit"
down_revision = "0005_paper_trading"
branch_labels = None
depends_on = None


def upgrade():
    op.alter_column(
        "paper_trade_orders",
        "type",
        existing_type=sa.String(8),
        type_=sa.String(16),
        existing_nullable=False,
    )
    op.add_column("paper_trade_orders", sa.Column("stop_price", sa.Numeric))
    op.add_column("paper_trade_orders", sa.Column("triggered_at", sa.DateTime(timezone=True)))
    op.drop_constraint("ck_paper_trade_orders_type", "paper_trade_orders", type_="check")
    op.create_check_constraint(
        "ck_paper_trade_orders_type",
        "paper_trade_orders",
        "type IN ('MARKET', 'LIMIT', 'STOP_LIMIT')",
    )
    op.drop_constraint(
        "ck_paper_trade_orders_limit_required_for_limit",
        "paper_trade_orders",
        type_="check",
    )
    op.create_check_constraint(
        "ck_paper_trade_orders_limit_required_for_limit",
        "paper_trade_orders",
        "(type = 'MARKET' AND limit_price IS NULL AND stop_price IS NULL) OR "
        "(type = 'LIMIT' AND limit_price IS NOT NULL AND stop_price IS NULL) OR "
        "(type = 'STOP_LIMIT' AND limit_price IS NOT NULL AND stop_price IS NOT NULL)",
    )
    op.create_check_constraint(
        "ck_paper_trade_orders_stop_positive",
        "paper_trade_orders",
        "stop_price IS NULL OR stop_price > 0",
    )


def downgrade():
    op.drop_constraint("ck_paper_trade_orders_stop_positive", "paper_trade_orders", type_="check")
    op.drop_constraint(
        "ck_paper_trade_orders_limit_required_for_limit",
        "paper_trade_orders",
        type_="check",
    )
    op.create_check_constraint(
        "ck_paper_trade_orders_limit_required_for_limit",
        "paper_trade_orders",
        "(type = 'LIMIT' AND limit_price IS NOT NULL) OR (type = 'MARKET' AND limit_price IS NULL)",
    )
    op.drop_constraint("ck_paper_trade_orders_type", "paper_trade_orders", type_="check")
    op.create_check_constraint(
        "ck_paper_trade_orders_type",
        "paper_trade_orders",
        "type IN ('MARKET', 'LIMIT')",
    )
    op.drop_column("paper_trade_orders", "triggered_at")
    op.drop_column("paper_trade_orders", "stop_price")
    op.alter_column(
        "paper_trade_orders",
        "type",
        existing_type=sa.String(16),
        type_=sa.String(8),
        existing_nullable=False,
    )
