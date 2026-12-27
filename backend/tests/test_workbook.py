"""The Excel file, with made-up statements."""

import json
from datetime import date, timedelta
from io import BytesIO
from pathlib import Path

import openpyxl
import pytest
from fastapi.testclient import TestClient
from openpyxl.workbook import Workbook

from app.pipeline.analytics import build_analytics
from app.pipeline.statement import Account, Profile, Txn
from app.workbook import score
from app.workbook.build import fraud_indicators
from app.workbook.cash_flow import cash_flow, is_emi
from app.workbook.emi_gaps import probable_bounces
from app.workbook.fraud import is_holiday, soft_indicators
from app.workbook.order import category_order, java_order
from app.workbook.rows import AccountData, Row
from app.workbook.source import short_name, shown_name
from app.workbook.style import Sheet
from scripts.generate_statements import make_entries, make_statement

NUMBER = "12345678901"


@pytest.fixture(autouse=True)
def no_learned_score(monkeypatch: pytest.MonkeyPatch, tmp_path: Path) -> None:
    monkeypatch.setattr(score, "MODEL_PATH", tmp_path / "none.json")


def _account(*rows: tuple[date, int, str, str], opening: int = 0) -> AccountData:
    """Rows are a date, rupees, a category and a description."""
    result, held = [], opening * 100
    for index, (day, amount, code, text) in enumerate(rows):
        held += amount * 100
        mode = "UPI" if "UPI" in text else "OTHER"
        result.append(Row(str(index), day, amount * 100, held, text, code, mode, ""))
    return AccountData("1", "sbi", {"accountType": "individual"}, result, {})


def _measures(account: AccountData) -> dict[str, list[float]]:
    return {label: values for label, values, _ in cash_flow(account)}


@pytest.fixture
def book(client: TestClient) -> Workbook:
    files = [("files", ("a.pdf", make_statement("sbi", make_entries()), "application/pdf"))]
    sent = client.post("/api/requests", data={"trackingId": "T 1", "config": "{}"}, files=files)
    response = client.get(f"/api/requests/{sent.json()['runId']}/excel")
    assert '"T_1.xlsx"' in response.headers["content-disposition"]
    return openpyxl.load_workbook(BytesIO(response.content))


def test_sheets_are_in_crifs_order(book: Workbook) -> None:
    names = ["Customer Profile", "Score", "Summary", "Cash Flow Analysis", "Fund Received"]
    assert book.sheetnames[:5] == names
    assert book.sheetnames[-3:] == ["Counterparty Analysis", "Transactions", "PDF Statements"]


def test_workbook_holds_every_transaction_and_the_full_number(book: Workbook) -> None:
    sheet = book["Transactions"]
    entries = make_entries()
    assert sheet.max_row == len(entries) + 1
    assert {row[0] for row in sheet.iter_rows(min_row=2, values_only=True)} == {f"000000{NUMBER}"}
    assert book["Customer Profile"]["H3"].value == "sbi"
    assert book["PDF Statements"]["A2"].value == "a~1.pdf"


def test_total_column_is_a_formula(book: Workbook) -> None:
    sheet = book["Cash Flow Analysis"]
    assert sheet["A3"].value == "Total No. of Credit Transactions"
    assert str(sheet.cell(3, sheet.max_column).value).startswith("=SUM(B3:")
    assert sheet["A1"].fill.fgColor.rgb == "00002060"


def test_score_is_marked_as_an_estimate(book: Workbook) -> None:
    sheet = book["Score"]
    assert (sheet["B2"].value, sheet["B3"].value) == (0, "No Score")
    assert "not CRIF's own score" in str(sheet["A6"].value)


def test_text_that_looks_like_a_formula_stays_text(client: TestClient) -> None:
    entries = make_entries()
    files = [("files", ("=a.pdf", make_statement("sbi", entries), "application/pdf"))]
    sent = client.post("/api/requests", data={"trackingId": "T", "config": "{}"}, files=files)
    response = client.get(f"/api/requests/{sent.json()['runId']}/excel")
    book = openpyxl.load_workbook(BytesIO(response.content))
    for cell in (book["PDF Statements"]["A2"], book["Fraud Indicators"]["A3"]):
        assert (cell.value, cell.data_type) == ("=a~1.pdf", "s")


