import sqlalchemy as sa
from alembic import op

revision = "0015_exchange_sandbox"
down_revision = "0014_exchange_halt"
branch_labels = None
depends_on = None


def upgrade():
    # Every order mirrored before this revision was placed on the Spot testnet.
    op.add_column(
        "trading_controls", sa.Column("sandbox", sa.String(16), nullable=False, server_default="testnet"),
    )
    op.add_column(
        "live_equity_snapshots", sa.Column("sandbox", sa.String(16), nullable=False, server_default="testnet"),
    )
    op.drop_constraint("live_equity_snapshots_pkey", "live_equity_snapshots", type_="primary")
    op.create_primary_key("live_equity_snapshots_pkey", "live_equity_snapshots", ["username", "day", "sandbox"])


def downgrade():
    # The old key holds one baseline per user and day; keep the bound sandbox's.
    op.execute(
        "DELETE FROM live_equity_snapshots WHERE sandbox <> (SELECT sandbox FROM trading_controls WHERE id = 1)"
    )
    op.drop_constraint("live_equity_snapshots_pkey", "live_equity_snapshots", type_="primary")
    op.create_primary_key("live_equity_snapshots_pkey", "live_equity_snapshots", ["username", "day"])
    op.drop_column("live_equity_snapshots", "sandbox")
    op.drop_column("trading_controls", "sandbox")
