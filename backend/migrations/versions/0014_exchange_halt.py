import sqlalchemy as sa
from alembic import op

revision = "0014_exchange_halt"
down_revision = "0013_live_trading"
branch_labels = None
depends_on = None


def upgrade():
    op.add_column(
        "trading_controls", sa.Column("exchange_halt", sa.Boolean, nullable=False, server_default="false"),
    )


def downgrade():
    op.execute(
        "UPDATE trading_controls SET global_halt = true, reason = 'adapter_failures' "
        "WHERE exchange_halt AND NOT global_halt"
    )
    op.drop_column("trading_controls", "exchange_halt")
