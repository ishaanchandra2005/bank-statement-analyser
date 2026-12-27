"""Read every downloaded statement and record how well it was read.

    uv run python -m scripts.run_corpus                  continue the run called "latest"
    uv run python -m scripts.run_corpus --name b --fresh start a new run called "b"
    uv run python -m scripts.run_corpus --redo status=NEEDS_FIX --redo bank="AXIS BANK"
    uv run python -m scripts.run_corpus --name b --compare a

Each file is read in a worker process with a time limit, so one bad file cannot stop the run.
Results go to data/corpus/<name>.csv; while running, each result is also added to
data/corpus/<name>.progress.jsonl, which a later start continues from.

Prints counts, banks, layout IDs and error types only.
"""

import argparse
import csv
import hashlib
import json
import multiprocessing as mp
import re
import time
import traceback
from collections import Counter
from collections.abc import Callable
from dataclasses import dataclass
from multiprocessing.connection import Connection, wait
from pathlib import Path
from typing import Any

from app.settings import Settings

Json = dict[str, Any]

VERIFIED, NEEDS_FIX, UNVERIFIABLE = "VERIFIED", "NEEDS_FIX", "UNVERIFIABLE"
UNKNOWN_BANK, NO_TABLE, SCANNED = "UNKNOWN_BANK", "NO_TABLE", "SCANNED"
WRONG_PASSWORD, CORRUPT, NOT_A_STATEMENT = "WRONG_PASSWORD", "CORRUPT", "NOT_A_STATEMENT"
TIMEOUT, CRASH, NOT_DOWNLOADED = "TIMEOUT", "CRASH", "NOT_DOWNLOADED"
READ = (VERIFIED, NEEDS_FIX, UNVERIFIABLE, UNKNOWN_BANK)

COLUMNS = [
    "file_id", "source", "status", "cause", "bank", "layout_id", "reader", "fields", "pages",
    "accounts", "rows", "breaks", "dropped_amount", "dropped_type", "dropped_date",
    "missing_value_date", "missing_balance", "checked", "dates_from_neighbours",
    "uncertain_dates", "out_of_order", "overdrawn_unsigned", "direction_from_balance",
    "page_gaps", "restarts", "amount_in_text", "zero_rows",
    "undone_at_once", "odd_balances", "notes", "seconds", "duplicate_of", "sha256",
    "account_hashes", "first_date", "last_date", "account_periods", "headings",
]  # fmt: skip


# ---------------------------------------------------------------- one file (in a worker)


def examine(path: str, password: str) -> Json:
    """Everything recorded about one file. Never raises."""
    started = time.monotonic()
    try:
        result = _examine(Path(path), password)
    except Exception as error:  # a bad file must not stop the run
        frames = traceback.extract_tb(error.__traceback__)
        place = next((f for f in reversed(frames) if "/app/" in f.filename), frames[-1])
        where = f"{Path(place.filename).name}:{place.name}"
        result = {"status": CRASH, "cause": f"{type(error).__name__} in {where}"}
    return result | {"seconds": round(time.monotonic() - started, 1)}


