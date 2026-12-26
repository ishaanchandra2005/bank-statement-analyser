"""Validation stage: can every file be read, and does the scan policy allow it?"""

from app.enums import ErrorReason, FileStatus, ScanPolicy, SubStatus
from app.models import AnalysisRequest, StatementFile
from app.pipeline.errors import StageFailed
from app.pipeline.passwords import password_for
from app.pipeline.pdf_inspection import PdfInspection, inspect_pdf
from app.schemas import RequestConfig
from app.settings import Settings

SUMMARIES: dict[ErrorReason, str] = {
    ErrorReason.SCANNED_PDF: (
        "This file is a scan or photo, so its text cannot be read. "
        "Ask for the original PDF downloaded from net banking."
    ),
    ErrorReason.PASSWORD_PROTECTED: (
        "This file is password protected. Remove the password and upload it again, "
        "or end the file name with _password_ and the password."
    ),
    ErrorReason.UNREADABLE_PDF: (
        "This file is damaged or is not a valid PDF. Download it again from the bank."
    ),
    ErrorReason.EMPTY_PDF: "This file has no readable text on any page.",
}
SKIPPED_SCAN_SUMMARY = (
    "This file is a scan, so it was left out. The report covers the other files only."
)


def validate_files(request: AnalysisRequest, settings: Settings) -> None:
    for file in request.files:
        password = password_for(file.original_name, settings.data_dir)
        _apply_inspection(file, inspect_pdf(settings.upload_dir / file.stored_path, password))
    policy = RequestConfig.model_validate(request.config).scan_policy
    if policy is ScanPolicy.REJECT_IF_ALL:
        _skip_scans_if_some_are_digital(request.files)
    if any(file.response_status is FileStatus.FAILED for file in request.files):
        raise StageFailed(SubStatus.VALIDATION_FAILED)


def _apply_inspection(file: StatementFile, result: PdfInspection) -> None:
    file.page_count = result.page_count
    file.error_reason = result.problem
    file.error_summary = SUMMARIES[result.problem] if result.problem else None
    file.response_status = FileStatus.FAILED if result.problem else FileStatus.PASSED
    file.warnings = [] if result.problem else _page_warnings(result.image_only_pages)


def _page_warnings(pages: list[int]) -> list[str]:
    if not pages:
        return []
    numbers = ", ".join(map(str, pages))
    return [f"No text could be read on page {numbers}. Transactions there would be missing."]


def _skip_scans_if_some_are_digital(files: list[StatementFile]) -> None:
    scans = [file for file in files if file.error_reason is ErrorReason.SCANNED_PDF]
    if len(scans) == len(files):
        return
    for file in scans:
        file.response_status = FileStatus.SKIPPED
        file.error_summary = SKIPPED_SCAN_SUMMARY
