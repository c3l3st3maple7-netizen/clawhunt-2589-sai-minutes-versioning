"""Minutes API: source choice, idempotent task, immutable versions, consent 410."""

from __future__ import annotations

import json
from collections.abc import AsyncIterator, Iterator
from contextlib import asynccontextmanager
from typing import Annotated, Any

from fastapi import Depends, FastAPI, Header, HTTPException
from pydantic import BaseModel
from sqlalchemy import select
from sqlalchemy.exc import IntegrityError
from sqlalchemy.orm import Session

from app.db import (
    SaiMinuteVersion,
    SaiRecording,
    SaiTask,
    SaiTranscriptSegment,
    SaiVisit,
    init_schema,
    session_factory,
)
from app.minutes import Turn, extract_minutes, notes_to_turns
from app.queue import REVIEW_QUEUE, ReviewItem

NOTES_MIN, NOTES_MAX = 20, 5000


@asynccontextmanager
async def lifespan(_: FastAPI) -> AsyncIterator[None]:
    init_schema()
    yield


app = FastAPI(title="SAI minutes", version="1.0.0", lifespan=lifespan)


def get_session() -> Iterator[Session]:
    with session_factory()() as session:
        yield session


SessionDep = Annotated[Session, Depends(get_session)]
UserHeader = Annotated[str | None, Header(alias="X-User-Id")]
OrgHeader = Annotated[str | None, Header(alias="X-Org-Id")]


class GenerateIn(BaseModel):
    recording_id: str | None = None
    notes_text: str | None = None


class EditIn(BaseModel):
    content: dict[str, Any]


def _fail(status: int, code: str, **extra: object) -> HTTPException:
    return HTTPException(status_code=status, detail={"code": code, **extra})


def _visit(session: Session, visit_id: str, org_id: str | None) -> SaiVisit:
    visit = session.get(SaiVisit, visit_id)
    if visit is None or visit.deleted_at is not None:
        raise _fail(404, "VISIT_NOT_FOUND")
    # Tenant scope: a caller from another org must not learn the visit exists.
    if org_id is not None and visit.org_id != org_id:
        raise _fail(404, "VISIT_NOT_FOUND")
    return visit


def _turns_from_recording(session: Session, recording: SaiRecording) -> list[Turn]:
    rows = session.scalars(
        select(SaiTranscriptSegment)
        .where(SaiTranscriptSegment.recording_id == recording.id)
        .order_by(SaiTranscriptSegment.seq)
    ).all()
    return [Turn(seq=row.seq, speaker=row.speaker_label, text=row.text) for row in rows]


def _task_version(session: Session, task_id: str) -> SaiMinuteVersion | None:
    return session.scalars(
        select(SaiMinuteVersion)
        .where(SaiMinuteVersion.task_id == task_id)
        .order_by(SaiMinuteVersion.version.desc())
    ).first()


def _existing(session: Session, visit_id: str, source_type: str, source_ref: str) -> SaiTask | None:
    return session.scalars(
        select(SaiTask)
        .where(
            SaiTask.visit_id == visit_id,
            SaiTask.source_type == source_type,
            SaiTask.source_ref == source_ref,
        )
        .order_by(SaiTask.created_at)
    ).first()


def _reuse(session: Session, task: SaiTask) -> dict[str, object]:
    row = _task_version(session, task.id)
    return {
        "task_id": task.id,
        "status": task.status,
        "version": row.version if row else None,
        "source": task.source_type,
        "reused": True,
    }


