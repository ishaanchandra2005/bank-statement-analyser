"""Load downloaded statements into the app and compare its JSON with Orchestrator's.

uv run python -m scripts.compare_orchestrator data/orchestrator_check [--submit]

The folder holds selected.json (tracking IDs, newest first) and one subfolder per tracking ID
with the PDFs and orchestrator.json. Writes statementlens.json beside each and comparison.csv.
Prints no names, narrations or amounts.
"""

import csv
import json
import re
import sys
from collections import Counter
from concurrent.futures import ProcessPoolExecutor
from pathlib import Path
from typing import Any

from app.db import build_engine, build_session_factory
from app.pipeline.runner import run_job
from app.schemas import RequestConfig
from app.services.request_queries import get_request
from app.services.uploads import UploadedPdf, create_request
from app.settings import Settings

Json = dict[str, Any]
WORKERS = 5


def key(txn: Json) -> tuple[Any, ...]:
    balance = txn.get("balance") or {}
    return txn["bookingDate"][:10], round(txn["amount"], 2), balance.get("amount")


def squeeze(text: str) -> str:
    return re.sub(r"\s+", "", text)


def overlap(ours: list[Any], theirs: list[Any]) -> int:
    return sum((Counter(ours) & Counter(theirs)).values())


def compare_account(ours: list[Json], theirs: list[Json]) -> Json:
    def with_field(rows: list[Json], field: str) -> list[Any]:
        return [(*key(row), squeeze(str(row.get(field, "")))) for row in rows]

    return {
        "ours": len(ours),
        "orchestrator": len(theirs),
        "date+amount+balance": overlap([key(t) for t in ours], [key(t) for t in theirs]),
        **{
            field: overlap(with_field(ours, field), with_field(theirs, field))
            for field in ("valueDate", "description", "category")
        },
    }


def load(tracking_id: str, root: Path, run_id: str, job_id: int) -> None:
    """Runs in a worker process: the app's own job, then a copy of its JSON for checking."""
    settings = Settings()
    sessions = build_session_factory(build_engine(settings.resolved_database_url))
    run_job(job_id, sessions, settings)
    with sessions() as session:
        request = get_request(session, run_id)
        if request and request.report:
            text = json.dumps(request.report.data["output"], indent=2, ensure_ascii=False)
            (root / tracking_id / "statementlens.json").write_text(text)


def submit(root: Path, tracking_ids: list[str]) -> None:
    """Create the requests as an upload does, oldest first, so the list has the same order."""
    settings = Settings()
    sessions = build_session_factory(build_engine(settings.resolved_database_url))
    jobs = []
    with sessions() as session:
        for tracking_id in reversed(tracking_ids):
            pdfs = sorted((root / tracking_id).glob("*.pdf"))
            request, job = create_request(
                session,
                settings,
                tracking_id=tracking_id,
                created_by=settings.user,
                config=RequestConfig(),
                uploads=[UploadedPdf(pdf.name, pdf.read_bytes()) for pdf in pdfs],
            )
            size = sum(pdf.stat().st_size for pdf in pdfs)
            jobs.append((size, tracking_id, request.run_id, job.id))
    with ProcessPoolExecutor(WORKERS) as pool:
        largest_first = sorted(jobs, reverse=True)
        for future in [
            pool.submit(load, t, root, run, job) for _size, t, run, job in largest_first
        ]:
            future.result()


def check(folder: Path) -> list[Json]:
    """One line per account in either JSON."""
    ours = json.loads((folder / "statementlens.json").read_text())
    theirs = json.loads((folder / "orchestrator.json").read_text())
    banks = {
        account["accountId"]: bank["connectionId"]
        for bank in ours["analytics"]["consumer"]["base"]["subject"]["connections"]
        for account in bank["accounts"]
    }
    wanted = {a["accountId"]: a["transactions"] for a in theirs["categorizedTransactions"]}
    lines = []
    for account in ours["categorizedTransactions"]:
        name = account["accountId"]
        same_end = [i for i in wanted if i.split("-")[0][-4:] == name.split("-")[0][-4:]]
        match = name if name in wanted else next(iter(same_end), None)
        row = compare_account(account["transactions"], wanted.pop(match, []) if match else [])
        lines.append({"trackingId": folder.name, "account": name, "bank": banks[name], **row})
    for name, rows in wanted.items():
        lines.append(
            {"trackingId": folder.name, "account": name, "bank": "", **compare_account([], rows)}
        )
    return lines


def main() -> None:
    root = Path(sys.argv[1])
    tracking_ids: list[str] = json.loads((root / "selected.json").read_text())
    if "--submit" in sys.argv:
        submit(root, tracking_ids)
    done = [t for t in tracking_ids if (root / t / "statementlens.json").exists()]
    lines = [line for tracking_id in done for line in check(root / tracking_id)]
    for line in lines:
        same = line["ours"] == line["orchestrator"] == line["date+amount+balance"]
        full = same and line["valueDate"] == line["description"] == line["ours"]
        missing = line["bank"] == "" or line["orchestrator"] == 0
        line["result"] = (
            "MISSING ON ONE SIDE"
            if missing
            else "SAME"
            if full
            else "NARRATION"
            if same
            else "DIFFERENT"
        )
    with (root / "comparison.csv").open("w", newline="") as handle:
        writer = csv.DictWriter(handle, fieldnames=list(lines[0]))
        writer.writeheader()
        writer.writerows(lines)
    print(f"{len(done)} of {len(tracking_ids)} applicants have a report")
    print(Counter(line["result"] for line in lines))
    for field in (
        "ours",
        "orchestrator",
        "date+amount+balance",
        "valueDate",
        "description",
        "category",
    ):
        print(f"{field:22}{sum(line[field] for line in lines)}")
    for bank, count in Counter(line["bank"] for line in lines).most_common():
        good = sum(line["bank"] == bank and line["result"] == "SAME" for line in lines)
        print(f"  {bank or '(only in Orchestrator)':40}{good} of {count} the same")
    for line in lines:
        if line["result"] != "SAME":
            print(line["trackingId"][:8], line["account"][-24:], *list(line.values())[2:])


if __name__ == "__main__":
    main()
