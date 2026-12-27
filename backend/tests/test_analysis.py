import json
from datetime import date, timedelta
from pathlib import Path
from typing import Any

import numpy as np
import pytest
from fastapi.testclient import TestClient

from app.pipeline.analytics import _overdraft, build_analytics
from app.pipeline.categorize import categorize, category_of, is_periodic, load_rules
from app.pipeline.category_model import SLOTS, CategoryModel, Row, allowed
from app.pipeline.narration import (
    additional_information,
    counterparty,
    mode_label,
    party_name,
    payment_mode,
)
from app.pipeline.parsers.parser import parse_statement
from app.pipeline.statement import Account, Profile, Txn
from app.schemas import RequestConfig
from app.settings import BACKEND_DIR
from scripts.generate_statements import LAYOUTS, make_entries, make_statement


def _account(*rows: tuple[date, str, int], opening: int = 0, number: str = "") -> Account:
    txns, balance = [], opening
    for day, text, rupees in rows:
        balance += rupees * 100
        txns.append(Txn(day, day, text, rupees * 100, balance))
    return Account(Profile(bank="TEST", account_number=number), txns, account_id=number or "A")


@pytest.mark.parametrize(
    ("text", "amount", "code"),
    [
        ("NEFT CR-ACME-SALARY-1", 1, "RE_05"),
        ("UPI/DR/1/SWIGGY/X", -1, "FD_02"),
        ("ATM WDL CITY", -1, "OO_01"),
        ("ACH D- DEMO FINANCE LTD-EMI-1", -1, "LO_03"),
        ("DEMO LOAN DISBURSEMENT", 1, "LO_05"),
        ("ACH RETURN CHARGES", -1, "TF_01"),
        ("AIRTEL PREPAID RECHARGE", -1, "BL_02"),
        ("00458812", -1, "ZZ_99"),
        ("00458812", 1, "ZZ_98"),
    ],
)
def test_category_rules(text: str, amount: int, code: str) -> None:
    assert category_of(text, amount) == code


def test_every_rule_uses_a_known_code() -> None:
    known = json.loads((BACKEND_DIR / "config" / "category_codes.json").read_text())
    assert {code for code, _direction, _pattern in load_rules().rules} <= set(known)


def test_mode_and_counterparty() -> None:
    assert payment_mode("UPI/DR/1/RAVI STORES/X") == "UPI"
    assert payment_mode("ACH D- DEMO") == "MANDATE"
    assert payment_mode("00458812") == "OTHER"
    assert counterparty("WDL TFR UPI/DR/612105/RAVI STORES/YESB/ravi@x") == "RAVI STORES"
    assert counterparty("NEFT CR-TEST0000001-ACME WIDGETS LTD-SALARY") == "ACME WIDGETS LTD"
    assert counterparty("00458812") == ""


@pytest.mark.parametrize("gap", [7, 30])
def test_number_only_debit_that_repeats_is_proposed_as_an_instalment(gap: int) -> None:
    start = date(2026, 1, 5)
    rows = [(start + timedelta(days=gap * n), f"0045881{n}", -1200) for n in range(4)]
    account = _account(*rows, (date(2026, 1, 9), "99", -50), opening=10**7)
    assert categorize([account], RequestConfig()) == 4
    assert [txn.category for txn in account.txns] == ["LO_03"] * 4 + ["ZZ_99"]


def test_irregular_equal_debits_are_not_instalments() -> None:
    days = [date(2026, 1, 1), date(2026, 1, 3), date(2026, 3, 20), date(2026, 3, 22)]
    assert not is_periodic(days)
    account = _account(*[(day, "123", -10) for day in days])
    assert categorize([account], RequestConfig()) == 0


