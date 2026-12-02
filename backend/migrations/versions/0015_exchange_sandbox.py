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


def downgrade():
    op.drop_column("trading_controls", "sandbox")
