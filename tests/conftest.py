from __future__ import annotations

from collections.abc import Iterator
from datetime import UTC, datetime

import pytest
from fastapi.testclient import TestClient
from sqlalchemy import text

from app.db import (
    Base,
    SaiRecording,
    SaiTranscriptSegment,
    SaiVisit,
    engine,
    init_schema,
    session_factory,
)
from app.main import app
from app.queue import REVIEW_QUEUE


@pytest.fixture(scope="session", autouse=True)
def _schema() -> Iterator[None]:
    # Fresh schema per run so a stale local cluster cannot mask a model change.
    Base.metadata.drop_all(engine())
    init_schema()
    yield


@pytest.fixture(autouse=True)
def _clean() -> Iterator[None]:
    with engine().begin() as conn:
        conn.execute(
            text(
                "truncate table sai_minute_version, sai_task, sai_transcript_segment, sai_recording, sai_visit cascade"
            )
        )
    REVIEW_QUEUE.clear()
    yield


@pytest.fixture
def client() -> TestClient:
    return TestClient(app)


def seed_visit(
    visit_id: str = "visit-1",
    revoked: bool = False,
    owner_id: str = "u-owner",
    org_id: str = "org-demo",
    deleted: bool = False,
) -> str:
    with session_factory()() as session:
        session.add(
            SaiVisit(
                id=visit_id,
                consent_revoked=revoked,
                owner_id=owner_id,
                org_id=org_id,
                deleted_at=None if not deleted else datetime.now(UTC),
            )
        )
        session.commit()
    return visit_id


def seed_long_transcript(
    visit_id: str = "visit-1",
    segments: int = 200,
    chars: int = 100,
    seq_start: int = 0,
    status: str = "transcribed",
    consent_status: str = "acknowledged",
) -> str:
    with session_factory()() as session:
        recording = SaiRecording(
            visit_id=visit_id, status=status, consent_status=consent_status, org_id="org-demo"
        )
        session.add(recording)
        session.flush()
        body = "关于工位与独立办公室的需求讨论。" + "细节补充" * chars
        for offset in range(segments):
            session.add(
                SaiTranscriptSegment(
                    recording_id=recording.id,
                    seq=seq_start + offset,
                    speaker_label="S1" if offset % 2 == 0 else "S2",
                    text=body[:chars],
                )
            )
        session.commit()
        return recording.id
