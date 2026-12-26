"""Turn one statement PDF into accounts with normalized, balance-checked transactions."""

import re
from dataclasses import dataclass
from datetime import date
from pathlib import Path

import pdfplumber

from app.pipeline.parsers.profile import find_account_number, read_profile
from app.pipeline.parsers.summary import disagreements, is_summary_line, printed_figures
from app.pipeline.parsers.tables import SPLIT_WORD, Memory, Row, read_page
from app.pipeline.parsers.values import parse_date, parse_money, rounding_slack, signed_money
from app.pipeline.pdf_inspection import MIN_TEXT_CHARS
from app.pipeline.statement import Account, Facts, MissingCounts, ParsedFile, Txn

PAGE = "page"  # a row's page number, kept beside its columns

NOT_A_TRANSACTION = re.compile(
    r"^\W*(opening bal|closing bal|balance b/?f|b/?f\b|brought forward|carried forward|c/?f\b)",
    re.I,
)


@dataclass
class Draft:
    booking_date: date
    value_date: date | None
    description: str
    amount: int | None  # without a sign
    direction: int  # 1 credit, -1 debit, 0 not printed
    balance: int | None
    is_marker: bool  # an opening or closing balance line
    has_time: bool
    minus: bool  # Dr or Cr is printed, and the amount also has a minus sign
    slack: int = 0  # paise that the amount may be off, as it is printed rounded
    undated: bool = False  # no date is printed; it has the date of the row before


def read_sections(
    path: Path, password: str = ""
) -> tuple[list[tuple[str, list[Row]]], Memory, list[str]]:
    """The text above each account's table with its rows, each row marked with its page."""
    sections: list[tuple[str, list[Row]]] = []
    memory = Memory()
    readers: list[str] = []
    with pdfplumber.open(path, password=password) as pdf:
        for page in pdf.pages:
            result = read_page(page, memory)
            if sum(1 for char in page.chars if char["text"].strip()) >= MIN_TEXT_CHARS:
                memory.text_pages += 1
            elif page.images:
                memory.image_pages += 1
            readers.append(result.reader if result.rows else "none")
            for row in result.rows:
                row[PAGE] = str(page.page_number)
            if result.preamble is not None and _starts_account(result.preamble, sections):
                sections.append((result.preamble, []))
            if result.carried and sections and sections[-1][1]:
                last = sections[-1][1][-1]
                last["description"] = f"{last.get('description', '')}\n{result.carried}"
            if sections:
                sections[-1][1].extend(result.rows)
            page.close()
    return sections, memory, readers


def parse_statement(path: Path, password: str = "") -> ParsedFile:
    sections, memory, readers = read_sections(path, password)
    missing = MissingCounts()
    facts = Facts(readers, memory.heading, memory.characters, memory.text_pages, memory.image_pages)
    accounts, mismatches = [], 0
    for preamble, rows in sections:
        profile = read_profile(preamble)
        txns, wrong = _build_transactions(rows, missing, profile.aggregator, facts)
        if txns:
            accounts.append(Account(profile, txns))
            mismatches += wrong
    if len(accounts) == 1:
        facts.wrong_figures = disagreements(accounts[0].txns, printed_figures(memory.summary))
    return ParsedFile(accounts, missing, mismatches, facts)


def _starts_account(preamble: str, sections: list[tuple[str, list[Row]]]) -> bool:
    if not sections:
        return True
    number = find_account_number(preamble)
    return bool(number) and number != find_account_number(sections[-1][0])


def _build_transactions(
    rows: list[Row], missing: MissingCounts, aggregator: bool = False, facts: Facts | None = None
) -> tuple[list[Txn], int]:
    drafts: list[Draft] = []
    for row in rows:
        if draft := _draft(row, missing, drafts[-1] if drafts else None):
            drafts.append(draft)
    # Amounts are rounded only where the statement prints every one of them that way.
    if len({draft.slack for draft in drafts if draft.amount is not None}) != 1:
        for draft in drafts:
            draft.slack = 0
    if facts:
        _count_undated(drafts, facts)
    _apply_reversals(drafts)
    if _breaks(list(reversed(drafts))) < _breaks(drafts):  # newest first
        drafts.reverse()
    if not aggregator:  # CRIF keeps the printed dates of Account Aggregator statements
        _settle_dates(drafts)
    txns: list[Txn] = []
    mismatches = 0
    previous: int | None = None
    for draft in drafts:
        if draft.is_marker or draft.amount is None:
            previous = draft.balance if draft.balance is not None else previous
            continue
        amount = _signed_amount(draft, previous)
        if amount is None:
            missing.type += 1
            previous = draft.balance
            continue
        if previous is not None and draft.balance is not None:
            change = draft.balance - previous
            if amount != change and abs(change - amount) <= draft.slack:
                amount = change  # printed rounded: the balances show the amount to the paisa
            mismatches += amount != change
            if facts:
                facts.checked += 1
        txns.append(_transaction(draft, amount, missing, aggregator))
        previous = draft.balance if draft.balance is not None else _add(previous, amount)
    return txns, mismatches


def _count_undated(drafts: list[Draft], facts: Facts) -> None:
    """A row without a date between two rows of the same day is of that day for certain."""
    for index, draft in enumerate(drafts):
        if draft.undated:
            after = drafts[index + 1].booking_date if index + 1 < len(drafts) else None
            facts.dates_from_neighbours += 1
            facts.uncertain_dates += after != draft.booking_date