def test_summary_metrics() -> None:
    account = _account(
        (date(2026, 1, 1), "SALARY", 1000),
        (date(2026, 1, 11), "ATM WDL", -400),
        (date(2026, 1, 31), "LOAN DISBURSEMENT", 5000),
        (date(2026, 2, 1), "SALARY", 1000),
        (date(2026, 2, 28), "UPI/DR/1/RAVI STORES/X", -1600),
        opening=100000,
    )
    account.profile.aggregator = True
    categorize([account], RequestConfig())
    data = build_analytics([account])
    period = data["cashFlow"]["periodAnalysis"]
    # As in CRIF's output, a loan counts as income and expenses are negative.
    assert period["incomeAmount"]["total"] == 7000
    assert period["incomeAmount"]["average"] == 3500
    assert period["incomeAmount"]["consistency"] == 3535.53
    assert period["expensesAmount"]["total"] == -2000
    assert period["savingAmount"]["total"] == 5000
    assert period["incomeExpensesRatio"] == 3.5
    assert period["monthsWithNegativeSavingCount"] == 1
    february, january = data["cashFlow"]["monthlyAnalysis"]
    assert (january["savingAmount"], january["savingRatio"]) == (5600, 0.93)
    assert (february["savingAmount"], february["fullMonth"]) == (-600, True)
    assert january["balance"]["closingBalanceAmount"] == 6600
    assert february["balance"]["openingBalanceAmount"] == 6600
    # January: ten days at 2000, twenty at 1600, one at 6600
    assert january["balance"]["averageBalanceAmount"] == round((20000 + 32000 + 6600) / 31, 2)
    withdrawal = data["risk"]["cash"]["withdrawal"]
    assert (withdrawal["periodTotalTransactionsAmount"], withdrawal["expensesRatio"]) == (-400, 0.2)
    assert (withdrawal["incomeRatio"], withdrawal["regularity"]) == (0.06, 0.5)
    subject = data["base"]["subject"]
    assert subject["dataPeriod"]["daysCount"] == 59
    assert subject["dataPeriod"]["fullMonthCount"] == 2
    assert subject["kpi"]["balance"]["totalBalanceAmount"] == 6000
    assert data["cashFlow"]["insights"]["expensesRunwayMonths"] == 6


def test_related_entities_are_left_out_and_own_transfers_are_shown() -> None:
    config = RequestConfig.model_validate({"relatedEntities": [{"name": "Meena K"}]})
    first = _account(
        (date(2026, 1, 1), "SALARY", 1000),
        (date(2026, 1, 2), "UPI/CR/1/MEENA K/X", 300),
        (date(2026, 1, 3), "IMPS TO 9876543210", -200),
        number="1234567890",
    )
    second = _account((date(2026, 1, 3), "IMPS FROM 1234567890", 200), number="9876543210")
    categorize([first, second], config)
    flow = build_analytics([first, second])["cashFlow"]
    assert flow["periodAnalysis"]["incomeAmount"]["total"] == 1200
    assert flow["periodAnalysis"]["expensesAmount"]["total"] == -200
    assert flow["monthlyAnalysis"][0]["selfTransfers"] == {"income": 500, "expenses": -200}


def test_unidentified_transfers_follow_crif() -> None:
    account = _account(
        (date(2026, 1, 1), "UPI/600000000001/CR/MEENA K/TEST/meena@test/Paym", 5),
        (date(2026, 1, 2), "UPI/600000000002/DR/A B/TEST/ab@airtel/Paym", -1),
    )
    categorize([account], RequestConfig())
    first, second = account.txns
    assert (first.category, first.matched, second.category) == ("RE_17", False, "OO_03")
    assert second.counterparty == "A B"  # not the bank code that follows it
    assert party_name(second.description, second.counterparty) == "a b ab@airtel"
    assert party_name("UPI/DR/6000/A B/TEST/ab@x/Paym", "A B") == "a b ab@x"
    assert party_name("00458812", "") == "00458812"
    assert additional_information(first.description, "RE_17") == "IND_CE|UPI"
    assert additional_information(second.description, "OO_03") == "|UPI"
    assert additional_information("ACH D- DEMO", "ZZ_99") == "|ACH"


def test_forecast_continues_the_trend_of_full_months() -> None:
    rows = [(date(2026, month, 1), "SALARY", 1000 * month) for month in (1, 2, 3, 4)]
    account = _account(*rows, (date(2026, 4, 30), "SALARY", 0), (date(2026, 5, 2), "SALARY", 9))
    categorize([account], RequestConfig())
    forecast = build_analytics([account])["cashFlow"]["insights"]["forecast"]
    assert [item["month"] for item in forecast] == ["2026-06", "2026-07", "2026-08"]
    assert [item["incomeExpectedAmount"] for item in forecast] == [6000, 7000, 8000]


def _submit(client: TestClient, pdf: bytes, config: dict[str, Any] | None = None) -> dict[str, Any]:
    response = client.post(
        "/api/requests",
        data={"trackingId": "T", "config": json.dumps(config or {})},
        files=[("files", ("a.pdf", pdf, "application/pdf"))],
    )
    body: dict[str, Any] = client.get(f"/api/requests/{response.json()['runId']}").json()
    return body


