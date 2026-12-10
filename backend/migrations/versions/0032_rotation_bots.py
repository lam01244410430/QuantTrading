import sqlalchemy as sa
from alembic import op
from sqlalchemy.dialects.postgresql import JSONB

revision = "0032_rotation_bots"
down_revision = "0031_composite_bots"
branch_labels = None
depends_on = None

OLD = "strategy IN ('sma_cross', 'rsi_reversion', 'ma_deviation', 'consensus', 'breakout', 'momentum', 'composite')"


def upgrade():
    op.add_column("paper_bots", sa.Column("rotation_spec", JSONB))
    op.drop_constraint("ck_paper_bots_strategy", "paper_bots", type_="check")
    op.create_check_constraint(
        "ck_paper_bots_strategy", "paper_bots", OLD[:-1] + ", 'rotation')",
    )


def downgrade():
    op.execute(sa.text("DELETE FROM paper_bots WHERE strategy = 'rotation'"))
    op.drop_constraint("ck_paper_bots_strategy", "paper_bots", type_="check")
    op.create_check_constraint("ck_paper_bots_strategy", "paper_bots", OLD)
    op.drop_column("paper_bots", "rotation_spec")
