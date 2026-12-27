from datetime import date
from pathlib import Path
from types import SimpleNamespace

import pytest

from app.pipeline.analysis import merge_accounts
from app.pipeline.narration import counterparty, payment_mode
from app.pipeline.parsers.holder import find_details
from app.pipeline.parsers.parser import _build_transactions, _marker, parse_statement
from app.pipeline.parsers.profile import find_account_number, read_profile
from app.pipeline.parsers.tables import (
    SPLIT_WORD,
    Memory,
    Run,
    _cell_lines,
    _cells_from_page,
    _infer_fields,
    _name_columns,
    _read_words,
)
from app.pipeline.parsers.values import heading_field, parse_date, parse_money, signed_money
from app.pipeline.statement import Facts, MissingCounts, ParsedFile
from scripts.generate_statements import LAYOUTS, Entry, make_entries, make_statement

END = date(2026, 12, 26)


def _parse(tmp_path: Path, layout: str, entries: list[Entry], account: str = "") -> ParsedFile:
    path = tmp_path / "statement.pdf"
    path.write_bytes(make_statement(layout, entries, account or "00000012345678901"))
    return parse_statement(path)


@pytest.mark.parametrize("layout", LAYOUTS)
@pytest.mark.parametrize("seed", [1, 2])
def test_every_row_is_read_exactly(tmp_path: Path, layout: str, seed: int) -> None:
    entries = make_entries(months=12, end=END, seed=seed)
    parsed = _parse(tmp_path, layout, entries)
    (account,) = parsed.accounts
    assert parsed.mismatches == 0
    assert [
        (txn.booking_date, txn.amount, txn.balance, txn.description.replace(" ", ""))
        for txn in account.txns
    ] == [(e.day, e.amount, e.balance, e.text.replace(" ", "")) for e in entries]


@pytest.mark.parametrize(
    ("layout", "bank", "kind"),
    [
        ("sbi", "STATE BANK OF INDIA", "SAVINGS"),
        ("hdfc", "HDFC BANK", "SAVINGS"),
        ("icici", "ICICI BANK LIMITED", "SAVINGS"),
        ("generic", "UNKNOWN BANK", "CURRENT"),
        ("aa", "CANARA BANK", "REGULAR-SAVINGS"),
    ],
)
def test_account_details(tmp_path: Path, layout: str, bank: str, kind: str) -> None:
    profile = _parse(tmp_path, layout, make_entries(end=END)).accounts[0].profile
    assert (profile.bank, profile.account_type) == (bank, kind)
    assert profile.account_number == "00000012345678901"
    assert "TEST BORROWER" in profile.name


def test_wrapped_narrations_get_their_spaces_back(tmp_path: Path) -> None:
    entries = make_entries(end=END)
    parsed = _parse(tmp_path, "aa", entries)
    (account,) = parsed.accounts
    assert [txn.description for txn in account.txns] == [e.text for e in entries]
    assert account.profile.facility == "NO_FACILITY_GRANTED"
    assert (parsed.missing.type, parsed.missing.timestamp) == (0, 0)


def test_negative_debit_is_money_coming_back() -> None:
    def amounts(*rows: tuple[str, str]) -> list[int]:
        cells = [{"date": "01/02/2026", "type": t, "amount": a, "balance": "9.00"} for t, a in rows]
        return [txn.amount for txn in _build_transactions(cells, MissingCounts())[0]]

    assert amounts(("DEBIT", "5.00"), ("DEBIT", "6.00"), ("DEBIT", "-7.00")) == [-500, -600, 700]
    # Some banks print a minus on every debit.
    assert amounts(("DR", "-5.00"), ("CR", "6.00"), ("DR", "-7.00")) == [-500, 600, -700]


def test_type_column_with_spilled_text() -> None:
    texts = ("ry CREDIT", "D CREDIT", "9DEBIT", "C- DEBIT", "Dr", "CR", "other")
    assert [_marker(text) for text in texts] == ["C", "C", "D", "D", "D", "C", None]


def test_line_printed_over_the_border_stays_with_its_cell() -> None:
    column = [Run(text, 10, 20, y, 4) for text, y in (("a", 90), ("b", 103.7), ("c", 106.4))]
    assert [run.text for run in _cell_lines(column, 70, 100)] == ["a", "b"]
    assert [run.text for run in _cell_lines(column, 100, 130)] == ["c"]


def test_missing_row_is_reported_as_a_balance_mismatch(tmp_path: Path) -> None:
    entries = make_entries(end=END)
    del entries[10]
    assert _parse(tmp_path, "sbi", entries).mismatches == 1


def test_missing_fields_are_counted(tmp_path: Path) -> None:
    entries = make_entries(end=END)
    missing = _parse(tmp_path, "generic", entries).missing
    assert missing.value_date == missing.timestamp == len(entries)
    assert (missing.amount, missing.type, missing.balance, missing.start_date) == (0, 0, 0, 0)


def test_overlapping_files_of_one_account_are_counted_once(tmp_path: Path) -> None:
    entries = make_entries(end=END)
    files = [_parse(tmp_path, "hdfc", entries[20:]), _parse(tmp_path, "hdfc", entries[:30])]
    (account,) = merge_accounts(files)
    assert [txn.balance for txn in account.txns] == [entry.balance for entry in entries]


def test_different_accounts_stay_separate(tmp_path: Path) -> None:
    entries = make_entries(end=END)
    files = [_parse(tmp_path, "sbi", entries, number) for number in ("11112222333", "44445555333")]
    accounts = merge_accounts(files)
    assert len(accounts) == 2
    assert len({account.account_id for account in accounts}) == 2
    assert not any("11112222" in account.account_id for account in accounts)


def test_dates() -> None:
    expected = date(2025, 2, 1)
    for text in ("01/02/25", "01-02-2025", "1 Feb 2025", "01-Feb-25", "2025-02-01", "1 Feb\n2025"):
        assert parse_date(text) == expected
    assert parse_date("32/01/2025") is None
    assert parse_date("hello") is None


def test_a_date_with_the_year_first_and_slashes_is_read() -> None:
    from datetime import date

    assert parse_date("2026/03/12") == date(2026, 3, 12)
    assert parse_date("2026.03.12 UPI") == date(2026, 3, 12)
    assert parse_date("12/03/2026") == date(2026, 3, 12)
    assert parse_date("'12/Mar/2026") == date(2026, 3, 12)  # marked as text for a spreadsheet
    assert parse_date("Mar 12 2026 UPI/P1") == date(2026, 3, 12)
    assert parse_date("UPI 12 2026") is None


def test_money() -> None:
    # Figures of a narration that ran over into the cell stand before the amount itself.
    assert parse_money("7001234001\nINR500.00") == (50000, None)
    assert parse_money("INR 1,250.50 7001234") == (125050, None)
    assert parse_money("INR1.00 2384E51A7") == (100, None)
    assert parse_money("1.2806065E7") == (1280606500, None)
    assert parse_money("1,23,456.78") == (12345678, None)
    assert parse_money("500.00 Dr") == (50000, "D")
    assert parse_money("(20.00)") == (2000, "D")
    assert parse_money("-") is None
    assert signed_money("1,000.00CR") == 100000
    assert signed_money("1,000.00DR") == -100000


def test_headings() -> None:
    names = [
        "Txn Date",
        "Value Dt",
        "Narration",
        "Withdrawal Amt.",
        "Deposit Amt.",
        "Closing Balance",
    ]
    fields = [heading_field(name) for name in names]
    assert fields == ["date", "value_date", "description", "debit", "credit", "balance"]


@pytest.mark.parametrize("credit_first", [False, True])
@pytest.mark.parametrize("newest_first", [False, True])
def test_columns_are_worked_out_when_headings_are_pictures(
    credit_first: bool, newest_first: bool
) -> None:
    rows = [
        ["01/05/2026", "01/05/2026", "WDL TFR UPI/DR/1/A", "-", "10.00", "-", "90.00"],
        ["02/05/2026", "02/05/2026", "DEP TFR UPI/CR/2/B", "-", "-", "25.00", "115.00"],
        ["03/05/2026", "03/05/2026", "WDL TFR UPI/DR/3/C", "-", "5.00", "-", "110.00"],
    ]
    if credit_first:
        rows = [[*row[:4], row[5], row[4], row[6]] for row in rows]
    if newest_first:
        rows.reverse()
    money = ["credit", "debit"] if credit_first else ["debit", "credit"]
    expected = ["date", "value_date", "description", "ref", *money, "balance"]
    assert _infer_fields([["", "", "", "", "", "", "Balance"], *rows]) == expected


def test_statement_with_picture_headings_is_read(tmp_path: Path) -> None:
    entries = make_entries(months=6, end=END)
    parsed = _parse(tmp_path, "sbi_pictures", entries)
    assert parsed.mismatches == 0
    assert [t.amount for t in parsed.accounts[0].txns] == [e.amount for e in entries]


def test_branch_contacts_are_not_taken_for_the_customers() -> None:
    text = "Clear Balance : 1.00CR Branch Phone : 9000000001\nBranch Email ID : branch@bank.test"
    assert (read_profile(text).mobile, read_profile(text).email) == ("", "")
    own = read_profile(f"{text}\nMobile No 9**** *0001\nEmail id v***x@mail.test")
    assert (own.mobile, own.email) == ("9**** *0001", "v***x@mail.test")


def test_name_printed_beside_the_account_number() -> None:
    assert read_profile("SAMPLE TRADERS Account No. 12345678901").name == "SAMPLE TRADERS"


def test_customer_address_is_the_leftmost_block_with_a_pincode() -> None:
    def word(text: str, x0: float, top: float) -> dict[str, object]:
        return {"text": text, "x0": x0, "x1": x0 + 5 * len(text), "top": top, "bottom": top + 8}

    lines = [
        [word("1-SAMPLE-STREET", 60, 100), word("BRANCH-ROAD", 300, 100)],
        [word("TESTCITY,500001", 60, 112), word("OTHERCITY,500002", 300, 112)],
        [word("Unrelated", 60, 150)],
    ]
    assert find_details(lines)["Address block"] == "1-SAMPLE-STREET TESTCITY,500001"


