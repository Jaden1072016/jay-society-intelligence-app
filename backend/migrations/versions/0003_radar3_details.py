"""radar-3: evidence level and full idea brief

Revision ID: 0003
Revises: 0002
"""
import sqlalchemy as sa
from alembic import op
from sqlalchemy.dialects import postgresql

revision = "0003"
down_revision = "0002"
branch_labels = None
depends_on = None


def upgrade() -> None:
    op.add_column("radar_ideas", sa.Column("evidence_level", sa.String(length=16), nullable=True))
    op.add_column("radar_ideas", sa.Column("details", postgresql.JSONB(astext_type=sa.Text()), nullable=True))


def downgrade() -> None:
    op.drop_column("radar_ideas", "details")
    op.drop_column("radar_ideas", "evidence_level")
