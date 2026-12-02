import sqlalchemy as sa
from alembic import op

revision = "0017_exchange_credentials"
down_revision = "0016_exchange_bots"
branch_labels = None
depends_on = None


def upgrade():
    op.create_table(
        "exchange_credentials",
        sa.Column(
            "username", sa.String(128), sa.ForeignKey("admins.username", ondelete="CASCADE"), primary_key=True,
        ),
        sa.Column("sandbox", sa.String(16), nullable=False),
        sa.Column("api_key", sa.LargeBinary, nullable=False),
        sa.Column("api_secret", sa.LargeBinary, nullable=False),
        sa.Column("key_hint", sa.String(4), nullable=False),
        sa.Column("failures", sa.Integer, nullable=False, server_default="0"),
        sa.Column("updated_at", sa.DateTime(timezone=True), server_default=sa.func.now(), nullable=False),
    )


def downgrade():
    # The previous revision sends every user's orders through the shared account. Orders placed
    # with a stored key rest in another account, so their owners must not keep trading unnoticed.
    op.execute(
        "UPDATE live_risk_settings SET live_enabled = false "
        "WHERE username IN (SELECT username FROM exchange_credentials)"
    )
    op.execute(
        "UPDATE paper_bots SET status = 'stopped' "
        "WHERE venue = 'exchange' AND username IN (SELECT username FROM exchange_credentials)"
    )
    op.drop_table("exchange_credentials")