def test_union_bank_upi_codes() -> None:
    text = "UPIAR/100000000001/DR/Test Shop /YESB/sample-1"
    assert (payment_mode(text), counterparty(text)) == ("UPI", "TEST SHOP")


def test_details_too_wide_for_their_cell_stay_whole() -> None:
    def chars(text: str, x0: float) -> list[dict[str, object]]:
        return [
            {"text": c, "x0": x0 + 4 * i, "x1": x0 + 4 * i + 4, "top": 20, "bottom": 28}
            for i, c in enumerate(text)
        ]

    # "DEMO NAMES" is 40 wide in a cell of 40, so its S touches the next cell's text.
    page = SimpleNamespace(chars=[*chars("DEMO NAMES", 2.0), *chars("1990-01-01", 42.0)])
    boxes = [[(0, 0, 40, 15), (40, 0, 100, 15)], [(0, 15, 40, 35), (40, 15, 100, 35)]]
    cells = [["Name", "DoB"], ["DEMO NAME", "S1990-01-01"]]
    assert _cells_from_page(cells, boxes, page)[1] == ["DEMO NAMES", "1990-01-01"]


def _line(top: float, *words: tuple[str, float]) -> list[dict[str, object]]:
    return [
        {"text": text, "x0": x0, "x1": x0 + 5 * len(text), "top": top, "bottom": top + 8}
        for text, x0 in words
    ]


HEADING = _line(
    10,
    ("Date", 40),
    ("Particulars", 150),
    ("Deposits", 320),
    ("Withdrawals", 410),
    ("Balance", 520),
)


def test_narrations_centred_on_their_date() -> None:
    lines = [
        HEADING,
        _line(30, ("UPI/CR/1/AB", 107)),
        _line(42, ("01-01-2026", 27), ("CD/TEST", 107), ("15.00", 340), ("115.00", 530)),
        _line(54, ("Chq:1", 107)),
        _line(78, ("SMS", 107)),
        _line(84, ("02-01-2026", 27), ("4.00", 430), ("111.00", 530)),
        _line(90, ("CHARGES", 107)),
        _line(114, ("UPI/CR/2/EF", 107)),
        _line(126, ("03-01-2026", 27), ("GH/TEST", 107), ("1.00", 340), ("112.00", 530)),
        _line(138, ("03/01/2026", 107)),  # part of the narration, not a new row
    ]
    rows = _read_words(lines, Memory()).rows
    assert [row["description"] for row in rows] == [
        "UPI/CR/1/AB\nCD/TEST\nChq:1",
        "SMS\nCHARGES",
        "UPI/CR/2/EF\nGH/TEST\n03/01/2026",
    ]
    assert [row.get("credit") for row in rows] == ["15.00", None, "1.00"]


def test_narration_carried_over_a_page_and_currency_before_amounts() -> None:
    memory = Memory()
    first = [
        HEADING,
        _line(
            30,
            ("01 Jan 2026", 40),
            ("UPI/A", 107),
            ("INR", 320),
            ("15.00", 340),
            ("-", 430),
            ("INR", 510),
            ("115.00", 530),
        ),
        _line(40, ("/SHOP", 107)),
        _line(
            70,
            ("02 Jan 2026", 40),
            ("UPI/B", 107),
            ("-", 330),
            ("INR", 410),
            ("5.00", 430),
            ("INR", 510),
            ("110.00", 530),
        ),
        _line(80, ("/ATM", 107)),
    ]
    rows = _read_words(first, memory).rows
    assert [row["description"] for row in rows] == ["UPI/A\n/SHOP", "UPI/B\n/ATM"]
    second = [
        HEADING,
        _line(20, ("BRANCH", 107)),
        _line(
            40,
            ("03 Jan 2026", 40),
            ("UPI/C", 107),
            ("INR", 320),
            ("1.00", 340),
            ("INR", 510),
            ("111.00", 530),
        ),
    ]
    assert _read_words(second, memory).carried == "BRANCH"


def test_debit_credit_column_beside_an_amount_column_is_the_type() -> None:
    assert _name_columns(["Amount(INR)", "Debit/Credit", "Balance"]) == [
        "amount",
        "type",
        "balance",
    ]
    assert _name_columns(["Debit/Credit", "Balance"]) == ["amount", "balance"]


def test_name_on_two_lines_around_its_label() -> None:
    lines = [
        _line(134, ("MR DEMO", 157)),
        _line(139, ("Name", 34)),
        _line(144, ("PERSON", 157)),
        _line(167, ("1 SAMPLE STREET", 157)),
    ]
    assert find_details(lines)["Holder"] == "MR DEMO PERSON"


def test_axis_holder_and_bank_email() -> None:
    text = (
        "DEMO ENTERPRISES\nJoint Holder :- 1 SAMPLE STREET\nTESTCITY~500001 Scheme : CA - DEMO\n"
        "Customer No : 1\nEmail ID : branch@demobank.test"
    )
    profile = read_profile(text)
    assert (profile.name, profile.address) == (
        "DEMO ENTERPRISES",
        "1 SAMPLE STREET TESTCITY~500001",
    )
    assert (profile.holder, profile.email) == ("corporate", "")


@pytest.mark.parametrize(
    ("aggregator", "shown"), [(False, "UPI/DR/KK BK/X"), (True, "UPI/DR/KKBK/X")]
)
def test_a_wrapped_word_is_shown_as_crif_shows_it(aggregator: bool, shown: str) -> None:
    """Pdf Analytics leaves a space where a line was wrapped; Consent does not."""
    row = {"date": "01/02/2026", "description": f"UPI/DR/KK{SPLIT_WORD}BK/X", "debit": "10.00"}
    ((txn,), _) = _build_transactions([row], MissingCounts(), aggregator)
    assert (txn.description, txn.rejoined) == (shown, "UPI/DR/KKBK/X")


def test_printed_dates_are_kept_on_account_aggregator_statements() -> None:
    """A row dated after the next one takes that row's date, but only on a bank's own PDF."""
    rows = [
        {"date": "03/01/2026", "description": "A", "credit": "100.00", "balance": "100.00"},
        {"date": "02/01/2026", "description": "B", "credit": "50.00", "balance": "150.00"},
        {"date": "04/01/2026", "description": "C", "debit": "50.00", "balance": "100.00"},
    ]

    def dates(aggregator: bool) -> list[int]:
        txns = _build_transactions([dict(row) for row in rows], MissingCounts(), aggregator)[0]
        return [txn.booking_date.day for txn in txns]

    assert dates(aggregator=False) == [2, 2, 4]
    assert dates(aggregator=True) == [3, 2, 4]


def _shaded_statement(path: Path, pages: int = 2, per_page: int = 6) -> None:
    """Every other row has a drawn box, and each narration has a second line below its date.
    The second line of a page's last row is printed at the top of the next page."""
    from reportlab.pdfgen.canvas import Canvas

    columns = (50, 130, 330, 400, 480)
    canvas = Canvas(str(path))
    balance, number = 1000, 0

    def box(top: float, height: float) -> None:
        canvas.rect(40, top - height, 520, height)
        for x in (125, 325, 395, 475):
            canvas.line(x, top, x, top - height)

    for page in range(pages):
        y = 760.0
        if page == 0:
            canvas.drawString(50, 800, "SYNTHETIC BANK   Account No: 99000000123")
            for x, text in zip(
                columns, ("Tran. Date", "Particulars", "Debit", "Credit", "Balance"), strict=True
            ):
                canvas.drawString(x, y, text)
            box(y + 12, 18)
            y -= 33
        else:
            canvas.drawString(130, y, f"NAME{number}")  # carried over from the page before
            y -= 19
        for row in range(per_page):
            number += 1
            credit = number % 3 == 0
            balance += 10 * number if credit else -number
            if row % 2 == 0:
                box(y + 12, 33)
            canvas.drawString(columns[0], y, f"{1 + number:02d}/01/2026")
            canvas.drawString(columns[1], y, f"UPI/P{number}")
            canvas.drawString(
                columns[3 if credit else 2], y, f"{10 * number if credit else number}.00"
            )
            canvas.drawString(columns[4], y, f"{balance}.00")
            if row < per_page - 1 or page == pages - 1:
                canvas.drawString(columns[1], y - 15, f"NAME{number}")
            y -= 33
        canvas.showPage()
    canvas.save()


def test_boxes_around_some_rows_only_are_shading_not_a_grid(tmp_path: Path) -> None:
    path = tmp_path / "shaded.pdf"
    _shaded_statement(path)
    parsed = parse_statement(path)
    (account,) = parsed.accounts
    assert (len(account.txns), parsed.mismatches, parsed.facts.checked) == (12, 0, 11)
    assert [txn.description for txn in account.txns] == [f"UPI/P{n} NAME{n}" for n in range(1, 13)]
    assert set(parsed.facts.readers) == {"words"}


def test_a_row_of_printed_totals_is_not_a_lost_transaction() -> None:
    missing = MissingCounts()
    totals = {"ref": "Total Debits :", "debit": "9,99,999.99", "credit": "Closing Balance :"}
    undated = {"description": "UPI/X", "debit": "5.00", "balance": "95.00"}
    _build_transactions([totals | {"balance": "99.99 Cr"}, undated], missing)
    assert missing.start_date == 1


def test_a_date_wrapped_after_its_separator_is_read() -> None:
    assert parse_date("12-03- 2026") == date(2026, 3, 12)
    assert parse_date("12/03/\n2026 x") == date(2026, 3, 12)
    assert parse_date("12-03 2026") is None


