"""Turn one statement PDF into accounts with normalized, balance-checked transactions."""

import re
from collections.abc import Sequence
from dataclasses import dataclass
from datetime import date
from itertools import pairwise, permutations
from pathlib import Path

import pdfplumber

from app.pipeline.parsers.profile import find_account_number, read_profile, statement_period
from app.pipeline.parsers.summary import disagreements, is_summary_line, printed_figures
from app.pipeline.parsers.tables import SPLIT_WORD, Memory, Row, read_page
from app.pipeline.parsers.values import (
    PLAIN_MONEY,
    heading_field,
    parse_date,
    parse_money,
    rounding_slack,
    signed_money,
)
from app.pipeline.pdf_inspection import MIN_TEXT_CHARS
from app.pipeline.statement import Account, Facts, MissingCounts, ParsedFile, Txn

PAGE = "page"  # a row's page number, kept beside its columns
MONEY_COLUMNS = ("debit", "credit", "amount", "balance")
OPENING = "opening"  # a row that only holds the balance brought forward to a page
NEW_STATEMENT = "new statement"  # a row that only marks where a further statement begins
Step = tuple[int | None, int, int | None]  # the balance before a row, its amount, its balance
DECIMALS = re.compile(r"\d\.\d{2}(?!\d)")
TOTALS = re.compile(r"\W*(grand |sub ?|page )?totals?\W*", re.I)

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
    minus: bool  # the amount has a minus sign although its column or Dr/Cr gives the direction
    slack: int = 0  # paise that the amount may be off, as it is printed rounded
    undated: bool = False  # no date is printed; it has the date of the row before
    starts_statement: bool = False  # the first row of a further statement in the same file
    opening: int | None = None  # the balance brought forward, printed above this row
    zero: bool = False  # all its figures are 0.00: no money moved
    lost: bool = False  # no amount was found for it, and it was counted as lost
    printed: str = ""  # the amount cell as it is printed


def read_sections(
    path: Path, password: str = ""
) -> tuple[list[tuple[str, list[Row]]], Memory, list[str]]:
    """The text above each account's table with its rows, each row marked with its page."""
    sections: list[tuple[str, list[Row]]] = []
    memory = Memory()
    readers: list[str] = []
    periods: list[tuple[date, date]] = []  # of the statements of the account being read
    forward: int | None = None  # the balance carried forward at the foot of the page before
    with pdfplumber.open(path, password=password) as pdf:
        for page in pdf.pages:
            result = read_page(page, memory)
            if sum(1 for char in page.chars if char["text"].strip()) >= MIN_TEXT_CHARS:
                memory.text_pages += 1
            elif page.images:
                memory.image_pages += 1
            readers.append(result.reader if result.rows else "none")
            for row in [*result.before, *result.rows]:
                row[PAGE] = str(page.page_number)
            if sections:
                sections[-1][1].extend(result.before)
            if result.preamble is not None and _starts_account(result.preamble, sections):
                sections.append((result.preamble, []))
                periods = []
            if result.preamble is not None and _starts_statement(result.preamble, periods):
                sections[-1][1].append({NEW_STATEMENT: "1"})
            brought = signed_money(result.brought)
            if sections and None not in (forward, brought) and forward != brought:
                # The bank's own figures say that this page does not go on from the last one:
                # pages are missing, or another statement begins.
                sections[-1][1].append({NEW_STATEMENT: "1"})
                memory.page_gaps += 1
            forward = signed_money(result.forward) if result.rows else None
            if sections and brought is not None and result.rows:
                sections[-1][1].append({OPENING: result.brought})
            if result.carried and sections and sections[-1][1]:
                last = sections[-1][1][-1]
                last["description"] = f"{last.get('description', '')}\n{result.carried}"
            if sections:
                rows = sections[-1][1]
                if rows and result.rows and _is_cut_date(rows[-1], result.rows[0]):
                    rows[-1]["date"] += result.rows.pop(0)["date"]
                rows.extend(result.rows)
            page.close()
    return sections, memory, readers


