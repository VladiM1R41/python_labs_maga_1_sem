"""История автоматических попыток. Для старых заданий срок неизвестен."""
import sqlalchemy as sa
from alembic import op

revision = "0003"
down_revision = "0002"
branch_labels = None
depends_on = None


def upgrade() -> None:
    op.add_column("analysis_jobs", sa.Column("correlation_id", sa.Text))
    op.add_column("analysis_jobs", sa.Column("deadline_at", sa.DateTime(timezone=True)))
    op.execute("UPDATE analysis_jobs SET correlation_id = job_id")
    op.create_table(
        "job_attempts",
        sa.Column("job_id", sa.Text, sa.ForeignKey("analysis_jobs.job_id"), primary_key=True),
        sa.Column("attempt_no", sa.Integer, primary_key=True),
        sa.Column("started_at", sa.DateTime(timezone=True), nullable=False),
        sa.Column("finished_at", sa.DateTime(timezone=True)),
        sa.Column("status", sa.Text, nullable=False),
        sa.Column("error_code", sa.Text),
        sa.Column("duration_ms", sa.BigInteger),
        sa.CheckConstraint("attempt_no > 0", name="positive_execution"),
        sa.CheckConstraint("status IN ('running','succeeded','failed','cancelled','timed_out')",
                           name="execution_status"),
    )


def downgrade() -> None:
    op.drop_table("job_attempts")
    op.drop_column("analysis_jobs", "deadline_at")
    op.drop_column("analysis_jobs", "correlation_id")
