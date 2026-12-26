from pathlib import Path

from sqlalchemy import func, select
from sqlalchemy.orm import Session

from app.enums import IdentifierType, InstitutionCategory
from app.models import Institution, InstitutionFiType, InstitutionIdentifier
from app.services.institution_seed import (
    derive_category,
    is_test_entry,
    parse_fi_types,
    read_registry,
    seed_institutions,
    split_cell,
    supported_fip_ids,
)
from app.settings import Settings


def _count(session: Session, model: type) -> int:
    return session.scalar(select(func.count()).select_from(model)) or 0


def test_seed_loads_exactly_144_institutions(session: Session, settings: Settings) -> None:
    result = seed_institutions(session, read_registry(settings.registry_csv), set())
    assert (result.created, result.updated, result.unchanged) == (144, 0, 0)
    assert _count(session, Institution) == 144


def test_seed_is_safe_to_run_twice(session: Session, settings: Settings) -> None:
    rows = read_registry(settings.registry_csv)
    seed_institutions(session, rows, set())
    before = (_count(session, InstitutionFiType), _count(session, InstitutionIdentifier))
    stamps = dict(session.execute(select(Institution.fip_id, Institution.updated_at)).all())

    result = seed_institutions(session, rows, set())

    assert (result.created, result.updated, result.unchanged) == (0, 0, 144)
    assert _count(session, Institution) == 144
    assert (_count(session, InstitutionFiType), _count(session, InstitutionIdentifier)) == before
    session.expire_all()
    assert dict(session.execute(select(Institution.fip_id, Institution.updated_at)).all()) == stamps


def test_seed_updates_a_changed_row(session: Session, settings: Settings) -> None:
    rows = read_registry(settings.registry_csv)
    seed_institutions(session, rows, set())
    result = seed_institutions(session, rows, {"HDFC-FIP"})
    assert (result.created, result.updated, result.unchanged) == (0, 1, 143)
    hdfc = session.scalar(select(Institution).where(Institution.fip_id == "HDFC-FIP"))
    assert hdfc is not None and hdfc.parser_available


def test_term_deposit_is_normalized_and_deduplicated() -> None:
    cell = "DEPOSIT, RECURRING_DEPOSIT, TERM-DEPOSIT, TERM_DEPOSIT"
    assert parse_fi_types(cell) == {
        "DEPOSIT": "DEPOSIT",
        "RECURRING_DEPOSIT": "RECURRING_DEPOSIT",
        "TERM_DEPOSIT": "TERM-DEPOSIT",  # the original text is kept
    }


def test_no_hyphenated_fi_type_is_stored(session: Session, settings: Settings) -> None:
    seed_institutions(session, read_registry(settings.registry_csv), set())
    assert _count(session, InstitutionFiType) > 0
    hyphenated = select(func.count()).where(InstitutionFiType.fi_type.contains("-"))
    assert session.scalar(hyphenated) == 0
    indian_bank = session.scalar(select(Institution).where(Institution.fip_id == "IBFIP"))
    assert indian_bank is not None
    assert [row.fi_type for row in indian_bank.fi_types] == [
        "DEPOSIT",
        "RECURRING_DEPOSIT",
        "TERM_DEPOSIT",
    ]
    axis = session.scalar(select(Institution).where(Institution.fip_id == "AXIS001"))
    assert axis is not None
    assert {row.fi_type: row.raw_value for row in axis.fi_types}["TERM_DEPOSIT"] == "TERM-DEPOSIT"


def test_empty_identifier_cell_stores_no_rows() -> None:
    assert split_cell("") == []
    assert split_cell(None) == []
    assert split_cell("null") == []
    assert split_cell(" MOBILE , PAN ") == ["MOBILE", "PAN"]


def test_registry_has_an_institution_without_identifiers(
    session: Session, settings: Settings
) -> None:
    seed_institutions(session, read_registry(settings.registry_csv), set())
    without = select(func.count(Institution.id)).where(~Institution.identifiers.any())
    assert session.scalar(without) == 1
    assert {row for (row,) in session.execute(select(InstitutionIdentifier.identifier))} == set(
        IdentifierType
    )


def test_category_is_derived_from_fi_types() -> None:
    assert derive_category({"DEPOSIT", "TERM_DEPOSIT"}) is InstitutionCategory.DEPOSITS
    assert derive_category({"LIFE_INSURANCE"}) is InstitutionCategory.INSURANCE
    assert derive_category({"EQUITIES", "ETF", "SIP"}) is InstitutionCategory.INVESTMENTS
    assert derive_category({"NPS"}) is InstitutionCategory.PENSION
    assert derive_category({"GSTR1_3B"}) is InstitutionCategory.TAX
    assert derive_category({"SOMETHING_NEW"}) is InstitutionCategory.OTHER
    assert derive_category(set()) is InstitutionCategory.OTHER


def test_category_follows_the_majority_then_the_listed_order() -> None:
    assert derive_category({"DEPOSIT", "EQUITIES", "ETF"}) is InstitutionCategory.INVESTMENTS
    assert derive_category({"DEPOSIT", "NPS"}) is InstitutionCategory.DEPOSITS


def test_test_entries_are_detected_in_id_or_name() -> None:
    assert is_test_entry("SBIGIFIP_UAT", "SBI GENERAL INSURANCE")
    assert is_test_entry("sahamati-ssp-test1", "Sahamati Org")
    assert is_test_entry("X-FIP", "Some Test Bank")
    assert not is_test_entry("HDFC-FIP", "HDFC Bank")


def test_parser_needs_both_the_mapping_and_a_registered_parser(tmp_path: Path) -> None:
    config = tmp_path / "parsers.toml"
    config.write_text('[parsers]\nsbi = "sbi-fip"\nhdfc = "HDFC-FIP"\n')
    assert supported_fip_ids(config, frozenset()) == set()
    assert supported_fip_ids(config, frozenset({"hdfc", "unmapped"})) == {"HDFC-FIP"}


def test_parser_config_points_at_real_institutions(settings: Settings) -> None:
    fip_ids = {row.fip_id for row in read_registry(settings.registry_csv)}
    mapped = supported_fip_ids(settings.parser_config, frozenset({"sbi", "hdfc", "icici"}))
    assert len(mapped) == 3 and mapped <= fip_ids
