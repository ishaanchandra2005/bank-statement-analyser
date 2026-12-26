"""Compare the app's Excel report with Orchestrator's, cell by cell on every sheet.

    uv run python -m scripts.compare_excel data/pdf_analytics_check [--show SHEET] [--name NAME]
    uv run python -m scripts.compare_excel --links [--group category_training]

Each subfolder holds the uploaded PDFs and orchestrator.xlsx. With --links, the cases are the
S3 files that scripts.link_orchestrator linked to an Orchestrator result.

Sheet names and order, headings,
rows and every cell are compared. Dates, money, balances and counts must be exactly the same.
Results go to data/corpus/excel_<NAME>.csv, one line per case, sheet and column.

Prints counts only. --show prints the first differing cells of a sheet, with every letter shown
as "a" and every digit as "9".
"""

import argparse
import csv
import io
import re
from collections import Counter, defaultdict
from concurrent.futures import ProcessPoolExecutor
from dataclasses import dataclass, field
from datetime import date, datetime
from pathlib import Path
from typing import Any

import openpyxl
from openpyxl.utils import get_column_letter

from app.pipeline.passwords import password_for
from app.settings import Settings
from app.workbook.direct import Source, read_accounts, workbook_of

WORKERS = 6
UPLOAD_ID = re.compile(r"^[0-9a-f]{8}(-[0-9a-f]{4}){3}-[0-9a-f]{12}_")
Cells = list[list[Any]]


@dataclass
class Case:
    name: str
    orchestrator: Path
    sources: list[Source]


@dataclass
class Result:
    name: str
    bank: str = ""
    problem: str = ""  # why there is nothing to compare
    same_order: bool = False
    missing_sheets: list[str] = field(default_factory=list)
    extra_sheets: list[str] = field(default_factory=list)
    # (sheet, column) -> [cells the same, cells in either workbook]
    cells: dict[tuple[str, str], list[int]] = field(default_factory=dict)
    same_headings: dict[str, bool] = field(default_factory=dict)
    same_row_count: dict[str, bool] = field(default_factory=dict)
    examples: list[tuple[str, int, str, str, str]] = field(default_factory=list)
    transactions: tuple[int, int, int, int, int] = (0, 0, 0, 0, 0)


def exact(value: Any) -> Any:
    """What two cells must have in common to count as the same. Nothing is rounded beyond the
    paise, and a number is never equal to the same number written as text."""
    if value is None or value == "":
        return None
    if isinstance(value, bool):
        return ("bool", value)
    if isinstance(value, int | float):
        return ("number", round(float(value), 2))
    if isinstance(value, datetime):
        return ("date", value.date().isoformat())
    if isinstance(value, date):
        return ("date", value.isoformat())
    return ("text", str(value))


def masked(value: Any) -> str:
    """Letters as "a" and digits as "9", so that the shape shows but nothing of the customer."""
    return re.sub(r"[^\W\d_]", "a", re.sub(r"\d", "9", repr(value)))[:60]


def sheets_of(book: Any) -> dict[str, Cells]:
    return {sheet.title: [list(row) for row in sheet.iter_rows(values_only=True)] for sheet in book}


def column_name(sheet: Cells, index: int) -> str:
    """The heading in the first row, where the sheet is a table; else the column letter."""
    letter = get_column_letter(index + 1)
    heading = sheet[0][index] if sheet and index < len(sheet[0]) else None
    return f"{letter} {heading}" if isinstance(heading, str) and len(heading) < 40 else letter


def compare_sheet(result: Result, title: str, theirs: Cells, ours: Cells, show: bool) -> None:
    result.same_headings[title] = bool(theirs) and theirs[:1] == ours[:1]
    result.same_row_count[title] = len(theirs) == len(ours)
    for row in range(max(len(theirs), len(ours))):
        left = theirs[row] if row < len(theirs) else []
        right = ours[row] if row < len(ours) else []
        for column in range(max(len(left), len(right))):
            wanted = left[column] if column < len(left) else None
            got = right[column] if column < len(right) else None
            if exact(wanted) is None and exact(got) is None:
                continue
            count = result.cells.setdefault((title, column_name(theirs, column)), [0, 0])
            count[1] += 1
            if exact(wanted) == exact(got):
                count[0] += 1
            elif show and len(result.examples) < 12:
                place = get_column_letter(column + 1)
                result.examples.append((title, row + 1, place, masked(got), masked(wanted)))