def test_upload_to_json(client: TestClient) -> None:
    entries = make_entries()
    body = _submit(client, make_statement("sbi", entries))
    assert body["status"] == "COMPLETED"
    assert body["files"][0]["missingFields"]["amount"] == 0
    url = f"/api/requests/{body['runId']}"
    response = client.get(f"{url}/download")
    assert '"T.json"' in response.headers["content-disposition"]
    assert "12345678901" not in response.text  # account numbers are masked
    data = response.json()
    assert set(data) == {"analytics", "categorizedTransactions"}
    (account,) = data["categorizedTransactions"]
    assert len(account["transactions"]) == len(entries)
    assert account["transactions"][0]["amount"] == 50000
    recurring = data["analytics"]["consumer"]["cashFlow"]["insights"]["recurringExpenses"]["data"]
    names = " / ".join(item["descriptionSource"] for item in recurring)
    assert "SWIGGY" in names and "00458812" in names and "ATM WDL TEST CITY" in names
    report = client.get(f"{url}/report")
    assert "12345678901" not in report.text
    quality = report.json()["quality"]
    assert (quality["proposedInstalments"], quality["loanDisbursals"]) == (6, 100000)


def test_old_statement_fails_the_recency_rule(client: TestClient) -> None:
    old = make_statement("hdfc", make_entries(end=date(2020, 1, 1)))
    body = _submit(client, old, {"recentTransactionMonths": 6})
    assert (body["status"], body["subStatus"]) == ("ERRORED", "VALIDATION_FAILED")
    assert body["files"][0]["errorReason"] == "NO_RECENT_TRANSACTIONS"
    assert client.get(f"/api/requests/{body['runId']}/report").status_code == 404


def test_short_statement_gives_a_coverage_warning(client: TestClient) -> None:
    pdf = make_statement("hdfc", make_entries(months=2))
    body = _submit(client, pdf, {"recentTransactionMonths": 12})
    report = client.get(f"/api/requests/{body['runId']}/report").json()
    assert "do not cover" in report["quality"]["warnings"][0]


@pytest.mark.parametrize("layout", LAYOUTS)
def test_words_split_across_lines_are_still_categorized(tmp_path: Path, layout: str) -> None:
    path = tmp_path / "statement.pdf"
    path.write_bytes(make_statement(layout, make_entries()))
    accounts = parse_statement(path).accounts
    categorize(accounts, RequestConfig())
    categories = [txn.category for txn in accounts[0].txns]
    assert categories.count("RE_05") == 6
    assert categories.count("LO_03") == 12
    assert categories.count("OO_01") == 6


@pytest.mark.parametrize(
    ("narration", "party"),
    [
        (
            "WDL TFR UPI/DR/600000000001/DEMO SH/TEST/9000000001/Paym 0001 AT 1",
            "demo sh 9000000001",
        ),
        ("UPIAR/600000000001/DR/DEMO SH /TEST/shop.1@ab", "demo sh shop.1@ab"),
        ("UPI-DEMO SHOP-9000000001-2@AB-TEST0000001-600000000001-PAY", "demo shop 9000000001-2@ab"),
        ("UPI-DR-600000000001-DEMO SHOP-TEST-1-UPI", "demo shop"),
        ("UPI IN/600000000001/demo1-1@ab/UPI/0000", "demo1-1@ab"),
        ("UPI/600000000001/101112/UPI/demoab/Paym", "demoab"),
        ("UPI/P2A/600000000001/DEMO SHOP/TEST/Payment/", "demo shop"),
        ("UPI/DEMO SHOP/600000000001/Payment from Ph", "demo shop"),
        ("UPI/600000000001/Payment from Ph/x", ""),
        ("NEFT:DEMO SERVICES LIMITED TESTP12345678", "demo services limited"),
    ],
)
def test_party_name_and_upi_id(narration: str, party: str) -> None:
    assert party_name(narration, counterparty(narration)) == party


def test_mode_names() -> None:
    modes = {
        "REV-UPI-1-X@Y-2": "UPI",
        "ATM WDL ATM CASH 1": "OTHER",
        "POS 1 SHOP": "POS",
        "EMI 1 CHQ 2": "EMI",
        "PCD/1/SHOP": "PCD",
        "BY CLG INST 1": "CHEQUE",
    }
    assert {text: additional_information(text, "ZZ_99")[1:] for text in modes} == modes


def test_overdraft_days() -> None:
    assert _overdraft([100, 200]) == {"flagCreditLimit": False}
    assert _overdraft([100, 0, -300, 100, 0]) == {
        "balanceBelowZeroDays": 3,
        "averageBalanceBelowZeroAmount": -1.0,
        "longestIntervalBelowZeroDays": 2,
        "flagCreditLimit": False,
        "daysBelowZeroOverPeriodRatio": 0.6,
    }


def test_account_type_of_a_banks_own_statement() -> None:
    assert Profile(account_type="CURRENT").holder == "corporate"
    assert Profile(account_type="SAVINGS").holder == "individual"