def test_excel_of_an_unknown_request(client: TestClient) -> None:
    assert client.get("/api/requests/nope/excel").status_code == 404


def test_cash_flow_measures() -> None:
    day = date(2026, 3, 2)
    values = _measures(
        _account(
            (day, 1000, "RE_05", "SALARY"),
            (day, 5000, "LO_05", "LOAN"),
            (day, 300, "RE_17", "UPI/CR/1/A"),
            (day, -400, "OO_01", "ATM WDL"),
            (day, -200, "ZZ_99", "UPI/DR/1/B"),
            (day, 45000, "RE_15", "CASH DEPOSIT"),
        )
    )
    assert values["Total No. of Credit Transactions"] == [4]
    assert values["Total of Net/Business Credit Transactions Amount"] == [46300]
    assert values["Total of ATM Cash Withdrawals Amount"] == [-400]
    assert values["Total of UPI Settlement Amount"] == [500]
    assert values["Total No. of Cash Deposit Range(40-50)K"] == [1]
    assert values["Total of Salary Amount"] == [1000]
    assert values["Total of Expense Amount"] == [-200]


def test_fraud_indicators() -> None:
    sunday, monday = date(2026, 3, 1), date(2026, 3, 2)
    account = _account(
        (sunday, 5000, "RE_15", "CASH DEPOSIT"),
        (monday, 1050, "RE_05", "SALARY"),
        (monday, -1000, "ZZ_99", "UPI/DR/1/B"),
        (monday, -110000, "ZZ_99", "UPI/DR/2/C"),
        opening=200000,
    )
    found = {finding.name: finding for finding in soft_indicators(account)}
    assert len(found) == 34
    assert found["Cash Deposit On Holidays"].count == 1
    assert found["Upi Transactions Above Threshold"].days == [monday]
    assert found["Immediate big debit after Salary credit"].count == 2
    assert not found["Amount-Balance Mismatches"].triggered


def test_holidays() -> None:
    # The second Saturday, the third Saturday and Independence Day
    assert [is_holiday(date(2026, *day)) for day in ((3, 14), (3, 21), (8, 15))] == [
        True,
        False,
        True,
    ]


def test_months_of_a_banks_own_statement() -> None:
    """CRIF divides by the months begun in the period and skips one ending on the last day."""
    days = [date(2026, 1, 20) + timedelta(days=30 * step) for step in range(4)]
    txns = [Txn(day, day, "PAID", -10000, 0, category="ZZ_99") for day in days]
    data = build_analytics([Account(Profile(bank="B"), txns, "A")])
    assert data["cashFlow"]["periodAnalysis"]["expensesAmount"]["average"] == -133.33
    assert data["base"]["subject"]["dataPeriod"]["fullMonthCount"] == 2


def test_score_from_a_model(monkeypatch: pytest.MonkeyPatch, tmp_path: Path) -> None:
    path = tmp_path / "score.json"
    tree = {"feature": [0, 0, 0], "threshold": [1.0, 0, 0], "left": [1, -1, -1]}
    tree |= {"right": [2, -1, -1], "value": [0, -30, 40]}
    path.write_text(json.dumps({"start": 650, "rate": 1, "trees": [tree]}))
    monkeypatch.setattr(score, "MODEL_PATH", path)
    first = date(2026, 1, 1)
    short = _account((first, 10, "RE_17", "A"))
    # The first figure is the number of credits per month: two in this case
    longer = _account(*[(first + timedelta(days=9 * i), 10, "RE_17", "A") for i in range(9)])
    assert score.estimate_score([short])["area"] == "No Score"
    result = score.estimate_score([longer])
    assert (result["score"], result["area"], result["tranche"]) == (690, "Low", 4)


def test_bank_short_names() -> None:
    assert short_name("UNION BANK OF INDIA") == "ubi"
    assert short_name("TEST BANK LIMITED") == "test_bank"


def test_a_password_in_a_file_name_is_not_shown() -> None:
    assert shown_name("bankStatement1_JAN_password_AB12.pdf", 1) == "JAN~1.pdf"
    assert shown_name("bankStatement2_JAN -password _ 99.pdf", 2) == "JAN~2.pdf"
    assert shown_name("compass.pdf", 1) == "compass~1.pdf"