def _examine(path: Path, password: str) -> Json:
    import pdfplumber

    from app.enums import ErrorReason
    from app.pipeline.parsers.parser import parse_statement
    from app.pipeline.pdf_inspection import _is_password_error, _problem

    start = path.read_bytes()[:1024]
    if b"%PDF" not in start:
        image = start[:3] == b"\xff\xd8\xff" or start[:4] == b"\x89PNG"
        return {"status": SCANNED if image else CORRUPT, "cause": "IMAGE" if image else "NOT_PDF"}
    try:
        with pdfplumber.open(path, password=password) as pdf:
            pages = len(pdf.pages)
    except Exception as error:  # pdfminer raises many unrelated types on malformed files
        if _is_password_error(error):
            return {"status": WRONG_PASSWORD, "cause": "HAS_ONE" if password else "NONE_GIVEN"}
        return {"status": CORRUPT, "cause": "UNREADABLE"}
    parsed = parse_statement(path, password)
    facts, missing = parsed.facts, parsed.missing
    problem = _problem(pages, facts.text_pages, facts.image_pages)
    if problem is ErrorReason.SCANNED_PDF:
        return {"status": SCANNED, "cause": "IMAGE_ONLY_PAGES", "pages": pages}
    if problem is ErrorReason.EMPTY_PDF:
        return {"status": CORRUPT, "cause": "NO_TEXT_NO_IMAGES", "pages": pages}
    txns = [txn for account in parsed.accounts for txn in account.txns]
    readers = Counter(reader for reader in facts.readers if reader != "none")
    reader = readers.most_common(1)[0][0] if readers else "none"
    result: Json = {
        "pages": pages,
        "accounts": len(parsed.accounts),
        "rows": len(txns),
        "breaks": parsed.mismatches,
        "dropped_amount": missing.amount,
        "dropped_type": missing.type,
        "dropped_date": missing.start_date,
        "missing_value_date": missing.value_date,
        "missing_balance": missing.balance,
        "checked": facts.checked,
        "dates_from_neighbours": facts.dates_from_neighbours,
        "uncertain_dates": facts.uncertain_dates,
        "out_of_order": facts.out_of_order,
        "overdrawn_unsigned": facts.overdrawn_unsigned,
        "direction_from_balance": facts.direction_from_balance,
        "page_gaps": facts.page_gaps,
        "restarts": facts.restarts,
        "amount_in_text": facts.amount_in_text,
        "zero_rows": facts.zero_rows,
        "undone_at_once": facts.undone_at_once,
        "odd_balances": facts.odd_balances,
        "notes": facts.notes,
        "reader": reader,
        "fields": "|".join(_fields(facts.headings)),
        "headings": " | ".join(facts.headings),
        "layout_id": layout_id(facts.headings, reader),
        "bank": ";".join(dict.fromkeys(account.profile.bank for account in parsed.accounts)),
        "account_hashes": ";".join(_hashed(a.profile.account_number) for a in parsed.accounts),
        "account_periods": ";".join(
            f"{_hashed(a.profile.account_number)}:{a.start}:{a.end}:{len(a.txns)}"
            for a in parsed.accounts
            if a.txns
        ),
    }
    if not txns:
        dated = _has_dated_amounts(path, password)
        if facts.headings and not _dated_amounts(path, password, pages):
            # a statement of a period in which nothing happened: no page has a dated amount
            return result | {"status": UNVERIFIABLE, "cause": "NO_TRANSACTIONS_PRINTED"}
        cause = "HEADING_BUT_NO_ROWS" if facts.headings else "NO_HEADING"
        status = NO_TABLE if dated else NOT_A_STATEMENT
        return result | {"status": status, "cause": cause if dated else "NO_DATED_AMOUNTS"}
    result |= {
        "first_date": min(txn.booking_date for txn in txns).isoformat(),
        "last_date": max(txn.booking_date for txn in txns).isoformat(),
    }
    status, cause = judge(result, facts.wrong_figures)
    return result | {"status": status, "cause": cause}


def judge(result: Json, wrong_figures: list[str] | None) -> tuple[str, str]:
    """The status of a file whose rows were read, and why."""
    causes = []
    if result["breaks"]:
        causes.append("BALANCE_BREAKS")
    if result["dropped_amount"] or result["dropped_type"] or result["dropped_date"]:
        causes.append("DROPPED_ROWS")
    # The first row of an account, and of a further statement in the file, has no row before.
    unchecked = result["rows"] - result["accounts"] - result["checked"] - result.get("restarts", 0)
    if result["checked"] and unchecked > 0:
        causes.append("SOME_ROWS_WITHOUT_BALANCE")
    causes += [f"PRINTED_{label.upper()}_DIFFERS" for label in wrong_figures or []]
    if causes:
        return NEEDS_FIX, "+".join(causes)
    if not result["checked"] and wrong_figures is None:
        return UNVERIFIABLE, "NO_BALANCE_OR_TOTALS"
    if "UNKNOWN BANK" in result["bank"]:
        return UNKNOWN_BANK, ""
    if not result["checked"]:
        return VERIFIED, "BY_PRINTED_TOTALS"
    # Every amount is proven by the balances. A row without a printed date, between rows of
    # two different days, is of one of those days: which one, the statement does not say.
    return VERIFIED, "DATE_OF_SOME_ROWS_NOT_PRINTED" if result.get("uncertain_dates") else ""


def _fields(headings: list[str]) -> list[str]:
    from app.pipeline.parsers.values import heading_field

    return [heading_field(text) or "-" for text in headings]


def layout_id(headings: list[str], reader: str) -> str:
    """The same for statements with the same column headings, read by the same reader."""
    if not headings:
        return ""
    normal = "|".join(re.sub(r"[^a-z]+", " ", text.lower()).strip() for text in headings)
    return hashlib.sha256(f"{reader}:{normal}".encode()).hexdigest()[:8]


def _hashed(account_number: str) -> str:
    """A stand-in for the account number; "masked" when the statement hides part of it."""
    digits = re.sub(r"\D", "", account_number).lstrip("0")
    if not digits or re.search(r"[xX*]", account_number):
        return "masked" if digits else ""
    return hashlib.sha256(digits.encode()).hexdigest()[:16]


