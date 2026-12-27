import json
import tomllib
from datetime import datetime

from fastapi import APIRouter

from app.api.deps import SettingsDep
from app.enums import RequestStatus, ScanPolicy, SubStatus
from app.schemas import BankSupport, Meta
from app.settings import BACKEND_DIR

PAGE_SIZES = [5, 10, 15, 20]

router = APIRouter(prefix="/api", tags=["meta"])


def _level(tested: int, verified: int) -> str:
    if not tested:
        return "UNTESTED"
    return "VERIFIED" if verified == tested else "PARTIAL" if verified else "FAILING"


@router.get("/banks")
def banks() -> list[BankSupport]:
    """Every bank the reader knows by name, with the result of the last full check."""
    config = BACKEND_DIR / "config"
    known = tomllib.loads((config / "banks.toml").read_text())["banks"]
    counted = {
        bank["name"]: bank
        for bank in json.loads((config / "supported_banks.json").read_text())["banks"]
    }
    result = []
    for name in sorted({*known, *counted}):
        tested = counted.get(name, {}).get("tested", 0)
        verified = counted.get(name, {}).get("verified", 0)
        result.append(
            BankSupport(name=name, tested=tested, verified=verified, level=_level(tested, verified))
        )
    return result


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
