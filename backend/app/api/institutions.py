"""Institution Registry: a read-only directory, so there are only GET routes."""

from typing import Annotated

from fastapi import APIRouter, HTTPException, Query

from app.api.deps import SessionDep
from app.enums import IdentifierType, InstitutionCategory
from app.schemas import (
    FacetCount,
    InstitutionDetail,
    InstitutionFacets,
    InstitutionPage,
    InstitutionView,
)
from app.services.institution_queries import (
    InstitutionFilters,
    count_facets,
    find_institutions,
    get_institution,
)

router = APIRouter(prefix="/api/institutions", tags=["institutions"])


@router.get("")
def list_institutions(
    session: SessionDep,
    q: Annotated[str | None, Query(max_length=100)] = None,
    category: InstitutionCategory | None = None,
    fi_type: Annotated[str | None, Query(max_length=40)] = None,
    identifier: IdentifierType | None = None,
    parser_available: bool | None = None,
    include_test: bool = False,
    page: Annotated[int, Query(ge=1, le=1_000_000)] = 1,
    page_size: Annotated[int, Query(ge=1, le=100)] = 10,
) -> InstitutionPage:
    filters = InstitutionFilters(q, category, fi_type, identifier, parser_available, include_test)
    rows, total = find_institutions(session, filters, page, page_size)
    return InstitutionPage(
        items=[InstitutionView.of(row) for row in rows],
        total=total,
        page=page,
        page_size=page_size,
        total_pages=-(-total // page_size),
    )


@router.get("/facets")
def institution_facets(session: SessionDep, include_test: bool = False) -> InstitutionFacets:
    facets = count_facets(session, include_test)
    return InstitutionFacets(
        total=facets.total,
        category=_facet_counts(facets.category),
        fi_type=_facet_counts(facets.fi_type),
        identifier=_facet_counts(facets.identifier),
    )


# A path, not a plain segment: FIP IDs are free text and may contain "/".
@router.get("/{fip_id:path}")
def institution_detail(fip_id: str, session: SessionDep) -> InstitutionDetail:
    institution = get_institution(session, fip_id)
    if institution is None:
        raise HTTPException(404, "Institution not found.")
    return InstitutionDetail.of(institution)


def _facet_counts(rows: list[tuple[str, int]]) -> list[FacetCount]:
    return [FacetCount(value=value, count=count) for value, count in rows]
