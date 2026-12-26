import json
import re
from typing import Any

from fastapi import APIRouter, HTTPException, Response

from app.api.deps import SessionDep
from app.services.request_queries import get_request
from app.workbook.build import build_workbook
from app.workbook.rows import category_names
from app.workbook.score import estimate_score
from app.workbook.source import PRIVATE, load_accounts

router = APIRouter(prefix="/api/requests", tags=["report"])

EXCEL = "application/vnd.openxmlformats-officedocument.spreadsheetml.sheet"


def _report(session: SessionDep, run_id: str) -> dict[str, Any]:
    request = get_request(session, run_id)
    if request is None or request.report is None:
        raise HTTPException(404, "There is no report for this request.")
    return request.report.data


def _download(content: bytes, kind: str, extension: str, name: str) -> Response:
    safe = re.sub(r"[^\w.-]", "_", name, flags=re.A)
    headers = {"Content-Disposition": f'attachment; filename="{safe}.{extension}"'}
    return Response(content, media_type=kind, headers=headers)


def _tracking_id(session: SessionDep, run_id: str) -> str:
    request = get_request(session, run_id)
    return request.tracking_id if request else run_id


@router.get("/{run_id}/report")
def view_report(run_id: str, session: SessionDep) -> dict[str, Any]:
    """The report plus what only the page needs: warnings, category names and the score."""
    data = _report(session, run_id)
    shown = {key: value for key, value in data.items() if key != PRIVATE}
    score = estimate_score(load_accounts(data))
    return {**shown, "categoryNames": category_names(), "score": score}


@router.get("/{run_id}/download")
def download_json(run_id: str, session: SessionDep) -> Response:
    body = json.dumps(_report(session, run_id)["output"], indent=2, ensure_ascii=False)
    return _download(body.encode(), "application/json", "json", _tracking_id(session, run_id))


@router.get("/{run_id}/excel")
def download_excel(run_id: str, session: SessionDep) -> Response:
    """The workbook laid out like Orchestrator's, with full account numbers."""
    data = _report(session, run_id)
    accounts = load_accounts(data)
    analytics = data["output"]["analytics"]["consumer"]
    book = build_workbook(accounts, analytics, estimate_score(accounts))
    return _download(book, EXCEL, "xlsx", _tracking_id(session, run_id))
