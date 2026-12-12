"""AI layer (call ledger, result cache, insights, per-video AI reads) and persistent storage retention

Revision ID: 0005
Revises: 0004
"""
import sqlalchemy as sa
from alembic import op
from sqlalchemy.dialects import postgresql

revision = "0005"
down_revision = "0004"
branch_labels = None
depends_on = None
J = postgresql.JSONB(astext_type=sa.Text())


def upgrade() -> None:
    op.create_table(
        "ai_calls",
        sa.Column("id", sa.BigInteger(), primary_key=True, autoincrement=True),
        sa.Column("at", sa.DateTime(timezone=True), server_default=sa.func.now(), nullable=False),
        sa.Column("purpose", sa.String(length=40), nullable=False),
        sa.Column("model", sa.String(length=60), nullable=False),
        sa.Column("ok", sa.Boolean(), nullable=False),
        sa.Column("cached", sa.Boolean(), nullable=False, server_default=sa.false()),
        sa.Column("input_tokens", sa.Integer(), nullable=False, server_default="0"),
        sa.Column("output_tokens", sa.Integer(), nullable=False, server_default="0"),
        sa.Column("cache_read_tokens", sa.Integer(), nullable=False, server_default="0"),
        sa.Column("cache_write_tokens", sa.Integer(), nullable=False, server_default="0"),
        sa.Column("usd", sa.Float(), nullable=False, server_default="0"),
        sa.Column("reserved_usd", sa.Float(), nullable=False, server_default="0"),
        sa.Column("stop_reason", sa.String(length=24), nullable=True),
        sa.Column("error", sa.String(length=200), nullable=True),
    )
    op.create_index("ix_ai_calls_at", "ai_calls", ["at"])
    op.create_table(
        "ai_results",
        sa.Column("key", sa.String(length=64), primary_key=True),
        sa.Column("purpose", sa.String(length=40), nullable=False),
        sa.Column("model", sa.String(length=60), nullable=False),
        sa.Column("created_at", sa.DateTime(timezone=True), server_default=sa.func.now(), nullable=False),
        sa.Column("expires_at", sa.DateTime(timezone=True), nullable=False),
        sa.Column("data", J, nullable=False),
        sa.Column("usd", sa.Float(), nullable=False, server_default="0"),
    )
    op.create_table(
        "ai_insights",
        sa.Column("id", sa.BigInteger(), primary_key=True, autoincrement=True),
        sa.Column("kind", sa.String(length=32), nullable=False),
        sa.Column("created_at", sa.DateTime(timezone=True), server_default=sa.func.now(), nullable=False),
        sa.Column("data", J, nullable=False),
        sa.Column("inputs_hash", sa.String(length=64), nullable=True),
        sa.Column("usd", sa.Float(), nullable=False, server_default="0"),
    )
    op.create_index("ix_ai_insights_kind", "ai_insights", ["kind", "created_at"])
    op.add_column("breakout_posts", sa.Column("ai", J, nullable=True))
    op.add_column("inspiration_analyses", sa.Column("ai", J, nullable=True))
    op.add_column("inspiration_analyses", sa.Column("queued_by", sa.String(length=16), nullable=True))
    # originals are never deleted automatically: no expiry for uploads
    op.alter_column("media_assets", "expires_at", existing_type=sa.DateTime(timezone=True), nullable=True)
    op.add_column("media_assets", sa.Column("retention", sa.String(length=16), nullable=False, server_default="auto"))
    op.execute("UPDATE media_assets SET expires_at = NULL, retention = 'keep' WHERE kind = 'upload'")


def downgrade() -> None:
    op.drop_column("media_assets", "retention")
    op.drop_column("inspiration_analyses", "queued_by")
    op.drop_column("inspiration_analyses", "ai")
    op.drop_column("breakout_posts", "ai")
    op.drop_table("ai_insights")
    op.drop_table("ai_results")
    op.drop_table("ai_calls")
