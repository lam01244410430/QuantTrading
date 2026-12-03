import sqlalchemy as sa
from alembic import op

revision = "0021_live_bot_venue"
down_revision = "0020_consensus_bots"
branch_labels = None
depends_on = None


def upgrade():
    op.drop_constraint("ck_paper_bots_venue", "paper_bots", type_="check")
    op.create_check_constraint("ck_paper_bots_venue", "paper_bots", "venue IN ('paper', 'exchange', 'live')")


def downgrade():
    # The older constraint cannot hold these rows. Their positions stay in the exchange account.
    op.execute(sa.text("DELETE FROM paper_bots WHERE venue = 'live'"))
    op.drop_constraint("ck_paper_bots_venue", "paper_bots", type_="check")
    op.create_check_constraint("ck_paper_bots_venue", "paper_bots", "venue IN ('paper', 'exchange')")