def _settle_dates(drafts: list[Draft]) -> None:
    """A row dated after the row below it, whose balance shows that it came first, gets the
    date of that row. Otherwise sorting by date would break the running balance."""
    for draft, after in reversed(list(zip(drafts, drafts[1:], strict=False))):
        if (
            draft.booking_date > after.booking_date
            and after.amount
            and None not in (draft.balance, after.balance)
            and abs((after.balance or 0) - (draft.balance or 0)) == after.amount
        ):
            draft.booking_date = after.booking_date


def _apply_reversals(drafts: list[Draft]) -> None:
    """A "DEBIT" of -500 is money coming back, unless the bank prints a minus on every debit."""
    debits = [draft for draft in drafts if draft.direction == -1]
    minus_is_usual = 2 * sum(draft.minus for draft in debits) > len(debits)
    for draft in drafts:
        if draft.minus and not (minus_is_usual and draft.direction == -1):
            draft.direction = -draft.direction


def _add(balance: int | None, amount: int) -> int | None:
    return None if balance is None else balance + amount


def _draft(row: Row, missing: MissingCounts, before: Draft | None = None) -> Draft | None:
    value_date = parse_date(row.get("value_date", ""))
    booking_date = parse_date(row.get("date", "")) or value_date
    amount, direction = _amount(row)
    balance = signed_money(row.get("balance", ""))
    description = row.get("description", "")
    undated = booking_date is None
    if booking_date is None:
        totals = re.match(r"\W*(grand )?total", description, re.I) or any(
            is_summary_line(text) for text in row.values()
        )
        if not amount or balance is None or totals:
            return None
        # A row whose date was lost where the page ends, but whose balance follows from the
        # row before: it is a transaction, made on that row's day or the next row's.
        if not before or before.balance is None or abs(balance - before.balance) != amount:
            missing.start_date += 1
            return None
        booking_date = before.booking_date
    is_marker = bool(NOT_A_TRANSACTION.match(description.replace(SPLIT_WORD, "")))
    if amount is None and not is_marker:
        missing.amount += 1
    return Draft(
        booking_date,
        value_date,
        description or row.get("ref", ""),
        amount,
        direction,
        balance,
        is_marker,
        bool(re.search(r"\d[T ]\d{1,2}:\d{2}", row.get("date", ""))),
        bool(row.get("type") and re.match(r"\s*-\s*\d", row.get("amount", ""))),
        rounding_slack(row.get("debit") or row.get("credit") or row.get("amount") or ""),
        undated,
    )


def _amount(row: Row) -> tuple[int | None, int]:
    debit, credit = parse_money(row.get("debit", "")), parse_money(row.get("credit", ""))
    if debit and debit[0]:
        return debit[0], -1
    if credit and credit[0]:
        return credit[0], 1
    money = parse_money(row.get("amount", ""))
    if not money or not money[0]:
        return None, 0
    return money[0], {"D": -1, "C": 1}.get(_marker(row.get("type", "")) or money[1] or "", 0)


def _marker(text: str) -> str | None:
    """D or C. The end of a long narration can spill into this column and come before the
    type, as in "ry CREDIT", "D CREDIT" or "9DEBIT", so the last whole word wins."""
    found = re.findall(r"(debit|credit)\b", text, re.I) or re.findall(
        r"\b(dr|d|cr|c)\b", text, re.I
    )
    return found[-1][0].upper() if found else None


def _breaks(drafts: list[Draft]) -> int:
    """How many neighbouring rows do not add up, read in this order."""
    pairs = zip(drafts, drafts[1:], strict=False)
    return sum(
        1
        for before, after in pairs
        if after.amount
        and before.balance is not None
        and after.balance is not None
        and abs(after.balance - before.balance) != after.amount
    ) + sum(b.booking_date > a.booking_date for b, a in zip(drafts, drafts[1:], strict=False))


def _signed_amount(draft: Draft, previous: int | None) -> int | None:
    assert draft.amount is not None
    if draft.direction:
        return draft.direction * draft.amount
    if previous is None or draft.balance is None:
        return None
    change = draft.balance - previous  # no Dr/Cr printed: the balance shows the direction
    return change if abs(change) == draft.amount else None


def join_lines(text: str) -> str:
    """Undo line wrapping: a line ends at a space, after punctuation, or inside a long word.

    A word that fits on one line is never split, so if the two halves would fit
    together, there was a space between them.
    """
    lines = text.split("\n")
    width = max(map(len, lines))
    result = lines[0]
    for line in lines[1:]:
        before, after = result.split(" ")[-1], line.split(" ")[0]
        split_word = result.endswith(("-", "/", ":", "@")) or len(before) + len(after) > width
        result += line if split_word else f" {line}"
    return " ".join(result.split())


def _transaction(draft: Draft, amount: int, missing: MissingCounts, aggregator: bool) -> Txn:
    missing.value_date += draft.value_date is None
    missing.balance += draft.balance is None
    missing.timestamp += not draft.has_time
    whole = draft.description.replace(SPLIT_WORD, "")
    spaced, joined = join_lines(whole), whole.replace("\n", "")
    # On a bank's own statement CRIF puts a space wherever a line was wrapped.
    printed = " ".join(draft.description.replace(SPLIT_WORD, " ").split())
    shown = spaced if aggregator else printed
    readings = list(dict.fromkeys([shown, spaced, joined]))
    return Txn(
        draft.booking_date,
        draft.value_date,
        shown,
        amount,
        draft.balance,
        rejoined=spaced,
        search_text=" | ".join(readings) if len(readings) > 1 else "",
    )