def _has_dated_amounts(path: Path, password: str) -> bool:
    """Whether the first pages have lines with a date and an amount, as a statement does."""
    return _dated_amounts(path, password, 5) >= 5


def _dated_amounts(path: Path, password: str, pages: int) -> int:
    """How many lines of the first pages have a date and an amount."""
    import pdfplumber

    from app.pipeline.parsers.summary import FIGURE
    from app.pipeline.parsers.values import DATE_PATTERN

    found = 0
    with pdfplumber.open(path, password=password) as pdf:
        for page in pdf.pages[:pages]:
            for line in (page.extract_text() or "").split("\n"):
                found += bool(re.search(DATE_PATTERN, line) and FIGURE.search(line))
    return found


def _work(connection: Connection, function: Callable[[str, str], Json]) -> None:
    while True:
        task = connection.recv()
        if task is None:
            return
        connection.send(function(*task))


# ---------------------------------------------------------------- the pool


@dataclass
class Slot:
    process: Any
    connection: Connection
    file_id: str = ""
    started: float = 0.0


def _start_slot(function: Callable[[str, str], Json]) -> Slot:
    context = mp.get_context("spawn")
    ours, theirs = context.Pipe()
    process = context.Process(target=_work, args=(theirs, function), daemon=True)
    process.start()
    theirs.close()
    return Slot(process, ours)


def run_all(
    tasks: list[tuple[str, str, str]],
    workers: int,
    limit: float,
    function: Callable[[str, str], Json] = examine,
) -> Any:
    """Yields (file ID, result) as files finish. Tasks are (file ID, path, password); the
    function gets the path and the password, in a process that is killed at the time limit."""
    waiting = list(reversed(tasks))
    slots = [_start_slot(function) for _ in range(min(workers, len(tasks)))]
    busy = 0
    while waiting or busy:
        for slot in slots:
            if not slot.file_id and waiting:
                slot.file_id, path, password = waiting.pop()
                slot.started = time.monotonic()
                slot.connection.send((path, password))
                busy += 1
        ready = wait([slot.connection for slot in slots if slot.file_id], timeout=1.0)
        for index, slot in enumerate(slots):
            if not slot.file_id:
                continue
            result: Json | None = None
            if slot.connection in ready:
                try:
                    result = slot.connection.recv()
                except (EOFError, OSError):
                    result = {"status": CRASH, "cause": "WORKER_DIED"}
            elif time.monotonic() - slot.started > limit:
                result = {"status": TIMEOUT, "cause": f"OVER_{int(limit)}_SECONDS"}
            if result is None:
                continue
            file_id, busy = slot.file_id, busy - 1
            if result["status"] in (CRASH, TIMEOUT) and "seconds" not in result:
                result["seconds"] = round(time.monotonic() - slot.started, 1)
                slot.process.kill()
                slot.process.join()
                slot.connection.close()
                slots[index] = _start_slot(function)
            else:
                slot.file_id = ""
            yield file_id, result
    for slot in slots:
        slot.connection.send(None)


# ---------------------------------------------------------------- results


def read_results(path: Path) -> dict[str, Json]:
    if not path.exists():
        return {}
    with path.open(newline="") as handle:
        return {row["file_id"]: row for row in csv.DictReader(handle)}


def read_progress(path: Path) -> dict[str, Json]:
    if not path.exists():
        return {}
    lines = path.read_text().splitlines()
    return {row["file_id"]: row for row in map(json.loads, lines)}


def write_results(path: Path, results: dict[str, Json]) -> None:
    temporary = path.with_suffix(".tmp")
    with temporary.open("w", newline="") as handle:
        writer = csv.DictWriter(handle, fieldnames=COLUMNS, extrasaction="ignore")
        writer.writeheader()
        writer.writerows(results[file_id] for file_id in sorted(results))
    temporary.replace(path)


def wanted(row: Json, filters: list[str]) -> bool:
    """Whether an earlier result matches any --redo filter, such as status=NEEDS_FIX."""
    pairs = [text.split("=", 1) for text in filters]
    return any(str(row.get(name, "")) == value for name, value in pairs)


def group_of(row: Json) -> str:
    return f"{row.get('bank') or '-'} / {row.get('layout_id') or '-'} / {row.get('cause') or '-'}"


