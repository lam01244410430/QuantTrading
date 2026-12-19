import sqlalchemy as sa
from alembic import op

revision = "0035_rotation_delta_intents"
down_revision = "0034_paper_rotation_decisions"
branch_labels = None
depends_on = None


def upgrade():
    op.add_column("paper_bot_intents", sa.Column("target_notional", sa.Numeric))
    op.add_column("paper_bot_intents", sa.Column("policy_version", sa.String(64)))


def downgrade():
    op.drop_column("paper_bot_intents", "policy_version")
    op.drop_column("paper_bot_intents", "target_notional")