@app.post("/api/sai/visits/{visit_id}/minutes", status_code=202)
def generate(
    visit_id: str,
    body: GenerateIn,
    session: SessionDep,
    x_user_id: UserHeader = None,
    x_org_id: OrgHeader = None,
) -> dict[str, object]:
    visit = _visit(session, visit_id, x_org_id)
    if visit.consent_revoked:
        # Covers the whole visit: after consent withdrawal no minutes are produced.
        raise _fail(410, "RECORDING_CONSENT_REVOKED")
    if bool(body.recording_id) == bool(body.notes_text):
        raise _fail(422, "ONE_SOURCE_REQUIRED")
    if body.notes_text is not None and (
        not NOTES_MIN <= len(body.notes_text) <= NOTES_MAX or not body.notes_text.strip()
    ):
        raise _fail(422, "NOTES_LENGTH", min=NOTES_MIN, max=NOTES_MAX)

    if body.recording_id is not None:
        recording = session.get(SaiRecording, body.recording_id)
        if recording is None or recording.deleted_at is not None or recording.visit_id != visit_id:
            raise _fail(404, "RECORDING_NOT_FOUND")
        if recording.status != "transcribed":
            raise _fail(409, "TRANSCRIPT_NOT_READY")
        if recording.consent_status != "acknowledged":
            raise _fail(409, "CONSENT_NOT_ACKNOWLEDGED")
        source_type, source_ref = "recording", recording.id
        turns = _turns_from_recording(session, recording)
        if not turns:
            raise _fail(409, "TRANSCRIPT_EMPTY")
    else:
        source_type, source_ref = "notes", "notes"
        turns = notes_to_turns(body.notes_text or "")

    existing = _existing(session, visit_id, source_type, source_ref)
    if existing is not None:
        return _reuse(session, existing)

    task = SaiTask(
        visit_id=visit_id,
        org_id=visit.org_id,
        site_id=visit.site_id,
        source_type=source_type,
        source_ref=source_ref,
        status="queued",
        created_by=x_user_id or "system",
    )
    session.add(task)
    try:
        session.flush()
    except IntegrityError:
        # A concurrent identical call won the unique constraint; return its task.
        session.rollback()
        winner = _existing(session, visit_id, source_type, source_ref)
        if winner is None:
            raise _fail(409, "TASK_CONFLICT") from None
        return _reuse(session, winner)

    content = extract_minutes(turns)
    session.add(
        SaiMinuteVersion(
            visit_id=visit_id,
            org_id=visit.org_id,
            site_id=visit.site_id,
            task_id=task.id,
            version=1,
            source="ai_generated",
            content_json=json.dumps(content, ensure_ascii=False),
        )
    )
    task.status = "done"
    session.commit()

    # L1 review queue, reviewer = the visit owner (拜访负责人).
    REVIEW_QUEUE.push(
        ReviewItem(
            task_id=task.id,
            visit_id=visit_id,
            version=1,
            level="L1",
            reviewer_id=visit.owner_id,
            source=source_type,
        )
    )
    return {"task_id": task.id, "status": task.status, "version": 1, "source": source_type, "reused": False}


@app.get("/api/sai/visits/{visit_id}/minutes/latest")
def latest(
    visit_id: str,
    session: SessionDep,
    x_org_id: OrgHeader = None,
    version: int | None = None,
) -> dict[str, object]:
    _visit(session, visit_id, x_org_id)
    tasks = session.scalars(
        select(SaiTask).where(SaiTask.visit_id == visit_id).order_by(SaiTask.created_at.desc())
    ).all()
    if not tasks:
        raise _fail(404, "MINUTES_NOT_FOUND")
    task_ids = [task.id for task in tasks]
    stmt = select(SaiMinuteVersion).where(SaiMinuteVersion.task_id.in_(task_ids))
    if version is not None:
        stmt = stmt.where(SaiMinuteVersion.version == version)
    row = session.scalars(
        stmt.order_by(SaiMinuteVersion.created_at.desc(), SaiMinuteVersion.version.desc())
    ).first()
    if row is None:
        raise _fail(404, "VERSION_NOT_FOUND", version=version)
    state = {task.id: task for task in tasks}[row.task_id]
    return {
        "task_id": row.task_id,
        "version": row.version,
        "source": row.source,
        "review_status": state.review_status,
        "content": json.loads(row.content_json),
    }


@app.put("/api/sai/visits/{visit_id}/minutes/{task_id}")
def edit(
    visit_id: str,
    task_id: str,
    body: EditIn,
    session: SessionDep,
    x_user_id: UserHeader = None,
    x_org_id: OrgHeader = None,
) -> dict[str, object]:
    _visit(session, visit_id, x_org_id)
    if not body.content:
        raise _fail(422, "CONTENT_REQUIRED")
    task = session.get(SaiTask, task_id)
    if task is None or task.visit_id != visit_id:
        raise _fail(404, "TASK_NOT_FOUND")

    for attempt in range(3):
        # Row lock serialises concurrent edits; the unique (task_id, version)
        # index is the final backstop.
        locked = session.get(SaiTask, task_id, with_for_update=True, populate_existing=True)
        if locked is None:
            raise _fail(404, "TASK_NOT_FOUND")
        latest_row = _task_version(session, task_id)
        new_version = (latest_row.version if latest_row else 0) + 1
        session.add(
            SaiMinuteVersion(
                visit_id=visit_id,
                org_id=locked.org_id,
                site_id=locked.site_id,
                task_id=task_id,
                version=new_version,
                source="human_edit",
                content_json=json.dumps(body.content, ensure_ascii=False),
                created_by=x_user_id or "system",
            )
        )
        locked.review_status = "confirmed"
        try:
            session.commit()
        except IntegrityError:
            session.rollback()
            if attempt == 2:
                raise _fail(409, "VERSION_CONFLICT") from None
            continue
        return {"task_id": task_id, "version": new_version, "source": "human_edit"}
    raise _fail(409, "VERSION_CONFLICT")
