from datetime import datetime

from fastapi import APIRouter

from app.api.deps import SettingsDep
from app.enums import RequestStatus, ScanPolicy, SubStatus
from app.schemas import Meta

PAGE_SIZES = [5, 10, 15, 20]

router = APIRouter(prefix="/api", tags=["meta"])


@router.get("/meta")
def meta(settings: SettingsDep) -> Meta:
    return Meta(
        statuses=list(RequestStatus),
        sub_statuses=list(SubStatus),
        scan_policies=list(ScanPolicy),
        page_sizes=PAGE_SIZES,
        max_files=settings.max_files,
        max_total_bytes=settings.max_total_bytes,
        today=datetime.now(settings.tz).date().isoformat(),
    )
