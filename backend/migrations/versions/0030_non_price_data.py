import sqlalchemy as sa
from alembic import op

revision = "0030_non_price_data"
down_revision = "0029_alpha_studies"
branch_labels = None
depends_on = None


def upgrade():
    op.add_column("candles", sa.Column("taker_buy_volume", sa.Numeric, nullable=True))
    op.create_table(
        "funding_rates",
        sa.Column("symbol", sa.String(16), primary_key=True),
        sa.Column("funding_time", sa.DateTime(timezone=True), primary_key=True),
        sa.Column("rate", sa.Numeric, nullable=False),
    )


def downgrade():
    op.drop_table("funding_rates")
    op.drop_column("candles", "taker_buy_volume")
