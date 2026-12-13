import sqlalchemy as sa
from alembic import op
from sqlalchemy.dialects.postgresql import JSONB

revision = "0033_paper_account_movements"
down_revision = "0032_rotation_bots"
branch_labels = None
depends_on = None


def upgrade():
    # Append-only journal of paper-account balance movements. bot_id and
    # order_id deliberately have no foreign key: the trace must survive bot
    # deletion. Rows are written from this migration onward only; earlier
    # spot fills and hedge history have no journal evidence.
    op.create_table(
        "paper_account_movements",
        sa.Column("id", sa.BigInteger(), primary_key=True, autoincrement=True),
        sa.Column("event_key", sa.String(160), nullable=False, unique=True),
        sa.Column("username", sa.String(128), nullable=False),
        sa.Column("bot_id", sa.UUID()),
        sa.Column("order_id", sa.UUID()),
        sa.Column("occurred_at", sa.DateTime(timezone=True), nullable=False),
        sa.Column("kind", sa.String(24), nullable=False),
        sa.Column("free_delta", sa.Numeric(), nullable=False),
        sa.Column("locked_delta", sa.Numeric(), nullable=False),
        sa.Column("fee_usdt", sa.Numeric(), nullable=False, server_default="0"),
        sa.Column("detail", JSONB(), nullable=False),
        sa.CheckConstraint(
            "kind IN ('spot_settlement', 'hedge_open', 'hedge_funding', 'hedge_close')",
            name="ck_paper_account_movements_kind",
        ),
        sa.CheckConstraint("fee_usdt >= 0", name="ck_paper_account_movements_fee"),
    )
    op.create_index(
        "ix_paper_account_movements_owner_occurred",
        "paper_account_movements",
        ["username", "occurred_at", "id"],
    )
    op.create_index(
        "ix_paper_account_movements_bot_occurred",
        "paper_account_movements",
        ["bot_id", "occurred_at"],
    )


def downgrade():
    op.drop_index("ix_paper_account_movements_bot_occurred", table_name="paper_account_movements")
    op.drop_index("ix_paper_account_movements_owner_occurred", table_name="paper_account_movements")
    op.drop_table("paper_account_movements")
