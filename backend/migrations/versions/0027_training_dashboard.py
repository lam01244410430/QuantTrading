import sqlalchemy as sa
from alembic import op
from sqlalchemy.dialects.postgresql import JSONB

revision = "0027_training_dashboard"
down_revision = "0026_testnet_training"
branch_labels = None
depends_on = None


def upgrade():
    for table, column in (("training_state", "marks"), ("training_orders", "details")):
        op.add_column(table, sa.Column(column, JSONB, nullable=False, server_default=sa.text("'{}'::jsonb")))


def downgrade():
    op.drop_column("training_orders", "details")
    op.drop_column("training_state", "marks")