def _tiny_model(path: Path) -> CategoryModel:
    """Knows two categories and always leans to the first, with a chance of about 0.73."""
    parts = {
        "embed0": np.zeros((SLOTS, 1)),
        "scale0": np.ones(1),
        "shift0": np.zeros(1),
        "w10": np.zeros((1, 1)),
        "b10": np.zeros(1),
        "w20": np.zeros((2, 1)),
        "b20": np.array([1.0, 0.0]),
    }
    np.savez(path, codes=["SH_03", "RE_17"], networks=1, trusted_rules=["CB_01"], **parts)
    return CategoryModel(path)


def test_learned_category_goes_before_rules(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    model = _tiny_model(tmp_path / "model.npz")
    monkeypatch.setattr("app.pipeline.categorize.load_model", lambda: model)
    day = date(2026, 1, 5)
    account = _account(
        (day, "ATM WDL CITY", -500),
        (day, "INWARD CHQ 12 RETURN", -500),  # too rare to learn, so the rule stands
    )
    categorize([account], RequestConfig())
    assert [txn.category for txn in account.txns] == ["SH_03", "CB_01"]
    monkeypatch.setattr("app.pipeline.categorize.UNSURE", 0.9)
    categorize([account], RequestConfig())
    assert account.txns[0].category == "OO_01"


def test_learned_categories_respect_the_direction_of_the_money(tmp_path: Path) -> None:
    model = _tiny_model(tmp_path / "model.npz")
    rows = [Row("UPI/DR/1/DEMO", -5.0), Row("UPI/CR/1/DEMO", 5.0)]
    assert [code for code, _ in model.categories(rows, "DEMO", False)] == ["SH_03", "SH_03"]
    assert not allowed("RE_17", -5) and not allowed("OO_03", 5) and allowed("BL_02", 5)


def test_transfer_to_the_holders_own_name() -> None:
    day = date(2026, 1, 5)
    account = _account(
        (day, "UPI/DR/1/DEMO KUMAR PERSON/SBIN/x@y", -5),
        (day, "UPI/DR/2/DEMO KUMAR/SBIN/x@y", -5),
    )
    account.profile.name = "Mr. DEMO PERSON KUMAR"
    account.profile.aggregator = True
    categorize([account], RequestConfig())
    assert [txn.category for txn in account.txns] == ["FA_01", "OO_03"]


def test_counterparty_and_mode_as_orchestrator_gives_them_for_pdfs() -> None:
    # a plain sentence names nobody; with a separator, the name part is taken
    assert counterparty("Received money in wallet from test user.") == ""
    assert counterparty("TRANSFER/TEST TRADERS") == "TEST TRADERS"
    # UPI narrations that carry only a reference
    assert counterparty("UPI/RRN 612105000001/PAYMENT FROM PHONE") == ""
    # the mode printed before the name is not part of the name
    assert counterparty("NEFT ACME WIDGETS LTD /TESTBANK/TEST0000001") == "ACME WIDGETS LTD"
    assert counterparty("NEFT CR-TEST0000001-ACME WIDGETS LTD-SALARY") == "ACME WIDGETS LTD"
    assert mode_label("MOB/TPFT/TEST USER/000123") == "MB_TRANSFER"
    assert mode_label("MB/IMPS/612105000001/TEST USER/TESTBANK") == "IMPS"
    assert mode_label("MB/TEST USER/000123") == "MB_TRANSFER"
    assert mode_label("CASH-AEPS-ONUS-TEST-000123") == "AEPS"


def test_counterparty_in_further_narration_formats() -> None:
    def party(text: str) -> str:
        return party_name(text, counterparty(text))

    # a reference of letters and digits is not the name
    assert party("UPI/DR/AXI612105000001/TEST STORES") == "test stores"
    # a time between the reference and the ID
    assert party("UPI/612105000001/10:15:30/UPI/test@okbank/PAY") == "test@okbank"
    # the party printed before the word UPI
    assert party("AB12345/TEST STORES/TESTBANK/test@okbank/UPI/612105000001/PAY") == "test stores"
    assert party("MPAY/UPI/TRTR/612105000001/TESTBANK/TEST USER/AB123") == "test user"
    # the name in a bracket after the ID, cut off where the column ends
    assert party("UPI:612105000001:test@okbank(TEST STO") == "test sto test@okbank"
    # words for the kind of transfer are not a name
    assert party("BY NEFT TRF:ACME WIDGETS LTD AB123456:") == "acme widgets ltd"
    assert party("ACME WIDGETS NEFT-AB123456-OTHER") == "acme widgets"
    # no ID where the narration begins with the time
    assert party("10:15:30 UPIAB/612105000001/CR/TEST USER/TESTBANK/test@okbank") == "test user"
    assert party("UPIAB/612105000001/CR/TEST USER/TESTBANK/test@okbank") == "test user test@okbank"