def transaction_counts(theirs: Cells, ours: Cells) -> tuple[int, int, int, int, int]:
    """Rows on each side, then rows the same by date and amount, with balance, with narration,
    in any order. As in the first version of this script, for comparing with the baseline."""

    def rows(sheet: Cells) -> list[tuple[Any, ...]]:
        head = {name: index for index, name in enumerate(sheet[0])} if sheet else {}
        if not {"Date", "Credit", "Debit", "Balance", "Narration"} <= head.keys():
            return []
        found = []
        for row in sheet[1:]:
            if row[head["Date"]]:
                paise = [round(float(row[head[name]] or 0) * 100) for name in ("Credit", "Debit")]
                balance = row[head["Balance"]]
                text = re.sub(r"\s", "", str(row[head["Narration"]] or ""))
                found.append(
                    (
                        str(row[head["Date"]])[:10],
                        paise[0] - abs(paise[1]),
                        None if balance is None else round(float(balance) * 100),
                        text,
                    )
                )
        return found

    left, right = rows(theirs), rows(ours)

    def same(size: int) -> int:
        return sum((Counter(r[:size] for r in left) & Counter(r[:size] for r in right)).values())

    return len(right), len(left), same(2), same(3), same(4)


def compare_case(case: Case, show: str = "") -> Result:
    result = Result(case.name)
    try:
        accounts = read_accounts(case.sources)
    except Exception as error:  # one unreadable file must not stop the comparison
        result.problem = f"NOT_READ_{type(error).__name__}"
        return result
    if not accounts:
        result.problem = "NO_TRANSACTIONS"
        return result
    result.bank = ";".join(dict.fromkeys(account.profile.bank for account in accounts))
    ours = sheets_of(openpyxl.load_workbook(io.BytesIO(workbook_of(accounts))))
    theirs = sheets_of(openpyxl.load_workbook(case.orchestrator))
    shared = [title for title in theirs if title in ours]
    result.same_order = list(theirs) == list(ours)
    result.missing_sheets = [title for title in theirs if title not in ours]
    result.extra_sheets = [title for title in ours if title not in theirs]
    for title in theirs:  # a sheet we lack counts as all cells different
        compare_sheet(result, title, theirs[title], ours.get(title, []), show == title)
    for title in result.extra_sheets:
        compare_sheet(result, title, [], ours[title], show == title)
    if "Transactions" in shared:
        result.transactions = transaction_counts(theirs["Transactions"], ours["Transactions"])
    return result


def folder_cases(root: Path, data_dir: Path) -> list[Case]:
    cases = []
    for folder in sorted(root.iterdir()):
        pdfs = sorted(folder.glob("*.pdf")) if folder.is_dir() else []
        if pdfs and (folder / "orchestrator.xlsx").exists():
            sources = [Source(pdf, password_for(pdf.name, data_dir), pdf.name) for pdf in pdfs]
            cases.append(Case(folder.name, folder / "orchestrator.xlsx", sources))
    return cases


def linked_cases(data_dir: Path, group: str = "") -> list[Case]:
    """Results that link_orchestrator linked to S3 files, with the files' own names."""
    with (data_dir / "s3_statements" / "manifest.csv").open(newline="") as handle:
        manifest = {row["file_id"]: row for row in csv.DictReader(handle)}
    cases = []
    with (data_dir / "corpus" / "links.csv").open(newline="") as handle:
        for link in csv.DictReader(handle):
            if group and link["group"] != group:
                continue
            sources = []
            for file_id in link["file_ids"].split(";"):
                entry = manifest[file_id]
                path = data_dir / "s3_statements" / f"{file_id}.{entry['extension']}"
                name = UPLOAD_ID.sub("", entry["s3_path"].rsplit("/", 1)[-1])
                sources.append(Source(path, password_for(path.name, data_dir), name))
            cases.append(Case(link["result"], Path(link["workbook"]), sources))
    return cases


def _compare(job: tuple[Case, str]) -> Result:
    return compare_case(*job)


def rate(same: int, total: int) -> str:
    return f"{same / total:7.2%}" if total else "      -"


