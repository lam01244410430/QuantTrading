import sqlalchemy as sa
from alembic import op

revision = "0025_telegram_state"
down_revision = "0024_breakout_momentum"
branch_labels = None
depends_on = None


def upgrade():
    op.create_table(
        "telegram_state",
        sa.Column("id", sa.Integer, primary_key=True),
        sa.Column("cursor", sa.DateTime(timezone=True), server_default=sa.func.now(), nullable=False),
        sa.Column("report_day", sa.Date),
        sa.CheckConstraint("id = 1", name="ck_telegram_state_single"),
    )


def downgrade():
    op.drop_table("telegram_state")
