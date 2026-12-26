from typing import Any

from fastapi.testclient import TestClient

URL = "/api/institutions"


def _get(client: TestClient, **params: Any) -> dict[str, Any]:
    response = client.get(URL, params=params)
    assert response.status_code == 200, response.text
    body: dict[str, Any] = response.json()
    return body


def _all(client: TestClient, **params: Any) -> list[dict[str, Any]]:
    items: list[dict[str, Any]] = _get(client, page_size=100, **params)["items"]
    more: list[dict[str, Any]] = _get(client, page_size=100, page=2, **params)["items"]
    return items + more


def test_response_shape_and_defaults(registry: TestClient) -> None:
    body = _get(registry)
    assert set(body) == {"items", "total", "page", "page_size", "total_pages"}
    assert (body["total"], body["page"], body["page_size"], body["total_pages"]) == (142, 1, 10, 15)
    assert len(body["items"]) == 10


def test_test_entries_are_hidden_by_default(registry: TestClient) -> None:
    hidden = _all(registry)
    assert len(hidden) == 142
    assert not any(item["is_test"] for item in hidden)


def test_test_entries_are_visible_with_the_toggle(registry: TestClient) -> None:
    shown = _all(registry, include_test=True)
    assert len(shown) == 144
    assert {item["fip_id"] for item in shown if item["is_test"]} == {
        "SBIGIFIP_UAT",
        "sahamati-ssp-test1",
    }


def test_search_matches_name_case_insensitively(registry: TestClient) -> None:
    ids = {item["fip_id"] for item in _all(registry, q="bAnK oF bArOdA")}
    assert ids == {"BARBFIP"}


def test_search_matches_fip_id_case_insensitively(registry: TestClient) -> None:
    # "barbfip" appears in the FIP ID only, never in the name.
    assert [item["name"] for item in _all(registry, q="barbfip")] == ["BANK OF BARODA"]


def test_search_is_a_partial_match_on_both_fields(registry: TestClient) -> None:
    items = _all(registry, q="hdfc")
    assert {"HDFC-FIP", "hegi-fip"} <= {item["fip_id"] for item in items}
    assert all("hdfc" in (item["name"] + item["fip_id"]).lower() for item in items)


def test_search_treats_wildcards_as_text(registry: TestClient) -> None:
    assert _get(registry, q="%")["total"] == 0
    assert _get(registry, q="zzz-no-such")["items"] == []


def test_category_filter(registry: TestClient) -> None:
    items = _all(registry, category="PENSION")
    assert len(items) == 3
    assert all(item["category"] == "PENSION" and "NPS" in item["fi_types"] for item in items)
    assert registry.get(URL, params={"category": "NOPE"}).status_code == 422


def test_fi_type_filter_accepts_either_spelling(registry: TestClient) -> None:
    underscore = _all(registry, fi_type="TERM_DEPOSIT")
    hyphen = _all(registry, fi_type="term-deposit")
    assert underscore == hyphen and len(underscore) > 40
    assert all("TERM_DEPOSIT" in item["fi_types"] for item in underscore)
    assert all(len(item["fi_types"]) == len(set(item["fi_types"])) for item in underscore)


def test_identifier_filter(registry: TestClient) -> None:
    items = _all(registry, identifier="DOB")
    assert len(items) == 42
    assert all("DOB" in item["identifiers"] for item in items)


def test_filters_combine_with_and(registry: TestClient) -> None:
    items = _all(registry, category="DEPOSITS", fi_type="RECURRING_DEPOSIT", identifier="PAN")
    assert items
    for item in items:
        assert item["category"] == "DEPOSITS"
        assert "RECURRING_DEPOSIT" in item["fi_types"] and "PAN" in item["identifiers"]
    narrowed = _all(
        registry, category="DEPOSITS", fi_type="RECURRING_DEPOSIT", identifier="PAN", q="baroda"
    )
    assert [item["fip_id"] for item in narrowed] == ["BARBFIP"]
    assert _get(registry, category="INSURANCE", fi_type="DEPOSIT")["total"] == 0


def test_parser_available_filter(registry: TestClient) -> None:
    assert [item["fip_id"] for item in _all(registry, parser_available=True)] == ["HDFC-FIP"]
    assert _get(registry, parser_available=False)["total"] == 141


def test_first_page(registry: TestClient) -> None:
    body = _get(registry, include_test=True)
    names = [item["name"].lower() for item in body["items"]]
    assert len(names) == 10 and names == sorted(names)


def test_last_page_has_four_rows(registry: TestClient) -> None:
    body = _get(registry, include_test=True, page=15)
    assert (body["total"], body["total_pages"], len(body["items"])) == (144, 15, 4)


def test_pages_do_not_overlap_and_cover_everything(registry: TestClient) -> None:
    seen = [
        item["fip_id"]
        for page in range(1, 16)
        for item in _get(registry, include_test=True, page=page)["items"]
    ]
    assert len(seen) == 144 and len(set(seen)) == 144


def test_page_out_of_range_is_empty_not_an_error(registry: TestClient) -> None:
    body = _get(registry, include_test=True, page=16)
    assert body["items"] == [] and body["total"] == 144 and body["total_pages"] == 15
    assert registry.get(URL, params={"page": 0}).status_code == 422
    assert registry.get(URL, params={"page_size": 0}).status_code == 422


def test_detail(registry: TestClient) -> None:
    body = registry.get(f"{URL}/IBFIP").json()
    assert body["name"] == "Indian Bank"
    assert body["fi_types"] == ["DEPOSIT", "RECURRING_DEPOSIT", "TERM_DEPOSIT"]
    assert body["raw_fi_types"] == ["DEPOSIT", "RECURRING_DEPOSIT", "TERM-DEPOSIT"]
    assert body["identifiers"] == ["MOBILE", "PAN", "DOB"]
    assert body["parser_available"] is False
    assert registry.get(f"{URL}/HDFC-FIP").json()["parser_available"] is True
    assert registry.get(f"{URL}/no-such-fip").status_code == 404


def test_missing_identifiers_are_an_empty_list_never_null(registry: TestClient) -> None:
    empty = [item for item in _all(registry, include_test=True) if not item["identifiers"]]
    assert len(empty) == 1 and empty[0]["identifiers"] == []
    assert "null" not in registry.get(f"{URL}/{empty[0]['fip_id']}").text.lower()


def test_facets(registry: TestClient) -> None:
    facets = registry.get(f"{URL}/facets").json()
    assert facets["total"] == 142
    assert sum(row["count"] for row in facets["category"]) == 142
    for row in facets["category"]:
        assert _get(registry, category=row["value"])["total"] == row["count"]
    for row in facets["fi_type"]:
        assert "-" not in row["value"]
        assert _get(registry, fi_type=row["value"])["total"] == row["count"]
    for row in facets["identifier"]:
        assert _get(registry, identifier=row["value"])["total"] == row["count"]
    with_test = registry.get(f"{URL}/facets", params={"include_test": True}).json()
    assert with_test["total"] == 144


def test_registry_is_read_only(registry: TestClient) -> None:
    for method in ("post", "put", "patch", "delete"):
        assert getattr(registry, method)(URL).status_code == 405
        assert getattr(registry, method)(f"{URL}/HDFC-FIP").status_code == 405
