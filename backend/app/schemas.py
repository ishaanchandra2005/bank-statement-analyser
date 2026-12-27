import re
from datetime import datetime
from decimal import Decimal
from typing import Annotated, Any, Self

from pydantic import (
    AliasGenerator,
    BaseModel,
    BeforeValidator,
    ConfigDict,
    Field,
    StringConstraints,
    model_validator,
)
from pydantic.alias_generators import to_camel

from app.db import utc_now
from app.enums import (
    DocumentType,
    ErrorReason,
    FileStatus,
    IdentifierType,
    InstitutionCategory,
    InstitutionStatus,
    RequestStatus,
    Role,
    ScanPolicy,
    SubStatus,
)
from app.models import AnalysisRequest, Institution, StatementFile, User
from app.services.masking import mask_number


class ApiModel(BaseModel):
    model_config = ConfigDict(
        alias_generator=AliasGenerator(to_camel), populate_by_name=True, extra="forbid"
    )


def _strip_separators(value: object) -> object:
    return re.sub(r"[\s-]", "", value) if isinstance(value, str) else value


def _blank_to_none(value: object) -> object:
    return None if isinstance(value, str) and not value.strip() else value


AccountNumber = Annotated[
    str, BeforeValidator(_strip_separators), StringConstraints(pattern=r"^[0-9A-Za-z]{4,34}$")
]
Mobile = Annotated[
    str, BeforeValidator(_strip_separators), StringConstraints(pattern=r"^(\+?91|0)?[6-9]\d{9}$")
]
Name = Annotated[str, StringConstraints(strip_whitespace=True, min_length=2, max_length=100)]


class OdCcLimit(ApiModel):
    account_number: AccountNumber
    limit: Annotated[Decimal, Field(gt=0, max_digits=15, decimal_places=2)]


class RelatedEntity(ApiModel):
    name: Annotated[Name | None, BeforeValidator(_blank_to_none)] = None
    mobile: Annotated[Mobile | None, BeforeValidator(_blank_to_none)] = None
    account_number: Annotated[AccountNumber | None, BeforeValidator(_blank_to_none)] = None

    @model_validator(mode="after")
    def _identifiable(self) -> Self:
        if not (self.name or self.mobile or self.account_number):
            raise ValueError("Enter a name, mobile or account number for each related entity.")
        return self


class RequestConfig(ApiModel):
    """The "Advanced configuration" section of the New Request page."""

    recent_transaction_months: Annotated[int, Field(ge=1, le=36)] | None = None
    scan_policy: ScanPolicy = ScanPolicy.REJECT_IF_ANY
    od_cc_limits: Annotated[list[OdCcLimit], Field(max_length=50)] = []
    related_entities: Annotated[list[RelatedEntity], Field(max_length=50)] = []

    @model_validator(mode="after")
    def _one_limit_per_account(self) -> Self:
        accounts = [row.account_number for row in self.od_cc_limits]
        if len(accounts) != len(set(accounts)):
            raise ValueError("Each account can have only one OD/CC limit.")
        return self

    def masked(self) -> "RequestConfigView":
        return RequestConfigView(
            recent_transaction_months=self.recent_transaction_months,
            scan_policy=self.scan_policy,
            od_cc_limits=[
                OdCcLimitView(account_number=mask_number(row.account_number), limit=row.limit)
                for row in self.od_cc_limits
            ],
            related_entities=[
                RelatedEntityView(
                    name=row.name,
                    mobile=mask_number(row.mobile),
                    account_number=mask_number(row.account_number),
                )
                for row in self.related_entities
            ],
        )


class OdCcLimitView(ApiModel):
    account_number: str | None
    limit: Decimal


class RelatedEntityView(ApiModel):
    name: str | None
    mobile: str | None
    account_number: str | None


class RequestConfigView(ApiModel):
    recent_transaction_months: int | None
    scan_policy: ScanPolicy
    od_cc_limits: list[OdCcLimitView]
    related_entities: list[RelatedEntityView]


class MissingFieldCounts(ApiModel):
    type: int
    start_date: int
    value_date: int
    transaction_timestamp: int
    amount: int
    balance: int


class FileView(ApiModel):
    id: int
    name: str
    size_bytes: int
    page_count: int | None
    response_status: FileStatus
    error_reason: ErrorReason | None
    error_summary: str | None
    warnings: list[str]
    missing_fields: MissingFieldCounts | None  # null until the file has been extracted

    @classmethod
    def of(cls, file: StatementFile) -> Self:
        return cls(
            id=file.id,
            name=file.original_name,
            size_bytes=file.size_bytes,
            page_count=file.page_count,
            response_status=file.response_status,
            error_reason=file.error_reason,
            error_summary=file.error_summary,
            warnings=file.warnings,
            missing_fields=_missing_fields(file),
        )


def _missing_fields(file: StatementFile) -> MissingFieldCounts | None:
    if file.missing_type is None:
        return None
    return MissingFieldCounts(
        type=file.missing_type,
        start_date=file.missing_start_date or 0,
        value_date=file.missing_value_date or 0,
        transaction_timestamp=file.missing_transaction_timestamp or 0,
        amount=file.missing_amount or 0,
        balance=file.missing_balance or 0,
    )


