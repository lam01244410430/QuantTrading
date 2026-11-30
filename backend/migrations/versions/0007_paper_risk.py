import sqlalchemy as sa
from alembic import op

revision = "0007_paper_risk"
down_revision = "0006_stop_limit"
branch_labels = None
depends_on = None


def upgrade():
    op.create_table(
        "paper_risk_settings",
        sa.Column(
            "username",
            sa.String(128),
            sa.ForeignKey("admins.username", ondelete="CASCADE"),
            primary_key=True,
        ),
        sa.Column("max_order_notional_usdt", sa.Numeric, server_default="5000", nullable=False),
        sa.Column("max_position_pct", sa.Numeric, server_default="50", nullable=False),
        sa.Column("daily_loss_limit_usdt", sa.Numeric, server_default="500", nullable=False),
        sa.Column("halted", sa.Boolean, server_default=sa.false(), nullable=False),
        sa.Column("halted_at", sa.DateTime(timezone=True)),
        sa.Column("updated_at", sa.DateTime(timezone=True), server_default=sa.func.now(), nullable=False),
        sa.CheckConstraint(
            "max_order_notional_usdt > 0 AND daily_loss_limit_usdt > 0",
            name="ck_paper_risk_settings_positive_limits",
        ),
        sa.CheckConstraint(
            "max_position_pct > 0 AND max_position_pct <= 100",
            name="ck_paper_risk_settings_position_pct",
        ),
    )
    op.create_table(
        "paper_equity_snapshots",
        sa.Column(
            "username",
            sa.String(128),
            sa.ForeignKey("admins.username", ondelete="CASCADE"),
            primary_key=True,
        ),
        sa.Column("day", sa.Date, primary_key=True),
        sa.Column("equity_usdt", sa.Numeric, nullable=False),
        sa.Column("created_at", sa.DateTime(timezone=True), server_default=sa.func.now(), nullable=False),
    )


def downgrade():
    op.drop_table("paper_equity_snapshots")
    op.drop_table("paper_risk_settings")
