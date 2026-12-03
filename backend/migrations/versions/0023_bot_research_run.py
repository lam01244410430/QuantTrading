import sqlalchemy as sa
from alembic import op
from sqlalchemy.dialects.postgresql import UUID

revision = "0023_bot_research_run"
down_revision = "0022_bot_risk_pct"
branch_labels = None
depends_on = None


def upgrade():
    op.add_column("paper_bots", sa.Column(
        "research_run_id", UUID(as_uuid=True),
        sa.ForeignKey("backtest_runs.id", ondelete="SET NULL", name="fk_paper_bots_research_run"),
    ))


def downgrade():
    op.drop_column("paper_bots", "research_run_id")
