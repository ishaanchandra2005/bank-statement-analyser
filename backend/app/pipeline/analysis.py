"""Analysis stage: read the statements, then build and store the report."""

from calendar import monthrange
from collections import Counter
from datetime import date, datetime
from typing import Any
from uuid import uuid4

from app.enums import ErrorReason, FileStatus, SubStatus
from app.models import AnalysisRequest, Report, StatementFile
from app.pipeline.analytics import build_analytics, rupees
from app.pipeline.categorize import categorize
from app.pipeline.errors import StageFailed
from app.pipeline.narration import LOAN_DISBURSAL, additional_information, party_name
from app.pipeline.parsers.parser import parse_statement
from app.pipeline.passwords import password_for
from app.pipeline.pdf_inspection import made_by_other_software
from app.pipeline.statement import Account, MissingCounts, ParsedFile, Txn
from app.schemas import RequestConfig
from app.services.masking import mask_number
from app.settings import Settings

UNSUPPORTED = (
    "No transaction table was recognised in this file. It may not be a bank statement, "
    "or its layout is not supported yet."
)


def analyze_statements(request: AnalysisRequest, settings: Settings) -> None:
    config = RequestConfig.model_validate(request.config)
    files = [file for file in request.files if file.response_status is FileStatus.PASSED]
    parsed = [_extract(file, settings) for file in files]
    if any(file.response_status is FileStatus.FAILED for file in files):
        raise StageFailed(SubStatus.VALIDATION_FAILED)
    for file, result in zip(files, parsed, strict=True):
        for account in result.accounts:
            account.files = [_file_facts(file, settings)]
    accounts = merge_accounts(parsed)
    warnings = _check_recency(files, accounts, config, datetime.now(settings.tz).date())
    proposed = categorize(accounts, config)
    data = build_report(accounts, warnings, proposed)
    if request.report:
        request.report.data = data
    else:
        request.report = Report(data=data)


def _extract(file: StatementFile, settings: Settings) -> ParsedFile:
    parsed = parse_statement(
        settings.upload_dir / file.stored_path, password_for(file.original_name, settings.data_dir)
    )
    _record_missing(file, parsed.missing)
    if not parsed.accounts:
        _fail(file, ErrorReason.STATEMENT_UNSUPPORTED, UNSUPPORTED)
        return parsed
    warnings = []
    total = sum(len(account.txns) for account in parsed.accounts)
    if parsed.mismatches:
        warnings.append(
            f"The running balance does not add up on {parsed.mismatches} of {total} transactions. "
            "Rows may be missing, misread or altered."
        )
    if dropped := parsed.missing.amount + parsed.missing.type + parsed.missing.start_date:
        warnings.append(
            f"{dropped} rows were left out because a date, amount or type was unreadable."
        )
    if parsed.facts.uncertain_dates:
        warnings.append(
            f"{parsed.facts.uncertain_dates} transactions have no date printed and stand between "
            "two different days. They are given the earlier day; their amounts are checked."
        )
    if any(account.profile.bank == "UNKNOWN BANK" for account in parsed.accounts):
        warnings.append("The bank name could not be detected.")
    file.warnings = [*file.warnings, *warnings]
    return parsed


def _file_facts(file: StatementFile, settings: Settings) -> dict[str, Any]:
    return {
        "name": file.original_name,
        "pages": file.page_count,
        "suspiciousAuthor": made_by_other_software(
            settings.upload_dir / file.stored_path,
            password_for(file.original_name, settings.data_dir),
        ),
    }


def _record_missing(file: StatementFile, missing: MissingCounts) -> None:
    file.missing_type = missing.type
    file.missing_start_date = missing.start_date
    file.missing_value_date = missing.value_date
    file.missing_transaction_timestamp = missing.timestamp
    file.missing_amount = missing.amount
    file.missing_balance = missing.balance


def _fail(file: StatementFile, reason: ErrorReason, summary: str) -> None:
    file.response_status = FileStatus.FAILED
    file.error_reason = reason
    file.error_summary = summary


def merge_accounts(files: list[ParsedFile]) -> list[Account]:
    """Join files of the same account, counting transactions in overlapping periods once."""
    merged: dict[str, Account] = {}
    for index, file in enumerate(files):
        for account in file.accounts:
            number = account.profile.account_number
            key = f"{account.profile.bank}:{number}" if number else f"file-{index}"
            if key not in merged:
                merged[key] = account
                continue
            _merge(merged[key], account)
    accounts = list(merged.values())
    used: Counter[str] = Counter()
    for account in accounts:
        account.txns.sort(key=lambda txn: txn.booking_date)
        _assign_ids(account, used)
    return accounts


