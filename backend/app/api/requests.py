from datetime import date, datetime
from typing import Annotated, Literal

from fastapi import APIRouter, BackgroundTasks, File, Form, HTTPException, Query, UploadFile

from app.api.deps import SessionDep, SessionFactoryDep, SettingsDep, UserDep
from app.enums import RequestStatus
from app.models import AnalysisRequest
from app.pipeline.runner import run_job
from app.schemas import FileView, RequestDetail, RequestErrors, RequestPage, RequestSummary
from app.services.request_queries import RequestFilters, check_dates, find_requests, get_request
from app.services.uploads import create_request, parse_config, parse_tracking_id, read_uploads

router = APIRouter(prefix="/api/requests", tags=["requests"])


@router.post("", status_code=201)
def submit_request(
    session: SessionDep,
    sessions: SessionFactoryDep,
    settings: SettingsDep,
    user: UserDep,
    background: BackgroundTasks,
    tracking_id: Annotated[str, Form(alias="trackingId")] = "",
    config: Annotated[str | None, Form(description="RequestConfig as JSON")] = None,
    files: Annotated[list[UploadFile] | None, File()] = None,
) -> RequestDetail:
    request, job = create_request(
        session,
        settings,
        tracking_id=parse_tracking_id(tracking_id),
        created_by=user,
        config=parse_config(config),
        uploads=read_uploads(files or [], settings),
    )
    background.add_task(run_job, job.id, sessions, settings)
    return RequestDetail.of(request)


@router.get("")
def list_requests(
    session: SessionDep,
    settings: SettingsDep,
    date_from: Annotated[date | None, Query(alias="dateFrom")] = None,
    date_to: Annotated[date | None, Query(alias="dateTo")] = None,
    status: RequestStatus | None = None,
    tracking_id: Annotated[str | None, Query(alias="trackingId")] = None,
    created_by: Annotated[str | None, Query(alias="createdBy")] = None,
    page: Annotated[int, Query(ge=1, le=1_000_000)] = 1,
    page_size: Annotated[Literal["5", "10", "15", "20"], Query(alias="pageSize")] = "10",
) -> RequestPage:
    filters = RequestFilters(date_from, date_to, status, tracking_id, created_by)
    check_dates(filters, today=datetime.now(settings.tz).date())
    size = int(page_size)
    rows, total = find_requests(session, filters, settings.tz, page, size)
    return RequestPage(
        items=[RequestSummary.of(row) for row in rows],
        total=total,
        page=page,
        page_size=size,
        page_count=max(1, -(-total // size)),
    )


@router.get("/{run_id}")
def request_detail(run_id: str, session: SessionDep) -> RequestDetail:
    return RequestDetail.of(_get_or_404(session, run_id))


@router.get("/{run_id}/errors")
def request_errors(run_id: str, session: SessionDep) -> RequestErrors:
    """Per-file details for the popup behind an ERRORED badge."""
    request = _get_or_404(session, run_id)
    return RequestErrors(
        run_id=request.run_id,
        tracking_id=request.tracking_id,
        status=request.status,
        sub_status=request.sub_status,
        files=[FileView.of(file) for file in request.files],
    )


def _get_or_404(session: SessionDep, run_id: str) -> AnalysisRequest:
    request = get_request(session, run_id)
    if request is None:
        raise HTTPException(404, "Request not found.")
    return request