class RequestSummary(ApiModel):
    run_id: str
    tracking_id: str
    document_type: DocumentType
    page_count: int | None  # pages in the files opened so far
    file_count: int
    created_by: str
    created_at: datetime
    completed_at: datetime | None
    status: RequestStatus
    sub_status: SubStatus | None

    @classmethod
    def of(cls, request: AnalysisRequest) -> Self:
        return cls(**_summary_fields(request))


class RequestDetail(RequestSummary):
    config: RequestConfigView
    files: list[FileView]

    @classmethod
    def of(cls, request: AnalysisRequest) -> Self:
        return cls(
            **_summary_fields(request),
            config=RequestConfig.model_validate(request.config).masked(),
            files=[FileView.of(file) for file in request.files],
        )


def _summary_fields(request: AnalysisRequest) -> dict[str, Any]:
    pages = [file.page_count for file in request.files if file.page_count is not None]
    return {
        "run_id": request.run_id,
        "tracking_id": request.tracking_id,
        "document_type": request.document_type,
        "page_count": sum(pages) if pages else None,
        "file_count": len(request.files),
        "created_by": request.created_by,
        "created_at": request.created_at,
        "completed_at": request.completed_at,
        "status": request.status,
        "sub_status": request.sub_status,
    }


class RequestPage(ApiModel):
    items: list[RequestSummary]
    total: int
    page: int
    page_size: int
    page_count: int


class RequestErrors(ApiModel):
    run_id: str
    tracking_id: str
    status: RequestStatus
    sub_status: SubStatus | None
    files: list[FileView]


class Meta(ApiModel):
    """Everything the UI needs to build its filters and upload limits."""

    statuses: list[RequestStatus]
    sub_statuses: list[SubStatus]
    scan_policies: list[ScanPolicy]
    page_sizes: list[int]
    max_files: int
    max_total_bytes: int
    today: str


class BankSupport(ApiModel):
    """How well statements of one bank were read when every statement we hold was tried."""

    name: str
    tested: int  # different statements tried
    verified: int  # of those, every balance step added up
    level: str  # VERIFIED, PARTIAL, FAILING, or UNTESTED: recognised by name only


class CaptchaView(ApiModel):
    id: str  # empty when the picture code is switched off
    image: str


class LoginForm(ApiModel):
    email: Annotated[str, StringConstraints(max_length=200)]
    password: Annotated[str, StringConstraints(max_length=200)]
    captcha_id: Annotated[str, StringConstraints(max_length=64)] = ""
    captcha_answer: Annotated[str, StringConstraints(max_length=20)] = ""


class UserView(ApiModel):
    id: int
    email: str
    name: str
    role: Role
    active: bool
    locked: bool
    last_login_at: datetime | None

    @classmethod
    def of(cls, user: User) -> Self:
        return cls(
            id=user.id,
            email=user.email,
            name=user.name,
            role=user.role,
            active=user.active,
            locked=bool(user.locked_until and user.locked_until > utc_now()),
            last_login_at=user.last_login_at,
        )


class NewUser(ApiModel):
    email: Annotated[
        str,
        StringConstraints(
            strip_whitespace=True, max_length=200, pattern=r"^[^@\s]+@[^@\s]+\.[^@\s]+$"
        ),
    ]
    name: Annotated[str, StringConstraints(strip_whitespace=True, min_length=1, max_length=100)]
    password: Annotated[str, StringConstraints(max_length=200)]


class UserChange(ApiModel):
    active: bool | None = None
    password: Annotated[str, StringConstraints(max_length=200)] | None = None


class OwnPassword(ApiModel):
    current: Annotated[str, StringConstraints(max_length=200)]
    password: Annotated[str, StringConstraints(max_length=200)]


class FieldError(ApiModel):
    field: str
    message: str


class ErrorResponse(ApiModel):
    errors: list[FieldError]


class RegistryModel(BaseModel):
    """Institution Registry responses use snake_case keys, as its API is specified."""

    model_config = ConfigDict(extra="forbid")


class InstitutionView(RegistryModel):
    fip_id: str
    name: str
    status: InstitutionStatus
    category: InstitutionCategory
    is_test: bool
    parser_available: bool
    fi_types: list[str]
    identifiers: list[IdentifierType]  # empty when none are known

    @classmethod
    def of(cls, institution: Institution) -> Self:
        return cls(**_institution_fields(institution))


class InstitutionDetail(InstitutionView):
    raw_fi_types: list[str]
    created_at: datetime
    updated_at: datetime

    @classmethod
    def of(cls, institution: Institution) -> Self:
        return cls(
            **_institution_fields(institution),
            raw_fi_types=[row.raw_value for row in institution.fi_types],
            created_at=institution.created_at,
            updated_at=institution.updated_at,
        )


def _institution_fields(institution: Institution) -> dict[str, Any]:
    known = {row.identifier for row in institution.identifiers}
    return {
        "fip_id": institution.fip_id,
        "name": institution.name,
        "status": institution.status,
        "category": institution.category,
        "is_test": institution.is_test,
        "parser_available": institution.parser_available,
        "fi_types": [row.fi_type for row in institution.fi_types],
        "identifiers": [identifier for identifier in IdentifierType if identifier in known],
    }


class InstitutionPage(RegistryModel):
    items: list[InstitutionView]
    total: int
    page: int
    page_size: int
    total_pages: int


class FacetCount(RegistryModel):
    value: str
    count: int


class InstitutionFacets(RegistryModel):
    total: int
    category: list[FacetCount]
    fi_type: list[FacetCount]
    identifier: list[FacetCount]