def parse_statement(path: Path, password: str = "") -> ParsedFile:
    sections, memory, readers = read_sections(path, password)
    missing = MissingCounts()
    facts = Facts(readers, memory.heading, memory.characters, memory.text_pages, memory.image_pages)
    facts.page_gaps = memory.page_gaps
    accounts, mismatches = [], 0
    for preamble, rows in sections:
        memory.summary += _totals_lines(rows)
        profile = read_profile(preamble)
        openings = printed_figures(memory.summary).get("opening", []) if len(sections) == 1 else []
        txns, wrong = _build_transactions(rows, missing, profile.aggregator, facts, openings)
        if txns:
            accounts.append(Account(profile, txns))
            mismatches += wrong
    if len(accounts) == 1:
        facts.wrong_figures = disagreements(accounts[0].txns, printed_figures(memory.summary))
    return ParsedFile(accounts, missing, mismatches, facts)


def _is_cut_date(last: Row, first: Row) -> bool:
    """Whether a wrapped date is cut by the end of the page: "2026-" is the date of the last row
    and "03-12" stands alone at the top of the next page."""
    start, rest = last.get("date", "").strip(), first.get("date", "").strip()
    alone = {name for name, text in first.items() if text.strip()} <= {"date", PAGE}
    return bool(
        alone
        and re.fullmatch(r"\d{1,4}[-/.](\d{1,2}[-/.])?", start)
        and re.fullmatch(r"[\d\-/.]{2,8}", rest)
        and parse_date(start + rest)
    )


def _is_another_heading(row: Row) -> bool:
    """A row of column headings in the middle of the rows: another table begins there."""
    cells = [text for name, text in row.items() if name != PAGE and text.strip()]
    if len(cells) < 4 or any(re.search(r"\d", text) for text in cells):
        return False  # a heading has a name in each column, and no figure
    return any(heading_field(text) for text in cells)


def _is_totals(row: Row) -> bool:
    return any(TOTALS.fullmatch(text) for name, text in row.items() if name != PAGE)


def _totals_lines(rows: list[Row]) -> list[str]:
    """The totals printed in a row of the table itself, as lines to check the rows against:
    a row without a date that is called "Total", or that has an amount under withdrawals and
    one under deposits, which no transaction has."""
    lines = []
    for row in rows:
        if parse_date(row.get("date", "")):
            continue
        both = all(DECIMALS.search(row.get(name, "")) for name in ("debit", "credit"))
        if _is_totals(row) or both and not row.get("balance", "").strip():
            lines += [
                f"{label} {row[name]}"
                for name, label in (("debit", "Total Debits"), ("credit", "Total Credits"))
                if DECIMALS.search(row.get(name, "")) and parse_money(row[name])
            ]
    return lines


def _starts_account(preamble: str, sections: list[tuple[str, list[Row]]]) -> bool:
    if not sections:
        return True
    number = find_account_number(preamble, labelled_only=True)
    return bool(number) and number != find_account_number(sections[-1][0])


def _starts_statement(preamble: str, periods: list[tuple[date, date]]) -> bool:
    """Whether the text above a table begins another statement of the same account: a file
    can hold several, each with its own period, and the balance does not run on between them."""
    period = statement_period(preamble)
    if not period or period in periods:
        return False
    periods.append(period)
    return len(periods) > 1


