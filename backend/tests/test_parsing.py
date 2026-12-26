from datetime import date
from pathlib import Path
from types import SimpleNamespace

import pytest

from app.pipeline.analysis import merge_accounts
from app.pipeline.narration import counterparty, payment_mode
from app.pipeline.parsers.holder import find_details
from app.pipeline.parsers.parser import _build_transactions, _marker, parse_statement
from app.pipeline.parsers.profile import read_profile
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
from app.pipeline.statement import MissingCounts, ParsedFile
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


def test_money() -> None:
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
