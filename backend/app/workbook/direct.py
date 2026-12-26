"""From PDFs straight to the workbook, without a stored request. For checking many files."""

from dataclasses import dataclass
from pathlib import Path

import pdfplumber

from app.pipeline.analysis import build_report, merge_accounts
from app.pipeline.categorize import categorize
from app.pipeline.parsers.parser import parse_statement
from app.pipeline.pdf_inspection import made_by_other_software
from app.pipeline.statement import Account
from app.schemas import RequestConfig
from app.workbook.build import build_workbook
from app.workbook.score import estimate_score
from app.workbook.source import load_accounts


@dataclass
class Source:
    path: Path
    password: str = ""
    name: str = ""  # as the customer named the file; the workbook shows it


def read_accounts(sources: list[Source]) -> list[Account]:
    """The accounts of these files, merged and categorised as for an upload."""
    parsed = []
    for source in sources:
        result = parse_statement(source.path, source.password)
        with pdfplumber.open(source.path, password=source.password) as pdf:
            pages = len(pdf.pages)
        facts = {
            "name": source.name or source.path.name,
            "pages": pages,
            "suspiciousAuthor": made_by_other_software(source.path, source.password),
        }
        for account in result.accounts:
            account.files = [facts]
        parsed.append(result)
    accounts = merge_accounts(parsed)
    categorize(accounts, RequestConfig())
    return accounts


def workbook_of(accounts: list[Account]) -> bytes:
    data = build_report(accounts, [], 0)
    shown = load_accounts(data)
    return build_workbook(shown, data["output"]["analytics"]["consumer"], estimate_score(shown))