def _merge(target: Account, extra: Account) -> None:
    def key(txn: Txn) -> tuple[date, int, int | None, str]:
        return txn.booking_date, txn.amount, txn.balance, txn.description

    target.files = [*target.files, *extra.files]
    known = {key(txn) for txn in target.txns}
    period, other = (target.start, target.end), (extra.start, extra.end)
    new = [txn for txn in extra.txns if key(txn) not in known]
    first, second = (new, target.txns) if other[0] < period[0] else (target.txns, new)
    target.txns = [*first, *second]
    target.profile.period = min(period[0], other[0]), max(period[1], other[1])


def _assign_ids(account: Account, used: Counter[str]) -> None:
    number = mask_number(account.profile.account_number) or "UNKNOWN"
    profile = account.profile
    kind = profile.account_type if profile.aggregator else profile.holder
    account.account_id = f"{number}-{kind or 'individual'}"
    used[account.account_id] += 1
    if used[account.account_id] > 1:
        account.account_id += f"-{used[account.account_id]}"
    for txn in account.txns:
        txn.txn_id = str(uuid4())


def _months_before(day: date, months: int) -> date:
    index = day.year * 12 + day.month - 1 - months
    year, month = index // 12, index % 12 + 1
    return date(year, month, min(day.day, monthrange(year, month)[1]))


def _check_recency(
    files: list[StatementFile], accounts: list[Account], config: RequestConfig, today: date
) -> list[str]:
    if not (months := config.recent_transaction_months):
        return []
    cutoff = _months_before(today, months)
    if not any(cutoff <= t.booking_date <= today for a in accounts for t in a.txns):
        for file in files:
            _fail(
                file,
                ErrorReason.NO_RECENT_TRANSACTIONS,
                f"There is no transaction in the past {months} months. Ask for a newer statement.",
            )
        raise StageFailed(SubStatus.VALIDATION_FAILED)
    start = min(account.start for account in accounts)
    if start > cutoff:
        return [
            f"The statements start on {start.isoformat()}, so they do not cover the full "
            f"{months} months being checked."
        ]
    return []


def build_report(accounts: list[Account], warnings: list[str], proposed: int) -> dict[str, Any]:
    txns = [txn for account in accounts for txn in account.txns]
    generic = sum(not txn.matched for txn in txns)
    analytics = build_analytics(accounts)
    analytics["customerProfile"] = [_profile(account) for account in accounts]
    return {
        "output": {
            "analytics": {"consumer": analytics},
            "categorizedTransactions": [
                {
                    "accountId": account.account_id,
                    "transactions": [_transaction(txn) for txn in account.txns],
                }
                for account in accounts
            ],
        },
        # Only for the Excel file. The page and the JSON show masked numbers.
        "private": {
            "accounts": [
                {"number": account.profile.account_number, "files": account.files}
                for account in accounts
            ]
        },
        "quality": {
            "warnings": warnings,
            "genericShare": round(generic / len(txns), 4),
            "proposedInstalments": proposed,
            "loanDisbursals": rupees(
                sum(t.amount for t in txns if t.amount > 0 and t.category == LOAN_DISBURSAL)
            ),
            "totalCredits": rupees(sum(t.amount for t in txns if t.amount > 0)),
            "totalDebits": rupees(-sum(t.amount for t in txns if t.amount < 0)),
        },
    }


def _profile(account: Account) -> dict[str, str]:
    profile = account.profile
    printed = "-".join(filter(None, [profile.account_type, profile.facility]))
    return {
        "accountId": mask_number(profile.account_number) or "UNKNOWN",
        "bank": profile.bank,
        "address": profile.address,
        "dob": profile.dob,
        "accountType": printed if profile.aggregator else profile.holder,
        "name": profile.name,
        "mobile": profile.mobile,
        "accountOpeningDate": profile.opening_date,
        "pan": profile.pan,
        "ifsc": profile.ifsc,
        "email": profile.email,
    }


def _transaction(txn: Txn) -> dict[str, Any]:
    # CRIF puts the other party in creditorName for money in and debtorName for money out.
    other = party_name(txn.description, txn.counterparty)
    result: dict[str, Any] = {
        "transactionId": txn.txn_id,
        "status": "booked",
        "bookingDate": txn.booking_date.isoformat(),
        "valueDate": (txn.value_date or txn.booking_date).isoformat(),
        "amount": rupees(txn.amount),
        "currency": "INR",
        "description": txn.description,
        "category": txn.category,
        "debtorName": "" if txn.amount > 0 else other,
        "creditorName": other if txn.amount > 0 else "",
        "additionalInformation": additional_information(txn.description, txn.category),
    }
    if txn.balance is not None:
        result["balance"] = {"amount": rupees(txn.balance), "currency": "INR"}
    return result