def test_an_amount_printed_rounded_is_taken_from_the_balances() -> None:
    """One decimal is printed for the amounts, two for the balances."""
    rows = [
        {"date": "01-01-2026", "description": "A", "amount": "100.5(Cr)", "balance": "100.5(Cr)"},
        {"date": "02-01-2026", "description": "B", "amount": "10.2(Dr)", "balance": "90.33(Cr)"},
        {"date": "03-01-2026", "description": "C", "amount": "7.0(Cr)", "balance": "97.58(Cr)"},
        {"date": "04-01-2026", "description": "D", "amount": "1.1(Dr)", "balance": "96.50(Cr)"},
    ]
    txns, wrong = _build_transactions(rows, MissingCounts())
    assert [txn.amount for txn in txns] == [10050, -1017, 700, -108]
    assert wrong == 1  # the third is off by more than a rounded decimal, so it is not adjusted

    # Where some amounts are printed in full, a short one is exact: "7" is seven rupees.
    rows[3]["amount"] = "1.08(Dr)"
    txns, wrong = _build_transactions(rows, MissingCounts())
    assert [txn.amount for txn in txns] == [10050, -1020, 700, -108]
    assert wrong == 2


def test_headings_with_their_space_lost_and_dates_with_a_month_name() -> None:
    assert heading_field("RunningBalance") == "balance"
    assert heading_field("ValueDate") == "value_date"
    assert heading_field("NARATION") == "description"  # as one bank spells it
    assert [heading_field(text) for text in ("Withdrwal", "WITHDRAWLS", "(Dr)", "(Cr)")] == [
        "debit",
        "debit",
        "debit",
        "credit",
    ]
    assert heading_field("NetBalance") == heading_field("ClosingBalance") == "balance"
    assert heading_field("Dr / Cr") == "type"
    assert parse_date("March12, 2026") == date(2026, 3, 12)
    assert parse_date("Sep 5, 2026 x") == date(2026, 9, 5)


def test_a_row_without_a_date_is_dated_by_the_row_before_if_its_balance_follows() -> None:
    from app.pipeline.statement import Facts

    def row(day: str, credit: str, balance: str) -> dict[str, str]:
        return {"date": day, "description": "X", "credit": credit, "balance": balance}

    rows = [row("01/01/2026", "10.00", "10.00"), row("", "5.00", "15.00")]
    facts, missing = Facts(), MissingCounts()
    txns, wrong = _build_transactions(
        [*rows, row("01/01/2026", "1.00", "16.00")], missing, facts=facts
    )
    assert [txn.booking_date.day for txn in txns] == [1, 1, 1] and wrong == 0
    assert (facts.dates_from_neighbours, facts.uncertain_dates, missing.start_date) == (1, 0, 0)

    facts = Facts()
    _build_transactions([*rows, row("03/01/2026", "1.00", "16.00")], MissingCounts(), facts=facts)
    assert (facts.dates_from_neighbours, facts.uncertain_dates) == (1, 1)

    missing = MissingCounts()  # the balance does not follow: the row stays out and is counted
    txns, _ = _build_transactions([rows[0], row("", "5.00", "99.00")], missing)
    assert (len(txns), missing.start_date) == (1, 1)


def _edge_statement(path: Path) -> None:
    """A grid on two pages. On the second, the first row is printed above the grid's top line,
    as when a browser prints a page of a bank's site."""
    from reportlab.pdfgen.canvas import Canvas

    edges = (40, 125, 325, 395, 475, 560)
    canvas = Canvas(str(path))
    balance = 0

    def grid(top: float, rows: int) -> None:
        for step in range(rows + 1):
            canvas.line(edges[0], top - 20 * step, edges[-1], top - 20 * step)
        for x in edges:
            canvas.line(x, top, x, top - 20 * rows)

    def row(y: float, number: int) -> None:
        nonlocal balance
        balance += 10 * number
        cells = (
            f"{number:02d}/01/2026",
            f"UPI/P{number}",
            "",
            f"{10 * number}.00",
            f"{balance}.00",
        )
        for x, text in zip(edges, cells, strict=False):
            canvas.drawString(x + 5, y, text)

    canvas.drawString(50, 800, "SYNTHETIC BANK   Account No: 99000000123")
    grid(760, 4)
    for x, text in zip(edges, ("Date", "Particulars", "Debit", "Credit", "Balance"), strict=False):
        canvas.drawString(x + 5, 746, text)
    for number in (1, 2, 3):
        row(746 - 20 * number, number)
    canvas.showPage()
    row(766, 4)  # above the grid
    grid(760, 3)
    for number in (5, 6, 7):
        row(746 - 20 * (number - 5), number)
    canvas.save()


def test_a_row_printed_just_above_the_grid_is_read_with_it(tmp_path: Path) -> None:
    path = tmp_path / "edge.pdf"
    _edge_statement(path)
    parsed = parse_statement(path)
    (account,) = parsed.accounts
    assert [txn.description for txn in account.txns] == [f"UPI/P{n}" for n in range(1, 8)]
    assert (parsed.mismatches, parsed.facts.checked) == (0, 6)
    assert set(parsed.facts.readers) == {"grid"}


def test_a_page_whose_grid_lacks_the_first_column_lines_is_still_read_as_a_grid(
    tmp_path: Path,
) -> None:
    from reportlab.pdfgen.canvas import Canvas

    edges = (40, 125, 325, 395, 475, 560)
    path = tmp_path / "narrow.pdf"
    canvas = Canvas(str(path))
    balance = 0

    def grid(columns: tuple[int, ...], rows: int) -> None:
        for step in range(rows + 1):
            canvas.line(columns[0], 760 - 20 * step, columns[-1], 760 - 20 * step)
        for x in columns:
            canvas.line(x, 760, x, 760 - 20 * rows)

    def row(y: float, number: int) -> None:
        nonlocal balance
        balance += 10 * number
        cells = (
            f"{number:02d}/01/2026",
            f"UPI/P{number}",
            "",
            f"{10 * number}.00",
            f"{balance}.00",
        )
        for x, text in zip(edges, cells, strict=False):
            canvas.drawString(x + 5, y, text)

    canvas.drawString(50, 800, "SYNTHETIC BANK   Account No: 99000000123")
    grid(edges, 4)
    for x, text in zip(edges, ("Date", "Particulars", "Debit", "Credit", "Balance"), strict=False):
        canvas.drawString(x + 5, 746, text)
    for number in (1, 2, 3):
        row(746 - 20 * number, number)
    canvas.showPage()
    grid((edges[1] + 1, *edges[2:-1], edges[-1] + 2), 3)  # no line left of the dates
    for number in (4, 5, 6):
        row(746 - 20 * (number - 4), number)
    canvas.save()

    parsed = parse_statement(path)
    (account,) = parsed.accounts
    assert [txn.booking_date.day for txn in account.txns] == [1, 2, 3, 4, 5, 6]
    assert [txn.amount for txn in account.txns] == [1000 * n for n in range(1, 7)]
    assert (parsed.mismatches, parsed.facts.checked) == (0, 5)
    assert set(parsed.facts.readers) == {"grid"}


def test_banks_added_for_the_statements_from_s3_are_known_by_code_and_by_name() -> None:
    from app.pipeline.parsers.profile import read_profile

    assert read_profile("IFSC Code: CIUB0000123").bank == "CITY UNION BANK"
    assert read_profile("IFSC : KARB0000456").bank == "KARNATAKA BANK LTD"
    assert read_profile("Tamilnad Mercantile Bank Ltd\nStatement").bank == (
        "TAMILNAD MERCANTILE BANK LIMITED"
    )
    assert read_profile("Bank of Maharashtra").bank == "BANK OF MAHARASHTRA"
    assert read_profile("some other lender").bank == "UNKNOWN BANK"


def test_a_minus_amount_in_the_withdrawals_column_is_money_coming_back() -> None:
    rows = [
        {"date": "01/01/2026", "description": "UPI/DR/1", "debit": "100.00", "balance": "900.00"},
        {
            "date": "01/01/2026",
            "description": "UPI/REV/1",
            "debit": "-100.00",
            "balance": "1,000.00",
        },
        {"date": "02/01/2026", "description": "UPI/DR/2", "debit": "40.00", "balance": "960.00"},
    ]
    txns, wrong = _build_transactions(rows, MissingCounts())
    assert [txn.amount for txn in txns] == [-10000, 10000, -4000] and wrong == 0


def test_a_total_row_of_the_table_is_not_a_dropped_row_and_is_checked() -> None:
    from app.pipeline.parsers.parser import _totals_lines
    from app.pipeline.parsers.summary import disagreements, printed_figures

    rows = [
        {"date": "01/01/2026", "description": "A", "credit": "100.00", "balance": "100.00"},
        {"date": "02/01/2026", "description": "B", "debit": "30.00", "balance": "70.00"},
        {"date": "TOTAL", "debit": "30.00", "credit": "100.00", "balance": "70.00"},
    ]
    missing = MissingCounts()
    txns, _ = _build_transactions(rows, missing)
    assert (len(txns), missing.start_date) == (2, 0)
    assert disagreements(txns, printed_figures(_totals_lines(rows))) == []
    rows[2]["debit"] = "31.00"
    assert disagreements(txns, printed_figures(_totals_lines(rows))) == ["debits"]


def test_a_wrapped_date_cut_by_the_end_of_a_page_is_joined() -> None:
    from app.pipeline.parsers.parser import _is_cut_date

    last = {"date": "2026-", "description": "X", "credit": "5.00", "balance": "9.00", "page": "1"}
    assert _is_cut_date(last, {"date": "03-12", "page": "2"})
    assert not _is_cut_date(last, {"date": "03-12", "description": "Y", "page": "2"})
    assert not _is_cut_date(last | {"date": "2026-03-12"}, {"date": "03-12", "page": "2"})


