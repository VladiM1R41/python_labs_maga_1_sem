"""Снимок параметров анализа на момент постановки."""

from alembic import op
import sqlalchemy as sa
from sqlalchemy.dialects import postgresql

revision = "0002"
down_revision = "0001"
branch_labels = None
depends_on = None


def upgrade() -> None:
    op.add_column("analysis_jobs", sa.Column(
        "config_snapshot", postgresql.JSONB(), nullable=False, server_default=sa.text("'{}'::jsonb"),
    ))
    op.alter_column("analysis_jobs", "config_snapshot", server_default=None)


def downgrade() -> None:
    op.drop_column("analysis_jobs", "config_snapshot")
