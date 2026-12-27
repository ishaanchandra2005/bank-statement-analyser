from enum import StrEnum


class Role(StrEnum):
    SUPER_ADMIN = "SUPER_ADMIN"  # exactly one: also adds Admins and sets their passwords
    ADMIN = "ADMIN"


class RequestStatus(StrEnum):
    QUEUED = "QUEUED"
    INITIATED = "INITIATED"
    COMPLETED = "COMPLETED"
    ERRORED = "ERRORED"


class SubStatus(StrEnum):
    VALIDATION_FAILED = "VALIDATION_FAILED"
    ANALYTICS_ERROR = "ANALYTICS_ERROR"


class FileStatus(StrEnum):
    PENDING = "PENDING"
    PASSED = "PASSED"
    SKIPPED = "SKIPPED"  # left out of the analysis, but did not fail the request
    FAILED = "FAILED"


class ErrorReason(StrEnum):
    SCANNED_PDF = "SCANNED_PDF"
    PASSWORD_PROTECTED = "PASSWORD_PROTECTED"
    UNREADABLE_PDF = "UNREADABLE_PDF"
    EMPTY_PDF = "EMPTY_PDF"
    STATEMENT_UNSUPPORTED = "STATEMENT_UNSUPPORTED"
    NO_RECENT_TRANSACTIONS = "NO_RECENT_TRANSACTIONS"
    INTERNAL_ERROR = "INTERNAL_ERROR"


class ScanPolicy(StrEnum):
    REJECT_IF_ANY = "REJECT_IF_ANY"
    REJECT_IF_ALL = "REJECT_IF_ALL"


class JobStatus(StrEnum):
    PENDING = "PENDING"
    RUNNING = "RUNNING"
    DONE = "DONE"
    FAILED = "FAILED"


class DocumentType(StrEnum):
    BANK_STATEMENT = "BANK_STATEMENT"


class InstitutionStatus(StrEnum):
    ACTIVE = "ACTIVE"
    INACTIVE = "INACTIVE"


class InstitutionCategory(StrEnum):
    DEPOSITS = "DEPOSITS"
    INSURANCE = "INSURANCE"
    INVESTMENTS = "INVESTMENTS"
    PENSION = "PENSION"
    TAX = "TAX"
    OTHER = "OTHER"  # none of its FI types belongs to a known category


class IdentifierType(StrEnum):
    MOBILE = "MOBILE"
    PAN = "PAN"
    DOB = "DOB"