def test_rows_printed_in_another_order_than_they_were_made_are_not_misread() -> None:
    from app.pipeline.statement import Facts

    def row(day: int, text: str, credit: str, balance: str) -> dict[str, str]:
        return {
            "date": f"{day:02d}/01/2026",
            "description": text,
            "credit": credit,
            "balance": balance,
        }

    rows = [
        row(1, "A", "10.00", "10.00"),
        row(2, "C", "7.00", "22.00"),  # printed before B, which was made first
        row(2, "B", "5.00", "15.00"),
        row(3, "D", "1.00", "23.00"),
    ]
    facts = Facts()
    txns, wrong = _build_transactions(rows, MissingCounts(), facts=facts)
    assert [txn.description for txn in txns] == ["A", "C", "B", "D"]  # kept as printed
    assert (wrong, facts.out_of_order) == (0, 2)

    # Eight rows of one day printed newest first, between rows in the usual order.
    balances = [100 + 7 * number for number in range(1, 9)]
    day = [row(2, f"N{b}", "7.00", f"{b}.00") for b in reversed(balances)]
    several = [row(1, "A", "100.00", "100.00"), *day, row(3, "Z", "1.00", "157.00")]
    facts = Facts()
    _, wrong = _build_transactions(several, MissingCounts(), facts=facts)
    assert (wrong, facts.out_of_order) == (0, 8)

    facts = Facts()  # the same at the end of the statement
    _, wrong = _build_transactions(rows[:3], MissingCounts(), facts=facts)
    assert (wrong, facts.out_of_order) == (0, 2)

    rows[1]["balance"] = "22.50"  # a misread figure is still a break
    facts = Facts()
    _, wrong = _build_transactions(rows, MissingCounts(), facts=facts)
    assert wrong > 0 and facts.out_of_order == 0


def test_the_balance_does_not_run_on_into_a_second_statement_in_the_same_file() -> None:
    from app.pipeline.parsers.parser import NEW_STATEMENT, _starts_statement

    first = "Account No: 99000000123\nStatement period 01/01/2026 to 31/01/2026"
    periods: list[tuple[date, date]] = []
    assert not _starts_statement(first, periods)
    assert not _starts_statement(first, periods)  # the same heading on the next page
    assert _starts_statement(first.replace("01/2026", "03/2026"), periods)

    def row(day: str, credit: str, balance: str) -> dict[str, str]:
        return {"date": day, "description": "X", "credit": credit, "balance": balance}

    rows = [
        row("05/01/2026", "10.00", "10.00"),
        row("06/01/2026", "5.00", "15.00"),
        {NEW_STATEMENT: "1"},
        row("03/03/2026", "1.00", "90.00"),  # February is not in the file
        row("04/03/2026", "2.00", "92.00"),
    ]
    txns, wrong = _build_transactions(rows, MissingCounts())
    assert (len(txns), wrong) == (4, 0)
    del rows[2]
    assert _build_transactions(rows, MissingCounts())[1] == 1


def test_an_amount_below_one_rupee_printed_without_its_zero() -> None:
    assert parse_money(".35") == (35, None)
    assert parse_money("INR.99") == (99, None)
    assert parse_money("-.50") == (50, "D")
    assert parse_money("Rs.50") == (5000, None)
    assert parse_money("Rs.500.00") == (50000, None)
    assert parse_money("1,234.50Cr") == (123450, "C")


def test_an_overdrawn_balance_printed_without_a_sign_is_below_zero() -> None:
    def row(text: str, field: str, amount: str, balance: str) -> dict[str, str]:
        return {"date": "05/01/2026", "description": text, field: amount, "balance": balance}

    rows = [
        row("A", "credit", "100.00", "100.00"),
        row("B", "debit", "130.00", "30.00"),  # 30 overdrawn
        row("C", "debit", "20.00", "50.00"),  # 50 overdrawn
        row("D", "credit", "60.00", "10.00"),
    ]
    txns, wrong = _build_transactions(rows, MissingCounts())
    assert [txn.balance for txn in txns] == [10000, -3000, -5000, 1000] and wrong == 0

    # Money in and the same money out, printed in the other order, is not an overdraft:
    # 50 + 100 in = 150, then 100 out = 50, with the second row printed first.
    rows = [
        row("A", "credit", "50.00", "50.00"),
        row("C", "debit", "100.00", "50.00"),
        row("B", "credit", "100.00", "150.00"),
        row("D", "credit", "1.00", "51.00"),
    ]
    txns, wrong = _build_transactions(rows, MissingCounts())
    assert [txn.balance for txn in txns] == [5000, 5000, 15000, 5100] and wrong == 0


def test_a_row_with_both_a_withdrawal_and_a_deposit_holds_the_totals() -> None:
    from app.pipeline.parsers.parser import _totals_lines

    rows = [
        {"date": "01/01/2026", "description": "A", "credit": "100.00", "balance": "100.00"},
        {"description": "Number of entries", "debit": "1", "credit": "1"},
        {"description": "Turnover", "debit": "30.00", "credit": "100.00"},
    ]
    assert _totals_lines(rows) == ["Total Debits 30.00", "Total Credits 100.00"]


def test_boxed_rows_without_column_lines_are_read_by_the_columns_of_the_heading(
    tmp_path: Path,
) -> None:
    """Only the heading has lines between its columns. In each row the date and the time are
    on two lines, and the amounts on a line between them."""
    from reportlab.pdfgen.canvas import Canvas

    edges = (40, 125, 325, 395, 475, 560)
    path = tmp_path / "boxed.pdf"
    canvas = Canvas(str(path))
    canvas.drawString(50, 800, "SYNTHETIC BANK   Account No: 99000000123")
    for step in range(5):  # a heading and three rows, 30 high
        canvas.line(edges[0], 760 - 30 * step, edges[-1], 760 - 30 * step)
    for x in (edges[0], edges[-1]):
        canvas.line(x, 760, x, 640)
    for x in edges[1:-1]:
        canvas.line(x, 760, x, 730)
    for x, text in zip(edges, ("Date", "Particulars", "Debit", "Credit", "Balance"), strict=False):
        canvas.drawString(x + 5, 742, text)
    balance = 0
    for number in (1, 2, 3):
        top = 760 - 30 * number
        balance += 10 * number
        canvas.setFontSize(8)
        canvas.drawString(edges[0] + 5, top - 10, f"{number:02d}-Jan-2026")
        canvas.drawString(edges[1] + 5, top - 10, f"UPI/P{number}/first")
        canvas.drawString(edges[3] + 5, top - 15, f"{10 * number}.00")
        canvas.drawString(edges[4] + 5, top - 15, f"{balance}.00")
        canvas.drawString(edges[0] + 5, top - 20, "10:11:12")
        canvas.drawString(edges[1] + 5, top - 20, "second")
    canvas.save()

    parsed = parse_statement(path)
    (account,) = parsed.accounts
    assert [txn.amount for txn in account.txns] == [1000, 2000, 3000]
    assert [txn.booking_date.day for txn in account.txns] == [1, 2, 3]
    assert "first" in account.txns[0].description and "second" in account.txns[0].description
    assert (parsed.mismatches, parsed.missing.amount, parsed.facts.checked) == (0, 0, 2)


def test_rows_above_a_heading_that_is_repeated_in_the_middle_of_a_page_are_kept(
    tmp_path: Path,
) -> None:
    """The bank's own pages run on across the pages of the PDF, as when its site is printed."""
    from reportlab.pdfgen.canvas import Canvas

    places = (40, 110, 290, 400, 490)
    path = tmp_path / "running.pdf"
    canvas = Canvas(str(path))
    canvas.setFontSize(9)
    balance = 0

    def heading(y: float) -> None:
        canvas.drawString(40, y + 30, "SYNTHETIC BANK   Account No: 99000000123")
        for x, text in zip(
            places, ("DATE", "PARTICULARS", "WITHDRAWALS", "DEPOSITS", "BALANCE"), strict=True
        ):
            canvas.drawString(x, y, text)

    def row(y: float, number: int) -> None:
        nonlocal balance
        balance += 10 * number
        cells = (
            f"{number:02d}-01-2026",
            f"UPI/P{number}",
            "",
            f"{10 * number}.00",
            f"{balance}.00Cr",
        )
        for x, text in zip(places, cells, strict=True):
            canvas.drawString(x, y, text)

    heading(760)
    row(740, 1)
    row(725, 2)
    canvas.showPage()
    canvas.setFontSize(9)
    row(800, 3)
    row(785, 4)
    heading(700)
    row(680, 5)
    row(665, 6)
    canvas.save()

    parsed = parse_statement(path)
    (account,) = parsed.accounts
    assert [txn.description for txn in account.txns] == [f"UPI/P{n}" for n in range(1, 7)]
    assert (parsed.mismatches, parsed.facts.checked) == (0, 5)


def test_a_stray_number_beside_the_amount_is_not_the_amount() -> None:
    rows = [
        {"date": "01/01/2026", "description": "A", "credit": "100.00", "balance": "100.00"},
        {
            "date": "02/01/2026",
            "description": "B",
            "debit": "7",
            "credit": "25.50",
            "balance": "125.50",
        },
        {
            "date": "03/01/2026",
            "description": "C",
            "debit": "5.50",
            "credit": "412",
            "balance": "120.00",
        },
    ]
    txns, wrong = _build_transactions(rows, MissingCounts())
    assert [txn.amount for txn in txns] == [10000, 2550, -550] and wrong == 0


