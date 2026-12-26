"""Checks made before a request is accepted, and writing the files to disk."""

import hashlib
import shutil
from dataclasses import dataclass
from pathlib import Path, PurePosixPath

from fastapi import UploadFile
from pydantic import ValidationError
from sqlalchemy.orm import Session

from app.models import AnalysisRequest, Job, StatementFile, new_run_id
from app.schemas import FieldError, RequestConfig
from app.services.errors import InputRejected
from app.settings import Settings

PDF_MAGIC = b"%PDF-"
MAGIC_SEARCH_BYTES = 1024  # the PDF spec allows junk before the header
MAX_TRACKING_ID_LENGTH = 100


@dataclass(frozen=True)
class UploadedPdf:
    name: str
    content: bytes


def parse_tracking_id(raw: str) -> str:
    tracking_id = raw.strip()
    if not tracking_id:
        raise InputRejected.single("trackingId", "Tracking ID is required.")
    if len(tracking_id) > MAX_TRACKING_ID_LENGTH:
        raise InputRejected.single(
            "trackingId", f"Tracking ID can be at most {MAX_TRACKING_ID_LENGTH} characters."
        )
    return tracking_id


def parse_config(raw: str | None) -> RequestConfig:
    if not raw:
        return RequestConfig()
    try:
        return RequestConfig.model_validate_json(raw)
    except ValidationError as exc:
        raise InputRejected(validation_messages(exc.errors(), prefix="config")) from None


def validation_messages(errors: object, prefix: str = "") -> list[FieldError]:
    """Convert Pydantic errors, leaving out the rejected values (they may be account numbers)."""
    assert isinstance(errors, list | tuple)
    return [
        FieldError(
            field=".".join([prefix, *map(str, error["loc"])]).strip("."),
            message=str(error["msg"]).removeprefix("Value error, "),
        )
        for error in errors
    ]


def read_uploads(files: list[UploadFile], settings: Settings) -> list[UploadedPdf]:
    _check_limits(files, settings)
    uploads = [UploadedPdf(_display_name(file), file.file.read()) for file in files]
    errors = [error for upload in uploads if (error := _file_error(upload))]
    errors += _duplicate_errors(uploads)
    if errors:
        raise InputRejected(errors)
    return uploads


def _check_limits(files: list[UploadFile], settings: Settings) -> None:
    if not files:
        raise InputRejected.single("files", "Add at least one PDF.")
    if len(files) > settings.max_files:
        raise InputRejected.single("files", f"You can upload at most {settings.max_files} files.")
    if sum(file.size or 0 for file in files) > settings.max_total_bytes:
        limit_mb = settings.max_total_bytes // (1024 * 1024)
        raise InputRejected.single("files", f"The files add up to more than {limit_mb} MB.")


def _display_name(file: UploadFile) -> str:
    name = PurePosixPath((file.filename or "").replace("\\", "/")).name
    return name[-255:] or "unnamed"


def _file_error(upload: UploadedPdf) -> FieldError | None:
    if not upload.content:
        return FieldError(field="files", message=f"{upload.name} is empty.")
    is_pdf = PDF_MAGIC in upload.content[:MAGIC_SEARCH_BYTES]
    if not upload.name.lower().endswith(".pdf") or not is_pdf:
        return FieldError(field="files", message=f"{upload.name} is not a PDF.")
    return None


def _duplicate_errors(uploads: list[UploadedPdf]) -> list[FieldError]:
    """The same statement twice would count every transaction twice."""
    seen: dict[str, str] = {}
    errors = []
    for upload in uploads:
        digest = hashlib.sha256(upload.content).hexdigest()
        if upload.content and digest in seen:
            message = f"{upload.name} is an exact copy of {seen[digest]}."
            errors.append(FieldError(field="files", message=message))
        seen.setdefault(digest, upload.name)
    return errors


def create_request(
    session: Session,
    settings: Settings,
    *,
    tracking_id: str,
    created_by: str,
    config: RequestConfig,
    uploads: list[UploadedPdf],
) -> tuple[AnalysisRequest, Job]:
    """Store the files and rows together: if either fails, neither is kept."""
    request = AnalysisRequest(
        run_id=new_run_id(),
        tracking_id=tracking_id,
        created_by=created_by,
        config=config.model_dump(mode="json"),
    )
    job = Job()
    request.jobs.append(job)
    folder = settings.upload_dir / request.run_id
    try:
        request.files = _store_files(folder, uploads)
        session.add(request)
        session.commit()
    except Exception:
        session.rollback()
        shutil.rmtree(folder, ignore_errors=True)
        raise
    return request, job


def _store_files(folder: Path, uploads: list[UploadedPdf]) -> list[StatementFile]:
    folder.mkdir(parents=True, mode=0o700)
    files = []
    for number, upload in enumerate(uploads, start=1):
        # The user's file name is never used as a path.
        path = folder / f"{number:02d}.pdf"
        path.touch(mode=0o600)
        path.write_bytes(upload.content)
        files.append(
            StatementFile(
                original_name=upload.name,
                stored_path=f"{folder.name}/{path.name}",
                size_bytes=len(upload.content),
            )
        )
    return files