def _build_transactions(
    rows: list[Row],
    missing: MissingCounts,
    aggregator: bool = False,
    facts: Facts | None = None,
    openings: Sequence[int] = (),
) -> tuple[list[Txn], int]:
    """The transactions of an account's rows, and how many do not follow from the row before.
    `openings` are the opening balances that the statement prints: one of them tells which way
    the first amount went, where the rows themselves do not say."""
    drafts: list[Draft] = []
    fresh = False
    opening: int | None = None
    other_table = False  # under the heading of another table, such as one of deposits
    page: str | None = None  # of the last row taken
    for row in rows:
        dated = parse_date(row.get("date", "")) or parse_date(row.get("value_date", ""))
        marks = NEW_STATEMENT in row or OPENING in row  # not a row of any table
        other_table = not dated and not marks and (other_table or _is_another_heading(row))
        if other_table:
            continue
        if NEW_STATEMENT in row:
            fresh = True
        elif OPENING in row:
            opening = signed_money(row[OPENING])
        elif draft := _draft(row, missing, drafts[-1] if drafts else None):
            if drafts and row.get(PAGE) != page and _is_repeated(draft, drafts[-1]):
                # The last row of a page, printed again where the next page begins: had the
                # same money moved twice, the balance would have moved too.
                if draft.description not in drafts[-1].description:
                    drafts[-1].description += f"\n{draft.description}"
                if facts:
                    facts.notes += 1
                continue
            page = row.get(PAGE)
            draft.starts_statement, fresh = fresh, False
            draft.opening, opening = opening, None
            drafts.append(draft)
    drafts = _without_second_lines(drafts, facts)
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
    steps: list[Step] = []
    days: list[date] = []  # of the rows in `steps`
    sound = True  # whether the row before followed from the one before it
    for index, draft in enumerate(drafts):
        if draft.lost and previous is None and not txns:
            # The first row: one of the opening balances that the statement prints may show
            # which figures at the end of its narration are the amount.
            previous = next((o for o in openings if _amount_in_text(draft, o)), None)
            if previous is not None:
                missing.amount -= 1
                draft.lost = False
                if facts:
                    facts.amount_in_text += 1
        if draft.lost and (
            _amount_in_text(draft, previous) or _amount_and_balance_in_text(draft, previous)
        ):
            missing.amount -= 1  # it was counted as lost when no amount stood in a column
            if facts:
                facts.amount_in_text += 1
        elif draft.lost and previous is not None and draft.balance == previous:
            missing.amount -= 1  # the balance did not move: a note, and no amount was lost
            if facts:
                facts.notes += 1
        elif draft.lost and previous is None and not txns and draft.balance is not None:
            missing.amount -= 1  # before the first transaction: the balance it starts from
        if draft.zero:
            if facts:
                facts.zero_rows += 1
            continue
        if draft.is_marker or draft.amount is None:
            previous = draft.balance if draft.balance is not None else previous
            continue
        if draft.starts_statement and draft.direction and previous is not None:
            if draft.balance is None or previous + draft.direction * draft.amount != draft.balance:
                previous = None  # the statement before ended earlier, or this one is older
                if facts:
                    facts.restarts += 1
        if previous is None:
            previous = draft.opening  # the balance that the page says was brought forward
        if previous is None and not txns and not draft.direction and draft.balance is not None:
            fits = [o for o in openings if abs(draft.balance - o) == draft.amount]
            previous = fits[0] if fits else None
        amount = _signed_amount(draft, previous)
        if amount is None:
            missing.type += 1
            previous = draft.balance
            continue
        if previous is not None and draft.balance is not None:
            # An overdrawn balance printed without its sign: the amount shows it is below zero,
            # and the row after it goes on from there.
            below = draft.direction and draft.balance > 0 and previous + amount == -draft.balance
            if below and _goes_on_from(-draft.balance, drafts[index + 1 :]):
                draft.balance = -draft.balance
                if facts:
                    facts.overdrawn_unsigned += 1
            change = draft.balance - previous
            # Printed in the other column: the balance shows which way the money went, if
            # the rows around it add up. Rows printed newest first can look the same.
            other_way = amount and change == -amount and draft.direction and sound
            if other_way and _goes_on_either_way(draft.balance, drafts[index + 1 :]):
                amount = change
                if facts:
                    facts.direction_from_balance += 1
            if amount != change and change * amount > 0 and _ends_with(draft.printed, change):
                amount = change  # figures of the narration are printed onto the amount
                if facts:
                    facts.amount_in_text += 1
            if amount != change and abs(change - amount) <= draft.slack:
                amount = change  # printed rounded: the balances show the amount to the paisa
            mismatches += amount != change
            sound = amount == change
            if facts:
                facts.checked += 1
        else:
            sound = True
        steps.append((previous, amount, draft.balance))
        days.append(draft.booking_date)
        txns.append(_transaction(draft, amount, missing, aggregator))
        previous = draft.balance if draft.balance is not None else _add(previous, amount)
    undone = _undone_at_once(steps) if mismatches else set()
    odd = _odd_balances(steps, undone) if mismatches else set()
    ordered, moved = _printed_out_of_order(steps, undone | odd) if mismatches else (set(), 0)
    if mismatches:
        apart, late = _printed_apart(steps, undone | odd | ordered)
        ordered, moved = ordered | apart, moved + late
    older = _older_statements(steps, days, undone | odd | ordered) if mismatches else set()
    if facts:
        facts.out_of_order += moved
        facts.undone_at_once += len(undone)
        facts.odd_balances += len(odd) // 2
        facts.restarts += len(older)
        facts.checked -= len(older)
    return txns, mismatches - len(ordered) - len(undone) - len(odd) - len(older)