def test_boxes_of_different_heights_around_each_text_are_not_rows(tmp_path: Path) -> None:
    """Each text has its own box, as tall as the text is: the boxes of the dates end higher
    than those of the narrations, so they make no rows."""
    from reportlab.pdfgen.canvas import Canvas

    edges = (40, 120, 330, 410, 480, 560)
    path = tmp_path / "ragged.pdf"
    canvas = Canvas(str(path))
    canvas.setFontSize(8)
    canvas.drawString(50, 800, "SYNTHETIC BANK   Account No: 99000000123")
    names = ("Date", "Description", "Withdrawals", "Deposits", "Balance")
    for left, right, text in zip(edges, edges[1:], names, strict=False):
        canvas.rect(left, 740, right - left, 20)
        canvas.drawString(left + 3, 747, text)
    balance, top = 0, 740.0
    for number in range(1, 6):
        balance += 10 * number
        heights = (14, 40, 0, 12, 14)  # the narration has three lines
        cells = (
            f"2026-01-{number:02d}",
            f"UPI/P{number}",
            "",
            f"{10 * number}.00",
            f"{balance}.00",
        )
        for left, right, text, height in zip(edges, edges[1:], cells, heights, strict=False):
            if text:
                canvas.rect(left, top - height, right - left, height)
                canvas.drawString(left + 3, top - 10, text)
        canvas.drawString(edges[1] + 3, top - 22, "to someone")
        canvas.drawString(edges[1] + 3, top - 34, "for something")
        top -= 40
    canvas.save()

    parsed = parse_statement(path)
    (account,) = parsed.accounts
    assert [txn.amount for txn in account.txns] == [1000 * n for n in range(1, 6)]
    assert (parsed.mismatches, parsed.facts.checked) == (0, 4)
    assert "someone" in account.txns[0].description


def test_a_line_about_the_account_is_not_the_heading_of_the_table(tmp_path: Path) -> None:
    """ "Date : ...  Balance : ...  Amount : ..." stands above the real heading."""
    from reportlab.pdfgen.canvas import Canvas

    places = (40, 110, 290, 400, 490)
    path = tmp_path / "about.pdf"
    canvas = Canvas(str(path))
    canvas.setFontSize(9)
    canvas.drawString(40, 800, "SYNTHETIC BANK   Account No: 99000000123")
    canvas.drawString(40, 785, "Date : 05/02/2026   Cleared Balance : 60.00Cr   Lien Amount : 0.00")
    for x, text in zip(places, ("Date", "Details", "Debit", "Credit", "Balance"), strict=True):
        canvas.drawString(x, 760, text)
    balance = 0
    for number in (1, 2, 3):
        balance += 10 * number
        cells = (
            f"{number:02d}/01/2026",
            f"UPI/P{number}",
            "",
            f"{10 * number}.00",
            f"{balance}.00Cr",
        )
        for x, text in zip(places, cells, strict=True):
            canvas.drawString(x, 760 - 15 * number, text)
    canvas.save()

    parsed = parse_statement(path)
    (account,) = parsed.accounts
    assert [txn.amount for txn in account.txns] == [1000, 2000, 3000]
    assert parsed.facts.headings == ["Date", "Details", "Debit", "Credit", "Balance"]


def test_an_amount_printed_in_the_other_column_goes_the_way_the_balance_moves() -> None:
    from app.pipeline.statement import Facts

    def row(day: int, column: str, amount: str, balance: str) -> dict[str, str]:
        return {
            "date": f"{day:02d}/01/2026",
            "description": "X",
            column: amount,
            "balance": balance,
        }

    rows = [
        row(1, "credit", "100.00", "100.00"),
        row(2, "credit", "30.00", "70.00"),  # money going out, printed under deposits
        row(3, "credit", "5.00", "75.00"),
        row(4, "debit", "20.00", "56.00"),  # a figure that fits neither way is still a break
    ]
    facts = Facts()
    txns, wrong = _build_transactions(rows, MissingCounts(), facts=facts)
    assert [txn.amount for txn in txns] == [10000, -3000, 500, -2000]
    assert (wrong, facts.direction_from_balance) == (1, 1)


def test_a_page_that_does_not_go_on_from_the_one_before_starts_afresh(tmp_path: Path) -> None:
    """Carried forward 60.00, brought forward 500.00: pages are missing between the two. The
    rows after the gap are checked from there, and the gap is counted."""
    from reportlab.pdfgen.canvas import Canvas

    places = (40, 110, 290, 400, 490)
    path = tmp_path / "gap.pdf"
    canvas = Canvas(str(path))

    def page(first: int, opening: int, brought: str) -> int:
        canvas.setFontSize(9)
        canvas.drawString(40, 800, "SYNTHETIC BANK   Account No: 99000000123")
        for x, text in zip(places, ("Date", "Details", "Debit", "Credit", "Balance"), strict=True):
            canvas.drawString(x, 770, text)
        if brought:
            canvas.drawString(110, 755, f"BROUGHT FORWARD : {brought}")
        balance = opening
        for line, number in enumerate(range(first, first + 3), start=1):
            balance += 10 * number
            cells = (
                f"{number:02d}/01/2026",
                f"UPI/P{number}",
                "",
                f"{10 * number}.00",
                f"{balance}.00Cr",
            )
            for x, text in zip(places, cells, strict=True):
                canvas.drawString(x, 755 - 15 * line, text)
        canvas.drawString(110, 680, f"CARRIED FORWARD : {balance}.00Cr")
        canvas.showPage()
        return balance

    carried = page(1, 0, "")
    assert carried == 60
    page(4, 500, "500.00Cr")
    canvas.save()

    parsed = parse_statement(path)
    (account,) = parsed.accounts
    assert [txn.balance for txn in account.txns][2:4] == [6000, 54000]
    assert (parsed.mismatches, parsed.facts.page_gaps) == (0, 1)


def test_a_balance_wrapped_to_the_start_of_the_next_line_belongs_to_its_row(tmp_path: Path) -> None:
    from reportlab.pdfgen.canvas import Canvas

    places = (40, 110, 290, 400, 490)
    path = tmp_path / "wrapped_balance.pdf"
    canvas = Canvas(str(path))
    canvas.setFontSize(9)
    canvas.drawString(40, 800, "SYNTHETIC BANK   Account No: 99000000123")
    for x, text in zip(places, ("Date", "Details", "Debit", "Credit", "Balance"), strict=True):
        canvas.drawString(x, 770, text)
    balance = 0
    for number in (1, 2, 3):
        balance += 10 * number
        y = 770 - 30 * number
        cells = (f"{number:02d}/01/2026", f"UPI/P{number}", "", f"{10 * number}.00")
        for x, text in zip(places, cells, strict=False):
            canvas.drawString(x, y, text)
        canvas.drawString(40, y - 10, f"{balance}.00Cr")  # too long for the line above
    canvas.save()

    parsed = parse_statement(path)
    (account,) = parsed.accounts
    assert [(txn.amount, txn.balance) for txn in account.txns] == [
        (1000, 1000),
        (2000, 3000),
        (3000, 6000),
    ]
    assert "Cr" not in "".join(txn.description for txn in account.txns)


def test_a_note_in_the_table_and_a_print_stamp_are_not_rows_that_were_lost() -> None:
    from app.pipeline.parsers.tables import Column, _word_row

    missing = MissingCounts()
    note = {"date": "01/01/2026", "description": "RATE 3.000 - 3.500", "debit": "", "credit": ""}
    _build_transactions([note | {"balance": ""}], missing)
    assert missing.amount == 0
    _build_transactions([{"date": "01/01/2026", "description": "UPI/P1"}], missing)
    assert missing.amount == 1  # a row read by position, with no figure found: that is a loss

    columns = [
        Column("date", 40, 90, "Date"),
        Column("description", 100, 200, "Details"),
        Column("balance", 220, 270, "Balance"),
    ]

    def words(*texts: str) -> list[dict[str, object]]:
        return [
            {"text": text, "x0": 40 + 60 * place, "x1": 90 + 60 * place, "top": 10, "bottom": 20}
            for place, text in enumerate(texts)
        ]

    assert _word_row(words("01/01/2026", "10:15:30", "SYNTHETIC", "BANK"), columns) is None
    assert _word_row(words("01/01/2026", "10:15:30", "UPI/P1", "25.00"), columns) is not None


def test_amounts_printed_a_line_below_the_date_belong_to_that_row(tmp_path: Path) -> None:
    from reportlab.pdfgen.canvas import Canvas

    places = (40, 110, 290, 400, 490)
    path = tmp_path / "amounts_below.pdf"
    canvas = Canvas(str(path))
    canvas.setFontSize(9)
    canvas.drawString(40, 800, "SYNTHETIC BANK   Account No: 99000000123")
    for x, text in zip(places, ("Date", "Particulars", "Debit", "Credit", "Balance"), strict=True):
        canvas.drawString(x, 770, text)
    balance = 0
    for number in (1, 2, 3):
        balance += 10 * number
        y = 770 - 30 * number
        canvas.drawString(40, y, f"{number:02d}-Jan-26")
        canvas.drawString(110, y, f"UPI/P{number}")
        for x, text in zip(places[2:], ("-", f"{10 * number}.00", f"{balance}.00"), strict=True):
            canvas.drawString(x, y - 5, text)  # the figures stand a little lower
        canvas.drawString(110, y - 10, "/REF")
    canvas.save()

    parsed = parse_statement(path)
    (account,) = parsed.accounts
    assert [(txn.amount, txn.balance) for txn in account.txns] == [
        (1000, 1000),
        (2000, 3000),
        (3000, 6000),
    ]
    assert parsed.missing.amount == 0


def test_a_table_printed_without_a_heading_is_read_by_its_dates_and_balances(
    tmp_path: Path,
) -> None:
    """No column heading anywhere: each row is a date, text, an amount and the balance. The
    balance brought forward tells which way the first amount went."""
    from reportlab.pdfgen.canvas import Canvas

    path = tmp_path / "no_heading.pdf"
    canvas = Canvas(str(path))
    canvas.setFontSize(9)
    canvas.drawString(40, 800, "SYNTHETIC BANK   Account No: 99000000123")
    canvas.drawString(110, 770, "B/F")
    canvas.drawRightString(520, 770, "100.00Cr")
    balance = 100
    for number, change in enumerate((10, -20, 30, -40, 50, 60), start=1):
        balance += change
        y = 770 - 25 * number
        canvas.drawString(40, y, f"{number:02d}-01-2026")
        canvas.drawString(110, y, f"UPI/P{number}")
        canvas.drawRightString(400, y, f"{abs(change)}.00")
        canvas.drawRightString(520, y, f"{balance}.00Cr")
        canvas.drawString(110, y - 10, "/REF")
    canvas.save()

    parsed = parse_statement(path)
    (account,) = parsed.accounts
    assert [txn.amount for txn in account.txns] == [1000, -2000, 3000, -4000, 5000, 6000]
    assert (parsed.mismatches, parsed.missing.type, parsed.facts.checked) == (0, 0, 6)
    assert account.txns[1].description.startswith("UPI/P2")


