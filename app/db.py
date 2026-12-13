"""Visit minutes tables: tasks, immutable versions, transcript segments.

Every business table carries the platform-wide columns (id/org_id/site_id/
created_at/created_by/updated_at/deleted_at) and uses soft deletes.
"""

from __future__ import annotations

import os
import uuid
from datetime import UTC, datetime

from sqlalchemy import Boolean, DateTime, Index, Integer, String, Text, UniqueConstraint, create_engine
from sqlalchemy.engine import Engine
from sqlalchemy.orm import DeclarativeBase, Mapped, Session, mapped_column, sessionmaker


def utcnow() -> datetime:
    return datetime.now(UTC)


class Base(DeclarativeBase):
    pass


class Unified:
    id: Mapped[str] = mapped_column(String(36), primary_key=True, default=lambda: str(uuid.uuid4()))
    org_id: Mapped[str] = mapped_column(String(36), default="org-demo")
    site_id: Mapped[str] = mapped_column(String(36), default="site-demo")
    created_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), default=utcnow)
    created_by: Mapped[str] = mapped_column(String(64), default="system")
    updated_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), default=utcnow, onupdate=utcnow)
    deleted_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True), nullable=True)


class SaiVisit(Unified, Base):
    __tablename__ = "sai_visit"

    owner_id: Mapped[str] = mapped_column(String(64), default="u-sales")
    consent_revoked: Mapped[bool] = mapped_column(Boolean, default=False)


class SaiRecording(Unified, Base):
    __tablename__ = "sai_recording"

    visit_id: Mapped[str] = mapped_column(String(36), index=True)
    status: Mapped[str] = mapped_column(String(16), default="transcribed")
    # "告知校验通过" — the visit notification / consent disclosure was acknowledged.
    consent_status: Mapped[str] = mapped_column(String(16), default="acknowledged")


class SaiTranscriptSegment(Unified, Base):
    __tablename__ = "sai_transcript_segment"

    recording_id: Mapped[str] = mapped_column(String(36), index=True)
    seq: Mapped[int] = mapped_column(Integer)
    speaker_label: Mapped[str] = mapped_column(String(8))
    text: Mapped[str] = mapped_column(String(4000))

    __table_args__ = (UniqueConstraint("recording_id", "seq", name="uq_segment_recording_seq"),)


class SaiTask(Unified, Base):
    __tablename__ = "sai_task"

    visit_id: Mapped[str] = mapped_column(String(36), index=True)
    source_type: Mapped[str] = mapped_column(String(16))  # recording / notes
    source_ref: Mapped[str] = mapped_column(String(64))
    status: Mapped[str] = mapped_column(String(16), default="queued")
    review_status: Mapped[str] = mapped_column(String(16), default="pending_review")

    # One task per visit and source: the API's idempotency guarantee, enforced
    # in the database so concurrent duplicate calls cannot both insert.
    __table_args__ = (
        UniqueConstraint("visit_id", "source_type", "source_ref", name="uq_task_visit_source"),
    )


class SaiMinuteVersion(Unified, Base):
    __tablename__ = "sai_minute_version"

    visit_id: Mapped[str] = mapped_column(String(36), index=True)
    task_id: Mapped[str] = mapped_column(String(36), index=True)
    version: Mapped[int] = mapped_column(Integer)
    source: Mapped[str] = mapped_column(String(16))  # ai_generated / human_edit
    content_json: Mapped[str] = mapped_column(Text)

    # Versions are append-only; a duplicate number means a racing writer.
    __table_args__ = (
        UniqueConstraint("task_id", "version", name="uq_version_task_number"),
        Index("ix_version_visit_task", "visit_id", "task_id", "version"),
    )


_engine: Engine | None = None
_factory: sessionmaker[Session] | None = None


def dsn() -> str:
    return os.environ.get(
        "PIC_TEST_DSN", "postgresql+psycopg://postgres:maplesecret@127.0.0.1:55889/qa_2589"
    )


def engine() -> Engine:
    global _engine
    if _engine is None:
        _engine = create_engine(dsn(), pool_pre_ping=True, future=True)
    return _engine


def session_factory() -> sessionmaker[Session]:
    global _factory
    if _factory is None:
        _factory = sessionmaker(bind=engine(), expire_on_commit=False)
    return _factory


def init_schema() -> None:
    Base.metadata.create_all(engine())
