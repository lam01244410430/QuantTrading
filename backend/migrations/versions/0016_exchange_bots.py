import sqlalchemy as sa
from alembic import op
from sqlalchemy.dialects.postgresql import UUID

revision = "0016_exchange_bots"
down_revision = "0015_exchange_sandbox"
branch_labels = None
depends_on = None


def upgrade():
    op.add_column("paper_bots", sa.Column("venue", sa.String(8), nullable=False, server_default="paper"))
    op.create_check_constraint("ck_paper_bots_venue", "paper_bots", "venue IN ('paper', 'exchange')")
    op.add_column(
        "live_orders",
        sa.Column("bot_id", UUID, sa.ForeignKey("paper_bots.id", ondelete="SET NULL"), index=True),
    )


def downgrade():
    op.drop_column("live_orders", "bot_id")
    # The previous revision only knows paper bots; an exchange bot must not start trading paper funds.
    op.execute("UPDATE paper_bots SET status = 'stopped' WHERE venue = 'exchange'")
    op.drop_constraint("ck_paper_bots_venue", "paper_bots", type_="check")
    op.drop_column("paper_bots", "venue")