def test_the_printed_opening_balance_shows_which_way_the_first_amount_went() -> None:
    def row(day: int, amount: str, balance: str) -> dict[str, str]:
        return {
            "date": f"{day:02d}/01/2026",
            "description": "X",
            "amount": amount,
            "balance": balance,
        }

    rows = [row(1, "30.00", "70.00"), row(2, "5.00", "75.00")]
    missing = MissingCounts()
    txns, wrong = _build_transactions(rows, missing, openings=[100_00])
    assert [txn.amount for txn in txns] == [-3000, 500] and (wrong, missing.type) == (0, 0)

    missing = MissingCounts()  # an opening balance that does not fit says nothing
    txns, _ = _build_transactions(rows, missing, openings=[1_00])
    assert [txn.amount for txn in txns] == [500] and missing.type == 1


def test_an_amount_printed_as_one_word_with_a_long_narration_is_found_by_the_balance() -> None:
    from app.pipeline.statement import Facts

    def row(day: int, text: str, balance: str, credit: str = "") -> dict[str, str]:
        made = {"date": f"{day:02d}/01/2026", "description": text, "balance": balance}
        return made | ({"credit": credit} if credit else {})

    rows = [
        row(1, "UPI/P1", "2,000.00", credit="2,000.00"),
        row(2, "UPI/7001234/SHOP/99011,250.50\nMORE", "749.50"),  # ...9901 and 1,250.50 out
        row(3, "UPI/P3", "759.50", credit="10.00"),
        row(4, "UPI/7001234/SHOP/45.00", "999.00"),  # these figures are not the change
        row(5, "UPI/700/SHOP1,/X20Y0.00", "2,199.00"),  # 1,200.00 printed over "/SHOP/XY"
    ]
    facts, missing = Facts(), MissingCounts()
    txns, wrong = _build_transactions(rows, missing, facts=facts)
    assert [txn.amount for txn in txns] == [200000, -125050, 1000, 120000]
    assert txns[1].description == "UPI/7001234/SHOP/9901 MORE"
    assert txns[3].description == "UPI/700/SHOP/XY"
    assert (wrong, missing.amount, facts.amount_in_text) == (0, 1, 2)


def test_a_row_of_nothing_but_zeros_is_left_out_and_is_not_a_balance() -> None:
    from app.pipeline.statement import Facts

    def row(day: int, text: str, **figures: str) -> dict[str, str]:
        return {"date": f"{day:02d}/01/2026", "description": text} | figures

    rows = [
        row(1, "UPI/P1", credit="50.00", balance="50.00"),
        row(2, "CHARGES", balance="0.00"),  # the amount of a charge that was not taken
        row(3, "UPI/P3", debit="20.00", balance="30.00"),
        row(4, "NOTHING", credit="0.00", balance="0.00"),
        row(5, "UPI/P5", credit="5.00", balance="35.00"),
    ]
    facts, missing = Facts(), MissingCounts()
    txns, wrong = _build_transactions(rows, missing, facts=facts)
    assert [txn.amount for txn in txns] == [5000, -2000, 500]
    assert (wrong, missing.amount, facts.zero_rows, facts.checked) == (0, 0, 2, 2)

    # If the account really went to zero there, the rows around it do not add up: a break.
    rows[2] = row(3, "UPI/P3", credit="20.00", balance="20.00")
    _, wrong = _build_transactions(rows[:3], MissingCounts())
    assert wrong == 1


def test_a_payment_taken_back_at_once_is_printed_with_one_balance_and_is_no_break() -> None:
    from app.pipeline.statement import Facts

    def row(day: int, column: str, amount: str, balance: str) -> dict[str, str]:
        return {
            "date": f"{day:02d}/01/2026",
            "description": "X",
            column: amount,
            "balance": balance,
        }

    rows = [
        row(1, "credit", "100.00", "100.00"),
        row(2, "debit", "40.00", "100.00"),  # failed, and
        row(2, "credit", "40.00", "100.00"),  # given back: the balance never showed it
        row(3, "debit", "10.00", "90.00"),
    ]
    facts = Facts()
    txns, wrong = _build_transactions(rows, MissingCounts(), facts=facts)
    assert [txn.amount for txn in txns] == [10000, -4000, 4000, -1000]
    assert (wrong, facts.undone_at_once) == (0, 2)

    rows[2] = row(2, "credit", "30.00", "100.00")  # not the same amount: still breaks
    _, wrong = _build_transactions(rows, MissingCounts())
    assert wrong == 2


def test_one_balance_that_is_not_of_the_series_is_not_a_break_if_the_amounts_add_up() -> None:
    from app.pipeline.statement import Facts

    def row(day: int, column: str, amount: str, balance: str) -> dict[str, str]:
        return {
            "date": f"{day:02d}/01/2026",
            "description": "X",
            column: amount,
            "balance": balance,
        }

    rows = [
        row(1, "credit", "100.00", "100.00"),
        row(2, "debit", "40.00", "7.31"),  # some other figure; 60.00 would be the balance
        row(3, "credit", "5.00", "65.00"),  # 100 - 40 + 5: nothing is missing
        row(4, "debit", "10.00", "55.00"),
    ]
    facts = Facts()
    txns, wrong = _build_transactions(rows, MissingCounts(), facts=facts)
    assert [txn.balance for txn in txns] == [10000, 731, 6500, 5500]  # kept as printed
    assert (wrong, facts.odd_balances) == (0, 1)

    rows[2] = row(3, "credit", "5.00", "64.00")  # now a rupee is missing: breaks
    rows[3] = row(4, "debit", "10.00", "54.00")
    _, wrong = _build_transactions(rows, MissingCounts())
    assert wrong == 2


def test_rows_under_the_heading_of_another_table_are_not_transactions_that_were_lost() -> None:
    rows = [
        {"date": "01/01/2026", "description": "UPI/P1", "credit": "50.00", "balance": "50.00"},
        {"date": "Deposit Type", "description": "Account Number", "debit": "Maturity Date",
         "credit": "ROI (%)", "balance": "Balance"},
        {"date": "FD", "description": "9900000012", "debit": "01-01-2027", "credit": "7.10",
         "balance": "1,00,000.00 Cr"},
        {"date": "02/01/2026", "description": "UPI/P2", "debit": "20.00", "balance": "30.00"},
    ]  # fmt: skip
    missing = MissingCounts()
    txns, wrong = _build_transactions(rows, missing)
    assert [txn.amount for txn in txns] == [5000, -2000]
    assert (wrong, missing.start_date, missing.amount) == (0, 0, 0)

    # A further statement that begins after that other table is still seen to begin.
    from app.pipeline.parsers.parser import NEW_STATEMENT
    from app.pipeline.statement import Facts

    later = {"date": "01/02/2026", "description": "UPI/P9", "credit": "5.00", "balance": "905.00"}
    facts = Facts()
    _, wrong = _build_transactions(
        [*rows[:3], {NEW_STATEMENT: "1"}, later], MissingCounts(), facts=facts
    )
    assert (wrong, facts.restarts) == (0, 1)


def test_an_address_beside_its_label_that_is_part_of_no_block_does_not_stop_the_reading() -> None:
    from app.pipeline.parsers.holder import Segment, _labelled_address

    def word(text: str, x0: float, top: float) -> dict[str, object]:
        return {"text": text, "x0": x0, "x1": x0 + 6 * len(text), "top": top, "bottom": top + 9}

    lines = [
        [word("Address", 40, 100), word("12 SAMPLE ROAD", 120, 100), word("IFSC", 400, 100)],
        [word("SAMPLE TOWN", 120, 112)],
    ]
    segments = [Segment(40, 100, "Address"), Segment(120, 100, "12 SAMPLE ROAD")]
    assert _labelled_address(lines, segments, blocks=[]).startswith("12 SAMPLE ROAD")


def test_amounts_printed_without_their_zeros_and_notes_beside_an_unmoved_balance() -> None:
    from app.pipeline.statement import Facts

    def row(day: int, text: str, balance: str, **more: str) -> dict[str, str]:
        return {"date": f"{day:02d}/01/2026", "description": text, "balance": balance} | more

    rows = [
        row(1, "UPI/P1", "2000.00", credit="2000.00"),
        row(2, "UPI/7001234/SHOP 500\nMORE", "1500.00"),  # 500 out, printed as "500"
        row(3, "UPI/7001234/SHOP 12.5", "1512.50"),
        row(4, "LIMIT CHANGED TO Rs.5000.000", "1512.50"),  # the balance did not move: a note
        row(5, "UPI/7001234/SHOP 77", "1500.00"),  # 77 is not the change of 12.50
        {"date": "06/01/2026", "description": "0.00 0.00 3.5000"},  # totals under the table
    ]
    facts, missing = Facts(), MissingCounts()
    txns, wrong = _build_transactions(rows, missing, facts=facts)
    assert [txn.amount for txn in txns] == [200000, -50000, 1250]
    assert txns[1].description == "UPI/7001234/SHOP MORE"
    assert (wrong, missing.amount, facts.amount_in_text, facts.notes) == (0, 1, 2, 1)


