"""Compare the app's extraction with Orchestrator's Excel results (its "Pdf Analytics" records).

uv run --with openpyxl python -m scripts.compare_excel data/pdf_analytics_check [--show]

Each subfolder holds the uploaded PDFs and orchestrator.xlsx. Prints counts only, unless --show
is given, which prints the first differing rows with letters as a and digits as 9.
"""

import re
import sys
from collections import Counter
from concurrent.futures import ProcessPoolExecutor
from pathlib import Path
from typing import Any

import openpyxl

from app.pipeline.analysis import merge_accounts
from app.pipeline.categorize import categorize
from app.pipeline.parsers.parser import parse_statement
from app.pipeline.pdf_inspection import inspect_pdf, password_in_name
from app.schemas import RequestConfig


def cents(value: Any) -> int | None:
    return None if value in (None, "") else round(float(str(value).replace(",", "")) * 100)


def orchestrator(folder: Path) -> list[tuple[Any, ...]]:
    book = openpyxl.load_workbook(folder / "orchestrator.xlsx", read_only=True)
    rows = book["Transactions"].iter_rows(values_only=True)
    head = next(rows)
    result = []
    for values in rows:
        row = dict(zip(head, values, strict=False))
        if row.get("Date"):
            amount = (cents(row["Credit"]) or 0) - abs(cents(row["Debit"]) or 0)
            text = re.sub(r"\s", "", str(row["Narration"] or ""))
            result.append((str(row["Date"])[:10], amount, cents(row["Balance"]), text))
    return result


def ours(folder: Path) -> tuple[list[tuple[Any, ...]], str]:
    files, notes = [], []
    for pdf in sorted(folder.glob("*.pdf")):
        password = password_in_name(pdf.name)
        problem = inspect_pdf(pdf, password).problem
        if problem:
            notes.append(f"{problem}")
            continue
        parsed = parse_statement(pdf, password)
        files.append(parsed)
        rows = sum(len(a.txns) for a in parsed.accounts)
        banks = [a.profile.bank for a in parsed.accounts]
        missing = parsed.missing
        dropped = (missing.amount, missing.type, missing.start_date)
        notes.append(f"{banks} {rows} rows, {parsed.mismatches} balance breaks, dropped {dropped}")
    accounts = merge_accounts(files)
    categorize(accounts, RequestConfig())
    return [
        (t.booking_date.isoformat(), t.amount, t.balance, re.sub(r"\s", "", t.description))
        for a in accounts
        for t in a.txns
    ], "\n   ".join(notes)


def masked(row: tuple[Any, ...]) -> str:
    """Letters as "a" and digits as "9", so that the shape shows but nothing of the customer."""
    return re.sub(r"[^\W\d_]", "a", re.sub(r"\d", "9", str(row)))


def check(folder: Path) -> str:
    left, note = ours(folder)
    right = orchestrator(folder)

    def same(size: int) -> int:
        return sum((Counter(r[:size] for r in left) & Counter(r[:size] for r in right)).values())

    text = (
        f"{folder.name[:8]} ours {len(left)} orchestrator {len(right)} "
        f"date+amount {same(2)} +balance {same(3)} +narration {same(4)}\n   {note}"
    )
    if "--show" in sys.argv:
        a, b = Counter(left), Counter(right)
        text += "".join(f"\n   ours  {masked(r)}" for r in list((a - b).elements())[:8])
        text += "".join(f"\n   orch  {masked(r)}" for r in list((b - a).elements())[:8])
    return text


if __name__ == "__main__":
    folders = [f for f in sorted(Path(sys.argv[1]).iterdir()) if any(f.glob("*.pdf"))]
    with ProcessPoolExecutor(5) as pool:
        print(*pool.map(check, folders), sep="\n")
