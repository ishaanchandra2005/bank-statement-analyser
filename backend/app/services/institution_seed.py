"""Load the FIP registry CSV into the institution tables. Safe to run repeatedly."""

import csv
import re
import tomllib
from collections import Counter
from dataclasses import dataclass
from pathlib import Path

from sqlalchemy import select
from sqlalchemy.orm import Session

from app.enums import IdentifierType, InstitutionCategory, InstitutionStatus
from app.models import Institution, InstitutionFiType, InstitutionIdentifier
from app.pipeline.parsers import REGISTERED_PARSERS

# Order matters: it breaks ties when an institution spans several categories.
CATEGORY_FI_TYPES: dict[InstitutionCategory, frozenset[str]] = {
    InstitutionCategory.DEPOSITS: frozenset({"DEPOSIT", "TERM_DEPOSIT", "RECURRING_DEPOSIT"}),
    InstitutionCategory.INSURANCE: frozenset(
        {"INSURANCE_POLICIES", "LIFE_INSURANCE", "GENERAL_INSURANCE"}
    ),
    InstitutionCategory.INVESTMENTS: frozenset(
        {"EQUITIES", "MUTUAL_FUNDS", "SIP", "ETF", "IDR", "REIT", "INVIT", "AIF", "CIS"}
        | {"GOVT_SECURITIES"}
    ),
    InstitutionCategory.PENSION: frozenset({"NPS"}),
    InstitutionCategory.TAX: frozenset({"GSTR1_3B"}),
}
TEST_MARKER = re.compile(r"test|uat", re.IGNORECASE)


@dataclass(frozen=True)
class SeedRow:
    fip_id: str
    name: str
    status: InstitutionStatus
    fi_types: dict[str, str]  # normalized type -> text as first written
    identifiers: frozenset[IdentifierType]


@dataclass(frozen=True)
class SeedResult:
    created: int = 0
    updated: int = 0
    unchanged: int = 0

    @property
    def total(self) -> int:
        return self.created + self.updated + self.unchanged


def normalize_fi_type(raw: str) -> str:
    return raw.strip().upper().replace("-", "_")


def split_cell(cell: str | None) -> list[str]:
    """Split a comma-separated cell. An empty cell, or the word "null", means none."""
    parts = [part.strip() for part in (cell or "").split(",")]
    return [part for part in parts if part and part.lower() != "null"]


def parse_fi_types(cell: str | None) -> dict[str, str]:
    fi_types: dict[str, str] = {}
    for raw in split_cell(cell):
        fi_types.setdefault(normalize_fi_type(raw), raw)
    return fi_types


def derive_category(fi_types: set[str] | frozenset[str]) -> InstitutionCategory:
    """The category holding most of the FI types; the earlier category wins a tie."""
    counts = {category: len(fi_types & members) for category, members in CATEGORY_FI_TYPES.items()}
    best = max(counts, key=lambda category: counts[category])
    return best if counts[best] else InstitutionCategory.OTHER


def is_test_entry(fip_id: str, name: str) -> bool:
    return bool(TEST_MARKER.search(fip_id) or TEST_MARKER.search(name))


def read_registry(path: Path) -> list[SeedRow]:
    with path.open(newline="", encoding="utf-8-sig") as handle:
        rows = [_seed_row(row) for row in csv.DictReader(handle)]
    duplicates = [fip_id for fip_id, n in Counter(row.fip_id for row in rows).items() if n > 1]
    if duplicates:
        raise ValueError(f"fip_id appears more than once: {', '.join(sorted(duplicates))}")
    return rows


def _seed_row(row: dict[str, str]) -> SeedRow:
    fip_id = row["fip_id"].strip()
    if not fip_id:
        raise ValueError("a row has no fip_id")
    return SeedRow(
        fip_id=fip_id,
        name=row["fip_name"].strip(),
        status=InstitutionStatus(row["status"].strip().upper()),
        fi_types=parse_fi_types(row["fi_account_types"]),
        identifiers=frozenset(
            IdentifierType(text.upper()) for text in split_cell(row["identifiers"])
        ),
    )


def supported_fip_ids(parser_config: Path, registered: frozenset[str] | None = None) -> set[str]:
    """FIP IDs whose parser is both mapped in the config file and actually registered."""
    registered = REGISTERED_PARSERS if registered is None else registered
    with parser_config.open("rb") as handle:
        mapping: dict[str, str] = tomllib.load(handle).get("parsers", {})
    return {fip_id for parser, fip_id in mapping.items() if parser in registered}


def seed_institutions(session: Session, rows: list[SeedRow], supported: set[str]) -> SeedResult:
    existing = {row.fip_id: row for row in session.scalars(select(Institution))}
    counts: Counter[str] = Counter()
    for row in rows:
        institution = existing.get(row.fip_id)
        if institution is None:
            institution = Institution(fip_id=row.fip_id)
            session.add(institution)
            counts["created"] += 1
        elif _matches(institution, row, row.fip_id in supported):
            counts["unchanged"] += 1
            continue
        else:
            counts["updated"] += 1
        _apply(session, institution, row, row.fip_id in supported)
    session.commit()
    return SeedResult(counts["created"], counts["updated"], counts["unchanged"])


def _matches(institution: Institution, row: SeedRow, supported: bool) -> bool:
    return (
        institution.name == row.name
        and institution.status == row.status
        and institution.category == derive_category(frozenset(row.fi_types))
        and institution.is_test == is_test_entry(row.fip_id, row.name)
        and institution.parser_available == supported
        and {item.fi_type: item.raw_value for item in institution.fi_types} == row.fi_types
        and {item.identifier for item in institution.identifiers} == row.identifiers
    )


def _apply(session: Session, institution: Institution, row: SeedRow, supported: bool) -> None:
    institution.name = row.name
    institution.status = row.status
    institution.category = derive_category(frozenset(row.fi_types))
    institution.is_test = is_test_entry(row.fip_id, row.name)
    institution.parser_available = supported
    if {item.fi_type: item.raw_value for item in institution.fi_types} != row.fi_types:
        institution.fi_types.clear()
        session.flush()
        institution.fi_types = [
            InstitutionFiType(fi_type=fi_type, raw_value=raw)
            for fi_type, raw in sorted(row.fi_types.items())
        ]
    if {item.identifier for item in institution.identifiers} != row.identifiers:
        institution.identifiers.clear()
        session.flush()
        institution.identifiers = [
            InstitutionIdentifier(identifier=identifier)
            for identifier in IdentifierType
            if identifier in row.identifiers
        ]