def test_rows_of_an_earlier_period_after_later_ones_begin_another_statement() -> None:
    from app.pipeline.statement import Facts

    def row(month: int, column: str, amount: str, balance: str) -> dict[str, str]:
        return {
            "date": f"05/{month:02d}/2026",
            "description": "X",
            column: amount,
            "balance": balance,
        }

    rows = [
        row(3, "credit", "100.00", "100.00"),
        row(4, "debit", "40.00", "60.00"),
        row(1, "credit", "5.00", "905.00"),  # January after April: another statement
        row(2, "debit", "5.00", "900.00"),
    ]
    facts = Facts()
    _, wrong = _build_transactions(rows, MissingCounts(), facts=facts)
    assert (wrong, facts.restarts, facts.checked) == (0, 1, 2)

    opening = {"date": "01/03/2026", "description": "", "balance": "0.00"}
    missing = MissingCounts()  # a first line with a date and a balance only: where it starts
    txns, wrong = _build_transactions([opening, *rows[:2]], missing)
    assert (len(txns), wrong, missing.amount) == (2, 0, 0)

    rows[2] = row(5, "credit", "5.00", "905.00")  # later in time: that is a break
    _, wrong = _build_transactions(rows[:3], MissingCounts())
    assert wrong == 1


def test_the_first_amount_without_its_zeros_is_found_from_the_printed_opening_balance() -> None:
    rows = [
        {"date": "01/01/2026", "description": "UPI/7001234/SHOP 500", "balance": "1500.00"},
        {"date": "02/01/2026", "description": "UPI/P2", "credit": "10.00", "balance": "1510.00"},
    ]
    missing = MissingCounts()
    txns, wrong = _build_transactions(rows, missing, openings=[7_00, 2000_00])
    assert [txn.amount for txn in txns] == [-50000, 1000]
    assert (wrong, missing.amount, txns[0].description) == (0, 0, "UPI/7001234/SHOP")


def test_control_characters_in_a_pdf_are_not_part_of_the_text() -> None:
    from app.pipeline.parsers.tables import CONTROL

    assert CONTROL.sub("", "UPI/\x02P1\x1f\tX\nY") == "UPI/P1\tX\nY"


def test_a_table_without_a_heading_in_large_print_is_read_though_its_balances_waver(
    tmp_path: Path,
) -> None:
    """In large print the right edges of the balances are some points apart, and one balance
    stands out of line. The table is still a table."""
    from reportlab.pdfgen.canvas import Canvas

    path = tmp_path / "large_print.pdf"
    canvas = Canvas(str(path), pagesize=(1800, 1200))
    canvas.setFontSize(20)
    canvas.drawString(40, 1150, "SYNTHETIC BANK   Account No: 99000000123")
    # No balance is brought forward: money out ends at one place and money in at another,
    # as the balances of the later rows show, and that tells which way the first row went.
    balance, changes = 100, (10, -20, 30, -40, 50, 60, -5, 15, 25, -35, 45, 55)
    waver = (0, -4, 3, -2, 5, 1, -5, 2, 14, -3, 4, -1)
    for number, change in enumerate(changes, start=1):
        balance += change
        y = 1100 - 40 * number
        canvas.drawString(40, y, f"{number:02d}-01-2026")
        canvas.drawString(300, y, f"UPI/P{number}")
        canvas.drawRightString(900 if change < 0 else 1100, y, f"{abs(change)}.00")
        canvas.drawRightString(1400 + waver[number - 1], y, f"{balance}.00CR")
    canvas.save()

    parsed = parse_statement(path)
    (account,) = parsed.accounts
    assert [txn.amount for txn in account.txns] == [change * 100 for change in changes]
    assert (parsed.mismatches, parsed.missing.type, parsed.facts.checked) == (0, 0, 11)


def test_an_amount_below_a_rupee_printed_without_its_zeros_is_read() -> None:
    from app.pipeline.parsers.values import parse_money, rounding_slack

    assert parse_money(".9(Dr)") == (90, "D")
    assert parse_money(".05") == (5, None)
    assert parse_money("Rs.5") == (500, None)
    assert rounding_slack(".9(Dr)") == 5

    # Every amount is printed rounded to one decimal; the balances give it to the paisa.
    rows = [
        {"date": "01/01/2026", "description": "A", "amount": "10.5(Cr)", "balance": "110.5(Cr)"},
        {"date": "02/01/2026", "description": "B", "amount": ".9(Dr)", "balance": "109.61(Cr)"},
        {"date": "03/01/2026", "description": "C", "amount": "9.6(Dr)", "balance": "100(Cr)"},
        {"date": "04/01/2026", "description": "D", "amount": ".0(Cr)", "balance": "100.03(Cr)"},
    ]
    missing = MissingCounts()
    txns, wrong = _build_transactions(rows, missing)
    assert [txn.amount for txn in txns] == [1050, -89, -961, 3]
    assert (wrong, missing.amount) == (0, 0)


def test_a_row_printed_some_rows_after_its_place_is_not_a_break() -> None:
    """Interest entered late under an earlier date: its balance belongs four rows higher."""

    def row(day: int, credit: str, balance: str) -> dict[str, str]:
        return {"date": f"{day:02d}/01/2026", "description": "X", "credit": credit} | {
            "balance": balance
        }

    rows = [row(1, "10.00", "110.00")]  # the interest of 7.00 belongs after this: 117.00
    rows += [row(2, "10.00", f"{117 + 10 * number}.00") for number in range(1, 9)]
    rows += [row(1, "7.00", "117.00"), row(3, "50.00", "247.00"), row(4, "60.00", "307.00")]
    facts = Facts()
    txns, wrong = _build_transactions(rows, MissingCounts(), facts=facts)
    assert (len(txns), wrong, facts.out_of_order) == (12, 0, 1)

    # The same where a page begins there, with the balance brought forward: 117.00.
    from app.pipeline.parsers.parser import NEW_STATEMENT, OPENING

    paged = [rows[0], {NEW_STATEMENT: "1"}, {OPENING: "117.00"}, *rows[1:]]
    assert _build_transactions(paged, MissingCounts())[1] == 0
    # Or the late row is the first of a page, which brings forward the balance before it.
    paged = [*rows[:9], {NEW_STATEMENT: "1"}, {OPENING: "110.00"}, *rows[9:]]
    assert _build_transactions(paged, MissingCounts())[1] == 0

    # A row that fits nowhere is still a break.
    rows[9] = row(1, "7.00", "118.00")
    assert _build_transactions(rows, MissingCounts())[1] > 0


def test_a_row_printed_again_on_the_next_page_is_one_transaction() -> None:
    def row(page: str, description: str, debit: str, balance: str) -> dict[str, str]:
        return {"date": "01/01/2026", "description": description, "debit": debit} | {
            "credit": "0.00",
            "balance": balance,
            "page": page,
        }

    rows = [
        row("1", "UPI/P1", "10.00", "90.00"),
        row("1", "UPI/P2 LONG NARR", "20.00", "70.00"),
        row("2", "ATION", "20.00", "70.00"),
        row("2", "UPI/P3", "20.00", "50.00"),
    ]
    facts = Facts()
    txns, wrong = _build_transactions(rows, MissingCounts(), facts=facts)
    assert [txn.amount for txn in txns] == [-1000, -2000, -2000]
    assert (wrong, facts.notes, txns[1].description) == (0, 1, "UPI/P2 LONG NARR ATION")

    # A row with a narration of its own is another transaction, whatever its balance says.
    rows[2]["description"] = "UPI/P9 ANOTHER PAYMENT"
    assert len(_build_transactions(rows, MissingCounts())[0]) == 4


def test_paise_printed_apart_from_the_rupees_stay_with_them() -> None:
    rows = [
        {"date": "01/01/2026", "description": "A", "credit": "10.00", "balance": "12,34,567 .89"},
        {
            "date": "01/01/2026",
            "description": "B",
            "credit": "12,34,567 .11",
            "balance": "24,69,135.00",
        },
    ]
    txns, wrong = _build_transactions(rows, MissingCounts())
    assert ([txn.amount for txn in txns], wrong) == ([1000, 123456711], 0)


def test_figures_of_a_narration_in_the_amount_cell_are_not_the_amount() -> None:
    rows = [
        {"date": "01/01/2026", "description": "A", "debit": "10.00", "balance": "5,990.00"},
        {"date": "01/01/2026", "description": "B", "debit": "12/ 1,234.56", "balance": "4,755.44"},
    ]
    txns, wrong = _build_transactions(rows, MissingCounts())
    assert ([txn.amount for txn in txns], wrong) == ([-1000, -123456], 0)

    # Printed onto the amount without a space: the balance tells where the amount begins.
    rows[1]["debit"] = "12/345678901,234.56"
    txns, wrong = _build_transactions(rows, MissingCounts())
    assert ([txn.amount for txn in txns], wrong) == ([-1000, -123456], 0)
    from app.pipeline.parsers.parser import _ends_with

    assert not _ends_with("1,500.00", 50000) and not _ends_with("1500.00 Dr", -50000)
    assert _ends_with("12/345678901,234.56", 123456)
    rows[1]["balance"] = "4,000.00"  # the cell does not end with this change: a break
    assert _build_transactions(rows, MissingCounts())[1] == 1


def test_a_booking_date_with_its_value_date_in_brackets_is_one_row(tmp_path: Path) -> None:
    """A drawn table whose first cell holds "01-Jan-26" and under it "(02-Jan-26)"."""
    from reportlab.lib import colors
    from reportlab.platypus import SimpleDocTemplate, Table, TableStyle

    data = [["Date(Value\nDate)", "Particulars", "Debit(Rs)", "Credit(Rs)", "Balance(Rs)"]]
    balance = 1000
    for number in range(1, 7):
        balance -= 10 * number
        day = f"{number:02d}-Jan-26\n({number + 1:02d}-Jan-26)"
        data.append([day, f"UPI/P{number}\n/REF", f"{10 * number}.00", "-", f"{balance}.00"])
    path = tmp_path / "bracketed.pdf"
    table = Table(data)
    table.setStyle(TableStyle([("GRID", (0, 0), (-1, -1), 0.5, colors.black)]))
    SimpleDocTemplate(str(path)).build([table])

    parsed = parse_statement(path)
    (account,) = parsed.accounts
    assert [txn.amount for txn in account.txns] == [-1000, -2000, -3000, -4000, -5000, -6000]
    assert (parsed.mismatches, parsed.facts.readers) == (0, ["grid"])
    assert account.txns[0].booking_date.day == 1
    assert account.txns[0].value_date is not None and account.txns[0].value_date.day == 2


