import sqlalchemy as sa
from alembic import op

revision = "0036_paper_hedge_account_cap"
down_revision = "0035_rotation_delta_intents"
branch_labels = None
depends_on = None


def upgrade():
    op.add_column(
        "paper_risk_settings",
        sa.Column("max_hedge_margin_pct", sa.Numeric(), nullable=False, server_default="25"),
    )
    op.create_check_constraint(
        "ck_paper_risk_settings_hedge_margin_pct",
        "paper_risk_settings",
        "max_hedge_margin_pct > 0 AND max_hedge_margin_pct <= 100",
    )


def downgrade():
    op.drop_constraint(
        "ck_paper_risk_settings_hedge_margin_pct", "paper_risk_settings", type_="check",
    )
    op.drop_column("paper_risk_settings", "max_hedge_margin_pct")
