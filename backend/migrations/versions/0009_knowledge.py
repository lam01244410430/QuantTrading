import sqlalchemy as sa
from alembic import op
from pgvector.sqlalchemy import Vector
from sqlalchemy.dialects.postgresql import JSONB

revision = "0009_knowledge"
down_revision = "0008_paper_bots"
branch_labels = None
depends_on = None


def upgrade():
    op.execute("CREATE EXTENSION IF NOT EXISTS vector")
    op.create_table(
        "knowledge_sources",
        sa.Column("id", sa.UUID, primary_key=True),
        sa.Column("url", sa.Text, nullable=False, unique=True),
        sa.Column("title", sa.Text),
        sa.Column("status", sa.String(16), nullable=False),
        sa.Column("error", sa.String(64)),
        sa.Column("content_sha256", sa.String(64)),
        sa.Column("embedding_model", sa.String(128)),
        sa.Column("ingest_generation", sa.Integer, server_default="0", nullable=False),
        sa.Column("chunks_count", sa.Integer, server_default="0", nullable=False),
        sa.Column("last_crawled_at", sa.DateTime(timezone=True)),
        sa.Column("created_by", sa.String(128), sa.ForeignKey("admins.username"), nullable=False),
        sa.Column("created_at", sa.DateTime(timezone=True), server_default=sa.func.now(), nullable=False),
        sa.CheckConstraint(
            "status IN ('pending', 'ingesting', 'ready', 'failed')",
            name="ck_knowledge_sources_status",
        ),
    )
    op.create_index(
        "ix_knowledge_sources_status_crawled",
        "knowledge_sources",
        ["status", "last_crawled_at"],
    )
    op.create_table(
        "knowledge_chunks",
        sa.Column("id", sa.UUID, primary_key=True),
        sa.Column(
            "source_id",
            sa.UUID,
            sa.ForeignKey("knowledge_sources.id", ondelete="CASCADE"),
            nullable=False,
        ),
        sa.Column("ord", sa.Integer, nullable=False),
        sa.Column("text", sa.Text, nullable=False),
        sa.Column("embedding", Vector(768), nullable=False),
        sa.UniqueConstraint("source_id", "ord", name="uq_knowledge_chunks_source_ord"),
    )
    op.create_index(
        "ix_knowledge_chunks_embedding",
        "knowledge_chunks",
        ["embedding"],
        postgresql_using="hnsw",
        postgresql_ops={"embedding": "vector_cosine_ops"},
    )
    op.create_table(
        "knowledge_queries",
        sa.Column("id", sa.UUID, primary_key=True),
        sa.Column(
            "username",
            sa.String(128),
            sa.ForeignKey("admins.username", ondelete="CASCADE"),
            nullable=False,
        ),
        sa.Column("question", sa.Text, nullable=False),
        sa.Column("answer", sa.Text, nullable=False),
        sa.Column("citations", JSONB, nullable=False),
        sa.Column("model", sa.String(128), nullable=False),
        sa.Column("created_at", sa.DateTime(timezone=True), server_default=sa.func.now(), nullable=False),
    )
    op.create_index(
        "ix_knowledge_queries_owner_created",
        "knowledge_queries",
        ["username", "created_at"],
    )


def downgrade():
    op.drop_index("ix_knowledge_queries_owner_created", table_name="knowledge_queries")
    op.drop_table("knowledge_queries")
    op.drop_index("ix_knowledge_chunks_embedding", table_name="knowledge_chunks")
    op.drop_table("knowledge_chunks")
    op.drop_index("ix_knowledge_sources_status_crawled", table_name="knowledge_sources")
    op.drop_table("knowledge_sources")
