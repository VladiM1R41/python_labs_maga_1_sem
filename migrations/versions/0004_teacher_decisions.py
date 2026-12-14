"""Решения преподавателя хранятся отдельно от отчёта."""
import sqlalchemy as sa
from alembic import op

revision = "0004"
down_revision = "0003"
branch_labels = None
depends_on = None


def upgrade() -> None:
    op.create_table(
        "teacher_decisions",
        sa.Column("decision_id", sa.Text, primary_key=True),
        sa.Column("report_id", sa.Text, sa.ForeignKey("analysis_reports.report_id"), nullable=False, index=True),
        sa.Column("teacher_id", sa.Text, nullable=False),
        sa.Column("outcome", sa.Text, nullable=False),
        sa.Column("rationale", sa.Text),
        sa.Column("created_at", sa.DateTime(timezone=True), nullable=False),
        sa.CheckConstraint("outcome IN ('no_issue','needs_clarification','policy_violation')",
                           name="known_outcome"),
        sa.CheckConstraint("outcome <> 'policy_violation' OR coalesce(rationale, '') ~ '[^[:space:]]'",
                           name="violation_reason"),
    )


def downgrade() -> None:
    op.drop_table("teacher_decisions")
