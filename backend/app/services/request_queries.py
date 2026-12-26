from dataclasses import dataclass
from datetime import UTC, date, datetime, time, timedelta
from zoneinfo import ZoneInfo

from sqlalchemy import ColumnElement, func, select
from sqlalchemy.orm import Session, selectinload

from app.enums import RequestStatus
from app.models import AnalysisRequest
from app.services.errors import InputRejected


@dataclass(frozen=True)
class RequestFilters:
    date_from: date | None = None
    date_to: date | None = None
    status: RequestStatus | None = None
    tracking_id: str | None = None
    created_by: str | None = None


def check_dates(filters: RequestFilters, today: date) -> None:
    for field, value in (("dateFrom", filters.date_from), ("dateTo", filters.date_to)):
        if value and value > today:
            raise InputRejected.single(field, "The date cannot be in the future.")
    if filters.date_from and filters.date_to and filters.date_from > filters.date_to:
        raise InputRejected.single("dateFrom", "The start date is after the end date.")


def find_requests(
    session: Session, filters: RequestFilters, tz: ZoneInfo, page: int, page_size: int
) -> tuple[list[AnalysisRequest], int]:
    conditions = _conditions(filters, tz)
    total = session.scalar(select(func.count(AnalysisRequest.id)).where(*conditions)) or 0
    rows = session.scalars(
        select(AnalysisRequest)
        .where(*conditions)
        .options(selectinload(AnalysisRequest.files))
        .order_by(AnalysisRequest.created_at.desc(), AnalysisRequest.id.desc())
        .offset((page - 1) * page_size)
        .limit(page_size)
    )
    return list(rows), total


def _conditions(filters: RequestFilters, tz: ZoneInfo) -> list[ColumnElement[bool]]:
    conditions: list[ColumnElement[bool]] = []
    if filters.date_from:
        conditions.append(AnalysisRequest.created_at >= _day_start(filters.date_from, tz))
    if filters.date_to:
        next_day = filters.date_to + timedelta(days=1)
        conditions.append(AnalysisRequest.created_at < _day_start(next_day, tz))
    if filters.status:
        conditions.append(AnalysisRequest.status == filters.status)
    if filters.tracking_id and (text := filters.tracking_id.strip()):
        conditions.append(AnalysisRequest.tracking_id.icontains(text, autoescape=True))
    if filters.created_by and (text := filters.created_by.strip()):
        conditions.append(AnalysisRequest.created_by.icontains(text, autoescape=True))
    return conditions


def _day_start(day: date, tz: ZoneInfo) -> datetime:
    return datetime.combine(day, time.min, tzinfo=tz).astimezone(UTC)


def get_request(session: Session, run_id: str) -> AnalysisRequest | None:
    return session.scalar(select(AnalysisRequest).where(AnalysisRequest.run_id == run_id))