def _older_statements(steps: list[Step], days: list[date], settled: set[int]) -> set[int]:
    """Rows where another statement, of an earlier period, begins without a heading of its
    own: the row is dated before the row above it and its balance does not follow from that
    row, while the rows on both sides of the place add up. The rows of one statement run
    forward in time, so this is not a row that was misread."""

    def broken(index: int) -> bool:
        before, amount, balance = steps[index]
        fits = before is None or balance is None or before + amount == balance
        return not fits and index not in settled

    return {
        index
        for index in range(1, len(steps))
        if broken(index)
        and days[index] < days[index - 1]
        and not broken(index - 1)
        and (index + 1 == len(steps) or not broken(index + 1))
    }


def _amount_in_text(draft: Draft, previous: int | None) -> bool:
    """A narration so long that it runs into the amount is printed as one word with it, or
    over it, so that the characters of the two are mixed. The balances show how much the
    amount is; if a line of the narration ends with just those figures, between a few other
    characters at most, they are the amount, and are taken off the narration."""
    if previous is None or draft.balance is None or draft.balance == previous:
        return False
    change = draft.balance - previous
    figures = f"{abs(change) // 100}.{abs(change) % 100:02d}"
    # Some banks leave the zeros off: "500" and "12.5". Such an amount is a word of its own.
    short = figures[:-3] if figures.endswith(".00") else figures[:-1] if figures[-1] == "0" else ""
    lines = draft.description.split("\n")
    for number, line in enumerate(lines):
        kept = None
        if re.search(r"\d$", line) and "." in line[-len(figures) - 12 :]:
            kept = _without_figures(line, figures)
        if kept is None and short and line.replace(",", "").endswith(f" {short}"):
            kept = line[: line.rindex(" ")]
        if kept is None:
            continue
        lines[number] = kept
        draft.description = "\n".join(lines)
        draft.amount, draft.direction = abs(change), 1 if change > 0 else -1
        return True
    return False


TWO_FIGURES = re.compile(r"(?:^|\s)(\d[\d,]*(?:\.\d{1,2})?)\s+(\d[\d,]*(?:\.\d{1,2})?)$")


def _amount_and_balance_in_text(draft: Draft, previous: int | None) -> bool:
    """Where a statement leaves the zeros off, "500 1200" at the end of a line of the
    narration does not look like money and stays in it. If the second figure is the balance
    before with the first added or taken off, they are the amount and the new balance."""
    if previous is None or draft.balance is not None:
        return False
    lines = draft.description.split("\n")
    for number, line in enumerate(lines):
        found = TWO_FIGURES.search(line)
        amount, balance = (parse_money(text) for text in found.groups()) if found else (None, None)
        if not amount or not balance or not amount[0]:
            continue
        for direction in (1, -1):
            if previous + direction * amount[0] == balance[0]:
                lines[number] = line[: found.start()] if found else line
                draft.description = "\n".join(lines)
                draft.amount, draft.direction, draft.balance = amount[0], direction, balance[0]
                return True
    return False


