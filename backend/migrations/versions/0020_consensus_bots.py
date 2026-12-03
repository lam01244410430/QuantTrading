import sqlalchemy as sa
from alembic import op
from sqlalchemy.dialects.postgresql import JSONB

revision = "0020_consensus_bots"
down_revision = "0019_ma_deviation_strategy"
branch_labels = None
depends_on = None

OLD = "strategy IN ('sma_cross', 'rsi_reversion', 'ma_deviation')"


def upgrade():
    op.add_column("paper_bots", sa.Column("state", JSONB, nullable=False, server_default="{}"))
    op.drop_constraint("ck_paper_bots_strategy", "paper_bots", type_="check")
    op.create_check_constraint("ck_paper_bots_strategy", "paper_bots", OLD[:-1] + ", 'consensus')")


def downgrade():
    # The older constraint and request schema cannot hold these rows.
    op.execute(sa.text("DELETE FROM paper_bots WHERE strategy = 'consensus'"))
    op.execute(sa.text("DELETE FROM backtest_runs WHERE request->>'strategy' = 'consensus'"))
    op.drop_constraint("ck_paper_bots_strategy", "paper_bots", type_="check")
    op.create_check_constraint("ck_paper_bots_strategy", "paper_bots", OLD)
    op.drop_column("paper_bots", "state")
