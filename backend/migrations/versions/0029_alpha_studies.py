import sqlalchemy as sa
from alembic import op
from sqlalchemy.dialects.postgresql import JSONB

revision = "0029_alpha_studies"
down_revision = "0028_bot_interval_1m"
branch_labels = None
depends_on = None


def upgrade():
    op.create_table(
        "alpha_studies",
        sa.Column("id", sa.UUID, primary_key=True),
        sa.Column(
            "username", sa.String(128),
            sa.ForeignKey("admins.username", ondelete="CASCADE"), nullable=False,
        ),
        sa.Column("status", sa.String(12), nullable=False),
        sa.Column("created_at", sa.DateTime(timezone=True), server_default=sa.func.now(), nullable=False),
        sa.Column("started_at", sa.DateTime(timezone=True)),
        sa.Column("request", JSONB, nullable=False),
        sa.Column("result", JSONB),
        sa.Column("error", sa.String(64)),
    )
    op.create_index(
        "ix_alpha_studies_owner_created", "alpha_studies", ["username", "created_at", "id"],
    )


def downgrade():
    op.drop_index("ix_alpha_studies_owner_created", table_name="alpha_studies")
    op.drop_table("alpha_studies")
