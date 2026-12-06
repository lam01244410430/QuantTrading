import sqlalchemy as sa
from alembic import op

revision = "0024_breakout_momentum"
down_revision = "0023_bot_research_run"
branch_labels = None
depends_on = None

OLD = "strategy IN ('sma_cross', 'rsi_reversion', 'ma_deviation', 'consensus')"


def upgrade():
    op.drop_constraint("ck_paper_bots_strategy", "paper_bots", type_="check")
    op.create_check_constraint(
        "ck_paper_bots_strategy", "paper_bots", OLD[:-1] + ", 'breakout', 'momentum')",
    )


def downgrade():
    # The older constraint and request schema cannot hold these rows.
    op.execute(sa.text("DELETE FROM paper_bots WHERE strategy IN ('breakout', 'momentum')"))
    op.execute(sa.text("DELETE FROM backtest_runs WHERE request->>'strategy' IN ('breakout', 'momentum')"))
    op.drop_constraint("ck_paper_bots_strategy", "paper_bots", type_="check")
    op.create_check_constraint("ck_paper_bots_strategy", "paper_bots", OLD)