def _without_figures(line: str, figures: str) -> str | None:
    """The line without these figures, which end it in this order, with commas between them
    and at most a few characters of the narration among them; None if they do not."""
    wanted = list(figures)
    kept: list[str] = []
    position = len(line)
    while wanted and position and len(kept) <= len(figures) + 6:
        position -= 1
        char = line[position]
        if char == wanted[-1]:
            wanted.pop()
        elif char != "," or len(wanted) == len(figures):
            kept.append(char)
    if wanted or line[-1] != figures[-1]:  # the amount is what ends the line
        return None
    return line[:position] + "".join(reversed(kept))


def _goes_on_from(balance: int, later: list[Draft]) -> bool:
    """Whether the next transaction follows from this balance, to one below zero or above."""
    after = next((draft for draft in later if not draft.is_marker and draft.amount), None)
    if after is None or after.balance is None or not after.direction or after.amount is None:
        return False
    return abs(after.balance) == abs(balance + after.direction * after.amount)


def _goes_on_either_way(balance: int, later: list[Draft]) -> bool:
    """Whether the next transaction moves on from this balance by its own amount."""
    after = next((draft for draft in later if not draft.is_marker and draft.amount), None)
    if after is None or after.balance is None or after.amount is None:
        return after is None
    return abs(after.balance - balance) == after.amount


def _undone_at_once(steps: list[Step]) -> set[int]:
    """Rows of a payment that was taken back at once: the amount out and the same amount in,
    one after the other, both printed with the balance as it was before and is after. No
    balance was printed for the moment between them, so neither row adds up by itself."""
    found: set[int] = set()
    for index, (first, second) in enumerate(pairwise(steps)):
        before, amount, balance = first
        if (
            before is not None
            and index not in found
            and amount
            and second[1] == -amount
            and balance == before == second[2]
        ):
            found |= {index, index + 1}
    return found


def _odd_balances(steps: list[Step], settled: set[int]) -> set[int]:
    """Rows beside which another figure than the running balance is printed, and the rows
    after them. The balance before such a row, its amount and the next row's amount give
    exactly the balance printed beside the next row: so no amount is wrong and no row is
    missing, only that one printed balance does not belong to the series."""
    found: set[int] = set()
    for index, (first, second) in enumerate(pairwise(steps)):
        before, amount, balance = first
        if index in settled or index in found or index + 1 in settled:
            continue
        if before is None or balance is None or before + amount == balance:
            continue
        if before + amount + second[1] == second[2]:
            found |= {index, index + 1}
    return found


def _printed_out_of_order(steps: list[Step], settled: set[int]) -> tuple[set[int], int]:
    """Breaks that are only the order of printing: a few neighbouring rows which, taken in
    another order, each give the balance printed beside them and lead on to the next row.
    Returns those breaks and the number of rows concerned. The rows stay as printed."""
    broken = [
        before is not None
        and balance is not None
        and before + amount != balance
        and index not in settled
        for index, (before, amount, balance) in enumerate(steps)
    ]
    explained: set[int] = set()
    moved = index = 0
    while index < len(steps):
        size = _window(steps, index) if broken[index] else 0
        if size:
            explained |= {
                at for at in range(index, min(index + size + 1, len(steps))) if broken[at]
            }
            moved += size
        index += size + 1 if size else 1
    return explained, moved


