"""Show where one downloaded statement is read wrongly, without showing anything of the customer.

    uv run python -m scripts.inspect_file FILE_ID            where balances break and rows drop
    uv run python -m scripts.inspect_file FILE_ID --page 3   the lines of page 3 with positions
    uv run python -m scripts.inspect_file FILE_ID --rows 3   the rows read from page 3

FILE_ID may be shortened to its first characters. Every letter is printed as "a" and every digit
as "9", except for the words that statements themselves are made of (debit, balance, total...).
Amounts are never printed; a break is described by how the figures relate to each other.
"""

import argparse
import csv
from pathlib import Path
from typing import Any

import pdfplumber

from app.pipeline.parsers import parser as statement_parser
from app.pipeline.parsers.parser import PAGE, Draft, read_sections
from app.pipeline.parsers.tables import Memory, Row, _lines, read_page
from app.pipeline.passwords import password_for
from app.pipeline.statement import MissingCounts
from app.services.masking import mask_text
from app.settings import Settings

FIELDS = (
    "date",
    "value_date",
    "description",
    "ref",
    "type",
    "debit",
    "credit",
    "amount",
    "balance",
)


def find_file(data: Path, start: str) -> tuple[Path, str]:
    with (data / "s3_statements" / "manifest.csv").open(newline="") as handle:
        found = [row for row in csv.DictReader(handle) if row["file_id"].startswith(start)]
    if len(found) != 1:
        raise SystemExit(f"{len(found)} files start with {start}")
    path = data / "s3_statements" / f"{found[0]['file_id']}.{found[0]['extension']}"
    return path, password_for(path.name, data)


def shown(row: Row) -> str:
    cells = [f"{name}={mask_text(row[name])!r}" for name in FIELDS if row.get(name)]
    extra = sorted(set(row) - set(FIELDS) - {PAGE})
    return f"p{row.get(PAGE, '?')} " + " ".join(cells) + (f" +{extra}" if extra else "")


def relation(before: int | None, draft: Draft, after: Draft | None) -> str:
    """How a row's balance differs from what the row before and its own amount give."""
    if before is None or draft.balance is None or draft.amount is None:
        return "nothing to compare"
    change, amount = draft.balance - before, draft.amount
    notes = []
    if abs(change) == amount:
        notes.append("fits")
    if change == 0:
        notes.append("balance unchanged")
    if amount and abs(change) != amount:
        notes.append(f"change is {abs(change) / amount:.4g} x amount")
    if after and after.amount and abs(change) == abs(amount + after.amount):
        notes.append("change = this + next amount")
    if after and after.amount and abs(change) == abs(amount - after.amount):
        notes.append("change = this - next amount")
    if draft.direction and change and (change > 0) != (draft.direction > 0):
        notes.append("direction opposite to the balance")
    if abs(-draft.balance - before) == amount:
        notes.append("fits if the balance had the other sign")
    return ", ".join(notes) or "no simple relation"


def problems(path: Path, password: str, limit: int) -> None:
    sections, memory, readers = read_sections(path, password)
    counts = {name: readers.count(name) for name in dict.fromkeys(readers)}
    print(f"pages by reader: {counts}; accounts found: {len(sections)}")
    print("headings:", [mask_text(text) for text in memory.heading])
    for number, (_preamble, rows) in enumerate(sections, start=1):
        missing = MissingCounts()
        drafts: list[tuple[Draft, Row]] = []
        dropped: list[tuple[str, Row]] = []
        for row in rows:
            before = (missing.amount, missing.start_date)
            draft = statement_parser._draft(row, missing)
            if draft:
                drafts.append((draft, row))
            if before != (missing.amount, missing.start_date):
                reason = "no amount" if missing.amount > before[0] else "no date"
                dropped.append((reason, row))
        print(f"account {number}: {len(rows)} rows, {len(drafts)} with a date")
        for reason, row in dropped[:limit]:
            print(f"  DROPPED ({reason}): {shown(row)}")
        if len(dropped) > limit:
            print(f"  ... {len(dropped)} dropped in all")
        _breaks(drafts, limit)


def _breaks(drafts: list[tuple[Draft, Row]], limit: int) -> None:
    """Rows that do not follow from the row before, in the printed order, with their neighbours."""
    found = 0
    for index in range(1, len(drafts)):
        before, draft = drafts[index - 1][0], drafts[index][0]
        if draft.amount is None or before.balance is None or draft.balance is None:
            continue
        if abs(draft.balance - before.balance) == draft.amount:
            continue
        found += 1
        if found > limit:
            continue
        after = drafts[index + 1][0] if index + 1 < len(drafts) else None
        print(f"  BREAK at row {index}: {relation(before.balance, draft, after)}")
        for near in range(max(0, index - 1), min(len(drafts), index + 2)):
            mark = ">>" if near == index else "  "
            print(f"   {mark} {shown(drafts[near][1])}")
    print(f"  {found} rows do not follow from the row before, in the printed order")


def page_lines(path: Path, password: str, number: int) -> None:
    with pdfplumber.open(path, password=password) as pdf:
        page = pdf.pages[number - 1]
        tables = page.find_tables()
        print(
            f"page {number} of {len(pdf.pages)}: {len(tables)} drawn tables, width {page.width:.0f}"
        )
        for table in tables:
            sizes = sorted({len(row.cells) for row in table.rows})
            print(
                f"  table at y {table.bbox[1]:.0f}-{table.bbox[3]:.0f}: {len(table.rows)} rows, "
                f"cells per row {sizes}"
            )
        for line in _lines(page):
            words: list[Any] = [f"{word['x0']:.0f}:{mask_text(word['text'])}" for word in line]
            print(f"  y{line[0]['top']:.0f} " + "  ".join(words))


def page_rows(path: Path, password: str, number: int) -> None:
    memory = Memory()
    with pdfplumber.open(path, password=password) as pdf:
        for page in pdf.pages[:number]:
            result = read_page(page, memory)
        print(f"reader {result.reader}; heading found on this page: {result.preamble is not None}")
        columns = [f"{c.field}@{c.x0:.0f}-{c.x1:.0f}" for c in memory.columns or []]
        print("columns:", memory.grid or columns)
        if result.carried:
            print("carried to the page before:", mask_text(result.carried))
        for row in result.rows:
            print("  " + shown(row))


def main() -> None:
    parser = argparse.ArgumentParser(description="Show where a statement is read wrongly, masked")
    parser.add_argument("file_id")
    parser.add_argument("--page", type=int, help="print the lines of this page")
    parser.add_argument("--rows", type=int, help="print the rows read from this page")
    parser.add_argument("--limit", type=int, default=6, help="how many problems to print")
    options = parser.parse_args()
    path, password = find_file(Settings().data_dir, options.file_id)
    if options.page:
        page_lines(path, password, options.page)
    elif options.rows:
        page_rows(path, password, options.rows)
    else:
        problems(path, password, options.limit)


if __name__ == "__main__":
    main()
