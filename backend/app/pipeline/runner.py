"""Runs one job through the pipeline stages and records the outcome."""

import logging
from collections.abc import Callable

from sqlalchemy import select, update
from sqlalchemy.orm import Session

from app.db import SessionFactory, utc_now
from app.enums import ErrorReason, FileStatus, JobStatus, RequestStatus, SubStatus
from app.models import AnalysisRequest, Job
from app.pipeline.analysis import analyze_statements
from app.pipeline.errors import StageFailed
from app.pipeline.validation import validate_files
from app.settings import Settings

logger = logging.getLogger("statementlens.pipeline")

Stage = Callable[[AnalysisRequest, Settings], None]

STAGES: list[tuple[str, Stage]] = [("validate", validate_files), ("analyze", analyze_statements)]

INTERNAL_ERROR_SUMMARY = (
    "Something went wrong while processing this request. This is a fault in the "
    "system, not in your file. Submit it again, and report the run ID if it repeats."
)


def run_job(job_id: int, sessions: SessionFactory, settings: Settings) -> None:
    with sessions() as session:
        if not _claim(session, job_id):
            return
        job = session.get_one(Job, job_id)
        request = session.get_one(AnalysisRequest, job.request_id)
        request.status = RequestStatus.INITIATED
        session.commit()
        try:
            _run_stages(session, job, request, settings)
        except StageFailed as exc:
            _finish_errored(session, job, request, exc.sub_status)
        except Exception as exc:
            session.rollback()
            # Type only: the message or traceback could contain statement data.
            logger.error(
                "run %s failed in stage %s: %s", request.run_id, job.stage, type(exc).__name__
            )
            job.error_type = type(exc).__name__
            fail_with_internal_error(session, job, request)
        else:
            _finish_completed(session, job, request)


def _claim(session: Session, job_id: int) -> bool:
    """Atomically take a pending job, so that two workers can never run the same one."""
    claimed = session.execute(
        update(Job)
        .where(Job.id == job_id, Job.status == JobStatus.PENDING)
        .values(status=JobStatus.RUNNING, attempts=Job.attempts + 1, started_at=utc_now())
        .returning(Job.id)
    ).scalar_one_or_none()
    session.commit()
    return claimed is not None


def _run_stages(session: Session, job: Job, request: AnalysisRequest, settings: Settings) -> None:
    for name, stage in STAGES:
        job.stage = name
        session.commit()
        stage(request, settings)
        session.commit()


def _finish_completed(session: Session, job: Job, request: AnalysisRequest) -> None:
    request.status = RequestStatus.COMPLETED
    request.sub_status = None
    request.completed_at = job.finished_at = utc_now()
    job.status = JobStatus.DONE
    session.commit()


def _finish_errored(
    session: Session, job: Job, request: AnalysisRequest, sub_status: SubStatus
) -> None:
    request.status = RequestStatus.ERRORED
    request.sub_status = sub_status
    request.completed_at = job.finished_at = utc_now()
    job.status = JobStatus.FAILED
    session.commit()


def fail_with_internal_error(session: Session, job: Job, request: AnalysisRequest) -> None:
    for file in request.files:
        if file.response_status in (FileStatus.PENDING, FileStatus.PASSED):
            file.response_status = FileStatus.FAILED
            file.error_reason = ErrorReason.INTERNAL_ERROR
            file.error_summary = INTERNAL_ERROR_SUMMARY
    _finish_errored(session, job, request, SubStatus.ANALYTICS_ERROR)


def recover_jobs(sessions: SessionFactory, settings: Settings) -> list[int]:
    """Called once at startup, before serving: return the unfinished jobs to run again.

    A job that has already used all its attempts is failed, so a file that
    crashes the process cannot do so on every start.
    """
    with sessions() as session:
        unfinished = session.scalars(
            select(Job).where(Job.status.in_([JobStatus.PENDING, JobStatus.RUNNING]))
        ).all()
        runnable = []
        for job in unfinished:
            if job.attempts >= settings.max_job_attempts:
                request = session.get_one(AnalysisRequest, job.request_id)
                fail_with_internal_error(session, job, request)
            else:
                job.status = JobStatus.PENDING
                runnable.append(job.id)
        session.commit()
        return runnable
