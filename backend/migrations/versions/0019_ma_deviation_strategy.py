import sqlalchemy as sa
from alembic import op

revision = "0019_ma_deviation_strategy"
down_revision = "0018_credential_account_id"
branch_labels = None
depends_on = None

OLD = "strategy IN ('sma_cross', 'rsi_reversion')"


def upgrade():
    op.drop_constraint("ck_paper_bots_strategy", "paper_bots", type_="check")
    op.create_check_constraint(
        "ck_paper_bots_strategy", "paper_bots", OLD[:-1] + ", 'ma_deviation')",
    )


def downgrade():
    # The older constraint cannot hold these bots; their orders and events go with them.
    op.execute(sa.text("DELETE FROM paper_bots WHERE strategy = 'ma_deviation'"))
    # The older request schema rejects these runs, and one such row fails the whole history page.
    op.execute(sa.text("DELETE FROM backtest_runs WHERE request->>'strategy' = 'ma_deviation'"))
    op.drop_constraint("ck_paper_bots_strategy", "paper_bots", type_="check")
    op.create_check_constraint("ck_paper_bots_strategy", "paper_bots", OLD)
