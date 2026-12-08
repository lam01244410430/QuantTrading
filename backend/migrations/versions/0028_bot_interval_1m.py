from alembic import op

revision = "0028_bot_interval_1m"
down_revision = "0027_training_dashboard"
branch_labels = None
depends_on = None

OLD_INTERVALS = "interval IN ('15m', '1h', '4h', '1d')"
NEW_INTERVALS = "interval IN ('1m', '15m', '1h', '4h', '1d')"


def upgrade():
    op.drop_constraint("ck_paper_bots_interval", "paper_bots", type_="check")
    op.create_check_constraint("ck_paper_bots_interval", "paper_bots", NEW_INTERVALS)


def downgrade():
    op.drop_constraint("ck_paper_bots_interval", "paper_bots", type_="check")
    op.create_check_constraint("ck_paper_bots_interval", "paper_bots", OLD_INTERVALS)
