"""Own paper capital per bot (accounting only).

Existing bots get their capital base: `order_notional_usdt`, which rotation
budgets and hedge sizing already treat as the bot's capital. Orders, balances,
positions and bot state are untouched.
"""
import sqlalchemy as sa
from alembic import op

revision = "0038_paper_bot_capital"
down_revision = "0037_ops_alerts"
branch_labels = None
depends_on = None


def upgrade():
    op.add_column("paper_bots", sa.Column("capital_usdt", sa.Numeric()))
    op.execute("UPDATE paper_bots SET capital_usdt = order_notional_usdt WHERE capital_usdt IS NULL")
    op.create_check_constraint("ck_paper_bots_capital_usdt", "paper_bots", "capital_usdt > 0")


def downgrade():
    op.drop_constraint("ck_paper_bots_capital_usdt", "paper_bots", type_="check")
    op.drop_column("paper_bots", "capital_usdt")
