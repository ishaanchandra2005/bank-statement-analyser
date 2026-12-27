"""Write data/corpus_report.xlsx from the results of the other corpus scripts.

    uv run python -m scripts.corpus_report [--run latest] [--before before]

Reads data/corpus/<run>.csv (scripts.run_corpus), links.csv (scripts.link_orchestrator),
excel_*.csv (scripts.compare_excel) and, if they exist, orchestrator_errors.csv and
remaining_issues.csv, which are kept by hand during the fix work.

The workbook holds file IDs, banks, layouts and counts. It holds no names, narrations, account
numbers or amounts.
"""

import argparse
import csv
from collections import Counter, defaultdict
from pathlib import Path
from typing import Any

from openpyxl import Workbook
from openpyxl.styles import Font
from openpyxl.utils import get_column_letter
from openpyxl.worksheet.worksheet import Worksheet

from app.settings import Settings
from scripts.run_corpus import COLUMNS, READ, group_of, read_results

Json = dict[str, Any]
STATUSES = [
    "VERIFIED", "NEEDS_FIX", "UNVERIFIABLE", "UNKNOWN_BANK", "NO_TABLE", "SCANNED",
    "WRONG_PASSWORD", "CORRUPT", "NOT_A_STATEMENT", "TIMEOUT", "CRASH", "NOT_DOWNLOADED",
]  # fmt: skip
PRIVATE_COLUMNS = {"headings", "account_hashes", "account_periods", "sha256"}


def read_csv(path: Path) -> list[Json]:
    if not path.exists():
        return []
    with path.open(newline="") as handle:
        return list(csv.DictReader(handle))


def add_sheet(book: Workbook, title: str, head: list[str], rows: list[list[Any]]) -> Worksheet:
    sheet: Worksheet = book.create_sheet(title)
    sheet.append(head)
    for cell in sheet[1]:
        cell.font = Font(bold=True)
    for row in rows:
        sheet.append(row)
    sheet.freeze_panes = "A2"
    for index, name in enumerate(head, start=1):
        widest = max([len(str(name)), *(len(str(row[index - 1])) for row in rows[:200])])
        sheet.column_dimensions[get_column_letter(index)].width = min(60, widest + 2)
    return sheet


def status_counts(rows: list[Json]) -> list[int]:
    counts = Counter(row["status"] for row in rows)
    return [counts[status] for status in STATUSES]


def summary_rows(now: list[Json], before: list[Json], links: list[Json]) -> list[list[Any]]:
    """Counts of different files; copies of another file are counted apart."""

    def originals(rows: list[Json]) -> list[Json]:
        return [row for row in rows if not row.get("duplicate_of")]

    current, earlier = originals(now), originals(before)
    linked = {file_id for link in links for file_id in link["file_ids"].split(";")}
    verified = {row["file_id"] for row in current if row["status"] == "VERIFIED"}
    read = {row["file_id"] for row in current if row["status"] in READ}
    rows: list[list[Any]] = [
        ["Files in the manifest", len(before) or "", len(now)],
        [
            "Copies of another file",
            len(before) - len(earlier) if before else "",
            len(now) - len(current),
        ],
        ["Different files", len(earlier) or "", len(current)],
    ]
    old, new = status_counts(earlier), status_counts(current)
    rows += [[f"  {status}", old[i] if before else "", new[i]] for i, status in enumerate(STATUSES)]
    rows += [
        ["Read (rows were found)", "", len(read)],
        ["Verified by their own balances", "", len(verified)],
        ["Matched with an Orchestrator result", "", len(linked & read)],
        ["  both verified and matched", "", len(linked & verified)],
        ["Read, but with neither", "", len(read - verified - linked)],
    ]
    return rows


def grouped(rows: list[Json], key: str) -> list[list[Any]]:
    groups: dict[str, list[Json]] = defaultdict(list)
    for row in rows:
        if not row.get("duplicate_of"):
            groups[row.get(key) or "(none)"].append(row)
    table = []
    for name, members in sorted(groups.items(), key=lambda item: -len(item[1])):
        extra = [members[0].get("bank"), members[0].get("reader"), members[0].get("fields")]
        table.append(
            [name, *(extra if key == "layout_id" else []), len(members), *status_counts(members)]
        )
    return table