def _printed_apart(steps: list[Step], settled: set[int], reach: int = 40) -> tuple[set[int], int]:
    """Breaks that are one row printed some rows away from its place, such as interest that
    is entered late under an earlier date; and how many such rows. Taken out, the rows around
    it follow one another; put where its balance belongs, it follows the row before and leads
    on to the next. Each of these is an exact sum, so the amounts are proven. The rows stay
    as printed.

    A page may start from a balance brought forward that is not the balance of the row above
    (a joint): then the row itself, or the row that is missing there, is not a break, but the
    sums are the same."""

    def fits(before: int | None, row: Step) -> bool:
        return before is not None and row[2] is not None and before + row[1] == row[2]

    def broken(index: int) -> bool:
        before, amount, balance = steps[index]
        open_ = before is not None and balance is not None and before + amount != balance
        return open_ and index not in settled and index not in explained

    def joint(index: int) -> bool:
        above, brought = steps[index - 1][2], steps[index][0]
        return None not in (above, brought) and above != brought

    explained: set[int] = set()
    rows = 0
    for place in range(1, len(steps)):
        gap = joint(place)
        if not broken(place) and not gap:
            continue
        above = steps[place - 1][2]
        for other in range(place + 2, min(place + reach, len(steps))):
            if not broken(other) and not joint(other):
                continue
            late, after = steps[other], steps[other + 1 : other + 2]
            goes_on = all(fits(steps[other - 1][2], row) for row in after)
            # The row at `other` belongs before the row at `place`.
            belongs = fits(above, late) and (
                late[2] == steps[place][0] if gap else fits(late[2], steps[place])
            )
            if belongs and goes_on:
                found = {place, other, other + 1}
            elif (  # The row at `place` belongs before the row at `other`: printed early.
                broken(place)
                and broken(other)
                and fits(steps[place][0], steps[place + 1])
                and fits(steps[other][0], steps[place])
                and fits(steps[place][2], steps[other])
            ):
                found = {place, place + 1, other}
            else:
                continue
            explained |= {index for index in found if index < len(steps) and broken(index)}
            rows += 1
            break
    return explained, rows