def test_category_order_is_that_of_a_java_hash_map() -> None:
    assert java_order(["b", "a", "q"]) == ["a", "q", "b"]  # a and q share a bucket
    march, april = date(2026, 3, 1), date(2026, 4, 1)
    rows = _account((march, 1, "RE_17", ""), (april, 1, "RE_15", ""), (april, 1, "RE_05", "")).rows
    period, monthly = category_order(rows)
    assert monthly[-1] == "RE_17"  # the newest month comes first
    assert sorted(period) == sorted(monthly)


def test_no_trade_figures_for_a_salaried_customer() -> None:
    day = date(2026, 3, 2)
    trade = (day, 500, "RE_17", "UPI/CR/1/A")
    label = "Total No. of Trade Credit Transactions"
    assert _measures(_account(trade))[label] == [1]
    assert _measures(_account(trade, (day, 1000, "RE_05", "SALARY")))[label] == [0]


def test_a_missing_instalment_is_a_probable_bounce() -> None:
    def emi(month: int, rupees: int) -> tuple[date, int, str, str]:
        return date(2026, month, 5), -rupees, "LO_03", f"NACH/{month}/LENDER"

    charge = (date(2026, 3, 6), -295, "TF_01", "ACH RETURN CHARGE")
    account = _account(emi(1, 500), emi(2, 500), charge, emi(4, 500), emi(5, 999))
    ((group, narration, month, charged),) = probable_bounces(account, is_emi)
    assert (group, narration, month, charged) == ("EMI_GRP_001", "lender", "2026-03", True)


def test_irregular_salary_means_a_month_was_skipped() -> None:
    def irregular(*months: int) -> bool:
        account = _account(*[(date(2026, m, 5), 900, "RE_05", "SALARY") for m in months])
        found = {finding.name: finding for finding in soft_indicators(account)}
        return found["Irregular Salary Credits"].triggered

    assert irregular(1, 3)
    assert not irregular(1, 2, 3)


def test_risk_areas_begin_where_orchestrator_begins_them() -> None:
    areas = {value: score.band(value) for value in (645, 646, 661, 662, 684, 685, 705, 706)}
    assert areas[645] == ("Very High", 1) and areas[646] == ("High", 2)
    assert areas[661] == ("High", 2) and areas[662] == ("Medium", 3)
    assert areas[684] == ("Medium", 3) and areas[685] == ("Low", 4)
    assert areas[705] == ("Low", 4) and areas[706] == ("Very Low", 5)
    assert score.MIN_DAYS == 62


def test_soft_indicators_of_two_accounts_stand_side_by_side() -> None:
    day = date(2026, 1, 5)
    first = _account((day, 100, "RE_00", "UPI/CR/1/TEST"), (day, -100, "OO_00", "UPI/DR/2/TEST"))
    second = _account((day, 500, "RE_00", "UPI/CR/3/TEST"))
    second.number = "2"
    page = Sheet(openpyxl.Workbook().create_sheet("Fraud Indicators"))
    fraud_indicators(page, [(first, soft_indicators(first)), (second, soft_indicators(second))])
    cells = page.sheet
    start = next(row for row in range(1, 30) if cells.cell(row, 1).value == "Soft Indicators")
    assert (cells.cell(start, 3).value, cells.cell(start, 5).value) == ("1", "2")
    heads = [cells.cell(start + 1, column).value for column in range(1, 7)]
    assert heads == ["Fraud Type", "Description", "Triggered", "Count", "Triggered", "Count"]
    assert cells.cell(start + 2, 5).value in ("Yes", "No")
    titles = [cells.cell(row, 1).value for row in range(1, cells.max_row + 1)]
    assert titles.count("Soft Indicators") == 1


def test_an_atm_charge_is_not_a_suspicious_withdrawal() -> None:
    day = date(2026, 3, 2)
    account = _account(
        (day, -1234, "OO_01", "ATM WDL 000123 TESTTOWN"),
        (day, -118, "TF_01", "ATM ANNUAL CHARGES"),
        (day, -23, "TF_01", "ATM WDL.CHRG TESTBANK-000123"),
        opening=5000,
    )
    found = {finding.name: finding for finding in soft_indicators(account)}
    assert found["Suspicious ATM Withdrawals"].count == 1
