"""create analysis tables"""

from alembic import op
import sqlalchemy as sa
from sqlalchemy.dialects import postgresql

revision = '0001'
down_revision = None
branch_labels = None
depends_on = None


def upgrade() -> None:
    op.create_table('submissions',
        sa.Column('submission_id', sa.Text(), nullable=False),
        sa.Column('submission_hash', sa.String(length=64), nullable=False),
        sa.Column('payload', postgresql.JSONB(astext_type=sa.Text()), nullable=False),
        sa.PrimaryKeyConstraint('submission_id')
    )
    op.create_table('analysis_jobs',
        sa.Column('job_id', sa.Text(), nullable=False),
        sa.Column('submission_id', sa.Text(), nullable=False),
        sa.Column('submission_hash', sa.String(length=64), nullable=False),
        sa.Column('analyzer_id', sa.Text(), nullable=False),
        sa.Column('analyzer_version', sa.Text(), nullable=False),
        sa.Column('config_hash', sa.String(length=64), nullable=False),
        sa.Column('requested_by', sa.Text(), nullable=False),
        sa.Column('idempotency_key', sa.Text(), nullable=False),
        sa.Column('attempt_no', sa.Integer(), nullable=False),
        sa.Column('status', sa.Text(), nullable=False),
        sa.Column('created_at', sa.DateTime(timezone=True), nullable=False),
        sa.Column('started_at', sa.DateTime(timezone=True), nullable=True),
        sa.Column('finished_at', sa.DateTime(timezone=True), nullable=True),
        sa.Column('error_code', sa.Text(), nullable=True),
        sa.Column('error_message', sa.Text(), nullable=True),
        sa.CheckConstraint("status IN ('queued','running','succeeded','failed','cancelled','timed_out')", name='known_status'),
        sa.CheckConstraint('attempt_no >= 1', name='positive_attempt'),
        sa.ForeignKeyConstraint(['submission_id'], ['submissions.submission_id'], ),
        sa.PrimaryKeyConstraint('job_id'),
        sa.UniqueConstraint('requested_by', 'idempotency_key', name='uq_job_request'),
        sa.UniqueConstraint('submission_hash', 'analyzer_id', 'config_hash', 'attempt_no', name='uq_job_attempt')
    )
    op.create_index(op.f('ix_analysis_jobs_submission_id'), 'analysis_jobs', ['submission_id'], unique=False)
    op.create_index('ix_job_recovery', 'analysis_jobs', ['status', 'created_at'], unique=False)
    op.create_table('analysis_reports',
        sa.Column('report_id', sa.Text(), nullable=False),
        sa.Column('job_id', sa.Text(), nullable=False),
        sa.Column('payload', postgresql.JSONB(astext_type=sa.Text()), nullable=False),
        sa.ForeignKeyConstraint(['job_id'], ['analysis_jobs.job_id'], ),
        sa.PrimaryKeyConstraint('report_id'),
        sa.UniqueConstraint('job_id')
    )


def downgrade() -> None:
    op.drop_table('analysis_reports')
    op.drop_index('ix_job_recovery', table_name='analysis_jobs')
    op.drop_index(op.f('ix_analysis_jobs_submission_id'), table_name='analysis_jobs')
    op.drop_table('analysis_jobs')
    op.drop_table('submissions')
