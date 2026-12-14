import sqlalchemy as sa
from sqlalchemy.dialects.postgresql import JSONB

metadata = sa.MetaData()

submissions = sa.Table(
    "submissions", metadata,
    sa.Column("submission_id", sa.Text, primary_key=True),
    sa.Column("submission_hash", sa.String(64), nullable=False),
    sa.Column("payload", JSONB, nullable=False),
)

jobs = sa.Table(
    "analysis_jobs", metadata,
    sa.Column("job_id", sa.Text, primary_key=True),
    sa.Column("submission_id", sa.ForeignKey("submissions.submission_id"), nullable=False, index=True),
    sa.Column("submission_hash", sa.String(64), nullable=False),
    sa.Column("analyzer_id", sa.Text, nullable=False),
    sa.Column("analyzer_version", sa.Text, nullable=False),
    sa.Column("config_hash", sa.String(64), nullable=False),
    sa.Column("config_snapshot", JSONB, nullable=False),
    sa.Column("requested_by", sa.Text, nullable=False),
    sa.Column("idempotency_key", sa.Text, nullable=False),
    sa.Column("attempt_no", sa.Integer, nullable=False),
    sa.Column("status", sa.Text, nullable=False),
    sa.Column("created_at", sa.DateTime(timezone=True), nullable=False),
    sa.Column("started_at", sa.DateTime(timezone=True)),
    sa.Column("finished_at", sa.DateTime(timezone=True)),
    sa.Column("error_code", sa.Text),
    sa.Column("error_message", sa.Text),
    sa.UniqueConstraint("requested_by", "idempotency_key", name="uq_job_request"),
    sa.UniqueConstraint("submission_hash", "analyzer_id", "config_hash", "attempt_no",
                        name="uq_job_attempt"),
    sa.CheckConstraint("attempt_no >= 1", name="positive_attempt"),
    sa.CheckConstraint(
        "status IN ('queued','running','succeeded','failed','cancelled','timed_out')",
        name="known_status",
    ),
    sa.Index("ix_job_recovery", "status", "created_at"),
)

reports = sa.Table(
    "analysis_reports", metadata,
    sa.Column("report_id", sa.Text, primary_key=True),
    sa.Column("job_id", sa.ForeignKey("analysis_jobs.job_id"), nullable=False, unique=True),
    sa.Column("payload", JSONB, nullable=False),
)
