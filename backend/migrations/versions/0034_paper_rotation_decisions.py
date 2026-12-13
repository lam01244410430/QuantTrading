import sqlalchemy as sa
from alembic import op

revision = "0034_paper_rotation_decisions"
down_revision = "0033_paper_account_movements"
branch_labels = None
depends_on = None


def upgrade():
    # Explicit stand-aside marks for paper rotation bots, written in the
    # decision transaction from this migration onward only. Earlier
    # empty-target decisions left no mark and cannot be reconstructed;
    # they stay unknown in reporting. bot_id deliberately has no foreign
    # key: the trace must survive bot deletion.
    op.create_table(
        "paper_rotation_decisions",
        sa.Column("bot_id", sa.UUID(), nullable=False),
        sa.Column("candle_open_ts", sa.DateTime(timezone=True), nullable=False),
        sa.Column("recorded_at", sa.DateTime(timezone=True), nullable=False),
        sa.Column("outcome", sa.String(24), nullable=False),
        sa.Column("reason", sa.String(64), nullable=False),
        sa.CheckConstraint(
            "outcome IN ('stand_aside')",
            name="ck_paper_rotation_decisions_outcome",
        ),
        sa.UniqueConstraint("bot_id", "candle_open_ts"),
    )


def downgrade():
    op.drop_table("paper_rotation_decisions")
