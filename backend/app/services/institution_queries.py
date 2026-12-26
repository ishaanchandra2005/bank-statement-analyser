from dataclasses import dataclass

from sqlalchemy import ColumnElement, func, or_, select
from sqlalchemy.orm import Session, selectinload

from app.enums import IdentifierType, InstitutionCategory
from app.models import Institution, InstitutionFiType, InstitutionIdentifier
from app.services.institution_seed import normalize_fi_type


@dataclass(frozen=True)
class InstitutionFilters:
    q: str | None = None
    category: InstitutionCategory | None = None
    fi_type: str | None = None
    identifier: IdentifierType | None = None
    parser_available: bool | None = None
    include_test: bool = False


def find_institutions(
    session: Session, filters: InstitutionFilters, page: int, page_size: int
) -> tuple[list[Institution], int]:
    conditions = _conditions(filters)
    total = session.scalar(select(func.count(Institution.id)).where(*conditions)) or 0
    rows = session.scalars(
        select(Institution)
        .where(*conditions)
        .options(selectinload(Institution.fi_types), selectinload(Institution.identifiers))
        .order_by(func.lower(Institution.name), Institution.fip_id)
        .offset((page - 1) * page_size)
        .limit(page_size)
    )
    return list(rows), total


def _conditions(filters: InstitutionFilters) -> list[ColumnElement[bool]]:
    conditions: list[ColumnElement[bool]] = []
    if not filters.include_test:
        conditions.append(Institution.is_test.is_(False))
    if filters.q and (text := filters.q.strip()):
        conditions.append(
            or_(
                Institution.name.icontains(text, autoescape=True),
                Institution.fip_id.icontains(text, autoescape=True),
            )
        )
    if filters.category:
        conditions.append(Institution.category == filters.category)
    if filters.fi_type and filters.fi_type.strip():
        fi_type = normalize_fi_type(filters.fi_type)
        conditions.append(Institution.fi_types.any(InstitutionFiType.fi_type == fi_type))
    if filters.identifier:
        wanted = InstitutionIdentifier.identifier == filters.identifier
        conditions.append(Institution.identifiers.any(wanted))
    if filters.parser_available is not None:
        conditions.append(Institution.parser_available.is_(filters.parser_available))
    return conditions


def get_institution(session: Session, fip_id: str) -> Institution | None:
    return session.scalar(select(Institution).where(Institution.fip_id == fip_id))


@dataclass(frozen=True)
class Facets:
    total: int
    category: list[tuple[str, int]]
    fi_type: list[tuple[str, int]]
    identifier: list[tuple[str, int]]


def count_facets(session: Session, include_test: bool) -> Facets:
    """Counts over the whole registry (test entries only on request), for the filter chips."""
    visible = [] if include_test else [Institution.is_test.is_(False)]
    total = session.scalar(select(func.count(Institution.id)).where(*visible)) or 0
    by_category = select(Institution.category, func.count()).where(*visible)
    by_fi_type = select(InstitutionFiType.fi_type, func.count()).join(Institution).where(*visible)
    by_identifier = (
        select(InstitutionIdentifier.identifier, func.count()).join(Institution).where(*visible)
    )
    return Facets(
        total=total,
        category=_counts(session, by_category.group_by(Institution.category)),
        fi_type=_counts(session, by_fi_type.group_by(InstitutionFiType.fi_type)),
        identifier=_counts(session, by_identifier.group_by(InstitutionIdentifier.identifier)),
    )


def _counts(session: Session, statement: object) -> list[tuple[str, int]]:
    rows = [(str(value), int(count)) for value, count in session.execute(statement)]  # type: ignore[call-overload]
    return sorted(rows, key=lambda row: (-row[1], row[0]))