def match_rows(data: Path) -> list[list[Any]]:
    table = []
    for path in sorted((data / "corpus").glob("excel_*.csv")):
        totals: dict[tuple[str, str], list[int]] = defaultdict(lambda: [0, 0])
        cases: dict[str, set[str]] = defaultdict(set)
        for row in read_csv(path):
            if row["sheet"]:
                for column in ("(whole sheet)", row["column"]):
                    totals[row["sheet"], column][0] += int(row["same"])
                    totals[row["sheet"], column][1] += int(row["cells"])
                cases[row["sheet"]].add(row["case"])
        for (sheet, column), (same, cells) in totals.items():
            share = round(same / cells, 4) if cells else ""
            table.append([path.stem[6:], sheet, column, len(cases[sheet]), same, cells, share])
    return table


def remaining_rows(now: list[Json], notes: list[Json]) -> list[list[Any]]:
    """Every group that is not verified, largest first, with the reason noted for it."""
    reasons = {note["group"]: note["reason"] for note in notes}
    groups = Counter(
        (row["status"], group_of(row))
        for row in now
        if row["status"] != "VERIFIED" and not row.get("duplicate_of")
    )
    return [
        [status, group, count, _reason(status, group, reasons)]
        for (status, group), count in groups.most_common()
    ]


def _reason(status: str, group: str, reasons: dict[str, str]) -> str:
    """The note for this very group, else for its layout, else for each of its causes, else
    for its status."""
    _bank, layout, causes = group.split(" / ")
    if group in reasons or layout in reasons:
        return reasons.get(group) or reasons[layout]
    found = [reasons[cause] for cause in causes.split("+") if cause in reasons]
    return " ".join(dict.fromkeys(found)) or reasons.get(status, "")


def main() -> None:
    parser = argparse.ArgumentParser(description="Write the corpus report workbook")
    parser.add_argument("--run", default="latest")
    parser.add_argument("--before", default="before")
    options = parser.parse_args()
    data = Settings().data_dir
    corpus = data / "corpus"
    now = list(read_results(corpus / f"{options.run}.csv").values())
    before = list(read_results(corpus / f"{options.before}.csv").values())
    links = read_csv(corpus / "links.csv")

    book = Workbook()
    if book.active is not None:
        book.remove(book.active)
    add_sheet(book, "Summary", ["", "Before", "After"], summary_rows(now, before, links))
    add_sheet(book, "By Bank", ["Bank", "Files", *STATUSES], grouped(now, "bank"))
    head = ["Layout", "Bank (first file)", "Reader", "Columns", "Files", *STATUSES]
    add_sheet(book, "By Layout", head, grouped(now, "layout_id"))
    shown = [name for name in COLUMNS if name not in PRIVATE_COLUMNS]
    linked = {f: link["result"] for link in links for f in link["file_ids"].split(";")}
    every = [
        [row.get(name, "") for name in shown] + [linked.get(row["file_id"], "")] for row in now
    ]
    add_sheet(book, "Every File", [*shown, "orchestrator_result"], every)
    head = ["Set", "Sheet", "Column", "Cases", "Cells the same", "Cells", "Share"]
    add_sheet(book, "Orchestrator Match by Sheet", head, match_rows(data))
    errors = read_csv(corpus / "orchestrator_errors.csv")
    head = ["file_id", "result", "sheet", "what", "proof"]
    add_sheet(book, "Orchestrator Errors", head, [[e.get(k, "") for k in head] for e in errors])
    notes = read_csv(corpus / "remaining_issues.csv")
    head = ["Status", "Bank / layout / cause", "Files", "Reason"]
    add_sheet(book, "Remaining Issues", head, remaining_rows(now, notes))
    target = data / "corpus_report.xlsx"
    book.save(target)
    print(f"wrote {target.name}: {len(now)} files, {len(links)} linked results")


if __name__ == "__main__":
    main()
