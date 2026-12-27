"""Find which downloaded statements have an Orchestrator result to compare with.

    uv run python -m scripts.link_orchestrator [--run latest]

Orchestrator results are the Excel files in data/pdf_analytics_check and data/category_training.
A result is linked to S3 files only when that is certain:
  1. sha256: the PDF kept with the result is, byte for byte, a file from S3
  2. account+period: the same full account number, first date, last date and number of rows
  3. request id: the database kept Orchestrator's request ID for the file, and the workbook of
     that request is in data/orchestrator_pdf/results
Nothing is linked by file name or by a masked account number.

Writes data/corpus/links.csv (one line per result) and data/corpus/no_result.csv (the readable
files without a result, a few of each bank and layout first). Prints counts only.
"""

import argparse
import csv
import hashlib
import json
from collections import Counter, defaultdict
from concurrent.futures import ProcessPoolExecutor
from dataclasses import dataclass, field
from pathlib import Path
from typing import Any

import openpyxl

from app.settings import Settings
from scripts.run_corpus import READ, _hashed, read_results

Json = dict[str, Any]
Period = tuple[str, str, str, int]  # account stand-in, first date, last date, rows


@dataclass
class OrchestratorResult:
    name: str
    group: str  # the folder it is in
    workbook: str
    accounts: list[Period] = field(default_factory=list)
    pdf_hashes: list[str] = field(default_factory=list)


def read_result(job: tuple[str, str, str, list[str]]) -> OrchestratorResult:
    """The accounts in one Orchestrator workbook, from its Transactions sheet."""
    name, group, workbook, pdfs = job
    result = OrchestratorResult(name, group, workbook)
    result.pdf_hashes = [hashlib.sha256(Path(pdf).read_bytes()).hexdigest() for pdf in pdfs]
    book = openpyxl.load_workbook(workbook, read_only=True)
    if "Transactions" not in book.sheetnames:
        return result
    rows = book["Transactions"].iter_rows(values_only=True)
    head = {title: index for index, title in enumerate(next(rows, ()))}
    if not {"Account Number", "Date"} <= head.keys():
        return result
    dates: dict[str, list[str]] = defaultdict(list)
    for row in rows:
        if row[head["Date"]]:
            dates[str(row[head["Account Number"]] or "")].append(str(row[head["Date"]])[:10])
    result.accounts = [
        (_hashed(number), min(days), max(days), len(days)) for number, days in dates.items()
    ]
    return result


def orchestrator_results(data: Path) -> list[OrchestratorResult]:
    jobs = []
    for folder in sorted((data / "pdf_analytics_check").iterdir()):
        if (folder / "orchestrator.xlsx").exists():
            pdfs = [str(pdf) for pdf in sorted(folder.glob("*.pdf"))]
            jobs.append((folder.name, folder.parent.name, str(folder / "orchestrator.xlsx"), pdfs))
    for workbook in sorted((data / "category_training").glob("*.xlsx")):
        jobs.append((workbook.stem, workbook.parent.name, str(workbook), []))
    with ProcessPoolExecutor(4) as pool:
        return list(pool.map(read_result, jobs))


def file_periods(corpus: dict[str, Json]) -> dict[Period, list[str]]:
    """Original files (not copies) by each account period that was read from them."""
    found: dict[Period, list[str]] = defaultdict(list)
    for file_id, row in corpus.items():
        if row.get("duplicate_of") or row["status"] not in READ:
            continue
        for text in filter(None, (row.get("account_periods") or "").split(";")):
            account, first, last, rows = text.split(":")
            found[account, first, last, int(rows)].append(file_id)
    return found


def link(
    result: OrchestratorResult, by_hash: dict[str, str], periods: dict[Period, list[str]]
) -> tuple[str, list[str]]:
    """How the result is linked, and to which files; ("", []) if it is not."""
    if result.pdf_hashes and all(digest in by_hash for digest in result.pdf_hashes):
        return "sha256", [by_hash[digest] for digest in result.pdf_hashes]
    certain = [account for account in result.accounts if account[0] not in ("", "masked")]
    if not certain or len(certain) < len(result.accounts):
        return "", []
    files = [periods.get(account, []) for account in certain]
    if all(len(found) == 1 for found in files):  # two different files would be a guess
        return "account+period", [found[0] for found in files]
    return "", []


