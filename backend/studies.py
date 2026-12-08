from datetime import datetime, timedelta, timezone
from uuid import UUID

from arq.connections import ArqRedis
from sqlalchemy import and_, insert, or_, select, update
from sqlalchemy.ext.asyncio import AsyncEngine

from .database import studies
from .runs import JOB_TIMEOUT as JOB_TIMEOUT, QUEUE_TTL, RUN_TTL
from .schemas import StudyDetail, StudyList, StudyRequest, StudyRun

JOB_NAME = "run_study"


async def create_study(
    engine: AsyncEngine, study_id: UUID, username: str, request: StudyRequest,
) -> StudyRun:
    async with engine.begin() as connection:
        result = await connection.execute(insert(studies).values(
            id=study_id, username=username, status="queued", request=request.model_dump(mode="json"),
        ).returning(studies.c.created_at))
        return StudyRun(
            id=study_id, request=request, status="queued", created_at=result.scalar_one(),
        )


async def enqueue_study(redis: ArqRedis, study_id: UUID):
    return await redis.enqueue_job(
        JOB_NAME, str(study_id), _job_id=str(study_id), _expires=QUEUE_TTL,
    )


async def fail_queued(engine: AsyncEngine, study_id: UUID, error: str) -> None:
    async with engine.begin() as connection:
        await connection.execute(update(studies).where(
            studies.c.id == study_id, studies.c.status == "queued",
        ).values(status="failed", error=error))


def stale_rows():
    now = datetime.now(timezone.utc)
    return or_(
        and_(studies.c.status == "queued", studies.c.created_at <= now - timedelta(seconds=QUEUE_TTL)),
        and_(studies.c.status == "running", studies.c.started_at <= now - timedelta(seconds=RUN_TTL)),
    )


def expire_studies():
    return update(studies).where(stale_rows()).values(status="failed", error="job_expired")


async def reap_studies(engine: AsyncEngine) -> None:
    async with engine.begin() as connection:
        await connection.execute(expire_studies())


async def list_studies(engine: AsyncEngine, username: str, limit: int) -> StudyList:
    owner = studies.c.username == username
    async with engine.begin() as connection:
        await connection.execute(expire_studies().where(owner))
        result = await connection.execute(
            select(
                studies.c.id, studies.c.status, studies.c.created_at, studies.c.request,
            ).where(owner).order_by(studies.c.created_at.desc(), studies.c.id.desc()).limit(limit)
        )
        return StudyList(studies=[StudyRun.model_validate(row) for row in result.mappings()])


async def get_study(engine: AsyncEngine, username: str, study_id: UUID) -> StudyDetail | None:
    selector = (studies.c.username == username, studies.c.id == study_id)
    async with engine.begin() as connection:
        await connection.execute(expire_studies().where(*selector))
        result = await connection.execute(select(studies).where(*selector))
        row = result.mappings().one_or_none()
        return StudyDetail.model_validate(row) if row is not None else None


async def claim_study(engine: AsyncEngine, study_id: UUID) -> StudyRequest | None:
    now = datetime.now(timezone.utc)
    async with engine.begin() as connection:
        result = await connection.execute(update(studies).where(
            studies.c.id == study_id, studies.c.status == "queued",
            studies.c.created_at > now - timedelta(seconds=QUEUE_TTL),
        ).values(status="running", started_at=now).returning(studies.c.request))
        request = result.scalar_one_or_none()
    return StudyRequest.model_validate(request) if request is not None else None


async def finish_study(
    engine: AsyncEngine, study_id: UUID, *, result=None, error=None,
) -> None:
    async with engine.begin() as connection:
        await connection.execute(update(studies).where(
            studies.c.id == study_id, studies.c.status == "running", ~stale_rows(),
        ).values(status="succeeded" if result is not None else "failed", result=result, error=error))
