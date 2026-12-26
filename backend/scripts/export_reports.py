"""Our Excel report for every downloaded statement that could be read.

    uv run python -m scripts.export_reports [--run latest] [--fresh] [--workers N] [--timeout 300]

Takes the files that a corpus run found rows in, and writes data/reports/<file ID>.xlsx for
each: the workbook that the app gives for that one PDF. It goes on where it stopped; --fresh
writes every report again. Prints counts only.
"""

import argparse
import multiprocessing as mp
import time
import traceback
from collections import Counter
from pathlib import Path
from typing import Any

from app.settings import Settings
from scripts.run_corpus import read_results, run_all

Json = dict[str, Any]
FOLDER = "reports"


def export(path: str, password: str) -> Json:
    """Write the report of one file beside the others; the outcome and the seconds it took."""
    started = time.monotonic()
    try:
        from app.workbook.direct import Source, read_accounts, workbook_of

        source = Path(path)
        accounts = read_accounts([Source(source, password, f"{source.stem[:8]}.pdf")])
        if not any(account.txns for account in accounts):
            result: Json = {"status": "NO_ROWS"}
        else:
            target = Settings().data_dir / FOLDER / f"{source.stem}.xlsx"
            partial = target.with_suffix(".part")
            partial.write_bytes(workbook_of(accounts))
            partial.replace(target)
            result = {"status": "WRITTEN"}
    except Exception as error:  # one bad file must not stop the others
        frame = traceback.extract_tb(error.__traceback__)[-1]
        place = f"{Path(frame.filename).name}:{frame.name}"
        result = {"status": "CRASH", "cause": f"{type(error).__name__} in {place}"}
    return result | {"seconds": round(time.monotonic() - started, 1)}


def main() -> None:
    parser = argparse.ArgumentParser(description="Write our Excel report for every file")
    parser.add_argument("--run", default="latest", help="the corpus run that says what was read")
    parser.add_argument("--fresh", action="store_true", help="write every report again")
    parser.add_argument("--workers", type=int, default=max(1, (mp.cpu_count() or 4) - 2))
    parser.add_argument("--timeout", type=float, default=300.0, help="seconds per file")
    options = parser.parse_args()

    data = Settings().data_dir
    folder = data / FOLDER
    folder.mkdir(exist_ok=True)
    import json

    passwords: dict[str, str] = json.loads((data / "s3_passwords.json").read_text())
    results = read_results(data / "corpus" / f"{options.run}.csv")
    tasks = []
    for file_id, row in results.items():
        if int(row.get("rows") or 0) == 0 or row.get("duplicate_of"):
            continue
        if (folder / f"{file_id}.xlsx").exists() and not options.fresh:
            continue
        source = next((data / "s3_statements").glob(f"{file_id}.*"), None)
        if source is not None:
            tasks.append((file_id, str(source), passwords.get(file_id, "")))
    print(f"{len(tasks)} reports to write", flush=True)
    outcomes: Counter[str] = Counter()
    for done, (_file_id, result) in enumerate(
        run_all(tasks, options.workers, options.timeout, export), start=1
    ):
        outcomes[f"{result['status']} {result.get('cause', '')}".strip()] += 1
        if done % 200 == 0:
            print(f"{done} of {len(tasks)} done", flush=True)
    for outcome, count in outcomes.most_common():
        print(f"{count:7d} {outcome}")
    print(f"{len(list(folder.glob('*.xlsx')))} reports in {folder}")


if __name__ == "__main__":
    main()
