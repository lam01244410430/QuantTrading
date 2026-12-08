import sqlalchemy as sa
from alembic import op
from sqlalchemy.dialects.postgresql import JSONB

revision = "0031_composite_bots"
down_revision = "0030_non_price_data"
branch_labels = None
depends_on = None

OLD = "strategy IN ('sma_cross', 'rsi_reversion', 'ma_deviation', 'consensus', 'breakout', 'momentum')"


def upgrade():
    op.add_column("paper_bots", sa.Column("signal_spec", JSONB))
    op.drop_constraint("ck_paper_bots_strategy", "paper_bots", type_="check")
    op.create_check_constraint(
        "ck_paper_bots_strategy", "paper_bots", OLD[:-1] + ", 'composite')",
    )


def downgrade():
    op.execute(sa.text("DELETE FROM paper_bots WHERE strategy = 'composite'"))
    op.drop_constraint("ck_paper_bots_strategy", "paper_bots", type_="check")
    op.create_check_constraint("ck_paper_bots_strategy", "paper_bots", OLD)
    op.drop_column("paper_bots", "signal_spec")
