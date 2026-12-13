"""visit minutes: visits, recordings, transcript segments, tasks, versions

Revision ID: 0001_minutes
Revises:
Create Date: 2026-12-13

"""

from __future__ import annotations

from collections.abc import Sequence

import sqlalchemy as sa
from alembic import op

revision: str = "0001_minutes"
down_revision: str | None = None
branch_labels: str | Sequence[str] | None = None
depends_on: str | Sequence[str] | None = None

UNIFIED = [
    sa.Column("id", sa.String(36), primary_key=True),
    sa.Column("org_id", sa.String(36), nullable=False),
    sa.Column("site_id", sa.String(36), nullable=False),
    sa.Column("created_at", sa.DateTime(timezone=True), nullable=False),
    sa.Column("created_by", sa.String(64), nullable=False),
    sa.Column("updated_at", sa.DateTime(timezone=True), nullable=False),
    sa.Column("deleted_at", sa.DateTime(timezone=True), nullable=True),
]


def upgrade() -> None:
    op.create_table(
        "sai_visit",
        *UNIFIED,
        sa.Column("owner_id", sa.String(64), nullable=False),
        sa.Column("consent_revoked", sa.Boolean(), nullable=False),
    )
    op.create_table(
        "sai_recording",
        *UNIFIED,
        sa.Column("visit_id", sa.String(36), nullable=False),
        sa.Column("status", sa.String(16), nullable=False),
        sa.Column("consent_status", sa.String(16), nullable=False),
    )
    op.create_index("ix_sai_recording_visit_id", "sai_recording", ["visit_id"])
    op.create_table(
        "sai_transcript_segment",
        *UNIFIED,
        sa.Column("recording_id", sa.String(36), nullable=False),
        sa.Column("seq", sa.Integer(), nullable=False),
        sa.Column("speaker_label", sa.String(8), nullable=False),
        sa.Column("text", sa.String(4000), nullable=False),
        sa.UniqueConstraint("recording_id", "seq", name="uq_segment_recording_seq"),
    )
    op.create_index("ix_sai_transcript_segment_recording_id", "sai_transcript_segment", ["recording_id"])
    op.create_table(
        "sai_task",
        *UNIFIED,
        sa.Column("visit_id", sa.String(36), nullable=False),
        sa.Column("source_type", sa.String(16), nullable=False),
        sa.Column("source_ref", sa.String(64), nullable=False),
        sa.Column("status", sa.String(16), nullable=False),
        sa.Column("review_status", sa.String(16), nullable=False),
        sa.UniqueConstraint("visit_id", "source_type", "source_ref", name="uq_task_visit_source"),
    )
    op.create_index("ix_sai_task_visit_id", "sai_task", ["visit_id"])
    op.create_table(
        "sai_minute_version",
        *UNIFIED,
        sa.Column("visit_id", sa.String(36), nullable=False),
        sa.Column("task_id", sa.String(36), nullable=False),
        sa.Column("version", sa.Integer(), nullable=False),
        sa.Column("source", sa.String(16), nullable=False),
        sa.Column("content_json", sa.Text(), nullable=False),
        sa.UniqueConstraint("task_id", "version", name="uq_version_task_number"),
    )
    op.create_index("ix_sai_minute_version_visit_id", "sai_minute_version", ["visit_id"])
    op.create_index("ix_sai_minute_version_task_id", "sai_minute_version", ["task_id"])
    op.create_index("ix_version_visit_task", "sai_minute_version", ["visit_id", "task_id", "version"])


def downgrade() -> None:
    op.drop_index("ix_version_visit_task", table_name="sai_minute_version")
    op.drop_index("ix_sai_minute_version_task_id", table_name="sai_minute_version")
    op.drop_index("ix_sai_minute_version_visit_id", table_name="sai_minute_version")
    op.drop_table("sai_minute_version")
    op.drop_index("ix_sai_task_visit_id", table_name="sai_task")
    op.drop_table("sai_task")
    op.drop_index("ix_sai_transcript_segment_recording_id", table_name="sai_transcript_segment")
    op.drop_table("sai_transcript_segment")
    op.drop_index("ix_sai_recording_visit_id", table_name="sai_recording")
    op.drop_table("sai_recording")
    op.drop_table("sai_visit")