def report(results: list[Result]) -> str:
    done = [result for result in results if not result.problem]
    lines = [f"{len(done)} of {len(results)} cases compared"]
    lines += [
        f"  not compared: {name} x{n}"
        for name, n in Counter(result.problem for result in results if result.problem).items()
    ]
    lines.append(f"sheets in the same order: {sum(r.same_order for r in done)} of {len(done)}")
    by_sheet: dict[str, list[int]] = defaultdict(lambda: [0, 0, 0, 0, 0, 0])
    by_column: dict[tuple[str, str], list[int]] = defaultdict(lambda: [0, 0])
    by_bank: dict[str, list[int]] = defaultdict(lambda: [0, 0, 0])
    for result in done:
        by_bank[result.bank][2] += 1
        for (sheet, column), (same, total) in result.cells.items():
            for counts in (by_sheet[sheet], by_column[sheet, column], by_bank[result.bank]):
                counts[0] += same
                counts[1] += total
        for sheet in result.same_headings:
            by_sheet[sheet][2] += 1
            by_sheet[sheet][3] += result.same_headings[sheet]
            by_sheet[sheet][4] += result.same_row_count[sheet]
            by_sheet[sheet][5] += sheet in result.missing_sheets or sheet in result.extra_sheets
    lines.append(f"{'sheet':32}{'cells':>8} {'of':>8} cases headings rows-same only-one-side")
    for sheet, (same, total, cases, heads, rows, lone) in by_sheet.items():
        lines.append(
            f"{sheet:32}{rate(same, total)} {total:8} {cases:5} {heads:8} {rows:9} {lone:6}"
        )
    same, total = (sum(counts[i] for counts in by_sheet.values()) for i in (0, 1))
    lines.append(f"{'ALL CELLS':32}{rate(same, total)} {total:8}")
    lines.append("by bank:")
    for bank, (same, total, cases) in sorted(by_bank.items()):
        lines.append(f"  {bank[:38]:38}{rate(same, total)} of {total:8} cells, {cases} cases")
    worst = sorted(by_column.items(), key=lambda item: item[1][0] - item[1][1])[:25]
    lines.append("columns with the most differing cells:")
    for (sheet, column), (same, total) in worst:
        lines.append(f"  {total - same:7} differ, {rate(same, total)} same  {sheet} / {column}")
    counts = [sum(result.transactions[i] for result in done) for i in range(5)]
    lines.append(
        f"transactions: ours {counts[0]} orchestrator {counts[1]} date+amount {counts[2]} "
        f"+balance {counts[3]} +narration {counts[4]}"
    )
    return "\n".join(lines)


def write_results(path: Path, results: list[Result]) -> None:
    with path.open("w", newline="") as handle:
        writer = csv.writer(handle)
        writer.writerow(["case", "bank", "problem", "sheet", "column", "same", "cells"])
        for result in results:
            if result.problem:
                writer.writerow([result.name, result.bank, result.problem, "", "", 0, 0])
            for (sheet, column), (same, total) in result.cells.items():
                writer.writerow([result.name, result.bank, "", sheet, column, same, total])


def main() -> None:
    parser = argparse.ArgumentParser(description="Compare our Excel with Orchestrator's")
    parser.add_argument("folder", type=Path, nargs="?")
    parser.add_argument("--links", action="store_true", help="compare the linked S3 files")
    parser.add_argument("--group", default="", help="with --links: only this group of results")
    parser.add_argument("--show", default="", help="a sheet whose differing cells to print, masked")
    parser.add_argument("--name", default="", help="name of the result file")
    options = parser.parse_args()
    data = Settings().data_dir
    if options.links:
        cases = linked_cases(data, options.group)
    elif options.folder:
        cases = folder_cases(options.folder, data)
    else:
        parser.error("give a folder or --links")
    with ProcessPoolExecutor(WORKERS) as pool:
        results = list(pool.map(_compare, [(case, options.show) for case in cases]))
    (data / "corpus").mkdir(exist_ok=True)
    name = options.name or (options.folder.name if options.folder else "links")
    write_results(data / "corpus" / f"excel_{name}.csv", results)
    print(report(results))
    for result in results:
        for sheet, row, column, ours, theirs in result.examples:
            print(f"  {result.name[:8]} {sheet} {column}{row}: ours {ours} | orchestrator {theirs}")


if __name__ == "__main__":
    main()