def test_an_amount_and_balance_without_zeros_are_found_at_the_end_of_the_narration() -> None:
    rows = [
        {"date": "01/01/2026", "description": "UPI/1/A", "debit": "10.50", "balance": "700.50"},
        {"date": "02/01/2026", "description": "UPI/7001234/SHOP 500 200.5\nB/REF"},
        {"date": "03/01/2026", "description": "UPI/3/C 12 34"},  # these do not add up
    ]
    missing = MissingCounts()
    missing.amount = 2  # as _draft counts the two rows without an amount
    txns, wrong = _build_transactions(rows, missing)
    assert [(txn.amount, txn.balance) for txn in txns] == [(-1050, 70050), (-50000, 20050)]
    assert (wrong, txns[1].description) == (0, "UPI/7001234/SHOP B/REF")


@pytest.mark.parametrize(
    ("text", "number"),
    [
        ("ACCOUNT NO :SB-500100200300400\nACCOUNT TYPE :", "500100200300400"),
        ("ACCOUNT NO(15 digit):500100200300400", "500100200300400"),
        ("Customer ID: 70012345\nAccount Statement for 500100200300400", "500100200300400"),
        # two columns read as lines: the number stands alone above its label
        (
            "Customer ID : 700123456 Branch Name :\n: 500100200300400\nAccount No : 12 TEST ROAD",
            "500100200300400",
        ),
        # a small table: headings, then the row
        (
            "Account Summary\nAccount No. Account Type Balance\n500100200300 Savings 10.00",
            "500100200300",
        ),
        ("Customer ID : 700123456\nIFSC Code : TEST0001234", ""),  # no label, no number
        ("Account No : 12 TEST ROAD\nPhone 9876543210", ""),  # a phone number is not it
    ],
)
def test_account_number_where_the_label_and_number_are_apart(text: str, number: str) -> None:
    assert find_account_number(text) == number


def test_a_heading_printed_as_two_wide_apart_words_is_one_column() -> None:
    from app.pipeline.parsers.tables import _heading_columns

    def word(text: str, x0: float, x1: float) -> dict[str, object]:
        return {"text": text, "x0": x0, "x1": x1, "top": 320.0, "bottom": 328.0}

    line = [
        word("Date", 22, 46),
        word("Instr", 95, 125),
        word("No", 131, 143),
        word("Particulars", 183, 249),
        word("Debits", 420, 468),
        word("Credits", 498, 552),
        word("Balance", 582, 636),
    ]
    columns = _heading_columns([line])
    assert [column.field for column in columns] == [
        "date",
        "ref",
        "description",
        "debit",
        "credit",
        "balance",
    ]
    assert (columns[1].x0, columns[1].x1) == (95, 143)
    # "No" far from the heading before it, or after a heading of two words, stays apart
    far = [word("Date", 22, 46), word("Code", 60, 80), word("No", 131, 143)]
    assert len(_heading_columns([far + line[3:]])) == 7


def test_only_a_labelled_number_starts_another_account() -> None:
    from app.pipeline.parsers.parser import _starts_account

    first = [("Account Summary\nAccount No. Account Type\n500100200300 Savings", [])]
    # a later page whose text happens to hold a label and, on the next line, a long number
    assert not _starts_account("Account No. Reference\n900800700600 paid", first)
    assert not _starts_account("Account Statement for 900800700600", first)
    assert _starts_account("Account No: 900800700600", first)
    assert not _starts_account("paid to a/c no (other): 900800700600", first)
    assert not _starts_account("Account No: 500100200300", first)


def test_a_statement_that_prints_every_row_on_two_lines() -> None:
    def row(description: str, debit: str, balance: str) -> dict[str, str]:
        return {"date": "01/01/2026", "description": description, "debit": debit} | {
            "credit": "0.00",
            "balance": balance,
            "page": "1",
        }

    rows = []
    for number in range(1, 13):
        balance = f"{1000 - 10 * number}.00"
        rows.append(row(f"UPI/DR/P{number}/TEST", "10.00", balance))
        rows.append(row(f"USER{number}/PAYMENT", "10.00", balance))
    facts = Facts()
    txns, wrong = _build_transactions(rows, MissingCounts(), facts=facts)
    assert (len(txns), wrong, facts.notes) == (12, 0, 12)
    assert txns[0].description == "UPI/DR/P1/TEST USER1/PAYMENT"

    # A few such pairs in an ordinary statement are left alone: each has its own narration.
    few = [row(f"UPI/DR/Q{n}/TEST", "10.00", f"{1000 - 10 * n}.00") for n in range(1, 60)]
    few[30:30] = [row("UPI/DR/ANOTHER/PAYMENT", "10.00", "700.00")]
    assert len(_build_transactions(few, MissingCounts())[0]) == 60


@pytest.mark.parametrize(
    "text",
    [
        # the name on the line under "Name & Address", beside the account number
        "Name & Address : Customer ID : 100200 Branch : TESTTOWN\n"
        "TEST USER Account Number : 500100200300 IFSC : TEST0001234",
        # written in small letters beside the account number
        "Account Statement\nTest User Account No. 500100200300\nAccount Type Savings",
        "CUSTOMER DETAILS :TEST USER\n12 TEST STREET",
        "TEST USER\nJoint Holder:- -\n12 TEST STREET\nCustomer ID: 100200",
        # labels and values of two columns run together where the name was looked for by place
        "Name : TEST USER Branch Name : TESTTOWN\n@Holder: : ***200 : TEST USER : 12 TEST STREET",
        "Testland Bank\nTEST USER\nDate: 01 Jan 2026\nAccount Number : 500100200300",
        "Customer : TEST USER Customer Id : AB100\nName T\n@Holder: : TEST USER",
        "Account Statement\nTEST USER\nAccount Number: 500100200300 Customer ID: 100200",
        "TEST USER\nS/O: TEST FATHER,12\n,TEST STREET\nAccount Number:500100200300",
        # a title tells more than a place beside the account number
        "City : TESTTOWN 500001\nMR TEST USER\nTESTSTATE INDIA Account No : 500100200300",
    ],
)
def test_holder_name_in_further_layouts(text: str) -> None:
    assert read_profile(text).name.upper().removeprefix("MR ") == "TEST USER"


def test_words_of_a_heading_beside_the_account_number_are_not_a_name() -> None:
    assert read_profile("Savings Account No. 500100200300\nBalance 10.00").name == ""


def test_narrations_that_begin_one_line_above_their_date() -> None:
    def dated(top: float, day: str, amount: str, balance: str) -> list[dict[str, object]]:
        return _line(top, (day, 27), (amount, 340), (balance, 530))

    # Lines of a narration are 10 apart; the date stands between the first two, however many
    # lines there are. Read as centred, the long narrations would spill into their neighbours.
    lines = [
        HEADING,
        _line(30, ("CASH", 107)),
        dated(35, "01-01-2026", "15.00", "115.00"),
        _line(40, ("DEPOSIT", 107)),
        _line(50, ("NEFT-AB1-", 107)),
        dated(55, "02-01-2026", "5.00", "120.00"),
        _line(60, ("TEST USER-", 107)),
        _line(70, ("AB123-", 107)),
        _line(80, ("SALARY", 107)),
        _line(90, ("UPI/CR/2", 107)),
        dated(95, "03-01-2026", "1.00", "121.00"),
        _line(100, ("/TEST", 107)),
        _line(110, ("/SHOP", 107)),
        _line(120, ("ATM", 107)),
        dated(125, "04-01-2026", "2.00", "123.00"),
        _line(130, ("CASH", 107)),
    ]
    rows = _read_words(lines, Memory()).rows
    assert [row["description"] for row in rows] == [
        "CASH\nDEPOSIT",
        "NEFT-AB1-\nTEST USER-\nAB123-\nSALARY",
        "UPI/CR/2\n/TEST\n/SHOP",
        "ATM\nCASH",
    ]


def test_name_under_a_column_heading_of_a_small_table() -> None:
    lines = [
        _line(100, ("Customer Details", 50)),
        _line(128, ("Name", 76), ("Holder Type", 271), ("Customer ID", 417)),
        _line(156, ("DEMO PERSON", 76), ("Primary Holder", 271), ("AB100200", 417)),
    ]
    assert find_details(lines)["Holder"] == "DEMO PERSON"


def test_name_and_address_under_one_label() -> None:
    lines = [
        _line(106, ("Name & Address :", 25), ("Customer ID :", 200), ("100200", 260)),
        _line(126, ("DEMO PERSON", 25), ("Account Number :", 183), ("500100200300", 270)),
        _line(146, ("1-SAMPLE-STREET", 25), ("Account Open", 198), ("01-01-2020", 260)),
        _line(166, ("TESTCITY 500001", 25), ("Account Type :", 195), ("SB", 260)),
        _line(250, ("STATEMENT OF ACCOUNT", 150)),
    ]
    details = find_details(lines)
    assert details["Holder"] == "DEMO PERSON"
    assert details["Address block"] == "DEMO PERSON 1-SAMPLE-STREET TESTCITY 500001"


def test_address_keeps_the_name_printed_above_it() -> None:
    text = "Account Number : 500100200300\n@Address block: TEST USER 12 TEST STREET TESTCITY 500001"
    profile = read_profile(f"{text}\n@Address heading: TEST USER")
    assert (profile.name, profile.address) == (
        "TEST USER",
        "TEST USER 12 TEST STREET TESTCITY 500001",
    )