def report(results: dict[str, Json]) -> str:
    rows = list(results.values())
    statuses = Counter(row["status"] for row in rows)
    lines = [f"{len(rows)} files"]
    lines += [f"  {count:5} {status}" for status, count in statuses.most_common()]
    bad = [row for row in rows if row["status"] not in (VERIFIED, "DUPLICATE")]
    groups = Counter(f"{row['status']}: {group_of(row)}" for row in bad)
    lines.append(f"{len(groups)} groups that are not verified; the largest:")
    lines += [f"  {count:5} {name}" for name, count in groups.most_common(25)]
    return "\n".join(lines)


def compare(now: dict[str, Json], before: dict[str, Json]) -> str:
    changed = Counter(
        f"{before[file_id]['status']} -> {row['status']}"
        for file_id, row in now.items()
        if file_id in before and before[file_id]["status"] != row["status"]
    )
    figures = ("rows", "breaks", "accounts", "bank")
    moved = sum(
        any(str(before[f].get(name, "")) != str(row.get(name, "")) for name in figures)
        for f, row in now.items()
        if f in before
    )
    worse = sum(count for name, count in changed.items() if name.startswith(VERIFIED))
    lines = [f"{sum(changed.values())} files changed status, {worse} of them were VERIFIED"]
    lines += [f"  {count:5} {name}" for name, count in changed.most_common()]
    lines.append(f"{moved} files differ in rows, balance breaks, accounts or bank")
    lines.append(f"{len(now.keys() ^ before.keys())} files are in only one of the two runs")
    return "\n".join(lines)


def main() -> None:
    parser = argparse.ArgumentParser(description="Read every downloaded statement")
    parser.add_argument("--name", default="latest", help="name of the run")
    parser.add_argument("--fresh", action="store_true", help="forget this run's earlier results")
    parser.add_argument("--redo", action="append", default=[], help="such as status=NEEDS_FIX")
    parser.add_argument("--compare", help="name of an earlier run to compare with")
    parser.add_argument("--ids", type=Path, help="a file of file IDs: read only these")
    parser.add_argument("--workers", type=int, default=max(1, (mp.cpu_count() or 4) - 2))
    parser.add_argument("--timeout", type=float, default=300.0, help="seconds per file")
    options = parser.parse_args()

    data = Settings().data_dir
    folder = data / "corpus"
    folder.mkdir(exist_ok=True)
    table, progress = folder / f"{options.name}.csv", folder / f"{options.name}.progress.jsonl"
    if options.fresh:
        table.unlink(missing_ok=True)
        progress.unlink(missing_ok=True)
    results = read_results(table) | read_progress(progress)
    results = {f: row for f, row in results.items() if row["status"] != NOT_DOWNLOADED}
    if options.redo:
        results = {f: row for f, row in results.items() if not wanted(row, options.redo)}

    with (data / "s3_statements" / "manifest.csv").open(newline="") as handle:
        manifest = list(csv.DictReader(handle))
    passwords: dict[str, str] = json.loads((data / "s3_passwords.json").read_text())
    only = set(options.ids.read_text().split()) if options.ids else None
    if only is not None:
        manifest = [entry for entry in manifest if entry["file_id"] in only]
    tasks, copies = [], {}
    for entry in sorted(manifest, key=lambda e: -int(e["size"] or 0)):
        file_id = entry["file_id"]
        base = {"file_id": file_id, "source": entry["source"], "sha256": entry["sha256"]}
        if entry["status"] == "DUPLICATE":
            copies[file_id] = base | {"duplicate_of": entry["duplicate_of"]}
        elif entry["status"] != "DOWNLOADED":
            results[file_id] = base | {"status": NOT_DOWNLOADED, "cause": entry["status"]}
        elif file_id not in results:
            path = data / "s3_statements" / f"{file_id}.{entry['extension']}"
            tasks.append((file_id, str(path), passwords.get(file_id, "")))
            copies[file_id] = base
    print(f"{len(tasks)} files to read, {len(results)} already done", flush=True)

    started = time.monotonic()
    with progress.open("a") as log:
        for done, (file_id, result) in enumerate(
            run_all(tasks, options.workers, options.timeout), start=1
        ):
            results[file_id] = copies.pop(file_id) | result
            log.write(json.dumps(results[file_id]) + "\n")
            log.flush()
            if done % 200 == 0:
                print(f"{done} of {len(tasks)} read", flush=True)
    for file_id, base in copies.items():  # a copy has the result of its original
        original = results.get(base["duplicate_of"], {})
        results[file_id] = {"status": NOT_DOWNLOADED} | original | base | {"seconds": 0}
    write_results(table, results)
    progress.unlink(missing_ok=True)
    print(f"read in {time.monotonic() - started:.0f} seconds")
    print(report(results))
    if options.compare:
        print(compare(results, read_results(folder / f"{options.compare}.csv")))


if __name__ == "__main__":
    main()
