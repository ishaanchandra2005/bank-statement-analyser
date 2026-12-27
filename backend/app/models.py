from datetime import datetime
from typing import Any
from uuid import uuid4

from sqlalchemy import JSON, Enum, ForeignKey, String, Text
from sqlalchemy.orm import Mapped, mapped_column, relationship

from app.db import Base, UtcDateTime, utc_now
from app.enums import (
    DocumentType,
    ErrorReason,
    FileStatus,
    IdentifierType,
    InstitutionCategory,
    InstitutionStatus,
    JobStatus,
    RequestStatus,
    Role,
    SubStatus,
)


def new_run_id() -> str:
    return f"SL-{uuid4().hex[:12].upper()}"


def _enum(enum_type: type) -> Enum:
    # Stored as text so that adding a value needs no database migration.
    return Enum(enum_type, native_enum=False, length=40, create_constraint=False)


class User(Base):
    __tablename__ = "users"

    id: Mapped[int] = mapped_column(primary_key=True)
    email: Mapped[str] = mapped_column(String(200), unique=True)  # kept in lower case
    name: Mapped[str] = mapped_column(String(100))
    role: Mapped[Role] = mapped_column(_enum(Role), default=Role.ADMIN)
    password_hash: Mapped[str] = mapped_column(String(200))
    active: Mapped[bool] = mapped_column(default=True)
    wrong_passwords: Mapped[int] = mapped_column(default=0)  # in a row
    locked_until: Mapped[datetime | None] = mapped_column(UtcDateTime)
    last_login_at: Mapped[datetime | None] = mapped_column(UtcDateTime)
    created_at: Mapped[datetime] = mapped_column(UtcDateTime, default=utc_now)


class LoginSession(Base):
    """One signed-in browser. The cookie holds the token; only its hash is kept here."""

    __tablename__ = "login_sessions"

    id: Mapped[int] = mapped_column(primary_key=True)
    token_hash: Mapped[str] = mapped_column(String(64), unique=True)
    user_id: Mapped[int] = mapped_column(ForeignKey("users.id"), index=True)
    expires_at: Mapped[datetime] = mapped_column(UtcDateTime)


class AnalysisRequest(Base):
    __tablename__ = "requests"

    id: Mapped[int] = mapped_column(primary_key=True)
    run_id: Mapped[str] = mapped_column(String(20), unique=True, default=new_run_id)
    tracking_id: Mapped[str] = mapped_column(String(100), index=True)
    document_type: Mapped[DocumentType] = mapped_column(
        _enum(DocumentType), default=DocumentType.BANK_STATEMENT
    )
    status: Mapped[RequestStatus] = mapped_column(
        _enum(RequestStatus), default=RequestStatus.QUEUED, index=True
    )
    sub_status: Mapped[SubStatus | None] = mapped_column(_enum(SubStatus))
    created_by: Mapped[str] = mapped_column(String(100), index=True)
    created_at: Mapped[datetime] = mapped_column(UtcDateTime, default=utc_now, index=True)
    completed_at: Mapped[datetime | None] = mapped_column(UtcDateTime)
    # A validated RequestConfig. Holds full account numbers: mask before returning it.
    config: Mapped[dict[str, Any]] = mapped_column(JSON)

    files: Mapped[list["StatementFile"]] = relationship(
        back_populates="request", cascade="all, delete-orphan", order_by="StatementFile.id"
    )
    jobs: Mapped[list["Job"]] = relationship(cascade="all, delete-orphan")
    report: Mapped["Report | None"] = relationship(cascade="all, delete-orphan")


class Report(Base):
    """The finished analysis: "output" is the downloadable JSON, "quality" is for the page."""

    __tablename__ = "reports"

    request_id: Mapped[int] = mapped_column(ForeignKey("requests.id"), primary_key=True)
    data: Mapped[dict[str, Any]] = mapped_column(JSON)


