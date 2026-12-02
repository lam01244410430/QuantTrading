import sqlalchemy as sa
from alembic import op

revision = "0018_credential_account_id"
down_revision = "0017_exchange_credentials"
branch_labels = None
depends_on = None


def upgrade():
    # NULL for keys stored before this revision: saving the key again records it.
    op.add_column("exchange_credentials", sa.Column("account_id", sa.String(32)))


def downgrade():
    op.drop_column("exchange_credentials", "account_id")