def _window(steps: list[Step], start: int) -> int:
    """How many rows from this one on have to be put in another order for the balances to
    follow; 0 if no order of up to five rows does it, nor up to thirty rows backwards."""
    for size in range(2, 31):
        rows, after = steps[start : start + size], steps[start + size : start + size + 1]
        if len(rows) < size:
            return 0
        unbroken = all(row[0] == above[2] for above, row in pairwise([*rows, *after]))
        if not unbroken or any(row[2] is None for row in [*rows, *after]):
            continue
        # Any order of a few rows; of more rows, only the whole day printed newest first.
        for order in permutations(rows) if size < 6 else [tuple(reversed(rows))]:
            chain = [rows[0][0], *(row[2] for row in order)]
            follows = all(
                before is not None and before + row[1] == row[2]
                for before, row in zip(chain, [*order, *after], strict=False)
            )
            if follows:
                return size
    return 0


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
    """A "DEBIT" of -500, or -500 in the withdrawals column, is money coming back, unless the
    bank prints a minus on every debit."""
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
    printed = row.get("debit") or row.get("credit") or row.get("amount") or ""
    if amount is None and balance is not None and before and before.balance is not None:
        # An amount so small that it is printed, rounded, as "0.0": the balances show it.
        change = balance - before.balance
        if parse_money(printed) and 0 < abs(change) <= rounding_slack(printed):
            amount, direction = abs(change), 1 if change > 0 else -1
    undated = booking_date is None
    if booking_date is None:
        totals = (
            re.match(r"\W*(grand )?total", description, re.I)
            or _is_totals(row)
            or any(is_summary_line(text) for text in row.values())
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
    # A row of a drawn table whose amount and balance cells are all there and all empty is a
    # note of the bank's, such as a change of the interest rate: nothing of it was lost.
    note = balance is None and all(row.get(name) == "" for name in ("debit", "credit", "balance"))
    # A row whose only figures are 0.00 moved no money. It is left out, and its 0.00 is not
    # taken for a balance: the rows around it must add up without it.
    figures = [parse_money(row.get(name, "")) for name in MONEY_COLUMNS]
    zero = amount is None and not is_marker and [f[0] for f in figures if f] in ([0], [0, 0])
    # A line of nothing but figures under the table is a line of totals or rates.
    note = note or re.fullmatch(r"[\d.,\s%]+", description) is not None
    lost = amount is None and not is_marker and not note and not zero
    missing.amount += lost
    return Draft(
        booking_date,
        value_date,
        description or row.get("ref", ""),
        amount,
        direction,
        balance,
        is_marker,
        bool(re.search(r"\d[T ]\d{1,2}:\d{2}", row.get("date", ""))),
        bool(
            re.match(r"\s*-\s*\d", row.get("amount", ""))
            if row.get("type")
            else re.match(r"\s*-\s*\d", row.get("debit") or row.get("credit") or "")
        ),
        rounding_slack(printed),
        undated,
        zero=zero,
        lost=lost,
        printed=printed,
    )


def _ends_with(printed: str, change: int) -> bool:
    """Whether the amount cell ends with just the figures of this change in the balance,
    after other figures: "12/345678901,234.56" for a change of 1,234.56."""
    if WHOLE_AMOUNT.fullmatch(printed.strip()):
        return False  # "1,500.00" is an amount, not 500.00 with a figure before it
    figures = f"{abs(change) // 100}.{abs(change) % 100:02d}"
    digits = re.sub(r"[^\d.]", "", printed)
    return len(digits) > len(figures) and digits.endswith(figures) and "." not in digits[:-3]


WHOLE_AMOUNT = re.compile(
    r"[-+(]?\s*(?:₹|rs\.?|inr)?\s*(?:\d+|\d{1,3}(?:,\d{2,3})+)\.\d{2}\)?\s*-?\s*\(?(?:cr|dr)?\.?\)?",
    re.I,
)


def _without_second_lines(drafts: list[Draft], facts: Facts | None) -> list[Draft]:
    """Some statements print each row on two lines and repeat the date, the amount and the
    balance on the second. Had the same money moved again, the balance would have moved too,
    so where a large part of all rows repeat the row above, the repeats are second lines:
    their text is the rest of the narration."""
    repeats = [
        index
        for index in range(1, len(drafts))
        if drafts[index].amount
        and drafts[index].balance is not None
        and not drafts[index].is_marker
        and _same_figures(drafts[index], drafts[index - 1])
    ]
    if len(repeats) < 10 or 4 * len(repeats) < len(drafts):
        return drafts
    kept: list[Draft] = []
    second = set(repeats)
    for index, draft in enumerate(drafts):
        if index in second and kept:
            if draft.description and draft.description not in kept[-1].description:
                kept[-1].description += f"\n{draft.description}"
        else:
            kept.append(draft)
    if facts:
        facts.notes += len(repeats)
    return kept


def _same_figures(draft: Draft, last: Draft) -> bool:
    return (draft.booking_date, draft.amount, draft.direction, draft.balance) == (
        last.booking_date,
        last.amount,
        last.direction,
        last.balance,
    )


def _is_repeated(draft: Draft, last: Draft) -> bool:
    same = (draft.booking_date, draft.amount, draft.direction, draft.balance) == (
        last.booking_date,
        last.amount,
        last.direction,
        last.balance,
    )
    # What is printed again is the end of the narration that did not fit on the page: a few
    # characters. A second row with a narration of its own is another transaction.
    rest = len(draft.description) <= 12 and 3 * len(draft.description) <= len(last.description)
    return bool(same and rest and draft.amount and draft.balance is not None)


def _figures(text: str) -> str:
    """An amount cell without the figures of a narration that ran into it: of "12/ 1,234.56"
    the amount is the figure with paise, when it comes last and the others have none."""
    found = list(PLAIN_MONEY.finditer(text))
    paise_apart = found and found[-1].group().lstrip("-+ ").startswith(".")  # "1,234 .56"
    if (
        len(found) > 1
        and not paise_apart
        and "." in found[-1].group()
        and ("." not in text[: found[-1].start()])
    ):
        return text[found[-1].start() :]
    return text


def _amount(row: Row) -> tuple[int | None, int]:
    debit, credit = (parse_money(_figures(row.get(name, ""))) for name in ("debit", "credit"))
    if debit and credit and debit[0] and credit[0]:
        # Something from the column beside them, such as a branch code, has strayed into one
        # of the two: the amount is the one printed with paise.
        whole = [not DECIMALS.search(row.get(name, "")) for name in ("debit", "credit")]
        if whole == [True, False]:
            debit = None
        elif whole == [False, True]:
            credit = None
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