class StatementFile(Base):
    __tablename__ = "statement_files"

    id: Mapped[int] = mapped_column(primary_key=True)
    request_id: Mapped[int] = mapped_column(ForeignKey("requests.id"), index=True)
    original_name: Mapped[str] = mapped_column(String(255))
    stored_path: Mapped[str] = mapped_column(String(255))  # relative to the upload directory
    size_bytes: Mapped[int]
    page_count: Mapped[int | None]
    response_status: Mapped[FileStatus] = mapped_column(
        _enum(FileStatus), default=FileStatus.PENDING
    )
    error_reason: Mapped[ErrorReason | None] = mapped_column(_enum(ErrorReason))
    error_summary: Mapped[str | None] = mapped_column(Text)
    warnings: Mapped[list[str]] = mapped_column(JSON, default=list)

    # Rows where a mandatory field could not be read. NULL means "not extracted yet".
    missing_type: Mapped[int | None]
    missing_start_date: Mapped[int | None]
    missing_value_date: Mapped[int | None]
    missing_transaction_timestamp: Mapped[int | None]
    missing_amount: Mapped[int | None]
    missing_balance: Mapped[int | None]

    request: Mapped[AnalysisRequest] = relationship(back_populates="files")


class Job(Base):
    __tablename__ = "jobs"

    id: Mapped[int] = mapped_column(primary_key=True)
    request_id: Mapped[int] = mapped_column(ForeignKey("requests.id"), index=True)
    status: Mapped[JobStatus] = mapped_column(
        _enum(JobStatus), default=JobStatus.PENDING, index=True
    )
    stage: Mapped[str | None] = mapped_column(String(40))
    attempts: Mapped[int] = mapped_column(default=0)
    error_type: Mapped[str | None] = mapped_column(String(100))  # class name only, never a message
    created_at: Mapped[datetime] = mapped_column(UtcDateTime, default=utc_now)
    started_at: Mapped[datetime | None] = mapped_column(UtcDateTime)
    finished_at: Mapped[datetime | None] = mapped_column(UtcDateTime)


class Institution(Base):
    """A Financial Information Provider. Read-only: rows come from the seed script."""

    __tablename__ = "institutions"

    id: Mapped[int] = mapped_column(primary_key=True)
    fip_id: Mapped[str] = mapped_column(String(100), unique=True)
    name: Mapped[str] = mapped_column(String(200), index=True)
    status: Mapped[InstitutionStatus] = mapped_column(_enum(InstitutionStatus))
    category: Mapped[InstitutionCategory] = mapped_column(_enum(InstitutionCategory), index=True)
    is_test: Mapped[bool] = mapped_column(default=False)
    parser_available: Mapped[bool] = mapped_column(default=False)
    created_at: Mapped[datetime] = mapped_column(UtcDateTime, default=utc_now)
    updated_at: Mapped[datetime] = mapped_column(UtcDateTime, default=utc_now, onupdate=utc_now)

    fi_types: Mapped[list["InstitutionFiType"]] = relationship(
        cascade="all, delete-orphan", order_by="InstitutionFiType.fi_type"
    )
    identifiers: Mapped[list["InstitutionIdentifier"]] = relationship(cascade="all, delete-orphan")


class InstitutionFiType(Base):
    __tablename__ = "institution_fi_types"

    institution_id: Mapped[int] = mapped_column(ForeignKey("institutions.id"), primary_key=True)
    fi_type: Mapped[str] = mapped_column(String(40), primary_key=True, index=True)
    raw_value: Mapped[str] = mapped_column(String(40))  # as first written in the source


class InstitutionIdentifier(Base):
    __tablename__ = "institution_identifiers"

    institution_id: Mapped[int] = mapped_column(ForeignKey("institutions.id"), primary_key=True)
    identifier: Mapped[IdentifierType] = mapped_column(
        _enum(IdentifierType), primary_key=True, index=True
    )