def request_links(data: Path, manifest: dict[str, Json]) -> list[tuple[str, Path, list[str]]]:
    """Results linked by Orchestrator's own request ID, which the database kept for the file.

    data/orchestrator_pdf/id_links.csv names the request of each file, and results/ holds the
    requests' workbooks. A request is used only when every statement sent with it is here.
    """
    folder = data / "orchestrator_pdf"
    if not (folder / "id_links.csv").exists():
        return []
    files: dict[str, set[str]] = defaultdict(set)
    statements: dict[str, int] = {}
    with (folder / "id_links.csv").open(newline="") as handle:
        for row in csv.DictReader(handle):
            entry = manifest.get(row["file_id"])
            if entry is None or entry["status"] not in ("DOWNLOADED", "DUPLICATE"):
                continue
            files[row["request_id"]].add(entry["duplicate_of"] or row["file_id"])
            statements[row["request_id"]] = int(row["statements"] or 0)
    return [
        (request, folder / "results" / f"{request}.xlsx", sorted(found))
        for request, found in sorted(files.items())
        if len(found) == statements[request] and (folder / "results" / f"{request}.xlsx").exists()
    ]


def no_result_order(corpus: dict[str, Json], linked: set[str]) -> list[Json]:
    """Readable files without a result: the first of every bank and layout, then the second..."""
    groups: dict[tuple[str, str], list[Json]] = defaultdict(list)
    for file_id in sorted(corpus):
        row = corpus[file_id]
        if row["status"] in READ and not row.get("duplicate_of") and file_id not in linked:
            groups[row.get("bank", ""), row.get("layout_id", "")].append(row)
    ranked = [
        (rank, -len(rows), key, row)
        for key, rows in groups.items()
        for rank, row in enumerate(sorted(rows, key=lambda r: r["status"] != "VERIFIED"))
    ]
    return [row for _rank, _size, _key, row in sorted(ranked, key=lambda item: item[:3])]


def main() -> None:
    parser = argparse.ArgumentParser(description="Link S3 files to Orchestrator results")
    parser.add_argument("--run", default="latest", help="name of the corpus run to use")
    options = parser.parse_args()
    data = Settings().data_dir
    corpus = read_results(data / "corpus" / f"{options.run}.csv")
    with (data / "s3_statements" / "manifest.csv").open(newline="") as handle:
        manifest = {row["file_id"]: row for row in csv.DictReader(handle)}
    by_hash = {
        row["sha256"]: file_id for file_id, row in manifest.items() if row["status"] == "DOWNLOADED"
    }
    periods = file_periods(corpus)
    results = orchestrator_results(data)

    kinds: Counter[str] = Counter()
    linked: set[str] = set()
    with (data / "corpus" / "links.csv").open("w", newline="") as handle:
        writer = csv.writer(handle)
        writer.writerow(["result", "group", "kind", "workbook", "file_ids"])
        for result in results:
            kind, files = link(result, by_hash, periods)
            kinds[f"{result.group}: {kind or 'not linked'}"] += 1
            if kind:
                linked.update(files)
                writer.writerow([result.name, result.group, kind, result.workbook, ";".join(files)])

        for request, workbook, files in request_links(data, manifest):
            kinds["orchestrator_pdf: request id"] += 1
            linked.update(files)
            writer.writerow([request, "orchestrator_pdf", "request id", workbook, ";".join(files)])

    waiting = no_result_order(corpus, linked)
    with (data / "corpus" / "no_result.csv").open("w", newline="") as handle:
        writer = csv.writer(handle)
        writer.writerow(["order", "file_id", "bank", "layout_id", "status", "s3_path", "surveys"])
        for order, row in enumerate(waiting, start=1):
            entry = manifest[row["file_id"]]
            writer.writerow(
                [order, row["file_id"], row.get("bank"), row.get("layout_id"), row["status"]]
                + [entry["s3_path"], entry["survey_ids"]]
            )

    readable = sum(row["status"] in READ and not row.get("duplicate_of") for row in corpus.values())
    print(f"{len(results)} Orchestrator results")
    for name, count in sorted(kinds.items()):
        print(f"  {count:4} {name}")
    print(f"{readable} different files were read; {len(linked)} of them have a result")
    print(f"{len(waiting)} are listed in no_result.csv, a few of each bank and layout first")
    stored = json.loads((data / "s3_passwords.json").read_text())
    print(f"({sum(row['file_id'] in stored for row in waiting)} of those need a password)")


if __name__ == "__main__":
    main()
