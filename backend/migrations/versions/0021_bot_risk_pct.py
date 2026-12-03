import sqlalchemy as sa
from alembic import op

revision = "0021_bot_risk_pct"
down_revision = "0020_consensus_bots"
branch_labels = None
depends_on = None


def upgrade():
    op.add_column("paper_bots", sa.Column("risk_pct", sa.Numeric))
    op.create_check_constraint("ck_paper_bots_risk_pct", "paper_bots", "risk_pct > 0 AND risk_pct <= 100")


def downgrade():
    # The older worker would buy the full order size, so sized bots must not keep running.
    op.execute("UPDATE paper_bots SET status = 'stopped' WHERE risk_pct IS NOT NULL")
    op.drop_constraint("ck_paper_bots_risk_pct", "paper_bots", type_="check")
    op.drop_column("paper_bots", "risk_pct")
